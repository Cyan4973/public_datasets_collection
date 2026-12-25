#!/usr/bin/env python3
"""DANDI:001752 (Jing & Liu) macaque insula voltage-clamp PSC current: selection, checks and build.

Commands (all offline; download.sh does every network request with curl):

  discover        --listing P --out assets.tsv            pin the deterministic selection (all 84 assets)
  check-metadata  --download-dir D --recipe-dir R         live license/listing vs assets.tsv
  fetch-list      --recipe-dir R                          TSV: label, api url, s3 url, size, sha256
  inventory       --download-dir D --recipe-dir R         decode every file, apply the value policy
  build           --data-root ROOT --recipe-dir R         emit samples, index, ingest stats

The HDF5 reader is the accepted strict standard-library subset reader
``nwb_hdf5.py`` of datasets/dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64,
imported from that recipe (not copied), as the accepted dandi_000217 recipe does.
"""

from __future__ import annotations

import argparse
import array
import bisect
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

DATASET_ID = "dandi_001752_macaque_insula_spontaneous_psc_voltage_clamp_current_f64"
SERIES_ID = "voltage_clamp_membrane_current_f64"
DANDISET = "001752"
VERSION = "0.260825.0222"
LICENSE = ["spdx:CC-BY-4.0"]
ASSET_COUNT = 84
SUBJECT_COUNT = 5
DANDISET_BYTES = 181662688
NAME_PREFIX = "Electrophysiological Dataset of Neuronal Post-Synaptic Currents in the Primate Anterior Insular"

# Value policy (identical intent in verify_psc.py, separate code there).
MIN_VALUES = 60_000
MAX_ABS_A = 1e-7                   # plausibility bound (100 nA); kept values span about -5.5e-10..1.7e-9 A
MIN_DISTINCT = 256
MAX_DISTINCT_SHARE = 0.5           # an ADC lattice repeats levels; off-lattice float traces are ~all-distinct
MAX_TOP_SHARE = 0.5
STEP_MIN, STEP_MAX = 1e-17, 1e-12  # plausible ADC LSB in amperes (probed steps 5.2e-16..3.3e-14 A)
FREQ_GAP_SHARE = 0.01              # the step is the smallest gap held by >= 1% of the distinct-value gaps
GAP_REL_TOL = 1e-6                 # gaps within this relative tolerance count as the same gap
LATTICE_TOL = 1e-3                 # |(x - x0)/step - round(.)| < 1e-3 counts as on-lattice
MIN_LATTICE_SHARE = 0.99           # share of values (count-weighted) that must be on-lattice
MAX_F32_EXACT_SHARE = 0.01
MIN_KEPT = 40                      # 48 lattice-regime files expected (prefix probe of all 84 files)
EDGE_BYTES = 80_000                # 10,000 values: head/tail hashes for near-exact duplicates

PATH_RE = re.compile(r"^sub-(Mfa\d{6})/sub-\1_ses-([A-Za-z0-9-]+)_obj-([0-9a-z]+)_icephys\.nwb$")
DESC_RE = re.compile(r"^intracellular recording of (spontaneous|miniature) ([EI])PSC"
                     r"(?:, holding at ([+-]\d+) ?mV| with TTX)$")
COLUMNS = ["order", "subject", "session", "obj", "label", "recording", "description", "asset_id", "path",
           "size_bytes", "dandi_etag", "sha256", "api_url", "blob_url"]


