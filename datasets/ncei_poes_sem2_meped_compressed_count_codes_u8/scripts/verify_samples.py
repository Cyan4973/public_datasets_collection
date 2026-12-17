#!/usr/bin/env python3
"""Independent verifier for ncei_poes_sem2_meped_compressed_count_codes_u8.

Re-derives every sample from the downloaded SEM-2 L0b day files with its own
record walk (arithmetic offsets, not the builder's tables or stride slices):

  0-deg  code(jj, k)  = rec[1032 + 152*(jj // 4) + 9*(jj % 4) + k]
  90-deg code(jj, k)  = rec[1068 + 152*(jj // 4) + 9*(jj % 4) + k]
  pad flag            = rec[260 + 204*(jj // 4) + 40*(jj % 4) + 1 + k]   (0-deg)
                        rec[260 + 204*(jj // 4) + 40*(jj % 4) + 10 + k]  (90-deg)

applies the same missing-value policy (drop whole records that fail the frame
checks, have MEPED off or MEPED IFC in progress; drop single readouts whose
pad flag is 1; never substitute), byte-compares each sample, recomputes every
index field, re-derives the skip decisions, rejects constant / short /
low-diversity / duplicate samples and checks the manifest totals.
Usage: verify_samples.py RECIPE_DIR DATA_ROOT
"""
import collections
import datetime as dt
import hashlib
import json
import os
import re
import sys
import tomllib

DATASET_ID = "ncei_poes_sem2_meped_compressed_count_codes_u8"
REC = 2544
NAMES = ["P1", "P2", "P3", "P4", "P5", "P6", "E1", "E2", "E3"]


def fail(msg):
    print("VERIFY FAIL: " + msg, file=sys.stderr)
    sys.exit(1)


def u(b, off, n):
    v = 0
    for x in b[off:off + n]:
        v = v * 256 + x
    return v


def series_spec(series_id):
    m = re.fullmatch(r"meped_tel(0|90)_([ep][1-6])_codes_u8", series_id)
    if not m:
        fail(f"unexpected series id {series_id}")
    return int(m.group(1)), NAMES.index(m.group(2).upper())


