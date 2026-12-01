#!/usr/bin/env python3
"""
MetaGenesis Core -- Standalone Bundle Verifier
===============================================
SHIP THIS FILE WITH EVERY BUNDLE.

A single file, zero dependencies, offline verifier for MetaGenesis bundles.
Any third party can verify a bundle without installing MetaGenesis Core,
without network access, without trusting the bundle creator.

Usage:
    python mg_verify_standalone.py bundle/
    python mg_verify_standalone.py bundle/ --fingerprint <signer fingerprint>
    python mg_verify_standalone.py bundle/ --key signer.pub.json
    python mg_verify_standalone.py bundle/ --json report.json
    python mg_verify_standalone.py bundle/ --receipt

Verifies:
    Layer 1 -- SHA-256 file integrity (every listed file matches the manifest;
               a file that the manifest does not list is rejected)
    Layer 2 -- Semantic verification (evidence structure is valid)
    Layer 3 -- Step Chain integrity (execution trace hash chain unbroken)
    Layer 4 -- Bundle signature, against a key or fingerprint that YOU supply
               with --key or --fingerprint. A key is never read from inside
               the bundle. Without one the layer is reported as not checked.
    Layer 5 -- Temporal commitment (pre-commitment hash consistency)

A layer that had nothing to check, or could not check, is printed as SKIP,
never as PASS.

Exit code: 0 = PASS, 1 = FAIL

Protocol: MetaGenesis Verification Protocol (MVP) v1.0
PPA: USPTO #63/996,819 | Inventor: Yehor Bazhynov
"""

import contextlib
import hashlib
import hmac
import io
import json
import os
import shutil
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

# Fix Windows encoding (cp1252 -> utf-8)
if sys.stdout.encoding != "utf-8":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
if sys.stderr.encoding != "utf-8":
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

__version__ = "1.1.0"
MINIMUM_PROTOCOL_VERSION = 1

# Files that live outside the manifest, at the bundle root only. Any other file
# that pack_manifest.json does not list fails Layer 1 (same rule as
# scripts/mg.py, FAULT_012).
PACK_META_FILES = frozenset({
    "pack_manifest.json",
    "bundle_signature.json",
    "temporal_commitment.json",
})

NOT_VERIFIED = "NOT VERIFIED"


def layer_status(passed, detail):
    """Return 'fail', 'skip' or 'pass' for one layer result.

    A layer that did not fail but checked nothing (no file to check, or a
    signature with no key supplied) is 'skip'. It is never shown as passed.
    """
    if not passed:
        return "fail"
    text = str(detail)
    if text.startswith(NOT_VERIFIED) or text.rstrip().endswith("(skip)"):
        return "skip"
    return "pass"


def _is_hex64(value):
    return (isinstance(value, str) and len(value) == 64
            and all(c in "0123456789abcdef" for c in value))

# ---- Physical anchor mapping (for receipts) --------------------------------

PHYSICAL_ANCHORS = {
    "MTR-1": "E = 70 GPa (aluminum, NIST measured)",
    "MTR-2": "k = 5.0 W/(m*K) (thermal conductivity, NIST measured)",
    "MTR-3": "k = 5.0 W/(m*K) (thermal multilayer, NIST measured)",
    "MTR-4": "E = 114 GPa (titanium Ti-6Al-4V, NIST measured)",
    "MTR-5": "E = 193 GPa (stainless steel SS316L, NIST measured)",
    "MTR-6": "k = 401 W/(m*K) (copper conductivity, NIST measured)",
    "PHYS-01": "kB = 1.380649e-23 J/K (SI 2019, exact, zero uncertainty)",
    "PHYS-02": "NA = 6.02214076e23 mol-1 (SI 2019, exact, zero uncertainty)",
    "DT-FEM-01": "MTR-1 anchor (E = 70 GPa aluminum)",
    "DRIFT-01": "MTR-1 anchor (drift monitoring)",
    "DT-CALIB-LOOP-01": "DRIFT-01 anchor (convergence chain)",
}


# ---- Bundle location -------------------------------------------------------

