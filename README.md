# ASR Entity Collector

비원어민 참가자가 화면에 표시된 **로마자 한국어 고유명사**를 읽고, prompt별로 여러 개의 take를 남길 수 있는 Flask 기반 웹 녹음 MVP입니다.

## 포함된 기능

- 관리자 로그인 및 CSV 데이터셋 업로드
- 관리자가 지정한 참가자 번호별 고유 접속 링크 생성
  - 예: `/s/P001/<unguessable-token>`
  - 같은 참가자 번호의 링크를 다시 발급하면 이전 링크는 무효화됨
- 참가자 동의 화면과 녹음 페이지
- 스페이스바를 누르는 동안 녹음하고 놓으면 업로드하는 push-to-talk 동작
- 동일 prompt의 복수 take 보존 및 참가자 선택
- 오른쪽/왼쪽 방향키 진행 및 이전 prompt 재방문
- `MediaRecorder` 원본 저장 및 FFmpeg 기반 mono 16 kHz PCM WAV 변환
- 관리자 검수: take 재생, Accept/Reject, 검수 메모
- accepted take ZIP 및 `manifest.csv` export
- 업로드 실패 재시도, 너무 짧거나 긴 녹음 및 중단된 녹음 플래그

## 프로젝트 구조

```text
asr_entity_collector/
├── asrcollector/
│   ├── __init__.py          # Flask application factory
│   ├── admin.py             # 관리자 화면, 링크 발급, 검수, export
│   ├── api.py               # 참가자 녹음 API
│   ├── audio.py             # 파일 저장, FFmpeg 변환, 길이 측정
│   ├── config.py
│   ├── models.py
│   ├── participant.py
│   ├── static/
│   └── templates/
├── deploy/nginx.conf.example
├── sample_data/prompts.csv
├── storage/
├── tests/
├── .env.example
├── requirements.txt
├── run.py
└── wsgi.py
```

## 1. 로컬 실행

Python 3.11 이상과 FFmpeg가 설치되어 있어야 WAV 변환까지 수행됩니다. FFmpeg가 없어도 원본 녹음 파일은 저장되지만 `processed` WAV 파일은 생성되지 않습니다.

