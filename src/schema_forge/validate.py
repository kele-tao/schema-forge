"""Row-level validation of data files against a JSON Schema contract.

The validator understands the JSON Schema subset schema-forge emits:
object/properties/required/additionalProperties, type, enum, format and
pattern. It is intentionally small: a contract should be readable by a human,
and a validator that quietly accepts keywords it does not implement is worse
than one that rejects them.
"""

from __future__ import annotations

import json
import pathlib
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from schema_forge import detect, reader
from schema_forge.types import GENERATOR, hash_enforcement

KNOWN_FORMATS = {"date", "date-time", "email", "uri", "uuid"}

TYPE_CHECKS = {
    "integer": detect.is_int,
    "number": lambda value: detect.is_float(value) or detect.is_int(value),
}


class SchemaError(Exception):
    """Raised when a schema file is missing, malformed or unsupported."""


@dataclass(slots=True)
class SchemaSpec:
    """The subset of a JSON Schema document that validation enforces."""

    title: str
    properties: dict[str, dict[str, Any]]
    required: list[str]
    additional_properties: bool
    contract_hash: str | None = None
    source: str = ""

    def to_enforcement(self) -> dict[str, Any]:
        """Return the canonical enforcement projection for drift comparison."""
        properties: dict[str, Any] = {}
        for name, spec in self.properties.items():
            entry: dict[str, Any] = {}
            for key in ("type", "format", "pattern", "enum"):
                if key in spec:
                    entry[key] = sorted(spec[key]) if key == "enum" else spec[key]
            properties[name] = entry
        return {
            "additionalProperties": self.additional_properties,
            "properties": properties,
            "required": sorted(self.required),
        }

    def computed_hash(self) -> str:
        """Return the SHA-256 of this schema's enforced projection."""
        return hash_enforcement(self.to_enforcement())


def load_schema(path: pathlib.Path) -> SchemaSpec:
    """Load and sanity-check a JSON Schema document from path."""
    if not path.exists():
        raise SchemaError(str(path) + ": no such schema file")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SchemaError(str(path) + ": invalid JSON (" + exc.msg + ")") from exc
    except OSError as exc:
        raise SchemaError(str(path) + ": cannot read schema (" + str(exc.strerror) + ")") from exc
    if not isinstance(payload, dict):
        raise SchemaError(str(path) + ": expected a JSON object at the top level")
    properties = payload.get("properties")
    if not isinstance(properties, dict) or not properties:
        raise SchemaError(str(path) + ": no properties object; is this a schema-forge schema?")
    for name, spec in properties.items():
        if not isinstance(spec, dict):
            raise SchemaError(str(path) + ": property " + repr(name) + " is not an object")
        json_type = spec.get("type")
        if json_type not in {"string", "integer", "number", "boolean", "object", "array", "null"}:
            raise SchemaError(
                str(path) + ": property " + repr(name) + " has unsupported type " + repr(json_type)
            )
        fmt = spec.get("format")
        if fmt is not None and fmt not in KNOWN_FORMATS:
            raise SchemaError(
                str(path) + ": property " + repr(name) + " uses unsupported format " + repr(fmt)
            )
        pattern = spec.get("pattern")
        if pattern is not None:
            try:
                re.compile(pattern)
            except (re.error, TypeError) as exc:
                raise SchemaError(
                    str(path) + ": property " + repr(name) + " has an invalid pattern: " + str(exc)
                ) from exc
    required = payload.get("required") or []
    if not isinstance(required, list):
        raise SchemaError(str(path) + ": required must be a list of property names")
    unknown_required = [name for name in required if name not in properties]
    if unknown_required:
        raise SchemaError(
            str(path)
            + ": required names columns that are not in properties: "
            + ", ".join(map(str, unknown_required))
        )
    x_schema_forge = payload.get("x-schema-forge") or {}
    if not isinstance(x_schema_forge, dict):
        x_schema_forge = {}
    return SchemaSpec(
        title=str(payload.get("title") or path.stem),
        properties={str(name): dict(spec) for name, spec in properties.items()},
        required=[str(name) for name in required],
        additional_properties=bool(payload.get("additionalProperties", True)),
        contract_hash=x_schema_forge.get("contract_hash"),
        source=path.name,
    )


