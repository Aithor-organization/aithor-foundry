"""Real Desktop construction/close with window, variables and Engine doubles.

No Tk interpreter/window, SDK, installer, lease or live product store is opened.
Only preference files in a new explicitly supplied evidence fixture are touched.
These tests are data-preservation regressions, NOT installed GUI/version acceptance.
"""
import contextlib
import json
import os
from pathlib import Path
import unittest
from unittest.mock import MagicMock, patch

from . import desktop
from .dependencies import canonical

ROOT = Path(__file__).resolve().parent.parent


class Value:
    def __init__(self, master=None, value=''):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value

    def trace_add(self, *args):
        pass


class PreferencesPreservation(unittest.TestCase):
    def setUp(self):
        evidence = Path(os.environ['FOUNDRY_PREFERENCES_TEST_EVIDENCE']).resolve(strict=True)
        if not evidence.is_relative_to(ROOT):
            raise AssertionError('WORKSPACE_LOCAL_EVIDENCE_REQUIRED')
        self.base = evidence / self._testMethodName
        self.base.mkdir()  # Preserve every run; never reuse or clean earlier test state.
        self.preferences = self.base / 'ui-preferences.json'
        self.engine = MagicMock()
        self.engine.root = self.base
        self.root = MagicMock()
        self.root.after.return_value = 'poll-id'
        self.patches = contextlib.ExitStack()
        self.addCleanup(self.patches.close)
        self.patches.enter_context(patch.object(desktop, 'Engine', return_value=self.engine))
        self.patches.enter_context(patch.object(desktop.tk, 'StringVar', side_effect=Value))
        self.patches.enter_context(patch.object(desktop.tk, 'Text', MagicMock()))
        for name in ('Frame', 'Combobox', 'Label', 'Button', 'Entry', 'Radiobutton', 'Checkbutton', 'Scrollbar'):
            self.patches.enter_context(patch.object(desktop.ttk, name, MagicMock()))
        self.patches.enter_context(patch.object(desktop.Desktop, 'refresh'))
        self.patches.enter_context(patch.object(desktop.Desktop, 'render'))

    def open(self, document=None, raw=None):
        if raw is not None:
            self.preferences.write_bytes(raw)
        elif document is not None:
            self.preferences.write_bytes(canonical(document))
        return desktop.Desktop(self.root, self.base)

    def test_screen_starts_in_english_and_a_chosen_korean_is_kept(self):
        ui = self.open()
        self.assertEqual(ui.language.get(), 'en')
        ui.language.set('ko')
        ui.close()
        self.assertEqual(json.loads(self.preferences.read_bytes())['language'], 'ko')
        reopened = self.open()
        self.assertEqual(reopened.language.get(), 'ko')
        reopened.close()

    def test_newer_fields_survive_explicit_language_change_and_reopen(self):
        document = {'language': 'ko', 'persona': 'expert',
                    'future_layout': {'panes': [1, 2], 'results_filter': 'UNKNOWN'},
                    'future_release_setting': False}
        ui = self.open(document)
        ui.language.set('en')
        ui.close()
        expected = dict(document, language='en')
        self.assertEqual(json.loads(self.preferences.read_bytes()), expected)
        reopened = self.open()
        self.assertEqual((reopened.language.get(), reopened.persona.get()), ('en', 'expert'))
        reopened.close()
        self.assertEqual(json.loads(self.preferences.read_bytes()), expected)

    def test_no_edit_keeps_exact_original_preference_bytes(self):
        original = b'{\n  "language": "en", "persona": "expert", "future": [3, 2, 1]\n}\n'
        ui = self.open(raw=original)
        ui.close()
        self.assertEqual(self.preferences.read_bytes(), original)
        self.root.destroy.assert_called_once()
        self.engine.close.assert_called_once()

    def test_unsupported_newer_values_are_not_replaced_by_display_fallbacks(self):
        original = {'language': 'ja', 'persona': 'auditor', 'new': {'theme': 'future'}}
        ui = self.open(original)
        self.assertEqual((ui.language.get(), ui.persona.get()), ('en', 'beginner'))
        ui.close()
        self.assertEqual(json.loads(self.preferences.read_bytes()), original)

    def test_changed_file_is_not_overwritten_and_window_stays_open(self):
        ui = self.open({'language': 'ko', 'persona': 'beginner'})
        updated = canonical({'language': 'en', 'persona': 'expert', 'new_job_filter': 'UNKNOWN'})
        self.preferences.write_bytes(updated)
        ui.language.set('en')
        with self.assertRaisesRegex(ValueError, 'UI_PREFERENCES_CHANGED_DURING_SESSION'):
            ui.close()
        self.assertEqual(self.preferences.read_bytes(), updated)
        self.engine.close.assert_not_called()
        self.root.destroy.assert_not_called()

    def test_new_store_defaults_and_known_settings_still_persist(self):
        ui = self.open()
        ui.language.set('en')
        ui.persona.set('expert')
        ui.close()
        self.assertEqual(self.preferences.read_bytes(), canonical({'language': 'en', 'persona': 'expert'}))
        reopened = self.open()
        self.assertEqual((reopened.language.get(), reopened.persona.get()), ('en', 'expert'))
        reopened.close()

    def test_interrupted_preference_temp_is_retained_before_changed_save(self):
        ui = self.open({'language': 'ko', 'persona': 'beginner', 'future': 42})
        temporary = self.base / 'ui-preferences.tmp'
        temporary.write_bytes(b'prior interrupted preference bytes')
        ui.persona.set('expert')
        ui.close()
        backups = list(self.base.glob('ui-preferences-interrupted-*.json'))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), b'prior interrupted preference bytes')
        self.assertEqual(json.loads(self.preferences.read_bytes())['future'], 42)

    def test_busy_close_only_cancels_without_saving_or_closing_engine(self):
        ui = self.open({'language': 'en', 'persona': 'expert', 'future': ['retained']})
        before = self.preferences.read_bytes()
        ui.busy = True
        with patch.object(ui, 'cancel') as cancel:
            ui.close()
        cancel.assert_called_once()
        self.assertEqual(self.preferences.read_bytes(), before)
        self.engine.close.assert_not_called()
        self.root.destroy.assert_not_called()

    def test_removed_or_newly_created_file_does_not_get_silently_replaced(self):
        ui = self.open({'language': 'en', 'persona': 'expert'})
        self.preferences.rename(self.base / 'externally-moved.json')
        with self.assertRaisesRegex(ValueError, 'UI_PREFERENCES_CHANGED_DURING_SESSION'):
            ui.close()
        self.assertFalse(self.preferences.exists())
        ui = self.open()
        self.preferences.write_bytes(canonical({'language': 'ko', 'persona': 'beginner', 'future': True}))
        before = self.preferences.read_bytes()
        with self.assertRaisesRegex(ValueError, 'UI_PREFERENCES_CHANGED_DURING_SESSION'):
            ui.close()
        self.assertEqual(self.preferences.read_bytes(), before)
        self.engine.close.assert_not_called()


    def test_retry_after_engine_failure_retains_future_and_missing_key_semantics(self):
        original = {'language': 'ja', 'future': {'retain': True}}
        ui = self.open(original)
        ui.language.set('ko')
        self.engine.close.side_effect = [OSError('TRANSIENT_CLOSE'), None]
        with self.assertRaisesRegex(OSError, 'TRANSIENT_CLOSE'):
            ui.close()
        saved = self.preferences.read_bytes()
        self.assertEqual(ui._preferences_raw, saved)
        self.assertEqual(ui._preferences, dict(original, language='ko', persona='beginner'))
        self.root.destroy.assert_not_called()
        ui.close()
        self.assertEqual(self.preferences.read_bytes(), saved)
        self.assertEqual(self.engine.close.call_count, 2)
        self.root.destroy.assert_called_once()

    def test_retry_can_return_display_values_to_original_selection(self):
        ui = self.open({'language': 'ja', 'persona': 'auditor', 'future': 42})
        ui.language.set('ko')
        self.engine.close.side_effect = [OSError('TRANSIENT_CLOSE'), None]
        with self.assertRaisesRegex(OSError, 'TRANSIENT_CLOSE'):
            ui.close()
        ui.language.set('en')
        ui.close()
        self.assertEqual(json.loads(self.preferences.read_bytes()),
                         {'language': 'en', 'persona': 'auditor', 'future': 42})

    def test_external_change_after_successful_save_still_blocks_retry(self):
        ui = self.open({'language': 'ko', 'persona': 'beginner', 'future': 42})
        ui.language.set('en')
        self.engine.close.side_effect = OSError('TRANSIENT_CLOSE')
        with self.assertRaisesRegex(OSError, 'TRANSIENT_CLOSE'):
            ui.close()
        external = canonical({'language': 'ko', 'persona': 'expert', 'external': True})
        self.preferences.write_bytes(external)
        with self.assertRaisesRegex(ValueError, 'UI_PREFERENCES_CHANGED_DURING_SESSION'):
            ui.close()
        self.assertEqual(self.preferences.read_bytes(), external)
        self.assertEqual(self.engine.close.call_count, 1)
        self.root.destroy.assert_not_called()

    def test_failed_replace_keeps_baseline_and_retry_saves(self):
        ui = self.open({'language': 'ja', 'persona': 'auditor', 'future': 42})
        before = (ui._preferences_raw, dict(ui._preferences), dict(ui._initial_preferences))
        ui.language.set('ko')
        with patch.object(Path, 'replace', side_effect=OSError('FAILED_REPLACE')):
            with self.assertRaisesRegex(OSError, 'FAILED_REPLACE'):
                ui.close()
        self.assertEqual((ui._preferences_raw, ui._preferences, ui._initial_preferences), before)
        self.assertEqual(self.preferences.read_bytes(), before[0])
        self.engine.close.assert_not_called()
        ui.close()
        self.assertEqual(json.loads(self.preferences.read_bytes()),
                         {'language': 'ko', 'persona': 'auditor', 'future': 42})
        self.assertEqual(len(list(self.base.glob('ui-preferences-interrupted-*.json'))), 1)

    def test_failed_write_keeps_baseline_and_retry_saves(self):
        ui = self.open({'language': 'ko', 'persona': 'beginner', 'future': 42})
        before = (ui._preferences_raw, dict(ui._preferences), dict(ui._initial_preferences))
        ui.language.set('en')
        real_open = Path.open
        def fail_temp_open(path, *args, **kwargs):
            if path.name == 'ui-preferences.tmp':
                raise OSError('FAILED_WRITE_OPEN')
            return real_open(path, *args, **kwargs)
        with patch.object(Path, 'open', fail_temp_open):
            with self.assertRaisesRegex(OSError, 'FAILED_WRITE_OPEN'):
                ui.close()
        self.assertEqual((ui._preferences_raw, ui._preferences, ui._initial_preferences), before)
        self.assertEqual(self.preferences.read_bytes(), before[0])
        self.engine.close.assert_not_called()
        ui.close()
        self.assertEqual(json.loads(self.preferences.read_bytes())['language'], 'en')

    def test_retry_after_after_cancel_failure_preserves_saved_baseline(self):
        ui = self.open({'language': 'ko', 'persona': 'beginner', 'future': 42})
        ui.persona.set('expert')
        self.root.after_cancel.side_effect = [OSError('FAILED_CANCEL'), None]
        with self.assertRaisesRegex(OSError, 'FAILED_CANCEL'):
            ui.close()
        saved = self.preferences.read_bytes()
        self.engine.close.assert_not_called()
        self.root.destroy.assert_not_called()
        ui.close()
        self.assertEqual(self.preferences.read_bytes(), saved)
        self.engine.close.assert_called_once()
        self.root.destroy.assert_called_once()

if __name__ == '__main__':
    unittest.main(verbosity=2)
