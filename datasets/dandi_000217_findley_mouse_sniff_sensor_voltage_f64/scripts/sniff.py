#!/usr/bin/env python3
"""DANDI:000217 (Findley et al. 2021) nasal-thermistor sniff voltage: selection, checks and build.

Commands (all offline; download.sh does every network request with curl):

  discover        --listing P1 P2 --out sessions.tsv     pin the deterministic selection
  check-metadata  --download-dir D --recipe-dir R         live license/listing vs sessions.tsv
  fetch-list      --recipe-dir R                          TSV: label, blob url, size, sha256
  inventory       --download-dir D --recipe-dir R         decode every file, apply the policy
  build           --data-root ROOT --recipe-dir R         emit samples, index, ingest stats

The HDF5 reader is the accepted strict standard-library subset reader
``nwb_hdf5.py`` of datasets/dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64,
imported from that recipe (not copied).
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

DATASET_ID = "dandi_000217_findley_mouse_sniff_sensor_voltage_f64"
SERIES_ID = "sniff_thermistor_voltage_f64"
DANDISET = "000217"
VERSION = "0.220125.2004"
LICENSE = ["spdx:CC0-1.0"]
ASSET_COUNT = 1121
SUBJECT_COUNT = 25
DANDISET_BYTES = 2152038728
BIG_MIN_BYTES = 1_000_000          # session files are 15.6-18.1 MB; trial-table files are <= 0.2 MB
BIG_POPULATION = 122               # session files > 1 MB in the pinned version (11 mice); all are fetched
MAX_ABS_V = 10.0                   # plausibility bound for the DAQ input (the amplifier rails are -1.398 / +3.554 V)

# Affine ADC lattice shared by every session: v = (k + PHASE) * STEP volts, integer code k.
STEP = 0.0006362598384555
PHASE = 0.9741124168
LATTICE_TOL_CODES = 1e-6
RATE_ATTR = 0.00125                # NWB 'rate' attribute: actually the sample interval in s (800 Hz)

MIN_VALUES = 100_000
MIN_DISTINCT = 64
MAX_TOP_SHARE = 0.5
MAX_F32_EXACT_SHARE = 0.01
# Amplifier rail saturation: the sniff amplifier clips at codes -2198 (-1.39788 V) and 5585
# (+3.55413 V); rail noise spreads over ~7 codes, so the top-value test cannot see it.
RAIL_CODES = (-2198, 5585)
RAIL_HALF_WIDTH = 8                # |k - rail| <= 8 codes counts as "at the rail"
MAX_RAIL_PERCENT = 5               # a session with more than 5% of its values at a rail is excluded whole
MIN_KEPT = 25                      # 27 distinct sniff arrays expected among the 122 files
EDGE_BYTES = 80_000                # 10,000 values: head/tail hashes for near-exact duplicates

PATH_RE = re.compile(r"^sub-Mouse (\d{4})/sub-Mouse \1_ses-Session (\d{2})(?:_obj-([0-9a-z]+))?\.nwb$")
DESC_RE = re.compile(r"^Experiment type: ([^,]+), Mouse (\d{4}), Session (\d{2})$")
COLUMNS = ["order", "mouse", "session", "obj", "label", "experiment_type", "asset_id", "path", "size_bytes",
           "dandi_etag", "sha256", "blob_url"]


def die(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    raise SystemExit(1)


# ----------------------------------------------------------------- selection
def listing_results(paths: list[Path]) -> list[dict]:
    results: list[dict] = []
    for number, path in enumerate(paths):
        page = json.loads(path.read_text())
        # DANDI reports the total only on the first page (count is null on later pages).
        if page.get("count") != ASSET_COUNT and not (number > 0 and page.get("count") is None):
            die(f"{path.name}: asset count {page.get('count')} != {ASSET_COUNT}")
        last = number == len(paths) - 1
        if last != (page.get("next") is None):
            die(f"{path.name}: unexpected pagination next={page.get('next')!r}")
        results += page["results"]
    if len(results) != ASSET_COUNT or len({r["asset_id"] for r in results}) != ASSET_COUNT:
        die(f"listing holds {len(results)} assets / {len({r['asset_id'] for r in results})} unique")
    return results


def session_row(r: dict) -> dict:
    m = PATH_RE.match(r["path"])
    if not m:
        die(f"unexpected session file path {r['path']!r}")
    mouse, session, obj = m.group(1), m.group(2), m.group(3) or ""
    meta = r.get("metadata") or {}
    digest = meta.get("digest") or {}
    gen = meta.get("wasGeneratedBy") or [{}]
    d = DESC_RE.match(gen[0].get("description", ""))
    if not d or d.group(2) != mouse or d.group(3) != session:
        die(f"{r['path']}: session description {gen[0].get('description')!r}")
    subject = [p.get("identifier") for p in meta.get("wasAttributedTo") or []]
    if subject != [f"Mouse {mouse}"]:
        die(f"{r['path']}: subject {subject}")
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
    label = f"mouse{mouse}_ses{session}" + (f"_obj-{obj}" if obj else "")
    return {"mouse": mouse, "session": session, "obj": obj, "label": label, "experiment_type": d.group(1),
            "asset_id": r["asset_id"], "path": r["path"], "size_bytes": str(r["size"]), "dandi_etag": etag,
            "sha256": sha, "blob_url": blob_url}


def select(results: list[dict]) -> list[dict]:
    """Every session file (> 1 MB), in (mouse, session number, path) order.

    The 122 files carry only 27 distinct sniff arrays (consecutive sessions of a mouse
    often repeat the same array byte for byte), so all of them are fetched and the
    build keeps the first file of each distinct array."""
    big = [r for r in results if r["size"] > BIG_MIN_BYTES]
    if len(big) != BIG_POPULATION:
        die(f"{len(big)} session files > {BIG_MIN_BYTES} bytes, expected {BIG_POPULATION}")
    by_mouse: dict[str, list[dict]] = collections.defaultdict(list)
    for r in big:
        row = session_row(r)
        by_mouse[row["mouse"]].append(row)
    chosen: list[dict] = []
    for mouse in sorted(by_mouse):
        chosen += sorted(by_mouse[mouse], key=lambda x: (int(x["session"]), x["path"]))
    labels = [r["label"] for r in chosen]
    if len(set(labels)) != len(labels):
        die("duplicate session labels in selection")
    for order, row in enumerate(chosen, 1):
        row["order"] = str(order)
    return chosen


def load_sessions(recipe_dir: Path) -> list[dict]:
    with open(recipe_dir / "sessions.tsv", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if not rows or list(rows[0].keys()) != COLUMNS:
        die("sessions.tsv header mismatch")
    return rows


def cmd_discover(args) -> int:
    rows = select(listing_results([Path(p) for p in args.listing]))
    with open(args.out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    total = sum(int(r["size_bytes"]) for r in rows)
    print(f"selected {len(rows)} files from {len({r['mouse'] for r in rows})} mice, {total} bytes")
    return 0


def cmd_check_metadata(args) -> int:
    meta = Path(args.download_dir) / "metadata"
    version = json.loads((meta / "version.json").read_text())
    want = {"identifier": f"DANDI:{DANDISET}", "version": VERSION, "license": LICENSE}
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
    if not str(version.get("name", "")).startswith("Sniff-synchronized, gradient-guided olfactory search"):
        die(f"dandiset name {version.get('name')!r}")
    pages = sorted(meta.glob("assets_page*.json"))
    live = select(listing_results(pages))
    pinned = load_sessions(Path(args.recipe_dir))
    if live != pinned:
        for a, b in zip(live, pinned):
            if a != b:
                die(f"live selection differs from sessions.tsv: live {a} pinned {b}")
        die(f"live selection has {len(live)} rows, sessions.tsv {len(pinned)}")
    print(f"check-metadata ok: CC0-1.0, OpenAccess, {ASSET_COUNT} assets, {len(pinned)} pinned session files")
    return 0


def cmd_fetch_list(args) -> int:
    for r in load_sessions(Path(args.recipe_dir)):
        print("\t".join([r["label"], r["blob_url"], r["size_bytes"], r["sha256"]]))
    return 0


# -------------------------------------------------------------------- decode
def same_f64le(dtype: bytes) -> bool:
    dtype = bytes(dtype)
    return dtype[:20] == H.H5T_IEEE_F64LE and not any(dtype[20:])


def read_layout(f: H.H5File) -> dict:
    """Resolve /acquisition/sniff_signal; fail hard on anything but the pinned layout."""
    acq = f.group_links(f.resolve("/acquisition"))
    if sorted(acq) != ["sniff_signal"] or acq["sniff_signal"] is None:
        raise ValueError(f"/acquisition members {sorted(acq)}")
    group = acq["sniff_signal"]
    attrs = f.attributes(f.messages(group))
    if attrs.get("neurodata_type") != "TimeSeries" or attrs.get("namespace") != "core":
        raise ValueError(f"sniff_signal neurodata_type {attrs.get('neurodata_type')!r}")
    links = f.group_links(group)
    if sorted(links) != ["data", "starting_time"] or None in links.values():
        raise ValueError(f"sniff_signal members {sorted(links)}")
    data = f.dataset(links["data"])
    shape = tuple(data["shape"])
    if len(shape) != 1 or shape[0] <= 0:
        raise ValueError(f"data shape {shape}")
    if not same_f64le(data["datatype"]):
        raise ValueError(f"data datatype {bytes(data['datatype']).hex()} is not H5T_IEEE_F64LE")
    if data["layout_class"] != 1 or data["filters"]:
        raise ValueError("data is not contiguous and unfiltered")
    if int(data["contiguous_size"]) != 8 * shape[0]:
        raise ValueError("data contiguous size != 8 x N")
    address = int(data["contiguous_address"])
    if address + 8 * shape[0] > f.size:
        raise ValueError("data span runs past end of file")
    da = data["attributes"]
    if da.get("unit") != "V" or da.get("conversion") != 1.0 or da.get("resolution") != -1.0:
        raise ValueError(f"data attributes {da}")
    if "offset" in da and da["offset"] != 0.0:
        raise ValueError(f"data offset {da['offset']}")
    st = f.dataset(links["starting_time"])
    if tuple(st["shape"]) != () or not same_f64le(st["datatype"]) or st["layout_class"] != 1:
        raise ValueError("starting_time is not a scalar contiguous f64")
    start = struct.unpack("<d", f.read(int(st["contiguous_address"]), 8))[0]
    sa = st["attributes"]
    return {"rows": shape[0], "data_address": address, "data_bytes": 8 * shape[0],
            "rate_attr": sa.get("rate"), "starting_time_unit": sa.get("unit"), "starting_time": start}


def values_of(raw: bytes) -> array.array:
    values = array.array("d")
    values.frombytes(raw)
    if sys.byteorder != "little":
        values.byteswap()
    return values


def stats(raw: bytes) -> dict:
    values = values_of(raw)
    counts = collections.Counter(values)
    finite = all(math.isfinite(v) for v in counts)
    out = {"value_count": len(values), "distinct_values": len(counts), "finite": finite,
           "sha256": hashlib.sha256(raw).hexdigest(),
           "head_sha256": hashlib.sha256(raw[:EDGE_BYTES]).hexdigest(),
           "tail_sha256": hashlib.sha256(raw[-EDGE_BYTES:]).hexdigest()}
    if not finite or not counts:
        return out
    top_value, top_count = counts.most_common(1)[0]
    err, codes = 0.0, []
    for v in counts:
        x = v / STEP - PHASE
        k = round(x)
        err = max(err, abs(x - k))
        codes.append(k)
    f32 = sum(c for v, c in counts.items() if struct.unpack("<f", struct.pack("<f", v))[0] == v)
    rail = sum(c for k, c in zip(codes, counts.values())
               if any(abs(k - r) <= RAIL_HALF_WIDTH for r in RAIL_CODES))
    out.update({"min": min(counts), "max": max(counts), "top_value": top_value, "top_count": top_count,
                "lattice_err_codes": err, "code_min": min(codes), "code_max": max(codes),
                "float32_exact_values": f32, "rail_count": rail, "rail_share": rail / len(values),
                "repeated_consecutive_values": sum(1 for a, b in zip(values, values[1:]) if a == b)})
    return out


def exclusion(layout: dict, st: dict) -> str:
    """Return '' when the session passes the value policy, else the exclusion reason."""
    if layout["rate_attr"] != RATE_ATTR or layout["starting_time_unit"] != "seconds":
        return f"rate_attr={layout['rate_attr']!r} unit={layout['starting_time_unit']!r}"
    if st["value_count"] < MIN_VALUES:
        return f"short: {st['value_count']} values"
    if not st["finite"]:
        return "non-finite values"
    if st["lattice_err_codes"] > LATTICE_TOL_CODES:
        return f"off the common ADC lattice (max error {st['lattice_err_codes']:.3g} codes)"
    if st["min"] <= -MAX_ABS_V or st["max"] >= MAX_ABS_V:
        return f"range {st['min']}..{st['max']} V outside (-{MAX_ABS_V}, {MAX_ABS_V})"
    if st["distinct_values"] < MIN_DISTINCT:
        return f"degenerate: {st['distinct_values']} distinct values"
    if st["top_count"] > MAX_TOP_SHARE * st["value_count"]:
        return f"degenerate: top value holds {st['top_count']} of {st['value_count']}"
    if st["float32_exact_values"] > MAX_F32_EXACT_SHARE * st["value_count"]:
        return f"{st['float32_exact_values']} float32-exact values (different encoding)"
    if 100 * st["rail_count"] > MAX_RAIL_PERCENT * st["value_count"]:  # exact integer test
        return (f"amplifier rail saturation: {100 * st['rail_share']:.1f}% of values within "
                f"{RAIL_HALF_WIDTH} codes of the rails {RAIL_CODES}")
    return ""


def session_file(download_dir: Path, row: dict) -> Path:
    return download_dir / "sessions" / f"{row['label']}.nwb"


def decode_all(download_dir: Path, recipe_dir: Path, check_sha: bool, on_kept=None) -> list[dict]:
    """Decode every pinned file in order; call on_kept(row, raw) for each kept session (spans not retained).

    A file whose whole sniff array is byte-identical to an earlier file's is a copy: it is
    excluded without re-running the policy and listed under the first carrier's 'copies'."""
    records = []
    seen: dict[str, str] = {}
    first_of: dict[str, dict] = {}
    for row in load_sessions(recipe_dir):
        path = session_file(download_dir, row)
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
        raw = payload[layout["data_address"]: layout["data_address"] + layout["data_bytes"]]
        digest = hashlib.sha256(raw).hexdigest()
        if digest in first_of:
            first = first_of[digest]
            first["copies"].append(row)
            records.append({"row": row, "layout": layout, "copies": [],
                            "stats": {"value_count": layout["rows"], "sha256": digest},
                            "excluded": f"identical sniff array to {first['row']['label']}"})
            print(f"{row['label']}: N={layout['rows']} EXCLUDED: identical sniff array to {first['row']['label']}")
            continue
        st = stats(raw)
        reason = exclusion(layout, st)
        if not reason:
            for key in ("sha256", "head_sha256", "tail_sha256"):
                if st[key] in seen:
                    reason = f"near-duplicate of {seen[st[key]]} ({key})"
                    break
        if not reason:
            for key in ("sha256", "head_sha256", "tail_sha256"):
                seen[st[key]] = row["label"]
        rec = {"row": row, "layout": layout, "stats": st, "excluded": reason, "copies": []}
        first_of[digest] = rec
        records.append(rec)
        if not reason and on_kept is not None:
            on_kept(row, raw)
        print(f"{row['label']}: N={st['value_count']} distinct={st['distinct_values']} "
              f"range={st.get('min')}..{st.get('max')} {'EXCLUDED: ' + reason if reason else 'ok'}")
    kept = [r for r in records if not r["excluded"]]
    if len(kept) < MIN_KEPT:
        die(f"only {len(kept)} sessions pass the policy (< {MIN_KEPT})")
    return records


