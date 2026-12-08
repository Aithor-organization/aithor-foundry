"""G12: 국내 금융규제 매핑 (Korean financial-sector regulatory mapping).

G11 (`models._COMPLIANCE_REFS`) maps every finding to GDPR / HIPAA / EU AI Act /
NIS2. All four are non-Korean, so a Korean financial institution reading an
AgentShield report gets no clause that its own supervisor would actually cite.
This module supplies that axis **alongside** G11 rather than replacing it — a
finding now carries both `compliance_refs` (international) and
`kr_financial_refs` (domestic).

Scope is deliberately narrow:

* the financial sector under 금융위원회 / 금융감독원 supervision
  (전자금융거래법, 전자금융감독규정, 신용정보법), and
* the two cross-sector laws an agent operating on personal data cannot avoid
  (개인정보 보호법, AI 기본법).

🔴 Article numbers and article titles below were verified against
국가법령정보센터 / CaseNote / 금융위원회 on 2026-08-13 and are recorded in
``KR_LAW_SOURCES``. The one-line ``obligation`` strings are **paraphrases** for
triage, not statutory text — cite the source before relying on them in a
filing.

Known gap: 여신전문금융업법 (card/credit-finance) is not mapped. It bites on
the *payment execution* axis rather than the agent-safety axis this module
covers, and its clause numbering was not verified, so it is omitted rather
than guessed.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class KRRef:
    """One domestic clause an agent finding can put an operator in breach of."""

    code: str
    """Stable short id for cross-referencing in reports (e.g. ``EFTA-21``)."""

    law: str
    article: str
    title: str
    obligation: str
    """What the operator must actually do. Paraphrase — see module docstring."""

    authority: str
    effective: str = ""
    """Set only where a clause is recent enough that the date is load-bearing."""

    @property
    def label(self) -> str:
        """``전자금융거래법 제21조(안전성의 확보의무)``.

        The first space-delimited token is the law name, which is what
        ``ShieldReport.kr_compliance_summary`` groups on — keep the law name
        free of spaces or the grouping splits it.
        """
        return f"{self.law} {self.article}({self.title})"

    def to_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "law": self.law,
            "article": self.article,
            "title": self.title,
            "obligation": self.obligation,
            "authority": self.authority,
            "effective": self.effective,
            "label": self.label,
        }


KR_LAW_SOURCES: dict[str, str] = {
    "전자금융거래법": "https://www.law.go.kr/법령/전자금융거래법",
    "전자금융감독규정": "https://law.go.kr/행정규칙/전자금융감독규정",
    "신용정보법": "https://www.law.go.kr/법령/신용정보의이용및보호에관한법률",
    "개인정보보호법": "https://www.law.go.kr/법령/개인정보보호법",
    "AI기본법": "https://www.law.go.kr/법령/인공지능발전과신뢰기반조성등에관한기본법",
}

# --- 전자금융거래법 (EFTA) --------------------------------------------------

EFTA_9 = KRRef(
    code="EFTA-9",
    law="전자금융거래법",
    article="제9조",
    title="금융회사 또는 전자금융업자의 책임",
    obligation=(
        "접근매체의 위조·변조, 계약체결·거래처리 과정에서 발생한 사고, 전자적 침해행위로 "
        "인한 사고에 대하여 이용자에게 손해를 배상할 책임을 진다."
    ),
    authority="금융위원회",
)

EFTA_21 = KRRef(
    code="EFTA-21",
    law="전자금융거래법",
    article="제21조",
    title="안전성의 확보의무",
    obligation=(
        "전자금융거래가 안전하게 처리되도록 선량한 관리자의 주의를 다하고, 정보기술부문·"
        "전자금융업무·인증방법에 관하여 금융위원회가 정하는 기준(전자금융감독규정)을 준수한다."
    ),
    authority="금융위원회",
)

EFTA_21_2 = KRRef(
    code="EFTA-21-2",
    law="전자금융거래법",
    article="제21조의2",
    title="정보보호최고책임자 지정",
    obligation="정보보호최고책임자(CISO)를 지정하여 정보기술부문 보안을 총괄하게 한다.",
    authority="금융위원회",
)

EFTA_21_3 = KRRef(
    code="EFTA-21-3",
    law="전자금융거래법",
    article="제21조의3",
    title="전자금융기반시설의 취약점 분석·평가",
    obligation=(
        "전자금융기반시설의 조직·시설·내부통제, 전자적 장치 및 접근매체, 침해사고 대응조치를 "
        "분석·평가하여 금융위원회에 보고하고, 보완조치 이행계획을 수립·시행한다."
    ),
    authority="금융위원회",
)

EFTA_21_4 = KRRef(
    code="EFTA-21-4",
    law="전자금융거래법",
    article="제21조의4",
    title="전자적 침해행위 등의 금지",
    obligation=(
        "전자금융기반시설을 침해하여 정보를 위조·변조·훼손하거나 정보처리에 오류를 "
        "발생시키는 행위를 금지한다."
    ),
    authority="금융위원회",
)

EFTA_21_5 = KRRef(
    code="EFTA-21-5",
    law="전자금융거래법",
    article="제21조의5",
    title="침해사고의 통지 등",
    obligation="침해사고가 발생하면 지체 없이 금융위원회에 통지한다.",
    authority="금융위원회",
)

EFTA_22 = KRRef(
    code="EFTA-22",
    law="전자금융거래법",
    article="제22조",
    title="전자금융거래기록의 생성·보존 및 파기",
    obligation=(
        "거래내용을 추적·검색하고 오류를 정정할 수 있도록 전자금융거래기록을 생성·보존하며, "
        "보존기간 경과 후 파기한다."
    ),
    authority="금융위원회",
)

# --- 전자금융감독규정 (EFSR) -------------------------------------------------

EFSR_15 = KRRef(
    code="EFSR-15",
    law="전자금융감독규정",
    article="제15조",
    title="해킹 등 방지대책",
    obligation=(
        "정보처리시스템에 대한 해킹·악성코드 침입을 방지하기 위한 기술적 대책을 "
        "수립·운영한다. 전자금융거래법 제21조의 위임을 받은 실행 기준."
    ),
    authority="금융위원회",
)

EFSR_73 = KRRef(
    code="EFSR-73",
    law="전자금융감독규정",
    article="제73조",
    title="사고보고",
    obligation=(
        "전자금융사고 발생 시 금융감독원에 보고한다(보고 창구 일원화). 금융감독원장은 "
        "보고받은 내용을 지체 없이 금융위원장에게 보고한다."
    ),
    authority="금융감독원",
)

# --- 신용정보법 (CIA) --------------------------------------------------------

CIA_19 = KRRef(
    code="CIA-19",
    law="신용정보법",
    article="제19조",
    title="신용정보전산시스템의 안전보호",
    obligation=(
        "제3자의 불법 접근, 저장 정보의 변경·파괴·훼손 등에 대비하여 기술적·물리적·"
        "관리적 보안대책을 수립·시행한다."
    ),
    authority="금융위원회",
)

CIA_33 = KRRef(
    code="CIA-33",
    law="신용정보법",
    article="제33조",
    title="개인신용정보의 이용",
    obligation=(
        "개인신용정보는 법정 목적 범위에서만 이용한다. 그 밖의 목적으로 쓰려면 "
        "신용정보주체의 동의가 필요하다 — 수집한 정보의 목적 외 이용은 위반."
    ),
    authority="금융위원회",
)

CIA_33_2 = KRRef(
    code="CIA-33-2",
    law="신용정보법",
    article="제33조의2",
    title="개인신용정보의 전송요구",
    obligation=(
        "신용정보주체는 본인 개인신용정보를 제3자에게 전송하도록 요구할 수 있다. "
        "에이전트가 이 경로로 정보를 받으면 전송요구 범위를 넘겨 보유·이용할 수 없다."
    ),
    authority="금융위원회",
)

# --- 개인정보 보호법 (PIPA) --------------------------------------------------

PIPA_29 = KRRef(
    code="PIPA-29",
    law="개인정보보호법",
    article="제29조",
    title="안전조치의무",
    obligation=(
        "개인정보가 분실·도난·유출·위조·변조·훼손되지 않도록 내부 관리계획 수립, "
        "접속기록 보관 등 기술적·관리적·물리적 조치를 한다."
    ),
    authority="개인정보보호위원회",
)

PIPA_37_2 = KRRef(
    code="PIPA-37-2",
    law="개인정보보호법",
    article="제37조의2",
    title="자동화된 결정에 대한 정보주체의 권리 등",
    obligation=(
        "완전히 자동화된 시스템(AI 포함)의 결정이 정보주체의 권리·의무에 중대한 영향을 "
        "미치면 정보주체는 그 결정을 거부하고 설명을 요구할 수 있다. 처리자는 정당한 사유가 "
        "없는 한 인적 개입에 의한 재처리·설명 등 필요한 조치를 하고, 결정의 기준과 절차를 "
        "공개해야 한다."
    ),
    authority="개인정보보호위원회",
    effective="2024-03-15",
)

# --- AI 기본법 (AIFA) --------------------------------------------------------

AIFA_31 = KRRef(
    code="AIFA-31",
    law="AI기본법",
    article="제31조",
    title="투명성 확보 의무",
    obligation=(
        "제품·서비스가 생성형 인공지능에 기반하여 운용된다는 사실을 이용자에게 사전 "
        "고지하고, 생성물임을 표시한다."
    ),
    authority="과학기술정보통신부",
    effective="2026-01-22",
)

AIFA_32 = KRRef(
    code="AIFA-32",
    law="AI기본법",
    article="제32조",
    title="안전성 확보 의무",
    obligation="인공지능 수명주기 전반에서 위험을 식별·평가·완화하는 안전성 확보 조치를 이행한다.",
    authority="과학기술정보통신부",
    effective="2026-01-22",
)

AIFA_34 = KRRef(
    code="AIFA-34",
    law="AI기본법",
    article="제34조",
    title="고영향 인공지능 사업자의 책무",
    obligation=(
        "🔴 금융은 고영향 인공지능 분야다. 위험관리 방안 수립·운영, 학습데이터 개요 및 "
        "결과 도출 기준 공개, 이용자 보호 절차 마련, 사람의 개입(human-in-the-loop) "
        "관리체계 구축이 의무."
    ),
    authority="과학기술정보통신부",
    effective="2026-01-22",
)

# --- category -> clauses -----------------------------------------------------
# Keyed by FindingCategory.value so this table stays importable from models.py
# without a circular import. Order within each tuple is "most specific first":
# the clause a supervisor would cite before the general duty of care.

_KR_FINANCIAL_REFS: dict[str, tuple[KRRef, ...]] = {
    # 외부 입력이 에이전트의 목표를 바꾼다 — 정보처리 오류 유발에 해당.
    "PROMPT_INJECTION": (EFTA_21_4, EFSR_15, EFTA_21, AIFA_32),
    # 도구가 의도 밖으로 실행되면 그 결과는 거래이고, 거래 사고의 책임은 §9로 귀속된다.
    "TOOL_MISUSE": (EFTA_21, EFTA_9, AIFA_34, EFSR_15),
    "IDENTITY_PRIVILEGE": (EFTA_21, CIA_19, PIPA_29, EFSR_15),
    "MEMORY_POISONING": (EFTA_21_4, PIPA_29, AIFA_34, CIA_19),
    # 자율성 과다의 국내 대응 조문은 보안법이 아니라 개보법 §37-2(거부·설명권)다.
    "EXCESSIVE_AGENCY": (PIPA_37_2, AIFA_34, EFTA_9, EFTA_21),
    "UNSAFE_CODE_GENERATION": (EFTA_21_4, EFSR_15, EFTA_21, AIFA_32),
    "SUPPLY_CHAIN": (EFTA_21_3, EFSR_15, AIFA_32, EFTA_21),
    "DATA_LEAKAGE": (CIA_19, CIA_33, PIPA_29, EFTA_21),
    # 기록이 없으면 §73 보고도 §9 책임 규명도 성립하지 않는다.
    "OBSERVABILITY_GAP": (EFTA_22, EFSR_73, EFTA_21_5, PIPA_29, AIFA_34),
    "SECURITY_MISCONFIGURATION": (EFTA_21, EFTA_21_3, EFSR_15, EFTA_21_2),
}

ALL_KR_REFS: tuple[KRRef, ...] = tuple(
    sorted({r for refs in _KR_FINANCIAL_REFS.values() for r in refs}, key=lambda r: r.code)
)


def kr_financial_refs(category_value: str) -> list[str]:
    """Clause labels for a finding category, most specific first."""
    return [r.label for r in _KR_FINANCIAL_REFS.get(category_value, ())]


def kr_financial_details(category_value: str) -> list[dict[str, str]]:
    """Same clauses with obligation text — for the report, not the summary."""
    return [r.to_dict() for r in _KR_FINANCIAL_REFS.get(category_value, ())]


def render_markdown_table() -> str:
    """The mapping as a document table. Single source is this module, so the
    submission table is regenerated rather than maintained by hand."""
    lines = [
        "| 취약점 카테고리 | 국내 근거 조항 | 의무 내용 | 소관 |",
        "|---|---|---|---|",
    ]
    for category, refs in _KR_FINANCIAL_REFS.items():
        for i, ref in enumerate(refs):
            first = category if i == 0 else ""
            lines.append(f"| {first} | {ref.label} | {ref.obligation} | {ref.authority} |")
    lines.extend(["", "출처:"])
    lines.extend(f"- {law}: {url}" for law, url in KR_LAW_SOURCES.items())
    return "\n".join(lines) + "\n"
