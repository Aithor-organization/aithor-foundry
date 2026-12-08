"""The desktop app offers the starting points an unclear SDK folder lists, and inspects again with the one picked."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from .dependencies import cores
from .desktop import entry_choices

PROJECT = b'[project]\nname = "two"\nversion = "0.1.0"\ndependencies = ["openai-agents==0.23.1"]\n'
AGENTS = b'from agents import Agent\n\nwriter = Agent(name="writer")\neditor = Agent(name="editor")\n'


class EntryChoice(unittest.TestCase):
    def test_choices_are_read_from_the_refusal(self):
        error = ('Blocked: SDK_ENTRY_UNCLEAR: more than one entry found; name it with --entry module:name. Found: desk:writer '
                 '(object, desk.py line 3), desk:editor (object, desk.py line 4) — INPUT_GUIDANCE: pass --entry a:b (x)')
        self.assertEqual(entry_choices(error), ['desk:writer', 'desk:editor'])
        self.assertEqual(entry_choices('Blocked: SDK_FILES_UNSUPPORTED: x.pkl (a, b)'), [])

    def test_pick_a_starting_point_and_inspect_again(self):
        import tkinter as tk
        from .desktop import Desktop
        try: root = tk.Tk()
        except tk.TclError as exc: self.fail('GUI_NOT_RUN: no usable display (' + str(exc) + '); this Tk check did not run and is not a pass')
        root.withdraw()
        with tempfile.TemporaryDirectory() as name, patch.object(cores, 'shield', return_value=cores.unavailable('Shield', 'unit test')), \
                patch.object(cores, 'loop', return_value=cores.unavailable('Loop', 'unit test')):
            folder = Path(name) / 'two'; folder.mkdir()
            (folder / 'pyproject.toml').write_bytes(PROJECT); (folder / 'desk.py').write_bytes(AGENTS)
            ui = Desktop(root, Path(name) / 'work')
            try:
                def run(action):
                    ui.submit(action, None)
                    for _ in range(400):
                        ui.poll()
                        if not ui.busy: return
                        time.sleep(0.05)
                    self.fail('inspect did not finish')
                ui.source.set(str(folder)); run('inspect')
                self.assertIn('SDK_ENTRY_UNCLEAR', ui.failure)
                self.assertEqual(list(ui.widgets['entry'].cget('values')), ['desk:writer', 'desk:editor'])
                self.assertEqual(ui.entry_box.winfo_manager(), 'pack')
                ui.entry.set('desk:editor'); run('inspect')
                self.assertIsNone(ui.failure)
                self.assertEqual(ui.engine.get(ui.job)['payload']['entry'], 'desk:editor')  # in the plan the approval covers
                self.assertEqual(ui.entry_box.winfo_manager(), '')  # nothing left to pick
                ui.source.set(str(Path(name) / 'other'))
                self.assertEqual(ui.entry.get(), '')  # another folder does not inherit the choice
            finally: ui.close()


if __name__ == '__main__':
    unittest.main()
