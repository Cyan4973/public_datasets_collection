"""RWTH Mobile2Mobile Android battery state of charge -> per-device uint8 samples.

Two period releases of the same dataset (DOI 10.18154/RWTH-2025-00754):

  release "2026-04"     record 1002905, data 14.01.2026-15.04.2026, 33 devices,
                        76 MB deflated zip, downloaded whole.
                        state_of_charge INT64, timestamp TIMESTAMP(NANOS).
  release "2026-04-09"  record 1044735 (DOI 10.18154/RWTH-2026-09770), data
                        16.04.2026-30.09.2026, 972 devices in a 7.18 GB zip64 of
                        STORED members. Only the pinned archive-order prefix of
                        members whose bytes end at or below offset 1,500,000,000
                        (204 members, members_r2.tsv) is range-fetched.
                        state_of_charge nullable DOUBLE (whole numbers),
                        timestamp TIMESTAMP(MICROS), many row groups, plus a
                        string column `kind` that must be 'cycling'.

Subcommands
  check-zip   validate the release-1 zip against members.tsv
  r2-plan     validate the release-2 zip tail (central directory), re-apply the
              selection rule, compare with members_r2.tsv, print byte ranges
  r2-extract  validate fetched release-2 member segments (local header, data
              descriptor, CRC32, PAR1) and store them as <hash>.parquet
  build       decode every member, emit one uint8 sample per kept device

Pure standard library (Python >= 3.14 for compression.zstd). All parquet
decoding goes through scripts/minipq.py.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import io
import json
import math
import os
import re
import struct
import sys
import zipfile
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import minipq  # noqa: E402

DATASET_ID = "rwth_mobile2mobile_android_battery_state_of_charge_pct_u8"
SERIES_ID = "state_of_charge_u8"

R1 = "2026-04"
R1_ZIP_NAME = "Dataset_from_Mobile_Battery_Data_Explorer_2026-04.zip"
R1_ZIP_SIZE = 76_060_541
R1_CD_OFFSET = 76_057_681  # central directory start (from the end-of-central-directory record)
R1_CD_SHA256 = "d60a32c002df2731d74b18f0e00f683d21f36eb58e6a6185f3fa224a4bc5e821"
R1_N_MEMBERS = 33

R2 = "2026-04-09"
R2_ZIP_NAME = "Dataset_from_Mobile_Battery_Data_Explorer_2026-04_2026-09.zip"
R2_ZIP_SIZE = 7_184_974_670
R2_CD_OFFSET = 7_184_882_832
R2_CD_SIZE = 91_740
R2_TAIL_SHA256 = "629e93708ce12ca581acfbd761e8b2e9e425c7bdf182a9fe5d22cdd26e439478"  # bytes CD_OFFSET..EOF
R2_N_TOTAL = 972
R2_SELECT_END = 1_500_000_000  # keep members whose local header + data + descriptor end <= this offset
R2_N_SELECTED = 204
R2_FIRST = "0063712b15b4f81493695a321575201f.parquet"
R2_LAST = "3659e714"  # prefix of the last selected member (sanity check)
R2_DIR = "r2026-04-09"

# The releases are time-disjoint at this instant (2026-04-01T00:00:00Z): every
# release-1 timestamp is before it, every release-2 timestamp at or after it
# (asserted; device hashes recur across releases, so this proves no row is
# emitted twice). The record texts state 15.04 / 16.04, the data itself splits here.
RELEASE_BOUNDARY_NS = 1_775_001_600 * 1_000_000_000

MIN_ROWS = 1000
MAX_MISSING_SHARE = 0.01  # null + sentinel rows above this share exclude the device
ANDROID_UNKNOWN = -2147483648  # Integer.MIN_VALUE: BatteryManager "property unknown"
MEMBER_RE = re.compile(r"^[0-9a-f]{32}\.parquet$")
INT64, DOUBLE, BYTE_ARRAY = 2, 5, 6
UNIT_NS = {"MILLIS": 1_000_000, "MICROS": 1_000, "NANOS": 1}
EXPECT = {  # release -> (state_of_charge physical type, timestamp unit, kind column required)
    R1: (INT64, "NANOS", False),
    R2: (DOUBLE, "MICROS", True),
}


class DataError(ValueError):
    """Fatal: the pinned input is not what the recipe was written for."""


class Exclude(Exception):
    """Device-level exclusion with a logged reason (re-applied by verify.sh)."""


# ------------------------------------------------------------- release 1 --


def load_member_table(path):
    rows = {}
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != ["member", "compressed_size", "uncompressed_size", "crc32"]:
            raise DataError(f"unexpected members.tsv header {header}")
        for line in fh:
            name, cs, us, crc = line.rstrip("\n").split("\t")
            rows[name] = (int(cs), int(us), int(crc, 16))
    if len(rows) != R1_N_MEMBERS:
        raise DataError(f"members.tsv lists {len(rows)} members, expected {R1_N_MEMBERS}")
    return rows


def check_zip(zip_path, member_table_path):
    """Size, magic, central-directory hash, member table and every member CRC."""
    size = os.path.getsize(zip_path)
    if size != R1_ZIP_SIZE:
        raise DataError(f"zip size {size} != pinned {R1_ZIP_SIZE}")
    with open(zip_path, "rb") as fh:
        if fh.read(4) != b"PK\x03\x04":
            raise DataError("zip does not start with PK\\x03\\x04 (challenge page or HTML?)")
        fh.seek(R1_CD_OFFSET)
        cd = fh.read()
    if hashlib.sha256(cd).hexdigest() != R1_CD_SHA256:
        raise DataError("central directory sha256 does not match the pinned 2026-04 snapshot")
    table = load_member_table(member_table_path)
    with zipfile.ZipFile(zip_path) as zf:
        infos = zf.infolist()
        names = [i.filename for i in infos]
        if sorted(names) != sorted(table):
            raise DataError("zip member names differ from members.tsv")
        for info in infos:
            cs, us, crc = table[info.filename]
            if (info.compress_size, info.file_size, info.CRC) != (cs, us, crc):
                raise DataError(f"member {info.filename} sizes/CRC differ from members.tsv")
            with zf.open(info) as m:  # zipfile verifies CRC32 at EOF
                head = m.read(4)
                while m.read(1 << 20):
                    pass
            if head != minipq.MAGIC:
                raise DataError(f"member {info.filename} is not a parquet file")
    print(f"zip ok: {size} bytes, {len(infos)} members, central directory sha256 {R1_CD_SHA256}, all CRC32 verified")


# ------------------------------------------------------------- release 2 --


def load_r2_table(path):
    """members_r2.tsv -> ordered list of (name, local_header_offset, size, crc32)."""
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != ["member", "local_header_offset", "size", "crc32"]:
            raise DataError(f"unexpected members_r2.tsv header {header}")
        for line in fh:
            name, off, size, crc = line.rstrip("\n").split("\t")
            rows.append((name, int(off), int(size), int(crc, 16)))
    if len(rows) != R2_N_SELECTED or rows[0][0] != R2_FIRST or not rows[-1][0].startswith(R2_LAST):
        raise DataError(f"members_r2.tsv does not hold the pinned {R2_N_SELECTED}-member prefix")
    return rows


def parse_r2_central_directory(tail: bytes):
    """Parse the zip64 central directory held in `tail` (bytes CD_OFFSET..EOF)."""
    if len(tail) != R2_ZIP_SIZE - R2_CD_OFFSET:
        raise DataError(f"tail is {len(tail)} bytes, expected {R2_ZIP_SIZE - R2_CD_OFFSET}")
    if hashlib.sha256(tail).hexdigest() != R2_TAIL_SHA256:
        raise DataError("release-2 zip tail sha256 differs from the pinned value")
    # zip64 EOCD record directly follows the central directory
    z = R2_CD_SIZE
    if tail[z : z + 4] != b"PK\x06\x06":
        raise DataError("zip64 end-of-central-directory record not found after the central directory")
    n_disk, n_total, cd_size, cd_off = struct.unpack_from("<QQQQ", tail, z + 24)
    if (n_total, cd_size, cd_off) != (R2_N_TOTAL, R2_CD_SIZE, R2_CD_OFFSET):
        raise DataError(f"zip64 EOCD says {n_total} entries, cd {cd_size}@{cd_off}")
    out, p = [], 0
    while p < R2_CD_SIZE:
        if tail[p : p + 4] != b"PK\x01\x02":
            raise DataError(f"bad central-directory signature at +{p}")
        (_, _, flag, meth, _, _, crc, cs, us, nl, el, cl, _, _, _, lho) = struct.unpack_from(
            "<HHHHHHIIIHHHHHII", tail, p + 4)
        name = tail[p + 46 : p + 46 + nl].decode()
        ex = tail[p + 46 + nl : p + 46 + nl + el]
        q = 0
        while q < len(ex):
            hid, sz = struct.unpack_from("<HH", ex, q)
            if hid == 1:
                vals = list(struct.unpack_from(f"<{sz // 8}Q", ex, q + 4))
                if us == 0xFFFFFFFF:
                    us = vals.pop(0)
                if cs == 0xFFFFFFFF:
                    cs = vals.pop(0)
                if lho == 0xFFFFFFFF:
                    lho = vals.pop(0)
            q += 4 + sz
        if meth != 0 or cs != us:
            raise DataError(f"{name}: release-2 members must be STORED (method {meth})")
        out.append((name, lho, cs, crc))
        p += 46 + nl + el + cl
    if len(out) != R2_N_TOTAL:
        raise DataError(f"central directory lists {len(out)} entries")
    names = [e[0] for e in out]
    if names != sorted(names) or [e[1] for e in out] != sorted(e[1] for e in out):
        raise DataError("archive order is not sorted-name / increasing-offset order")
    return out


def r2_segment_len(name, size):
    """Local header (30 + name + 20-byte zip64 extra) + data + zip64 data descriptor (24)."""
    return 30 + len(name) + 20 + size + 24


def r2_plan(tail_path, table_path):
    with open(tail_path, "rb") as fh:
        entries = parse_r2_central_directory(fh.read())
    selected = [e for e in entries if e[1] + r2_segment_len(e[0], e[2]) <= R2_SELECT_END]
    if selected != entries[: len(selected)]:
        raise DataError("selection is not an archive-order prefix")
    # consecutive members are contiguous: next local header starts where this segment ends
    for a, b in zip(entries, entries[1:]):
        if a[1] + r2_segment_len(a[0], a[2]) != b[1]:
            raise DataError(f"unexpected gap/overlap between {a[0]} and {b[0]}")
    if selected != load_r2_table(table_path):
        raise DataError("central directory selection differs from members_r2.tsv")
    for name, off, size, _ in selected:
        print(f"{name} {off} {off + r2_segment_len(name, size) - 1}")
    print(f"r2 plan ok: {len(selected)} of {len(entries)} members, "
          f"{sum(r2_segment_len(e[0], e[2]) for e in selected)} bytes", file=sys.stderr)


def r2_extract(r2_dir, table_path):
    """Turn every fetched <hash>.seg into a validated <hash>.parquet; re-check existing ones."""
    table = load_r2_table(table_path)
    want = set()
    total = 0
    for name, off, size, crc in table:
        stem = name[: -len(".parquet")]
        pq_path = os.path.join(r2_dir, name)
        seg_path = os.path.join(r2_dir, stem + ".seg")
        want.add(name)
        if not os.path.exists(pq_path):
            if not os.path.exists(seg_path):
                raise DataError(f"{name}: neither the parquet nor the fetched segment is present")
            with open(seg_path, "rb") as fh:
                seg = fh.read()
            if len(seg) != r2_segment_len(name, size):
                raise DataError(f"{name}: segment is {len(seg)} bytes, expected {r2_segment_len(name, size)}")
            sig, _, flag, meth = struct.unpack_from("<IHHH", seg, 0)
            nl, el = struct.unpack_from("<HH", seg, 26)
            if sig != 0x04034B50 or meth != 0 or seg[30 : 30 + nl].decode() != name or el != 20:
                raise DataError(f"{name}: local header does not match the central directory")
            d0 = 30 + nl + el
            data = seg[d0 : d0 + size]
            dd = seg[d0 + size :]
            dsig, dcrc, dcs, dus = struct.unpack("<IIQQ", dd)
            if dsig != 0x08074B50 or (dcrc, dcs, dus) != (crc, size, size):
                raise DataError(f"{name}: data descriptor does not match the central directory")
            if zlib.crc32(data) != crc:
                raise DataError(f"{name}: CRC32 mismatch")
            if data[:4] != minipq.MAGIC or data[-4:] != minipq.MAGIC:
                raise DataError(f"{name}: not a parquet file (PAR1 magic)")
            with open(pq_path + ".part", "wb") as fh:
                fh.write(data)
            os.replace(pq_path + ".part", pq_path)
            os.remove(seg_path)
        else:
            with open(pq_path, "rb") as fh:
                data = fh.read()
            if len(data) != size or zlib.crc32(data) != crc or data[:4] != minipq.MAGIC or data[-4:] != minipq.MAGIC:
                raise DataError(f"{name}: stored parquet fails size/CRC32/PAR1 check")
        total += size
    extra = sorted(f for f in os.listdir(r2_dir) if f not in want)
    if extra:
        raise DataError(f"unexpected files in {r2_dir}: {extra[:5]}")
    print(f"r2 members ok: {len(table)} parquet files, {total} bytes, sizes + CRC32 + PAR1 verified")


# ------------------------------------------------------------- decoding --


def _timestamp_unit(meta):
    el = next(e for e in meta[2] if e.get(4) == b"timestamp")
    unit = el.get(10, {}).get(8, {}).get(2, {})
    for fid, name in ((1, "MILLIS"), (2, "MICROS"), (3, "NANOS")):
        if fid in unit:
            return name
    raise DataError(f"timestamp has no TIMESTAMP logical type: {el.get(10)}")


def decode_member(pq: bytes, label: str, release: str):
    """Return (timestamps, soc, unit) in stored order.

    soc entries are numbers (int for release 1, float for release 2) or None for
    nulls; timestamps are ints in `unit`. Raises DataError on a schema that differs
    from the release's pinned layout (fatal) and Exclude when `kind` is not
    provably 'cycling' for every row group or a timestamp is null.
    """
    soc_type, want_unit, need_kind = EXPECT[release]
    meta, _ = minipq.read_footer(pq, len(pq))
    leaves = minipq.schema_leaves(meta)
    for col, typ in (("timestamp", INT64), ("state_of_charge", soc_type)):
        if col not in leaves or leaves[col]["type"] != typ or leaves[col]["max_rep"] != 0:
            raise DataError(f"{label}: column {col} missing or not flat physical type {typ}")
    unit = _timestamp_unit(meta)
    if unit != want_unit:
        raise DataError(f"{label}: timestamp unit {unit}, release {release} expects {want_unit}")
    if need_kind:
        if "kind" not in leaves or leaves["kind"]["type"] != BYTE_ARRAY:
            raise DataError(f"{label}: release {release} file lacks the string column kind")
        for i, rg in enumerate(meta[4]):
            st = next(cc[3].get(12, {}) for cc in rg[1] if cc[3][3] == [b"kind"])
            if st.get(3) != 0 or st.get(5) != b"cycling" or st.get(6) != b"cycling":
                raise Exclude(f"kind not provably 'cycling' in row group {i}: {st}")
    elif "kind" in leaves:
        raise DataError(f"{label}: unexpected kind column in release {release}")
    fh = io.BytesIO(pq)
    nrows = meta[3]
    ts, soc = [], []
    fmt = "q" if soc_type == INT64 else "d"
    for rg in minipq.row_groups(meta):
        _, defs, raw = minipq.read_fixed_column(fh, rg["columns"]["timestamp"], leaves["timestamp"])
        if leaves["timestamp"]["max_def"] and defs.count(1) != len(defs):
            raise Exclude(f"{len(defs) - defs.count(1)} null timestamps")
        ts.extend(struct.unpack(f"<{len(raw) // 8}q", raw))
        _, defs, raw = minipq.read_fixed_column(fh, rg["columns"]["state_of_charge"], leaves["state_of_charge"])
        vals = struct.unpack(f"<{len(raw) // 8}{fmt}", raw)
        if leaves["state_of_charge"]["max_def"] and defs.count(1) != len(defs):
            it = iter(vals)
            soc.extend(next(it) if d else None for d in defs)
        else:
            soc.extend(vals)
    if len(ts) != nrows or len(soc) != nrows:
        raise DataError(f"{label}: decoded {len(ts)}/{len(soc)} values for {nrows} rows")
    return ts, soc, unit


def sample_from_member(ts, soc, unit, label):
    """Apply the row and device policy; return (uint8 bytes in timestamp order, stats).

    Row policy (both releases, identical in verify.sh):
      * rows whose state_of_charge is null or the Android 'unknown' sentinel
        Integer.MIN_VALUE are dropped and counted; if they exceed 1% of the
        device's rows the device is excluded;
      * any other value that is not an exact integer in 0..100 excludes the device;
      * exact duplicate (timestamp, soc) rows are dropped (first kept) and counted;
        one timestamp with two different SOC values excludes the device;
      * remaining rows are stable-sorted on timestamp (unique after dedup).
    Device policy: fewer than 1,000 remaining rows or a single distinct value excludes it.
    """
    n = len(ts)
    nulls = sum(1 for v in soc if v is None)
    sentinel = sum(1 for v in soc if v is not None and v == ANDROID_UNKNOWN)
    if nulls + sentinel > MAX_MISSING_SHARE * n:
        raise Exclude(f"{nulls} null + {sentinel} sentinel SOC rows of {n} exceed {MAX_MISSING_SHARE:.0%}")
    pairs = []
    for t, v in zip(ts, soc):
        if v is None or v == ANDROID_UNKNOWN:
            continue
        if (isinstance(v, float) and not math.isfinite(v)) or v != int(v) or not 0 <= v <= 100:
            raise Exclude(f"state_of_charge value {v!r} is not an integer in 0..100")
        pairs.append((t, int(v)))
    seen = {}
    dedup = []
    for t, v in pairs:
        if t in seen:
            if seen[t] != v:
                raise Exclude(f"timestamp {t} carries conflicting SOC values {seen[t]} and {v}")
            continue
        seen[t] = v
        dedup.append((t, v))
    dup = len(pairs) - len(dedup)
    back = sum(1 for a, b in zip(dedup, dedup[1:]) if b[0] < a[0])
    dedup.sort(key=lambda p: p[0])  # stable; timestamps unique after dedup
    if len(dedup) < MIN_ROWS:
        raise Exclude(f"rows {len(dedup)} < {MIN_ROWS}")
    data = bytes(v for _, v in dedup)
    cnt = collections.Counter(data)
    if len(cnt) < 2:
        raise Exclude("constant state_of_charge")
    mcv, mcn = cnt.most_common(1)[0]
    zero = sum(1 for a, b in zip(data, data[1:]) if a == b)
    stats = {
        "source_rows": n,
        "dropped_null_rows": nulls,
        "dropped_sentinel_rows": sentinel,
        "dropped_duplicate_rows": dup,
        "rows": len(data),
        "stored_order_backward_jumps": back,
        "first_timestamp_ns": dedup[0][0] * UNIT_NS[unit],
        "last_timestamp_ns": dedup[-1][0] * UNIT_NS[unit],
        "min": min(data),
        "max": max(data),
        "distinct_values": len(cnt),
        "most_common_value": mcv,
        "most_common_share": round(mcn / len(data), 6),
        "zero_delta_share": round(zero / max(1, len(data) - 1), 6),
    }
    return data, stats


# ---------------------------------------------------------------- build --


def iter_members(downloads, members_path, members_r2_path):
    """Yield (release, member_name, parquet bytes) for release 1 then release 2, sorted by name."""
    table = load_member_table(members_path)
    with zipfile.ZipFile(os.path.join(downloads, R1_ZIP_NAME)) as zf:
        names = sorted(zf.namelist())
        if names != sorted(table):
            raise DataError("release-1 zip members differ from members.tsv (run download.sh)")
        for name in names:
            yield R1, name, zf.read(name)
    r2_dir = os.path.join(downloads, R2_DIR)
    for name, _, size, crc in load_r2_table(members_r2_path):
        with open(os.path.join(r2_dir, name), "rb") as fh:
            pq = fh.read()
        if len(pq) != size or zlib.crc32(pq) != crc:
            raise DataError(f"{name}: release-2 parquet fails size/CRC32 (run download.sh)")
        yield R2, name, pq


def quantiles(xs, qs=(0.0, 0.1, 0.25, 0.5, 0.75, 0.9, 1.0)):
    s = sorted(xs)
    return {f"q{int(q * 100):02d}": s[min(len(s) - 1, int(q * (len(s) - 1) + 0.5))] for q in qs}


def cmd_build(args):
    data_root = os.path.abspath(args.data_root)
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    for f in os.listdir(out_dir):
        os.remove(os.path.join(out_dir, f))
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    index_rows, kept, excluded = [], [], []
    members = collections.Counter()
    for release, name, pq in iter_members(args.downloads, args.members, args.members_r2):
        if not MEMBER_RE.match(name):
            raise DataError(f"unexpected member name {name}")
        members[release] += 1
        device = name[: -len(".parquet")]
        sample_id = f"r{release}__{device}"
        try:
            ts, soc, unit = decode_member(pq, name, release)
            lo, hi = min(ts) * UNIT_NS[unit], max(ts) * UNIT_NS[unit]
            if (release == R1 and hi >= RELEASE_BOUNDARY_NS) or (release == R2 and lo < RELEASE_BOUNDARY_NS):
                raise DataError(f"{name}: release {release} timestamps {lo}..{hi} cross the 2026-04-01 boundary")
            data, st = sample_from_member(ts, soc, unit, name)
        except Exclude as exc:
            excluded.append({"release": release, "device_file": name, "excluded": str(exc)})
            print(f"exclude r{release} {name}: {exc}")
            continue
        st.update(release=release, device_file=name)
        path = os.path.join(out_dir, sample_id + ".bin")
        with open(path, "wb") as fh:
            fh.write(data)
        kept.append(st)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_id": sample_id,
            "release": release,
            "sample_path": os.path.relpath(path, data_root),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(data),
            "value_count": len(data),
            "role": "primary",
            "source_member": name,
            "source_timestamp_unit": unit,
            "source_rows": st["source_rows"],
            "dropped_null_rows": st["dropped_null_rows"],
            "dropped_sentinel_rows": st["dropped_sentinel_rows"],
            "dropped_duplicate_rows": st["dropped_duplicate_rows"],
            "sha256": hashlib.sha256(data).hexdigest(),
            "min": st["min"],
            "max": st["max"],
            "most_common_value": st["most_common_value"],
            "most_common_share": st["most_common_share"],
            "zero_delta_share": st["zero_delta_share"],
            "first_timestamp_ns": st["first_timestamp_ns"],
            "last_timestamp_ns": st["last_timestamp_ns"],
        })
        print(f"keep r{release} {name}: rows={st['rows']} (src {st['source_rows']}, null {st['dropped_null_rows']}, "
              f"sentinel {st['dropped_sentinel_rows']}, dup {st['dropped_duplicate_rows']}) "
              f"min={st['min']} max={st['max']} mcv={st['most_common_value']} share={st['most_common_share']:.3f} "
              f"zero_delta={st['zero_delta_share']:.4f} backjumps={st['stored_order_backward_jumps']}")
    if members != {R1: R1_N_MEMBERS, R2: R2_N_SELECTED}:
        raise DataError(f"member counts {dict(members)}")
    with open(args.index, "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    sizes = [r["value_count"] for r in index_rows]
    per_release = {}
    for rel in (R1, R2):
        ks = [s for s in kept if s["release"] == rel]
        per_release[rel] = {
            "members": members[rel],
            "kept": len(ks),
            "excluded": sum(1 for e in excluded if e["release"] == rel),
            "values": sum(s["rows"] for s in ks),
            "dropped_null_rows": sum(s["dropped_null_rows"] for s in ks),
            "dropped_sentinel_rows": sum(s["dropped_sentinel_rows"] for s in ks),
            "dropped_duplicate_rows": sum(s["dropped_duplicate_rows"] for s in ks),
        }
    summary = {
        "dataset_id": DATASET_ID,
        "kept": len(kept),
        "excluded": len(excluded),
        "total_values": sum(sizes),
        "value_count_quantiles": quantiles(sizes),
        "most_common_share_quantiles": quantiles([s["most_common_share"] for s in kept]),
        "samples_with_mcv_share_ge_0_8": sum(1 for s in kept if s["most_common_share"] >= 0.8),
        "per_release": per_release,
        "kept_stats": kept,
        "excluded_stats": excluded,
    }
    with open(args.stats, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print("per release: " + json.dumps(per_release, sort_keys=True))
    print(f"value_count quantiles: {summary['value_count_quantiles']}")
    print(f"most_common_share quantiles: {summary['most_common_share_quantiles']}")
    print(f"build summary: kept={len(kept)} excluded={len(excluded)} total_values={sum(sizes)} "
          f"mcv_share>=0.8: {summary['samples_with_mcv_share_ge_0_8']}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-zip")
    c.add_argument("--zip", required=True)
    c.add_argument("--members", required=True)
    p = sub.add_parser("r2-plan")
    p.add_argument("--tail", required=True)
    p.add_argument("--members-r2", required=True)
    x = sub.add_parser("r2-extract")
    x.add_argument("--dir", required=True)
    x.add_argument("--members-r2", required=True)
    b = sub.add_parser("build")
    b.add_argument("--downloads", required=True)
    b.add_argument("--data-root", required=True)
    b.add_argument("--index", required=True)
    b.add_argument("--stats", required=True)
    b.add_argument("--members", required=True)
    b.add_argument("--members-r2", required=True)
    args = ap.parse_args()
    if args.cmd == "check-zip":
        check_zip(args.zip, args.members)
    elif args.cmd == "r2-plan":
        r2_plan(args.tail, args.members_r2)
    elif args.cmd == "r2-extract":
        r2_extract(args.dir, args.members_r2)
    else:
        cmd_build(args)


if __name__ == "__main__":
    try:
        main()
    except (DataError, minipq.ParquetError, minipq.ThriftError, zipfile.BadZipFile) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
