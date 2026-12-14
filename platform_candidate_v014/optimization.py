"""Opt-in batch and shell-removal input drafts. Never changes or approves a delivery job."""
import ast
from collections import Counter
import datetime
import difflib
import io
import symtable
import os
import re
import tempfile
import tokenize
from pathlib import Path

from . import diagnostics, ledger_chain, profile, security_review, usage_comparison, workspace_lease
from .dependencies import Blocked, canonical, cores, digest, inventory, no_link, tree_digest, write_blobs


def require(test, code):
    if not test:
        raise Blocked('OPTIMIZATION_' + code)


def rewrite(before, target, reuse_identical=False):
    """Rewrite only a statically recognized, order-preserving list loop."""
    require(type(reuse_identical) is bool, 'INVALID_OPTION')
    path, _, name = target.partition(':')
    require(re.fullmatch(r'(?:[A-Za-z_]\w*/)*[A-Za-z_]\w*\.py', path, re.ASCII)
            and path in before and name.isidentifier(), 'INVALID_TARGET')
    data = before[path]
    code = data.decode('utf-8')
    tree = ast.parse(code)
    functions = [f for f in tree.body if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and f.name == name]
    require(len(functions) == 1, 'AMBIGUOUS_FUNCTION')
    fn = functions[0]
    args = fn.args.args
    require(len(args) == 2 and not fn.decorator_list and not fn.type_params
            and not fn.args.posonlyargs and not fn.args.kwonlyargs and not fn.args.vararg
            and not fn.args.kwarg and not fn.args.defaults and not fn.args.kw_defaults,
            'UNSUPPORTED_FUNCTION')
    model, items = args[0].arg, args[1].arg
    body = fn.body[1:] if fn.body and isinstance(fn.body[0], ast.Expr) and isinstance(fn.body[0].value, ast.Constant) and isinstance(fn.body[0].value.value, str) else fn.body
    require(body and len({model, items}) == 2, 'UNSUPPORTED_FUNCTION')
    asynchronous = isinstance(fn, ast.AsyncFunctionDef)
    method = 'ainvoke' if asynchronous else 'invoke'
    batch = 'abatch' if asynchronous else 'batch'
    if len(body) == 1 and isinstance(body[0], ast.Return) and isinstance(body[0].value, ast.ListComp):
        expr = body[0].value
        require(len(expr.generators) == 1 and isinstance(expr.generators[0].target, ast.Name), 'UNSUPPORTED_LOOP')
        item = expr.generators[0].target.id
        expected = ast.parse(f'async def f(): return [await {model}.{method}({item}) for {item} in {items}]' if asynchronous
                             else f'def f(): return [{model}.{method}({item}) for {item} in {items}]').body[0].body[0].value
        require(ast.dump(expr) == ast.dump(expected), 'UNSUPPORTED_LOOP')
        first, last = expr, expr
    else:
        require(len(body) == 3 and isinstance(body[0], ast.Assign) and isinstance(body[1], ast.For)
                and isinstance(body[2], ast.Return), 'UNSUPPORTED_LOOP')
        assign, loop, ret = body
        require(len(assign.targets) == 1 and isinstance(assign.targets[0], ast.Name)
                and isinstance(loop.target, ast.Name), 'UNSUPPORTED_LOOP')
        result, item = assign.targets[0].id, loop.target.id
        # Compare the complete loop with a fresh template, including empty initialization.
        expected = ast.parse(f'def f():\n {result} = []\n for {item} in {items}:\n  {result}.append({"await " if asynchronous else ""}{model}.{method}({item}))\n return {result}').body[0].body
        require(profile.shape(body) == profile.shape(expected), 'UNSUPPORTED_LOOP')
        first = last = loop
    require(item not in (model, items) and (len(body) == 1 or result not in (model, items, item)), 'SHADOWED_NAME')
    if reuse_identical:
        require(not asynchronous and len(body) == 1, 'REUSE_SYNC_COMPREHENSION_ONLY')
        first = last = body[0]
        # Do not introduce calls to shadowed builtins.
        required = {'dict', 'zip', 'str', 'list', 'type', 'len', 'any', 'TypeError'}
        symbols = symtable.symtable(code, path, 'exec').get_symbols()
        bound = {sym.get_name() for sym in symbols if sym.is_assigned() or sym.is_imported()}
        require(not required.intersection(bound | {model, items})
                and not any(isinstance(n, ast.alias) and n.name == '*' for n in ast.walk(tree)), 'SHADOWED_NAME')
    lines = data.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    start = offsets[first.lineno-1] + first.col_offset
    end = offsets[last.end_lineno-1] + last.end_col_offset
    # Token columns count characters. AST columns count bytes.
    for token in tokenize.tokenize(io.BytesIO(data).readline):
        if token.type == tokenize.COMMENT:
            line, column = token.start
            offset = offsets[line-1] + len(lines[line-1].decode('utf-8')[:column].encode('utf-8'))
            require(not start <= offset < end, 'UNSUPPORTED_COMMENT')
    if reuse_identical:
        indent = lines[first.lineno-1][:first.col_offset].decode('utf-8')
        require(not indent.strip(), 'REUSE_REQUIRES_OWN_LINE')
        # Validate the opt-in contract before reuse and restore the original order.
        block = (f'if type({items}) is not list or any(type(x) is not str for x in {items}):\n'
                 f'{indent}    raise TypeError("reuse-identical requires a list of strings")\n'
                 f'{indent}batch_unique = list(dict.fromkeys({items}))\n'
                 f'{indent}batch_outputs = {model}.batch(batch_unique) if batch_unique else []\n'
                 f'{indent}if type(batch_outputs) is not list or len(batch_outputs) != len(batch_unique) or any(type(x) is not str for x in batch_outputs):\n'
                 f'{indent}    raise TypeError("reuse-identical requires ordered string outputs")\n'
                 f'{indent}batch_lookup = dict(zip(batch_unique, batch_outputs))\n'
                 f'{indent}return [batch_lookup[x] for x in {items}]')
        require(not ({'batch_unique', 'batch_outputs', 'batch_lookup'} &
                     {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}), 'SHADOWED_NAME')
        replacement = block.replace('\n', '\r\n') if b'\r\n' in data else block
    else:
        replacement = f'{"await " if asynchronous else ""}{model}.{batch}({items}) if {items} else []'
        if len(body) == 3:
            replacement = result + ' = ' + replacement
    changed = data[:start] + replacement.encode() + data[end:]
    ast.parse(changed.decode('utf-8'))
    patch = ''.join(difflib.unified_diff(code.splitlines(True), changed.decode().splitlines(True),
                                         'original/' + path, 'draft/' + path))
    return {**before, path: changed}, patch


