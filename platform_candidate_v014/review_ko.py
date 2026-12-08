"""Korean wording for the review's statements: what the profiles and compat.collect write in English, said in Korean on
the Korean screen. Display only: the plan, its hash and every recorded statement stay in English, so approving in either
language approves the same plan. A statement no rule matches is shown as written; codes (RAW_FILES_UNSUPPORTED, NOT_RUN)
and file names are kept as they are.
"""
import re

HEADINGS = {'A': 'A — 원래 플랫폼 소스', 'B': 'B — Studio 변환', 'analysis': '분석 (세부)', 'agent_graph': '에이전트 구조 (모델 호출만 봉인, 나머지는 소스에서 읽음)'}

# Whole statements first, then the parts of a left-out reason (one reason may hold several, joined by '; ').
RULES = [(re.compile(p), r) for p, r in (
    (r'^added foundry_entry\.py: checks the text \(type and length\) and then calls (\S+) \((\w+)\); inputs above the bound are rejected$',
     r'foundry_entry.py 추가: 텍스트의 종류와 길이를 검사한 뒤 \1(\2)을 호출합니다. 한도를 넘는 입력은 거부합니다'),
    (r'^added foundry_entry\.py: checks the inputs (.+) \(type and length\) and then calls (\S+) \((\w+)\); inputs above the bound are rejected$',
     r'foundry_entry.py 추가: 입력 \1의 종류와 길이를 검사한 뒤 \2(\3)을 호출합니다. 한도를 넘는 입력은 거부합니다'),
    (r'^(.+) source with a Foundry entry; native SDK and model execution NOT_RUN$', r'\1 소스와 Foundry 시작 파일. SDK와 모델은 실행하지 않음 (NOT_RUN)'),
    (r'^(.+) independent source; native SDK execution NOT_RUN by Engine$', r'\1 독립 소스. SDK는 실행하지 않음 (NOT_RUN)'),
    (r'^independent LangGraph source package; native SDK execution NOT_RUN$', 'LangGraph 독립 소스 패키지. SDK는 실행하지 않음 (NOT_RUN)'),
    (r'^every original file, byte for byte$', '원래 파일 전부 (바이트 그대로)'),
    (r'^UNAVAILABLE: a sealed agent has no Studio mapping$', '사용 불가: 봉인한 에이전트는 Studio로 변환하지 않음'),
    (r'^UNAVAILABLE: sealed nodes have no Studio mapping$', '사용 불가: 봉인한 노드는 Studio로 변환하지 않음'),
    (r'^UNAVAILABLE: no Studio conversion$', '사용 불가: Studio 변환 없음'),
    (r'^LangGraph source with sealed nodes \((.+)\); native SDK and model execution NOT_RUN$', r'봉인 노드가 있는 LangGraph 소스 (\1). SDK와 모델은 실행하지 않음 (NOT_RUN)'),
    (r'^OpenAI Agents SDK tool source only; native SDK NOT_RUN$', 'OpenAI Agents SDK 도구 소스만. SDK는 실행하지 않음 (NOT_RUN)'),
    (r'^CrewAI Flow static source only; no SDK/runtime approval$', 'CrewAI Flow 정적 소스만. SDK·실행 승인은 포함하지 않음'),
    (r'^dependency-free Python source; target Python NOT_RUN$', '의존성 없는 Python 소스. 대상 Python은 실행하지 않음 (NOT_RUN)'),
    (r'^UNAVAILABLE: no approved Studio conversion for this SDK tool$', '사용 불가: 이 SDK 도구는 승인된 Studio 변환이 없음'),
    (r'^BLOCKED_PENDING_CONSUMER_CONTRACT; no faithful upper/lower or guard mapping$', 'BLOCKED_PENDING_CONSUMER_CONTRACT: 안전장치를 그대로 옮길 Studio 형식이 아직 없음'),
    (r'^START edge: input type/length guard before transform; inputs above bound now rejected$', 'START 연결: transform 전에 입력 종류·길이 검사. 한도를 넘는 입력은 거부'),
    (r'^agent (.+) \((\S+?)(, copy of (.+))?\): model call SEALED \((.+)\); tools (.+); handoffs (.+); guardrails (.+)$',
     lambda m: '에이전트 %s (%s%s): 모델 호출 봉인 (%s). 도구 %s. 넘겨주기 %s. 가드레일 %s' % (m[1], m[2], ', %s의 복사본' % m[4] if m[4] else '', m[5].replace('SDK default model', 'SDK 기본 모델').replace('chosen in code: ', '코드에서 정함: '),
                                                                           m[6].replace(' (agent as tool)', ' (에이전트를 도구로)').replace(' (hosted)', ' (호스팅)').replace(' (acts locally)', ' (이 컴퓨터에서 동작)') if m[6] != 'none' else '없음',
                                                                           '없음' if m[7] == 'none' else m[7], '없음' if m[8] == 'none' else m[8])),
    (r'^SandboxAgent (.+): the model also runs commands and edits files in the sandbox the code sets up; review that setup$', r'SandboxAgent \1: 모델이 코드가 준비한 샌드박스 안에서 명령을 실행하고 파일을 고칩니다. 그 준비 코드를 확인하세요'),
    (r'^hosted tool (\S+) on (.+): runs at the model provider, NOT_INSPECTED$', r'호스팅 도구 \1 (\2): 모델 제공사 쪽에서 실행, 검사하지 않음 (NOT_INSPECTED)'),
    (r'^(\S+) on (.+): the model acts on this machine through code the folder supplies; review that code$', r'\1 (\2): 모델이 폴더의 코드를 통해 이 컴퓨터에서 직접 동작합니다. 그 코드를 확인하세요'),
    (r'^MCP server (\S+) on (.+): its tools are listed at run time, NOT_INSPECTED$', r'MCP 서버 \1 (\2): 도구 목록이 실행 중에 정해짐, 검사하지 않음 (NOT_INSPECTED)'),
    (r'^(\w+) of (.+) built at run time or outside the folder: (.+), NOT_INSPECTED$', r'\2의 \1 중 실행 중에 만들어지거나 폴더 밖에 있는 것: \3, 검사하지 않음 (NOT_INSPECTED)'),
    (r'^(\w+) of (.+) names the function (\S+), not a recognised tool or agent, NOT_INSPECTED$', r'\2의 \1에 있는 함수 \3은 도구·에이전트로 확인되지 않음, 검사하지 않음 (NOT_INSPECTED)'),
    (r'^orchestration: (\S+) \((\S+)\) runs (.+?)( \(not resolved to an Agent\))?$', lambda m: '실행 흐름: %s (%s)이 %s 실행%s' % (m[1], m[2], m[3], ' (에이전트로 확인되지 않음)' if m[4] else '')),
    (r'^tool (.+) \((\S+)\): takes no model input$', r'도구 \1 (\2): 모델이 채우는 값 없음'),
    (r'^tool (.+?) \((\S+)\): the model fills (.+?); (.+?)( \(not attached to an Agent in the source\))?$',
     lambda m: '도구 %s (%s): 모델이 채우는 값 %s. %s%s' % (m[1], m[2], m[3], '파일·네트워크·SQL·코드 실행으로 이어지는 호출 없음' if m[4] == 'no file, network, SQL or code call found from them'
                                                     else '; '.join(re.sub(r'^reaches (.+?) call (.+) at (\S+)$', lambda r: '%s 호출 %s (%s)에 닿음' % ({'file': '파일', 'network': '네트워크', 'SQL': 'SQL', 'code/shell': '코드·셸', 'external library': '외부 라이브러리(안은 따라가지 않음)'}.get(r[1], r[1]), r[2], r[3]), part)
                                                                    for part in m[4].split('; ')), ' (소스에서 어떤 에이전트에도 붙어 있지 않음)' if m[5] else '')),
    (r'^no Agent\(\.\.\.\) call found in the source; agent graph NOT_INSPECTED$', '소스에서 Agent(...)를 찾지 못함. 에이전트 구조 검사하지 않음 (NOT_INSPECTED)'),
    (r'^original files$', '원래 파일'), (r'^other files$', '그 밖의 파일'), (r'^comments$', '주석'),
    (r'^(exact )?dependency pin$', '고정된 의존성 버전'),
    (r'^sealed SDK agent; the exact profile refused it: (\S+)$', r'봉인 SDK 에이전트 (정해진 형태 검사는 \1로 맞지 않음)'),
    (r'^sealed SDK agent$', '봉인 SDK 에이전트'),
    (r'^text data file$', '텍스트 데이터 파일'),
    (r'^binary file the code names, not inspected$', '코드가 이름으로 가리키는 바이너리 파일, 검사하지 않음'),
    (r'^web front end folder, not read$', '웹 프론트엔드 폴더, 읽지 않음'),
    (r'^infrastructure or deployment folder, not read$', '인프라·배포 폴더, 읽지 않음'),
    (r'^scripts folder, not read$', '스크립트 폴더, 읽지 않음'),
    (r'^notebooks folder, not read$', '노트북 폴더, 읽지 않음'),
    (r'^pictures and assets folder, not read$', '그림·자산 폴더, 읽지 않음'),
    (r'^sandbox folder, not read$', '샌드박스 폴더, 읽지 않음'),
    (r'^editor settings folder, not read$', '편집기 설정 폴더, 읽지 않음'),
    (r'^not part of the agent folder, not read$', '에이전트가 쓰지 않는 폴더, 읽지 않음'),
    (r'^separate project with its own pyproject\.toml, not read$', '자체 pyproject.toml이 있는 별도 프로젝트, 읽지 않음'),
    (r'^not part of a Python agent, (\d+) bytes, not read$', r'Python 에이전트가 쓰지 않는 파일, \1바이트, 읽지 않음'),
    (r'^not part of a Python agent, not read$', 'Python 에이전트가 쓰지 않는 파일, 읽지 않음'),
    (r'^file, (\d+) bytes, not read$', r'파일, \1바이트, 읽지 않음'),
    (r'^file, (\d+) bytes$', r'파일, \1바이트'),
    (r'^file, not read$', '파일, 읽지 않음'),
    (r'^directory, not read$', '폴더, 읽지 않음'),
    (r'^kept: (.+)$', r'넣음: \1'),
    (r'^named by (.+)$', r'\1에서 이름으로 가리킴'),
)]


def say(text):
    """The Korean wording of one statement, or the statement itself; a left-out reason is said part by part."""
    def one(part):
        for pattern, wording in RULES:
            if pattern.match(part): return pattern.sub(wording, part)
        return part
    whole = one(text)
    return whole if whole != text else '; '.join(one(part) for part in text.split('; '))


def heading(key):
    return HEADINGS.get(key, key)
