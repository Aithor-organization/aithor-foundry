# Linux에서 현재 Foundry 소스 시작하기

기존 Python 3.12+와 Tk를 가상 환경(`python3.12 -m venv .venv`)으로 사용합니다. 3.11은 스레드 시작을 막을 수 없어 거부됩니다. 설치·서비스 등록·자동 SDK 실행은 없습니다.
`/etc/machine-id`가 없는 최소 컨테이너(`python:*-slim` 등)는 `Linux process identity unavailable`로 거부됩니다. 호스트 파일을 읽기 전용으로
연결하면 됩니다(`docker run -v /etc/machine-id:/etc/machine-id:ro ...`). 명령줄 도구는 Tk 없이도 동작하고, 화면과 화면 시험에만 Tk가 필요합니다.
이 안내는 v0.14의 좁은 입력 검토·길이 검사 추가·A 소스 전달 경로입니다.

현재 소스 위치에서, 부모 폴더가 이미 존재하는 **명시적 작업 공간**을 지정합니다.
앱 소스 폴더 안이나 기존 미확정 작업 공간을 새 시험에 재사용하지 마세요.
아래 `/absolute/path/to/new-workspace`는 실제로 선택한 경로로 바꿉니다.

```sh
python3 -I -B /path/to/aithor-foundry/start-foundry-platform-candidate.py --workspace /absolute/path/to/new-workspace --check
```

`SOURCE_PREFLIGHT_OK`는 Python/Tk import·소스 위치·경로 조건 확인일 뿐입니다.
창·디스플레이 연결·작업 공간 쓰기·소유권·SDK 실행은 확인하지 않았습니다.
출력된 소스 경로와 해시가 의도한 원본인지 확인합니다. 창을 열 준비가 되면 같은
명령에서 `--check`만 뺍니다. 이는 기존 desktop 진입점을 호출합니다. 실제 창 시작은
사용자의 정상 그래픽 세션이 필요하며, 기존 lease/UNKNOWN 보호는 그대로 적용됩니다.

첫 예제는 저장소의 `examples/langgraph-input-guard/input`입니다.
옆의 `README.ko.md`에 요청과 기대 결과가 있습니다. 입력을 고르고 글자 수 20을 지정한 뒤:

1. 검사 → 보안 심사·차이·영향·정적 검증 한계를 읽습니다.
2. 확인란을 표시하고 「승인하고 저장」을 누릅니다. 화면에 보이는 계획의 해시로만 승인되고, 후보 저장과 재검사가 이어집니다.
3. 채워진 새 폴더를 확인하고 내보냅니다(A 형식).
4. 저장된 작업에서 그 줄을 눌러 같은 작업 ID·저장 패키지 경로·내보내기 기록을 확인합니다.

A 패키지는 원본과 수정 소스, 검토·검증·manifest를 포함한 소스 산출물입니다.
SDK 실행은 별도 명시 동작이며 이번 시작 점검이나 예제 정적 전달은 실행하지 않습니다.
기존 해시 고정 venv/wheelhouse가 없다면 이 경로가 자동으로 만들거나 설치하지 않습니다.
오류·미확정 내보내기에서는 기록된 목적지를 확인하고, 파일이 있다고 성공으로 간주하거나
자동 재시도하지 마세요. 후보 복구는 외부 출력 파일을 해소하지 않습니다.

## 설치 SDK 검사 환경 준비 (개발자 명시 동작, 1회)

GUI의 `설치 SDK 검사 실행`에는 해시 고정 venv와 wheelhouse가 필요합니다. x86_64 Linux에서
CPython 3.14로 **새 폴더**를 지정해 한 번 준비합니다. 시스템 Python에 pip가 없어도 됩니다.
pip는 표준 라이브러리의 ensurepip로 만든 전용 `pip-env/`에서만 씁니다.

```sh
cd /path/to/aithor-foundry
python3.14 -B -m platform_candidate_v014.sdk_prepare --output /absolute/path/to/new-sdk-folder
```

검토된 `sdk_linux_cp314.lock`의 38개 휠을 sha256 고정으로 받아 pip 없는 `venv/`에 오프라인으로
설치합니다. 그다음 검사기와 같은 `sdk_delivery.environment()` 검증을 통과해야 `PREPARED`와
`INSTALL_RECEIPT.json`이 남습니다. 출력된 `use` 값을 그대로 환경 변수로 지정한 뒤 GUI를 시작하면
venv·wheelhouse 칸이 채워집니다(`FOUNDRY_SDK_VENV`, `FOUNDRY_SDK_WHEELHOUSE`).
`docs/AUTHORED_SDK_REQUIREMENTS.lock`은 Windows cp313 lock이므로 Linux에서는 거부됩니다.

소스 프로필 4종은 프레임워크마다 따로 검토된 lock과 venv를 씁니다. 작업의 프로필이 대상을
정하며, 다른 대상의 venv·wheelhouse를 고르면 시작 전에 거부되고 맞는 준비 명령이 안내됩니다.

| 프로필 | 준비 명령 | lock (휠 수) |
|---|---|---|
| LangGraph | `python3.14 -B -m platform_candidate_v014.sdk_prepare --output <새 폴더>` | `sdk_linux_cp314.lock` (38) |
| OpenAI Agents 도구 | `… sdk_prepare --target openai-agents --output <새 폴더>` | `sdk_openai_agents_cp314.lock` (38) |
| PydanticAI 도구 | `… sdk_prepare --target pydantic-ai --output <새 폴더>` | `sdk_pydantic_ai_cp314.lock` (17) |
| Google ADK 도구 | `… sdk_prepare --target google-adk --output <새 폴더>` | `sdk_google_adk_cp314.lock` (48) |
| CrewAI Flow | `… sdk_prepare --target crewai --python <python3.13 경로> --output <새 폴더>` | `sdk_crewai_cp313.lock` (137) |

