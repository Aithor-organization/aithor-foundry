# Foundry API

Foundry 앱에는 HTTP API가 없습니다. 데스크톱 앱, 명령줄, 다른 프로그램이 모두 같은 Python 객체
`platform_candidate_v014.engine.Engine`을 호출합니다. 이 문서는 그 객체와 명령줄, 그리고 내보낸 A 패키지의
형식을 설명합니다. 화면을 새로 만들거나 바꾼다면 「화면이 반드시 지킬 것」부터 보세요.

Python 3.12 이상이 필요합니다. 표준 라이브러리만 씁니다. `pip install -e .`로 편집 설치하거나 **저장소 루트에서** 실행하거나
저장소 루트를 `PYTHONPATH`에 넣어야 `platform_candidate_v014`를 import할 수 있습니다.

## 한 번에 보기

```python
from pathlib import Path
from platform_candidate_v014.engine import Engine

engine = Engine(Path.home() / 'FoundryDeliveryCandidate')    # 작업공간(심볼릭 링크 없는 실제 경로)
try:
    row = engine.prepare(Path('examples/langgraph-input-guard/input'), 20)   # 검사 → REVIEW_REQUIRED
    review = engine.review(row['id'])                                        # 사람이 읽을 검토 내용 전부와 토큰
    for part in review['sections']: print(part['title'], part['text'], sep='\n')
    line = input('승인하려면 APPROVE <Plan hash>: ')                          # 사람이 승인하는 자리
    engine.approve(row['id'], line, review['token'])                         # 정확한 승인 줄 + 검토 토큰
    report = engine.save(row['id'])                                          # 후보 저장과 재검사 → READY_STATIC_EXPORT
    result = engine.export(row['id'], Path('guarded-agent'))                  # A 패키지 → EXPORTED
finally:
    engine.close()
```

`approve`에 넘기는 줄은 사람이 계획을 보고 승인한 결과여야 합니다. 코드가 직접 만들어 넣으면
검토 없이 승인한 것과 같습니다. Foundry는 검토 내용을 받아 간 적이 없는 계획의 승인을 거부하고(`REVIEW_TOKEN_REQUIRED`),
승인을 그 계획 하나에 묶을 뿐, 사람이 승인했는지는 증명하지
않습니다(`approve`가 기록하는 것은 프로세스 신원입니다). 데스크톱 앱은 확인란을 표시하는 순간 화면에 보이는 계획의
해시를 담고, 「승인하고 저장」을 누르면 그 해시로 이 줄을 만들어 넘깁니다. 명령줄 `deliver`는 파이프·파일 입력을 거부해 실수로 승인이
흘러 들어가는 것을 막지만, 가상 터미널을 조작하는 프로그램까지 막지는 못합니다.

## 화면이 반드시 지킬 것

화면은 얼마든지 바꾸거나 새로 만들어도 됩니다. 단, 아래 규칙은 어느 화면이든 같습니다. 순서는 하나입니다.

```
prepare → review(전부 보여 줌) → 사람이 확인 표시 → approve(줄, 토큰) → save → 사람이 폴더 확인 → export
```

각 규칙을 누가 지키게 하는지가 다릅니다. **엔진**은 어기면 거부하므로 화면이 어길 수 없습니다. **계약 시험**은 어긴 화면을
찾아냅니다. **화면의 의무**는 엔진도 시험도 다 증명할 수 없어, 만드는 사람이 지켜야 합니다.

| 규칙 | 지키게 하는 것 |
|---|---|
| 검토 내용을 받아 간 계획만 승인할 수 있다. 토큰은 한 번만, 그 계획에만, 그 프로세스에서만 통한다 | 엔진: `REVIEW_TOKEN_REQUIRED` |
| 승인 줄은 `APPROVE <plan_hash>`와 정확히 같아야 한다 | 엔진: `EXACT_CONFIRMATION_REQUIRED` |
| 30분이 지났거나 원본·Foundry가 바뀐 계획은 승인할 수 없다 | 엔진: `APPROVAL_STATE_OR_EXPIRY`, `ORIGINAL_CHANGED`, `PRODUCT_REVISION_CHANGED` |
| 보안 심사가 막은 계획은 승인할 수 없다 | 엔진: `SECURITY_REVIEW_BLOCKING` |
| 승인 없이 저장하거나, 재검사 없이 내보낼 수 없다. 승인은 프로세스가 끝나면 사라진다 | 엔진: `APPROVAL_UNAVAILABLE_OR_EXPIRED`, `EXPORT_RECHECK_REQUIRED` |
| `review`의 `sections`를 **전부, 순서대로, 자르지 않고** 승인 전에 보여 준다. `warning` 항목은 접지 않는다 | 계약 시험 |
| 확인 표시는 꺼진 채로 시작하고 사람만 켠다. 다른 계획이 화면에 오면 꺼진다 | 계약 시험 |
| 확인 표시 없이는 승인 버튼이 눌리지 않는다 | 계약 시험 |
| 승인에는 **화면에 보이던** `review`의 `plan_hash`와 `token`을 쓴다. 누르는 순간 다시 받아 오지 않는다 | 계약 시험 |
| `review`의 `actions`에 없는 호출은 내놓지 않는다. 상태표를 따로 만들지 않는다 | 계약 시험 |
| 내보내기는 사람이 눌렀을 때만 한다. 폴더를 제안할 수는 있지만 미리 만들지 않는다 | 계약 시험 |
| 거부는 엔진이 준 코드 그대로 보여 준다 | 계약 시험 |
| 시간이 지나거나 화면이 열려 있다는 이유로 확인 표시를 켜거나 승인하지 않는다 | 화면의 의무 |
| 사람이 실제로 읽을 수 있는 글자 크기·대비·스크롤로 보여 준다 | 화면의 의무 |
| `token`과 승인 줄을 파일·주소·로그에 남기거나 다른 프로세스에 넘기지 않는다 | 화면의 의무 |
| 엔진을 다른 프로세스나 네트워크에 노출하지 않는다. 노출하려면 로그인·권한·CSRF 방어를 그 계층이 책임진다 | 화면의 의무 |

사람이 정말 읽었는지는 어떤 프로그램도 증명하지 못합니다. `review`를 부르고 바로 `approve`를 부르는 코드는 엔진이 막지
못합니다. 그런 화면은 이 계약을 어긴 것입니다.

### 새 화면을 시험하는 법

공용 시험은 `platform_candidate_v014/frontend_contract.py`의 `FrontEndContract`입니다. 화면을 사람처럼 다루는 드라이버 하나를
쓰고 시험 클래스에서 물려받으면 위의 「계약 시험」 규칙이 모두 돌아갑니다. 드라이버가 갖출 메서드는 그 파일 첫머리에 있고,
`ReferenceScreen`은 창 없이 계약을 지키는 가장 작은 예입니다.

```python
class MyScreen(FrontEndContract, unittest.TestCase):
    def open_screen(self, workspace): return MyDriver(workspace)
```

데스크톱 앱과 명령줄은 `platform_candidate_v014/tests_frontend_contract.py`에서 같은 규칙으로 시험합니다. 같은 파일이 규칙마다 일부러
어긴 화면을 만들어 시험이 잡아내는지도 확인합니다.

```bash
python -m unittest platform_candidate_v014.tests_frontend_contract
```

`desktop.py`와 `review_view.py`는 생성기 리비전에 들어갑니다. 둘 중 하나라도 바뀌면 진행 중이던 작업은
`PRODUCT_REVISION_CHANGED`로 거부되므로 다시 검사해야 합니다. 새로 만든 화면 파일은 리비전에 들어가지 않습니다.

## 오류

거부는 `platform_candidate_v014.dependencies.Blocked` 예외입니다. 대부분은 메시지가 대문자 코드로 시작하고,
안내 문구가 있으면 그 뒤에 붙습니다(예: `FIXTURE_EXCEEDS_LIMIT: ...`, `INPUT_LIMIT_INVALID — INPUT_GUIDANCE: ...`).
구분자가 하나로 정해져 있지 않으니 맨 앞의 `[A-Z0-9_]+`를 코드로 읽으면 됩니다.

