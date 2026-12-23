"""Terminal styling primitives shared by every human-facing renderer.

All ANSI vocabulary lives here: the palette, the confidence bars and the width
helpers. Renderers only compose already-styled strings, so colour can be
switched off in one place and every subcommand reads as one product.
"""

from __future__ import annotations

import os
import re
import sys

RESET = "\x1b[0m"
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

# SGR codes. Standard 16-colour codes only: they render the same in every
# terminal, in CI logs and in the README screenshots.
BOLD = "1"
RED = "31;1"
GREEN = "32;1"
YELLOW = "33"
BLUE = "34"
MAGENTA = "35"
CYAN = "36;1"
MUTED = "90"

# Type families decide the colour of the type column: numeric and temporal
# structure reads cool, identity and dictionary columns read warm, and free text
# stays grey because "we found no structure" deserves no emphasis.
KIND_CODES: dict[str, str] = {
    "int": CYAN,
    "float": CYAN,
    "currency": CYAN,
    "date": BLUE,
    "datetime": BLUE,
    "email": MAGENTA,
    "url": MAGENTA,
    "uuid": MAGENTA,
    "bool": YELLOW,
    "enum": YELLOW,
    "categorical": YELLOW,
    "text": MUTED,
}

# Width of the muted horizontal rules under section headings.
RULE_WIDTH = 72

FILLED_BLOCK = "\u2588"
EMPTY_BLOCK = "\u2591"
# One eighth of a cell per step, so a 6-cell bar resolves 48 levels.
PARTIAL_BLOCKS = " \u258f\u258e\u258d\u258c\u258b\u258a\u2589\u2588"


class Style:
    """Tiny ANSI painter that can be switched off for plain output."""

    def __init__(self, enabled: bool) -> None:
        self.enabled = enabled

    def paint(self, text: str, code: str) -> str:
        """Wrap text in an ANSI escape when colour is enabled."""
        if not self.enabled or not text:
            return text
        return "\x1b[" + code + "m" + text + RESET

    def bold(self, text: str) -> str:
        """Bold text."""
        return self.paint(text, BOLD)

    def dim(self, text: str) -> str:
        """Low-contrast grey text for labels, units and hints."""
        return self.paint(text, MUTED)

    def ok(self, text: str) -> str:
        """Green text for a passing check."""
        return self.paint(text, GREEN)

    def warn(self, text: str) -> str:
        """Yellow text for something a human should look at."""
        return self.paint(text, YELLOW)

    def bad(self, text: str) -> str:
        """Bold red text for failures and breaking changes."""
        return self.paint(text, RED)

    def accent(self, text: str) -> str:
        """Cyan text for headings, locators and column names."""
        return self.paint(text, CYAN)

    def kind(self, name: str) -> str:
        """Colour a column type by its family."""
        return self.paint(name, KIND_CODES.get(name, MUTED))

    def bar(self, ratio: float, width: int = 6, code: str | None = None) -> str:
        """Draw a filled/empty bar for a 0..1 ratio (six cells by default)."""
        clamped = min(1.0, max(0.0, ratio))
        eighths = int(round(clamped * width * 8))
        full, rest = divmod(eighths, 8)
        if full >= width:
            full, rest = width, 0
        head = FILLED_BLOCK * full + (PARTIAL_BLOCKS[rest] if rest else "")
        tail = EMPTY_BLOCK * (width - len(head))
        if code:
            return self.paint(head, code) + self.paint(tail, MUTED)
        return head + tail

    def color_for(self, confidence: float) -> str:
        """Return the SGR code for a confidence value."""
        if confidence >= 0.9:
            return GREEN
        if confidence >= 0.7:
            return YELLOW
        return RED

    def section(self, title: str, note: str = "") -> str:
        """Render a section heading: a cyan marker, a bold title, a muted note."""
        line = self.accent("\u258d ") + self.bold(title)
        if note:
            line += "  " + self.dim(note)
        return line

    def rule(self, width: int) -> str:
        """Return a muted horizontal rule of *width* characters."""
        return self.dim("\u2500" * max(1, width))


def use_color(explicit: bool | None) -> bool:
    """Decide whether to emit ANSI colour, honouring NO_COLOR and FORCE_COLOR."""
    if explicit is not None:
        return explicit
    if "NO_COLOR" in os.environ:
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    try:
        return sys.stdout.isatty()
    except (AttributeError, ValueError):
        return False


def visible_len(text: str) -> int:
    """Return the printed width of *text*, ignoring ANSI escapes."""
    return len(ANSI_RE.sub("", text))


def pad(text: str, width: int, align: str = "left") -> str:
    """Pad *text* to *width* printed characters; ANSI escapes do not count."""
    gap = max(0, width - visible_len(text))
    if align == "right":
        return " " * gap + text
    return text + " " * gap


def fit(text: str, width: int) -> str:
    """Shorten plain *text* to *width* characters, marking the cut with '~'."""
    if len(text) <= width:
        return text
    return text[: width - 1] + "~"


def plural(count: int, word: str, suffix: str = "s") -> str:
    """Return 'word' or 'words' for *count*."""
    return word if count == 1 else word + suffix
