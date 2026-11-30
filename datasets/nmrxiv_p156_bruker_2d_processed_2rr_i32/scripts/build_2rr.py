#!/usr/bin/env python3
"""Build: one raw little-endian int32 sample per selected Bruker pdata/1/2rr.

Re-derives the selection from the local parameter files (does not trust the
download-time list blindly), checks BYTORDP/DTYPP and the submatrix geometry,
decodes the 2rr as int32 and writes it in row-major order (rows = F1,
columns = F2). For every selected file F2 XDIM == SI, so Bruker's submatrix
order already is row-major and the bytes are copied unchanged; no NC_proc
rescaling is applied.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import sys
import zlib
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nmrxiv_zip import (  # noqa: E402
    SERIES_IDS,
    check_processing,
    classify,
    detile,
    geometry,
    load_params,
    read_tsv,
    local_relpath,
    sample_name,
)

DATASET_ID = "nmrxiv_p156_bruker_2d_processed_2rr_i32"
EXPECTED = {
    "cosy_magnitude_2rr_i32": 34,
    "hmbc_magnitude_2rr_i32": 34,
    "hsqc_edited_phase_2rr_i32": 32,
    "noesy_phase_2rr_i32": 20,
}


def decode_le_i32(raw: bytes) -> array.array:
    a = array.array("i")
    assert a.itemsize == 4
    a.frombytes(raw)
    if sys.byteorder == "big":
        a.byteswap()
    return a


def encode_le_i32(a: array.array) -> bytes:
    if sys.byteorder == "big":
        b = array.array("i", a)
        b.byteswap()
        return b.tobytes()
    return a.tobytes()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    dl = root / "downloads" / DATASET_ID
    members = dl / "members"
    samples_root = root / "samples" / DATASET_ID
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = root / "filtered" / DATASET_ID / "build_stats.json"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    all_rows = {r["name"]: r for r in read_tsv(dl / "zip" / "all_members.tsv")}
    chosen = []
    excluded: Counter = Counter()
    for name in sorted(n for n in all_rows if n.endswith("/2rr")):
        p = load_params(members, name)
        series, reason = classify(p["acqus"], p["acqu2s"], p["procs"], p["proc2s"])
        if series is None:
            excluded[reason] += 1
            continue
        geo = geometry(p["procs"], p["proc2s"], all_rows[name]["usize"], name)
        check_processing(series, p["proc2s"], name)
        chosen.append((series, name, geo, p))
    chosen.sort(key=lambda c: (c[0], c[1]))
    download_list = [(r["series"], r["name"]) for r in read_tsv(dl / "zip" / "selected_2rr.tsv")]
    if download_list != [(c[0], c[1]) for c in chosen]:
        raise SystemExit("parameter-derived selection disagrees with the download-time selection")
    counts = Counter(c[0] for c in chosen)
    if dict(counts) != EXPECTED:
        raise SystemExit(f"selected {dict(counts)}, expected {EXPECTED}")

    for series in SERIES_IDS:
        d = samples_root / series
        d.mkdir(parents=True, exist_ok=True)
        for stale in d.glob("*.i32"):
            stale.unlink()
    rows = []
    totals: Counter = Counter()
    names_seen = set()
    for series, name, geo, p in chosen:
        entry = all_rows[name]
        raw = (members / local_relpath(name)).read_bytes()
        if len(raw) != entry["usize"]:
            raise SystemExit(f"{name}: {len(raw)} bytes, CD says {entry['usize']}")
        if zlib.crc32(raw) & 0xFFFFFFFF != entry["crc32"]:
            raise SystemExit(f"{name}: CRC32 mismatch against the central directory")
        values = decode_le_i32(raw)  # BYTORDP=0 checked by geometry()
        n = geo["si_f1"] * geo["si_f2"]
        if len(values) != n:
            raise SystemExit(f"{name}: {len(values)} values != {n}")
        if geo["xdim_f2"] != geo["si_f2"]:
            values = array.array("i", detile(values, geo["si_f2"], geo["si_f1"], geo["xdim_f2"], geo["xdim_f1"]))
        freq = Counter(values)
        distinct = len(freq)
        top_value, top_count = freq.most_common(1)[0]
        vmin, vmax = min(values), max(values)
        if distinct < 1000 or vmin == vmax:
            raise SystemExit(f"{name}: degenerate spectrum ({distinct} distinct values)")
        if top_count > 0.25 * n:
            raise SystemExit(f"{name}: value {top_value} fills {top_count / n:.3f} of the matrix")
        if max(abs(vmin), abs(vmax)) < 1 << 20:
            raise SystemExit(f"{name}: implausibly small int32 spectrum (max |v| < 2^20)")
        big = sum(c for v, c in freq.items() if v >= 65536 or v < -65536)
        payload = encode_le_i32(values)
        sid = sample_name(name)
        if sid in names_seen:
            raise SystemExit(f"duplicate sample id {sid}")
        names_seen.add(sid)
        path = samples_root / series / f"{sid}.i32"
        path.write_bytes(payload)
        totals[series] += len(payload)
        a, a2, pr, pr2 = p["acqus"], p["acqu2s"], p["procs"], p["proc2s"]
        rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": series,
                "sample_id": sid,
                "sample_path": str(path.relative_to(root)),
                "numeric_kind": "int",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(payload),
                "value_count": n,
                "shape": [geo["si_f1"], geo["si_f2"]],
                "layout": "row_major_rows_F1_columns_F2",
                "xdim_f1": geo["xdim_f1"],
                "xdim_f2": geo["xdim_f2"],
                "nc_proc": geo["nc_proc"],
                "scale_note": "physical intensity = value * 2**nc_proc (not applied)",
                "pulprog": a.get("PULPROG", "").strip("<>"),
                "nuc_f2": a.get("NUC1", "").strip("<>"),
                "nuc_f1": (a.get("NUC2", "") if a.get("NUC2", "<off>") != "<off>" else a.get("NUC1", "")).strip("<>"),
                "solvent": a.get("SOLVENT", "").strip("<>"),
                "bf1_mhz": float(a["BF1"]),
                "td_f2": int(a["TD"]),
                "td_f1": int(a2["TD"]),
                "mc2": int(pr2["MC2"]),
                "wdw_f2": int(pr["WDW"]),
                "wdw_f1": int(pr2["WDW"]),
                "min": vmin,
                "max": vmax,
                "distinct_values": distinct,
                "zero_fraction": round(freq.get(0, 0) / n, 6),
                "abs_ge_2p16_fraction": round(big / n, 6),
                "negative_fraction": round(sum(c for v, c in freq.items() if v < 0) / n, 6),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "source_member": name,
                "source_crc32": f"{entry['crc32']:08x}",
            }
        )
        print(f"  {series} {sid} shape={geo['si_f1']}x{geo['si_f2']} NC_proc={geo['nc_proc']} min={vmin} max={vmax} distinct={distinct}")
    digests = [r["sha256"] for r in rows]
    if len(set(digests)) != len(digests):
        raise SystemExit("duplicate sample payloads")
    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "rr_members": len(chosen) + sum(excluded.values()),
        "selected": len(rows),
        "per_series_samples": dict(sorted(counts.items())),
        "per_series_bytes": dict(sorted(totals.items())),
        "excluded_by_rule": dict(sorted(excluded.items())),
        "total_size_bytes": sum(totals.values()),
        "total_values": sum(r["value_count"] for r in rows),
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(stats, sort_keys=True))


if __name__ == "__main__":
    main()
