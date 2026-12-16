#!/usr/bin/env python3
"""Juan Fernandez petrel Intigeo C65-SUPER saltwater-immersion wet counts -> uint8 samples.

Subcommands (all local, no network):
  check-meta   validate item/bundle JSON, README and reference data (license, DOI, pins, tag model, duty cycle)
  check-csv    validate the accessory CSV header and the first rows (semantic payload check)
  selftest     synthetic end-to-end test of build ingest + verify ingest + output checks
  build        csv.DictReader parse, one uint8 sample per deployment, samples.jsonl, ingest_stats.json
  verify       independent split-based re-parse; re-derive every byte and index statistic; floors; manifest totals
"""
from __future__ import annotations

import argparse
import collections
import csv
import datetime
import hashlib
import io
import json
import os
import sys
import tempfile
import tomllib
from pathlib import Path

DATASET_ID = "movebank_jfpetrel_intigeo_wet_count_u8"
SERIES_ID = "intigeo_wet_count_5min_u8"
ITEM_UUID = "ddc6ed49-ebe4-4770-953f-e0a4bd560460"
DOI = "doi:10.5441/001/1.733"
HANDLE = "10255/move.3694"
RIGHTS = "CC0 1.0 Universal"
RIGHTS_URI = "http://creativecommons.org/publicdomain/zero/1.0/"
PINNED_BITSTREAMS = {
    # uuid: (name, sizeBytes, md5)
    "f8c00c30-a756-473f-ac3c-20d41976576d": (
        "Juan Fernandez Petrel Pterodroma externa Geolocator Tracking-accessory.csv",
        258589640, "aa4b98cdbc8798b0afedd49a575ba57b"),
    "5210e913-cc79-4c79-b132-748217403529": (
        "Juan Fernandez Petrel Pterodroma externa Geolocator Tracking-reference-data.csv",
        4751, "096375708495ea3bd9c20007d87e3fe4"),
    "4ff76557-0d2d-4efa-b53c-f0df78ab5d02": ("README.txt", 22729, "7ef06e053d3263a73b31193f0d5f894b"),
}
HEADER = ["event-id", "visible", "timestamp", "wet-count", "sensor-type",
          "individual-taxon-canonical-name", "tag-local-identifier",
          "individual-local-identifier", "study-name"]
STUDY_NAME = "Juan Fernández Petrel Pterodroma externa Geolocator Tracking"
SENSOR = "accessory-measurements"
TAXON = "Pterodroma externa"
TAG_MODEL = "Intigeo C65-SUPER"
TAG_MAKER = "Migrate Technology Ltd."
DUTY_CYCLE_KEY = "saltwater sample each 6 s, store wet count each 5 min"
EXPECTED_DEPLOYMENTS = 7
WET_MAX = 50
STEP_S = 300
MIN_VALUES = 1000
MIN_DISTINCT = 10
FILL_FLAG_SHARE = 0.80
MAX_MALFORMED_SHARE = 0.01


class Fatal(Exception):
    pass


def paths(data_root: Path) -> dict:
    d = data_root / "downloads" / DATASET_ID
    return {
        "dl": d,
        "item": d / "item.json",
        "bundles": d / "bundles.json",
        "readme": d / "README.txt",
        "ref": d / "reference-data.csv",
        "acc": d / "accessory.csv",
        "samples": data_root / "samples" / DATASET_ID / SERIES_ID,
        "index": data_root / "index" / DATASET_ID / "samples.jsonl",
        "stats": data_root / "filtered" / DATASET_ID / "ingest_stats.json",
    }


def log(msg: str) -> None:
    print(msg, flush=True)


# --------------------------------------------------------------------------- metadata

