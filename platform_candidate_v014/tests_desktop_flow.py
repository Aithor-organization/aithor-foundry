"""The short desktop flow on a real Tk window: inspect, tick and approve, export; Foundry fills in everything else.

Unit double: real Engine on a temp store, Shield/Loop unavailable, buttons pressed with invoke(). It is not evidence of
actual mouse input. Without a display it FAILS with GUI_NOT_RUN (never skips).
"""
import gc
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch
from . import dashboard_theme as theme, step_guide
from .dependencies import Blocked, cores, inventory, tree_digest
from .desktop import Desktop, TEXT, home_path
from .engine import CALLS
from .review_view import impact_text
from .tests import fixtures
from .tests_studio_b import fixtures as studio_fixtures


class Flow(unittest.TestCase):
    def setUp(self):
        gc.collect()  # Tcl variables of the widget doubles in other suites must not be freed by a worker thread here
        try: root = tk.Tk()
        except tk.TclError as exc: self.fail('GUI_NOT_RUN: no usable display (' + str(exc) + '); this focused Tk check did not run and is not a pass')
        root.withdraw()
        self.folder = tempfile.TemporaryDirectory(); self.addCleanup(self.folder.cleanup); self.base = Path(self.folder.name)
        for core in ('shield', 'loop'):
            double = patch.object(cores, core, return_value=cores.unavailable(core, 'unit test')); double.start(); self.addCleanup(double.stop)
        self.source = fixtures(self.base); self.original = tree_digest(inventory(self.source))
        self.ui = Desktop(root, self.base / 'work'); self.addCleanup(self.ui.close)
        self.ui.language.set('ko')  # these checks read the Korean screen; English is the default

    def settle(self):
        end = time.monotonic() + 30
        while self.ui.busy and time.monotonic() < end: time.sleep(.01); self.ui.root.after_cancel(self.ui.poll_id); self.ui.poll()
        self.assertFalse(self.ui.busy)

    def press(self, name):
        self.assertEqual((self.ui.widgets[name].winfo_manager() != '', str(self.ui.widgets[name].cget('state'))), (True, 'normal'), name)
        self.ui.widgets[name].invoke(); self.settle()

    def inspect(self, source=None, limit='1000'):
        self.ui.source.set(str(source or self.source)); self.ui.limit.set(limit); self.press('inspect'); return self.ui.job

    def state(self): return self.ui.engine.get(self.ui.job)['state']

    def visible(self): return {name for name in theme.STEP_BUTTONS if self.ui.widgets[name].winfo_manager()}

    def test_output_bound_survives_reopen(self):
        from tests.test_tool_static_delivery import tool_blobs
        from .dependencies import write_blobs
        source = self.base / 'tool'
        write_blobs(source, tool_blobs())
        self.ui.output_limit.set('128')
        job = self.inspect(source)
        self.assertEqual(self.ui.engine.get(job)['payload']['output_guard']['max_chars_per_value'], 128)
        self.ui.output_limit.set('')
        self.ui.jobs.set(job + ' | REVIEW_REQUIRED')
        self.ui.reopen()
        self.assertEqual(self.ui.output_limit.get(), '128')

    def test_blank_selection_and_preflight_survive_reopen(self):
        from tests.test_sdk_entry import OPENAI
        from .dependencies import write_blobs
        source = self.base / 'agent'
        write_blobs(source, OPENAI)
        self.ui.blank.set('1')
        self.ui.max_turns.set('2')
        job = self.inspect(source)
        self.assertEqual(self.ui.engine.get(job)['payload']['max_turns'], 2)
        self.ui.max_turns.set('')
        self.assertEqual(self.ui.engine.get(job)['payload']['input_rules'], {'rule': 'reject_blank'})
        self.ui.blank.set('0')
        self.ui.jobs.set(job + ' | REVIEW_REQUIRED')
        self.ui.reopen()
        self.assertEqual((self.ui.blank.get(), self.ui.invisible.get()), ('1', '0'))
        self.assertEqual(self.ui.max_turns.get(), '2')
        self.assertIn('최적화 검토와 실행 전 점검', self.ui.text.get('1.0', 'end'))

    def test_four_presses_take_a_folder_to_a_package(self):
        self.inspect(); self.assertEqual(self.visible(), {'approve', 'reject'})
        self.assertEqual(str(self.ui.widgets['approve'].cget('state')), 'disabled')  # nothing is approved without the tick
        self.ui.widgets['confirm'].invoke(); self.press('approve')
        self.assertEqual((self.state(), self.visible()), ('READY_STATIC_EXPORT', {'export'}))  # saved and rechecked by the same press
        target = self.source.parent / (self.source.name + '-foundry')
        self.assertEqual((self.ui.destination.get(), target.exists()), (str(target), False))  # proposed, not created
        self.press('export')
        self.assertEqual((self.state(), self.ui.guide_hint.cget('text'), (target / 'source/graph.py').is_file()), ('EXPORTED', home_path(target), True))
        self.assertEqual(tree_digest(inventory(self.source)), self.original)

    def test_approval_without_the_tick_is_refused_by_the_engine(self):
        self.inspect(); self.ui.submit('approve', None); self.settle()
        self.assertIn('EXACT_CONFIRMATION_REQUIRED', self.ui.failure); self.assertEqual((self.state(), self.ui.engine.approvals), ('REVIEW_REQUIRED', {}))

    def test_the_tick_belongs_to_the_plan_on_screen(self):
        first = self.inspect(); self.ui.widgets['confirm'].invoke(); self.assertEqual(self.ui.confirm.get(), self.ui.engine.get(first)['plan_hash'])
        second = self.inspect(limit='999')  # another plan is on screen now
        self.assertEqual((self.ui.confirm.get(), str(self.ui.widgets['approve'].cget('state'))), ('', 'disabled'))
        self.ui.confirm.set(self.ui.engine.get(first)['plan_hash']); self.assertEqual(str(self.ui.widgets['approve'].cget('state')), 'disabled')
        self.ui.submit('approve', None); self.settle(); self.assertIn('EXACT_CONFIRMATION_REQUIRED', self.ui.failure)
        # The hash sent is the one the text was made from, even when the ledger row differs at the moment of the press.
        self.ui.widgets['jobs'].selection_set(first); self.ui.open_selected(); shown = self.ui.review['plan_hash']
        with patch.object(self.ui.engine, 'get', return_value=dict(self.ui.engine.get(second), id=first)): self.ui.paint_approve(); self.ui.paint_dashboard()
        self.assertEqual((self.ui.review['plan_hash'], str(self.ui.widgets['confirm'].cget('onvalue'))), (shown, shown))

    def test_language_and_detail_changes_keep_the_tick_and_show_the_same_plan(self):
        self.inspect(); self.ui.widgets['confirm'].invoke(); ticked = self.ui.confirm.get()
        self.ui.widgets['language'].invoke(); self.ui.widgets['persona'].invoke()
        self.assertEqual((self.ui.language.get(), self.ui.persona.get(), self.ui.confirm.get()), ('en', 'expert', ticked))
        self.assertEqual((self.ui.widgets['language'].cget('text'), self.ui.widgets['persona'].cget('text')), ('한국어', 'Simple view'))
        self.assertIn('Plan hash: ' + ticked, self.ui.text.get('1.0', 'end'))

    def test_a_failed_recheck_stops_before_export_and_offers_the_way_out(self):
        self.inspect(); self.ui.widgets['confirm'].invoke()
        with patch('platform_candidate_v014.engine.profile.recheck', side_effect=Blocked('RECHECK_INJECTED')): self.press('approve')
        self.assertEqual((self.state(), self.visible()), ('RECHECK_FAILED', {'verify', 'recover'})); self.assertIn('RECHECK_INJECTED', self.ui.failure)
        self.press('verify'); self.assertEqual(self.state(), 'READY_STATIC_EXPORT')

    def test_cancel_after_approval_saves_nothing_and_can_go_on(self):
        self.inspect(); self.ui.widgets['confirm'].invoke(); approve = self.ui.engine.approve
        def cancelled(*args):
            result = approve(*args); self.ui.cancel_event.set(); return result
        with patch.object(self.ui.engine, 'approve', cancelled): self.press('approve')
        self.assertEqual((self.state(), self.visible()), ('APPROVED', {'apply', 'reject'})); self.assertFalse((self.ui.engine.folder(self.ui.job) / 'candidate').exists())
        self.press('apply'); self.assertEqual(self.state(), 'READY_STATIC_EXPORT')

    def test_a_job_that_cannot_go_on_points_to_inspect_again(self):
        job = self.inspect(); self.ui.widgets['confirm'].invoke(); (self.source / 'graph.py').write_text((self.source / 'graph.py').read_text() + '\n')
        self.press('approve'); self.assertIn('ORIGINAL_CHANGED', self.ui.failure)
        self.assertEqual(str(self.ui.widgets['inspect'].cget('style')), 'Primary.TButton'); self.assertEqual(self.ui.widgets['inspect'].cget('text'), '다시 검사')
        self.press('inspect'); self.assertNotEqual(self.ui.job, job); self.assertIsNone(self.ui.failure)

    def test_a_limit_below_the_fixtures_is_filled_in_but_not_inspected(self):
        self.inspect(limit='1'); self.assertIsNone(self.ui.job); needed = int(self.ui.limit.get()); self.assertGreater(needed, 1)
        self.assertIn(TEXT['ko']['limit_raised'] % needed, self.ui.status.get()); self.assertEqual(self.ui.engine.list(), [])
        self.press('inspect'); self.assertEqual(self.ui.engine.get(self.ui.job)['payload']['limit'], needed)
        self.assertIn('최대 입력 글자 수\n%d\n' % needed, self.ui.text.get('1.0', 'end'))

    def test_the_input_decides_the_export_form(self):
        self.inspect(); self.assertEqual(self.ui.mode.get(), 'A'); folder = self.base / 'b'; folder.mkdir()
        self.inspect(studio_fixtures(folder)); self.assertEqual(self.ui.mode.get(), 'B')

    def test_proposed_folder_is_new_outside_every_source_and_kept_when_typed(self):
        ui = self.ui; self.inspect(); base = self.source.parent; name = self.source.name + '-foundry'
        (base / name).mkdir(); self.assertEqual(ui.engine.propose_destination(ui.job), str(base / (name + '-2')))
        with patch.object(Path, 'home', return_value=base), patch.object(ui.engine, 'get', return_value={'source': str(base / 'absent/agent.zip')}):  # the folder beside a ZIP that is gone: fall back to the home folder
            self.assertEqual(ui.engine.propose_destination(ui.job), str(base / 'agent-foundry'))
        self.assertEqual(ui.engine.propose_destination(ui.job, self.source), '')  # inside the original
        ui.widgets['confirm'].invoke(); self.press('approve'); ui.destination.set(str(base / 'mine')); ui.render()
        self.assertEqual(ui.destination.get(), str(base / 'mine'))

    def test_a_typed_folder_stays_with_its_job(self):
        first = self.inspect(); self.ui.widgets['confirm'].invoke(); self.press('approve'); self.ui.destination.set(str(self.base / 'mine'))
        self.inspect(limit='999'); self.assertEqual(self.ui.destination.get(), '')
        self.ui.destination.set('typed for the second'); self.ui.widgets['jobs'].selection_set(first); self.ui.open_selected()
        self.assertEqual(self.ui.destination.get(), str(self.source.parent / (self.source.name + '-foundry')))

    def test_selecting_a_row_opens_that_job_unless_work_is_running(self):
        first = self.inspect(); second = self.inspect(limit='999'); tree = self.ui.widgets['jobs']
        tree.selection_set(first); self.ui.open_selected(); self.assertEqual((self.ui.job, self.ui.limit.get()), (first, '1000'))
        self.ui.busy = True; tree.selection_set(second); self.ui.open_selected(); self.ui.busy = False
        self.assertEqual((self.ui.job, tree.selection()), (first, (first,)))

    def test_cancel_shows_only_while_work_runs(self):
        self.assertEqual(self.ui.widgets['cancel'].winfo_manager(), ''); self.ui.source.set(str(self.source)); self.ui.widgets['inspect'].invoke()
        self.assertEqual(self.ui.widgets['cancel'].winfo_manager(), 'grid'); self.settle(); self.assertEqual(self.ui.widgets['cancel'].winfo_manager(), '')

    def test_each_state_offers_only_actions_the_engine_accepts_there(self):
        self.inspect(); job = self.ui.job; calls = {'approve': lambda: self.ui.engine.approve(job, 'APPROVE ' + self.ui.engine.get(job)['plan_hash'], self.ui.engine.review(job)['token']),
                 'reject': lambda: self.ui.engine.reject(job), 'apply': lambda: self.ui.engine.apply(job), 'verify': lambda: self.ui.engine.verify(job), 'recover': lambda: self.ui.engine.recover(job)}
        for state in step_guide.NAMES:
            if state is None: continue
            with self.ui.engine.db: self.ui.engine.db.execute('UPDATE jobs SET state=? WHERE id=?', (state, job))
            self.ui.render(); shown = {key for key in theme.STEP_BUTTONS if self.ui.widgets[key].winfo_manager()}
            self.assertLessEqual(set(theme.MORE_ACTIONS.get(state, ())), {c for c, states in CALLS.items() if state in states}, state)
            self.assertLessEqual(shown, set(self.ui.engine.actions(job)), state)
            for action in self.ui.engine.actions(job):
                if action == 'export': continue
                with self.subTest(state=state, action=action):
                    with self.ui.engine.db: self.ui.engine.db.execute('UPDATE jobs SET state=? WHERE id=?', (state, job))
                    self.ui.engine.approvals.clear()
                    try: calls[action]()
                    except Blocked as exc: self.assertNotIn('STATE_CONFLICT', str(exc))  # any other refusal is the action's own check
                    except Exception: pass

    def test_a_job_only_a_new_review_can_take_on_says_so_before_anything_is_pressed(self):
        self.inspect()
        with patch.object(self.ui.engine, 'in_time', return_value=False):
            self.ui.render(); self.assertEqual((self.ui.guide_action.cget('text'), self.ui.state_badge.cget('text')), ('검토 시간이 지났습니다', '다시 검사 필요'))
            self.assertEqual((self.visible(), self.ui.confirm_row.winfo_manager(), str(self.ui.widgets['inspect'].cget('style'))), ({'reject'}, '', 'Primary.TButton'))
        self.ui.render(); self.assertIn('approve', self.visible()); self.assertNotEqual(self.ui.state_badge.cget('text'), '다시 검사 필요')

    def test_language_change_during_work_leaves_the_engine_to_the_worker(self):
        self.inspect(); self.ui.busy = True
        with patch.object(self.ui.engine, 'get', side_effect=AssertionError('read from the GUI thread during work')), patch.object(self.ui.engine, 'review', side_effect=AssertionError('read during work')):
            self.ui.widgets['language'].invoke()
        self.assertEqual(self.ui.root.title(), TEXT['en']['title']); self.ui.busy = False; self.ui.render(); self.assertIn('Plan hash: ', self.ui.text.get('1.0', 'end'))

    def test_impact_lists_every_statement_and_expert_keeps_the_exact_json(self):
        impact = {'changed': ['one'], 'preserved': ['two'], 'extra': {'k': 1}}
        simple = impact_text(impact, 'ko', False)
        for part in ('바뀌는 것', '  - one', '그대로인 것', '  - two', 'extra', '"k"'): self.assertIn(part, simple)
        self.assertIn('"changed": [', impact_text(impact, 'ko', True))


if __name__ == '__main__': unittest.main()
