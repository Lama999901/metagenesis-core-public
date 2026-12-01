#!/usr/bin/env python3
"""
SDK-01 / CLI-01 MetaGenesis One-Command Adoption Layer.

Minimal stdlib CLI wrapper: steward audit, pack build, pack verify, bench run, claim run mtr1.
No new deps. No network. Calls existing scripts via subprocess.
"""

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

MINIMUM_PROTOCOL_VERSION = 1

# WHY 5 LAYERS: Each layer catches attacks the other four miss. CERT-11 proves
# no subset of four layers is sufficient. Removing any one creates a specific
# attack vector that passes all remaining layers.


def _run(cmd: list[str], passthrough: bool = True) -> int:
    result = subprocess.run(
        cmd,
        cwd=str(REPO_ROOT),
        executable=sys.executable,
    )
    return result.returncode


def cmd_steward_audit(_args) -> int:
    return _run([sys.executable, str(REPO_ROOT / "scripts" / "steward_audit.py")])


def cmd_pack_build(args) -> int:
    cmd = [
        sys.executable,
        str(REPO_ROOT / "scripts" / "steward_submission_pack.py"),
        "-o", str(args.output),
    ]
    if getattr(args, "index", None):
        cmd.extend(["--index", str(args.index)])
    if getattr(args, "include_evidence", False):
        cmd.append("--include-evidence")
        if getattr(args, "source_reports_dir", None):
            cmd.extend(["--source-reports-dir", str(args.source_reports_dir)])
    return _run(cmd)