예외: 파일을 읽는 단계의 안전 검사는 코드 없이 영어 문장만 냅니다. `symlink/reparse point`(경로에 링크),
`sensitive/internal path`(`.env`, `.git` 같은 파일), `nonregular/hardlink/oversize file`, `invalid path` 등입니다.
코드를 못 찾으면 메시지 전체를 그대로 보여 주세요.

`Blocked`가 아닌 예외(`OSError`, `sqlite3.Error` 등)는 디스크·권한 같은 환경 문제입니다.

### `Engine`의 거부 코드

| 코드 | 뜻 |
|---|---|
| `LEDGER_INTEGRITY_BROKEN` | 승인·거절·복구·내보내기·SDK 이력의 해시 또는 마지막 행 불일치 |
| `HUMAN_PRESENCE_`, `HUMAN_PRESENCE_INVALID` | 운영체제 사용자 확인 거부·미지원 또는 잘못된 응답 |
| `INPUT_NOT_FOUND`, `INPUT_UNREADABLE` | 입력 폴더·ZIP이 없거나 읽을 수 없음 |
| `INPUT_LIMIT_INVALID`, `INPUT_RULES_OPTION_INVALID` | `limit`이 1–10000의 정수가 아님, `reject_invisible`이 참·거짓이 아님 |
| `EXPORT_INVENTORY_BUDGET_EXCEEDED` | 양쪽 트리와 증거를 합친 파일 수나 크기가 수신 한도 초과 |
| `SDK_ENTRY_OPTION_INVALID` | `entry`가 문자열이 아님 |
| `FIXTURE_EXCEEDS_LIMIT`, `FIXTURE_REJECTED_BY_INPUT_RULES`, `INPUT_RULES_UNSUPPORTED_FOR_PROFILE` | 예제 입력이 글자 수나 문자 규칙에 어긋남, 이 형식은 문자 규칙을 지원하지 않음 |
| `WORK_ROOT_OVERLAP`, `ORIGINAL_SOURCE_OVERLAP` | 경로가 작업공간이나 어떤 작업의 원본과 겹침 |
| `EXACT_CONFIRMATION_REQUIRED`, `APPROVAL_STATE_OR_EXPIRY`, `APPROVAL_UNAVAILABLE_OR_EXPIRED` | 승인 줄이 다름, 검토 상태가 아니거나 만료, 이 프로세스에 유효한 승인이 없음 |
| `REVIEW_TOKEN_REQUIRED` | 이 계획의 검토 내용을 받아 간 적이 없거나, 토큰이 틀리거나 이미 쓰임 |
| `SECURITY_REVIEW_BLOCKING` | 보안 심사가 막음 |
| `ORIGINAL_CHANGED`, `PRODUCT_REVISION_CHANGED` | 검토 뒤 원본이나 Foundry가 바뀜. 다시 검사 |
| `PLAN_OR_EVIDENCE_CHANGED`, `BINDING_CHANGED`, `STAGING_CHANGED`, `CANDIDATE_CHANGED_DURING_RECHECK`, `EXPORT_BYTES_CHANGED`, `LEGACY_PROJECTION_FIXTURE_MISMATCH` | 작업공간의 파일이 Foundry가 만든 것과 다르거나 서로 맞지 않음 |
| `STATE_CONFLICT` | 지금 상태에서 부를 수 없는 호출(아래 표) |
| `EXPORT_RECHECK_REQUIRED`, `REPORT_UNAVAILABLE_OR_CHANGED` | 재검사를 통과한 상태가 아님, 재검사 결과가 없거나 바뀜 |
| `EXPORT_DESTINATION_EXISTS`, `EXPORT_PARENT_MISSING`, `EXPORT_PARENT_NOT_WRITABLE` | 내보낼 폴더를 쓸 수 없음 |
| `B_UNAVAILABLE`, `A_UNAVAILABLE_FOR_CLOSED_JSON_B_PROFILE` | 이 입력은 그 형식으로 내보낼 수 없음 |
| `SDK_CHECK_UNSUPPORTED_PROFILE`, `SDK_CHECK_A_PACKAGE_ONLY`, `SDK_CHECK_NEEDS_EXPORTED_A_PACKAGE`, `SDK_CHECK_UNAVAILABLE_EXPORT_PINS_UNRECORDED`, `SDK_ENVIRONMENT_NOT_CHOSEN` | 설치 SDK 검사를 시작할 수 없음 |
| `CODE_EXECUTION_NOT_REQUESTED` | CLI `container-check`에 `--run-agent-code`가 없어 에이전트 코드를 실행하지 않음 |
| `EXACT_RUN_CONFIRMATION_REQUIRED`, `PREVIEW_REQUIRES_SECURITY_REVIEW` | 별도 실행 동의가 다르거나 원본·후보의 보안 심사를 통과하지 못함 |
| `PREVIEW_FAILED`, `CONTAINER_UNAVAILABLE` | 승인 전 검사 실패 또는 Docker 사용 불가 |
| `ALREADY_PREVIEWED`, `PREVIEW_EVIDENCE_CHANGED` | 같은 계획의 재실행 또는 검사 기록 변경 |
| `CONTAINER_CHECK_SEALED_SDK_ONLY`, `CONTAINER_CHECK_PACKAGE_CHANGED` | 격리 실행 확인을 시작할 수 없음 (봉인 SDK 에이전트가 아님, 내보낸 패키지가 바뀜). 결과에는 `CONTAINER_UNAVAILABLE`(Docker 없음)·`CONTAINER_CHECK_DEPENDENCY_UNSUPPORTED`(일반 요구사항이 아닌 의존성)·`CONTAINER_CHECK_ROOT_USER`(root로 실행)·`CONTAINER_PREPARE_FAILED`·`CONTAINER_CHECK_TIMED_OUT`·`CONTAINER_CHECK_OUTPUT_TOO_LARGE`·`CONTAINER_CHECK_CANCELLED`도 `REJECTED`로 남음 |
| `SDK_RESULT_FOLDER_MISSING`, `SDK_RESULT_NOT_FOUND`, `SDK_RESULT_AMBIGUOUS`, `SDK_RESULT_MALFORMED`, `SDK_RESULT_CONTRADICTORY`, `SDK_RESULT_FOR_OTHER_PACKAGE` | 연결하려는 SDK 검사 결과를 받을 수 없음 |
| `INVALID_JOB_ID`, `JOB_NOT_FOUND` | 작업 ID가 아니거나 없음 |
| `WORKSPACE_BUSY_OR_OWNER_UNKNOWN`, `WORKSPACE_OWNER_CHANGED` | 다른 프로세스가 작업공간을 쓰는 중, 사용 중 소유 기록이 바뀜 |

입력 형식이 맞지 않을 때의 코드(`PROFILE_FILES_UNSUPPORTED` 등)와 Linux 작업공간 잠금의 세부 코드는 이 표에 없습니다.

## 작업 상태

`prepare`가 작업(job)을 만들고, 이후 호출이 상태를 옮깁니다. 상태는 작업공간의 `platform-ledger.sqlite`에 남습니다.
아래 표는 엔진의 `CALLS`와 같고, 지금 이 작업에 실제로 되는 호출은 `actions(job)`이 알려 줍니다.

| 상태 | 뜻 | 다음 호출 |
|---|---|---|
| `REVIEW_REQUIRED` | 계획이 준비됨 | `approve`, `reject` |
| `APPROVED` | 이 프로세스에서 승인됨 | `apply`, `reject` |
| `REJECTED` | 거부됨. 끝 | — |
| `SAVED_PENDING_RECHECK` | 후보 폴더 저장됨 | `verify`, `recover` |
| `READY_STATIC_EXPORT` | 재검사 통과 | `export`, `verify`(다시), `recover` |
| `RECHECK_FAILED` | 재검사 실패 | `verify`(다시), `recover` |
| `EXPORTED` | A 패키지 내보냄 | `verify`(다시), `recover` |
| `UNKNOWN_RECOVERY_REQUIRED` | 후보 저장 또는 내보내기가 실패했거나 도중에 중단됨 | `recover` |
| `RECOVERED_CANDIDATE_QUARANTINED` | 복구됨, 모든 이동이 기록됨. 끝 | — |
| `RECOVERED_UNCONFIRMED` | 복구했지만 기록으로 다 확인되지 않음. 끝 | — |
| `RECOVERY_FAILED` | 복구 실패 | `recover` |

