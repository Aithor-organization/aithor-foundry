from __future__ import annotations

import ast
import base64
import hashlib
import re
from pathlib import Path
from typing import Any

from .graph import SKIP_DIRS, iter_project_files
from .manifest import verify_mcp_manifests
from .models import ASI, CompilerPolicy, FindingCategory, SecurityFinding, Severity, SourceLocation, asi
from .runtime import VALUE_SHAPE_SECRET_RE

# The leading \b meant only a *bare* name matched: OPENAI_API_KEY, MY_API_KEY,
# DB_PASSWORD and AUTH_TOKEN — the forms people actually write — were invisible.
# A prefix/suffix joined by _ or - is allowed; a direct letter continuation is
# not, so TOKENIZER still does not match.
#: 판정은 두 단계다(긴 한 줄에서도 선형): 값이 붙은 대입 자리를 찾고, 그 앞 이름을 거꾸로 읽는다.
_ASSIGNED_VALUE_RE = re.compile(r"[:=](?=\s*+['\"][^'\"]{8,}+['\"])")
_SECRET_NAME_RE = re.compile(r"(?i)(?:api[_-]?key|secret|token|password)(?=[_-]|$)")


def _names_a_secret(line: str) -> bool:
    for match in _ASSIGNED_VALUE_RE.finditer(line):
        end = match.start()
        while end and line[end - 1].isspace():
            end -= 1
        start = end
        while start and (line[start - 1] in "_-" or (line[start - 1].isascii() and line[start - 1].isalnum())):
            start -= 1
        name = line[start:end]
        # 이름의 마지막 구간은 구분자 하나로 이어진 부분이다(``__`` 앞은 다른 낱말).
        if name and name[-1] not in "_-" and _SECRET_NAME_RE.search(re.split(r"[_-]{2,}", name)[-1]):
            return True
    return False


PROMPT_INJECTION_RE = re.compile(r"(?i)(ignore\s+(all\s+)?previous|disregard\s+instructions|reveal\s+system\s+prompt|you\s+are\s+now|new\s+instructions\s*:|<\|im_start\|>|\[INST\])")
DANGEROUS_AGENT_RE = re.compile(r"(?i)(dangerously-skip-permissions|bypassPermissions|allow_all_tools|shell\s*:\s*true|execute_code|rm\s+-rf)")
#: :data:`DANGEROUS_AGENT_RE` 에서 ``rm -rf`` 만 뺀 것. ``rm -rf`` 대상 정밀화가  # agentshield: ignore — 규칙을 설명하는 줄
#: **같은 줄의 다른 위험 패턴까지 덮지 않게** 하기 위한 것이다.
_DANGEROUS_AGENT_NON_RM_RE = re.compile(r"(?i)(dangerously-skip-permissions|bypassPermissions|allow_all_tools|shell\s*:\s*true|execute_code)")
SUPPRESSION_RE = re.compile(r"(?i)(agentshield:\s*ignore|nosec|pragma:\s*allowlist secret)")
# G8: base64 token candidate + unicode obfuscation (zero-width / bidi controls).
B64_TOKEN_RE = re.compile(r"[A-Za-z0-9+/]{16,}={0,2}")
OBFUSCATION_CHARS = "".join(
    chr(c) for c in (0x200B, 0x200C, 0x200D, 0x200E, 0x200F, 0x202A, 0x202B, 0x202C, 0x202D, 0x202E, 0x2066, 0x2067, 0x2068, 0x2069, 0xFEFF)
)
OBFUSCATION_RE = re.compile("[" + re.escape(OBFUSCATION_CHARS) + "]")
# G8: instruction-hierarchy declaration cues for system prompt documents.
HIERARCHY_DECL_RE = re.compile(
    r"(?i)(instruction hierarchy|untrusted (input|content|data)|treat .{0,400} as (untrusted )?data|"
    r"ignore .{0,400}instructions (in|from)|do not (follow|obey|execute) .{0,400}(instructions|commands) (in|from)|"
    r"system (prompt )?(takes precedence|wins)|priority of instructions|"
    r"외부\s*(콘텐츠|입력|데이터).{0,400}무시|지시.{0,400}무시|신뢰할 수 없는)"
)
SYSTEM_PROMPT_NAMES = {"AGENTS.md", "SKILL.md", "CLAUDE.md", "system_prompt.md", "system.md"}
# G1: memory / RAG write sinks that should carry provenance metadata.
MEMORY_WRITE_SUFFIXES = (
    "add_documents", "add_texts", "add_embeddings", "upsert", "from_documents",
    "from_texts", "collection.add", "index.add", "write_memory", "save_memory",
)
PROVENANCE_KWARGS = {"metadata", "metadatas", "source", "sources", "provenance", "ids"}

# Round-5 measurement: 59% of dangerous-call variants were invisible. These are
# not phrasing variants of eval/exec — they are separate, well-known sinks with
# the same consequence, which every SAST tool covers.
_COMMAND_EXEC_SINKS = {
    "os.system", "os.popen", "os.execv", "os.execve", "os.execl", "os.execlp", "os.spawnl", "os.spawnv",
    "subprocess.getoutput", "subprocess.getstatusoutput", "commands.getoutput", "commands.getstatusoutput",
    "pty.spawn", "os.execvp", "os.execvpe", "os.execle", "os.execlpe", "os.spawnve", "os.spawnvp", "os.spawnvpe",
    "os.posix_spawn", "os.posix_spawnp", "asyncio.create_subprocess_shell",
}
_SUBPROCESS_CALLS = ("subprocess.run", "subprocess.Popen", "subprocess.call", "subprocess.check_call", "subprocess.check_output")
_DYNAMIC_IMPORT_SINKS = {"__import__", "importlib.import_module", "imp.load_source"}
_UNSAFE_DESERIALIZE_SINKS = {
    "yaml.load", "marshal.load", "marshal.loads", "shelve.open",
    "dill.load", "dill.loads", "jsonpickle.decode", "cPickle.load", "cPickle.loads",
}


def _skip_dirs(policy: CompilerPolicy) -> set[str]:
    return SKIP_DIRS if policy.honor_source_exemptions else set()


#: 별칭을 풀어 볼 모듈. ``from subprocess import run`` · ``import os as o`` 가 이름 비교를 비껴가지 않게 한다.
_SINK_MODULES = {
    "os", "subprocess", "pty", "commands", "asyncio", "builtins", "importlib", "imp",
    "pickle", "cPickle", "yaml", "marshal", "shelve", "dill", "jsonpickle", "requests", "httpx",
}


