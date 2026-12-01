"""A layer that had nothing to check is shown as not checked, everywhere.

FAULT_013 and FAULT_014 made the three verifiers report SKIP for such a layer.
These tests cover the places that only display results: the verdict of
`mg.py verify`, the domain demo (the first command in README.md) and the
onboarding flow.
"""

import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Imported here, not inside the tests: several scripts replace sys.stdout when
# they are first imported, which would hide what a test prints under capsys.
from scripts import mg, mg_client, mg_demo, mg_onboard  # noqa: E402
from scripts import mg_verify_standalone as sv  # noqa: E402

MG = REPO_ROOT / "scripts" / "mg.py"
UNSIGNED_BUNDLE = REPO_ROOT / "demos" / "fda_nozzle_anchors" / "bundle"
PROOF_BUNDLES = REPO_ROOT / "proof_library" / "bundles"
LEGACY_ARCHIVE = "mg-tests-baseline_20260406T015900Z.zip"

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _plain(text):
    return _ANSI.sub("", text)


def _mg_verify(*args):
    return subprocess.run([sys.executable, str(MG), "verify", *map(str, args)],
                          capture_output=True, text=True, cwd=str(REPO_ROOT),
                          encoding="utf-8", errors="replace")


@pytest.fixture(scope="module")
def signed_bundle(tmp_path_factory):
    """A bundle written and signed by the client tool, with its signer's fingerprint."""
    target = tmp_path_factory.mktemp("signed") / "bundle"
    bundle = Path(mg_client.create_bundle(mg_client.run_claim("ml"), output_dir=str(target)))
    fingerprint = mg_client._signer_fingerprint(bundle)
    assert fingerprint and len(fingerprint) == 64
    return bundle, fingerprint


# ---- mg.py verify: the verdict says what it does not cover -------------------

def test_not_checked_lines_name_only_skipped_checks():
    report = {"checks": [
        {"name": "manifest_integrity", "status": "pass"},
        {"name": "bundle_signature", "status": "skip", "details": "No signature file (skip)"},
        {"name": "temporal_commitment", "status": "skip"},
    ]}
    assert mg._not_checked_lines(report) == [
        "Not checked (2):",
        "  bundle signature: No signature file (skip)",
        "  temporal commitment",
    ]
    assert mg._not_checked_lines({"checks": [{"name": "manifest_integrity", "status": "pass"}]}) == []
    assert mg._not_checked_lines({}) == []


def test_verify_names_unchecked_layers_after_pass():
    result = _mg_verify("--pack", UNSIGNED_BUNDLE)
    assert result.returncode == 0
    assert result.stdout.strip() == "PASS"           # stdout stays the verdict alone
    assert "Not checked (2):" in result.stderr
    assert "bundle signature" in result.stderr and "temporal commitment" in result.stderr


def test_signature_without_fingerprint_is_named_as_not_checked(signed_bundle):
    bundle, _fingerprint = signed_bundle
    result = _mg_verify("--pack", bundle)
    assert result.returncode == 0 and result.stdout.strip() == "PASS"
    assert "Not checked (1):" in result.stderr
    assert "bundle signature: NOT VERIFIED" in result.stderr


def test_no_note_when_every_layer_was_checked(signed_bundle):
    bundle, fingerprint = signed_bundle
    result = _mg_verify("--pack", bundle, "--fingerprint", fingerprint)
    assert result.returncode == 0 and result.stdout.strip() == "PASS"
    assert "Not checked" not in result.stderr


def test_no_note_on_a_failing_pack(signed_bundle):
    bundle, _fingerprint = signed_bundle
    result = _mg_verify("--pack", bundle, "--fingerprint", "a" * 64)
    assert result.returncode == 1
    assert "PASS" not in result.stdout
    assert "Not checked" not in result.stderr


# ---- the domain demo ---------------------------------------------------------

def test_demo_prints_skip_not_pass_for_a_layer_with_nothing_to_check(capsys):
    mg_demo._print_layer_results([
        ("Layer 1 - SHA-256 Integrity", True, "All file hashes verified"),
        ("Layer 4 - Bundle Signature", True, "No signature file (skip)"),
        ("Layer 5 - Temporal Commitment", True, "NOT VERIFIED: nothing to compare"),
        ("Layer 2 - Semantic Verification", False, "Missing key"),
    ])
    lines = _plain(capsys.readouterr().out).splitlines()
    status = {line.split("] ", 1)[1]: line.split("]")[0].strip(" [") for line in lines if "] Layer" in line}
    assert status == {
        "Layer 1 - SHA-256 Integrity": "PASS",
        "Layer 4 - Bundle Signature": "SKIP",
        "Layer 5 - Temporal Commitment": "SKIP",
        "Layer 2 - Semantic Verification": "FAIL",
    }


def test_demo_output_and_receipt_state_which_layers_were_checked(tmp_path, capsys):
    """The proof-library archives are not signed: 3 of 5 layers are checked, and the demo says so."""
    assert mg_demo.run_domain_demo("materials", tmp_path) is True
    out = _plain(capsys.readouterr().out)
    assert out.count("[SKIP] Layer 4 - Bundle Signature") == 6
    assert out.count("[SKIP] Layer 5 - Temporal Commitment") == 6
    assert "[PASS] Layer 4" not in out and "[PASS] Layer 5" not in out
    assert out.count("Status:      PASS -- 3 of 5 verification layers checked") == 6

    receipt = (tmp_path / "materials_receipt.txt").read_text(encoding="utf-8")
    assert "All 6 claim(s) passed every layer that had something to check." in receipt
    assert "Layer 4 - Bundle Signature (6 of 6 bundle(s))" in receipt
    assert "Layer 5 - Temporal Commitment (6 of 6 bundle(s))" in receipt
    assert receipt.count("Layers checked: 3 of 5") == 6
    assert "5 independent" not in receipt
    assert "trust required" not in receipt.lower()