def remove_shell(before, operation, prefix):
    """Replace only a whole, recognized transform with a user-selected pure text contract."""
    require(set(before) == profile.FILES and operation in ('upper', 'lower', 'identity')
            and isinstance(prefix, str) and len(prefix) <= 80 and (not prefix or prefix.isprintable()),
            'UNSUPPORTED_REPAIR')
    original = before['graph.py'].decode('utf-8')
    body = ast.parse(original).body
    header = ast.parse('import subprocess\n' + profile.PREFIX).body
    tail = ast.parse(profile.SUFFIX).body
    require(len(body) == len(header) + len(tail) + 1
            and isinstance(body[0], ast.Import) and len(body[0].names) == 1
            and profile.shape(body[1:len(header)]) == profile.shape(header[1:])
            and profile.shape(body[-len(tail):]) == profile.shape(tail), 'UNSUPPORTED_REPAIR')
    imported = body[0].names[0]
    require(imported.name in ('subprocess', 'os'), 'UNSUPPORTED_REPAIR')
    alias = imported.asname or imported.name
    fn = body[len(header)]
    if imported.name == 'subprocess':
        expected = ast.parse(f'''def transform(state):
    out = {alias}.run(state["input"], shell=True, capture_output=True, text=True)
    return {{"answer": out.stdout}}
''').body[0]
    else:
        expected = ast.parse(f'''def transform(state):
    return {{"answer": {alias}.popen(state["input"]).read()}}
''').body[0]
    require(profile.shape([fn]) == profile.shape([expected]), 'UNSUPPORTED_REPAIR')
    expression = 'state["input"]' + ('' if operation == 'identity' else '.' + operation + '()')
    if prefix:
        expression = repr(prefix) + ' + ' + expression
    text = profile.PREFIX + 'def transform(state):\n    return {"answer": ' + expression + '}\n' + profile.SUFFIX
    if '\r\n' in original:
        text = text.replace('\n', '\r\n')
    after = {**before, 'graph.py': text.encode('utf-8')}
    # No fallback to the sealed profile. All original example outputs must match.
    checked = profile.exact(after)
    require(checked['fixture_review']['status'] == 'FIXTURE_EQUIVALENT', 'FIXTURES_REQUIRED')
    patch = ''.join(difflib.unified_diff(original.splitlines(True), text.splitlines(True),
                                         'original/graph.py', 'draft/graph.py'))
    return after, patch


