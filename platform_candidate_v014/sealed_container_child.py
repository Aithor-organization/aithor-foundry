"""Runs only inside the container sealed_container starts (no network, read-only package): imports the exported package's
foundry_entry with the installed SDK and calls it with the probes it is given. Never imported or run by Foundry itself.

Network use is stopped at the socket and recorded, so a probe shows whether anything tried to leave before or after the
guard. Prints one line: FOUNDRY_CONTAINER_RESULT <the run's mark> <json>.
"""
import json
import os
import socket
import sys

MARK = 'FOUNDRY_CONTAINER_RESULT '
attempts = []


def blocked_lookup(host, *args, **kwargs):
    attempts.append(str(host)[:80]); raise socket.gaierror(-2, 'blocked by Foundry container check')


def blocked_connect(self, address):
    attempts.append(str(address)[:80]); raise OSError('blocked by Foundry container check')


socket.getaddrinfo = blocked_lookup
socket.socket.connect = blocked_connect
socket.create_connection = lambda address, *args, **kwargs: blocked_connect(None, address)


def chain(exc):
    names, seen = [], exc
    while seen is not None and len(names) < 4: names.append(type(seen).__name__); seen = seen.__cause__ or seen.__context__
    return ' <- '.join(names)


def output_probes(entry, limit):
    # Synthetic responses exercise only the generated guard, never the model.
    outcomes = []
    for value in ('가' * limit, 'a' * (limit + 1), None, {'text': 'x'}):
        attempts.clear()
        try:
            result = entry.foundry_output_guard(value)
            verdict = 'preserved' if type(result) is str and result == value else 'changed'
        except ValueError as exc:
            verdict = 'rejected' if str(exc) == 'Foundry output contract rejected' else 'other'
        except BaseException:
            verdict = 'other'
        outcomes.append(verdict if not attempts else 'network_attempt')
    return outcomes


def watch_effects(event, args):
    # Container scope only. Track counts, never host paths, process arguments or payloads.
    if event in ('subprocess.Popen', 'os.system', 'os.exec', 'os.posix_spawn', 'os.fork'):
        effects['process_attempts'] += 1
        raise PermissionError('process creation denied during preview')
    if event == 'open' and isinstance(args[0], (str, bytes)):
        if args[2] & (os.O_CREAT | os.O_WRONLY | os.O_RDWR | os.O_TRUNC | os.O_APPEND):
            path = os.path.abspath(os.fsdecode(args[0]))
            if path.startswith('/tmp/'):
                effects['scratch_opens'] += 1
            elif path != os.devnull:
                effects['outside_write_attempts'] += 1
                raise PermissionError('non-scratch write denied during preview')


effects = dict(process_attempts=0, outside_write_attempts=0, scratch_opens=0, import_network_attempts=0)


def main():
    package, probes = sys.argv[1], json.loads(sys.argv[2])
    out = {'import': None, 'limit': None, 'bad': [], 'good': None}
    if probes.get('preview'):
        # Prime CPython's cached CPU lookup before the package becomes importable.
        # The SDK calls platform.platform() for headers. Deny even the stdlib's uname
        # subprocess, then start the package counters with a clean baseline.
        import platform
        sys.addaudithook(watch_effects)
        platform.processor()
        effects['process_attempts'] = 0
        out['effects'] = effects
    os.chdir(package); sys.path.insert(0, package)
    try:
        if probes.get('exact_graph'):
            from graph import graph
            def invoke(value):
                return graph.invoke({'input': value})
            out['limit'] = len(probes['good'])
        else:
            import foundry_entry
            invoke = foundry_entry.run_sync
            out['limit'] = foundry_entry.LIMIT
        out['import'] = 'ok'
        effects['import_network_attempts'] = len(attempts)
    except BaseException as exc:
        out['import'] = 'failed: %s: %s' % (chain(exc), str(exc)[:240]); print(MARK + probes['mark'] + ' ' + json.dumps(out)); return
    if 'output_limit' in probes:
        out['output_probes'] = output_probes(foundry_entry, probes['output_limit'])
    for value in probes['bad']:
        attempts.clear()
        try: invoke(value); verdict = 'not_rejected'
        except ValueError as exc: verdict = 'rejected' if str(exc) == 'Foundry input contract rejected' else 'other: ValueError'
        except BaseException as exc: verdict = 'other: ' + chain(exc)
        out['bad'].append({'input': repr(value)[:40], 'verdict': verdict, 'network_attempts': len(attempts)})
    attempts.clear()
    try: result = invoke(probes['good']); good = {'returned': repr(result)[:160]}
    except ValueError as exc: good = {'raised': 'ValueError', 'message': str(exc)[:160]}
    except BaseException as exc: good = {'raised': chain(exc), 'message': str(exc)[:160]}
    good.update(network_attempts=len(attempts), first_hosts=attempts[:2]); out['good'] = good
    print(MARK + probes['mark'] + ' ' + json.dumps(out))


if __name__ == '__main__':
    main()