@dataclass(slots=True)
class Violation:
    """One row-level contract violation with a precise locator.

    ``code`` is the machine-readable rule the cell broke (``type``, ``enum``,
    ``pattern``, ``format``, ``required-empty``, ``required-missing`` or
    ``unknown-column``); baselines and the by-column breakdown are keyed on it.
    """

    location: str
    column: str
    message: str
    value: str = ""
    code: str = ""

    def render(self) -> str:
        """Return the one-line CLI rendering of this violation."""
        if self.column:
            return self.location + ", column " + self.column + ": " + self.message
        return self.location + ": " + self.message

    def to_json(self) -> dict[str, Any]:
        """Return a JSON-ready representation."""
        return {
            "location": self.location,
            "column": self.column,
            "code": self.code,
            "message": self.message,
            "value": self.value,
        }


def _type_ok(json_type: str, text: str) -> bool:
    check = TYPE_CHECKS.get(json_type)
    if check is not None:
        return check(text)
    if json_type == "boolean":
        return detect.is_bool(text)
    return True


def _format_ok(fmt: str, text: str) -> bool:
    if fmt == "date":
        return detect.is_date(text)
    if fmt == "date-time":
        return detect.is_datetime(text) or detect.is_date(text)
    if fmt == "email":
        return detect.is_email(text)
    if fmt == "uri":
        return detect.is_url(text)
    if fmt == "uuid":
        return detect.is_uuid(text)
    return True


def check_cell(column: str, spec: dict[str, Any], text: str) -> tuple[str, str] | None:
    """Return (rule code, message) for the first broken rule, or None when clean."""
    json_type = spec.get("type")
    if isinstance(json_type, str) and not _type_ok(json_type, text):
        return "type", "expected " + json_type + ", got " + repr(text)
    enum = spec.get("enum")
    if isinstance(enum, list) and enum and text not in [str(item) for item in enum]:
        shown = ", ".join(repr(str(item)) for item in enum[:6])
        more = "" if len(enum) <= 6 else " (+" + str(len(enum) - 6) + " more)"
        return "enum", "value " + repr(text) + " is not one of " + shown + more
    pattern = spec.get("pattern")
    if isinstance(pattern, str):
        compiled = re.compile(pattern)
        if compiled.fullmatch(text) is None:
            return "pattern", "expected pattern " + pattern + ", got " + repr(text)
    fmt = spec.get("format")
    if isinstance(fmt, str) and not _format_ok(fmt, text):
        return "format", "expected format " + fmt + ", got " + repr(text)
    return None


def check_value(column: str, spec: dict[str, Any], text: str) -> str | None:
    """Return the first violation message for text, or None when it conforms."""
    found = check_cell(column, spec, text)
    return None if found is None else found[1]