`APPLYING`, `VERIFYING`, `EXPORTING`, `RECOVERING`은 호출 중에만 보입니다. 그 도중에 프로세스가 끝나면 다음
`Engine` 생성 때 `UNKNOWN_RECOVERY_REQUIRED`로 바뀌고, 어느 상태에서 끊겼는지가 복구 기록에 남습니다.

`get`·`list`가 돌려주는 `state`는 복구 기록까지 반영한 **현재 상태**이고, 저장된 값은 `ledger_state`에 따로 있습니다.
둘은 복구 결과를 확인할 수 없을 때 다를 수 있습니다. 프로그램은 `state`를 보면 됩니다.

## Engine

### `Engine(root)`

작업공간을 엽니다. 폴더가 없으면 만들지만, 그 **상위 폴더는 있어야** 합니다. 한 작업공간은 한 프로세스만 엽니다. 다른 프로세스가 쓰고 있으면
`WORKSPACE_BUSY_OR_OWNER_UNKNOWN`입니다. 경로에 심볼릭 링크가 있으면 거부됩니다(macOS의 `/tmp`, `/var`도 링크입니다).
다 쓰면 `close()`를 부릅니다.
한 `Engine` 객체는 한 번에 한 스레드에서만 부르세요. 데스크톱 앱은 긴 호출을 다른 스레드에서 돌리는 동안 화면 쪽에서 엔진을 부르지 않습니다.

### `prepare(source, limit=1000, cancel=None, reject_invisible=False, entry=None, reject_blank=False, output_limit=None, max_turns=None, agent_policy=None, check_env=False) -> row`

에이전트 폴더를 읽어 받는 입력 형식(README 「받는 입력」) 중 하나에 맞는지 검사하고, 안전장치 변경 계획을 만듭니다.
에이전트 코드를 import하거나 실행하지 않습니다. 원본 폴더에는 쓰지 않습니다. 원본 폴더가 작업공간과 겹치면
`WORK_ROOT_OVERLAP`입니다.

- `limit`: 안전장치가 받을 최대 입력 글자 수(1–10000)
- `agent_policy`는 아래의 OpenAI 도구 정책 객체입니다. 기본값 None이면 기존 진입점을 그대로 생성합니다.
- `max_turns`는 OpenAI Agents 객체의 Runner 호출에만 적용하는 선택 항목입니다. 정수 1~10을 지정합니다. 기본값 None이면 인수를 추가하지 않습니다.
- `output_limit`은 반환 필드별 최대 글자 수입니다. 기본값 None은 출력 검사를 추가하지 않습니다.
- `reject_blank`는 빈 문자열과 공백만 있는 문자열을 거부한다. 통과하는 값은 변경하지 않는다. 기존 예제와 충돌하면 계획을 거부한다.
- `reject_invisible`: 보이지 않는 문자와 제어 문자도 거부할지
- `entry`: SDK 에이전트 폴더에서 Foundry가 시작점을 하나로 정하지 못할 때 `모듈:이름`(예: `my_agent.agent:root_agent`). 계획에 들어가 승인 대상이 됩니다
- `cancel`: 호출 중 확인하는 `threading.Event`. 설정되면 `Cancelled`(`Blocked`의 하위 클래스)

돌려주는 `row`의 주요 키:

| 키 | 내용 |
|---|---|
| `id` | 작업 ID(16진수 32자) |
| `state` | `REVIEW_REQUIRED` |
| `plan_hash` | 계획의 SHA-256. 승인 줄에 들어감 |
| `payload` | 계획 전체. `profile`, `limit`, `diff`, `impact`(`changed`, `preserved`, 봉인 프로필은 검사하지 않은 부분 `sealed_not_inspected`와 그 발견 목록 `sealed_findings`), `checks`, `expires` |
| `payload['checks']['security_review']` | 보안 심사. 아래 「보안 심사」 |

계획은 30분 뒤 만료됩니다. 컴퓨터 시계를 뒤로 돌려도 늘어나지 않습니다. 형식에 맞지 않으면 거부 코드와 함께 `Blocked`입니다.

### 보안 심사

`prepare`는 AgentShield 정적 검사와 Foundry 자체 소스 검사(`foundry/source_check.py`)를 한 별도 프로세스에서 실행하고,
결과를 `payload['checks']['security_review']`에 담습니다. 계획의 일부라서 승인이 이 내용까지 덮습니다.
`verify`는 후보에 같은 검사를 다시 하고 `report['security_review']`에 담습니다.

| 키 | 내용 |
|---|---|
| `schema` | `foundry-security-review/2` |
| `status` | `REVIEWED`, `BLOCKED`(승인·내보내기 불가), `NOT_RUN`(AgentShield가 없음. 소스 검사도 하지 않음) |
| `reasons` | `BLOCKED`인 이유. 검사를 끝내지 못한 경우도 포함 |
| `findings` | 발견 목록. 각 항목의 `disposition`은 `BLOCKING`, `NEEDS_APPROVAL`, `OPEN`, `DELEGATED_TO_STUDIO`, `ADDRESSED_BY_PACKAGE`, `ADDRESSED_BY_CANDIDATE` 중 하나. 소스 검사의 발견은 `category`가 `FOUNDRY_SOURCE_CHECK`이고 항상 `BLOCKING` |
| `counts`, `severity_counts` | 처분별·심각도별 개수 |
| `shield_version`, `table_reviewed_for` | 실행한 AgentShield 버전과, 처분 표가 검토된 버전 |

`status`가 `BLOCKED`여도 `prepare`는 계획을 돌려주므로 이유를 볼 수 있습니다. 대신 `approve`·`verify`가 `SECURITY_REVIEW_BLOCKING`으로
거부합니다. 소스 검사 기록이 없거나 깨졌으면 계획을 만들지 않고 `SECURITY_REVIEW_SOURCE_CHECK_MALFORMED`로
거부합니다. 처분 규칙은 [보안 심사 문서](SECURITY_REVIEW.md)에 있습니다.

### `review(job, language='ko', expert=False) -> dict`

사람이 봐야 할 것 전부와 지금 할 수 있는 일을 한 번에 돌려줍니다. 아무것도 바꾸지 않습니다(토큰 발급만 이 프로세스의 메모리에 남습니다).
`language`는 `'ko'` 또는 `'en'`이고, `expert`는 계획과 영향을 원문 JSON으로 더 보여 줍니다.

| 키 | 내용 |
|---|---|
| `job`, `state`, `plan_hash`, `profile` | 작업 ID, 현재 상태, 계획 해시, 입력 형식 |
| `sections` | 보여 줄 글의 목록. 각 항목은 `kind`(종류), `title`(없으면 빈 문자열), `text`, `warning`(접으면 안 되는지). 숨은 문자와 제어 문자는 이미 `\u202e`처럼 눈에 보이게 바뀌어 있습니다 |
| `stopped` | 다시 검사해야만 하는 작업이면 그 이유의 거부 코드(`SECURITY_REVIEW_BLOCKING`, `APPROVAL_STATE_OR_EXPIRY` 등), 아니면 `None` |
| `mode` | 이 입력이 낼 수 있는 패키지, `A` 또는 `B` |
| `actions` | 엔진이 지금 받는 호출. `actions(job)`과 같음 |
| `next` | 작업을 다음으로 옮기는 호출. `'prepare'`는 다시 검사해야 한다는 뜻, `None`은 끝 |
| `preview_available` | 현재 계획에 별도 동의로 Docker 검사를 요청할 수 있는지 표시합니다. Docker 가용성은 실행 시 확인합니다. |
| `token` | `approve`에 넘길 값. 지금 승인할 수 없는 계획이면 `None` |

같은 계획을 다시 부르면 쓰기 전까지 같은 토큰을 돌려주므로, 언어를 바꿔 다시 그려도 됩니다.

`sections`의 `kind`는 나오는 순서대로 `recovery_warning`, `sealed`, `security_review`, `diagnostics`, `limit`, `input_rules`, `diff`, `impact`, `plan`, `package`,
`signature`, `sdk`, `recovery_record`, `export_record`, `b_limits`, `scope`, `expert_plan`이며, 해당할 때만 나옵니다. 화면은 `kind`를 골라 보여 주지
말고 온 것을 모두 보여 주세요. 글을 한 덩어리로 쓰는 화면은 `review_view.plain(review)`를 쓰면 됩니다.

