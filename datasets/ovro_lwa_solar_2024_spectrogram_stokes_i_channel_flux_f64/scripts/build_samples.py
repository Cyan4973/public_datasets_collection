#!/usr/bin/env python3
"""Build little-endian float64 samples from the downloaded Stokes-I rows.

Local files only. One sample per kept 2024 day: the channel-180 (32.264 MHz)
Stokes-I row of that day's all-day spectrogram, producer f64 bits unchanged,
byte order swapped big-endian -> little-endian.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ovro_spec as ov  # noqa: E402

DATASET_ID = "ovro_lwa_solar_2024_spectrogram_stokes_i_channel_flux_f64"
SERIES_ID = "ovro_lwa_stokes_i_32mhz_flux_density_f64"
MAX_FLAGGED_SHARE = 0.10  # exact 0.0 + NaN share at or above this drops the day
# Calibration-scale regime: the median of finite non-zero values must lie in
# [SCALE_LO, SCALE_HI]. Calibrated 2024 days have medians 0.08-99; a few days
# carry a different (uncalibrated / mis-scaled) regime with medians ~3e-5
# (2024-03-20..28) or 1e5-1.6e7 (2024-01-04/05/17) and are dropped.
SCALE_LO, SCALE_HI = 1e-3, 1e3


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--data-root", required=True)
    p.add_argument("--sources", required=True)
    a = p.parse_args()
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(".bin"):
            os.remove(os.path.join(out_dir, name))

    rows, kept, dropped = [], [], []
    totals = {"values": 0, "bytes": 0, "zero": 0, "nan": 0, "f32_exact": 0}
    for src in ov.read_sources(a.sources):
        day = src["day"]
        hdr = open(os.path.join(dl, "headers", f"{day}.hdr"), "rb").read()
        if hashlib.sha256(hdr).hexdigest() != src["header_sha256"]:
            raise SystemExit(f"FATAL: {day} header SHA-256 mismatch")
        cards, hlen = ov.parse_cards(hdr)
        lay = ov.primary_layout(cards, hlen, int(src["size_bytes"]))
        freq_ghz = ov.check_sfreq_block(open(os.path.join(dl, "sfreq", f"{day}.sfreq"), "rb").read())
        row_path = os.path.join(dl, "rows", f"{day}_stokes_i_c180.f64be")
        raw = open(row_path, "rb").read()
        n = lay["naxis1"]
        if len(raw) != n * 8 or str(lay["row_offset"]) != src["row_offset"]:
            raise SystemExit(f"FATAL: {day} row length/offset mismatch")
        digest = hashlib.sha256(raw).hexdigest()
        side = open(row_path + ".sha256").read().split()[0]
        if digest != side or (src["row_sha256"] not in ("", "-") and digest != src["row_sha256"]):
            raise SystemExit(f"FATAL: {day} row SHA-256 mismatch")

        vals = array("d")
        vals.frombytes(raw)
        if sys.byteorder == "little":
            vals.byteswap()
        nan = sum(1 for v in vals if v != v)
        zero = vals.count(0.0)
        finite = [v for v in vals if v == v]
        lo, hi = (min(finite), max(finite)) if finite else (None, None)
        share = (nan + zero) / n
        reason = None
        if share >= MAX_FLAGGED_SHARE:
            reason = f"flagged share {share:.4f} (zero={zero}, nan={nan}) >= {MAX_FLAGGED_SHARE}"
        elif lo is None or lo == hi:
            reason = "constant or all-NaN row"
        else:
            nz = sorted(v for v in finite if v != 0.0)
            med = nz[len(nz) // 2]
            if not (SCALE_LO <= med <= SCALE_HI):
                reason = f"calibration scale: median non-zero value {med:.6g} outside [{SCALE_LO}, {SCALE_HI}]"
        if reason:
            dropped.append({"day": day, "naxis1": n, "reason": reason})
            continue
        f32 = array("f", finite)
        f32_exact = sum(1 for x, y in zip(finite, f32) if x == y)
        if sys.byteorder == "little":
            out_bytes = vals.tobytes()
        else:
            le = array("d", vals)
            le.byteswap()
            out_bytes = le.tobytes()
        name = f"{day}_c180.bin"
        with open(os.path.join(out_dir, name), "wb") as fh:
            fh.write(out_bytes)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(out_bytes),
            "value_count": n,
            "observing_day": day,
            "source_key": src["key"],
            "source_etag": src["etag"],
            "date_obs": src["date_obs"],
            "date_end": src["date_end"],
            "processing_date": src["date"],
            "stokes_plane": 0,
            "channel_index": ov.CHANNEL,
            "channel_freq_mhz": round(freq_ghz * 1e3, 6),
            "zero_count": zero,
            "nan_count": nan,
            "f32_exact_count": f32_exact,
            "min": lo,
            "max": hi,
            "source_row_sha256": digest,
            "sha256": hashlib.sha256(out_bytes).hexdigest(),
        })
        kept.append(day)
        totals["values"] += n
        totals["bytes"] += len(out_bytes)
        totals["zero"] += zero
        totals["nan"] += nan
        totals["f32_exact"] += f32_exact

    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    finite_total = totals["values"] - totals["nan"]
    stats = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID,
        "candidate_days": len(kept) + len(dropped), "kept_days": len(kept),
        "dropped": dropped, "sample_count": len(rows), "total_values": totals["values"],
        "total_size_bytes": totals["bytes"], "zero_values": totals["zero"],
        "nan_values": totals["nan"],
        "f32_exact_share": round(totals["f32_exact"] / finite_total, 6) if finite_total else None,
        "median_value_count": sorted(r["value_count"] for r in rows)[len(rows) // 2] if rows else 0,
    }
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=2)
    print(json.dumps({k: v for k, v in stats.items() if k != "dropped"}))
    for d in dropped:
        print(f"dropped {d['day']}: {d['reason']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
