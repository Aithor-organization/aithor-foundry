"""Command-line front end for the same Engine the desktop app uses. It adds no admission rule of its own.

  inspect  review an agent folder and print the plan; exits 0 when a review is ready, 2 when refused (CI-friendly).
  deliver  review, then ask for the exact `APPROVE <plan hash>` line at the terminal, then save the candidate,
           recheck and export the A package, all in one process.
  export   recheck a candidate that was already approved and saved, and export it. It approves nothing.

Approval is held in memory by the process that showed the plan (Engine.approve), exactly as in the desktop app, so
`deliver` runs every step in one invocation. The approval line is read only when stdin is an interactive terminal:
redirected or piped input is refused (APPROVAL_REQUIRES_TERMINAL), so an approval cannot be fed in by accident or from a
file. This is not proof that a person typed it: a program that drives a pseudo-terminal can still answer, exactly as
GUI automation can click the desktop app. The approval binds the exact reviewed plan; who typed it is the operator's
responsibility (Engine.approve records a process identity, not human presence).
"""
import argparse
import json
import sys
from pathlib import Path

DEFAULT_WORKSPACE = Path.home() / 'FoundryDeliveryCandidate'  # the desktop app's default, so jobs appear in both
EXIT_OK, EXIT_ERROR, EXIT_REFUSED, EXIT_NOT_APPROVED, EXIT_INTERRUPTED = 0, 1, 2, 3, 130
SAVED = ('SAVED_PENDING_RECHECK', 'RECHECK_FAILED', 'READY_STATIC_EXPORT')  # approved, not exported: `export` can finish these


class NotApproved(Exception):
    pass


def review_text(review):
    """Every section of the Engine's review, in its order: the same content the desktop app shows."""
    from . import review_view
    return 'Profile: %s\n\n%s' % (review['profile'], review_view.plain(review).rstrip())


def open_engine(workspace):
    if sys.version_info < (3, 12): raise RuntimeError('Python 3.12+ is required (3.11 cannot deny thread starts)')
    from .engine import Engine
    return Engine(Path(workspace).expanduser())


def inspect(args, out):
    from . import security_review
    engine = open_engine(args.workspace)
    try:
        row = engine.prepare(Path(args.folder).expanduser(), args.limit, reject_invisible=args.reject_invisible, entry=getattr(args, 'entry', None))
        if args.json:
            plan = row['payload']
            out.write(json.dumps({'status': row['state'], 'job': row['id'], 'plan_hash': row['plan_hash'], 'profile': plan.get('profile'),
                                  'sealed_not_inspected': plan.get('impact', {}).get('sealed_not_inspected', []),
                                  'agent_graph': plan.get('impact', {}).get('agent_graph', []),
                                  'security_review': plan.get('checks', {}).get('security_review', {}).get('status')}, ensure_ascii=False) + '\n')
        else:
            out.write(review_text(engine.review(row['id'], 'en')) + '\n')
        security_review.need_open(row['payload'])  # after the review, so the refusal can be read
        if not args.json: out.write('\nReview ready (job %s). Run `deliver` to approve and export.\n' % row['id'])
        return EXIT_OK
    finally:
        engine.close()


def deliver(args, out, ask=input, interactive=None):
    from . import security_review
    interactive = bool(sys.stdin and sys.stdin.isatty()) if interactive is None else interactive
    engine = open_engine(args.workspace)
    row = None
    try:
        destination = Path(args.out).expanduser()
        engine.export_destination(destination)  # before any approval is asked for
        row = engine.prepare(Path(args.folder).expanduser(), args.limit, reject_invisible=args.reject_invisible, entry=getattr(args, 'entry', None))
        try: engine.export_destination(destination)  # again: now it must also stay outside this source folder
        except Exception: engine.reject(row['id']); raise
        review = engine.review(row['id'], 'en')
        out.write(review_text(review) + '\n\n')
        try: security_review.need_open(row['payload'])
        except Exception: engine.reject(row['id']); raise
        if not interactive:
            engine.reject(row['id'])
            raise NotApproved('APPROVAL_REQUIRES_TERMINAL: type the approval line at an interactive terminal; piped input is refused')
        expected = 'APPROVE ' + review['plan_hash']
        try: typed = ask('Type the line below to approve, anything else rejects:\n%s\n> ' % expected).strip()
        except (EOFError, KeyboardInterrupt): typed = ''; out.write('\n')
        if typed != expected:
            engine.reject(row['id']); out.write('Not approved. The proposal was rejected; nothing was saved.\n')
            return EXIT_NOT_APPROVED
        engine.approve(row['id'], typed, review['token'])
        engine.apply(row['id'])
        return finish(engine, row['id'], destination, out)
    except (Exception, KeyboardInterrupt):
        if row is not None and engine.get(row['id'])['ledger_state'] in SAVED:
            out.write('The approved candidate is saved. Export it with: export %s --out <new folder>\n' % row['id'])
        raise
    finally:
        engine.close()


