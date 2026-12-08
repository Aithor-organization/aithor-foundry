"""The front-end contract on the desktop app, the command line and a windowless reference screen, and the Engine gate behind it.

Unit double: real Engine on a temp store, Shield/Loop unavailable. The desktop part presses real Tk widgets with invoke();
without a display it FAILS with GUI_NOT_RUN (never skips). It is not evidence that a person read the review.
"""
import gc
import io
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from . import cli, engine as engine_module, review_view
from .dependencies import Blocked, cores
from .engine import CALLS, NEXT_CALL, Engine
from .frontend_contract import DEFECTS, STUCK, Bench, FrontEndContract, ReferenceScreen, lines, words


class DesktopScreen:
    def __init__(self, workspace, root):
        from .desktop import Desktop
        self.ui = Desktop(root, workspace); self.engine = self.ui.engine
        self.ui.language.set('ko')  # these checks read the Korean screen; English is the default

    def settle(self):
        end = time.monotonic() + 30
        while self.ui.busy and time.monotonic() < end: time.sleep(.01); self.ui.root.after_cancel(self.ui.poll_id); self.ui.poll()
        if self.ui.busy: raise AssertionError('the desktop action did not finish')

    def inspect(self, source): self.ui.source.set(str(source)); self.press('inspect'); return self.ui.job
    def open(self, job): self.ui.widgets['jobs'].selection_set(job); self.ui.job = None; self.ui.open_selected()
    def text(self): return self.ui.status.get() + '\n' + self.ui.text.get('1.0', 'end')

    def offered(self):
        from . import dashboard_theme as theme
        folded = self.ui.guide_open; self.ui.guide_open = True; self.ui.paint_dashboard()
        names = {name for name in theme.STEP_BUTTONS if self.ui.widgets[name].winfo_manager()}
        self.ui.guide_open = folded; self.ui.paint_dashboard(); return names

    def marked(self): return self.ui.widgets['confirm'].instate(['selected'])
    def mark(self): self.ui.widgets['confirm'].invoke()
    def destination(self): return self.ui.destination.get()
    def refresh(self): self.ui.render()

    def press(self, name):
        widget = self.ui.widgets[name]
        if not widget.winfo_manager() or str(widget.cget('state')) != 'normal': return False
        widget.invoke(); self.settle(); return True

    def close(self): self.ui.close()


class Desktop(FrontEndContract, unittest.TestCase):
    def open_screen(self, workspace):
        import tkinter as tk
        gc.collect()  # Tcl variables of the widget doubles in other suites must not be freed by a worker thread here
        try: root = tk.Tk()
        except tk.TclError as exc: self.fail('GUI_NOT_RUN: no usable display (' + str(exc) + '); this focused Tk check did not run and is not a pass')
        root.withdraw(); return DesktopScreen(workspace, root)


class Reference(FrontEndContract, unittest.TestCase):
    def open_screen(self, workspace): return ReferenceScreen(workspace)


class ContractSeesDefects(unittest.TestCase):
    def test_each_broken_screen_fails_the_contract(self):
        for defect, rule in DEFECTS.items():
            with self.subTest(defect=defect):
                broken = type('Broken', (FrontEndContract, unittest.TestCase), {'open_screen': lambda self, workspace: ReferenceScreen(workspace, defect)})
                result = unittest.TestResult(); broken(rule).run(result)
                self.assertTrue(result.failures, 'the rule did not catch it'); self.assertEqual(result.errors, [])


