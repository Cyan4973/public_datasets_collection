#!/usr/bin/env python3
"""Build: decode each pinned NRW 3D-Messdaten LAZ tile and emit the User Data
byte (full-waveform echo pulse width, 'Echoweite') of every real return.

For every tile in sources.tsv (local file under downloads/<id>/laz/):
  * re-validate the file (pinned size / sha256, LAS 1.2, PDRF 1, 28-byte
    records, system id 'Geobasis NRW', LASzip compressor 2 with POINT10 v2 +
    GPSTIME11 v2, pinned point count and points-by-return);
  * decode all LASzip chunks in file order with the repository decoder
    tools/laz/laszip.py iter_chunks (bounded memory, 50,000-point chunks);
  * per 28-byte LAS 1.2 PDRF-1 record: byte 14 = return number (bits 0-2) /
    number of returns (bits 3-5) / flags, byte 15 = classification (bits 0-4
    class, 0x20 synthetic, 0x40 key-point, 0x80 withheld), byte 17 = User
    Data;
  * drop records whose classification byte has the synthetic bit 0x20 set
    (NRW's interpolated fill points: class 26 ground, 9 water, 21 building;
    they are not echoes), keep every other record unchanged and in file
    order, and write their User Data bytes as one raw uint8 array per tile;
  * fatal checks: decoded record count == header point count; decoded
    histogram of return numbers 1..5 (all records) == the header's legacy
    points-by-return; kept + synthetic == header count; screening rules
    (>= MIN_DISTINCT distinct values, no value covering >= MAX_TOP_SHARE,
    at least MIN_LOW_SHARE of values <= 10, which rejects the offset-scale
    regime seen in the excluded 2025 blocks).
Values are never clipped or remapped; 255 (instrument saturation) is kept.
"""
import argparse
import hashlib
import itertools
import json
import multiprocessing
import os
import sys
import time

DATASET_ID = "geobasis_nrw_3dm_als_fullwave_echo_pulse_width_u8"
SERIES_ID = "nrw_3dm_echo_pulse_width_u8"
RLEN = 28
MIN_DISTINCT = 40
MAX_TOP_SHARE = 0.80
MIN_LOW_SHARE = 0.25  # share of values <= 10
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))

KEEP = bytes(0 if b & 0x20 else 1 for b in range(256))
SYN = bytes(1 if b & 0x20 else 0 for b in range(256))
RN = bytes(b & 0x07 for b in range(256))
CLASS = bytes(b & 0x1F for b in range(256))
WITHHELD = bytes(1 if b & 0x80 else 0 for b in range(256))
KEYPOINT = bytes(1 if b & 0x40 else 0 for b in range(256))

LAZ_DIR = None


def _init(laz_dir):
    global LAZ_DIR
    LAZ_DIR = laz_dir


def extract_chunk(recs, n):
    """Return (kept_user_data, stats) for n PDRF-1 records."""
    recs = bytes(recs[: n * RLEN])
    ud = recs[17::RLEN]
    cl = recs[15::RLEN]
    rb = recs[14::RLEN]
    if len(ud) != n or len(cl) != n:
        raise RuntimeError("record slicing mismatch")
    keep = cl.translate(KEEP)
    n_syn = n - keep.count(1)
    kept = ud if n_syn == 0 else bytes(itertools.compress(ud, keep))
    rn = rb.translate(RN)
    st = {
        "rn_hist": [rn.count(v) for v in range(8)],
        "synthetic": n_syn,
        "synthetic_classes": {},
        "withheld": cl.translate(WITHHELD).count(1),
        "keypoint": cl.translate(KEYPOINT).count(1),
        "real_rn0": 0,
    }
    if n_syn:
        syn_cls = bytes(itertools.compress(cl.translate(CLASS), cl.translate(SYN)))
        for c in set(syn_cls):
            st["synthetic_classes"][c] = syn_cls.count(c)
        st["real_rn0"] = bytes(itertools.compress(rn, keep)).count(0)
    else:
        st["real_rn0"] = st["rn_hist"][0]
    return kept, st


def screen(hist, n):
    """Return a list of screening failures for a 256-bin histogram."""
    probs = []
    distinct = sum(1 for c in hist if c)
    top = max(hist)
    low = sum(hist[:11])
    if distinct < MIN_DISTINCT:
        probs.append(f"only {distinct} distinct values (< {MIN_DISTINCT})")
    if top >= MAX_TOP_SHARE * n:
        probs.append(f"value {hist.index(top)} covers {top / n:.3f} of the tile (>= {MAX_TOP_SHARE})")
    if low < MIN_LOW_SHARE * n:
        probs.append(f"only {low / n:.3f} of values are <= 10 (< {MIN_LOW_SHARE}; offset-scale regime?)")
    return probs


