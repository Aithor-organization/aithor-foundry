"""Plain-language guide shown for the current pipeline step: what Foundry did, what the user does, what happens next.
Display text only; ledger states and the existing `STATES` advice (desktop.next) are unchanged."""

# state -> friendly name (ko, en)
NAMES = {None: ('작업 없음', 'No job'), 'REVIEW_REQUIRED': ('승인 대기', 'Waiting for approval'), 'APPROVED': ('승인됨', 'Approved'),
         'SAVED_PENDING_RECHECK': ('재검사 대기', 'Waiting for recheck'), 'READY_STATIC_EXPORT': ('내보내기 준비됨', 'Ready to export'),
         'EXPORTED': ('내보내기 완료', 'Exported'), 'REJECTED': ('거절됨', 'Rejected'), 'RECHECK_FAILED': ('재검사 실패', 'Recheck failed'),
         'UNKNOWN_RECOVERY_REQUIRED': ('복구 필요', 'Recovery required'), 'RECOVERY_FAILED': ('복구 실패', 'Recovery failed'),
         'RECOVERED_CANDIDATE_QUARANTINED': ('후보 격리됨', 'Candidate quarantined'), 'RECOVERED_UNCONFIRMED': ('복구 확인 필요', 'Recovery needs checking')}

# key -> (title, what Foundry did, what you do, what happens next); each value is (ko, en)
GUIDES = {
  'start': (('1단계 · 검사', 'Step 1 · Inspect'),
            ('에이전트 코드를 받을 준비가 됐습니다. 원본은 읽기만 하고 절대 바꾸지 않습니다.', 'Ready to read your agent code. The original is only read, never changed.'),
            ("'폴더 고르기'로 에이전트 폴더를 고르고 '검사'를 누르세요. 최대 글자 수를 바꾸려면 '옵션'을 여세요.",
             "Choose the agent folder with 'Choose folder' and press 'Inspect'. Open 'Options' to change the maximum input characters."),
            ("지원하는 형태인지와 위험한 파일이 없는지 확인하고, 넣을 안전장치(입력 형식·길이 검사)를 '검토 내용'에 코드 차이로 보여 줍니다.",
             "Foundry checks the format and risky files, then shows the safety guard it would add (input type/length check) as a diff in 'Review'.")),
  'REVIEW_REQUIRED': (('2단계 · 승인과 저장', 'Step 2 · Approve and save'),
            ('입력이 문자열이 아니거나 정한 길이를 넘으면 거부하는 코드를 제안했습니다. 바뀌는 줄은 + / - 로 표시됩니다.',
             'Foundry proposed code that rejects input that is not text or is too long. Changed lines are marked + / -.'),
            ("'검토 내용'을 읽고 확인란을 표시한 뒤 '승인하고 저장'을 누르세요. 원하지 않으면 '거절'.",
             "Read 'Review', tick the box and press 'Approve and save'. Otherwise press 'Reject'."),
            ('승인은 지금 보이는 변경에만 묶입니다. 원본은 그대로 두고 별도 사본에만 저장한 다음 바로 재검사합니다.',
             'The approval is bound to exactly this change. It is saved only to a separate copy, the original stays as is, and the copy is rechecked at once.')),
  'APPROVED': (('2단계 · 승인과 저장', 'Step 2 · Approve and save'),
            ('변경을 승인받았지만 저장이 끝나지 않았습니다. 어떤 파일에도 적용하지 않았습니다.', 'The change is approved but not saved. Nothing has been applied to any file yet.'),
            ("'후보 저장하고 재검사'를 누르세요. Foundry를 다시 열었다면 승인이 사라졌으니 다시 검사하세요.", "Press 'Save candidate and recheck'. After a restart the approval is gone; inspect again."),
            ('원본은 그대로 두고, 작업 공간 안의 별도 사본(후보)에만 변경을 적용합니다.', 'The original stays as is; the change is applied only to a separate copy (candidate) in the workspace.')),
  'SAVED_PENDING_RECHECK': (('2단계 · 재검사', 'Step 2 · Recheck'),
            ('변경을 적용한 사본을 저장했습니다.', 'The changed copy is saved.'),
            ("'다시 확인'을 누르세요.", "Press 'Recheck'."),
            ('사본이 원래 기능을 유지하는지, 안전장치가 제대로 들어갔는지 다시 확인합니다. 통과해야 내보낼 수 있습니다.',
             'Foundry checks that the copy keeps its original behaviour and that the guard is in place. Export is possible only after this passes.')),
  'READY_STATIC_EXPORT': (('3단계 · 내보내기', 'Step 3 · Export'),
            ('재검사를 통과했습니다. 내보낼 준비가 됐습니다.', 'The recheck passed. Ready to export.'),
            ("저장할 새 폴더를 확인하고 '내보내기'를 누르세요. 폴더는 원본 옆의 새 이름으로 채워져 있습니다.",
             "Check the new folder, filled in with a new name beside the original, then press 'Export'."),
            ('고친 코드, 원본, 계획, 검증 기록이 한 패키지로 저장됩니다. 형식은 입력에 따라 정해집니다.',
             'The changed code, the original, the plan and the verification record are saved as one package. The input decides its form.')),
  'EXPORTED': (('완료 · 패키지 저장됨', 'Done · Package saved'),
            ('패키지를 저장했습니다.', 'The package is saved.'),
            ("패키지의 source 폴더를 원래 플랫폼에서 쓰면 됩니다. 다른 에이전트는 '입력'에서 폴더를 새로 고르세요.",
             "Use the package's source folder on the original platform. For another agent, choose a new folder in 'Input'."),
            ('조직이 Foundry 밖에서 실행 정책에 서명하기 전에는 배포할 수 없다는 표시(서명 대기)가 붙어 있습니다.',
             'The package is marked as not releasable until your organization signs its runtime policy outside Foundry.')),
  'REJECTED': (('변경 거절됨', 'Change rejected'),
            ('제안을 거절했습니다. 아무 파일도 바뀌지 않았습니다.', 'The proposal was rejected. No file was changed.'),
            ("다른 설정으로 해 보려면 '입력'에서 글자 수 등을 바꾸고 다시 검사하세요.", "To try different settings, change them in 'Input' and inspect again."),
            ('거절한 작업은 기록으로만 남습니다.', 'The rejected job stays only as a record.')),
  'RECHECK_FAILED': (('재검사 실패', 'Recheck failed'),
            ('재검사에서 문제가 발견됐거나 중간에 취소됐습니다.', 'The recheck found a problem or was cancelled.'),
            ("'검토 내용'에서 이유를 확인하고 '다시 확인'을 누르거나, '후보 복구'로 사본을 격리하세요.",
             "Check the reason in 'Review', then recheck again or press 'Recover candidate' to quarantine the copy."),
            ('복구해도 원본과 이미 내보낸 패키지는 지워지지 않습니다.', 'Recovery never deletes the original or exported packages.')),
  'recovery': (('복구 필요', 'Recovery needed'),
            ('작업이 중간에 끊겨 저장 상태를 확신할 수 없습니다.', 'Work was interrupted, so the saved state is uncertain.'),
            ("'후보 복구'를 눌러 사본을 격리하세요. 같은 단계를 반복하지 마세요.", "Press 'Recover candidate' to quarantine the copy. Do not repeat the step."),
            ('원본과 내보낸 패키지는 지워지지 않습니다. 결과는 복구 기록에 남습니다.', 'The original and exported packages are kept. The result goes into the recovery record.')),
  'RECOVERED_CANDIDATE_QUARANTINED': (('복구 완료', 'Recovered'),
            ('후보 사본을 격리했고, 모든 이동이 기록됐습니다.', 'The candidate copy is quarantined and every move is recorded.'),
            ("새 변경은 '입력'에서 처음부터 시작하세요.", "Start any new change from 'Input'."),
            ('격리한 사본은 작업 공간의 quarantine 폴더에 남아 있습니다.', 'The quarantined copy stays in the workspace quarantine folder.')),
  'RECOVERED_UNCONFIRMED': (('복구 확인 필요', 'Check the recovery'),
            ('복구는 끝났지만 일부 이동이 기록으로 확인되지 않았습니다.', 'Recovery finished, but some moves are not confirmed by the record.'),
            ("'검토 내용'의 복구 기록에 나온 경로를 직접 열어 확인하세요.", "Open the paths listed in the recovery record in 'Review' and check them yourself."),
            ('새 검토를 시작해도 이 경고는 사라지지 않습니다.', 'Starting a new review does not clear this warning.')),
}
# key -> (one-line action, short hint); each (ko, en). The long GUIDES text stays behind "details".
SHORT = {
  'start': (("에이전트 폴더를 고르고 '검사'를 누르세요", "Choose the agent folder and press 'Inspect'"), ('원본은 바뀌지 않습니다', 'The original is never changed')),
  'REVIEW_REQUIRED': (('변경을 읽고 승인하세요', 'Read the change, then approve'), ('승인하면 사본에 저장하고 바로 재검사합니다', 'Approving saves a copy and rechecks it at once')),
  'APPROVED': (('저장을 이어서 하세요', 'Continue saving'), ('원본이 아닌 사본에만 적용됩니다', 'Only a copy is changed')),
  'SAVED_PENDING_RECHECK': (('저장한 사본을 다시 확인하세요', 'Recheck the saved copy'), ('통과해야 내보낼 수 있습니다', 'Export needs a passed recheck')),
  'READY_STATIC_EXPORT': (('새 폴더로 내보내세요', 'Export to a new folder'), ('재검사를 통과했습니다', 'The recheck passed')),
  'EXPORTED': (('완료됐습니다', 'Done'), ("패키지 경로는 검토 내용에 있습니다", "The package path is in 'Review'")),
  'REJECTED': (('거절했습니다. 필요하면 다시 검사하세요', 'Rejected. Inspect again if needed'), ('파일은 바뀌지 않았습니다', 'No file was changed')),
  'RECHECK_FAILED': (("다시 확인하거나 '후보 복구'를 누르세요", "Recheck or press 'Recover candidate'"), ('원본과 패키지는 지워지지 않습니다', 'Originals and packages are kept')),
  'recovery': (("'후보 복구'를 누르세요", "Press 'Recover candidate'"), ('같은 단계를 반복하지 마세요', 'Do not repeat the step')),
  'RECOVERED_CANDIDATE_QUARANTINED': (("복구됐습니다. 새 변경은 '입력'에서 시작하세요", "Recovered. Start a new change from 'Input'"), ('사본은 격리 폴더에 남아 있습니다', 'The copy stays in quarantine')),
  'RECOVERED_UNCONFIRMED': (('복구 기록의 경로를 직접 확인하세요', 'Check the paths in the recovery record'), ('일부 이동이 확인되지 않았습니다', 'Some moves are unconfirmed')),
}
CAPTIONS = {'ko': ('Foundry가 한 일', '내가 할 일', '그다음'), 'en': ('What Foundry did', 'What you do', 'What happens next')}

