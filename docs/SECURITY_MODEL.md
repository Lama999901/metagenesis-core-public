# MetaGenesis Core — Security Model

This document states what MetaGenesis Core proves, what it does not prove, and
the honest limits of each verification layer. It is written for a client or an
independent auditor who needs to trust a verification result before relying on
it. Honest disclosure beats a false PASS.

For the complete fault registry, see `reports/known_faults.yaml`.

## Threat model & honest limits

MetaGenesis Core is a notary for computations: it makes a computational claim
tamper-evident, reproducible, and independently auditable offline. It does this
in five independent layers (integrity, semantic, step chain, signing, temporal).
Each layer answers a different question, and each has a precise scope. The
sections below describe the limits that matter most when deciding how far to
trust a bundle.

### 1. Integrity is not authenticity — and authenticity needs the signer's key

There are two separate questions:

- **Integrity** — *does the bundle match its manifest?*
  `python scripts/mg.py verify --pack <dir or .zip>` recomputes the SHA-256 of
  every file listed in `pack_manifest.json`, checks the `root_hash`, rejects any
  file the manifest does not list, and checks the evidence structure and the
  step chain. A PASS proves the bundle is internally consistent.

- **Authenticity** — *who signed the bundle?*
  Add `--fingerprint <hex>` (the SHA-256 fingerprint of the signer's Ed25519
  public key) or `--key <key file>` to the same command, or run
  `python scripts/mg.py sign verify --pack <dir> --fingerprint <hex>`. A PASS
  proves the bundle was signed with the private key that belongs to that
  fingerprint.

These are independent. An **unsigned bundle can pass integrity yet have unknown
provenance**: anyone can build a self-consistent bundle. And a signed bundle
identifies its signer **only against a fingerprint or key that you obtained from
the signer** through a channel you trust (their website, a contract, a previous
exchange). A fingerprint read from the bundle itself proves nothing, because
whoever wrote the bundle wrote that too. For the same reason:

- Without `--fingerprint` or `--key`, the verifiers report the signature layer
  as **SKIP / NOT VERIFIED**, and `mg sign verify` fails. A check that verified
  nothing is never shown as passed.
- No key is stored inside a bundle, and a key found inside one is rejected as an
  unlisted file.
- HMAC signatures use a shared secret, so they can be checked only by a party
  that holds the key. Use Ed25519 when a third party must verify.

Until 2026-12-01 this was not so: `--fingerprint` compared two strings, a
signature file alone counted as success, and the client tool shipped its signing
key in the bundle. See **FAULT_013 (RESOLVED)** in `reports/known_faults.yaml`
and `tests/steward/test_security_findings_part2.py`.

When provenance matters (regulatory submission, third-party audit), require the
signature check with a fingerprint you trust, not only `verify`.

### 2. Ed25519 is a pure-Python RFC 8032 reference implementation

The signing layer uses a pure-Python implementation of Ed25519 (RFC 8032),
validated against all five RFC 8032 test vectors. Two honest properties of this
choice:

- It is **not constant-time**. A constant-time implementation resists an attacker
  who can measure the timing of operations on a secret key.
- Why this is acceptable here: **signing is offline and signer-side**. The signing
  key never leaves the machine that controls it, and there is no remote timing
  oracle against a secret you hold. The threat that constant-time code defends
  against does not apply to this workflow.

A libsodium-backed signing path is a possible future option if constant-time
signing is ever required (for example, signing on shared infrastructure). We
state this plainly rather than overclaiming: the current implementation is a
reference implementation, correct against the standard's vectors, and adequate
for offline signer-side use.

### 3. Receipt timestamp is the local clock, not proof-of-time

When you run `verify --receipt <out.json>`, the receipt contains a
`verification_timestamp` field. This value is the **verifier's LOCAL clock**
(`datetime.now(timezone.utc)` in `scripts/mg.py`). It is **informational only**
and is trivially settable by whoever runs `verify` — it is not cryptographic
proof of when anything happened.

Proof-of-time is a **separate layer**: the temporal commitment layer
(`scripts/mg_temporal.py`), which binds a bundle to a NIST Randomness Beacon
pulse. That layer is what actually resists backdating, because the beacon value
cannot be predicted before its publication time. Do not mistake the receipt
timestamp for proof-of-time. If you need to prove *when* a bundle existed, rely
on the temporal commitment layer, not the receipt's `verification_timestamp`.

### 4. Smuggling detection — manifest-absent files are rejected (FAULT_012 RESOLVED)

Every verifier checks each file **listed in** `pack_manifest.json` and also
enumerates the bundle directory and **fails** on any extra file present on disk
that is absent from the manifest. A file added to the bundle but never listed in
the manifest is therefore detected and rejected.

The enumeration is recursive and matches on the root-relative path, so a file
smuggled into a subdirectory is rejected too. Exactly three verification
meta-files are written outside the manifest and are excluded by name at the
bundle root: `pack_manifest.json` (the manifest itself), `bundle_signature.json`
(written after the build by `mg sign`), and `temporal_commitment.json` (written
after the build by the temporal layer). This is disclosed as **FAULT_012
(RESOLVED)** in `reports/known_faults.yaml` and confirmed adversarially in
`tests/steward/test_security_findings.py`.

### 5. Three verifiers, one set of rules (FAULT_014 RESOLVED)

A bundle can be verified with `scripts/mg.py verify`, with the single-file
`scripts/mg_verify_standalone.py`, or with `scripts/mg_client.py --verify`. They
apply the same rules to both bundle formats (a single `evidence.json`, or
`evidence_index.json` with run artifacts) and give the same verdict. Until
2026-12-01 they did not: `mg.py verify` examined single-file bundles only at
Layer 1, and the other two lacked the rule of section 4. The agreement is pinned
by a matrix of three bundle formats and thirteen kinds of tampering in
`tests/steward/test_security_findings_part2.py`.

A layer that had nothing to check (no signature, no temporal record, no key
supplied) is printed as **SKIP**, never as PASS, and the summary says how many
layers were checked.

---

For the full registry of known limitations and their dispositions, see
`reports/known_faults.yaml`.
