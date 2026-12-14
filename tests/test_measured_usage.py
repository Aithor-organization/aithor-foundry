"""Per-call measurements never grant approval or authenticate a bill."""
import unittest

from platform_candidate_v014.dependencies import Blocked
from platform_candidate_v014.usage_comparison import paired

TREES = {'original': 'a' * 64, 'candidate': 'b' * 64}


def trace():
    data = {'schema': 'foundry-usage/2', 'billing': 'PROVIDER_REPORTED'}
    for side, ids in [('original', '12'), ('candidate', '3')]:
        calls = [dict(request_sha256=c*64, model='test', input_tokens=5, output_tokens=1,
                      cost_usd_micros=8) for c in ids]
        case = dict(id='example', input_sha256='c'*64, output_sha256='d'*64, elapsed_ms=9, calls=calls)
        data[side] = dict(tree_sha256=TREES[side], cases=[case])
    return data


class RequestReceipts(unittest.TestCase):
    def test_paired_and_budget(self):
        data = trace()
        report = paired(TREES, data)
        self.assertEqual(report['calls'], {'original': 2, 'candidate': 1, 'delta': -1})
        self.assertEqual(report['candidate_minus_original']['cost_usd_micros'], -8)
        self.assertEqual(report['candidate_minus_original']['input_tokens'], -5)
        self.assertTrue(report['cost_reduction_in_supplied_records'])
        self.assertFalse(report['release_authorized'])
        self.assertEqual(paired(TREES, data, max_tokens=5)['status'], 'REVIEW_REQUIRED')
        data['candidate']['cases'][0]['output_sha256'] = 'e'*64
        self.assertFalse(paired(TREES, data)['cost_reduction_in_supplied_records'])

    def test_receipt_binding_and_invalid_requests(self):
        data = trace()
        call = data['candidate']['cases'][0]['calls'][0]
        first = paired(TREES, data)['records_sha256']
        call['request_sha256'] = '4'*64
        self.assertNotEqual(first, paired(TREES, data)['records_sha256'])
        for invalid in (dict(cost_usd_micros=None), dict(input_tokens=False), dict(request_sha256='1'*64),
                        dict(secret='unused'), dict(output_tokens=-1)):
            with self.subTest(invalid=invalid), self.assertRaises(Blocked):
                group = trace()
                group['candidate']['cases'][0]['calls'][0].update(invalid)
                paired(TREES, group)
        data['original']['cases'][0]['calls'][1]['model'] = 'different'
        with self.assertRaisesRegex(Blocked, 'MIXED_MODELS'):
            paired(TREES, data)

    def test_local_tokens_are_not_dollar_savings(self):
        data = trace()
        data['billing'] = 'LOCAL_NO_PROVIDER_FEE'
        with self.assertRaisesRegex(Blocked, 'LOCAL_FEE'):
            paired(TREES, data)
        for side in TREES:
            for call in data[side]['cases'][0]['calls']:
                call['cost_usd_micros'] = 0
        report = paired(TREES, data)
        self.assertFalse(report['cost_reduction_in_supplied_records'])
        self.assertEqual(report['calls']['delta'], -1)
