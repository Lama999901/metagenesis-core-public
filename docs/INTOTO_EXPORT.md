# in-toto / DSSE export

`scripts/mg_intoto.py` exports a bundle that already verifies as an
[in-toto Statement v1](https://github.com/in-toto/attestation) inside a
[DSSE](https://github.com/secure-systems-lab/dsse) envelope signed with
Ed25519. Tools from the in-toto, SLSA and Sigstore ecosystem can then carry the
bundle's attestation and check its signature without knowing the MetaGenesis
bundle format.

The bundle's own five layers stay authoritative. The envelope is an export,
not a sixth layer, and it does not replace `mg.py verify`.

## Commands

```bash
# one-time: an Ed25519 key pair (keep signing_key.json out of the repository)
python scripts/mg.py sign keygen --out signing_key.json --type ed25519

# export: refuses a bundle that does not verify
python scripts/mg_intoto.py export --pack bundle/ --key signing_key.json
# -> bundle.intoto.json, written next to the bundle directory

# verify the envelope, and optionally the bundle files it names
python scripts/mg_intoto.py verify --envelope bundle.intoto.json \
    --pubkey signing_key.pub.json --pack bundle/
```

## What the envelope contains

| Part | Content |
| --- | --- |
| `payloadType` | `application/vnd.in-toto+json` |
| Statement `_type` | `https://in-toto.io/Statement/v1` |
| `subject` | every file listed in `pack_manifest.json`, by SHA-256 |
| `predicateType` | `https://metagenesis-core.dev/attestation/bundle/v0.1` |
| `predicate.rootHash` | the bundle root hash; recomputable from the subjects |
| `predicate.protocol` | protocol and pack version from the manifest |
| `predicate.temporalCommitment` | present when the bundle has one for this root hash |
| `predicate.bundleSignature` | version and key fingerprint of an existing bundle signature |
| `signatures[].sig` | Ed25519 over `PAE(payloadType, payload)` |

`signatures[].keyid` is the SHA-256 of the public key. It is a hint: the
verifier supplies the public key and the keyid is never trusted.

## What it does not say

The envelope states who signed which bytes. It does not state that a number
inside the bundle is correct (FAULT_006), and it does not turn generated
inputs into measurements (DATA_001).

## Why the envelope lives outside the bundle

A file added to a pack after its manifest was built is rejected as smuggled
(FAULT_012). The exporter therefore refuses to write inside the bundle
directory.

## Checking with independent tools

The signature and the statement were cross-checked against independent
implementations: `securesystemslib` (DSSE pre-authentication encoding),
`cryptography` (Ed25519) and `in-toto-attestation` (Statement validation).

```python
import base64, json
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from securesystemslib.dsse import Envelope

env = json.load(open("bundle.intoto.json"))
pub = json.load(open("signing_key.pub.json"))["public_key_hex"]
sig = base64.b64decode(env["signatures"][0]["sig"])
Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub)).verify(sig, Envelope.from_dict(env).pae())
```

---

*in-toto export v0.1 — MetaGenesis Core v1.0.0-rc1*