@dataclass(slots=True)
class Report:
    """The outcome of validating one file against one schema."""

    schema: str
    source: str
    rows: int
    checked_cells: int
    violations: list[Violation] = field(default_factory=list)
    violation_count: int = 0
    missing_columns: list[str] = field(default_factory=list)
    unknown_columns: list[str] = field(default_factory=list)
    truncated: bool = False
    sampled_rows: int = 0
    lock_status: str = "not-checked"
    lock_detail: str = ""
    lock_verified: bool = False
    # Every violation counts towards rule_counts, including the ones that do not
    # fit into the display sample, so a baseline can be recorded truthfully.
    rule_counts: dict[tuple[str, str], int] = field(default_factory=dict)
    baseline_status: str = "not-checked"
    baseline_detail: str = ""
    baseline_known: int = 0
    baseline_new: int = 0
    baseline_stale: bool = False
    baseline_written: str = ""
    new_violations: list[Violation] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        """True when no violations and no structural problems were found."""
        return not self.violation_count and not self.missing_columns and not self.unknown_columns

    @property
    def effective_ok(self) -> bool:
        """Verdict including lock and baseline: True when the run should exit 0.

        This is the single place deciding PASS/FAIL, so the rendered verdict and
        the process exit code can never disagree.
        """
        if self.lock_status not in ("not-checked", "ok"):
            return False
        if self.baseline_status == "written":
            return True
        if self.baseline_status in ("ok", "new"):
            return self.baseline_new == 0
        if self.baseline_status in ("missing", "invalid"):
            return False
        return self.ok

    def add_violation(
        self,
        violation: Violation,
        limit: int | None = None,
        front: bool = False,
    ) -> None:
        """Count a violation and keep it for display while there is room."""
        self.violation_count += 1
        key = (violation.column, violation.code)
        self.rule_counts[key] = self.rule_counts.get(key, 0) + 1
        if limit is not None and len(self.violations) >= limit:
            self.truncated = True
            return
        if front:
            self.violations.insert(0, violation)
        else:
            self.violations.append(violation)

    def by_column(self) -> list[tuple[str, int, str]]:
        """Return (column, count, dominant rule) for every failing column, worst first."""
        totals: dict[str, int] = {}
        rules: dict[str, dict[str, int]] = {}
        for (column, code), count in self.rule_counts.items():
            totals[column] = totals.get(column, 0) + count
            bucket = rules.setdefault(column, {})
            bucket[code] = bucket.get(code, 0) + count
        ordered = sorted(totals.items(), key=lambda item: (-item[1], item[0]))
        return [
            (column, count, sorted(rules[column].items(), key=lambda kv: (-kv[1], kv[0]))[0][0])
            for column, count in ordered
        ]

    def by_code(self) -> dict[str, int]:
        """Return the number of violations per rule, biggest first."""
        totals: dict[str, int] = {}
        for (_column, code), count in self.rule_counts.items():
            totals[code] = totals.get(code, 0) + count
        return dict(sorted(totals.items(), key=lambda item: (-item[1], item[0])))

    def to_json(self) -> dict[str, Any]:
        """Return a JSON-ready representation used by --json."""
        return {
            "schema": self.schema,
            "source": self.source,
            "ok": self.ok,
            "rows": self.rows,
            "sampled_rows": self.sampled_rows,
            "checked_cells": self.checked_cells,
            "violation_count": self.violation_count,
            "missing_columns": self.missing_columns,
            "unknown_columns": self.unknown_columns,
            "truncated": self.truncated,
            "lock": {"status": self.lock_status, "detail": self.lock_detail},
            "baseline": {
                "status": self.baseline_status,
                "detail": self.baseline_detail,
                "known": self.baseline_known,
                "new": self.baseline_new,
                "stale": self.baseline_stale,
            },
            "by_column": {column: count for column, count, _rule in self.by_column()},
            "by_code": self.by_code(),
            "violations": [violation.to_json() for violation in self.violations],
        }


def _sample_stride(sample: float) -> int:
    if sample >= 1.0:
        return 1
    return max(1, int(round(1.0 / sample)))


def validate_rows(
    spec: SchemaSpec,
    rows: Iterable[tuple[str, dict[str, Any]]],
    *,
    max_errors: int = 50,
    sample: float = 1.0,
    strict: bool = True,
) -> Report:
    """Validate an iterable of (location, row) pairs against spec."""
    report = Report(schema=spec.source, source="", rows=0, checked_cells=0)
    stride = _sample_stride(sample)
    for location, row in rows:
        report.rows += 1
        if stride > 1 and (report.rows - 1) % stride != 0:
            continue
        report.sampled_rows += 1
        if strict:
            for name in row:
                if name in spec.properties or name == "__extra__":
                    continue
                if name not in report.unknown_columns:
                    report.unknown_columns.append(name)
                    report.add_violation(
                        Violation(
                            location=location,
                            column=name,
                            code="unknown-column",
                            message=(
                                "unknown column (strict mode rejects columns the contract "
                                "does not declare)"
                            ),
                        ),
                        max_errors,
                    )
        for name, raw in row.items():
            if name == "__extra__" or name not in spec.properties:
                continue
            text = reader.to_text(raw)
            report.checked_cells += 1
            if text is None:
                if name in spec.required:
                    report.add_violation(
                        Violation(
                            location=location,
                            column=name,
                            code="required-empty",
                            message="required column is empty but the contract marks it required",
                        ),
                        max_errors,
                    )
                continue
            found = check_cell(name, spec.properties[name], text)
            if found is None:
                continue
            code, message = found
            report.add_violation(
                Violation(location=location, column=name, message=message, value=text, code=code),
                max_errors,
            )
    return report


def validate_file(
    path: pathlib.Path,
    spec: SchemaSpec,
    *,
    fmt: str | None = None,
    delimiter: str | None = None,
    max_errors: int = 50,
    sample: float = 1.0,
    strict: bool = True,
) -> Report:
    """Validate one data file against one schema, including its header row."""
    header = reader.read_header(path, fmt, delimiter)
    report = validate_rows(
        spec,
        reader.iter_rows(path, fmt, delimiter=delimiter),
        max_errors=max_errors,
        sample=sample,
        strict=strict,
    )
    report.source = path.name
    missing = [name for name in spec.required if name not in header]
    if missing:
        report.missing_columns = missing
        # Reversed so the insert-at-front keeps the contract's column order.
        for name in reversed(missing):
            report.add_violation(
                Violation(
                    location="header",
                    column=name,
                    code="required-missing",
                    message="required column is missing from this file",
                ),
                front=True,
            )
    return report


