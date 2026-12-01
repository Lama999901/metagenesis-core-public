#!/usr/bin/env python3
"""Move the test count OLD -> NEW in every tracked file that states it.

    python scripts/sync_test_count.py 2509 2522            # apply
    python scripts/sync_test_count.py 2509 2522 --check    # show, change nothing

Why a script and not a plain text replace
------------------------------------------
A plain replace of the number also rewrites every longer number that contains
it. On 2026-06-15 a replace of 2429 by 2428 turned "%24299" -- the price $299
in the subject of the purchase link in index.html -- into "%24289", and the
link carried the wrong price until 2026-12-01. A plain replace also rewrites
the count inside dated records, which then state something that was not true
on their date.

What this script does
---------------------
- Replaces OLD only where it stands alone: not inside a longer number, a
  decimal fraction, a hex string or a percent-encoded sequence.
- Leaves records alone: tests/, .planning/, proof_library/, demos/, backend/,
  sdk/, .github/, EVOLUTION_LOG.md, CHANGELOG files, and every file with a
  date in its name. Files it left alone that contain OLD are listed.
- In scripts/check_stale_docs.py it moves the "required" strings and appends
  "OLD passed", "OLD tests" to the banned lists that are kept current
  (UPDATE_PROTOCOL v1.1: stale rules change in the same PR as the count).
- Prints every changed line, so the change can be read before it is committed.

It does not decide what the count is. Measure it first:

    python -m pytest tests/ -q

Stdlib only.
"""

import argparse
import io
import re
import subprocess
import sys
from pathlib import Path

if sys.platform == "win32" and __name__ == "__main__":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

REPO_ROOT = Path(__file__).resolve().parent.parent
STALE_RULES = "scripts/check_stale_docs.py"

# Directories whose files are records, data or code, never counters.
SKIPPED_DIRS = ("tests/", ".planning/", "proof_library/", "demos/", "backend/", "sdk/", ".github/")
SKIPPED_FILES = ("EVOLUTION_LOG.md", "scripts/sync_test_count.py", "scripts/mg_ed25519.py")
_DATED_NAME = re.compile(r"\d{8}|\d{4}[-_]\d{2}[-_]\d{2}")


def count_pattern(number: str) -> "re.Pattern":
    """Pattern for the count standing alone.

    Not matched: inside a longer number ("12509", "25091"), inside a hex string
    ("ab2509cd"), in a decimal fraction ("0.2509", "2509.5") or after a percent
    sign ("%2509", a percent-encoded sequence).
    """
    if not re.fullmatch(r"[0-9]{3,6}", number):
        raise ValueError(f"not a test count: {number!r}")
    return re.compile(rf"(?<![0-9A-Fa-f%])(?<![0-9]\.){number}(?![0-9A-Fa-f])(?!\.[0-9])")


def replace_count(text: str, old: str, new: str) -> str:
    """Replace the count OLD by NEW wherever it stands alone."""
    count_pattern(new)
    return count_pattern(old).sub(new, text)


def is_skipped(relpath: str) -> bool:
    """True for files this script never changes (records, data, code, itself)."""
    rel = relpath.replace("\\", "/")
    if rel.startswith(SKIPPED_DIRS) or rel in SKIPPED_FILES:
        return True
    name = rel.rsplit("/", 1)[-1]
    return bool(_DATED_NAME.search(name)) or name.upper().startswith("CHANGELOG")


def update_stale_rules(text: str, old: str, new: str) -> str:
    """Move the count inside scripts/check_stale_docs.py.

    "required" strings move from OLD to NEW. The pair "OLD passed", "OLD tests"
    is appended to the banned lists that are kept current: those ending with
    the pair of the newest count already banned. Banned lists that stopped at
    an older count are left as they are.
    """
    pair = re.compile(r'"(\d+) (passed|tests)", "\1 (passed|tests)"\]')
    lines = text.split("\n")
    ends = {}
    for i, line in enumerate(lines):
        match = pair.search(line)
        if '"banned"' in line and match and {match.group(2), match.group(3)} == {"passed", "tests"}:
            ends[i] = match
    if ends:
        newest = max(int(m.group(1)) for m in ends.values())
        for i, match in ends.items():
            if int(match.group(1)) == newest and f'"{old} ' not in lines[i]:
                lines[i] = (lines[i][:match.end() - 1]
                            + f', "{old} {match.group(2)}", "{old} {match.group(3)}"]'
                            + lines[i][match.end():])
    pattern = count_pattern(old)
    out = []
    for line in lines:
        if '"required"' in line:
            line = pattern.sub(new, line)
        out.append(line)
    return "\n".join(out)


def tracked_files(root: Path) -> list:
    """Tracked text files that contain OLD somewhere (git decides what is text)."""
    result = subprocess.run(["git", "ls-files"], cwd=str(root), capture_output=True, text=True,
                            encoding="utf-8", errors="replace")
    if result.returncode != 0:
        raise RuntimeError("git ls-files failed: " + result.stderr.strip())
    return [line for line in result.stdout.split("\n") if line]


def sync(root: Path, old: str, new: str, *, check: bool = False) -> dict:
    """Move the count. Returns {"changed": [(path, line_no, before, after)], "left_alone": [path]}."""
    pattern = count_pattern(old)
    count_pattern(new)
    changed, left_alone = [], []
    for rel in tracked_files(root):
        path = root / rel
        try:
            raw = path.read_bytes()
            text = raw.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue  # missing or binary
        if b"\0" in raw or not pattern.search(text):
            continue
        if is_skipped(rel):
            left_alone.append(rel)
            continue
        updated = update_stale_rules(text, old, new) if rel == STALE_RULES else pattern.sub(new, text)
        if updated == text:
            continue
        for number, (before, after) in enumerate(zip(text.split("\n"), updated.split("\n")), 1):
            if before != after:
                changed.append((rel, number, before, after))
        if not check:
            path.write_bytes(updated.encode("utf-8"))
    return {"changed": changed, "left_alone": left_alone}


def _fragment(line: str, number: str, width: int = 36) -> str:
    """The part of a line around the first standalone occurrence of a number."""
    match = count_pattern(number).search(line)
    if not match:
        return line.strip()[:2 * width]
    start, end = max(0, match.start() - width), min(len(line), match.end() + width)
    return ("..." if start else "") + line[start:end].strip() + ("..." if end < len(line) else "")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Move the test count OLD -> NEW in every tracked file that states it.")
    parser.add_argument("old", help="the count the files state now")
    parser.add_argument("new", help="the count measured by: python -m pytest tests/ -q")
    parser.add_argument("--check", action="store_true", help="show what would change; change nothing")
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    try:
        result = sync(args.root, args.old, args.new, check=args.check)
    except (ValueError, RuntimeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    changed, left_alone = result["changed"], result["left_alone"]
    for rel, number, _before, after in changed:
        print(f"{rel}:{number}: {_fragment(after, args.new)}")
    files = sorted({rel for rel, *_ in changed})
    verb = "would change" if args.check else "changed"
    print(f"\n{verb}: {len(changed)} line(s) in {len(files)} file(s)")
    if left_alone:
        print(f"left alone (records, data, code) although they contain {args.old}:")
        for rel in left_alone:
            print(f"  {rel}")
    if not changed:
        print(f"ERROR: no tracked file states the count {args.old}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
