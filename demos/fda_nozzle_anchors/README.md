# Measured anchors: FDA benchmark nozzle

This demo turns published laboratory measurements into machine-readable
reference values ("anchors") and ships them as a MetaGenesis bundle that anyone
can verify and re-derive.

It is the first bundle in this repository built from **laboratory
measurements**. The inputs of the 20 registered claims are generated or
constructed (see `DATA_001` in `reports/known_faults.yaml`). This demo is not
one of those claims.

## The data

The U.S. Food and Drug Administration published a benchmark for validating
computational fluid dynamics of medical devices: a small nozzle with a 4 mm
throat, measured with particle image velocimetry (PIV) at five throat Reynolds
numbers (500, 2000, 3500, 5000, 6500) in two flow directions (sudden expansion,
conical diffuser). The FDA describes the measurements as acquired in three
laboratories. The published data hold five experiment datasets per flow case,
with the codes 243, 297, 468, 763 and 999.

`bundle/raw/` contains the ten FDA archives, unmodified. Source, commit, terms
and the notice of derivation are in [`bundle/SOURCE.md`](bundle/SOURCE.md).

## What is derived

| File | Quantity | Anchors |
| --- | --- | --- |
| `bundle/anchors/fda_nozzle_centerline_velocity.json` | axial velocity on the nozzle axis, divided by the nominal throat mean velocity | 135 |
| `bundle/anchors/fda_nozzle_wall_pressure.json` | wall pressure, divided by the nominal throat dynamic pressure | 170 |

One anchor is one quantity at one station `z` of one flow case:

```json
{
 "anchor_id": "fda-nozzle-…",
 "geometry": "sudden_expansion",
 "reynolds_throat": 3500,
 "regime": "turbulent",
 "z_m": 0.008,
 "value": 1.369957,
 "sd_between_experiments": 0.025106,
 "n_experiments": 5,
 "values_by_experiment": {"243": …, "297": …, "468": …, "763": …, "999": …}
}
```

- `value` is the arithmetic mean over the experiment datasets that report the
  station; `sd_between_experiments` is their sample standard deviation (n − 1).
- A station is kept only if at least three experiment datasets report the same
  `z` (matched to 0.01 mm). Nothing is interpolated.
- `z_m` is the axial coordinate of the source files: `z = 0` at the sudden
  change of diameter, positive in the direction of the flow.
- `regime` is the flow regime at the throat as the FDA states it for each
  Reynolds number.
- Each file also lists the nominal conditions of every flow case (flow rate,
  density, viscosity, throat mean velocity, throat dynamic pressure), so the
  values can be converted back to SI units.

## Use it

```bash
# 1. check the bundle: hashes, structure, step chain
python scripts/mg.py verify --pack demos/fda_nozzle_anchors/bundle

# 2. derive everything again from the archives and compare byte for byte
python demos/fda_nozzle_anchors/build_anchors.py --check
```

```python
import json
doc = json.load(open("demos/fda_nozzle_anchors/bundle/anchors/fda_nozzle_centerline_velocity.json"))
a = next(a for a in doc["anchors"]
         if (a["geometry"], a["reynolds_throat"], a["z_m"]) == ("sudden_expansion", 3500, 0.008))
print(a["value"], a["sd_between_experiments"], a["n_experiments"])   # 1.369957 0.025106 5
```

The files say what was measured and how much the experiments differ from one
another. How to compare a simulation against them is the user's decision; the
FDA publications and ASME V&V 40 discuss it.

## How much the experiments differ

Standard deviation between experiment datasets, in units of the normalizing
quantity (throat mean velocity, or throat dynamic pressure).

Centerline velocity:

| Flow case | Re | Anchors | Experiments per station | Median SD | Largest SD |
| --- | --- | --- | --- | --- | --- |
| Sudden expansion | 500 | 15 | 3–5 | 0.046 | 0.136 |
| Sudden expansion | 2000 | 15 | 3–5 | 0.035 | 0.354 |
| Sudden expansion | 3500 | 15 | 3–5 | 0.023 | 0.060 |
| Sudden expansion | 5000 | 15 | 3–5 | 0.020 | 0.042 |
| Sudden expansion | 6500 | 15 | 3–5 | 0.037 | 0.065 |
| Conical diffuser | 500 | 12 | 4 | 0.094 | 0.201 |
| Conical diffuser | 2000 | 12 | 4 | 0.160 | 0.262 |
| Conical diffuser | 3500 | 12 | 4 | 0.117 | 0.236 |
| Conical diffuser | 5000 | 12 | 4 | 0.063 | 0.241 |
| Conical diffuser | 6500 | 12 | 4 | 0.077 | 0.200 |

