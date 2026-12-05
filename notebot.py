#!/usr/bin/env python3
"""notebot: adds one random, mostly silly note to the notes file.

No AI, no network, just word lists and templates shuffled together.
scripts/commit.sh runs this a few times a day, then commits and pushes the file.

    python3 notebot.py --file NOTES.md
"""
from __future__ import annotations

import argparse
import random
import sys
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path


@dataclass(frozen=True)
class Note:
    """One line in the notes file."""

    category: str
    text: str
    written_at: datetime

    def to_markdown(self) -> str:
        return f"- **{self.written_at:%H:%M}** · _{self.category}_ — {self.text}"


class NoteGenerator:
    """Builds random notes by filling templates with random words.

    Every category is a list of templates. A template can hold placeholders
    like {thing} or {animal}; each one is swapped for a random word from WORDS.
    Templates without placeholders are used as they are.
    """

    WORDS: dict[str, tuple[str, ...]] = {
        "animal": ("a pigeon", "a raccoon", "a goose", "my cat", "a capybara", "a very confident duck",
                   "an octopus", "a sleepy hamster", "a llama", "a crab in a tiny hat"),
        "thing": ("a rubber duck", "the toaster", "a spare semicolon", "my left sock", "the Wi-Fi router",
                  "a half-eaten sandwich", "the coffee machine", "a USB stick from 2009", "the fridge",
                  "a cardboard box", "my keyboard", "a traffic cone"),
        "food": ("pizza", "cold noodles", "a banana", "toast", "instant ramen", "a suspicious burrito",
                 "cereal at midnight", "leftover rice", "a whole lemon", "pancakes"),
        "tech": ("Python", "bash", "cron", "git", "regex", "YAML", "JavaScript", "Docker", "the terminal",
                 "Vim", "a for loop", "the linter", "localhost"),
        "verb": ("refactored", "argued with", "high-fived", "debugged", "ignored", "apologised to",
                 "wrote a poem for", "deployed", "renamed", "made friends with"),
        "feeling": ("proud", "confused", "unstoppable", "slightly damp", "suspicious", "sleepy",
                    "majestic", "mildly concerned", "caffeinated", "at peace"),
        "number": ("3", "7", "12", "42", "99", "404", "1337", "two and a half", "a million", "zero"),
    }

    CATEGORIES: dict[str, tuple[str, ...]] = {
        "Breaking news": (
            "{animal} has been promoted to senior {tech} engineer.",
            "Local developer {verb} {thing}. Witnesses say it went fine.",
            "Scientists confirm {food} pairs well with {tech}.",
            "{thing} is now running on {tech}. Nobody knows how.",
            "{animal} spotted committing directly to main.",
        ),
        "Dev log": (
            "Today I {verb} {tech} and felt {feeling}.",
            "Fixed {number} bugs, created {number} new ones. Net progress: vibes.",
            "Wrote a for loop. It looped. Success.",
            "Spent {number} minutes looking for a missing bracket in {tech}.",
            "Renamed a variable from x to x2. Clarity achieved.",
            "It works and I don't know why. Not touching it.",
            "{tech} gave me an error message I can only describe as rude.",
        ),
        "Shower thought": (
            "If {animal} learned {tech}, would it still need {food}?",
            "Is {thing} just {food} that gave up?",
            "Every {thing} is a rubber duck if you talk to it hard enough.",
            "A commit a day keeps the empty graph away.",
            "Somewhere {animal} is writing notes about me.",
            "Cron jobs are just alarm clocks for computers.",
        ),
        "Todo": (
            "Buy {food}. Do not let {animal} near it.",
            "Teach {animal} how to use {tech}.",
            "Apologise to {thing}.",
            "Drink water. Feel {feeling}.",
            "Find out who keeps moving {thing}.",
            "Learn {tech} properly. Or at least pretend to.",
        ),
        "Fun fact": (
            "Octopuses have three hearts.",
            "Bananas are berries. Strawberries are not.",
            "A day on Venus is longer than its year.",
            "Sharks have been around longer than trees.",
            "The first logged computer bug, in 1947, was an actual moth.",
            "Honey can keep for a very long time if it stays sealed.",
            "`git switch -` takes you back to the branch you were just on.",
            "`python3 -m http.server` serves the current folder over HTTP.",
        ),
        "Mood": (
            "Feeling {feeling}. Probably because of {food}.",
            "Current status: {feeling}, powered by {food}.",
            "Mood: {animal} holding {thing}.",
            "{number}% {feeling}, the rest is {food}.",
        ),
    }

    def __init__(self, rng: random.Random | None = None,
                 categories: dict[str, tuple[str, ...]] | None = None,
                 words: dict[str, tuple[str, ...]] | None = None) -> None:
        self._rng = rng or random.Random()
        self._categories = self.CATEGORIES if categories is None else categories
        self._words = self.WORDS if words is None else words
        if not self._categories or any(not templates for templates in self._categories.values()):
            raise ValueError("every note category needs at least one template")

    def generate(self, when: datetime, avoid: list[str] | tuple[str, ...] = ()) -> Note:
        """Make a note, trying a few times to dodge anything listed in `avoid`.

        `avoid` holds lines already written today, so the same day rarely
        repeats itself. If every try collides we keep the last one anyway.
        """
        category, text = "", ""
        for _ in range(10):
            category = self._rng.choice(sorted(self._categories))
            template = self._rng.choice(self._categories[category])
            text = template.format_map(_RandomWords(self._words, self._rng))
            text = text[:1].upper() + text[1:]
            if not any(text in line for line in avoid):
                break
        return Note(category, text, when)


