#!/usr/bin/env python3
"""Build one little-endian uint16 sample per pinned core: the core's
12 s / 10 kV / 1200 uA / F1 Avaatech XRF run, spectra (2048 channels each)
in down-core (section, depth) order, row-major spectrum x channel.

Usage: xrf_build.py selftest | build <DATA_ROOT> <RECIPE_DIR>
"""
from __future__ import annotations

import array
import csv
import hashlib
import json
import os
import shutil
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import xrfzip  # noqa: E402

DATASET_ID = "pangaea_awi_avaatech_xrf_core_scanner_10kv_spectra_u16"
SERIES_ID = "xrf10kv_channel_counts_u16"


def read_cores(recipe_dir: str) -> list[dict]:
    with open(os.path.join(recipe_dir, "cores.tsv"), encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t", quoting=csv.QUOTE_NONE))


def sample_name(row: dict) -> str:
    return f"{row['core'].replace('/', '_')}_PANGAEA.{row['pangaea_id']}.bin"


def core_spectra(dl: str, row: dict) -> tuple[list[tuple], dict]:
    """Return ([(sort_key, name, spe_dict)], stats) for one core, fully checked."""
    pdir = os.path.join(dl, f"PANGAEA.{row['pangaea_id']}")
    entries = xrfzip.check_cd(os.path.join(pdir, "cd.bin"), int(row["cd_entries"]), row["cd_sha256"])
    span = open(os.path.join(pdir, "span.bin"), "rb").read()
    start, end = int(row["span_start"]), int(row["span_end"])
    if len(span) != end - start + 1:
        raise SystemExit(f"FATAL: {pdir}/span.bin has {len(span)} bytes, expected {end - start + 1}")
    members = [e for e in xrfzip.run_entries(entries, row["run_folder"]) if e["name"].endswith(".spe")]
    if len(members) != int(row["n_spectra"]):
        raise SystemExit(f"FATAL: PANGAEA.{row['pangaea_id']}: {len(members)} spectra, pinned {row['n_spectra']}")
    out = []
    for e in members:
        base = e["name"].rsplit("/", 1)[1]
        meta = xrfzip.parse_name(base)
        if not xrfzip.in_regime(meta):
            raise SystemExit(f"FATAL: spectrum outside the selected regime: {e['name']}")
        spe = xrfzip.parse_spe(xrfzip.member_bytes(span, start, e))
        if not xrfzip.header_in_regime(spe):
            raise SystemExit(f"FATAL: header outside regime ({spe['acc_volt']} kV, {spe['tube_cur_ma']} mA, "
                             f"{spe['live_s']} s): {e['name']}")
        out.append(((meta["core"], meta["section_key"], meta["depth_mm"], base), base, spe, meta))
    out.sort(key=lambda r: r[0])
    keys = [r[0][:3] for r in out]
    stats = {
        "duplicate_core_section_depth": len(keys) - len(set(keys)),
        "file_core_labels": sorted({r[3]["core"] for r in out}),
        "sections": len({r[3]["section"] for r in out}),
        "depth_first_mm": out[0][3]["depth_mm"], "depth_last_mm": out[-1][3]["depth_mm"],
        "scan_dates": sorted({r[2]["date"] for r in out}),
        "tube_current_ma": sorted({r[2]["tube_cur_ma"] for r in out}),
        "real_time_s": sorted({r[2]["real_s"] for r in out if r[2]["real_s"] is not None}),
    }
    return out, stats


def build(data_root: str, recipe_dir: str) -> None:
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    if not os.path.exists(os.path.join(dl, "sha256.tsv")):
        raise SystemExit("FATAL: no completed download (sha256.tsv missing); run download.sh first")
    ledger = {}
    with open(os.path.join(dl, "sha256.tsv"), encoding="utf-8") as f:
        next(f)
        for line in f:
            pid, rel, size, sha = line.rstrip("\n").split("\t")
            ledger[rel] = (int(size), sha)
    cores = read_cores(recipe_dir)
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data_root, "index", DATASET_ID)
    flt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    for d in (out_dir, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)
    rows, total_bytes, total_spectra, dropped = [], 0, 0, []
    for row in cores:
        pid = row["pangaea_id"]
        for f in ("cd.bin", "span.bin"):
            rel = f"PANGAEA.{pid}/{f}"
            path = os.path.join(dl, rel)
            size, sha = ledger[rel]
            if os.path.getsize(path) != size or hashlib.sha256(open(path, "rb").read()).hexdigest() != sha:
                raise SystemExit(f"FATAL: {rel} does not match the download ledger")
        spectra, stats = core_spectra(dl, row)
        n_over = sum(1 for _, _, spe, _ in spectra if max(spe["values"]) > xrfzip.U16_MAX)
        if n_over:
            # Whole-core exclusion: a core with any channel count above 65535
            # (saturating Ca K-alpha in carbonate-rich sediment) cannot be
            # stored losslessly as uint16; it is dropped, never clipped.
            peak = max(max(spe["values"]) for _, _, spe, _ in spectra)
            dropped.append({"pangaea_id": int(pid), "core": row["core"], "spectra": len(spectra),
                            "spectra_over_u16": n_over, "max_count": peak})
            print(f"PANGAEA.{pid} {row['core']}: DROPPED, {n_over}/{len(spectra)} spectra with counts > "
                  f"{xrfzip.U16_MAX} (max {peak})")
            continue
        arr = array.array("H")
        for _, _, spe, _ in spectra:
            arr.extend(spe["values"])
        if sys.byteorder != "little":
            arr.byteswap()
        blob = arr.tobytes()
        name = sample_name(row)
        with open(os.path.join(out_dir, name), "wb") as f:
            f.write(blob)
        if sys.byteorder != "little":
            arr.byteswap()
        zeros = arr.count(0)
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(blob), "value_count": len(arr),
            "shape": [len(spectra), xrfzip.CHANNELS], "axes": ["spectrum (down-core position)", "channel"],
            "pangaea_id": int(pid), "doi": f"10.1594/PANGAEA.{pid}", "core": row["core"],
            "run_folder": row["run_folder"], "spectra": len(spectra), "channels": xrfzip.CHANNELS,
            "min": min(arr), "max": max(arr), "zero_fraction": round(zeros / len(arr), 6),
            "sha256": hashlib.sha256(blob).hexdigest(), **stats,
        })
        total_bytes += len(blob)
        total_spectra += len(spectra)
        print(f"PANGAEA.{pid} {row['core']}: {len(spectra)} spectra, max {max(arr)}, zeros {zeros / len(arr):.3f}, "
              f"labels={','.join(stats['file_core_labels'])}, dup={stats['duplicate_core_section_depth']}, dates {stats['scan_dates'][0]}..{stats['scan_dates'][-1]}")
    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {"samples": len(rows), "spectra": total_spectra, "total_size_bytes": total_bytes,
               "value_count": total_bytes // 2, "cores_pinned": len(cores),
               "cores_dropped_over_u16": len(dropped), "dropped": dropped}
    with open(os.path.join(flt_dir, "build_stats.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=1)
    man = tomllib.load(open(os.path.join(recipe_dir, "manifest.toml"), "rb"))
    series = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    print(f"built {summary}")
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total_bytes:
        raise SystemExit(f"FATAL: manifest declares {series['sample_count']} samples / {series['total_size_bytes']} "
                         f"bytes, built {len(rows)} / {total_bytes}")


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[1] == "selftest":
        xrfzip.selftest()
        return 0
    if len(argv) == 4 and argv[1] == "build":
        build(argv[2], argv[3])
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
