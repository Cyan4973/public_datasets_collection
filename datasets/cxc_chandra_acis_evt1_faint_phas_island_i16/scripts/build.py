#!/usr/bin/env python3
"""Build samples for cxc_chandra_acis_evt1_faint_phas_island_i16 from local files only.

Per pinned acisf<obsid>_*_evt1.fits.gz (one natural record = one ObsID's
Level-1 event file), emit the EVENTS 'phas' column of every row, in table
order, 9 int16 values per event in stored order (3x3 island, TDIM (3,3)), as
little-endian int16:
  chandra_acis_evt1_faint_phas_3x3_i16 (primary)
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from array import array
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evt1_fits as F  # noqa: E402

DATASET_ID = "cxc_chandra_acis_evt1_faint_phas_island_i16"
PRIMARY = "chandra_acis_evt1_faint_phas_3x3_i16"
TLMIN, TLMAX = -4096, 4095
MIN_CENTRE_MAX_FRACTION = 0.95  # centre pixel must be the island maximum for >= 95% of events


class BuildError(ValueError):
    pass


def column_offset(cards, name):
    hits = [o for n, _f, o, _w in F.column_layout(cards) if n.lower() == name]
    if len(hits) != 1:
        raise BuildError(f"no unique {name} column")
    return hits[0]


def extract(raw: bytes):
    """Return (cards, phas array('h') in native byte order, stats)."""
    _primary, cards, data_off, nrows = F.open_events(raw)
    probs = F.events_problems(cards)
    if probs:
        raise BuildError("; ".join(probs))
    size, padded = F.data_unit_span(cards)
    if data_off + padded > len(raw):
        raise BuildError("truncated EVENTS data unit")
    width = int(cards["NAXIS1"])
    if nrows < 1 or size != width * nrows:
        raise BuildError("empty or inconsistent EVENTS table")
    po = F.phas_offset(cards)
    co = column_offset(cards, "ccd_id")
    mv = memoryview(raw)
    start = data_off + po
    blob = b"".join(mv[b:b + 18] for b in range(start, start + nrows * width, width))
    phas = array("h")
    phas.frombytes(blob)
    if sys.byteorder == "little":
        phas.byteswap()  # FITS big-endian -> native
    ccd = array("h")
    ccd.frombytes(b"".join(mv[b:b + 2] for b in range(data_off + co, data_off + co + nrows * width, width)))
    if sys.byteorder == "little":
        ccd.byteswap()
    lo, hi = min(phas), max(phas)
    if lo < TLMIN or hi > TLMAX:
        raise BuildError(f"phas outside TLMIN/TLMAX: {lo}..{hi}")
    if lo == hi:
        raise BuildError("constant phas column")
    centre_max = 0
    for e in range(nrows):
        isl = phas[9 * e:9 * e + 9]
        if isl[4] == max(isl):
            centre_max += 1
    frac = centre_max / nrows
    if frac < MIN_CENTRE_MAX_FRACTION:
        raise BuildError(f"centre pixel is the island maximum for only {frac:.4f} of events")
    stats = {
        "events": nrows,
        "values": len(phas),
        "min": lo,
        "max": hi,
        "distinct_values": len(set(phas)),
        "centre_is_max_fraction": round(frac, 6),
        "events_per_ccd": {str(k): v for k, v in sorted(Counter(ccd).items())},
    }
    return cards, phas, stats


def to_le_bytes(values: array) -> bytes:
    out = array("h", values)
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--data-dir", required=True, type=Path)
    args = ap.parse_args()
    data = args.data_dir.resolve()
    dl = data / "downloads" / DATASET_ID / "evt1"
    samples = data / "samples" / DATASET_ID
    index_dir = data / "index" / DATASET_ID
    filtered = data / "filtered" / DATASET_ID
    for d in (samples / PRIMARY, index_dir, filtered):
        d.mkdir(parents=True, exist_ok=True)
    for stale in samples.rglob("*.bin"):
        stale.unlink()

    with open(args.sources, encoding="utf-8", newline="") as handle:
        sources = list(csv.DictReader(handle, delimiter="\t"))

    index_rows, file_stats = [], []
    primary_values = primary_bytes = 0
    for src in sources:
        path = dl / src["file_name"]
        blob = path.read_bytes()
        if len(blob) != int(src["size_bytes"]):
            raise SystemExit(f"{path.name}: size differs from pin; re-run download.sh")
        sha = hashlib.sha256(blob).hexdigest()
        if src.get("sha256", "-").strip("-") and src["sha256"] != sha:
            raise SystemExit(f"{path.name}: sha256 differs from pin")
        del blob
        raw = F.read_fits_gz(path)
        try:
            cards, phas, stats = extract(raw)
        except (BuildError, F.FitsError) as exc:
            raise SystemExit(f"{path.name}: {exc}")
        probs = F.regime_problems(cards, int(src["obsid"]))
        if probs:
            raise SystemExit(f"{path.name}: {'; '.join(probs)}")
        if stats["events"] != int(src["naxis2"]) or cards.get("DATASUM") != src["datasum"]:
            raise SystemExit(f"{path.name}: NAXIS2/DATASUM differ from pin")
        stem = src["file_name"].removesuffix(".fits.gz")
        payload = to_le_bytes(phas)
        rel = f"samples/{DATASET_ID}/{PRIMARY}/{stem}.bin"
        (data / rel).write_bytes(payload)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": PRIMARY,
            "sample_path": rel,
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": len(phas),
            "shape": [stats["events"], 9],
            "role": "primary",
            "min": stats["min"],
            "max": stats["max"],
            "obsid": int(src["obsid"]),
            "detnam": cards.get("DETNAM", ""),
            "source_file": src["file_name"],
            "source_sha256": sha,
        })
        primary_values += len(phas)
        primary_bytes += len(payload)
        file_stats.append({"file_name": src["file_name"], "obsid": int(src["obsid"]), "sha256": sha,
                           "detnam": cards.get("DETNAM", ""), "date_obs": cards.get("DATE-OBS", ""), **stats})
        print(f"{src['file_name']}: events={stats['events']} range={stats['min']}..{stats['max']} "
              f"distinct={stats['distinct_values']} centre_max={stats['centre_is_max_fraction']:.4f} "
              f"ccds={stats['events_per_ccd']}")
        del raw, phas

    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as handle:
        for row in index_rows:
            handle.write(json.dumps(row) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "files": len(file_stats),
        "primary_value_count": primary_values,
        "primary_sample_bytes": primary_bytes,
        "total_events": sum(s["events"] for s in file_stats),
        "per_file": file_stats,
    }
    (filtered / "file_stats.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(f"built files={summary['files']} events={summary['total_events']} primary_values={primary_values} "
          f"primary_bytes={primary_bytes}")


if __name__ == "__main__":
    main()
