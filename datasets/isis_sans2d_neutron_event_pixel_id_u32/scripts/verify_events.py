#!/usr/bin/env python3
"""Independent verification of the built SANS2D event_id samples.

For every index row:
  * index fields, file size = value_count * 4, sha256, min/max recomputed from
    the stored uint32 bytes;
  * the source run (pinned in pins.tsv, present under downloads) is decoded
    again and must be byte-identical to the sample;
  * physical cross-check against a different dataset of the same file: the
    run's own detector_1/counts histogram [1, 122880, 481], summed over time
    of flight, must never exceed the number of events carrying that spectrum
    id, and must account for >= 90% of all events (the few remaining events
    fall outside the histogram TOF window);
  * non-degeneracy: >= 1,000 distinct ids, ids inside 9..122888, not sorted
    (non-decreasing fraction < 0.99), no single id >= 80% of events.
Collection-level: one run per investigation, distinct runs, >= 20 samples,
floors, and manifest sample_count / total_size_bytes equal to the realized
output.
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import hashlib
import json
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import isis_h5  # noqa: E402

DATASET_ID = "isis_sans2d_neutron_event_pixel_id_u32"
SERIES_ID = "event_id_u32"
N_SPEC, FIRST_SPEC, N_TOF = 122880, 9, 481


def _u32(raw: bytes) -> array.array:
    a = array.array("I")
    a.frombytes(raw)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def hist_check(h5: isis_h5.H5File, raw: bytes, *, n_spec: int = N_SPEC, first_spec: int = FIRST_SPEC,
               n_tof: int = N_TOF, min_ratio: float = 0.90) -> dict:
    """Compare per-spectrum event counts with the TOF-summed histogram."""
    ids = _u32(raw)
    ev = [0] * (first_spec + n_spec)
    for v in ids:
        if v >= len(ev):
            raise ValueError(f"event id {v} beyond lattice")
        ev[v] += 1
    path = "/raw_data_1/detector_1/counts"
    info = h5.info(path)
    if info["dims"] != [1, n_spec, n_tof]:
        raise ValueError(f"counts dims {info['dims']}")
    dt = info["dtype"]
    if not (dt["class"] == 0 and dt["size"] == 4 and not dt["big_endian"]):
        raise ValueError(f"counts dtype {dt}")
    hist = [0] * n_spec
    for offs, cshape, data in h5.iter_chunks(path, info):
        if offs[0] != 0 or cshape[0] != 1 or offs[2] != 0 or cshape[2] != n_tof:
            raise ValueError(f"unexpected counts chunking {offs} {cshape}")
        a = array.array("i")
        a.frombytes(data)
        if sys.byteorder != "little":
            a.byteswap()
        for k in range(cshape[1]):
            s = offs[1] + k
            if s < n_spec:
                hist[s] = sum(a[k * n_tof:(k + 1) * n_tof])
    over = [s for s in range(n_spec) if hist[s] > ev[first_spec + s]]
    if over:
        s = over[0]
        raise ValueError(f"{len(over)} spectra with histogram > events (spectrum {first_spec + s}: "
                         f"{hist[s]} > {ev[first_spec + s]})")
    tot = sum(hist)
    if tot < min_ratio * len(ids):
        raise ValueError(f"histogram total {tot} < {min_ratio} x {len(ids)} events")
    return {"hist_total": tot, "events": len(ids)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    a = ap.parse_args()
    root = a.data_root
    idx = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in idx.read_text().splitlines() if line.strip()]
    pins = {}
    with open(HERE / "pins.tsv", newline="") as fh:
        for r in csv.DictReader(fh, delimiter="\t"):
            pins[r["name"]] = r
    runs_dir = root / "downloads" / DATASET_ID / "runs"
    seen_inv, seen_run = set(), set()
    total = 0
    counts = []
    for i, r in enumerate(rows):
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4)):
            if r.get(k) != v:
                raise SystemExit(f"row {i}: {k}={r.get(k)!r} != {v!r}")
        p = root / r["sample_path"]
        raw = p.read_bytes()
        if len(raw) != r["sample_size_bytes"] or len(raw) != 4 * r["value_count"]:
            raise SystemExit(f"{p.name}: size mismatch")
        if hashlib.sha256(raw).hexdigest() != r["sha256"]:
            raise SystemExit(f"{p.name}: sha256 mismatch")
        ids = _u32(raw)
        lo, hi = min(ids), max(ids)
        if (lo, hi) != (r["min"], r["max"]) or lo < FIRST_SPEC or hi > FIRST_SPEC + N_SPEC - 1:
            raise SystemExit(f"{p.name}: id range [{lo},{hi}] vs index [{r['min']},{r['max']}]")
        c = collections.Counter(ids)
        if len(c) < 1000:
            raise SystemExit(f"{p.name}: only {len(c)} distinct ids")
        if c.most_common(1)[0][1] >= 0.8 * len(ids):
            raise SystemExit(f"{p.name}: one id fills >= 80% of events")
        nondec = sum(1 for x, y in zip(ids, ids[1:]) if y >= x) / (len(ids) - 1)
        if nondec >= 0.99:
            raise SystemExit(f"{p.name}: stream is sorted (non-decreasing fraction {nondec:.3f})")
        pin = pins.get(r["source_run"])
        if pin is None or pin["investigation"] != r["investigation"] or int(pin["datafile_id"]) != r["icat_datafile_id"]:
            raise SystemExit(f"{p.name}: source run not in pins.tsv")
        if r["investigation"] in seen_inv or r["source_run"] in seen_run:
            raise SystemExit(f"{p.name}: duplicate investigation or run")
        seen_inv.add(r["investigation"])
        seen_run.add(r["source_run"])
        src = (runs_dir / r["source_run"]).read_bytes()
        if len(src) != int(pin["size_bytes"]):
            raise SystemExit(f"{r['source_run']}: size != pinned")
        h5 = isis_h5.H5File(src)
        _, again = h5.read_uint_le("/raw_data_1/detector_1_events/event_id", 4)
        if again != raw:
            raise SystemExit(f"{p.name}: re-decoded event_id differs from sample")
        tc = h5.read_ints("/raw_data_1/detector_1_events/total_counts")
        if tc != [len(ids)]:
            raise SystemExit(f"{p.name}: total_counts {tc} != {len(ids)}")
        try:
            hc = hist_check(h5, raw)
        except ValueError as exc:
            raise SystemExit(f"{p.name}: histogram cross-check failed: {exc}")
        total += len(raw)
        counts.append(len(ids))
        print(f"ok {p.name} events={len(ids)} distinct={len(c)} nondec={nondec:.3f} "
              f"hist/events={hc['hist_total'] / len(ids):.4f}")
    if len(rows) < 20:
        raise SystemExit(f"only {len(rows)} samples")
    counts.sort()
    median = counts[len(counts) // 2]
    if median < 1000 or sum(counts) < 10000:
        raise SystemExit("below floor")
    if total > 1_000_000_000:
        raise SystemExit("primary output above 1 GB")
    man = tomllib.loads(a.manifest.read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total:
        raise SystemExit(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
                         f"!= realized {len(rows)}/{total}")
    on_disk = sorted(x.name for x in (root / "samples" / DATASET_ID / SERIES_ID).glob("*.bin"))
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        raise SystemExit("sample directory does not match the index")
    print(f"verify OK: samples={len(rows)} bytes={total} values={sum(counts)} median={median}")


if __name__ == "__main__":
    main()