```bash
cd asr_entity_collector
python -m venv .venv
source .venv/bin/activate       # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

`.env`의 비밀번호와 키를 반드시 변경합니다.

```dotenv
SECRET_KEY=<long-random-secret>
ADMIN_PASSWORD=<strong-admin-password>
SESSION_COOKIE_SECURE=0
# 운영 링크를 고정 생성할 때 설정:
# PUBLIC_BASE_URL=https://your-domain.example
```

데이터베이스를 초기화하고 실행합니다.

```bash
flask --app run.py init-db
flask --app run.py run --debug
```

브라우저에서 관리자 페이지를 엽니다.

```text
http://127.0.0.1:5000/admin/login
```

`localhost` 또는 `127.0.0.1`에서의 개발 테스트는 브라우저가 마이크 접근을 허용하는 안전한 개발 컨텍스트로 취급합니다. 외부 참가자가 접속하는 운영 환경에서는 HTTPS가 필요합니다.

## 2. 관리자 사용 흐름

1. `/admin/login`에서 `.env`의 `ADMIN_PASSWORD`로 로그인합니다.
2. **새 데이터셋 생성**에서 CSV를 업로드합니다.
3. 데이터셋 상세 화면에서 참가자 번호를 입력합니다.

```text
P001
P002
P003
```

4. 생성된 링크를 각각의 참가자에게 전달합니다.

```text
https://your-domain.example/s/P001/<random-token>
```

`P001`은 연구자가 정한 참가자 번호이고, 뒤의 무작위 token은 접근 권한입니다. 참가자 번호만 추측해서는 녹음 화면에 접근할 수 없습니다. 링크를 재발급하면 기존 링크는 사용할 수 없습니다.

## 3. CSV 형식

UTF-8 CSV를 사용합니다. `entity_id`, `korean`, `romanized`는 필수이고 `category`는 선택입니다.

```csv
entity_id,korean,romanized,category
RD0001,경복궁,Gyeongbokgung,place
RD0002,제주도,Jejudo,place
```

규칙:

- `entity_id`는 데이터셋 내에서 중복될 수 없습니다.
- `entity_id`, 데이터셋 코드, 참가자 코드는 영문자, 숫자, `_`, `-`만 허용합니다.
- 참가자 화면에는 `romanized`만 제시됩니다.

## 4. 참가자 녹음 흐름

1. 받은 링크로 접속하고 동의 체크박스를 선택합니다.
2. **Enable Microphone** 버튼으로 브라우저 마이크 권한을 허용합니다.
3. 화면의 로마자 prompt를 확인합니다.
4. 발화하는 동안 `Space`를 누르고, 끝나면 놓습니다.
5. 필요하면 동일 prompt를 다시 녹음합니다. 이전 take는 삭제되지 않습니다.
6. 재생 후 사용할 take를 선택합니다. 새로 녹음된 take는 자동으로 임시 선택됩니다.
7. `→` 또는 **Next**로 다음 prompt로 이동합니다. 선택된 take가 없으면 이동할 수 없습니다.
8. `←`로 이전 prompt를 다시 방문할 수 있습니다.

녹음 중 탭 이동 또는 브라우저 포커스 상실이 발생하면 해당 take는 종료·저장되고 `interrupted` 플래그가 붙습니다.

## 5. 저장되는 음성 파일

원본은 브라우저가 실제 생성한 컨테이너 포맷으로 저장됩니다. 브라우저별 지원 차이를 고려해 `webm`, `ogg`, 또는 `m4a`가 될 수 있습니다.

```text
storage/raw/DS001/P001/RD0001/RD0001_P001_take01.webm
storage/raw/DS001/P001/RD0001/RD0001_P001_take02.webm
```

FFmpeg가 사용 가능하면 분석/학습용 WAV도 생성합니다.

```text
storage/processed/DS001/P001/RD0001/RD0001_P001_take01.wav
```

WAV 변환 기본 설정:

```text
PCM signed 16-bit / mono / 16 kHz
```

## 6. 검수와 export

데이터셋 상세 화면에서 참가자별 **검수**를 누르면 모든 prompt와 take를 재생할 수 있습니다.

- `Accept`: 해당 prompt의 최종 채택 take로 설정합니다. 동일 prompt의 accepted take는 최대 1개입니다.
- `Reject`: 해당 take를 제외합니다.
- 참가자가 고른 take에는 `participant selected` 표시가 보입니다.

**Accepted 데이터 export** 버튼은 채택된 take만 다음 구조의 ZIP으로 내보냅니다.

```text
DS001_accepted_export.zip
├── accepted_audio/
│   ├── RD0001_P001.wav
│   └── RD0002_P001.wav
└── manifest.csv
```

WAV 변환에 실패했거나 FFmpeg를 끈 경우에는 해당 accepted 원본 포맷이 export됩니다.

## 7. 운영 배포

Flask 개발 서버는 실제 원격 수집용으로 사용하지 마십시오. 운영에서는 Gunicorn과 HTTPS reverse proxy를 사용합니다.

```bash
export SESSION_COOKIE_SECURE=1
export PUBLIC_BASE_URL=https://your-domain.example
export TRUST_PROXY_HEADERS=1   # nginx 한 대가 X-Forwarded-* 헤더를 설정하는 경우에만
gunicorn --workers 3 --bind 127.0.0.1:8000 wsgi:app
```

`deploy/nginx.conf.example`에는 TLS reverse proxy 예시가 포함되어 있습니다. 인증서와 도메인을 실제 환경에 맞게 변경합니다. `TRUST_PROXY_HEADERS=1`은 애플리케이션이 실제로 신뢰할 수 있는 reverse proxy 뒤에 있을 때만 설정합니다.

운영 전 최소 확인 사항:

- HTTPS 연결 및 각 주요 브라우저에서 마이크 허용 확인
- 스마트폰 사용을 허용할지 여부 결정: 현재 조작은 키보드 중심이므로 데스크톱/노트북 권장
- 파일 보관 위치의 백업 및 접근권한 설정
- 관리자 비밀번호와 `SECRET_KEY` 교체
- 참가자 링크를 외부에 공개하지 않음
- 음성 데이터 동의서 및 보존/폐기 정책 확정

## 8. 테스트

```bash
pytest -q
```

테스트는 CSV 업로드, 참가자 링크 생성, 동의, take 업로드, 다음 prompt 이동, 관리자 accept, export 생성을 검증합니다. 테스트 중 WAV 변환은 비활성화되어 있습니다.

## 9. 향후 확장 항목

- PostgreSQL 및 S3 호환 오브젝트 스토리지 전환
- IndexedDB 기반 미업로드 녹음 로컬 보존
- 검수자 계정/권한 분리
- waveform 및 음량/무음 탐지
- prompt 순서 randomization 및 조건별 배정
- 참여자 메타데이터 별도 수집 폼
