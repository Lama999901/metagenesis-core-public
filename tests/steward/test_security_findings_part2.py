#!/usr/bin/env python3
"""Adversarial confirmation of security findings F4-F6 (continues F1-F3).

  F4 (signature bypass)  : RESOLVED, FAULT_013. A signature check could succeed
                           without checking a signature: `sign verify
                           --fingerprint` compared a public string, and `sign
                           verify` with no key reported success. A party who
                           knew only the signer's public fingerprint passed the
                           documented check with an altered bundle. Ed25519
                           signatures now carry the public key, a fingerprint
                           verifies the signature itself, and a check that
                           verifies nothing fails.

  F5 (key in the bundle) : RESOLVED, FAULT_013. The client tool stored the HMAC
                           signing key inside the bundle, and the client and
                           standalone verifiers read it from there, so anyone
                           holding a bundle could alter it and re-sign it. No
                           key is written into a bundle any more, and a key is
                           never read from one.

  F6 (verifier parity)   : RESOLVED, FAULT_014. The three verifiers disagreed
                           on the same bundle: the core verifier did not examine
                           single-file (SDK / client) bundles beyond Layer 1,
                           and the other two lacked the unlisted-file rule and
                           several semantic rules. They now apply one set of
                           rules; the matrix below pins their agreement.

Every finding is asserted in its secure form.
"""

import copy
import hashlib
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts import mg, mg_client, mg_sign  # noqa: E402
from scripts import mg_verify_standalone as sv  # noqa: E402
from scripts.mg_ed25519 import generate_key_files, generate_keypair  # noqa: E402
from scripts.mg_ed25519 import sign as ed_sign  # noqa: E402
from scripts.mg_ed25519 import verify as ed_verify  # noqa: E402
from sdk.metagenesis import MetaGenesisClient  # noqa: E402

MG = REPO_ROOT / "scripts" / "mg.py"
STANDALONE = REPO_ROOT / "scripts" / "mg_verify_standalone.py"
PUBLISHED = sorted((REPO_ROOT / "proof_library" / "bundles").glob("*.zip"))
META = {"pack_manifest.json", "bundle_signature.json", "temporal_commitment.json"}


# ---- helpers ---------------------------------------------------------------

@pytest.fixture(scope="module")
def claim_result():
    return mg_client.run_claim("ml")


@pytest.fixture()
def signer(tmp_path):
    """An honest signer: (private key file, public key file, fingerprint, key data)."""
    key = generate_key_files(tmp_path / "keys" / "signer.json")
    return (tmp_path / "keys" / "signer.json", tmp_path / "keys" / "signer.pub.json",
            key["fingerprint"], key)


def run(*args):
    return subprocess.run(
        [sys.executable, *[str(a) for a in args]],
        capture_output=True, encoding="utf-8", errors="replace",
        stdin=subprocess.DEVNULL, cwd=str(REPO_ROOT),
    )


def rebuild_manifest(bundle):
    """What anyone can do after editing a bundle: recompute every hash."""
    files = []
    for f in sorted(bundle.rglob("*")):
        rel = f.relative_to(bundle).as_posix()
        if f.is_file() and rel not in META:
            files.append({"relpath": rel, "sha256": hashlib.sha256(f.read_bytes()).hexdigest()})
    lines = "\n".join(f"{e['relpath']}:{e['sha256']}" for e in files)
    root = hashlib.sha256(lines.encode("utf-8")).hexdigest()
    (bundle / "pack_manifest.json").write_text(
        json.dumps({"protocol_version": 1, "files": files, "root_hash": root}), encoding="utf-8")
    return root


def root_hash(bundle):
    return json.loads((bundle / "pack_manifest.json").read_text(encoding="utf-8"))["root_hash"]


def sdk_bundle(tmp_path, result, name="bundle"):
    return Path(MetaGenesisClient().pack(copy.deepcopy(result), str(tmp_path / name)))


def client_bundle(tmp_path, result, name="bundle"):
    return mg_client.create_bundle(copy.deepcopy(result), str(tmp_path / name))


