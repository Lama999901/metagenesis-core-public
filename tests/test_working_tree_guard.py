"""The working-tree guard of tests/conftest.py restores what a test run changed."""

from tests import conftest as guard


def test_guard_removes_new_files_and_restores_changed_ones(tmp_path, monkeypatch):
    monkeypatch.setattr(guard, "_ROOT", tmp_path)
    reports = tmp_path / "reports"
    reports.mkdir()
    real_log = reports / "payment_funnel.json"
    real_log.write_text("real data", encoding="utf-8")
    old_report = reports / "AUDIT_SEMANTIC_20260401.md"
    old_report.write_text("committed report", encoding="utf-8")

    before = guard._snapshot()
    dirs_before = {rel for rel in guard._GUARDED_DIRS if (tmp_path / rel).is_dir()}

    # what a test run does
    real_log.write_text("test data", encoding="utf-8")
    old_report.unlink()
    stray = reports / "SELF_IMPROVEMENT_20990101.md"
    stray.write_text("written by a test", encoding="utf-8")
    (reports / "receipts").mkdir()
    (reports / "receipts" / "abc_receipt.txt").write_text("receipt", encoding="utf-8")
    unrelated = reports / "something_else.md"
    unrelated.write_text("not guarded", encoding="utf-8")

    guard.restore_working_tree(before, dirs_before)

    assert real_log.read_text(encoding="utf-8") == "real data"
    assert old_report.read_text(encoding="utf-8") == "committed report"
    assert not stray.exists()
    assert not (reports / "receipts").exists()
    assert unrelated.exists()  # only the listed runtime outputs are touched
