"""Independent verifier for rwth_mobile2mobile_android_battery_state_of_charge_pct_u8.

Re-derives every sample from the local downloads without calling the build code
(rwth_soc.py):

  * release 2026-04: the pinned 33-member zip (size, member list);
  * release 2026-04-09: the 204 range-fetched parquet files, each re-checked
    against members_r2.tsv (exact size and recomputed CRC32).

For every device it walks the parquet footer itself, checks the release's
schema (SOC physical type, TIMESTAMP unit read from the logical type), proves
`kind` == 'cycling' per row group from footer statistics (release 2), decodes
timestamp and state_of_charge with the low-level minipq page reader, and
cross-checks the decoded values of every row group against the writer's column
statistics (SOC min/max/null_count, timestamp min/max). It then re-applies the
row/device policy with its own implementation (set membership for valid SOC,
timestamp -> value-set map for duplicates), compares bytes, index rows
(including release and dropped-row counts) and the manifest totals, and rejects
constant samples, extra or missing files.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import io
import json
import os
import struct
import sys
import tomllib
import zipfile
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import minipq  # noqa: E402

DATASET_ID = "rwth_mobile2mobile_android_battery_state_of_charge_pct_u8"
SERIES_ID = "state_of_charge_u8"
R1, R2 = "2026-04", "2026-04-09"
R1_ZIP_SIZE = 76_060_541
R1_N = 33
R2_N = 204
R2_DIR = "r2026-04-09"
LAYOUT = {R1: (2, "q", 3, False), R2: (5, "d", 2, True)}  # soc type, struct fmt, unit field id, kind
UNIT_NS = {1: 1_000_000, 2: 1_000, 3: 1}
SENTINEL = -(2 ** 31)
VALID = set(range(101))
BOUNDARY_NS = 1_775_001_600 * 1_000_000_000  # 2026-04-01T00:00:00Z: releases are time-disjoint here
MIN_ROWS = 1000
MAX_MISSING_SHARE = 0.01
FLOOR_TOTAL_VALUES = 10_000
FLOOR_MEDIAN_VALUES = 1_000
INDEX_KEYS = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count", "release"}
FORBIDDEN_INDEX_KEYS = {"cell_id", "manufacturer", "model", "latitude", "longitude", "location", "user", "user_id"}


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


class Excluded(Exception):
    pass


def chunk_meta(rg_raw, name):
    for cc in rg_raw[1]:
        if b".".join(cc[3][3]).decode() == name:
            return cc[3]
    fail(f"row group lacks column {name}")


def derive(pq, label, release):
    """Return (sample bytes, dropped counts, first/last ns) or raise Excluded."""
    soc_type, fmt, unit_fid, has_kind = LAYOUT[release]
    meta, _ = minipq.read_footer(pq, len(pq))
    leaves = minipq.schema_leaves(meta)
    els = {el[4]: el for el in meta[2][1:]}
    if leaves.get("timestamp", {}).get("type") != 2 or leaves.get("state_of_charge", {}).get("type") != soc_type:
        fail(f"{label}: schema differs from the release {release} layout")
    if unit_fid not in els[b"timestamp"].get(10, {}).get(8, {}).get(2, {}):
        fail(f"{label}: timestamp unit differs from the release {release} layout")
    if has_kind != ("kind" in leaves):
        fail(f"{label}: kind column presence differs from the release {release} layout")
    fh = io.BytesIO(pq)
    rows = []
    for rg_raw, rg in zip(meta[4], minipq.row_groups(meta)):
        if has_kind:
            ks = chunk_meta(rg_raw, "kind").get(12, {})
            if not (ks.get(3) == 0 and ks.get(5) == ks.get(6) == b"cycling"):
                raise Excluded(f"kind statistics {ks}")
        _, tdefs, traw = minipq.read_fixed_column(fh, rg["columns"]["timestamp"], leaves["timestamp"])
        if leaves["timestamp"]["max_def"] and 0 in tdefs:
            raise Excluded("null timestamps")
        t = struct.unpack(f"<{len(traw) // 8}q", traw)
        _, sdefs, sraw = minipq.read_fixed_column(fh, rg["columns"]["state_of_charge"], leaves["state_of_charge"])
        present = list(struct.unpack(f"<{len(sraw) // 8}{fmt}", sraw))
        if not leaves["state_of_charge"]["max_def"]:
            sdefs = b"\x01" * len(present)
        if len(t) != rg["num_rows"] or len(sdefs) != rg["num_rows"]:
            fail(f"{label}: row-group length mismatch")
        # writer statistics (3 null_count, 5 max_value, 6 min_value)
        ss = chunk_meta(rg_raw, "state_of_charge").get(12, {})
        nnull = len(sdefs) - len(present)
        if ss.get(3, 0) != nnull:
            fail(f"{label}: decoded {nnull} SOC nulls, writer statistics say {ss.get(3)}")
        if present and 5 in ss and 6 in ss:
            smax, smin = struct.unpack("<" + fmt, ss[5])[0], struct.unpack("<" + fmt, ss[6])[0]
            if (smin, smax) != (min(present), max(present)):
                fail(f"{label}: SOC min/max {min(present)}/{max(present)} != writer statistics {smin}/{smax}")
        ts_st = chunk_meta(rg_raw, "timestamp").get(12, {})
        if 5 in ts_st and 6 in ts_st and t:
            if (struct.unpack("<q", ts_st[6])[0], struct.unpack("<q", ts_st[5])[0]) != (min(t), max(t)):
                fail(f"{label}: timestamp min/max differ from writer statistics")
        it = iter(present)
        rows.extend(zip(t, (next(it) if d else None for d in sdefs)))
    if len(rows) != meta[3]:
        fail(f"{label}: decoded {len(rows)} rows, footer says {meta[3]}")
    tmin, tmax = min(t for t, _ in rows) * UNIT_NS[unit_fid], max(t for t, _ in rows) * UNIT_NS[unit_fid]
    if (release == R1 and tmax >= BOUNDARY_NS) or (release == R2 and tmin < BOUNDARY_NS):
        fail(f"{label}: release {release} rows cross the 2026-04-01 boundary (rows would repeat across releases)")
    nulls = sum(v is None for _, v in rows)
    sentinel = sum(v == SENTINEL for _, v in rows if v is not None)
    if (nulls + sentinel) / len(rows) > MAX_MISSING_SHARE:
        raise Excluded(f"missing share {(nulls + sentinel) / len(rows):.4f}")
    by_ts = collections.defaultdict(set)
    valid = 0
    for t, v in rows:
        if v is None or v == SENTINEL:
            continue
        if v not in VALID or (isinstance(v, float) and not v.is_integer()):
            raise Excluded(f"invalid SOC {v!r}")
        by_ts[t].add(int(v))
        valid += 1
    if any(len(s) > 1 for s in by_ts.values()):
        raise Excluded("conflicting duplicate timestamps")
    keys = sorted(by_ts)
    if len(keys) < MIN_ROWS:
        raise Excluded(f"rows {len(keys)}")
    data = bytes(next(iter(by_ts[t])) for t in keys)
    if len(set(data)) < 2:
        raise Excluded("constant")
    mult = UNIT_NS[unit_fid]
    return data, (nulls, sentinel, valid - len(keys)), keys[0] * mult, keys[-1] * mult


def members(a):
    """Yield (release, name, parquet bytes) after re-checking the pinned inputs."""
    if os.path.getsize(a.zip) != R1_ZIP_SIZE:
        fail("release-1 zip size differs from the pinned snapshot")
    with open(a.members, encoding="utf-8") as fh:
        next(fh)
        pinned = {line.split("\t")[0] for line in fh if line.strip()}
    with zipfile.ZipFile(a.zip) as zf:
        names = sorted(zf.namelist())
        if set(names) != pinned or len(names) != R1_N:
            fail("release-1 zip member list differs from members.tsv")
        for name in names:
            yield R1, name, zf.read(name)
    with open(a.members_r2, encoding="utf-8") as fh:
        next(fh)
        table = [line.rstrip("\n").split("\t") for line in fh if line.strip()]
    if len(table) != R2_N:
        fail(f"members_r2.tsv lists {len(table)} members")
    if sorted(os.listdir(a.r2_dir)) != sorted(t[0] for t in table):
        fail("release-2 download directory does not hold exactly the pinned members")
    for name, _, size, crc in table:
        with open(os.path.join(a.r2_dir, name), "rb") as fh:
            pq = fh.read()
        if len(pq) != int(size) or zlib.crc32(pq) != int(crc, 16):
            fail(f"{name}: release-2 member size/CRC32 differs from members_r2.tsv")
        yield R2, name, pq


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", required=True)
    ap.add_argument("--members", required=True)
    ap.add_argument("--r2-dir", required=True)
    ap.add_argument("--members-r2", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    data_root = os.path.abspath(a.data_root)

    rows = [json.loads(line) for line in open(a.index, encoding="utf-8") if line.strip()]
    by_path = {}
    for r in rows:
        missing = INDEX_KEYS - r.keys()
        if missing:
            fail(f"index row lacks {sorted(missing)}")
        if FORBIDDEN_INDEX_KEYS & r.keys():
            fail(f"index row carries identifying fields {sorted(FORBIDDEN_INDEX_KEYS & r.keys())}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 8, "little", 1):
            fail(f"index row has wrong type fields: {r}")
        if r["sample_path"] in by_path:
            fail(f"duplicate index path {r['sample_path']}")
        by_path[r["sample_path"]] = r

    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = {os.path.relpath(os.path.join(out_dir, f), data_root) for f in os.listdir(out_dir)}
    if on_disk != set(by_path):
        fail(f"sample files and index differ: {sorted(on_disk ^ set(by_path))[:5]}")

    expected_paths = set()
    sizes = {R1: [], R2: []}
    excluded = collections.Counter()
    dropped = collections.Counter()
    shares = []
    global_counts = collections.Counter()
    for release, name, pq in members(a):
        try:
            data, (nn, ns, nd), first, last = derive(pq, name, release)
        except Excluded as exc:
            excluded[release] += 1
            print(f"excluded r{release} {name}: {exc}")
            continue
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, f"r{release}__{name[: -len('.parquet')]}.bin")
        expected_paths.add(rel)
        r = by_path.get(rel)
        if r is None:
            fail(f"kept member r{release} {name} has no index row")
        with open(os.path.join(data_root, rel), "rb") as fh:
            got = fh.read()
        if got != data:
            fail(f"{rel}: bytes differ from the re-derived timestamp-sorted state_of_charge")
        if r["value_count"] != len(data) or r["sample_size_bytes"] != len(data) or r["release"] != release:
            fail(f"{rel}: index sizes/release wrong")
        if (r.get("dropped_null_rows"), r.get("dropped_sentinel_rows"), r.get("dropped_duplicate_rows")) != (nn, ns, nd):
            fail(f"{rel}: index dropped-row counts differ from re-derived ({nn}, {ns}, {nd})")
        if (r.get("first_timestamp_ns"), r.get("last_timestamp_ns")) != (first, last):
            fail(f"{rel}: index first/last timestamp differ")
        if r.get("sha256") != hashlib.sha256(data).hexdigest():
            fail(f"{rel}: index sha256 wrong")
        dropped.update(null=nn, sentinel=ns, duplicate=nd)
        cnt = collections.Counter(data)
        shares.append((cnt.most_common(1)[0][1] / len(data), f"r{release}__{name[:8]}"))
        global_counts.update(cnt)
        sizes[release].append(len(data))
    if expected_paths != set(by_path):
        fail("index lists samples that the exclusion rule does not keep (or vice versa)")

    allsizes = sorted(sizes[R1] + sizes[R2])
    total = sum(allsizes)
    k = len(allsizes)
    median = allsizes[k // 2] if k % 2 else (allsizes[k // 2 - 1] + allsizes[k // 2]) / 2
    if total < FLOOR_TOTAL_VALUES or median < FLOOR_MEDIAN_VALUES:
        fail(f"below floor: total={total} median={median}")
    if len(global_counts) < 50:
        fail(f"series is degenerate: only {len(global_counts)} distinct SOC values overall")

    man = tomllib.loads(open(a.manifest, encoding="utf-8").read())
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly one primary series state_of_charge_u8")
    if prim[0]["sample_count"] != k or prim[0]["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes ({prim[0]['sample_count']}/{prim[0]['total_size_bytes']}) "
             f"!= realized ({k}/{total})")

    shares.sort(reverse=True)
    sh = sorted(s for s, _ in shares)
    print("most-common-value share per sample (top 10): " + ", ".join(f"{n}={s:.3f}" for s, n in shares[:10]))
    print("most-common-value share quantiles: " + ", ".join(
        f"q{q}={sh[min(k - 1, int(q / 100 * (k - 1) + 0.5))]:.3f}" for q in (0, 10, 25, 50, 75, 90, 100)))
    print(f"samples with most-common share >= 0.8: {sum(1 for s in sh if s >= 0.8)} of {k}")
    for rel_ in (R1, R2):
        print(f"release {rel_}: kept={len(sizes[rel_])} excluded={excluded[rel_]} values={sum(sizes[rel_])}")
    print(f"dropped rows in kept devices: {dict(dropped)}")
    print(f"verify ok: samples={k} total_values={total} median={median} min={allsizes[0]} "
          f"max={allsizes[-1]} distinct_values_overall={len(global_counts)}")


if __name__ == "__main__":
    try:
        main()
    except (minipq.ParquetError, minipq.ThriftError, zipfile.BadZipFile, OSError) as exc:
        fail(str(exc))
