"""Compare externally recorded usage for a pinned A export. No provider calls or rate assumptions."""
import re

from . import consumer
from .dependencies import Blocked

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
    require(type(data) is dict and set(data) == {'schema', 'original', 'candidate'}
            and data['schema'] == 'foundry-usage/1', 'SCHEMA')
    totals, records = {}, {}
    for side in ('original', 'candidate'):
        group = data[side]
        require(type(group) is dict and set(group) == {'tree_sha256', 'cases'}
                and group['tree_sha256'] == package['trees'][side], 'TREE_MISMATCH')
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
    return {'status': 'REVIEW_REQUIRED' if changed or models or exceeded else 'PAIRED', 'budget': budget, 'source': 'EXTERNAL_UNVERIFIED',
            'cases': len(a), 'different_outputs': changed, 'different_models': models, 'totals': totals,
            'candidate_minus_original': {k: totals['candidate'][k] - totals['original'][k] for k in COUNTERS},
            'quality': 'NOT_EVALUATED', 'release_authorized': False}