def index_bundle(tmp_path, result, name="bundle"):
    """A bundle in the `mg pack` format: evidence_index.json, a run artifact and a ledger."""
    bundle = tmp_path / name
    (bundle / "runs").mkdir(parents=True)
    artifact = {"trace_id": "trace-1", "canary_mode": False,
                "job_snapshot": {"payload": {"kind": "ml_accuracy"}, "result": copy.deepcopy(result)}}
    (bundle / "runs" / "run.json").write_text(json.dumps(artifact), encoding="utf-8")
    (bundle / "ledger.jsonl").write_text('{"trace_id": "trace-1"}\n', encoding="utf-8")
    (bundle / "evidence_index.json").write_text(json.dumps({"ML_BENCH-01": {
        "job_kind": "ml_accuracy",
        "normal": {"run_relpath": "runs/run.json", "ledger_relpath": "ledger.jsonl"}}}), encoding="utf-8")
    rebuild_manifest(bundle)
    return bundle


def verdicts(bundle, **signer_args):
    """(core, standalone, client) verdicts on one bundle."""
    return (mg._verify_pack(bundle, **signer_args)[0],
            sv.verify_bundle(bundle, **signer_args)[0],
            mg_client.verify_bundle(bundle, **signer_args)[0])


def layer4_status(results):
    name, ok, detail = [r for r in results if "Layer 4" in r[0]][0]
    return sv.layer_status(ok, detail)


def edit_result(bundle):
    path = bundle / "evidence.json"
    evidence = json.loads(path.read_text(encoding="utf-8"))
    evidence["result"]["actual_accuracy"] = 0.999
    path.write_text(json.dumps(evidence), encoding="utf-8")


def forge_signature(bundle, fingerprint, **fields):
    """What a forger without the private key can write: any bytes they like."""
    sig = {"version": "ed25519-v1", "signed_root_hash": root_hash(bundle),
           "signature": "00" * 64, "key_fingerprint": fingerprint}
    sig.update(fields)
    (bundle / "bundle_signature.json").write_text(json.dumps(sig), encoding="utf-8")


# ---- F4: a signature check must check a signature ---------------------------

def test_f4_honest_signature_verifies_by_fingerprint_and_by_key(tmp_path, claim_result, signer):
    key_path, pub_path, fingerprint, _ = signer
    bundle = sdk_bundle(tmp_path, claim_result)
    mg_sign.sign_bundle(bundle, key_path)

    assert run(MG, "sign", "verify", "--pack", bundle, "--fingerprint", fingerprint).returncode == 0
    assert run(MG, "sign", "verify", "--pack", bundle, "--key", pub_path).returncode == 0
    assert run(MG, "verify", "--pack", bundle, "--fingerprint", fingerprint).returncode == 0
    assert run(STANDALONE, bundle, "--fingerprint", fingerprint).returncode == 0
    assert verdicts(bundle, fingerprint=fingerprint) == (True, True, True)
    assert verdicts(bundle, key_path=pub_path) == (True, True, True)
    assert mg._verify_pack(bundle, fingerprint=fingerprint)[2]["signature_ok"] is True


@pytest.mark.parametrize("forgery", ["no_public_key", "victims_public_key", "forgers_public_key"])
def test_f4_forged_signature_is_rejected(tmp_path, claim_result, signer, forgery):
    """The forger knows the signer's public fingerprint and public key, not the private key."""
    key_path, pub_path, fingerprint, key = signer
    bundle = sdk_bundle(tmp_path, claim_result)
    mg_sign.sign_bundle(bundle, key_path)

    edit_result(bundle)
    rebuild_manifest(bundle)
    if forgery == "no_public_key":
        forge_signature(bundle, fingerprint)
    elif forgery == "victims_public_key":
        forge_signature(bundle, fingerprint, public_key_hex=key["public_key_hex"])
    else:
        seed, public = generate_keypair()
        forge_signature(bundle, fingerprint, public_key_hex=public.hex(),
                        signature=ed_sign(seed, root_hash(bundle).encode("utf-8")).hex())

    for command in (
        [MG, "sign", "verify", "--pack", bundle, "--fingerprint", fingerprint],
        [MG, "sign", "verify", "--pack", bundle],
        [MG, "sign", "verify", "--pack", bundle, "--key", pub_path],
        [MG, "verify", "--pack", bundle, "--fingerprint", fingerprint],
        [STANDALONE, bundle, "--fingerprint", fingerprint],
    ):
        result = run(*command)
        assert result.returncode != 0, f"forgery accepted by {command[0].name} {command[1:]}: {result.stdout}"
    assert verdicts(bundle, fingerprint=fingerprint) == (False, False, False)
    assert verdicts(bundle, key_path=pub_path) == (False, False, False)


