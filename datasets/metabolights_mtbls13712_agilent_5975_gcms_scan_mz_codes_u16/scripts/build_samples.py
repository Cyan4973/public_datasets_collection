#!/usr/bin/env python3
"""Build MTBLS13712 samples from the locally fetched DATA.MS member ranges.

Per run (one GC-EI-MS injection, one DATA.MS):
  mz_codes_u16            primary   every scan's centroid m/z words (m/z * 20),
                                    scan order, descending m/z within a scan
                                    (as stored)
  scan_pair_counts_u16    auxiliary peaks per scan (scan boundaries of the
                                    primary; includes empty scans)
  scan_retention_ms_u32   auxiliary scan retention time in ms
All written little-endian. The interleaved abundance words are decoded and
checked against the stored TIC but not emitted.
"""
import array
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mtbls13712_gcms as m  # noqa: E402

ID = "metabolights_mtbls13712_agilent_5975_gcms_scan_mz_codes_u16"
SERIES = [
    ("mz_codes_u16", "uint", 16, "primary"),
    ("scan_pair_counts_u16", "uint", 16, "auxiliary"),
    ("scan_retention_ms_u32", "uint", 32, "auxiliary"),
]


def le_bytes(typecode, values):
    a = array.array(typecode, values)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    rows = m.read_members(os.path.join(recipe_dir, "members.tsv"))
    member_dir = os.path.join(data_root, "downloads", ID, "members")
    sample_root = os.path.join(data_root, "samples", ID)
    index_dir = os.path.join(data_root, "index", ID)
    filt_dir = os.path.join(data_root, "filtered", ID)
    for d in [index_dir, filt_dir] + [os.path.join(sample_root, s[0]) for s in SERIES]:
        os.makedirs(d, exist_ok=True)
    assert array.array("H").itemsize == 2 and array.array("I").itemsize == 4

    index_rows = []
    stats = []
    for row in rows:
        run = row["run"]
        try:
            h, scans = m.decode_run(os.path.join(member_dir, f"{run}.datams.zipmember"), row)
        except (m.FormatError, m.IntegrityError) as exc:
            raise SystemExit(f"FATAL: {run}: {exc}")
        ms, npairs, rts = [], [], []
        for rt, masses, _abund in scans:
            ms.extend(masses)
            npairs.append(len(masses))
            rts.append(rt)
        if not ms:
            raise SystemExit(f"FATAL: {run} has no ion peaks")
        payloads = {
            "mz_codes_u16": ("H", ms),
            "scan_pair_counts_u16": ("H", npairs),
            "scan_retention_ms_u32": ("I", rts),
        }
        for sid, kind, width, role in SERIES:
            tc, vals = payloads[sid]
            blob = le_bytes(tc, vals)
            rel = os.path.join("samples", ID, sid, f"{run}.bin")
            tmp = os.path.join(data_root, rel + ".tmp")
            with open(tmp, "wb") as f:
                f.write(blob)
            os.replace(tmp, os.path.join(data_root, rel))
            index_rows.append({
                "dataset_id": ID,
                "series_id": sid,
                "role": role,
                "run": run,
                "sample_path": rel,
                "numeric_kind": kind,
                "bit_width": width,
                "endianness": "little",
                "element_size_bytes": width // 8,
                "sample_size_bytes": len(blob),
                "value_count": len(vals),
                "min": min(vals),
                "max": max(vals),
                "sha256": hashlib.sha256(blob).hexdigest(),
            })
        mod = [0] * 20
        for v in ms:
            mod[v % 20] += 1
        st = {
            "run": run,
            "data_name": h["data_name"],
            "operator": h["operator"],
            "acq_date": h["acq_date"],
            "ms_model": h["ms_model"],
            "method": h["method"],
            "scans": len(scans),
            "empty_scans": sum(1 for n in npairs if n == 0),
            "max_pairs_per_scan": max(npairs),
            "pairs": len(ms),
            "distinct_mz_codes": len(set(ms)),
            "mz_range": [min(ms) / 20.0, max(ms) / 20.0],
            "mz_code_mod20_histogram": mod,
            "rt_ms_range": [rts[0], rts[-1]],
        }
        stats.append(st)
        print(f"built {run}: scans={st['scans']} empty={st['empty_scans']} pairs={st['pairs']} "
              f"distinct={st['distinct_mz_codes']} mz={st['mz_range']}", flush=True)

    tmp = os.path.join(index_dir, "samples.jsonl.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(index_dir, "samples.jsonl"))
    with open(os.path.join(filt_dir, "run_stats.json"), "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=1)
    for sid, _k, _w, role in SERIES:
        rs = [r for r in index_rows if r["series_id"] == sid]
        print(f"series {sid} ({role}): samples={len(rs)} values={sum(r['value_count'] for r in rs)} "
              f"bytes={sum(r['sample_size_bytes'] for r in rs)}")


if __name__ == "__main__":
    main()
