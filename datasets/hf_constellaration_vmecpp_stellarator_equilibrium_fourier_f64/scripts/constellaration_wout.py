"""Build / verify ConStellaration vmecpp_wout Fourier-spectrum samples.

Each pinned parquet part holds one row group with columns
(plasma_config_id, id, json); every json cell is one VMEC++ "WOut" equilibrium.
For every accepted equilibrium and every selected 2-D field, one sample file
holds the complete [radial_surface][fourier_mode] matrix as row-major
little-endian IEEE-754 float64.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import struct
import sys
import time
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import minipq  # noqa: E402

DATASET_ID = "hf_constellaration_vmecpp_stellarator_equilibrium_fourier_f64"

# Homogeneity gate: one VMEC++ resolution, stellarator-symmetric, converged.
EXPECT = {"ns": 99, "mpol": 10, "ntor": 10, "mnmax": 200, "mnmax_nyq": 338}
EXPECT_VERSION = "8.52"

# field -> (series_id, expected rows, expected cols, radial grid)
FIELDS = {
    "rmnc": ("vmecpp_wout_rmnc_f64", 99, 200, "full"),
    "zmns": ("vmecpp_wout_zmns_f64", 99, 200, "full"),
    "lmns_full": ("vmecpp_wout_lmns_full_f64", 99, 200, "full"),
    "bmnc": ("vmecpp_wout_bmnc_f64", 98, 338, "half"),
    "gmnc": ("vmecpp_wout_gmnc_f64", 98, 338, "half"),
    "bsupumnc": ("vmecpp_wout_bsupumnc_f64", 98, 338, "half"),
    "bsupvmnc": ("vmecpp_wout_bsupvmnc_f64", 98, 338, "half"),
}
MAX_ZERO_FRACTION = 0.10  # exact zeros (e.g. axis m>0 modes) must stay a small minority


def read_parts(path):
    parts = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            name, size, sha, rows = line.rstrip("\n").split("\t")
            parts.append({"name": name, "size": int(size), "sha256": sha, "num_rows": int(rows)})
    return parts


def iter_part_rows(path, part, stats):
    """Yield (row_index, plasma_config_id, wout_id, json_bytes_or_None) for one part."""
    size = os.path.getsize(path)
    if size != part["size"]:
        raise SystemExit(f"{part['name']}: size {size} != pinned {part['size']}")
    with open(path, "rb") as fh:
        head = fh.read(4)
        if head != minipq.MAGIC:
            raise SystemExit(f"{part['name']}: missing leading PAR1 magic")
        fh.seek(max(0, size - (1 << 20)))
        tail = fh.read()
        meta, _ = minipq.read_footer(tail, size)
        info = minipq.describe(meta)
        names = [(l["name"], l["type"]) for l in info["leaves"]]
        if names != [("plasma_config_id", 6), ("id", 6), ("json", 6)]:
            raise SystemExit(f"{part['name']}: unexpected schema {names}")
        if info["num_rows"] != part["num_rows"] or len(info["row_groups"]) != 1:
            raise SystemExit(f"{part['name']}: footer rows {info['num_rows']} / groups {len(info['row_groups'])}")
        cols = info["row_groups"][0]["columns"]
        maxdef = [1 if l["repetition"] == 1 else 0 for l in info["leaves"]]
        pcid = list(minipq.iter_byte_array_column(fh, cols[0], maxdef[0]))
        wid = list(minipq.iter_byte_array_column(fh, cols[1], maxdef[1]))
        page_stats = {}
        n = 0
        for i, js in enumerate(minipq.iter_byte_array_column(fh, cols[2], maxdef[2], page_stats)):
            n += 1
            p = pcid[i].decode() if pcid[i] is not None else None
            w = wid[i].decode() if wid[i] is not None else None
            yield i, p, w, js
        if not (n == len(pcid) == len(wid) == info["num_rows"]):
            raise SystemExit(f"{part['name']}: decoded rows {n}/{len(pcid)}/{len(wid)} != footer {info['num_rows']}")
        stats["page_types"] = {str(k): v for k, v in page_stats.get("page_types", {}).items()}
        stats["footer_num_rows"] = info["num_rows"]
        stats["created_by"] = info["created_by"]


def check_equilibrium(doc):
    """Return (reason or None, {field: flat list of floats})."""
    if not isinstance(doc, dict):
        return "json_not_object", None
    if doc.get("version") != EXPECT_VERSION:
        return f"version_{doc.get('version')}", None
    for k, v in EXPECT.items():
        if doc.get(k) != v:
            return f"{k}_{doc.get(k)}", None
    if doc.get("lasym") is not False:
        return "lasym", None
    if doc.get("ier_flag") != 0:
        return f"ier_flag_{doc.get('ier_flag')}", None
    out = {}
    for field, (_, nr, nc, _) in FIELDS.items():
        mat = doc.get(field)
        if not isinstance(mat, list) or len(mat) != nr:
            return f"{field}_rows", None
        flat = []
        for r in mat:
            if not isinstance(r, list) or len(r) != nc:
                return f"{field}_cols", None
            flat.extend(r)
        try:
            flat = [float(x) for x in flat]
        except (TypeError, ValueError):
            return f"{field}_nonnumeric", None
        if not all(math.isfinite(x) for x in flat):
            return f"{field}_nonfinite", None
        out[field] = flat
    return None, out


def pack_le_f64(values):
    arr = array("d", values)
    if sys.byteorder != "little":
        arr.byteswap()
    return arr.tobytes()


def degenerate_reason(flat):
    if min(flat) == max(flat):
        return "constant"
    zeros = sum(1 for x in flat if x == 0.0)
    if zeros / len(flat) > MAX_ZERO_FRACTION:
        return f"zero_fraction_{zeros / len(flat):.3f}"
    return None


def extract(args):
    """Yield (part, row, pcid, wid, doc_scalars, {field: flat}) for accepted rows; fill stats."""
    parts = read_parts(args.parts)
    stats = {"parts": [], "dropped": {}, "accepted": 0, "rows_total": 0}
    seen = set()
    seen_content = set()
    for part in parts:
        path = os.path.join(args.downloads, part["name"])
        pstats = {"name": part["name"], "accepted": 0, "dropped": 0}
        t0 = time.time()
        for i, pcid, wid, js in iter_part_rows(path, part, pstats):
            stats["rows_total"] += 1
            reason = None
            if js is None:
                reason = "null_json"
            elif not wid:
                reason = "null_id"
            elif wid in seen:
                reason = "duplicate_id"
            fields = None
            doc = None
            if reason is None:
                try:
                    doc = json.loads(js)
                except ValueError:
                    reason = "json_error"
            if reason is None:
                reason, fields = check_equilibrium(doc)
            if reason is None:
                for f, flat in fields.items():
                    r = degenerate_reason(flat)
                    if r:
                        reason = f"{f}_{r}"
                        break
            if reason is None:
                digest = hashlib.sha256(pack_le_f64(fields["rmnc"]) + pack_le_f64(fields["bmnc"])).hexdigest()
                if digest in seen_content:
                    reason = "duplicate_content"
                else:
                    seen_content.add(digest)
            if reason is not None:
                stats["dropped"][reason] = stats["dropped"].get(reason, 0) + 1
                pstats["dropped"] += 1
                continue
            seen.add(wid)
            stats["accepted"] += 1
            pstats["accepted"] += 1
            scal = {k: doc[k] for k in ("nfp", "ns", "mpol", "ntor", "mnmax", "mnmax_nyq")}
            scal["aspect"] = doc.get("aspect")
            yield part, i, pcid, wid, scal, fields
        pstats["seconds"] = round(time.time() - t0, 1)
        stats["parts"].append(pstats)
        print(f"part {part['name']}: accepted={pstats['accepted']} dropped={pstats['dropped']} "
              f"pages={pstats.get('page_types')} seconds={pstats['seconds']}", flush=True)
    args._stats = stats


def sample_rel(field, part, row, wid):
    sid = FIELDS[field][0]
    stem = part["name"].replace(".parquet", "").replace(".", "_")
    return f"samples/{DATASET_ID}/{sid}/{stem}_r{row:03d}_{wid}.bin"


def index_row(field, rel, part, row, pcid, wid, scal, payload, flat):
    sid, nr, nc, grid = FIELDS[field]
    return {
        "dataset_id": DATASET_ID,
        "series_id": sid,
        "sample_path": rel,
        "numeric_kind": "float",
        "bit_width": 64,
        "float_format": "ieee754",
        "endianness": "little",
        "element_size_bytes": 8,
        "sample_size_bytes": len(payload),
        "value_count": len(flat),
        "shape": [nr, nc],
        "axes": ["radial_surface_" + grid + "_mesh", "fourier_mode_" + ("nyquist" if nc == 338 else "mn")],
        "source_field": field,
        "source_part": part["name"],
        "source_row": row,
        "vmecpp_wout_id": wid,
        "plasma_config_id": pcid,
        "nfp": scal["nfp"],
        "ns": scal["ns"],
        "mpol": scal["mpol"],
        "ntor": scal["ntor"],
        "min": min(flat),
        "max": max(flat),
        "sha256": hashlib.sha256(payload).hexdigest(),
    }


def cmd_build(args):
    root = args.data_root
    rows = []
    for field in FIELDS:
        d = os.path.join(root, "samples", DATASET_ID, FIELDS[field][0])
        os.makedirs(d, exist_ok=True)
        for name in os.listdir(d):
            if name.endswith(".bin"):
                os.remove(os.path.join(d, name))
    for part, i, pcid, wid, scal, fields in extract(args):
        for field, flat in fields.items():
            payload = pack_le_f64(flat)
            rel = sample_rel(field, part, i, wid)
            tmp = os.path.join(root, rel + ".tmp")
            with open(tmp, "wb") as fh:
                fh.write(payload)
            os.replace(tmp, os.path.join(root, rel))
            rows.append(index_row(field, rel, part, i, pcid, wid, scal, payload, flat))
    stats = args._stats
    if stats["accepted"] == 0:
        raise SystemExit("no equilibria accepted")
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    rows.sort(key=lambda r: (r["series_id"], r["sample_path"]))
    with open(args.index + ".tmp", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(args.index + ".tmp", args.index)
    per = {}
    for r in rows:
        s = per.setdefault(r["series_id"], {"sample_count": 0, "total_size_bytes": 0, "value_count": 0})
        s["sample_count"] += 1
        s["total_size_bytes"] += r["sample_size_bytes"]
        s["value_count"] += r["value_count"]
    stats["series"] = per
    stats["nfp_histogram"] = {}
    for r in rows:
        if r["series_id"] == FIELDS["rmnc"][0]:
            k = str(r["nfp"])
            stats["nfp_histogram"][k] = stats["nfp_histogram"].get(k, 0) + 1
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    with open(args.stats, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=2, sort_keys=True)
    print(json.dumps({k: stats[k] for k in ("accepted", "rows_total", "dropped", "series", "nfp_histogram")}, sort_keys=True))


def load_manifest_series(path):
    import tomllib

    with open(path, "rb") as fh:
        man = tomllib.load(fh)
    return {s["id"]: s for s in man["series"]}


def cmd_verify(args):
    root = args.data_root
    with open(args.index, encoding="utf-8") as fh:
        index = [json.loads(l) for l in fh if l.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        raise SystemExit("duplicate sample_path in index")
    # 1. no stray files
    on_disk = set()
    for field in FIELDS:
        d = os.path.join(root, "samples", DATASET_ID, FIELDS[field][0])
        for name in os.listdir(d):
            on_disk.add(f"samples/{DATASET_ID}/{FIELDS[field][0]}/{name}")
    if on_disk != set(by_path):
        raise SystemExit(f"sample files and index disagree: extra={sorted(on_disk - set(by_path))[:3]} "
                         f"missing={sorted(set(by_path) - on_disk)[:3]}")
    # 2. independent re-derivation from the parquet parts
    checked = 0
    expected_paths = set()
    for part, i, pcid, wid, scal, fields in extract(args):
        for field, flat in fields.items():
            rel = sample_rel(field, part, i, wid)
            expected_paths.add(rel)
            rec = by_path.get(rel)
            if rec is None:
                raise SystemExit(f"missing index row for {rel}")
            with open(os.path.join(root, rel), "rb") as fh:
                payload = fh.read()
            n = len(payload) // 8
            if len(payload) != 8 * len(flat) or rec["sample_size_bytes"] != len(payload) or rec["value_count"] != n:
                raise SystemExit(f"size mismatch {rel}")
            stored = struct.unpack(f"<{n}d", payload)
            if any(a != b for a, b in zip(stored, flat)):
                raise SystemExit(f"value mismatch {rel}")
            if any(not math.isfinite(x) for x in stored):
                raise SystemExit(f"non-finite value in {rel}")
            if degenerate_reason(stored):
                raise SystemExit(f"degenerate sample {rel}: {degenerate_reason(stored)}")
            if rec["min"] != min(stored) or rec["max"] != max(stored):
                raise SystemExit(f"min/max mismatch {rel}")
            if rec["sha256"] != hashlib.sha256(payload).hexdigest():
                raise SystemExit(f"sha256 mismatch {rel}")
            for k, v in (("dataset_id", DATASET_ID), ("series_id", FIELDS[field][0]), ("numeric_kind", "float"),
                         ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8),
                         ("float_format", "ieee754"), ("vmecpp_wout_id", wid), ("source_part", part["name"]),
                         ("source_row", i), ("nfp", scal["nfp"])):
                if rec.get(k) != v:
                    raise SystemExit(f"index field {k} mismatch for {rel}: {rec.get(k)!r} != {v!r}")
            checked += 1
    if expected_paths != set(by_path):
        raise SystemExit("index contains samples not re-derived from the parts")
    # 3. manifest agreement
    man = load_manifest_series(args.manifest)
    per = {}
    for r in index:
        s = per.setdefault(r["series_id"], [0, 0])
        s[0] += 1
        s[1] += r["sample_size_bytes"]
    if set(per) != set(man) or set(per) != {v[0] for v in FIELDS.values()}:
        raise SystemExit(f"series set mismatch: index={sorted(per)} manifest={sorted(man)}")
    for sid, (cnt, tot) in per.items():
        if man[sid]["sample_count"] != cnt or man[sid]["total_size_bytes"] != tot:
            raise SystemExit(f"manifest mismatch for {sid}: manifest=({man[sid]['sample_count']},"
                             f"{man[sid]['total_size_bytes']}) realized=({cnt},{tot})")
    # 4. cross-equilibrium diversity: no two equilibria share an identical rmnc sample
    rm = [r["sha256"] for r in index if r["series_id"] == FIELDS["rmnc"][0]]
    if len(set(rm)) != len(rm):
        raise SystemExit("duplicate rmnc samples across equilibria")
    nfps = {r["nfp"] for r in index}
    print(json.dumps({"verified_samples": checked, "series": {k: {"sample_count": v[0], "total_size_bytes": v[1]}
                      for k, v in sorted(per.items())}, "nfp_values": sorted(nfps),
                      "dropped": args._stats["dropped"]}, sort_keys=True))
    print("verify ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["build", "verify"])
    ap.add_argument("--parts", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--stats", required=True)
    ap.add_argument("--manifest")
    args = ap.parse_args()
    if args.command == "build":
        cmd_build(args)
    else:
        cmd_verify(args)


if __name__ == "__main__":
    main()