# A refused action: (marker in the error text, short (action, hint), guide (title, did, do, next)); first match wins, the last is the fallback.
# The full error stays in the review text; these lines only say what kind of refusal it is and where to look.
FAILURES = (
  ('INPUT_LIMIT_INVALID', (('최대 입력 글자 수가 올바르지 않습니다', 'The maximum input characters is not valid'), ('1에서 10000 사이의 숫자를 넣으세요', 'Enter a whole number from 1 to 10000')),
   (('글자 수 확인', 'Check the maximum'), ('최대 입력 글자 수가 1에서 10000 사이의 숫자가 아닙니다. 아무것도 바뀌지 않았습니다.', 'The maximum input characters is not a whole number from 1 to 10000. Nothing was changed.'),
    ("'최대 입력 글자 수'를 고치고 다시 검사하세요.", "Correct 'Maximum input characters' and inspect again."),
    ('다시 검사하면 처음부터 새로 확인합니다.', 'Inspecting again checks everything from the start.'))),
  ('INPUT_FOLDER_REQUIRED', (('입력 폴더를 고르지 않았습니다', 'No input folder chosen'), ('에이전트 폴더나 ZIP을 고르세요', 'Choose the agent folder or ZIP')),
   (('입력 폴더 없음', 'No input folder'), ('입력 칸이 비어 있어 검사하지 않았습니다. 아무것도 바뀌지 않았습니다.', 'The input field is empty, so nothing was inspected or changed.'),
    ("'찾아보기'로 에이전트 폴더를 고르고 다시 검사하세요.", "Choose the agent folder with 'Browse' and inspect again."),
    ('다시 검사하면 처음부터 새로 확인합니다.', 'Inspecting again checks everything from the start.'))),
  ('FIXTURE_EXCEEDS_LIMIT', (('최대 입력 글자 수가 예제 입력보다 작습니다', 'The maximum is below an example input'), ('글자 수를 확인하고 다시 검사하세요', 'Check the maximum and inspect again')),
   (('글자 수 제한 부족', 'Limit too small'), ('폴더 구성은 맞지만, 예제 입력(fixtures.json) 중 하나가 정한 최대 글자 수보다 깁니다. 아무것도 바뀌지 않았습니다.', 'The folder is fine, but an example input (fixtures.json) is longer than the maximum you set. Nothing was changed.'),
    ("'최대 입력 글자 수'를 검토 내용에 적힌 값 이상으로 올리고 다시 검사하세요.", "Raise 'Maximum input characters' to at least the value in 'Review' and inspect again."),
    ('다시 검사하면 처음부터 새로 확인합니다.', 'Inspecting again checks everything from the start.'))),
  ('INPUT_GUIDANCE: source text, not the file list', (('코드에서 고칠 부분이 있습니다', 'The source needs a change'), ('고칠 부분은 검토 내용에 있습니다', "What to change is in 'Review'")),
   (('입력 거부됨', 'Input refused'), ('폴더를 읽기만 하고 거부했습니다. 작업은 만들어지지 않았고 원본도 그대로입니다.', 'The folder was only read and refused. No job was created and the original is unchanged.'),
    ("파일을 옮기지 말고 '검토 내용'에 적힌 코드만 고치세요.", "Keep the files where they are and change only what 'Review' names."),
    ('다시 검사하면 처음부터 새로 확인합니다.', 'Inspecting again checks everything from the start.'))),
  ('INPUT_GUIDANCE', (('지원하지 않는 입력 형식입니다', 'This input format is not supported'), ('받는 파일 구성은 검토 내용에 있습니다', "The accepted file sets are listed in 'Review'")),
   (('입력 거부됨', 'Input refused'), ('폴더를 읽기만 하고 거부했습니다. 작업은 만들어지지 않았고 원본도 그대로입니다.', 'The folder was only read and refused. No job was created and the original is unchanged.'),
    ("한 프레임워크의 정해진 파일만 담긴 폴더를 고르세요. 필요한 파일 목록과 고칠 점은 '검토 내용'에 있습니다.", "Choose a folder holding exactly one framework's files. 'Review' lists the required files and what to fix."),
    ('다시 검사하면 처음부터 새로 확인합니다.', 'Inspecting again checks everything from the start.'))),
  ('INPUT_NOT_FOUND', (('입력 폴더가 그 자리에 없습니다', 'There is no input folder at that path'), ('경로를 확인하거나 다시 고르세요', 'Check the path or choose it again')),
   (('입력 없음', 'Input not found'), ('입력 칸에 적힌 자리에 폴더나 ZIP이 없습니다. 아무것도 바뀌지 않았습니다.', 'There is no folder or ZIP at the path in the input field. Nothing was changed.'),
    ("'찾아보기'로 에이전트 폴더를 다시 고르세요.", "Choose the agent folder again with 'Browse'."),
    ('다시 검사하면 처음부터 새로 확인합니다.', 'Inspecting again checks everything from the start.'))),
  ('INPUT_UNREADABLE', (('입력을 읽을 수 없습니다', 'The input cannot be read'), ('읽기 권한이 없거나 ZIP이 깨졌습니다', 'No read permission, or the ZIP is damaged')),
   (('입력 읽기 실패', 'Input unreadable'), ('읽을 권한이 없는 파일이 있거나 ZIP이 깨져 거부했습니다. 아무것도 바뀌지 않았습니다.', 'A file could not be read, or the ZIP is damaged, so it was refused. Nothing was changed.'),
    ('파일 권한을 확인하거나 ZIP을 다시 만든 뒤 고르세요.', 'Check the file permissions or make the ZIP again, then choose it.'),
    ('다시 검사하면 처음부터 새로 확인합니다.', 'Inspecting again checks everything from the start.'))),
  ('SECURITY_REVIEW_BLOCKING', (('보안 심사에서 차단됐습니다', 'Blocked by the security review'), ("차단 이유는 '검토 내용'에 있습니다", "The blocking reasons are in 'Review'")),
   (('보안 심사 차단', 'Security review blocked'), ('AgentShield나 Foundry의 소스 검사가 문제를 찾았거나 검사를 끝내지 못해 이 변경은 승인하거나 내보낼 수 없습니다. 원본은 그대로입니다.', 'AgentShield or Foundry\'s source check found a problem or could not finish, so this change cannot be approved or exported. The original is unchanged.'),
    ("'검토 내용'의 [BLOCKING] 줄을 보고 에이전트 코드를 고친 뒤 다시 검사하세요.", "Read the [BLOCKING] lines in 'Review', fix the agent code and inspect again."),
    ('다시 검사하면 처음부터 새로 확인합니다.', 'Inspecting again checks everything from the start.'))),
  ('PRODUCT_REVISION_CHANGED', (('이 작업을 만든 뒤 Foundry가 바뀌었습니다', 'Foundry changed after this job was made'), ('같은 폴더를 다시 검사하세요', 'Inspect the same folder again')),
   (('다시 검사 필요', 'Inspect again'), ('승인은 검사한 Foundry 버전에만 묶이므로 이 작업은 이어서 진행할 수 없습니다. 원본과 저장된 파일은 그대로입니다.', 'An approval binds only to the Foundry version that made the review, so this job cannot go on. The original and the saved files are unchanged.'),
    ("입력 폴더와 글자 수는 이미 채워져 있습니다. '다시 검사'를 누르세요.", "The input folder and the maximum are already filled in. Press 'Inspect again'."),
    ('새 작업으로 처음부터 확인합니다.', 'A new job checks everything from the start.'))),
  ('ORIGINAL_CHANGED', (('검토한 뒤 원본이 바뀌었습니다', 'The original changed after the review'), ("'다시 검사'를 누르세요", "Press 'Inspect again'")),
   (('다시 검사 필요', 'Inspect again'), ('승인은 검토한 내용에만 묶이므로 이 작업은 이어서 진행할 수 없습니다.', 'An approval binds only to what was reviewed, so this job cannot continue.'),
    ("입력 폴더와 글자 수는 이미 채워져 있습니다. '다시 검사'를 누르세요.", "The input folder and the maximum are already filled in. Press 'Inspect again'."),
    ('새 작업으로 처음부터 확인합니다.', 'A new job checks everything from the start.'))),
  ('symlink/reparse point', (('링크가 걸린 경로는 쓸 수 없습니다', 'Linked paths cannot be used'), ('바로가기가 아닌 실제 폴더를 고르세요 (예: 홈 폴더 아래)', 'Choose a real folder, not a link (for example under your home folder)')),
   (('경로 거부됨', 'Path refused'), ('경로 중간에 링크(바로가기)가 있어 거부했습니다. 아무 파일도 바뀌지 않았습니다.', 'A link was found on the path, so it was refused. No file was changed.'),
    ('링크가 없는 실제 폴더로 옮기거나 그 폴더를 고른 뒤 다시 하세요. macOS의 /tmp 도 링크입니다.', 'Move it to, or choose, a real folder without links and try again. On macOS /tmp is a link too.'),
    ('같은 단계를 다시 하면 됩니다.', 'Repeat the same step.'))),
  ('EXACT_CONFIRMATION_REQUIRED', (('승인한 변경이 화면의 변경과 다릅니다', 'The approval does not match the change shown'), ('확인란을 다시 표시하고 승인하세요', 'Tick the box again and approve')),
   (('승인 거부됨', 'Approval refused'), ('승인이 지금 보이는 변경의 해시와 달라 승인하지 않았습니다.', 'The approval does not match the hash of the change shown, so nothing was approved.'),
    ("'검토 내용'을 다시 읽고 확인란을 표시한 뒤 승인하세요.", "Read 'Review' again, tick the box and approve."),
    ('승인은 지금 보이는 변경에만 묶입니다.', 'The approval binds only to the change shown.'))),
  ('REVIEW_TOKEN_REQUIRED', (('검토 내용을 다시 확인해야 합니다', 'The review must be read again'), ('확인란을 다시 표시하고 승인하세요', 'Tick the box again and approve')),
   (('승인 거부됨', 'Approval refused'), ('이 검토는 이미 쓰였거나 엔진이 보여 준 것이 아니어서 승인하지 않았습니다.', 'This review was already used or was not given by the Engine, so nothing was approved.'),
    ("'검토 내용'을 다시 읽고 확인란을 표시한 뒤 승인하세요.", "Read 'Review' again, tick the box and approve."),
    ('승인은 지금 보이는 변경에만 묶입니다.', 'The approval binds only to the change shown.'))),
  ('APPROVAL_UNAVAILABLE_OR_EXPIRED', (('승인이 사라졌거나 만료됐습니다', 'The approval is gone or has expired'), ("'다시 검사'를 누르세요", "Press 'Inspect again'")),
   (('다시 검사 필요', 'Inspect again'), ('승인은 검토 뒤 30분 동안, Foundry를 닫기 전까지만 유효합니다. 아무것도 저장하지 않았습니다.', 'An approval lasts 30 minutes after the review and until Foundry is closed. Nothing was saved.'),
    ("입력 폴더와 글자 수는 이미 채워져 있습니다. '다시 검사'를 누르세요.", "The input folder and the maximum are already filled in. Press 'Inspect again'."),
    ('새 작업으로 처음부터 확인합니다.', 'A new job checks everything from the start.'))),
  ('APPROVAL_STATE_OR_EXPIRY', (('검토 시간이 지났습니다', 'The review has expired'), ("'다시 검사'를 누르세요", "Press 'Inspect again'")),
   (('다시 검사 필요', 'Inspect again'), ('검토는 30분 동안만 유효합니다. 아무것도 승인하지 않았습니다.', 'A review lasts 30 minutes. Nothing was approved.'),
    ("입력 폴더와 글자 수는 이미 채워져 있습니다. '다시 검사'를 누르세요.", "The input folder and the maximum are already filled in. Press 'Inspect again'."),
    ('새 작업으로 처음부터 확인합니다.', 'A new job checks everything from the start.'))),
  ('', (('작업이 거부됐습니다', 'The action was refused'), ('이유는 검토 내용 맨 위에 있습니다', "The reason is at the top of 'Review'")),
   (('작업 실패', 'Action failed'), ('요청한 작업을 하지 못했습니다. 이유는 검토 내용 맨 위에 있습니다.', "The action could not be done. The reason is at the top of 'Review'."),
    ('이유를 확인해 고친 뒤 다시 하세요. 파일이 저장됐다면 복구하세요.', 'Fix the reason and try again. If files were saved, recover them.'),
    ('같은 단계를 다시 하면 됩니다.', 'Repeat the same step.'))),
)

