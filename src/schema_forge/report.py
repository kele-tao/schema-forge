"""Human-facing renderers: the infer table, explain report and Markdown contract.

Every renderer takes plain data and returns a string; colour is the only
presentation state and it is decided in one place (``style.Style``).
"""

from __future__ import annotations

import json
from typing import Any

from schema_forge.diff import DiffResult
from schema_forge.infer import InferenceResult
from schema_forge.style import (
    KIND_CODES,
    MUTED,
    RED,
    RULE_WIDTH,
    Style,
    fit,
    pad,
    plural,
    use_color,
)
from schema_forge.types import GENERATOR, Column, Contract
from schema_forge.validate import Report, Violation

__all__ = [
    "Style",
    "as_json",
    "confidence_style",
    "confidence_text",
    "render_contract_markdown",
    "render_diff_summary",
    "render_explain",
    "render_explain_payload",
    "render_infer",
    "render_validate",
    "stats_text",
    "use_color",
]


def confidence_text(confidence: float) -> str:
    """Return the two-decimal confidence label."""
    return f"{confidence:.2f}"


def confidence_style(style: Style, confidence: float) -> str:
    """Colour the confidence label by how trustworthy it is."""
    return style.paint(confidence_text(confidence), style.color_for(confidence))


def stats_text(column: Column) -> str:
    """Return the short stats column shown in the infer table."""
    stats = column.stats
    kind = column.kind
    if kind in ("int", "float") and "min" in stats:
        return "min {}  max {}  mean {}".format(stats["min"], stats["max"], stats["mean"])
    if kind == "date" and column.formats:
        return "formats " + ", ".join(column.formats)
    if kind == "enum":
        return str(len(column.enum_values)) + " values"
    if kind == "categorical":
        return str(column.distinct) + " values, max len " + str(stats.get("max_length"))
    if kind == "text" and column.pattern:
        return "pattern " + column.pattern
    if stats.get("min_length") == stats.get("max_length"):
        return "len " + str(stats.get("max_length"))
    return "len {}-{}".format(stats.get("min_length"), stats.get("max_length"))


def _title(style: Style, command: str, subject: str = "") -> str:
    """Render the banner every subcommand opens with."""
    head = style.accent("\u258d ") + style.bold(command)
    if subject:
        head += style.dim("  \u00b7  ") + style.bold(subject)
    return head


def _meta(style: Style, parts: list[str]) -> str:
    """Render the muted breadcrumb line under the title."""
    return "  " + style.dim("  \u00b7  ".join(parts))


def _section(style: Style, title: str, note: str = "") -> list[str]:
    """Return a blank line, a section heading and a muted rule under it."""
    return ["", "  " + style.section(title, note), "  " + style.rule(RULE_WIDTH)]


def _attention(style: Style, contract: Contract) -> str:
    """One line that counts everything the sections below will detail."""
    pii_columns = [column for column in contract.columns if column.pii]
    typo_count = sum(len(column.enum_typos) for column in contract.columns)
    mixed_dates = [
        column for column in contract.columns if column.formats and len(column.formats) > 1
    ]
    chips: list[str] = []
    if pii_columns:
        chips.append(
            style.bad("%d PII %s" % (len(pii_columns), plural(len(pii_columns), "column")))
        )
    if typo_count:
        chips.append(style.warn("%d enum %s" % (typo_count, plural(typo_count, "typo"))))
    if mixed_dates:
        chips.append(
            style.warn(
                "%d mixed-format date %s" % (len(mixed_dates), plural(len(mixed_dates), "column"))
            )
        )
    if contract.warnings:
        chips.append(
            style.warn(
                "%d %s" % (len(contract.warnings), plural(len(contract.warnings), "warning"))
            )
        )
    label = pad(style.dim("attention"), 11)
    if not chips:
        return "  " + label + style.ok("nothing flagged")
    return "  " + label + style.dim(" \u00b7 ").join(chips)


