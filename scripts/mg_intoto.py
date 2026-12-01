#!/usr/bin/env python3
"""
MetaGenesis Core -- in-toto / DSSE export

Exports a verified bundle as an in-toto Statement v1 inside a DSSE envelope
signed with Ed25519, so that tools from the in-toto / SLSA / Sigstore
ecosystem can carry it and check its signature.

WHAT THIS IS:
  An export of a bundle that already verifies. The bundle's own five layers
  stay authoritative; the envelope is not a sixth layer and does not replace
  `mg.py verify`.

WHAT IS ATTESTED:
  subject    -- every file listed in pack_manifest.json, by SHA-256
  predicate  -- the bundle root hash (recomputable from the subjects), the
                protocol version, and, when present, the temporal commitment
                and the existing bundle signature metadata

WHAT IS NOT ATTESTED:
  That the numbers inside the bundle are correct (FAULT_006). The envelope
  says who signed which bytes, not whether a result is true.

FORMATS:
  Statement  https://in-toto.io/Statement/v1
  Envelope   DSSE v1, payloadType application/vnd.in-toto+json
  Signature  Ed25519 over PAE(payloadType, payload), RFC 8032

The envelope is written next to the bundle directory, never inside it: a file
added to a pack after its manifest was built is rejected as smuggled
(FAULT_012).

STDLIB ONLY. Uses the repository's pure-Python Ed25519.

Usage:
  python scripts/mg_intoto.py export --pack <dir> --key signing_key.json [--out file]
  python scripts/mg_intoto.py verify --envelope <file> --pubkey key.pub.json [--pack <dir>]
"""

import argparse
import base64
import binascii
import hashlib
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.mg_ed25519 import sign as _ed25519_sign  # noqa: E402
from scripts.mg_ed25519 import verify as _ed25519_verify  # noqa: E402

PAYLOAD_TYPE = "application/vnd.in-toto+json"
STATEMENT_TYPE = "https://in-toto.io/Statement/v1"
PREDICATE_TYPE = "https://metagenesis-core.dev/attestation/bundle/v0.1"
ED25519_KEY_VERSION = "ed25519-v1"


class InTotoExportError(ValueError):
    """The bundle cannot be exported, or the key cannot sign."""


# ---------------------------------------------------------------------------
# DSSE
# ---------------------------------------------------------------------------

def pae(payload_type: str, payload: bytes) -> bytes:
    """DSSE v1 pre-authentication encoding.

    PAE(type, body) = "DSSEv1" SP LEN(type) SP type SP LEN(body) SP body
    The signature covers the payload type as well as the payload, so an
    envelope cannot be re-labelled as another kind of document.
    """
    type_bytes = payload_type.encode("utf-8")
    return b" ".join(
        [b"DSSEv1", str(len(type_bytes)).encode("ascii"), type_bytes,
         str(len(payload)).encode("ascii"), payload]
    )


def _b64decode_strict(text) -> bytes:
    if not isinstance(text, str):
        raise ValueError("expected a base64 string")
    return base64.b64decode(text.encode("ascii"), validate=True)


# ---------------------------------------------------------------------------
# Statement
# ---------------------------------------------------------------------------

def root_hash_of_subjects(subjects) -> str:
    """Recompute the bundle root hash from in-toto subjects.

    Same formula as pack_manifest.json: SHA-256 over the sorted lines
    "<relpath>:<sha256>" joined by newlines.
    """
    lines = "\n".join(
        f"{s['name']}:{s['digest']['sha256']}"
        for s in sorted(subjects, key=lambda s: s["name"])
    )
    return hashlib.sha256(lines.encode("utf-8")).hexdigest()


def _optional_json(path: Path):
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    return data if isinstance(data, dict) else None


