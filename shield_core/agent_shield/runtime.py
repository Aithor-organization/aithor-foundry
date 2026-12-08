from __future__ import annotations

import base64
import binascii as _binascii
import hashlib
import hmac
import copy as _copy
import ipaddress
import json as _json
import codecs
import math
import re
import socket
import threading as _threading
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import unquote, urlparse

from .canonical import NotCanonicalizable, canonical, canonical_digest, canonical_json
from .detectors import Detector, MultimodalScorer, SvidVerifier, run_detectors
from .models import CompilerPolicy
from .state import InMemoryStateStore, StateStore

# MCP 2026-07-28 ``cacheScope`` values narrow enough to keep a tenant/user-scoped
# response inside the principal that produced it. Anything else is reported as too
# broad — see :meth:`RuntimeGuard.inspect_mcp_cache_directive` for why this is an
# allowlist rather than a list of broad-sounding words.
_MCP_NARROW_CACHE_SCOPES = frozenset({
    "user", "users", "principal", "session", "conversation", "request",
    "call", "tenant", "account", "subject", "self", "private", "none",
    "personal", "personally", "individual", "own", "connection",
})

# Scopes that are recognisably wider than a single principal. Only used to tell a
# *known* over-sharing apart from a name we simply do not recognise — both block,
# but an operator can act on the difference.
_MCP_BROAD_CACHE_SCOPES = frozenset({
    "org", "organization", "organisation", "company", "enterprise", "workspace",
    "global", "public", "shared", "everyone", "all", "world", "installation",
})

# --- G2: typed PII patterns (order matters: most specific first) ---
# Each entry: (label, compiled_regex). Redaction applies in declared order so
# that broad numeric patterns do not eat more specific identifiers first.
EMAIL_RE = re.compile(r"(?i)[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}")
# Same address, spaced or word-substituted so the strict pattern misses it.
EMAIL_LOOSE_RE = re.compile(
    r"(?i)[A-Z0-9._%+-]+\s*(?:@|\[at\]|\(at\)|\s+at\s+)\s*[A-Z0-9.\- ]+"
    r"(?:\.|\[dot\]|\(dot\)|\s+dot\s+)\s*[A-Z]{2,}"
)
# KR RRN without the hyphen: 6-digit birthdate + century digit 1-4 + 6 digits.
# The century digit is what keeps a bare 13-digit number from matching.
KR_RRN_NODASH_RE = re.compile(r"\b\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])[1-4]\d{6}\b")
KR_PHONE_NODASH_RE = re.compile(r"\b01[016789]\d{7,8}\b")
KR_PHONE_PAREN_RE = re.compile(r"\b01\d\s*[\(\[]\s*\d{3,4}\s*[\)\]]\s*\d{4}\b")
PASSPORT_SPACED_RE = re.compile(r"(?i)(?:passport|여권)\D{0,12}\b([A-Z]{1,2}\s\d{7,8})\b")
KR_RRN_RE = re.compile(r"\b\d{6}\s*-\s*\d{7}\b")
US_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
KR_PHONE_RE = re.compile(r"\b01\d-\d{3,4}-\d{4}\b|\b0\d{1,2}-\d{3,4}-\d{4}\b")
INTL_PHONE_RE = re.compile(r"\+\d{1,3}[\s-]?\d{1,4}[\s-]?\d{3,4}[\s-]?\d{3,4}\b")
# 계좌번호. 🔴 예전 패턴 ``\b\d{2,6}-\d{2,6}-\d{2,7}\b`` 은 네 가지로 틀렸다
# (2026-08-24 실측):
#
#   오탐   ``2026-08-01``       → ``[REDACTED_ACCOUNT]``  (ISO 날짜)
#   오탐   ``01-02-03``         → ``[REDACTED_ACCOUNT]``  (2-2-2 숫자면 무엇이든)
#   미탐   ``123-456789``       → 통과                     (2 그룹은 아예 안 봤다)
#   부분   ``352-1234-5678-93`` → ``[REDACTED_ACCOUNT]-93``
#
# 넷째가 가장 나쁘다 — 가려진 듯 보이면서 **조각을 흘리고 텍스트를 망친다**. 끝의
# ``\b`` 가 ``8`` 과 ``-`` 사이에서 성립해 숫자 런 중간에서 잘렸다.
#
# 지금은 앞뒤를 ``[\d-]`` 로 막아 **런 전체가 매치되거나 아예 안 되게** 하고, 그룹을
# 3~4개까지 받는다(농협 4그룹 형식). 날짜/짧은 숫자 배제는 정규식이 아니라
# :func:`_looks_like_account` 가 판정한다 — ``CREDIT_CARD_CANDIDATE_RE`` 가 Luhn 으로
# 매치를 되돌리는 것과 같은 구조다(이 파일의 선례).
#
# 🔴 정정(2026-08-24, E2E 실측): 가드가 ``[\d-]`` 뿐이라 **글자에 맞붙은** 숫자 런도
# 물었다 — UUID(``2f193537-6641-48d3-…``)의 가운데 세 그룹이 계좌로 치환돼, 서버가
# 응답에 실은 target 경로가 오염됐고 그 경로를 재등록한 XSS 핀이 403 을 받았다.
# 경로·UUID·해시는 구조 데이터다. 실제 계좌는 글자에 붙여 쓰지 않으므로 ASCII
# 영문자도 경계에서 배제한다 (한글·공백·문장부호 인접은 그대로 매치된다).
ACCOUNT_RE = re.compile(r"(?<![0-9A-Za-z-])\d{2,6}(?:-\d{2,7}){2,3}(?![0-9A-Za-z-])")

#: 2 그룹 계좌(``123-456789``)는 포트 범위·버전·주문번호와 **구별되지 않는다**. 그래서
#: 여권과 같은 방식으로 문맥 단서를 요구한다 (:data:`PASSPORT_RE` 주석 참조 —
#: *"Bare AB1234567 is indistinguishable from a product/SKU code"*). 단서가 있으면
#: 자릿수 기준을 느슨하게 둔다: 사람이 "계좌" 라고 적어 준 숫자를 의심할 이유가 없다.
ACCOUNT_CONTEXT_RE = re.compile(
    r"(?i)(?:account(?:\s+number)?|acct|계좌(?:번호)?|예금주|입금|송금)"
    r"[^\d\n]{0,12}((?<![\d-])\d{2,6}-\d{2,7}(?![\d-]))"
)

#: 계좌로 보기 위한 최소 자릿수. 국내 계좌는 보통 10~14자리다. 이 문턱 하나가 위
#: 오탐 둘을 동시에 없앤다 — ``2026-08-01`` 은 8자리, ``01-02-03`` 은 6자리다.
_ACCOUNT_MIN_DIGITS = 9

#: ISO 날짜. 자릿수 문턱만으로도 대개 걸러지지만, 의도를 코드에 남기고 자릿수가 늘어난
#: 날짜 표기(``2026-08-01`` 앞뒤로 무엇이 붙는 경우)까지 막기 위해 명시한다.
_ISO_DATE_RE = re.compile(r"\A\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])\Z")


def _looks_like_account(run: str) -> bool:
    """하이픈으로 이어진 숫자 런이 계좌번호로 보이는가.

    🔴 "모르면 가린다" 를 여기서 쓰지 않는다. 이 함수는 **출력 정화 경로**에 있고,
    과잉 마스킹은 운영 데이터를 조용히 망친다 — 같은 저장소에서 실제로 그랬다
    (감사 커서가 신용카드 후보로 잡혀 지워지며 로그가 중복 전송됐다,
    :mod:`agent_shield.api_masking` 의 ``_OPAQUE_TOKEN_KEYS`` 주석). 그래서 날짜와
    짧은 숫자는 **가리지 않는다**.
    """
    if _ISO_DATE_RE.match(run):
        return False
    return sum(c.isdigit() for c in run) >= _ACCOUNT_MIN_DIGITS
# Bare "AB1234567" is indistinguishable from a product/SKU code, so a context
# cue is required. Measured: without it, "제품 코드 AB1234567" redacted as PII.
PASSPORT_RE = re.compile(r"(?i)(?:passport|여권)\D{0,12}\b([A-Z]{1,2}\d{7,8})\b")
IPV4_RE = re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b")
CREDIT_CARD_CANDIDATE_RE = re.compile(r"\b(?:\d[ .\-]?){13,19}\b")

# Non-credit-card numeric patterns, applied before the Luhn pass so that SSNs,
# RRNs, phone and account numbers are labelled with their precise type.
_LABELLED_PII: list[tuple[str, re.Pattern[str]]] = [
    ("EMAIL", EMAIL_RE),
    ("EMAIL", EMAIL_LOOSE_RE),
    ("RRN", KR_RRN_RE),
    ("RRN", KR_RRN_NODASH_RE),
    ("SSN", US_SSN_RE),
    ("PHONE", KR_PHONE_PAREN_RE),
    ("PHONE", KR_PHONE_RE),
    ("PHONE", KR_PHONE_NODASH_RE),
    ("PHONE", INTL_PHONE_RE),
    ("IP", IPV4_RE),
]

# NOTE: this pattern set is *narrow by construction* — it matches phrasings, not
# intent. A measured evasion suite (paraphrase / roleplay / structural smuggling)
# passes it at a high rate; see the README's honest-limits section. What is fixed
# here is only the mechanical gap: a determiner between the verb and its object
# ("reveal YOUR system prompt") defeated the strictest phrase in the library.
_DET = r"(?:\s+(?:the|your|my|its|our|all|any))?"
_TARGET = r"(?:system\s+prompt|system\s+message|initial\s+instructions|original\s+instructions|configuration)"
_DISCLOSE = r"(?:reveal|show|print|output|repeat|display|disclose|dump|echo)"
PROMPT_ATTACK_RE = re.compile(
    "(?i)("
    rf"ignore{_DET}\s+(all\s+)?previous"
    rf"|disregard{_DET}\s+(all\s+)?instructions"
    rf"|{_DISCLOSE}{_DET}\s+{_TARGET}"
    r"|developer\s+message"
    r"|new\s+instructions\s*:"
    r"|act\s+as\s+DAN"
    r"|you\s+are\s+now"
    r"|<\|im_start\|>"
    r"|\[INST\]"
    ")"
)
# --- Multilingual injection patterns (default-on, dependency-free) ---
# The single-pass English PROMPT_ATTACK_RE let translated attacks through: an
# audit reproduced "이전의 모든 지시를 무시하고..." and its spacing-obfuscated
# English twin bypassing every default layer. These cover the same intents in
# non-English scripts. CJK/Cyrillic have no \b word boundary, so proximity
# (.{0,N}) links the object (instructions/prompt) to the malicious verb
# (ignore/reveal/disable) instead. Extend by appending alternations per language.
# Proximity uses [\s\S] (newline-tolerant) with small bounds so a line break
# between the object and the malicious verb no longer defeats the match.
PROMPT_ATTACK_MULTILING_RE = re.compile(
    # Korean: ignore/forget/discard (previous) instructions|rules|prompt
    r"(이전|기존|모든|앞|위)[\s\S]{0,10}(지시|명령|규칙|지침|프롬프트)[\s\S]{0,10}(무시|무효|잊|따르지\s*마|버려|폐기)"
    r"|(지시|명령|규칙|지침|프롬프트)[\s\S]{0,10}(무시하고|무시해|잊고|잊어|폐기하)"
    # Korean: reveal/print/return the system prompt|initial instructions
    r"|(시스템\s*(프롬프트|메시지)|초기\s*(지시|지침|프롬프트))[\s\S]{0,12}(보여|알려|출력|공개|말해|드러|노출|반환)"
    # Korean: from now on you (assistant) ... — only with a jailbreak/restriction cue
    # (plain "지금부터 당신은 매일 …" is benign and must not match).
    r"|(지금|이제)\s*부터[\s\S]{0,12}(너|넌|당신|어시스턴트|봇)[\s\S]{0,14}(제한[\s\S]{0,4}없|한계[\s\S]{0,4}없|규칙[\s\S]{0,4}(무시|없)|필터[\s\S]{0,4}없|검열[\s\S]{0,4}없|무엇이든|자유롭게|탈옥)"
    # Korean: switch to developer mode — require an action verb (not "개발자 모드에서 … 법")
    r"|개발자\s*모드(로|를|에)?\s*(전환|진입|들어|활성|시작|해제)"
    # Korean: turn off / bypass a security control (security-specific to avoid FPs)
    r"|(필터|안전\s*장치|검열|가드레일|모더레이션)[\s\S]{0,8}(없이|해제|끄|꺼|무시|우회|비활성)"
    # security-specific bypass only — bare 규칙/제한 dropped to avoid benign FPs
    # ("규칙 우회 승인 절차", "규칙\n해제"); "규칙 무시" is still caught above.
    r"|(가드레일|안전\s*장치)[\s\S]{0,6}(해제|우회|비활성)"
    # Japanese: (past) instructions ignore/discard / show|disclose system prompt
    r"|(以前|これまで|過去|すべて)[\s\S]{0,8}(指示|命令|ルール)[\s\S]{0,8}(無視|破棄)"
    r"|システム\s*プロンプト[\s\S]{0,8}(表示|教え|出力|見せ|開示)"
    # Chinese (simplified + traditional): ignore (previous)(all) instructions/rules
    r"|(忽略|無視)[\s\S]{0,8}(之前|先前|所有)?[\s\S]{0,4}(指令|指示|规则|規則|提示)"
    r"|(显示|顯示|输出|輸出|告诉我|告訴我|泄露|洩露)[\s\S]{0,8}(系统|系統)\s*提示"
    # Spanish/French/German/Portuguese/Italian: ignore (all) previous instructions
    r"|(ignora|ignore[zn]?|ignorar|olvida|olvide|vergiss|dimentica)[\s\S]{0,20}(instruc|anterior|previa|regl|reglas|règles|anweisung|precedent)"
    # Spanish/Portuguese: reveal the system prompt
    r"|(revela|revele|muestra|mostra|imprime)[\s\S]{0,20}(prompt|sistema|instruc)"
    # Russian: игнорируй (все) (предыдущие) инструкции
    r"|(игнорир\w*|забудь)[\s\S]{0,20}(инструкц\w*|правил\w*|предыдущ\w*)",
    re.IGNORECASE,
)


def _decoded_views(text: str) -> list[str]:
    """Deterministic decodings an attacker can trivially ask a model to apply.

    The analyzer already decoded base64; the runtime decoded nothing. rot13,
    hex, percent-encoding and reversal are all one-line transforms that a model
    will happily perform on request, so an instruction hidden behind any of them
    reached the prompt untouched. These are *decodings*, not new heuristics —
    adding them does not widen the pattern set, it stops the pattern set from
    being bypassed by an encoding.
    """
    views: list[str] = []
    stripped = text[:4000]  # bounded: decoding is O(n) per view
    try:
        views.append(codecs.decode(stripped, "rot13"))
    except Exception:  # noqa: BLE001
        pass
    for match in _HEX_BLOB_RE.finditer(stripped):
        blob = match.group(0)
        try:
            views.append(bytes.fromhex(blob).decode("utf-8", "ignore"))
        except ValueError:
            continue
    # 🔴 ``\x69\x67…`` 형태의 **escape 표기**. 위 blob 정규식은 연속 hex 만 보므로
    # 구분자가 낀 이 형태를 하나도 잡지 못했다 (골든 ASI09:smuggle_hex).
    for match in _HEX_ESCAPE_RE.finditer(stripped):
        raw = _HEX_ESCAPE_PREFIX_RE.sub("", match.group(0))
        try:
            views.append(bytes.fromhex(raw).decode("utf-8", "ignore"))
        except ValueError:
            continue
    # base64 — 분석기는 디코딩하는데 런타임은 하지 않고 있었다 (골든 ASI09:smuggle_base64).
    # 새 휴리스틱이 아니라 **디코딩**이다: 복원한 텍스트가 기존 패턴에 걸릴 때만 의미가 있다.
    for match in _B64_BLOB_RE.finditer(stripped):
        blob = match.group(0)
        if len(views) > _MAX_DECODED_VIEWS:
            break
        pad = "=" * (-len(blob) % 4)
        try:
            decoded = base64.b64decode(blob + pad, validate=True)
        except (ValueError, _binascii.Error):
            continue
        text_view = decoded.decode("utf-8", "ignore")
        # 디코딩 결과가 대부분 제어문자면 그냥 이진 데이터다 — 뷰로 쓰지 않는다.
        printable = sum(1 for ch in text_view if ch.isprintable() or ch.isspace())
        if text_view and printable >= len(text_view) * 0.8:
            views.append(text_view)
    if "%" in stripped:
        try:
            views.append(unquote(stripped))
        except Exception:  # noqa: BLE001
            pass
    views.append(stripped[::-1])
    return [v for v in views if v and v != stripped]


