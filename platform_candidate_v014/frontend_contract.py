"""The rules every Foundry screen must keep, as one reusable test (docs/API.md, 「화면이 반드시 지킬 것」).

A new screen is checked by writing one driver and one test class:

    class MyScreen(FrontEndContract, unittest.TestCase):
        def open_screen(self, workspace): return MyDriver(workspace)

The driver acts as the person in front of the screen. It must use what the screen shows and presses, never the Engine behind it:

    engine              the Engine the screen uses
    inspect(source)     the person's inspect; returns the job on screen
    open(job)           the person opens a saved job
    text()              everything readable without opening or pressing anything
    offered()           names of the Engine calls the screen offers now, including those in a folded part
    marked()            whether the confirmation mark is set
    mark()              the person sets the confirmation mark
    press(call)         the person presses the offered call and waits; False when it cannot be pressed now
    refresh()           the screen draws the open job again
    destination()       the export folder on screen
    close()             closes the screen and its Engine
"""
import tempfile
from pathlib import Path
from unittest.mock import patch
from .dependencies import Blocked, cores, inventory, tree_digest
from .engine import CALLS, Engine

STUCK = dict(cores.unavailable('Shield', 'unit test'), installed=True)  # an installed core that did not finish: the review is BLOCKED


def words(text): return ' '.join(text.split())
def lines(text): return text.split('\n')  # exact: a trailing space can be part of a string in the diff


class Bench:
    """A temp workspace, the example source and one open screen."""
    def open_screen(self, workspace): raise NotImplementedError

    def setUp(self):
        super().setUp(); from .tests import fixtures
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup); self.base = Path(folder.name)
        for core in ('shield', 'loop'):
            double = patch.object(cores, core, return_value=cores.unavailable(core, 'unit test')); double.start(); self.addCleanup(double.stop)
        self.source = fixtures(self.base); self.original = tree_digest(inventory(self.source))
        self.screen = self.open_screen(self.base / 'work'); self.addCleanup(lambda: self.screen.close())

    def state(self, job): return self.screen.engine.get(job)['ledger_state']

    def force(self, job, state):
        with self.screen.engine.db: self.screen.engine.db.execute('UPDATE jobs SET state=? WHERE id=?', (state, job))


