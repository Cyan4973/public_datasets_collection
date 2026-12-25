#!/usr/bin/env python3
"""DANDI:001261 (Luo et al. 2024) NBM/SI cholinergic whole-cell current-clamp Vm: selection, checks, build.

Commands (all offline; download.sh does every network request with curl):

  discover        --listing P --out cells.tsv               pin the deterministic file selection
  check-metadata  --download-dir D --recipe-dir R           live license/listing vs cells.tsv
  fetch-list      --recipe-dir R                            TSV: label, blob url, size, sha256
  inventory       --download-dir D --recipe-dir R           decode every file, apply the policy
  build           --data-root ROOT --recipe-dir R           emit samples, index, ingest stats

The HDF5 reader is the accepted strict standard-library subset reader ``nwb_hdf5.py`` of
datasets/dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64, imported from that
recipe (not copied).
"""

from __future__ import annotations

import argparse
import array
import collections
import csv
import hashlib
import json
import math
import re
import statistics
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # never leave caches in the imported reader's recipe directory

REPO_ROOT = Path(__file__).resolve().parents[3]
READER_DIR = REPO_ROOT / "datasets" / "dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64" / "scripts"
sys.path.insert(0, str(READER_DIR))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_001261_nbm_si_cholinergic_current_clamp_vm_f64"
SERIES_ID = "current_clamp_vm_f64"
DANDISET = "001261"
VERSION = "0.250917.2023"
LICENSE = ["spdx:CC0-1.0"]
NAME = "BLA-projecting NBM/SI neurons in mouse and macaque"
ASSET_COUNT = 152
SUBJECT_COUNT = 36
DANDISET_BYTES = 1554096928
VARIABLES = ["CurrentClampSeries", "CurrentClampStimulusSeries"]
SPECIES = {"Mus musculus - House mouse": "mouse", "Macaca mulatta - Rhesus monkey": "macaque"}

# Selection: every cell file larger than 9 MB. In the pinned version the 76 such files are the
# 74 whose first sweep sits on the 3.2204e-6 V digitizer lattice plus two M#11-Aamir files on a
# 10x coarser 3.2203e-5 V lattice (excluded by the value policy); every file <= 5.95 MB uses
# another representation (float32-exact 2^-15 V, 0.1/2^15 V, 3.2236e-6 V, ...).
BIG_MIN_BYTES = 9_000_000
BIG_POPULATION = 76

# Value policy, per CurrentClampSeries sweep (a file is kept only if every sweep passes).
RATE_HZ = 10000.0
MIN_VALUES = 10_000
MAX_ABS_V = 0.5                     # plausibility bound; real values span about -0.13..+0.06 V
MIN_DISTINCT = 64
MAX_TOP_SHARE = 0.5
MAX_DISTINCT_SHARE = 0.5            # quantized: distinct/total well below 1
MAX_F32_EXACT_SHARE = 0.01          # widened float32 files (2^-15 V lattice) are 100% float32-exact
STEP_LO, STEP_HI = 3.2200e-6, 3.2207e-6   # observed level spacing 3.22031..3.22043e-6 V (voltage dependent)
UNIT_FACTOR = 1.5                   # gaps < 1.5 x nearest-level gap are one-level gaps
LATTICE_MAX_STEPS = 64              # gaps up to 64 levels must be near-integer multiples of the unit gap
LATTICE_TOL = 0.01                  # ... within 0.01 level (observed max 0.0013)
MIN_KEPT_FILES = 70
MIN_KEPT_SWEEPS = 900

PATH_RE = re.compile(r"^sub-([^/]+)/sub-\1_ses-Recordings[- ]from[- ]animal[- ].+?[- ]on[- ]"
                     r"(\d{2}-[A-Z][a-z]{2}-\d{4})(?:_obj-([0-9a-z]+))?_icephys\.nwb$")
COLUMNS = ["order", "label", "species", "subject", "session_date", "obj", "asset_id", "path", "size_bytes",
           "dandi_etag", "sha256", "blob_url"]


