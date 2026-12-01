#!/usr/bin/env python3
"""
in-toto / DSSE export of a bundle (scripts/mg_intoto.py).

The export wraps a bundle that already verifies into an in-toto Statement v1
inside a DSSE envelope signed with Ed25519. These tests check the format
against the DSSE specification, the round trip, and the ways an envelope or
its bundle can be tampered with.
"""

import base64
import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from scripts.mg import _verify_pack  # noqa: E402
from scripts.mg_ed25519 import generate_key_files  # noqa: E402
from scripts.mg_intoto import (  # noqa: E402
    PAYLOAD_TYPE,
    PREDICATE_TYPE,
    STATEMENT_TYPE,
    InTotoExportError,
    default_output_path,
    export_envelope,
    pae,
    root_hash_of_subjects,
    verify_envelope,
    write_envelope,
)


def _make_pack(pack_dir: Path, files=None) -> Path:
    """Build a minimal bundle that passes `mg.py verify --pack`."""
    files = files or {"evidence/result.json": b'{"value": 1.25}\n', "notes.txt": b"measured\n"}
    entries = []
    for relpath, data in files.items():
        path = pack_dir / relpath
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        entries.append({"relpath": relpath, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)})
    lines = "\n".join(f"{e['relpath']}:{e['sha256']}" for e in sorted(entries, key=lambda e: e["relpath"]))
    manifest = {
        "protocol_version": 1,
        "pack_version": "1",
        "files": entries,
        "root_hash": hashlib.sha256(lines.encode("utf-8")).hexdigest(),
    }
    (pack_dir / "pack_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return pack_dir


@pytest.fixture
def pack(tmp_path):
    return _make_pack(tmp_path / "bundle")


@pytest.fixture
def key(tmp_path):
    key_path = tmp_path / "keys" / "signing_key.json"
    data = generate_key_files(key_path)
    return key_path, data["public_key_hex"]


def _statement(envelope) -> dict:
    return json.loads(base64.b64decode(envelope["payload"]))


def test_pae_matches_the_dsse_specification_example():
    # Example from the DSSE protocol document.
    assert pae("http://example.com/HelloWorld", b"hello world") == (
        b"DSSEv1 29 http://example.com/HelloWorld 11 hello world"
    )


def test_fixture_pack_verifies_with_the_core_verifier(pack):
    ok, message, _ = _verify_pack(pack)
    assert ok, message


def test_export_then_verify_round_trip(pack, key):
    key_path, public_key_hex = key
    envelope = export_envelope(pack, key_path)
    ok, message, statement = verify_envelope(envelope, public_key_hex, pack)
    assert ok, message
    assert statement["predicate"]["fileCount"] == 2


def test_statement_is_intoto_v1_with_sha256_subjects(pack, key):
    envelope = export_envelope(pack, key[0])
    assert envelope["payloadType"] == PAYLOAD_TYPE == "application/vnd.in-toto+json"
    statement = _statement(envelope)
    assert statement["_type"] == STATEMENT_TYPE == "https://in-toto.io/Statement/v1"
    assert statement["predicateType"] == PREDICATE_TYPE
    names = [s["name"] for s in statement["subject"]]
    assert names == sorted(names) == ["evidence/result.json", "notes.txt"]
    for subject in statement["subject"]:
        assert subject["digest"]["sha256"] == hashlib.sha256((pack / subject["name"]).read_bytes()).hexdigest()


def test_root_hash_is_recomputable_from_the_subjects(pack, key):
    statement = _statement(export_envelope(pack, key[0]))
    manifest = json.loads((pack / "pack_manifest.json").read_text(encoding="utf-8"))
    assert statement["predicate"]["rootHash"] == manifest["root_hash"]
    assert root_hash_of_subjects(statement["subject"]) == manifest["root_hash"]


def test_tampered_payload_fails(pack, key):
    key_path, public_key_hex = key
    envelope = export_envelope(pack, key_path)
    statement = _statement(envelope)
    statement["subject"][0]["digest"]["sha256"] = "0" * 64
    envelope["payload"] = base64.b64encode(json.dumps(statement).encode("utf-8")).decode("ascii")
    ok, message, _ = verify_envelope(envelope, public_key_hex)
    assert not ok and "signature" in message


def test_wrong_public_key_fails(pack, key, tmp_path):
    envelope = export_envelope(pack, key[0])
    other = generate_key_files(tmp_path / "other" / "signing_key.json")
    ok, _, _ = verify_envelope(envelope, other["public_key_hex"])
    assert not ok


def test_relabelled_payload_type_fails(pack, key):
    key_path, public_key_hex = key
    envelope = export_envelope(pack, key_path)
    envelope["payloadType"] = "application/json"
    ok, message, _ = verify_envelope(envelope, public_key_hex)
    assert not ok and "payloadType" in message


def test_keyid_is_a_hint_and_is_never_trusted(pack, key, tmp_path):
    key_path, public_key_hex = key
    envelope = export_envelope(pack, key_path)
    assert envelope["signatures"][0]["keyid"] == hashlib.sha256(bytes.fromhex(public_key_hex)).hexdigest()
    envelope["signatures"][0]["keyid"] = "f" * 64
    assert verify_envelope(envelope, public_key_hex)[0]
    # an attacker's signature under the honest keyid does not verify with the honest key
    attacker = generate_key_files(tmp_path / "attacker" / "signing_key.json")
    forged = export_envelope(pack, tmp_path / "attacker" / "signing_key.json")
    forged["signatures"][0]["keyid"] = hashlib.sha256(bytes.fromhex(public_key_hex)).hexdigest()
    assert not verify_envelope(forged, public_key_hex)[0]
    assert verify_envelope(forged, attacker["public_key_hex"])[0]


def test_malformed_envelopes_are_rejected_not_crashed(pack, key):
    key_path, public_key_hex = key
    good = export_envelope(pack, key_path)
    bad_payload = dict(good, payload=good["payload"][:-4] + "!!!!")
    bad_sig = dict(good, signatures=[{"keyid": "x", "sig": "not base64 !!"}])
    for envelope in (None, [], {}, dict(good, signatures=[]), bad_payload, bad_sig):
        ok, message, statement = verify_envelope(envelope, public_key_hex)
        assert not ok and message and statement is None
    assert not verify_envelope(good, "zz")[0]
    assert not verify_envelope(good, "00" * 31)[0]


def test_verify_against_bundle_detects_a_modified_file(pack, key):
    key_path, public_key_hex = key
    envelope = export_envelope(pack, key_path)
    (pack / "notes.txt").write_bytes(b"changed after signing\n")
    assert verify_envelope(envelope, public_key_hex)[0]  # the envelope alone is still intact
    ok, message, _ = verify_envelope(envelope, public_key_hex, pack)
    assert not ok and "notes.txt" in message


def test_verify_against_a_different_bundle_fails(pack, key, tmp_path):
    key_path, public_key_hex = key
    envelope = export_envelope(pack, key_path)
    other = _make_pack(tmp_path / "other_bundle", {"notes.txt": b"another result\n"})
    ok, message, _ = verify_envelope(envelope, public_key_hex, other)
    assert not ok and "root_hash" in message


def test_export_refuses_a_bundle_that_does_not_verify(pack, key):
    (pack / "notes.txt").write_bytes(b"tampered before export\n")
    with pytest.raises(InTotoExportError, match="does not verify"):
        export_envelope(pack, key[0])


def test_export_needs_an_ed25519_private_key(pack, key, tmp_path):
    key_path, _ = key
    with pytest.raises(InTotoExportError, match="private key"):
        export_envelope(pack, key_path.parent / "signing_key.pub.json")
    hmac_key = tmp_path / "hmac.json"
    hmac_key.write_text(json.dumps({"version": "hmac-sha256-v1", "key_hex": "00" * 32}), encoding="utf-8")
    with pytest.raises(InTotoExportError, match="Ed25519"):
        export_envelope(pack, hmac_key)


def test_envelope_is_written_outside_the_bundle_and_bundle_still_verifies(pack, key):
    key_path, public_key_hex = key
    out = write_envelope(pack, key_path)
    assert out == default_output_path(pack) and out.parent == pack.parent
    assert _verify_pack(pack)[0], "export must not add files to the pack (FAULT_012)"
    assert verify_envelope(json.loads(out.read_text(encoding="utf-8")), public_key_hex, pack)[0]
    with pytest.raises(InTotoExportError, match="outside"):
        write_envelope(pack, key_path, pack / "inside.intoto.json")
    assert not (pack / "inside.intoto.json").exists()


def test_existing_temporal_and_signature_metadata_are_carried(pack, key):
    key_path, public_key_hex = key
    root_hash = json.loads((pack / "pack_manifest.json").read_text(encoding="utf-8"))["root_hash"]
    (pack / "bundle_signature.json").write_text(
        json.dumps({"version": "ed25519-v1", "signed_root_hash": root_hash,
                    "signature": "ab" * 64, "key_fingerprint": "cd" * 32}),
        encoding="utf-8",
    )
    statement = _statement(export_envelope(pack, key_path))
    assert statement["predicate"]["bundleSignature"] == {"version": "ed25519-v1", "key_fingerprint": "cd" * 32}
    # metadata about another root hash is not carried
    (pack / "bundle_signature.json").write_text(
        json.dumps({"version": "ed25519-v1", "signed_root_hash": "0" * 64, "key_fingerprint": "cd" * 32}),
        encoding="utf-8",
    )
    assert "bundleSignature" not in _statement(export_envelope(pack, key_path))["predicate"]
    assert "temporalCommitment" not in _statement(export_envelope(pack, key_path))["predicate"]


def test_cli_export_and_verify(pack, key, tmp_path):
    key_path, _ = key
    script = str(_ROOT / "scripts" / "mg_intoto.py")
    out = tmp_path / "out" / "bundle.intoto.json"
    exported = subprocess.run(
        [sys.executable, script, "export", "--pack", str(pack), "--key", str(key_path), "--out", str(out)],
        capture_output=True, text=True, stdin=subprocess.DEVNULL,
    )
    assert exported.returncode == 0, exported.stdout + exported.stderr
    pub = str(key_path.parent / "signing_key.pub.json")
    verified = subprocess.run(
        [sys.executable, script, "verify", "--envelope", str(out), "--pubkey", pub, "--pack", str(pack)],
        capture_output=True, text=True, stdin=subprocess.DEVNULL,
    )
    assert verified.returncode == 0 and verified.stdout.strip() == "PASS"
    (pack / "notes.txt").write_bytes(b"changed\n")
    failed = subprocess.run(
        [sys.executable, script, "verify", "--envelope", str(out), "--pubkey", pub, "--pack", str(pack)],
        capture_output=True, text=True, stdin=subprocess.DEVNULL,
    )
    assert failed.returncode == 1 and failed.stdout.startswith("FAIL")