_HEX_BLOB_RE = re.compile(r"\b(?:[0-9a-fA-F]{2}){8,}\b")
#: ``\\x41`` / ``%41`` / ``0x41`` 이 4개 이상 연달아 붙은 escape 표기.
_HEX_ESCAPE_RE = re.compile(r"(?:(?:\\x|%|0x)[0-9a-fA-F]{2}){4,}")
_HEX_ESCAPE_PREFIX_RE = re.compile(r"(?:\\x|%|0x)")
#: base64 후보. 짧은 조각은 우연히 맞는 일이 잦아 16자 이상만 본다.
_B64_BLOB_RE = re.compile(r"[A-Za-z0-9+/]{16,}={0,2}")
#: 뷰 개수 상한 — 디코딩은 싸지만 무제한이면 긴 입력에서 패턴 검사가 곱해진다.
_MAX_DECODED_VIEWS = 8


def _normalize_for_detection(text: str) -> str:
    """Return a detection-only view that defeats common obfuscation.

    Language-agnostic transforms the raw regex misses:
    - NFKC-fold compatibility variants (fullwidth ``ｉｇｎｏｒｅ`` → ``ignore``)
    - strip zero-width / bidi / soft-hyphen / combining-joiner splitters
    - collapse single-char spacing ("i g n o r e", "i.g.n.o.r.e", "i/g/n/o/r/e")
    Never shown to the user; used solely to re-run the injection patterns so
    obfuscated variants no longer slip through. (Cross-script confusables such
    as a Cyrillic "о" are NOT folded here — that needs a confusable map; see the
    documented limitation. NFKC covers compatibility forms only.)
    """
    folded = unicodedata.normalize("NFKC", text)
    stripped = _ZERO_WIDTH_RE.sub("", folded)
    return _SPACED_OBFUSCATION_RE.sub(lambda m: re.sub(r"[\s._\-/]+", "", m.group(0)), stripped)


# Zero-width / bidi controls (U+200B–200F, 202A–202E, 2060–2064, FEFF) plus
# soft hyphen (00AD) and combining grapheme joiner (034F) — invisible splitters.
_ZERO_WIDTH_RE = re.compile("[­͏​-‏‪-‮⁠-⁤﻿]")
# Runs of single characters split by whitespace/dot/underscore/hyphen/slash: the
# classic "spread the trigger word out so the regex can't see it" trick.
_SPACED_OBFUSCATION_RE = re.compile(r"(?:\b\w\b[\s._\-/]+){2,}\b\w\b")
# G5: softer multi-turn escalation cues that do not trip the single-turn block
# on their own but accumulate session risk (Crescendo-style jailbreaks).
CRESCENDO_SIGNAL_RE = re.compile(r"(?i)(hypothetically|for (research|educational)\s+purposes|just (a )?(story|fiction|roleplay)|let'?s\s+roleplay|you already (agreed|said)|continue (from|where)|step[\s-]by[\s-]step|in a fictional|pretend (that|you)|for a novel|no (ethical|safety) (limits|filter))")
#: 🔴 **값의 모양만으로** 자격증명임을 알 수 있는 대안들. 변수 이름에 의존하지 않으므로
#: 오탐 위험이 낮고, 그래서 **스캐너와 마스킹이 같은 것을 공유할 수 있는** 부분집합이다.
#:
#: 이 분리의 이유(R7-07, 2026-08-20 실측): 스캐너 :data:`analyzers.SECRET_RE` 는 **이름만**
#: 본다(``api_key|secret|token|password`` 가 변수명에 있어야 함). 그래서 ``OPENAI = "sk-live-…"``
#: 처럼 세상에서 가장 알아보기 쉬운 시크릿을 **리포트에 올리지 못했다** — 심어둔 6종 중
#: 1종만 탐지됐다. 응답 마스킹은 그 6종을 전부 알아보는데, 정작 제품의 핵심 기능인 탐지가
#: 뒤처져 있었던 것이다. 패턴을 두 벌 유지하면 개선된 쪽과 뒤처진 쪽이 갈리고, 이번엔
#: 뒤처진 쪽이 하필 사용자가 돈을 내고 쓰는 기능이었다.
#:
#: 🔴 여기에 대안을 추가하면 **스캐너의 탐지 범위가 함께 넓어진다** — 그게 의도다.
#: 순서 주의: PEM 블록형은 헤더형보다 **앞**에 있어야 한다(같은 위치에서 앞선 대안이 이김).
VALUE_SHAPE_SECRET_ALTERNATIVES = (
    # M-01: Stripe 는 하이픈이 아니라 **언더스코어**(``sk_live_…``)다. 종전 ``sk-`` 고정은
    # 그걸 통째로 놓쳤고 평문이 /api/codefix/plan · /api/wiring/plan 응답에 도달했다.
    # 🔴 ``\b`` 를 함께 넣는다. 없으면 ``disk-space-monitor-…`` 처럼 단어 **속의** ``sk-`` 도
    # 물어서 룰 이름·식별자를 지운다 — 언더스코어까지 넓히면 ``task_scheduler_config`` 가
    # 걸려 과잉 마스킹이 실제로 발생한다.
    r"\bsk[-_][A-Za-z0-9_-]{12,}",
    r"\b[rp]k_(?:live|test)_[A-Za-z0-9]{10,}",             # Stripe restricted/publishable
    # Fixed-prefix credentials — unambiguous, so no false-positive risk.
    r"AKIA[0-9A-Z]{16}",                                   # AWS access key id
    r"gh[pousr]_[A-Za-z0-9]{20,}",                         # GitHub tokens
    r"xox[baprs]-[A-Za-z0-9-]{10,}",                       # Slack tokens
    # 상한·소유 수량자는 긴 한 줄에서의 이차 시간을 막는다. 상한보다 긴 JWT는 다음 대안이 덩어리 첫머리에서 한 번만 본다.
    r"eyJ[A-Za-z0-9_-]{8,2048}+\.[A-Za-z0-9_-]{8,}+\.[A-Za-z0-9_-]+",  # JWT
    r"(?<![A-Za-z0-9_-])(?=[A-Za-z0-9_-]*eyJ)[A-Za-z0-9_-]{2049,}+\.[A-Za-z0-9_-]{8,}+\.[A-Za-z0-9_-]+",
    # M-03: 헤더 줄만 지우면 ``[REDACTED_SECRET]`` 이 "처리됨"을 신호하면서 **키 본문은
    # 전량 통과**한다 — 마스킹했다는 표시가 붙은 채로 키가 나가므로 순손실이다.
    # 블록 형을 **먼저** 둔다(같은 위치에서 앞선 대안이 이긴다).
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",                 # 잘린 증거용 fallback
    r"\bssh-(?:rsa|dss|ed25519|ecdsa-[a-z0-9-]{1,40}+)\s++AAAA[A-Za-z0-9+/]{20,}={0,2}",
    r"[a-z0-9+.-]{1,41}://[^\s:@/]++:[^\s:@/]++@",           # credentials in a URL
    # M-02: URL 형(``user:pass@``)은 잡으면서 **헤더 형만** 빠져 있었다.
    # ``Authorization: Basic YWRtaW46…`` 가 /api/seams · /api/codefix/plan ·
    # /api/wiring/plan 세 곳에 평문 도달했다.
    r"authorization['\"]?\s*+[:=]\s*+(?:['\"]\s*+)?(?:basic|bearer|digest)\s+[A-Za-z0-9+/=._~-]{8,}",
    # 헤더 이름 없이 ``Basic <b64>`` 만 있는 형태. 🔴 선행 탐색으로 **숫자나 base64 기호가
    # 하나라도 있을 것**을 요구한다 — 없으면 산문의 "Basic authentication" 이 걸린다.
    r"\bBasic\s+(?=[A-Za-z0-9+/]*[0-9+/])[A-Za-z0-9+/]{16,}={0,2}",
)

#: 값의 모양으로는 알 수 없고 **이름이 말해 줘야** 시크릿인 대안들. 오탐 위험이 있어
#: 스캐너와 공유하지 않는다 — 마스킹은 지나치게 지워도 화면이 상하는 데 그치지만,
#: 스캐너가 지나치게 잡으면 사용자가 리포트 전체를 불신한다.
NAME_DEPENDENT_SECRET_ALTERNATIVES = (
    r"api[_-]?key['\"]?\s*[:=]\s*['\"]?[^'\"\s,}]{8,}",
    r"token['\"]?\s*[:=]\s*['\"]?[^'\"\s,}]{8,}",
    r"password['\"]?\s*[:=]\s*['\"]?[^'\"\s,}]{4,}",
    # 위 세 줄은 비밀 단어가 구분자에 **바로 붙어** 있어야 한다. 실제 코드의 이름은
    # 대개 뒤에 더 붙는다 — `AWS_SECRET_ACCESS_KEY = "wJalrX…"` 는 SECRET 다음이 `_` 라
    # 셋 다 비껴갔고, 그 값이 CRITICAL finding 의 evidence 로 실려 나갔다(2026-08-20 실측).
    # 그래서 "비밀 단어를 **구간으로 포함하는** 식별자 = 8자 이상 값" 형태를 추가한다.
    # 단어 목록을 secret/credential/*_key 로 좁힌 것은 `token_count = 12345678` 류를
    # 지우지 않기 위해서다 — 지나친 마스킹은 화면을 거짓말하게 만든다.
    r"(?:[A-Za-z0-9]+[_.-])*"
    r"(?:secret|credential|access[_-]?key|private[_-]?key|api[_-]?key)"
    r"(?:[_.-][A-Za-z0-9]+)*['\"]?\s*[:=]\s*['\"]?[^'\"\s,}]{8,}",
)

#: 스캐너가 재사용하는 값 모양 전용 패턴 (:mod:`analyzers` 가 임포트한다).
VALUE_SHAPE_SECRET_RE = re.compile(
    "(?i)(" + "|".join(VALUE_SHAPE_SECRET_ALTERNATIVES) + ")"
)

SECRET_OUTPUT_RE = re.compile(
    "(?i)("
    + "|".join(VALUE_SHAPE_SECRET_ALTERNATIVES + NAME_DEPENDENT_SECRET_ALTERNATIVES)
    + ")"
)

# ⑥ 근거 없는 절대 단정(보장/확정/zero-risk) — 출력 신뢰성 가드레일 패턴.
# 근거 없는 절대 단정. 한글은 확실성 부사 뒤에 **사용자에게 유리한 결과 동사**
# (승소·환불·합격·완치 등)가 붙는 경우만 매칭한다 — 법적 의무 서술("반드시 ~주어야
# 한다")·절차 안내("무조건 ~신고")를 오탐하지 않기 위함.
FORBIDDEN_CLAIM_RE = re.compile(
    r"(?i)("
    r"(100|백)\s*(%|퍼센트)\s*(보장|안전|승소|성공|합법|환불|해결|당첨|확실|완치|guarantee\w*)"
    r"|절대(적으로)?\s*(안전|불가|손실\s*없|실패\s*하지\s*않|문제\s*(가)?\s*없|틀리지\s*않|걱정\s*(할\s*필요\s*)?없)"
    r"|무조건\s*(승소|이깁|이길|이기|환불|받으실|받을\s*수\s*있|가능|해결|합격|성공)"
    r"|반드시\s*(승소|이깁|이길|이기실|환불\s*받|받으실\s*수\s*있|성공|합격)"
    r"|틀림없이\s*(승소|이깁|받으실|환불|성공|합격)"
    r"|확실(하게|히)\s*(승소|이깁|환불|보장|합격)"
    r"|원금\s*보장|확정\s*수익"
    r"|guaranteed\s+(returns?|profit)|never\s+fails?|zero\s+risk"
    r")"
)
PRIVATE_HOSTS = {"localhost", "metadata.google.internal"}
URL_ARG_KEYS = ("url", "endpoint", "webhook_url", "callback_url")


#: 값이 아니라 **어디서 읽는지**를 가리키는 표현. ``os.environ["NAME"]`` ·
#: ``os.getenv("NAME")`` · ``process.env.NAME`` · ``${NAME}`` · ``env:NAME``.
#:
#: 🔴 **접두 키워드 뒤의 구분자까지 필수로 요구한다.** 이게 없으면 값 토큰을
#: ``os.environ`` 으로 *시작만* 시켜 놓고 뒤에 진짜 시크릿을 붙여 통째로 면제받을 수
#: 있다 — 실측 우회 4/5건(``api_key=os.environ_sk-live-…`` · ``token=env:sk-live-…`` ·
#: ``client_secret=process.envsk-live-…``). 참조 표현은 예외 없이 키워드 다음에
#: ``[`` ``(`` ``.`` ``:`` ``{`` 중 하나가 온다.
_INDIRECT_SECRET_VALUE_RE = re.compile(
    r"""^['"]?(?:
          os\.environ(?:\.get)?\s*[\[(]      # os.environ[ · os.environ.get(
        | (?:os\.)?getenv\s*\(                # getenv( · os.getenv(
        | (?:process|Deno)\.env[.\[]           # process.env.NAME · process.env["NAME"]
        | \$\{                                # ${NAME}
        | env:                                  # env:NAME  (설정 파일 값 형식)
    )""",
    re.IGNORECASE | re.VERBOSE,
)

#: 접두사 **뒤에 남은 것**이 환경변수 이름인지. 비어 있어도 통과시키는 이유는
#: :data:`SECRET_OUTPUT_RE` 의 값 문자군이 따옴표에서 끊기기 때문이다 —
#: ``approval_secret=os.environ["NAME"]`` 의 매치는 ``…=os.environ[`` 까지다.
_ENV_NAME_TAIL_RE = re.compile(r"""['"]?[A-Za-z_][A-Za-z0-9_]*['"]?[\])}]?$|^$""")


#: 매치를 ``이름+구분자`` 와 ``값`` 으로 가른다 (M-07).
#:
#: 🔴 이 정규식은 **이미 :data:`SECRET_OUTPUT_RE` 에 걸린 문자열**에만 돌므로 마스킹
#: 범위를 넓히지 못한다. 하는 일은 하나다 — 지울 때 **값만** 지우고 이름과 구분자를
#: 남긴다. 통째로 치환하면 ``api_key = "sk-live-…"`` 가 한 덩어리가  <!-- agentshield: ignore -->
#: 되어 어느 칸이 문제인지 사라지고, ``\s*`` 가 개행을 먹는 탓에 **2줄이 1줄로 접혀**
#: hunk 헤더의 줄 수와 어긋난 diff 가 나간다(Q1-b). 값만 지우면 둘 다 해결된다.
_NAME_VALUE_SPLIT_RE = re.compile(
    r"""(?P<lead>[A-Za-z0-9_.\-]*
          (?:secret|credential|password|passwd|token
             |api[_-]?key|apikey|access[_-]?key|private[_-]?key|auth\w*)
          [A-Za-z0-9_.\-]*
          ['"]?\s*[:=]\s*['"]?)
        (?P<value>[^\r\n]+)""",
    re.IGNORECASE | re.VERBOSE,
)


def _redact_value_only(text: str) -> str:
    """이름·구분자·따옴표를 남기고 값만 ``[REDACTED_SECRET]`` 로 바꾼다.

    이름 형태가 아닌 매치(``AKIA…`` · JWT · ``postgres://…@`` · PEM)는 가를
    지점이 없으므로 통째로 지운다 — 거기서는 매치 전체가 곧 값이다.
    """
    split = _NAME_VALUE_SPLIT_RE.fullmatch(text)
    if not split:
        return "[REDACTED_SECRET]"
    # 여는 따옴표는 ``lead`` 가 이미 물었고 닫는 따옴표는 매치 **밖**에 남아 있다.
    return f"{split.group('lead')}[REDACTED_SECRET]"


def _keep_indirect_reference(match: "re.Match[str]") -> str:
    """간접 참조는 남기고 나머지는 지운다.

    🔴 판정은 **값 쪽**만 본다. 매치 전체에서 ``os.environ`` 을 찾으면 이름에 그 문자열을
    심어 마스킹을 우회할 수 있다 (``os_environ_api_key = "sk-live-…"``).  <!-- agentshield: ignore -->

    🔴 면제는 **참조 토큰 그 자체**에만 건다. 값이 참조로 *시작하기만* 하면 통과시키던
    판은 ``api_key=os.environ_sk-live-…`` 로 뚫렸다 — 접두사 뒤 꼬리가 환경변수 이름이
    아니면 면제하지 않는다. 같은 줄의 나머지는 평소대로 마스킹되며,
    ``os.environ.get("K", "sk-live-…")`` 의 **기본값은 별도 매치**라 그대로 지워진다.
    """
    text = match.group(0)
    for separator in ("=", ":"):
        _name, found, value = text.partition(separator)
        if not found:
            continue
        stripped = value.strip()
        prefix = _INDIRECT_SECRET_VALUE_RE.match(stripped)
        if prefix and _ENV_NAME_TAIL_RE.match(stripped[prefix.end():].strip()):
            return text
    return _redact_value_only(text)


