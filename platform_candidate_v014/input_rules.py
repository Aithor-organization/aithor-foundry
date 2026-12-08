"""Optional input rule for every source-profile guard: refuse invisible and control characters.

Bidirectional overrides, zero-width characters and Unicode tag characters can carry text a human reviewer does not see
(prompt injection by invisible text, OWASP ASI01). The rule is a fixed code-point table rather than the interpreter's
Unicode database, so the generated guard and this module decide identically on every Python version.
TAB, LF and CR stay allowed. Not covered: homoglyphs, variation selectors and visible prompt text.
Legitimate text that uses ZWJ (emoji sequences) or ZWNJ (Persian and other scripts) is refused while the rule is on.
"""
import ast
from .dependencies import Blocked

RULE = 'reject_invisible'
RANGES = ((0x0000, 0x0008), (0x000B, 0x000C), (0x000E, 0x001F), (0x007F, 0x009F), (0x00AD, 0x00AD), (0x061C, 0x061C),
          (0x180E, 0x180E), (0x200B, 0x200F), (0x202A, 0x202E), (0x2060, 0x2064), (0x2066, 0x206F), (0xFEFF, 0xFEFF),
          (0xFFF9, 0xFFFB), (0xE0000, 0xE007F))


def visible(text):
    """Text for an approval screen: a character that does not print (escape sequences, bidirectional overrides, zero-width)
    is spelled out, so reviewed source cannot rewrite the screen it is reviewed on."""
    return ''.join(c if c.isprintable() or c in '\n\t' else ascii(c)[1:-1] for c in str(text))


def rejects(text):
    return any(low <= ord(char) <= high for char in text for low, high in RANGES)


def clause(expression, indent):
    """Source lines of the extra guard condition (`or any(...)`), evaluated only after `expression` is known to be a str."""
    pad = ' ' * indent
    pairs = ['(%s, %s)' % (hex(low), hex(high)) for low, high in RANGES]
    rows = [', '.join(pairs[i:i + 7]) for i in range(0, len(pairs), 7)]
    return (pad + 'or any(low <= ord(char) <= high for char in ' + expression + '\n'
            + pad + '       for low, high in (' + (',\n' + pad + '                         ').join(rows) + '))')


def check_fixtures(fixtures, invisible):
    if invisible and any(rejects(case['input']['input']) for case in fixtures): raise Blocked('FIXTURE_REJECTED_BY_INPUT_RULES')


def mark(report, invisible):
    """Recheck result with the rule named in its input_guard when the rule is on; unchanged otherwise."""
    if invisible: report['input_guard']['input_rules'] = describe()
    return report


def describe():
    """The rule as recorded in the plan and the runtime policy."""
    return {'rule': RULE, 'reject_codepoint_ranges': [[low, high] for low, high in RANGES], 'allowed_controls': [9, 10, 13]}


def only_changed(before, after, name):
    """Independent of propose(): the same files, and every file but `name` byte for byte."""
    if set(after) != set(before) or any(after[k] != before[k] for k in before if k != name): raise Blocked('CANDIDATE_FILES_CHANGED')


def parses(source):
    """The patched source must still be Python. Lines are inserted by position, and a definition line continued with a
    backslash leaves no line to insert into; that is a refusal, not a crash."""
    try: ast.parse(source)
    except (SyntaxError, ValueError): raise Blocked('CANDIDATE_LAYOUT_UNSUPPORTED: the guard cannot be inserted at this line (e.g. a line continued with a backslash)') from None


def selected(plan):
    """Whether a plan turned the rule on. A plan may carry only the exact current description."""
    rules = plan.get('input_rules')
    if rules is None: return False
    if rules != describe(): raise Blocked('INPUT_RULES_UNSUPPORTED')
    return True
