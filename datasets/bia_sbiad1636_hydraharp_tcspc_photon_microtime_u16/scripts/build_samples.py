#!/usr/bin/env python3
"""Build per-photon TCSPC microtime samples from local S-BIAD1636 PTU files.

For each pinned '_y.ptu' file: parse the tagged header, re-check the
acquisition regime, read the HydraHarp V2 T3 records as little-endian uint32
and keep every record with special bit 31 = 0 and routing channel
(bits 25-30) = 0. For HydraHarp T3 that is exactly r < 0x02000000. Emit
dtime = (r >> 10) & 0x7FFF as little-endian uint16, in file order, one sample
per PTU file. Overflow (special, channel 63) and marker (special, channels
1-15) records and photons of channels 1-3 are skipped.

Usage: build_samples.py RECIPE_DIR DATA_ROOT
"""
import array
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ptu_header  # noqa: E402

DATASET_ID = "bia_sbiad1636_hydraharp_tcspc_photon_microtime_u16"
SERIES_ID = "hydraharp_t3_ch0_donor_photon_microtime_u16"
CHUNK_RECORDS = 1 << 22
MIN_PHOTONS = 100_000


def load_selection(recipe_dir):
    rows = []
    with open(os.path.join(recipe_dir, "scripts", "selection.tsv"), encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("session\t") or line.startswith("#") or not line.strip():
                continue
            session, name, relpath, size, sha = line.rstrip("\n").split("\t")
            rows.append((session, name, relpath, int(size)))
    return rows


def extract(path, data_offset, nrec):
    out = array.array("H")
    nspecial = 0
    with open(path, "rb") as fh:
        fh.seek(data_offset)
        left = nrec
        while left:
            n = min(left, CHUNK_RECORDS)
            rec = array.array("I")
            rec.frombytes(fh.read(4 * n))
            if sys.byteorder != "little":
                rec.byteswap()
            out.extend([(r >> 10) & 0x7FFF for r in rec if r < 0x02000000])
            nspecial += sum(1 for r in rec if r >= 0x80000000)
            left -= n
    return out, nspecial


def main():
    recipe_dir, data_root = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_root, "downloads", DATASET_ID, "ptu")
    sdir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(data_root, "index", DATASET_ID)
    fdir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (sdir, idir, fdir):
        os.makedirs(d, exist_ok=True)
    for old in os.listdir(sdir):
        if old.endswith(".u16"):
            os.remove(os.path.join(sdir, old))

    rows_out = []
    stats = []
    for session, name, relpath, size in load_selection(recipe_dir):
        src = os.path.join(dl, f"{session[:-5]}__{name}")
        if not os.path.isfile(src) or os.path.getsize(src) != size:
            raise SystemExit(f"FATAL: missing or wrong-size local file {src}")
        tags, off = ptu_header.read_header_file(src)
        errs = ptu_header.regime_errors(tags, off, size)
        if errs:
            raise SystemExit(f"FATAL: {relpath}: {'; '.join(errs)}")
        nrec = tags[("TTResult_NumberOfRecords", -1)]
        dt, nspecial = extract(src, off, nrec)
        if len(dt) < MIN_PHOTONS:
            raise SystemExit(f"FATAL: {relpath}: only {len(dt)} channel-0 photons")
        lo, hi = min(dt), max(dt)
        if lo == hi:
            raise SystemExit(f"FATAL: {relpath}: constant microtime")
        if sys.byteorder != "little":
            dt.byteswap()
        raw = dt.tobytes()
        stem = f"{session[:-5]}__{name[:-4]}"
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{stem}.u16"
        with open(os.path.join(data_root, rel), "wb") as fh:
            fh.write(raw)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(raw),
            "value_count": len(dt),
            "min_value": lo,
            "max_value": hi,
            "sha256": hashlib.sha256(raw).hexdigest(),
            "source_path": relpath,
            "source_session": session,
            "source_records": nrec,
            "source_special_records": nspecial,
            "sync_rate_hz": tags[("TTResult_SyncRate", -1)],
            "routing_channel": ptu_header.KEPT_CHANNEL,
        }
        rows_out.append(row)
        stats.append({k: row[k] for k in ("source_path", "source_records", "source_special_records",
                                          "value_count", "min_value", "max_value")})
        print(f"sample {stem} records={nrec} ch0_photons={len(dt)} special={nspecial} "
              f"range={lo}..{hi}", flush=True)

    with open(os.path.join(idir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total_bytes = sum(r["sample_size_bytes"] for r in rows_out)
    total_vals = sum(r["value_count"] for r in rows_out)
    with open(os.path.join(fdir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump({"samples": len(rows_out), "total_bytes": total_bytes, "total_values": total_vals,
                   "files": stats}, fh, indent=1)
    print(f"built samples={len(rows_out)} total_bytes={total_bytes} total_values={total_vals}")


if __name__ == "__main__":
    main()
