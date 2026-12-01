#!/usr/bin/env python3
"""
MetaGenesis Core -- Client-Facing Bundle Generator

One script. Three modes. Full verification pipeline.

Usage:
    python scripts/mg_client.py --demo
    python scripts/mg_client.py --domain ml --data results.json
    python scripts/mg_client.py --verify bundle/

Supports: ml, pharma, finance, materials, digital_twin, physics, systems, agent
Pure stdlib. No external dependencies.

PPA: USPTO #63/996,819
"""

import argparse
import hashlib
import io
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

# Fix Windows cp1252 encoding
if sys.stdout.encoding != "utf-8":
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
if sys.stderr.encoding != "utf-8":
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# ---- Terminal colors --------------------------------------------------------

G = "\033[92m"  # green
R = "\033[91m"  # red
Y = "\033[93m"  # yellow
C = "\033[96m"  # cyan
B = "\033[1m"   # bold
DIM = "\033[2m"
X = "\033[0m"   # reset


# ---- Domain configuration --------------------------------------------------

DOMAIN_CONFIG = {
    "ml": {
        "claim": "ML_BENCH-01",
        "module": "backend.progress.mlbench1_accuracy_certificate",
        "func": "run_certificate",
        "description": "ML benchmark accuracy verification",
        "defaults": {
            "seed": 42,
            "claimed_accuracy": 0.90,
            "accuracy_tolerance": 0.02,
            "n_samples": 1000,
        },
    },
    "pharma": {
        "claim": "PHARMA-01",
        "module": "backend.progress.pharma1_admet_certificate",
        "func": "run_certificate",
        "description": "ADMET prediction verification (FDA 21 CFR Part 11)",
        "defaults": {
            "seed": 42,
            "property_name": "solubility",
            "claimed_value": -3.5,
            "tolerance": 0.5,
        },
    },
    "finance": {
        "claim": "FINRISK-01",
        "module": "backend.progress.finrisk1_var_certificate",
        "func": "run_certificate",
        "description": "Value at Risk model verification (Basel III)",
        "defaults": {
            "seed": 42,
            "claimed_var": 0.02,
            "var_tolerance": 0.005,
            "confidence_level": 0.99,
        },
    },
    "materials": {
        "claim": "MTR-1",
        "module": "backend.progress.mtr1_calibration",
        "func": "run_calibration",
        "description": "Young's modulus calibration (E=70GPa aluminum)",
        "defaults": {
            "seed": 42,
            "E_true": 70e9,
        },
    },
    "digital_twin": {
        "claim": "DT-FEM-01",
        "module": "backend.progress.dtfem1_displacement_verification",
        "func": "run_certificate",
        "description": "FEM displacement verification",
        "defaults": {
            "seed": 42,
        },
    },
    "physics": {
        "claim": "PHYS-01",
        "module": "backend.progress.phys01_boltzmann",
        "func": "run_verification",
        "description": "Boltzmann constant verification (SI 2019 exact)",
        "defaults": {
            "T": 300.0,
        },
    },
    "systems": {
        "claim": "SYSID-01",
        "module": "backend.progress.sysid1_arx_calibration",
        "func": "run_calibration",
        "description": "ARX system identification calibration",
        "defaults": {
            "seed": 42,
            "a_true": 0.9,
            "b_true": 0.5,
            "n_steps": 50,
            "u_max": 1.0,
        },
    },
    "agent": {
        "claim": "AGENT-DRIFT-01",
        "module": "backend.progress.agent_drift_monitor",
        "func": "run_agent_drift_monitor",
        "description": "Agent drift monitoring (composite drift check)",
        "defaults": {
            "baseline": {
                "tests_per_phase": 47.0,
                "pass_rate": 1.0,
                "regressions": 0.0,
                "verifier_iterations": 1.0,
            },
            "current": {
                "tests_per_phase": 47.0,
                "pass_rate": 1.0,
                "regressions": 0.0,
                "verifier_iterations": 1.0,
            },
            "drift_threshold_pct": 20.0,
        },
    },
}


# ---- Step Chain Verification ------------------------------------------------