def build_statement(pack_dir: Path) -> dict:
    """Build the in-toto Statement for a bundle that verifies."""
    from scripts.mg import _verify_pack

    pack_dir = Path(pack_dir)
    ok, message, _report = _verify_pack(pack_dir)
    if not ok:
        raise InTotoExportError(f"bundle does not verify, nothing exported: {message}")

    manifest = json.loads((pack_dir / "pack_manifest.json").read_text(encoding="utf-8"))
    root_hash = manifest["root_hash"]
    subjects = [
        {"name": entry["relpath"], "digest": {"sha256": entry["sha256"]}}
        for entry in sorted(manifest["files"], key=lambda e: e["relpath"])
    ]
    if not subjects:
        raise InTotoExportError("bundle lists no files, nothing to attest")

    predicate = {
        "protocol": {
            "name": "MetaGenesis Verification Protocol",
            "protocolVersion": manifest.get("protocol_version"),
            "packVersion": manifest.get("pack_version"),
        },
        "rootHash": root_hash,
        "fileCount": len(subjects),
    }

    temporal = _optional_json(pack_dir / "temporal_commitment.json")
    if temporal and temporal.get("root_hash") == root_hash:
        predicate["temporalCommitment"] = {
            key: temporal[key]
            for key in ("version", "temporal_binding", "beacon_timestamp",
                        "beacon_pulse_uri", "beacon_status")
            if key in temporal
        }

    signature = _optional_json(pack_dir / "bundle_signature.json")
    if signature and signature.get("signed_root_hash") == root_hash:
        predicate["bundleSignature"] = {
            key: signature[key]
            for key in ("version", "key_fingerprint")
            if key in signature
        }

    return {
        "_type": STATEMENT_TYPE,
        "subject": subjects,
        "predicateType": PREDICATE_TYPE,
        "predicate": predicate,
    }


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