def _infer_table(style: Style, columns: list[Column]) -> list[str]:
    """Render the column table: aligned, colour-coded, with confidence bars."""
    index_width = 3
    name_width = min(26, max(9, max(len(column.name) for column in columns)))
    type_width = 12
    conf_width = 4
    bar_width = 6
    nulls_width = 6
    distinct_width = 9
    stats_width = min(56, max(len(stats_text(column)) for column in columns))
    gap = "  "
    header = gap.join(
        [
            pad(style.dim("#"), index_width, "right"),
            pad(style.dim("column"), name_width),
            pad(style.dim("type"), type_width),
            pad(style.dim("conf"), conf_width, "right"),
            pad(style.dim(""), bar_width),
            pad(style.dim("nulls"), nulls_width, "right"),
            pad(style.dim("distinct"), distinct_width, "right"),
            style.dim("stats"),
        ]
    )
    widths = [
        index_width,
        name_width,
        type_width,
        conf_width,
        bar_width,
        nulls_width,
        distinct_width,
        stats_width,
    ]
    lines = ["  " + header, "  " + gap.join(style.dim("\u2500" * width) for width in widths)]
    for index, column in enumerate(columns, start=1):
        kind_cell = style.kind(column.kind)
        if column.pii:
            kind_cell += style.bad("*")
        raw_nulls = "%.1f%%" % (column.null_ratio * 100)
        nulls_cell = style.warn(raw_nulls) if column.nulls else style.dim(raw_nulls)
        distinct = str(column.distinct) + ("+" if column.distinct_capped else "")
        cells = [
            pad(style.dim(str(index)), index_width, "right"),
            pad(fit(column.name, name_width), name_width),
            pad(kind_cell, type_width),
            pad(confidence_style(style, column.confidence), conf_width, "right"),
            pad(
                style.bar(column.confidence, bar_width, style.color_for(column.confidence)),
                bar_width,
            ),
            pad(nulls_cell, nulls_width, "right"),
            pad(style.dim(distinct), distinct_width, "right"),
            style.dim(stats_text(column)),
        ]
        lines.append("  " + gap.join(cells))
    lines.append("  " + style.dim("* = PII detected, see the masking advice below"))
    return lines


def render_infer(result: InferenceResult, color: bool = True) -> str:
    """Render the inference summary table shown by 'schema-forge infer'."""
    style = Style(color)
    contract = result.contract
    columns = contract.columns
    lines: list[str] = []
    lines.append(_title(style, "schema-forge infer", contract.title))
    lines.append(
        _meta(
            style,
            [
                contract.fmt,
                "%d rows" % contract.rows,
                "%d columns" % len(columns),
                "from " + contract.source,
            ],
        )
    )
    lines.append("")
    lines.append(_attention(style, contract))
    lines.append("")
    lines.extend(_infer_table(style, columns))

    pii_columns = [column for column in columns if column.pii]
    if pii_columns:
        lines.extend(_section(style, "PII findings", "mask before this data leaves your system"))
        lines.append(
            "  "
            + pad(style.dim("column"), 18)
            + pad(style.dim("kind"), 8)
            + pad(style.dim("match"), 6, "right")
            + "  "
            + pad(style.dim("masked example"), 26)
            + style.dim("advice")
        )
        for column in pii_columns:
            pii = column.pii
            if pii is None:
                continue
            lines.append(
                "  "
                + pad(style.accent(column.name), 18)
                + pad(style.bold(pii.kind), 8)
                + pad(style.bad("%3.0f%%" % (pii.ratio * 100)), 6, "right")
                + "  "
                + pad(style.warn(pii.mask_example), 26)
                + style.dim(pii.advice)
            )

    typo_columns = [column for column in columns if column.enum_typos]
    if typo_columns:
        lines.extend(_section(style, "enum variants to clean up"))
        width = max(12, max(len(column.name) for column in typo_columns) + 2)
        for column in typo_columns:
            for variant, intended in column.enum_typos.items():
                lines.append(
                    "  "
                    + pad(style.accent(column.name), width)
                    + style.bold(repr(variant))
                    + style.dim(" looks like ")
                    + style.ok(repr(intended))
                    + style.dim("  (fix the producer, then re-infer)")
                )

    date_notes = [column for column in columns if column.formats and len(column.formats) > 1]
    if date_notes:
        lines.extend(_section(style, "date formats", "most common first; pin one downstream"))
        width = max(12, max(len(column.name) for column in date_notes) + 2)
        for column in date_notes:
            lines.append("  " + pad(style.accent(column.name), width) + ", ".join(column.formats))

    if contract.warnings:
        lines.extend(_section(style, "warnings"))
        for warning in contract.warnings:
            lines.append("  " + style.warn("! ") + warning)

    lines.append("")
    lines.append("  " + style.rule(RULE_WIDTH))
    lines.append(
        "  "
        + pad(style.dim("contract hash"), 15)
        + style.bold("sha256:" + contract.contract_hash()[:16])
    )
    lines.append(
        "  "
        + pad(style.dim("pin it"), 15)
        + style.dim("infer --lock schema.lock.json; drift then fails validate --lock")
    )
    lines.append(
        "  "
        + pad(style.dim("next"), 15)
        + "schema-forge validate "
        + contract.source
        + " --schema "
        + contract.title
        + ".schema.json"
    )
    return "\n".join(lines)