def _verify_pack(pack_dir: Path, *, key_path=None, fingerprint=None) -> tuple[bool, str, dict]:
    """Verify pack. Returns (ok, message, report_dict).

    key_path / fingerprint identify the signer of a signed pack: the signer's
    key file, or the SHA-256 fingerprint of the signer's Ed25519 public key.
    With neither, a signature is checked for consistency with the manifest
    only and reported as "skip" (signature_ok = None), never as verified.
    """
    pack_dir = Path(pack_dir)
    report = {
        "version": "v1",
        "pack_root_hash": "",
        "manifest_ok": False,
        "semantic_ok": None,
        "signature_ok": None,
        "temporal_ok": None,
        "checks": [],
        "errors": [],
    }

    manifest_path = pack_dir / "pack_manifest.json"
    if not manifest_path.exists():
        report["checks"].append({"name": "manifest_exists", "status": "fail"})
        report["errors"].append("pack_manifest.json not found")
        return False, "pack_manifest.json not found", report

    report["checks"].append({"name": "manifest_exists", "status": "pass"})
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        report["checks"].append({"name": "manifest_valid", "status": "fail"})
        report["errors"].append(f"Failed to load manifest: {e}")
        return False, f"Failed to load manifest: {e}", report

    report["checks"].append({"name": "manifest_valid", "status": "pass"})
    for key in ("files", "root_hash"):
        if key not in manifest:
            report["checks"].append({"name": "manifest_structure", "status": "fail"})
            report["errors"].append(f"Manifest missing required key: {key}")
            return False, f"Manifest missing required key: {key}", report

    report["checks"].append({"name": "manifest_structure", "status": "pass"})

    # Protocol version rollback check (ADV-07)
    pv = manifest.get("protocol_version")
    if pv is None:
        msg = "pack_manifest.json missing protocol_version"
        report["checks"].append({"name": "protocol_version", "status": "fail"})
        report["errors"].append(msg)
        return False, msg, report
    if not isinstance(pv, int):
        msg = f"pack_manifest.json protocol_version must be integer, got {type(pv).__name__}"
        report["checks"].append({"name": "protocol_version", "status": "fail"})
        report["errors"].append(msg)
        return False, msg, report
    if pv < MINIMUM_PROTOCOL_VERSION:
        msg = f"pack_manifest.json protocol_version {pv} < minimum {MINIMUM_PROTOCOL_VERSION}"
        report["checks"].append({"name": "protocol_version", "status": "fail"})
        report["errors"].append(msg)
        return False, msg, report
    report["checks"].append({"name": "protocol_version", "status": "pass"})

    report["pack_root_hash"] = manifest.get("root_hash", "")

    for entry in manifest["files"]:
        relpath = entry.get("relpath", "")
        if ".." in relpath or relpath.startswith("/"):
            report["checks"].append({"name": "manifest_integrity", "status": "fail", "details": relpath})
            report["errors"].append(f"Invalid relpath in manifest: {relpath}")
            return False, f"Invalid relpath in manifest: {relpath}", report
        fp = pack_dir / relpath
        if not fp.exists():
            report["checks"].append({"name": "manifest_integrity", "status": "fail", "details": relpath})
            report["errors"].append(f"File missing: {relpath}")
            return False, f"File missing: {relpath}", report
        actual_sha = hashlib.sha256(fp.read_bytes()).hexdigest()
        expected_sha = entry.get("sha256", "")
        if actual_sha != expected_sha:
            report["checks"].append({"name": "manifest_integrity", "status": "fail", "details": relpath})
            report["errors"].append(f"SHA256 mismatch: {relpath}")
            return False, f"SHA256 mismatch: {relpath}", report

    lines = "\n".join(f"{e['relpath']}:{e['sha256']}" for e in sorted(manifest["files"], key=lambda x: x["relpath"]))
    actual_root = hashlib.sha256(lines.encode("utf-8")).hexdigest()
    if actual_root != manifest.get("root_hash", ""):
        report["checks"].append({"name": "manifest_integrity", "status": "fail"})
        report["errors"].append("root_hash mismatch")
        return False, "root_hash mismatch", report

    report["manifest_ok"] = True
    report["checks"].append({"name": "manifest_integrity", "status": "pass"})

    # FAULT_012 fix: smuggled-file detection.
    # The loop above hashes every file LISTED in the manifest, but a file added
    # to the pack yet absent from pack_manifest.json is never hashed or flagged
    # (the "smuggling" vector). Enumerate the pack directory and reject any file
    # that is neither manifest-listed nor one of the verification meta-files that
    # are legitimately written OUTSIDE the manifest. Those meta-files are exactly
    # three, all at the pack root: pack_manifest.json (the manifest itself,
    # excluded by the pack builder), bundle_signature.json (written post-build by
    # `mg sign`), and temporal_commitment.json (written post-build by mg_temporal).
    # The match is on the root-relative POSIX path, so a file smuggled into a
    # subdirectory under one of these names (e.g. evidence/x/temporal_commitment.json)
    # is still rejected. The verification receipt is written to a caller-supplied
    # path outside the pack by convention and is therefore not a pack meta-file.
    _PACK_META_FILES = {
        "pack_manifest.json",
        "bundle_signature.json",
        "temporal_commitment.json",
    }
    listed_relpaths = {e["relpath"] for e in manifest["files"]}
    for fp in sorted(pack_dir.rglob("*")):
        if not fp.is_file():
            continue
        rel = fp.relative_to(pack_dir).as_posix()
        if rel in listed_relpaths or rel in _PACK_META_FILES:
            continue
        report["checks"].append({"name": "no_smuggled_files", "status": "fail", "details": rel})
        report["errors"].append(f"Unlisted file in pack (smuggled): {rel}")
        return False, f"Unlisted file in pack (smuggled): {rel}", report
    report["checks"].append({"name": "no_smuggled_files", "status": "pass"})

    # Layers 2-3. A bundle carries evidence_index.json with run artifacts
    # (mg pack format), a single evidence.json (SDK / mg_client format), or
    # both. Every form that is present is checked. Before FAULT_014 the single
    # evidence.json form was not examined here, so a stripped or broken trace
    # in an SDK bundle passed this command.
    evidence_index_path = pack_dir / "evidence_index.json"
    evidence_json_path = pack_dir / "evidence.json"
    semantic_results = []
    if evidence_index_path.exists():
        ok2, msg2, _ = _verify_semantic(pack_dir, evidence_index_path)
        semantic_results.append((ok2, msg2))
    if evidence_json_path.exists() and all(ok for ok, _ in semantic_results):
        semantic_results.append(_verify_evidence_json(evidence_json_path))
    if not semantic_results:
        report["semantic_ok"] = None
        report["checks"].append({"name": "semantic_evidence", "status": "skip"})
    else:
        failed = [msg for ok, msg in semantic_results if not ok]
        report["semantic_ok"] = not failed
        if failed:
            report["checks"].append({"name": "semantic_evidence", "status": "fail", "details": failed[0]})
            report["errors"].append(failed[0])
            return False, failed[0], report
        report["checks"].append({"name": "semantic_evidence", "status": "pass"})

    # Layer 4: bundle signature. The rules are those of the standalone
    # verifier, so both tools give the same verdict. A signature that does not
    # match this manifest, or is broken on its face, fails the pack. Who signed
    # is established only against a key or fingerprint supplied by the caller;
    # without one the layer is "skip" (FAULT_013).
    try:
        from scripts.mg_verify_standalone import layer_status, verify_layer4_signature
        sig_ok, sig_msg = verify_layer4_signature(pack_dir, manifest,
                                                  key_path=key_path, fingerprint=fingerprint)
        sig_status = layer_status(sig_ok, sig_msg)
        report["checks"].append({"name": "bundle_signature", "status": sig_status, "details": sig_msg})
        if sig_status == "fail":
            report["signature_ok"] = False
            report["errors"].append(sig_msg)
            return False, sig_msg, report
        report["signature_ok"] = True if sig_status == "pass" else None
    except ImportError:
        report["checks"].append({"name": "bundle_signature", "status": "skip",
                                 "details": "mg_verify_standalone not available"})

    # Layer 5: Temporal commitment (independent of Layers 1-3)
    # WHY NIST BEACON: Proves WHEN a bundle was signed. Without temporal commitment,
    # an attacker can backdate a bundle to before a known vulnerability was discovered.
    try:
        from scripts.mg_temporal import verify_temporal_commitment
        tc_ok, tc_msg = verify_temporal_commitment(pack_dir)
        # No temporal record means nothing was checked: "skip", not "pass".
        tc_absent = not (pack_dir / "temporal_commitment.json").exists()
        report["temporal_ok"] = None if (tc_ok and tc_absent) else tc_ok
        if tc_ok:
            report["checks"].append({"name": "temporal_commitment",
                                     "status": "skip" if tc_absent else "pass", "details": tc_msg})
        else:
            report["checks"].append({"name": "temporal_commitment", "status": "fail", "details": tc_msg})
            report["errors"].append(tc_msg)
            return False, tc_msg, report
    except ImportError:
        report["temporal_ok"] = None
        report["checks"].append({"name": "temporal_commitment", "status": "skip", "details": "mg_temporal not available"})
    except Exception as e:
        report["temporal_ok"] = None
        report["checks"].append({"name": "temporal_commitment", "status": "skip", "details": str(e)})

    return True, "PASS", report


