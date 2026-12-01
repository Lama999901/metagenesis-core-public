# MetaGenesis Verification Protocol (MVP) v1.0

## What this is

MVP is an open protocol specification for packaging computational claims
into independently verifiable evidence bundles.

A bundle created by any MVP-compliant implementation can be verified by
any MVP-compliant verifier — offline, without network access, without
trusting the bundle creator, without access to the original environment.

This is not experiment tracking. It is not logging. It is not monitoring.

It answers one question no existing tool answers:

> Can any third party verify this computational result independently —
> without access to the original model, data, or environment?

MVP answers: yes. In 60 seconds. Offline. With five independent verification
layers, each proven by an adversarial test.

---

## The problem this solves

Computational results are central to scientific publications, regulatory
submissions, commercial agreements, and AI product claims. There is no
standard for what "independently verifiable" means for a computational result.

The deeper problem: even when provenance exists, it proves only that a number
was produced consistently — not that it is grounded in physical reality. A
result that agrees with a physically measured constant (E = 70 GPa for aluminum,
measured independently in thousands of laboratories worldwide) carries
fundamentally different epistemic weight than a result that merely passes an
internally chosen threshold.

MVP addresses both:

1. **Tamper-evident provenance** — the bundle wasn't modified after generation
2. **Physical anchor traceability** — the computation agrees with physical reality
3. **Execution integrity** — the computation was performed in the claimed sequence

---

## Five verification layers

Each layer catches attacks that the previous layers miss.

### Layer 1 — Integrity (SHA-256)

Detects: any file modified after bundle generation.
How: SHA-256 hash of every file + root_hash over all hashes.
Bypassed by: removing evidence and recomputing hashes.

### Layer 2 — Semantic

Detects: evidence stripped, hashes recomputed (integrity says PASS, semantic says FAIL).
How: independently verifies required keys (`job_snapshot`, `payload.kind`, `canary_mode`).
Bypassed by: submitting a structurally valid artifact with modified computation inputs.

Proven by adversarial test:
```
tests/steward/test_cert02_pack_includes_evidence_and_semantic_verify.py
::test_semantic_negative_missing_job_snapshot_fails_verify
```

### Layer 3 — Step Chain

Detects: computation inputs changed, steps reordered, steps skipped
         (layers 1 and 2 both say PASS, step chain says FAIL).
How: cryptographic hash chain over the execution sequence.

```
step 1: init_params       → hash_1 = SHA256(step1_data + "genesis")
step 2: compute           → hash_2 = SHA256(step2_data + hash_1)
step 3: metrics           → hash_3 = SHA256(step3_data + hash_2)
step 4: threshold_check   → trace_root_hash = SHA256(step4_data + hash_3)
```

`trace_root_hash` commits to the entire execution sequence. Change any input,
skip any step, reorder any step — `trace_root_hash` breaks.

Not blockchain. No network. No tokens. Same concept as git commits.
Works offline. No external dependencies.

Proven by adversarial test:
```
tests/steward/test_cert03_step_chain_verify.py
::TestStepChainVerification::test_tampered_trace_root_hash_fails
```

### Layer 4 — Bundle Signing (HMAC-SHA256 + Ed25519)

Detects: a bundle that was not signed with the signer's key (layers 1–3 pass;
layer 4 catches it).
How: HMAC-SHA256 (shared secret) or Ed25519 (asymmetric) signature over root_hash.
An Ed25519 signature file carries the public key. The verifier supplies the
signer's fingerprint (`--fingerprint`) or key file (`--key`); the signature is
checked under a key that must match it. Without one of them the layer is
reported as not checked. No key is stored in a bundle, and none is read from one
(FAULT_013).
Proven by adversarial tests:
```
tests/steward/test_cert07_bundle_signing.py
tests/steward/test_cert09_ed25519_attacks.py
```

### Layer 5 — Temporal Commitment (NIST Randomness Beacon)

Detects: backdated bundles — proves WHEN a bundle was signed.
How: SHA-256(root_hash) committed before NIST Beacon pulse fetched,
then binding = SHA-256(pre_commitment + beacon_value).
Proven by adversarial tests:
```
tests/steward/test_cert10_temporal_attacks.py
```

All five layers run on every `mg.py verify --pack bundle.zip`. The signature is checked against a signer only when `--fingerprint` or `--key` is given; a layer that had nothing to check is reported as skipped, not as passed.

---

## Physical Anchor Chain (Cross-Claim Cryptographic Chain)

### Why this matters

Most verification systems prove consistency: "this number hasn't changed."
That is necessary but insufficient. A number can be consistently wrong.

The physical anchor chain proves something stronger: the computation
agrees with physical reality itself. Not with an internally chosen
threshold. Not with a model's own output. With a property of the
universe that has been measured independently in thousands of
laboratories worldwide and, since the 2019 SI redefinition, is
defined exactly — with zero uncertainty.

