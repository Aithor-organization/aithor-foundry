<p align="center">
  <img src="docs/assets/aithor-logo.png" alt="AITHOR" width="420">
</p>

<h1 align="center">AITHOR Foundry</h1>

<p align="center">
  <b>에이전트 코드를 한 줄도 실행하지 않고, 위험한 AI 에이전트가 배포되기 전에 막습니다.</b><br>
  <a href="README.md">English</a> · <b>한국어</b>
</p>

<p align="center">
  <img alt="License: Apache-2.0" src="https://img.shields.io/badge/license-Apache--2.0-blue">
  <img alt="Python 3.12+" src="https://img.shields.io/badge/python-3.12%2B-3776AB">
  <img alt="Dependencies: none" src="https://img.shields.io/badge/dependencies-none-brightgreen">
  <img alt="Status: alpha" src="https://img.shields.io/badge/status-alpha-orange">
</p>

---

지금 배포하려는 에이전트가 사용자 입력을 그대로 셸에 넘기고 있다면, 누가 언제 알아챌까요?

```python
def transform(state):
    out = subprocess.run(state["input"], shell=True, capture_output=True, text=True)
```

Foundry는 이 코드를 실행하지 않고 읽기만 해서, 승인 버튼이 생기기도 전에 막습니다.

```console
$ foundry inspect examples/unsafe-shell-agent/input --limit 200
REFUSED: SECURITY_REVIEW_BLOCKING: AgentShield verdict FAIL; CRITICAL subprocess with shell=True (graph.py); HIGH Program start through a shell (graph.py); HIGH Program start without a fixed program name (graph.py)
```

위험이 없는 에이전트에는 입력 앞에 검사 장치를 끼우는 변경을 제안하고, 사람이 그 변경을 **정확한 해시로 승인했을 때만**
안전장치가 들어간 사본을 내보냅니다. 원본 폴더는 바꾸지 않습니다.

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