@contextlib.contextmanager
def bundle_directory(path):
    """Yield the directory of a bundle given as a directory or as a .zip file.

    A zip is extracted into a temporary directory, which is removed afterwards.
    Members with an absolute path or a '..' component are refused. A zip that
    holds the bundle inside one top-level folder is accepted as well.
    Raises ValueError if the path is neither a directory nor a zip file.
    """
    path = Path(path)
    if path.is_dir():
        yield path
        return
    if not path.is_file() or not zipfile.is_zipfile(path):
        raise ValueError(f"Not a bundle directory or a zip file: {path}")

    tmp = Path(tempfile.mkdtemp(prefix="mg_bundle_zip_"))
    try:
        with zipfile.ZipFile(path) as zf:
            for name in zf.namelist():
                norm = name.replace("\\", "/")
                if (norm.startswith("/") or ".." in norm.split("/")
                        or (len(norm) > 1 and norm[1] == ":")):
                    raise ValueError(f"Unsafe path in zip: {name}")
            zf.extractall(tmp)
        root = tmp
        if not (root / "pack_manifest.json").exists():
            entries = list(root.iterdir())
            if len(entries) == 1 and entries[0].is_dir():
                root = entries[0]
        yield root
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---- Layer 1: SHA-256 Integrity -------------------------------------------

def verify_layer1_integrity(bundle_dir):
    """Verify SHA-256 integrity of all files against pack_manifest.json.

    Returns (passed, message, manifest_dict_or_None).
    """
    manifest_path = bundle_dir / "pack_manifest.json"
    if not manifest_path.exists():
        return False, "pack_manifest.json not found", None

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return False, f"Failed to load manifest: {exc}", None

    for key in ("files", "root_hash"):
        if key not in manifest:
            return False, f"Manifest missing required key: {key}", None

    # Protocol version check (prevents rollback attacks)
    pv = manifest.get("protocol_version")
    if pv is None:
        return False, "Manifest missing protocol_version", None
    if not isinstance(pv, int):
        return False, f"protocol_version must be integer, got {type(pv).__name__}", None
    if pv < MINIMUM_PROTOCOL_VERSION:
        return False, f"protocol_version {pv} < minimum {MINIMUM_PROTOCOL_VERSION}", None

    # Verify each file hash
    for entry in manifest["files"]:
        relpath = entry.get("relpath", "")
        if ".." in relpath or relpath.startswith("/"):
            return False, f"Invalid path in manifest: {relpath}", None

        fp = bundle_dir / relpath
        if not fp.exists():
            return False, f"File missing: {relpath}", None

        # Reject symlinks (prevents symlink-based information disclosure)
        if fp.is_symlink():
            return False, f"Symlink not allowed: {relpath}", None

        actual_sha = hashlib.sha256(fp.read_bytes()).hexdigest()
        expected_sha = entry.get("sha256", "")
        if actual_sha != expected_sha:
            return False, f"SHA-256 mismatch: {relpath}", None

    # Verify root hash
    lines = "\n".join(
        f"{e['relpath']}:{e['sha256']}"
        for e in sorted(manifest["files"], key=lambda x: x["relpath"])
    )
    actual_root = hashlib.sha256(lines.encode("utf-8")).hexdigest()
    if actual_root != manifest.get("root_hash", ""):
        return False, "Root hash mismatch", None

    # A file that is in the bundle but not in the manifest was never hashed.
    # Reject it (same rule and same three exceptions as scripts/mg.py).
    listed = {e.get("relpath", "") for e in manifest["files"]}
    for fp in sorted(bundle_dir.rglob("*")):
        if not fp.is_file():
            continue
        rel = fp.relative_to(bundle_dir).as_posix()
        if rel in listed or rel in PACK_META_FILES:
            continue
        return False, f"Unlisted file in pack (smuggled): {rel}", None

    return True, "All file hashes verified", manifest


# ---- Layer 2: Semantic Verification ----------------------------------------

def verify_layer2_semantic(bundle_dir):
    """Verify semantic structure of evidence artifacts.

    A bundle carries evidence.json (SDK / mg_client format), an
    evidence_index.json with run artifacts (mg.py pack format), or both.
    Every form that is present is checked.

    Returns (passed, message, claim_info_dict_or_None).
    """
    evidence_path = bundle_dir / "evidence.json"
    index_path = bundle_dir / "evidence_index.json"
    if not evidence_path.exists() and not index_path.exists():
        return True, "No evidence file present (skip)", None

    messages = []
    claim_info = None
    if evidence_path.exists():
        ok, msg, claim_info = _verify_evidence_json(evidence_path)
        if not ok:
            return False, msg, None
        messages.append(msg)
    if index_path.exists():
        ok, msg, index_info = _verify_evidence_index(bundle_dir, index_path)
        if not ok:
            return False, msg, None
        messages.append(msg)
        if claim_info is None:
            claim_info = index_info
    return True, "; ".join(messages), claim_info