def _explain_view(column: Column, total_rows: int) -> dict[str, Any]:
    """Normalise a live Column into the plain view the explain renderer reads."""
    return {
        "name": column.name,
        "kind": column.kind,
        "confidence": column.confidence,
        "probed_rows": column.sample_size,
        "values": column.seen - column.nulls,
        "nulls": column.nulls,
        "null_ratio": column.null_ratio,
        "distinct": column.distinct,
        "distinct_capped": column.distinct_capped,
        "parts": dict(column.confidence_parts),
        "candidates": [
            (candidate.kind, candidate.score, candidate.matched, column.sample_size)
            for candidate in column.candidates
        ],
        "evidence": [
            (row.location, column.display_value(row.value), ", ".join(row.matched))
            for row in column.evidence
        ],
        "formats": list(column.formats),
        "enum_values": list(column.enum_values),
        "pii": (column.pii.kind, column.pii.ratio, column.pii.mask_example) if column.pii else None,
        "notes": list(column.notes),
        "stats": dict(column.stats),
        "total_rows": total_rows,
    }


def _explain_view_from_payload(payload: dict[str, Any], name: str) -> dict[str, Any]:
    """Normalise the x-schema-forge evidence block into the same view."""
    seen = int(payload.get("seen_rows") or 0)
    null_ratio = float(payload.get("null_ratio") or 0.0)
    nulls = int(round(null_ratio * seen))
    sample_size = int(payload.get("sample_size") or 0)
    candidates = [
        (
            str(item.get("kind") or ""),
            float(item.get("score") or 0.0),
            int(item.get("matched") or 0),
            sample_size,
        )
        for item in payload.get("candidates") or []
    ]
    evidence = [
        (
            str(row.get("location") or ""),
            str(row.get("value") or ""),
            ", ".join(row.get("matched") or []),
        )
        for row in payload.get("evidence") or []
    ]
    pii = payload.get("pii")
    return {
        "name": name,
        "kind": str(payload.get("type") or "text"),
        "confidence": float(payload.get("confidence") or 0.0),
        "probed_rows": sample_size,
        "values": seen - nulls,
        "nulls": nulls,
        "null_ratio": null_ratio,
        "distinct": int(payload.get("distinct") or 0),
        "distinct_capped": bool(payload.get("distinct_capped")),
        "parts": {
            str(key): float(value) for key, value in (payload.get("confidence_parts") or {}).items()
        },
        "candidates": candidates,
        "evidence": evidence,
        "formats": list(payload.get("formats") or []),
        "enum_values": list(payload.get("enum") or []),
        "pii": (
            (
                str(pii.get("kind")),
                float(pii.get("match_ratio") or 0.0),
                str(pii.get("mask_example") or ""),
            )
            if isinstance(pii, dict)
            else None
        ),
        "notes": list(payload.get("notes") or []),
        "stats": dict(payload.get("stats") or {}),
        "total_rows": seen,
    }