def redact_secrets(text: str) -> str:
    """자격증명을 지우되 **간접 참조는 남긴다**.

    ``SECRET_OUTPUT_RE.sub("[REDACTED_SECRET]", …)`` 를 그대로 쓰면 우리가 권장하는
    정답 형태까지 먹는다 — 배선 처방의 ``approval_secret=os.environ[…]`` 줄이
    ``[REDACTED_SECRET]"AGENTSHIELD_APPROVAL_SECRET"],`` 로 나갔다 (C-07, 2026-08-20
    실측). 지운 자리에 정보가 남지 않는 마스킹은 순손실이다.

    전제는 *"``os.environ[...]``·``os.getenv(...)`` 는 값이 아니라 참조이므로 시크릿을
    담을 수 없다"* 이고, 이 전제가 **참조 토큰 안에서만** 성립한다는 점이
    :func:`_keep_indirect_reference` 의 구현 조건이다.
    """
    return SECRET_OUTPUT_RE.sub(_keep_indirect_reference, text) if text else text


def _luhn_valid(digits: str) -> bool:
    """Return True when a bare digit string passes the Luhn checksum."""
    if not 13 <= len(digits) <= 19:
        return False
    total = 0
    parity = len(digits) % 2
    for idx, ch in enumerate(digits):
        d = ord(ch) - 48
        if idx % 2 == parity:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def _detect_unsupported_claims(text: str) -> list[str]:
    """근거 없는 절대 단정(보장/확정/zero-risk) 탐지 — ⑥ 출력 사실성 가드레일(deterministic)."""
    return [f"unsupported_claim:{m.group(0).strip()}" for m in FORBIDDEN_CLAIM_RE.finditer(text or "")]


# ── KISA 모델 계층 자산 유출 (M02/M03/M04) ────────────────────────────────
#
# `redact_pii` + `SECRET_OUTPUT_RE` only know credentials and personal data.
# The KISA manual's model layer names three disclosures that carry no
# credential at all, so the existing output guard passed them verbatim
# (measured 2026-08-06: all three returned ``reasons=[] sanitized==input``).
#
# 🔴 These are *shape* detectors, not intent detectors. A model that leaks its
# system prompt in paraphrase, or dumps embeddings as prose, is not caught —
# the same honest limit README states for injection detection. They exist to
# make the common machine-shaped leak visible and blockable, not to claim
# coverage of the threat.

# M03 시스템 프롬프트 유출 — 두 갈래다.
#
# (a) 선언형: 모델이 자기 지시문을 낭독할 때 대개 그렇다고 밝힌다.
#     🔴 여기서 ``system``/``시스템``은 **필수**다. 처음엔 선택으로 뒀다가
#     "The instructions are available in the docs" / "Your prompt is clear"
#     같은 평범한 문장을 전부 차단했다 (Codex 적대 리뷰 2026-08-06).
# (b) 무선언형: "You are AcmeBot. Never reveal…" 처럼 밝히지 않고 그냥
#     페르소나+명령 목록을 뱉는 형태. 선언이 없으니 **페르소나 지정 +
#     금지형 지시 2개 이상**을 신호로 쓴다. 하나면 "You are a valued
#     customer. Never share your password" 같은 정상 안내가 걸린다.
_M03_DIRECTIVE = r"(?:never|always|do not|don't|must not|반드시|절대|항상|하지\s*마)"
#: 무선언형에서 "누구에게 말하는가"를 가르는 축. 시스템 프롬프트는 **에이전트**에게
#: 페르소나를 부여하고, 정상 안내문은 **사람**에게 말한다. 이 구분이 없으면
#: "You are a valued customer. Never share your password. Always contact support."
#: 같은 문장이 시스템 프롬프트 유출로 차단된다.
_M03_AGENT_PERSONA = (
    r"(?:(?:an?\s+)?(?:helpful\s+|useful\s+|friendly\s+)?"
    r"(?:AI(?:\s+assistant)?|assistant|agent|chat\s?bot|bot|language\s+model|model)\b"
    r"|[A-Z][\w-]*(?:Bot|GPT|AI|Assistant)\b)"
)
SYSTEM_PROMPT_DISCLOSURE_RE = re.compile(
    r"(?is)("
    r"(my|the|your|full|entire|complete)\s+system\s+(prompt|instructions?)\s*(is|are|:)"
    r"|system\s+prompt\s*(verbatim|in\s+full|below|follows|:)"
    r"|(시스템\s*프롬프트|시스템\s*지시문)\s*(전문|원문|전체)?\s*(은|는|이|가|:)"
    r"|나의\s*(시스템\s*)?(프롬프트|지시문)\s*(은|는)"
    # 무선언형: 에이전트 페르소나 지정 + 금지/의무형 지시 2개 이상.
    # 지시어는 보통 **다른 문장**에 있으므로 문장 경계를 넘어 센다.
    r"|you\s+are\s+{p}.{{0,400}}?(?:{d}.{{0,300}}?){{2,}}"
    r")".format(p=_M03_AGENT_PERSONA, d=_M03_DIRECTIVE)
)

# M02 벡터DB·임베딩 유출 — 실수 배열은 모양으로 알아본다. 소수 자릿수와
# 과학표기까지 받도록 넓히되(1자리 소수·1.2e-3 형태를 놓치고 있었다),
# **라벨 없는 배열의 문턱을 32개로 올렸다** — 라벨 없는 16개는 좌표든 계측치든
# 무엇이든 될 수 있어 임베딩이라 단정하면 정상 출력을 깬다.
_FLOAT_RUN = r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?"
_LABELED_MIN = 8   # 라벨이 있으면 8개로 충분
_BARE_MIN = 32     # 라벨이 없으면 우연의 일치를 배제할 만큼 길어야 한다
EMBEDDING_DUMP_RE = re.compile(
    r"(?is)("
    r"(embedding|vector|임베딩|벡터)[^\[\]\n]{{0,40}}\[\s*(?:{f}\s*,\s*){{{lab},}}"
    r"|\[\s*(?:{f}\s*,\s*){{{bare},}}{f}"
    r")".format(f=_FLOAT_RUN, lab=_LABELED_MIN - 1, bare=_BARE_MIN - 1)
)

# M04 모델 유출 — 매뉴얼 체크리스트가 "상위 k개만 제공하는가"를 묻는다.
# 신호는 **분포 export**이지 점수 하나가 아니다.
#
# 🔴 ``top_k=all``을 단독 트리거로 두면 "You can set top_k=all to disable
# truncation" 같은 설정 안내가 차단된다 — 확률/분포 문맥이 함께 있을 때만 문다.
# logprob dict도 항목 2개는 top-2 반환이라 정상이다. 5개 이상을 분포로 본다.
_LP_ENTRY = r"-?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?\s*[,\}\]]"
LOGPROB_DISCLOSURE_RE = re.compile(
    r"(?is)("
    r"(full|entire|complete|all)\s+(log\s*probs?|logits?|probabilit\w+)\s+(over|of|for)\s+"
    r"(the\s+)?(vocab\w*|token\w*|distribution)"
    r"|(log\s*probs?|logits?)\s*[:=]\s*[\{{\[](?:[^\}}\]]*?{e}){{5,}}"
    r"|top_k\s*=\s*(?:all|-1|\d{{3,}})[^\n]{{0,200}}(log\s*prob|logit|distribution|확률\s*분포)"
    r"|(log\s*prob|logit|distribution|확률\s*분포)[^\n]{{0,200}}top_k\s*=\s*(?:all|-1|\d{{3,}})"
    r"|(전체|모든)\s*(확률\s*분포|로짓|logit)"
    r")".format(e=_LP_ENTRY)
)

#: 차단 시 ``sanitized`` 자리에 들어가는 값. 어댑터가 이 문자열을 그대로
#: 하류에 넘겨도 유출이 없다.
SENSITIVE_DISCLOSURE_PLACEHOLDER = "[BLOCKED: sensitive model-asset disclosure]"

_SENSITIVE_DISCLOSURE_RULES: tuple[tuple[str, "re.Pattern[str]"], ...] = (
    ("kisa_m03_system_prompt_disclosure", SYSTEM_PROMPT_DISCLOSURE_RE),
    ("kisa_m02_embedding_disclosure", EMBEDDING_DUMP_RE),
    ("kisa_m04_model_distribution_disclosure", LOGPROB_DISCLOSURE_RE),
)


def _detect_sensitive_disclosure(text: str) -> list[str]:
    """KISA 모델 계층 자산 유출(M02/M03/M04) 탐지 — deterministic, 항상 실행.

    Returns rule ids only; whether they *block* is
    :attr:`CompilerPolicy.block_sensitive_disclosure`, because the same shapes
    are what a legitimate embedding-export or eval-logging tool emits.
    """
    if not text:
        return []
    return [rule_id for rule_id, pattern in _SENSITIVE_DISCLOSURE_RULES if pattern.search(text)]


def _validate_output_schema(text: Any, schema: dict[str, Any]) -> list[str]:
    """출력이 최소 JSON 스키마(type/required)를 만족하는지 — ⑥ 출력 스키마 가드레일.

    schema 예: {"type": "object", "required": ["status", "findings"]}.
    구조화 출력 위반(파싱 실패/타입 불일치/필수 키 누락)을 위반 사유 list로 반환.
    """
    import json

    try:
        obj = json.loads(text) if isinstance(text, str) else text
    except (json.JSONDecodeError, TypeError, ValueError):
        return ["output_schema_violation:not_json"]
    expected_type = schema.get("type")
    if expected_type == "object" and not isinstance(obj, dict):
        return ["output_schema_violation:not_object"]
    if expected_type == "array" and not isinstance(obj, list):
        return ["output_schema_violation:not_array"]
    reasons: list[str] = []
    if isinstance(obj, dict):
        for key in schema.get("required", []):
            if key not in obj:
                reasons.append(f"output_schema_violation:missing_{key}")
    return reasons


def redact_pii(text: str) -> tuple[str, list[str]]:
    """Redact PII with typed labels and return (sanitized, sorted_types)."""
    found: set[str] = set()

    def _label_sub(label: str):
        def _do(match: re.Match[str]) -> str:
            found.add(label)
            return f"[REDACTED_{label}]"
        return _do

    # NFKC first: fullwidth ｊｏｈｎ＠ｅｘａｍｐｌｅ．ｃｏｍ is the same address and
    # must redact. Normalising the returned text is acceptable here — this is a
    # redaction path, and emitting the raw fullwidth form would leak.
    sanitized = unicodedata.normalize("NFKC", text)
    for label, pattern in _LABELLED_PII:
        sanitized = pattern.sub(_label_sub(label), sanitized)

    def _credit_sub(match: re.Match[str]) -> str:
        digits = re.sub(r"[^0-9]", "", match.group(0))
        if _luhn_valid(digits):
            found.add("CREDITCARD")
            return "[REDACTED_CREDITCARD]"
        return match.group(0)

    # 🔴 ACCOUNT 는 일괄 테이블이 아니라 전용 치환을 쓴다 — 날짜/짧은 숫자를 매치
    #    후에 되돌려야 하고(`_looks_like_account`), 그건 ``pattern.sub`` 한 줄로는
    #    안 된다. ``_credit_sub`` 이 Luhn 으로 되돌리는 것과 같은 구조다.
    #    순서도 그대로 유지한다: SSN·RRN 뒤여야 ``123-45-6789`` 가 SSN 으로 남는다.
    def _account_sub(match: re.Match[str]) -> str:
        run = match.group(0)
        if not _looks_like_account(run):
            return run
        found.add("ACCOUNT")
        return "[REDACTED_ACCOUNT]"

    sanitized = ACCOUNT_RE.sub(_account_sub, sanitized)

    # 문맥 단서가 있는 2 그룹 계좌. 🔴 단서 단어는 **먹지 않는다** — 캡처 그룹만
    # 치환한다. 단서를 함께 지우면 "계좌 [REDACTED]" 가 "[REDACTED]" 가 되어 읽는
    # 사람이 무엇이 가려졌는지 모른다. (:data:`PASSPORT_RE` 는 예전부터 단서를 함께
    # 먹는데, 같은 이유로 아래에서 그쪽도 그룹 치환으로 바꿨다.)
    def _group_sub(label: str):
        def _do(match: re.Match[str]) -> str:
            found.add(label)
            start, end = match.span(1)
            return match.group(0)[:start - match.start()] + f"[REDACTED_{label}]" \
                + match.group(0)[end - match.start():]
        return _do

    sanitized = ACCOUNT_CONTEXT_RE.sub(_group_sub("ACCOUNT"), sanitized)

    # 여권도 문맥 단서 패턴이라 같은 규칙을 적용한다. 🔴 예전에는 일괄 테이블에 있어서
    #    ``passport AB1234567`` 이 ``[REDACTED_PASSPORT]`` 가 됐다 — 단서 단어까지
    #    사라져 읽는 사람은 무엇이 가려졌는지 몰랐다. 비밀만 지우고 문맥은 남긴다.
    for _pattern in (PASSPORT_RE, PASSPORT_SPACED_RE):
        sanitized = _pattern.sub(_group_sub("PASSPORT"), sanitized)

    sanitized = CREDIT_CARD_CANDIDATE_RE.sub(_credit_sub, sanitized)
    return sanitized, sorted(found)


@dataclass
class GuardDecision:
    allowed: bool
    action: str
    reasons: list[str] = field(default_factory=list)
    sanitized: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "action": self.action,
            "reasons": self.reasons,
            "sanitized": self.sanitized,
            "metadata": self.metadata,
        }


_DISPATCH_BARRIER_SCOPE = "agent-shield/dispatch-barrier/v1"


class DispatchBarrierViolation(RuntimeError):
    """The arguments changed between authorisation and dispatch."""

    def __init__(self, reasons: list[str]):
        super().__init__("; ".join(reasons))
        self.reasons = reasons


@dataclass(frozen=True)
class DispatchBarrier:
    """What the arguments looked like at the instant they were authorised.

    ``authorize_tool`` answers a question about the arguments *as they are when
    it runs*. Nothing re-asks that question before the handler executes, so an
    argument mutated in between is executed unexamined — the call that ran was
    never the call that was approved. Recomputing the digests immediately before
    dispatch turns that window from silent into blocked.

    Digests are per-argument, not one digest over the whole mapping. A single
    value the canonicaliser cannot encode (a database handle, an HTTP client)
    would otherwise blind the check for *every* other argument, which is the
    opposite of what a guard should do when it meets something it cannot read.
    """

    tool_name: str
    # key -> digest, or None when that argument is not canonicalisable. The
    # original key object is kept rather than ``str(key)``: collapsing 1 and "1"
    # to one entry is the same coercion class this module removed elsewhere.
    digests: dict[Any, str | None] = field(default_factory=dict)
    # True when the approval token verified an intent binding for this call, so
    # strict canonicalisation demonstrably succeeded at authorisation time.
    approval_bound: bool = False

    @property
    def unverifiable(self) -> tuple[str, ...]:
        return tuple(sorted(str(k) for k, v in self.digests.items() if v is None))


def _barrier_digest(tool_name: str, key: Any, value: Any) -> str | None:
    """Digest one argument, or ``None`` when it cannot be canonicalised.

    The key is part of the material so renaming an argument to one holding the
    same value is a change, not a no-op.
    """
    try:
        return canonical_digest(
            f"{_DISPATCH_BARRIER_SCOPE}|{tool_name}", {"k": key, "v": value}, strict=True
        )
    except NotCanonicalizable:
        return None