def die(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    raise SystemExit(1)


# ----------------------------------------------------------------- selection
def listing_results(path: Path) -> list[dict]:
    page = json.loads(path.read_text())
    if page.get("count") != ASSET_COUNT or page.get("next") is not None:
        die(f"{path.name}: count={page.get('count')} next={page.get('next')!r}")
    results = page["results"]
    if len(results) != ASSET_COUNT or len({r["asset_id"] for r in results}) != ASSET_COUNT:
        die(f"listing holds {len(results)} assets")
    return results


def asset_row(r: dict) -> dict:
    m = PATH_RE.match(r["path"])
    if not m:
        die(f"unexpected asset path {r['path']!r}")
    subject, session, obj = m.groups()
    meta = r.get("metadata") or {}
    sessions = [g for g in meta.get("wasGeneratedBy") or [] if g.get("schemaKey") == "Session"]
    if len(sessions) != 1:
        die(f"{r['path']}: {len(sessions)} Session activities")
    desc = sessions[0].get("description", "")
    d = DESC_RE.match(desc)
    if not d:
        die(f"{r['path']}: session description {desc!r}")
    recording = f"{d.group(1)}_{d.group(2).lower()}psc"
    if [p.get("identifier") for p in meta.get("wasAttributedTo") or []] != [subject]:
        die(f"{r['path']}: subject {meta.get('wasAttributedTo')}")
    if [a.get("status") for a in meta.get("access") or []] != ["dandi:OpenAccess"]:
        die(f"{r['path']}: access {meta.get('access')}")
    if meta.get("encodingFormat") != "application/x-nwb" or meta.get("contentSize") != r["size"]:
        die(f"{r['path']}: encoding/contentSize mismatch")
    api_url = f"https://api.dandiarchive.org/api/assets/{r['asset_id']}/download/"
    blob = r.get("blob") or ""
    blob_url = f"https://dandiarchive.s3.amazonaws.com/blobs/{blob[0:3]}/{blob[3:6]}/{blob}"
    urls = meta.get("contentUrl") or []
    if api_url not in urls or blob_url not in urls:
        die(f"{r['path']}: contentUrl {urls} lacks {api_url} / {blob_url}")
    digest = meta.get("digest") or {}
    sha, etag = digest.get("dandi:sha2-256", ""), digest.get("dandi:dandi-etag", "")
    if not re.fullmatch(r"[0-9a-f]{64}", sha) or not re.fullmatch(r"[0-9a-f]{32}-\d+", etag):
        die(f"{r['path']}: digests {digest}")
    return {"subject": subject, "session": session, "obj": obj, "label": f"{subject}_obj-{obj}",
            "recording": recording, "description": desc, "asset_id": r["asset_id"], "path": r["path"],
            "size_bytes": str(r["size"]), "dandi_etag": etag, "sha256": sha, "api_url": api_url,
            "blob_url": blob_url}


def select(results: list[dict]) -> list[dict]:
    """Every asset of the version, in path order. The byte-level value policy (not the
    subject prefix) decides which recordings are kept."""
    rows = sorted((asset_row(r) for r in results), key=lambda x: x["path"])
    labels = [r["label"] for r in rows]
    if len(set(labels)) != len(labels):
        die("duplicate labels in selection")
    for order, row in enumerate(rows, 1):
        row["order"] = str(order)
    return rows


def load_assets(recipe_dir: Path) -> list[dict]:
    with open(recipe_dir / "assets.tsv", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if not rows or list(rows[0].keys()) != COLUMNS:
        die("assets.tsv header mismatch")
    return rows


def cmd_discover(args) -> int:
    rows = select(listing_results(Path(args.listing)))
    with open(args.out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    print(f"selected {len(rows)} files, {sum(int(r['size_bytes']) for r in rows)} bytes")
    return 0


def cmd_check_metadata(args) -> int:
    meta = Path(args.download_dir) / "metadata"
    version = json.loads((meta / "version.json").read_text())
    for key, value in {"identifier": f"DANDI:{DANDISET}", "version": VERSION, "license": LICENSE}.items():
        if version.get(key) != value:
            die(f"version metadata {key}={version.get(key)!r} != {value!r}")
    if [a.get("status") for a in version.get("access") or []] != ["dandi:OpenAccess"]:
        die(f"dandiset access {version.get('access')}")
    s = version.get("assetsSummary") or {}
    if (s.get("numberOfFiles"), s.get("numberOfSubjects"), s.get("numberOfBytes")) != \
            (ASSET_COUNT, SUBJECT_COUNT, DANDISET_BYTES):
        die(f"assetsSummary drifted: {s.get('numberOfFiles')} files, {s.get('numberOfSubjects')} subjects, "
            f"{s.get('numberOfBytes')} bytes")
    if not str(version.get("name", "")).startswith(NAME_PREFIX):
        die(f"dandiset name {version.get('name')!r}")
    live = select(listing_results(meta / "assets.json"))
    pinned = load_assets(Path(args.recipe_dir))
    if live != pinned:
        for a, b in zip(live, pinned):
            if a != b:
                die(f"live selection differs from assets.tsv: live {a} pinned {b}")
        die(f"live selection has {len(live)} rows, assets.tsv {len(pinned)}")
    print(f"check-metadata ok: CC-BY-4.0, OpenAccess, {ASSET_COUNT} assets pinned")
    return 0


def cmd_fetch_list(args) -> int:
    for r in load_assets(Path(args.recipe_dir)):
        print("\t".join([r["label"], r["api_url"], r["blob_url"], r["size_bytes"], r["sha256"]]))
    return 0


# -------------------------------------------------------------------- decode
def same_f64le(dtype: bytes) -> bool:
    dtype = bytes(dtype)
    return dtype[:20] == H.H5T_IEEE_F64LE and not any(dtype[20:])


def scalar_f64(f: H.H5File, address: int) -> tuple[float, dict]:
    info = f.dataset(address)
    if tuple(info["shape"]) != () or not same_f64le(info["datatype"]) or info["layout_class"] != 1:
        raise ValueError("expected a scalar contiguous f64 dataset")
    return struct.unpack("<d", f.read(int(info["contiguous_address"]), 8))[0], info["attributes"]


def read_layout(f: H.H5File) -> dict:
    """Resolve /acquisition/VoltageClampSeries/data; fail hard on anything but the pinned layout."""
    acq = f.group_links(f.resolve("/acquisition"))
    if sorted(acq) != ["VoltageClampSeries"] or acq["VoltageClampSeries"] is None:
        raise ValueError(f"/acquisition members {sorted(acq)}")
    group = acq["VoltageClampSeries"]
    attrs = f.attributes(f.messages(group))
    if attrs.get("neurodata_type") != "VoltageClampSeries" or attrs.get("namespace") != "core":
        raise ValueError(f"series neurodata_type {attrs.get('neurodata_type')!r}")
    links = f.group_links(group)
    if "data" not in links or "starting_time" not in links or links["data"] is None \
            or links["starting_time"] is None:
        raise ValueError(f"VoltageClampSeries members {sorted(links)}")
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
    if da.get("unit") != "amperes" or da.get("conversion") != 1.0 or da.get("offset", 0.0) != 0.0:
        raise ValueError(f"data attributes {da}")
    start, sa = scalar_f64(f, links["starting_time"])
    gain = None
    if links.get("gain") is not None:
        gain = scalar_f64(f, links["gain"])[0]
    return {"rows": shape[0], "data_address": address, "data_bytes": 8 * shape[0],
            "rate_attr": sa.get("rate"), "starting_time_unit": sa.get("unit"), "starting_time": start,
            "resolution_attr": da.get("resolution"), "gain": gain, "members": sorted(links)}


def values_of(raw: bytes) -> array.array:
    values = array.array("d")
    values.frombytes(raw)
    if sys.byteorder != "little":
        values.byteswap()
    return values


def frequent_step(distinct: list[float]) -> float | None:
    """Smallest gap between sorted distinct values held (to 1e-6 relative) by >= 1% of all gaps."""
    gaps = sorted(b - a for a, b in zip(distinct, distinct[1:]))
    if not gaps:
        return None
    need = FREQ_GAP_SHARE * len(gaps)
    i = 0
    while i < len(gaps):
        g = gaps[i]
        hi = bisect.bisect_right(gaps, g * (1 + GAP_REL_TOL))
        lo = bisect.bisect_left(gaps, g * (1 - GAP_REL_TOL))
        if g > 0 and hi - lo >= need:
            return g
        i = max(hi, i + 1)
    return None


def stats(raw: bytes) -> dict:
    values = values_of(raw)
    counts = collections.Counter(values)
    finite = all(math.isfinite(v) for v in counts)
    n = len(values)
    out = {"value_count": n, "distinct_values": len(counts), "finite": finite,
           "sha256": hashlib.sha256(raw).hexdigest(),
           "head_sha256": hashlib.sha256(raw[:EDGE_BYTES]).hexdigest(),
           "tail_sha256": hashlib.sha256(raw[-EDGE_BYTES:]).hexdigest()}
    if not finite or not counts:
        return out
    distinct = sorted(counts)
    top_value, top_count = counts.most_common(1)[0]
    f32 = sum(c for v, c in counts.items() if struct.unpack("<f", struct.pack("<f", v))[0] == v)
    out.update({"min": distinct[0], "max": distinct[-1], "top_value": top_value, "top_count": top_count,
                "float32_exact_values": f32,
                "repeated_consecutive_values": sum(1 for a, b in zip(values, values[1:]) if a == b)})
    step0 = frequent_step(distinct)
    out["step_gap"] = step0
    if step0 is None:
        out.update({"step": None, "lattice_share": 0.0})
        return out
    span = distinct[-1] - distinct[0]
    k_max = round(span / step0)
    step = span / k_max if k_max else step0
    x0 = distinct[0]
    on, err = 0, 0.0
    for v, c in counts.items():
        x = (v - x0) / step
        e = abs(x - round(x))
        if e < LATTICE_TOL:
            on += c
            err = max(err, e)
    out.update({"step": step, "code_span": k_max, "lattice_share": on / n, "lattice_max_err_codes": err})
    return out


def exclusion(layout: dict, st: dict) -> str:
    """Return '' when the recording passes the value policy, else the exclusion reason."""
    n = st["value_count"]
    if n < MIN_VALUES:
        return f"short: {n} values"
    if not st["finite"]:
        return "non-finite values"
    if st["min"] <= -MAX_ABS_A or st["max"] >= MAX_ABS_A:
        return f"range {st['min']}..{st['max']} A outside (-{MAX_ABS_A}, {MAX_ABS_A})"
    if st["distinct_values"] < MIN_DISTINCT:
        return f"degenerate: {st['distinct_values']} distinct values"
    if st["top_count"] > MAX_TOP_SHARE * n:
        return f"degenerate: top value holds {st['top_count']} of {n}"
    if st["distinct_values"] > MAX_DISTINCT_SHARE * n:
        return f"not an ADC lattice: {st['distinct_values']} distinct of {n} values"
    if st["step"] is None:
        return "not an ADC lattice: no frequent smallest gap between distinct values"
    if not STEP_MIN <= st["step"] <= STEP_MAX:
        return f"implausible lattice step {st['step']:.4g} A"
    if st["lattice_share"] < MIN_LATTICE_SHARE:
        return f"off-lattice: only {100 * st['lattice_share']:.2f}% of values on the step {st['step']:.4g} A"
    if st["float32_exact_values"] > MAX_F32_EXACT_SHARE * n:
        return f"{st['float32_exact_values']} float32-exact values (different encoding)"
    return ""


def asset_file(download_dir: Path, row: dict) -> Path:
    return download_dir / "assets" / f"{row['label']}.nwb"


def decode_all(download_dir: Path, recipe_dir: Path, check_sha: bool, on_kept=None) -> list[dict]:
    """Decode every pinned file in order; call on_kept(row, raw) for each kept recording."""
    records = []
    seen: dict[str, str] = {}
    for row in load_assets(recipe_dir):
        path = asset_file(download_dir, row)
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
        records.append({"row": row, "layout": layout, "stats": st, "excluded": reason})
        if not reason and on_kept is not None:
            on_kept(row, raw)
        step = st.get("step")
        print(f"{row['label']}: N={st['value_count']} distinct={st['distinct_values']} "
              f"step={step if step is None else f'{step:.6g}'} lattice={st.get('lattice_share', 0):.4f} "
              f"{'EXCLUDED: ' + reason if reason else 'ok'}")
    kept = [r for r in records if not r["excluded"]]
    if len(kept) < MIN_KEPT:
        die(f"only {len(kept)} recordings pass the policy (< {MIN_KEPT})")
    return records


def cmd_inventory(args) -> int:
    download_dir = Path(args.download_dir)
    records = decode_all(download_dir, Path(args.recipe_dir), check_sha=False)
    out = [{"label": r["row"]["label"], "layout": r["layout"], "stats": r["stats"], "excluded": r["excluded"]}
           for r in records]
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

    def rel_of(row: dict) -> str:
        return f"samples/{DATASET_ID}/{SERIES_ID}/{row['label']}.bin"

    def write_sample(row: dict, raw: bytes) -> None:
        tmp = root / (rel_of(row) + ".tmp")
        tmp.write_bytes(raw)
        tmp.rename(root / rel_of(row))

    records = decode_all(download_dir, Path(args.recipe_dir), check_sha=True, on_kept=write_sample)
    index_rows, summary = [], []
    for rec in records:
        row, layout, st = rec["row"], rec["layout"], rec["stats"]
        summary.append({"label": row["label"], "asset_id": row["asset_id"], "path": row["path"],
                        "recording": row["recording"], "excluded": rec["excluded"],
                        "data_address": layout["data_address"], "rate_attr": layout["rate_attr"],
                        "gain": layout["gain"], **{k: v for k, v in st.items()}})
        if rec["excluded"]:
            continue
        rel = rel_of(row)
        if (root / rel).stat().st_size != layout["data_bytes"]:
            die(f"{rel}: written size mismatch")
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": layout["data_bytes"], "value_count": layout["rows"],
            "subject": row["subject"], "session": row["session"], "obj": row["obj"],
            "recording": row["recording"], "session_description": row["description"],
            "asset_id": row["asset_id"], "source_path": row["path"], "unit": "amperes",
            "rate_attr": layout["rate_attr"], "gain_attr": layout["gain"],
            "min": st["min"], "max": st["max"], "distinct_values": st["distinct_values"],
            "lattice_step_a": st["step"], "lattice_origin_a": st["min"], "code_span": st["code_span"],
            "lattice_share": st["lattice_share"], "top_count": st["top_count"],
            "float32_exact_values": st["float32_exact_values"],
            "repeated_consecutive_values": st["repeated_consecutive_values"], "sha256": st["sha256"],
        })
    with open(index_dir / "samples.jsonl", "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r) + "\n")
    stats_doc = {"dataset_id": DATASET_ID, "files": len(records), "kept": len(index_rows),
                 "excluded": [{"label": s["label"], "reason": s["excluded"]} for s in summary if s["excluded"]],
                 "total_values": sum(r["value_count"] for r in index_rows),
                 "total_bytes": sum(r["sample_size_bytes"] for r in index_rows), "recordings": summary}
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(stats_doc, indent=1) + "\n")
    print(f"build ok: {len(index_rows)} samples, {stats_doc['total_values']} values, "
          f"{stats_doc['total_bytes']} bytes; excluded {len(stats_doc['excluded'])}")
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
