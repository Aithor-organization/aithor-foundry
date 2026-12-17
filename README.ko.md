<p align="center">
  <img src="docs/assets/aithor-logo.png" alt="AITHOR" width="420">
</p>

<h1 align="center">AITHOR Foundry</h1>

<p align="center">
  <b>Python 에이전트의 보안 위험과 반복 호출을 점검하고, 사람이 승인한 변경만 사본에 적용합니다.</b><br>
  <a href="README.md">English</a> · <b>한국어</b>
</p>

<p align="center">
  <img alt="License: Apache-2.0" src="https://img.shields.io/badge/license-Apache--2.0-blue">
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-3776AB">
  <img alt="npm release candidate" src="https://img.shields.io/badge/npm-0.1.0--rc.3-blue">
</p>

**배포 현황 · 2026년 12월 14일**
[aithor-foundry@0.1.0-rc.3](https://www.npmjs.com/package/aithor-foundry/v/0.1.0-rc.3)을 공개했습니다. 이 버전은 `next` 태그로 배포한 출시 후보입니다. 아래 예제 두 개는 Python 소스만으로도 실행할 수 있습니다.

[빠른 시작](#빠른-시작) · [두 가지 검사 결과](#두-가지-검사-결과) · [내보내기와 수신 검증](#내보내기와-수신-검증) · [지원 범위](#지원-범위) · [검증 결과](#검증-결과) · [문서](#문서)

[![Foundry가 셸 호출을 차단하는 30초 데모 보기](docs/assets/foundry-ko-cover.png)](docs/assets/foundry-ko.mp4)

**[한국어 CLI 데모 30초](docs/assets/foundry-ko.mp4)** · [MP4 다운로드](https://raw.githubusercontent.com/Aithor-organization/aithor-foundry/main/docs/assets/foundry-ko.mp4) · [모델 키 없이 예제 실행](#두-가지-검사-결과) · [측정 방법](docs/MEASUREMENT.md)

첫 예제는 사용자 입력을 그대로 셸에 넘깁니다. 제안한 두 수정안 모두 셸 호출을 없애지만 대문자 변환만 테스트 네 개를 통과합니다. 수정을 승인하면 원본은 그대로 두고 사본을 만듭니다. 이 사본에 입력 검사를 추가할 때는 Docker에서 실행 결과를 확인한 뒤에도 변경을 거절할 수 있습니다.

영상은 실제 실행 기록을 발췌했고, 승인 문구는 시연용 스크립트가 입력했습니다. 마지막은 로컬 Qwen2.5 0.5B를 사용한 별도 실험입니다. 세 목록에서 중복된 질문의 답을 재사용하니 모델 호출이 13회에서 7회로 줄었고 답과 순서는 같았습니다.

## 빠른 시작

두 경로 모두 CPython 3.12 이상이 필요합니다. 명령줄에서는 Tk가 없어도 됩니다. 데스크톱을 쓰려면 Tk와 화면이 필요합니다.

| 설치 경로 | 준비할 것 | 명령줄 | 데스크톱 |
|---|---|---|---|
| Python 소스 | CPython과 소스 폴더 | `foundry` | `foundry-app` |
| npm 출시 후보 | Node.js 22 이상, npm, CPython | `aithor-foundry` | `aithor-foundry app` |

**기존 사용자**는 업데이트 전에 프로그램을 닫고 [작업 공간을 백업](docs/NPM.md#back-up-before-updating)하세요. 기본 위치는 `~/FoundryDeliveryCandidate`입니다. 예제에는 별도 작업 공간을 권장합니다. macOS의 `/tmp`는 심볼릭 링크라 검사에서 거부되므로 홈 폴더 아래에 두세요.

### Python 소스

macOS 또는 Linux 터미널에서 다음을 실행하세요. 이미 소스를 받았다면 해당 폴더에서 가상 환경을 만드는 단계부터 시작합니다.

```bash
git clone https://github.com/Aithor-organization/aithor-foundry.git
cd aithor-foundry
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
foundry --help
```

편집 설치는 소스 폴더에서 규칙과 글꼴을 읽으므로 폴더를 유지하세요. 설치를 생략하려면 저장소 루트에서 `foundry` 대신 `python3 -m platform_candidate_v014.cli`를 사용하세요.

### npm 출시 후보

Node.js 22 이상, npm, CPython 3.12 이상이 필요합니다. 설치 스크립트가 없으며 기존 Python을 사용합니다. 사용할 Python을 지정하려면 `FOUNDRY_PYTHON`에 실행 파일의 절대 경로를 설정하세요.

```bash
npm install -g --ignore-scripts aithor-foundry@0.1.0-rc.3
aithor-foundry doctor --json
aithor-foundry self-test --json
```

`doctor`는 설치 파일과 실행 환경을 점검합니다. `self-test`는 내장 예제를 승인 없이 검토합니다. `aithor-foundry app --check`는 임시 작업 공간에서 화면을 만들고 닫아 봅니다. 전역 설치 없이 실행하는 방법은 [npm 안내](docs/NPM.md)에 있습니다.

## 두 가지 검사 결과

아래는 소스 폴더에서 실행한 예시입니다. npm 설치본에서는 `foundry`를 `aithor-foundry`로 바꾸고 소스에 있는 예제 폴더를 지정하세요.

**1. 입력이 짧아도 셸 명령이 실행될 수 있습니다.** 첫 예제는 사용자 입력을 셸에 그대로 전달합니다. Foundry는 검사 중 이 코드를 텍스트로 읽습니다.

```python
def transform(state):
    out = subprocess.run(state["input"], shell=True, capture_output=True, text=True)
```

```console
$ foundry inspect examples/unsafe-shell-agent/input --limit 200
REFUSED: SECURITY_REVIEW_BLOCKING: AgentShield verdict FAIL; CRITICAL subprocess with shell=True (graph.py); HIGH Program start through a shell (graph.py); HIGH Program start without a fixed program name (graph.py)
```

종료 코드 **2**가 예상 결과입니다. 200자 이하로 제한해도 명령을 실행할 수 있으므로 승인을 차단합니다.

**2. 문자열을 변환하는 예제에는 변경안을 제시합니다.** 시작점과 첫 노드 사이에 입력 검사를 넣는 부분입니다.

```diff
$ foundry inspect examples/langgraph-input-guard/input --limit 200
+def foundry_input_guard(state):
+    if type(state.get("input")) is not str or len(state["input"]) > 200:
+        raise ValueError("Foundry input contract rejected")
+    return {}
+
 workflow = StateGraph(State)
 workflow.add_node("transform", transform)
-workflow.add_edge(START, "transform")
+workflow.add_node("foundry_input_guard", foundry_input_guard)
+workflow.add_edge(START, "foundry_input_guard")
+workflow.add_edge("foundry_input_guard", "transform")
```

종료 코드 **0**은 검토할 계획을 만들었다는 뜻입니다. 의존성 잠금 파일이 없다는 지적 등 남은 항목도 확인하세요. 두 검사 모두 에이전트를 실행하거나 모델을 호출하지 않습니다.

## 내보내기와 수신 검증

`inspect`는 검토 기록을 남깁니다. `deliver`는 새 계획을 만들고 같은 터미널에서 승인을 요청합니다.

```bash
foundry deliver examples/langgraph-input-guard/input --limit 200 --out ./guarded
```

변경 내용을 읽고 30분 안에 해당 계획에 표시된 `APPROVE <해시>`를 그대로 입력하세요. 파이프로 전달한 승인은 종료 코드 3으로 거부합니다. 이때 작업 공간에는 거절 기록이 남을 수 있습니다. 출력 경로는 원본 및 작업 공간과 겹치지 않는 새 폴더여야 합니다.

내보낸 `guarded/original/`과 `guarded/source/`를 비교하세요. `plan.json`에는 계획이, `verification.json`에는 재검사 결과가 남습니다. 실행 정책은 서명되지 않은 상태입니다. 원본 폴더는 변경하지 않습니다.

**출시 후보에 추가된 기능입니다.** 이 버전으로 내보낸 작업의 ID를 `JOB_ID`에 넣으세요. 고정값 파일은 패키지 밖에 새로 만들고 신뢰하는 경로로 수신자에게 전달하세요.

```bash
aithor-foundry jobs
aithor-foundry receipt JOB_ID > receipt.json
aithor-foundry verify ./guarded --pins ./receipt.json
```

수신자는 별도로 받은 해시 7개를 대조하고 에이전트를 실행하지 않고도 변경안을 다시 만듭니다. 검증에 통과하면 전달받은 고정값과 파일이 일치합니다. 게시자의 신원과 실제 운영 권한은 별도로 확인해야 합니다.

## 승인 전에 확인할 수 있는 것

`inspect --check-env`는 코드를 실행하지 않고 호스트와 SDK 준비 상태를 보여 줍니다. 환경 변수는 이름이 존재하는지만 확인합니다. 승인 대기 중에도 `preflight JOB_ID`로 다시 점검할 수 있습니다.

**위험한 셸 호출을 없애려면** 위 첫 번째 예제를 `inspect --json`으로 검사하고, 차단 결과에 표시된 `job` 값을 사용하세요. `repair JOB_ID --operation upper --prefix "RESULT: " --json`은 명령 실행을 없애고 입력을 대문자로 바꾸는 차이를 보여 줍니다. 기존 예제의 예상 출력이 모두 일치해야 합니다. 원본은 계속 차단됩니다.

**반복 호출을 줄이려면** 지원하는 SDK 입력에 `optimize JOB_ID --batch-function agent.py:request_each --json`을 사용하세요. 독립적인 호출을 묶는 변경안을 보여 줍니다. 단순 동기 리스트 컴프리헨션에서는 같은 문자열의 결과를 재사용하는 `--reuse-identical`도 선택할 수 있습니다. 결과가 달라지거나 요청마다 알림을 보내야 하는 작업에는 사용하지 마세요.

두 명령 모두 `--json` 대신 `--out 새폴더`를 지정하면 별도 승인과 보안 재검사를 거쳐 새 입력 사본을 만듭니다. 사본을 내보내려면 다시 검토하고 승인해야 합니다. [지원하는 수정과 최적화](docs/API.md) · [호출별 사용량을 측정하는 방법](docs/MEASUREMENT.md)

**실행을 확인하려면** 지원하는 SDK 진입점이나 지정된 LangGraph 형식에 `deliver --preview-container`를 사용하세요. RUN에 동의하면 Docker에서 에이전트 코드를 실행합니다. 이미지와 의존성을 받을 때 외부 통신을 사용하며, 코드 실행 단계에서는 네트워크를 끕니다. 성공하면 검사 기록이 포함된 새 계획을 보여 줍니다. 이 계획에 별도로 APPROVE해야 사본을 내보냅니다.

**운영 인계 전에는** 내보낸 사본에 대해 생산자 작업 공간에서 `preflight JOB_ID --require-evidence`로 검사 기록, SDK, 환경, 서명과 키 폐기 목록을 대조할 수 있습니다. 필요한 증거가 빠지면 중단합니다. 통과해도 자동 배포하거나 운영 권한을 부여하지 않습니다.

## 지원 범위

| 입력 | 검사 내용 |
|---|---|
| LangGraph | 지원하는 그래프 구조와 시작점 검사를 확인합니다. 봉인된 노드의 코드는 보존하고 연결 상태를 확인합니다. |
| OpenAI Agents, PydanticAI, Google ADK, CrewAI, SDK 직접 호출 함수 | 지원하는 시작점에 `foundry_entry.py`를 추가합니다. 원본 모듈을 직접 호출하면 이 검사를 건너뜁니다. |
| 지원하는 순수 함수·도구·흐름 | 제한된 표현식을 Foundry가 계산해 `fixtures.json`의 기대값과 비교합니다. |

[입력 안내](docs/INPUTS.md)에서 파일 구성, SDK 버전과 제외 규칙을 확인하세요. 검토 화면에서 제외된 파일을 확인하고 필요한 라이선스 고지는 소스와 함께 보관하세요. 내보내는 사본에는 검토 범위에 들어온 파일만 포함됩니다.

### 출시 후보의 추가 기능

| 목적 | 명령 또는 옵션 | 적용 한계 |
|---|---|---|
| 빈 입력과 긴 출력 거부 | `--reject-blank`, `--output-limit` | 출력 검사는 계산이 끝난 뒤 적용합니다. |
| OpenAI Agents 호출 제한 | `--max-turns`, [`--agent-policy`](docs/API.md#openai-도구-정책) | 지원하는 객체에 적용합니다. 도구 내부의 추가 작업까지 통제하지 않습니다. |
| 내보내기 결과 점검과 사용량 비교 | `preflight`, `compare-usage` | 비용은 동일 입력의 외부 기록이 필요합니다. 답이 달라졌을 때 품질은 별도 평가가 필요합니다. |
| 작업 공간 보존 | `backup`, `restore`, `ledger-check` | 프로그램 종료 후 백업하고 새 폴더에 복원합니다. DB와 체크포인트를 함께 교체하면 로컬 해시로 검출하지 못합니다. |
| Studio 초안 만들기 | `studio-draft` | 제한된 문자열 변환만 지원합니다. 별도 승인과 호환되는 수신기가 필요합니다. |

### 주의할 점

- 정적 검사는 위험한 동작을 놓칠 수 있습니다. 주입 의심 경고는 읽어 볼 위치를 보여 줍니다. 짧고 형식이 맞는 프롬프트 주입은 통과할 수 있습니다.
- 입력 검사는 검토한 시작점에 적용됩니다. 모듈을 불러오는 동안에도 코드가 실행될 수 있습니다. 다른 호출 경로와 체크포인트 재개 권한을 관리하세요.
- 승인은 특정 변경에만 유효합니다. 터미널 입력만으로 승인자의 신원을 증명할 수 없습니다. 선택 사항인 [운영체제 사용자 확인](docs/API.md#이력과-승인-확인)은 기기 접근 권한을 확인합니다.
- **별도 실행 검사는 에이전트 코드를 실행합니다.** 설치형 SDK 검사는 Linux x86_64에 별도 환경이 필요합니다. 내보낸 뒤의 Docker 검사는 `--run-agent-code`를 명시해야 하며 의존성 준비 후 네트워크를 끈 채 실행합니다. 악의적인 프로그램의 안전성이나 실제 모델 답변 품질은 보증하지 않습니다.

## 검증 결과

[GitHub Actions](https://github.com/Aithor-organization/aithor-foundry/actions/runs/49296355555)에서 Windows와 Linux의 설치, GUI 실행, 백업·복원, 재설치와 Windows 앱 빌드를 확인했습니다. 같은 파일을 macOS에서도 직접 설치해 확인했습니다. 터미널 승인과 사본 수신 검증은 macOS와 Linux에서 시험했습니다. [시험 방법](docs/LOCAL_SETUP.md) · [설치 검증 코드](packaging/npm_smoke.py)

로컬 Qwen2.5 0.5B에 고정 질문 목록 3개를 입력한 [중복 제거 예제](docs/MEASUREMENT.md)에서는 호출이 13회에서 7회로, 토큰이 568개에서 305개로 줄었습니다. 세 목록 모두 출력과 순서가 일치했습니다. 이 수치는 해당 예제에서 측정한 값이며 유료 API 요금은 측정하지 않았습니다.

[버전을 고정한 예제 폴더 40개](docs/EXAMPLE_REVIEW_20261214.json) 중 **13개**는 검토 준비, **10개**는 보안 차단, **17개**는 형식 거부였습니다. 이 결과는 해당 표본에서 정적 검사가 받아들인 범위를 보여 줍니다. 40개 모두 에이전트는 실행하지 않았습니다.

## 문서

| 문서 | 내용 |
|---|---|
| [docs/NPM.md](docs/NPM.md) | npm 설치, 백업·복원, 패키지 빌드 |
| [docs/INPUTS.md](docs/INPUTS.md) | 받는 입력 형식, 빼는 파일, 시작점과 의존성 규칙 |
| [docs/API.md](docs/API.md) | Python API, 내보낸 패키지 형식, 화면이 지킬 규칙 |
| [docs/LOCAL_SETUP.md](docs/LOCAL_SETUP.md) | 가상환경, 선택 어댑터, 테스트, 앱·EXE 직접 빌드 |
| [docs/SECURITY_REVIEW.md](docs/SECURITY_REVIEW.md) | 보안 심사가 판정하는 방법 |
| [macOS](platform_candidate_v014/docs/MACOS_QUICKSTART.ko.md) · [Linux](platform_candidate_v014/docs/LINUX_QUICKSTART.ko.md) | 플랫폼별 빠른 시작과 설치 SDK 검사 준비 |
| [Raw Python](platform_candidate_v014/docs/RAW_STATIC_DELIVERY.md) · [도구 프로필](platform_candidate_v014/docs/TOOL_STATIC_DELIVERY.md) · [OpenAI Agents](platform_candidate_v014/docs/OPENAI_STATIC_DELIVERY.md) · [CrewAI Flow](platform_candidate_v014/docs/CREWAI_STATIC_DELIVERY.md) · [LangGraph 봉인 노드](platform_candidate_v014/docs/SEALED_STATIC_DELIVERY.md) | 프로필별 입력 계약과 증명 범위 |

취약점은 [SECURITY.md](SECURITY.md)에 적힌 방법으로 비공개 제보해 주세요. 기여 방법은 [CONTRIBUTING.md](CONTRIBUTING.md)에 있습니다.

## 만든 사람들

[AITHOR](https://github.com/aithor-organization) 팀이 만들고 관리합니다.

<table>
  <tr>
    <td align="center"><a href="https://github.com/cafe8601"><img src="https://github.com/cafe8601.png?size=120" width="80" alt=""><br><sub><b>cafe8601</b></sub></a></td>
    <td align="center"><a href="https://github.com/HIJKM"><img src="https://github.com/HIJKM.png?size=120" width="80" alt=""><br><sub><b>HIJKM</b></sub></a></td>
    <td align="center"><a href="https://github.com/hhyunseoo"><img src="https://github.com/hhyunseoo.png?size=120" width="80" alt=""><br><sub><b>hhyunseoo</b></sub></a></td>
    <td align="center"><a href="https://github.com/yosyus-Yo"><img src="https://github.com/yosyus-Yo.png?size=120" width="80" alt=""><br><sub><b>yosyus-Yo</b></sub></a></td>
  </tr>
</table>

## 라이선스

[Apache License 2.0](LICENSE). Copyright 2026 AITHOR.

저장소에는 [AgentShield](shield_core/README.md)(AITHOR, Apache-2.0)의 정적 검사 모듈과 그것이 가져온
[agent-safe-pipeline](https://github.com/decionis/agent-safe-pipeline)(decionis, Apache-2.0)의 시험 벡터·재검증 설계,
글꼴 [Pretendard](https://github.com/orioncactus/pretendard)와 [JetBrains Mono](https://github.com/JetBrains/JetBrainsMono)(SIL OFL 1.1)가
들어 있습니다. 자세한 고지는 [NOTICE](NOTICE)에 있습니다. 정적 검토에는 에이전트 SDK를 설치할 필요가 없습니다. 별도 실행 검사에서는 해당 SDK를 사용합니다.
"AITHOR" 이름과 로고(`docs/assets/aithor-logo.png`)에 대한 상표권은 이 라이선스로 허락되지 않습니다(Apache 2.0 제6조).