def cmd_inventory(args) -> int:
    download_dir = Path(args.download_dir)
    records = decode_all(download_dir, Path(args.recipe_dir), check_sha=False)
    out = [{"label": r["row"]["label"], "layout": r["layout"], "stats": r["stats"], "excluded": r["excluded"],
            "copies": [c["label"] for c in r["copies"]]} for r in records]
    (download_dir / "inventory.json").write_text(json.dumps(out, indent=1) + "\n")
    kept = [r for r in records if not r["excluded"]]
    print(f"inventory ok: {len(kept)} kept / {len(records)} files, "
          f"{sum(r['layout']['data_bytes'] for r in kept)} primary bytes")
    return 0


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

    def write_sample(row: dict, raw: bytes) -> None:
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{row['label']}.bin"
        tmp = root / (rel + ".tmp")
        tmp.write_bytes(raw)
        tmp.rename(root / rel)

    records = decode_all(download_dir, Path(args.recipe_dir), check_sha=True, on_kept=write_sample)
    index_rows, summary = [], []
    for rec in records:
        row, layout, st = rec["row"], rec["layout"], rec["stats"]
        summary.append({"label": row["label"], "asset_id": row["asset_id"], "path": row["path"],
                        "experiment_type": row["experiment_type"], "excluded": rec["excluded"],
                        "data_address": layout["data_address"], "rate_attr": layout["rate_attr"],
                        "copies": [c["label"] for c in rec["copies"]],
                        **{k: v for k, v in st.items()}})
        if rec["excluded"]:
            continue
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{row['label']}.bin"
        if (root / rel).stat().st_size != layout["data_bytes"]:
            die(f"{rel}: written size mismatch")
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": layout["data_bytes"], "value_count": layout["rows"],
            "mouse": row["mouse"], "session": row["session"], "obj": row["obj"],
            "experiment_type": row["experiment_type"], "asset_id": row["asset_id"], "source_path": row["path"],
            "sample_interval_s": layout["rate_attr"], "starting_time_s": layout["starting_time"],
            "min": st["min"], "max": st["max"], "distinct_values": st["distinct_values"],
            "code_min": st["code_min"], "code_max": st["code_max"], "top_count": st["top_count"],
            "float32_exact_values": st["float32_exact_values"], "rail_share": st["rail_share"],
            "repeated_consecutive_values": st["repeated_consecutive_values"], "sha256": st["sha256"],
            "identical_copies": [c["label"] for c in rec["copies"]],
            "identical_copy_asset_ids": [c["asset_id"] for c in rec["copies"]],
        })
    with open(index_dir / "samples.jsonl", "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r) + "\n")
    stats_doc = {"dataset_id": DATASET_ID, "files": len(records), "kept": len(index_rows),
                 "excluded": [{"label": s["label"], "reason": s["excluded"]} for s in summary if s["excluded"]],
                 "identical_copy_files": sum(1 for s in summary if s["excluded"].startswith("identical sniff array")),
                 "total_values": sum(r["value_count"] for r in index_rows),
                 "total_bytes": sum(r["sample_size_bytes"] for r in index_rows), "sessions": summary}
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(stats_doc, indent=1) + "\n")
    print(f"build ok: {len(index_rows)} samples, {stats_doc['total_values']} values, "
          f"{stats_doc['total_bytes']} bytes; excluded {len(stats_doc['excluded'])}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("discover")
    s.add_argument("--listing", nargs="+", required=True)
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
