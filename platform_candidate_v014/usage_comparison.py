"""Compare externally recorded usage for a pinned A export. No provider calls or rate assumptions."""
import re

from . import consumer
from .dependencies import Blocked, canonical, digest

COUNTERS = ('input_tokens', 'output_tokens', 'cost_usd_micros', 'elapsed_ms')
HASH = re.compile('[a-f0-9]{64}')


def require(valid, code):
    if not valid:
        raise Blocked('USAGE_' + code)


def compare(row, data, *, max_cost_micros=None, max_tokens=None, no_cost_increase=False):
    for bound in (max_cost_micros, max_tokens):
        require(bound is None or (type(bound) is int and 0 <= bound <= 2*10**15), 'BUDGET')
    require(type(no_cost_increase) is bool, 'BUDGET')
    require(row['export_path'] and row['export_pins'], 'PINNED_EXPORT_REQUIRED')
    package = consumer.consume(row['export_path'], row['export_pins'])
    return paired(package['trees'], data, max_cost_micros=max_cost_micros, max_tokens=max_tokens,
                  no_cost_increase=no_cost_increase)


def aggregate(data):
    """Reduce per-request receipts to paired cases. Never accept zero-cost placeholders for unknown bills."""
    require(set(data) == {'schema', 'billing', 'original', 'candidate'}
            and data['billing'] in ('LOCAL_NO_PROVIDER_FEE', 'PROVIDER_REPORTED'), 'BILLING')
    flat = {'schema': 'foundry-usage/1'}
    counts, seen = {}, set()
    for side in ('original', 'candidate'):
        group = data[side]
        require(type(group) is dict and set(group) == {'tree_sha256', 'cases'}, 'TRACE_GROUP')
        cases = group['cases']
        require(type(cases) is list and 1 <= len(cases) <= 1000, 'CASES')
        flat[side] = {'tree_sha256': group['tree_sha256'], 'cases': []}
        counts[side] = 0
        for case in cases:
            require(type(case) is dict and set(case) == {'id', 'input_sha256', 'output_sha256', 'elapsed_ms', 'calls'},
                    'TRACE_CASE')
            calls = case['calls']
            require(type(calls) is list and 1 <= len(calls) <= 1000, 'CALLS')
            counts[side] += len(calls)
            require(counts[side] <= 10000, 'CALL_BUDGET')
            totals = dict(input_tokens=0, output_tokens=0, cost_usd_micros=0)
            for call in calls:
                require(type(call) is dict and set(call) == {'request_sha256', 'model', *totals}, 'CALL_FIELDS')
                key = call['request_sha256']
                require(type(key) is str and HASH.fullmatch(key) and key not in seen, 'REQUEST_ID')
                seen.add(key)
                require(type(call['model']) is str and call['model'] == calls[0]['model'], 'MIXED_MODELS')
                for name in totals:
                    value = call[name]
                    require(type(value) is int and 0 <= value <= 10**12, 'COUNTER')
                    totals[name] += value
                if data['billing'] == 'LOCAL_NO_PROVIDER_FEE':
                    require(call['cost_usd_micros'] == 0, 'LOCAL_FEE')
            flat[side]['cases'].append({**{k: v for k, v in case.items() if k != 'calls'},
                                        'model': calls[0]['model'], **totals})
    counts['delta'] = counts['candidate'] - counts['original']
    return flat, counts


def paired(trees, data, *, max_cost_micros=None, max_tokens=None, no_cost_increase=False):
    if type(data) is dict and data.get('schema') == 'foundry-usage/2':
        flat, counts = aggregate(data)
        result = paired(trees, flat, max_cost_micros=max_cost_micros, max_tokens=max_tokens,
                        no_cost_increase=no_cost_increase)
        result.update(billing=data['billing'], calls=counts)
        # Bind the individual observations too, even when the totals happen to match.
        result['records_sha256'] = digest(canonical(data))
        return result
    require(type(data) is dict and set(data) == {'schema', 'original', 'candidate'}
            and data['schema'] == 'foundry-usage/1', 'SCHEMA')
    totals, records = {}, {}
    for side in ('original', 'candidate'):
        group = data[side]
        require(type(group) is dict and set(group) == {'tree_sha256', 'cases'}
                and group['tree_sha256'] == trees[side], 'TREE_MISMATCH')
        cases = group['cases']
        require(type(cases) is list and 1 <= len(cases) <= 1000, 'CASES')
        indexed = {}
        for case in cases:
            require(type(case) is dict and set(case) == {'id', 'model', 'input_sha256', 'output_sha256', *COUNTERS}, 'CASE_FIELDS')
            require(all(type(case[k]) is str and 1 <= len(case[k]) <= 128 and case[k].strip()
                        for k in ('model', 'id')), 'LABEL')
            require(all(type(case[k]) is str and HASH.fullmatch(case[k]) for k in ('input_sha256', 'output_sha256')), 'HASH')
            require(all(type(case[k]) is int and 0 <= case[k] <= 10**12 for k in COUNTERS), 'COUNTER')
            require(case['id'] not in indexed, 'DUPLICATE')
            indexed[case['id']] = case
        records[side] = indexed
        totals[side] = {k: sum(c[k] for c in cases) for k in COUNTERS}
    a, b = records['original'], records['candidate']
    require(a.keys() == b.keys(), 'UNPAIRED')
    require(all(a[i]['input_sha256'] == b[i]['input_sha256'] for i in a), 'INPUT_MISMATCH')
    changed = sum(a[i]['output_sha256'] != b[i]['output_sha256'] for i in a)
    models = sum(a[i]['model'] != b[i]['model'] for i in a)
    candidate = totals['candidate']
    tokens = candidate['input_tokens'] + candidate['output_tokens']
    # Aggregate savings can hide per-case regressions. Do not echo user-provided identifiers.
    increases = [b[i]['cost_usd_micros'] - a[i]['cost_usd_micros'] for i in a
                 if b[i]['cost_usd_micros'] > a[i]['cost_usd_micros']]
    exceeded = []
    if max_cost_micros is not None and candidate['cost_usd_micros'] > max_cost_micros:
        exceeded.append('TOTAL_COST')
    if max_tokens is not None and tokens > max_tokens:
        exceeded.append('TOTAL_TOKENS')
    if no_cost_increase and increases:
        exceeded.append('CASE_COST_INCREASE')
    budget = {'max_cost_usd_micros': max_cost_micros, 'max_tokens': max_tokens, 'no_cost_increase': no_cost_increase,
              'exceeded': exceeded, 'cost_increase_cases': len(increases), 'largest_increase_usd_micros': max(increases, default=0)}
    reduced = candidate['cost_usd_micros'] < totals['original']['cost_usd_micros']
    comparable = not (changed or models or increases or exceeded)
    return {'records_sha256': digest(canonical(data)),
            'cost_reduction_in_supplied_records': bool(comparable and reduced),
            'status': 'REVIEW_REQUIRED' if changed or models or exceeded else 'PAIRED', 'budget': budget, 'source': 'EXTERNAL_UNVERIFIED',
            'cases': len(a), 'different_outputs': changed, 'different_models': models, 'totals': totals,
            'candidate_minus_original': {k: totals['candidate'][k] - totals['original'][k] for k in COUNTERS},
            'quality': 'NOT_EVALUATED', 'release_authorized': False}