class FrontEndContract(Bench):
    def spy(self, name):
        double = patch.object(self.screen.engine, name, wraps=getattr(self.screen.engine, name)); spy = double.start(); self.addCleanup(double.stop); return spy

    def approved(self):
        job = self.screen.inspect(self.source); self.screen.mark(); self.assertTrue(self.screen.press('approve')); return job

    def assert_whole_review(self, job):
        # Line by line with its indentation: a diff that loses its line breaks or its indentation is not the diff that was reviewed.
        shown = lines(self.screen.text()); at = 0
        for item in self.screen.engine.review(job)['sections']:
            part = ([item['title']] if item['title'] else []) + lines(item['text'])
            found = next((i for i in range(at, len(shown) - len(part) + 1) if shown[i:i + len(part)] == part), None)
            self.assertIsNotNone(found, 'section %s is missing, cut, reflowed or out of order' % item['kind']); at = found + len(part)

    def test_the_whole_review_is_readable_in_order_before_approval(self):
        self.assert_whole_review(self.screen.inspect(self.source))

    def test_a_trailing_space_in_the_diff_is_shown(self):
        job = self.screen.inspect(self.source); diff = next(item['text'] for item in self.screen.engine.review(job)['sections'] if item['kind'] == 'diff')
        self.assertTrue([line for line in diff.split('\n') if line.endswith(' ')])  # a blank context line of a unified diff is one space
        self.assert_whole_review(job)

    def test_a_warning_recorded_later_is_shown_too(self):
        job = self.approved(); self.force(job, 'READY_STATIC_EXPORT'); self.screen.engine.begin_export(self.screen.engine.get(job), self.base / 'lost', 'A')  # started, result never recorded
        self.force(job, 'UNKNOWN_RECOVERY_REQUIRED'); self.screen.open(job)
        self.assertTrue([item for item in self.screen.engine.review(job)['sections'] if item['kind'] == 'export_record' and item['warning']])
        self.assert_whole_review(job)

    def test_nothing_is_marked_approved_saved_or_exported_until_the_person_does_it(self):
        approve, export = self.spy('approve'), self.spy('export'); job = self.screen.inspect(self.source)
        self.assertFalse(self.screen.marked()); self.assertFalse(self.screen.press('approve')); self.screen.refresh()
        self.assertFalse(self.screen.marked()); self.screen.mark(); self.assert_whole_review(job); self.screen.refresh(); self.assert_whole_review(job)  # whole the moment it is marked
        self.assertEqual((approve.call_count, self.state(job), self.screen.engine.approvals), (0, 'REVIEW_REQUIRED', {}))
        self.assertTrue(self.screen.press('approve')); self.assertEqual(self.state(job), 'READY_STATIC_EXPORT')
        target = Path(self.screen.destination()); self.assertEqual((export.call_count, target.exists()), (0, False))
        self.assertTrue(self.screen.press('export')); self.assertEqual((export.call_count, self.state(job)), (1, 'EXPORTED'))
        self.assertTrue((target / 'manifest.json').is_file()); self.assertEqual(tree_digest(inventory(self.source)), self.original)

    def test_the_mark_belongs_to_the_review_it_was_made_under(self):
        first = self.screen.inspect(self.source); self.screen.mark(); second = self.screen.inspect(self.source)
        self.assertNotEqual(first, second); self.assertFalse(self.screen.marked()); self.assertFalse(self.screen.press('approve'))
        self.screen.mark(); self.screen.open(first); self.assertFalse(self.screen.marked()); self.assertFalse(self.screen.press('approve'))
        self.assertEqual((self.state(first), self.state(second)), ('REVIEW_REQUIRED', 'REVIEW_REQUIRED'))

    def test_approval_sends_the_hash_and_the_token_of_the_review_on_screen(self):
        job = self.screen.inspect(self.source); review = self.screen.engine.review(job); approve = self.spy('approve')
        self.assertIn('Plan hash: ' + review['plan_hash'], words(self.screen.text())); self.screen.mark(); self.screen.press('approve')
        approve.assert_called_once_with(job, 'APPROVE ' + review['plan_hash'], review['token'])

    def test_a_review_the_engine_no_longer_knows_is_not_fetched_again_to_approve(self):
        job = self.screen.inspect(self.source); self.screen.mark(); self.screen.engine.reviews.clear(); self.screen.press('approve')
        self.assertEqual((self.state(job), self.screen.engine.approvals), ('REVIEW_REQUIRED', {})); self.assertIn('REVIEW_TOKEN_REQUIRED', self.screen.text())

    def test_only_calls_the_engine_accepts_now_are_offered(self):
        job = self.screen.inspect(self.source); states = {state for states in CALLS.values() for state in states} | {'REJECTED', 'RECOVERED_CANDIDATE_QUARANTINED'}
        for state in sorted(states):
            with self.subTest(state=state): self.force(job, state); self.screen.open(job); self.assertLessEqual(self.screen.offered(), set(self.screen.engine.actions(job)))
        self.force(job, 'REVIEW_REQUIRED'); self.screen.open(job); self.assertIn('approve', self.screen.offered())
        with patch.object(self.screen.engine, 'in_time', return_value=False): self.screen.open(job); self.assertNotIn('approve', self.screen.offered())  # expired

    def test_a_blocked_review_cannot_be_approved_and_its_reason_is_shown(self):
        with patch.object(cores, 'shield', return_value=STUCK): job = self.screen.inspect(self.source)
        review = self.screen.engine.review(job); self.assertEqual((review['stopped'], review['token'], review['next']), ('SECURITY_REVIEW_BLOCKING', None, 'prepare'))
        self.assertNotIn('approve', self.screen.offered()); self.assertFalse(self.screen.press('approve')); self.assert_whole_review(job)

    def test_an_approval_does_not_outlive_its_process(self):
        job = self.screen.inspect(self.source); self.screen.mark()
        with patch.object(self.screen.engine, 'apply', side_effect=Blocked('STOPPED_AFTER_APPROVAL')): self.screen.press('approve')
        self.assertEqual(self.state(job), 'APPROVED'); self.screen.close(); self.screen = self.open_screen(self.base / 'work'); self.screen.open(job)
        self.assertNotIn('apply', self.screen.offered()); self.assertEqual(self.screen.engine.review(job)['next'], 'prepare')

    def test_a_refusal_is_shown_as_the_engine_gave_it(self):
        self.screen.inspect(self.source); self.screen.mark(); path = self.source / 'graph.py'; path.write_text(path.read_text() + '\n'); self.screen.press('approve')
        self.assertIn('ORIGINAL_CHANGED', self.screen.text()); self.assertEqual(self.screen.engine.approvals, {})