def _load_private_key(key_path: Path) -> dict:
    try:
        key = json.loads(Path(key_path).read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise InTotoExportError(f"cannot load key from {key_path}: {exc}")
    if not isinstance(key, dict) or key.get("version") != ED25519_KEY_VERSION:
        raise InTotoExportError("in-toto export needs an Ed25519 key (version ed25519-v1)")
    if "private_key_hex" not in key:
        raise InTotoExportError("in-toto export needs the private key file, not the .pub.json")
    return key


def export_envelope(pack_dir: Path, key_path: Path) -> dict:
    """Return the DSSE envelope for the bundle, signed with the Ed25519 key."""
    key = _load_private_key(key_path)
    statement = build_statement(pack_dir)
    payload = json.dumps(statement, sort_keys=True, separators=(",", ":")).encode("utf-8")
    signature = _ed25519_sign(bytes.fromhex(key["private_key_hex"]), pae(PAYLOAD_TYPE, payload))
    public_key = bytes.fromhex(key["public_key_hex"])
    return {
        "payload": base64.b64encode(payload).decode("ascii"),
        "payloadType": PAYLOAD_TYPE,
        "signatures": [
            {
                "keyid": hashlib.sha256(public_key).hexdigest(),
                "sig": base64.b64encode(signature).decode("ascii"),
            }
        ],
    }


def default_output_path(pack_dir: Path) -> Path:
    """Sibling of the bundle directory: <pack>.intoto.json, never inside the pack."""
    pack_dir = Path(pack_dir).resolve()
    return pack_dir.parent / f"{pack_dir.name}.intoto.json"


def write_envelope(pack_dir: Path, key_path: Path, out_path: Path = None) -> Path:
    pack_dir = Path(pack_dir)
    out_path = Path(out_path) if out_path else default_output_path(pack_dir)
    try:
        out_path.resolve().relative_to(pack_dir.resolve())
    except ValueError:
        pass
    else:
        raise InTotoExportError("the envelope must be written outside the bundle directory")
    envelope = export_envelope(pack_dir, key_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(envelope, indent=2) + "\n", encoding="utf-8")
    return out_path


# ---------------------------------------------------------------------------
# Verify
# ---------------------------------------------------------------------------

def verify_envelope(envelope, public_key_hex: str, pack_dir: Path = None):
    """Verify a DSSE envelope produced by this exporter.

    Returns (ok, message, statement_or_None). The key is supplied by the
    verifier; the envelope's keyid is a hint and is never trusted.
    With pack_dir, the subjects are also checked against the bundle on disk.
    """
    if not isinstance(envelope, dict):
        return False, "envelope is not a JSON object", None
    if envelope.get("payloadType") != PAYLOAD_TYPE:
        return False, f"unexpected payloadType: {envelope.get('payloadType')!r}", None
    signatures = envelope.get("signatures")
    if not isinstance(signatures, list) or not signatures:
        return False, "envelope has no signatures", None
    try:
        payload = _b64decode_strict(envelope.get("payload"))
    except (ValueError, binascii.Error, UnicodeEncodeError):
        return False, "payload is not valid base64", None
    try:
        public_key = bytes.fromhex(public_key_hex)
    except (TypeError, ValueError):
        return False, "public key is not valid hex", None
    if len(public_key) != 32:
        return False, "public key must be 32 bytes", None

    message = pae(PAYLOAD_TYPE, payload)
    signed = False
    for entry in signatures:
        if not isinstance(entry, dict):
            continue
        try:
            sig = _b64decode_strict(entry.get("sig"))
        except (ValueError, binascii.Error, UnicodeEncodeError):
            continue
        if len(sig) == 64 and _ed25519_verify(public_key, message, sig):
            signed = True
            break
    if not signed:
        return False, "no signature verifies with the supplied public key", None

    try:
        statement = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return False, "payload is not JSON", None
    if not isinstance(statement, dict) or statement.get("_type") != STATEMENT_TYPE:
        return False, "payload is not an in-toto Statement v1", None
    if statement.get("predicateType") != PREDICATE_TYPE:
        return False, f"unexpected predicateType: {statement.get('predicateType')!r}", None

    subjects = statement.get("subject")
    if not isinstance(subjects, list) or not subjects:
        return False, "statement has no subjects", None
    names = []
    for subject in subjects:
        digest = subject.get("digest") if isinstance(subject, dict) else None
        if (not isinstance(digest, dict) or not isinstance(subject.get("name"), str)
                or not isinstance(digest.get("sha256"), str)):
            return False, "malformed subject", None
        names.append(subject["name"])
    if len(set(names)) != len(names):
        return False, "duplicate subject name", None

    predicate = statement.get("predicate")
    if not isinstance(predicate, dict):
        return False, "statement has no predicate", None
    if predicate.get("rootHash") != root_hash_of_subjects(subjects):
        return False, "rootHash does not match the subjects", None

    if pack_dir is not None:
        pack_dir = Path(pack_dir)
        manifest = _optional_json(pack_dir / "pack_manifest.json")
        if manifest is None:
            return False, "pack_manifest.json not found or unreadable", None
        if manifest.get("root_hash") != predicate["rootHash"]:
            return False, "bundle root_hash differs from the attested rootHash", None
        for subject in subjects:
            name = subject["name"]
            if ".." in name or name.startswith("/"):
                return False, f"invalid subject name: {name}", None
            path = pack_dir / name
            if not path.is_file():
                return False, f"attested file missing from bundle: {name}", None
            if hashlib.sha256(path.read_bytes()).hexdigest() != subject["digest"]["sha256"]:
                return False, f"SHA256 mismatch: {name}", None

    return True, "PASS", statement


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def cmd_export(args) -> int:
    try:
        out = write_envelope(Path(args.pack), Path(args.key), Path(args.out) if args.out else None)
    except InTotoExportError as exc:
        print(f"FAIL: {exc}")
        return 1
    print(f"PASS: in-toto envelope written to {out}")
    return 0


def cmd_verify(args) -> int:
    try:
        envelope = json.loads(Path(args.envelope).read_text(encoding="utf-8"))
        pub = json.loads(Path(args.pubkey).read_text(encoding="utf-8"))
        public_key_hex = pub["public_key_hex"]
    except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
        print(f"FAIL: cannot read envelope or public key: {exc}")
        return 1
    ok, message, _statement = verify_envelope(
        envelope, public_key_hex, Path(args.pack) if args.pack else None
    )
    print("PASS" if ok else f"FAIL: {message}")
    return 0 if ok else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="mg_intoto", description="in-toto / DSSE export of a bundle")
    sub = ap.add_subparsers(dest="cmd", required=True)

    ex = sub.add_parser("export", help="export a verified bundle as a signed DSSE envelope")
    ex.add_argument("--pack", required=True, help="bundle directory")
    ex.add_argument("--key", required=True, help="Ed25519 private key file (ed25519-v1)")
    ex.add_argument("--out", help="output file (default: <pack>.intoto.json next to the bundle)")
    ex.set_defaults(func=cmd_export)

    ve = sub.add_parser("verify", help="verify a DSSE envelope produced by export")
    ve.add_argument("--envelope", required=True)
    ve.add_argument("--pubkey", required=True, help="Ed25519 public key file (.pub.json)")
    ve.add_argument("--pack", help="also check the subjects against this bundle directory")
    ve.set_defaults(func=cmd_verify)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