### `actions(job) -> list`

엔진이 지금 받는 호출 이름입니다. 작업 상태, Foundry 버전, 보안 심사, 30분 제한, 이 프로세스의 승인을 모두 본 결과입니다.
여기 있어도 호출 자체의 검사(원본 변경 등)에서 거부될 수 있습니다.

### `preview_container(job, confirmation, review_token, cancel=None) -> row`

지원하는 SDK 진입점과 기본 LangGraph 예제 형식에서 사용합니다. 정적 검토를 전부 보여 준 뒤 `RUN <계획 해시>`와 해당 검토 토큰을 받으세요.
다운로드 단계에서 이미지와 의존성 이름이 외부로 나갈 수 있습니다. 의존성 설치와 후보 실행은 네트워크 없는 별도 컨테이너에서 진행합니다.
실행을 시작하면 이전 계획은 거절 처리됩니다. 실패하면 새로 검사해야 합니다. 성공하면 결과와 의존성 목록의 해시를 포함한 새 작업을 반환합니다.
새 작업의 검토 내용을 다시 보여 주고 별도의 승인 줄과 토큰을 받으세요. 실행 동의는 수정이나 배포를 허가하지 않습니다.

### `approve(job, confirmation, review_token=None)`

`confirmation`이 정확히 `'APPROVE ' + plan_hash`이어야 합니다. 아니면 `EXACT_CONFIRMATION_REQUIRED`입니다.
`review_token`은 같은 `Engine` 객체의 `review(job)['token']`이어야 합니다. 없거나 틀리면 `REVIEW_TOKEN_REQUIRED`이고, 확인한 토큰은
맞든 틀리든 없어지므로 검토 내용을 다시 보여 주고 새로 받아야 합니다. 승인 줄이 틀렸을 때는 토큰이 그대로입니다.
검토 상태가 아니거나 30분이 지났으면 `APPROVAL_STATE_OR_EXPIRY`, 보안 심사가 막혔으면 `SECURITY_REVIEW_BLOCKING`입니다.
승인은 **이 `Engine` 객체의 메모리에만** 남습니다. 프로세스를 다시 시작하면 승인이 사라지고, 다시 검사부터 해야 합니다.
원본 폴더나 Foundry 코드가 검사 뒤에 바뀌었으면 `ORIGINAL_CHANGED`, `PRODUCT_REVISION_CHANGED`입니다.

### `reject(job)`

`REVIEW_REQUIRED`나 `APPROVED`인 계획을 거부합니다. 승인은 지워집니다.

### `apply(job, cancel=None) -> row`

승인된 계획대로 후보 폴더를 작업공간 안에 만듭니다. 승인이 없거나 만료됐으면
`APPROVAL_UNAVAILABLE_OR_EXPIRED`입니다.

### `verify(job, cancel=None) -> report`

후보를 처음부터 다시 검사합니다. 후보 파일을 믿지 않고, 원본 사본에서 기대 결과를 다시 만들어 비교합니다.
`report['status']`가 `PASS_STATIC_DELIVERY`면 통과입니다. 실패하면 `RECHECK_FAILED` 상태가 되고 `Blocked`가 납니다.
후보의 보안 심사가 막혀도 실패합니다(`SECURITY_REVIEW_BLOCKING`).

### `save(job, cancel=None) -> report`

`apply`와 `verify`를 이어서 부릅니다. 각 호출의 검사는 그대로입니다. 중간에 멈추면 작업은 그 단계의 상태에 있습니다.

### `propose_destination(job, parent=None) -> str`

`export_destination`이 받아들이는 새 폴더 경로를 제안합니다. `parent`를 주면 그 안, 아니면 원본 옆, 안 되면 홈 폴더입니다.
만들 수 있는 곳이 없으면 빈 문자열입니다. 폴더를 만들지 않습니다.

### `export(job, destination, mode='A', cancel=None) -> dict`

A 패키지를 `destination`에 씁니다. 이 폴더는 Foundry가 새로 만들며, 쓰기 전에 다음을 거부합니다.
거부되면 아무것도 쓰지 않고 작업 상태도 그대로입니다.

- 폴더가 이미 있음: `EXPORT_DESTINATION_EXISTS`
- 상위 폴더가 없음: `EXPORT_PARENT_MISSING`
- 상위 폴더에 쓸 권한이 없음: `EXPORT_PARENT_NOT_WRITABLE`
- 작업공간 안이거나 작업공간을 포함함: `WORK_ROOT_OVERLAP`
- 어떤 작업의 원본 폴더와 겹침: `ORIGINAL_SOURCE_OVERLAP`

재검사를 통과한 상태(`READY_STATIC_EXPORT`)가 아니면 `EXPORT_RECHECK_REQUIRED`, 재검사를 한 번도 하지 않았으면
`REPORT_UNAVAILABLE_OR_CHANGED`입니다. `export_destination(destination)`은 위 다섯 가지만 미리 확인하고 아무것도 쓰지 않습니다. 이미 내보낸 작업을
다른 곳에 다시 내보내려면 `verify`를 먼저 다시 부릅니다.

| 키 | 내용 |
|---|---|
| `path` | 패키지 폴더 |
| `tree_sha256` | 패키지 전체의 해시 |
| `runtime_policy_sha256` | 실행 정책 파일의 해시 |
| `signature_status` | `PENDING_ORG_SIGNATURE` |
| `release_status` | `NOT_RELEASABLE_UNTIL_ORG_SIGNATURE` |
| `mode` | `A` |
| `native_sdk_execution` | `NOT_RUN` |

쓰는 도중에 실패하면 작업은 `UNKNOWN_RECOVERY_REQUIRED`가 되고, 반쯤 쓴 폴더가 남을 수 있습니다. 내보내기 기록에는
`UNCONFIRMED`로 남습니다.

확인한 뒤 쓰기 직전에 다른 프로그램이 같은 폴더를 만들면 `EXPORT_DESTINATION_EXISTS`로 거부하고 작업은 `READY_STATIC_EXPORT`에
그대로 있습니다. 내보내기 기록에는 `REFUSED`(쓴 파일 없음)로 남고, 다른 폴더로 다시 내보내면 됩니다.

`mode='B'`는 Studio용 닫힌 문자열 식 형식(`foundry-closed-string-expression/v1`) 전용이고, 그 형식은 반대로 A를 낼 수
없습니다(`A_UNAVAILABLE_FOR_CLOSED_JSON_B_PROFILE`). README 「받는 입력」의 형식은 모두 B가 `B_UNAVAILABLE`입니다. B가 돌려주는 값은
`path`, `tree_sha256`, `package_sha256`, `version`, `mode`, `Studio_import`(`NOT_RUN`)입니다. 데스크톱 앱은 입력에 맞는 쪽을 스스로 고릅니다.

### 조회

- `list()`: 모든 작업(최근 것부터). 각 행에 `id`, `source`, `state`, `ledger_state`, `export_path`, 복구 판단(`recovery_certainty`, `recovery_reasons`), 확인되지 않은 내보내기 수(`recorded_unconfirmed_exports`)
- `get(job)`: 한 작업. `prepare`가 돌려주는 `row`와 같은 형식입니다. 복구 판단(`recovery`), 내보내기 기록(`exports`), 마지막 A 내보내기의 고정값 7개(`export_pins`, 내보낸 적 없으면 `None`)가 붙습니다. 없는 ID는 `JOB_NOT_FOUND`
- `report(job)`: 마지막 재검사 결과
- `export_history(job)`: 내보내기 시도 기록. `outcome`이 `COMMITTED`, `REFUSED`(쓴 파일 없음), `UNCONFIRMED` 중 하나. 폴더를 들여다보지 않습니다
- `recovery_history(job, observe=True)`: 복구 시도와 이동 기록
- `sdk_checks(job, observe=True)`: 이 작업에 기록된 설치 SDK 검사

### `recover(job)`