def _render_explain_view(style: Style, view: dict[str, Any]) -> str:
    """Render one column's evidence report from the normalised view."""
    confidence = float(view["confidence"])
    lines: list[str] = []
    lines.append(_title(style, "schema-forge explain", view["name"]))
    lines.append(
        "  column "
        + style.bold(repr(view["name"]))
        + style.dim(" -> ")
        + style.kind(view["kind"])
        + style.dim("   confidence ")
        + confidence_style(style, confidence)
        + " "
        + style.bar(confidence, 8, style.color_for(confidence))
    )
    lines.append(
        _meta(
            style,
            [
                "%d rows probed" % view["probed_rows"],
                "%d values" % view["values"],
                "%d empty (%.1f%%)" % (view["nulls"], view["null_ratio"] * 100),
                "%d distinct%s" % (view["distinct"], "+" if view["distinct_capped"] else ""),
            ],
        )
    )
    lines.append("")
    lines.append("  " + style.section("confidence is the product of four factors:"))
    lines.append("  " + style.rule(RULE_WIDTH))
    factors = [
        ("fill_rate", "fill rate", "non-empty values / rows seen"),
        ("type_support", "type support", "values matching the chosen type"),
        ("specificity", "specificity", "how specific the chosen type is"),
        ("sample_depth", "sample depth", "how many values backed the call"),
    ]
    for key, label, meaning in factors:
        if key not in view["parts"]:
            continue
        value = float(view["parts"][key])
        lines.append(
            "  "
            + pad(style.accent(label), 15)
            + pad(style.dim(meaning), 36)
            + pad(style.paint("%.3f" % value, style.color_for(value)), 6, "right")
            + "  "
            + style.bar(value, 8, style.color_for(value))
        )

    lines.append("")
    lines.append("  " + style.section("candidates considered on the probe sample:"))
    lines.append("  " + style.rule(RULE_WIDTH))
    if view["candidates"]:
        kind_width = max(12, max(len(item[0]) for item in view["candidates"]))
        for kind, score, matched, total in view["candidates"]:
            lines.append(
                "  "
                + pad(style.kind(kind), kind_width)
                + pad(style.paint("%.3f" % score, style.color_for(score)), 6, "right")
                + "  "
                + pad(style.bar(score, 8, style.color_for(score)), 8)
                + "  "
                + style.dim("%d/%d values" % (matched, total))
            )
    else:
        lines.append("  " + style.dim("no structural candidate matched; the column fell to text"))

    lines.append("")
    lines.append("  " + style.section("evidence rows:"))
    lines.append("  " + style.rule(RULE_WIDTH))
    for location, value, matched in view["evidence"]:
        first_kind = matched.split(",")[0].strip() if matched else ""
        lines.append(
            "  "
            + pad(style.accent(location), 9)
            + pad(style.warn(repr(value)), 46)
            + style.dim("matched ")
            + style.paint(matched or "no structural type", KIND_CODES.get(first_kind, MUTED))
        )

    if view["formats"]:
        lines.extend(_section(style, "date formats that parsed the column, most common first"))
        lines.append("  " + ", ".join(view["formats"]))
    if view["enum_values"]:
        lines.extend(_section(style, "enum values"))
        lines.append("  " + ", ".join(repr(value) for value in view["enum_values"]))
    if view["pii"]:
        kind, ratio, mask = view["pii"]
        lines.append("")
        lines.append(
            "  "
            + style.bad("PII ")
            + kind
            + " in %.0f%% of values" % (ratio * 100)
            + style.dim("   masked example ")
            + style.warn(mask)
        )
    if view["notes"]:
        lines.extend(_section(style, "notes"))
        for note in view["notes"]:
            lines.append("  " + style.warn("- ") + note)
    lines.append("")
    lines.append(
        "  "
        + pad(style.dim("stats"), 16)
        + ", ".join(name + "=" + str(value) for name, value in view["stats"].items())
    )
    lines.append("  " + pad(style.dim("rows in source"), 16) + str(view["total_rows"]))
    return "\n".join(lines)


def render_explain(column: Column, total_rows: int, color: bool = True) -> str:
    """Render the evidence report for one column inferred from a file."""
    return _render_explain_view(Style(color), _explain_view(column, total_rows))


def render_explain_payload(payload: dict[str, Any], name: str, color: bool = True) -> str:
    """Render the evidence baked into a schema, so it works without re-inferring."""
    return _render_explain_view(Style(color), _explain_view_from_payload(payload, name))


