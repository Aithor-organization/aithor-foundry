# 받는 입력 자세히

[README로 돌아가기](../README.ko.md) · [English](INPUTS.en.md)

**LLM·도구를 쓰는 실제 에이전트는 LangGraph, OpenAI Agents, PydanticAI, Google ADK, CrewAI, 그리고 SDK를 직접 부르는
파이썬 함수를 받습니다.** 모두 원래 코드를 고치지 않고 봉인합니다. LangGraph는 그래프에 검사 노드를 넣고, 나머지는
입력을 검사한 뒤 에이전트를 부르는 `foundry_entry.py` 하나를 더합니다.

입력 폴더와 ZIP에서 LICENSE, COPYRIGHT, COPYING, NOTICE 등 지원하는 UTF-8 고지는 실행 코드와 분리해 읽고 원문을 original과 source 양쪽에 보존합니다. 아래 문서 제외 규칙보다 고지 보존을 우선합니다. `project.license-files`는 경로 마지막 요소의 단일 단계 패턴을 지원합니다. 선언한 고지가 없거나 일부가 빠지거나 형식이 맞지 않으면 거부합니다.

에이전트 저장소 폴더를 그대로 넣어도 됩니다. `README*`·`*.md`·`docs/`·`.github/`·`.git`·캐시·
가상환경·잠금 파일·`requirements*.txt`·`Dockerfile`·`.env.example`은 읽지 않고 패키지에서 빼며, 승인 화면에 목록으로
보여 줍니다. 테스트·평가 코드(`tests/`·`test/`·`eval/`·`evals/`·`evaluation/` 폴더, `test_*.py`·`*_test.py`·`conftest.py`)와 패키지 안의
`deployment/`·`deploy/` 폴더는 어느 깊이에 있든 뺍니다. 에이전트 코드가 뺀 모듈을 import하면(상대 import·`importlib.import_module`·`__import__` 포함) 거부합니다. 테스트 파일은 폴더와 함께(`tests/conftest.py`) 가리킬 때만 쓰는 것으로 보고, `"conftest.py"`·`*/conftest.py`처럼 테스트를 건너뛰려고 적은 이름은 쓰임으로 보지 않습니다.
pickle(`*.pkl`·`*.pickle`·`*.joblib`)은 불러올 때 코드를 실행하므로 패키지에 넣지 않습니다. 코드가 이름으로 가리키면 거부하고, 아니면
빼고 목록에 적습니다. CrewAI는 `crewai train`이 만든 `trained_agents_data.pkl`을 있으면 읽으므로, 내보낸 crew는 그 학습 데이터 없이 돕니다. 파이썬 에이전트가 실행하지 않는 것(웹 프런트엔드 `*.tsx`·`*.js`, Terraform, 셸 스크립트, 노트북, README용 그림,
`scripts/`·`deployment/`·`infra/` 같은 배포 폴더, 자체 `pyproject.toml`이 있는 하위 프로젝트)도 같은 방식으로 뺍니다.
에이전트 코드가 이름으로 가리키는 그림·PDF·HTML·데이터 파일은 (뺀 폴더 안에 있어도) 빼지 않고 봉인해 그대로 넣고, 스크립트처럼 빼면 동작이 바뀔 수 있는
파일을 가리키면 이유를 알려 주고 거부합니다. 의존성은 버전 범위(`httpx>=0.27`)도 받으며, 승인 화면에 "버전이 고정되지 않은
의존성"으로 따로 보여 줍니다(에이전트 SDK는 Foundry가 검토한 버전을 포함하는 범위여야 함). 실제 `.env`가 있거나, `.env.example`에 키·토큰 값이 들어 있으면 거부합니다(`key_here`·`...`·`<your key>` 같은 자리표시자는 값으로 보지 않음).
`.py` 파일은 BOM이나 `# coding:` 선언이 없는 UTF-8이어야 하고, 폼 피드·세로 탭·유니코드 줄 구분자를 쓰면 안 됩니다.
이런 문자가 있으면 파이썬이 Foundry가 검사한 것과 다른 줄이나 코드를 읽을 수 있기 때문입니다.