**Example in plain language:** aluminum has a Young's Modulus of
approximately 70 GPa. This is not an opinion or a convention. It is
a measured property of the physical universe. When MetaGenesis Core
verifies a finite element simulation of an aluminum part, it traces
the verification chain back to this physical constant. If the
simulation disagrees with physical reality beyond the accepted
measurement uncertainty, the verification fails. No amount of hash
manipulation can make 70 GPa equal 80 GPa.

The strongest anchors in the protocol are the SI 2019 exact constants:
Boltzmann's constant (kB = 1.380649 x 10^-23 J/K) and Avogadro's
number (NA = 6.02214076 x 10^23 mol^-1). These are defined values
with zero uncertainty — they will never be revised. A verification
chain anchored to these constants is anchored to something permanent.

We anchor every computation to a physical constant that humanity defined
in 2019 and will never redefine. kB = 1.380649e-23 J/K -- the Boltzmann
constant. This is not a threshold we chose. It is physical reality. Any
chain that starts here cannot be disputed.

Avogadro's number (NA = 6.02214076e23 mol-1) carries the same permanence.
These constants were not measured -- they were defined by international
agreement. Their uncertainty is exactly zero. A verification chain anchored
to these values is anchored to something that will outlast any institution,
any company, any government.

**What this does NOT apply to:** ML accuracy, financial risk models,
pharma predictions, and other domains where thresholds are human
conventions (|accuracy change| <= 0.02 is a choice, not physics).
For these domains, the protocol provides tamper-evident provenance
only. This distinction is documented as SCOPE_001 in known_faults.yaml
and is central to the protocol's intellectual honesty.

### How it works

Each claim's `trace_root_hash` can be embedded as `anchor_hash` in the
next claim's Step Chain. This cryptographically links the entire chain
from physical measurement to simulation output to drift monitoring:

```
Physical reality:  E = 70 GPa  (aluminum — measured in thousands of labs)
        |
MTR-1   trace_root_hash: "abc..."  (calibration against physical constant)
        |  anchor_hash="abc..." baked into DT-FEM-01 Step 1
DT-FEM-01  trace_root_hash: "def..."  (FEM output vs physical reference)
        |  anchor_hash="def..." baked into DRIFT-01 Step 1
DRIFT-01   trace_root_hash: "ghi..."  (drift against verified anchor)
```

DRIFT-01's `trace_root_hash` now cryptographically commits to the entire
chain from physical measurement to current simulation state.

Tampering any link breaks all downstream hashes.
Any third party verifies the full chain offline with one command.

Proven by:
```
tests/steward/test_cross_claim_chain.py
::TestCrossClaimChain::test_full_chain_is_cryptographically_linked
::TestCrossClaimChain::test_tampered_anchor_hash_changes_chain
```

---

## Bundle structure

An MVP-compliant bundle is a directory (or ZIP archive):

```
bundle/
  pack_manifest.json        ← Layer 1: SHA-256 integrity manifest
  evidence_index.json       ← claim mapping
  claims/
    dossier_<CLAIM_ID>.md   ← human-readable claim summary
  evidence/
    <CLAIM_ID>/
      normal/
        run_artifact.json   ← authoritative run result
        ledger_snapshot.jsonl
      canary/
        run_artifact.json   ← non-authoritative canary run
        ledger_snapshot.jsonl
```

---

## run_artifact.json

The evidence artifact produced by a single job run. Must contain:

```json
{
  "trace_id": "<uuid>",
  "canary_mode": false,
  "job_snapshot": {
    "payload": { "kind": "<job_kind>" },
    "result": {
      "mtr_phase": "<CLAIM_ID>",
      "inputs": { ... },
      "result": { "pass": true, ... },
      "execution_trace": [
        {"step": 1, "name": "init_params", "hash": "<sha256>"},
        {"step": 2, "name": "compute",     "hash": "<sha256>"},
        {"step": 3, "name": "metrics",     "hash": "<sha256>"},
        {"step": 4, "name": "threshold_check", "hash": "<sha256>"}
      ],
      "trace_root_hash": "<sha256 of final step>"
    }
  }
}
```

---

## Verification algorithm

```
INPUT: bundle path

STEP 1 — Integrity (Layer 1)
  Load pack_manifest.json
  For each file: compute SHA-256, compare to manifest
  Recompute root_hash, compare to manifest
  Any mismatch → FAIL("integrity: ...")

STEP 2 — Semantic (Layer 2)
  For each claim in evidence_index:
    Check job_snapshot present → FAIL if missing
    Check payload.kind matches job_kind → FAIL if wrong
    Check canary_mode == false → FAIL if wrong
    Check mtr_phase present in result → FAIL if missing

STEP 3 — Step Chain (Layer 3)
  If execution_trace present in result:
    Verify each step hash is valid 64-char lowercase hex
    Verify trace_root_hash == execution_trace[-1]["hash"]
    Any mismatch → FAIL("Step Chain broken — ...")

OUTPUT: PASS or FAIL with specific reason
```

