#!/usr/bin/env python3
"""DANDI:002055 intraoperative ABP (cardiopulmonary bypass study; TCD checked, not emitted): selection, checks and build.

Commands (all offline; download.sh does every network request with curl):

  discover        --listing P --version V --out segments.tsv   pin the deterministic selection (run once)
  check-metadata  --download-dir D --recipe-dir R               live license/listing vs segments.tsv
  fetch-list      --recipe-dir R                                TSV: label, blob url, size, sha256 (kept only)
  inventory       --download-dir D --recipe-dir R               decode every kept file, apply the policy
  build           --data-root ROOT --recipe-dir R               emit samples, index, ingest stats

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
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # never leave caches in the imported reader's recipe directory

REPO_ROOT = Path(__file__).resolve().parents[3]
READER_DIR = REPO_ROOT / "datasets" / "dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64" / "scripts"
sys.path.insert(0, str(READER_DIR))
import nwb_hdf5 as H  # noqa: E402

DATASET_ID = "dandi_002055_cpb_arterial_pressure_tcd_velocity_f64"
DANDISET = "002055"
VERSION = "draft"
LICENSE = ["spdx:CC-BY-4.0"]
NAME_PREFIX = "Ultralow frequency vaso-oscillations in human cerebral arteries"

# Pinned exclusions applied at selection time (these files are never downloaded).
EXCLUDED_SUBJECTS = {
    "14": "sub-14: different acquisition regime (300 Hz, 90,001 rows, ABP on a 0.01 mmHg lattice with "
          "~3,100 distinct values; probe of sub-14_ses-NoCPB-783000)",
}
EXCLUDED_PATHS = {
    "sub-12/sub-12_ses-PreCPB-914400.nwb": "overlaps sub-12_ses-PreCPB-885600 (samples 914400..957600, "
                                           "43,201 of its 72,001 rows; probe: 8,000 ABP values byte-identical)",
}

# One primary series: (series id, NWB TimeSeries, unit, description attribute, lattice step, plausible range).
SERIES = [
    {"id": "abp_radial_artery_pressure_mmhg_f64", "group": "ABPTrace", "unit": "mmHg",
     "description": "Radial artery blood pressure", "step": 0.2, "step_tol": 0.0105,
     "lo": 15.0, "hi": 250.0},
]
# Co-recorded TCD velocity: validated structurally (same TimeSeries layout, f64, unit cm/s, conversion 1.0,
# offset 0.0, same row count as ABP) but NOT emitted. The Strict v2 zlsim breadth gate (2026-12-24) found
# it a compression clone of usgs_nwis_dissolved_oxygen_daily:usgs_dissolved_oxygen_f64 (fdist 0.136,
# d_bf 0.036, gap -0.02%), so it was dropped as redundant, as the screener notes require.
COMPANION = {"id": "tcd_companion_not_emitted", "group": "TCDtrace", "unit": "cm/s",
             "description": "MCA blood velocity"}
ALLOWED_ACQ = {"ABPTrace", "TCDtrace", "TempTrace"}   # TempTrace (sub-1..6) is never emitted
INTERVAL = 1.0 / 240.0
TS_TOL = 1e-9
MIN_VALUES = 10_000
MIN_DISTINCT = 8
MAX_TOP_SHARE = 0.5
MAX_OFFGRID_PERCENT = 5      # values off the 0.01 grid (publisher linear-interpolation gap fills)
MAX_ARTIFACT_PERCENT = 5     # values outside [lo, hi] (line flush/zeroing, lost insonation)
MAX_RUN = 2400               # longest run of one repeated value (10 s at 240 Hz): flatline guard
EDGE_BYTES = 80_000          # 10,000 values: head/tail hashes for near-exact duplicates
MIN_KEPT = 150               # per series

PATH_RE = re.compile(r"^sub-(\d+)/sub-\1_ses-(PreCPB|OnCPB|PostCPB|NoCPB)-(ICM)?(\d+)\.nwb$")
COLUMNS = ["order", "subject", "session_kind", "icm", "offset_samples", "label", "asset_id", "path",
           "size_bytes", "dandi_etag", "sha256", "blob_url", "status", "reason"]


def die(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    raise SystemExit(1)


# ----------------------------------------------------------------- selection
def listing_results(path: Path) -> list[dict]:
    page = json.loads(path.read_text())
    if page.get("next") is not None:
        die(f"{path.name}: listing has more than one page (count {page.get('count')})")
    results = page["results"]
    if page.get("count") != len(results) or len({r["asset_id"] for r in results}) != len(results):
        die(f"{path.name}: count {page.get('count')} vs {len(results)} results")
    return results


def asset_row(r: dict) -> dict:
    m = PATH_RE.match(r["path"])
    if not m:
        die(f"unexpected asset path {r['path']!r}")
    subject, kind, icm, offset = m.groups()
    meta = r.get("metadata") or {}
    digest = meta.get("digest") or {}
    if [p.get("identifier") for p in meta.get("wasAttributedTo") or []] != [subject]:
        die(f"{r['path']}: participant {meta.get('wasAttributedTo')}")
    if [a.get("status") for a in meta.get("access") or []] != ["dandi:OpenAccess"]:
        die(f"{r['path']}: access {meta.get('access')}")
    if meta.get("encodingFormat") != "application/x-nwb" or meta.get("contentSize") != r["size"]:
        die(f"{r['path']}: encoding/contentSize mismatch")
    blob = r.get("blob") or ""
    blob_url = f"https://dandiarchive.s3.amazonaws.com/blobs/{blob[0:3]}/{blob[3:6]}/{blob}"
    if blob_url not in (meta.get("contentUrl") or []):
        die(f"{r['path']}: S3 blob URL {blob_url} not among contentUrl {meta.get('contentUrl')}")
    sha, etag = digest.get("dandi:sha2-256", ""), digest.get("dandi:dandi-etag", "")
    if not re.fullmatch(r"[0-9a-f]{64}", sha) or not re.fullmatch(r"[0-9a-f]{32}-\d+", etag):
        die(f"{r['path']}: digests {digest}")
    status, reason = "keep", "pinned keep (240 Hz, 0.2 mmHg / 0.03 cm/s lattice)"
    if subject in EXCLUDED_SUBJECTS:
        status, reason = "exclude", EXCLUDED_SUBJECTS[subject]
    elif r["path"] in EXCLUDED_PATHS:
        status, reason = "exclude", EXCLUDED_PATHS[r["path"]]
    return {"subject": subject, "session_kind": kind, "icm": "1" if icm else "0", "offset_samples": offset,
            "label": Path(r["path"]).stem, "asset_id": r["asset_id"], "path": r["path"],
            "size_bytes": str(r["size"]), "dandi_etag": etag, "sha256": sha, "blob_url": blob_url,
            "status": status, "reason": reason}


def select(results: list[dict]) -> list[dict]:
    """Every asset, in (subject, offset, path) order, with its pinned keep/exclude status."""
    rows = sorted((asset_row(r) for r in results),
                  key=lambda x: (int(x["subject"]), int(x["offset_samples"]), x["path"]))
    shas = collections.Counter(r["sha256"] for r in rows)
    if any(c > 1 for c in shas.values()):
        die("byte-identical duplicate assets in the listing (re-check the selection)")
    for order, row in enumerate(rows, 1):
        row["order"] = str(order)
    return rows


def load_segments(recipe_dir: Path) -> list[dict]:
    with open(recipe_dir / "segments.tsv", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if not rows or list(rows[0].keys()) != COLUMNS:
        die("segments.tsv header mismatch")
    return rows


def kept_segments(recipe_dir: Path) -> list[dict]:
    return [r for r in load_segments(recipe_dir) if r["status"] == "keep"]


def check_version(version: dict) -> None:
    want = {"identifier": f"DANDI:{DANDISET}", "version": VERSION, "license": LICENSE}
    for key, value in want.items():
        if version.get(key) != value:
            die(f"version metadata {key}={version.get(key)!r} != {value!r}")
    if [a.get("status") for a in version.get("access") or []] != ["dandi:OpenAccess"]:
        die(f"dandiset access {version.get('access')}")
    if not str(version.get("name", "")).startswith(NAME_PREFIX):
        die(f"dandiset name {version.get('name')!r}")


def cmd_discover(args) -> int:
    check_version(json.loads(Path(args.version).read_text()))
    rows = select(listing_results(Path(args.listing)))
    with open(args.out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows({k: r[k] for k in COLUMNS} for r in rows)
    kept = [r for r in rows if r["status"] == "keep"]
    print(f"{len(rows)} assets; keep {len(kept)} ({sum(int(r['size_bytes']) for r in kept)} bytes) "
          f"from {len({r['subject'] for r in kept})} subjects; exclude {len(rows) - len(kept)}")
    return 0


def cmd_check_metadata(args) -> int:
    meta = Path(args.download_dir) / "metadata"
    check_version(json.loads((meta / "version.json").read_text()))
    live = {r["path"]: r for r in select(listing_results(meta / "assets.json"))}
    pinned = load_segments(Path(args.recipe_dir))
    drift = 0
    for row in pinned:
        cur = live.pop(row["path"], None)
        same = cur is not None and all(cur[k] == row[k] for k in COLUMNS if k != "order")
        if same:
            continue
        if row["status"] == "keep":
            die(f"draft changed a pinned input: {row['path']} pinned {row['asset_id']} sha {row['sha256']}, "
                f"live {cur and (cur['asset_id'], cur['sha256'])}; re-pin segments.tsv deliberately")
        drift += 1
        print(f"WARN: excluded asset {row['path']} changed or vanished in the draft (not used)")
    for path in sorted(live):
        drift += 1
        print(f"WARN: draft has a new asset {path} that is not pinned (not used)")
    kept = sum(1 for r in pinned if r["status"] == "keep")
    print(f"check-metadata ok: CC-BY-4.0, OpenAccess, {kept} pinned kept assets unchanged, "
          f"{drift} unpinned drift notes")
    return 0


def cmd_fetch_list(args) -> int:
    for r in kept_segments(Path(args.recipe_dir)):
        print("\t".join([r["label"], r["blob_url"], r["size_bytes"], r["sha256"]]))
    return 0


# -------------------------------------------------------------------- decode
def same_f64le(dtype: bytes) -> bool:
    dtype = bytes(dtype)
    return dtype[:20] == H.H5T_IEEE_F64LE and not any(dtype[20:])


def contiguous_f64(f: H.H5File, address: int, what: str) -> dict:
    d = f.dataset(address)
    shape = tuple(d["shape"])
    if len(shape) != 1 or shape[0] <= 0:
        raise ValueError(f"{what} shape {shape}")
    if not same_f64le(d["datatype"]):
        raise ValueError(f"{what} datatype {bytes(d['datatype']).hex()} is not H5T_IEEE_F64LE")
    if d["layout_class"] != 1 or d["filters"]:
        raise ValueError(f"{what} is not contiguous and unfiltered")
    if int(d["contiguous_size"]) != 8 * shape[0] or int(d["contiguous_address"]) + 8 * shape[0] > f.size:
        raise ValueError(f"{what} contiguous span")
    return {"rows": shape[0], "address": int(d["contiguous_address"]), "attributes": d["attributes"]}


def read_layout(f: H.H5File) -> dict:
    """Resolve /acquisition/{ABPTrace,TCDtrace}/{data,timestamps}; fail hard on any other layout."""
    acq = f.group_links(f.resolve("/acquisition"))
    if not {"ABPTrace", "TCDtrace"} <= set(acq) <= ALLOWED_ACQ or None in acq.values():
        raise ValueError(f"/acquisition members {sorted(acq)}")
    out = {}
    for s in SERIES + [COMPANION]:
        group = acq[s["group"]]
        attrs = f.attributes(f.messages(group))
        if attrs.get("neurodata_type") != "TimeSeries" or attrs.get("namespace") != "core":
            raise ValueError(f"{s['group']} neurodata_type {attrs.get('neurodata_type')!r}")
        links = f.group_links(group)
        if sorted(links) != ["data", "timestamps"] or None in links.values():
            raise ValueError(f"{s['group']} members {sorted(links)}")
        data = contiguous_f64(f, links["data"], f"{s['group']}/data")
        da = data["attributes"]
        if (da.get("unit"), da.get("conversion"), da.get("offset"), da.get("resolution")) != \
                (s["unit"], 1.0, 0.0, -1.0):
            raise ValueError(f"{s['group']}/data attributes {da}")
        ts = contiguous_f64(f, links["timestamps"], f"{s['group']}/timestamps")
        if ts["rows"] != data["rows"] or ts["attributes"].get("unit") != "seconds":
            raise ValueError(f"{s['group']}/timestamps rows/unit")
        out[s["id"]] = {"rows": data["rows"], "data_address": data["address"], "data_bytes": 8 * data["rows"],
                        "ts_address": ts["address"], "description": attrs.get("description")}
    if len({v["rows"] for v in out.values()}) != 1:
        raise ValueError("ABP and TCD row counts differ")
    return out


def values_of(raw: bytes) -> array.array:
    values = array.array("d")
    values.frombytes(raw)
    if sys.byteorder != "little":
        values.byteswap()
    return values


def timestamp_error(raw_ts: bytes) -> float:
    """Max |t[i] - i/240| in seconds (inf when not finite)."""
    err = 0.0
    for i, t in enumerate(values_of(raw_ts)):
        e = abs(t - i * INTERVAL)
        if not e <= err:
            err = e if math.isfinite(e) else math.inf
    return err


def stats(raw: bytes, s: dict) -> dict:
    values = values_of(raw)
    counts = collections.Counter(values)
    finite = all(math.isfinite(v) for v in counts)
    out = {"value_count": len(values), "distinct_values": len(counts), "finite": finite,
           "sha256": hashlib.sha256(raw).hexdigest(),
           "head_sha256": hashlib.sha256(raw[:EDGE_BYTES]).hexdigest(),
           "tail_sha256": hashlib.sha256(raw[-EDGE_BYTES:]).hexdigest()}
    if not finite or len(counts) < 2:
        return out
    distinct = sorted(counts)
    # Lattice: gap mode between sorted distinct values ON the 0.01 grid; off-grid values (publisher
    # linear-interpolation gap fills) are counted separately so a long fill cannot mask the lattice.
    grid = [v for v in distinct if abs(round(v, 2) - v) <= 1e-9]
    gaps = collections.Counter(round(b - a, 6) for a, b in zip(grid, grid[1:]))
    best = max(gaps.values(), default=0)
    gap_mode = min((g for g, c in gaps.items() if c == best), default=0.0)
    top_value, top_count = counts.most_common(1)[0]
    run = longest = 1
    for a, b in zip(values, values[1:]):
        run = run + 1 if a == b else 1
        if run > longest:
            longest = run
    out.update({
        "min": distinct[0], "max": distinct[-1], "gap_mode": gap_mode, "top_value": top_value,
        "top_count": top_count, "longest_run": longest,
        "off_grid_values": sum(c for v, c in counts.items() if abs(round(v, 2) - v) > 1e-9),
        "artifact_values": sum(c for v, c in counts.items() if not s["lo"] <= v <= s["hi"]),
        "float32_exact_values": sum(c for v, c in counts.items()
                                    if struct.unpack("<f", struct.pack("<f", v))[0] == v),
        "repeated_consecutive_values": sum(1 for a, b in zip(values, values[1:]) if a == b)})
    return out


def exclusion(s: dict, layout: dict, ts_err: float, st: dict) -> str:
    """Return '' when the series of this file passes the value policy, else the exclusion reason."""
    if layout["description"] != s["description"]:
        return f"description {layout['description']!r} != {s['description']!r}"
    if not ts_err <= TS_TOL:
        return f"timestamps are not i/240 s (max error {ts_err:.3g} s)"
    n = st["value_count"]
    if n < MIN_VALUES:
        return f"short: {n} values"
    if not st["finite"]:
        return "non-finite values"
    if st["distinct_values"] < MIN_DISTINCT:
        return f"degenerate: {st['distinct_values']} distinct values"
    if abs(st["gap_mode"] - s["step"]) > s["step_tol"]:
        return f"lattice: sorted-distinct gap mode {st['gap_mode']} not {s['step']} +- {s['step_tol']}"
    if st["top_count"] > MAX_TOP_SHARE * n:
        return f"degenerate: top value holds {st['top_count']} of {n}"
    if 100 * st["off_grid_values"] > MAX_OFFGRID_PERCENT * n:
        return f"{st['off_grid_values']} values off the 0.01 grid (> {MAX_OFFGRID_PERCENT}%)"
    if 100 * st["artifact_values"] > MAX_ARTIFACT_PERCENT * n:
        return (f"{st['artifact_values']} values outside [{s['lo']}, {s['hi']}] {s['unit']} "
                f"(> {MAX_ARTIFACT_PERCENT}%)")
    if st["longest_run"] > MAX_RUN:
        return f"flatline: one value repeated {st['longest_run']} times in a row"
    return ""


def segment_file(download_dir: Path, row: dict) -> Path:
    return download_dir / "segments" / f"{row['label']}.nwb"


def decode_all(download_dir: Path, recipe_dir: Path, check_sha: bool, on_kept=None) -> list[dict]:
    """Decode every kept pinned file in order; on_kept(series_id, row, raw) for each kept series sample."""
    records = []
    seen = {s["id"]: {} for s in SERIES}
    last_end: dict[str, tuple[int, str]] = {}
    for row in kept_segments(recipe_dir):
        path = segment_file(download_dir, row)
        if not path.is_file():
            die(f"missing {path}; rerun download.sh")
        payload = path.read_bytes()
        if len(payload) != int(row["size_bytes"]):
            die(f"{path.name}: size {len(payload)} != pinned {row['size_bytes']}")
        if check_sha and hashlib.sha256(payload).hexdigest() != row["sha256"]:
            die(f"{path.name}: sha256 differs from the pinned DANDI sha2-256")
        try:
            layout = read_layout(H.H5File(payload, len(payload)))
        except ValueError as exc:
            die(f"{path.name}: {exc}")
        rows = layout[SERIES[0]["id"]]["rows"]
        start = int(row["offset_samples"])
        prev = last_end.get(row["subject"])
        if prev is not None and start < prev[0]:   # touching (one shared boundary sample) is allowed
            die(f"{row['label']} starts at {start}, inside {prev[1]} (ends at {prev[0]})")
        last_end[row["subject"]] = (start + rows - 1, row["label"])
        rec = {"row": row, "rows": rows, "series": {}}
        msg = []
        for s in SERIES:
            lay = layout[s["id"]]
            raw = payload[lay["data_address"]: lay["data_address"] + lay["data_bytes"]]
            ts_err = timestamp_error(payload[lay["ts_address"]: lay["ts_address"] + lay["data_bytes"]])
            st = stats(raw, s)
            reason = exclusion(s, lay, ts_err, st)
            if not reason:
                for key in ("sha256", "head_sha256", "tail_sha256"):
                    if st[key] in seen[s["id"]]:
                        reason = f"duplicate of {seen[s['id']][st[key]]} ({key})"
                        break
            if not reason:
                for key in ("sha256", "head_sha256", "tail_sha256"):
                    seen[s["id"]][st[key]] = row["label"]
            rec["series"][s["id"]] = {"layout": lay, "stats": st, "ts_err": ts_err, "excluded": reason}
            if not reason and on_kept is not None:
                on_kept(s["id"], row, raw)
            msg.append(f"{s['group']} distinct={st['distinct_values']} {st.get('min')}..{st.get('max')} "
                       f"{'EXCLUDED: ' + reason if reason else 'ok'}")
        records.append(rec)
        print(f"{row['label']}: N={rows} | " + " | ".join(msg))
    for s in SERIES:
        kept = sum(1 for r in records if not r["series"][s["id"]]["excluded"])
        if kept < MIN_KEPT:
            die(f"{s['id']}: only {kept} samples pass the policy (< {MIN_KEPT})")
    return records


def public_stats(st: dict) -> dict:
    return {k: st[k] for k in ("distinct_values", "min", "max", "gap_mode", "top_count", "longest_run",
                               "off_grid_values", "artifact_values", "float32_exact_values",
                               "repeated_consecutive_values") if k in st}


def cmd_inventory(args) -> int:
    download_dir = Path(args.download_dir)
    records = decode_all(download_dir, Path(args.recipe_dir), check_sha=False)
    out = [{"label": r["row"]["label"], "rows": r["rows"],
            "series": {sid: {"stats": public_stats(v["stats"]), "excluded": v["excluded"]}
                       for sid, v in r["series"].items()}} for r in records]
    (download_dir / "inventory.json").write_text(json.dumps(out, indent=1) + "\n")
    for s in SERIES:
        kept = [r for r in records if not r["series"][s["id"]]["excluded"]]
        print(f"inventory {s['id']}: {len(kept)} kept / {len(records)} files, "
              f"{sum(8 * r['rows'] for r in kept)} bytes")
    return 0


def cmd_build(args) -> int:
    root = Path(args.data_root)
    recipe_dir = Path(args.recipe_dir)
    download_dir = root / "downloads" / DATASET_ID
    index_dir = root / "index" / DATASET_ID
    filtered_dir = root / "filtered" / DATASET_ID
    for d in [root / "samples" / DATASET_ID / s["id"] for s in SERIES] + [index_dir, filtered_dir]:
        d.mkdir(parents=True, exist_ok=True)
        for old in list(d.glob("*.bin")) + list(d.glob("*.tmp")):
            old.unlink()

    def write_sample(series_id: str, row: dict, raw: bytes) -> None:
        rel = f"samples/{DATASET_ID}/{series_id}/{row['label']}.bin"
        tmp = root / (rel + ".tmp")
        tmp.write_bytes(raw)
        tmp.rename(root / rel)

    records = decode_all(download_dir, recipe_dir, check_sha=True, on_kept=write_sample)
    index_rows, excluded = [], []
    for s in SERIES:
        for rec in records:
            row, v = rec["row"], rec["series"][s["id"]]
            if v["excluded"]:
                excluded.append({"series_id": s["id"], "label": row["label"], "asset_id": row["asset_id"],
                                 "reason": v["excluded"], "stats": public_stats(v["stats"])})
                continue
            st = v["stats"]
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": s["id"],
                "sample_path": f"samples/{DATASET_ID}/{s['id']}/{row['label']}.bin",
                "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
                "element_size_bytes": 8, "sample_size_bytes": 8 * st["value_count"],
                "value_count": st["value_count"], "unit": s["unit"], "subject": row["subject"],
                "session_kind": row["session_kind"], "icm_export": row["icm"] == "1",
                "offset_samples": int(row["offset_samples"]), "sample_interval_s": INTERVAL,
                "asset_id": row["asset_id"], "source_path": row["path"],
                "source_field": f"/acquisition/{s['group']}/data", "sha256": st["sha256"],
                **public_stats(st)})
    with open(index_dir / "samples.jsonl", "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    pre = [{"label": r["label"], "asset_id": r["asset_id"], "path": r["path"], "reason": r["reason"]}
           for r in load_segments(recipe_dir) if r["status"] != "keep"]
    summary = {"dataset_id": DATASET_ID, "kept_files": len(records), "not_downloaded": pre,
               "excluded_series_samples": excluded,
               "series": {s["id"]: {"sample_count": sum(1 for r in index_rows if r["series_id"] == s["id"]),
                                    "total_size_bytes": sum(r["sample_size_bytes"] for r in index_rows
                                                            if r["series_id"] == s["id"]),
                                    "value_count": sum(r["value_count"] for r in index_rows
                                                       if r["series_id"] == s["id"])}
                          for s in SERIES}}
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n")
    for sid, v in summary["series"].items():
        print(f"build {sid}: {v['sample_count']} samples, {v['value_count']} values, {v['total_size_bytes']} bytes")
    print(f"build: {len(excluded)} series samples excluded by the value policy, {len(pre)} assets not downloaded")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("discover")
    p.add_argument("--listing", required=True)
    p.add_argument("--version", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("check-metadata")
    p.add_argument("--download-dir", required=True)
    p.add_argument("--recipe-dir", required=True)
    p = sub.add_parser("fetch-list")
    p.add_argument("--recipe-dir", required=True)
    p = sub.add_parser("inventory")
    p.add_argument("--download-dir", required=True)
    p.add_argument("--recipe-dir", required=True)
    p = sub.add_parser("build")
    p.add_argument("--data-root", required=True)
    p.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    return {"discover": cmd_discover, "check-metadata": cmd_check_metadata, "fetch-list": cmd_fetch_list,
            "inventory": cmd_inventory, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
