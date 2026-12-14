"""Static rewrite acceptance and opt-in result reuse, with controlled fake models."""
import unittest

from platform_candidate_v014 import optimization
from platform_candidate_v014.dependencies import Blocked


TARGET = 'agent.py:request_each'


def rewrite(source, reuse=False):
    before = source.encode()
    after, patch = optimization.rewrite({'agent.py': before}, TARGET, reuse)
    assert patch and after['agent.py'] != before
    return after['agent.py'].decode()


class Rewrites(unittest.TestCase):
    def test_multiline_annotations_docstring_and_comments(self):
        source = '''def request_each(model: object, cities: list[str]) -> list[str]:
    """Keep the public contract."""
    # Independent calls.
    return [
        model.invoke(city)
        for city in cities
    ]
'''
        result = rewrite(source)
        self.assertIn('"""Keep the public contract."""', result)
        self.assertIn('# Independent calls.', result)
        self.assertIn('return model.batch(cities) if cities else []', result)

    def test_explicit_loop_preserves_comments_and_order(self):
        source = '''def request_each(model, cities):
    """Ordered calls."""
    results = []
    # Batch independent cities.
    for city in cities:
        results.append(model.invoke(city))
    # Return the list.
    return results
'''
        result = rewrite(source)
        self.assertIn('# Batch independent cities.', result)
        self.assertIn('# Return the list.', result)
        self.assertIn('results = model.batch(cities) if cities else []', result)

    def test_async_comprehension_and_loop(self):
        for body in ('return [await model.ainvoke(city) for city in cities]',
                     'results = []\n    for city in cities:\n        results.append(await model.ainvoke(city))\n    return results'):
            result = rewrite('async def request_each(model, cities):\n    ' + body + '\n')
            self.assertIn('await model.abatch(cities) if cities else []', result)
            compile(result, 'agent.py', 'exec')

    def test_rejects_conditions_side_effects_shadowing_and_comments_in_removed_loop(self):
        bodies = (
            'return [model.invoke(city) for city in cities if city]',
            'results = []\n    for city in cities:\n        results.append(model.invoke(city))\n        print(city)\n    return results',
            'return [model.invoke(model) for model in cities]',
            'results = []\n    for city in cities:\n        # Keep this note.\n        results.append(model.invoke(city))\n    return results',
            'return [model.invoke(city) for city in cities]\n    print("extra")',
        )
        for body in bodies:
            with self.subTest(body=body), self.assertRaises(Blocked):
                optimization.rewrite({'agent.py': ('def request_each(model, cities):\n    ' + body + '\n').encode()}, TARGET)

    def test_reuse_identical_restores_order_and_skips_empty(self):
        result = rewrite('def request_each(model, cities):\n    return [model.invoke(city) for city in cities]\n', True)
        namespace = {}
        exec(result, namespace)
        class Model:
            calls = []
            def batch(self, items):
                self.calls.append(items)
                return [x.upper() for x in items]
        model = Model()
        self.assertEqual(namespace['request_each'](model, ['a', 'b', 'a']), ['A', 'B', 'A'])
        self.assertEqual(model.calls, [['a', 'b']])
        self.assertEqual(namespace['request_each'](model, ['a', 'b']), ['A', 'B'])
        self.assertEqual(namespace['request_each'](model, []), [])
        self.assertEqual(model.calls, [['a', 'b'], ['a', 'b']])

    def test_reuse_checks_input_and_output_contract(self):
        result = rewrite('def request_each(model, cities):\n    return [model.invoke(city) for city in cities]\n', True)
        namespace = {}
        exec(result, namespace)
        class Model:
            def __init__(self, answer): self.answer = answer
            def batch(self, items): return self.answer
        for cities, answer in ((('a',), ['A']), (['a', 1], ['A']), (['a'], []),
                               (['a'], [1]), (['a'], ('A',))):
            with self.subTest(cities=cities, answer=answer), self.assertRaises(TypeError):
                namespace['request_each'](Model(answer), cities)

    def test_reuse_rejects_async_and_explicit_loop(self):
        for source in ('async def request_each(model, cities):\n    return [await model.ainvoke(city) for city in cities]\n',
                       'def request_each(model, cities):\n    r = []\n    for city in cities:\n        r.append(model.invoke(city))\n    return r\n'):
            with self.assertRaisesRegex(Blocked, 'REUSE_SYNC_COMPREHENSION_ONLY'):
                optimization.rewrite({'agent.py': source.encode()}, TARGET, True)

    def test_reuse_refuses_rebound_names_and_keeps_line_endings(self):
        source = 'def request_each(model, cities):\n    return [model.invoke(city) for city in cities]\n'
        for code in ('dict = other\n' + source, source.replace('cities', 'len'),
                     'from third_party import *\n' + source, source.replace('cities', 'batch_lookup')):
            with self.subTest(code=code), self.assertRaisesRegex(Blocked, 'SHADOWED_NAME'):
                rewrite(code, True)
        self.assertNotIn('\n', rewrite(source.replace('\n', '\r\n'), True).replace('\r\n', ''))