| 형식 | 파일 | 코드 모양 |
|---|---|---|
| **LangGraph 에이전트 (LLM·도구 노드)** | `graph.py`, `langgraph.json`, `pyproject.toml`, `fixtures.json`(선택) + 보조 모듈 최대 40개(하위 폴더 패키지 3단계까지, 프롬프트 등 텍스트 파일 포함) | LLM·도구 노드는 **봉인**(검사하지 않음, 원래 코드 그대로). 상태는 `input: str` 또는 메시지 목록(`MessagesState`, `add_messages`). `compile(checkpointer=...)` 같은 옵션 가능 |
| **LangGraph 템플릿 구조 (`src/<패키지>/graph.py`)** | `langgraph.json`(그래프 위치), `pyproject.toml` + 모듈 최대 100개 | 모든 파일 **봉인**. `langgraph.json`이 가리키는 컴파일된 그래프가 시작점. 상태에 `messages`가 있으면 텍스트 하나, `str` 필드뿐이면 이름 붙은 입력. `context_schema`는 기본값으로 채움. LangGraph 서버가 넣어 주는 store(`runtime.store`·`get_store()`)를 읽는데 `compile(store=...)`가 없으면 거부 |
| **SDK 에이전트 (OpenAI Agents·PydanticAI·Google ADK·CrewAI·직접 작성 함수)** | `pyproject.toml` + 모듈 최대 100개(`src/` 레이아웃, 하위 폴더 5단계, YAML·Markdown 등 텍스트 파일과 코드가 가리키는 그림·PDF 포함), `fixtures.json`(선택) | 모든 파일 **봉인**. 시작점은 최상위 에이전트 객체(`Agent(...)`, ADK `root_agent`, `Crew`, `@CrewBase`) 또는 인자 하나 함수(`def run(question: str)`, `def agent(state)`). 후보가 여럿이면 앱에서 고르거나 `--entry 모듈:이름`. CrewAI는 `{topic}` 같은 자리표시자를 입력 키로 받음. 같은 폴더의 Flow가 돌리는 crew는 그 Flow의 한 단계라 자동으로 고르지 않음(`--entry`로 직접 지정하면 그 crew만 보냄) |
| LangGraph 순수 그래프 | `graph.py`, `langgraph.json`, `pyproject.toml`, `fixtures.json` | `transform` 노드 하나, 순수 식 |
| CrewAI Flow | `flow.py`, `sdk_admission.py`, `pyproject.toml`, `fixtures.json` | `@start` 하나, 순수 식; `crewai==1.15.30` |
| Raw Python | `agent.py`, `pyproject.toml`, `fixtures.json` | 순수 `agent(state)` 함수, 의존성 없음 |
| OpenAI Agents 도구 | `tool.py`, `pyproject.toml`, `fixtures.json` | `function_tool(transform, ...)` 하나(데코레이터 아님); `openai-agents==0.23.1` |
| PydanticAI 도구 | `tool.py`, `pyproject.toml`, `fixtures.json` | `FunctionToolset` 도구 하나; `pydantic-ai-slim==2.64.0` |
| Google ADK 도구 | `tool.py`, `pyproject.toml`, `fixtures.json` | `FunctionTool` 하나; `google-adk==2.13.0` |

`pyproject.toml`의 `[build-system]`·`[tool.*]`·설명 항목과 `langgraph.json`의 그래프 이름·`env`는 그대로 두고 받습니다.
`langgraph>=1.2,<2`처럼 검토한 버전(1.2.14)을 포함하는 범위도 받으며, 이렇게 다르게 읽은 내용은 승인 화면에 적힙니다.
원래 파일은 바이트 그대로 내보냅니다. 다른 의존성은 `이름==버전`으로 정확히 고정해야 합니다.

"순수 식"은 고정 문자열, `state["input"]`, `+`, 인자 없는 `upper()`/`lower()`만 쓰는 반환식입니다.
순수 형식은 Foundry가 직접 계산해 `fixtures.json`의 기대값과 같은지 확인합니다.
LLM·도구 노드가 있는 LangGraph는 출력을 예측할 수 없으므로, 원래 코드가 바이트 그대로이고
바뀐 것은 안전장치와 시작 연결뿐이라는 것만 증명합니다. 자세한 규칙:
[봉인 노드](../platform_candidate_v014/docs/SEALED_STATIC_DELIVERY.md) ·
[도구](../platform_candidate_v014/docs/TOOL_STATIC_DELIVERY.md) ·
[OpenAI](../platform_candidate_v014/docs/OPENAI_STATIC_DELIVERY.md) ·
[CrewAI](../platform_candidate_v014/docs/CREWAI_STATIC_DELIVERY.md) ·
[Raw Python](../platform_candidate_v014/docs/RAW_STATIC_DELIVERY.md) ·
[SDK 에이전트](../platform_candidate_v014/docs/SDK_ENTRY_STATIC_DELIVERY.md)