def load_reference(ref_path: Path) -> dict:
    """Return {(tag_id, animal_id): {deploy_on_s, deploy_off_s, ...}} after validating model and duty cycle."""
    with open(ref_path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    if len(rows) != EXPECTED_DEPLOYMENTS:
        raise Fatal(f"reference-data has {len(rows)} rows, expected {EXPECTED_DEPLOYMENTS}")
    out = {}
    for r in rows:
        if r["tag-model"] != TAG_MODEL or r["tag-manufacturer-name"] != TAG_MAKER:
            raise Fatal(f"reference row {r['tag-id']}: tag {r['tag-manufacturer-name']!r} {r['tag-model']!r}")
        if DUTY_CYCLE_KEY not in r["duty-cycle"]:
            raise Fatal(f"reference row {r['tag-id']}: duty-cycle {r['duty-cycle']!r}")
        if r["animal-taxon"] != TAXON:
            raise Fatal(f"reference row {r['tag-id']}: taxon {r['animal-taxon']!r}")
        key = (r["tag-id"], r["animal-id"])
        if key in out:
            raise Fatal(f"duplicate reference deployment {key}")
        out[key] = {
            "deploy_on": r["deploy-on-date"],
            "deploy_off": r["deploy-off-date"],
            "deploy_on_s": ts_seconds(r["deploy-on-date"]),
            "deploy_off_s": ts_seconds(r["deploy-off-date"]),
        }
    return out


def cmd_check_meta(data_root: Path) -> None:
    p = paths(data_root)
    item = json.loads(p["item"].read_text(encoding="utf-8"))
    md = item.get("metadata", {})

    def mv(key):
        return [x["value"] for x in md.get(key, [])]

    if item.get("uuid") != ITEM_UUID or item.get("handle") != HANDLE:
        raise Fatal(f"item uuid/handle mismatch: {item.get('uuid')} {item.get('handle')}")
    if mv("dc.rights") != [RIGHTS] or mv("dc.rights.uri") != [RIGHTS_URI]:
        raise Fatal(f"license changed: {mv('dc.rights')} {mv('dc.rights.uri')}")
    if mv("dc.identifier.doi") != [DOI]:
        raise Fatal(f"DOI changed: {mv('dc.identifier.doi')}")
    bundles = json.loads(p["bundles"].read_text(encoding="utf-8"))
    seen = {}
    for bu in bundles["_embedded"]["bundles"]:
        if bu.get("name") != "ORIGINAL":
            continue
        for bs in bu["_embedded"]["bitstreams"]["_embedded"]["bitstreams"]:
            seen[bs["uuid"]] = (bs["name"], bs["sizeBytes"], bs["checkSum"]["value"])
    for uuid, pin in PINNED_BITSTREAMS.items():
        if seen.get(uuid) != pin:
            raise Fatal(f"bitstream {uuid} changed: {seen.get(uuid)} != {pin}")
    readme = p["readme"].read_text(encoding="utf-8")
    flat = " ".join(readme.split())
    if "Creative Commons Zero (CC0 1.0) license: http://creativecommons.org/publicdomain/zero/1.0" not in flat:
        raise Fatal("README CC0 statement not found")
    if "wet count: The wet count during the measurement interval." not in flat:
        raise Fatal("README wet-count definition not found")
    ref = load_reference(p["ref"])
    log(f"check-meta ok: {RIGHTS} ({RIGHTS_URI}), {DOI}, {len(seen)} ORIGINAL bitstreams, "
        f"{len(ref)} reference deployments all {TAG_MAKER} {TAG_MODEL} with '{DUTY_CYCLE_KEY}'")


def cmd_check_csv(data_root: Path) -> None:
    p = paths(data_root)
    with open(p["acc"], newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        if header != HEADER:
            raise Fatal(f"accessory header {header} != {HEADER}")
        n = 0
        for row in reader:
            n += 1
            if len(row) != len(HEADER) or row[4] != SENSOR or row[8] != STUDY_NAME:
                raise Fatal(f"accessory row {n} unexpected: {row}")
            v = int(row[3])
            if not 0 <= v <= WET_MAX:
                raise Fatal(f"accessory row {n} wet-count {v} outside 0..{WET_MAX}")
            if n >= 2000:
                break
    log(f"check-csv ok: pinned header, first {n} rows are {SENSOR} wet counts in 0..{WET_MAX}")


# --------------------------------------------------------------------------- shared helpers

def ts_seconds(ts: str) -> int:
    """'YYYY-MM-DD HH:MM:SS.fff' (UTC) -> integer epoch seconds; fractional part must be .000."""
    if len(ts) != 23 or ts[10] != " " or ts[19] != "." or ts[20:] != "000":
        raise ValueError(f"bad timestamp {ts!r}")
    dt = datetime.datetime.strptime(ts[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=datetime.timezone.utc)
    return int(dt.timestamp())


def series_stats(values: bytes, times: list[int]) -> dict:
    n = len(values)
    counts = collections.Counter(values)
    mode_value, mode_count = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    steps = collections.Counter(b - a for a, b in zip(times, times[1:]))
    modal_step = max(steps.items(), key=lambda kv: (kv[1], -kv[0]))[0] if steps else 0
    return {
        "value_count": n,
        "min": min(values),
        "max": max(values),
        "distinct_values": len(counts),
        "count_0": counts.get(0, 0),
        "count_50": counts.get(WET_MAX, 0),
        "share_0": round(counts.get(0, 0) / n, 6),
        "share_50": round(counts.get(WET_MAX, 0) / n, 6),
        "share_1_49": round((n - counts.get(0, 0) - counts.get(WET_MAX, 0)) / n, 6),
        "mode_value": mode_value,
        "mode_share": round(mode_count / n, 6),
        "fill_flag": mode_count / n >= FILL_FLAG_SHARE,
        "modal_step_s": modal_step,
        "non_modal_steps": sum(c for s, c in steps.items() if s != modal_step),
        "gaps_over_step": sum(c for s, c in steps.items() if s > STEP_S),
        "max_step_s": max(steps) if steps else 0,
        "min_step_s": min(steps) if steps else 0,
        "first_timestamp_s": times[0],
        "last_timestamp_s": times[-1],
        "sha256": hashlib.sha256(values).hexdigest(),
    }


def check_deployment(key, values: bytes, st: dict) -> None:
    if st["value_count"] < MIN_VALUES:
        raise Fatal(f"deployment {key}: only {st['value_count']} values (< {MIN_VALUES})")
    if st["distinct_values"] < MIN_DISTINCT:
        raise Fatal(f"deployment {key}: only {st['distinct_values']} distinct values (degenerate)")
    if st["max"] > WET_MAX:
        raise Fatal(f"deployment {key}: max {st['max']} > {WET_MAX}")
    if st["modal_step_s"] != STEP_S:
        raise Fatal(f"deployment {key}: modal step {st['modal_step_s']} s != declared {STEP_S} s")
    if st["min_step_s"] <= 0:
        raise Fatal(f"deployment {key}: non-increasing timestamps after sort (duplicate timestamp)")


def sample_name(key) -> str:
    tag, ind = key
    for s in (tag, ind):
        if not s or any(not (c.isalnum() or c in "_-") for c in s):
            raise Fatal(f"unsafe identifier {s!r}")
    return f"{tag}__{ind}.bin"


# --------------------------------------------------------------------------- build ingest (csv module)

def ingest_build(fh, ref: dict) -> tuple[dict, dict]:
    """Parse with csv.DictReader. Returns ({key: (bytes, times)}, stats)."""
    reader = csv.DictReader(fh)
    if reader.fieldnames != HEADER:
        raise Fatal(f"header {reader.fieldnames} != {HEADER}")
    st = collections.Counter()
    per_dep = collections.defaultdict(lambda: collections.Counter())
    recs = collections.defaultdict(list)
    seen_eid = set()
    for row in reader:
        st["rows"] += 1
        if None in row or any(row[h] is None for h in HEADER):
            st["malformed"] += 1
            continue
        if row["sensor-type"] != SENSOR:
            st["other_sensor"] += 1
            continue
        if row["study-name"] != STUDY_NAME or row["individual-taxon-canonical-name"] != TAXON:
            st["malformed"] += 1
            continue
        try:
            eid = int(row["event-id"])
            t = ts_seconds(row["timestamp"])
        except ValueError:
            st["malformed"] += 1
            continue
        key = (row["tag-local-identifier"], row["individual-local-identifier"])
        if key not in ref:
            raise Fatal(f"deployment {key} not in reference data")
        if eid in seen_eid:
            raise Fatal(f"repeated event-id {eid}")
        seen_eid.add(eid)
        vis = row["visible"]
        if vis not in ("true", "false"):
            st["malformed"] += 1
            continue
        if vis == "false":
            per_dep[key]["dropped_invisible"] += 1
            st["invisible"] += 1
            continue
        raw = row["wet-count"]
        if raw == "":
            per_dep[key]["dropped_empty"] += 1
            st["empty"] += 1
            continue
        if not raw.isdigit():
            raise Fatal(f"event {eid}: non-integer wet-count {raw!r}")
        v = int(raw)
        if v > WET_MAX:
            raise Fatal(f"event {eid}: wet-count {v} outside 0..{WET_MAX}")
        r = ref[key]
        if not r["deploy_on_s"] <= t <= r["deploy_off_s"]:
            per_dep[key]["dropped_out_of_window"] += 1
            st["out_of_window"] += 1
            continue
        recs[key].append((t, eid, v))
    if st["rows"] and st["malformed"] > MAX_MALFORMED_SHARE * st["rows"]:
        raise Fatal(f"{st['malformed']} malformed rows of {st['rows']}")
    out = {}
    for key, lst in recs.items():
        lst.sort()
        out[key] = (bytes(v for _, _, v in lst), [t for t, _, _ in lst])
    stats = {"global": dict(st), "per_deployment": {"|".join(k): dict(v) for k, v in per_dep.items()}}
    return out, stats


# --------------------------------------------------------------------------- verify ingest (split tokenizer)

def _unq(s: str) -> str:
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return s[1:-1]
    return s


def ingest_verify(fh, ref: dict) -> tuple[dict, dict]:
    """Independent parser: plain line split on ',' (no field in this table contains a comma or quote)."""
    first = fh.readline().rstrip("\r\n")
    if [_unq(x) for x in first.split(",")] != HEADER:
        raise Fatal(f"verify: header mismatch {first!r}")
    win = {k: (v["deploy_on_s"], v["deploy_off_s"]) for k, v in ref.items()}
    acc = collections.defaultdict(list)
    drops = collections.Counter()
    rows = malformed = 0
    for line in fh:
        rows += 1
        f = line.rstrip("\r\n").split(",")
        if len(f) != 9:
            malformed += 1
            continue
        eid_s, vis, ts, raw, sensor, taxon, tag, ind, study = (_unq(x) for x in f)
        if sensor != SENSOR:
            drops["other_sensor"] += 1
            continue
        if study != STUDY_NAME or taxon != TAXON or not eid_s.isdigit():
            malformed += 1
            continue
        try:
            t = ts_seconds(ts)
        except ValueError:
            malformed += 1
            continue
        if vis == "false":
            drops["invisible"] += 1
            continue
        if vis != "true":
            malformed += 1
            continue
        if raw == "":
            drops["empty"] += 1
            continue
        if not raw.isdigit() or int(raw) > WET_MAX:
            raise Fatal(f"verify: event {eid_s} wet-count {raw!r} off the 0..{WET_MAX} lattice")
        key = (tag, ind)
        if key not in win:
            raise Fatal(f"verify: deployment {key} not in reference data")
        lo, hi = win[key]
        if not lo <= t <= hi:
            drops["out_of_window"] += 1
            continue
        acc[key].append((t, int(eid_s), int(raw)))
    if rows and malformed > MAX_MALFORMED_SHARE * rows:
        raise Fatal(f"verify: {malformed} malformed rows of {rows}")
    out = {}
    for key, lst in acc.items():
        lst.sort(key=lambda r: (r[0], r[1]))
        eids = [r[1] for r in lst]
        if len(set(eids)) != len(eids):
            raise Fatal(f"verify: repeated event-id in {key}")
        out[key] = (bytes(r[2] for r in lst), [r[0] for r in lst])
    return out, {"rows": rows, "malformed": malformed, **drops}


# --------------------------------------------------------------------------- build / verify drivers

def write_outputs(data_root: Path, deps: dict, ref: dict, stats: dict, source_label: str) -> list[dict]:
    p = paths(data_root)
    if len(deps) != EXPECTED_DEPLOYMENTS:
        raise Fatal(f"{len(deps)} deployments with data, expected {EXPECTED_DEPLOYMENTS}: {sorted(deps)}")
    if set(deps) != set(ref):
        raise Fatal(f"deployments {sorted(deps)} != reference {sorted(ref)}")
    sdir = p["samples"]
    sdir.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=".build_", dir=sdir.parent))
    rows = []
    for key in sorted(deps):
        values, times = deps[key]
        st = series_stats(values, times)
        check_deployment(key, values, st)
        name = sample_name(key)
        (tmp / name).write_bytes(values)
        pd = stats["per_deployment"].get("|".join(key), {})
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(values),
            "tag_local_identifier": key[0],
            "individual_local_identifier": key[1],
            "deploy_on": ref[key]["deploy_on"],
            "deploy_off": ref[key]["deploy_off"],
            "dropped_invisible": pd.get("dropped_invisible", 0),
            "dropped_empty": pd.get("dropped_empty", 0),
            "dropped_out_of_window": pd.get("dropped_out_of_window", 0),
            "source": source_label,
            "source_doi": DOI,
            **st,
        }
        rows.append(row)
        flag = " FILL_FLAG(>=80% one value)" if st["fill_flag"] else ""
        log(f"  {name}: n={st['value_count']} distinct={st['distinct_values']} share0={st['share_0']:.3f} "
            f"share50={st['share_50']:.3f} mid={st['share_1_49']:.3f} mode={st['mode_value']}@{st['mode_share']:.3f} "
            f"step={st['modal_step_s']}s nonmodal={st['non_modal_steps']} gaps>{STEP_S}s={st['gaps_over_step']} "
            f"maxstep={st['max_step_s']}s drops(inv/empty/win)={row['dropped_invisible']}/{row['dropped_empty']}/"
            f"{row['dropped_out_of_window']}{flag}")
    if sdir.exists():
        for f in sdir.iterdir():
            f.unlink()
        sdir.rmdir()
    tmp.rename(sdir)
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    with open(p["index"], "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n")
    p["stats"].parent.mkdir(parents=True, exist_ok=True)
    total = sum(r["value_count"] for r in rows)
    stats["realized"] = {"samples": len(rows), "values": total}
    p["stats"].write_text(json.dumps(stats, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    log(f"build: {len(rows)} samples, {total} values/bytes; global {stats['global']}")
    return rows


def cmd_build(data_root: Path) -> None:
    p = paths(data_root)
    ref = load_reference(p["ref"])
    with open(p["acc"], newline="", encoding="utf-8") as fh:
        deps, stats = ingest_build(fh, ref)
    write_outputs(data_root, deps, ref, stats, "accessory.csv")


def verify_outputs(data_root: Path, deps: dict, manifest: dict | None) -> None:
    p = paths(data_root)
    rows = [json.loads(l) for l in p["index"].read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(rows) != len(deps) or len(rows) != EXPECTED_DEPLOYMENTS:
        raise Fatal(f"verify: index has {len(rows)} rows, re-derived {len(deps)} deployments")
    on_disk = sorted(f.name for f in p["samples"].iterdir())
    expected_names = sorted(sample_name(k) for k in deps)
    if on_disk != expected_names:
        raise Fatal(f"verify: sample files {on_disk} != {expected_names}")
    by_name = {Path(r["sample_path"]).name: r for r in rows}
    total = 0
    sizes = []
    for key in sorted(deps):
        values, times = deps[key]
        name = sample_name(key)
        r = by_name.get(name)
        if r is None:
            raise Fatal(f"verify: no index row for {name}")
        blob = (data_root / r["sample_path"]).read_bytes()
        if blob != values:
            raise Fatal(f"verify: {name} bytes differ from re-derived series")
        st = series_stats(values, times)
        check_deployment(key, values, st)
        for k, v in st.items():
            if r.get(k) != v:
                raise Fatal(f"verify: {name} index {k}={r.get(k)!r} != re-derived {v!r}")
        fixed = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                 "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": len(blob),
                 "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}"}
        for k, v in fixed.items():
            if r.get(k) != v:
                raise Fatal(f"verify: {name} index {k}={r.get(k)!r} != {v!r}")
        if len(set(blob)) < 2:
            raise Fatal(f"verify: {name} constant")
        total += len(blob)
        sizes.append(len(blob))
    sizes.sort()
    med = (sizes[(len(sizes) - 1) // 2] + sizes[len(sizes) // 2]) / 2
    if total < 10000 or med < 1000:
        raise Fatal(f"verify: floors failed total={total} median={med}")
    if manifest is not None:
        ser = [s for s in manifest["series"] if s["id"] == SERIES_ID]
        if len(ser) != 1:
            raise Fatal("verify: manifest series missing")
        if ser[0]["sample_count"] != len(rows) or ser[0]["total_size_bytes"] != total:
            raise Fatal(f"verify: manifest sample_count/total_size_bytes {ser[0]['sample_count']}/"
                        f"{ser[0]['total_size_bytes']} != realized {len(rows)}/{total}")
    log(f"verify ok: {len(rows)} samples, {total} bytes, median {med:.0f} values")


def cmd_verify(data_root: Path, manifest_path: Path) -> None:
    p = paths(data_root)
    ref = load_reference(p["ref"])
    with open(p["acc"], encoding="utf-8") as fh:
        deps, drops = ingest_verify(fh, ref)
    log(f"verify re-parse: {drops}")
    manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    verify_outputs(data_root, deps, manifest)


# --------------------------------------------------------------------------- selftest

def cmd_selftest() -> None:
    import random
    rng = random.Random(7)
    ref_hdr = ("tag-id,animal-id,animal-taxon,deploy-on-date,deploy-off-date,duty-cycle,"
               "tag-manufacturer-name,tag-model\n")
    dc = f'"light sample each 1 min, store max each 5 min; {DUTY_CYCLE_KEY}"'
    tags = [(f"GLS_{i}_EA{i:02d}_B1", f"EA{i:02d}") for i in range(EXPECTED_DEPLOYMENTS)]
    ref_txt = ref_hdr + "".join(
        f"{t},{a},{TAXON},2020-01-01 00:00:00.000,2020-01-10 00:00:00.000,{dc},{TAG_MAKER},{TAG_MODEL}\n"
        for t, a in tags)
    base = ts_seconds("2020-01-01 00:00:00.000")
    lines = []
    expect = {}
    eid = 1000
    for k, (t, a) in enumerate(tags):
        vals = []
        n = 1500 + 37 * k
        tt = base + 37
        cur = 0
        for j in range(n):
            if rng.random() < 0.05:
                cur = rng.choice([0, WET_MAX, rng.randint(1, 49)])
            v = cur if rng.random() < 0.7 else rng.randint(0, WET_MAX)
            tt += STEP_S if j != 700 else 3 * STEP_S  # one gap, kept unfilled
            ts = datetime.datetime.fromtimestamp(tt, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S.000")
            lines.append((eid, "true", ts, str(v), t, a))
            vals.append((tt, eid, v))
            eid += 1
        # invisible, empty and out-of-window rows: dropped
        lines.append((eid, "false", "2020-01-02 00:00:00.000", "13", t, a)); eid += 1
        lines.append((eid, "true", "2020-01-02 00:01:00.000", "", t, a)); eid += 1
        lines.append((eid, "true", "2020-01-11 00:00:00.000", "50", t, a)); eid += 1
        vals.sort()
        expect[(t, a)] = bytes(v for _, _, v in vals)
    rng.shuffle(lines)

    def render(lns, extra=""):
        out = io.StringIO()
        out.write(",".join(HEADER) + "\n")
        for e, vis, ts, v, t, a in lns:
            out.write(f'{e},{vis},{ts},{v},"{SENSOR}","{TAXON}","{t}","{a}","{STUDY_NAME}"\n')
        out.write(extra)
        return out.getvalue()

    with tempfile.TemporaryDirectory(prefix="wetcount_selftest_") as td:
        root = Path(td)
        p = paths(root)
        p["dl"].mkdir(parents=True)
        p["ref"].write_text(ref_txt, encoding="utf-8")
        p["acc"].write_text(render(lines), encoding="utf-8")
        ref = load_reference(p["ref"])
        with open(p["acc"], newline="", encoding="utf-8") as fh:
            deps_b, stats = ingest_build(fh, ref)
        with open(p["acc"], encoding="utf-8") as fh:
            deps_v, drops = ingest_verify(fh, ref)
        for key, exp in expect.items():
            assert deps_b[key][0] == exp, f"build ingest mismatch {key}"
            assert deps_v[key][0] == exp, f"verify ingest mismatch {key}"
            assert deps_b[key][1] == deps_v[key][1]
        assert stats["global"]["invisible"] == drops["invisible"] == EXPECTED_DEPLOYMENTS
        assert stats["global"]["empty"] == drops["empty"] == EXPECTED_DEPLOYMENTS
        assert stats["global"]["out_of_window"] == drops["out_of_window"] == EXPECTED_DEPLOYMENTS
        rows = write_outputs(root, deps_b, ref, stats, "synthetic")
        assert all(r["gaps_over_step"] == 1 and r["max_step_s"] == 3 * STEP_S for r in rows)
        verify_outputs(root, deps_v, None)
        # tamper detection: flip one byte
        victim = root / rows[0]["sample_path"]
        b = bytearray(victim.read_bytes()); b[5] = (b[5] + 1) % (WET_MAX + 1); victim.write_bytes(bytes(b))
        try:
            verify_outputs(root, deps_v, None)
            raise AssertionError("tamper not detected")
        except Fatal:
            pass
        # off-lattice values must be fatal in both parsers
        for bad in ("51", "7.5", "-1"):
            bad_txt = render(lines[:50] + [(1, "true", "2020-01-03 00:00:00.000", bad, tags[0][0], tags[0][1])])
            for fn in (lambda s: ingest_build(io.StringIO(s, newline=""), ref), lambda s: ingest_verify(io.StringIO(s), ref)):
                try:
                    fn(bad_txt)
                    raise AssertionError(f"off-lattice {bad} accepted")
                except Fatal:
                    pass
        # missing deployment must be fatal
        try:
            write_outputs(root, {k: v for k, v in list(deps_b.items())[1:]}, ref, stats, "synthetic")
            raise AssertionError("missing deployment accepted")
        except Fatal:
            pass
        # constant deployment must be fatal
        k0 = next(iter(deps_b))
        try:
            check_deployment(k0, bytes(2000), series_stats(bytes(2000), list(range(0, 600000, 300))))
            raise AssertionError("constant deployment accepted")
        except Fatal:
            pass
    log("selftest ok: shuffled rows, invisible/empty/out-of-window drops, unfilled gap, tamper, "
        "off-lattice, missing-deployment and constant-series detection")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check-meta", "check-csv", "selftest", "build", "verify"])
    ap.add_argument("--data-root", type=Path)
    ap.add_argument("--manifest", type=Path)
    a = ap.parse_args()
    try:
        if a.cmd == "selftest":
            cmd_selftest()
        elif a.cmd == "check-meta":
            cmd_check_meta(a.data_root)
        elif a.cmd == "check-csv":
            cmd_check_csv(a.data_root)
        elif a.cmd == "build":
            cmd_build(a.data_root)
        elif a.cmd == "verify":
            cmd_verify(a.data_root, a.manifest)
    except Fatal as e:
        print(f"FATAL: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