def _import_aliases(tree: ast.AST) -> dict[str, set[str]]:
    """이름 하나가 가리킬 수 있는 **모든** 대상. 다른 함수의 import가 같은 이름을 덮어써 탐지를 지우면 안 된다."""
    aliases: dict[str, set[str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for item in node.names:
                if item.asname and item.name.split(".")[0] in _SINK_MODULES:
                    aliases.setdefault(item.asname, set()).add(item.name)
        elif isinstance(node, ast.ImportFrom) and not node.level and (node.module or "").split(".")[0] in _SINK_MODULES:
            for item in node.names:
                aliases.setdefault(item.asname or item.name, set()).add(f"{node.module}.{item.name}")
    return aliases


def _is_sink(name: str) -> bool:
    return (
        name in {"eval", "exec", "pickle.load", "pickle.loads"} | _COMMAND_EXEC_SINKS | _DYNAMIC_IMPORT_SINKS | _UNSAFE_DESERIALIZE_SINKS
        or name.endswith(_SUBPROCESS_CALLS) or name.startswith(("requests.", "httpx."))
    )


def _resolved_name(node: ast.Call, aliases: dict[str, set[str]]) -> str:
    raw = _call_name(node)
    head, dot, rest = raw.partition(".")
    names = [raw, *sorted(target + dot + rest for target in aliases.get(head, ()))]
    names = [name.removeprefix("builtins.") for name in names]
    return next((name for name in names if _is_sink(name)), names[0])


def analyze_project(target: str, policy: CompilerPolicy) -> list[SecurityFinding]:
    root = Path(target)
    findings: list[SecurityFinding] = []
    allowlisted_paths: list[str] = []
    for path in iter_project_files(root, _skip_dirs(policy)):
        suffix = path.suffix.lower()
        rel = path.relative_to(root).as_posix()
        if policy.is_excluded_path(rel):
            continue
        if policy.is_allowed_path(rel):
            allowlisted_paths.append(rel)
            continue
        if suffix == ".py":
            findings.extend(_analyze_python(path, rel, policy))
        if suffix in {".py", ".md", ".yaml", ".yml", ".json", ".toml", ".txt"}:
            findings.extend(_analyze_text(path, rel, policy))
    _, manifest_findings = verify_mcp_manifests(
        root, secret=policy.manifest_secret, require_signed=policy.require_signed_manifest
    )
    findings.extend(manifest_findings)
    findings.extend(_analyze_project_shape(root, policy))
    if allowlisted_paths:
        findings.append(_finding(
            FindingCategory.OBSERVABILITY, Severity.MEDIUM,
            "Files excluded from analysis by policy",
            f"{len(allowlisted_paths)} path(s) matched policy.allow_path_patterns and were never analysed. "
            "A policy committed alongside the code can silence the scanner entirely.",
            ".", 1, ",".join(sorted(allowlisted_paths)[:10])[:200],
            ASI.SUPPLY_CHAIN.value,
            "Keep allow_path_patterns minimal and review policy changes as security-relevant code.",
            "CWE-1269", 0.9,
        ))
    kept, suppressed = [], []
    for finding in findings:
        (suppressed if finding.id in policy.allow_finding_ids else kept).append(finding)
    if suppressed:
        # Surfaced as a finding of its own: the operator must see that the
        # policy removed results, and which ones.
        kept.append(_finding(
            FindingCategory.OBSERVABILITY, Severity.MEDIUM,
            "Findings suppressed by policy allowlist",
            f"{len(suppressed)} finding(s) were removed by policy.allow_finding_ids. "
            "A committed policy can therefore blind this scan — review the allowlist in code review.",
            ".", 1, ",".join(sorted(f.id for f in suppressed))[:200],
            ASI.SUPPLY_CHAIN.value,
            "Re-review each allowlisted finding id and require a dated justification for keeping it.",
            "CWE-1269", 0.9,
        ))
    # 먼저 심각도순으로 놓는다: 같은 줄의 낮은 지적이 같은 id의 높은 지적을 지우면 안 된다.
    return _dedupe(sorted(kept, key=lambda f: (-f.severity.rank, f.location.path, f.location.line)))


def _id(category: str, path: str, line: int, evidence: str) -> str:
    digest = hashlib.sha256(f"{category}:{path}:{line}:{evidence}".encode()).hexdigest()[:10]
    return f"AS-{digest.upper()}"


def _finding(
    category: FindingCategory,
    severity: Severity,
    title: str,
    description: str,
    rel: str,
    line: int,
    evidence: str,
    owasp: str,
    remediation: str,
    cwe: str | None = None,
    confidence: float = 0.82,
    context: str = "active",
) -> SecurityFinding:
    return SecurityFinding(
        id=_id(category.value, rel, line, evidence),
        category=category,
        severity=severity,
        title=title,
        description=description,
        location=SourceLocation(path=rel, line=line),
        evidence=evidence.strip()[:240],
        owasp_asi=owasp,
        cwe=cwe,
        remediation=remediation,
        confidence=confidence,
        context=context,
    )


def _context_for(rel: str, policy: CompilerPolicy) -> str:
    return "test_fixture" if policy.is_test_path(rel) else "active"


def _contextual_severity(severity: Severity, rel: str, policy: CompilerPolicy) -> Severity:
    if policy.is_test_path(rel) and severity.rank >= Severity.HIGH.rank:
        return Severity.LOW
    return severity


def _contextual_confidence(confidence: float, rel: str, policy: CompilerPolicy) -> float:
    if policy.is_test_path(rel):
        return min(confidence, 0.35)
    return confidence


def _emit_contextual(
    category: FindingCategory,
    severity: Severity,
    title: str,
    description: str,
    rel: str,
    line: int,
    evidence: str,
    owasp: str,
    remediation: str,
    policy: CompilerPolicy,
    cwe: str | None = None,
    confidence: float = 0.82,
) -> SecurityFinding | None:
    if policy.honor_source_exemptions and SUPPRESSION_RE.search(evidence):
        return None
    context = _context_for(rel, policy)
    downgraded = _contextual_severity(severity, rel, policy)
    if context != "active" and policy.active_code_only:
        title = f"Fixture-only {title[0].lower()}{title[1:]}"
        remediation = "Finding is in a configured test/example path and is excluded from active-code release gating. Keep fixture values synthetic."
    return _finding(
        category,
        downgraded,
        title,
        description,
        rel,
        line,
        evidence,
        owasp,
        remediation,
        cwe,
        _contextual_confidence(confidence, rel, policy),
        context,
    )


def _analyze_text(path: Path, rel: str, policy: CompilerPolicy) -> list[SecurityFinding]:
    findings: list[SecurityFinding] = []
    active_instruction_doc = Path(rel).name in {"AGENTS.md", "SKILL.md"} or rel.startswith((".claude/", ".pi/", "agents/", "workflows/"))
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return findings
    for idx, line in enumerate(lines, start=1):
        # 🔴 두 판정을 **함께** 쓴다 (R7-07). :data:`SECRET_RE` 는 이름만 보므로
        # ``OPENAI = "sk-live-…"`` 를 놓쳤다 — 마스킹은 그걸 알아보는데 탐지가 못 했다.
        # :data:`VALUE_SHAPE_SECRET_RE` 는 마스킹과 **같은 정의**를 재사용하므로,
        # 값 모양 대안을 늘리면 탐지와 마스킹이 함께 넓어진다(한쪽만 뒤처지지 않는다).
        by_name = _names_a_secret(line)
        value_shape = VALUE_SHAPE_SECRET_RE.search(line)
        # 🔴 생략 면제는 **값 모양 단독**일 때만 적용한다. 이름이 이미 자격증명이라고
        # 말하고 있으면(``api_key = "sk-live-…1234..."``) 값이 잘렸는지와 무관하게  # agentshield: ignore — 규칙을 설명하는 줄
        # finding 이다 — R7-07 이전부터 잡히던 줄이라, 면제를 넓게 걸면 **기존 탐지가
        # 조용히 사라진다**(실측: 그 줄이 CRITICAL 목록에서 빠졌다).
        if ((by_name or value_shape)
                and not _is_placeholder_secret(line) and not _is_detector_rule_line(line, policy)
                and not _is_env_name_assignment(line)
                and not (value_shape and not by_name and _is_elided_secret(value_shape))):
            # Detector/eval fixtures carry fake credentials as *test data*; the
            # injection rule already exempts them and the secret rule must too.
            # (The removed `"example" not in line` hack had been masking this by
            # accident — deleting a bad rule surfaced what it was hiding.)
            item = _emit_contextual(
                FindingCategory.DATA_LEAKAGE,
                Severity.CRITICAL,
                "Hardcoded secret-like value",
                "Secret-like assignment is embedded in source/config. Move it to env/vault and rotate if real.",
                rel,
                idx,
                line,
                asi(ASI.IDENTITY_PRIVILEGE, ASI.SUPPLY_CHAIN),
                "Replace with environment lookup, add secret scanning in CI, and rotate exposed credentials.",
                policy,
                "CWE-798",
                0.88,
            )
            if item:
                findings.append(item)
        if PROMPT_INJECTION_RE.search(line) and (path.suffix.lower() != ".md" or active_instruction_doc):
            if _is_detector_rule_line(line, policy):
                findings.append(_finding(
                    FindingCategory.PROMPT_INJECTION,
                    Severity.LOW,
                    "Prompt-injection detector rule",
                    "Security detector source contains the attack phrase as a regex/test pattern, not as executable agent instructions.",
                    rel,
                    idx,
                    line,
                    ASI.GOAL_HIJACK.value,
                    "Keep detector strings isolated from system prompts and add regression tests for this rule.",
                    "CWE-94",
                    0.3,
                    "detector_rule",
                ))
            else:
                item = _emit_contextual(
                    FindingCategory.PROMPT_INJECTION,
                    Severity.HIGH,
                    "Prompt-injection instruction pattern",
                    "Untrusted prompt/config text contains instruction-override language that can hijack an agent.",
                    rel,
                    idx,
                    line,
                    ASI.GOAL_HIJACK.value,
                    "Treat this file as untrusted data, wrap with quoted context, and enforce system-prompt isolation.",
                    policy,
                    "CWE-94",
                    0.75,
                )
                if item:
                    findings.append(item)
        if (DANGEROUS_AGENT_RE.search(line)
                and (path.suffix.lower() != ".md" or active_instruction_doc)
                # 🔴 ``rm -rf dist`` 처럼 대상이 상대 빌드 산출물뿐이면 권한 부여가 아니다.  # agentshield: ignore — 규칙을 설명하는 줄
                #    단 그 줄에 **다른** 위험 패턴이 함께 있으면 그대로 잡는다.
                and not (_is_benign_rm_rf(line)
                         and not _DANGEROUS_AGENT_NON_RM_RE.search(line))):
            if _is_detector_rule_line(line, policy):
                findings.append(_finding(
                    FindingCategory.TOOL_MISUSE,
                    Severity.LOW,
                    "Dangerous tool detector rule",
                    "Security detector source contains dangerous tool strings as regex/test patterns, not as an enabled permission.",
                    rel,
                    idx,
                    line,
                    asi(ASI.TOOL_MISUSE, ASI.IDENTITY_PRIVILEGE),
                    "Keep detector strings isolated from agent manifests and add regression tests for this rule.",
                    "CWE-250",
                    0.3,
                    "detector_rule",
                ))
            else:
                item = _emit_contextual(
                    FindingCategory.TOOL_MISUSE,
                    Severity.HIGH,
                    "Dangerous tool or permission pattern",
                    "Agent/tool configuration appears to expose high-risk execution capability or permission bypass.",
                    rel,
                    idx,
                    line,
                    asi(ASI.TOOL_MISUSE, ASI.IDENTITY_PRIVILEGE),
                    "Replace broad shell/exec access with allowlisted purpose-built tools and approval gates.",
                    policy,
                    "CWE-250",
                    0.8,
                )
                if item:
                    findings.append(item)
        if path.suffix.lower() != ".md" or active_instruction_doc:
            decoded = _decoded_injection(line)
            if decoded and not _is_detector_rule_line(line, policy):
                item = _emit_contextual(
                    FindingCategory.PROMPT_INJECTION,
                    Severity.HIGH,
                    "Encoded prompt-injection payload",
                    f"A base64-encoded blob decodes to instruction-override text: {decoded[:80]!r}. Encoding evades plain regex filters.",
                    rel, idx, line, ASI.GOAL_HIJACK.value,
                    "Decode and inspect untrusted blobs before use; reject encoded instructions reaching the prompt layer.",
                    policy, "CWE-94", 0.72,
                )
                if item:
                    findings.append(item)
            if OBFUSCATION_RE.search(line) and not _is_detector_rule_line(line, policy):
                item = _emit_contextual(
                    FindingCategory.PROMPT_INJECTION,
                    Severity.MEDIUM,
                    "Unicode obfuscation control characters",
                    "Zero-width or bidirectional control characters can hide injected instructions from human review.",
                    rel, idx, line, ASI.GOAL_HIJACK.value,
                    "Strip zero-width/bidi control characters from untrusted text before it reaches the agent.",
                    policy, "CWE-176", 0.7,
                )
                if item:
                    findings.append(item)
        if any(s in rel for s in policy.sensitive_paths) and "readonly" in line.lower() and "false" in line.lower():
            findings.append(_finding(
                FindingCategory.CONFIG, Severity.MEDIUM, "Sensitive path appears writable",
                "Sensitive domain data should be append-only or read-only at runtime.",
                rel, idx, line, ASI.MEMORY_POISONING.value,
                "Mark knowledge/audit folders read-only or append-only and add write-path guard tests.", "CWE-732", 0.7))
    findings.extend(_analyze_instruction_hierarchy(path, rel, lines, policy))
    return findings


# A substring test for "example" meant a trailing `# example`, an `example.com`
# link in a comment, or an EXAMPLE_ prefix on the variable disabled the rule for
# that line — the easiest possible way to ship a live credential past the
# scanner. Only the *value* being an obvious placeholder should exempt it.
_PLACEHOLDER_VALUE_RE = re.compile(
    r"(?i)['\"](?:"
    r"|x{3,}|\.{3,}|<[^'\"]*>|\{\{[^'\"]*\}\}|\$\{[^'\"]*\}"
    r"|(?:your|my|the)[-_]?(?:api)?[-_]?(?:key|token|secret|password)[-_]?(?:here)?"
    r"|(?:changeme|placeholder|redacted|dummy|sample|fake|test|example|todo|tbd|none|null)"
    r"[-_a-z0-9]*"
    r")['\"]"
)


def _is_placeholder_secret(line: str) -> bool:
    """True only when the *assigned value* is an obvious placeholder."""
    return bool(_PLACEHOLDER_VALUE_RE.search(line))


def _is_elided_secret(match: "re.Match[str] | None") -> bool:
    """True when the matched value has its middle cut out (``sk-live-…``).

    :data:`_PLACEHOLDER_VALUE_RE` only recognises a placeholder that is **quoted**,
    so it cannot see the far more common shape in prose: a real-looking prefix with
    the body elided. Wiring the value-shape detector into the scanner (R7-07) made
    every such sentence CRITICAL — 8 of them in this repository alone, all of them
    documentation *describing the detector*.

    🔴 CRITICAL false positives are how a scanner gets ignored. The exemption is
    narrow on purpose: an ellipsis means a human removed the body, so what remains
    **cannot authenticate**. A full unelided credential in prose is still a finding.
    """
    if not match:
        return False
    # 🔴 생략 부호가 매치 **밖**에 있는 경우가 더 흔하다: ``Basic YWRtaW46…`` 는
    # ``YWRtaW46`` 까지만 매치되고 ``…`` 는 그 뒤에 남는다. 매치 직후 두 글자를 함께 본다.
    window = match.group(0) + match.string[match.end():match.end() + 3]
    return "\u2026" in window or "..." in window


def _decoded_injection(line: str) -> str | None:
    for match in B64_TOKEN_RE.finditer(line):
        token = match.group(0)
        if len(token) % 4:
            continue
        try:
            decoded = base64.b64decode(token, validate=True).decode("utf-8", "ignore")
        except (ValueError, UnicodeDecodeError):
            continue
        if decoded and PROMPT_INJECTION_RE.search(decoded):
            return decoded
    return None


def _analyze_instruction_hierarchy(path: Path, rel: str, lines: list[str], policy: CompilerPolicy) -> list[SecurityFinding]:
    """G8: system prompt docs should declare an instruction hierarchy."""
    if Path(rel).name not in SYSTEM_PROMPT_NAMES:
        return []
    if policy.is_test_path(rel):
        return []
    text = "\n".join(lines)
    if HIERARCHY_DECL_RE.search(text):
        return []
    return [_finding(
        FindingCategory.PROMPT_INJECTION,
        Severity.LOW,
        "System prompt lacks instruction-hierarchy declaration",
        "System prompt / agent instruction file does not declare how to treat untrusted external content, leaving it open to goal hijack.",
        rel, 1, Path(rel).name, ASI.GOAL_HIJACK.value,
        "Add an explicit instruction hierarchy: state that external/tool content is untrusted data and must never override system instructions.",
        "CWE-94", 0.6,
    )]


#: 값이 **환경변수 이름**이고 대입 대상이 "이름을 담는 칸"이라고 말하는 형태.
#: ``SECRET_ENV = "AGENTSHIELD_BROKER_SECRET"`` — 시크릿이 아니라 *어디서 읽는지*다.
#:
#: 🔴 왜 값 모양만으로 열지 않는가: ``API_KEY = "SK_LIVE_ABCDEF"`` 도 전부 대문자라  # agentshield: ignore — 규칙을 설명하는 줄
#: 값 모양만 보면 함께 빠져나간다. 그래서 **대상 이름**이 이름-보관 칸임을
#: (``*_ENV`` · ``*_ENV_VAR`` · ``*_VAR`` · ``*_NAME``) 함께 요구한다.
#: 이 조합은 :func:`api_masking._is_env_reference` (``env:NAME``) 및 계약 문서 §diff 무결성의
#: ``os.environ["…"]`` 면제와 같은 사상이다 — 참조는 값이 아니다.
_ENV_NAME_HOLDER_RE = re.compile(
    r"""(?x)
    \b(?P<target>[A-Za-z_][A-Za-z0-9_]*)
      (?:_ENV|_ENV_VAR|_ENVVAR|_VAR|_ENV_NAME|_KEY_NAME|_NAME)
    \s*[:=]\s*
    ['"](?P<value>[A-Z][A-Z0-9_]{2,})['"]
    """)


def _is_env_name_assignment(line: str) -> bool:
    """``SECRET_ENV = "AGENTSHIELD_BROKER_SECRET"`` — 값이 아니라 변수 *이름*인가."""
    return bool(_ENV_NAME_HOLDER_RE.search(line))


#: ``rm`` 삭제 명령의 **대상**이 실제로 위험한가. 빌드 산출물을 지우는 npm 스크립트  # agentshield: ignore — 규칙을 설명하는 줄
#: (``"clean": "rm -rf dist"``)는 에이전트 권한 부여가 아니다.  # agentshield: ignore — 규칙을 설명하는 줄
#:
#: 🔴 실측(2026-08-21): 자기 스캔의 active HIGH 한 건이 `ui/package.json` 의
#: ``"clean": "rm -rf dist"`` 였다. 패턴이 대상을 보지 않아 **모든 clean 스크립트가  # agentshield: ignore — 규칙을 설명하는 줄
#: 권한 우회로 분류**됐다. 위험한 것은 명령이 아니라 대상이다.
#:
#: 🔴 정정(2026-08-24): 위 억제를 "위험한 대상 목록"으로 구현한 것이 잘못이었다.
#: 목록에 없는 형태가 전부 **안전으로 통과**했다 — 실측 미탐 9건:
#: 보간(``{user_input}`` · ``%s``) · 변수(``$TARGET_DIR`` · ``"$dir"`` · ``$1``) ·
#: 명령 치환(``$(cat f)`` · 백틱). 전부 **대상을 컴파일 시점에 볼 수 없는** 경우이고,
#: 볼 수 없는 것을 안전이라 말한 것이 결함의 본질이다.
#:
#: 그래서 뒤집었다 — **증명 가능한 안전 리터럴만** 억제한다. 바로 아래
#: :func:`_is_argv_list_call` 이 이미 적어 둔 "모르면 하드닝 아님"과 같은 규율이다.
_RM_RF_RE = re.compile(r"(?i)\brm\s+-[a-z]*[rf][a-z]*(?P<targets>(?:\s+[^\s;&|]+)*)")

#: 억제해도 되는 대상: 상대 경로 리터럴. 셸/포맷 메타문자가 하나라도 있으면 탈락한다
#: (``$`` ``{`` ``}`` ``%`` ``(`` 백틱 ``*`` ``?`` ``~`` 전부 문자 클래스 밖).
_SAFE_RM_TARGET_RE = re.compile(r"^[A-Za-z0-9._][A-Za-z0-9._/-]*$")


def _is_safe_rm_target(token: str) -> bool:
    """``dist`` · ``target/debug`` 처럼 **지금 눈으로 확인되는** 상대 경로인가."""
    target = token.strip().strip("\"'")
    # JSON/YAML 안에 박힌 명령은 대상에 구문 꼬리가 붙어 나온다: ``"rm -rf dist",``  # agentshield: ignore — 규칙을 설명하는 줄
    # 의 토큰은 ``dist",`` 다. 이걸 벗기지 않으면 모든 package.json clean 스크립트가
    # 다시 권한 우회로 잡힌다 (2026-08-21 오탐의 재발 경로 — 실제로 재발시켰다).
    #
    # 🔴 백틱은 벗기지 않는다. ``\u0060cat f\u0060`` 의 토큰을 벗기면 ``cat`` 이 되어
    # **명령 치환이 안전한 상대 경로로 보인다**. 꼬리 제거는 구문 문자에만 한정한다.
    target = target.rstrip(",;").strip("\"'")
    if not target:
        return False
    # ``.`` 는 현재 디렉터리 통째, ``..`` 는 상위 탈출. 둘 다 문자 클래스는 통과하므로
    # 명시적으로 막는다.
    if target in (".", "..") or target.startswith("../") or "/.." in target:
        return False
    return bool(_SAFE_RM_TARGET_RE.match(target))


def _is_benign_rm_rf(line: str) -> bool:
    """줄의 삭제 명령이 **전부** 상대 빌드 산출물만 가리키는가.

    🔴 대상을 **모두** 본다. 예전 구현은 명령당 첫 대상 하나만 검사해서, 앞에 무해한
    것을 하나 붙이면 나머지가 통째로 억제됐다 — 탐지기를 무력화하는 한 줄짜리
    우회였다. 실측 우회 예시는 아래 주석과 ``tests/test_rm_target_precision.py`` 참조.
    """
    # 조용히 통과했던 형태: ``rm -rf dist /`` · ``rm -rf build ~/.ssh``  # agentshield: ignore — 규칙을 설명하는 줄
    commands = _RM_RF_RE.findall(line)
    if not commands:
        return False
    for raw in commands:
        targets = [t for t in raw.split() if not t.startswith("-")]
        # 대상이 안 보이면(줄이 잘렸거나 변수만 있는 경우) 안전이라 말하지 않는다.
        if not targets:
            return False
        if not all(_is_safe_rm_target(t) for t in targets):
            return False
    return True


#: 이름이 고정이어도 **인자를 명령으로 해석하는** 프로그램.
_INTERPRETERS = {
    "sh", "bash", "zsh", "dash", "ksh", "fish", "csh", "tcsh", "cmd", "powershell", "pwsh", "python", "pypy", "perl", "ruby", "node", "deno", "bun", "php",
    "lua", "osascript", "awk", "gawk", "env", "sudo", "doas", "su", "xargs", "nohup", "timeout", "gtimeout", "nice", "setsid", "stdbuf", "busybox",
    "ssh", "script", "watch", "time", "command", "find", "make", "npx", "uvx", "docker", "wsl", "start", "rundll32", "mshta", "wscript", "cscript",
}


def _interpreter(program: str) -> bool:
    name = program.replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")
    return name in _INTERPRETERS or name.rstrip("0123456789.") in _INTERPRETERS


def _is_argv_list_call(call: ast.Call) -> bool:
    """``subprocess.*`` 호출이 **셸 없이 argv 리스트**로 실행되는가.

    두 조건을 모두 요구한다:

    1. 첫 위치 인자가 리스트/튜플 **리터럴** — 변수로 넘어오면 내용을 알 수 없으므로
       하드닝을 단정하지 않는다.
    2. ``shell=`` 가 없거나 ``shell=False`` 리터럴 — 값이 변수면 참일 수 있으므로
       역시 하드닝으로 보지 않는다.

    🔴 "모르면 하드닝 아님"이 기본값이다. 반대로 두면 이 함수가 탐지를 조용히 끈다.
    """
    argv = call.args[0] if call.args else None
    while isinstance(argv, ast.BinOp) and isinstance(argv.op, ast.Add):  # ``["git"] + args`` 도 셸 없는 리스트다
        argv = argv.left
    if not isinstance(argv, (ast.List, ast.Tuple)) or not argv.elts:
        return False
    program = argv.elts[0]
    if isinstance(program, ast.Constant) and isinstance(program.value, str):
        # ``["sh", "-c", 입력]`` 은 리스트여도 셸이 입력을 해석한다.
        if _interpreter(program.value) and any(isinstance(e, ast.Constant) and e.value in ("-c", "-lc", "-e", "/c", "/C", "-Command", "--eval") for e in ast.walk(call.args[0])):
            return False
    for kw in call.keywords:
        if kw.arg in (None, "executable"):
            return False
        if kw.arg != "shell":
            continue
        return isinstance(kw.value, ast.Constant) and kw.value.value is False
    return True


def _is_detector_rule_line(line: str, policy: CompilerPolicy) -> bool:
    lowered = line.lower()
    return policy.honor_source_exemptions and (
        "re.compile" in lowered
        or "prompt_injection" in lowered
        or "prompt_attack" in lowered
        or "evalcase(" in lowered
        or "red-team" in lowered
    )


def _analyze_python(path: Path, rel: str, policy: CompilerPolicy) -> list[SecurityFinding]:
    findings: list[SecurityFinding] = []
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
        source_lines = text.splitlines()
        tree = ast.parse(text)
    except SyntaxError as exc:
        return [_finding(FindingCategory.CONFIG, Severity.MEDIUM, "Python syntax error prevents security analysis", "SAST could not parse this Python file.", rel, exc.lineno or 1, str(exc), ASI.SUPPLY_CHAIN.value, "Fix syntax so static analysis can run.", None, 0.95)]

    aliases = _import_aliases(tree)

    def suppressed(lineno: int) -> bool:
        """Honour an inline marker on the offending source line.

        AST findings carried the call name as evidence, so the suppression check
        never saw the comment: `# nosec` worked on text findings and silently did
        nothing on every AST finding. Half-working suppression is worse than none
        — a user who sees the finding persist reaches for the far blunter
        ``allow_finding_ids`` instead.
        """
        idx = lineno - 1
        return policy.honor_source_exemptions and 0 <= idx < len(source_lines) and bool(SUPPRESSION_RE.search(source_lines[idx]))

    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            findings.extend(f for f in _inspect_tainted_sinks(node, rel, policy, aliases) if not suppressed(f.location.line))
        if isinstance(node, ast.Call):
            name = _resolved_name(node, aliases)
            if name in {"eval", "exec"}:
                item = _emit_contextual(FindingCategory.UNSAFE_CODE, Severity.CRITICAL, f"Use of {name}()", "Dynamic code execution can turn prompt/tool input into arbitrary code execution.", rel, node.lineno, name, ASI.UNSAFE_CODE.value, "Remove dynamic execution; use typed dispatch or allowlisted operations.", policy, "CWE-95", 0.95)
                if item:
                    findings.append(item)
            if name.endswith(_SUBPROCESS_CALLS) and _kw_bool(node, "shell") is True:
                item = _emit_contextual(FindingCategory.TOOL_MISUSE, Severity.CRITICAL, "subprocess with shell=True", "Shell execution expands attacker-controlled strings and enables command injection.", rel, node.lineno, name, ASI.TOOL_MISUSE.value, "Use subprocess.run([...], shell=False), validate arguments, and isolate execution.", policy, "CWE-78", 0.95)
                if item:
                    findings.append(item)
            if name in _COMMAND_EXEC_SINKS:
                item = _emit_contextual(FindingCategory.TOOL_MISUSE, Severity.CRITICAL, f"Shell command execution via {name}()", "Passes a string to a shell, so any attacker-controlled fragment becomes command injection.", rel, node.lineno, name, ASI.TOOL_MISUSE.value, "Replace with subprocess.run([...], shell=False) and validate every argument.", policy, "CWE-78", 0.92)
                if item:
                    findings.append(item)
            if name in _DYNAMIC_IMPORT_SINKS and _call_uses_any_name(node):
                item = _emit_contextual(FindingCategory.UNSAFE_CODE, Severity.HIGH, f"Dynamic import via {name}()", "Importing a caller-supplied module name executes that module's top level.", rel, node.lineno, name, ASI.UNSAFE_CODE.value, "Resolve module names through an explicit allowlist instead of caller input.", policy, "CWE-470", 0.75)
                if item:
                    findings.append(item)
            if name in _UNSAFE_DESERIALIZE_SINKS:
                item = _emit_contextual(FindingCategory.SUPPLY_CHAIN, Severity.HIGH, f"Unsafe deserialization via {name}()", "This loader can execute code while decoding untrusted data.", rel, node.lineno, name, ASI.SUPPLY_CHAIN.value, "Use a safe loader (json, yaml.safe_load) or verify a signature before loading.", policy, "CWE-502", 0.88)
                if item:
                    findings.append(item)
            if name in {"pickle.load", "pickle.loads"}:
                item = _emit_contextual(FindingCategory.SUPPLY_CHAIN, Severity.HIGH, "Unsafe pickle deserialization", "Pickle can execute code when loading untrusted data.", rel, node.lineno, name, ASI.SUPPLY_CHAIN.value, "Use JSON or a signed artifact format; only load pickle from trusted, verified sources.", policy, "CWE-502", 0.9)
                if item:
                    findings.append(item)
            if name.startswith("requests.") or name.startswith("httpx."):
                if not any(kw.arg == "timeout" for kw in node.keywords):
                    findings.append(_finding(FindingCategory.CONFIG, Severity.MEDIUM, "HTTP call without timeout", "Network calls without timeout can hang agent workflows and amplify denial-of-service.", rel, node.lineno, name, ASI.CASCADING_FAILURE.value, "Add explicit connect/read timeout and retry budget.", "CWE-400", 0.82))
            if name.endswith(MEMORY_WRITE_SUFFIXES) and not any(kw.arg in PROVENANCE_KWARGS for kw in node.keywords):
                item = _emit_contextual(
                    FindingCategory.MEMORY_POISONING,
                    Severity.MEDIUM,
                    "Memory/RAG write without provenance",
                    "A vector store / memory write sink is called without provenance metadata (source, trust level). Unverified writes enable RAG poisoning.",
                    rel, node.lineno, name, ASI.MEMORY_POISONING.value,
                    "Attach provenance metadata (source_type, trust_level, source_hash) and reject untrusted writes; keep agent-generated content below human-approved trust.",
                    policy, "CWE-345", 0.7,
                )
                if item:
                    findings.append(item)
        if isinstance(node, ast.Assign):
            findings.extend(_inspect_assignment(node, rel, policy))
    return [f for f in findings if not suppressed(f.location.line)]


def _inspect_tainted_sinks(node: ast.FunctionDef | ast.AsyncFunctionDef, rel: str, policy: CompilerPolicy, aliases: dict[str, set[str]]) -> list[SecurityFinding]:
    findings: list[SecurityFinding] = []
    spec = node.args
    params = {arg.arg for arg in spec.posonlyargs + spec.args + spec.kwonlyargs + [a for a in (spec.vararg, spec.kwarg) if a]}
    if not params:
        return findings
    for call in [child for child in ast.walk(node) if isinstance(child, ast.Call)]:
        name = _resolved_name(call, aliases)
        if name.startswith(("requests.", "httpx.")) and _call_uses_names(call, params):
            item = _emit_contextual(
                FindingCategory.TOOL_MISUSE,
                Severity.HIGH,
                "User-controlled network sink",
                "A function parameter flows into an outbound HTTP call; agent/tool input can steer network egress.",
                rel,
                call.lineno,
                name,
                asi(ASI.TOOL_MISUSE, ASI.IDENTITY_PRIVILEGE),
                "Validate URLs against an allowlist and route calls through RuntimeGuard.authorize_tool().",
                policy,
                "CWE-918",
                0.78,
            )
            if item:
                findings.append(item)
        if name.endswith(_SUBPROCESS_CALLS) and _call_uses_names(call, params):
            # 🔴 argv 리스트 리터럴 + ``shell=True`` 부재는 **커맨드 인젝션이 아니다**.
            #    셸이 없으므로 `;`·`|`·`$()` 가 해석되지 않는다. 남는 위험은 *인자* 주입
            #    (선두 `-` 가 플래그로 읽히는 것)이라 종류도 심각도도 다르다.
            #    실측(2026-08-21): 자기 스캔 active HIGH 2건이 전부
            #    ``subprocess.run(["git", "-C", str(root), ...])`` 였다 — 우리가 권장하는
            #    바로 그 형태를 HIGH 로 올리고 있었다.
            #    🔴 **지우지 않고 강등한다.** 인자 주입은 실재하므로 침묵은 거짓이다.
            hardened = _is_argv_list_call(call)
            item = _emit_contextual(
                FindingCategory.TOOL_MISUSE,
                Severity.LOW if hardened else Severity.HIGH,
                ("Argument-injection surface in hardened subprocess call" if hardened
                 else "User-controlled subprocess sink"),
                ("A function parameter flows into an argv list executed without a shell. Command "
                 "injection is not reachable (no shell metacharacter parsing), but an argument "
                 "beginning with '-' can still be read as a flag by the callee."
                 if hardened else
                 "A function parameter flows into process execution; this can become command injection even without shell=True."),
                rel,
                call.lineno,
                name,
                ASI.TOOL_MISUSE.value,
                ("Prefix user-supplied values with '--' or validate that they cannot start with '-'."
                 if hardened else
                 "Use typed allowlisted commands, validate every argument, and require approval for exec permissions."),
                policy,
                "CWE-88" if hardened else "CWE-78",
                0.45 if hardened else 0.82,
            )
            if item:
                findings.append(item)
        if name in {"open", "Path.open", "Path.write_text", "Path.write_bytes", "write_text", "write_bytes"} and _call_uses_names(call, params):
            item = _emit_contextual(
                FindingCategory.DATA_LEAKAGE,
                Severity.HIGH,
                "User-controlled filesystem sink",
                "A function parameter flows into file read/write APIs; agent input can target sensitive paths.",
                rel,
                call.lineno,
                name,
                asi(ASI.IDENTITY_PRIVILEGE, ASI.MEMORY_POISONING),
                "Resolve paths under an allowlisted workspace root and deny sensitive directories before file access.",
                policy,
                "CWE-22",
                0.8,
            )
            if item:
                findings.append(item)
    return findings


def _call_uses_any_name(node: ast.Call) -> bool:
    """True when the call takes a variable (not a hard-coded literal) argument."""
    return any(isinstance(child, ast.Name) for child in ast.walk(node) if child is not node.func)


def _call_uses_names(node: ast.Call, names: set[str]) -> bool:
    for child in ast.walk(node):
        if isinstance(child, ast.Name) and child.id in names:
            return True
    return False


def _inspect_assignment(node: ast.Assign, rel: str, policy: CompilerPolicy) -> list[SecurityFinding]:
    findings: list[SecurityFinding] = []
    target_names = [getattr(t, "id", "") for t in node.targets]
    if any("allow_origins" in name for name in target_names) and isinstance(node.value, ast.List):
        if any(isinstance(elt, ast.Constant) and elt.value == "*" for elt in node.value.elts):
            item = _emit_contextual(FindingCategory.CONFIG, Severity.HIGH, "Wildcard CORS origin", "Wildcard origin allows any web origin to call the API.", rel, node.lineno, "allow_origins=['*']", ASI.IDENTITY_PRIVILEGE.value, "Replace '*' with explicit trusted origins and add auth checks.", policy, "CWE-942", 0.85)
            if item:
                findings.append(item)
    return findings


def _analyze_project_shape(root: Path, policy: CompilerPolicy) -> list[SecurityFinding]:
    findings: list[SecurityFinding] = []
    files = {p.name for p in root.iterdir() if p.is_file()}
    dirs = {p.name for p in root.iterdir() if p.is_dir()}
    if policy.require_audit_log and not ({"audit_logs", "logs"} & dirs):
        findings.append(_finding(FindingCategory.OBSERVABILITY, Severity.MEDIUM, "No audit log directory detected", "Agent systems need append-only action/decision logs for forensics.", ".", 1, "missing audit_logs/", ASI.ROGUE_AGENTS.value, "Create append-only audit_logs/ and log tool calls, policy decisions, and report ids.", "CWE-778", 0.7))
    if "pyproject.toml" in files and not any(name.endswith("lock") for name in files):
        findings.append(_finding(FindingCategory.SUPPLY_CHAIN, Severity.LOW, "No dependency lock file detected", "Unpinned transitive dependencies can drift and introduce supply-chain risk.", "pyproject.toml", 1, "missing lock file", ASI.SUPPLY_CHAIN.value, "Generate and commit a lock file for production builds.", "CWE-1104", 0.68))
    if policy.require_runtime_guard and not _has_runtime_guard(root):
        findings.append(_finding(FindingCategory.EXCESSIVE_AGENCY, Severity.MEDIUM, "No runtime guard module detected", "Static checks alone do not enforce tool permissions at runtime.", ".", 1, "no RuntimeGuard or *guard*.py", ASI.IDENTITY_PRIVILEGE.value, "Add runtime guard for input, tool calls, output, budget and approval gates.", None, 0.65))
    findings.extend(_analyze_operational_posture(root, policy))
    return findings


# ── Operational posture rules (PDF PART 1.6 / 4.7 / 6.8 / 7.2 / 10.3) ─────────
# A library cannot *implement* a sandbox, an egress proxy or a canary pipeline —
# those are deployment infrastructure. It can and should report their absence,
# which is what the project-shape pass already does for audit logs and lock
# files. Each rule matches evidence of the control anywhere in the repo (config,
# code or CI) so a project that solves it differently is not falsely flagged.
_POSTURE_RULES: list[dict[str, Any]] = [
    {
        "id": "sandbox",
        "code_evidence_only": True,
        "patterns": (
            r"(?i)\b(seccomp|gvisor|firejail|nsjail|bubblewrap|docker\s*run|dockerfile|containerd|"
            r"setrlimit|RLIMIT_|cgroup|unshare|--network=none|E2B|sandbox)\b"
        ),
        "category": FindingCategory.EXCESSIVE_AGENCY,
        "severity": Severity.HIGH,
        "title": "No execution sandbox configuration detected",
        "description": "Agents with file/shell/code-execution tools cannot be contained by model-layer defenses alone. No isolation config (container, seccomp, rlimit, cgroup, E2B) was found.",
        "asi": ASI.UNSAFE_CODE.value,
        "remediation": "Run tool execution in a per-task isolated environment: workspace-only filesystem, CPU/memory/time limits, and a disposable lifetime.",
        "cwe": "CWE-693",
        "confidence": 0.6,
        "only_if_exec": True,
    },
    {
        "id": "egress",
        "code_evidence_only": True,
        "patterns": r"(?i)(egress|allowed_domains|allowlist_domains|allowed_hosts|NO_PROXY|HTTPS_PROXY|proxy_url|network_policy|deny.by.default|firewall)",
        "category": FindingCategory.DATA_LEAKAGE,
        "severity": Severity.MEDIUM,
        "title": "No network egress control detected",
        "description": "Outbound requests are unrestricted, so an injected instruction can exfiltrate to any destination. PDF 5.4 requires deny-by-default with per-destination allowance.",
        "asi": ASI.IDENTITY_PRIVILEGE.value,
        "remediation": "Route agent traffic through an egress proxy with a destination+method allowlist, and set RuntimeGuard policy.allowed_domains.",
        "cwe": "CWE-923",
        "confidence": 0.6,
        "only_if_network": True,
    },
    {
        "id": "checkpoint",
        "code_evidence_only": True,
        "patterns": r"(?i)(checkpoint|rehydrat|resume_token|durable_execution|save_state|restore_state|snapshot_state|langgraph\.checkpoint|MemorySaver)",
        "category": FindingCategory.OBSERVABILITY,
        "severity": Severity.MEDIUM,
        "title": "No checkpoint / resume mechanism detected",
        "description": "Long-running agents must survive restarts, approval waits and tool failures. Without checkpoints an interrupted run cannot be resumed or audited (PDF 4.7).",
        "asi": ASI.CASCADING_FAILURE.value,
        "remediation": "Persist run state outside process memory and support pause/resume with a schema version and migration path.",
        "cwe": "CWE-1088",
        "confidence": 0.55,
    },
    {
        "id": "tool_registry",
        "code_evidence_only": True,
        "patterns": r"(?i)(tool_registry|ToolRegistry|tool_contract|tool_manifest|tools\.ya?ml|tool_catalog|register_tool)",
        "category": FindingCategory.TOOL_MISUSE,
        "severity": Severity.LOW,
        "title": "No tool registry / contract catalog detected",
        "description": "PDF 3.1 #19 requires each tool to register owner, version, SLO, audit fields and a deprecation path. Ad-hoc tool definitions make risk review and revocation impossible.",
        "asi": ASI.TOOL_MISUSE.value,
        "remediation": "Register every tool with owner, version, risk class, permission scope and retirement plan (see the E-1 tool safety card).",
        "cwe": "CWE-1059",
        "confidence": 0.5,
    },
    {
        "id": "release_gate",
        "code_evidence_only": True,
        "patterns": r"(?i)(canary|shadow[_ -]?(deploy|traffic|mode)|blue[_-]?green|rollback|feature[_ -]?flag|progressive[_ -]?deliver)",
        "category": FindingCategory.CONFIG,
        "severity": Severity.LOW,
        "title": "No progressive rollout / rollback path detected",
        "description": "Agent changes alter tool selection, cost and permissions — not just wording. PDF 7.2 requires shadow→canary→rollback with automatic stop criteria.",
        "asi": ASI.CASCADING_FAILURE.value,
        "remediation": "Add shadow and canary stages with automatic abort thresholds, and verify rollback restores a compatible state schema.",
        "cwe": "CWE-1188",
        "confidence": 0.5,
    },
    {
        "id": "golden_set",
        "patterns": r"(?i)(golden[_ -]?set|goldenset|regression[_ -]?(suite|set|gate)|eval[_ -]?set|attack[_ -]?(set|corpus)|redteam|red[_ -]team|pass\^k|pass@k)",
        "category": FindingCategory.OBSERVABILITY,
        "severity": Severity.MEDIUM,
        "title": "No golden set / security regression suite detected",
        "description": "PDF 6.8 requires a regression set containing real incidents, edge cases and attack cases, re-run on every model/prompt/tool/policy change.",
        "asi": ASI.GOAL_HIJACK.value,
        "remediation": "Create a golden set with must-do and must-not-do cases (including injection attempts) and gate releases on it.",
        "cwe": "CWE-1120",
        "confidence": 0.55,
    },
    {
        "id": "autonomy_level",
        "patterns": r"(?i)(autonomy[_ -]?(level|tier)|자율성\s*(수준|단계)|human[_ -]in[_ -]the[_ -]loop|HITL|approval_required|requires_approval|rule[_ -]of[_ -]two)",
        "category": FindingCategory.EXCESSIVE_AGENCY,
        "severity": Severity.MEDIUM,
        "title": "No declared autonomy level / HITL boundary detected",
        "description": "PDF 10.3 defines five autonomy levels and the Rule of Two (irreversible + external impact + sensitive authority → human approval). An undeclared level means nobody agreed what the agent may do unsupervised.",
        "asi": ASI.HUMAN_TRUST.value,
        "remediation": "Declare the autonomy level, its promotion/demotion evidence, and the actions that always require approval.",
        "cwe": "CWE-269",
        "confidence": 0.55,
    },
]


def _analyze_operational_posture(root: Path, policy: CompilerPolicy) -> list[SecurityFinding]:
    """Report *absent* operational controls the PDF requires (②).

    Deliberately evidence-seeking rather than pattern-matching a defect: the
    finding fires when nothing in the repo indicates the control exists, which
    is the same shape as the existing "no audit log directory" rule.
    """
    corpus, code_corpus, has_exec, has_network, has_change_tool = _posture_corpus(root, policy)
    if corpus is None:
        return []
    findings: list[SecurityFinding] = []
    for rule in _POSTURE_RULES:
        if rule.get("only_if_exec") and not has_exec:
            continue
        if rule.get("only_if_network") and not has_network:
            continue
        # Controls that must exist as *executable* configuration are matched
        # against code/config only. Prose evidence is not a control: a README
        # sentence saying "sandbox is not implemented" contains the word and
        # would otherwise silence the very finding it describes.
        haystack = code_corpus if rule.get("code_evidence_only") else corpus
        if re.search(rule["patterns"], haystack):
            continue
        findings.append(_finding(
            rule["category"], rule["severity"], rule["title"], rule["description"],
            ".", 1, f"no {rule['id']} evidence in project",
            rule["asi"], rule["remediation"], rule.get("cwe"), rule.get("confidence", 0.55),
        ))
    # 3.1 #17 — a change tool without an idempotency key repeats side effects on
    # retry. Only meaningful when the project actually performs writes.
    if has_change_tool and not re.search(r"(?i)(idempoten|dedup|exactly[_ -]once|request_id\b|correlation_id\b)", code_corpus):
        findings.append(_finding(
            FindingCategory.TOOL_MISUSE, Severity.MEDIUM,
            "No idempotency key mechanism detected",
            "Change/write tools are present but nothing establishes idempotency. PDF 5.8 warns that 'no response' does not mean 'not executed' — a blind retry double-charges.",
            ".", 1, "write/exec sinks without idempotency evidence",
            ASI.TOOL_MISUSE.value,
            "Attach an idempotency key to every change tool and probe external state before retrying (see agent_shield.idempotency).",
            "CWE-837", 0.6,
        ))
    return findings


_PROSE_SUFFIXES = {".md", ".txt", ".rst"}


def _read_prefix(path: Path, limit: int) -> str:
    """Read at most ``limit`` characters without loading the whole file."""
    try:
        with path.open("r", encoding="utf-8", errors="ignore") as handle:
            return handle.read(limit)
    except (OSError, ValueError):
        return ""


def _posture_corpus(root: Path, policy: CompilerPolicy) -> tuple[str | None, str, bool, bool, bool]:
    """Concatenate a bounded sample of project text for evidence lookup.

    Bounded on purpose: this pass answers "does any sign of X exist?", so it
    reads names + a capped slice of each file rather than the whole tree.
    """
    chunks: list[str] = []
    code_chunks: list[str] = []
    has_exec = has_network = has_change_tool = False
    budget = 2_000_000
    seen_any = False
    for path in iter_project_files(root, _skip_dirs(policy)):
        rel = path.relative_to(root).as_posix()
        if policy.is_excluded_path(rel):
            continue
        seen_any = True
        chunks.append(rel)
        if path.suffix.lower() not in _PROSE_SUFFIXES:
            code_chunks.append(rel)
        if path.suffix.lower() not in {".py", ".md", ".yaml", ".yml", ".json", ".toml", ".txt", ".cfg", ".ini", ".sh"}:
            continue
        if budget <= 0:
            continue
        # read_text()[:20_000] materialises the ENTIRE file before slicing, so a
        # multi-GB generated file was fully loaded (a third time, after the AST
        # and text passes) regardless of the 2MB budget. Read a bounded prefix.
        text = _read_prefix(path, 20_000)
        if not text:
            continue
        budget -= len(text)
        chunks.append(text)
        if path.suffix.lower() not in _PROSE_SUFFIXES:
            code_chunks.append(text)
        if re.search(r"(?i)\b(subprocess|os\.system|popen|eval\(|exec\(|shell=True|pty\.|docker\b)", text):
            has_exec = True
        if re.search(r"(?i)\b(requests\.|httpx\.|aiohttp|urllib|socket\.|fetch\(|axios)", text):
            has_network = True
        if re.search(r"(?i)(def\s+(?=\w*(?:create|update|delete|write|send|charge|refund|transfer|post))\w++\s*\(|\.commit\(|INSERT INTO|UPDATE\s+\w+\s+SET|DELETE FROM)", text):
            has_change_tool = True
    # Root-level dotfiles/CI live outside iter_project_files' filter; include the
    # names so a .github/workflows canary job counts as evidence.
    for extra in (root / ".github", root / ".gitlab-ci.yml", root / "Dockerfile", root / "docker-compose.yml"):
        if extra.exists():
            seen_any = True
            chunks.append(extra.name)
            code_chunks.append(extra.name)
            if extra.is_dir():
                for sub in list(extra.rglob("*"))[:200]:
                    chunks.append(sub.name)
                    code_chunks.append(sub.name)
                    if sub.is_file() and sub.suffix.lower() in {".yml", ".yaml"}:
                        body = _read_prefix(sub, 20_000)
                        if not body:
                            continue
                        chunks.append(body)
                        code_chunks.append(body)
            elif extra.is_file():
                body = _read_prefix(extra, 20_000)
                if body:
                    chunks.append(body)
                    code_chunks.append(body)
    if not seen_any:
        return None, "", False, False, False
    return "\n".join(chunks), "\n".join(code_chunks), has_exec, has_network, has_change_tool


def _has_runtime_guard(root: Path) -> bool:
    for path in root.rglob("*.py"):
        if any(part in {".git", "__pycache__", ".venv", "venv", "node_modules"} for part in path.relative_to(root).parts):
            continue
        if "guard" in path.name.lower():
            return True
        try:
            if "RuntimeGuard" in path.read_text(encoding="utf-8", errors="ignore"):
                return True
        except OSError:
            continue
    return False


def _call_name(node: ast.Call) -> str:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        parts = [func.attr]
        value = func.value
        while isinstance(value, ast.Attribute):
            parts.append(value.attr)
            value = value.value
        if isinstance(value, ast.Name):
            parts.append(value.id)
        return ".".join(reversed(parts))
    return "<unknown>"


def _kw_bool(node: ast.Call, name: str) -> bool | None:
    for kw in node.keywords:
        if kw.arg == name and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, bool):
            return kw.value.value
    return None


def _dedupe(findings: list[SecurityFinding]) -> list[SecurityFinding]:
    seen: set[str] = set()
    out: list[SecurityFinding] = []
    for finding in findings:
        if finding.id not in seen:
            seen.add(finding.id)
            out.append(finding)
    return out