def _status_line(
    style: Style,
    label: str,
    status: str,
    detail: str,
    ok_statuses: tuple[str, ...],
) -> str:
    """Render one 'lock' / 'baseline' status row with a coloured verdict word."""
    word = style.ok(status) if status in ok_statuses else style.bad(status)
    return "  " + pad(style.dim(label), 10) + word + "   " + detail


def _violation_line(style: Style, violation: Violation) -> str:
    """Render one violation: locator in cyan, column bold, rule stated plainly."""
    head = style.bad("\u2717") + " " + style.accent(violation.location)
    if violation.column:
        head += style.dim(", column ") + style.bold(violation.column)
    return head + style.dim(": ") + violation.message


def _breakdown_table(style: Style, report: Report, limit: int = 8) -> list[str]:
    """Render where the violations cluster: one row per failing column."""
    rows = report.by_column()
    total = report.violation_count or 1
    width = min(20, max(8, max(len(column) for column, _count, _rule in rows)))
    lines = [
        "  "
        + style.section("where they fail", "share of all %d violations" % report.violation_count),
        "  " + style.rule(RULE_WIDTH),
        "  "
        + pad(style.dim("column"), width + 2)
        + pad(style.dim("count"), 7, "right")
        + "  "
        + pad(style.dim("share"), 6, "right")
        + "  "
        + " " * 8
        + "  "
        + style.dim("rule"),
    ]
    for column, count, rule in rows[:limit]:
        share = count / total
        lines.append(
            "  "
            + pad(style.accent(fit(column, width)), width + 2)
            + pad(style.bold(str(count)), 7, "right")
            + "  "
            + pad("%.1f%%" % (share * 100), 6, "right")
            + "  "
            + style.bar(share, 8, RED)
            + "  "
            + style.dim(rule)
        )
    hidden = rows[limit:]
    if hidden:
        lines.append(
            "  "
            + style.dim(
                "... %d more column(s) with %d violations"
                % (len(hidden), sum(count for _column, count, _rule in hidden))
            )
        )
    return lines


def render_validate(report: Report, color: bool = True, show_sample: int = 10) -> str:
    """Render the validation report; the last line is the verdict."""
    style = Style(color)
    lines: list[str] = []
    lines.append(_title(style, "schema-forge validate", report.source + " \u2192 " + report.schema))
    lines.append(
        _meta(
            style,
            [
                "%d rows" % report.rows,
                "%d sampled" % report.sampled_rows,
                "%d cells checked" % report.checked_cells,
            ],
        )
    )
    if report.lock_status != "not-checked":
        lines.append(_status_line(style, "lock", report.lock_status, report.lock_detail, ("ok",)))
    if report.baseline_status != "not-checked":
        lines.append(
            _status_line(
                style,
                "baseline",
                report.baseline_status,
                report.baseline_detail,
                ("ok", "written"),
            )
        )
    lines.append("")
    if report.missing_columns:
        lines.append(
            "  " + style.bad("missing required columns  ") + ", ".join(report.missing_columns)
        )
    if report.unknown_columns:
        lines.append("  " + style.bad("unknown columns  ") + ", ".join(report.unknown_columns))

    baseline_active = report.baseline_status in ("ok", "new")
    listed = report.new_violations if baseline_active else report.violations
    listed_total = report.baseline_new if baseline_active else report.violation_count
    if listed:
        lines.append("")
        lines.append(
            "  "
            + style.section(
                "new violations" if baseline_active else "violations",
                "showing %d of %d" % (min(len(listed), show_sample), listed_total),
            )
        )
        lines.append("  " + style.rule(RULE_WIDTH))
        for violation in listed[:show_sample]:
            lines.append("  " + _violation_line(style, violation))
        hidden = len(listed) - show_sample
        if hidden > 0:
            lines.append("  " + style.dim("... %d more suppressed" % hidden))
        if report.truncated:
            lines.append("  " + style.dim("error collection stopped at --max-errors"))
    elif baseline_active:
        lines.append("  " + style.ok("no new violations beyond the baseline"))
    else:
        lines.append("  " + style.ok("no violations"))

    if not baseline_active and report.violation_count:
        lines.append("")
        lines.extend(_breakdown_table(style, report))

    lines.append("")
    lines.append("  " + style.rule(RULE_WIDTH))
    if report.effective_ok:
        if report.baseline_status in ("ok", "new"):
            verdict = "%d rows checked · %d known in the baseline · 0 new" % (
                report.rows,
                report.baseline_known,
            )
        elif report.baseline_status == "written":
            verdict = "%d rows checked · %d %s recorded as the baseline" % (
                report.rows,
                report.violation_count,
                plural(report.violation_count, "violation"),
            )
        else:
            verdict = "%d rows conform to %s" % (report.rows, report.schema)
        lines.append("  " + style.ok("PASS") + "   " + verdict)
    else:
        reasons: list[str] = []
        if report.baseline_status in ("missing", "invalid"):
            reasons.append("baseline " + report.baseline_status)
        elif report.baseline_status == "new":
            reasons.append(
                "%d new %s beyond the %d recorded in the baseline"
                % (
                    report.baseline_new,
                    plural(report.baseline_new, "violation"),
                    report.baseline_known,
                )
            )
        elif report.violation_count:
            reasons.append(
                "%d %s across %d rows"
                % (
                    report.violation_count,
                    plural(report.violation_count, "violation"),
                    report.rows,
                )
            )
        if report.lock_status not in ("not-checked", "ok"):
            reasons.append("lock " + report.lock_status)
        summary = " · ".join(reasons or ["contract check failed"])
        lines.append("  " + style.bad("FAIL") + "   " + summary)
    return "\n".join(lines)


