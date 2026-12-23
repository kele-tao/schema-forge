"""Tests for the shared terminal theme: bars, padding and colour decisions."""

from __future__ import annotations

import pytest

from schema_forge.style import (
    GREEN,
    MUTED,
    RED,
    YELLOW,
    Style,
    fit,
    pad,
    plural,
    use_color,
    visible_len,
)


def test_visible_len_ignores_ansi_escapes() -> None:
    style = Style(True)
    painted = style.bad("boom")
    assert len(painted) > len("boom")
    assert visible_len(painted) == 4


def test_pad_aligns_on_printed_width() -> None:
    style = Style(True)
    padded = pad(style.ok("ok"), 6)
    assert visible_len(padded) == 6
    assert padded.startswith(style.ok("ok"))
    right = pad("7", 4, "right")
    assert right == "   7"


def test_fit_marks_the_cut() -> None:
    assert fit("customer_name", 8) == "custome~"
    assert fit("email", 12) == "email"


def test_bar_endpoints_are_full_or_empty() -> None:
    plain = Style(False)
    assert plain.bar(0.0, 6) == "\u2591" * 6
    assert plain.bar(1.0, 6) == "\u2588" * 6
    assert plain.bar(0.5, 6) == "\u2588" * 3 + "\u2591" * 3


def test_bar_uses_a_partial_cell_for_fractions() -> None:
    plain = Style(False)
    bar = plain.bar(0.93, 6)
    assert len(bar) == 6
    assert bar[:5] == "\u2588" * 5
    assert bar[5] == "\u258b"


def test_bar_clamps_out_of_range_ratios() -> None:
    plain = Style(False)
    assert plain.bar(-1.0, 4) == "\u2591" * 4
    assert plain.bar(3.0, 4) == "\u2588" * 4


def test_style_can_be_switched_off() -> None:
    plain = Style(False)
    assert plain.bad("x") == "x"
    assert plain.kind("enum") == "enum"
    assert "\x1b[" not in plain.bar(0.8, 6, RED)


def test_colour_follows_confidence_and_type_family() -> None:
    style = Style(True)
    assert style.color_for(0.95) == GREEN
    assert style.color_for(0.80) == YELLOW
    assert style.color_for(0.60) == RED
    assert style.paint("text", MUTED) == "\x1b[90mtext\x1b[0m"
    assert style.kind("text") != style.kind("enum")


def test_section_and_rule_render_markers() -> None:
    style = Style(False)
    assert style.section("PII findings", "note") == "\u258d PII findings  note"
    assert style.rule(4) == "\u2500" * 4


def test_use_color_honours_env_and_explicit_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.setenv("NO_COLOR", "1")
    assert use_color(None) is False
    assert use_color(True) is True
    monkeypatch.delenv("NO_COLOR")
    monkeypatch.setenv("FORCE_COLOR", "1")
    assert use_color(None) is True


def test_plural() -> None:
    assert plural(1, "violation") == "violation"
    assert plural(3, "violation") == "violations"
