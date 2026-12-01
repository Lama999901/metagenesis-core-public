#!/usr/bin/env python3
"""Measured anchors from the FDA benchmark nozzle (Round Robin 1).

Reads the ten unmodified FDA archives in bundle/raw/ and derives two
machine-readable anchor files from the particle image velocimetry (PIV)
datasets in them:

  anchors/fda_nozzle_centerline_velocity.json
      axial velocity on the nozzle axis, divided by the nominal throat mean
      velocity
  anchors/fda_nozzle_wall_pressure.json
      wall pressure, divided by the nominal throat dynamic pressure

An anchor is one quantity at one measurement station of one flow condition:
the mean over the experiment datasets that report that station, and the sample
standard deviation between those datasets. A station is kept only when at
least three datasets report it.

The result is written as a MetaGenesis bundle (bundle/): the raw archives, the
anchor files, a record of the derivation with a 4-step hash chain
(evidence.json) and a manifest of SHA-256 hashes (pack_manifest.json).

    python demos/fda_nozzle_anchors/build_anchors.py           # rebuild bundle/
    python demos/fda_nozzle_anchors/build_anchors.py --check   # derive again, compare
    python scripts/mg.py verify --pack demos/fda_nozzle_anchors/bundle

Standard library only. This file and its output are a derived work of the FDA
data. bundle/SOURCE.md gives the source, its terms and what was changed.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import shutil
import statistics
import sys
import tempfile
import zipfile
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
BUNDLE = HERE / "bundle"

# This is a demo record. It is not one of the registered MetaGenesis claims.
RECORD_ID = "DEMO-FDA-NOZZLE-ANCHORS-01"

SOURCE = {
    "publisher": "U.S. Food and Drug Administration, CDRH, Office of Science and Engineering Laboratories",
    "repository": "https://github.com/OSEL-DAM/CFD-and-Blood-Damage-Benchmarks",
    "path": "Nozzle/Data",
    "commit": "76cdd3423845a398fc75f8121be4130caca4de90",
    "dataset": "Round Robin 1 Data Sets, Version 2.0 (P. Hariharan, R. A. Malinauskas), doi:10.17917/C78G69",
    "method_paper": "Hariharan et al., J. Biomech. Eng. 133(4):041002, 2011, doi:10.1115/1.4003440",
    "terms": "public domain (17 U.S.C. 105); this is a derived work, see SOURCE.md",
}

# SHA-256 of the archives as published at the commit above.
PINNED_ARCHIVES = {
    "CD_Re_2000.zip": "9d931249aab7f3688031b60856dedd9de19e238f1ab02f688caca3fb487fa49d",
    "CD_Re_3500.zip": "e4fc21825322b7e6885c631738207f77e111f870b2cd2d9956584e733c209d3f",
    "CD_Re_500.zip": "32ac63b390bd04b3c3908bc82c046a2cd2a63513f6f40b05b87f7a94342d3f10",
    "CD_Re_5000.zip": "81392fc4c14c1c67e70258b6cc322a620ff4494298477b237e6c9d4222875e26",
    "CD_Re_6500.zip": "4e86d9d3ab26c72f41524e0c9727223b1a276b7f42cc423f3c415e544ac6d2ca",
    "SE_exp_0500.zip": "c33d8d604c072edd0298890274e9b8d625bb39281e2b691c51dac639aaf95d58",
    "SE_exp_2000.zip": "b03a1f115eb952c030b94379ac41f85542b39639751c0971162bfd94ca02f7ea",
    "SE_exp_3500.zip": "abb47dacee13beeb811cdf3514d02eb31fb31da0f7d9bf272cad4f7e2c02d3a1",
    "SE_exp_5000.zip": "2491e33610bdfff03a259b11e86c9073d5a901c8d6f2bd5d1a46ed186cd82b75",
    "SE_exp_6500.zip": "5e326233651435b45631fcffd1fd5d972a69725036566600f086667819d2551f",
}

THROAT_RADIUS_M = 0.002           # throat diameter 4 mm
MIN_EXPERIMENTS = 3               # a station needs at least three experiment datasets
STATION_DECIMALS = 5              # stations are matched on z rounded to 0.01 mm
VALUE_DECIMALS = 6                # published numbers are rounded once, at the end
REYNOLDS_HEADER_TOLERANCE = 1e-3  # header values must reproduce the stated Reynolds number
EXPECTED_DATASETS = 50            # 2 flow directions x 5 Reynolds numbers x 5 experiments

# Flow regime at the throat, as stated in the FDA description of the benchmark.
REGIME_BY_RE = {500: "laminar", 2000: "transitional", 3500: "turbulent", 5000: "turbulent", 6500: "turbulent"}
GEOMETRY_BY_PREFIX = {"SE": "sudden_expansion", "CD": "conical_diffuser"}

QUANTITIES = {
    "centerline_velocity": {
        "file": "anchors/fda_nozzle_centerline_velocity.json",
        "name": "FDA benchmark nozzle, centerline axial velocity",
        "quantity": "centerline_axial_velocity_over_throat_mean_velocity",
        "section": "plot-z-distribution-axial-velocity",
        "definition": ("axial velocity on the nozzle axis at station z, divided by the nominal "
                       "throat mean velocity Q / (pi * r^2), r = 0.002 m"),
    },
    "wall_pressure": {
        "file": "anchors/fda_nozzle_wall_pressure.json",
        "name": "FDA benchmark nozzle, wall pressure",
        "quantity": "wall_pressure_over_throat_dynamic_pressure",
        "section": "plot-wall-distribution-pressure",
        "definition": ("wall pressure at station z as given in the source files (relative to "
                       "their own reference), divided by the nominal throat dynamic pressure "
                       "0.5 * rho * (Q / (pi * r^2))^2"),
    },
}

# Files that describe the manifest and therefore live outside it.
META_FILES = {"pack_manifest.json", "bundle_signature.json", "temporal_commitment.json"}


# ---- reading the FDA files --------------------------------------------------

class Dataset:
    """One experiment file: one flow direction, one Reynolds number, one experiment code."""

    def __init__(self, archive, member, meta, plots):
        name = member.rsplit("/", 1)[-1]
        self.archive = archive
        self.member = member
        self.geometry = GEOMETRY_BY_PREFIX[archive[:2]]
        self.code = name[:-4].rsplit("_", 1)[-1]            # ..._3500_243.txt -> "243"
        self.reynolds_in_name = int(name[:-4].rsplit("_", 2)[-2])
        self.header_code = meta.get("dataset-code", "")
        self.reynolds = int(float(meta["dataset-reynolds"]))
        self.flow_rate = float(meta["fluid-volumetric-flow-rate"])   # m^3/s, nominal
        self.density = float(meta["fluid-density"])                  # kg/m^3, nominal
        self.viscosity = float(meta["fluid-viscosity"])              # Pa s, nominal
        self.plots = plots

    @property
    def throat_mean_velocity(self):
        return self.flow_rate / (math.pi * THROAT_RADIUS_M * THROAT_RADIUS_M)

    @property
    def throat_dynamic_pressure(self):
        u = self.throat_mean_velocity
        return 0.5 * self.density * u * u

    @property
    def reynolds_from_header(self):
        return self.density * self.throat_mean_velocity * (2 * THROAT_RADIUS_M) / self.viscosity

    def scale(self, key):
        return self.throat_mean_velocity if key == "centerline_velocity" else self.throat_dynamic_pressure


def parse_text(text):
    """Parse one measurement file into (header, sections).

    Layout of the files: header lines `key value`, then sections of the form
    `plot-<name>` / `<N>` / N lines `x y`.
    """
    meta, plots = {}, {}
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("plot-"):
            try:
                n = int(lines[i + 1].strip())
            except (IndexError, ValueError):
                i += 1
                continue
            rows = []
            for raw in lines[i + 2: i + 2 + n]:
                parts = raw.split()
                if len(parts) >= 2:
                    try:
                        rows.append((float(parts[0]), float(parts[1])))
                    except ValueError:
                        pass
            plots.setdefault(line, rows)
            i += 2 + n
            continue
        parts = line.split(None, 1)
        if len(parts) == 2 and parts[0].split("-")[0] in ("dataset", "fluid", "geometry"):
            meta.setdefault(parts[0], parts[1].strip().strip('"'))
        i += 1
    return meta, plots


def load_archive(path):
    """Every PIV dataset of one FDA archive, read without extracting it to disk."""
    path = Path(path)
    if path.name[:2] not in GEOMETRY_BY_PREFIX:
        raise ValueError(f"unexpected archive name: {path.name}")
    out = []
    with zipfile.ZipFile(path) as zf:
        for member in sorted(zf.namelist()):
            name = member.rsplit("/", 1)[-1]
            if not (name.startswith("PIV_") and name.endswith(".txt")):
                continue
            text = io.TextIOWrapper(zf.open(member), encoding="utf-8", errors="replace").read()
            meta, plots = parse_text(text)
            out.append(Dataset(path.name, member, meta, plots))
    return out


def load_all(raw_dir):
    datasets = []
    for path in sorted(Path(raw_dir).glob("*.zip")):
        datasets.extend(load_archive(path))
    return datasets


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    return sha256_bytes(Path(path).read_bytes())


# ---- anchors ----------------------------------------------------------------

def mean_and_sd(values):
    """Mean and sample standard deviation (n - 1) of float values.

    Computed exactly in rational arithmetic and converted to float once, so the
    result does not depend on the platform or the Python version.
    """
    xs = [Fraction(v) for v in values]
    n = len(xs)
    mean = sum(xs) / n
    variance = sum((x - mean) ** 2 for x in xs) / (n - 1)
    return float(mean), math.sqrt(float(variance))


def _round(x):
    return round(x, VALUE_DECIMALS) + 0.0   # + 0.0 turns -0.0 into 0.0


def _anchor_id(quantity, geometry, reynolds, z):
    raw = f"{quantity}|{geometry}|{reynolds}|{z:.{STATION_DECIMALS}f}"
    return "fda-nozzle-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]


def collect_cells(datasets, key):
    """{(geometry, reynolds, z): {experiment code: normalized value}} and the duplicate stations found."""
    section = QUANTITIES[key]["section"]
    cells, duplicates = {}, []
    for ds in datasets:
        scale = ds.scale(key)
        for z, raw in ds.plots.get(section, []):
            cell = cells.setdefault((ds.geometry, ds.reynolds, round(z, STATION_DECIMALS)), {})
            if ds.code in cell:
                duplicates.append(f"{ds.member}:{section}:{z}")
                continue
            cell[ds.code] = raw / scale
    return cells, duplicates


def build_anchor_document(datasets, key, archives_sha256):
    """The anchor file for one quantity, as a dict. Returns (document, duplicate stations)."""
    q = QUANTITIES[key]
    cells, duplicates = collect_cells(datasets, key)
    anchors = []
    for (geometry, reynolds, z), by_code in sorted(cells.items()):
        if len(by_code) < MIN_EXPERIMENTS:
            continue
        codes = sorted(by_code)
        mean, sd = mean_and_sd([by_code[c] for c in codes])
        anchors.append({
            "anchor_id": _anchor_id(q["quantity"], geometry, reynolds, z),
            "geometry": geometry,
            "reynolds_throat": reynolds,
            "regime": REGIME_BY_RE[reynolds],
            "z_m": z,
            "value": _round(mean),
            "sd_between_experiments": _round(sd),
            "n_experiments": len(codes),
            "values_by_experiment": {c: _round(by_code[c]) for c in codes},
        })
    document = {
        "schema": "measured-anchor-set/v0",
        "name": q["name"],
        "quantity": q["quantity"],
        "definition": q["definition"],
        "units": "dimensionless",
        "source": SOURCE,
        "archives_sha256": archives_sha256,
        "rules": {
            "min_experiments": MIN_EXPERIMENTS,
            "station_decimals": STATION_DECIMALS,
            "value_decimals": VALUE_DECIMALS,
            "value": "arithmetic mean over the experiment datasets that report the station",
            "sd_between_experiments": "sample standard deviation (n - 1) over the same datasets",
        },
        "conditions": conditions_table(datasets, key),
        "n_datasets": len(datasets),
        "n_anchors": len(anchors),
        "anchors": anchors,
    }
    return document, duplicates


def conditions_table(datasets, key):
    """Nominal conditions of each flow case, and which experiments report this quantity."""
    section = QUANTITIES[key]["section"]
    rows = {}
    for ds in datasets:
        row = rows.setdefault((ds.geometry, ds.reynolds), {
            "geometry": ds.geometry,
            "reynolds_throat": ds.reynolds,
            "regime": REGIME_BY_RE[ds.reynolds],
            "flow_rate_m3_s": ds.flow_rate,
            "density_kg_m3": ds.density,
            "viscosity_pa_s": ds.viscosity,
            "throat_mean_velocity_m_s": _round(ds.throat_mean_velocity),
            "throat_dynamic_pressure_pa": _round(ds.throat_dynamic_pressure),
            "experiments": [],
            "experiments_reporting_this_quantity": [],
        })
        row["experiments"].append(ds.code)
        if ds.plots.get(section):
            row["experiments_reporting_this_quantity"].append(ds.code)
    return [rows[k] for k in sorted(rows)]


def summarize(document):
    """Descriptive summary of one anchor file, per flow case."""
    by_case = {}
    for a in document["anchors"]:
        by_case.setdefault((a["geometry"], a["reynolds_throat"]), []).append(a)
    cases = []
    for (geometry, reynolds), items in sorted(by_case.items()):
        sds = [a["sd_between_experiments"] for a in items]
        cases.append({
            "geometry": geometry,
            "reynolds_throat": reynolds,
            "n_anchors": len(items),
            "n_experiments_min": min(a["n_experiments"] for a in items),
            "n_experiments_max": max(a["n_experiments"] for a in items),
            "median_sd": _round(statistics.median(sds)),
            "max_sd": _round(max(sds)),
        })
    return {"n_anchors": document["n_anchors"], "cases": cases}


def canonical_json(obj):
    """Bytes of a JSON document, identical on every platform."""
    return (json.dumps(obj, sort_keys=True, indent=1, ensure_ascii=False) + "\n").encode("utf-8")


# ---- the record of the derivation -------------------------------------------

def _hash_step(step_name, step_data, prev_hash):
    content = json.dumps({"step": step_name, "data": step_data, "prev_hash": prev_hash},
                         sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def trace_of(inputs, anchor_files, summary, passed, threshold):
    """The 4-step chain. Every hash can be recomputed from the record itself."""
    prev = _hash_step("init_params", inputs, "genesis")
    trace = [{"step": 1, "name": "init_params", "hash": prev}]
    prev = _hash_step("compute", anchor_files, prev)
    trace.append({"step": 2, "name": "compute", "hash": prev})
    prev = _hash_step("metrics", summary, prev)
    trace.append({"step": 3, "name": "metrics", "hash": prev})
    prev = _hash_step("threshold_check", {"passed": passed, "threshold": threshold}, prev)
    trace.append({"step": 4, "name": "threshold_check", "hash": prev, "output": {"pass": passed}})
    return trace, prev


def code_sha256():
    """SHA-256 of this file with LF line endings (the same on a Windows checkout)."""
    return sha256_bytes(Path(__file__).read_bytes().replace(b"\r\n", b"\n"))


def build(bundle_dir):
    """Derive the anchor files, the record and the manifest inside bundle_dir.

    bundle_dir must already hold raw/*.zip and SOURCE.md. Returns the record.
    """
    bundle_dir = Path(bundle_dir)
    raw_dir = bundle_dir / "raw"
    archives_sha256 = {p.name: sha256_file(p) for p in sorted(raw_dir.glob("*.zip"))}
    datasets = load_all(raw_dir)

    anchor_files, summary, duplicates = {}, {}, []
    all_have_min = True
    for key, q in QUANTITIES.items():
        document, dups = build_anchor_document(datasets, key, archives_sha256)
        duplicates += dups
        all_have_min = all_have_min and all(a["n_experiments"] >= MIN_EXPERIMENTS for a in document["anchors"])
        data = canonical_json(document)
        target = bundle_dir / q["file"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        anchor_files[q["file"]] = sha256_bytes(data)
        summary[key] = summarize(document)

    checks = {
        "archives_match_pinned_sha256": archives_sha256 == PINNED_ARCHIVES,
        "all_datasets_found": len(datasets) == EXPECTED_DATASETS,
        "header_codes_match_file_names": all(ds.header_code == ds.code for ds in datasets),
        "header_reynolds_match_file_names": all(ds.reynolds == ds.reynolds_in_name for ds in datasets),
        "header_values_reproduce_reynolds": all(
            abs(ds.reynolds_from_header / ds.reynolds - 1.0) <= REYNOLDS_HEADER_TOLERANCE for ds in datasets),
        "no_duplicate_stations": not duplicates,
        "every_anchor_has_min_experiments": all_have_min,
    }
    passed = all(checks.values())
    threshold = {
        "min_experiments": MIN_EXPERIMENTS,
        "expected_datasets": EXPECTED_DATASETS,
        "reynolds_header_tolerance": REYNOLDS_HEADER_TOLERANCE,
    }
    inputs = {
        "source": SOURCE,
        "archives_sha256": archives_sha256,
        "rules": {
            "min_experiments": MIN_EXPERIMENTS,
            "station_decimals": STATION_DECIMALS,
            "value_decimals": VALUE_DECIMALS,
            "throat_radius_m": THROAT_RADIUS_M,
            "quantities": {k: q["definition"] for k, q in QUANTITIES.items()},
        },
        "code": {"file": "demos/fda_nozzle_anchors/build_anchors.py", "sha256_lf": code_sha256()},
    }
    trace, root = trace_of(inputs, anchor_files, summary, passed, threshold)
    record = {
        "mtr_phase": RECORD_ID,
        "inputs": inputs,
        "result": {
            "pass": passed,
            "checks": checks,
            "threshold": threshold,
            "anchor_files": anchor_files,
            "summary": summary,
        },
        "execution_trace": trace,
        "trace_root_hash": root,
    }
    (bundle_dir / "evidence.json").write_bytes(canonical_json(record))
    write_manifest(bundle_dir)
    return record


def write_manifest(bundle_dir):
    files = []
    for path in sorted(bundle_dir.rglob("*")):
        rel = path.relative_to(bundle_dir).as_posix()
        if path.is_file() and rel not in META_FILES:
            data = path.read_bytes()
            files.append({"relpath": rel, "sha256": sha256_bytes(data), "bytes": len(data)})
    files.sort(key=lambda e: e["relpath"])
    lines = "\n".join(f"{e['relpath']}:{e['sha256']}" for e in files)
    manifest = {"protocol_version": 1, "files": files, "root_hash": sha256_bytes(lines.encode("utf-8"))}
    (bundle_dir / "pack_manifest.json").write_bytes(canonical_json(manifest))
    return manifest


def recompute_trace_root(record):
    """trace_root_hash recomputed from the inputs and results stored in a record."""
    result = record["result"]
    return trace_of(record["inputs"], result["anchor_files"], result["summary"],
                    result["pass"], result["threshold"])[1]


def check(bundle_dir=BUNDLE):
    """Derive everything again from raw/ and compare with bundle_dir, byte for byte.

    Returns a list of differences; an empty list means the bundle is exactly
    what this code derives from the archives it contains.
    """
    bundle_dir = Path(bundle_dir)
    tmp = Path(tempfile.mkdtemp(prefix="fda_nozzle_check_"))
    try:
        shutil.copytree(bundle_dir / "raw", tmp / "raw")
        shutil.copy2(bundle_dir / "SOURCE.md", tmp / "SOURCE.md")
        build(tmp)
        differences = []
        ours = {p.relative_to(tmp).as_posix() for p in tmp.rglob("*") if p.is_file()}
        theirs = {p.relative_to(bundle_dir).as_posix() for p in bundle_dir.rglob("*") if p.is_file()}
        # A signature or a temporal record added later is not part of the derivation.
        theirs = (theirs - META_FILES) | {"pack_manifest.json"}
        for rel in sorted(ours | theirs):
            a, b = tmp / rel, bundle_dir / rel
            if not a.exists():
                differences.append(f"not derived from the archives: {rel}")
            elif not b.exists():
                differences.append(f"missing from the bundle: {rel}")
            elif a.read_bytes() != b.read_bytes():
                differences.append(f"differs from what the archives give: {rel}")
        return differences
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Measured anchors from the FDA benchmark nozzle.")
    parser.add_argument("--check", action="store_true",
                        help="derive everything again and compare with the bundle, byte for byte")
    parser.add_argument("--bundle", type=Path, default=BUNDLE, help="bundle directory (default: bundle/ next to this file)")
    args = parser.parse_args(argv)

    if args.check:
        differences = check(args.bundle)
        for line in differences:
            print("DIFFERENT:", line)
        print("CHECK: FAIL" if differences else "CHECK: PASS - the bundle is what this code derives from the archives")
        return 1 if differences else 0

    record = build(args.bundle)
    for key, part in record["result"]["summary"].items():
        print(f"{key}: {part['n_anchors']} anchors")
    for name, ok in record["result"]["checks"].items():
        print(f"  {'ok  ' if ok else 'FAIL'} {name}")
    print("trace_root_hash:", record["trace_root_hash"])
    print("RESULT:", "PASS" if record["result"]["pass"] else "FAIL")
    return 0 if record["result"]["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