def _verify_evidence_json(evidence_path):
    """Verify a single evidence.json file (SDK / mg_client format)."""
    try:
        evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return False, f"Invalid evidence.json: {exc}", None
    if not isinstance(evidence, dict):
        return False, "evidence.json must be an object", None

    for key in ("mtr_phase", "execution_trace", "trace_root_hash"):
        if key not in evidence:
            return False, f"evidence.json missing required key: {key}", None

    claim_id = evidence["mtr_phase"]
    if not isinstance(claim_id, str) or not claim_id:
        return False, "evidence.json mtr_phase must be a non-empty string", None
    if evidence["execution_trace"] is None or evidence["trace_root_hash"] is None:
        return False, "evidence.json execution_trace and trace_root_hash must not be null", None

    return True, f"Claim {claim_id} verified", {
        "claim_id": claim_id,
        "evidence": evidence,
    }


def _verify_evidence_index(bundle_dir, index_path):
    """Verify evidence_index.json (mg.py pack format).

    The rules are those of _verify_semantic in scripts/mg.py, so that both
    verifiers give the same verdict on the same bundle.
    """
    try:
        index = json.loads(index_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return False, f"Invalid evidence_index.json: {exc}", None

    if not isinstance(index, dict):
        return False, "evidence_index.json must be an object", None

    first_claim_info = None

    for claim_id, entry in index.items():
        if not isinstance(entry, dict):
            continue

        job_kind = entry.get("job_kind", "")

        for mode in ("normal", "canary"):
            bundle = entry.get(mode)
            if not bundle:
                continue
            if not isinstance(bundle, dict):
                return False, f"evidence_index[{claim_id}].{mode} must be an object", None

            run_rel = bundle.get("run_relpath", "")
            ledger_rel = bundle.get("ledger_relpath", "")
            if not run_rel or not ledger_rel:
                return False, f"evidence_index[{claim_id}].{mode} missing relpath", None

            run_path = bundle_dir / run_rel
            ledger_path = bundle_dir / ledger_rel
            if not run_path.exists():
                return False, f"Run artifact missing: {run_rel}", None
            if not ledger_path.exists() or ledger_path.stat().st_size == 0:
                return False, f"Ledger snapshot missing or empty: {ledger_rel}", None

            try:
                art = json.loads(run_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError) as exc:
                return False, f"Invalid run artifact {run_rel}: {exc}", None
            if not isinstance(art, dict):
                return False, f"Run artifact {run_rel} must be an object", None

            for key in ("trace_id", "job_snapshot", "canary_mode"):
                if key not in art:
                    return False, f"Run artifact {run_rel} missing: {key}", None

            snap = art.get("job_snapshot", {})
            if not isinstance(snap, dict):
                return False, f"Run artifact {run_rel} job_snapshot must be an object", None
            domain = snap.get("result", {})
            if not isinstance(domain, dict):
                return False, f"Run artifact {run_rel} job_snapshot.result must be an object", None
            if "mtr_phase" not in domain:
                return False, f"Run artifact {run_rel} missing mtr_phase", None
            if domain.get("mtr_phase") is None or domain["mtr_phase"] == "":
                return False, f"Run artifact {run_rel} mtr_phase must be a non-empty string", None
            if not job_kind:
                return False, f"evidence_index[{claim_id}] missing job_kind", None
            payload = snap.get("payload", {})
            if not isinstance(payload, dict) or payload.get("kind") != job_kind:
                return False, (f"Run artifact {run_rel} payload.kind does not match "
                               f"evidence_index job_kind"), None
            if art.get("canary_mode") != (mode == "canary"):
                return False, (f"Run artifact {run_rel} canary_mode must be "
                               f"{mode == 'canary'} for {mode} bundle"), None

            inputs = domain.get("inputs", {})
            ds = inputs.get("dataset") if isinstance(inputs, dict) else {}
            if ds and isinstance(ds, dict):
                sha = ds.get("sha256", "")
                if sha and not _is_hex64(sha):
                    return False, f"Run artifact {run_rel} inputs.dataset.sha256 must be 64 hex chars", None

            result_block = domain.get("result", {})
            if isinstance(result_block, dict):
                for thresh_key in ("rel_err_threshold", "convergence_threshold",
                                   "drift_threshold_pct"):
                    thresh_val = result_block.get(thresh_key)
                    if thresh_val is not None and thresh_val <= 0:
                        return False, (f"Run artifact {run_rel} {thresh_key} must be "
                                       f"positive, got {thresh_val}"), None
                uq = result_block.get("uncertainty")
                if uq is not None and isinstance(uq, dict):
                    for k in ("ci_low", "ci_high", "stability_score"):
                        if k not in uq:
                            return False, f"Run artifact {run_rel} uncertainty missing {k}", None
                    if uq.get("ci_low", 0) >= uq.get("ci_high", 0):
                        return False, f"Run artifact {run_rel} uncertainty: ci_low must be < ci_high", None
                    if not (0 <= uq.get("stability_score", -1) <= 1):
                        return False, (f"Run artifact {run_rel} uncertainty: "
                                       f"stability_score must be in [0,1]"), None

            if isinstance(inputs, dict):
                ah = inputs.get("anchor_hash")
                if ah is not None and not _is_hex64(ah):
                    return False, (f"Run artifact {run_rel} inputs.anchor_hash must be "
                                   f"valid 64-char lowercase hex"), None

            if mode == "normal" and first_claim_info is None:
                first_claim_info = {
                    "claim_id": domain.get("mtr_phase"),
                    "evidence": domain,
                }

    return True, "All evidence artifacts verified", first_claim_info


# ---- Layer 3: Step Chain ---------------------------------------------------

def verify_layer3_step_chain(bundle_dir):
    """Verify the execution trace of every evidence artifact in the bundle.

    The trace must have exactly four steps numbered 1 to 4, every step must
    carry a well-formed hash, and trace_root_hash must equal the hash of the
    last step.

    Returns (passed, message).
    """
    checked = 0
    single_msg = ""

    evidence_path = bundle_dir / "evidence.json"
    if evidence_path.exists():
        try:
            evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            return False, f"Invalid evidence.json: {exc}"
        if not isinstance(evidence, dict):
            return False, "evidence.json must be an object"
        passed, msg = _verify_trace(evidence.get("execution_trace"),
                                    evidence.get("trace_root_hash"),
                                    "evidence.json")
        if not passed:
            return False, msg
        if layer_status(passed, msg) == "pass":
            checked += 1
            single_msg = msg

    index_path = bundle_dir / "evidence_index.json"
    from_index = 0
    if index_path.exists():
        try:
            index = json.loads(index_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            return False, f"Invalid evidence_index.json: {exc}"
        if isinstance(index, dict):
            for claim_id, entry in index.items():
                if not isinstance(entry, dict):
                    continue
                for mode in ("normal", "canary"):
                    bundle = entry.get(mode)
                    if not bundle or not isinstance(bundle, dict):
                        continue
                    run_rel = bundle.get("run_relpath", "")
                    if not run_rel:
                        continue
                    run_path = bundle_dir / run_rel
                    if not run_path.exists():
                        continue
                    try:
                        art = json.loads(run_path.read_text(encoding="utf-8"))
                    except (json.JSONDecodeError, OSError) as exc:
                        return False, f"Invalid run artifact {run_rel}: {exc}"
                    snap = art.get("job_snapshot", {}) if isinstance(art, dict) else {}
                    domain = snap.get("result", {}) if isinstance(snap, dict) else {}
                    if not isinstance(domain, dict):
                        continue
                    passed, msg = _verify_trace(
                        domain.get("execution_trace"),
                        domain.get("trace_root_hash"),
                        run_rel,
                    )
                    if not passed:
                        return False, msg
                    if layer_status(passed, msg) == "pass":
                        checked += 1
                        from_index += 1

    if checked == 0:
        return True, "No trace present (skip)"
    if checked == 1 and from_index == 0:
        return True, single_msg
    return True, f"Step chain verified ({checked} traces)"


def _verify_trace(trace, claimed_root, source):
    """Verify a single execution trace."""
    if trace is None and claimed_root is None:
        return True, "No trace present (skip)"

    if trace is None:
        return False, f"{source}: has trace_root_hash but missing execution_trace"
    if claimed_root is None:
        return False, f"{source}: has execution_trace but missing trace_root_hash"

    if not isinstance(trace, list) or len(trace) == 0:
        return False, f"{source}: execution_trace must be a non-empty list"
    if len(trace) != 4:
        return False, f"{source}: execution_trace must have 4 steps, got {len(trace)}"

    steps = [s.get("step") for s in trace]
    if steps != [1, 2, 3, 4]:
        return False, f"{source}: steps must be [1,2,3,4], got {steps}"

    for step in trace:
        h = step.get("hash", "")
        if not (isinstance(h, str) and len(h) == 64
                and all(c in "0123456789abcdef" for c in h)):
            return False, f"{source}: step {step.get('step')} has invalid hash"

    final_hash = trace[-1].get("hash", "")
    if claimed_root != final_hash:
        return False, f"{source}: trace_root_hash does not match final step -- Step Chain broken"

    return True, f"4-step chain verified (root: {claimed_root[:16]}...)"


# ---- Layer 4: Bundle Signature ---------------------------------------------

# Ed25519 verification (RFC 8032), verify-only. The arithmetic is that of
# scripts/mg_ed25519.py, copied here so that this file remains one file with
# no imports from the repository. tests/steward/test_security_findings_part2.py
# checks that both implementations give the same answers.

_ED_P = 2**255 - 19
_ED_L = 2**252 + 27742317777372353535851937790883648493
_ED_D = -121665 * pow(121666, _ED_P - 2, _ED_P) % _ED_P
_ED_I = pow(2, (_ED_P - 1) // 4, _ED_P)


def _ed_recover_x(y, sign):
    u = (y * y - 1) % _ED_P
    v = (_ED_D * y * y + 1) % _ED_P
    x = pow(u * pow(v, _ED_P - 2, _ED_P), (_ED_P + 3) // 8, _ED_P)
    if (v * x * x - u) % _ED_P != 0:
        x = x * _ED_I % _ED_P
    if (v * x * x - u) % _ED_P != 0:
        raise ValueError("y is not on the curve")
    if x % 2 != sign:
        x = _ED_P - x
    return x


_ED_BY = 4 * pow(5, _ED_P - 2, _ED_P) % _ED_P
_ED_BX = _ed_recover_x(_ED_BY, 0)
_ED_B = (_ED_BX, _ED_BY, 1, _ED_BX * _ED_BY % _ED_P)
_ED_IDENT = (0, 1, 1, 0)


def _ed_add(p1, p2):
    x1, y1, z1, t1 = p1
    x2, y2, z2, t2 = p2
    a = (y1 - x1) * (y2 - x2) % _ED_P
    b = (y1 + x1) * (y2 + x2) % _ED_P
    c = 2 * t1 * t2 * _ED_D % _ED_P
    d = 2 * z1 * z2 % _ED_P
    e, f, g, h = b - a, d - c, d + c, b + a
    return (e * f % _ED_P, g * h % _ED_P, f * g % _ED_P, e * h % _ED_P)


def _ed_mul(s, pt):
    result, current = _ED_IDENT, pt
    s = s % _ED_L
    while s > 0:
        if s & 1:
            result = _ed_add(result, current)
        current = _ed_add(current, current)
        s >>= 1
    return result


def _ed_encode(pt):
    x, y, z, _t = pt
    zi = pow(z, _ED_P - 2, _ED_P)
    xn, yn = x * zi % _ED_P, y * zi % _ED_P
    out = bytearray(yn.to_bytes(32, "little"))
    if xn & 1:
        out[31] |= 0x80
    return bytes(out)


def _ed_decode(s):
    if len(s) != 32:
        return None
    sign_bit = (s[31] >> 7) & 1
    y = int.from_bytes(s, "little") & ((1 << 255) - 1)
    if y >= _ED_P:
        return None
    try:
        x = _ed_recover_x(y, sign_bit)
    except ValueError:
        return None
    return (x, y, 1, x * y % _ED_P)


def ed25519_verify(public_key, message, signature):
    """True if `signature` (64 bytes) signs `message` under `public_key` (32 bytes)."""
    if len(signature) != 64 or len(public_key) != 32:
        return False
    r_bytes = signature[:32]
    s = int.from_bytes(signature[32:], "little")
    if s >= _ED_L:
        return False
    a_pt = _ed_decode(public_key)
    r_pt = _ed_decode(r_bytes)
    if a_pt is None or r_pt is None:
        return False
    k = int.from_bytes(
        hashlib.sha512(r_bytes + public_key + message).digest(), "little"
    ) % _ED_L
    lhs = _ed_mul(8 * s, _ED_B)
    rhs = _ed_add(_ed_mul(8, r_pt), _ed_mul(8 * k, a_pt))
    return hmac.compare_digest(_ed_encode(lhs), _ed_encode(rhs))


def _load_key_file(key_path):
    """Read a signer's key file. Returns (key_dict, None) or (None, error)."""
    try:
        data = json.loads(Path(key_path).read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return None, f"Cannot read key file: {exc}"
    if not isinstance(data, dict):
        return None, "Key file must be a JSON object"
    return data, None


def verify_layer4_signature(bundle_dir, manifest, *, key_path=None, fingerprint=None):
    """Verify the bundle signature, if there is one.

    The signature is checked only against material the caller supplies:
      key_path     the signer's key file (HMAC key, or Ed25519 public key);
      fingerprint  the SHA-256 fingerprint of the signer's Ed25519 public key.
    A key is never read from inside the bundle: whoever can rewrite the bundle
    can rewrite a key stored in it. With neither argument the layer is reported
    as NOT VERIFIED, unless the signature is broken on its face.

    Returns (passed, message).
    """
    sig_path = bundle_dir / "bundle_signature.json"
    if not sig_path.exists():
        return True, "No signature file (skip)"

    try:
        sig_data = json.loads(sig_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return False, f"Invalid bundle_signature.json: {exc}"
    if not isinstance(sig_data, dict):
        return False, "bundle_signature.json must be an object"
    for field in ("version", "signed_root_hash", "signature", "key_fingerprint"):
        if not isinstance(sig_data.get(field), str):
            return False, f"bundle_signature.json missing required field: {field}"

    if manifest and sig_data["signed_root_hash"] != manifest.get("root_hash"):
        return False, "Signed root hash does not match manifest"

    version = sig_data["version"]
    if version not in ("hmac-sha256-v1", "ed25519-v1"):
        return False, f"Unknown signature algorithm: {version!r}"
    stated_fp = sig_data["key_fingerprint"]
    message = sig_data["signed_root_hash"].encode("utf-8")

    # An Ed25519 signature may carry its public key. If it does, the two must
    # agree whether or not the caller supplied anything.
    embedded_pub = None
    if version == "ed25519-v1" and sig_data.get("public_key_hex"):
        try:
            embedded_pub = bytes.fromhex(sig_data["public_key_hex"])
            sig_bytes = bytes.fromhex(sig_data["signature"])
        except (ValueError, TypeError):
            return False, "Public key or signature is not valid hex"
        if hashlib.sha256(embedded_pub).hexdigest() != stated_fp:
            return False, "Embedded public key does not match the stated fingerprint"
        if not ed25519_verify(embedded_pub, message, sig_bytes):
            return False, "Ed25519 signature verification failed"

    if key_path is not None:
        key_data, err = _load_key_file(key_path)
        if err:
            return False, err
        if key_data.get("version") != version:
            return False, (f"Signature algorithm {version!r} does not match the key type "
                           f"{key_data.get('version')!r} (possible downgrade)")
        if version == "hmac-sha256-v1":
            try:
                key_bytes = bytes.fromhex(key_data.get("key_hex", ""))
            except (ValueError, TypeError):
                return False, "Invalid signing key format"
            if not key_bytes:
                return False, "Invalid signing key format"
            if hashlib.sha256(key_bytes).hexdigest() != stated_fp:
                return False, "Key fingerprint mismatch: the bundle was signed with a different key"
            expected_sig = hmac.new(key_bytes, message, hashlib.sha256).hexdigest()
            if not hmac.compare_digest(sig_data["signature"], expected_sig):
                return False, "HMAC-SHA256 signature verification failed"
            return True, f"HMAC-SHA256 valid (key: {stated_fp[:16]}...)"
        try:
            pub = bytes.fromhex(key_data.get("public_key_hex", ""))
            sig_bytes = bytes.fromhex(sig_data["signature"])
        except (ValueError, TypeError):
            return False, "Invalid key or signature encoding"
        if hashlib.sha256(pub).hexdigest() != stated_fp:
            return False, "Key fingerprint mismatch: the bundle was signed with a different key"
        if not ed25519_verify(pub, message, sig_bytes):
            return False, "Ed25519 signature verification failed"
        return True, f"Ed25519 valid (key: {stated_fp[:16]}...)"

    if fingerprint is not None:
        if stated_fp != fingerprint:
            return False, "Fingerprint mismatch: the bundle was not signed by the expected key"
        if embedded_pub is None:
            return False, ("A fingerprint alone cannot verify this signature "
                           "(HMAC, or no public key stored with it): supply --key")
        return True, f"Ed25519 valid (signer pinned by fingerprint: {stated_fp[:16]}...)"

    if embedded_pub is not None:
        return True, (f"{NOT_VERIFIED}: signature is consistent with the key stored beside it "
                      f"(fingerprint {stated_fp[:16]}...), but no --fingerprint or --key was "
                      f"supplied, so the signer is not identified")
    return True, (f"{NOT_VERIFIED}: signature present (stated fingerprint "
                  f"{stated_fp[:16]}...), no --key supplied")


# ---- Layer 5: Temporal Commitment ------------------------------------------

def verify_layer5_temporal(bundle_dir, manifest):
    """Verify temporal commitment if present.

    The temporal commitment proves WHEN a bundle was created by binding the
    bundle's root_hash to a NIST Randomness Beacon pulse. Without this layer,
    an attacker can backdate a bundle to before a vulnerability was discovered.

    Returns (passed, message).
    """
    tc_path = bundle_dir / "temporal_commitment.json"
    if not tc_path.exists():
        return True, "No temporal commitment (skip)"

    tc = json.loads(tc_path.read_text(encoding="utf-8"))

    if manifest:
        expected_pre = hashlib.sha256(
            manifest["root_hash"].encode("utf-8")
        ).hexdigest()
        if tc.get("pre_commitment_hash") != expected_pre:
            return False, "Pre-commitment hash mismatch"

    if tc.get("beacon_status") == "unavailable":
        ts = tc.get("local_timestamp", "unknown")
        return True, f"Local timestamp: {ts} (self-declared, not proof of time)"

    # Full NIST Beacon verification
    concat = (
        tc.get("pre_commitment_hash", "")
        + tc.get("beacon_output_value", "")
        + tc.get("beacon_timestamp", "")
    )
    expected_binding = hashlib.sha256(concat.encode("utf-8")).hexdigest()
    if tc.get("temporal_binding") != expected_binding:
        return False, "Temporal binding mismatch"

    return True, (f"Record consistent; claimed beacon pulse {tc.get('beacon_timestamp', '?')} "
                  f"(value not checked against NIST)")


# ---- Main Verification Pipeline --------------------------------------------

def verify_bundle(bundle_dir, *, key_path=None, fingerprint=None):
    """Run all 5 verification layers on a bundle.

    key_path / fingerprint identify the signer for Layer 4 (see
    verify_layer4_signature). Use layer_status(passed, detail) to tell a layer
    that was checked from one that was skipped.

    Returns (all_passed, results_list).
    Each result is (layer_name, passed, detail_message).
    """
    bundle_dir = Path(bundle_dir)
    results = []

    # Layer 1: SHA-256 Integrity
    ok1, msg1, manifest = verify_layer1_integrity(bundle_dir)
    results.append(("Layer 1 -- SHA-256 Integrity", ok1, msg1))
    if not ok1:
        return False, results

    # Layer 2: Semantic Verification
    ok2, msg2, claim_info = verify_layer2_semantic(bundle_dir)
    results.append(("Layer 2 -- Semantic Verification", ok2, msg2))
    if not ok2:
        return False, results

    # Layer 3: Step Chain
    ok3, msg3 = verify_layer3_step_chain(bundle_dir)
    results.append(("Layer 3 -- Step Chain", ok3, msg3))
    if not ok3:
        return False, results

    # Layer 4: Bundle Signature
    ok4, msg4 = verify_layer4_signature(bundle_dir, manifest,
                                        key_path=key_path, fingerprint=fingerprint)
    results.append(("Layer 4 -- Bundle Signature", ok4, msg4))
    if not ok4:
        return False, results

    # Layer 5: Temporal Commitment
    ok5, msg5 = verify_layer5_temporal(bundle_dir, manifest)
    results.append(("Layer 5 -- Temporal Commitment", ok5, msg5))
    if not ok5:
        return False, results

    return True, results


# ---- Receipt ---------------------------------------------------------------

def format_receipt(bundle_dir, results, claim_info):
    """Format a human-readable verification receipt."""
    sep = "-" * 50
    lines = [
        sep,
        "METAGENESIS CORE -- VERIFICATION RECEIPT",
        sep,
        f"Verified:  {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}",
        f"Bundle:    {bundle_dir.name}",
    ]

    if claim_info:
        claim_id = claim_info.get("claim_id", "unknown")
        evidence = claim_info.get("evidence", {})

        lines.append(f"Claim:     {claim_id}")

        # Extract result summary
        result_block = evidence.get("result", {})
        if isinstance(result_block, dict):
            for key in ("relative_error", "actual_accuracy", "pass"):
                if key in result_block:
                    lines.append(f"Result:    {key} = {result_block[key]}")

        # Physical anchor
        anchor = PHYSICAL_ANCHORS.get(claim_id)
        if anchor:
            lines.append(f"Anchor:    {anchor}")
        else:
            lines.append("Anchor:    Tamper-evident provenance only")

        # Trace root hash
        trace_root = evidence.get("trace_root_hash", "")
        if trace_root:
            lines.append(f"Chain:     {trace_root[:32]}...")

    lines.append("")
    lines.append("Layers:")
    for name, passed, detail in results:
        lines.append(f"  [{layer_status(passed, detail).upper()}] {name}")
        lines.append(f"          {detail}")

    all_passed = all(ok for _, ok, _ in results)
    skipped = [name for name, ok, detail in results
               if layer_status(ok, detail) == "skip"]
    lines.append("")
    if all_passed and not skipped:
        lines.append("VERDICT:   PASS -- all 5 verification layers confirmed")
        lines.append("This bundle is tamper-evident under trusted verifier assumptions.")
    elif all_passed:
        lines.append(f"VERDICT:   PASS -- {len(results) - len(skipped)} of "
                     f"{len(results)} layers checked, {len(skipped)} not checked")
        for name in skipped:
            lines.append(f"           not checked: {name}")
    else:
        lines.append("VERDICT:   FAIL -- verification failed")
    lines.append(sep)

    return "\n".join(lines)


# ---- CLI --------------------------------------------------------------------

def main():
    import argparse

    parser = argparse.ArgumentParser(
        prog="mg_verify_standalone",
        description=(
            "MetaGenesis Core -- Standalone Bundle Verifier\n"
            "Verifies a bundle through 5 independent verification layers.\n"
            "Zero dependencies. Works offline. Pure Python stdlib."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python mg_verify_standalone.py bundle/\n"
            "  python mg_verify_standalone.py bundle/ --fingerprint <hex>\n"
            "  python mg_verify_standalone.py bundle/ --key signer.pub.json\n"
            "  python mg_verify_standalone.py bundle/ --json report.json\n"
            "  python mg_verify_standalone.py bundle/ --receipt\n"
            "\n"
            "Protocol: MetaGenesis Verification Protocol (MVP) v1.0\n"
            "PPA: USPTO #63/996,819\n"
            "https://metagenesis-core.dev\n"
        ),
    )
    parser.add_argument(
        "bundle",
        type=Path,
        help="Path to the bundle to verify: a directory or a .zip file",
    )
    parser.add_argument(
        "--json", "-j",
        type=Path,
        default=None,
        help="Write machine-readable JSON report to this path",
    )
    parser.add_argument(
        "--receipt", "-r",
        action="store_true",
        help="Print a human-readable verification receipt",
    )
    parser.add_argument(
        "--key", "-k",
        type=Path,
        default=None,
        help="Signer's key file for the signature check "
             "(HMAC key, or Ed25519 public key)",
    )
    parser.add_argument(
        "--fingerprint", "-f",
        default=None,
        help="SHA-256 fingerprint of the signer's Ed25519 public key, "
             "obtained from the signer",
    )
    parser.add_argument(
        "--version", "-v",
        action="version",
        version=f"mg_verify_standalone {__version__}",
    )

    args = parser.parse_args()

    bundle_path = args.bundle.resolve()
    if not bundle_path.exists():
        print(f"ERROR: Bundle directory not found: {bundle_path}", file=sys.stderr)
        return 1
    try:
        with bundle_directory(bundle_path) as bundle_dir:
            return _run(args, bundle_path, bundle_dir)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


def _run(args, bundle_path, bundle_dir):
    """Verify the bundle in bundle_dir and report. bundle_path is what the user named."""
    all_passed, results = verify_bundle(bundle_dir, key_path=args.key,
                                        fingerprint=args.fingerprint)

    # Print results
    for name, passed, detail in results:
        print(f"[{layer_status(passed, detail).upper()}] {name}")
        print(f"        {detail}")

    skipped = [name for name, ok, detail in results
               if layer_status(ok, detail) == "skip"]
    print()
    if all_passed:
        print("VERIFICATION: PASS")
        if skipped:
            print(f"Not checked ({len(skipped)}): " + "; ".join(skipped))
    else:
        print("VERIFICATION: FAIL")

    # JSON report
    if args.json:
        report = {
            "verifier": "mg_verify_standalone",
            "verifier_version": __version__,
            "bundle": str(bundle_path),
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "result": "PASS" if all_passed else "FAIL",
            "layers": [
                {"name": name, "status": layer_status(ok, detail), "detail": detail}
                for name, ok, detail in results
            ],
        }
        out = Path(args.json)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(f"\nJSON report: {out}")

    # Receipt
    if args.receipt:
        claim_info = None
        # Try to extract claim info for receipt
        evidence_path = bundle_dir / "evidence.json"
        if evidence_path.exists():
            ev = json.loads(evidence_path.read_text(encoding="utf-8"))
            claim_info = {"claim_id": ev.get("mtr_phase", "unknown"), "evidence": ev}

        receipt = format_receipt(bundle_path, results, claim_info)
        print(f"\n{receipt}")

    return 0 if all_passed else 1


if __name__ == "__main__":
    sys.exit(main())