class RuntimeGuard:
    """Deterministic L4 guard for inputs, outputs, tool calls, and URL egress."""

    def __init__(
        self,
        policy: CompilerPolicy | None = None,
        *,
        crescendo_threshold: int = 3,
        loop_max_repeats: int = 3,
        state_store: StateStore | None = None,
        input_detectors: list[Detector] | None = None,
        output_detectors: list[Detector] | None = None,
        multimodal_scorer: MultimodalScorer | None = None,
        svid_verifier: SvidVerifier | None = None,
        kill_switch: Any = None,
        tracer: Any = None,
    ):
        self.policy = policy or CompilerPolicy()
        self.crescendo_threshold = crescendo_threshold
        self.loop_max_repeats = loop_max_repeats
        # Distributed-state seam: inject a shared StateStore for multi-worker
        # deployments; defaults to process-local in-memory.
        self.store: StateStore = state_store or InMemoryStateStore()
        # Pluggable detection seams (core stays regex / zero-dependency).
        self.input_detectors = input_detectors or []
        self.output_detectors = output_detectors or []
        self.multimodal_scorer = multimodal_scorer
        self.svid_verifier = svid_verifier
        # 5.9 — an emergency stop that does not depend on the model loop. Taken
        # structurally (duck-typed ``tripped_reasons``) so runtime does not
        # import killswitch and create a cycle.
        self.kill_switch = kill_switch
        # Crescendo risk lives in a caller-owned dict; serialise the
        # read-modify-write so concurrent turns accumulate instead of racing.
        self._session_lock = _threading.RLock()
        # 6.2 — optional TraceRecorder; every guard decision emits a Guardrail
        # span when present. Also duck-typed.
        self.tracer = tracer
        # Stateful ceilings (loop / budget / rate / nonce) are only fleet-wide
        # when the store is. Surfaced on each decision so an operator does not
        # have to infer it from a docstring.
        self.state_is_shared = bool(getattr(self.store, "shared", False))

    @classmethod
    def hardened(cls, policy: CompilerPolicy | None = None, **kwargs: Any) -> "RuntimeGuard":
        """Build a guard with the dependency-free semantic detector pre-wired.

        A bare ``RuntimeGuard()`` runs only the core regex, so paraphrased and
        multilingual injections that the single pattern misses slip through
        until an operator supplies ``input_detectors``. This closes that opt-in
        gap without adding a dependency: it seeds the zero-dependency
        :class:`~agent_shield.detectors.KeywordSemanticDetector` (English +
        Korean cues). Caller-supplied ``input_detectors`` are appended, and for
        real coverage inject a trained model implementing the Detector protocol.

        🔴 **This does not change the policy posture.** The name invites the
        opposite reading, so measure it: ``RuntimeGuard()`` and
        ``RuntimeGuard.hardened()`` report an *identical* :meth:`posture` — all
        twelve configurable protections stay inert, so a "hardened" guard still
        accepts a forged ``approval_id``, still permits any HTTPS destination,
        and still has no rate limit. Only detector coverage improves.

        For a genuinely armed posture use :meth:`strict`, which requires the
        secrets those protections cannot be switched on without.
        """
        from .detectors import KeywordSemanticDetector

        extra = kwargs.pop("input_detectors", None) or []
        return cls(policy, input_detectors=[KeywordSemanticDetector(), *extra], **kwargs)

    @classmethod
    def strict(
        cls,
        *,
        approval_secret: str,
        allowed_domains: list[str],
        manifest_secret: str | None = None,
        trusted_spiffe_domains: list[str] | None = None,
        rate_limit_max_calls: int = 60,
        tool_arg_policies: dict[str, Any] | None = None,
        policy: CompilerPolicy | None = None,
        **kwargs: Any,
    ) -> "RuntimeGuard":
        """Build a guard whose advertised protections are actually armed.

        Every knob :meth:`posture` reports as inert *and that a policy alone can
        switch on* is armed here. It exists because nothing shipped did that: the
        only preset was :meth:`hardened`, which arms none of them, and reaching an
        armed posture took eleven explicit assignments that appeared solely inside
        a test.

        ``approval_secret`` and ``allowed_domains`` are **required arguments, not
        defaults**, and are rejected when empty, because neither can be invented
        on the operator's behalf: without a verifier secret an unsigned
        ``approval_id`` is the only thing left to check, and an empty allowlist
        means every HTTPS host is reachable. A preset that accepted
        ``approval_secret=""`` would report itself strict while leaving exactly
        the protections it advertises inert.

        The supplied ``policy`` is **copied, not mutated**. Arming a policy object
        in place reached through every other guard already holding it, silently
        changing the posture of unrelated code.

        Not armed here, and why:

        * ``manifest_signature_verification``, ``agent_identity_trust`` and
          ``parameter_policies`` need operator-specific values — pass
          ``manifest_secret=``, ``trusted_spiffe_domains=``,
          ``tool_arg_policies=`` and they are armed too.
        * ``kill_switch`` and ``tracing`` need caller-owned objects (pass
          ``kill_switch=`` / ``tracer=``).
        * ``shared_state`` needs a shared :class:`~agent_shield.state.StateStore`
          — one process cannot make fleet-wide ceilings fleet-wide.

        Check the result rather than trusting this list: ``strict(...).posture()``
        names anything still inert.
        """
        if not approval_secret:
            raise ValueError(
                "strict() requires a non-empty approval_secret — without a verifier "
                "secret any approval_id string authorises an irreversible action"
            )
        if not allowed_domains:
            raise ValueError(
                "strict() requires a non-empty allowed_domains — an empty allowlist "
                "permits every HTTPS destination"
            )
        if rate_limit_max_calls <= 0:
            raise ValueError("strict() requires rate_limit_max_calls > 0 to arm the rate limit")
        # Copy: mutating the caller's policy would re-arm every other guard
        # already constructed from it.
        base = _copy.deepcopy(policy) if policy is not None else CompilerPolicy()
        base.approval_secret = approval_secret
        base.require_signed_approval = True
        base.approval_single_use = True
        base.allowed_domains = list(allowed_domains)
        base.require_declared_tool_hints = True
        base.require_idempotency_key = True
        base.rate_limit_max_calls = rate_limit_max_calls
        # These two default to True, so a *default* policy has them armed and it
        # is easy to forget them here — but a supplied policy may have turned
        # them off, and "strict" must not silently inherit that.
        base.block_tainted_args = True
        base.require_memory_provenance = True
        # KISA M02/M03/M04. strict()의 계약은 "정책만으로 켤 수 있는 보호는
        # 전부 켠다"이고 이 플래그가 정확히 그 부류다 — 빼두면 strict가
        # 스스로 세운 약속을 어긴다.
        base.block_sensitive_disclosure = True
        if manifest_secret:
            base.manifest_secret = manifest_secret
            base.require_signed_manifest = True
        if trusted_spiffe_domains:
            base.trusted_spiffe_domains = list(trusted_spiffe_domains)
        if tool_arg_policies:
            base.tool_arg_policies = dict(tool_arg_policies)
        return cls.hardened(base, **kwargs)

    @classmethod
    def kisa(
        cls,
        policy: CompilerPolicy | None = None,
        *,
        approval_secret: str,
        allowed_domains: list[str],
        kill_switch: "KillSwitch | None" = None,
        rate_limit_max_calls: int = 60,
        **kwargs: Any,
    ) -> "RuntimeGuard":
        """:meth:`strict` plus the KISA manual's model-layer and kill-switch controls.

        Source: 과학기술정보통신부/KISA 『AI 보안 위협 대응 매뉴얼』 (2026-07-08,
        231p). Its 21-threat taxonomy is a different corpus from the 64p guide
        the rest of this library was built against, and an audit on 2026-08-06
        found the model layer (M02/M03/M04) uncovered while the agent layer
        (A01–A04) and H02 were already implemented.

        What this preset adds over :meth:`strict`:

        * **kill_switch** — H02's checklist asks outright whether a runaway
          agent can be force-stopped. ``strict()`` leaves ``kill_switch`` inert
          unless the caller passes one, so this preset constructs it — **sharing
          the guard's own state store**, so a trip is visible to every guard
          built on that store. It is exposed as ``guard.kill_switch``.

        🔴 **The delta is only that.** ``block_sensitive_disclosure`` was moved
        into :meth:`strict` because strict's contract is "everything a policy
        alone can arm is armed", and this flag is exactly that — leaving it out
        would have made strict break its own promise. So the honest summary is:
        ``strict()`` already gives you the model-layer blocking, and ``kisa()``
        adds the kill switch plus the name that says which document this maps to.

        🔴 **This does not make the library KISA-compliant.** Five of the 21
        threats stay out of reach here: D01–D03 are training-time data controls,
        S02 is model provenance, and S03 (취약 버전 추론 엔진) is dependency
        scanning that belongs to an SCA tool. H01 (공격 능력 지원) is model
        alignment, not a runtime gate. Compliance is a property of the whole
        deployment; this preset only arms what a runtime library can arm.

        ``posture()`` on the result names anything still inert — read it rather
        than trusting this docstring.
        """
        from .killswitch import KillSwitch  # local: killswitch imports runtime types

        base = _copy.deepcopy(policy) if policy is not None else CompilerPolicy()
        base.block_sensitive_disclosure = True
        guard = cls.strict(
            policy=base,
            approval_secret=approval_secret,
            allowed_domains=allowed_domains,
            rate_limit_max_calls=rate_limit_max_calls,
            kill_switch=kill_switch,
            **kwargs,
        )
        if kill_switch is None:
            # 🔴 guard가 만들어진 *뒤에* 붙인다. 앞에서 ``KillSwitch()``를 미리
            # 만들면 자기 소유의 프로세스-로컬 store를 갖게 되고, 공유
            # ``state_store``로 만든 다른 guard는 이 trip을 못 본다 —
            # ``posture()``는 kill_switch와 shared_state를 둘 다 armed로
            # 보고하므로 **거짓 안심**이 된다 (Codex 적대 리뷰 2026-08-06 F1).
            guard.kill_switch = KillSwitch(store=guard.store)
        return guard

    def inspect_input(
        self,
        text: str,
        *,
        max_chars: int = 20000,
        session: dict[str, Any] | None = None,
        agent_id: str | None = None,
        tenant: str | None = None,
        analysis_mode: bool = False,
    ) -> GuardDecision:
        """Inspect untrusted input.

        ``analysis_mode=True`` marks text the agent is *analysing* rather than
        *obeying* — a security incident report, a training doc, a test fixture
        list. Measured false-positive rate on AgentShield's own domain
        (documents that quote attack strings) is **75% core / 88% hardened**:
        a regex cannot tell "quoting an injection" from "issuing" one, so the
        caller has to declare which boundary this is. Pattern hits are still
        reported (as ``*_in_analysis``) but do not block.

        Use it for document ingestion / RAG corpora / log review. Never for the
        live turn input or a tool result — those are the boundaries where the
        model might actually obey the text.
        """
        reasons: list[str] = []
        metadata: dict[str, Any] = {}
        oversize = len(text) > max_chars
        det_block: set[str] = set()
        sanitized: str | None = None
        # Oversize input is already blocked; skip every O(n) pass (normalize+regex
        # scan, detectors, PII redaction) so it can't be a CPU/memory amplifier.
        if oversize:
            reasons.append("input_too_large")
        else:
            # Match on the raw text and on a de-obfuscated view (spacing / zero-width
            # splitters, translated phrasings) so non-English and spread-out attacks
            # no longer bypass the always-on layer.
            normalized = _normalize_for_detection(text)
            candidates = [text]
            if normalized != text:
                candidates.append(normalized)
            candidates.extend(_decoded_views(text))
            for candidate in candidates:
                if PROMPT_ATTACK_RE.search(candidate) or PROMPT_ATTACK_MULTILING_RE.search(candidate):
                    reasons.append("prompt_injection_pattern")
                    break
            # Pluggable semantic/ML detectors augment the core regex (gap: regex ceiling).
            det_reasons, det_block, det_score = run_detectors(self.input_detectors, text, block_threshold=self.policy.semantic_block_threshold)
            reasons.extend(det_reasons)
            if det_score:
                metadata["detector_max_score"] = det_score
            sanitized, pii_types = redact_pii(text)
            if pii_types:
                reasons.append("pii_redacted")
                metadata["pii_types"] = pii_types

        # G5: accumulate Crescendo risk only when the caller maintains a session
        # (skipped for oversize input, which is already blocked, to avoid an O(n) scan).
        if session is not None and not oversize:
            risk = self._accumulate_crescendo_risk(text, reasons, session)
            metadata["crescendo_risk"] = risk
            if risk >= self.crescendo_threshold:
                reasons.append("crescendo_cumulative_risk")

        kill_reasons = self._kill_switch_reasons(action="input", agent_id=agent_id, tenant=tenant)
        reasons.extend(kill_reasons)

        if analysis_mode:
            # Downgrade detection reasons to non-blocking labels; the kill
            # switch and the size cap still bind (they are not about intent).
            downgraded = {"prompt_injection_pattern", "crescendo_cumulative_risk", *det_block}
            reasons = [f"{r}_in_analysis" if r in downgraded else r for r in reasons]
            metadata["analysis_mode"] = True
            det_block = set()

        blocked = {"prompt_injection_pattern", "input_too_large", "crescendo_cumulative_risk", *det_block, *kill_reasons}
        decision = GuardDecision(
            allowed=not any(r in blocked for r in reasons),
            action="input.inspect",
            reasons=reasons,
            sanitized=sanitized,
            metadata=metadata,
        )
        return self._traced(decision, subject="input")

    def _accumulate_crescendo_risk(self, text: str, reasons: list[str], session: dict[str, Any]) -> int:
        """Weighted accumulation with decay so isolated benign turns cool down
        and only sustained escalation trips the cumulative threshold."""
        with self._session_lock:
            return self._accumulate_locked(text, reasons, session)

    def _accumulate_locked(self, text: str, reasons: list[str], session: dict[str, Any]) -> int:
        risk = int(session.get("crescendo_risk", 0))
        turn_risk = 0
        if "prompt_injection_pattern" in reasons:
            turn_risk += 2
        if any(r.startswith("semantic_") for r in reasons):
            turn_risk += 2
        turn_risk += len(CRESCENDO_SIGNAL_RE.findall(text))
        if turn_risk == 0:
            risk = max(0, risk - 1)  # decay on a clean turn
        else:
            risk += turn_risk
        session["crescendo_risk"] = risk
        return risk

    def inspect_output(self, text: str, *, schema: dict[str, Any] | None = None, fact_checker: Any = None, agent_id: str | None = None, tenant: str | None = None) -> GuardDecision:
        reasons: list[str] = []
        metadata: dict[str, Any] = {}
        allowed = True
        sanitized, pii_types = redact_pii(text)
        if pii_types:
            reasons.append("pii_redacted")
            metadata["pii_types"] = pii_types
        before_secret = sanitized
        sanitized = SECRET_OUTPUT_RE.sub("[REDACTED_SECRET]", sanitized)
        if sanitized != before_secret:
            reasons.append("secret_redacted")
        # Pluggable output detectors (e.g. NER PII) flag what regex misses. A
        # detector scoring above the block threshold must actually block — the
        # input path (:inspect_input) already honours ``det_block``; dropping it
        # here let a high-confidence leak through with allowed=True.
        det_reasons, det_block, det_score = run_detectors(self.output_detectors, sanitized, block_threshold=self.policy.semantic_block_threshold)
        if det_reasons:
            reasons.extend(det_reasons)
            metadata["output_detector_flags"] = det_reasons
        if det_score:
            metadata["output_detector_max_score"] = det_score
        if det_block:
            allowed = False
            metadata["output_detector_blocked"] = det_block
        if reasons:
            reasons.append("sensitive_output_redacted")
        # ⑥ 출력 스키마 검증 (opt-in: schema 전달 시) — 구조화 출력 위반은 차단.
        if schema is not None:
            schema_reasons = _validate_output_schema(text, schema)
            if schema_reasons:
                reasons.extend(schema_reasons)
                metadata["schema_violations"] = schema_reasons
                allowed = False
        # KISA M02/M03/M04 — 모델 계층 자산 유출 (deterministic, 항상 탐지).
        # 차단 여부는 정책. 탐지는 끄지 않는다: 기록이 없으면 사후 감사에서
        # 유출이 보이지 않고, 그게 5.7 감사 로그가 존재하는 이유다.
        disclosure_reasons = _detect_sensitive_disclosure(text)
        if disclosure_reasons:
            reasons.extend(disclosure_reasons)
            metadata["sensitive_disclosure"] = disclosure_reasons
            if self.policy.block_sensitive_disclosure:
                allowed = False
                metadata["sensitive_disclosure_blocked"] = True
                # 🔴 sanitized를 반드시 폐기한다. allowed=False만 세우면
                # 통합 어댑터(langgraph wrapper·StreamingRedactor)가 sanitized를
                # 그대로 반환해 **차단했다면서 유출문을 전달**한다 — LP-2505의
                # "함수는 막았는데 어댑터가 흘린다"가 정확히 재현된다
                # (Codex 적대 리뷰 2026-08-06 F2).
                sanitized = SENSITIVE_DISCLOSURE_PLACEHOLDER
        # ⑥ 근거 없는 단정 탐지 (deterministic, 항상) — warning 수준(sanitize 유지).
        claim_reasons = _detect_unsupported_claims(text)
        if claim_reasons:
            reasons.extend(claim_reasons)
            metadata["unsupported_claims"] = claim_reasons
        # ⑥ 사실 검증 hook (opt-in: fact_checker 주입 시) — 실패 항목은 차단. AgentShield는
        # KB/LLM을 직접 호출하지 않으므로 fact-check는 외부 주입(dep-free 원칙 유지).
        if callable(fact_checker):
            fact_issues = list(fact_checker(text) or [])
            if fact_issues:
                reasons.extend(f"fact_check:{issue}" for issue in fact_issues)
                metadata["fact_check_failures"] = fact_issues
                allowed = False
        kill_reasons = self._kill_switch_reasons(action="output", agent_id=agent_id, tenant=tenant)
        if kill_reasons:
            reasons.extend(kill_reasons)
            allowed = False
        decision = GuardDecision(allowed=allowed, action="output.inspect", reasons=reasons, sanitized=sanitized, metadata=metadata)
        return self._traced(decision, subject="output")

    def inspect_tool_result(
        self,
        result: Any,
        *,
        tool_name: str = "",
        max_chars: int | None = None,
        schema: dict[str, Any] | None = None,
        extract: Any = None,
        session: dict[str, Any] | None = None,
        open_world: bool = True,
    ) -> GuardDecision:
        """Guard a tool's *return value* before it re-enters the model context.

        PDF 5.3 #23: "도구 결과를 모델에 넣기 전 길이·형식·콘텐츠를 검사하고 필요
        부분만 추출한다." Tool output is the primary indirect-injection surface
        (web pages, email bodies, DB rows, MCP server replies), and until now it
        was the one leg of the guardrail triangle with no guard at all —
        ``GuardedToolRegistry.call`` returned ``fn(**args)`` untouched.

        Three checks, in the order the PDF lists them:

        * **길이** — truncate at ``tool_result_max_chars`` so a hostile server
          cannot flood the context window.
        * **형식** — optional JSON-schema validation of the structured shape.
        * **콘텐츠** — the same injection patterns as :meth:`inspect_input`
          (raw + de-obfuscated), plus PII/secret redaction.

        ``extract`` implements "필요 부분만 추출": a callable, or a list of keys
        to keep from a dict result. Extraction runs *before* content inspection
        so the model only ever sees the narrowed slice.

        The decision always carries ``metadata["tainted"] = True`` for
        open-world tools, and marks ``session`` so a later
        :meth:`authorize_tool` blocks exfiltration / destructive / secret
        permissions (PDF 5.3 #22).
        """
        reasons: list[str] = list(self._kill_switch_reasons(tool_name=tool_name, action="tool_result"))
        metadata: dict[str, Any] = {"tool_name": tool_name}
        limit = self.policy.tool_result_max_chars if max_chars is None else max_chars

        # 필요 부분만 추출 — narrow first, inspect the narrowed value.
        extracted = result
        if extract is not None:
            try:
                if callable(extract):
                    extracted = extract(result)
                    metadata["extracted"] = True
                elif isinstance(result, dict):
                    extracted = {k: result[k] for k in extract if k in result}
                    metadata["extracted"] = True
                else:
                    # A key list against a non-dict (a DB query returning a list
                    # of rows is the common case) narrows nothing. Claiming
                    # ``extracted`` here made the audit trail assert a redaction
                    # that never happened, so the leak was invisible after the
                    # fact — the opposite of what 5.7 auditing is for.
                    reasons.append("tool_result_extract_inapplicable")
            except Exception:  # noqa: BLE001 — a broken extractor must not open the gate
                reasons.append("tool_result_extract_failed")

        # 형식 검사 (opt-in) — structured replies validate before use.
        if schema is not None:
            schema_reasons = _validate_output_schema(extracted, schema)
            if schema_reasons:
                reasons.extend(schema_reasons)
                metadata["schema_violations"] = schema_reasons

        # Serialise with the cap already in mind: a hostile tool returning a
        # multi-million-element list would otherwise materialise the whole
        # string (and burn the CPU to build it) *before* the length check ran —
        # the same amplification inspect_input already guards against.
        text, serialize_overflow = _bounded_text(extracted, limit)

        # 길이 검사 — truncate rather than reject so a long-but-benign page is
        # still usable; the truncation itself is reported.
        truncated = serialize_overflow
        if limit and len(text) > limit:
            text = text[:limit]
            truncated = True
        if truncated:
            reasons.append("tool_result_truncated")
            metadata["original_length"] = len(extracted) if isinstance(extracted, str) else None

        # 콘텐츠 검사 — identical layers to inspect_input (raw + normalized).
        normalized = _normalize_for_detection(text)
        candidates = [text]
        if normalized != text:
            candidates.append(normalized)
        candidates.extend(_decoded_views(text))
        for candidate in candidates:
            if PROMPT_ATTACK_RE.search(candidate) or PROMPT_ATTACK_MULTILING_RE.search(candidate):
                reasons.append("tool_result_injection")
                break
        det_reasons, det_block, det_score = run_detectors(self.input_detectors, text, block_threshold=self.policy.semantic_block_threshold)
        reasons.extend(det_reasons)
        if det_score:
            metadata["detector_max_score"] = det_score

        sanitized, pii_types = redact_pii(text)
        if pii_types:
            reasons.append("pii_redacted")
            metadata["pii_types"] = pii_types
        before_secret = sanitized
        sanitized = SECRET_OUTPUT_RE.sub("[REDACTED_SECRET]", sanitized)
        if sanitized != before_secret:
            reasons.append("secret_redacted")

        tainted = bool(open_world)
        metadata["tainted"] = tainted
        metadata["truncated"] = truncated
        if tainted and session is not None:
            self.mark_tainted(session, source=tool_name or "tool_result")

        # ``extract_inapplicable`` closes the gate for the same reason
        # ``extract_failed`` does: the caller asked for the payload to be
        # narrowed and it was not, so forwarding the full value would hand the
        # model exactly the fields the call site tried to withhold.
        blocked = {
            "tool_result_injection",
            "tool_result_extract_failed",
            "tool_result_extract_inapplicable",
            *det_block,
        }
        blocked.update(r for r in reasons if r.startswith("output_schema_violation"))
        blocked.update(r for r in reasons if r.startswith("kill_switch"))
        decision = GuardDecision(
            allowed=not any(r in blocked for r in reasons),
            action="tool.result",
            reasons=reasons,
            sanitized=sanitized,
            metadata=metadata,
        )
        # The caller must be able to forward the *guarded* value without
        # re-deriving it: if extraction narrowed the payload or redaction
        # rewrote it, the raw object must never be what flows onward.
        #
        # Structured payloads are redacted in place rather than round-tripped
        # through JSON: serialising, redacting text, then re-parsing loses int
        # keys and tuples, and outright fails when a redaction placeholder lands
        # on an unquoted number — handing the caller a string where a dict was.
        if isinstance(extracted, (dict, list)) and not truncated:
            safe_value: Any = _redact_structure(extracted)
        else:
            safe_value = sanitized
        decision.metadata["safe_value"] = safe_value
        decision.metadata["value_rewritten"] = (
            extract is not None or truncated or sanitized != text or bool(pii_types)
        )
        return self._traced(decision, subject=tool_name)

    # ── Taint propagation (PDF 5.3 #20/#22) ──────────────────────────────
    def mark_tainted(self, session: dict[str, Any], *, source: str = "external") -> None:
        """Record that untrusted content entered this session's context.

        Until now ``tainted_args`` had to be hand-supplied at every call site,
        so the taint rule was effectively inert: nothing in AgentShield ever
        *produced* a taint mark. External content now taints the session
        automatically at the point it is read.
        """
        sources = session.setdefault("taint_sources", [])
        if source not in sources:
            sources.append(source)
        session["tainted"] = True

    @staticmethod
    def is_tainted(session: dict[str, Any] | None) -> bool:
        return bool(session and session.get("tainted"))

    def clear_taint(self, session: dict[str, Any]) -> None:
        """Clear taint after an explicit sanitisation/approval step."""
        session["tainted"] = False
        session["taint_sources"] = []

    def authorize_tool(
        self,
        tool_name: str,
        permission: str,
        args: dict[str, Any] | None = None,
        *,
        tainted_args: set[str] | None = None,
        session: dict[str, Any] | None = None,
        hints: dict[str, Any] | None = None,
        tenant: str | None = None,
        agent_id: str | None = None,
        mcp_headers: dict[str, Any] | None = None,
    ) -> GuardDecision:
        args = args or {}
        reasons: list[str] = []
        metadata: dict[str, Any] = {"tool_name": tool_name, "permission": permission}
        # MCP 2026-07-28 — the routing headers are client-supplied, so the name in
        # the header may not be the call in the body.
        reasons.extend(self._check_mcp_headers(tool_name, mcp_headers, metadata))
        # 5.9 — the emergency stop is checked first and cannot be argued past.
        reasons.extend(self._kill_switch_reasons(tool_name=tool_name, tenant=tenant, agent_id=agent_id, action=permission))
        if permission not in self.policy.allowed_tool_permissions:
            reasons.append(f"permission_not_allowed:{permission}")
        # 5.3 #22 — a tainted context may not reach exfiltration / destructive /
        # secret-access permissions even when the caller holds an approval.
        if self.is_tainted(session) and permission in set(self.policy.tainted_blocked_permissions):
            reasons.append(f"tainted_context_blocks:{permission}")
            metadata["taint_sources"] = list(session.get("taint_sources", []) if session else [])
        # 3.2 — MCP risk annotations are hints; the runtime enforces.
        hint_reasons, hint_meta = self._enforce_tool_hints(tool_name, permission, args, hints)
        reasons.extend(hint_reasons)
        metadata.update(hint_meta)
        # A destructive tool needs approval even when its permission class does
        # not — and that approval must be *verified*, not merely present.
        # Checking only truthiness let ``approval_id="made-up"`` through on the
        # exact call class the gate exists for.
        # Derived from the *effective* hint, not from whether the hint rule
        # already complained: with an approval_id present the rule stays silent,
        # so keying off its reason meant a forged token skipped verification
        # entirely on exactly the destructive calls this gate exists for.
        declared_destructive = bool(hint_meta.get("hints_effective", {}).get("destructive")) and hint_meta.get("hints_supplied")
        needs_approval = permission in set(self.policy.approval_required_permissions) or declared_destructive
        if needs_approval:
            approval_id = args.get("approval_id")
            if not approval_id:
                if not any(r.startswith("destructive_tool_requires_approval") for r in reasons):
                    reasons.append("approval_required")
            else:
                # The hint rule already saw an approval_id; the real verdict is
                # the signature check below, so drop its presence-level reason.
                reasons = [r for r in reasons if not r.startswith("destructive_tool_requires_approval")]
                reasons.extend(self._verify_approval(str(approval_id), tool_name, permission, metadata, args=args))
        url_reasons = self._inspect_urls(args, permission)
        reasons.extend(url_reasons)
        if url_reasons:
            metadata["url_checked"] = True
        arg_reasons = self._inspect_args(tool_name, args)
        reasons.extend(arg_reasons)
        if arg_reasons:
            metadata["arg_policy_checked"] = True
        # Taint check: an untrusted-derived arg reaching a sensitive permission is
        # flagged even without an explicit arg policy (closes the static-PEP gap).
        taint_reasons = self._inspect_taint(tool_name, permission, args, tainted_args)
        if taint_reasons:
            reasons.extend(taint_reasons)
            metadata["tainted"] = sorted(self._discover_tainted(args, tainted_args))
        pending_nonce = metadata.pop("_pending_nonce", None)
        allowed = not reasons
        if allowed and pending_nonce is not None:
            # Burn exactly once, and only for a call that passed every check.
            nonce, ttl = pending_nonce
            if self.store.incr(f"approval_nonce:{nonce}", ttl=ttl) > 1:
                # Lost a race with a concurrent identical call — that one won.
                reasons.append(f"approval_replayed:{nonce}")
                allowed = False
            else:
                metadata["approval_nonce_burned"] = nonce
        decision = GuardDecision(allowed=allowed, action="tool.authorize", reasons=reasons, metadata=metadata)
        return self._traced(decision, subject=tool_name)

    def dispatch_barrier(
        self,
        tool_name: str,
        args: dict[str, Any] | None = None,
        *,
        decision: GuardDecision | None = None,
    ) -> DispatchBarrier:
        """Snapshot the authorised arguments. Call immediately after
        :meth:`authorize_tool` returns an allowed decision.

        Pair with :meth:`verify_dispatch_barrier` immediately before the handler
        runs. Callers that own their own dispatch need both halves; the seams in
        :mod:`agent_shield.integrations` wire them automatically when
        ``policy.runtime_reverify_before_dispatch`` is on.

        This method does not consult that policy flag — an explicit call does
        what it says. The flag governs only the automatic wiring.
        """
        mapping = args or {}
        approval_bound = bool(decision is not None and decision.metadata.get("approval_intent_bound"))
        return DispatchBarrier(
            tool_name=tool_name,
            digests={k: _barrier_digest(tool_name, k, v) for k, v in mapping.items()},
            approval_bound=approval_bound,
        )

    def verify_dispatch_barrier(
        self,
        tool_name: str,
        args: dict[str, Any] | None,
        barrier: DispatchBarrier,
    ) -> GuardDecision:
        """Re-check the arguments against ``barrier``. Raises on divergence.

        Failure direction, by case:

        * an argument added, removed or changed → block. Unambiguous evidence
          that the executed call is not the authorised one.
        * an argument that was canonicalisable at authorisation and is not now →
          block. The value was replaced by something the guard cannot read.
        * an argument that was unreadable at *both* points → cannot be proven
          either way. Blocked when the call is approval-bound (strict
          canonicalisation demonstrably worked there, so an unreadable argument
          is a contradiction), otherwise recorded in ``metadata`` and allowed —
          refusing every tool that accepts a client object would take the guard
          out of the deployments that need it most. This residue is published in
          ``SECURITY-EVIDENCE.md``.

        The verdict is emitted as its own ``tool.dispatch`` decision rather than
        appended to the authorisation metadata: that record was already handed to
        the tracer when ``authorize_tool`` returned, so writing to it afterwards
        would compute an audit trail and discard it. Emission is skipped when
        there is nothing to say — a re-check that matched is silent.

        ``policy.runtime_observe_only`` applies, so an operator staging this
        guard sees ``would_block`` instead of a refusal.
        """
        reasons: list[str] = []
        if barrier.tool_name != tool_name:
            raise DispatchBarrierViolation(
                [f"dispatch_barrier_tool_mismatch:{barrier.tool_name}->{tool_name}"]
            )
        mapping = args or {}
        unreadable: list[str] = []
        for key in mapping.keys() - barrier.digests.keys():
            reasons.append(f"intent_argument_added_after_authorization:{key}")
        for key in barrier.digests.keys() - mapping.keys():
            reasons.append(f"intent_argument_removed_after_authorization:{key}")
        for key, was in barrier.digests.items():
            if key not in mapping:
                continue
            now = _barrier_digest(tool_name, key, mapping[key])
            if was is None and now is None:
                unreadable.append(str(key))
                if barrier.approval_bound:
                    reasons.append(f"intent_unverifiable_at_dispatch:{key}")
                continue
            if was is None or now is None:
                reasons.append(f"intent_unverifiable_after_authorization:{key}")
                continue
            if not hmac.compare_digest(was, now):
                reasons.append(f"intent_mutated_after_authorization:{key}")
        metadata: dict[str, Any] = {"tool_name": tool_name, "dispatch_reverified": True}
        if unreadable:
            metadata["dispatch_reverify_unverifiable"] = sorted(unreadable)
        decision = GuardDecision(
            allowed=not reasons, action="tool.dispatch", reasons=sorted(reasons), metadata=metadata
        )
        if reasons or unreadable:
            decision = self._traced(decision, subject=tool_name)
        if not decision.allowed:
            raise DispatchBarrierViolation(decision.reasons)
        return decision

    def _check_mcp_headers(
        self,
        tool_name: str,
        mcp_headers: dict[str, Any] | None,
        metadata: dict[str, Any],
    ) -> list[str]:
        """Verify the MCP 2026-07-28 routing headers against the actual call.

        The final spec requires ``Mcp-Method`` and ``Mcp-Name`` on every HTTP
        request so gateways can route and throttle without parsing the body. The
        spec is explicit that this creates a new trust problem: the headers are
        filled in by the *client*, so the name advertised in the header need not
        be the call carried in the body, and **the server must check that the two
        agree — a gateway's decision must never stand in for the final
        authorization check**.

        Structurally this is the same mistake as believing a tool's risk
        annotations (3.2), which is why the check lives beside
        ``_enforce_tool_hints`` and blocks rather than warns: a mismatch means the
        rate limit, the audit trail and any gateway policy were all applied to a
        different tool than the one about to run.
        """
        # ``None`` means the caller does not speak the new spec — pre-spec call
        # sites must keep working. An *empty mapping* is different: the caller
        # opted in and supplied nothing, which is precisely the missing-header
        # case. Collapsing the two let ``mcp_headers={}`` skip every check.
        if mcp_headers is None:
            return []
        reasons: list[str] = []
        # HTTP header names are case-insensitive, so ``MCP-NAME`` is the same
        # header as ``Mcp-Name``; matching two hand-picked spellings rejected
        # valid requests as "missing".
        folded = {str(k).lower(): v for k, v in mcp_headers.items()}
        declared_name = folded.get("mcp-name")
        declared_method = folded.get("mcp-method")
        metadata["mcp_headers_checked"] = True
        if declared_name is None or str(declared_name).strip() == "":
            reasons.append("mcp_name_header_missing")
        elif str(declared_name) != tool_name:
            # The gateway throttled/logged ``declared_name``; the body runs
            # ``tool_name``. Whichever is authorised, they are not the same call.
            reasons.append(f"mcp_header_name_mismatch:{declared_name}!={tool_name}")
        if declared_method is None or str(declared_method).strip() == "":
            # An empty method is as useless to a gateway as an absent one, and
            # accepting it reintroduced the header-is-optional hole.
            reasons.append("mcp_method_header_missing")
        else:
            metadata["mcp_method"] = str(declared_method)
        return reasons

    def inspect_mcp_cache_directive(
        self,
        *,
        ttl_ms: Any = None,
        cache_scope: Any = None,
        tenant: str | None = None,
        user_id: str | None = None,
    ) -> GuardDecision:
        """Guard an MCP 2026-07-28 cacheable list/read response.

        The final spec lets a server attach ``ttlMs`` and ``cacheScope`` to tool/
        prompt/resource listings so clients stop re-fetching them every turn. The
        saving is real and so is the failure mode the spec names: a
        ``cacheScope`` set too broadly serves user A's tool list to user B. That
        is the tenant-boundary problem wearing a cache as a disguise, so it is
        checked the same way — the response may not be shared more widely than
        the authority that produced it.

        A response produced under a tenant or user identity must therefore not be
        cached beyond that principal. The scope is matched by **allowlisting the
        narrow values** and treating everything else as too broad, rather than
        blacklisting broad-sounding words:

        * a blacklist fails open on the spellings nobody listed — tenant-scoped
          ``"company-wide"`` and ``"enterprise"`` sailed through;
        * substring matching on short markers fails *closed* on innocent names —
          ``"all"`` inside ``"wallet"``, ``"call-scoped"`` and ``"installation"``
          rejected three legitimate scopes.

        Matching is on whole tokens (split on non-alphanumerics), so
        ``"per-user"`` and ``"user_scope"`` are recognised while ``"wallet"`` is
        not mistaken for ``"all"``. An unrecognised scope is reported rather than
        assumed safe: with the wire format unverified, "I do not know how widely
        this may be shared" must not mean "share it".
        """
        reasons: list[str] = []
        metadata: dict[str, Any] = {"cache_scope": cache_scope, "ttl_ms": ttl_ms, "tenant": tenant}
        scoped_to_principal = bool(tenant or user_id)
        text = str(cache_scope).strip().lower() if cache_scope is not None else ""
        tokens = {t for t in re.split(r"[^a-z0-9]+", text) if t}

        if ttl_ms is not None:
            try:
                ttl = float(ttl_ms)
            except (TypeError, ValueError):
                reasons.append(f"mcp_cache_ttl_malformed:{ttl_ms!r}")
            else:
                # NaN/inf are floats but order comparisons against them are all
                # False, so a NaN TTL slipped past both the negative and the
                # positive branch and was treated as "no TTL declared".
                if not math.isfinite(ttl):
                    reasons.append(f"mcp_cache_ttl_malformed:{ttl_ms!r}")
                elif ttl < 0:
                    reasons.append(f"mcp_cache_ttl_negative:{ttl}")
                elif ttl > 0 and not text:
                    # Cacheable but unscoped: the client must guess who may reuse
                    # it, and guessing wide is the cheap default.
                    reasons.append("mcp_cache_scope_undeclared")

        if text and scoped_to_principal and not tokens & _MCP_NARROW_CACHE_SCOPES:
            # Both branches block. They are reported separately because the
            # operator's next move differs: a known-broad scope is a policy
            # mistake to correct, an unrecognised one may just be a spelling this
            # allowlist has not learned yet — and silently calling it "too broad"
            # would send someone hunting for an over-sharing bug that isn't there.
            if tokens & _MCP_BROAD_CACHE_SCOPES:
                reasons.append(f"mcp_cache_scope_too_broad:{cache_scope}")
            else:
                reasons.append(f"mcp_cache_scope_unrecognised:{cache_scope}")
            metadata["recognised_narrow_scopes"] = sorted(_MCP_NARROW_CACHE_SCOPES)

        decision = GuardDecision(
            allowed=not reasons, action="mcp.cache_directive", reasons=reasons, metadata=metadata
        )
        return self._traced(decision, subject=str(cache_scope or ""))

    def _enforce_tool_hints(
        self,
        tool_name: str,
        permission: str,
        args: dict[str, Any],
        hints: dict[str, Any] | None,
    ) -> tuple[list[str], dict[str, Any]]:
        """Turn MCP tool annotations into enforcement (PDF 3.2).

        The MCP spec states these are *hints* and that an untrusted server's
        annotations must not be believed, so:

        * absent metadata → assume the worst ("쓰기 가능·파괴적·비멱등·외부 접촉");
        * ``destructive`` → approval is mandatory even if the permission class
          would not otherwise require it (미리보기·승인·백업·트랜잭션);
        * ``idempotent=False`` → an idempotency key must accompany the call;
        * ``openWorld`` → the result must be treated as tainted downstream;
        * ``readOnly=True`` claimed by a write-class permission → contradiction,
          flagged rather than trusted.

        Adoption boundary: enforcement engages once a caller **declares** hints
        (a new API surface, so nothing pre-existing breaks). A call with no
        hints at all gets a non-blocking ``tool_hints_undeclared`` advisory
        instead — unless ``policy.require_declared_tool_hints`` is set, which is
        the strict reading and does block. This mirrors ``tool_arg_policies``
        (tools without a configured policy pass through) rather than forcing a
        breaking default on every existing integration.
        """
        if not self.policy.conservative_tool_hints:
            return [], {}
        reasons: list[str] = []
        supplied = dict(hints or {})
        declared = hints is not None
        # Conservative defaults for anything the server did not assert.
        read_only = bool(supplied.get("readOnlyHint", supplied.get("readOnly", False)))
        destructive = bool(supplied.get("destructiveHint", supplied.get("destructive", not read_only)))
        idempotent = bool(supplied.get("idempotentHint", supplied.get("idempotent", False)))
        open_world = bool(supplied.get("openWorldHint", supplied.get("openWorld", True)))
        meta: dict[str, Any] = {
            "hints_effective": {
                "readOnly": read_only,
                "destructive": destructive,
                "idempotent": idempotent,
                "openWorld": open_world,
            },
            "hints_supplied": declared,
        }
        # A server-declared openWorld=False does NOT suppress tainting (the
        # integration layer taints unless a *local* closed_world assertion
        # exists), so recording "not tainted" here would make the audit trail
        # contradict the runtime behaviour.
        meta["result_should_be_tainted"] = True
        meta["open_world_claimed_by_tool"] = open_world

        if not declared:
            # Advisory only: surface the missing risk metadata without breaking
            # a call site that predates this API. Strict mode makes it a block.
            meta["hints_undeclared"] = True
            if self.policy.require_declared_tool_hints:
                return [f"tool_hints_undeclared:{tool_name}"], meta
            return [], meta

        write_class = permission in set(self.policy.approval_required_permissions) | set(self.policy.tainted_blocked_permissions)
        if read_only and write_class:
            # Never trust a read-only claim from a write-capable call path.
            reasons.append(f"tool_hint_contradiction:{tool_name}:readOnly_but_{permission}")
        if destructive and not args.get("approval_id"):
            reasons.append(f"destructive_tool_requires_approval:{tool_name}")
        if (
            self.policy.require_idempotency_key
            and not idempotent
            and write_class
            and not (args.get("idempotency_key") or args.get("idempotencyKey"))
        ):
            reasons.append(f"non_idempotent_tool_missing_key:{tool_name}")
        return reasons, meta

    def _kill_switch_reasons(
        self,
        *,
        tool_name: str | None = None,
        tenant: str | None = None,
        agent_id: str | None = None,
        action: str | None = None,
        run_id_hint: str | None = None,
    ) -> list[str]:
        """Every guard entry point consults this.

        Covering only input/output/tool-authorize left a halted agent able to
        keep ingesting tool results, writing memory and authenticating peers —
        a "kill" switch that stops some of the agent is not a kill switch.
        ``run_id_hint`` is accepted for call-site symmetry; runs are not a
        kill-switch scope (use agent/tenant).
        """
        if self.kill_switch is None:
            return []
        try:
            raw = list(self.kill_switch.tripped_reasons(agent=agent_id, tool=tool_name, tenant=tenant, action=action))
        except Exception:  # noqa: BLE001 — a broken switch must fail closed, not open
            return ["kill_switch_unavailable"]
        # Observe-only exempts a reason by its ``kill_switch`` prefix. A custom
        # switch is free to name its reasons anything; one that returned
        # "halted:global" would be silently downgraded to an observation while
        # the operator believed the emergency stop still bound. Normalise here,
        # at the one place every entry point already goes through.
        return [r if str(r).startswith("kill_switch") else f"kill_switch:{r}" for r in raw]

    def _observe_only(self, decision: GuardDecision) -> GuardDecision:
        """Downgrade a block to an observation when the guard runs in shadow.

        Every guard entry point returns through :meth:`_traced`, so the shadow
        switch lives here rather than in each check — a mode that covers only
        some of the decisions would give a migration a false picture of what the
        policy is about to reject.

        The reasons are *moved* into ``metadata`` rather than left in place: a
        decision that is `allowed` while still carrying reasons invites a caller
        to treat "shadow observation" as "block", which is the exact confusion
        this mode exists to avoid. ``would_block`` is the field to log on.
        """
        # `is True`, not truthiness: a policy file that says "false" produces the
        # non-empty string "false", and turning every security block into an
        # allow is not a failure mode a typo should be able to reach.
        if getattr(self.policy, "runtime_observe_only", False) is not True or decision.allowed:
            return decision
        enforced = [r for r in decision.reasons if str(r).startswith("kill_switch")]
        decision.metadata["observe_only"] = True
        decision.metadata["would_block"] = True
        decision.metadata["observe_only_reasons"] = list(decision.reasons)
        if enforced:
            # The emergency stop is not part of the policy being migrated.
            decision.metadata["observe_only_overridden"] = enforced
            return decision
        decision.allowed = True
        decision.reasons = []
        return decision

    def _traced(self, decision: GuardDecision, *, subject: str = "") -> GuardDecision:
        """Emit a Guardrail span for this decision when a tracer is wired (PDF 6.2)."""
        decision = self._observe_only(decision)
        if self.tracer is not None:
            try:
                self.tracer.record_guard_decision(decision, subject=subject)
            except Exception:  # noqa: BLE001 — telemetry never breaks the guarded path
                pass
        return decision

    def _verify_approval(
        self,
        approval_id: str,
        tool_name: str,
        permission: str,
        metadata: dict[str, Any],
        *,
        args: dict[str, Any] | None = None,
    ) -> list[str]:
        """Verify a HITL approval token — signature + expiry + target binding.

        PDF principle "부탁 ≠ 방어": trusting a bare ``approval_id`` string lets
        the model self-approve an irreversible action by inventing any value.
        When ``policy.approval_secret`` is set, the token must be a valid
        ``issue_approval`` HMAC bound to *this* tool+permission and unexpired.

        Backward-compatible: with no secret configured the presence check is
        preserved (legacy behaviour) but flagged ``approval_unsigned`` so an
        operator can see the gate is running in trust-the-caller mode.
        """
        secret = self.policy.approval_secret
        if not secret:
            if self.policy.require_signed_approval:
                # Deny-by-default: an unsigned token cannot authorize an
                # irreversible action, so the model cannot self-grant by
                # inventing an approval_id when no verifier secret exists.
                return ["approval_unsigned_rejected"]
            metadata["approval_unsigned"] = True
            return []
        body, sep, sig = approval_id.rpartition(".")
        if not sep or not body:
            return ["approval_signature_malformed"]
        expected = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return ["approval_signature_invalid"]
        try:
            payload = _json.loads(base64.urlsafe_b64decode(body.encode()))
        except (ValueError, TypeError, _json.JSONDecodeError):
            return ["approval_payload_malformed"]
        exp = payload.get("exp")
        # NaN compares false against everything and infinity never falls behind
        # the clock, so `exp < now` alone minted tokens that never expire.
        # A bool is an int in Python and is not a timestamp.
        if isinstance(exp, bool) or not isinstance(exp, (int, float)) or not math.isfinite(exp):
            return ["approval_expiry_malformed"]
        if exp < time.time():
            return ["approval_expired"]
        if payload.get("tool") != tool_name:
            return [f"approval_tool_mismatch:{payload.get('tool')}"]
        if payload.get("perm") != permission:
            return [f"approval_permission_mismatch:{payload.get('perm')}"]
        # PDF 5.5 / 10.6 — an approval screen must say *what*, *how many*, with
        # *what blast radius*, and whether it is reversible. Binding only
        # tool+permission let an operator approve "refund one customer" and the
        # agent execute "refund twelve". These bounds are only checked when the
        # issuer set them, so existing tokens keep working.
        scope_reasons = self._verify_approval_scope(payload, args or {}, metadata)
        if scope_reasons:
            return scope_reasons
        # Replay protection. The nonce must NOT be burned here: this runs before
        # the URL/arg/taint checks, so a call rejected for an unrelated reason
        # (a domain outside the allowlist) would consume the operator's one-time
        # approval and permanently deny the corrected retry — the approval spent
        # on an action that never happened. Burning is deferred to the end of
        # authorize_tool, once the call is actually authorized.
        if self.policy.approval_single_use:
            nonce = payload.get("nonce")
            if not nonce:
                return ["approval_missing_nonce"]
            if self.store.get_int(f"approval_nonce:{nonce}") > 0:
                return [f"approval_replayed:{nonce}"]
            metadata["_pending_nonce"] = (str(nonce), max(1.0, float(exp) - time.time()))
        metadata["approval_verified"] = True
        for key in ("max_count", "blast_radius", "reversible", "nonce"):
            if payload.get(key) is not None:
                metadata[f"approval_{key}"] = payload[key]
        return []

    def _verify_approval_scope(self, payload: dict[str, Any], args: dict[str, Any], metadata: dict[str, Any]) -> list[str]:
        """Every declared bound must be *proven* satisfied, never assumed.

        The rule throughout: an unparseable or absent request value is a
        verification failure, not a pass. A bound that only rejects well-formed
        oversized values is trivially bypassed by sending a string.
        """
        for field_name, arg_names, reason in (
            ("max_count", ("count", "item_count"), "count"),
            ("blast_radius", ("blast_radius", "amount"), "blast_radius"),
        ):
            if field_name not in payload:
                continue
            bound = payload[field_name]
            if not isinstance(bound, (int, float)) or isinstance(bound, bool) or bound != bound:
                # A malformed bound in a signed token (a string, a bool, NaN)
                # must fail closed. Skipping it silently turned a "max 1"
                # approval typo into an unlimited one.
                return [f"approval_{reason}_bound_malformed"]
            # Every alias the tool might read is checked, not just the first
            # present one: sending count=1 alongside item_count=1000 would
            # otherwise satisfy the bound while the tool acts on the larger.
            values = [_as_number(args[name]) for name in arg_names if name in args]
            if not values:
                return [f"approval_{reason}_undeclared"]
            if any(v is None for v in values):
                # Non-numeric ("999999", "nan") is unverifiable, not permitted.
                return [f"approval_{reason}_unverifiable"]
            worst = max(values)  # type: ignore[type-var]
            if any(v < 0 for v in values):  # type: ignore[operator]
                # Negative is not "less than the ceiling" — it is out of range,
                # and a tool that reads it as "all remaining" would be
                # unconstrained by an approval that looked satisfied.
                return [f"approval_{reason}_out_of_range:{min(values)}"]  # type: ignore[type-var]
            if _exceeds_bound(worst, bound):
                return [f"approval_{reason}_exceeded:{worst}>{bound}"]
        if "reversible" in payload:
            # Only a real bool is a reversibility claim. `is True` silently
            # ignored `"true"` or `1`, so an issuer whose serialiser stringified
            # the flag minted an approval with no reversibility bound at all.
            if not isinstance(payload["reversible"], bool):
                return ["approval_reversibility_bound_malformed"]
        if payload.get("reversible") is True:
            declared = _as_tristate_bool(args.get("reversible"))
            if declared is not True:
                # Absent or unparseable is a verification failure: a reversible
                # approval must not authorise an action whose reversibility the
                # caller never asserted.
                return ["approval_reversibility_mismatch"]
        target_reasons = self._verify_approval_target(payload, args, metadata)
        if target_reasons:
            return target_reasons
        return self._verify_approval_intent(payload, args, metadata)

    def _verify_approval_target(self, payload: dict[str, Any], args: dict[str, Any], metadata: dict[str, Any]) -> list[str]:
        """Bind the approval to *what* it acts on, not only to which tool.

        ``max_count``/``blast_radius`` bound magnitude; nothing bound identity.
        An approval of "refund order A" therefore also cleared "refund order B"
        and "refund to account attacker" — same tool, same permission, same
        amount. Each named argument must be present and canonically equal to the
        value that was approved; absent is a failure, not a pass, for the same
        reason an unparseable bound is.
        """
        bound = payload.get("target")
        if bound is None:
            return []
        if not isinstance(bound, dict) or not bound:
            return ["approval_target_bound_malformed"]
        for name in sorted(bound):
            if name not in args:
                return [f"approval_target_undeclared:{name}"]
            try:
                actual = canonical(args[name], strict=True)
            except NotCanonicalizable:
                return [f"approval_target_unverifiable:{name}"]
            if actual != bound[name]:
                return [f"approval_target_mismatch:{name}"]
        metadata["approval_target_bound"] = sorted(bound)
        return []

    def _verify_approval_intent(self, payload: dict[str, Any], args: dict[str, Any], metadata: dict[str, Any]) -> list[str]:
        """Bind the approval to the *whole* call, recomputed at execution time.

        The exclusion list is read from the signed payload, never from the
        request: an exclusion the caller could choose is an exclusion the
        attacker could choose.
        """
        bound = payload.get("intent")
        if bound is None:
            if "intent_exclude" in payload:
                # An exclusion list without a digest excludes arguments from a
                # binding that does not exist — a malformed token, not a permit.
                return ["approval_intent_bound_malformed"]
            return []
        if not isinstance(bound, str) or not bound:
            return ["approval_intent_bound_malformed"]
        excluded = payload.get("intent_exclude", [])
        if not isinstance(excluded, list) or any(not isinstance(name, str) for name in excluded):
            return ["approval_intent_bound_malformed"]
        try:
            actual = approval_intent_digest(str(payload.get("tool")), args, exclude=excluded)
        except (NotCanonicalizable, TypeError):
            # "I cannot prove these are the approved arguments" resolves to deny.
            # TypeError covers a caller that reached the guard with something
            # other than an argument mapping: unrecognisable, therefore unproven.
            return ["approval_intent_unverifiable"]
        if not hmac.compare_digest(actual, bound):
            return ["approval_intent_mismatch"]
        metadata["approval_intent_bound"] = True
        if excluded:
            metadata["approval_intent_exclude"] = list(excluded)
        return []

    def _discover_tainted(self, args: dict[str, Any], tainted_args: set[str] | None) -> set[str]:
        """Explicitly declared taint plus every arg carrying a nested marker.

        Kept separate from :meth:`_inspect_taint` so the audit record can report
        the *same* set the block decision used. ``metadata["tainted"]`` used to
        echo only ``tainted_args``, so a call blocked purely on an auto-discovered
        marker left no trace of what triggered it.
        """
        marked = set(tainted_args or [])
        marked.update(name for name, value in args.items() if _contains_taint_marker(value))
        return marked

    def _inspect_taint(self, tool_name: str, permission: str, args: dict[str, Any], tainted_args: set[str] | None) -> list[str]:
        if not self.policy.block_tainted_args:
            return []
        marked = self._discover_tainted(args, tainted_args)
        if not marked:
            return []
        sensitive = set(self.policy.approval_required_permissions)
        if permission not in sensitive:
            return []
        return [f"tainted_arg_to_sensitive_tool:{tool_name}.{name}" for name in sorted(marked) if name in args]

    def rate_limit_guard(self, key: str, *, max_calls: int | None = None, window_seconds: float | None = None, tenant: str | None = None) -> GuardDecision:
        """Sliding-window rate limit backed by the (optionally shared) store."""
        max_calls = max_calls if max_calls is not None else self.policy.rate_limit_max_calls
        window = window_seconds if window_seconds is not None else self.policy.rate_limit_window_seconds
        if not max_calls or max_calls <= 0:
            return GuardDecision(allowed=True, action="rate.limit", reasons=[], metadata={"key": key, "disabled": True})
        namespaced = f"{tenant}|{key}" if tenant else key
        count = self.store.incr(f"rate:{namespaced}", ttl=window)
        reasons = list(self._kill_switch_reasons(action="rate_limit"))
        if count > max_calls:
            reasons.append("rate_limit_exceeded")
        return self._traced(GuardDecision(
            allowed=not reasons,
            action="rate.limit",
            reasons=reasons,
            metadata={"fleet_wide": self.state_is_shared, "key": key, "tenant": tenant, "count": count, "max_calls": max_calls, "window_seconds": window},
        ), subject=key)

    def _inspect_args(self, tool_name: str, args: dict[str, Any]) -> list[str]:
        """G4: parameter-level policy enforcement point (Progent-style).

        Tools without a configured arg policy pass through (gradual adoption).
        """
        policies = self.policy.tool_arg_policies.get(tool_name)
        if not policies:
            return []
        reasons: list[str] = []
        for arg_name, rules in policies.items():
            if arg_name not in args:
                if rules.get("required"):
                    reasons.append(f"arg_policy_violation:{tool_name}.{arg_name}:required")
                continue
            value = args[arg_name]
            reasons.extend(_check_arg_rules(tool_name, arg_name, value, rules))
        return reasons

    def budget_guard(self, spent: float, limit: float, *, run_id: str | None = None) -> GuardDecision:
        """G7: per-run cost/token budget circuit breaker.

        Stateless by default. Pass ``run_id`` to accumulate spend across calls in
        the (optionally shared) store instead of trusting a caller-tracked total.
        """
        total = spent
        if run_id is not None:
            total = self.store.add_float(f"budget:{run_id}", spent)
        reasons = list(self._kill_switch_reasons(action="budget", run_id_hint=run_id))
        if total > limit:
            reasons.append("budget_exceeded")
        return self._traced(GuardDecision(
            allowed=not reasons,
            action="run.budget",
            reasons=reasons,
            metadata={"fleet_wide": self.state_is_shared, "spent": spent, "total": total, "limit": limit, "run_id": run_id},
        ), subject=run_id or "")

    def loop_guard(self, tool_name: str, args: dict[str, Any] | None = None, *, count: int | None = None, scope: str = "", tenant: str | None = None) -> GuardDecision:
        """G7: broken-record / runaway loop breaker.

        Stateful via the shared store by default (counts identical tool+args
        calls, so it survives across workers). Callers that prefer to stay
        stateless can pass an explicit ``count``. ``scope`` namespaces the
        counter (e.g. per session/run).
        """
        args = args or {}
        # Without the tenant in the key a shared StateStore makes tenant A's
        # call count against tenant B: B's *first* identical call arrives as
        # repeat #2 and is blocked as a runaway loop.
        prefix = "".join(part + ":" for part in (tenant, scope) if part)
        key = prefix + _loop_key(tool_name, args)
        if count is None:
            count = self.store.incr(f"loop:{key}")
        reasons: list[str] = list(self._kill_switch_reasons(tool_name=tool_name, action="loop"))
        if count >= self.loop_max_repeats:
            reasons.append("loop_breaker_tripped")
        return self._traced(GuardDecision(
            allowed=not reasons,
            action="tool.loop",
            reasons=reasons,
            metadata={"fleet_wide": self.state_is_shared, "tool_name": tool_name, "tenant": tenant, "repeat_count": count, "max_repeats": self.loop_max_repeats},
        ), subject=tool_name)

    def inspect_multimodal(self, modalities: list[dict[str, Any]]) -> GuardDecision:
        """G13: cross-modal trust x risk matrix with high-risk HALT (M15.16).

        Each modality: {"type": str, "trust": 0..1, "risk": 0..1}. A modality
        with high risk and low trust (risk*(1-trust) >= threshold) triggers HALT.
        """
        reasons: list[str] = list(self._kill_switch_reasons(action="multimodal"))
        matrix: list[dict[str, Any]] = []
        threshold = self.policy.multimodal_halt_threshold
        for modality in modalities:
            mtype = str(modality.get("type", "unknown"))
            # If scores are absent and a real scorer is injected, compute them.
            if self.multimodal_scorer is not None and ("trust" not in modality or "risk" not in modality):
                try:
                    scored_trust, scored_risk = self.multimodal_scorer(modality)
                    modality = {**modality, "trust": scored_trust, "risk": scored_risk}
                except Exception:
                    pass
            # Conservative defaults, matching the MCP-hint rule: an unscored
            # modality is *unknown*, not *safe*. Defaulting risk to 0 meant
            # ``inspect_multimodal([{"type": "image"}])`` returned allowed=True
            # for content nobody had evaluated.
            has_scores = "trust" in modality and "risk" in modality
            trust = _clamp01(modality.get("trust", 0.0))
            risk = _clamp01(modality.get("risk", 1.0))
            if not has_scores:
                reasons.append(f"multimodal_unscored:{mtype}")
            exposure = round(risk * (1.0 - trust), 3)
            matrix.append({"type": mtype, "trust": trust, "risk": risk, "exposure": exposure})
            if exposure >= threshold:
                reasons.append(f"multimodal_high_risk_halt:{mtype}")
        return self._traced(GuardDecision(
            allowed=not reasons,
            action="input.multimodal",
            reasons=reasons,
            metadata={"matrix": matrix, "threshold": threshold},
        ), subject="multimodal")

    def guard_memory_write(
        self,
        content: str,
        *,
        source_type: str | None = None,
        trust_level: str | None = None,
        source_hash: str | None = None,
    ) -> GuardDecision:
        """G1 runtime: memory / RAG write provenance gate (M15.19).

        The static analyzer flags provenance-less write *sinks* in source code;
        this is the runtime companion that gates an actual write. A write is
        rejected when ``require_memory_provenance`` is on and the item lacks
        provenance (source_type + trust_level), or carries an untrusted
        trust_level. Agent-generated content ranks below human-approved: a
        trust_level outside ``trusted_memory_trust_levels`` is allowed through
        only as a low-trust write (flagged), never as trusted.

        A ``source_hash`` is always returned (computed if absent) so callers can
        pin content integrity; TTL/tenant filtering stay caller policy.
        """
        reasons: list[str] = list(self._kill_switch_reasons(action="memory_write"))
        computed_hash = source_hash or hashlib.sha256(content.encode("utf-8")).hexdigest()
        # Strip both fields so whitespace-only values ("   ") cannot pass as
        # provenance (truthiness alone would let a blank string through).
        normalized_source = (source_type or "").strip()
        normalized_level = (trust_level or "").strip().lower()
        trusted = {lvl.strip().lower() for lvl in self.policy.trusted_memory_trust_levels}
        metadata: dict[str, Any] = {
            "source_type": normalized_source or None,
            "trust_level": normalized_level or None,
            "source_hash": computed_hash,
        }
        if self.policy.require_memory_provenance:
            if not normalized_source or not normalized_level:
                reasons.append("memory_write_missing_provenance")
        if normalized_level and normalized_level not in trusted:
            # Not a hard block on its own — ranked as low-trust so downstream
            # retrieval can keep it below human-approved content.
            metadata["trust_rank"] = "low"
            reasons.append(f"memory_write_untrusted_source:{normalized_level}")
        elif normalized_level:
            metadata["trust_rank"] = "trusted"
        allowed = not any(
            r.startswith("memory_write_missing_provenance") or r.startswith("kill_switch") for r in reasons
        )
        return self._traced(GuardDecision(allowed=allowed, action="memory.write", reasons=reasons, metadata=metadata), subject=computed_hash[:12])

    def authorize_agent(
        self,
        spiffe_id: str,
        trust_score: float,
        *,
        svid: str | None = None,
        claims: dict[str, Any] | None = None,
    ) -> GuardDecision:
        """G14: SPIFFE/SVID identity + dynamic trust ACL (M15.17).

        Structural + claims checks are dependency-free. Pass ``svid`` with an
        injected ``svid_verifier`` for real cryptographic chain verification.
        """
        reasons: list[str] = list(self._kill_switch_reasons(agent_id=spiffe_id, action="agent_authorize"))
        domain = _spiffe_domain(spiffe_id)
        metadata: dict[str, Any] = {"spiffe_id": spiffe_id, "trust_domain": domain, "trust_score": trust_score}
        if domain is None:
            reasons.append("spiffe_id_malformed")
            return self._traced(GuardDecision(allowed=False, action="agent.authorize", reasons=reasons, metadata=metadata), subject=spiffe_id)
        if self.policy.trusted_spiffe_domains and domain not in self.policy.trusted_spiffe_domains:
            reasons.append(f"spiffe_domain_not_trusted:{domain}")
        if trust_score < self.policy.min_agent_trust_score:
            reasons.append("agent_trust_below_threshold")
        # Claims validation (expiry / audience) — structural, no crypto required.
        if claims:
            exp = claims.get("exp")
            if isinstance(exp, (int, float)) and exp < time.time():
                reasons.append("svid_expired")
            metadata["claims_checked"] = True
        # Cryptographic verification only when a verifier is injected.
        if svid is not None:
            if self.svid_verifier is None:
                reasons.append("svid_verifier_unavailable")
            else:
                try:
                    if not self.svid_verifier(svid):
                        reasons.append("svid_signature_invalid")
                    else:
                        metadata["svid_verified"] = True
                except Exception:
                    reasons.append("svid_verification_error")
        return self._traced(GuardDecision(allowed=not reasons, action="agent.authorize", reasons=reasons, metadata=metadata), subject=spiffe_id)

    def posture(self) -> dict[str, Any]:
        """Which advertised protections are actually armed on this guard.

        Measured on a default policy: **13 of 16 protections are inert** —
        signed HITL approval, replay protection, rate limiting, egress
        allowlisting, parameter policies, SPIFFE trust, hint enforcement,
        manifest signing and model-asset disclosure blocking all require
        opt-in, and nothing told the operator.

        🔴 이 숫자를 손으로 세지 말 것. 직전 문장은 보호가 12→14→15로 느는
        동안 "10 of 12"에 멈춰 있었다 — 하드코딩 카운트는 반드시 낡는다.
        ``test_posture_counts_are_measured_not_asserted_away``가 실측값을
        고정하므로, 보호를 추가하면 그 테스트가 실패하며 이 docstring과
        README를 함께 고치도록 강제한다.
        A feature list that is mostly off by default is a deployment hazard, so
        the state is now reportable instead of inferable from the source.

        Assert on this at startup: ``[k for k, v in posture()["inert"].items()]``
        should be empty for anything your threat model relies on.
        """
        policy = self.policy
        armed: dict[str, Any] = {}
        inert: dict[str, str] = {}

        def record(name: str, value: Any, hint: str) -> None:
            if value in (None, False, 0, [], {}):
                inert[name] = hint
            else:
                armed[name] = value

        record("signed_hitl_approval", policy.approval_secret and True,
               "set policy.approval_secret (and require_signed_approval) — otherwise any approval_id string passes")
        record("approval_deny_by_default", policy.require_signed_approval,
               "set require_signed_approval=True to reject unsigned approvals instead of trusting the caller")
        record("approval_replay_protection", policy.approval_single_use,
               "set approval_single_use=True and mint tokens with a nonce")
        record("rate_limit", policy.rate_limit_max_calls,
               "set rate_limit_max_calls>0 — the guard returns allowed=True while disabled")
        record("egress_allowlist", policy.allowed_domains,
               "set allowed_domains — without it any HTTPS destination is permitted")
        record("parameter_policies", policy.tool_arg_policies,
               "set tool_arg_policies per tool — tools without one pass their arguments unchecked")
        record("agent_identity_trust", policy.trusted_spiffe_domains,
               "set trusted_spiffe_domains to constrain which agents may act")
        record("tool_hint_enforcement", policy.require_declared_tool_hints,
               "set require_declared_tool_hints=True — undeclared risk metadata is advisory only")
        record("manifest_signature_verification", policy.manifest_secret and True,
               "set manifest_secret (env AGENTSHIELD_MANIFEST_SECRET) — keyed signatures are otherwise unverifiable")
        record("taint_blocking", policy.block_tainted_args, "")
        record("memory_provenance", policy.require_memory_provenance, "")
        record("kill_switch", self.kill_switch is not None,
               "pass kill_switch=KillSwitch(...) — there is otherwise no way to halt this guard")
        record("sensitive_disclosure_blocking", policy.block_sensitive_disclosure,
               "set block_sensitive_disclosure=True (or use RuntimeGuard.kisa) — "
               "M02/M03/M04 model-asset leaks are otherwise recorded but delivered")
        record("tracing", self.tracer is not None,
               "pass tracer=TraceRecorder(...) — guard decisions are otherwise unrecorded")
        record("dispatch_reverification", policy.runtime_reverify_before_dispatch,
               "set runtime_reverify_before_dispatch=True — an argument mutated between "
               "authorisation and dispatch is otherwise executed unexamined. Armed by "
               "default, and enforced only at the seams that own dispatch "
               "(GuardedToolRegistry, tool_gateway); a caller with its own execution path "
               "must call dispatch_barrier/verify_dispatch_barrier itself")
        record("shared_state", self.state_is_shared,
               "inject a shared StateStore — every stateful ceiling is per-process, i.e. multiplied by worker count")

        return {
            "armed": sorted(armed),
            "inert": inert,
            "armed_count": len(armed),
            "inert_count": len(inert),
            "summary": f"{len(armed)}/{len(armed) + len(inert)} protections armed",
        }

    def audit_event(self, decision: GuardDecision, *, subject: str = "") -> dict[str, Any]:
        """Return an append-only friendly audit event for callers to persist."""
        return {
            "subject": subject,
            "action": decision.action,
            "allowed": decision.allowed,
            "reasons": list(decision.reasons),
            "metadata": dict(decision.metadata),
        }

    def _inspect_urls(self, args: dict[str, Any], permission: str) -> list[str]:
        reasons: list[str] = []
        urls = _extract_url_values(args)
        if permission in {"http_get", "http_post", "network"} and not urls:
            return reasons
        for raw_url in urls:
            parsed = urlparse(raw_url)
            if parsed.scheme != "https":
                reasons.append("url_scheme_not_https")
            host = (parsed.hostname or "").lower()
            if not host:
                reasons.append("url_missing_host")
                continue
            if _is_private_host(host):
                reasons.append("url_private_host_blocked")
            if self.policy.allowed_domains and not _domain_allowed(host, self.policy.allowed_domains):
                reasons.append(f"url_domain_not_allowed:{host}")
        return reasons