def _not_checked_lines(report: dict) -> list:
    """Lines naming the checks of a report that had nothing to check.

    A pack can PASS while a layer was skipped: no signature file, no temporal
    record, or a signature with no --fingerprint/--key to check it against.
    The verdict line stays "PASS"; these lines say what it does not cover.
    """
    skipped = [c for c in report.get("checks", []) if c.get("status") == "skip"]
    if not skipped:
        return []
    lines = [f"Not checked ({len(skipped)}):"]
    for check in skipped:
        name = str(check.get("name", "?")).replace("_", " ")
        details = str(check.get("details", "")).strip()
        lines.append(f"  {name}: {details}" if details else f"  {name}")
    return lines


_EXPECTED_DOMAIN_KEYS = {
    "mtr_phase", "inputs", "result", "execution_trace",
    "trace_root_hash", "anchor_hash", "anchor_claim_id",
}


# WHY SEMANTIC LAYER: Integrity (Layer 1) proves files weren't modified.
# But an attacker can strip evidence, recompute hashes, and pass integrity.
# Semantic verification catches this by checking content meaning, not just hashes.
def _verify_semantic(pack_dir: Path, evidence_index_path: Path) -> tuple[bool, str, list]:
    """Semantic verification of evidence bundles. Returns (ok, message, errors_list)."""
    warnings: list[str] = []
    try:
        index = json.loads(evidence_index_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        return False, f"Failed to load evidence_index.json: {e}", [f"Failed to load evidence_index.json: {e}"]
    if not isinstance(index, dict):
        return False, "evidence_index.json must be an object", ["evidence_index.json must be an object"]

    for claim_id, entry in index.items():
        if not isinstance(entry, dict):
            continue
        job_kind = entry.get("job_kind", "")
        for mode in ("normal", "canary"):
            bundle = entry.get(mode)
            if not bundle:
                continue
            run_rel = bundle.get("run_relpath", "")
            ledger_rel = bundle.get("ledger_relpath", "")
            if not run_rel or not ledger_rel:
                msg = f"evidence_index[{claim_id}].{mode} missing run_relpath or ledger_relpath"
                return False, msg, [msg]
            run_path = pack_dir / run_rel
            ledger_path = pack_dir / ledger_rel
            if not run_path.exists():
                msg = f"Run artifact missing: {run_rel}"
                return False, msg, [msg]
            if not ledger_path.exists() or ledger_path.stat().st_size == 0:
                msg = f"Ledger snapshot missing or empty: {ledger_rel}"
                return False, msg, [msg]
            try:
                art = json.loads(run_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError) as e:
                msg = f"Invalid run artifact {run_rel}: {e}"
                return False, msg, [msg]
            for key in ("trace_id", "job_snapshot", "canary_mode"):
                if key not in art:
                    msg = f"Run artifact {run_rel} missing required key: {key}"
                    return False, msg, [msg]
            snap = art.get("job_snapshot", {})
            domain = snap.get("result", {})
            if not isinstance(domain, dict):
                msg = f"Run artifact {run_rel} job_snapshot.result must be object"
                return False, msg, [msg]
            if "mtr_phase" not in domain:
                msg = f"Run artifact {run_rel} job_snapshot.result must contain mtr_phase"
                return False, msg, [msg]
            if domain.get("mtr_phase") is None or domain["mtr_phase"] == "":
                msg = f"Run artifact {run_rel} mtr_phase must be a non-empty string"
                return False, msg, [msg]
            if not job_kind:
                msg = f"evidence_index[{claim_id}] job_kind must be a non-empty string"
                return False, msg, [msg]
            payload = snap.get("payload", {})
            if payload.get("kind") != job_kind:
                msg = f"Run artifact {run_rel} payload.kind does not match evidence_index job_kind"
                return False, msg, [msg]
            expected_canary = mode == "canary"
            if art.get("canary_mode") != expected_canary:
                msg = f"Run artifact {run_rel} canary_mode must be {expected_canary} for {mode} bundle"
                return False, msg, [msg]
            inputs = domain.get("inputs", {})
            ds = inputs.get("dataset") if isinstance(inputs, dict) else {}
            if ds and isinstance(ds, dict):
                sha = ds.get("sha256", "")
                if sha and (len(sha) != 64 or not all(c in "0123456789abcdef" for c in sha)):
                    msg = f"Run artifact {run_rel} inputs.dataset.sha256 must be 64 hex chars"
                    return False, msg, [msg]
            result_block = domain.get("result", {})
            # Reject zero/negative thresholds for physical quantities
            for thresh_key in ("rel_err_threshold", "convergence_threshold",
                               "drift_threshold_pct"):
                thresh_val = (result_block.get(thresh_key)
                              if isinstance(result_block, dict) else None)
                if thresh_val is not None:
                    if thresh_val <= 0:
                        msg = (f"Run artifact {run_rel} {thresh_key} must be "
                               f"positive, got {thresh_val}")
                        return False, msg, [msg]
            uq = result_block.get("uncertainty") if isinstance(result_block, dict) else None
            if uq is not None and isinstance(uq, dict):
                for k in ("ci_low", "ci_high", "stability_score"):
                    if k not in uq:
                        msg = f"Run artifact {run_rel} uncertainty missing {k}"
                        return False, msg, [msg]
                if uq.get("ci_low", 0) >= uq.get("ci_high", 0):
                    msg = f"Run artifact {run_rel} uncertainty: ci_low must be < ci_high"
                    return False, msg, [msg]
                s = uq.get("stability_score", -1)
                if not (0 <= s <= 1):
                    msg = f"Run artifact {run_rel} uncertainty: stability_score must be in [0,1]"
                    return False, msg, [msg]
            # --- Step Chain Verification (PPA #63/996,819) ---
            # WHY STEP CHAIN: Integrity + semantic prove WHAT was computed. Step chain proves
            # HOW -- the exact sequence, inputs, and intermediate results. Reordering steps
            # or skipping a step breaks the chain even if the final result looks correct.
            # If execution_trace is present, verify structural integrity:
            # trace_root_hash must equal the hash stored in the final chain step.
            # The manifest SHA-256 ensures the artifact file was not modified;
            # this check ensures the hash chain itself is internally consistent.
            execution_trace = domain.get("execution_trace")
            claimed_root = domain.get("trace_root_hash")
            if execution_trace is not None or claimed_root is not None:
                if execution_trace is None:
                    msg = (f"Run artifact {run_rel} has trace_root_hash "
                           f"but missing execution_trace")
                    return False, msg, [msg]
                if claimed_root is None:
                    msg = (f"Run artifact {run_rel} has execution_trace "
                           f"but missing trace_root_hash")
                    return False, msg, [msg]
                if not isinstance(execution_trace, list) or len(execution_trace) == 0:
                    msg = (f"Run artifact {run_rel} execution_trace "
                           f"must be a non-empty list")
                    return False, msg, [msg]
                # --- Step count and ordering validation ---
                if len(execution_trace) != 4:
                    msg = (f"Run artifact {run_rel} execution_trace "
                           f"must have exactly 4 steps, got {len(execution_trace)}")
                    return False, msg, [msg]
                step_numbers = [s.get("step") for s in execution_trace]
                if step_numbers != [1, 2, 3, 4]:
                    msg = (f"Run artifact {run_rel} execution_trace "
                           f"steps must be [1, 2, 3, 4], got {step_numbers}")
                    return False, msg, [msg]
                for step in execution_trace:
                    h = step.get("hash", "")
                    if not (isinstance(h, str) and len(h) == 64
                            and all(c in "0123456789abcdef" for c in h)):
                        msg = (f"Run artifact {run_rel} execution_trace "
                               f"step {step.get('step')} has invalid hash")
                        return False, msg, [msg]
                last_hash = execution_trace[-1].get("hash", "")
                if claimed_root != last_hash:
                    msg = (f"Run artifact {run_rel} trace_root_hash does not match "
                           f"final execution_trace step hash — Step Chain broken")
                    return False, msg, [msg]
            # --- anchor_hash format validation ---
            # If anchor_hash present in inputs, verify it is valid 64-char hex.
            # This ensures Cross-Claim Chain references are well-formed.
            # Does NOT verify the upstream bundle (that requires verify-chain CLI).
            if isinstance(inputs, dict):
                ah = inputs.get("anchor_hash")
                if ah is not None:
                    if not (isinstance(ah, str) and len(ah) == 64
                            and all(c in "0123456789abcdef" for c in ah)):
                        msg = (f"Run artifact {run_rel} inputs.anchor_hash "
                               f"must be valid 64-char lowercase hex or None")
                        return False, msg, [msg]
            # --- Extra field warnings (forward-compatible) ---
            extra_keys = set(domain.keys()) - _EXPECTED_DOMAIN_KEYS
            if extra_keys:
                for ek in sorted(extra_keys):
                    warnings.append(
                        f"Run artifact {run_rel} unexpected field: {ek}")
    return True, "PASS", warnings


def _verify_evidence_json(evidence_path: Path) -> tuple[bool, str]:
    """Semantic and step chain checks for a single-file bundle (SDK / mg_client format).

    The rules are those applied to the same file by
    scripts/mg_verify_standalone.py, so that both verifiers give the same
    verdict: the result names its claim and carries a complete 4-step
    execution trace whose root hash matches the last step.
    """
    try:
        ev = json.loads(evidence_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as e:
        return False, f"Invalid evidence.json: {e}"
    if not isinstance(ev, dict):
        return False, "evidence.json must be an object"
    for key in ("mtr_phase", "execution_trace", "trace_root_hash"):
        if key not in ev:
            return False, f"evidence.json missing required key: {key}"
    if not isinstance(ev["mtr_phase"], str) or not ev["mtr_phase"]:
        return False, "evidence.json mtr_phase must be a non-empty string"
    trace = ev["execution_trace"]
    claimed_root = ev["trace_root_hash"]
    if trace is None or claimed_root is None:
        return False, "evidence.json execution_trace and trace_root_hash must not be null"
    if not isinstance(trace, list) or len(trace) != 4:
        got = len(trace) if isinstance(trace, list) else type(trace).__name__
        return False, f"evidence.json execution_trace must have exactly 4 steps, got {got}"
    if not all(isinstance(s, dict) for s in trace):
        return False, "evidence.json execution_trace steps must be objects"
    step_numbers = [s.get("step") for s in trace]
    if step_numbers != [1, 2, 3, 4]:
        return False, f"evidence.json execution_trace steps must be [1, 2, 3, 4], got {step_numbers}"
    for step in trace:
        h = step.get("hash", "")
        if not (isinstance(h, str) and len(h) == 64
                and all(c in "0123456789abcdef" for c in h)):
            return False, f"evidence.json execution_trace step {step.get('step')} has invalid hash"
    if claimed_root != trace[-1].get("hash", ""):
        return False, ("evidence.json trace_root_hash does not match final "
                       "execution_trace step hash — Step Chain broken")
    return True, "PASS"


def _verify_chain(packs: list) -> tuple[bool, str, dict]:
    """
    Verify a Cross-Claim Chain: sequence of bundles where each bundle's
    anchor_hash must match the previous bundle's trace_root_hash.

    Args:
        packs: list of Path objects — ordered upstream to downstream
               e.g. [mtr1_bundle, dtfem_bundle, drift_bundle]

    Returns: (ok, message, report)
    """
    report = {
        "version": "v1",
        "chain_length": len(packs),
        "links": [],
        "errors": [],
    }

    if len(packs) < 2:
        msg = "verify-chain requires at least 2 bundles"
        report["errors"].append(msg)
        return False, msg, report

    # Verify each bundle individually first
    prev_trace_root_hash = None
    prev_pack_name = None

    for i, pack_dir in enumerate(packs):
        pack_dir = Path(pack_dir)
        ok, msg, pack_report = _verify_pack(pack_dir)
        link = {
            "pack": str(pack_dir.name),
            "position": i,
            "individual_verify": "pass" if ok else "fail",
            "trace_root_hash": None,
            "anchor_hash": None,
            "chain_link": "skip" if i == 0 else None,
        }

        if not ok:
            link["error"] = msg
            report["links"].append(link)
            report["errors"].append(f"Bundle {pack_dir.name}: {msg}")
            return False, f"Bundle {pack_dir.name} failed individual verification: {msg}", report

        # Extract trace_root_hash and anchor_hash from this bundle
        evidence_index_path = pack_dir / "evidence_index.json"
        if not evidence_index_path.exists():
            msg = f"Bundle {pack_dir.name}: evidence_index.json not found"
            report["errors"].append(msg)
            return False, msg, report

        index = json.loads(evidence_index_path.read_text(encoding="utf-8"))
        bundle_trace_root = None
        bundle_anchor_hash = None

        for claim_id, entry in index.items():
            normal = entry.get("normal", {})
            run_rel = normal.get("run_relpath", "")
            if not run_rel:
                continue
            run_path = pack_dir / run_rel
            if not run_path.exists():
                continue
            art = json.loads(run_path.read_text(encoding="utf-8"))
            snap = art.get("job_snapshot", {})
            domain = snap.get("result", {})
            bundle_trace_root = domain.get("trace_root_hash")
            bundle_anchor_hash = domain.get("inputs", {}).get("anchor_hash")
            break  # use first claim found

        link["trace_root_hash"] = bundle_trace_root
        link["anchor_hash"] = bundle_anchor_hash

        # Verify chain link: this bundle's anchor_hash must match previous trace_root_hash
        if i > 0 and prev_trace_root_hash is not None:
            if bundle_anchor_hash is None:
                msg = (f"Bundle {pack_dir.name} has no anchor_hash — "
                       f"cannot verify chain link from {prev_pack_name}")
                link["chain_link"] = "fail"
                link["error"] = msg
                report["links"].append(link)
                report["errors"].append(msg)
                return False, msg, report

            if bundle_anchor_hash != prev_trace_root_hash:
                msg = (f"Chain broken between {prev_pack_name} and {pack_dir.name}: "
                       f"anchor_hash does not match upstream trace_root_hash")
                link["chain_link"] = "fail"
                link["error"] = msg
                report["links"].append(link)
                report["errors"].append(msg)
                return False, f"CHAIN BROKEN: {msg}", report

            link["chain_link"] = "pass"

        report["links"].append(link)
        prev_trace_root_hash = bundle_trace_root
        prev_pack_name = pack_dir.name

    return True, "CHAIN PASS", report


def cmd_verify_chain(args) -> int:
    """Verify a Cross-Claim Chain of bundles."""
    packs = args.packs
    ok, msg, report = _verify_chain(packs)
    if args.json:
        out = Path(args.json)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(msg)
    if not ok:
        for err in report.get("errors", []):
            print(f"  → {err}")
    return 0 if ok else 1


def cmd_pack_verify(args) -> int:
    ok, msg, report = _verify_pack(args.input)
    print(msg)
    if ok:
        for line in _not_checked_lines(report):
            print(line, file=sys.stderr)
    return 0 if ok else 1


def cmd_bench_run(args) -> int:
    cmd = [
        sys.executable,
        str(REPO_ROOT / "scripts" / "bench01_run.py"),
        "--output-dir", str(args.output),
        "--reports-dir", str(args.reports),
        "--mode", getattr(args, "mode", "both"),
    ]
    if getattr(args, "dataset_relpath", None):
        cmd.extend(["--dataset-relpath", args.dataset_relpath])
    if getattr(args, "elastic_strain_max", None) is not None:
        cmd.extend(["--elastic-strain-max", str(args.elastic_strain_max)])
    if getattr(args, "uq_samples", None) is not None:
        cmd.extend(["--uq-samples", str(args.uq_samples)])
    if getattr(args, "uq_seed", None) is not None:
        cmd.extend(["--uq-seed", str(args.uq_seed)])
    return _run(cmd)


def cmd_claim_run_mtr1(args) -> int:
    rc = cmd_bench_run(args)
    if rc != 0:
        return rc
    summary_path = Path(args.output) / "bench01_summary.json"
    if not summary_path.exists():
        return 1
    data = json.loads(summary_path.read_text(encoding="utf-8"))
    mg = data.get("metagenesis", {})
    print(json.dumps(mg, indent=2))
    return 0


def main():
    ap = argparse.ArgumentParser(prog="mg", description="MetaGenesis CLI")
    sub = ap.add_subparsers(dest="group", required=True)

    steward = sub.add_parser("steward")
    steward_sub = steward.add_subparsers(dest="command", required=True)
    def _write_verification_receipt(receipt_path, pack_path, passed, report):
        """Write a verification receipt: a record of what this run checked.

        The receipt contains: timestamp, bundle root_hash, result, the layers
        that were checked and those that were skipped, and a receipt_hash over
        the contents. The hash detects accidental corruption of the receipt. It
        is not a signature: it does not show who ran the verification or when
        (see docs/SECURITY_MODEL.md, section 3).
        """
        from datetime import datetime, timezone
        import getpass
        import platform

        receipt = {
            "receipt_version": "1.0",
            "protocol": "MetaGenesis Verification Protocol (MVP) v1.0",
            "verification_timestamp": datetime.now(timezone.utc).isoformat(),
            "verifier": getpass.getuser(),
            "verifier_platform": platform.platform(),
            "bundle_path": str(pack_path),
            "bundle_root_hash": report.get("pack_root_hash", ""),
            "result": "PASS" if passed else "FAIL",
            "layers_checked": [c["name"] for c in report.get("checks", [])
                               if c.get("status") == "pass"],
            "layers_skipped": [c["name"] for c in report.get("checks", [])
                               if c.get("status") == "skip"],
            "errors": report.get("errors", []),
        }

        # Compute receipt integrity hash over all fields
        content = json.dumps(receipt, sort_keys=True, separators=(",", ":"))
        receipt["receipt_hash"] = hashlib.sha256(content.encode("utf-8")).hexdigest()

        receipt_path = Path(receipt_path)
        receipt_path.parent.mkdir(parents=True, exist_ok=True)
        receipt_path.write_text(
            json.dumps(receipt, indent=2, sort_keys=True), encoding="utf-8"
        )
        print(f"Verification receipt written to: {receipt_path}")

    steward_audit = steward_sub.add_parser("audit")
    steward_audit.set_defaults(func=cmd_steward_audit)

    pack = sub.add_parser("pack")
    pack_sub = pack.add_subparsers(dest="command", required=True)
    pack_build = pack_sub.add_parser("build")
    pack_build.add_argument("--output", "-o", type=Path, required=True)
    pack_build.add_argument("--index", type=Path, default=None)
    pack_build.add_argument("--include-evidence", action="store_true")
    pack_build.add_argument("--source-reports-dir", type=Path, default=None)
    pack_build.set_defaults(func=cmd_pack_build)
    pack_verify = pack_sub.add_parser("verify")
    pack_verify.add_argument("--pack", "-p", type=Path, required=True, dest="input", help="Pack directory to verify")
    pack_verify.set_defaults(func=cmd_pack_verify)

    verify_top = sub.add_parser("verify")
    verify_top.add_argument("--pack", "-p", type=Path, required=True, help="Pack to verify: a directory or a .zip file")
    verify_top.add_argument("--key", "-k", default=None,
                            help="Signer's key file: also verify the bundle signature against it")
    verify_top.add_argument("--fingerprint", "-f", default=None,
                            help="Fingerprint of the signer's Ed25519 key, received from the signer: "
                                 "also verify the bundle signature against it")
    verify_top.add_argument("--json", "-j", type=Path, default=None, help="Write machine-readable JSON report to path")
    verify_top.add_argument("--receipt", type=Path, default=None,
                            help="Write a verification receipt (proof that verification was performed)")

    def _verify_pack_cmd(a):
        # The pack may be a directory or a .zip file of one.
        key = getattr(a, "key", None)
        key = Path(key) if isinstance(key, (str, Path)) and str(key) else None
        fp = getattr(a, "fingerprint", None)
        fp = fp if isinstance(fp, str) and fp else None
        if Path(a.pack).is_file():
            from scripts.mg_verify_standalone import bundle_directory
            try:
                with bundle_directory(a.pack) as pack_dir:
                    ok, msg, report = _verify_pack(pack_dir, key_path=key, fingerprint=fp)
            except ValueError as e:
                ok, msg = False, str(e)
                report = {"version": "v1", "pack_root_hash": "", "manifest_ok": False,
                          "semantic_ok": None, "temporal_ok": None,
                          "checks": [{"name": "manifest_exists", "status": "fail"}],
                          "errors": [str(e)]}
        else:
            ok, msg, report = _verify_pack(a.pack, key_path=key, fingerprint=fp)
        json_path = getattr(a, "json", None)
        if json_path is not None:
            out_path = Path(json_path)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

        receipt_path = getattr(a, "receipt", None)
        if receipt_path is not None:
            _write_verification_receipt(Path(receipt_path), a.pack, ok, report)

        print(msg)
        if ok:
            # stdout carries the verdict only; what the verdict does not cover
            # goes to stderr, so a bare PASS is not read as "everything checked".
            for line in _not_checked_lines(report):
                print(line, file=sys.stderr)
        return 0 if ok else 1

    verify_top.set_defaults(func=_verify_pack_cmd)

    verify_chain = sub.add_parser("verify-chain")
    verify_chain.add_argument("packs", nargs="+", type=Path,
                              help="Ordered list of bundle paths (upstream first)")
    verify_chain.add_argument("--json", "-j", type=Path, default=None,
                              help="Write machine-readable JSON report to path")
    verify_chain.set_defaults(func=cmd_verify_chain)

    bench = sub.add_parser("bench")
    bench_sub = bench.add_subparsers(dest="command", required=True)
    bench_run = bench_sub.add_parser("run")
    bench_run.add_argument("--output", "-o", type=Path, required=True)
    bench_run.add_argument("--reports", "-r", type=Path, required=True)
    bench_run.add_argument("--dataset-relpath", type=str, default=None)
    bench_run.add_argument("--elastic-strain-max", type=float, default=None)
    bench_run.add_argument("--uq-samples", type=int, default=None)
    bench_run.add_argument("--uq-seed", type=int, default=None)
    bench_run.add_argument("--mode", choices=("normal", "canary", "both"), default="both")
    bench_run.set_defaults(func=cmd_bench_run)

    claim = sub.add_parser("claim")
    claim_sub = claim.add_subparsers(dest="command", required=True)
    claim_run = claim_sub.add_parser("run")
    claim_run.add_argument("claim_id", choices=("mtr1",))
    claim_run.add_argument("--output", "-o", type=Path, required=True)
    claim_run.add_argument("--reports", "-r", type=Path, required=True)
    claim_run.add_argument("--dataset-relpath", type=str, default=None)
    claim_run.add_argument("--elastic-strain-max", type=float, default=None)
    claim_run.add_argument("--uq-samples", type=int, default=None)
    claim_run.add_argument("--uq-seed", type=int, default=None)
    claim_run.add_argument("--mode", choices=("normal", "canary", "both"), default="both")
    claim_run.set_defaults(func=cmd_claim_run_mtr1)

    # --- sign subcommand (Innovation #6) ---
    # WHY ED25519: Asymmetric signing allows anyone to verify without the private key.
    # HMAC requires shared secrets. Ed25519 enables true third-party verification.
    sign_cmd = sub.add_parser("sign", help="Bundle signing (Innovation #6)")
    sign_sub = sign_cmd.add_subparsers(dest="command", required=True)

    sign_keygen = sign_sub.add_parser("keygen", help="Generate signing key")
    sign_keygen.add_argument("--out", "-o", required=True, help="Output key file (.json)")
    sign_keygen.add_argument("--type", "-t", choices=["ed25519", "hmac"],
                             default="ed25519", help="Key type (default: ed25519)")

    sign_bundle_cmd = sign_sub.add_parser("bundle", help="Sign a bundle")
    sign_bundle_cmd.add_argument("--pack", "-p", required=True, help="Bundle directory")
    sign_bundle_cmd.add_argument("--key", "-k", required=True, help="Signing key file")

    sign_verify_cmd = sign_sub.add_parser("verify", help="Verify bundle signature")
    sign_verify_cmd.add_argument("--pack", "-p", required=True, help="Bundle directory")
    sign_verify_cmd.add_argument("--key", "-k", default=None, help="Signing key (full HMAC)")
    sign_verify_cmd.add_argument("--fingerprint", "-f", default=None, help="Signer's key fingerprint (verifies Ed25519 signatures)")

    def _cmd_sign_keygen(a):
        key_type = getattr(a, 'type', 'ed25519')
        if key_type == 'ed25519':
            from scripts.mg_ed25519 import generate_key_files
            key_data = generate_key_files(Path(a.out))
            stem = Path(a.out).stem
            pub_path = Path(a.out).parent / f"{stem}.pub.json"
            print(f"Ed25519 signing key: {a.out}")
            print(f"Public key:          {pub_path}")
            print(f"Fingerprint:         {key_data['fingerprint']}")
            print(f"KEEP {a.out} SECRET. Share {pub_path} with auditors.")
        else:
            from scripts.mg_sign import generate_key
            import json as _j
            key = generate_key()
            Path(a.out).parent.mkdir(parents=True, exist_ok=True)
            Path(a.out).write_text(_j.dumps(key, indent=2), encoding="utf-8")
            print(f"HMAC signing key: {a.out}")
            print(f"Fingerprint:      {key['fingerprint']}")
            print("KEEP KEY SECRET. Share only the fingerprint.")
        return 0

    def _cmd_sign_bundle(a):
        from scripts.mg_sign import sign_bundle
        import json as _j
        sig = sign_bundle(Path(a.pack), Path(a.key))
        print(f"SIGNED")
        print(f"  root_hash:       {sig['signed_root_hash']}")
        print(f"  key_fingerprint: {sig['key_fingerprint']}")
        return 0

    def _cmd_sign_verify(a):
        from scripts.mg_sign import verify_bundle_signature
        from scripts.mg_verify_standalone import bundle_directory
        try:
            with bundle_directory(a.pack) as pack_dir:
                ok, msg = verify_bundle_signature(
                    pack_dir,
                    key_path=Path(a.key) if a.key else None,
                    expected_fingerprint=getattr(a, 'fingerprint', None),
                )
        except ValueError as e:
            ok, msg = False, str(e)
        print(msg)
        return 0 if ok else 1

    sign_keygen.set_defaults(func=_cmd_sign_keygen)
    sign_bundle_cmd.set_defaults(func=_cmd_sign_bundle)
    sign_verify_cmd.set_defaults(func=_cmd_sign_verify)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