class CommandLine(Bench, unittest.TestCase):
    def open_screen(self, workspace): return SimpleNamespace(close=lambda: None)

    def deliver(self, answer, interactive=True):
        out, seen = io.StringIO(), []; self.calls = []; real = Engine.approve
        def ask(prompt): seen.append(out.getvalue()); return answer(out.getvalue())
        def approve(engine, *args): self.calls.append((args, engine.review(args[0])['token'])); return real(engine, *args)
        args = SimpleNamespace(folder=str(self.source), workspace=str(self.base / 'work'), limit=1000, reject_invisible=False, out=str(self.base / 'out'))
        with patch.object(Engine, 'approve', approve):
            try: code = cli.deliver(args, out, ask, interactive)
            except (cli.NotApproved, Blocked) as exc: code = exc
        return code, seen, out.getvalue()

    def typed(self, text): return 'APPROVE ' + text.rsplit('Plan hash: ', 1)[1].split()[0]

    def test_the_whole_review_comes_before_the_question_and_its_token_approves(self):
        code, seen, _ = self.deliver(self.typed); self.assertEqual(code, 0); engine = Engine(self.base / 'work')
        try:
            row = engine.list()[0]; shown = words(seen[0]); at = 0
            for item in engine.review(row['id'], 'en')['sections']:
                if item['kind'] in ('package', 'signature', 'sdk', 'export_record'): continue  # after the export
                at = shown.index(words(item['title'] + ' ' + item['text']), at)
            self.assertIn('\n'.join(lines(engine.review(row['id'], 'en')['sections'][[i['kind'] for i in engine.review(row['id'], 'en')['sections']].index('diff')]['text'])), '\n'.join(lines(seen[0])))  # the diff with its lines
        finally: engine.close()
        ((job, line, token), issued), = self.calls; self.assertEqual((job, token), (row['id'], issued)); self.assertTrue(token and line.startswith('APPROVE '))

    def test_no_approval_without_the_exact_line_a_terminal_or_an_open_review(self):
        self.assertEqual(self.deliver(lambda text: 'yes')[0], cli.EXIT_NOT_APPROVED); self.assertEqual(self.calls, [])
        self.assertIsInstance(self.deliver(self.typed, interactive=False)[0], cli.NotApproved); self.assertEqual(self.calls, [])
        with patch.object(cores, 'shield', return_value=STUCK): code, seen, text = self.deliver(self.typed)
        self.assertIn('SECURITY_REVIEW_BLOCKING', str(code)); self.assertEqual((seen, self.calls), ([], [])); self.assertIn('BLOCKED', text)