Wall pressure:

| Flow case | Re | Anchors | Experiments per station | Median SD | Largest SD |
| --- | --- | --- | --- | --- | --- |
| Sudden expansion | 500 | 17 | 4 | 0.621 | 1.136 |
| Sudden expansion | 2000 | 17 | 3–4 | 0.683 | 0.942 |
| Sudden expansion | 3500 | 17 | 4–5 | 0.071 | 0.209 |
| Sudden expansion | 5000 | 17 | 3–4 | 0.056 | 0.228 |
| Sudden expansion | 6500 | 17 | 3–4 | 0.045 | 0.133 |
| Conical diffuser | 500 | 17 | 3 | 0.398 | 0.761 |
| Conical diffuser | 2000 | 17 | 3–4 | 0.189 | 0.466 |
| Conical diffuser | 3500 | 17 | 3–4 | 0.070 | 0.117 |
| Conical diffuser | 5000 | 17 | 3–4 | 0.046 | 0.180 |
| Conical diffuser | 6500 | 17 | 3–4 | 0.139 | 0.278 |

The same numbers are in `bundle/evidence.json` under `result.summary`.

## What PASS means here

`evidence.json` records the derivation with the 4-step hash chain used by every
MetaGenesis claim. Its result is PASS when all of these hold:

- the ten archives have the SHA-256 values of the FDA files at the pinned commit;
- all 50 experiment files are found, and their headers agree with their names;
- the nominal header values reproduce the stated Reynolds number;
- no station is reported twice by one experiment, and every anchor rests on at
  least three experiments.

PASS says that the anchor files are what this code derives from those FDA
files. It says nothing about any simulation, and it is not a statement by the
FDA.

The bundle is not signed and carries no temporal record. Its integrity rests on
two things anyone can do: compare the archives with the FDA repository, and run
the derivation again.

## Limits

- **Two quantities only.** The archives also hold radial profiles of axial and
  radial velocity, Reynolds and shear stresses, wall shear stress and jet
  width. They are not converted.
- **Experiments are not laboratories.** There are five experiment datasets from
  three laboratories, and the files do not say which dataset came from which
  laboratory. The standard deviation given here is between experiment datasets.
  It is not a pure between-laboratory figure.
- **Nominal normalization.** Every experiment of a flow case carries the same
  nominal flow rate, density and viscosity in its header. Values are divided by
  the reference computed from these nominal numbers, not by quantities measured
  in each experiment.
- **Pressure resolution.** Wall pressure is given relative to each file's own
  reference, and in some files it is visibly quantized (in the sudden-expansion
  file of experiment 243 at Re 3500 the values are multiples of 127.688 Pa). At
  Re 500 the nominal throat dynamic pressure is 90.6 Pa, and the median
  standard deviation between experiments is 0.4 to 0.6 of it. At Re 2000 in the
  sudden-expansion direction one experiment (297) reads several times higher in
  the throat than the other three. Treat the pressure anchors at Re 500 and
  Re 2000 as coarse, and look at `values_by_experiment` before relying on a
  mean.
- **Matching stations.** Only stations reported at the same `z` by at least
  three experiments become anchors. Where the experiments used different
  stations, there is no anchor.
- **Version 0.** The file format (`measured-anchor-set/v0`) may change.

## Rebuild

```bash
python demos/fda_nozzle_anchors/build_anchors.py
```

rewrites the anchor files, `evidence.json` and `pack_manifest.json` from
`bundle/raw/`. The output is byte-identical on every platform. The record
includes the SHA-256 of `build_anchors.py`, so any change to that file requires
a rebuild; `tests/test_fda_nozzle_anchors_demo.py` fails until it is done.
