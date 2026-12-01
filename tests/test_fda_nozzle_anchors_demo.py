"""demos/fda_nozzle_anchors: anchors derived from measured data (FDA benchmark nozzle).

The bundle committed in the repository must be exactly what the code derives
from the ten FDA archives it contains, must verify with all three verifiers,
and its numbers must be what the definitions say.
"""

import hashlib
import importlib.util
import json
import shutil
import statistics
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

DEMO = REPO_ROOT / "demos" / "fda_nozzle_anchors"
BUNDLE = DEMO / "bundle"

# SHA-256 of the archives at commit 76cdd3423845a398fc75f8121be4130caca4de90 of
# OSEL-DAM/CFD-and-Blood-Damage-Benchmarks. Kept here as well as in the demo,
# so that replacing an archive needs a visible change in two places.
ARCHIVES = {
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


@pytest.fixture(scope="module")
def demo():
    spec = importlib.util.spec_from_file_location("fda_nozzle_anchors_demo", DEMO / "build_anchors.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def datasets(demo):
    return demo.load_all(BUNDLE / "raw")


def _json(rel):
    return json.loads((BUNDLE / rel).read_text(encoding="utf-8"))


def _copy(tmp_path):
    target = tmp_path / "bundle"
    shutil.copytree(BUNDLE, target)
    return target


# ---- the committed bundle ---------------------------------------------------

def test_archives_are_the_pinned_fda_files(demo):
    found = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((BUNDLE / "raw").glob("*.zip"))}
    assert found == ARCHIVES == demo.PINNED_ARCHIVES


def test_committed_bundle_is_what_the_code_derives_from_the_archives(demo):
    assert demo.check(BUNDLE) == []


def test_committed_bundle_verifies_with_all_three_verifiers():
    from scripts import mg, mg_client
    from scripts import mg_verify_standalone as sv
    ok, _msg, report = mg._verify_pack(BUNDLE)
    assert ok and report["manifest_ok"] and report["semantic_ok"]
    assert report["signature_ok"] is None  # the bundle is not signed, and says so
    ok, results = sv.verify_bundle(BUNDLE)
    status = {name.split(" -- ")[0]: sv.layer_status(passed, detail) for name, passed, detail in results}
    assert ok and status == {"Layer 1": "pass", "Layer 2": "pass", "Layer 3": "pass",
                             "Layer 4": "skip", "Layer 5": "skip"}
    assert mg_client.verify_bundle(BUNDLE)[0]


def test_record_passes_and_its_chain_recomputes(demo):
    record = _json("evidence.json")
    assert record["mtr_phase"] == demo.RECORD_ID
    assert record["result"]["pass"] is True and all(record["result"]["checks"].values())
    assert demo.recompute_trace_root(record) == record["trace_root_hash"]
    assert record["trace_root_hash"] == record["execution_trace"][-1]["hash"]
    for rel, digest in record["result"]["anchor_files"].items():
        assert hashlib.sha256((BUNDLE / rel).read_bytes()).hexdigest() == digest
    assert record["inputs"]["archives_sha256"] == ARCHIVES
    assert record["inputs"]["code"]["sha256_lf"] == demo.code_sha256()


def test_build_is_deterministic(demo, tmp_path):
    first, second = tmp_path / "a", tmp_path / "b"
    for target in (first, second):
        shutil.copytree(BUNDLE / "raw", target / "raw")
        shutil.copy2(BUNDLE / "SOURCE.md", target / "SOURCE.md")
        demo.build(target)
    files = sorted(p.relative_to(first).as_posix() for p in first.rglob("*") if p.is_file())
    assert files == sorted(p.relative_to(second).as_posix() for p in second.rglob("*") if p.is_file())
    for rel in files:
        assert (first / rel).read_bytes() == (second / rel).read_bytes(), rel


# ---- the numbers are what the definitions say -------------------------------

@pytest.mark.parametrize("key,expected", [("centerline_velocity", 135), ("wall_pressure", 170)])
def test_anchor_values_follow_the_definitions(demo, datasets, key, expected):
    q = demo.QUANTITIES[key]
    document = _json(q["file"])
    anchors = document["anchors"]
    assert document["n_anchors"] == len(anchors) == expected
    assert document["n_datasets"] == len(datasets) == 50
    assert len({a["anchor_id"] for a in anchors}) == len(anchors)

    by_condition = {}
    for ds in datasets:
        by_condition.setdefault((ds.geometry, ds.reynolds), {})[ds.code] = ds
    for a in anchors:
        assert a["n_experiments"] == len(a["values_by_experiment"]) >= 3
        # recompute from the raw files with independent arithmetic
        raw = {}
        for code, ds in by_condition[(a["geometry"], a["reynolds_throat"])].items():
            for z, value in ds.plots.get(q["section"], []):
                if round(z, 5) == a["z_m"]:
                    raw[code] = value / ds.scale(key)
        assert sorted(raw) == sorted(a["values_by_experiment"])
        values = [raw[c] for c in sorted(raw)]
        assert a["value"] == pytest.approx(statistics.fmean(values), abs=1e-6)
        assert a["sd_between_experiments"] == pytest.approx(statistics.stdev(values), abs=1e-6)
        for code, value in raw.items():
            assert a["values_by_experiment"][code] == pytest.approx(value, abs=1e-6)


def test_nominal_conditions_and_physical_sanity(demo, datasets):
    # every experiment of a flow case carries the same nominal header values
    cases = {}
    for ds in datasets:
        cases.setdefault((ds.geometry, ds.reynolds), set()).add((ds.flow_rate, ds.density, ds.viscosity))
        assert ds.reynolds_from_header == pytest.approx(ds.reynolds, rel=1e-3)
    assert len(cases) == 10 and all(len(v) == 1 for v in cases.values())

    # upstream of the throat the pipe is three times wider, so the mean velocity
    # there is 1/9 of the throat mean velocity; the centerline value lies
    # between that (flat profile) and twice that (developed laminar profile)
    document = _json(demo.QUANTITIES["centerline_velocity"]["file"])
    inlet = [a for a in document["anchors"] if a["geometry"] == "sudden_expansion" and a["z_m"] == -0.088]
    assert len(inlet) == 5
    for a in inlet:
        assert 1 / 9 < a["value"] < 2 / 9 + 0.02


def test_parser_reads_header_and_sections(demo):
    meta, plots = demo.parse_text(
        'dataset-reynolds 500\ndataset-code 243\nfluid-density 1056\n'
        'plot-z-distribution-axial-velocity\n2\n-0.01 0.5\n0.0 0.6\n'
        'plot-wall-distribution-pressure\n1\n0.0 12.5\n')
    assert meta == {"dataset-reynolds": "500", "dataset-code": "243", "fluid-density": "1056"}
    assert plots["plot-z-distribution-axial-velocity"] == [(-0.01, 0.5), (0.0, 0.6)]
    assert plots["plot-wall-distribution-pressure"] == [(0.0, 12.5)]


def test_mean_and_sd_are_exact(demo):
    mean, sd = demo.mean_and_sd([0.1, 0.2, 0.4])
    assert mean == pytest.approx(0.7 / 3, abs=1e-15)
    assert sd == pytest.approx(statistics.stdev([0.1, 0.2, 0.4]), abs=1e-15)
    assert demo.mean_and_sd([1e16, 1.0, -1e16])[0] == pytest.approx(1 / 3, abs=1e-15)  # no cancellation error


# ---- a change is noticed ----------------------------------------------------

def test_edited_anchor_file_is_noticed(demo, tmp_path):
    bundle = _copy(tmp_path)
    path = bundle / demo.QUANTITIES["centerline_velocity"]["file"]
    document = json.loads(path.read_text(encoding="utf-8"))
    document["anchors"][0]["value"] += 0.01
    path.write_bytes(demo.canonical_json(document))

    from scripts import mg
    assert mg._verify_pack(bundle)[0] is False          # the manifest no longer matches
    demo.write_manifest(bundle)                         # ... and if the hashes are recomputed,
    differences = demo.check(bundle)                    # deriving the file again still shows it
    assert any("fda_nozzle_centerline_velocity.json" in line for line in differences)


def test_replaced_archive_is_noticed(demo, tmp_path):
    bundle = _copy(tmp_path)
    archive = bundle / "raw" / "SE_exp_3500.zip"
    archive.write_bytes(archive.read_bytes() + b"\0")
    record = demo.build(bundle)
    assert record["result"]["checks"]["archives_match_pinned_sha256"] is False
    assert record["result"]["pass"] is False
