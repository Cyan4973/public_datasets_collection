#!/usr/bin/env python3
"""Build nasa_pds_lro_crater_pha_events_u16 samples from local L0 prefixes.

One sample per pinned day: every complete CCSDS packet in the 5,000,000-byte
prefix, every 9-byte event unpacked to six 12-bit amplitudes D1..D6, written
event-major ([N_events x 6]) as little-endian uint16.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import crater_l0 as C  # noqa: E402

DATASET_ID = "nasa_pds_lro_crater_pha_events_u16"
SERIES_ID = "lro_crater_pha_d1_d6_u16"
PREFIX_BYTES = 5_000_000


def read_days(path: str) -> list[dict]:
    rows = []
    with open(path, encoding="ascii") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def decode_prefix(buf: bytes, product_id: str):
    h = C.parse_lro_header(buf)
    if h["fileid"] != C.FILEID_PRIMARY or h["filename"] != product_id:
        raise C.DecodeError(f"bad LRO header {h}")
    bodies = []
    npk = 0
    t_first = t_last = None
    gen = C.iter_packets(buf)
    while True:
        try:
            off, ph, ev = next(gen)
        except StopIteration as stop:
            end = stop.value
            break
        if (ph["apid"] != C.APID_PRIMARY or ph["testflag"] or ph["serial"] != 2
                or ph["segflags"] != 3 or ph["sechdr"] != 1 or ph["reserved1"] or ph["reserved2"]):
            raise C.DecodeError(f"packet at {off}: unexpected header {ph}")
        if t_last is not None and ph["time"] < t_last:
            raise C.DecodeError(f"packet at {off}: time went backwards")
        t_first = ph["time"] if t_first is None else t_first
        t_last = ph["time"]
        bodies.append(ev)
        npk += 1
    tail = len(buf) - end
    if tail >= C.MAX_PACKET_BYTES:
        raise C.DecodeError(f"undecoded tail {tail}")
    events = b"".join(bodies)
    out = array("H")
    ext = out.extend
    for e in C.unpack_events(events):
        ext(e)
    return out, {"packets": npk, "events": len(events) // C.EVENT_BYTES, "tail_bytes": tail,
                 "first_packet_sclk": t_first, "last_packet_sclk": t_last,
                 "file_start_sclk": h["start_sec"]}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--days", required=True)
    a = ap.parse_args()
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(root, "index", DATASET_ID)
    fdir = os.path.join(root, "filtered", DATASET_ID)
    for d in (sdir, idir, fdir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(sdir):
        if f.endswith(".bin"):
            os.remove(os.path.join(sdir, f))

    rows, stats = [], []
    tot_vals = tot_zero = tot_gt255 = 0
    for day in read_days(a.days):
        pid = day["filename"][:-4]
        src = os.path.join(dl, day["filename"] + ".prefix")
        buf = open(src, "rb").read()
        if len(buf) != PREFIX_BYTES:
            raise SystemExit(f"{src}: size {len(buf)} != {PREFIX_BYTES}")
        vals, info = decode_prefix(buf, pid)
        if len(vals) != 6 * info["events"] or info["events"] < 100_000:
            raise SystemExit(f"{pid}: bad event count {info}")
        if sys.byteorder != "little":
            vals.byteswap()
        raw = vals.tobytes()
        if sys.byteorder != "little":
            vals.byteswap()
        name = f"{pid}_prefix5000000_d1d6_u16.bin"
        with open(os.path.join(sdir, name), "wb") as fh:
            fh.write(raw)
        n = info["events"]
        det = []
        for k in range(6):
            col = vals[k::6]
            det.append({"detector": f"D{k + 1}", "min": min(col), "max": max(col),
                        "mean": round(sum(col) / n, 4),
                        "zero_fraction": round(col.count(0) / n, 6),
                        "fraction_gt_255": round(sum(1 for v in col if v > 255) / n, 6)})
        zeros = vals.count(0)
        gt255 = sum(1 for v in vals if v > 255)
        tot_vals += len(vals)
        tot_zero += zeros
        tot_gt255 += gt255
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(raw), "value_count": len(vals),
            "sample_shape": [n, 6], "sample_axes": ["event", "detector_d1_to_d6"],
            "min": min(vals), "max": max(vals), "sha256": hashlib.sha256(raw).hexdigest(),
            "source_product_id": pid, "source_url": day["url"], "day": day["day"],
            "source_prefix_bytes": PREFIX_BYTES, "source_full_size_bytes": int(day["full_size_bytes"]),
            "packets": info["packets"], "events": n, "dropped_tail_bytes": info["tail_bytes"],
            "window_seconds": info["last_packet_sclk"] - info["file_start_sclk"],
        })
        stats.append({"day": day["day"], "events": n, "packets": info["packets"],
                      "window_seconds": rows[-1]["window_seconds"],
                      "zero_fraction": round(zeros / len(vals), 6),
                      "fraction_gt_255": round(gt255 / len(vals), 6), "detectors": det})
        print(f"{pid}: packets={info['packets']} events={n} window_s={rows[-1]['window_seconds']} "
              f"zero={zeros / len(vals):.3f} gt255={gt255 / len(vals):.4f} "
              f"max={[d['max'] for d in det]} mean={[d['mean'] for d in det]}", flush=True)

    with open(os.path.join(idir, "samples.jsonl"), "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    summary = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(rows),
               "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
               "total_values": tot_vals, "total_events": tot_vals // 6,
               "zero_fraction": round(tot_zero / tot_vals, 6),
               "fraction_gt_255": round(tot_gt255 / tot_vals, 6), "per_day": stats}
    with open(os.path.join(fdir, "ingest_stats.json"), "w") as fh:
        json.dump(summary, fh, indent=1)
    print(f"samples={len(rows)} total_bytes={summary['total_size_bytes']} values={tot_vals} "
          f"zero_fraction={summary['zero_fraction']} fraction_gt_255={summary['fraction_gt_255']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