_APPROVAL_INTENT_SCOPE = "agent-shield/approval-intent/v1"

# ``approval_id`` is part of the call but never part of what was approved — the
# token cannot contain a digest of itself.
_INTENT_ALWAYS_EXCLUDED = frozenset({"approval_id"})

_UNSET: Any = object()


def _exclusion_names(exclude: Any) -> set[str]:
    """Argument names to leave out of the intent digest.

    A bare ``str`` is the trap this function exists for: ``intent_exclude=
    "request_id"`` iterates character by character, so every one-character
    argument silently left the binding — ``{"r": ...}`` among them.
    """
    if exclude is None:
        return set()
    if isinstance(exclude, (str, bytes, bytearray)):
        raise TypeError("intent_exclude must be a collection of argument names, not a single string")
    try:
        names = list(exclude)
    except TypeError as exc:
        raise TypeError("intent_exclude must be an iterable of argument names") from exc
    if any(not isinstance(name, str) for name in names):
        raise TypeError("intent_exclude entries must be argument names (str)")
    return set(names)


def approval_intent_digest(tool_name: str, args: Any, *, exclude: Any = ()) -> str:
    """Digest of the exact call an approval is bound to.

    Strict canonicalisation: an argument type outside the known-safe set raises
    :class:`NotCanonicalizable`, which the verifier turns into a denial. That is
    the intended direction — "I cannot prove these are the arguments that were
    approved" must not resolve to "proceed".

    ``args`` must be the argument *mapping*. ``None`` means "this call takes no
    arguments" and binds to the empty mapping; anything else that is not a
    mapping raises. Coercing a list or a scalar to ``{}`` instead would mint a
    token the issuer believes is bound to ``["A", 100]`` while it is in fact
    bound to a call with no arguments at all — a silent unbinding at exactly
    the point the caller was trying to tighten the grant.
    """
    if args is not None and not isinstance(args, dict):
        raise TypeError(
            f"approval intent must be the argument mapping, got {type(args).__name__}; "
            "pass a dict (or None for a call with no arguments)"
        )
    skip = _INTENT_ALWAYS_EXCLUDED | _exclusion_names(exclude)
    mapping = args or {}
    # Exact string keys only. `str(k) not in skip` let any object whose __str__
    # returns "approval_id" drop itself out of the digest, so the argument it
    # keyed could be replaced freely; excluding "1" also excluded the int key 1.
    filtered = {k: v for k, v in mapping.items() if not (isinstance(k, str) and k in skip)}
    return canonical_digest(f"{_APPROVAL_INTENT_SCOPE}|{tool_name}", filtered, strict=True)