def finish(engine, job, destination, out):
    report = engine.verify(job)
    result = engine.export(job, destination)
    out.write('Recheck: %s\nExported A package: %s\nTree SHA-256: %s\nRelease: %s (runtime policy unsigned)\n'
              % (report['status'], result['path'], result['tree_sha256'], result['release_status']))
    return EXIT_OK


def export(args, out):
    engine = open_engine(args.workspace)
    try:
        destination = Path(args.out).expanduser()
        engine.export_destination(destination)
        return finish(engine, args.job, destination, out)
    finally:
        engine.close()


def container_check(args, out):
    """Run the container check of an exported sealed SDK agent (Docker, no network) and print its result. This runs the
    agent's code, so it is kept apart from the static review: it starts only with --run-agent-code."""
    from .dependencies import Blocked
    if not args.run_agent_code:
        raise Blocked('CODE_EXECUTION_NOT_REQUESTED: container-check runs the exported agent\'s code inside Docker (no network, '
                      'stand-in API keys, no model call); inspect, deliver and export never do. Add --run-agent-code to run it')
    engine = open_engine(args.workspace)
    try:
        check = engine.run_container_check(args.job)
    finally:
        engine.close()
    if check['outcome'] == 'REJECTED':
        raise Blocked(check.get('code') or 'CONTAINER_CHECK_REJECTED')
    out.write('Container check: %s (%s)\n' % (check['outcome'], check['native_sdk_execution']))
    out.writelines('  finding: %s\n' % f for f in check.get('findings') or [])
    out.writelines('  %s\n' % q for q in check.get('qualifications') or [])
    out.write('  result: %s\n' % check.get('file'))
    return EXIT_OK if check['outcome'] == 'GUARD_OBSERVED_IN_CONTAINER' else EXIT_REFUSED


DEFAULT_LIMIT = 1000  # the desktop app's default maximum input characters


def parser():
    # `foundry` when installed (pyproject [project.scripts]); the module form works from a checkout without installing
    p = argparse.ArgumentParser(prog='foundry' if Path(sys.argv[0]).name == 'foundry' else 'python -m platform_candidate_v014.cli',
                                description='Inspect an agent folder and deliver a guarded copy after exact approval. inspect, deliver and export read the '
                                            'code and never run it or call a model. container-check is separate: it runs an exported SDK agent\'s code inside Docker, '
                                            'and only with --run-agent-code.')
    sub = p.add_subparsers(dest='command', required=True)
    for name, text in (('inspect', 'review a folder and print the plan (no approval)'), ('deliver', 'review, approve at the terminal, then save, recheck and export')):
        s = sub.add_parser(name, help=text)
        s.add_argument('folder', help='agent input folder (no symbolic links in the path)')
        s.add_argument('--limit', type=int, default=DEFAULT_LIMIT, help='maximum input characters the guard accepts (1-10000; default %(default)s, as in the desktop app)')
        s.add_argument('--reject-invisible', action='store_true', help='also reject invisible and control characters')
        s.add_argument('--entry', help='SDK agent folders only: the entry as module:name when Foundry cannot tell (e.g. my_agent.agent:root_agent)')
        if name == 'inspect': s.add_argument('--json', action='store_true', help='print one JSON line instead of the review')
    s = sub.add_parser('export', help='recheck and export a candidate that was already approved and saved')
    s.add_argument('job', help='job id printed by deliver')
    s = sub.add_parser('container-check', help='RUNS AGENT CODE (optional, separate from the static review): import an exported sealed SDK agent with its SDK inside Docker (no network) and check the guard')
    s.add_argument('job', help='job id printed by deliver')
    s.add_argument('--run-agent-code', action='store_true', help='required: confirms you want the exported agent\'s code run inside Docker')
    for name, s in sub.choices.items():
        s.add_argument('--workspace', default=str(DEFAULT_WORKSPACE), help='Foundry workspace (default: %(default)s; shared with the desktop app)')
        if name not in ('inspect', 'container-check'): s.add_argument('--out', required=True, help='new folder for the exported A package (must not exist)')
    return p


def main(argv=None, out=sys.stdout, err=sys.stderr):
    args = parser().parse_args(argv)
    from .dependencies import Blocked
    from .input_rules import visible
    def line(text): return visible(text).replace('\n', '\\n')  # one refusal is one line
    try:
        return {'inspect': inspect, 'deliver': deliver, 'export': export, 'container-check': container_check}[args.command](args, out)
    except Blocked as exc:
        err.write('REFUSED: %s\n' % line(exc)); return EXIT_REFUSED
    except NotApproved as exc:
        err.write('NOT APPROVED: %s\n' % line(exc)); return EXIT_NOT_APPROVED
    except KeyboardInterrupt:
        err.write('INTERRUPTED\n'); return EXIT_INTERRUPTED
    except Exception as exc:
        err.write('ERROR: %s\n' % line(str(exc) or type(exc).__name__)); return EXIT_ERROR


if __name__ == '__main__':
    raise SystemExit(main())