class _RandomWords(dict):
    """Hands out a random word each time a template asks for a placeholder."""

    def __init__(self, words: dict[str, tuple[str, ...]], rng: random.Random) -> None:
        super().__init__()
        self._words, self._rng = words, rng

    def __missing__(self, key: str) -> str:
        if key not in self._words or not self._words[key]:
            raise KeyError(f"template uses {{{key}}} but there is no word list for it")
        return self._rng.choice(self._words[key])


class NoteBook:
    """The Markdown file the notes live in. Notes are grouped under one heading per day."""

    HEADER = "# Daily Notes\n\nRandom notes, written by a bot, five times a day. No AI, just chaos.\n"

    def __init__(self, path: Path) -> None:
        self.path = path

    def entries_on(self, day: date) -> list[str]:
        """Note lines already written under `day`'s heading (only if it's the latest day)."""
        heading, entries = self._last_section(self._read())
        return entries if heading == self._heading(day) else []

    def append(self, note: Note) -> None:
        content = self._read()
        parts: list[str] = []
        if not content.strip():
            parts.append(self.HEADER)
        elif not content.endswith("\n"):
            parts.append("\n")
        heading = self._heading(note.written_at.date())
        if self._last_section(content)[0] != heading:
            parts.append(f"\n{heading}\n\n")
        parts.append(note.to_markdown() + "\n")
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write("".join(parts))

    def _read(self) -> str:
        return self.path.read_text(encoding="utf-8") if self.path.exists() else ""

    @staticmethod
    def _heading(day: date) -> str:
        return f"## {day:%Y-%m-%d}"

    @staticmethod
    def _last_section(content: str) -> tuple[str | None, list[str]]:
        """The last '## ' heading in the file and the bullet lines under it."""
        heading, entries = None, []
        for line in content.splitlines():
            if line.startswith("## "):
                heading, entries = line.strip(), []
            elif heading and line.startswith("- "):
                entries.append(line)
        return heading, entries


class NoteBot:
    """Ties the generator and the notebook together: one call, one new note."""

    def __init__(self, notebook: NoteBook, generator: NoteGenerator) -> None:
        self.notebook = notebook
        self.generator = generator

    def write_one(self, now: datetime) -> Note:
        note = self.generator.generate(now, avoid=self.notebook.entries_on(now.date()))
        self.notebook.append(note)
        return note

    @classmethod
    def main(cls, argv: list[str] | None = None) -> int:
        parser = argparse.ArgumentParser(description="Append one random note to a Markdown file.")
        parser.add_argument("--file", type=Path, default=Path("NOTES.md"), help="notes file (default: NOTES.md)")
        args = parser.parse_args(argv)
        try:
            note = cls(NoteBook(args.file), NoteGenerator()).write_one(datetime.now())
        except (OSError, UnicodeError) as error:
            print(f"notebot: could not write to {args.file}: {error}", file=sys.stderr)
            return 1
        print(note.to_markdown())
        return 0


if __name__ == "__main__":
    sys.exit(NoteBot.main())
