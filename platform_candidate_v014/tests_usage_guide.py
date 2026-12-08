"""Usage-guide checks: the text matches the admitted input profiles and step names, and the help window opens once,
follows the language and closes. The Tk part FAILS with GUI_NOT_RUN without a display (never skips)."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from . import intake, studio_b, usage_guide
from .dashboard_theme import STEPS
from .dependencies import cores


class GuideText(unittest.TestCase):
    def test_both_languages_cover_the_same_sections(self):
        ko, en = usage_guide.sections('ko'), usage_guide.sections('en')
        self.assertEqual(len(ko), len(en))
        for heading, body in ko + en:
            self.assertTrue(heading.strip() and body.strip())
        self.assertEqual(usage_guide.sections('fr'), en)

    def test_inputs_and_steps_come_from_the_real_tables(self):
        for lang in ('ko', 'en'):
            text = usage_guide.text(lang)
            for name, (_, files, _, _) in intake.FAMILIES.items():
                self.assertIn(name, text)
                for file in files:
                    self.assertIn(file, text)
            for step in STEPS[lang]:
                self.assertIn(step, text)
            for file in studio_b.FILES:  # the closed JSON B format is admitted outside FAMILIES
                self.assertIn(file, text)
            self.assertIn({'ko': '승인하고 저장', 'en': 'Approve and save'}[lang], text)
            self.assertIn(usage_guide.EXAMPLE, text)

    def test_example_folder_exists(self):
        for folder in (usage_guide.EXAMPLE,):
            self.assertTrue((Path(__file__).resolve().parents[1] / folder).is_dir(), folder)


class GuideWindow(unittest.TestCase):
    def test_help_window_opens_once_follows_language_and_closes(self):
        import tkinter as tk
        from .desktop import Desktop
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.fail('GUI_NOT_RUN: no usable display (' + str(exc) + '); this focused Tk check did not run and is not a pass')
        root.withdraw()
        with tempfile.TemporaryDirectory() as name, \
                patch.object(cores, 'shield', return_value=cores.unavailable('Shield', 'unit test')), \
                patch.object(cores, 'loop', return_value=cores.unavailable('Loop', 'unit test')):
            ui = Desktop(root, Path(name) / 'work')
            try:
                from tkinter import ttk
                from .dashboard_theme import CARD, HEADER
                for style, surface in (('Link.TButton', CARD), ('Header.Link.TButton', HEADER)):  # no light clam fill on hover/press
                    self.assertEqual({entry[-1] for entry in ttk.Style(root).map(style, 'background')}, {surface}, style)
                ui.language.set('ko')
                self.assertEqual(ui.widgets['help'].cget('text'), usage_guide.BUTTON['ko'])
                ui.show_help()
                first = ui.help_window
                ui.show_help()
                self.assertIs(ui.help_window, first)
                self.assertEqual(sum(isinstance(w, tk.Toplevel) for w in root.winfo_children()), 1)
                self.assertEqual(first.title(), usage_guide.TITLE['ko'])
                self.assertIn('승인하고 저장', ui.help_text.get('1.0', 'end'))
                self.assertEqual(str(ui.help_text.cget('state')), 'disabled')
                ui.language.set('en')
                self.assertEqual(first.title(), usage_guide.TITLE['en'])
                self.assertEqual(ui.help_close.cget('text'), usage_guide.CLOSE['en'])
                self.assertIn(usage_guide.sections('en')[0][0], ui.help_text.get('1.0', 'end'))
                self.assertEqual(ui.widgets['help'].cget('text'), usage_guide.BUTTON['en'])
                # The guide is transient to a withdrawn root here, so it gets no keyboard focus and a synthetic Escape is not
                # delivered. Check Escape is bound, then close through the window manager's close handler (the title-bar X).
                self.assertTrue(first.bind('<Escape>'))
                first.tk.call(first.protocol('WM_DELETE_WINDOW'));root.update_idletasks()  # update() never returns on Tk 8.6 under recent macOS
                self.assertIsNone(ui.help_window)
                self.assertFalse(first.winfo_exists())
                ui.show_help()
                self.assertIsNot(ui.help_window, first)
                ui.help_close.invoke()
                self.assertIsNone(ui.help_window)
                ui.show_help()  # leave it open: closing the main window must take the guide with it
            finally:
                ui.close()

    def test_bring_front_tolerates_a_window_closed_while_it_draws(self):
        import tkinter as tk
        from .desktop import bring_front
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.fail('GUI_NOT_RUN: no usable display (' + str(exc) + '); this focused Tk check did not run and is not a pass')
        try:
            root.withdraw()
            window = tk.Toplevel(root)
            window.after_idle(window.destroy)  # handled inside bring_front's update(), before the lift
            bring_front(window)
            self.assertFalse(window.winfo_exists())
            early = tk.Toplevel(root)
            bring_front(early)
            early.destroy()  # closed before the 400 ms topmost release fires
            root.after(500, root.quit)
            root.mainloop()
        finally:
            root.destroy()


if __name__ == '__main__':
    unittest.main()
