"""Fixed declarative runtime: does not import or evaluate uploaded Python."""
import argparse
import json
from pathlib import Path
from .safety import Blocked, json_bytes, read_file

PROFILE = 'foundry-declarative-python/1'
OPS = {'upper', 'lower', 'prefix'}

def validate(config):
    if not isinstance(config, dict) or set(config) != {'profile', 'steps', 'policy'}:
        raise Blocked('unsupported config fields')
    if config['profile'] != PROFILE or not isinstance(config['steps'], list) or not 1 <= len(config['steps']) <= 16:
        raise Blocked('unsupported profile/steps')
    p = config['policy']
    if not isinstance(p, dict) or set(p) != {'max_input_chars', 'blocked_tools', 'approval_required'}:
        raise Blocked('invalid policy fields')
    if type(p['max_input_chars']) is not int or not 1 <= p['max_input_chars'] <= 10000:
        raise Blocked('input bound invalid')
    if type(p['approval_required']) is not bool or not isinstance(p['blocked_tools'], list) or len(p['blocked_tools']) > 32:
        raise Blocked('invalid tool policy')
    if any(not isinstance(x, str) or len(x) > 80 for x in p['blocked_tools']):
        raise Blocked('invalid tool name')
    for s in config['steps']:
        if not isinstance(s, dict) or set(s) != {'op', 'value'} or s['op'] not in OPS:
            raise Blocked('unsupported operation; uploaded code is not executed')
        if not isinstance(s['value'], str) or len(s['value']) > 1000:
            raise Blocked('invalid step value')
    return config

def run(config, value, tool=None):
    validate(config)
    if not isinstance(value, str) or len(value) > config['policy']['max_input_chars']:
        raise Blocked('input rejected')
    if tool is not None:
        # No business-tool executor is installed. Unknown tools cannot bypass a guard.
        if tool in config['policy']['blocked_tools']:
            raise Blocked('tool explicitly blocked')
        raise Blocked('external tool adapter unavailable; no effect performed')
    for step in config['steps']:
        if step['op'] == 'upper': value = value.upper()
        elif step['op'] == 'lower': value = value.lower()
        else: value = step['value'] + value
        if len(value) > 20000: raise Blocked('output budget exceeded')
    return value

def main():
    p = argparse.ArgumentParser()
    p.add_argument('--input', required=True)
    p.add_argument('--tool')
    args = p.parse_args()
    try:
        config = json_bytes(read_file(Path(__file__).resolve().parent.parent / 'agent.json'))
        print(json.dumps({'status': 'PASS', 'output': run(config, args.input, args.tool)}))
    except Blocked as exc:
        print(json.dumps({'status': 'BLOCKED', 'reason': str(exc), 'effect_performed': False}))
        return 2
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