def record_usable(rec, year, doy):
    if u(rec, 8, 2) > 7:
        return False
    for jj in range(16):
        if u(rec, 252 + 204 * (jj // 4) + 2 * (jj % 4), 2) != 20 * jj:
            return False
    for g in range(4):
        for x in rec[260 + 204 * g:260 + 204 * g + 160]:
            if x > 1:
                return False
    return rec[10] == 1 and rec[12] != 1


def main():
    recipe_dir, data_root = sys.argv[1], sys.argv[2]
    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as fh:
        manifest = tomllib.load(fh)
    series = {s["id"]: s for s in manifest["series"]}
    primary = [sid for sid, s in series.items() if s.get("role") == "primary"]
    specs = {sid: series_spec(sid) for sid in primary}

    with open(os.path.join(recipe_dir, "sources.tsv"), encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        sources = [dict(zip(hdr, ln.rstrip("\n").split("\t"))) for ln in fh if ln.strip()]
    if len(sources) < 50:
        fail(f"only {len(sources)} pinned satellite-days")

    idx_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(ln) for ln in open(idx_path, encoding="utf-8") if ln.strip()]
    by_key = {}
    for r in index:
        key = (r["series_id"], r["source_file"])
        if key in by_key:
            fail(f"duplicate index row {key}")
        by_key[key] = r
    if set(r["series_id"] for r in index) != set(primary):
        fail(f"index series {sorted(set(r['series_id'] for r in index))} != manifest primary {sorted(primary)}")

    expected_keys = set()
    seen_hashes = {}
    totals = collections.Counter()
    sats_seen = collections.defaultdict(set)
    for src in sources:
        path = os.path.join(data_root, "downloads", DATASET_ID, "bin", src["satellite"], src["file"])
        data = open(path, "rb").read()
        if len(data) != int(src["size_bytes"]) or len(data) % REC or len(data) // REC < 2600:
            fail(f"{path}: size {len(data)} not as pinned / not a multiple of {REC} / < 2600 records")
        if src.get("sha256", "-") not in ("", "-") and hashlib.sha256(data).hexdigest() != src["sha256"]:
            fail(f"{path}: sha256 differs from sources.tsv")
        day = dt.date.fromisoformat(src["date"])
        year, doy = day.year, day.timetuple().tm_yday
        n = len(data) // REC
        streams = {sid: bytearray() for sid in primary}
        drops = {sid: 0 for sid in primary}
        kept = 0
        for r in range(n):
            rec = data[r * REC:(r + 1) * REC]
            if not record_usable(rec, year, doy):
                continue
            kept += 1
            for jj in range(16):
                g, i = divmod(jj, 4)
                for sid in primary:
                    tel, k = specs[sid]
                    flag = rec[260 + 204 * g + 40 * i + (1 if tel == 0 else 10) + k]
                    if flag == 1:
                        drops[sid] += 1
                        continue
                    streams[sid].append(rec[(1032 if tel == 0 else 1068) + 152 * g + 9 * i + k])
        sats_seen[src["satellite"]].add(src["date"][:4])
        for sid in primary:
            codes = bytes(streams[sid])
            hist = collections.Counter(codes)
            key = (sid, src["path"])
            if len(codes) < 1000 or len(hist) < 2:
                if key in by_key:
                    fail(f"{key}: should have been skipped (values={len(codes)}, distinct={len(hist)})")
                continue
            expected_keys.add(key)
            row = by_key.get(key)
            if row is None:
                fail(f"missing sample for {key}")
            out = os.path.join(data_root, row["sample_path"])
            got = open(out, "rb").read()
            if got != codes:
                fail(f"{out}: bytes differ from re-derivation")
            h = hashlib.sha256(codes).hexdigest()
            if h in seen_hashes:
                fail(f"{out}: identical to {seen_hashes[h]}")
            seen_hashes[h] = out
            if len(hist) < 4:
                fail(f"{out}: degenerate, only {len(hist)} distinct codes")
            mode, mode_n = hist.most_common(1)[0]
            tel, k = specs[sid]
            want = {
                "dataset_id": DATASET_ID, "series_id": sid, "numeric_kind": "uint", "bit_width": 8,
                "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": len(codes),
                "value_count": len(codes), "satellite": src["satellite"], "date": src["date"],
                "source_file": src["path"], "telescope_deg": tel, "channel": NAMES[k],
                "records_in_file": n, "records_kept": kept, "values_dropped_mdf": drops[sid],
                "min": min(codes), "max": max(codes), "distinct": len(hist), "mode_value": mode,
                "mode_share": round(mode_n / len(codes), 6), "sha256": h,
            }
            for f, v in want.items():
                if row.get(f) != v:
                    fail(f"{out}: index field {f}={row.get(f)!r}, expected {v!r}")
            if os.path.getsize(out) != len(codes):
                fail(f"{out}: size mismatch")
            totals[(sid, "n")] += 1
            totals[(sid, "b")] += len(codes)
    extra = set(by_key) - expected_keys
    if extra:
        fail(f"index rows without a re-derived sample: {sorted(extra)[:3]}")
    for sid in primary:
        s = series[sid]
        if s["sample_count"] != totals[(sid, "n")] or s["total_size_bytes"] != totals[(sid, "b")]:
            fail(f"{sid}: manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                 f"!= realized {totals[(sid, 'n')]}/{totals[(sid, 'b')]}")
    # no stray files under the samples tree
    root = os.path.join(data_root, "samples", DATASET_ID)
    on_disk = set()
    for dp, _, fns in os.walk(root):
        for fn in fns:
            on_disk.add(os.path.relpath(os.path.join(dp, fn), data_root))
    if on_disk != {r["sample_path"] for r in index}:
        fail("samples tree and index disagree")
    total_bytes = sum(totals[(sid, "b")] for sid in primary)
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    if len(sats_seen) < 6:
        fail(f"expected 6 SEM-2 satellites, saw {sorted(sats_seen)}")
    print(f"verify ok: {len(index)} samples, {total_bytes} bytes, {len(primary)} primary series, "
          f"{len(sources)} satellite-days from {len(sats_seen)} satellites")


if __name__ == "__main__":
    main()
