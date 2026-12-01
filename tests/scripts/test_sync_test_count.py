"""scripts/sync_test_count.py: the test count moves, and nothing else does.

Background: on 2026-06-15 a plain text replace of 2429 by 2428 changed
"%24299" (the price $299 in the purchase link of index.html) to "%24289".
"""

import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import check_stale_docs  # noqa: E402
from scripts import sync_test_count as stc  # noqa: E402


# ---- the count is replaced only where it stands alone ------------------------

@pytest.mark.parametrize("text", [
    "2428 tests",
    "(2428 passed)",
    "Tests-2428%20passing-brightgreen",
    '<span id="cn2">2428</span>',
    "ct(document.getElementById('cn2'),2428,1500)",
    "MIT . 2428 tests",
    "count is 2428.",
    "**Tests:** 2428 | **Claims:** 20",
])
def test_standalone_count_is_replaced(text):
    assert stc.replace_count(text, "2428", "2445") == text.replace("2428", "2445")


@pytest.mark.parametrize("text", [
    "Verification%20Bundle%20%24289",          # %24 is "$": the price $289 / $299
    "Verification%20Bundle%20%24299",
    "0.0006938776,49882428.398633",            # inside a longer number
    "24281 and 12428",
    "278117fc144c72340f67d0f2316e8386ceffbf2b2428c9c51fef7c597f1d426e",   # hex string
    "ratio 0.2428 and 2428.5",                 # decimal fractions
    "%2428",                                   # percent-encoded sequence
])
def test_longer_numbers_prices_and_hashes_are_left_alone(text):
    assert stc.replace_count(text, "2428", "2445") == text
    assert stc.replace_count(text, "2429", "2428") == text


def test_the_replace_that_broke_the_price_link_is_no_longer_possible():
    line = "subject=Verification%20Bundle%20%24299&body=... 2429 passing tests"
    assert stc.replace_count(line, "2429", "2428") == \
        "subject=Verification%20Bundle%20%24299&body=... 2428 passing tests"
    assert line.replace("2429", "2428").count("%24289") == 1   # what a plain replace did


@pytest.mark.parametrize("bad", ["", "24", "abc", "24x8", "2428 ", "1234567"])
def test_count_must_be_a_plain_number(bad):
    with pytest.raises(ValueError):
        stc.count_pattern(bad)


# ---- records are left alone ---------------------------------------------------

@pytest.mark.parametrize("rel", [
    ".planning/STATE.md", "tests/test_x.py", "proof_library/index.json",
    "demos/fda_nozzle_anchors/bundle/evidence.json", "backend/progress/runner.py",
    "sdk/metagenesis.py", ".github/workflows/windows_tests.yml", "EVOLUTION_LOG.md",
    "reports/STEWARD_REPORT_20260411.md", "reports/AGENT_LEARN_FULL_AUDIT_2026_04_28.md",
    "docs/notes-2026-04-28.md", "CHANGELOG.md", "scripts/sync_test_count.py", "scripts/mg_ed25519.py",
])
def test_records_data_and_code_are_skipped(rel):
    assert stc.is_skipped(rel) is True


@pytest.mark.parametrize("rel", [
    "README.md", "index.html", "llms.txt", "CLAUDE.md", "system_manifest.json", "docs/QUICKSTART.md",
    "ppa/README_PPA.md", "reports/known_faults.yaml", "scripts/check_stale_docs.py",
])
def test_documents_that_state_the_count_are_not_skipped(rel):
    assert stc.is_skipped(rel) is False


# ---- the rules of check_stale_docs.py move in the same run --------------------

RULES = '''CONTENT_CHECKS = {
    "llms.txt": {
        "banned": ["906 tests", "2397 passed", "2397 tests"],
        "required": ["2428", "v1.0"],
    },
    "README.md": {
        "banned": ["601", "2397 tests", "2397 passed"],
        "required": ["2428", "Tests-2428%20passing"],
    },
    "docs/ARCHITECTURE.md": {
        "banned": ["282 tests", "1753 tests"],
        "required": ["2428 tests"],
    },
    "docs/QUICKSTART.md": {
        "banned": ["2423"],
        "required": ["2428"],
    },
}
'''


def test_stale_rules_move_with_the_count():
    updated = stc.update_stale_rules(RULES, "2428", "2445")
    assert updated.count('"2445"') == 3 and '"2445 tests"' in updated and "Tests-2445%20passing" in updated
    assert '"required": ["2428' not in updated
    # the old count is banned in the two lists that are kept current, and only there
    assert '"2397 passed", "2397 tests", "2428 passed", "2428 tests"]' in updated
    assert '"2397 tests", "2397 passed", "2428 tests", "2428 passed"]' in updated
    assert '"banned": ["282 tests", "1753 tests"],' in updated
    assert '"banned": ["2423"],' in updated
    # running it again changes nothing
    assert stc.update_stale_rules(updated, "2428", "2445") == updated