---

## Governance invariant

Every registered claim must have a corresponding runner dispatch.
Every runner dispatch must have a registered claim.

```
runner dispatch kinds
    ↕  must be equal (bidirectional)
claim_index job_kinds
    ↕  must be equal (bidirectional)
canonical_state current_claims_list
```

Enforced automatically by `python scripts/steward_audit.py` on every PR.
Not by human review. Not periodically. On every merge.

---

## Claim lifecycle

To extend MVP to a new computational domain:

1. Implement: `backend/progress/<claim_id>.py` — `JOB_KIND` constant, `run_*()` function,
   4-step Step Chain producing `execution_trace` + `trace_root_hash`
2. Dispatch: add dispatch block in `runner._execute_job_logic()`
3. Register: add claim section in `reports/scientific_claim_index.md`
4. Anchor: add claim_id to `reports/canonical_state.md`
5. Test: pass / fail / adversarial / determinism / Step Chain integrity
6. Verify: `python scripts/steward_audit.py` → PASS

---

## Active claims and domains

| Claim | Domain | Threshold | Physical Anchor |
|-------|--------|-----------|-----------------|
| MTR-1 | Materials — Young's Modulus | `rel_err ≤ 0.01` | E = 70 GPa (aluminum) |
| MTR-2 | Materials — Thermal Conductivity | `rel_err ≤ 0.02` | Physical constant |
| MTR-3 | Materials — Multilayer Contact | `rel_err_k ≤ 0.03` | Physical constant |
| SYSID-01 | System Identification | `rel_err_a/b ≤ 0.03` | — |
| DATA-PIPE-01 | Data Pipelines | schema pass · range pass | — |
| DRIFT-01 | Drift Monitoring | `drift ≤ 5.0%` | MTR-1 anchor |
| ML_BENCH-01 | ML — Classification | `\|Δacc\| ≤ 0.02` | — |
| DT-FEM-01 | Digital Twin / FEM | `rel_err ≤ 0.02` | MTR-1 anchor |
| ML_BENCH-02 | ML — Regression | `\|ΔRMSE\| ≤ 0.02` | — |
| ML_BENCH-03 | ML — Time-Series | `\|ΔMAPE\| ≤ 0.02` | — |
| PHARMA-01 | Pharma — ADMET | `\|Δprop\| ≤ tolerance` | — |
| FINRISK-01 | Finance — VaR | `\|ΔVaR\| ≤ tolerance` | — |
| DT-SENSOR-01 | IoT — Sensor Integrity | schema + range + temporal | — |
| DT-CALIB-LOOP-01 | Digital Twin — Convergence | drift_pct decreasing | DRIFT-01 anchor |
| AGENT-DRIFT-01 | Agent Quality — Self-Verification | `composite_drift <= 20%` | — |
| MTR-4 | Materials — Titanium Ti-6Al-4V | `rel_err ≤ 0.01` | E = 114 GPa |
| MTR-5 | Materials — Stainless Steel SS316L | `rel_err ≤ 0.01` | E = 193 GPa |
| MTR-6 | Materials — Copper Conductivity | `rel_err ≤ 0.02` | k = 401 W/(m·K) |
| PHYS-01 | Fundamental Physics — Boltzmann | `rel_err ≤ 1e-9` | kB = 1.380649e-23 J/K (SI 2019 exact) |
| PHYS-02 | Fundamental Physics — Avogadro | `rel_err ≤ 1e-8` | NA = 6.022e23 mol⁻¹ (SI 2019 exact) |

Physical anchor applies to: MTR-1/2/3/4/5/6, PHYS-01/02, DT-FEM-01, DRIFT-01, DT-CALIB-LOOP-01.
Tamper-evident provenance: all 20 claims (SCOPE_001).
Documented in `reports/known_faults.yaml` :: SCOPE_001.

---

## Threat model and honest limitations

The protocol is tamper-evident under the following assumptions:

1. **Trusted verifier software.** The party running `mg.py verify` uses
   an unmodified copy of the verification code. If the verifier itself is
   compromised, PASS/FAIL results are meaningless. This is analogous to
   any notary system: the notary stamp is only as trustworthy as the
   entity stamping. Mitigation: the verifier is open-source (MIT licensed),
   deterministic, and can be audited by any party before use.

2. **SHA-256 collision resistance.** If SHA-256 is broken, Layers 1 and 3
   can be bypassed. This is a shared assumption with git, TLS, and every
   cryptographic system in use today. Mitigation: when SHA-256 is broken,
   the hash algorithm in the Step Chain can be upgraded without changing
   the protocol structure.

