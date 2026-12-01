# Proof library

Archives produced by running the claims of this repository through the
file-input code path, and the files they were run on.

| Path | What it is |
| --- | --- |
| `bundles/` | 21 archives: one for each of the 20 registered claims, and one early-format record (see below). |
| `real_data/` | The input files of those runs. They are **generated** by `real_data/_generate_data.py` with seeded random number generators. They are not laboratory measurements (`DATA_001` in `reports/known_faults.yaml`). |
| `index.json` | One entry per archive: hashes of input, script and output, what the run shows and what it does not. |
| `WHAT_WE_LEARNED.md` | Log written by the builder. |

## What verification reports

```bash
python scripts/mg.py verify --pack proof_library/bundles/MTR-1_materials_20260407T052827Z.zip
python scripts/mg_demo.py --domain materials      # the six materials archives, layer by layer
```

For each of the 20 claim archives, Layers 1-3 (integrity, semantic, step chain)
report PASS, and Layers 4-5 (signature, temporal commitment) are reported as
not checked: the archives are not signed and carry no temporal record.

So a PASS here says that the archive is internally consistent: every file
matches the manifest, the record is complete, and the step chain is well
formed. It does not establish who made the archive or when.

`bundles/mg-tests-baseline_20260406T015900Z.zip` was written on 2026-04-06,
before the manifest carried `protocol_version`. Current verifiers reject it
(`pack_manifest.json missing protocol_version`). It is kept unchanged as a
record and is skipped by `tests/scripts/test_mg_verify_all_real.py`.

A bundle built from laboratory measurements is in
[`demos/fda_nozzle_anchors`](../demos/fda_nozzle_anchors/README.md).