def render_contract_markdown(contract: Contract) -> str:
    """Render the human-readable contract table committed next to the schema."""
    tick = "`"
    lines: list[str] = []
    lines.append("# " + contract.title + " data contract")
    lines.append("")
    lines.append(
        "Inferred by "
        + tick
        + GENERATOR
        + tick
        + " from "
        + tick
        + contract.source
        + tick
        + " (%s, %d rows, %d columns). Regenerate with "
        % (contract.fmt, contract.rows, len(contract.columns))
        + tick
        + "schema-forge infer"
        + tick
        + "; do not edit by hand."
    )
    lines.append("")
    lines.append("Contract hash: " + tick + "sha256:" + contract.contract_hash() + tick)
    lines.append("")
    lines.append("| # | Column | Type | Conf | Nulls | Distinct | Constraints |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for index, column in enumerate(contract.columns, start=1):
        lines.append(
            "| %d | %s%s%s | %s | %.2f | %.1f%% | %s%s | %s |"
            % (
                index,
                tick,
                column.name,
                tick,
                column.kind,
                column.confidence,
                column.null_ratio * 100,
                column.distinct,
                "+" if column.distinct_capped else "",
                column.summary(),
            )
        )
    required = contract.required_names()
    optional = [column.name for column in contract.columns if column.name not in required]
    lines.append("")
    lines.append("## Required columns")
    lines.append("")
    lines.append(
        "Required means present in the header and never empty across all %d sampled rows."
        % contract.rows
    )
    lines.append("")
    lines.append(", ".join(tick + name + tick for name in required) if required else "_none_")
    lines.append("")
    lines.append("## Optional columns")
    lines.append("")
    lines.append(", ".join(tick + name + tick for name in optional) if optional else "_none_")
    notes = [(column.name, note) for column in contract.columns for note in column.notes]
    if notes or contract.warnings:
        lines.append("")
        lines.append("## Notes")
        lines.append("")
        for name, note in notes:
            lines.append("- " + tick + name + tick + ": " + note)
        for warning in contract.warnings:
            lines.append("- " + warning)
    lines.append("")
    lines.append("## Validate")
    lines.append("")
    lines.append(tick * 3 + "bash")
    lines.append(
        "schema-forge validate " + contract.source + " --schema " + contract.title + ".schema.json"
    )
    lines.append(tick * 3)
    return "\n".join(lines)


def render_diff_summary(result: DiffResult) -> str:
    """Compact one-line diff summary used by CI logs."""
    if not result.changes:
        return "no changes"
    return "%d breaking, %d compatible change(s)" % (len(result.breaking), len(result.compatible))


def as_json(payload: Any) -> str:
    """Serialise a JSON-ready payload deterministically."""
    return json.dumps(payload, indent=2, ensure_ascii=False)
