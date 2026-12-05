"""Unit tests for notebot.py: the note generator, the notes file and the CLI."""
import io
import os
import random
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from notebot import Note, NoteBook, NoteBot, NoteGenerator  # noqa: E402

MORNING = datetime(2026, 12, 5, 9, 0)
EVENING = datetime(2026, 12, 5, 21, 0)
NEXT_DAY = datetime(2026, 12, 6, 9, 0)


class NoteTests(unittest.TestCase):
    def test_markdown_line_has_time_category_and_text(self):
        note = Note("Mood", "Feeling great.", MORNING)
        self.assertEqual(note.to_markdown(), "- **09:00** · _Mood_ — Feeling great.")


class NoteGeneratorTests(unittest.TestCase):
    def test_same_seed_gives_same_note(self):
        first = NoteGenerator(random.Random(7)).generate(MORNING)
        second = NoteGenerator(random.Random(7)).generate(MORNING)
        self.assertEqual(first, second)

    def test_many_notes_never_leave_placeholders_or_lowercase_starts(self):
        generator = NoteGenerator(random.Random(1))
        for _ in range(2000):
            note = generator.generate(MORNING)
            self.assertNotIn("{", note.text)
            self.assertNotIn("}", note.text)
            self.assertFalse(note.text[0].islower(), note.text)
            self.assertIn(note.category, NoteGenerator.CATEGORIES)
            self.assertEqual(note.written_at, MORNING)

    def test_every_built_in_template_renders(self):
        generator = NoteGenerator(random.Random(3))
        for category, templates in NoteGenerator.CATEGORIES.items():
            for template in templates:
                single = NoteGenerator(random.Random(3), categories={category: (template,)})
                self.assertTrue(single.generate(MORNING).text, template)
        self.assertTrue(generator.generate(MORNING).text)

    def test_notes_vary(self):
        generator = NoteGenerator(random.Random(5))
        texts = {generator.generate(MORNING).text for _ in range(200)}
        self.assertGreater(len(texts), 50)

    def test_avoid_skips_texts_already_written(self):
        categories = {"A": ("Alpha.", "Beta.")}
        for seed in range(50):
            note = NoteGenerator(random.Random(seed), categories=categories).generate(
                MORNING, avoid=["- **08:00** · _A_ — Alpha."])
            self.assertEqual(note.text, "Beta.")

    def test_avoid_gives_up_gracefully_when_everything_is_taken(self):
        generator = NoteGenerator(random.Random(0), categories={"A": ("Only one.",)})
        note = generator.generate(MORNING, avoid=["- **08:00** · _A_ — Only one."])
        self.assertEqual(note.text, "Only one.")

    def test_template_without_placeholders_is_kept_as_is(self):
        generator = NoteGenerator(random.Random(0), categories={"A": ("Plain text 100%.",)})
        self.assertEqual(generator.generate(MORNING).text, "Plain text 100%.")

    def test_rejects_no_categories(self):
        with self.assertRaises(ValueError):
            NoteGenerator(categories={})

    def test_rejects_category_without_templates(self):
        with self.assertRaises(ValueError):
            NoteGenerator(categories={"A": ("x",), "B": ()})

    def test_unknown_placeholder_is_a_clear_error(self):
        generator = NoteGenerator(categories={"A": ("{nope}",)})
        with self.assertRaisesRegex(KeyError, "nope"):
            generator.generate(MORNING)

    def test_empty_word_list_is_a_clear_error(self):
        generator = NoteGenerator(categories={"A": ("{thing}",)}, words={"thing": ()})
        with self.assertRaisesRegex(KeyError, "thing"):
            generator.generate(MORNING)


class NoteBookTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "NOTES.md"
        self.book = NoteBook(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_new_file_gets_header_heading_and_note(self):
        self.book.append(Note("Mood", "Happy.", MORNING))
        self.assertEqual(
            self.path.read_text(encoding="utf-8"),
            NoteBook.HEADER + "\n## 2026-12-05\n\n- **09:00** · _Mood_ — Happy.\n")

    def test_same_day_shares_one_heading(self):
        self.book.append(Note("Mood", "One.", MORNING))
        self.book.append(Note("Mood", "Two.", EVENING))
        content = self.path.read_text(encoding="utf-8")
        self.assertEqual(content.count("## 2026-12-05"), 1)
        self.assertTrue(content.endswith("— One.\n- **21:00** · _Mood_ — Two.\n"))

    def test_new_day_gets_new_heading(self):
        self.book.append(Note("Mood", "One.", MORNING))
        self.book.append(Note("Mood", "Two.", NEXT_DAY))
        content = self.path.read_text(encoding="utf-8")
        self.assertLess(content.index("## 2026-12-05"), content.index("## 2026-12-06"))
        self.assertEqual(content.count(NoteBook.HEADER), 1)

    def test_whitespace_only_file_gets_header(self):
        self.path.write_text("\n\n  \n", encoding="utf-8")
        self.book.append(Note("Mood", "One.", MORNING))
        self.assertIn("# Daily Notes", self.path.read_text(encoding="utf-8"))

    def test_hand_written_content_is_kept_and_missing_newline_fixed(self):
        self.path.write_text("# My notes\nsomething I typed", encoding="utf-8")
        self.book.append(Note("Mood", "One.", MORNING))
        content = self.path.read_text(encoding="utf-8")
        self.assertTrue(content.startswith("# My notes\nsomething I typed\n\n## 2026-12-05\n"))
        self.assertNotIn("Daily Notes", content)

    def test_heading_with_trailing_spaces_still_counts_as_today(self):
        self.path.write_text("# x\n\n## 2026-12-05   \n\n- old\n", encoding="utf-8")
        self.book.append(Note("Mood", "One.", MORNING))
        self.assertEqual(self.path.read_text(encoding="utf-8").count("## 2026-12-05"), 1)

    def test_entries_on_only_returns_the_latest_day(self):
        self.book.append(Note("Mood", "Old.", MORNING))
        self.book.append(Note("Mood", "New.", NEXT_DAY))
        self.assertEqual(len(self.book.entries_on(NEXT_DAY.date())), 1)
        self.assertEqual(self.book.entries_on(MORNING.date()), [])

    def test_entries_on_missing_file_is_empty(self):
        self.assertEqual(self.book.entries_on(MORNING.date()), [])
        self.assertFalse(self.path.exists())

    def test_unicode_survives(self):
        self.book.append(Note("Mood", "Café ☕ 日本語 🦆", MORNING))
        self.assertIn("Café ☕ 日本語 🦆", self.path.read_text(encoding="utf-8"))


class NoteBotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "NOTES.md"

    def tearDown(self):
        self.tmp.cleanup()

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = NoteBot.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_write_one_does_not_repeat_today(self):
        generator = NoteGenerator(random.Random(0), categories={"A": ("First.", "Second.")})
        bot = NoteBot(NoteBook(self.path), generator)
        texts = {bot.write_one(MORNING).text, bot.write_one(EVENING).text}
        self.assertEqual(texts, {"First.", "Second."})

    def test_main_writes_and_prints_the_note(self):
        code, out, err = self.run_main("--file", str(self.path))
        self.assertEqual(code, 0, err)
        self.assertIn(out.strip(), self.path.read_text(encoding="utf-8"))

    def test_main_fails_cleanly_when_path_is_a_directory(self):
        code, _, err = self.run_main("--file", self.tmp.name)
        self.assertEqual(code, 1)
        self.assertIn("could not write", err)

    def test_main_fails_cleanly_when_folder_is_missing(self):
        code, _, err = self.run_main("--file", str(Path(self.tmp.name) / "nope" / "NOTES.md"))
        self.assertEqual(code, 1)
        self.assertIn("could not write", err)

    def test_main_fails_cleanly_on_binary_garbage(self):
        self.path.write_bytes(b"\xff\xfe\x00garbage")
        code, _, err = self.run_main("--file", str(self.path))
        self.assertEqual(code, 1)
        self.assertEqual(self.path.read_bytes(), b"\xff\xfe\x00garbage")

    @unittest.skipIf(os.geteuid() == 0, "root can write read-only files")
    def test_main_fails_cleanly_on_read_only_file(self):
        self.path.write_text("# x\n", encoding="utf-8")
        self.path.chmod(0o444)
        code, _, _ = self.run_main("--file", str(self.path))
        self.assertEqual(code, 1)

    def test_main_rejects_unknown_option(self):
        with self.assertRaises(SystemExit) as caught, redirect_stderr(io.StringIO()):
            NoteBot.main(["--bogus"])
        self.assertEqual(caught.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
