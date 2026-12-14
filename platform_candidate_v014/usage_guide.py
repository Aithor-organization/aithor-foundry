"""In-app "How to use" text for the desktop help window. Pure data; nothing here runs, admits or records anything.

The supported-input section is generated from intake.FAMILIES, the table the refusal guidance already uses, so the
help window cannot list a file set that the profiles do not admit.
"""
from . import intake, studio_b
from .dashboard_theme import STEPS

TITLE = {'ko': 'Foundry 사용법', 'en': 'How to use Foundry'}
BUTTON = {'ko': '사용법', 'en': 'How to use'}
CLOSE = {'ko': '닫기', 'en': 'Close'}
EXAMPLE = 'examples/langgraph-input-guard/input'


def _inputs(lang):
    lines = ['- %s: %s' % (name, ', '.join(files)) for name, (_, files, _, _) in intake.FAMILIES.items()]
    studio = ', '.join(sorted(studio_b.FILES))
    if lang == 'ko':
        return ('폴더에는 아래 형식 중 하나의 파일만 정확히 있어야 합니다. 파일이 빠지거나 남으면 검사 단계에서 이유와 고칠 방법을 함께 보여 주고 거부합니다.\n'
                + '\n'.join(lines)
                + '\n- 폐쇄형 JSON Studio 후보(B 전용): ' + studio
                + '\n- LangGraph + LLM·도구 노드: 위 4개 파일에 보조 모듈(.py) 최대 8개. LLM·도구 노드는 봉인(검사하지 않음)되고 원래 코드 그대로 유지되며, 입력 검사만 추가됩니다'
                + '\n\n처음이라면 예제 폴더 ' + EXAMPLE + '를 고르고 최대 입력 글자 수를 20으로 두세요.')
    return ('The folder must hold exactly the files of one format below. Missing or extra files are refused at inspection, with the reason and how to fix it.\n'
            + '\n'.join(lines)
            + '\n- Closed JSON Studio candidate (B only): ' + studio
            + '\n- LangGraph with LLM or tool nodes: the four LangGraph files plus up to 8 helper modules (.py). LLM and tool nodes are sealed (not inspected) and kept unchanged; only the input guard is added'
            + '\n\nFirst time? Choose the example folder ' + EXAMPLE + ' and set the maximum input characters to 20.')