def test_f4_resigning_with_another_key_fails_pinning_and_is_never_a_pass(tmp_path, claim_result, signer):
    key_path, _pub_path, fingerprint, _ = signer
    bundle = sdk_bundle(tmp_path, claim_result)
    mg_sign.sign_bundle(bundle, key_path)

    edit_result(bundle)
    rebuild_manifest(bundle)
    generate_key_files(tmp_path / "forger" / "key.json")
    mg_sign.sign_bundle(bundle, tmp_path / "forger" / "key.json")  # a valid signature, by the wrong party

    assert verdicts(bundle, fingerprint=fingerprint) == (False, False, False)
    assert run(MG, "sign", "verify", "--pack", bundle, "--fingerprint", fingerprint).returncode != 0
    # Without a pinned signer the bundle is self-consistent and is not rejected,
    # but the signature layer must not be reported as passed anywhere.
    assert run(MG, "sign", "verify", "--pack", bundle).returncode != 0
    ok, _msg, report = mg._verify_pack(bundle)
    assert ok and report["signature_ok"] is None
    assert layer4_status(sv.verify_bundle(bundle)[1]) == "skip"
    assert layer4_status(mg_client.verify_bundle(bundle)[1]) == "skip"
    out = run(STANDALONE, bundle).stdout
    assert "[SKIP] Layer 4" in out and "[PASS] Layer 4" not in out
    assert "signature" in MetaGenesisClient().verify(str(bundle)).skipped


def test_f4_hmac_signature_needs_the_key(tmp_path, claim_result):
    bundle = sdk_bundle(tmp_path, claim_result)
    key = mg_sign.generate_key()
    key_path = tmp_path / "hmac_key.json"
    key_path.write_text(json.dumps(key), encoding="utf-8")
    mg_sign.sign_bundle(bundle, key_path)

    assert run(MG, "sign", "verify", "--pack", bundle, "--fingerprint", key["fingerprint"]).returncode != 0
    assert run(MG, "sign", "verify", "--pack", bundle).returncode != 0
    assert run(MG, "sign", "verify", "--pack", bundle, "--key", key_path).returncode == 0
    assert verdicts(bundle, key_path=key_path) == (True, True, True)
    assert verdicts(bundle, fingerprint=key["fingerprint"]) == (False, False, False)


# ---- F5: no key inside a bundle ---------------------------------------------

def test_f5_client_bundle_holds_no_key_and_verifies_everywhere(tmp_path, claim_result):
    bundle = client_bundle(tmp_path, claim_result)
    names = sorted(p.relative_to(bundle).as_posix() for p in bundle.rglob("*") if p.is_file())
    assert names == ["bundle_signature.json", "evidence.json", "pack_manifest.json",
                     "temporal_commitment.json"]
    sig = json.loads((bundle / "bundle_signature.json").read_text(encoding="utf-8"))
    assert sig["version"] == "ed25519-v1"
    assert not {"private_key_hex", "key_hex"} & set(sig)

    # The command in the README accepts the client tool's own bundles.
    assert run(MG, "verify", "--pack", bundle).returncode == 0
    assert verdicts(bundle) == (True, True, True)
    assert verdicts(bundle, fingerprint=sig["key_fingerprint"]) == (True, True, True)
    assert layer4_status(mg_client.verify_bundle(bundle, fingerprint=sig["key_fingerprint"])[1]) == "pass"
    assert layer4_status(mg_client.verify_bundle(bundle)[1]) == "skip"


def test_f5_key_file_inside_a_bundle_is_rejected(tmp_path, claim_result):
    bundle = client_bundle(tmp_path, claim_result)
    (bundle / "signing_key.json").write_text(json.dumps(mg_sign.generate_key()), encoding="utf-8")
    assert verdicts(bundle) == (False, False, False)


def test_f5_edit_and_resign_is_caught_by_the_pinned_fingerprint(tmp_path, claim_result):
    bundle = client_bundle(tmp_path, claim_result)
    fingerprint = json.loads((bundle / "bundle_signature.json").read_text(encoding="utf-8"))["key_fingerprint"]

    edit_result(bundle)
    rebuild_manifest(bundle)
    mg_client._sign_bundle(bundle)                 # the forger regenerates everything they can
    mg_client._create_temporal_commitment(bundle)

    assert verdicts(bundle, fingerprint=fingerprint) == (False, False, False)


