"""Tests for the validator: locators, limits, sampling, strict mode, lock drift."""

from __future__ import annotations

import json
import pathlib

import pytest

from schema_forge import infer_file, load_schema, validate_file
from schema_forge.validate import SchemaError, build_baseline, check_lock, compare_baseline


@pytest.fixture()
def schema_path(orders_csv: pathlib.Path, tmp_path: pathlib.Path) -> pathlib.Path:
    contract = infer_file(orders_csv).contract
    path = tmp_path / "orders.schema.json"
    path.write_text(json.dumps(contract.to_schema()), encoding="utf-8")
    return path


def test_clean_file_passes(orders_csv: pathlib.Path, schema_path: pathlib.Path) -> None:
    report = validate_file(orders_csv, load_schema(schema_path))
    assert report.ok
    assert report.violations == []
    assert report.rows == 40


def test_type_violation_has_row_locator(tmp_path: pathlib.Path, schema_path: pathlib.Path) -> None:
    path = tmp_path / "bad.csv"
    path.write_text(
        "id,email,country,amount,qty,active,created\n"
        "1,a@example.com,US,$1.00,5,true,2026-01-01\n"
        "oops,b@example.com,US,$1.00,6,true,2026-01-02\n",
        encoding="utf-8",
    )
    report = validate_file(path, load_schema(schema_path))
    assert not report.ok
    first = report.violations[0]
    assert first.location == "row 3"
    assert first.column == "id"
    assert "expected integer" in first.message


def test_enum_violation_message_lists_values(
    tmp_path: pathlib.Path, schema_path: pathlib.Path
) -> None:
    path = tmp_path / "bad.csv"
    path.write_text(
        "id,email,country,amount,qty,active,created\n1,a@example.com,us,$1.00,5,true,2026-01-01\n",
        encoding="utf-8",
    )
    report = validate_file(path, load_schema(schema_path))
    assert any("is not one of" in violation.message for violation in report.violations)


def test_required_column_empty_is_a_violation(
    tmp_path: pathlib.Path, schema_path: pathlib.Path
) -> None:
    path = tmp_path / "bad.csv"
    path.write_text(
        "id,email,country,amount,qty,active,created\n,a@example.com,US,$1.00,5,true,2026-01-01\n",
        encoding="utf-8",
    )
    report = validate_file(path, load_schema(schema_path))
    assert any("required column is empty" in violation.message for violation in report.violations)


def test_strict_mode_rejects_unknown_columns(
    tmp_path: pathlib.Path, schema_path: pathlib.Path
) -> None:
    path = tmp_path / "extra.csv"
    path.write_text(
        "id,email,country,amount,qty,active,created,extra\n"
        "1,a@example.com,US,$1.00,5,true,2026-01-01,boom\n",
        encoding="utf-8",
    )
    strict = validate_file(path, load_schema(schema_path), strict=True)
    assert not strict.ok
    assert strict.unknown_columns == ["extra"]
    lenient = validate_file(path, load_schema(schema_path), strict=False)
    assert lenient.ok


def test_max_errors_truncates(tmp_path: pathlib.Path, schema_path: pathlib.Path) -> None:
    lines = ["id,email,country,amount,qty,active,created"]
    for _index in range(10):
        lines.append("nope,a@example.com,US,$1.00,5,true,2026-01-01")
    path = tmp_path / "many.csv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    report = validate_file(path, load_schema(schema_path), max_errors=3)
    assert report.violation_count == 10
    assert len(report.violations) == 3
    assert report.truncated is True


def test_sample_validates_a_subset(orders_csv: pathlib.Path, tmp_path: pathlib.Path) -> None:
    contract = infer_file(orders_csv).contract
    schema = tmp_path / "s.json"
    schema.write_text(json.dumps(contract.to_schema()), encoding="utf-8")
    path = tmp_path / "mixed.csv"
    lines = ["id,email,country,amount,qty,active,created"]
    for index in range(10):
        good = "1" if index % 2 == 0 else "oops"
        lines.append(f"{good},a@example.com,US,$1.00,5,true,2026-01-01")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    sampled = validate_file(path, load_schema(schema), sample=0.5)
    assert sampled.sampled_rows < sampled.rows
    assert all(
        violation.location in {"row %d" % row for row in range(2, 12)}
        for violation in sampled.violations
    )


def test_missing_schema_file_raises(tmp_path: pathlib.Path) -> None:
    with pytest.raises(SchemaError) as excinfo:
        load_schema(tmp_path / "absent.json")
    assert "no such schema" in str(excinfo.value)