중단되거나 실패한 작업의 후보 폴더를 작업공간의 `quarantine/`으로 옮깁니다. 원본 폴더에는 쓰지 않고, 이미 내보낸
패키지는 건드리지 않습니다. 돌려주는 값의 `state`가 결과 상태이고 `history`가 이 작업의 모든 복구 시도입니다.

### 설치된 SDK 확인(선택)

`run_sdk_check(job, venv, wheelhouse, cancel=None)`는 내보낸 A 패키지를 직접 준비한 가상환경에서 실제 SDK로 확인합니다.
`link_sdk_check(job, folder)`는 따로 실행한 검사의 결과 폴더를 이 작업에 연결합니다. 패키지와 생성기 해시가 이 작업이 내보낼 때
기록한 값과 같아야 합니다(`SDK_RESULT_FOR_OTHER_PACKAGE`).
Linux x86_64와 CPython 3.14용 잠금 파일로만 준비할 수 있습니다. 가상환경을 만드는 절차는
[앱 문서](../platform_candidate_v014/docs/README.md)의 「Installed-SDK check」에 있습니다.

`run_container_check(job, cancel=None)`는 내보낸 봉인 SDK 에이전트 패키지를 Docker 컨테이너 안에서만 SDK와 함께 불러와,
잘못된 입력이 네트워크 시도 없이 거부되고 올바른 입력이 안전장치를 통과하는지 확인합니다(실행 컨테이너는 네트워크 없음).
결과는 설치 SDK 검사와 같은 기록에 `source: container_run`으로 남고, 통과는 `GUARD_OBSERVED_IN_CONTAINER`입니다. 모델 답은
확인하지 않습니다. 네트워크를 쓰기 전에 에이전트가 오류를 내면(예: SDK 버전이 받지 않는 설정) 통과가 아니라
`AGENT_FAILED_BEFORE_NETWORK`입니다. 임시 키와 네트워크 없는 환경에서 관찰한 결과라, 키를 직접 확인하거나 배포 환경 설정을 읽는 에이전트는 실제 환경에서 다를 수 있으니 보고된 오류를 확인하세요. 절차와 한계는 [SDK 에이전트 문서](../platform_candidate_v014/docs/SDK_ENTRY_STATIC_DELIVERY.md)의 「Container check」에 있습니다.

### 설치 SDK 비교 기록

새 설치 SDK 영수증의 `comparison`은 입력 ID와 순서를 확인한 뒤 각 쌍을 `MATCH`, `DIFFERENT`, `INCOMPLETE`로 분류합니다. 일치 건수는 두 출력의 비교이며 정답 충족 여부는 별도의 `findings`와 실행 상태를 확인하세요. 입력별 `observations`의 `elapsed_ns`는 성공한 단일 호출의 경과 시간입니다. 합계 `invocation_total_ns`는 양쪽을 모두 측정한 경우만 제공합니다. LangGraph에서 순서 확인용 별도 stream 호출은 시간에서 제외됩니다.

`probe_completed`는 경계 입력이 완료됐는지 기록합니다. 실패 사유는 `probe_summary`에 있습니다. `audit_events`는 로딩·예제·순서 확인·경계 시험을 포함한 실행 구간별 차단 시도와 임시 쓰기를 집계합니다. SDK 초기화 등 어느 쪽에도 속하지 않는 기록은 `unassigned`입니다. 같은 프로세스의 감사 훅으로 관찰한 범위이며 외부 효과의 독립 증명은 아닙니다. 모델 비용이나 토큰은 측정하지 않습니다.

영수증을 연결할 때 관측과 요약을 다시 대조합니다. 이전 형식에 없는 측정치는 만들지 않습니다. 화면에서는 파일이 연결 시점과 같을 때만 비교 요약을 표시합니다. 로컬 기록의 일관성 검사에는 발급자 인증 기능이 없습니다.

## 명령줄

```bash
python -m platform_candidate_v014.cli inspect <폴더> --limit N [--check-env] [--json] [--reject-invisible] [--reject-blank] [--output-limit N] [--max-turns N] [--agent-policy JSON] [--entry 모듈:이름] [--workspace 경로]
python -m platform_candidate_v014.cli repair <작업 ID> --operation upper|lower|identity [--prefix 문구] [--out 폴더] [--json] [--workspace 경로]
python -m platform_candidate_v014.cli optimize <작업 ID> --batch-function 모듈.py:함수 [--reuse-identical] [--usage 파일] [--out 폴더] [--json] [--workspace 경로]
python -m platform_candidate_v014.cli deliver <폴더> --limit N [--check-env] [--preview-container] --out <새 폴더> [--reject-invisible] [--reject-blank] [--output-limit N] [--max-turns N] [--agent-policy JSON] [--entry 모듈:이름] [--workspace 경로]
python -m platform_candidate_v014.cli export <작업 ID> --out <새 폴더> [--workspace 경로]
python -m platform_candidate_v014.cli backup --out <새 폴더> [--workspace 경로]
python -m platform_candidate_v014.cli restore <백업 폴더> --sha256 <백업 시 기록한 해시> --out <새 폴더>
python -m platform_candidate_v014.cli jobs [--workspace 경로]
python -m platform_candidate_v014.cli receipt <작업 ID> [--workspace 경로]
python -m platform_candidate_v014.cli verify <패키지> --pins <별도 고정값.json>
python -m platform_candidate_v014.cli ledger-check [--workspace 경로]
python -m platform_candidate_v014.cli studio-draft <폴더> --out 경로 [--workspace 경로]
python -m platform_candidate_v014.cli compare-usage <작업 ID> <기록.json> [--max-cost-micros N] [--max-tokens N] [--no-cost-increase] [--workspace 경로]
python -m platform_candidate_v014.cli preflight <작업 ID> [--require-evidence] [--check-env] [--policy-signature 파일 --policy-key 공개키 [--revoked-keys 파일]] [--venv 경로 --wheelhouse 경로] [--json] [--workspace 경로]
python -m platform_candidate_v014.cli container-check <작업 ID> --run-agent-code [--workspace 경로]
```

### 이력과 승인 확인

backup은 종료한 작업 공간에서만 사용합니다. 기존 폴더, 중첩 경로, 활성 소유권 기록, SQLite 보조 파일, 링크, 잘못된 원장을 거부합니다. 원장 검사 상한은 256 MiB입니다. 임시 사본에 모든 일반 파일 및 디렉터리를 보존하고, 파일 해시와 원장을 다시 검사한 뒤 새 경로로 옮깁니다. 소유권 잠금 파일은 복사하지 않습니다. restore는 별도로 보관한 sha256과 동일한 사본만 새 폴더에 복원합니다. 기존 폴더에 덮어쓰지 않습니다. 이력 해시가 없는 구버전은 LEGACY_UNCHAINED로 표시합니다. 외부 경로와 운영 시스템의 변경은 복원하지 않습니다. [업데이트 절차](NPM.md)를 참고하세요.

jobs는 원장을 변경하지 않고 저장된 작업 ID와 상태만 표시합니다. 작업이 진행 중이면 조회가 거부될 수 있으며, 이 출력은 작업의 재실행 허가가 아닙니다. receipt는 A 패키지 내보내기 완료 기록과 원장 고정값을 대조한 뒤 패키지까지 다시 검사해 해시 7개만 JSON으로 출력합니다. 출력은 패키지 외부에 별도로 보존하세요. verify는 신뢰하는 경로로 받은 고정값으로 패키지의 정적 검증을 재현합니다. 이 검사는 게시자 인증이나 실행 승인을 부여하지 않습니다.

`ledger-check`는 승인 및 거절, 복구, 내보내기, 설치 SDK와 컨테이너 실행 이력을 검사합니다. 상태가 BROKEN이면 종료 코드 2입니다. 변경된 행과 마지막 행 삭제를 검출합니다. 전체 DB와 체크포인트를 함께 바꾸거나 과거 사본으로 교체하면 검출할 수 없습니다. 이 기능은 jobs 테이블 전체나 외부 파일의 변조를 인증하지 않습니다.

기존 작업 공간은 프로그램을 닫고 전체 폴더를 별도 위치에 복사한 다음 여세요. 최초 열기에는 CLI 검사도 포함됩니다. 처음 열 때 기존 이력의 해시를 계산하며 그 전의 무결성이나 승인 이력은 소급해 증명할 수 없습니다. 승인은 재시작 후 재사용할 수 없습니다. 손상된 경우 원본을 보존하고 신뢰하는 백업과 비교하세요. 구버전 앱으로 새 원장에 쓰지 마세요.