def decode_tile(job):
    sys.path.insert(0, LAZ_DIR)
    sys.path.insert(0, SCRIPT_DIR)
    import laszip  # repository decoder
    import nrw_tiles

    path, out_path, row = job
    t0 = time.time()
    nrw_tiles.check_tile_file(row, nrw_tiles.Path(path))
    hdr = laszip.read_header(path)
    if (hdr["version"] != "1.2" or hdr["point_format"] != 1 or hdr["point_record_length"] != RLEN
            or not hdr["compressed"]):
        raise RuntimeError(f"{path}: unexpected LAS layout")
    out = bytearray()
    rn_hist = [0] * 8
    agg = {"synthetic": 0, "withheld": 0, "keypoint": 0, "real_rn0": 0}
    syn_classes = {}
    decoded = 0
    chunks = 0
    for _idx, n, recs in laszip.iter_chunks(path, header=hdr):
        if len(recs) < n * RLEN:
            raise RuntimeError(f"{path}: short chunk {_idx}")
        kept, st = extract_chunk(recs, n)
        out += kept
        decoded += n
        chunks += 1
        for v in range(8):
            rn_hist[v] += st["rn_hist"][v]
        for k in agg:
            agg[k] += st[k]
        for c, cnt in st["synthetic_classes"].items():
            syn_classes[c] = syn_classes.get(c, 0) + cnt
    if decoded != hdr["point_count"] or decoded != row["point_count"]:
        raise RuntimeError(f"{path}: decoded {decoded} records, header {hdr['point_count']}, pinned {row['point_count']}")
    if rn_hist[1:6] != list(hdr["legacy_points_by_return"]):
        raise RuntimeError(f"{path}: decoded return-number histogram {rn_hist[1:6]} != header "
                           f"points-by-return {hdr['legacy_points_by_return']}")
    n_kept = len(out)
    if n_kept + agg["synthetic"] != decoded:
        raise RuntimeError(f"{path}: kept {n_kept} + synthetic {agg['synthetic']} != decoded {decoded}")
    hist = [out.count(v) for v in range(256)]
    probs = screen(hist, n_kept)
    if probs:
        raise RuntimeError(f"{path}: SCREEN REJECT: " + "; ".join(probs))
    tmp = out_path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(out)
    os.replace(tmp, out_path)
    present = [v for v in range(256) if hist[v]]
    top = max(hist)
    return {
        "decoded_records": decoded,
        "values": n_kept,
        "chunks": chunks,
        "sha256": hashlib.sha256(out).hexdigest(),
        "histogram": hist,
        "min_value": present[0],
        "max_value": present[-1],
        "distinct_values": len(present),
        "top_value": hist.index(top),
        "top_value_share": round(top / n_kept, 6),
        "saturated_255": hist[255],
        "synthetic_dropped": agg["synthetic"],
        "synthetic_classes": {str(k): v for k, v in sorted(syn_classes.items())},
        "withheld_flagged": agg["withheld"],
        "keypoint_flagged": agg["keypoint"],
        "real_return_number_0": agg["real_rn0"],
        "return_number_histogram_all": rn_hist,
        "value_changes": sum(1 for a, b in zip(out, out[1:]) if a != b),
        "seconds": round(time.time() - t0, 1),
    }


def quantile(hist, n, q):
    target = q * (n - 1)
    acc = 0
    for v, c in enumerate(hist):
        acc += c
        if acc > target:
            return v
    return 255


def summarize(hists):
    hist = [sum(h[v] for h in hists) for v in range(256)]
    n = sum(hist)
    return {
        "values": n,
        "mean": round(sum(v * c for v, c in enumerate(hist)) / n, 3),
        "p10": quantile(hist, n, 0.10), "p50": quantile(hist, n, 0.50), "p90": quantile(hist, n, 0.90),
        "p99": quantile(hist, n, 0.99), "max": max(v for v in range(256) if hist[v]),
        "distinct": sum(1 for c in hist if c),
        "share_0": round(hist[0] / n, 4), "share_le_10": round(sum(hist[:11]) / n, 4),
        "share_255": round(hist[255] / n, 6),
    }