def test_malformed_schema_raises(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "bad.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(SchemaError) as excinfo:
        load_schema(path)
    assert "invalid JSON" in str(excinfo.value)


def test_schema_without_properties_raises(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "empty.json"
    path.write_text(json.dumps({"type": "object"}), encoding="utf-8")
    with pytest.raises(SchemaError) as excinfo:
        load_schema(path)
    assert "properties" in str(excinfo.value)


def test_schema_with_bad_pattern_raises(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "badpat.json"
    path.write_text(
        json.dumps({"properties": {"a": {"type": "string", "pattern": "("}}}), encoding="utf-8"
    )
    with pytest.raises(SchemaError) as excinfo:
        load_schema(path)
    assert "invalid pattern" in str(excinfo.value)


def test_schema_with_unknown_format_raises(tmp_path: pathlib.Path) -> None:
    path = tmp_path / "badfmt.json"
    path.write_text(
        json.dumps({"properties": {"a": {"type": "string", "format": "hostname"}}}),
        encoding="utf-8",
    )
    with pytest.raises(SchemaError) as excinfo:
        load_schema(path)
    assert "unsupported format" in str(excinfo.value)


def test_lock_matches_and_detects_drift(
    orders_csv: pathlib.Path, schema_path: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    contract = infer_file(orders_csv).contract
    lock = tmp_path / "schema.lock.json"
    lock.write_text(json.dumps(contract.to_lock()), encoding="utf-8")
    spec = load_schema(schema_path)
    assert check_lock(spec, lock)[0] == "ok"
    payload = json.loads(schema_path.read_text(encoding="utf-8"))
    payload["properties"]["id"]["type"] = "string"
    drifted = tmp_path / "drifted.json"
    drifted.write_text(json.dumps(payload), encoding="utf-8")
    status, detail = check_lock(load_schema(drifted), lock)
    assert status == "drift"
    assert "does not match" in detail


def test_lock_missing_reports_missing(schema_path: pathlib.Path, tmp_path: pathlib.Path) -> None:
    status, detail = check_lock(load_schema(schema_path), tmp_path / "none.lock.json")
    assert status == "missing"
    assert "not found" in detail


def test_violation_codes_name_the_broken_rule(
    tmp_path: pathlib.Path, schema_path: pathlib.Path
) -> None:
    path = tmp_path / "codes.csv"
    path.write_text(
        "id,email,country,amount,qty,active,created,extra\n"
        "1,a@example.com,us,$1.00,5,true,2026-01-01,boom\n"
        "nope,a@example.com,US,$1.00,5,true,not-a-date,\n",
        encoding="utf-8",
    )
    report = validate_file(path, load_schema(schema_path))
    codes = {(violation.column, violation.code) for violation in report.violations}
    assert ("extra", "unknown-column") in codes
    assert ("country", "enum") in codes
    assert ("created", "format") in codes
    assert ("id", "type") in codes


def test_required_empty_and_missing_columns_have_codes(
    tmp_path: pathlib.Path, schema_path: pathlib.Path
) -> None:
    empty_row = tmp_path / "empty.csv"
    empty_row.write_text(
        "id,email,country,amount,qty,active,created\n,a@example.com,US,$1.00,5,true,2026-01-01\n",
        encoding="utf-8",
    )
    report = validate_file(empty_row, load_schema(schema_path))
    assert ("id", "required-empty") in report.rule_counts

    short_header = tmp_path / "short.csv"
    short_header.write_text(
        "id,email,country,amount,qty,active\n1,a@example.com,US,$1.00,5,true\n", encoding="utf-8"
    )
    short = validate_file(short_header, load_schema(schema_path))
    assert short.missing_columns == ["created"]
    assert short.violations[0].code == "required-missing"
    assert short.rule_counts[("created", "required-missing")] == 1


def test_failure_breakdown_counts_beyond_the_display_sample(
    tmp_path: pathlib.Path, schema_path: pathlib.Path
) -> None:
    lines = ["id,email,country,amount,qty,active,created"]
    for _index in range(10):
        lines.append("nope,a@example.com,US,$1.00,5,true,2026-01-01")
    path = tmp_path / "many.csv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    report = validate_file(path, load_schema(schema_path), max_errors=3)
    assert report.by_code() == {"type": 10}
    assert report.by_column() == [("id", 10, "type")]
    payload = report.to_json()
    assert payload["by_column"] == {"id": 10}
    assert payload["by_code"] == {"type": 10}
    assert payload["violations"][0]["code"] == "type"


def test_baseline_accepts_recorded_violations_and_flags_new_ones(
    tmp_path: pathlib.Path, schema_path: pathlib.Path
) -> None:
    spec = load_schema(schema_path)
    bad = tmp_path / "bad.csv"
    bad.write_text(
        "id,email,country,amount,qty,active,created\n"
        "nope,a@example.com,US,$1.00,5,true,2026-01-01\n",
        encoding="utf-8",
    )
    baseline = tmp_path / "baseline.json"
    baseline.write_text(
        json.dumps(build_baseline(validate_file(bad, spec), spec.computed_hash())), encoding="utf-8"
    )
    settled = validate_file(bad, spec)
    check = compare_baseline(settled, baseline, spec.computed_hash())
    assert check.status == "ok"
    assert check.known == 1
    assert check.new == 0
    assert settled.new_violations == []

    worse = tmp_path / "worse.csv"
    worse.write_text(
        "id,email,country,amount,qty,active,created\n"
        "nope,a@example.com,US,$1.00,5,true,2026-01-01\n"
        "still-bad,a@example.com,US,$1.00,5,true,2026-01-01\n",
        encoding="utf-8",
    )
    worse_report = validate_file(worse, spec)
    worse_check = compare_baseline(worse_report, baseline, spec.computed_hash())
    assert worse_check.status == "new"
    assert worse_check.new == 1
    assert [violation.location for violation in worse_report.new_violations] == ["row 3"]


def test_baseline_missing_invalid_and_stale(
    orders_csv: pathlib.Path, schema_path: pathlib.Path, tmp_path: pathlib.Path
) -> None:
    spec = load_schema(schema_path)
    report = validate_file(orders_csv, spec)
    missing = compare_baseline(report, tmp_path / "none.json", spec.computed_hash())
    assert missing.status == "missing"
    assert "not found" in missing.detail

    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    assert compare_baseline(report, broken, spec.computed_hash()).status == "invalid"

    shape = tmp_path / "shape.json"
    shape.write_text(json.dumps({"rules": "nope"}), encoding="utf-8")
    assert compare_baseline(report, shape, spec.computed_hash()).status == "invalid"

    stale = tmp_path / "stale.json"
    stale.write_text(json.dumps(build_baseline(report, "0" * 64)), encoding="utf-8")
    check = compare_baseline(report, stale, spec.computed_hash())
    assert check.status == "ok"
    assert check.stale is True
    assert "different contract" in check.detail
