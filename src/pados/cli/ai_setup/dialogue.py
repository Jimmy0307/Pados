# SPDX-License-Identifier: AGPL-3.0-only
"""Numbered questions at the terminal. A choice is one typed line; an agreement goes through ``person.confirmed``.

Names of models, projects and services come from strangers. This module is the only one of the setup that writes to the
screen, and every value and option passes ``printable`` here, so a name cannot move the cursor or begin a line of its own."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

import typer

from pados.cli.ai_setup.texts import TEXTS
from pados.extensions.terminal import printable
from pados.identity.person import NotConfirmed, answered, confirmed

Language = Literal["zh-TW", "en"]
YES = "yes"
ALSO_YES: Mapping[Language, tuple[str, ...]] = {"zh-TW": ("同意",), "en": ()}
PAGE = 15
MAX_WRONG = 5  # an input that ended gives empty lines or nonsense for ever


class LeftSetup(Exception):
    """The person chose to leave."""


@dataclass(frozen=True)
class Dialogue:
    language: Language = "zh-TW"

    def text(self, key: str, **values: object) -> str:
        return TEXTS[key][0 if self.language == "zh-TW" else 1].format(
            **{name: printable(str(value)) for name, value in values.items()})

    def say(self, key: str, **values: object) -> None:
        typer.echo(self.text(key, **values))

    def lines(self, key: str, items: Sequence[str]) -> None:
        self.say(key)
        for item in items:
            typer.echo(f"  {printable(item)}")

    def own(self, text: str) -> None:
        """A text of PADOS itself that stands elsewhere."""
        typer.echo(text)

    def names(self, values: Sequence[str]) -> str:
        return ("、" if self.language == "zh-TW" else ", ").join(values)

    def line(self, key: str) -> str:
        """One typed line. An empty one leaves."""
        if not (typed := answered(self.text(key))):
            raise LeftSetup
        return typed

    def agree(self, key: str, **values: object) -> bool:
        """Only the whole typed word agrees; Enter and everything else is No."""
        self.say(key, **values)
        try:
            confirmed(self.text("agree"), YES, *ALSO_YES[self.language])
            return True
        except NotConfirmed as exc:
            if exc.code != "CONFIRMATION_MISMATCH":
                raise
            return False

    def _show(self, title: str, options: Sequence[str]) -> None:
        typer.echo("\n" + self.text(title))
        for number, option in enumerate(options, start=1):
            typer.echo(f"  {number}. {printable(option)}")

    def choose(self, title: str, options: Sequence[str]) -> int:
        """The index of the chosen option."""
        self._show(title, options)
        return self._numbers("choose", len(options), several=False)[0]

    def choose_some(self, title: str, options: Sequence[str]) -> tuple[int, ...]:
        self._show(title, options)
        return self._numbers("choose.some", len(options), several=True)

    def _numbers(self, prompt: str, count: int, *, several: bool) -> tuple[int, ...]:
        for _ in range(MAX_WRONG):
            found = numbers_in(self.line(prompt), count)
            if found and (several or len(found) == 1):
                return found
            self.say("choose.wrong")
        raise LeftSetup

    def find(self, title: str, options: Sequence[str]) -> int:
        """One of many options, shown in parts; a typed word shows only the options that have it."""
        shown, start, wrong = list(range(len(options))), 0, 0
        while wrong < MAX_WRONG:
            part = shown[start:start + PAGE]
            left = len(shown) - start - len(part)
            self._show(title, [*(options[at] for at in part), *([self.text("choose.more", left=left)] if left else [])])
            typed = self.line("choose.find")
            if not typed.isdecimal():
                found = [at for at, option in enumerate(options) if typed.casefold() in option.casefold()]
                shown, start = found or list(range(len(options))), 0
                if not found:
                    self.say("choose.none", part=typed)
                    wrong += 1
            elif (chosen := numbers_in(typed, len(part) + bool(left))) and chosen[0] < len(part):
                return part[chosen[0]]
            elif chosen:
                start += PAGE
            else:
                self.say("choose.wrong")
                wrong += 1
        raise LeftSetup


def plain_name(name: str) -> bool:
    """Whether a model's name is one word of visible characters. No other name is offered: it could look like something else."""
    return bool(name) and printable(name) == name and not any(ch.isspace() for ch in name)


def numbers_in(typed: str, count: int) -> tuple[int, ...]:
    """The chosen indexes, empty when something else was typed. A zero leaves."""
    words = typed.replace(",", " ").replace("，", " ").replace("、", " ").split()
    if not all(word.isdecimal() and len(word) < 6 for word in words):
        return ()
    chosen = tuple(dict.fromkeys(int(word) for word in words))
    if 0 in chosen:
        raise LeftSetup
    return tuple(number - 1 for number in chosen) if all(number <= count for number in chosen) else ()