def sections(lang):
    """[(heading, body)] in display order for 'ko' or 'en' (anything else falls back to 'en')."""
    lang = 'ko' if lang == 'ko' else 'en'
    steps = STEPS[lang]
    if lang == 'ko':
        return [
            ('Foundry는 무엇을 하나요', '이미 만들어진 에이전트 소스를 받아, 원본은 건드리지 않고 정해진 작은 수정(입력 길이·형식 검사 삽입)을 제안합니다. '
             '사람이 정확한 해시로 승인해야만 별도 후보가 만들어지고, 다시 검사한 뒤 새 폴더로 내보냅니다. 이 기본 흐름에서는 대상 코드를 실행하지 않고 정적으로만 검사합니다.'),
            ('지원하는 입력', _inputs(lang)),
            ('1. ' + steps[0], '「폴더 고르기」로 입력 폴더를 고르고(ZIP은 경로를 입력) 「검사」를 누릅니다. 최대 입력 글자 수는 1000으로 채워져 있고 「옵션」에서 바꿉니다. '
             '예제 입력보다 작으면 필요한 값으로 바꿔 두고 다시 검사하라고 알려 줍니다. 오른쪽 「검토 내용」에 보안 검토, 바뀔 코드(diff), 영향, 계획 해시가 나옵니다.'),
            ('2. ' + steps[1], '검토 내용을 읽고 「보안 심사와 변경 내용을 확인했습니다」를 표시한 뒤 「승인하고 저장」을 누릅니다. 표시하는 순간 화면에 보이는 계획의 해시가 승인에 쓰이고, '
             '다른 계획에는 쓸 수 없습니다. 승인하면 원본과 분리된 후보 폴더에 저장하고 바로 재검사합니다(바이트와 fixture의 기대 결과, 봉인 노드는 원래 코드가 그대로인지). '
             '마음에 들지 않으면 「거절」을 누르세요. 승인은 이 세션에서만 유효합니다.'),
            ('3. ' + steps[2], '저장할 새 폴더는 원본 옆의 새 이름으로 채워져 있습니다. 확인하고 「내보내기」를 누르세요. '
             '형식은 입력에 따라 정해집니다. 소스 입력이면 A(원래 플랫폼의 독립 소스), 폐쇄형 JSON Studio 후보 입력이면 B입니다. '
             'A 패키지에는 수정 소스(source/), 원본 사본(original/), 계획·검증 기록, manifest가 들어 있습니다.'),
            ('저장한 작업과 복구', '「저장된 작업」에서 줄을 누르면 그 작업이 열립니다. '
             '작업 중에만 보이는 「취소」는 안전한 지점에서 멈춥니다. 저장 도중 멈췄으면 남은 버튼으로 이어서 하고, 작업 중 프로그램이 꺼졌다면 상태가 「복구 필요」로 표시되니 '
             '「후보 복구」로 후보만 격리하세요. 원본과 이미 내보낸 사본은 지우지 않으며, 결과는 자동으로 다시 시도하지 않습니다. '
             '내보낸 작업을 다른 폴더에 다시 내보내려면 「자세히」를 열어 「다시 확인」을 누릅니다.'),
            ('하지 않는 것', '기본 흐름(검사·승인·후보·재검사·내보내기)에서는 대상 코드나 모델을 실행하지 않고, 업무 품질을 판단하지 않습니다. '
             '선택한 문자 규칙은 검토 화면에 나타납니다. 빈칸 거부를 켜면 빈 문자열과 공백뿐인 입력을 거부합니다. '
             'Docker 확인은 내보낸 봉인 SDK 에이전트의 입력 거부를 확인합니다. Linux에서 「설치 SDK 검사 실행」을 직접 누르면 내보낸 A 패키지를 해시 고정 venv의 실제 SDK로 실행해 확인하고, 결과는 그 작업에 남습니다. '
             'OS 격리, 새 컴퓨터 검증, Studio 가져오기는 이 프로그램이 수행하지 않습니다(NOT_RUN).'),
            ('화면 읽는 법', '맨 위 표시줄이 지금 단계를, 「지금 할 일」 카드가 할 일과 그 단계의 버튼만 보여 줍니다. 강조된 버튼이 다음 행동입니다. '
             '「자세히」를 누르면 Foundry가 한 일·내가 할 일·그다음과 나머지 버튼을 볼 수 있습니다. 오른쪽 위에서 전문가 보기와 언어를 바꿀 수 있습니다.'),
        ]
    return [
        ('What Foundry does', 'It takes an existing agent source, leaves the original untouched and proposes a small fixed change (an input length/type check). '
         'A separate candidate is made only after you approve the exact hash; it is rechecked and exported to a new folder. This main flow never runs the target code; it only inspects it.'),
        ('Supported inputs', _inputs(lang)),
        ('1. ' + steps[0], 'Choose the input folder with "Choose folder" (type the path of a ZIP) and press "Inspect". The maximum input characters is filled in as 1000; change it under "Options". '
         'When it is below an example input, the needed value is filled in and you inspect again. The Review panel shows the security review, the code diff, the impact and the plan hash.'),
        ('2. ' + steps[1], 'Read the review, tick "I have read the security review and the change" and press "Approve and save". The tick takes the hash of the plan on screen and fits no other plan. '
         'Approving saves the change into a candidate folder separate from the original and rechecks it at once (the bytes and the fixtures\' expected results; with sealed nodes, that the original code is unchanged). '
         'Press "Reject" if you do not want the change. An approval lasts only for this session.'),
        ('3. ' + steps[2], 'The new folder is filled in with a new name beside the original. Check it and press "Export". '
         'The input decides the form: A (independent original-platform source) for source inputs, B for a closed JSON Studio candidate input. '
         'An A package holds the changed source (source/), a copy of the original (original/), the plan and verification records and a manifest.'),
        ('Saved jobs and recovery', 'Select a row under "Saved jobs" to open that job. '
         '"Cancel", shown only while work runs, stops at a safe checkpoint. If saving stopped halfway, go on with the buttons that remain; if the program closed mid-operation the job shows "Recovery required" and '
         '"Recover candidate" quarantines the candidate only. The original and exported copies are never deleted, and nothing is retried automatically. '
         'To export an exported job again, open "Details" and press "Recheck".'),
        ('What it does not do', 'The main flow (inspect, approve, candidate, recheck, export) does not run the target code or any model, and does not judge business quality. '
         'Review the selected character rules. Refuse blank text rejects empty and whitespace-only strings. '
         'The Docker check tests input rejection on an exported sealed SDK agent. On Linux, pressing "Run installed-SDK check" runs the exported A package with the real SDK in a hash-locked venv, and the result stays with that job. '
         'OS isolation, clean-host verification and Studio import are not performed by this program (NOT_RUN).'),
        ('Reading the screen', 'The bar at the top shows the step you are in; the "What to do now" card shows what to do and only that step\'s buttons. The highlighted button is next. '
         '"Details" shows what Foundry did, what you do, what comes next and the other buttons. Switch to the expert view or the other language at the top right.'),
    ]


def text(lang):
    """Plain text of the whole guide (used by tests and as a copyable fallback)."""
    return '\n\n'.join(heading + '\n' + body for heading, body in sections(lang))
