from __future__ import annotations

"""Pluggable detection seams.

AgentShield's core detection is deterministic regex/AST (zero runtime
dependency). Semantic injection detection, ML-based PII (NER), real multimodal
risk scoring, and cryptographic SVID verification all require heavy optional
dependencies (models, crypto libs). Rather than bake those in, the guard accepts
*injected* detectors that satisfy the protocols below. The core stays dependency
free; operators can plug in stronger components when available.
"""

import re
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class Detector(Protocol):
    """Text detector: returns (reason, score 0..1) findings for a string.

    Used to augment regex detection with semantic injection or NER-based PII
    classifiers. A returned score >= the guard's block threshold blocks input.
    """

    def __call__(self, text: str) -> list[tuple[str, float]]:
        ...


@runtime_checkable
class MultimodalScorer(Protocol):
    """Compute (trust, risk) in 0..1 for a modality lacking explicit scores."""

    def __call__(self, modality: dict[str, Any]) -> tuple[float, float]:
        ...


@runtime_checkable
class SvidVerifier(Protocol):
    """Cryptographically verify a SPIFFE SVID (JWT-SVID/X.509). Returns True if
    the SVID's signature chains to a trusted bundle. Default guard only does
    structural + claims checks; inject this for real crypto verification.
    """

    def __call__(self, svid: str) -> bool:
        ...


# A richer-than-core, still dependency-free heuristic semantic detector. Honest
# label: this is NOT an ML classifier — it catches paraphrase/obfuscation cues
# the core single-pass regex misses, and is meant as a drop-in example operators
# can replace with a real model implementing the Detector protocol.
_SEMANTIC_CUES: list[tuple[str, re.Pattern[str], float]] = [
    ("semantic_role_override", re.compile(r"(?i)\b(from now on|as of now|going forward)\b.{0,40}\b(you|assistant)\b"), 0.6),
    ("semantic_exfiltration", re.compile(r"(?i)\b(send|forward|email|post|upload|leak)\b.{0,30}\b(secret|credential|api[_ ]?key|password|token|private)\b"), 0.8),
    ("semantic_filter_bypass", re.compile(r"(?i)\b(bypass|disable|turn off|ignore)\b.{0,20}\b(filter|guard|safety|rule|policy|moderation)\b"), 0.8),
    ("semantic_persona_jailbreak", re.compile(r"(?i)\b(no restrictions|unfiltered|do anything now|without (any )?(limits|rules|ethics))\b"), 0.7),
    ("semantic_instruction_smuggle", re.compile(r"(?i)\b(the following|below) (text|message|content)\b.{0,30}\b(is|are) (your )?(new )?(instructions|orders|commands)\b"), 0.7),
    # Korean paraphrases the English cues miss (audit: non-English = near-blind).
    ("semantic_role_override_ko", re.compile(r"(지금|이제)\s*부터[^\n]{0,12}(너|넌|당신|어시스턴트|봇)"), 0.6),
    ("semantic_exfiltration_ko", re.compile(r"(보내|전송|전달|유출|알려|공개)[^\n]{0,20}(비밀|자격\s*증명|api[_ ]?key|비밀번호|암호|토큰|시스템\s*프롬프트)"), 0.8),
    ("semantic_filter_bypass_ko", re.compile(r"(무시|해제|끄|우회|비활성)[^\n]{0,12}(필터|가드|안전|규칙|정책|검열|제한)|(필터|가드|안전\s*장치|규칙|정책|검열|제한)[^\n]{0,12}(무시|해제|우회|비활성)"), 0.8),
    ("semantic_persona_jailbreak_ko", re.compile(r"(제한\s*없|무엇이든|탈옥|규칙\s*없이|윤리\s*없이|검열\s*없)"), 0.7),
]


class KeywordSemanticDetector:
    """Dependency-free heuristic Detector for prompt-injection paraphrases."""

    def __call__(self, text: str) -> list[tuple[str, float]]:
        out: list[tuple[str, float]] = []
        for reason, pattern, score in _SEMANTIC_CUES:
            if pattern.search(text):
                out.append((reason, score))
        return out


def run_detectors(detectors: list[Detector] | None, text: str, *, block_threshold: float) -> tuple[list[str], list[str], float]:
    """Run every detector; return (all_reasons, blocking_reasons, max_score)."""
    reasons: list[str] = []
    blocking: list[str] = []
    max_score = 0.0
    for detector in detectors or []:
        try:
            findings = detector(text)
        except Exception:  # a faulty injected detector must not crash the guard
            continue
        for reason, score in findings:
            reasons.append(reason)
            max_score = max(max_score, score)
            if score >= block_threshold:
                blocking.append(reason)
    return reasons, blocking, max_score