# Refusals that end the job on screen: only a new review goes on.
INSPECT_AGAIN = ('PRODUCT_REVISION_CHANGED', 'ORIGINAL_CHANGED', 'APPROVAL_STATE_OR_EXPIRY', 'APPROVAL_UNAVAILABLE_OR_EXPIRED')


def friendly(state, language):
    pair = NAMES.get(state)
    return pair[0 if language == 'ko' else 1] if pair else state


def _key(state):
    return 'start' if state is None else ('recovery' if state in ('UNKNOWN_RECOVERY_REQUIRED', 'RECOVERY_FAILED') else state)


def short(state, language):
    """Return (action, hint) — the only text shown until the user opens details."""
    entry = SHORT.get(_key(state), SHORT['start'])
    index = 0 if language == 'ko' else 1
    return entry[0][index], entry[1][index]


def failure(error, language):
    """Return ((action, hint), (title, did, do, next)) for a refused action's error text."""
    entry = next(item for item in FAILURES if item[0] in error)
    index = 0 if language == 'ko' else 1
    return tuple(part[index] for part in entry[1]), tuple(part[index] for part in entry[2])


def guide(state, language):
    """Return (title, did, do, next) for a state in the chosen language."""
    entry = GUIDES.get(_key(state), GUIDES['start'])
    index = 0 if language == 'ko' else 1
    return tuple(part[index] for part in entry)