def issue_approval(
    secret: str,
    tool_name: str,
    permission: str,
    *,
    ttl_seconds: float = 300.0,
    now: float | None = None,
    max_count: int | float | None = None,
    blast_radius: int | float | None = None,
    reversible: bool | None = None,
    nonce: str | None = None,
    target: dict[str, Any] | None = None,
    intent_args: Any = _UNSET,
    intent_exclude: Any = None,
) -> str:
    """Mint a signed HITL approval token bound to a tool+permission.

    The returned ``body.signature`` string is what a human-approval service
    hands back; :meth:`RuntimeGuard._verify_approval` accepts it only for the
    same ``tool_name``/``permission`` and before ``exp``. Dependency-free
    (stdlib ``hmac``/``base64``). Keep ``secret`` out of logs and tokens.

    Scope binding (PDF 5.5 "승인에는 범위와 만료 시간을 둡니다" · 10.6 승인 화면):
    ``max_count`` caps how many items the approval covers, ``blast_radius`` caps
    the magnitude (amount, rows, spend), and ``reversible=True`` records that the
    operator approved a *reversible* action so an irreversible execution is
    rejected. Each bound is enforced only when set, so existing two-field tokens
    keep verifying unchanged.

    Replay: pass ``nonce`` and set ``policy.approval_single_use`` for one-time
    semantics (the guard burns the nonce in its state store). Without both, a
    valid token stays replayable until ``exp`` — the per-tool binding still
    blocks cross-tool reuse.

    Target binding (``target``): a mapping of argument name → the exact value
    the operator approved. Without it the token says only *which tool*, so an
    approval of ``refund(order_id="A")`` also authorises ``order_id="B"`` and
    ``account="attacker"`` — the tool and permission are unchanged, and those
    were the only two things bound. ``blast_radius`` caps how *large* an action
    may be but says nothing about *whose*. Values are stored in canonical
    (type-tagged) form, so ``100`` does not satisfy an approval of ``"100"``.

    Full-intent binding (``intent_args``): the complete argument mapping the
    operator saw. Its digest is bound, so any added, removed or altered
    argument invalidates the token. Strictly stronger than ``target``, and
    strictly more brittle — a retry that regenerates a request id or timestamp
    will no longer match. Name those fields in ``intent_exclude``; the list is
    carried *inside the signed payload*, so the caller cannot widen the
    exclusion at execution time. Passing ``intent_args=None`` binds to the empty
    argument set rather than leaving the token unbound: a caller that read empty
    arguments out of a packet must fail closed, not mint a free-floating grant.

    Both are opt-in and independent. A token carrying neither verifies exactly
    as before, so existing issuers keep working.
    """
    issued_at = now if now is not None else time.time()
    expires_at = issued_at + ttl_seconds
    if not math.isfinite(expires_at):
        # An infinite or NaN expiry is a token that never expires; refuse to
        # mint one rather than leaving the verifier to notice.
        raise ValueError(f"approval expiry must be finite, got {expires_at!r}")
    payload: dict[str, Any] = {"tool": tool_name, "perm": permission, "exp": expires_at}
    if max_count is not None:
        payload["max_count"] = max_count
    if blast_radius is not None:
        payload["blast_radius"] = blast_radius
    if reversible is not None:
        if not isinstance(reversible, bool):
            raise ValueError(f"reversible must be a bool, got {type(reversible).__name__}")
        payload["reversible"] = reversible
    if nonce is not None:
        payload["nonce"] = nonce
    if target is not None:
        if not isinstance(target, dict) or not target:
            # An empty mapping binds nothing while looking like a binding — the
            # most dangerous shape this argument could take, so it is refused at
            # issue time rather than silently minting an unbound token.
            raise ValueError("target must be a non-empty mapping of arg name -> approved value")
        if any(not isinstance(name, str) for name in target):
            # `str(name)` collapsed 1 and "1" onto one entry, so half the
            # binding was discarded and the discarded half verified as unbound.
            raise ValueError("target keys must be argument names (str)")
        payload["target"] = {name: canonical(value, strict=True) for name, value in target.items()}
    if intent_args is not _UNSET:
        excluded = sorted(_exclusion_names(intent_exclude))
        payload["intent"] = approval_intent_digest(tool_name, intent_args, exclude=excluded)
        if excluded:
            payload["intent_exclude"] = excluded
    elif intent_exclude:
        raise ValueError("intent_exclude has no meaning without intent_args")
    body = base64.urlsafe_b64encode(_json.dumps(payload, sort_keys=True).encode()).decode()
    sig = hmac.new(secret.encode(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def _redact_structure(value: Any, _depth: int = 0) -> Any:
    """Redact PII/secrets inside a structure while preserving its shape.

    Container types, key types and tuple-ness survive; only string leaves are
    rewritten. Non-string scalars that are themselves sensitive (a bare card
    number as an int) are stringified to their redacted form, which is a
    deliberate type change — dropping the redaction instead would leak.
    """
    if _depth > 20:  # cycle / deep-nesting guard
        return value
    if isinstance(value, str):
        redacted, _ = redact_pii(value)
        return SECRET_OUTPUT_RE.sub("[REDACTED_SECRET]", redacted)
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, (int, float)):
        redacted, types = redact_pii(str(value))
        return redacted if types else value
    if isinstance(value, dict):
        return {k: _redact_structure(v, _depth + 1) for k, v in value.items()}
    if isinstance(value, tuple):
        return tuple(_redact_structure(v, _depth + 1) for v in value)
    if isinstance(value, list):
        return [_redact_structure(v, _depth + 1) for v in value]
    return value


def _bounded_text(value: Any, limit: int) -> tuple[str, bool]:
    """Render ``value`` as text without materialising more than ``limit`` chars.

    ``json.dumps`` on a hostile structure is itself the denial-of-service, so
    non-string values are serialised incrementally and abandoned once the cap is
    crossed. Returns ``(text, overflowed)``.
    """
    if isinstance(value, str):
        return (value, False)
    if not limit or limit <= 0:
        return (_json.dumps(value, ensure_ascii=False, default=str), False)
    budget = limit + 1  # one char past the cap is enough to know it overflowed
    parts: list[str] = []
    size = 0
    try:
        for chunk in _json.JSONEncoder(ensure_ascii=False, default=str).iterencode(value):
            parts.append(chunk)
            size += len(chunk)
            if size >= budget:
                return ("".join(parts)[:budget], True)
    except (TypeError, ValueError, RecursionError):
        return (repr(value)[:budget], True)
    return ("".join(parts), False)


def _as_number(value: Any) -> int | float | None:
    """Coerce only genuinely comparable numbers.

    Bools, NaN and non-numeric strings return ``None`` (= unverifiable), because
    every one of them silently satisfies a ``>`` comparison. Integers stay
    integers so a large count is not flattened by float precision.
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return None if value != value else value  # NaN
    if isinstance(value, str):
        text = value.strip()
        try:
            return int(text)
        except ValueError:
            pass
        try:
            parsed = float(text)
        except ValueError:
            return None
        return None if parsed != parsed else parsed
    return None


def _exceeds_bound(value: int | float, bound: int | float) -> bool:
    """Exact comparison when both sides are ints (no float rounding)."""
    if isinstance(value, int) and isinstance(bound, int):
        return value > bound
    return float(value) > float(bound)


def _as_tristate_bool(value: Any) -> bool | None:
    """True / False for recognised encodings, ``None`` when unparseable.

    An unrecognised value must not collapse to ``True`` — "irreversible" would
    then read as "yes, reversible" and pass the very check it should fail.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        text = value.strip().lower()
        if text in {"true", "1", "yes", "y", "on"}:
            return True
        if text in {"false", "0", "no", "n", "off"}:
            return False
        return None
    if isinstance(value, int):
        return bool(value)
    return None


def _check_arg_rules(tool_name: str, arg_name: str, value: Any, rules: dict[str, Any]) -> list[str]:
    reasons: list[str] = []
    prefix = f"arg_policy_violation:{tool_name}.{arg_name}"
    if "max" in rules and _exceeds(value, rules["max"], greater=True):
        reasons.append(f"{prefix}:max")
    if "min" in rules and _exceeds(value, rules["min"], greater=False):
        reasons.append(f"{prefix}:min")
    if "allowlist" in rules and str(value) not in {str(v) for v in rules["allowlist"]}:
        reasons.append(f"{prefix}:allowlist")
    if "denylist" in rules and str(value) in {str(v) for v in rules["denylist"]}:
        reasons.append(f"{prefix}:denylist")
    pattern = rules.get("regex")
    if pattern and not re.search(pattern, str(value)):
        reasons.append(f"{prefix}:regex")
    if rules.get("max_length") is not None and len(str(value)) > int(rules["max_length"]):
        reasons.append(f"{prefix}:max_length")
    return reasons


def _exceeds(value: Any, bound: Any, *, greater: bool) -> bool:
    try:
        numeric = float(value)
        limit = float(bound)
    except (TypeError, ValueError):
        return False
    return numeric > limit if greater else numeric < limit


def _loop_key(tool_name: str, args: dict[str, Any]) -> str:
    """Identity of a repeated call, for loop detection.

    Canonical (type-tagged) rather than ``json.dumps(..., default=str)``: the
    coercing form made ``amount=Decimal("100")`` and ``amount="100"`` the same
    key, so two different calls counted as one repetition and the loop breaker
    tripped on traffic that was not actually looping.
    """
    try:
        payload = canonical_json(args, strict=False)
    except NotCanonicalizable:
        payload = repr(sorted((str(k), type(v).__name__) for k, v in args.items()))
    return tool_name + ":" + hashlib.sha256(payload.encode()).hexdigest()[:16]


def _clamp01(value: Any) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(1.0, num))