`FOUNDRY_HUMAN_PRESENCE`의 기본값은 `off`입니다. `ask`는 OS 확인을 시도하고 사용자가 거부하면 멈춥니다. 미지원과 도우미 실행 실패도 차단하려면 `require`를 사용하세요. 지원 대상은 Windows Hello와 macOS LocalAuthentication이며 macOS에서는 Swift 명령줄 도구가 필요합니다. Linux에서는 require가 승인을 거부합니다. 이 설정은 승인, 설치 SDK 검사와 컨테이너 검사에 적용됩니다. 기기를 잠금 해제할 수 있음을 확인하는 절차로, 조직의 사용자 식별은 별도입니다.

검토 화면과 inspect JSON에는 영어 및 한국어 지시 무시 문구, 프롬프트 노출 요구와 숨은 문자 등의 의심 위치가 최대 50개 표시됩니다. 정적 패턴 경고이므로 직접 내용을 검토하세요. 이 요약에는 경로·행·종류만 기록합니다. 패키지의 원본 파일과 변경 내역은 별도로 보존합니다.

### OpenAI 도구 정책

검토한 OpenAI Agents 0.23.1 객체의 진입점에만 적용됩니다. inspect 또는 deliver에 `--agent-policy policy.json`을 추가하거나 앱의 옵션에 파일 경로 또는 JSON을 입력하세요. 예시는 weather의 city 문자열을 32자로 제한하고 실행당 한 번만 호출할 수 있게 합니다.

```json
{"max_output_tokens": 128, "max_tool_calls": 1, "tools": {"weather": {"city": 32}}, "handoffs": ["billing"]}
```

- 응답 토큰 한도는 요청당 1~128000이며 기존 값이 더 작으면 유지합니다. SDK에 전달되며 제공자의 동작이나 요금을 보증하지 않습니다.
- 직접 등록된 함수 도구의 호출 한도는 0~100입니다. 승인한 하위 에이전트도 같은 횟수를 사용합니다. 비어 있는 tools와 handoffs는 각각 모든 도구와 인계를 제외합니다. 허용할 이름은 영문자 또는 밑줄로 시작하는 ASCII 식별자이며 최대 64자입니다.
- 각 함수는 명시한 모든 문자열 인자를 정확히 받아야 합니다. 한도는 인자별 1~10000자입니다. 공백뿐인 값, 중복 키, 추가 인자를 거부합니다. 모델이 선택한 인자를 실제 함수 호출 전에 검사합니다. 원본 함수 내부의 추가 호출, 네트워크 접근과 부작용은 통제하지 않습니다. MCP 서버와 사용자 지정 모델 설정의 extra_args, extra_body는 이 경로에서 거부합니다.
- 정책은 계획, 생성 코드, 검증 보고서, 인계서와 실행 정책에 함께 기록되며 수신자가 다시 계산합니다. 원본을 직접 불러오면 이 제한이 적용되지 않습니다. 정책 자체가 외부 실행 권한을 부여하지 않습니다.
- 생성된 모듈에서 `answer, counters = await run_measured(value)`로 한 번 실행한 결과와 SDK 보고값을 받을 수 있습니다. counters에는 requests, input_tokens, output_tokens, total_tokens, tool_calls가 들어갑니다. 답변과 별도로 관리하고, 비용 비교에는 같은 입력의 실제 과금 자료를 사용하세요.