BASELINE_VERSION = 1


@dataclass(slots=True)
class BaselineCheck:
    """Outcome of comparing one validation report with a recorded baseline."""

    status: str
    detail: str
    known: int = 0
    new: int = 0
    stale: bool = False


def build_baseline(report: Report, schema_hash: str) -> dict[str, Any]:
    """Return the baseline document that records every violation of this run."""
    rules = [
        {"column": column, "code": code, "count": count}
        for (column, code), count in sorted(report.rule_counts.items())
    ]
    return {
        "baseline_version": BASELINE_VERSION,
        "generator": GENERATOR,
        "schema_sha256": schema_hash,
        "rows": report.rows,
        "total": report.violation_count,
        "rules": rules,
    }


def read_baseline(
    path: pathlib.Path,
) -> tuple[str, dict[tuple[str, str], int], str, str]:
    """Read a baseline file; return (status, counts, schema hash, detail)."""
    if not path.exists():
        return (
            "missing",
            {},
            "",
            str(path) + " not found; record one with validate --write-baseline",
        )
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return "invalid", {}, "", str(path) + ": " + str(exc)
    if not isinstance(payload, dict) or not isinstance(payload.get("rules"), list):
        return (
            "invalid",
            {},
            "",
            str(path) + ": expected a JSON object with a rules list; was it written by "
            "--write-baseline?",
        )
    counts: dict[tuple[str, str], int] = {}
    for item in payload["rules"]:
        if not isinstance(item, dict) or "column" not in item or "code" not in item:
            return "invalid", {}, "", str(path) + ": every rule needs a column, a code and a count"
        try:
            count = int(item.get("count", 0))
        except (TypeError, ValueError):
            return "invalid", {}, "", str(path) + ": rule count is not a number"
        key = (str(item["column"]), str(item["code"]))
        counts[key] = counts.get(key, 0) + max(0, count)
    return "ok", counts, str(payload.get("schema_sha256") or ""), ""


def compare_baseline(
    report: Report,
    path: pathlib.Path,
    schema_hash: str,
) -> BaselineCheck:
    """Compare report violations with the baseline recorded at *path*.

    A violation is *known* while its (column, rule) allowance lasts, so a second
    bad row in a column that was already accepted still fails the run.
    """
    status, known, recorded_hash, detail = read_baseline(path)
    if status != "ok":
        return BaselineCheck(status=status, detail=detail)
    known_total = sum(known.values())
    new_total = 0
    for key, count in report.rule_counts.items():
        extra = count - known.get(key, 0)
        if extra > 0:
            new_total += extra
    allowance = dict(known)
    for violation in report.violations:
        key = (violation.column, violation.code)
        if allowance.get(key, 0) > 0:
            allowance[key] -= 1
        else:
            report.new_violations.append(violation)
    stale = bool(recorded_hash) and recorded_hash != schema_hash
    if new_total:
        detail = "new: %d beyond the %d recorded in the baseline" % (new_total, known_total)
        status = "new"
    else:
        detail = "%d recorded, 0 new" % known_total
        status = "ok"
    if stale:
        detail += " (baseline was recorded against a different contract)"
    return BaselineCheck(
        status=status,
        detail=detail,
        known=known_total,
        new=new_total,
        stale=stale,
    )


def check_lock(spec: SchemaSpec, lock_path: pathlib.Path) -> tuple[str, str]:
    """Compare a schema file with a lock file; return (status, detail)."""
    if not lock_path.exists():
        return "missing", str(lock_path) + " not found; generate one with infer --lock"
    try:
        payload = json.loads(lock_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return "invalid", str(lock_path) + ": " + str(exc)
    if not isinstance(payload, dict):
        return "invalid", str(lock_path) + ": expected a JSON object"
    recorded = payload.get("contract_sha256")
    current = spec.computed_hash()
    if recorded == current:
        return "ok", "schema matches the lock (" + current[:12] + ")"
    return (
        "drift",
        "schema hash "
        + current[:12]
        + " does not match the lock "
        + str(recorded)[:12]
        + "; the contract changed since it was pinned",
    )