3. **Signing key secrecy.** Layer 4 assumes the signing key has not been
   stolen. A stolen key allows forging signatures on tampered bundles, but
   Layers 1-3 still detect content tampering. CERT-11 ADV-03 proves this:
   even with a stolen key, the content layers catch the attack.

4. **NIST Beacon availability.** Layer 5 requires the NIST Randomness
   Beacon for temporal commitment. If the beacon is unavailable, temporal
   verification degrades gracefully to local timestamps. This is documented
   behavior, not a failure mode.

What the protocol explicitly **does not claim**:
- It does not verify algorithm correctness — only execution integrity
- It does not verify data quality — only that the stated data was used
- It does not prevent an adversary with source code access from
  constructing a valid-looking bundle from scratch (but the temporal
  commitment and signing layers make this detectable in practice)

---

## Language policy

**Use:** "tamper-evident under trusted verifier assumptions"

**Never use:** "tamper-proof", "impossible to forge", "unforgeable", "blockchain"

The protocol is tamper-evident — modifications are detectable under the
described threat model. A sufficiently sophisticated adversary with full
codebase access could construct a passing fake bundle. Known limitations
are in `reports/known_faults.yaml`.

Step Chain is a cryptographic hash chain — same concept as git commits or
Merkle trees. It is not a blockchain. It requires no network, no consensus,
no external dependencies.

---

## 4 innovations filed in PPA #63/996,819 (2026-03-05)

These four innovations constitute the filed provisional patent scope. Each
corresponds to a specific claim section in the PPA (§0020-0033).

1. **Bidirectional Claim Coverage** — PPA §0020-0023
   `scripts/steward_audit.py :: _claim_coverage_bidirectional()`
   Governance invariant: runner dispatch kinds ≡ claim_index kinds ≡
   canonical_state claims. Violation blocks CI on every PR.

2. **Tamper-Evident Bundle with Semantic Verification** — PPA §0024-0027
   `scripts/mg.py :: _verify_pack() + _verify_semantic()`
   Proven: `tests/steward/test_cert02_pack_includes_evidence_and_semantic_verify.py`
   Catches strip-and-recompute attacks invisible to SHA-256-only integrity.

3. **Policy-Gate Immutable Evidence Anchors** — PPA §0028-0030
   `scripts/mg_policy_gate_policy.json` (locked_paths) +
   `.github/workflows/mg_policy_gate.yml`
   CI-enforced immutability of locked paths; policy violations block merge.

4. **Dual-Mode Canary Pipeline** — PPA §0031-0033
   `backend/progress/runner.py :: run_job(canary_mode=True/False)`
   Same computation, different authority metadata; enables continuous health
   verification without contaminating authoritative evidence.

PPA §0034 explicitly confirms "four independent claims" in the filed application.

---

## 4 additional innovations (post-filing — to include in non-provisional by 2027-03-05)

These four were added after the provisional filing and will be included in
the non-provisional application before the 2027-03-05 deadline. They are
not part of the filed PPA text.

5. **Step Chain + Cross-Claim Cryptographic Chain**
   `backend/progress/mlbench1_accuracy_certificate.py :: _hash_step()`
   Proven: `tests/steward/test_cert03_*` + `tests/steward/test_cross_claim_chain.py`
   4-step execution_trace with `trace_root_hash`; `anchor_hash` chains
   claims across bundles (MTR-1 → DT-FEM-01 → DRIFT-01).

6. **Bundle Signing (HMAC-SHA256 + Ed25519)**
   `scripts/mg_sign.py` + `scripts/mg_ed25519.py`
   Proven: `tests/steward/test_cert07_*` + `tests/steward/test_cert09_*`
   Pure-Python Ed25519 (RFC 8032) plus HMAC fallback; no external crypto
   dependencies.

7. **Temporal Commitment (NIST Randomness Beacon)**
   `scripts/mg_temporal.py`
   Proven: `tests/steward/test_cert10_*`
   Pre-commit → beacon fetch → binding hash; proves WHEN a bundle was signed.

8. **5-Layer Independence Proof**
   Proven: `tests/steward/test_cert11_*` + `tests/steward/test_cert12_*`
   Each layer catches attacks the other four miss; coordinated multi-vector
   attacks are caught only by the composition.

Non-provisional filing will consolidate all 8 innovations under the single
unified "MetaGenesis Verification Protocol" claim family.

Verify full chain end-to-end:
```bash
python scripts/mg.py verify-chain bundle_mtr1/ bundle_dtfem/ bundle_drift/
# → CHAIN PASS
```

---

*MetaGenesis Verification Protocol (MVP) v1.0 — 2026-03-31*
*Inventor: Yehor Bazhynov — USPTO PPA #63/996,819*
