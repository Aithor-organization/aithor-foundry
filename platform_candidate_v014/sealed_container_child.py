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


def main():
    package, probes = sys.argv[1], json.loads(sys.argv[2])
    out = {'import': None, 'limit': None, 'bad': [], 'good': None}
    os.chdir(package); sys.path.insert(0, package)
    try:
        import foundry_entry
        out['import'], out['limit'] = 'ok', foundry_entry.LIMIT
    except BaseException as exc:
        out['import'] = 'failed: %s: %s' % (chain(exc), str(exc)[:240]); print(MARK + probes['mark'] + ' ' + json.dumps(out)); return
    for value in probes['bad']:
        attempts.clear()
        try: foundry_entry.run_sync(value); verdict = 'not_rejected'
        except ValueError as exc: verdict = 'rejected' if str(exc) == 'Foundry input contract rejected' else 'other: ValueError'
        except BaseException as exc: verdict = 'other: ' + chain(exc)
        out['bad'].append({'input': repr(value)[:40], 'verdict': verdict, 'network_attempts': len(attempts)})
    attempts.clear()
    try: result = foundry_entry.run_sync(probes['good']); good = {'returned': repr(result)[:160]}
    except ValueError as exc: good = {'raised': 'ValueError', 'message': str(exc)[:160]}
    except BaseException as exc: good = {'raised': chain(exc), 'message': str(exc)[:160]}
    good.update(network_attempts=len(attempts), first_hosts=attempts[:2]); out['good'] = good
    print(MARK + probes['mark'] + ' ' + json.dumps(out))


if __name__ == '__main__':
    main()
