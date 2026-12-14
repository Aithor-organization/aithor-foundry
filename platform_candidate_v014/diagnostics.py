"""Offline review of admitted Python source. Never read environment values or run the input."""
import ast
import re
import tomllib

from . import compat

# Heuristics only. A method name does not prove a model or network call.
MODEL_METHODS = {'invoke', 'ainvoke', 'generate_content', 'generate_content_async',
                 'complete', 'acomplete', 'predict', 'apredict', 'stream', 'astream'}
LOOPS = (ast.For, ast.AsyncFor, ast.While, ast.ListComp, ast.DictComp, ast.SetComp, ast.GeneratorExp)
MAX_ITEMS = 50


def dotted(node):
    parts = []
    while isinstance(node, ast.Attribute) and len(parts) < 8:
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return '.'.join(reversed(parts))


def scan(blobs):
    sites, variables, skipped = [], set(), []
    calls = repeated = files = network = writes = 0
    for path, data in sorted(blobs.items()):
        if not path.endswith('.py'):
            continue
        files += 1
        try:
            tree = ast.parse(data.decode('utf-8'))
        except (SyntaxError, ValueError, RecursionError, UnicodeError):
            skipped.append(path)
            continue
        pending = [(tree, False)]
        while pending:
            node, loop = pending.pop()
            key = None
            if isinstance(node, ast.Subscript) and dotted(node.value) == 'os.environ':
                key = node.slice
            if isinstance(node, ast.Call):
                name = dotted(node.func)
                method = name.rsplit('.', 1)[-1]
                if name in ('os.getenv', 'os.environ.get') and node.args:
                    key = node.args[0]
                if method in MODEL_METHODS or name.endswith(('.responses.create', '.completions.create', '.messages.create')):
                    calls += 1
                    repeated += int(loop)
                    if len(sites) < MAX_ITEMS:
                        sites.append({'file': path, 'line': node.lineno, 'in_loop': loop})
                if name.startswith(('requests.', 'httpx.', 'urllib.request.')) or method == 'urlopen':
                    network += 1
                if method in ('write_text', 'write_bytes', 'write', 'writelines'):
                    writes += 1
            if isinstance(key, ast.Constant) and isinstance(key.value, str) and re.fullmatch('[A-Z_][A-Z0-9_]{0,79}', key.value):
                variables.add(key.value)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                loop = False
            pending.extend((child, loop or isinstance(node, LOOPS)) for child in ast.iter_child_nodes(node))
    return {'python_files': files, 'unparsed_files': skipped[:MAX_ITEMS], 'unparsed_count': len(skipped),
            'model_call_candidates': calls, 'inside_loops': repeated, 'locations': sorted(sites, key=lambda s: (s['file'], s['line'])),
            'environment_names': sorted(variables)[:MAX_ITEMS], 'environment_count': len(variables),
            'network_candidates': network, 'write_candidates': writes}


def inspect(before, after, admission):
    original = scan(before)
    candidate = scan(after)
    deps = tomllib.loads(before['pyproject.toml'].decode('utf-8'))['project'].get('dependencies', [])
    loose = [d for d in deps if compat.unpinned(d)]
    recommendations = []
    if original['inside_loops']:
        recommendations.append('CHECK_BATCHING')
    if loose:
        recommendations.append('LOCK_DEPENDENCIES')
    if original['network_candidates'] or original['write_candidates']:
        recommendations.append('REVIEW_EFFECTS')
    return {'schema': 'foundry-static-review/1', 'method': 'AST_HEURISTIC', 'original': original,
            'candidate': candidate, 'recommendations': recommendations,
            'changed_files': sorted(name for name in before.keys() | after.keys() if before.get(name) != after.get(name)),
            'direct_dependencies': len(deps), 'unpinned_dependencies': len(loose),
            'fixture_status': admission['fixture_review']['status'], 'agent_execution': 'NOT_RUN',
            'cost_tokens_latency': 'NOT_MEASURED', 'host_readiness': 'NOT_VERIFIED'}


TIPS = {
    'CHECK_BATCHING': ('Review batching where iterations are independent.', '반복 간 의존성이 없다면 일괄 호출 가능성을 검토하세요.'),
    'LOCK_DEPENDENCIES': ('Pin and verify dependencies before deployment.', '배포 전에 의존성 버전을 고정하고 검증하세요.'),
    'REVIEW_EFFECTS': ('Check network and write permissions.', '네트워크와 쓰기 권한을 확인하세요.'),
}


def text(report, language):
    ko = language == 'ko'
    a, b = report['original'], report['candidate']
    names = ', '.join(a['environment_names']) or '—'
    lines = [
        ('정적 추정 · 원본 → 후보' if ko else 'Static estimates · original → candidate'),
        ('모델 호출 후보' if ko else 'Possible model calls') + ' %d → %d' % (a['model_call_candidates'], b['model_call_candidates']),
        ('반복문 안의 호출 후보' if ko else 'Possible calls in loops') + ' %d → %d' % (a['inside_loops'], b['inside_loops']),
        ('변경 파일' if ko else 'Changed files') + ' · ' + ', '.join(report['changed_files']),
        ('환경 변수 이름' if ko else 'Environment names') + ' · ' + names,
        ('직접 의존성 %d개 중 미고정 %d개' if ko else '%d direct dependencies, %d unpinned') % (report['direct_dependencies'], report['unpinned_dependencies']),
        ('네트워크 후보 %d개, 쓰기 후보 %d개' if ko else '%d possible network calls, %d possible writes') % (a['network_candidates'], a['write_candidates']),
        ('예제' if ko else 'Fixtures') + ' · ' + report['fixture_status'],
    ]
    lines.extend('  %s:%d%s' % (p['file'], p['line'], (' (반복)' if ko else ' (loop)') if p['in_loop'] else '') for p in a['locations'])
    if a['unparsed_count'] or b['unparsed_count'] or a['model_call_candidates'] > MAX_ITEMS or a['environment_count'] > MAX_ITEMS:
        lines.append('일부 항목 생략 또는 구문 분석 불가' if ko else 'Some entries omitted or unparsed')
    lines.extend(TIPS[key][int(ko)] for key in report['recommendations'])
    lines.append('실행 환경 미검증 · 비용, 토큰, 지연 미측정' if ko else 'Host unverified · cost, tokens and latency not measured')
    return '\n'.join(lines)
