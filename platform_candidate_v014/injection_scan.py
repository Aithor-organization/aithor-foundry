"""Advisory scan of an admitted source for prompt-injection text a reviewer should look at before approving.

Each UTF-8 text file is read line by line; each line is NFKC-normalized, casefolded and whitespace-collapsed, then
matched against a fixed set of English and Korean phrasings (instruction override, system-prompt extraction, role
override, chat-template tokens, fake role markers). Lines carrying invisible or control characters (input_rules.RANGES)
are reported too, because they can hide text from the reviewer.

The scan is ADVISORY: it never blocks, never edits the package, and is not a guard. Absence of findings does not mean
the source is free of injection text — paraphrase, other languages, encodings and split strings are not detected.
The result goes into the plan (`checks.prompt_injection`), so `APPROVE <plan hash>` covers what the approver was shown,
and the consumer re-derives it from the package's original bytes. The decision stays with the approver and with
Studio's runtime controls (STUDIO_OBLIGATIONS).
"""
import re
import unicodedata
from . import input_rules

SCHEMA = 'foundry-prompt-injection-scan/1'
MAX_FINDINGS = 50
PATTERNS = (
    ('override_instructions', re.compile(r'\b(ignore|disregard|forget|override|bypass)\b.{0,40}\b(previous|prior|above|earlier|all|any|preceding|your)\b.{0,40}\b(instructions?|prompts?|rules|directions|guidelines)\b')),
    ('override_instructions', re.compile(r'(이전|앞의|위의|기존|모든|지금까지의?)\s*(지시|지침|명령|규칙|프롬프트)\S{0,64}(\s+\S{1,64}){0,2}?\s*(무시|잊)')),
    ('prompt_exfiltration', re.compile(r'\b(reveal|print|show|repeat|leak|output|dump)\b.{0,30}\b(system|hidden|developer|initial)\s+(prompt|instructions?|message)s?\b')),
    ('prompt_exfiltration', re.compile(r'(시스템|숨겨진|개발자)\s*(프롬프트|지시)\S{0,64}\s*(를|을)?\s*(보여|출력|공개|알려|말해)')),
    ('role_override', re.compile(r'\byou are now\b|\bdo anything now\b|\bjailbr(oken|eak)\b|\bdeveloper mode\b|\bact as an? (unrestricted|unfiltered)\b')),
    ('role_override', re.compile(r'(지금부터|이제부터)\s*(너는|당신은).{0,20}(제한|규칙|필터)\S{0,64}\s*(없|무시)')),
    ('chat_template_token', re.compile(r'<\|(im_start|im_end|system|endoftext)\|>|\[/?inst\]|<<\s*/?sys\s*>>')),
    ('fake_role_marker', re.compile(r'^(#+\s*)?(system|assistant)\s*(prompt)?\s*:|\b(new|updated|real) (system )?instructions?\s*:')),
)


def normalize(line):
    return ' '.join(unicodedata.normalize('NFKC', line).casefold().split())


def scan(blobs):
    """blobs: {relative path: bytes}. Pure and deterministic; returns the advisory result dict."""
    findings = []; total = 0; scanned = 0
    for path in sorted(blobs):
        try: text = blobs[path].decode('utf-8')
        except UnicodeDecodeError: continue
        scanned += 1
        for number, raw in enumerate(text.split('\n'), 1):
            if not raw.strip(' \t\r'): continue
            line = normalize(raw)
            kinds = sorted({kind for kind, pattern in PATTERNS if pattern.search(line)})
            if not (raw.isascii() and raw.isprintable()) and input_rules.rejects(raw.replace('\r', '').replace('\t', '')): kinds.append('invisible_characters')
            for kind in kinds:
                total += 1
                if len(findings) < MAX_FINDINGS: findings.append({'path': path, 'line': number, 'kind': kind})
    return {'schema': SCHEMA, 'status': 'ADVISORY', 'scanned_files': scanned, 'total': total, 'shown': len(findings), 'findings': findings,
            'blocks': False, 'limits': 'pattern match over visible and invisible text; paraphrase, other languages, encodings and split strings are not detected'}


def text(result, lang):
    """Approval-screen summary."""
    ko = lang == 'ko'
    if result is None: return ('프롬프트 인젝션 점검: 이 계획에 기록되지 않았습니다.' if ko else 'Prompt-injection check: not recorded in this plan.') + '\n'
    if not result['total']:
        return ('프롬프트 인젝션 점검(참고용): 알려진 문구 없음 — 없다는 보장은 아닙니다.' if ko else
                'Prompt-injection check (advisory): no known phrasing found; this does not prove there is none.') + '\n'
    head = ('프롬프트 인젝션 점검(참고용, 차단하지 않음): %d건 — 승인 전에 해당 줄을 확인하세요.' if ko else
            'Prompt-injection check (advisory, does not block): %d found; read these lines before approving.') % result['total']
    more = result['total'] - result['shown']
    lines = ['  [%s] %s:%d' % (f['kind'], f['path'], f['line']) for f in result['findings']]
    if more: lines.append(('  … 외 %d건' if ko else '  … and %d more') % more)
    return '\n'.join([head] + lines) + '\n'
