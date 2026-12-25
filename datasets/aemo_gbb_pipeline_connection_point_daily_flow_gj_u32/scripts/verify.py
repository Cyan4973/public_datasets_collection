"""Independent verification for aemo_gbb_pipeline_connection_point_daily_flow_gj_u32.

Does NOT import gbb_common/build. Re-derives every sample from the local zips
through a separate decode path: central-directory lookup + one-shot raw
deflate (zlib, CRC32 and size checked against the central directory), then
csv.DictReader over the decoded text, exact digit-wise TJ -> GJ parsing, the
same policy (Quality OK only, GasDate <= 2026-11-30, latest LastUpdated wins,
ties to the later file, constant/empty point series excluded, pinned greedy
mirror-duplicate exclusion re-implemented on date-keyed dicts and matched
against ingest_stats.json; no two output samples may be mirror duplicates or
byte-identical). Byte-compares
every sample, checks the index fields, and rejects degenerate output.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import struct
import sys
import tomllib
import zlib

DATASET_ID = "aemo_gbb_pipeline_connection_point_daily_flow_gj_u32"
SERIES_ID = "connection_point_daily_flow_gj_u32"
CUTOFF = (2026, 11, 30)
ZIPS = ["GasBBPipelineConnectionFlow_2018_2023.zip", "GasBBPipelineConnectionFlow_2023_2028.zip"]
COLUMNS = ["GasDate", "FacilityName", "FacilityId", "ConnectionPointName", "ConnectionPointId",
           "ActualQuantity", "FlowDirection", "State", "LocationName", "LocationId", "Quality", "LastUpdated"]


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def inflate_single_member(path: str) -> str:
    data = open(path, "rb").read()
    eocd = data.rfind(b"PK\x05\x06")
    if eocd < 0:
        fail(f"{path}: no end-of-central-directory record")
    n_entries, cd_size, cd_off = struct.unpack("<HII", data[eocd + 10:eocd + 20])
    if n_entries != 1:
        fail(f"{path}: {n_entries} zip entries, expected 1")
    cd = data[cd_off:cd_off + cd_size]
    if cd[:4] != b"PK\x01\x02":
        fail(f"{path}: bad central directory")
    method, = struct.unpack("<H", cd[10:12])
    crc, csize, usize = struct.unpack("<III", cd[16:28])
    nlen, xlen, clen = struct.unpack("<HHH", cd[28:34])
    lho, = struct.unpack("<I", cd[42:46])
    cd_extra = cd[46 + nlen:46 + nlen + xlen]
    if 0xFFFFFFFF in (csize, usize, lho):  # zip64 extra field
        pos = 0
        vals = []
        while pos + 4 <= len(cd_extra):
            hid, hlen = struct.unpack("<HH", cd_extra[pos:pos + 4])
            if hid == 1:
                body = cd_extra[pos + 4:pos + 4 + hlen]
                vals = list(struct.unpack(f"<{hlen // 8}Q", body[:hlen // 8 * 8]))
            pos += 4 + hlen
        if usize == 0xFFFFFFFF:
            usize = vals.pop(0)
        if csize == 0xFFFFFFFF:
            csize = vals.pop(0)
        if lho == 0xFFFFFFFF:
            lho = vals.pop(0)
    if method != 8:
        fail(f"{path}: compression method {method}, expected deflate")
    if data[lho:lho + 4] != b"PK\x03\x04":
        fail(f"{path}: bad local header")
    lnl, lxl = struct.unpack("<HH", data[lho + 26:lho + 30])
    start = lho + 30 + lnl + lxl
    raw = zlib.decompress(data[start:start + csize], -15)
    if len(raw) != usize or (zlib.crc32(raw) & 0xFFFFFFFF) != crc:
        fail(f"{path}: inflated size/CRC mismatch")
    return raw.decode("utf-8")


def gj(text: str, where: str) -> int:
    whole, dot, frac = text.partition(".")
    if dot != "." or len(frac) != 3 or not whole.isdigit() or not frac.isdigit() or not whole.isascii():
        fail(f"{where}: ActualQuantity {text!r} not a non-negative 3-decimal value")
    v = int(whole) * 1000 + int(frac)
    if v > 0xFFFFFFFF:
        fail(f"{where}: {text!r} exceeds uint32")
    return v


def mirror_match(c: dict, k: dict):
    """Return (shared, informative, equal) if candidate c is a mirror duplicate of k, else None.

    (a) shared days >= 0.90 * len(c); (b) informative (c or k non-zero) shared
    days >= 30; (c) equal on >= 99 % of informative days. Integer arithmetic.
    """
    nc = len(c)
    shared = c.keys() & k.keys()
    if 10 * len(shared) < 9 * nc:
        return None
    limit = min(nc, len(k))  # informative days can never exceed this
    inf = diff = 0
    for day in shared:
        a, b = c[day], k[day]
        if a == 0 and b == 0:
            continue
        inf += 1
        if a != b:
            diff += 1
            if diff * 100 > limit:
                return None
    if inf < 30 or 100 * (inf - diff) < 99 * inf:
        return None
    return len(shared), inf, inf - diff


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    root = args.data_root

    best: dict[tuple[int, str], dict[tuple[int, int, int], tuple]] = {}
    for fi, zname in enumerate(ZIPS):
        text = inflate_single_member(os.path.join(root, "downloads", DATASET_ID, zname))
        reader = csv.DictReader(io.StringIO(text, newline=""))
        if [c.lstrip("\ufeff") for c in (reader.fieldnames or [])] != COLUMNS:
            fail(f"{zname}: header {reader.fieldnames}")
        reader.fieldnames = COLUMNS
        nrows = 0
        for r in reader:
            nrows += 1
            where = f"{zname}:{nrows + 1}"
            if None in r or any(v is None for v in r.values()):
                fail(f"{where}: wrong field count")
            y, m, d = (int(p) for p in r["GasDate"].split("/"))
            date = (y, m, d)
            if date > CUTOFF:
                continue
            q = r["Quality"]
            if q not in ("OK", "NIL"):
                fail(f"{where}: Quality {q!r}")
            fd = r["FlowDirection"]
            if fd not in ("DELIVERY", "RECEIPT"):
                fail(f"{where}: FlowDirection {fd!r}")
            val = gj(r["ActualQuantity"], where) if q == "OK" else None
            key = (int(r["ConnectionPointId"]), fd)
            cand = (r["LastUpdated"], fi, val)
            slot = best.setdefault(key, {})
            old = slot.get(date)
            if old is None or (cand[0], cand[1]) > (old[0], old[1]):
                slot[date] = cand
        print(f"decoded {zname}: {nrows} rows")

    series: dict[tuple[int, str], dict[tuple[int, int, int], int]] = {}
    for (cpid, fd), slot in best.items():
        ser = {day: rec[2] for day, rec in slot.items() if rec[2] is not None}
        if len(set(ser.values())) < 2:
            continue
        series[(cpid, fd)] = ser

    # Mirror-duplicate exclusion, re-implemented on date-keyed dicts.
    order = sorted(series, key=lambda key: (-len(series[key]), key[0], key[1]))
    kept_keys: list[tuple[int, str]] = []
    my_dropped: dict[tuple[int, str], tuple] = {}
    for ck in order:
        c = series[ck]
        for kk in kept_keys:
            r = mirror_match(c, series[kk])
            if r is not None:
                my_dropped[ck] = (kk,) + r
                break
        else:
            kept_keys.append(ck)

    stats = json.load(open(os.path.join(root, "filtered", DATASET_ID, "ingest_stats.json")))
    theirs = {(d["connection_point_id"], d["flow_direction"]): d for d in stats["excluded_mirror_duplicates"]}
    if set(theirs) != set(my_dropped):
        fail(f"mirror-duplicate set differs: only_build={sorted(set(theirs) - set(my_dropped))[:5]} "
             f"only_verify={sorted(set(my_dropped) - set(theirs))[:5]}")
    for key, (kk, shared, inf, eq) in my_dropped.items():
        d = theirs[key]
        dup = (d["duplicate_of"]["connection_point_id"], d["duplicate_of"]["flow_direction"])
        if (dup, d["shared_days"], d["informative_days"], d["equal_days"], d["value_count"]) != \
                (kk, shared, inf, eq, len(series[key])) or abs(d["equal_fraction"] - eq / inf) > 1e-6:
            fail(f"mirror-duplicate record differs for {key}: {d} vs {(kk, shared, inf, eq)}")
    if stats.get("excluded_mirror_duplicates_count") != len(my_dropped):
        fail("excluded_mirror_duplicates_count mismatch")
    if stats.get("excluded_mirror_duplicates_values") != sum(len(series[k]) for k in my_dropped):
        fail("excluded_mirror_duplicates_values mismatch")

    expected: dict[str, bytes] = {}
    for (cpid, fd) in kept_keys:
        ser = series[(cpid, fd)]
        vals = [ser[day] for day in sorted(ser)]
        expected[f"{cpid}_{fd.lower()}.bin"] = struct.pack(f"<{len(vals)}I", *vals)

    # Explicit pairwise check: no two output samples are mirror duplicates in either direction.
    for i, xk in enumerate(kept_keys):
        x = series[xk]
        for yk in kept_keys[i + 1:]:
            y = series[yk]
            if mirror_match(x, y) is not None or mirror_match(y, x) is not None:
                fail(f"output samples {xk} and {yk} are mirror duplicates")
    print(f"mirror dedup ok: dropped={len(my_dropped)} kept={len(kept_keys)}")

    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(line) for line in open(idx_path)]
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(os.listdir(sample_dir))
    if on_disk != sorted(expected):
        missing = sorted(set(expected) - set(on_disk))[:5]
        extra = sorted(set(on_disk) - set(expected))[:5]
        fail(f"sample set differs: missing={missing} extra={extra}")
    if sorted(os.path.basename(r["sample_path"]) for r in index) != on_disk:
        fail("index rows do not match sample files one-to-one")

    seen_bytes: dict[bytes, str] = {}
    total_bytes = total_values = 0
    counts = []
    gmax = 0
    for r in index:
        name = os.path.basename(r["sample_path"])
        exp = expected[name]
        got = open(os.path.join(root, r["sample_path"]), "rb").read()
        if got != exp:
            fail(f"{name}: bytes differ from independent re-derivation")
        if got in seen_bytes:
            fail(f"{name}: byte-identical to {seen_bytes[got]}")
        seen_bytes[got] = name
        n = len(got) // 4
        vals = struct.unpack(f"<{n}I", got)
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4),
                     ("sample_size_bytes", len(got)), ("value_count", n),
                     ("min", min(vals)), ("max", max(vals)), ("distinct_values", len(set(vals)))):
            if r.get(k) != v:
                fail(f"{name}: index {k}={r.get(k)!r} expected {v!r}")
        if r["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{name}":
            fail(f"{name}: sample_path {r['sample_path']}")
        if len(set(vals)) < 2:
            fail(f"{name}: constant sample")
        if r["span_days"] - n != r["missing_days"] or r["missing_days"] < 0:
            fail(f"{name}: inconsistent span/missing days")
        total_bytes += len(got)
        total_values += n
        counts.append(n)
        gmax = max(gmax, max(vals))

    counts.sort()
    m = len(counts)
    median = counts[m // 2] if m % 2 else (counts[m // 2 - 1] + counts[m // 2]) / 2
    if total_values < 10_000:
        fail(f"only {total_values} values")
    if median < 1000:
        fail(f"median sample length {median} < 1000")
    if m < 50:
        fail(f"only {m} samples")
    if gmax <= 65535:
        fail("no value above the uint16 range; uint32 would be a gratuitous widening")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")

    with open(os.path.join(args.recipe_dir, "manifest.toml"), "rb") as fh:
        manifest = tomllib.load(fh)
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail(f"manifest must declare exactly the one series {SERIES_ID}")
    s = series[0]
    if s["sample_count"] != m:
        fail(f"manifest sample_count {s['sample_count']} != {m}")
    if s["total_size_bytes"] != total_bytes:
        fail(f"manifest total_size_bytes {s['total_size_bytes']} != {total_bytes}")
    print(f"verify ok: samples={m} values={total_values} bytes={total_bytes} median={median} "
          f"min_len={counts[0]} max_len={counts[-1]} max_gj={gmax}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