**목차**: [하는 일](#하는-일) · [빠른 시작](#빠른-시작) · [받는 입력](#받는-입력) · [보장하지 않는 것](#보장하지-않는-것) ·
[검증 결과](#검증-결과) · [명령줄](#명령줄cli) · [문서](#문서) · [라이선스](#라이선스)

## 하는 일

보안 스캐너는 문제를 찾아 알려 주는 데서 끝납니다. Foundry는 그다음, **사람이 무엇을 승인했고 무엇이 나갔는지**까지 맡는
배포 전 승인 관문입니다.

| 위험 | Foundry가 하는 일 |
|---|---|
| 검토하려고 받은 코드가 내 컴퓨터에서 실행된다 | 에이전트 코드를 import하거나 실행하지 않고 텍스트로만 읽습니다. 모델도 부르지 않습니다. 보안 검사도 시간 제한이 있는 별도 프로세스에서 돌립니다 |
| 셸 명령·`eval`·비밀값이 담긴 코드가 그대로 나간다 | [AgentShield](shield_core/README.md) 정적 검사와 Foundry 자체 소스 검사를 함께 돌립니다. 막아야 할 항목이 하나라도 있으면 승인·재검사·내보내기를 모두 거부합니다 |
| 에이전트가 어떤 입력이든 받는다 | 시작 지점에 입력 형식과 길이(선택하면 보이지 않는 문자까지)를 검사하는 장치를 넣는 변경을 제안합니다 |
| 검토한 것과 다른 코드가 나간다 | 승인은 계획의 SHA-256 해시 하나에만 묶입니다. 검토 뒤 원본이나 Foundry가 바뀌면 거부하고, 저장한 사본은 원본 사본에서 처음부터 다시 만들어 비교합니다 |
| 사람 없이 승인된다 | 정확한 `APPROVE <해시>` 줄과, 검토 내용을 보여 줄 때만 발급되는 일회용 토큰이 있어야 승인됩니다. 승인은 검토 뒤 30분 안에, 같은 프로그램이 켜져 있는 동안에만 할 수 있습니다 |
| 받는 쪽이 패키지를 믿을 근거가 없다 | 내보낼 때 따로 기록한 해시 7개로 패키지를 확인하고, 들어 있는 원본 사본에서 안전장치 사본을 다시 만들어 같은지 봅니다. 패키지 코드는 실행하지 않습니다 |

OpenAI Agents 에이전트는 에이전트·도구·넘겨주기·가드레일과 실행 흐름, 그리고 모델이 채우는 도구 입력이 파일·네트워크·SQL·코드
호출에 닿는지를 소스에서 읽어 검토 화면에 보여 줍니다. 모르는 부분은 추정하지 않고 "검사하지 않음"으로 적습니다.
실행에 필요한 외부 패키지는 없습니다. Python 표준 라이브러리와 Tk만 씁니다.

Foundry는 **알파**입니다. 쓰기 전에 [보장하지 않는 것](#보장하지-않는-것)을 꼭 읽어 주세요.

## 빠른 시작

Python 3.12 이상과 Tk가 필요합니다(`python3 -c "import tkinter"`로 확인). macOS는 python.org 설치본이나
`brew install python@3.14 python-tk@3.14`, Linux는 [Linux 빠른 시작](platform_candidate_v014/docs/LINUX_QUICKSTART.ko.md)의
패키지, Windows는 [python.org](https://www.python.org/downloads/windows/) 설치본을 씁니다.

```bash
git clone https://github.com/aithor-organization/aithor-foundry.git
cd aithor-foundry
python3 -m venv .venv && . .venv/bin/activate
pip install -e .
foundry-app                  # 앱 실행
```

Windows PowerShell에서는 `py -3.12 -m venv .venv`, `.venv\Scripts\pip install -e .`, `.venv\Scripts\foundry-app`를 차례로 씁니다.
Foundry는 이 폴더의 보안 검사 규칙과 글꼴을 그대로 읽기 때문에 편집 모드(`-e`)로 설치합니다. pip는 빌드 도구(setuptools)만 받습니다.
작업 공간은 기본으로 `~/FoundryDeliveryCandidate`이며 `--workspace`로 바꿀 수 있습니다. macOS에서는 `/tmp`·`/var`가 심볼릭 링크라
그 아래 경로는 거부되니 홈 아래 경로를 쓰세요.

화면은 영어가 기본입니다. 오른쪽 위 「한국어」 버튼을 누르면 한국어로 바뀌고, 그 선택은 작업 공간에 저장됩니다.
앱에서 입력 폴더로 `examples/langgraph-input-guard/input`을 고르고 「검사」를 누릅니다. 검토 내용을 읽고 확인란을 표시한 뒤
「승인하고 저장」, 마지막으로 「내보내기」를 누르면 안전장치가 들어간 사본이 새 폴더에 생깁니다. 오른쪽 위 「사용법」 버튼에 단계별 설명이 있습니다.

| 단계 | 하는 일 |
|---|---|
| 1. 검사 | 폴더를 읽어 받는 형식인지 확인하고 보안 검사를 돌립니다. 맞지 않거나 막아야 할 코드가 있으면 이유와 고칠 방법을 보여 주고 거부합니다 |
| 2. 승인과 저장 | 보안 검사 결과, 바뀔 코드(diff), 영향을 보여 줍니다. 읽었다고 표시하고 승인하면 화면에 보이는 계획의 해시로만 승인됩니다. 안전장치를 넣은 사본을 원본과 분리해 저장하고 바로 다시 검사합니다 |
| 3. 내보내기 | 안전장치를 넣은 소스, 원본 사본, 계획·검증 기록, 서명하지 않은 실행 정책을 새 폴더에 씁니다 |

## 받는 입력

**LLM·도구를 쓰는 실제 에이전트는 LangGraph, OpenAI Agents, PydanticAI, Google ADK, CrewAI, 그리고 SDK를 직접 부르는
파이썬 함수를 받습니다.** 원래 코드는 고치지 않고 봉인합니다. 봉인은 코드를 실행하지도 바꾸지도 않고 해시로 고정해 그대로 넣는다는 뜻입니다.
LangGraph는 그래프에 검사 노드를 넣고, 나머지는 입력을 검사한 뒤 에이전트를 부르는 `foundry_entry.py` 하나를 더합니다.

에이전트 저장소 폴더를 그대로 넣으면 됩니다. 문서, 테스트·평가 코드, 배포 스크립트, 웹 프런트엔드, 노트북, 캐시, 잠금 파일,
pickle 파일은 읽지 않고 빼며 승인 화면에 목록으로 보여 줍니다. 에이전트 코드가 이름으로 가리키는 그림·데이터 파일은 봉인해 넣고,
뺀 모듈을 import하거나 뺀 스크립트를 가리키면 거부합니다. 실제 `.env`나 값이 든 `.env.example`도 거부합니다.

폴더 안의 Python 파일은 에이전트가 쓰지 않아도 모두 보안 검사를 받습니다. 여러 예제가 함께 든 폴더(예: OpenAI Agents의 `examples/`)는
공용 도우미 파일 하나 때문에 전부 차단될 수 있으니, 그럴 때는 그 에이전트에 필요한 파일만 새 폴더에 넣어 검사하세요.

| 형식 | 필요한 것 |
|---|---|
| SDK 에이전트 (OpenAI Agents·PydanticAI·Google ADK·CrewAI·직접 작성 함수) | `pyproject.toml` + 모듈(하위 폴더 5단계까지) |
| LangGraph 에이전트 | `graph.py`·`langgraph.json`·`pyproject.toml` + 보조 모듈, 또는 `langgraph.json`이 가리키는 `src/<패키지>/graph.py` |
| 순수 형식 (LangGraph·CrewAI Flow·Raw Python·SDK 도구 하나) | 정해진 파일 3~4개. Foundry가 직접 계산해 `fixtures.json`의 기대값과 맞는지 확인 |

형식별 파일 목록, 시작점을 고르는 규칙, 의존성 버전 규칙, 봉인한 코드에서 증명하는 범위는 [받는 입력 자세히](docs/INPUTS.md)에 있습니다.

## 보장하지 않는 것

먼저 이 세 가지를 알아 두세요. 자세한 내용은 아래 항목을 펼쳐 보세요.

- **실행하지 않으므로 동작 품질은 모릅니다.** 에이전트 코드·SDK·모델을 실행하지 않고, 봉인한 노드와 보조 모듈의 내용은 검사하지 않습니다.
- **입력의 형식과 길이만 막습니다.** 짧고 형식이 맞는 프롬프트 주입 문장은 막지 못합니다.
- **안전장치를 거치지 않는 호출 경로가 있습니다.** 신뢰하지 않는 호출자에게는 안전장치가 붙은 시작점의 일반 입력만 허용하세요.

<details>
<summary><b>검사 범위</b></summary>

- 검사·승인·내보내기 중에는 에이전트 코드·SDK·모델을 실행하지 않습니다. 그래서 실제 동작 품질은 판단하지 않습니다
- 봉인한 LLM·도구 노드, 노드가 아닌 함수, `graph.py` 최상단 코드, 보조 모듈의 내용과 동작은 검사하지 않습니다. 승인 화면에 이름과 발견 목록이 나오지만, 키워드 기반 목록이지 안전 판정이 아닙니다
- 실행 중에 만들어지는 SQL과 실행 중에 정해지는 네트워크 주소는 승인 화면에 「승인 필요」로 표시할 뿐 막지 않습니다. 키워드 기반이라 다른 방식으로 만든 것은 놓칠 수 있습니다
- OS 샌드박스, 인증, 악성코드 검사기가 아닙니다. 내보내는 실행 정책은 서명되지 않았고 Foundry가 강제하지 않습니다

</details>

<details>
<summary><b>안전장치 범위</b></summary>

- 입력의 형식과 길이(선택하면 보이지 않는 문자)만 막습니다. 짧고 형식이 맞는 프롬프트 주입 문장은 막지 못합니다. 거부는 `ValueError`로 나옵니다
- 보이지 않는 문자 거부는 가족 이모지처럼 ZWJ(U+200D)로 이은 이모지나 ZWNJ(U+200C)를 쓰는 정상 글도 거부합니다
- 메시지 상태에서는 사람 메시지만 검사합니다. 호출자가 넣은 시스템·AI·도구 메시지는 검사하지 않고, 내용이 블록 목록인 메시지는 거부합니다
- LangGraph: START로 들어오는 입력만 검사합니다. 그래프 입력으로 `Command(goto=...)`를 넘길 수 있는 호출자는 노드를 바로 실행할 수 있고, 체크포인터를 붙인 그래프에서 `update_state(..., as_node="foundry_input_guard")` 뒤에 이어 실행하면 안전장치를 거치지 않습니다. 신뢰하지 않는 호출자에게는 일반 입력만 허용하세요
- SDK 에이전트: `foundry_entry.run`·`run_sync`로 들어오는 첫 입력만 검사합니다. 에이전트 모듈을 직접 import해 부르면 거치지 않고, 도구 인자·handoff·모델 응답도 검사하지 않습니다. `foundry_entry`를 import하면 에이전트 모듈의 최상단 코드가 입력 검사 전에 실행됩니다

</details>

<details>
<summary><b>에이전트 코드를 실행하는 확인 (선택)</b></summary>

- 검토와 분리된 선택 기능입니다. 내보낸 뒤에만 쓸 수 있고, 사용자가 직접 요청해야 시작합니다(앱은 「에이전트 코드를 실행하는 확인」 칸의 버튼, CLI는 `--run-agent-code`). 둘 다 모델은 부르지 않습니다
- 설치 SDK 검사는 Linux x86_64에서만 됩니다
- Docker 격리 실행 확인(`foundry container-check <작업 ID> --run-agent-code`)은 네트워크 없음·읽기 전용·권한 없는 컨테이너 안에서 패키지를 SDK와 함께 불러와, 잘못된 입력이 밖으로 나가기 전에 거부되는지 확인합니다. 패키지 코드가 확인 코드와 같은 프로세스에서 돌기 때문에 일부러 결과를 속이려는 패키지까지 걸러 내지는 못합니다. 모델 답은 확인하지 않고, 의존성은 검사 시점에 PyPI에서 받은 wheel이라 검토한 버전이 아닙니다(받은 wheel의 sha256은 결과에 기록). 격리는 Docker의 것이며 Foundry의 샌드박스가 아닙니다

</details>

## 검증 결과

2026-12-08 공개 저장소 기준 macOS·Python 3.14에서 기본 묶음 413 통과·13 건너뜀, `tests/` 267 통과·62 건너뜀입니다.
건너뛴 시험은 이 저장소에 없는 비공개 입력이 있어야 하는 것이라 통과로 세지 않고, 설치 SDK·Docker 확인 시험은 이 숫자에 들어 있지 않습니다.
시험 실행 방법은 [docs/LOCAL_SETUP.md](docs/LOCAL_SETUP.md)에 있고, 맨 위 두 예시 출력은 `tests/test_readme.py`가 실제 출력과 대조합니다.

각 프레임워크의 공식 예제 폴더를 고치지 않고 `foundry inspect`에 넣은 결과입니다(2026-12-08).

| 예제 저장소 | 폴더 | 검토 후 통과 | 검토 후 보안 차단 | 형식 때문에 거부 |
|---|---:|---:|---:|---:|
| LangChain 공식 템플릿 (react-agent 등) | 4 | 2 | 0 | 2 |
| [Google ADK samples](https://github.com/google/adk-samples) `contrib/python` | 14 | 4 | 9 | 1 |
| [CrewAI examples](https://github.com/crewAIInc/crewAI-examples) `crews`·`flows` | 22 | 8 | 1 | 13 |
| **합계** | 40 | 14 | 10 | 16 |

보안 차단은 사용자 입력이 파일 경로로 들어가는 코드, 비밀값처럼 보이는 문자열, 고정되지 않은 프로그램 실행 같은 것을 찾아 막은 결과입니다.
형식 거부는 검토한 SDK 버전 밖의 의존성, 시작점이 여럿인 프로젝트, `pyproject.toml`이 없는 옛 예제 등이며, 거부 메시지가 고칠 방법을 알려 줍니다.

## 명령줄(CLI)

앱과 같은 엔진과 같은 기본 작업 공간을 써서 작업이 양쪽에 보입니다. 같은 작업 공간은 한 번에 한 프로그램만 열 수 있습니다.

```bash
# 검토만 (승인 없음). 검토 준비되면 종료 코드 0, 거부되면 2 — CI에 넣기 좋습니다
foundry inspect ./my-agent                 # 최대 입력 글자 수는 앱과 같은 1000이 기본, --limit 200처럼 바꿈
foundry inspect ./my-agent --json

# 검토 → 터미널에서 APPROVE 줄 입력 → 저장 → 다시 검사 → 내보내기
foundry deliver ./my-agent --limit 200 --out ./my-agent-guarded

# 승인·저장까지 끝났는데 내보내기가 실패했을 때: 다시 검사하고 내보내기(새 승인 없음)
foundry export <작업 ID> --out ./my-agent-guarded
```

승인 줄은 **대화형 터미널에서** 입력해야 합니다. 파이프나 파일로 넣으면 `APPROVAL_REQUIRES_TERMINAL`로 거부되고 아무것도 쓰지 않습니다(종료 코드 3).
틀린 줄이나 Ctrl-C·Ctrl-D도 거부됩니다. 이 검사는 실수로 승인이 흘러 들어가는 것을 막을 뿐, 사람이 직접 입력했다는 증명은 아닙니다.
가상 터미널을 조작하는 프로그램은 여전히 답할 수 있습니다(데스크톱 앱을 자동 클릭하는 것과 같습니다).

## 문서

| 문서 | 내용 |
|---|---|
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
들어 있습니다. 자세한 고지는 [NOTICE](NOTICE)에 있습니다. LangGraph·CrewAI·OpenAI Agents SDK·PydanticAI·Google ADK는 포함하지도 설치하지도 않고,
그것으로 만든 코드를 읽기만 합니다.
"AITHOR" 이름과 로고(`docs/assets/aithor-logo.png`)에 대한 상표권은 이 라이선스로 허락되지 않습니다(Apache 2.0 제6조).