def self_test():
    # synthetic records: classification with/without synthetic bit, known User Data
    recs = bytearray()
    want = bytearray()
    rn_want = [0] * 8
    for i in range(1000):
        r = bytearray(RLEN)
        syn = i % 7 == 0
        r[14] = (0 if syn else (i % 3) + 1) | (3 << 3)
        r[15] = (26 | 0x20) if syn else (2 if i % 2 else 1) | (0x80 if i % 11 == 0 else 0)
        r[17] = (i * 37) % 256
        rn_want[r[14] & 7] += 1
        if not syn:
            want.append(r[17])
        recs += r
    kept, st = extract_chunk(recs + bytes(10), 1000)
    assert kept == bytes(want), "kept bytes differ"
    assert st["synthetic"] == 143 and st["synthetic_classes"] == {26: 143}
    assert st["rn_hist"] == rn_want and st["real_rn0"] == 0
    assert st["withheld"] == sum(1 for i in range(1000) if i % 7 and i % 11 == 0)
    h = [0] * 256
    for v in range(50):
        h[v] = 20 if v <= 10 else 10
    assert screen(h, sum(h)) == []
    h2 = [0] * 256
    h2[5] = 900
    for v in range(20):
        h2[v + 10] += 5
    assert len(screen(h2, 1000)) == 2  # few distinct and dominated
    h3 = [0] * 256
    for v in range(40, 120):
        h3[v] = 10
    assert screen(h3, 800) and "offset" in screen(h3, 800)[0]
    assert quantile([0, 5, 5] + [0] * 253, 10, 0.5) == 1 and quantile([0, 5, 5] + [0] * 253, 10, 0.9) == 2
    print("build self-test=ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources")
    ap.add_argument("--data-root")
    ap.add_argument("--laz-dir")
    ap.add_argument("--jobs", type=int, default=0)
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        self_test()
        return
    sys.path.insert(0, SCRIPT_DIR)
    import nrw_tiles

    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID, "laz")
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(root, "index", DATASET_ID)
    fdir = os.path.join(root, "filtered", DATASET_ID)
    for d in (sdir, idir, fdir):
        os.makedirs(d, exist_ok=True)
    rows = nrw_tiles.load_sources(nrw_tiles.Path(a.sources))
    for r in rows:
        r["sample_name"] = r["tile"] + ".pulse_width_u8.bin"
    expected = {r["sample_name"] for r in rows}
    for name in os.listdir(sdir):
        if name not in expected:
            os.remove(os.path.join(sdir, name))  # stale output from an earlier build
    jobs = []
    for r in rows:
        src = os.path.join(dl, r["file_name"])
        if not os.path.isfile(src) or os.path.getsize(src) != r["size_bytes"]:
            raise SystemExit(f"missing or incomplete download: {src}")
        jobs.append((src, os.path.join(sdir, r["sample_name"]), r))
    n_jobs = a.jobs or min(len(jobs), max(1, (os.cpu_count() or 2) // 2))
    print(f"decoding tiles={len(jobs)} jobs={n_jobs}", flush=True)
    t0 = time.time()
    results = []
    with multiprocessing.Pool(n_jobs, initializer=_init, initargs=(a.laz_dir,)) as pool:
        for r, res in zip(rows, pool.imap(decode_tile, jobs)):
            print(f"tile {r['tile']} year={r['year']} records={res['decoded_records']} kept={res['values']} "
                  f"synthetic={res['synthetic_dropped']} distinct={res['distinct_values']} "
                  f"top={res['top_value']}@{res['top_value_share']} max={res['max_value']} "
                  f"n255={res['saturated_255']} sec={res['seconds']}", flush=True)
            results.append((r, res))
    index_rows = []
    for r, res in results:
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": os.path.relpath(os.path.join(sdir, r["sample_name"]), root),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": res["values"],
            "value_count": res["values"],
            "source_tile": r["tile"],
            "source_file": r["file_name"],
            "aktualitaet": r["aktualitaet"],
            "year": r["year"],
            "header_point_count": r["point_count"],
            "synthetic_dropped": res["synthetic_dropped"],
            "sha256": res["sha256"],
            "min_value": res["min_value"],
            "max_value": res["max_value"],
            "distinct_values": res["distinct_values"],
            "top_value": res["top_value"],
            "top_value_share": res["top_value_share"],
            "saturated_255": res["saturated_255"],
            "histogram": res["histogram"],
        })
    tmp = os.path.join(idir, "samples.jsonl.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(idir, "samples.jsonl"))
    per_year = {}
    for y in nrw_tiles.YEARS:
        hs = [res["histogram"] for r, res in results if r["year"] == y]
        per_year[y] = dict(tiles=len(hs), **summarize(hs))
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(results),
        "total_values": sum(res["values"] for _, res in results),
        "total_decoded_records": sum(res["decoded_records"] for _, res in results),
        "total_synthetic_dropped": sum(res["synthetic_dropped"] for _, res in results),
        "family": summarize([res["histogram"] for _, res in results]),
        "per_year": per_year,
        "tiles": [dict({k: v for k, v in res.items() if k != "histogram"}, tile=r["tile"], year=r["year"],
                       aktualitaet=r["aktualitaet"], summary=summarize([res["histogram"]]))
                  for r, res in results],
        "seconds": round(time.time() - t0, 1),
    }
    with open(os.path.join(fdir, "build_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print("per-year spread:")
    for y, s in per_year.items():
        print(f"  {y}: {json.dumps(s, sort_keys=True)}")
    print(f"family: {json.dumps(stats['family'], sort_keys=True)}")
    print(f"samples={stats['samples']} values={stats['total_values']} bytes={stats['total_values']} "
          f"synthetic_dropped={stats['total_synthetic_dropped']} seconds={stats['seconds']}")


if __name__ == "__main__":
    main()