def _hash_step(step_name: str, step_data: dict, prev_hash: str) -> str:
    """Hash a single execution step chained to the previous step hash."""
    content = json.dumps(
        {"step": step_name, "data": step_data, "prev_hash": prev_hash},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


# ---- Bundle creation --------------------------------------------------------

def _create_pack_manifest(bundle_dir: Path, files_to_include: list) -> dict:
    """Create pack_manifest.json with SHA-256 integrity for all files."""
    entries = []
    for fpath in sorted(files_to_include):
        relpath = str(fpath.relative_to(bundle_dir)).replace("\\", "/")
        sha = hashlib.sha256(fpath.read_bytes()).hexdigest()
        entries.append({"relpath": relpath, "sha256": sha})

    lines = "\n".join(
        f"{e['relpath']}:{e['sha256']}" for e in sorted(entries, key=lambda x: x["relpath"])
    )
    root_hash = hashlib.sha256(lines.encode("utf-8")).hexdigest()

    manifest = {
        "protocol_version": 1,
        "files": entries,
        "root_hash": root_hash,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    manifest_path = bundle_dir / "pack_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def _sign_bundle(bundle_dir: Path, *, key_path=None) -> dict:
    """Sign the manifest root hash (Layer 4). No key is ever written into the bundle.

    With key_path the bundle is signed with that key (HMAC or Ed25519), as
    `mg.py sign bundle` does. Without it, a one-time Ed25519 key is generated,
    used once and discarded; its public half is stored in the signature file.

    A signature made with a one-time key shows that the bundle was not changed
    after signing by anyone who lacks that key. It says who signed only to a
    verifier who received the key fingerprint from the signer through a channel
    they trust. For a lasting identity, sign with your own key (--key).
    """
    from scripts import mg_sign

    if key_path is not None:
        return mg_sign.sign_bundle(bundle_dir, Path(key_path))

    from scripts.mg_ed25519 import KEY_VERSION, generate_keypair
    from scripts.mg_ed25519 import sign as ed25519_sign

    manifest = json.loads((bundle_dir / "pack_manifest.json").read_text(encoding="utf-8"))
    root_hash = manifest["root_hash"]

    private_seed, public_key = generate_keypair()
    signature = ed25519_sign(private_seed, root_hash.encode("utf-8")).hex()
    del private_seed  # one-time key: the private half is not kept anywhere

    sig_dict = {
        "version": KEY_VERSION,
        "signed_root_hash": root_hash,
        "signature": signature,
        "key_fingerprint": hashlib.sha256(public_key).hexdigest(),
        "public_key_hex": public_key.hex(),
        "note": (
            "Signed with a one-time Ed25519 key. Verify with: python scripts/mg_sign.py "
            "verify --pack <dir> --fingerprint <fingerprint received from the signer>"
        ),
    }
    (bundle_dir / "bundle_signature.json").write_text(
        json.dumps(sig_dict, indent=2), encoding="utf-8"
    )
    return sig_dict


def _create_temporal_commitment(bundle_dir: Path) -> dict:
    """Create Layer 5 temporal commitment (local timestamp mode)."""
    manifest_path = bundle_dir / "pack_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    root_hash = manifest["root_hash"]

    pre_commitment_hash = hashlib.sha256(root_hash.encode("utf-8")).hexdigest()

    tc = {
        "version": "temporal-nist-v1",
        "root_hash": root_hash,
        "pre_commitment_hash": pre_commitment_hash,
        "beacon_output_value": None,
        "beacon_timestamp": None,
        "beacon_pulse_uri": None,
        "beacon_status": "unavailable",
        "local_timestamp": datetime.now(timezone.utc).isoformat(),
        "temporal_binding": None,
    }

    tc_path = bundle_dir / "temporal_commitment.json"
    tc_path.write_text(json.dumps(tc, indent=2), encoding="utf-8")
    return tc


# The three files that describe the manifest and therefore live outside it.
# The same set is accepted by every verifier (scripts/mg.py, FAULT_012).
_EXCLUDED_FROM_MANIFEST = {
    "pack_manifest.json",
    "bundle_signature.json",
    "temporal_commitment.json",
}


def _rebuild_manifest(bundle_dir: Path) -> dict:
    """Rebuild pack_manifest.json (excludes signature and temporal record -- they reference the manifest, not vice versa)."""
    all_files = []
    for f in sorted(bundle_dir.rglob("*")):
        if f.is_file() and f.name not in _EXCLUDED_FROM_MANIFEST:
            all_files.append(f)

    entries = []
    for fpath in all_files:
        relpath = str(fpath.relative_to(bundle_dir)).replace("\\", "/")
        sha = hashlib.sha256(fpath.read_bytes()).hexdigest()
        entries.append({"relpath": relpath, "sha256": sha})

    lines = "\n".join(
        f"{e['relpath']}:{e['sha256']}" for e in sorted(entries, key=lambda x: x["relpath"])
    )
    root_hash = hashlib.sha256(lines.encode("utf-8")).hexdigest()

    manifest = {
        "protocol_version": 1,
        "files": entries,
        "root_hash": root_hash,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    manifest_path = bundle_dir / "pack_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


# ---- Verification -----------------------------------------------------------

def verify_bundle(bundle_dir: Path, *, key_path=None, fingerprint=None) -> tuple:
    """
    Verify a bundle through all 5 layers.
    Returns (passed: bool, results: list[tuple[str, bool, str]]).

    The checks are those of scripts/mg_verify_standalone.py, so this tool and
    the standalone verifier give the same verdict on the same bundle. The
    signature is checked only against key_path (the signer's key file) or
    fingerprint (the signer's Ed25519 key fingerprint). A key is never read
    from inside the bundle. Use layer_status() to tell a checked layer from a
    skipped one.
    """
    from scripts import mg_verify_standalone as sv

    bundle_dir = Path(bundle_dir)
    results = []

    ok, msg, manifest = sv.verify_layer1_integrity(bundle_dir)
    results.append(("Layer 1 - SHA-256 Integrity", ok, msg))
    if not ok:
        return False, results

    ok, msg, _claim_info = sv.verify_layer2_semantic(bundle_dir)
    results.append(("Layer 2 - Semantic Verification", ok, msg))
    if not ok:
        return False, results

    ok, msg = sv.verify_layer3_step_chain(bundle_dir)
    results.append(("Layer 3 - Step Chain", ok, msg))
    if not ok:
        return False, results

    ok, msg = sv.verify_layer4_signature(bundle_dir, manifest,
                                         key_path=key_path, fingerprint=fingerprint)
    results.append(("Layer 4 - Bundle Signature", ok, msg))
    if not ok:
        return False, results

    ok, msg = sv.verify_layer5_temporal(bundle_dir, manifest)
    results.append(("Layer 5 - Temporal Commitment", ok, msg))
    if not ok:
        return False, results

    return True, results


def layer_status(passed: bool, detail: str) -> str:
    """'pass', 'fail' or 'skip' for one layer result (see mg_verify_standalone.layer_status)."""
    from scripts import mg_verify_standalone as sv
    return sv.layer_status(passed, detail)


def _signer_fingerprint(bundle_dir: Path):
    """Fingerprint stated in a bundle's signature file, or None.

    Only the party that has just signed the bundle may rely on this value.
    Anyone else must get the fingerprint from the signer, not from the bundle.
    """
    sig_path = Path(bundle_dir) / "bundle_signature.json"
    if not sig_path.exists():
        return None
    try:
        return json.loads(sig_path.read_text(encoding="utf-8")).get("key_fingerprint")
    except (json.JSONDecodeError, OSError):
        return None


# ---- Print helpers ----------------------------------------------------------

def _print_header():
    print()
    print(f"{B}{C}  MetaGenesis Core -- Verification Protocol{X}")
    print(f"{DIM}  Tamper-evident computation certification{X}")
    print(f"{DIM}  PPA: USPTO #63/996,819{X}")
    print()


def _print_layer_results(results: list):
    print(f"\n{B}  Verification Results{X}")
    print(f"  {'=' * 60}")
    for name, passed, detail in results:
        status = layer_status(passed, detail)
        icon = {"pass": f"{G}PASS{X}", "fail": f"{R}FAIL{X}", "skip": f"{Y}SKIP{X}"}[status]
        print(f"  [{icon}] {name}")
        print(f"         {DIM}{detail}{X}")
    print(f"  {'=' * 60}")


def _print_receipt(claim_result: dict, bundle_dir: Path = None, *, layer_results=None):
    """Print and optionally save a verification receipt after PASS."""
    try:
        from scripts.mg_receipt import format_receipt, generate_receipt
        receipt_text = format_receipt(claim_result, layer_results=layer_results)
        print(f"\n{receipt_text}")

        # Save receipt to reports/receipts/ if bundle_dir provided
        if bundle_dir is not None:
            trace_root = claim_result.get("trace_root_hash", "unknown")
            receipts_dir = REPO_ROOT / "reports" / "receipts"
            receipts_dir.mkdir(parents=True, exist_ok=True)
            receipt_filename = f"{trace_root[:16]}_receipt.txt"
            receipt_path = receipts_dir / receipt_filename
            receipt_path.write_text(receipt_text, encoding="utf-8")
            print(f"  {DIM}Receipt saved: {receipt_path}{X}")
    except Exception as e:
        # Receipt generation is best-effort; don't break the main flow
        print(f"  {DIM}(Receipt generation skipped: {e}){X}")


def _checked_note(layer_results) -> str:
    """One line saying how many layers were actually checked."""
    if not layer_results:
        return "Bundle verified."
    skipped = [n for n, ok, d in layer_results if layer_status(ok, d) == "skip"]
    if not skipped:
        return f"All {len(layer_results)} layers verified. Bundle is tamper-evident."
    return (f"{len(layer_results) - len(skipped)} of {len(layer_results)} layers checked; "
            f"not checked: {'; '.join(skipped)}.")


def _print_summary(domain: str, claim_result: dict, bundle_dir: Path, all_passed: bool,
                   *, layer_results=None):
    claim_id = claim_result.get("mtr_phase", "?")
    result = claim_result.get("result", {})
    passed = result.get("pass", False)
    trace_root = claim_result.get("trace_root_hash", "?")

    print(f"\n{B}  Bundle Summary{X}")
    print(f"  Domain:           {domain}")
    print(f"  Claim:            {claim_id}")
    print(f"  Claim result:     {'PASS' if passed else 'FAIL'}")
    print(f"  Trace root hash:  {trace_root[:32]}...")
    print(f"  Bundle location:  {bundle_dir}")

    if all_passed:
        print(f"\n  {G}{B}  VERIFICATION: PASS  {X}")
        print(f"  {DIM}{_checked_note(layer_results)}{X}")
    else:
        print(f"\n  {R}{B}  VERIFICATION: FAIL  {X}")
    print()


# ---- Core pipeline ----------------------------------------------------------

def run_claim(domain: str, user_data_path: str = None) -> dict:
    """Run a claim for the given domain. Returns the claim result dict."""
    if domain not in DOMAIN_CONFIG:
        raise ValueError(f"Unknown domain: {domain}. Supported: {', '.join(DOMAIN_CONFIG.keys())}")

    config = DOMAIN_CONFIG[domain]
    mod = __import__(config["module"], fromlist=[config["func"]])
    func = getattr(mod, config["func"])

    if user_data_path is not None:
        # Load user data and merge with defaults
        data_path = Path(user_data_path)
        if not data_path.exists():
            raise FileNotFoundError(f"Data file not found: {user_data_path}")
        user_params = json.loads(data_path.read_text(encoding="utf-8"))
        params = {**config["defaults"], **user_params}
    else:
        params = dict(config["defaults"])

    return func(**params)


def create_bundle(claim_result: dict, output_dir: str = None, *, key_path: str = None) -> Path:
    """Create a signed, timestamped verification bundle from a claim result.

    Architecture: manifest covers evidence files only. The signature and the
    temporal commitment are *about* the manifest (they reference its
    root_hash) and are therefore excluded from the manifest itself. This avoids
    circular dependency. No signing key is written into the bundle; pass
    key_path to sign with your own key instead of a one-time key.
    """
    if output_dir:
        bundle_dir = Path(output_dir)
        if bundle_dir.exists():
            shutil.rmtree(bundle_dir)
        bundle_dir.mkdir(parents=True, exist_ok=True)
    else:
        bundle_dir = Path(tempfile.mkdtemp(prefix="mg_bundle_"))

    # Write evidence
    evidence_path = bundle_dir / "evidence.json"
    evidence_path.write_text(json.dumps(claim_result, indent=2), encoding="utf-8")

    # Build manifest covering evidence only (Layer 1)
    _rebuild_manifest(bundle_dir)

    # Sign the manifest root_hash (Layer 4)
    _sign_bundle(bundle_dir, key_path=key_path)

    # Temporal commitment referencing root_hash (Layer 5)
    _create_temporal_commitment(bundle_dir)

    return bundle_dir


def demo_pipeline() -> int:
    """Run the full demo pipeline: generate data, run claim, pack, sign, verify."""
    _print_header()
    print(f"  {B}Demo Mode{X} -- ML benchmark accuracy verification")
    print(f"  {DIM}Generating synthetic ML data, running ML_BENCH-01...{X}")
    print()

    # Step 1: Run ML_BENCH-01
    print(f"  {C}[1/5]{X} Running ML_BENCH-01 claim...")
    result = run_claim("ml")
    claim_passed = result.get("result", {}).get("pass", False)
    acc = result.get("result", {}).get("actual_accuracy", 0)
    print(f"        Claimed accuracy: 0.90")
    print(f"        Actual accuracy:  {acc:.4f}")
    print(f"        Tolerance:        0.02")
    print(f"        Result:           {G + 'PASS' + X if claim_passed else R + 'FAIL' + X}")

    # Step 2: Create bundle
    print(f"\n  {C}[2/5]{X} Creating verification bundle...")
    bundle_dir = create_bundle(result, output_dir=str(REPO_ROOT / "_client_demo_bundle"))
    print(f"        Bundle: {bundle_dir}")

    # Step 3: Sign bundle
    print(f"\n  {C}[3/5]{X} Bundle signed (Ed25519, one-time key)")
    # This process signed the bundle a moment ago, so it may take the
    # fingerprint from the signature file. A third party must receive the
    # fingerprint from the signer instead.
    signer_fp = _signer_fingerprint(bundle_dir)
    print(f"        Key fingerprint: {signer_fp[:32]}...")
    print(f"        {DIM}Give the full fingerprint to whoever verifies the bundle.{X}")

    # Step 4: Temporal commitment
    print(f"\n  {C}[4/5]{X} Temporal commitment created")
    tc_path = bundle_dir / "temporal_commitment.json"
    tc = json.loads(tc_path.read_text(encoding="utf-8"))
    print(f"        Pre-commitment:  {tc['pre_commitment_hash'][:32]}...")
    print(f"        Beacon status:   {tc['beacon_status']}")

    # Step 5: Verify all 5 layers
    print(f"\n  {C}[5/5]{X} Verifying bundle (all 5 layers)...")
    all_passed, layer_results = verify_bundle(bundle_dir, fingerprint=signer_fp)

    _print_layer_results(layer_results)
    _print_summary("ml", result, bundle_dir, all_passed, layer_results=layer_results)

    # Generate verification receipt on PASS
    if all_passed:
        _print_receipt(result, layer_results=layer_results)

    # Clean up demo bundle
    if bundle_dir.exists():
        shutil.rmtree(bundle_dir)

    return 0 if all_passed else 1


def cmd_demo(args) -> int:
    """Run demo mode."""
    return demo_pipeline()


def _str_arg(args, name: str):
    """A CLI argument as a string, or None when it is absent or not a string."""
    value = getattr(args, name, None)
    return value if isinstance(value, str) and value else None


def cmd_domain(args) -> int:
    """Create bundle from client data."""
    _print_header()
    domain = args.domain
    data_path = args.data
    output = getattr(args, "output", None)

    config = DOMAIN_CONFIG.get(domain)
    if not config:
        print(f"  {R}ERROR:{X} Unknown domain '{domain}'")
        print(f"  Supported: {', '.join(DOMAIN_CONFIG.keys())}")
        return 1

    print(f"  {B}Domain:{X} {domain} -- {config['description']}")
    print(f"  {B}Claim:{X}  {config['claim']}")
    if data_path:
        print(f"  {B}Data:{X}   {data_path}")
    print()

    try:
        result = run_claim(domain, user_data_path=data_path)
    except Exception as e:
        print(f"  {R}ERROR:{X} Claim execution failed: {e}")
        return 1

    claim_passed = result.get("result", {}).get("pass", False)
    print(f"  Claim result: {G + 'PASS' + X if claim_passed else R + 'FAIL' + X}")

    out_dir = output or str(Path.cwd() / "bundle")
    key_path = _str_arg(args, "key")
    bundle_dir = create_bundle(result, output_dir=out_dir, key_path=key_path)
    print(f"  Bundle:       {bundle_dir}")

    # This process signed the bundle a moment ago, so it knows the signer.
    signer_fp = _signer_fingerprint(bundle_dir)
    if key_path:
        all_passed, layer_results = verify_bundle(bundle_dir, key_path=key_path)
    else:
        all_passed, layer_results = verify_bundle(bundle_dir, fingerprint=signer_fp)
    _print_layer_results(layer_results)
    _print_summary(domain, result, bundle_dir, all_passed, layer_results=layer_results)
    if signer_fp:
        print(f"  Signer fingerprint: {signer_fp}")
        print(f"  {DIM}Give it to whoever verifies the bundle, through a channel they trust:{X}")
        print(f"  {DIM}  python scripts/mg_verify_standalone.py {bundle_dir} --fingerprint {signer_fp}{X}")
        print()

    # Generate verification receipt on PASS
    if all_passed:
        _print_receipt(result, bundle_dir, layer_results=layer_results)

    return 0 if all_passed else 1


def cmd_verify(args) -> int:
    """Verify an existing bundle."""
    _print_header()
    bundle_dir = Path(args.verify)
    if not bundle_dir.exists():
        print(f"  {R}ERROR:{X} Bundle directory not found: {bundle_dir}")
        return 1

    print(f"  {B}Verifying bundle:{X} {bundle_dir}")
    print()

    from scripts.mg_verify_standalone import bundle_directory
    try:
        with bundle_directory(bundle_dir) as unpacked:
            return _verify_and_report(args, unpacked)
    except ValueError as e:
        print(f"  {R}ERROR:{X} {e}")
        return 1


def _verify_and_report(args, bundle_dir: Path) -> int:
    """Verify the bundle in bundle_dir (already unpacked if it came as a zip) and print the result."""
    all_passed, layer_results = verify_bundle(
        bundle_dir, key_path=_str_arg(args, "key"), fingerprint=_str_arg(args, "fingerprint")
    )
    _print_layer_results(layer_results)

    if all_passed:
        print(f"\n  {G}{B}  VERIFICATION: PASS  {X}")
        print(f"  {DIM}{_checked_note(layer_results)}{X}")

        # Generate verification receipt on PASS
        evidence_path = bundle_dir / "evidence.json"
        if evidence_path.exists():
            claim_result = json.loads(evidence_path.read_text(encoding="utf-8"))
            _print_receipt(claim_result, bundle_dir, layer_results=layer_results)
    else:
        print(f"\n  {R}{B}  VERIFICATION: FAIL  {X}")
        for name, ok, detail in layer_results:
            if not ok:
                print(f"  {R}Failed:{X} {name}: {detail}")
    print()
    return 0 if all_passed else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="mg_client",
        description="MetaGenesis Core -- Client-Facing Bundle Generator",
    )
    parser.add_argument(
        "--demo", action="store_true",
        help="Run full demo (ML benchmark, pack, sign, verify)",
    )
    parser.add_argument(
        "--domain", choices=list(DOMAIN_CONFIG.keys()),
        help="Domain for bundle creation",
    )
    parser.add_argument(
        "--data", type=str, default=None,
        help="Path to JSON file with client data parameters",
    )
    parser.add_argument(
        "--output", "-o", type=str, default=None,
        help="Output directory for bundle",
    )
    parser.add_argument(
        "--verify", type=str, default=None,
        help="Path to bundle directory to verify",
    )
    parser.add_argument(
        "--key", type=str, default=None,
        help="Key file: signs a new bundle with your own key, or checks the "
             "signature of the bundle given to --verify",
    )
    parser.add_argument(
        "--fingerprint", type=str, default=None,
        help="With --verify: fingerprint of the signer's Ed25519 key, received from the signer",
    )

    args = parser.parse_args()

    if args.demo:
        return cmd_demo(args)
    elif args.verify:
        return cmd_verify(args)
    elif args.domain:
        return cmd_domain(args)
    else:
        parser.print_help()
        return 0


if __name__ == "__main__":
    sys.exit(main())
