"""Shared test configuration.

Working-tree guard. Some scripts under test write their output into the
repository when they run for real: agent reports under reports/, the
onboarding and payment logs, verification receipts. Tests that exercise those
scripts end to end used to leave these files behind, and a test run could
change a real reports/payment_funnel.json. The guard below records the state
of those locations before the session and restores it afterwards, so a test
run leaves the working tree as it found it and never mixes test data into the
real logs.
"""

from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent

# Runtime outputs that tests are known to touch. Patterns are relative to the
# repository root and are matched with Path.glob.
_GUARDED_PATTERNS = (
    "reports/payment_funnel.json",
    "reports/onboarding_log.json",
    "reports/AUDIT_SEMANTIC_*.md",
    "reports/SELF_IMPROVEMENT_*.md",
    "reports/receipts/*",
    "demos/receipts/*_receipt.txt",
)
_GUARDED_DIRS = ("reports/receipts",)


def _snapshot():
    """{path: bytes} for every guarded file that exists now."""
    state = {}
    for pattern in _GUARDED_PATTERNS:
        for path in _ROOT.glob(pattern):
            if path.is_file():
                state[path] = path.read_bytes()
    return state


def restore_working_tree(before, dirs_before):
    """Put the guarded locations back to the recorded state. Returns the paths it touched."""
    touched = []
    for path, content in _snapshot().items():
        if path not in before:
            path.unlink()
            touched.append(path)
        elif content != before[path]:
            path.write_bytes(before[path])
            touched.append(path)
    for path, content in before.items():
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            touched.append(path)
    for rel in _GUARDED_DIRS:
        directory = _ROOT / rel
        if rel not in dirs_before and directory.is_dir() and not any(directory.iterdir()):
            directory.rmdir()
    return touched


@pytest.fixture(scope="session", autouse=True)
def _working_tree_guard():
    before = _snapshot()
    dirs_before = {rel for rel in _GUARDED_DIRS if (_ROOT / rel).is_dir()}
    yield
    restore_working_tree(before, dirs_before)
