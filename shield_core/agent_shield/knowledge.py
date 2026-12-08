from __future__ import annotations

import re
from pathlib import Path
from typing import Any

SECURITY_TERMS = [
    "LlamaGuard", "NeMo Guardrails", "AgentDoG", "prompt injection", "PII",
    "CrabTrap", "Garak", "HarmBench", "AgentPI", "Bash security", "atomic claim",
    "LangGraph", "CrewAI", "PydanticAI", "MCP", "tool calling", "multi-agent",
]


def load_skill_knowledge(skills_dir: str | None) -> dict[str, Any]:
    if not skills_dir:
        return {"enabled": False, "reason": "skills_dir not provided"}
    root = Path(skills_dir)
    if not root.exists():
        return {"enabled": False, "reason": f"skills_dir not found: {skills_dir}"}

    hits: dict[str, Any] = {"enabled": True, "root": str(root), "skills": []}
    for skill_path in root.rglob("SKILL.md"):
        rel = skill_path.relative_to(root).as_posix()
        lowered = rel.lower()
        if not any(key in lowered for key in ["safety", "evaluation", "agents", "sandbox", "observability"]):
            continue
        text = skill_path.read_text(encoding="utf-8", errors="ignore")[:8000]
        matched_terms = sorted({term for term in SECURITY_TERMS if re.search(re.escape(term), text, re.I)})
        if matched_terms:
            hits["skills"].append({"path": rel, "matched_terms": matched_terms[:12]})
    hits["recommendations"] = [
        "Runtime guard chain: prompt-injection detector → PII redactor → tool ACL → trajectory anomaly check → output redactor.",
        "Evaluation gate: include Bash security smoke prompts and agent injection cases as CI regression tests.",
        "Framework adapter priority: LangGraph state graph first, then CrewAI role/task manifests, then generic Python/static config scan.",
    ]
    return hits
