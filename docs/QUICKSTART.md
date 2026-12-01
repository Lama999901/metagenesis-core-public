# MetaGenesis Core -- Quick Start

MetaGenesis Core is a verification protocol that makes computational results tamper-evident and independently auditable. One command tells you if an evidence bundle is authentic: `PASS` or `FAIL`.

**Version:** v1.0.0-rc1 | **Tests:** 2575 | **Claims:** 20 | **License:** MIT | **Patent:** USPTO #63/996,819

---

## 1. Install

```bash
git clone https://github.com/Lama999901/metagenesis-core-public.git
cd metagenesis-core-public
pip install -r requirements.txt
```

Python 3.11+ (the version the test suite runs on in CI). No external services, no API keys, no GPU.

---

## 2. Try it

```bash
python scripts/mg_demo.py
```

Pick a domain (ML, pharma, finance, materials, digital twin). The demo takes the bundles of that domain from `proof_library/` and checks each one layer by layer. Each layer reports `PASS`, `FAIL`, or `SKIP`; these bundles are not signed and carry no temporal record, so Layers 4 and 5 report `SKIP`.

Or run a claim, pack its result into a signed bundle, and verify that bundle:

```bash
python scripts/mg_client.py --demo
```

---

## 3. Verify an existing bundle

```bash
python scripts/mg.py verify --pack <bundle_directory>
```

This checks all 5 verification layers:
- **Layer 1** -- SHA-256 integrity (file modification detection)
- **Layer 2** -- Semantic verification (evidence stripping detection)
- **Layer 3** -- Step Chain (computation input/order tampering detection)
- **Layer 4** -- Bundle Signing (checked when you pass `--fingerprint` or `--key`; otherwise reported as skipped)
- **Layer 5** -- Temporal Commitment (backdating detection)

If any layer fails, the bundle is compromised. No partial passes.

---

## 4. Create a bundle for your data

```bash
python scripts/mg_client.py --domain ml --data your_params.json
```

Supported domains: `ml`, `pharma`, `finance`, `materials`, `digital_twin`

For a full walkthrough, see [docs/CLIENT_GUIDE.md](CLIENT_GUIDE.md).

---

## 5. Get a verified bundle for your organization

**Entry price:** $299 per verified bundle.

We run your computation through the protocol, produce a signed evidence bundle, and you get an independently verifiable artifact -- no trust required.

**Contact:** [yehor@metagenesis-core.dev](mailto:yehor@metagenesis-core.dev)
**Pilot program:** [metagenesis-core.dev/#pilot](https://metagenesis-core.dev/#pilot)

---

## Learn more

- [CLIENT_GUIDE.md](CLIENT_GUIDE.md) -- Full client onboarding guide
- [PROTOCOL.md](PROTOCOL.md) -- Protocol specification
- [ARCHITECTURE.md](ARCHITECTURE.md) -- System architecture
- [../SECURITY.md](../SECURITY.md) -- Threat model and verification guarantees
