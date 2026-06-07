(() => {
  "use strict";

  const config = window.COLLECTOR_CONFIG;
  if (!config) return;

  const encodedParticipant = encodeURIComponent(config.participantCode);
  const encodedToken = encodeURIComponent(config.token);
  const baseUrl = `/api/s/${encodedParticipant}/${encodedToken}`;
  const elements = {
    progress: document.getElementById("progress"),
    finished: document.getElementById("finished"),
    activePanel: document.getElementById("active-panel"),
    takesCard: document.getElementById("takes-card"),
    status: document.getElementById("status"),
    romanized: document.getElementById("romanized"),
    takes: document.getElementById("takes"),
    enableMic: document.getElementById("enable-mic"),
    retryUpload: document.getElementById("retry-upload"),
    previous: document.getElementById("previous"),
    next: document.getElementById("next")
  };

  let state = null;
  let stream = null;
  let recorder = null;
  let chunks = [];
  let recordingStartedAt = 0;
  let isRecording = false;
  let isUploading = false;
  let interrupted = false;
  let pendingUpload = null;

  function setStatus(message, mode = "ready") {
    elements.status.textContent = message;
    elements.status.className = `status ${mode}`;
  }

  function setBusy(value) {
    isUploading = value;
    elements.next.disabled = value;
    elements.previous.disabled = value;
  }

  async function api(path, options = {}) {
    const response = await fetch(`${baseUrl}${path}`, {
      headers: options.body instanceof FormData ? {} : {"Content-Type": "application/json"},
      ...options
    });
    let payload = {};
    try { payload = await response.json(); } catch (_error) { /* empty response */ }
    if (!response.ok) {
      throw new Error(payload.error || "Request failed.");
    }
    return payload;
  }

  function render(nextState) {
    state = nextState;
    if (state.completed) {
      elements.activePanel.classList.add("hidden");
      elements.takesCard.classList.add("hidden");
      elements.finished.classList.remove("hidden");
      elements.progress.textContent = `${state.total} / ${state.total}`;
      return;
    }
    elements.activePanel.classList.remove("hidden");
    elements.takesCard.classList.remove("hidden");
    elements.finished.classList.add("hidden");
    elements.progress.textContent = `${state.position} / ${state.total}`;
    elements.romanized.textContent = state.prompt.romanized;
    elements.previous.disabled = state.position <= 1 || isUploading || isRecording;
    elements.next.disabled = isUploading || isRecording || !state.participant_selected_take_id;
    renderTakes();
  }

  function renderTakes() {
    elements.takes.replaceChildren();
    if (!state.takes.length) {
      const empty = document.createElement("p");
      empty.className = "empty";
      empty.textContent = "No recordings yet.";
      elements.takes.appendChild(empty);
      return;
    }
    state.takes.forEach((take) => {
      const wrapper = document.createElement("div");
      wrapper.className = `take-entry${state.participant_selected_take_id === take.id ? " selected" : ""}`;
      const title = document.createElement("div");
      title.innerHTML = `<strong>Take ${String(take.take_number).padStart(2, "0")}</strong>`;
      if (take.duration_ms) {
        title.innerHTML += `<div class="muted">${(take.duration_ms / 1000).toFixed(2)} s</div>`;
      }
      if (take.auto_flags && take.auto_flags.length) {
        const flag = document.createElement("span");
        flag.className = "flag";
        flag.textContent = take.auto_flags.join(", ");
        title.appendChild(flag);
      }
      const audio = document.createElement("audio");
      audio.controls = true;
      audio.preload = "none";
      audio.src = take.playback_url;
      const choose = document.createElement("button");
      choose.className = state.participant_selected_take_id === take.id ? "primary small" : "secondary small";
      choose.type = "button";
      choose.textContent = state.participant_selected_take_id === take.id ? "Selected" : "Select";
      choose.addEventListener("click", () => selectTake(take.id));
      wrapper.append(title, audio, choose);
      elements.takes.appendChild(wrapper);
    });
  }

  function chooseMimeType() {
    const choices = [
      "audio/webm;codecs=opus",
      "audio/ogg;codecs=opus",
      "audio/mp4;codecs=mp4a.40.2",
      "audio/mp4",
      "audio/webm"
    ];
    return choices.find((type) => MediaRecorder.isTypeSupported(type)) || "";
  }

  function fileExtension(mimeType) {
    if (mimeType.includes("ogg")) return "ogg";
    if (mimeType.includes("mp4")) return "m4a";
    if (mimeType.includes("wav")) return "wav";
    return "webm";
  }

  async function enableMicrophone() {
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: {channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: false}
      });
      const mimeType = chooseMimeType();
      recorder = mimeType ? new MediaRecorder(stream, {mimeType}) : new MediaRecorder(stream);
      recorder.addEventListener("dataavailable", (event) => {
        if (event.data.size > 0) chunks.push(event.data);
      });
      recorder.addEventListener("stop", onRecordingStopped);
      elements.enableMic.classList.add("hidden");
      setStatus("Ready — hold SPACE to record.", "saved");
    } catch (_error) {
      setStatus("Microphone access failed. Check browser permission and HTTPS.", "error");
    }
  }

  function startRecording() {
    if (!recorder || isRecording || isUploading || !state || state.completed) return;
    chunks = [];
    interrupted = false;
    recordingStartedAt = performance.now();
    recorder.start();
    isRecording = true;
    setStatus("Recording… release SPACE to save.", "recording");
    elements.next.disabled = true;
    elements.previous.disabled = true;
  }

  function stopRecording(wasInterrupted = false) {
    if (!recorder || !isRecording) return;
    interrupted = wasInterrupted;
    isRecording = false;
    recorder.stop();
    setStatus("Processing recording…", "uploading");
  }

  async function onRecordingStopped() {
    const duration = Math.round(performance.now() - recordingStartedAt);
    const mimeType = recorder.mimeType || "audio/webm";
    const blob = new Blob(chunks, {type: mimeType});
    pendingUpload = {blob, duration, mimeType, interrupted};
    await uploadPendingTake();
  }

  async function uploadPendingTake() {
    if (!pendingUpload || !state || state.completed) return;
    setBusy(true);
    elements.retryUpload.classList.add("hidden");
    const formData = new FormData();
    formData.append("session_prompt_id", state.prompt.session_prompt_id);
    formData.append("duration_ms", String(pendingUpload.duration));
    formData.append("mime_type", pendingUpload.mimeType);
    formData.append("interrupted", pendingUpload.interrupted ? "1" : "0");
    formData.append("audio", pendingUpload.blob, `recording.${fileExtension(pendingUpload.mimeType)}`);
    try {
      const payload = await api("/takes", {method: "POST", body: formData});
      pendingUpload = null;
      setStatus("Saved. Record again or continue.", "saved");
      render(payload.state);
    } catch (error) {
      setStatus(`Upload failed: ${error.message}`, "error");
      elements.retryUpload.classList.remove("hidden");
    } finally {
      setBusy(false);
      if (state && !state.completed) render(state);
    }
  }

  async function selectTake(takeId) {
    if (isRecording || isUploading) return;
    try {
      const payload = await api("/select", {
        method: "POST",
        body: JSON.stringify({session_prompt_id: state.prompt.session_prompt_id, take_id: takeId})
      });
      setStatus("Selected take saved.", "saved");
      render(payload);
    } catch (error) {
      setStatus(error.message, "error");
    }
  }

  async function navigate(direction) {
    if (isRecording || isUploading) return;
    try {
      const payload = await api("/navigate", {method: "POST", body: JSON.stringify({direction})});
      setStatus(recorder ? "Ready — hold SPACE to record." : "Enable your microphone to begin.", recorder ? "saved" : "ready");
      render(payload);
    } catch (error) {
      setStatus(error.message, "error");
    }
  }

  async function initialize() {
    try {
      render(await api("/state"));
    } catch (error) {
      setStatus(error.message, "error");
    }
  }

  elements.enableMic.addEventListener("click", enableMicrophone);
  elements.retryUpload.addEventListener("click", uploadPendingTake);
  elements.previous.addEventListener("click", () => navigate("previous"));
  elements.next.addEventListener("click", () => navigate("next"));

  document.addEventListener("keydown", (event) => {
    if (event.code === "Space" && !event.repeat) {
      event.preventDefault();
      startRecording();
    } else if (event.code === "ArrowRight") {
      event.preventDefault();
      navigate("next");
    } else if (event.code === "ArrowLeft") {
      event.preventDefault();
      navigate("previous");
    }
  });
  document.addEventListener("keyup", (event) => {
    if (event.code === "Space") {
      event.preventDefault();
      stopRecording(false);
    }
  });
  window.addEventListener("blur", () => {
    if (isRecording) stopRecording(true);
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && isRecording) stopRecording(true);
  });
  window.addEventListener("beforeunload", (event) => {
    if (isRecording || isUploading || pendingUpload) {
      event.preventDefault();
      event.returnValue = "";
    }
  });

  initialize();
})();