# ---- end to end in a small repository -----------------------------------------

def _git(root, *args):
    return subprocess.run(["git", *args], cwd=str(root), capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


@pytest.fixture()
def small_repo(tmp_path):
    files = {
        "README.md": "2428 tests. Price link: Bundle%20%24299\n",
        "index.html": '<a href="mailto:x?subject=Bundle%20%24299">buy</a> <span>2428</span> tests\n',
        ".planning/STATE.md": "| 260610 | counter-sync 2423→2428 | 2026-06-11 |\n",
        "reports/STEWARD_REPORT_20260411.md": "Test count 2428 on that day\n",
        "proof_library/data.csv": "0.1,2428\n",
        "scripts/check_stale_docs.py": RULES,
        "notes.txt": "nothing to change here\n",
    }
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode("utf-8"))
    assert _git(tmp_path, "init", "-q").returncode == 0
    assert _git(tmp_path, "add", "-A").returncode == 0
    return tmp_path, files


def test_sync_moves_the_count_and_leaves_records_and_prices_alone(small_repo):
    root, files = small_repo
    result = stc.sync(root, "2428", "2445")

    assert (root / "README.md").read_text(encoding="utf-8") == "2445 tests. Price link: Bundle%20%24299\n"
    assert (root / "index.html").read_text(encoding="utf-8") == \
        '<a href="mailto:x?subject=Bundle%20%24299">buy</a> <span>2445</span> tests\n'
    for rel in (".planning/STATE.md", "reports/STEWARD_REPORT_20260411.md", "proof_library/data.csv", "notes.txt"):
        assert (root / rel).read_bytes() == files[rel].encode("utf-8"), rel
    assert '"required": ["2445", "v1.0"]' in (root / "scripts/check_stale_docs.py").read_text(encoding="utf-8")

    assert sorted({rel for rel, *_ in result["changed"]}) == ["README.md", "index.html", "scripts/check_stale_docs.py"]
    assert sorted(result["left_alone"]) == [".planning/STATE.md", "proof_library/data.csv",
                                            "reports/STEWARD_REPORT_20260411.md"]


def test_check_mode_changes_nothing(small_repo):
    root, files = small_repo
    result = stc.sync(root, "2428", "2445", check=True)
    assert len(result["changed"]) >= 3
    for rel, text in files.items():
        assert (root / rel).read_bytes() == text.encode("utf-8"), rel


def test_command_line_reports_changes_and_refuses_an_unknown_count(small_repo, capsys):
    root, _files = small_repo
    assert stc.main(["2428", "2445", "--check", "--root", str(root)]) == 0
    out = capsys.readouterr().out
    assert "would change:" in out and "README.md:1:" in out and ".planning/STATE.md" in out
    assert stc.main(["9999", "2445", "--root", str(root)]) == 1
    assert "no tracked file states the count 9999" in capsys.readouterr().err
    assert stc.main(["24x8", "2445", "--root", str(root)]) == 2


# ---- the state of this repository ---------------------------------------------

def test_site_purchase_link_states_the_listed_price():
    html = (REPO_ROOT / "index.html").read_text(encoding="utf-8")
    listed = set(re.findall(r'class="price-amount">\$(\d+)<', html))
    in_links = set(re.findall(r"%24(\d{3})", html))
    assert "299" in listed
    assert in_links == {"299"}, f"prices in e-mail links {in_links} differ from the listed price"


def test_planning_log_keeps_the_june_record():
    state = (REPO_ROOT / ".planning" / "STATE.md").read_text(encoding="utf-8")
    assert "counter-sync 2423→2428" in state


def test_every_stated_count_is_the_manifest_count():
    """The documents watched by check_stale_docs.py state the count of system_manifest.json."""
    import json
    count = str(json.loads((REPO_ROOT / "system_manifest.json").read_text(encoding="utf-8"))["test_count"])
    watched = [rel for rel, rules in check_stale_docs.CONTENT_CHECKS.items()
               if any(count in required for required in rules.get("required", []))]
    assert len(watched) >= 24
    pattern = stc.count_pattern(count)
    for rel in watched:
        assert pattern.search((REPO_ROOT / rel).read_text(encoding="utf-8")), rel


def test_rules_table_has_no_duplicate_entries():
    """A second entry for the same file silently replaces the first (it hid the count rule for six documents)."""
    import ast
    import collections
    tree = ast.parse((REPO_ROOT / "scripts" / "check_stale_docs.py").read_text(encoding="utf-8"))
    seen = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict):
            names = {getattr(target, "id", "") for target in node.targets}
            if names & {"CONTENT_CHECKS", "CRITICAL_FILES"}:
                keys = [key.value for key in node.value.keys if isinstance(key, ast.Constant)]
                duplicates = [key for key, n in collections.Counter(keys).items() if n > 1]
                assert duplicates == [], f"duplicate entries: {duplicates}"
                seen += 1
    assert seen == 2