class EngineGate(Bench, unittest.TestCase):
    def setUp(self):
        super().setUp(); self.engine = self.screen.engine; self.row = self.engine.prepare(self.source); self.job = self.row['id']; self.line = 'APPROVE ' + self.row['plan_hash']
    def open_screen(self, workspace): return ReferenceScreen(workspace)

    def refused(self, code, *args):
        with self.assertRaisesRegex(Blocked, '^' + code): self.engine.approve(*args)
        self.assertEqual((self.engine.get(self.job)['state'], self.engine.approvals), ('REVIEW_REQUIRED', {}))

    def test_approval_needs_the_token_of_its_own_review(self):
        self.refused('REVIEW_TOKEN_REQUIRED', self.job, self.line)
        other = self.engine.prepare(self.source); token = self.engine.review(other['id'])['token']; self.refused('REVIEW_TOKEN_REQUIRED', self.job, self.line, token)
        self.engine.review(self.job)
        for wrong in (None, '', 'a' * 32, '한글', 7, b'x', token): self.engine.review(self.job); self.refused('REVIEW_TOKEN_REQUIRED', self.job, self.line, wrong)
        token = self.engine.review(self.job)['token']; self.refused('EXACT_CONFIRMATION_REQUIRED', self.job, 'APPROVE no', token)  # a mistyped line does not use it up
        self.engine.approve(self.job, self.line, token); self.assertEqual(self.engine.get(self.job)['state'], 'APPROVED')

    def test_a_token_is_used_once_and_never_survives_a_wrong_try_a_rejection_or_the_process(self):
        token = self.engine.review(self.job)['token']; self.assertEqual(self.engine.review(self.job, 'en', True)['token'], token)  # shown again: same review
        self.refused('REVIEW_TOKEN_REQUIRED', self.job, self.line, 'wrong'); self.refused('REVIEW_TOKEN_REQUIRED', self.job, self.line, token)
        token = self.engine.review(self.job)['token']; self.engine.approve(self.job, self.line, token); self.force(self.job, 'REVIEW_REQUIRED'); self.engine.approvals.clear()
        self.refused('REVIEW_TOKEN_REQUIRED', self.job, self.line, token)
        token = self.engine.review(self.job)['token']; self.engine.reject(self.job); self.force(self.job, 'REVIEW_REQUIRED'); self.refused('REVIEW_TOKEN_REQUIRED', self.job, self.line, token)
        token = self.engine.review(self.job)['token']; self.engine.close(); self.engine = self.screen.engine = Engine(self.base / 'work')
        self.refused('REVIEW_TOKEN_REQUIRED', self.job, self.line, token)

    def test_two_reviews_at_once_share_one_token(self):
        import threading
        found = []; start = threading.Barrier(8); row = self.engine.get(self.job)  # the token step only: Engine reads are for one thread at a time
        def show(): start.wait(); found.append(self.engine._issue_review(row))
        workers = [threading.Thread(target=show) for _ in range(8)]
        for worker in workers: worker.start()
        for worker in workers: worker.join()
        self.assertEqual((len(found), len(set(found))), (8, 1)); self.engine.approve(self.job, self.line, found[0])

    def test_a_token_is_bound_to_the_plan_it_was_issued_for(self):
        self.engine.reviews[self.job] = ('a' * 32, 'b' * 64); self.refused('REVIEW_TOKEN_REQUIRED', self.job, self.line, 'a' * 32)

    def test_no_token_without_an_approvable_plan(self):
        with patch.object(self.engine, 'in_time', return_value=False): review = self.engine.review(self.job); self.assertEqual((review['token'], review['next'], review['stopped']), (None, 'prepare', 'APPROVAL_STATE_OR_EXPIRY'))
        with patch.object(cores, 'shield', return_value=STUCK): blocked = self.engine.prepare(self.source)['id']
        review = self.engine.review(blocked); self.assertEqual((review['token'], review['stopped'], review['next'], review['actions']), (None, 'SECURITY_REVIEW_BLOCKING', 'prepare', ['reject']))
        self.engine.boot = '0' * 64; review = self.engine.review(self.job); self.assertEqual((review['token'], review['actions'], review['next'], review['stopped']), (None, ['reject'], 'prepare', 'PRODUCT_REVISION_CHANGED'))
        self.assertEqual(self.engine.reviews, {})
        for state in ('READY_STATIC_EXPORT', 'EXPORTED', 'RECHECK_FAILED'): self.force(self.job, state); self.assertEqual(self.engine.actions(self.job), ['recover'], state)  # another version's job can only be recovered

    def test_actions_follow_the_call_table_and_every_state_has_a_next_call(self):
        for state in sorted({state for states in CALLS.values() for state in states}):
            self.force(self.job, state); self.engine.approvals[self.job] = None; actions = self.engine.actions(self.job)
            self.assertEqual(set(actions), {call for call, states in CALLS.items() if state in states} - {'apply'}, state)
            self.assertEqual(self.engine.review(self.job)['next'], 'prepare' if state == 'APPROVED' else NEXT_CALL[state], state)
        self.force(self.job, 'REJECTED'); review = self.engine.review(self.job); self.assertEqual((review['actions'], review['next']), ([], 'prepare'))

    def test_what_a_review_says_is_part_of_the_product_revision(self):
        real = engine_module.read_file; before = engine_module.revision()
        with patch.object(engine_module, 'read_file', side_effect=lambda path, *rest: real(path, *rest) + (b'#' if Path(path) == Path(review_view.__file__) else b'')):
            self.assertNotEqual(engine_module.revision(), before)

    def test_save_rechecks_at_once_and_still_needs_the_approval(self):
        with self.assertRaisesRegex(Blocked, 'APPROVAL_UNAVAILABLE_OR_EXPIRED'): self.engine.save(self.job)
        self.engine.approve(self.job, self.line, self.engine.review(self.job)['token']); self.assertEqual(self.engine.actions(self.job), ['apply', 'reject'])
        self.assertEqual((self.engine.save(self.job)['status'], self.engine.get(self.job)['state']), ('PASS_STATIC_DELIVERY', 'READY_STATIC_EXPORT'))

    def test_review_shows_hidden_characters_and_marks_what_must_not_be_folded(self):
        kinds = {item['kind']: item for item in self.engine.review(self.job)['sections']}
        self.assertTrue(kinds['security_review']['warning']); self.assertFalse(kinds['diff']['warning'])  # no Shield here: NOT_RUN is a warning
        row = self.engine.get(self.job); impact = dict(row['payload']['impact'], scope=['a‮b'], sealed_not_inspected=['tool​'], sealed_findings={})
        with patch.object(self.engine, 'get', return_value=dict(row, payload=dict(row['payload'], impact=impact))):
            sections = review_view.build(self.engine, self.job)['sections']
        kinds = {item['kind']: item for item in sections}; self.assertLess([item['kind'] for item in sections].index('sealed'), [item['kind'] for item in sections].index('diff'))
        self.assertTrue(kinds['sealed']['warning']); self.assertIn('tool\\u200b', kinds['sealed']['text']); self.assertIn('scope\n  - a\\u202eb', kinds['impact']['text'])


if __name__ == '__main__': unittest.main()