`--max-turns N`을 지정하면 승인할 진입점의 `Runner.run`에 해당 값을 직접 전달합니다. 앱에서도 같은 옵션을 설정할 수 있습니다. 턴이 부족하면 정상 작업도 도중에 중단될 수 있습니다. 병렬 도구 호출 수, 중첩 에이전트, 재시도, 지출에는 별도 상한이 필요합니다. [SDK 실행 규칙](https://openai.github.io/openai-agents-python/running_agents/)을 참고하세요.

`--output-limit N`은 의존성 없는 순수 함수와 OpenAI Agents, Google ADK, PydanticAI 단일 도구에서 각 문자열 필드에 적용합니다. N은 1~20000의 정수입니다. 반환식을 한 번 계산하고 각 문자열 값을 Python의 len 기준으로 검사합니다. 하나라도 넘으면 전체 반환을 거부합니다. 값을 자르거나 모델 호출 비용을 제한하지 않습니다. 기존 예제와 충돌하면 `FIXTURE_REJECTED_BY_OUTPUT_GUARD`가 발생합니다. 선택하지 않으면 기존 반환 동작을 유지합니다. 승인할 diff, 실행 정책의 entrypoint, 전달 기록의 task와 verification.json에 같은 한도가 담깁니다.

봉인형 SDK에서 같은 옵션을 지정하면 생성한 `foundry_entry.run`의 **최종 반환값**에 한도를 적용합니다. 문자열만 허용하고 객체·목록·None은 거부합니다. LangGraph의 이름 있는 상태 딕셔너리를 반환하는 형식은 이 옵션을 지원하지 않습니다. 입력 예제가 정상이어도 실제 응답은 미평가입니다. 도구 인자, 중간 응답, 이미 발생한 효과와 원래 모듈을 직접 호출하는 경로는 보호하지 않습니다. Docker 검사는 경계 길이, 초과 길이, None, 객체의 고정값 네 가지로 검사 함수만 따로 확인합니다.

`studio-draft`는 state["input"], 문자열 상수, 문자열 연결, 한 번만 대입한 지역 변수와 서식 지정이 없는 f-string을 변환합니다. 임의 호출과 값 재대입은 거부합니다. 원본 폴더에 agent.py, pyproject.toml, fixtures.json만 있는 순수 함수에서 새 검토 폴더를 만듭니다. 추가 고지 파일을 임의로 버릴 수 없으므로 함께 들어 있으면 거부합니다. 단일 answer 문자열에 리터럴·state["input"]·더하기만 허용합니다. 아래 형태의 원본이 대상입니다.

```python
def agent(state):
    return {"answer": "OK:" + state["input"]}
```

출력 JSON의 value를 원본 예제의 answer와 대조하고 소비자 경계 예제 17개를 생성합니다. 원본 해시, 초안 해시, 대조한 예제 수를 표준 출력에 기록합니다. Studio 기본 제한과 출력 키가 다르며 Python의 잘못된 입력에 대한 예외 동작은 옮기지 않습니다. 초안은 앱에서 새로 검사·승인해 B로 내보내야 합니다. 고정된 소비자 코어가 필요하며 자동 가져오기와 실행 권한 승계는 없습니다.

`compare-usage`는 내보낸 A 패키지를 다시 확인하고 사용자가 제공한 JSON 파일을 집계합니다. 루트에는 `schema`가 `foundry-usage/1`이어야 하며 `original`과 `candidate`가 필요합니다. 각 쪽의 `tree_sha256`은 해당 트리의 저장된 해시입니다. `cases` 배열에는 1~1000건이 필요하고 각 행은 다음 키만 가집니다.

- `id`, `model`은 비어 있지 않은 128자 이하의 문자열입니다. ID는 각 쪽에서 유일해야 합니다.
- `input_sha256`, `output_sha256`은 동일 방식으로 직렬화한 입력과 출력의 SHA-256 소문자 64자리입니다. 양쪽 ID 집합과 각 입력 해시가 일치해야 합니다.
- `input_tokens`, `output_tokens`, `cost_usd_micros`, `elapsed_ms`는 0~10¹² 정수입니다. 비용은 USD의 백만분의 1 단위로 직접 기록한 수치입니다.

합계와 후보에서 원본을 뺀 차이를 반환합니다. 모델 또는 출력 해시가 달라지면 REVIEW_REQUIRED와 종료 코드 2, 모두 같으면 PAIRED와 0입니다. 외부 기록의 진위와 평가 품질은 확인하지 않습니다. 원문 입력·출력이나 토큰 가격표를 수집하지 않습니다.

선택적으로 `--max-cost-micros`와 `--max-tokens`로 후보 전체의 비용과 총 입출력 토큰 상한을 지정합니다. 0도 유효하며 한도와 같은 값은 허용합니다. `--no-cost-increase`는 한 예제라도 원본보다 비싸면 전체 비용이 줄어도 검토를 요구합니다. 초과 시 budget.exceeded에 이유가 남고 종료 코드는 2입니다. 외부에서 기록한 사용량의 사후 판정이며 모델 호출 중 과금을 차단하지 않습니다.

설치 SDK 검사 시 부모 프로세스가 자식 종료 후 전용 작업 폴더의 파일 수·총 바이트·폴더 수를 확인합니다. 파일 내용이나 이름은 요약에 남기지 않습니다. 임시 쓰기를 허용하지 않는 대상에서 파일이 남으면 실행 후 실패입니다. 실행 도중 삭제한 파일이나 폴더 밖의 효과, 네트워크 사용은 이 관측으로 판정할 수 없습니다.

### 승인 전 환경 점검과 실행 검사

`inspect`와 `deliver`는 소스의 정적 진단과 함께 호스트·SDK 준비 상태와 운영상 주의점을 계획에 기록합니다. `--check-env`는 환경 변수 이름의 존재만 확인합니다.
`preflight <작업 ID>`는 승인 대기 중 원본이 그대로인지 확인한 후 현 환경을 다시 점검합니다. 계획은 바뀌지 않습니다. 결과를 새 계획에 반영하려면 원본을 다시 검사하세요.
이 단계에는 서명 검증이 없고, `ATTENTION`은 수동 검토가 필요한 항목입니다. 제한된 정적 사본 작성과 실제 운영 허가는 별개입니다.

`deliver --preview-container` 또는 데스크톱의 승인 전 Docker 검사는 별도의 동의를 받습니다.
입력 경계와 적용한 응답 제한, 잘못된 입력에서의 연결 시도, 모듈 로드 중 연결 시도, 하위 프로세스 생성과 임시 폴더 밖 파일 쓰기 시도를 관찰합니다.
Python 수준의 관찰은 우회될 수 있습니다. 전체 시스템 호출, 취약점 부재, 실제 모델 응답이나 비용을 보증하지 않습니다.
실행 전 의존성 다운로드에 네트워크가 필요하며 다운로드한 패키지는 별도 심사를 거치지 않습니다. 신뢰할 수 있는 Docker 환경을 사용하세요.

### 차단한 셸 호출을 제거하는 사본

`inspect examples/unsafe-shell-agent/input --limit 200 --json`은 위험한 코드를 차단하고 검토 ID를 출력합니다.
이 예제는 입력을 대문자로 바꾸고 앞에 고정 문구를 붙이는 동작을 요구합니다. `repair 작업ID --operation upper --prefix "RESULT: " --json`으로 변경안을 확인합니다.
명령 실행을 없애고 노드 전체를 지정한 텍스트 변환으로 교체합니다. 대문자, 소문자, 원문 유지 중 하나와 선택한 접두어만 허용합니다.
단일 LangGraph 노드의 지원 형식만 처리하며 원본 예제의 예상 출력이 하나라도 다르면 중단합니다. 전체 동작의 동등성을 보장하지 않습니다.
원본이 정적 검사에서 차단된 경우에만 `subprocess.run`의 단순 별칭 또는 단일 반환 `os.popen(...).read()` 형식도 처리합니다. 다른 호출, 조건, 부작용이 섞이면 거부합니다.
`--json` 대신 `--out 새폴더`를 지정하고 `REPAIR <제안 해시>`에 동의하면 별도 보안 검사에서 차단 항목, graph.py 관련 지적, 새 발견 사항이 없는 새 입력 사본만 기록합니다. 의존성 잠금 파일 누락 등 기존 경고는 남을 수 있습니다.
원본은 계속 차단됩니다. 사본에 대해 새로 검사하고 승인해야 내보낼 수 있습니다.

### 반복 호출을 일괄 호출로 바꾸기

먼저 `inspect`로 검사한 SDK 작업에 `optimize <작업 ID> --batch-function agent.py:request_each --json`을 실행하세요.
예를 들어 `def request_each(model, cities): return [model.invoke(city) for city in cities]`의 반환식을 `model.batch(cities) if cities else []`로 바꾸는 차이와 두 트리 해시를 보여 줍니다.
두 인자의 단순 리스트 컴프리헨션 또는 빈 리스트로 시작해 순서대로 `for/append`하는 함수만 지원합니다. 타입 힌트, 일반 주석과 docstring, 다중행 표현식 및 비동기 `ainvoke`→`abatch`도 지원합니다. 조건, 추가 부작용, 변수 그림자화는 거부합니다. 독립적인 입력 리스트와 순서를 보존하는 batch 구현이 필요합니다. 병렬성, 오류 처리, 비용이 달라질 수 있습니다.
동일한 문자열 입력의 호출을 줄이려면 독립된 줄에 return을 작성한 동기 리스트 컴프리헨션에만 `--reuse-identical`을 명시합니다. 독립적이고 결정적인 호출, 같은 입력에 대한 결과 재사용, 불변 문자열 결과를 사용자가 확인해야 합니다. 생성된 코드는 문자열 리스트와 결과의 개수·문자열 자료형을 검사하고 원래 순서로 복원합니다. 빈 목록은 호출하지 않습니다. 이 선택은 제안 해시에 포함되고 사본 작성 때 재계산됩니다. 실제 호출 수나 비용 절감은 별도 측정이 필요합니다.
`--usage`로 두 트리에 해당하는 외부 foundry-usage/1 또는 [호출별 foundry-usage/2 기록](MEASUREMENT.md)을 주면 같은 입력의 출력·모델과 사례별 비용을 비교합니다. 출력이나 모델이 바뀌거나 한 사례라도 비용이 늘면 사본 작성을 거부합니다.
기록이 없으면 절감 여부는 미측정입니다. 외부 기록의 진위와 응답 품질은 별도 검토 대상입니다.

`--json`을 빼고 `--out 새폴더`를 붙이면 터미널에서 `OPTIMIZE <제안 해시>`를 입력한 뒤 원본과 제안을 대조하고 보안 재심사를 거쳐 새 입력 사본을 만듭니다.
원본이나 기존 승인 계획은 수정하지 않습니다. 사본을 새 입력으로 `deliver`하여 변경점과 보호 규칙을 다시 검토하고 승인하세요.

### 내보낸 패키지 점검

운영 인계 전에 `preflight 작업ID --require-evidence --check-env --venv 경로 --wheelhouse 경로 --policy-signature 서명파일 --policy-key 공개키 --revoked-keys 폐기목록`으로 검사할 수 있습니다.
현재 버전으로 내보낸 A 사본과 생산자의 작업 공간이 필요합니다. 승인 전 검사, 해당 제안에 묶인 Docker 결과 파일과 이력, 준비한 SDK, 현재 환경, 정책 유효 기간, 서명과 로컬 키 폐기 목록을 대조합니다.
문제가 있으면 종료 코드 2로 중단합니다. 통과한 경우에만 `handoff_evidence=COMPLETE`입니다. `release_authorized`는 계속 false입니다. 서명자 신뢰와 폐기 목록의 최신성, 운영 환경의 정책 집행은 운영자가 책임집니다.

내보낸 뒤 `preflight`는 저장된 핀으로 A 패키지를 다시 확인합니다. 로컬 시계 기준 정책 유효 기간, 설치 SDK 검사용 Linux x86_64와 대상 CPython, 보안 심사, 미고정 의존성, 네트워크·쓰기 후보를 확인합니다.
`--venv`와 `--wheelhouse`를 함께 주면 설치 파일을 잠금 해시와 대조합니다. 자동 설치나 패키지 실행은 없습니다.
`--check-env`는 정적 분석에서 발견한 대문자 이름 최대 50개만 대조합니다. 빈 값도 존재로 세며 선택 입력일 수 있습니다. 동적 이름과 자격 증명 유효성은 판단하지 않습니다.
`CHECKS_PASSED`는 확인 항목 통과(0), `ATTENTION`은 누락·미확인·미지원 또는 수동 검토 필요(2)입니다. 패키지나 환경 검증 거부 시에는 표준 오류로 사유를 보냅니다(2). 결과로 서명이나 배포 권한이 생기지 않습니다.

`preflight --policy-signature 파일 --policy-key 공개키`는 먼저 내보낼 때 저장한 고정값으로 A를 다시 수신합니다. 별도 파일의 Ed25519 서명을 검사할 때 신뢰할 경로로 받은 32바이트 공개키의 64자리 16진수 문자열을 지정합니다. 하나만 주거나 서명·정책·시각이 일치하지 않으면 거부합니다. 지정하지 않으면 detached_signature.status는 NOT_CHECKED입니다. VALID는 키와 정책 서명이 일치하고 시각이 유효하다는 뜻입니다. 선택 사항인 --revoked-keys 파일은 폐기한 공개키 SHA-256의 소문자 64자리 문자열 배열입니다. 해당 키가 있거나 형식이 잘못되면 거부하며, 통과 시 목록의 해시를 남깁니다. 목록의 출처와 최신성은 운영자가 확인합니다. 온라인 폐기 상태와 운영 집행은 확인하지 않으며 패키지의 PENDING_ORG_SIGNATURE 기록과 배포 권한은 변경하지 않습니다.

분리 파일은 schema=`foundry-policy-signature/v1`, alg=`Ed25519`, policy_id, policy_sha256, key_id, signature 여섯 필드의 JSON입니다. policy_id와 policy_sha256은 signing-request.json의 값이며 key_id는 공개키 바이트의 SHA-256 소문자 16진수입니다. 서명할 바이트는 ASCII 스키마명, LF 한 개, 정책 해시 소문자 64자리의 연결입니다. 끝에 줄바꿈은 없습니다. 외부 서명자가 64바이트 서명을 표준 Base64로 인코딩해 signature에 넣습니다. 개인키를 Foundry에 전달하지 않습니다.

`container-check`는 내보낸 봉인 SDK 에이전트를 Docker 안에서 확인합니다(`run_container_check`). 에이전트 코드를 실행하므로 정적 검토와 분리했고,
`--run-agent-code`가 없으면 아무것도 시작하지 않고 `CODE_EXECUTION_NOT_REQUESTED`로 거부합니다(종료 코드 2). 통과하면 0, 발견이 있거나 거부되면 2입니다.
`inspect`·기본 `deliver`·`export`는 에이전트 코드를 실행하지 않고 모델도 부르지 않습니다.

`export`는 이미 승인·저장된 작업을 다시 검사하고 내보냅니다. 새로 승인하지 않습니다.

| 종료 코드 | 뜻 |
|---|---|
| 0 | `inspect`: 검토 준비됨 / `deliver`·`export`: 내보냄 |
| 1 | 환경 오류 |
| 2 | 거부. 표준 오류에 `REFUSED: <코드>` |
| 3 | 승인 안 됨. 틀린 줄, 승인 질문에서 Ctrl-C·Ctrl-D, 또는 파이프 입력(`APPROVAL_REQUIRES_TERMINAL`) |
| 130 | 다른 단계에서 Ctrl-C |

`inspect --json`은 한 줄 JSON입니다:
`{"status", "job", "plan_hash", "profile", "sealed_not_inspected", "agent_graph", "diagnostics", "output_guard", "max_turns", "agent_policy", "prompt_injection", "input_rules", "security_review"}`. `security_review`는 심사의 `status` 하나입니다.
A 계획의 `diagnostics`에는 원본·후보별 모델 호출 추정 위치, 반복문 내 호출 후보, 네트워크·쓰기 후보, 환경 변수 이름과 의존성 고정 현황이 있다. 위치와 변수는 최대 50개씩 제공한다. 호출 이름과 구문에 의존해 오탐과 누락이 가능하다. 실제 실행 횟수·환경 준비 상태·비용·성능은 검증하지 않는다. B에서는 null이다. 진단이 있는 A를 수신할 때 원본에서 다시 계산한다.
보안 심사가 `BLOCKED`면 이 줄(또는 검토 내용)을 출력한 뒤 종료 코드 2로 끝납니다.
기본 작업공간은 데스크톱 앱과 같은 `~/FoundryDeliveryCandidate`라서, 명령줄 작업이 앱 목록에도 나옵니다.

## A 패키지 형식

| 파일 | 내용 |
|---|---|
| `source/` | 안전장치가 들어간 후보 |
| `original/` | 원본 그대로 |
| `plan.json` | 승인한 계획 |
| `verification.json` | 재검사 결과 |
| `handoff.json` | 다음 단계(예: Studio)에 넘길 요약. 원본·후보 해시, 입력 계약, 모델·도구 정보, 결과 |
| `runtime-policy.json` | 실행 정책(`foundry-runtime-policy/v1`). 서명 안 됨, Foundry가 강제하지 않음 |
| `signing-request.json` | 조직 서명 요청 |
| `README.md` | 패키지 설명 |
| `manifest.json` | 위 모든 파일의 SHA-256. 이 파일로는 승인을 넘길 수 없음 |

봉인 프로필 패키지는 `handoff.json`의 `tools`에 봉인 노드와 발견 목록이 들어가고, 모델은 `SEALED_NOT_INSPECTED`로
기록됩니다. 자세한 내용은 [봉인 노드 문서](../platform_candidate_v014/docs/SEALED_STATIC_DELIVERY.md)를 보세요.

### 패키지 받는 쪽 확인

```bash
python -m platform_candidate_v014.consumer <패키지> --manifest-sha256 ... --tree-sha256 ... --producer-revision ... \
  --original-tree ... --candidate-tree ... --plan-sha256 ... --report-sha256 ...
```

Python에서는 `platform_candidate_v014.consumer.consume(path, pins)`입니다. 7개 고정값(pins)은 **패키지 밖**의 믿을 수 있는
기록에서 가져와야 합니다. 패키지 안의 값으로 패키지를 확인하면 의미가 없습니다. 내보낸 쪽에서는 `engine.get(job)['export_pins']`가
그 값입니다. 패키지 코드를 실행하지 않고 바이트만 확인합니다. 통과하면 종료 코드 0과 `"status": "STATIC_A_PACKAGE_ADMITTED"`, 거부하면 종료 코드 2와
`{"status": "REJECTED", "code": ...}`를 출력합니다. 봉인형은 시작점과 가드, 변경 파일, 계획, 증거, 실행 정책을 재검증합니다. `fixture_status=SEALED_NOT_EVALUATED`, `runtime=null`이며 동작이나 모델 응답은 검증하지 않습니다.

## 안정성

알파 단계라서 이 API는 바뀔 수 있습니다. 계획·패키지 파일의 `schema` 값이 형식 버전입니다.
`foundry/web.py`의 로컬 웹 화면은 예전 개발용이며 이 문서의 대상이 아닙니다.

## 프로그램 빌드 기록과 서명

`platform_candidate_v014/build_program.py`는 프로그램을 빌드하고 BUILD_RECEIPT.json 옆에 bom.cdx.json을 생성합니다. 빌드에 포함한 소스·데이터 파일의 해시와 CPython, Tcl/Tk, PyInstaller 구성 정보를 기록합니다. 이 목록은 전달한 에이전트의 의존성 목록과 별개입니다. 빌드 환경에 존재했다는 정보만으로 모든 런타임 의존성의 실제 포함 여부를 확정할 수 없습니다.

```bash
python -I -B packaging/supply_chain.py <빌드-폴더> <실행-파일>
```

위 명령은 실행 파일 해시, 구성품 목록 해시와 소스별 기록의 일치 여부를 대조합니다. 세 파일을 함께 바꿀 수 있는 주체에 대한 발행자 인증은 별도로 필요합니다.

Windows에서는 `--authenticode-sha1`로 인증서 저장소의 인증서를 선택하고 `--timestamp-url`로 RFC 3161 서버를 지정할 수 있습니다. 선택한 경우 프로그램 서명과 타임스탬프 검증이 성공해야 빌드 기록이 남습니다. 인증서 지문과 별개로 파일과 타임스탬프 해시에는 SHA-256을 사용합니다. [Microsoft SignTool 옵션](https://learn.microsoft.com/en-us/windows/win32/seccrypto/signtool)을 따릅니다. 인증서, 비밀키, 타임스탬프 주소는 기본 제공하지 않습니다. 이 경로는 Windows 실행 파일에만 적용됩니다.