def test_demo_receipt_keeps_the_full_statement_when_all_five_layers_were_checked(tmp_path, monkeypatch, capsys):
    five = [(f"Layer {n}", True, "checked") for n in range(1, 6)]
    evidence = {"mtr_phase": "MTR-1", "result": {"pass": True}, "trace_root_hash": "ab" * 32}
    monkeypatch.setattr(mg_demo, "_extract_and_verify", lambda _zip: (True, five, evidence, None))
    assert mg_demo.run_domain_demo("materials", tmp_path) is True
    capsys.readouterr()
    receipt = (tmp_path / "materials_receipt.txt").read_text(encoding="utf-8")
    assert "verified through 5 independent cryptographic layers." in receipt
    assert "Not checked in this run" not in receipt
    assert receipt.count("Layers checked: 5 of 5") == 6


# ---- the onboarding flow -----------------------------------------------------

def test_onboarding_sentence_says_which_layers_were_checked():
    five = [(f"Layer {n}", True, "checked") for n in range(1, 6)]
    assert mg_onboard._layers_sentence(five) == "All 5 layers were checked and passed."
    partly = five[:3] + [("Layer 4 - Bundle Signature", True, "No signature file (skip)"),
                         ("Layer 5 - Temporal Commitment", True, "No temporal commitment (skip)")]
    sentence = mg_onboard._layers_sentence(partly)
    assert sentence.startswith("3 of 5 layers were checked and passed; not checked: "
                               "Layer 4 - Bundle Signature; Layer 5 - Temporal Commitment.")
    assert "All 5" not in sentence


def test_onboarding_reads_the_fingerprint_of_the_bundle_it_signed(signed_bundle, tmp_path):
    bundle, fingerprint = signed_bundle
    assert mg_onboard._signer_fingerprint(bundle) == fingerprint
    assert mg_onboard._signer_fingerprint(tmp_path / "missing") is None
    (tmp_path / "bundle_signature.json").write_text("not json", encoding="utf-8")
    assert mg_onboard._signer_fingerprint(tmp_path) is None


def test_onboarding_prints_skip_and_checks_its_own_signature(monkeypatch, tmp_path, capsys):
    from unittest.mock import MagicMock, patch
    monkeypatch.setattr(mg_onboard, "REPO_ROOT", tmp_path)
    (tmp_path / "reports").mkdir()
    results = [("Layer 1 - SHA-256 Integrity", True, "All file hashes verified"),
               ("Layer 4 - Bundle Signature", True, "No signature file (skip)")]
    verify = MagicMock(return_value=(True, results))
    claim = {"mtr_phase": "ML_BENCH-01", "result": {"pass": True}, "execution_trace": [],
             "trace_root_hash": "a" * 64}
    with patch("scripts.mg_client.run_claim", MagicMock(return_value=claim)), \
         patch("scripts.mg_client.create_bundle", MagicMock(return_value=str(tmp_path / "bundle"))), \
         patch("scripts.mg_client.verify_bundle", verify):
        outcome = mg_onboard.run_onboarding(
            api_key="fake-key", mock_mode=True,
            mock_input="I train neural networks for accuracy benchmarks",
            mock_responses=["Welcome.", "Explained."])
    out = _plain(capsys.readouterr().out)
    assert outcome["passed"] is True
    assert "[PASS] Layer 1 - SHA-256 Integrity" in out
    assert "[SKIP] Layer 4 - Bundle Signature" in out and "[PASS] Layer 4" not in out
    # the bundle is verified against the fingerprint of the key that signed it
    assert "fingerprint" in verify.call_args.kwargs


# ---- what the published archives report --------------------------------------

def test_published_claim_archives_report_three_layers_checked_two_skipped():
    """README.md and proof_library/README.md state this; keep them true."""
    archives = sorted(p for p in PROOF_BUNDLES.glob("*.zip") if p.name != LEGACY_ARCHIVE)
    assert len(archives) == 20
    for archive in archives:
        with sv.bundle_directory(archive) as bundle:
            ok, results = sv.verify_bundle(bundle)
        assert ok, archive.name
        assert [sv.layer_status(passed, detail) for _name, passed, detail in results] == \
            ["pass", "pass", "pass", "skip", "skip"], archive.name


def test_the_early_format_archive_is_rejected_and_documented():
    result = _mg_verify("--pack", PROOF_BUNDLES / LEGACY_ARCHIVE)
    assert result.returncode == 1 and "protocol_version" in result.stdout
    with zipfile.ZipFile(PROOF_BUNDLES / LEGACY_ARCHIVE) as archive:
        assert "protocol_version" not in archive.read("pack_manifest.json").decode("utf-8")
    note = (REPO_ROOT / "proof_library" / "README.md").read_text(encoding="utf-8")
    assert LEGACY_ARCHIVE in note and "protocol_version" in note
