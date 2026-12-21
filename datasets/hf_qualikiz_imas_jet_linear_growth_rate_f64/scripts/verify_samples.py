"""Independent verification of the QuaLiKiz growth-rate / frequency samples.

Re-reads the pinned footer, re-checks the pinned chunk plan against it,
re-decodes every downloaded column chunk, re-checks evaluation alignment with
its own loop, and compares each sample file byte-for-byte with the decoded
column. Recomputes every index field, rejects constant or degenerate samples
and checks the manifest's per-series sample_count / total_size_bytes.
"""

import argparse
import hashlib
import json
import math
import os
import struct
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import qlk  # noqa: E402

REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count", "float_format"]


def fail(msg):
    print(f"VERIFY FAILED: {msg}", file=sys.stderr)
    sys.exit(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    root = a.data_root
    ds = qlk.DATASET_ID

    meta = qlk.load_footer(os.path.join(a.downloads, "output_IMAS_test.footer.bin"))
    layout = qlk.check_meta(meta)
    plan = qlk.read_plan(a.plan)
    qlk.compare_plan(layout, plan)
    by_key = {(r["row_group"], r["column"]): r for r in plan}

    # evaluation alignment, re-derived with an explicit running counter
    first_eval = {}
    for rg in qlk.ALIGN_ROW_GROUPS:
        prow = by_key[(rg, qlk.ALIGN_COLUMN)]
        vals, _ = qlk.decode_plan_chunk(os.path.join(a.downloads, prow["local_name"]), prow)
        expected_first = sum(layout[k]["rows"] for k in range(rg)) // qlk.NK
        if len(vals) != layout[rg]["rows"] or len(vals) % qlk.NK:
            fail(f"rg {rg}: index length {len(vals)}")
        e = expected_first
        for start in range(0, len(vals), qlk.NK):
            block = vals[start:start + qlk.NK]
            if block.count(e) != qlk.NK:
                fail(f"rg {rg}: rows {start}..{start + qlk.NK - 1} are not one whole evaluation {e}")
            e += 1
        first_eval[rg] = (expected_first, len(vals) // qlk.NK)

    idx_path = os.path.join(root, "index", ds, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path) if l.strip()]
    expected_keys = [(sid, rg) for sid, (_, rgs) in qlk.SERIES.items() for rg in rgs]
    got_keys = [(r["series_id"], r["row_group"]) for r in rows]
    if got_keys != expected_keys:
        fail(f"index rows {got_keys[:3]}... do not match the selection {expected_keys[:3]}...")

    totals = {}
    for r in rows:
        for k in REQUIRED:
            if k not in r:
                fail(f"index row lacks {k}: {r}")
        sid, rg = r["series_id"], r["row_group"]
        col = qlk.SERIES[sid][0]
        if (r["dataset_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"],
                r["float_format"], r["source_column"]) != (ds, "float", 64, "little", 8, "ieee754", col):
            fail(f"index row type fields wrong: {r}")
        rel = os.path.join("samples", ds, sid, f"rg{rg:03d}.bin")
        if r["sample_path"] != rel:
            fail(f"sample_path {r['sample_path']} != {rel}")
        data = open(os.path.join(root, rel), "rb").read()
        prow = by_key[(rg, col)]
        vals, _ = qlk.decode_plan_chunk(os.path.join(a.downloads, prow["local_name"]), prow)
        n = len(vals)
        if len(data) != 8 * n:
            fail(f"{rel}: {len(data)} bytes for {n} values")
        decoded = struct.pack(f"<{n}d", *vals)
        if decoded != data:
            fail(f"{rel}: bytes differ from the decoded source column")
        stored = struct.unpack(f"<{n}d", data)
        zeros = negz = neg = 0
        lo, hi = math.inf, -math.inf
        for x in stored:
            if not math.isfinite(x):
                fail(f"{rel}: non-finite value")
            if x == 0.0:
                zeros += 1
                if math.copysign(1.0, x) < 0:
                    negz += 1
            elif x < 0:
                neg += 1
            lo = x if x < lo else lo
            hi = x if x > hi else hi
        if lo == hi:
            fail(f"{rel}: constant sample")
        if zeros / n >= 0.999:
            fail(f"{rel}: degenerate ({zeros / n:.4f} zeros)")
        if col == "growth_rate_norm_0" and neg:
            fail(f"{rel}: {neg} negative growth rates")
        if len(set(stored)) < 1000:
            fail(f"{rel}: only {len(set(stored))} distinct values")
        fe, nev = first_eval[rg]
        exp = {
            "sample_size_bytes": len(data), "value_count": n, "first_evaluation_index": fe,
            "evaluation_count": nev, "wavenumbers_per_evaluation": qlk.NK,
            "zero_fraction": round(zeros / n, 6), "negative_zero_count": negz,
            "min": lo, "max": hi, "sha256": hashlib.sha256(data).hexdigest(),
        }
        for k, v in exp.items():
            if r.get(k) != v:
                fail(f"{rel}: index {k}={r.get(k)!r} != recomputed {v!r}")
        if nev * qlk.NK != n:
            fail(f"{rel}: {n} values is not {nev} whole evaluations")
        t = totals.setdefault(sid, [0, 0, 0])
        t[0] += 1
        t[1] += len(data)
        t[2] += n
        print(f"ok {rel} values={n} zeros={zeros / n:.4f} min={lo!r} max={hi!r}", flush=True)

    # no stray files in the sample directories
    for sid in qlk.SERIES:
        sdir = os.path.join(root, "samples", ds, sid)
        files = sorted(f for f in os.listdir(sdir))
        want = sorted(f"rg{rg:03d}.bin" for rg in qlk.SERIES[sid][1])
        if files != want:
            fail(f"{sdir}: unexpected files {sorted(set(files) ^ set(want))}")

    man = tomllib.load(open(a.manifest, "rb"))
    if man["dataset_id"] != ds:
        fail("manifest dataset_id")
    mseries = {s["id"]: s for s in man["series"]}
    if set(mseries) != set(qlk.SERIES):
        fail(f"manifest series {sorted(mseries)} != {sorted(qlk.SERIES)}")
    for sid, (cnt, nbytes, nvals) in totals.items():
        s = mseries[sid]
        if s["sample_count"] != cnt or s["total_size_bytes"] != nbytes:
            fail(f"manifest {sid}: sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                 f"!= realized {cnt}/{nbytes}")
        if (s["numeric_kind"], s["bit_width"], s["endianness"], s["role"]) != ("float", 64, "little", "primary"):
            fail(f"manifest {sid}: type/role fields")
        print(f"series_ok {sid} samples={cnt} bytes={nbytes} values={nvals}")
    total = sum(t[1] for t in totals.values())
    if total > 1_000_000_000:
        fail(f"primary output {total} bytes exceeds 1 GB")
    print(f"verify_ok samples={len(rows)} primary_bytes={total}")


if __name__ == "__main__":
    try:
        main()
    except (qlk.QlkError, qlk.pq.ParquetError) as e:
        fail(str(e))
