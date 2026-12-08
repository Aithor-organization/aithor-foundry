from __future__ import annotations

import ast
from pathlib import Path

from .models import AgentThreatGraph, ThreatEdge, ThreatNode

SKIP_DIRS = {".git", "__pycache__", ".venv", "venv", "node_modules", ".pytest_cache"}


def iter_project_files(root: Path, skip_dirs: frozenset[str] | set[str] = SKIP_DIRS):
    """--target 경계 안의 파일만 낸다.

    🔴 심링크는 경계를 넘는다. ``rglob`` 는 파일 심링크를 따라가므로, 대상 안에
    바깥을 가리키는 링크를 하나 두면 그 파일이 읽히고 내용이 evidence 로 리포트·API
    응답에 실린다. ``--root`` 가 약속하는 경계가 읽기에는 적용되지 않고 있었다.

    🔴 이 결함은 2026-08-20 까지 **테스트가 통과하는 상태로** 존재했다. 회귀 테스트
    (``test_scanner_survives_hostile_repository_shapes``)가 바깥 파일에 심어 둔 값이
    ``OUTSIDE_KEY = "sk-…"`` 였는데, 당시 스캐너는 **이름만** 보느라 그걸 탐지하지
    못했다. 즉 그 단언은 격리를 재는 것처럼 보였지만 실제로는 탐지 실패를 재고
    있었다 — 탐지를 고치자(R7-07) 곧바로 붉어졌다. 격리를 주장하는 검사는 그
    대상이 **탐지 가능한 모양**인지 함께 확인해야 한다.
    """
    root_real = root.resolve()
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        # 🔴 대상 **안쪽** 경로만 본다. 절대 경로를 보면 대상이 ``…/venv/…`` 아래에 있다는
        # 이유만으로 전 파일이 건너뛰어져 빈 검사가 PASS 로 나온다.
        if any(part in skip_dirs for part in path.relative_to(root).parts):
            continue
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if not resolved.is_relative_to(root_real):
            continue
        yield path


def _require_project_dir(root: Path) -> None:
    """A wrong --target must fail loudly, not look like a clean project.

    Returning an empty graph for a path that does not exist (or is a file) made
    a mistyped CI target indistinguishable from a project with no findings.
    """
    if not root.exists():
        raise FileNotFoundError(f"scan target does not exist: {root}")
    if not root.is_dir():
        raise NotADirectoryError(f"scan target is not a directory: {root}")


def build_threat_graph(target: str) -> AgentThreatGraph:
    root = Path(target)
    _require_project_dir(root)
    graph = AgentThreatGraph()
    graph.nodes.append(ThreatNode(id="project", kind="project", label=root.name, path=str(root), trust_level="internal"))

    for path in iter_project_files(root):
        rel = path.relative_to(root).as_posix()
        suffix = path.suffix.lower()
        if suffix == ".py":
            _add_python_nodes(path, rel, graph)
        elif suffix in {".yaml", ".yml", ".json", ".md"}:
            if path.name in {"mcp-manifest.json", "mcp-manifest.yaml", "mcp-manifest.yml", "agentshield-mcp-manifest.json", "agentshield-mcp-manifest.yaml", "agentshield-mcp-manifest.yml"}:
                kind = "mcp_manifest"
            else:
                kind = "policy" if any(x in rel.lower() for x in ["workflow", "agent", "team", "policy", "skill", "mcp"]) else "document"
            node_id = f"file:{rel}"
            graph.nodes.append(ThreatNode(id=node_id, kind=kind, label=path.name, path=rel, trust_level="mixed"))
            graph.edges.append(ThreatEdge(source="project", target=node_id, kind="contains"))
    return graph