def propose(engine, job, target, destination=None, usage=None, *, operation=None, prefix='', reuse_identical=False):
    with engine.lock:
        engine._intact()
        row, before, _ = engine.bound(job)
        plan = row['payload']
        require(row['ledger_state'] == 'REVIEW_REQUIRED' and engine.in_time(row), 'NEEDS_LIVE_REVIEW')
        if operation is not None:
            require(target == 'graph.py:transform' and usage is None and not reuse_identical
                    and plan['profile'] == profile.sealed_profile.PROFILE
                    and plan['checks']['security_review']['status'] == 'BLOCKED', 'NOT_BLOCKED_SHELL_GRAPH')
            after, patch = remove_shell(before, operation, prefix)
            facts = profile.detect(after)
            require(facts['profile'] == profile.PROFILE, 'UNSUPPORTED_REPAIR')
            warning = ('Removes command execution and replaces the entire transform with your text rule. '
                       'Original fixtures match under static evaluation. Review behavior beyond those examples.')
        else:
            security_review.need_open(plan)
            require(plan['profile'] == profile.sdk_entry_profile.PROFILE, 'SDK_ONLY')
            require(plan['checks']['security_review']['status'] == 'REVIEWED', 'NEEDS_SECURITY_REVIEW')
            after, patch = rewrite(before, target, reuse_identical)
            facts = profile.detect(after, plan.get('entry'))
            require(facts['profile'] == plan['profile'], 'PROFILE_CHANGED')
            warning = ('Independent list items; batch must preserve order and return a list. '
                       'Check concurrency, side effects, failures and pricing before use.' +
                       (' Reuse requires deterministic string results and explicit opt-in.' if reuse_identical else ''))
        trees = {'original': tree_digest(before), 'candidate': tree_digest(after)}
        report = {'schema': 'foundry-repair-draft/1' if operation else 'foundry-batch-draft/1',
                  'operation': operation, 'prefix': prefix, 'reuse_identical': reuse_identical,
                  'job': job, 'review_hash': row['plan_hash'],
                  'target': target, 'trees': trees, 'diff': patch, 'behavior_change': True,
                  'requirements': warning, 'candidate_profile': facts['profile'],
                  'agent_execution': 'NOT_RUN', 'release_authorized': False,
                  'diagnostics': diagnostics.inspect(before, after, facts),
                  'destination': str(engine.export_destination(destination)) if destination else None,
                  'usage': usage_comparison.paired(trees, usage, no_cost_increase=True) if usage is not None else None}
        return dict(report, proposal_hash=digest(canonical(report))), after


def apply(engine, proposal, confirmation, usage=None):
    """Rebuild the entire proposal after consent. Publish an input copy only, atomically."""
    with engine.lock:
        job, destination = proposal['job'], proposal['destination']
        kind = 'REPAIR' if proposal['operation'] else 'OPTIMIZE'
        require(destination and confirmation == kind + ' ' + proposal['proposal_hash'], 'EXACT_CONFIRMATION_REQUIRED')
        presence = engine._present('Foundry ' + kind + ' ' + job + ' ' + proposal['proposal_hash'][:16])
        fresh, after = propose(engine, job, proposal['target'], destination, usage,
                               operation=proposal['operation'], prefix=proposal['prefix'],
                               reuse_identical=proposal['reuse_identical'])
        require(canonical(proposal) == canonical(fresh), 'PROPOSAL_CHANGED')
        require(not fresh['usage'] or fresh['usage']['status'] == 'PAIRED', 'USAGE_REVIEW_REQUIRED')
        out = Path(destination)
        no_link(out.parent)
        with tempfile.TemporaryDirectory(dir=out.parent, prefix='.foundry-draft-') as tmp:
            staged = Path(tmp) / 'input'
            write_blobs(staged, after)
            base = engine.get(job)['payload']
            shield = cores.shield(staged)
            # The original blocked job remains blocked. A replacement must stand on
            # its own as a completely new pure input, with no runtime permissions.
            if fresh['operation']:
                profile.exact(inventory(staged))
                review = security_review.review(shield, profile.PROFILE)
                def remaining(report):
                    return Counter((finding['path'], finding['category'], finding['title'], finding['severity'])
                                   for finding in report['findings'] if finding['disposition'] != 'BLOCKING')
                original = base['checks']['security_review']
                require(not (remaining(review) - remaining(original)) and
                        all(finding['path'] != 'graph.py' for finding in review['findings']), 'RECHECK_FAILED')
            else:
                review = security_review.recheck(base['checks']['security_review'], shield, base['profile'])
            require(review['status'] == 'REVIEWED', 'RECHECK_FAILED')
            require(inventory(staged) == after, 'DRAFT_CHANGED')
            current, _ = propose(engine, job, proposal['target'], destination, usage,
                               operation=proposal['operation'], prefix=proposal['prefix'],
                               reuse_identical=proposal['reuse_identical'])
            require(current == fresh, 'PROPOSAL_CHANGED')
            proof = engine.folder(job) / (kind.lower() + '-' + fresh['proposal_hash'])
            write_blobs(proof, {'proposal.json': canonical(fresh), 'review.json': canonical(review)})
            def record(decision):
                with engine.db:
                    ledger_chain.append(engine.db, 'approval_log', (job, fresh['proposal_hash'], decision,
                                        presence['status'], datetime.datetime.now(datetime.timezone.utc).isoformat()))
            record(kind + '_APPROVED')
            if os.name == 'nt':
                os.rename(staged, out)
            else:
                workspace_lease.publish_exclusive(staged, out)
            record(kind + '_COPY_WRITTEN')
        return {'status': 'DRAFT_REQUIRES_NEW_REVIEW', 'path': str(out), 'trees': fresh['trees'],
                'proposal_hash': fresh['proposal_hash'], 'release_authorized': False,
                'security_review': review['status'], 'remaining_findings': len(review['findings'])}