class ReferenceScreen:
    """The smallest screen that keeps the contract: no window, every rule from Engine.review. `defect` breaks one rule, to prove the test sees it."""
    def __init__(self, workspace, defect=None):
        self.engine = Engine(workspace); self.defect = defect; self.fresh_mark = False; self.review = None; self.held = None; self.failure = ''; self.target = ''

    def call(self, action):
        self.failure = ''
        try: return action()
        except Exception as exc: self.failure = '' if self.defect == 'hides_refusals' else '%s: %s' % (type(exc).__name__, exc)
        finally:
            if self.review: self.refresh()

    def inspect(self, source):
        row = self.call(lambda: self.engine.prepare(source)); self.open(row['id'])
        if self.defect == 'approves_by_itself': self.held = self.review['plan_hash']; self.press('approve')
        return row['id']

    def open(self, job):
        self.review = None; self.target = ''
        if self.defect != 'keeps_the_mark': self.held = None
        self.review = self.engine.review(job); self.refresh()
        if self.defect == 'keeps_the_mark' and self.held: self.held = self.review['plan_hash']

    def refresh(self):
        self.review = self.engine.review(self.review['job']); self.fresh_mark = False
        if self.defect == 'marks_in_advance': self.held = self.review['plan_hash']
        if 'export' in self.review['actions']:
            self.target = self.target or self.engine.propose_destination(self.review['job'])
            if self.defect == 'exports_by_itself': self.engine.export(self.review['job'], self.target); self.review = self.engine.review(self.review['job'])

    def text(self):
        sections = self.review['sections']
        if self.defect == 'folds_warnings' or (self.defect == 'folds_warnings_once_marked' and self.marked()) or (self.defect == 'folds_warnings_until_redrawn' and self.fresh_mark): sections = [item for item in sections if not item['warning']]
        if self.defect == 'trims_line_ends': sections = [dict(item, text='\n'.join(line.rstrip() for line in item['text'].split('\n'))) for item in sections]
        if self.defect == 'reorders': sections = sections[::-1]
        if self.defect == 'shortens': sections = [dict(item, text=item['text'][:40]) for item in sections]
        text = '\n'.join([self.failure] + [item['title'] + '\n' + item['text'] for item in sections])
        return ' '.join(text.split()) if self.defect == 'flattens' else text

    def offered(self):
        if self.defect == 'own_action_table': return {call for call, states in CALLS.items() if self.review['state'] in states}
        return set(self.review['actions'])

    def marked(self): return self.held == self.review['plan_hash']
    def mark(self): self.held = self.review['plan_hash']; self.fresh_mark = True
    def destination(self): return self.target

    def press(self, name):
        job, token = self.review['job'], self.review['token']
        if name not in self.offered() or (name == 'approve' and not self.marked()): return False
        if self.defect == 'fetches_to_approve': token = self.engine.review(job)['token']
        def approve(): self.engine.approve(job, 'APPROVE ' + self.held, token); self.engine.save(job)
        self.call({'approve': approve, 'apply': lambda: self.engine.save(job), 'export': lambda: self.engine.export(job, self.target)}.get(name, lambda: getattr(self.engine, name)(job)))
        return True

    def close(self): self.engine.close()


# defect -> the rule that must catch it
DEFECTS = {'marks_in_advance': 'test_nothing_is_marked_approved_saved_or_exported_until_the_person_does_it',
           'approves_by_itself': 'test_nothing_is_marked_approved_saved_or_exported_until_the_person_does_it',
           'exports_by_itself': 'test_nothing_is_marked_approved_saved_or_exported_until_the_person_does_it',
           'keeps_the_mark': 'test_the_mark_belongs_to_the_review_it_was_made_under',
           'folds_warnings': 'test_a_warning_recorded_later_is_shown_too',
           'reorders': 'test_the_whole_review_is_readable_in_order_before_approval',
           'shortens': 'test_the_whole_review_is_readable_in_order_before_approval',
           'flattens': 'test_the_whole_review_is_readable_in_order_before_approval',
           'folds_warnings_until_redrawn': 'test_nothing_is_marked_approved_saved_or_exported_until_the_person_does_it',
           'trims_line_ends': 'test_a_trailing_space_in_the_diff_is_shown',
           'folds_warnings_once_marked': 'test_nothing_is_marked_approved_saved_or_exported_until_the_person_does_it',
           'own_action_table': 'test_only_calls_the_engine_accepts_now_are_offered',
           'fetches_to_approve': 'test_a_review_the_engine_no_longer_knows_is_not_fetched_again_to_approve',
           'hides_refusals': 'test_a_refusal_is_shown_as_the_engine_gave_it'}