def _add_python_nodes(path: Path, rel: str, graph: AgentThreatGraph) -> None:
    file_id = f"file:{rel}"
    permissions: list[str] = []
    try:
        source = path.read_text(encoding="utf-8", errors="ignore")
        tree = ast.parse(source)
    except SyntaxError:
        graph.nodes.append(ThreatNode(id=file_id, kind="python_file", label=path.name, path=rel, trust_level="unknown"))
        graph.edges.append(ThreatEdge(source="project", target=file_id, kind="contains"))
        return
    function_permissions = _function_permissions(tree)
    langgraph_nodes: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            permissions.extend(_permissions_from_imports({alias.name.split(".")[0] for alias in node.names}))
        elif isinstance(node, ast.ImportFrom) and node.module:
            permissions.extend(_permissions_from_imports({node.module.split(".")[0]}))
        elif isinstance(node, ast.ClassDef) and "agent" in node.name.lower():
            agent_id = f"agent:{rel}:{node.name}"
            graph.nodes.append(ThreatNode(id=agent_id, kind="agent", label=node.name, path=rel, trust_level="internal", permissions=sorted(set(permissions))))
            graph.edges.append(ThreatEdge(source=file_id, target=agent_id, kind="defines"))
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            if node.name in {"build_graph", "create_graph"} or "langgraph" in source[:2000].lower():
                workflow_id = f"workflow:{rel}:{node.name}"
                graph.nodes.append(ThreatNode(id=workflow_id, kind="langgraph_workflow", label=node.name, path=rel, trust_level="internal", permissions=sorted(set(permissions)), metadata={"framework": "langgraph"}))
                graph.edges.append(ThreatEdge(source=file_id, target=workflow_id, kind="defines"))
        elif isinstance(node, ast.Call):
            tool_name = _extract_mcp_tool_name(node)
            if tool_name:
                permission = _permission_from_tool_name(tool_name)
                tool_id = f"mcp_tool:{rel}:{tool_name}"
                graph.nodes.append(ThreatNode(id=tool_id, kind="mcp_tool", label=tool_name, path=rel, trust_level="mixed", permissions=[permission], metadata={"framework": "mcp"}))
                graph.edges.append(ThreatEdge(source=file_id, target=tool_id, kind="exposes_tool"))
            lg_node = _extract_langgraph_add_node(node)
            if lg_node:
                node_name, handler = lg_node
                perms = function_permissions.get(handler, [])
                lg_id = f"langgraph_node:{rel}:{node_name}"
                langgraph_nodes[node_name] = lg_id
                graph.nodes.append(ThreatNode(id=lg_id, kind="langgraph_node", label=node_name, path=rel, trust_level="internal", permissions=perms, metadata={"handler": handler, "framework": "langgraph"}))
                graph.edges.append(ThreatEdge(source=file_id, target=lg_id, kind="contains_node"))
            lg_edge = _extract_langgraph_edge(node)
            if lg_edge:
                source_name, target_name = lg_edge
                graph.edges.append(ThreatEdge(source=f"langgraph_node:{rel}:{source_name}", target=f"langgraph_node:{rel}:{target_name}", kind="langgraph_edge", taint="state_transition"))
    graph.nodes.append(ThreatNode(id=file_id, kind="python_file", label=path.name, path=rel, trust_level="internal", permissions=sorted(set(permissions))))
    graph.edges.append(ThreatEdge(source="project", target=file_id, kind="contains"))


def _permissions_from_imports(names: set[str]) -> list[str]:
    mapping = {
        "subprocess": "exec",
        "os": "filesystem",
        "pathlib": "filesystem",
        "requests": "network",
        "httpx": "network",
        "urllib": "network",
        "socket": "network",
        "sqlite3": "database",
        "pickle": "deserialize",
        "yaml": "deserialize",
        "openai": "llm_api",
        "anthropic": "llm_api",
        "langgraph": "agent_runtime",
        "mcp": "tool_server",
    }
    return [value for name, value in mapping.items() if name in names]


def _function_permissions(tree: ast.AST) -> dict[str, list[str]]:
    permissions: dict[str, list[str]] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        perms: set[str] = set()
        for child in ast.walk(node):
            if isinstance(child, ast.Call):
                name = _call_name(child)
                if name in {"open", "Path.write_text", "Path.open"}:
                    perms.add("filesystem")
                if name.startswith("subprocess."):
                    perms.add("exec")
                if name.startswith(("requests.", "httpx.", "urllib.request.")):
                    perms.add("network")
                if name.startswith("sqlite3."):
                    perms.add("database")
        permissions[node.name] = sorted(perms)
    return permissions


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
    return ""


def _extract_mcp_tool_name(node: ast.Call) -> str | None:
    # Detect mcp.types.Tool(name="...") and similar constructors.
    func = node.func
    attr = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else ""
    if attr != "Tool":
        return None
    for kw in node.keywords:
        if kw.arg == "name" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
            return kw.value.value
    return None


def _extract_langgraph_add_node(node: ast.Call) -> tuple[str, str] | None:
    if not isinstance(node.func, ast.Attribute) or node.func.attr != "add_node":
        return None
    if not node.args or not isinstance(node.args[0], ast.Constant) or not isinstance(node.args[0].value, str):
        return None
    node_name = node.args[0].value
    handler = ""
    if len(node.args) >= 2:
        if isinstance(node.args[1], ast.Name):
            handler = node.args[1].id
        elif isinstance(node.args[1], ast.Attribute):
            handler = node.args[1].attr
    for kw in node.keywords:
        if kw.arg in {"action", "node"}:
            if isinstance(kw.value, ast.Name):
                handler = kw.value.id
            elif isinstance(kw.value, ast.Attribute):
                handler = kw.value.attr
    return node_name, handler or node_name


def _extract_langgraph_edge(node: ast.Call) -> tuple[str, str] | None:
    if not isinstance(node.func, ast.Attribute) or node.func.attr not in {"add_edge", "add_conditional_edges"}:
        return None
    if len(node.args) < 2:
        return None
    if not (isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
        return None
    if isinstance(node.args[1], ast.Constant) and isinstance(node.args[1].value, str):
        return node.args[0].value, node.args[1].value
    if isinstance(node.args[1], ast.Dict):
        # Conditional edges can map labels to node names; preserve only the first static target.
        for value in node.args[1].values:
            if isinstance(value, ast.Constant) and isinstance(value.value, str):
                return node.args[0].value, value.value
    return None


def _permission_from_tool_name(tool_name: str) -> str:
    lowered = tool_name.lower()
    if any(token in lowered for token in ["write", "publish", "create", "update", "delete"]):
        return "write"
    if any(token in lowered for token in ["search", "retrieve", "read", "audit", "kb"]):
        return "read"
    if any(token in lowered for token in ["http", "fetch", "api"]):
        return "http_get"
    return "tool_call"