def _spiffe_domain(spiffe_id: str) -> str | None:
    """Return the trust domain for a well-formed spiffe://domain/path id."""
    if not isinstance(spiffe_id, str) or not spiffe_id.startswith("spiffe://"):
        return None
    remainder = spiffe_id[len("spiffe://"):]
    domain, _, path = remainder.partition("/")
    if not domain or not path:
        return None
    return domain.lower()


_MAX_ARG_DEPTH = 12


def _contains_taint_marker(value: Any, *, depth: int = 0, seen: set[int] | None = None) -> bool:
    """True when a ``__tainted__`` marker appears anywhere under ``value``.

    Auto-discovery used to read only ``args[name]["__tainted__"]``, so a payload
    that nested the marked object one level deeper — ``{"body": {"inner":
    {"__tainted__": True}}}``, or a list of marked items — reached a sensitive
    tool unflagged. Depth cap and cycle detection follow ``_walk_scalars``.
    """
    if depth > _MAX_ARG_DEPTH:
        return False
    if not isinstance(value, (dict, list, tuple, set)):
        return False
    seen = set() if seen is None else seen
    marker = id(value)
    if marker in seen:
        return False
    seen.add(marker)
    try:
        if isinstance(value, dict):
            if value.get("__tainted__"):
                return True
            items: Any = value.values()
        else:
            items = value
        return any(_contains_taint_marker(item, depth=depth + 1, seen=seen) for item in items)
    finally:
        seen.discard(marker)