def die(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    raise SystemExit(1)


# ----------------------------------------------------------------- selection
def listing_results(path: Path) -> list[dict]:
    page = json.loads(path.read_text())
    if page.get("count") != ASSET_COUNT or page.get("next") is not None:
        die(f"{path.name}: count {page.get('count')} next {page.get('next')!r}")
    results = page["results"]
    if len(results) != ASSET_COUNT or len({r["asset_id"] for r in results}) != ASSET_COUNT:
        die(f"listing holds {len(results)} assets")
    return results


def cell_row(r: dict) -> dict:
    m = PATH_RE.match(r["path"])
    if not m:
        die(f"unexpected cell file path {r['path']!r}")
    subject, date, obj = m.group(1), m.group(2), m.group(3) or ""
    meta = r.get("metadata") or {}
    digest = meta.get("digest") or {}
    people = meta.get("wasAttributedTo") or []
    # identifiers are e.g. "CG134", "M#12 Shahruk", "M#19_29511" (folders sub-M#12-Shahruk, sub-M#19-29511)
    if len(people) != 1 or re.sub(r"[ _]", "-", str(people[0].get("identifier"))) != subject:
        die(f"{r['path']}: subject {[p.get('identifier') for p in people]}")
    species = SPECIES.get((people[0].get("species") or {}).get("name"))
    if species is None:
        die(f"{r['path']}: species {people[0].get('species')}")
    if [a.get("status") for a in meta.get("access") or []] != ["dandi:OpenAccess"]:
        die(f"{r['path']}: access {meta.get('access')}")
    if meta.get("encodingFormat") != "application/x-nwb" or meta.get("contentSize") != r["size"]:
        die(f"{r['path']}: encoding/contentSize mismatch")
    if sorted(v.get("value") for v in meta.get("variableMeasured") or []) != VARIABLES:
        die(f"{r['path']}: variableMeasured {meta.get('variableMeasured')}")
    blob = r.get("blob") or ""
    blob_url = f"https://dandiarchive.s3.amazonaws.com/blobs/{blob[0:3]}/{blob[3:6]}/{blob}"
    if blob_url not in (meta.get("contentUrl") or []):
        die(f"{r['path']}: S3 blob URL {blob_url} not among contentUrl {meta.get('contentUrl')}")
    sha, etag = digest.get("dandi:sha2-256", ""), digest.get("dandi:dandi-etag", "")
    if not re.fullmatch(r"[0-9a-f]{64}", sha) or not re.fullmatch(r"[0-9a-f]{32}-\d+", etag):
        die(f"{r['path']}: digests {digest}")
    label = re.sub(r"[^A-Za-z0-9]+", "-", subject).strip("-") + "_" + date + (f"_obj-{obj}" if obj else "")
    return {"label": label, "species": species, "subject": subject, "session_date": date, "obj": obj,
            "asset_id": r["asset_id"], "path": r["path"], "size_bytes": str(r["size"]), "dandi_etag": etag,
            "sha256": sha, "blob_url": blob_url}


def select(results: list[dict]) -> list[dict]:
    """Every cell file > 9 MB, in DANDI path order (the listing is fetched with order=path)."""
    for r in results:
        cell_row(r)  # every asset must have the expected shape, not only the selected ones
    big = sorted((r for r in results if r["size"] > BIG_MIN_BYTES), key=lambda r: r["path"])
    if len(big) != BIG_POPULATION:
        die(f"{len(big)} files > {BIG_MIN_BYTES} bytes, expected {BIG_POPULATION}")
    chosen = [cell_row(r) for r in big]
    labels = [r["label"] for r in chosen]
    if len(set(labels)) != len(labels):
        die("duplicate labels in selection")
    for order, row in enumerate(chosen, 1):
        row["order"] = str(order)
    return chosen


def load_cells(recipe_dir: Path) -> list[dict]:
    with open(recipe_dir / "cells.tsv", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if not rows or list(rows[0].keys()) != COLUMNS:
        die("cells.tsv header mismatch")
    return rows


def cmd_discover(args) -> int:
    rows = select(listing_results(Path(args.listing)))
    with open(args.out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    total = sum(int(r["size_bytes"]) for r in rows)
    print(f"selected {len(rows)} files ({collections.Counter(r['species'] for r in rows)}), {total} bytes")
    return 0


def cmd_check_metadata(args) -> int:
    meta = Path(args.download_dir) / "metadata"
    version = json.loads((meta / "version.json").read_text())
    want = {"identifier": f"DANDI:{DANDISET}", "version": VERSION, "license": LICENSE, "name": NAME}
    for key, value in want.items():
        if version.get(key) != value:
            die(f"version metadata {key}={version.get(key)!r} != {value!r}")
    if [a.get("status") for a in version.get("access") or []] != ["dandi:OpenAccess"]:
        die(f"dandiset access {version.get('access')}")
    summary = version.get("assetsSummary") or {}
    if (summary.get("numberOfFiles"), summary.get("numberOfSubjects"), summary.get("numberOfBytes")) != \
            (ASSET_COUNT, SUBJECT_COUNT, DANDISET_BYTES):
        die(f"assetsSummary drifted: {summary.get('numberOfFiles')} files, "
            f"{summary.get('numberOfSubjects')} subjects, {summary.get('numberOfBytes')} bytes")
    live = select(listing_results(meta / "assets.json"))
    pinned = load_cells(Path(args.recipe_dir))
    if live != pinned:
        for a, b in zip(live, pinned):
            if a != b:
                die(f"live selection differs from cells.tsv: live {a} pinned {b}")
        die(f"live selection has {len(live)} rows, cells.tsv {len(pinned)}")
    print(f"check-metadata ok: CC0-1.0, OpenAccess, {ASSET_COUNT} assets, {len(pinned)} pinned cell files")
    return 0


def cmd_fetch_list(args) -> int:
    for r in load_cells(Path(args.recipe_dir)):
        print("\t".join([r["label"], r["blob_url"], r["size_bytes"], r["sha256"]]))
    return 0


# -------------------------------------------------------------------- decode
def is_f64le(dtype: bytes) -> bool:
    dtype = bytes(dtype)
    return dtype[:20] == H.H5T_IEEE_F64LE and not any(dtype[20:])


def sweep_layout(f: H.H5File, name: str, group: int) -> dict:
    """Validate one CurrentClampSeries group; raise ValueError on any other layout."""
    attrs = f.attributes(f.messages(group))
    links = f.group_links(group)
    if "data" not in links or "starting_time" not in links or links["data"] is None \
            or links["starting_time"] is None:
        raise ValueError(f"{name}: members {sorted(links)}")
    data = f.dataset(links["data"])
    shape = tuple(data["shape"])
    if len(shape) != 1 or shape[0] <= 0:
        raise ValueError(f"{name}: data shape {shape}")
    if not is_f64le(data["datatype"]):
        raise ValueError(f"{name}: data datatype {bytes(data['datatype']).hex()} is not H5T_IEEE_F64LE")
    if data["layout_class"] != 1 or data["filters"]:
        raise ValueError(f"{name}: data is not contiguous and unfiltered")
    if int(data["contiguous_size"]) != 8 * shape[0]:
        raise ValueError(f"{name}: contiguous size != 8 x N")
    address = int(data["contiguous_address"])
    if address + 8 * shape[0] > f.size:
        raise ValueError(f"{name}: data span runs past end of file")
    da = data["attributes"]
    if da.get("unit") != "volts" or da.get("conversion") != 1.0 or da.get("resolution") != -1.0 \
            or da.get("offset", 0.0) != 0.0:
        raise ValueError(f"{name}: data attributes {da}")
    st = f.dataset(links["starting_time"])
    if tuple(st["shape"]) != () or not is_f64le(st["datatype"]) or st["layout_class"] != 1:
        raise ValueError(f"{name}: starting_time is not a scalar contiguous f64")
    start = struct.unpack("<d", f.read(int(st["contiguous_address"]), 8))[0]
    sa = st["attributes"]
    return {"sweep": name, "rows": shape[0], "data_address": address, "data_bytes": 8 * shape[0],
            "rate": sa.get("rate"), "starting_time_unit": sa.get("unit"), "starting_time": start,
            "sweep_number": attrs.get("sweep_number"), "stimulus_description": attrs.get("stimulus_description")}


def read_file_layout(f: H.H5File) -> tuple[list[dict], list[str]]:
    """Return (CurrentClampSeries sweep layouts in name order, other /acquisition members skipped)."""
    acq = f.group_links(f.resolve("/acquisition"))
    sweeps, skipped = [], []
    for name in sorted(acq):
        group = acq[name]
        if group is None or not f.is_group(group):
            skipped.append(name)
            continue
        if f.attributes(f.messages(group)).get("neurodata_type") != "CurrentClampSeries":
            skipped.append(name)
            continue
        sweeps.append(sweep_layout(f, name, group))
    if not sweeps:
        raise ValueError(f"no CurrentClampSeries in /acquisition (members {sorted(acq)})")
    return sweeps, skipped


def values_of(raw: bytes) -> array.array:
    values = array.array("d")
    values.frombytes(raw)
    if sys.byteorder != "little":
        values.byteswap()
    return values


def f32_exact(v: float) -> bool:
    return struct.unpack("<f", struct.pack("<f", v))[0] == v


def stats(raw: bytes) -> dict:
    values = values_of(raw)
    counts = collections.Counter(values)
    finite = all(math.isfinite(v) for v in counts)
    out = {"value_count": len(values), "distinct_values": len(counts), "finite": finite,
           "sha256": hashlib.sha256(raw).hexdigest()}
    if not finite or len(counts) < 2:
        return out
    levels = sorted(counts)
    gaps = [b - a for a, b in zip(levels, levels[1:])]
    g0 = min(gaps)
    unit = [g for g in gaps if g < UNIT_FACTOR * g0]
    mu = statistics.median(unit)
    dev = 0.0
    for g in gaps:
        r = g / mu
        if r <= LATTICE_MAX_STEPS + 0.5:
            dev = max(dev, abs(r - round(r)))
    top_value, top_count = counts.most_common(1)[0]
    out.update({"min": levels[0], "max": levels[-1], "top_value": top_value, "top_count": top_count,
                "nearest_gap": g0, "median_unit_gap": mu, "unit_gap_share": len(unit) / len(gaps),
                "lattice_dev": dev, "float32_exact_values": sum(c for v, c in counts.items() if f32_exact(v))})
    return out


def exclusion(layout: dict, st: dict) -> str:
    """Return '' when the sweep passes the value policy, else the reason."""
    if layout["rate"] != RATE_HZ or layout["starting_time_unit"] != "seconds":
        return f"rate={layout['rate']!r} unit={layout['starting_time_unit']!r}"
    if st["value_count"] < MIN_VALUES:
        return f"short: {st['value_count']} values"
    if not st["finite"]:
        return "non-finite values"
    if st["distinct_values"] < MIN_DISTINCT:
        return f"degenerate: {st['distinct_values']} distinct values"
    if st["min"] <= -MAX_ABS_V or st["max"] >= MAX_ABS_V:
        return f"range {st['min']}..{st['max']} V outside (-{MAX_ABS_V}, {MAX_ABS_V})"
    if st["top_count"] > MAX_TOP_SHARE * st["value_count"]:
        return f"degenerate: top value holds {st['top_count']} of {st['value_count']}"
    if st["distinct_values"] > MAX_DISTINCT_SHARE * st["value_count"]:
        return f"not quantized: {st['distinct_values']} distinct of {st['value_count']}"
    if st["float32_exact_values"] > MAX_F32_EXACT_SHARE * st["value_count"]:
        return f"{st['float32_exact_values']} float32-exact values (widened float32 representation)"
    if not STEP_LO <= st["nearest_gap"] <= STEP_HI:
        return f"nearest-level gap {st['nearest_gap']:.7e} V outside [{STEP_LO}, {STEP_HI}]"
    if not STEP_LO <= st["median_unit_gap"] <= STEP_HI:
        return f"median one-level gap {st['median_unit_gap']:.7e} V outside [{STEP_LO}, {STEP_HI}]"
    if st["lattice_dev"] > LATTICE_TOL:
        return f"off-lattice gaps (max deviation {st['lattice_dev']:.4f} levels)"
    return ""


def cell_file(download_dir: Path, row: dict) -> Path:
    return download_dir / "cells" / f"{row['label']}.nwb"


def decode_all(download_dir: Path, recipe_dir: Path, check_sha: bool, on_kept=None) -> list[dict]:
    """Decode every pinned file in order; call on_kept(row, sweep_layout, raw) for each kept sweep.

    A file is kept only if every CurrentClampSeries sweep passes the value policy (else it is
    excluded whole). Inside kept files, a sweep byte-identical to an earlier kept sweep is a copy
    and is excluded."""
    records = []
    seen: dict[str, str] = {}
    for row in load_cells(recipe_dir):
        path = cell_file(download_dir, row)
        if not path.is_file():
            die(f"missing {path}; rerun download.sh")
        payload = path.read_bytes()
        if len(payload) != int(row["size_bytes"]):
            die(f"{path.name}: size {len(payload)} != pinned {row['size_bytes']}")
        if check_sha and hashlib.sha256(payload).hexdigest() != row["sha256"]:
            die(f"{path.name}: sha256 differs from the pinned DANDI sha2-256")
        rec = {"row": row, "excluded": "", "skipped_members": [], "sweeps": []}
        records.append(rec)
        try:
            layouts, rec["skipped_members"] = read_file_layout(H.H5File(payload, len(payload)))
        except ValueError as exc:
            rec["excluded"] = f"layout: {exc}"
            print(f"{row['label']}: EXCLUDED {rec['excluded']}")
            continue
        for lay in layouts:
            raw = payload[lay["data_address"]: lay["data_address"] + lay["data_bytes"]]
            st = stats(raw)
            rec["sweeps"].append({"layout": lay, "stats": st, "excluded": exclusion(lay, st)})
        bad = [s for s in rec["sweeps"] if s["excluded"]]
        if bad:
            rec["excluded"] = f"{len(bad)}/{len(rec['sweeps'])} sweeps fail; first {bad[0]['layout']['sweep']}: " \
                              f"{bad[0]['excluded']}"
            print(f"{row['label']}: EXCLUDED {rec['excluded']}")
            continue
        kept = 0
        for s in rec["sweeps"]:
            lay, st = s["layout"], s["stats"]
            if st["sha256"] in seen:
                s["excluded"] = f"identical sweep to {seen[st['sha256']]}"
                continue
            seen[st["sha256"]] = f"{row['label']}/{lay['sweep']}"
            kept += 1
            if on_kept is not None:
                on_kept(row, lay, payload[lay["data_address"]: lay["data_address"] + lay["data_bytes"]])
        gaps = [s["stats"]["median_unit_gap"] for s in rec["sweeps"]]
        print(f"{row['label']}: {len(rec['sweeps'])} sweeps, kept {kept}, N={rec['sweeps'][0]['layout']['rows']}, "
              f"unit gap {min(gaps):.7e}..{max(gaps):.7e}")
    kept_files = [r for r in records if not r["excluded"] and any(not s["excluded"] for s in r["sweeps"])]
    kept_sweeps = sum(1 for r in kept_files for s in r["sweeps"] if not s["excluded"])
    if len(kept_files) < MIN_KEPT_FILES or kept_sweeps < MIN_KEPT_SWEEPS:
        die(f"only {len(kept_files)} files / {kept_sweeps} sweeps pass the policy "
            f"(< {MIN_KEPT_FILES} / {MIN_KEPT_SWEEPS})")
    return records


def summarize(records: list[dict]) -> list[dict]:
    out = []
    for r in records:
        out.append({"label": r["row"]["label"], "species": r["row"]["species"], "asset_id": r["row"]["asset_id"],
                    "path": r["row"]["path"], "excluded": r["excluded"], "skipped_members": r["skipped_members"],
                    "sweeps": [{"sweep": s["layout"]["sweep"], "rows": s["layout"]["rows"],
                                "rate": s["layout"]["rate"], "excluded": s["excluded"],
                                **{k: v for k, v in s["stats"].items() if k != "finite"}} for s in r["sweeps"]]})
    return out


def cmd_inventory(args) -> int:
    download_dir = Path(args.download_dir)
    records = decode_all(download_dir, Path(args.recipe_dir), check_sha=False)
    (download_dir / "inventory.json").write_text(json.dumps(summarize(records), indent=1) + "\n")
    kept = [(r, s) for r in records if not r["excluded"] for s in r["sweeps"] if not s["excluded"]]
    print(f"inventory ok: {len({r['row']['label'] for r, _ in kept})} files / {len(kept)} sweeps kept of "
          f"{len(records)} files, {sum(s['layout']['data_bytes'] for _, s in kept)} primary bytes")
    return 0


def sample_rel(row: dict, sweep: str) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{row['label']}__{sweep}.bin"


def cmd_build(args) -> int:
    root = Path(args.data_root)
    download_dir = root / "downloads" / DATASET_ID
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_dir = root / "index" / DATASET_ID
    filtered_dir = root / "filtered" / DATASET_ID
    for d in (sample_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in list(sample_dir.glob("*.bin")) + list(sample_dir.glob("*.tmp")):
        old.unlink()

    def write_sample(row: dict, lay: dict, raw: bytes) -> None:
        rel = sample_rel(row, lay["sweep"])
        tmp = root / (rel + ".tmp")
        tmp.write_bytes(raw)
        tmp.rename(root / rel)

    records = decode_all(download_dir, Path(args.recipe_dir), check_sha=True, on_kept=write_sample)
    index_rows = []
    for rec in records:
        if rec["excluded"]:
            continue
        row = rec["row"]
        for s in rec["sweeps"]:
            if s["excluded"]:
                continue
            lay, st = s["layout"], s["stats"]
            rel = sample_rel(row, lay["sweep"])
            if (root / rel).stat().st_size != lay["data_bytes"]:
                die(f"{rel}: written size mismatch")
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
                "element_size_bytes": 8, "sample_size_bytes": lay["data_bytes"], "value_count": lay["rows"],
                "species": row["species"], "subject": row["subject"], "session_date": row["session_date"],
                "obj": row["obj"], "asset_id": row["asset_id"], "source_path": row["path"],
                "sweep": lay["sweep"], "sweep_number": lay["sweep_number"],
                "stimulus_description": lay["stimulus_description"], "rate_hz": lay["rate"],
                "starting_time_s": lay["starting_time"], "min": st["min"], "max": st["max"],
                "distinct_values": st["distinct_values"], "top_count": st["top_count"],
                "nearest_gap": st["nearest_gap"], "median_unit_gap": st["median_unit_gap"],
                "float32_exact_values": st["float32_exact_values"], "sha256": st["sha256"],
            })
    with open(index_dir / "samples.jsonl", "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r) + "\n")
    summary = summarize(records)
    stats_doc = {
        "dataset_id": DATASET_ID, "files": len(records),
        "kept_files": len({r["source_path"] for r in index_rows}), "kept_sweeps": len(index_rows),
        "species_sweeps": dict(collections.Counter(r["species"] for r in index_rows)),
        "excluded_files": [{"label": s["label"], "reason": s["excluded"]} for s in summary if s["excluded"]],
        "copy_sweeps": [{"label": s["label"], "sweep": w["sweep"], "reason": w["excluded"]}
                        for s in summary if not s["excluded"] for w in s["sweeps"] if w["excluded"]],
        "total_values": sum(r["value_count"] for r in index_rows),
        "total_bytes": sum(r["sample_size_bytes"] for r in index_rows), "files_detail": summary}
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(stats_doc, indent=1) + "\n")
    print(f"build ok: {stats_doc['kept_files']} files, {len(index_rows)} samples, {stats_doc['total_values']} "
          f"values, {stats_doc['total_bytes']} bytes; excluded files {len(stats_doc['excluded_files'])}, "
          f"copy sweeps {len(stats_doc['copy_sweeps'])}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("discover")
    s.add_argument("--listing", required=True)
    s.add_argument("--out", required=True)
    for name in ("check-metadata", "inventory"):
        s = sub.add_parser(name)
        s.add_argument("--download-dir", required=True)
        s.add_argument("--recipe-dir", required=True)
    s = sub.add_parser("fetch-list")
    s.add_argument("--recipe-dir", required=True)
    s = sub.add_parser("build")
    s.add_argument("--data-root", required=True)
    s.add_argument("--recipe-dir", required=True)
    args = p.parse_args()
    return {"discover": cmd_discover, "check-metadata": cmd_check_metadata, "fetch-list": cmd_fetch_list,
            "inventory": cmd_inventory, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
