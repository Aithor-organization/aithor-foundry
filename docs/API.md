# Foundry API

Foundry 앱에는 HTTP API가 없습니다. 데스크톱 앱, 명령줄, 다른 프로그램이 모두 같은 Python 객체
`platform_candidate_v014.engine.Engine`을 호출합니다. 이 문서는 그 객체와 명령줄, 그리고 내보낸 A 패키지의
형식을 설명합니다. 화면을 새로 만들거나 바꾼다면 「화면이 반드시 지킬 것」부터 보세요.

Python 3.12 이상이 필요합니다. 표준 라이브러리만 씁니다. `pip` 패키지가 아니므로 **저장소 루트에서** 실행하거나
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
| `INPUT_NOT_FOUND`, `INPUT_UNREADABLE` | 입력 폴더·ZIP이 없거나 읽을 수 없음 |
| `INPUT_LIMIT_INVALID`, `INPUT_RULES_OPTION_INVALID` | `limit`이 1–10000의 정수가 아님, `reject_invisible`이 참·거짓이 아님 |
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

### `prepare(source, limit=1000, cancel=None, reject_invisible=False, entry=None) -> row`

에이전트 폴더를 읽어 받는 입력 형식(README 「받는 입력」) 중 하나에 맞는지 검사하고, 안전장치 변경 계획을 만듭니다.
에이전트 코드를 import하거나 실행하지 않습니다. 원본 폴더에는 쓰지 않습니다. 원본 폴더가 작업공간과 겹치면
`WORK_ROOT_OVERLAP`입니다.

- `limit`: 안전장치가 받을 최대 입력 글자 수(1–10000)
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
| `token` | `approve`에 넘길 값. 지금 승인할 수 없는 계획이면 `None` |

같은 계획을 다시 부르면 쓰기 전까지 같은 토큰을 돌려주므로, 언어를 바꿔 다시 그려도 됩니다.

`sections`의 `kind`는 나오는 순서대로 `recovery_warning`, `sealed`, `security_review`, `limit`, `input_rules`, `diff`, `impact`, `plan`, `package`,
`signature`, `sdk`, `recovery_record`, `export_record`, `b_limits`, `scope`, `expert_plan`이며, 해당할 때만 나옵니다. 화면은 `kind`를 골라 보여 주지
말고 온 것을 모두 보여 주세요. 글을 한 덩어리로 쓰는 화면은 `review_view.plain(review)`를 쓰면 됩니다.

### `actions(job) -> list`

엔진이 지금 받는 호출 이름입니다. 작업 상태, Foundry 버전, 보안 심사, 30분 제한, 이 프로세스의 승인을 모두 본 결과입니다.
여기 있어도 호출 자체의 검사(원본 변경 등)에서 거부될 수 있습니다.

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

## 명령줄

```bash
python -m platform_candidate_v014.cli inspect <폴더> --limit N [--json] [--reject-invisible] [--entry 모듈:이름] [--workspace 경로]
python -m platform_candidate_v014.cli deliver <폴더> --limit N --out <새 폴더> [--reject-invisible] [--entry 모듈:이름] [--workspace 경로]
python -m platform_candidate_v014.cli export <작업 ID> --out <새 폴더> [--workspace 경로]
python -m platform_candidate_v014.cli container-check <작업 ID> --run-agent-code [--workspace 경로]
```

`container-check`는 내보낸 봉인 SDK 에이전트를 Docker 안에서 확인합니다(`run_container_check`). 에이전트 코드를 실행하므로 정적 검토와 분리했고,
`--run-agent-code`가 없으면 아무것도 시작하지 않고 `CODE_EXECUTION_NOT_REQUESTED`로 거부합니다(종료 코드 2). 통과하면 0, 발견이 있거나 거부되면 2입니다.
`inspect`·`deliver`·`export`는 에이전트 코드를 실행하지 않고 모델도 부르지 않습니다.

`export`는 이미 승인·저장된 작업을 다시 검사하고 내보냅니다. 새로 승인하지 않습니다.

| 종료 코드 | 뜻 |
|---|---|
| 0 | `inspect`: 검토 준비됨 / `deliver`·`export`: 내보냄 |
| 1 | 환경 오류 |
| 2 | 거부. 표준 오류에 `REFUSED: <코드>` |
| 3 | 승인 안 됨. 틀린 줄, 승인 질문에서 Ctrl-C·Ctrl-D, 또는 파이프 입력(`APPROVAL_REQUIRES_TERMINAL`) |
| 130 | 다른 단계에서 Ctrl-C |

`inspect --json`은 한 줄 JSON입니다:
`{"status", "job", "plan_hash", "profile", "sealed_not_inspected", "security_review"}`. `security_review`는 심사의 `status` 하나입니다.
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
`{"status": "REJECTED", "code": ...}`를 출력합니다. 봉인 프로필 패키지는 지원하지 않습니다
(`SEALED_PACKAGE_CONSUMPTION_UNSUPPORTED`).

## 안정성

알파 단계라서 이 API는 바뀔 수 있습니다. 계획·패키지 파일의 `schema` 값이 형식 버전입니다.
`foundry/web.py`의 로컬 웹 화면은 예전 개발용이며 이 문서의 대상이 아닙니다.