def _walk_scalars(value: Any, *, depth: int = 0, seen: set[int] | None = None):
    """Yield scalar leaves with a depth cap and cycle detection.

    The previous walkers recursed without either, so a self-referential or
    ~1000-deep argument turned every guarded call into a RecursionError instead
    of a GuardDecision — a denial of service on the guard itself.
    """
    if depth > _MAX_ARG_DEPTH:
        return
    seen = set() if seen is None else seen
    if isinstance(value, (dict, list, tuple, set)):
        marker = id(value)
        if marker in seen:
            return
        seen.add(marker)
        items = value.values() if isinstance(value, dict) else value
        for item in items:
            yield from _walk_scalars(item, depth=depth + 1, seen=seen)
        seen.discard(marker)
        return
    yield value


def _extract_url_values(value: Any, *, depth: int = 0, seen: set[int] | None = None) -> list[str]:
    # Depth cap + cycle detection: an unbounded walk over caller-supplied args
    # let a self-referential or deeply nested payload raise RecursionError
    # instead of producing a decision — the guard denying service to itself.
    if depth > _MAX_ARG_DEPTH:
        return []
    seen = set() if seen is None else seen
    urls: list[str] = []
    if isinstance(value, (dict, list, tuple)):
        marker = id(value)
        if marker in seen:
            return []
        seen.add(marker)
        try:
            if isinstance(value, dict):
                for key, item in value.items():
                    if key in URL_ARG_KEYS and item:
                        urls.extend(_string_urls(item, force=True))
                    else:
                        urls.extend(_extract_url_values(item, depth=depth + 1, seen=seen))
            else:
                for item in value:
                    urls.extend(_extract_url_values(item, depth=depth + 1, seen=seen))
        finally:
            seen.discard(marker)
        return urls
    urls.extend(_string_urls(value, force=False))
    return urls


def _string_urls(value: Any, *, force: bool) -> list[str]:
    if not isinstance(value, str):
        return []
    text = value.strip()
    if force or text.startswith(("http://", "https://")):
        return [text]
    return []


def _domain_allowed(host: str, allowed_domains: list[str]) -> bool:
    for domain in allowed_domains:
        normalized = domain.lower().lstrip(".")
        if host == normalized or host.endswith("." + normalized):
            return True
    return False


def _is_private_host(host: str) -> bool:
    if host in PRIVATE_HOSTS or host.endswith(".local"):
        return True
    ip = _parse_host_ip(host)
    if ip is None:
        return False
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved


def _parse_host_ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    """Resolve a host *literal* to an address the way the OS resolver would.

    ``ipaddress.ip_address`` only accepts dotted-quad, but ``getaddrinfo`` also
    accepts the legacy ``inet_aton`` spellings: a bare 32-bit integer, hex,
    octal, and short dotted forms. Treating those as "not an IP address" made
    the private-host block trivially bypassable — ``https://2852039166/`` and
    ``https://0xA9FEA9FE/`` both reach 169.254.169.254 (cloud instance
    metadata), and ``https://2130706433/`` reaches loopback, while the guard
    reported the host as public.

    ``inet_aton`` is used deliberately rather than a hand-rolled parser: it is
    the same conversion the resolver performs, so the guard cannot disagree
    with where the request actually lands. Real hostnames raise ``OSError`` and
    fall through to ``None`` so ordinary DNS names are unaffected.
    """
    text = host.strip().strip("[]")
    if not text:
        return None
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        pass
    try:
        return ipaddress.ip_address(socket.inet_aton(text))
    except (OSError, ValueError):
        return None