def test_f5_unverified_signature_is_never_shown_as_pass(tmp_path, claim_result):
    bundle = sdk_bundle(tmp_path, claim_result)
    (bundle / "bundle_signature.json").write_text(json.dumps({
        "version": "hmac-sha256-v1", "signed_root_hash": root_hash(bundle),
        "signature": "00" * 32, "key_fingerprint": "ab" * 32}), encoding="utf-8")

    result = run(STANDALONE, bundle)
    assert "[SKIP] Layer 4" in result.stdout and "[PASS] Layer 4" not in result.stdout
    assert "Not checked" in result.stdout
    assert layer4_status(mg_client.verify_bundle(bundle)[1]) == "skip"
    assert mg._verify_pack(bundle)[2]["signature_ok"] is None


# ---- F6: three verifiers, one verdict ---------------------------------------

def _evidence(bundle):
    """(path, whole document, the claim result inside it) for either bundle format."""
    path = bundle / "evidence.json"
    if path.exists():
        doc = json.loads(path.read_text(encoding="utf-8"))
        return path, doc, doc
    path = bundle / "runs" / "run.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    return path, doc, doc["job_snapshot"]["result"]


def _rewrite(bundle, change):
    path, doc, claim = _evidence(bundle)
    change(doc, claim)
    path.write_text(json.dumps(doc), encoding="utf-8")
    rebuild_manifest(bundle)


def t_none(bundle):
    pass


def t_modified_file(bundle):
    path = _evidence(bundle)[0]
    path.write_bytes(path.read_bytes() + b" ")


def t_unlisted_file(bundle):
    (bundle / "extra.bin").write_bytes(b"x")


def t_nested_unlisted_file(bundle):
    (bundle / "sub").mkdir()
    (bundle / "sub" / "temporal_commitment.json").write_text("{}", encoding="utf-8")


def t_key_in_bundle(bundle):
    (bundle / "signing_key.json").write_text(json.dumps(mg_sign.generate_key()), encoding="utf-8")


def t_broken_root(bundle):
    _rewrite(bundle, lambda doc, claim: claim.update(trace_root_hash="ab" * 32))


def t_dropped_step(bundle):
    def change(doc, claim):
        claim["execution_trace"] = claim["execution_trace"][:3]
        claim["trace_root_hash"] = claim["execution_trace"][-1]["hash"]
    _rewrite(bundle, change)


def t_reordered_steps(bundle):
    def change(doc, claim):
        trace = claim["execution_trace"]
        trace[1], trace[2] = trace[2], trace[1]
    _rewrite(bundle, change)


def t_stripped_trace(bundle):
    def change(doc, claim):
        claim.pop("execution_trace")
        claim.pop("trace_root_hash")
    _rewrite(bundle, change)


def t_no_protocol_version(bundle):
    path = bundle / "pack_manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest.pop("protocol_version")
    path.write_text(json.dumps(manifest), encoding="utf-8")


def t_temporal_mismatch(bundle):
    (bundle / "temporal_commitment.json").write_text(json.dumps({
        "version": "temporal-nist-v1", "root_hash": "0" * 64, "pre_commitment_hash": "0" * 64,
        "beacon_status": "unavailable", "local_timestamp": "2026-01-01T00:00:00+00:00"}), encoding="utf-8")


def t_wrong_payload_kind(bundle):
    _rewrite(bundle, lambda doc, claim: doc["job_snapshot"]["payload"].update(kind="other"))


def t_empty_ledger(bundle):
    (bundle / "ledger.jsonl").write_text("", encoding="utf-8")
    rebuild_manifest(bundle)


def t_stripped_job_snapshot(bundle):
    _rewrite(bundle, lambda doc, claim: doc.pop("job_snapshot"))


SHAPES = {"sdk": sdk_bundle, "client": client_bundle, "index": index_bundle}
COMMON = {"none": t_none, "modified_file": t_modified_file, "unlisted_file": t_unlisted_file,
          "nested_unlisted_file": t_nested_unlisted_file, "key_in_bundle": t_key_in_bundle,
          "broken_root": t_broken_root, "dropped_step": t_dropped_step,
          "reordered_steps": t_reordered_steps, "stripped_trace": t_stripped_trace,
          "no_protocol_version": t_no_protocol_version, "temporal_mismatch": t_temporal_mismatch}
INDEX_ONLY = {"wrong_payload_kind": t_wrong_payload_kind, "empty_ledger": t_empty_ledger,
              "stripped_job_snapshot": t_stripped_job_snapshot}
CASES = ([(shape, name) for shape in SHAPES for name in COMMON]
         + [("index", name) for name in INDEX_ONLY])
