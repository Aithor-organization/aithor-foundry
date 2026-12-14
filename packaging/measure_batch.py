"""Reproducible local measurement of a built-in, deterministic text workload only.

This tool never imports an agent or accepts application prompts, URLs, tokens or code.
It measures individual local generation calls, not throughput of any SDK's batch API.
"""
import argparse
import ast
import http.client
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from platform_candidate_v014 import optimization, usage_comparison
from platform_candidate_v014.dependencies import canonical, digest, tree_digest, write_blobs

MODEL = 'qwen2.5:0.5b'
TARGET = 'agent.py:request_each'
INPUT = {
    'pyproject.toml': b'[project]\nname="foundry-local-example"\nversion="0.1.0"\ndependencies=["openai-agents==0.23.1"]\n',
    'agent.py': b'from agents import Agent\nagent = Agent(name="sample", instructions="One word.")\n\n'
                b'def request_each(model, items):\n    return [model.invoke(item) for item in items]\n',
}
A = 'Answer in one English word. What color is snow?'
B = 'Answer with one digit. What is two plus two?'
C = 'Answer with one English word. Which planet do we live on?'
CASES = [(A, B, C), (A, B, A, C, B, A), (C, C, C, C)]


def request(port, endpoint, payload=None):
    # Use loopback only. No proxy, redirect, authentication, downloads or cloud endpoint.
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=60)
    try:
        connection.request('GET' if payload is None else 'POST', '/api/' + endpoint,
                           body=None if payload is None else canonical(payload),
                           headers={'Content-Type': 'application/json'})
        response = connection.getresponse()
        data = response.read(1048577)
        if response.status != 200 or len(data) > 1048576:
            raise ValueError('Local inference unavailable or response too large')
        return json.loads(data)
    finally:
        connection.close()


def model_id(port):
    models = request(port, 'tags')['models']
    matches = [m['digest'] for m in models if m['name'] == MODEL]
    if len(matches) != 1 or not usage_comparison.HASH.fullmatch(matches[0]):
        raise ValueError('Install the local qwen2.5:0.5b model first')
    return MODEL + '@' + matches[0]


class LocalText:
    def __init__(self, port, model):
        self.port, self.model = port, model
        self.calls = []

    def invoke(self, text):
        answer = request(self.port, 'generate', {
            'model': MODEL, 'prompt': text, 'stream': False,
            'options': {'temperature': 0, 'seed': 19, 'num_predict': 32},
        })
        if (answer.get('model') != MODEL or answer.get('done') is not True
                or answer.get('done_reason') != 'stop' or not answer['response'].strip()):
            raise ValueError('Incomplete local result')
        self.calls.append(dict(model=self.model, request_sha256=digest(canonical([self.model, answer['created_at']])),
                               input_tokens=answer['prompt_eval_count'], output_tokens=answer['eval_count'],
                               cost_usd_micros=0))
        return answer['response']

    def batch(self, items):
        return [self.invoke(text) for text in items]


def run(port, output):
    if output.exists() or not 1 <= port <= 65535:
        raise ValueError('Choose a valid port and a new output directory')
    model = model_id(port)
    changed, _ = optimization.rewrite(INPUT, TARGET, reuse_identical=True)
    data = {'schema': 'foundry-usage/2', 'billing': 'LOCAL_NO_PROVIDER_FEE'}
    trees, functions = {}, {}
    for side, blobs in [('original', INPUT), ('candidate', changed)]:
        # Only this file's literal test helper and Foundry's own rewrite. Never load a user file.
        function = ast.parse(blobs['agent.py']).body[-1]
        if not isinstance(function, ast.FunctionDef) or function.name != 'request_each':
            raise ValueError('Unexpected fixture')
        scope = {}
        exec(compile(ast.Module([function], type_ignores=[]), '<owned measurement example>', 'exec'), scope)
        functions[side] = scope['request_each']
        trees[side] = tree_digest(blobs)
        data[side] = {'tree_sha256': trees[side], 'cases': []}
    LocalText(port, model).invoke(A)  # warm-up excluded from both arms
    for i, inputs in enumerate(CASES):
        order = ('candidate', 'original') if i % 2 else ('original', 'candidate')
        for side in order:
            client = LocalText(port, model)
            start = time.monotonic_ns()
            results = functions[side](client, list(inputs))
            elapsed = (time.monotonic_ns() - start) // 1000000
            data[side]['cases'].append(dict(id=str(i), input_sha256=digest(canonical(inputs)),
                                            output_sha256=digest(canonical(results)),
                                            calls=client.calls, elapsed_ms=elapsed))
    if model_id(port) != model:
        raise ValueError('Local model changed during measurement')
    report = usage_comparison.paired(trees, data, no_cost_increase=True)
    report['measurement'] = dict(model=model, warmup_calls=1, repeats_per_case=1,
                                 workload='built-in text lists only', external_billing_verified=False)
    write_blobs(output, {'usage.json': canonical(data), 'report.json': canonical(report),
                         **{'input/' + k: v for k, v in INPUT.items()}})
    print(json.dumps(report, indent=2))
    return 0 if report['status'] == 'PAIRED' else 2


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=11434)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--run-local-model', action='store_true', required=True)
    args = parser.parse_args()
    raise SystemExit(run(args.port, args.out.absolute()))