CrewAI 1.15.30은 Python 3.14를 지원하지 않아 CPython 3.13이 필요합니다(예: `uv python install 3.13`).
CrewAI 검사만 SDK가 가져오기·실행 중에 쓰는 키·임시·잠금 파일을 **검사 전용 HOME/TMPDIR 안에서,
설치된 SDK 코드가 쓴 경우에 한해** 허용하고 영수증 `scratch_writes`와 `SDK_SCRATCH_WRITES` 단서로
남깁니다. 네트워크, 그 폴더 밖 쓰기, 패키지 코드의 쓰기는 모든 대상에서 계속 거부됩니다.
원시 Python 함수·폐쇄형 JSON B 프로필은 설치 SDK 검사가 없습니다.

- `REJECTED`는 아무것도 쓰거나 내려받지 않은 상태입니다. `PREPARATION_FAILED`는 폴더와 단계별
  `*.log`를 보존한 상태이며, 자동 재시도나 삭제는 하지 않습니다. 다시 하려면 새 폴더를 쓰세요.
- **에이전트·OS 샌드박스 안에서는 준비하지 마세요.** 작업 공간 밖 쓰기와 pypi.org 접근이
  막혀 있어 `SDK_PREPARE_OUTPUT_NOT_WRITABLE` 또는 download 단계 실패가 됩니다. 준비는 일반
  셸에서 합니다. 준비된 환경으로 하는 검사는 LangGraph·OpenAI Agents·Google ADK의 경우 Codex
  샌드박스 안에서도 실행됩니다. PydanticAI·CrewAI는 작업 스레드가 로컬 소켓 쌍으로 asyncio 루프를
  깨우는데, 샌드박스가 그 데이터 전송을 막으면 깨우기가 조용히 사라져 실행이 멈춥니다. 그래서 이 두
  대상은 시작 전에 `SDK_HOST_LOCAL_SOCKETS_BLOCKED`로 거부하며(NOT_RUN), 일반 셸에서 실행해야 합니다.
- 이전처럼 Windows embeddable 준비 폴더(`runtime/python.exe`)를 Linux의
  `sdk_fixture_driver`에 넘기면, 실행 전에 `SDK_INSTALLATION_RECEIPT_MISSING` 또는
  `SDK_INSTALLATION_PLATFORM_MISMATCH`로 거부합니다. 과거에는 `PermissionError [Errno 13]`이 났습니다.

개발자 검증은 다음 명령으로 합니다. 승인된 작성 fixture 3종을 실제 SDK로 실행하는
`python3.14 -B -m platform_candidate_v014.sdk_fixture_driver --installation <준비 폴더> --output <새 폴더>`,
환경 변수를 지정한 뒤의 `python3 -m platform_candidate_v014.tests_sdk`, 네트워크 없이 준비 게이트만 보는
`python3 -m platform_candidate_v014.tests_sdk_prepare`입니다. 감사 훅은 진단일 뿐 OS 격리가 아닙니다.
그래프 단계에서는 소켓 생성 자체도 거부·기록하므로, OS 샌드박스가 `socket()`을 먼저 막는 환경에서도
시도는 기록되고 통과로 처리되지 않습니다(asyncio의 AF_UNIX 자기 파이프만 예외, AF_UNIX 연결은 거부).
소스 프로필 4종의 실제 실행 검사는 대상별로 준비한 폴더를 한 곳에 모은 뒤
`FOUNDRY_SDK_INSTALLATIONS=<폴더> python3 -B -m platform_candidate_v014.tests_sdk_frameworks`로
돌립니다(하위 폴더 이름 = 대상 이름). 설정이 없거나 대상이 빠지면 SDK_NOT_RUN으로 실패합니다.

## 입력 폴더가 거부될 때

입력 폴더 하나에는 한 프레임워크의 정확한 파일만 둡니다. 거부 코드는 그대로 두고 뒤에
`INPUT_GUIDANCE:`가 붙어 감지한 프레임워크, 빠진 파일·남는 파일, 필요한 파일, 고치는 방법을
알려 줍니다. 혼합 폴더(예: `graph.py`와 `tool.py`, 한 `tool.py`에 SDK 의존성 둘)는 나누거나 실행하지
않고 거부하며, 프레임워크마다 폴더를 따로 만들어 각각 검사하라고 안내합니다. README·`.gitignore`·
`__pycache__` 같은 파일은 입력 폴더 밖에 두세요. 거부된 폴더로는 작업이 생기지 않고 입력 파일도
바뀌지 않습니다.

## GUI 시험 환경

GUI 시험(`tests_desktop*`)은 화면이 필요합니다. 일반 셸에서는 `xvfb-run -a python3 -B -m
platform_candidate_v014.tests_desktop` 또는 실제 화면(DISPLAY)으로 실행합니다. Codex 같은 에이전트
샌드박스는 Xvfb가 UNIX 소켓 listener를 만들지 못해(`_XSERVTransSocketUNIXCreateListener … failed to bind`)
화면 서버가 뜨지 않습니다. 이것은 시험 환경 문제이며, 시험은 통과로 처리하지 않고 `GUI_NOT_RUN`으로
실패합니다.

현재 한계: 자유로운 자연어 에이전트 생성, 전체 LangGraph 기능, 일반 임의 소스 실행,
OS 격리, clean-host 배포, Studio 통합은 이 경로의 완료 범위가 아닙니다.
Windows의 기존 `.cmd` 및 과거 설치 패키지는 변경하지 않습니다.