# In the `mg pack` format a run artifact may carry no trace at all (claims that
# predate the step chain). Agreement is required there; the verdict is not pinned.
PARITY_ONLY = {("index", "stripped_trace")}


@pytest.mark.parametrize("shape,tampering", CASES)
def test_f6_three_verifiers_agree(tmp_path, claim_result, shape, tampering):
    bundle = SHAPES[shape](tmp_path, claim_result)
    {**COMMON, **INDEX_ONLY}[tampering](bundle)

    core, standalone, client = verdicts(bundle)
    assert core == standalone == client, (
        f"verifiers disagree on a {shape} bundle with {tampering}: "
        f"core={core} standalone={standalone} client={client}")
    if (shape, tampering) not in PARITY_ONLY:
        assert core is (tampering == "none")


def test_f6_published_bundles_get_one_verdict_from_every_verifier():
    assert len(PUBLISHED) >= 20
    passed = 0
    for archive in PUBLISHED:
        with sv.bundle_directory(archive) as bundle:
            core, standalone, client = verdicts(bundle)
        assert core == standalone == client, archive.name
        passed += core
    # One archive (a test baseline without protocol_version) has never verified.
    assert passed >= len(PUBLISHED) - 1


def test_f6_readme_command_accepts_a_zip(tmp_path, claim_result):
    archive = next(a for a in PUBLISHED if "baseline" not in a.name)
    assert run(MG, "verify", "--pack", archive).returncode == 0
    assert run(STANDALONE, archive).returncode == 0

    # a zip that holds the bundle inside one folder
    bundle = sdk_bundle(tmp_path, claim_result, "inner")
    wrapped = tmp_path / "wrapped.zip"
    with zipfile.ZipFile(wrapped, "w") as zf:
        for f in bundle.rglob("*"):
            if f.is_file():
                zf.write(f, f"bundle/{f.relative_to(bundle).as_posix()}")
    assert run(MG, "verify", "--pack", wrapped).returncode == 0
    assert run(STANDALONE, wrapped).returncode == 0


def test_f6_zip_member_outside_the_bundle_is_refused(tmp_path):
    archive = tmp_path / "work" / "evil.zip"
    archive.parent.mkdir()
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("../escape.txt", "x")
        zf.writestr("pack_manifest.json", "{}")
    with pytest.raises(ValueError):
        with sv.bundle_directory(archive):
            pass
    assert run(MG, "verify", "--pack", archive).returncode != 0
    assert run(STANDALONE, archive).returncode != 0
    assert not (tmp_path / "escape.txt").exists()


# ---- supporting checks ------------------------------------------------------

def test_embedded_ed25519_agrees_with_the_reference_implementation():
    # RFC 8032, section 7.1, TEST 1
    seed = bytes.fromhex("9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60")
    public = bytes.fromhex("d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
    signature = bytes.fromhex(
        "e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
        "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b")
    assert generate_keypair(seed)[1] == public
    assert sv.ed25519_verify(public, b"", signature) and ed_verify(public, b"", signature)

    for i in range(6):
        seed, public = generate_keypair(hashlib.sha256(bytes([i])).digest())
        other = generate_keypair(hashlib.sha256(bytes([i + 100])).digest())[1]
        message = b"message %d" % i
        good = ed_sign(seed, message)
        flipped = bytes([good[0] ^ 1]) + good[1:]
        assert sv.ed25519_verify(public, message, good)
        for case in ((public, message, good), (public, message + b"x", good), (public, message, flipped),
                     (other, message, good), (public, message, good[:63]), (public[:31], message, good),
                     (public, message, bytes(64))):
            assert sv.ed25519_verify(*case) == ed_verify(*case)


def test_receipts_state_what_was_checked(tmp_path, claim_result):
    from scripts.mg_receipt import format_receipt
    bundle = client_bundle(tmp_path, claim_result)
    fingerprint = json.loads((bundle / "bundle_signature.json").read_text(encoding="utf-8"))["key_fingerprint"]

    unpinned = format_receipt(claim_result, layer_results=mg_client.verify_bundle(bundle)[1])
    assert "4 of 5 verification layers checked" in unpinned
    assert "Not checked: Layer 4 - Bundle Signature" in unpinned

    pinned = format_receipt(
        claim_result, layer_results=mg_client.verify_bundle(bundle, fingerprint=fingerprint)[1])
    assert "all 5 verification layers checked" in pinned

    bare = format_receipt(claim_result)  # nothing was verified, so nothing is claimed
    assert "all 5" not in bare and "No trust required" not in bare
