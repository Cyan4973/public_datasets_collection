#!/usr/bin/env python3
"""RouteViews route-views.linx MRT TABLE_DUMP_V2 RIB prefix -> per-entry Originated Time (uint32).

Pure standard library. Each source object is a pinned bounded byte-range PREFIX
(bytes 0..PREFIX_BYTES-1) of one bzip2-compressed RIB dump. Two independent
decoders live here and must produce byte-identical output:

* ``derive_build``  - one-shot bz2.BZ2Decompressor over the whole prefix +
  struct.unpack_from parsing over a memoryview (used by build)
* ``derive_verify`` - 64 KiB-chunked bz2.BZ2Decompressor + int.from_bytes
  parsing over a sliding bytearray (used by verify)

POLICY (identical in both decoders)
  * Truncation: a bzip2 decompressor only emits complete bzip2 blocks, so the
    decompressed output of a byte prefix is deterministic (the trailing partial
    bzip2 block yields nothing). MRT records are then walked; the trailing
    partial MRT record (fewer than 12 header bytes, or a body shorter than its
    declared length) is discarded and its byte count recorded
    (``trailing_partial_bytes``). Nothing else is ever discarded.
  * Only MRT type 13 (TABLE_DUMP_V2) records are accepted; any other type is
    fatal. Exactly one PEER_INDEX_TABLE (subtype 1) must be the first record.
    Only subtype 2 (RIB_IPV4_UNICAST) entries are emitted; IPv6 (4), multicast
    (3, 5), generic (6) and ADD-PATH (8-12) subtypes are skipped and counted
    (none occur in the realized prefixes, which hold only low IPv4 prefixes).
  * Every RIB entry's Originated Time (RFC 6396 4.3.4, uint32 seconds since the
    Unix epoch) is emitted as little-endian uint32, in native dump order
    (record order = ascending prefix, then the peer entries of each prefix in
    the collector's listing order). No value is filtered, clamped or remapped.
    A value outside [VALUE_FLOOR, dump_timestamp + MAX_FUTURE_S] is fatal.
  * The path-attribute block of every entry is walked for structural
    validation and to compute the AS-path length, which is used ONLY for the
    dump-order regime statistic (2025-2026 linx dumps list each prefix's peer
    entries in ascending AS-path length; verify asserts that single regime).
  * Any structural inconsistency (record length mismatch, attribute overrun,
    peer index out of range, prefix length > 32) is fatal.
"""
from __future__ import annotations

import argparse
import bz2
import calendar
import collections
import hashlib
import json
import os
import random
import struct
import sys
import time
import tomllib
from array import array
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

DATASET_ID = "routeviews_linx_rib_route_originated_time_u32"
SERIES_ID = DATASET_ID
PREFIX_BYTES = 6_000_000
MRT_TABLE_DUMP_V2 = 13
ST_PEER_INDEX_TABLE = 1
ST_RIB_IPV4_UNICAST = 2
VALUE_FLOOR = 946_684_800  # 2000-01-01T00:00:00Z
MAX_FUTURE_S = 3600
# The collector stamps the PEER_INDEX_TABLE when the dump job actually starts,
# which can be a few seconds after the nominal 00:00 UTC file time (observed:
# rib.20250501.0000 is stamped 00:00:02). Accept [file time, file time + 600 s].
DUMP_TS_SLACK_S = 600
MIN_ENTRIES = 1_000_000
MIN_DISTINCT = 1_000
MAX_MODE_FRACTION = 0.8
MIN_NONDECREASING_FRACTION = 0.98  # realized 0.9920 (2025-04) .. 0.9999; 2024 unsorted regime 0.0004-0.042
MIN_PEERS = 20
VERIFY_CHUNK = 1 << 16

HDR = struct.Struct(">IHHI")
U16 = struct.Struct(">H")
ENTRY_HDR = struct.Struct(">HIH")

if sys.byteorder != "little":  # array('I') must be little-endian 4-byte
    raise SystemExit("this script assumes a little-endian host")
if array("I").itemsize != 4:
    raise SystemExit("array('I') is not 4 bytes on this platform")


class MrtError(Exception):
    pass


def new_stats() -> dict:
    return {
        "mrt_records": 0,
        "peer_index_tables": 0,
        "peer_count": 0,
        "rib_ipv4_unicast_records": 0,
        "skipped_subtypes": {},
        "entries": 0,
        "decompressed_bytes": 0,
        "bz2_streams_completed": 0,
        "trailing_partial_bytes": 0,
        "first_timestamp": None,
        "first_prefix": None,
        "last_prefix": None,
        "prefixes_multi_valued": 0,
        "prefixes_nondecreasing": 0,
    }


def _prefix_str(pbytes: bytes, plen: int) -> str:
    b = bytes(pbytes) + b"\x00" * (4 - len(pbytes))
    return f"{b[0]}.{b[1]}.{b[2]}.{b[3]}/{plen}"


# ---------------------------------------------------------------------------
# build decoder: one-shot BZ2Decompressor + struct
# ---------------------------------------------------------------------------

def _decompress_oneshot(raw: bytes, st: dict) -> bytes:
    parts = []
    data = raw
    while data:
        dec = bz2.BZ2Decompressor()
        parts.append(dec.decompress(data))
        if dec.eof:
            st["bz2_streams_completed"] += 1
            data = dec.unused_data
        else:
            data = b""
    return b"".join(parts)


def _aspl_struct(mv, p: int, end: int) -> int:
    """Walk one attribute block; return AS-path length (-1 if absent)."""
    length = -1
    while p < end:
        flags = mv[p]
        atype = mv[p + 1]
        if flags & 0x10:
            (vlen,) = U16.unpack_from(mv, p + 2)
            p += 4
        else:
            vlen = mv[p + 2]
            p += 3
        vend = p + vlen
        if vend > end:
            raise MrtError("attribute overruns attribute block")
        if atype == 2:
            if length >= 0:
                raise MrtError("duplicate AS_PATH attribute")
            length = 0
            q = p
            while q < vend:
                stype = mv[q]
                cnt = mv[q + 1]
                if stype == 2:
                    length += cnt
                elif stype == 1:
                    length += 1
                elif stype not in (3, 4):
                    raise MrtError(f"unknown AS_PATH segment type {stype}")
                q += 2 + 4 * cnt
            if q != vend:
                raise MrtError("AS_PATH segment overrun")
        p = vend
    if p != end:
        raise MrtError("attribute walk did not end at attribute block end")
    return length


def derive_build(path: str) -> tuple[bytes, dict]:
    st = new_stats()
    raw = Path(path).read_bytes()
    buf = _decompress_oneshot(raw, st)
    st["decompressed_bytes"] = len(buf)
    mv = memoryview(buf)
    out = array("I")
    peer_count = None
    dump_ts = None
    n = len(buf)
    off = 0
    while True:
        if n - off < 12:
            break
        ts, mtype, subtype, length = HDR.unpack_from(mv, off)
        if n - off - 12 < length:
            break
        body = off + 12
        end = body + length
        off = end
        st["mrt_records"] += 1
        if st["first_timestamp"] is None:
            st["first_timestamp"] = ts
            dump_ts = ts
        if mtype != MRT_TABLE_DUMP_V2:
            raise MrtError(f"unexpected MRT type {mtype}")
        if subtype == ST_PEER_INDEX_TABLE:
            if peer_count is not None or st["mrt_records"] != 1:
                raise MrtError("PEER_INDEX_TABLE must be the single first record")
            (vlen,) = U16.unpack_from(mv, body + 4)
            p = body + 6 + vlen
            (peer_count,) = U16.unpack_from(mv, p)
            p += 2
            for _ in range(peer_count):
                ptype = mv[p]
                p += 5 + (16 if ptype & 0x01 else 4) + (4 if ptype & 0x02 else 2)
            if p != end:
                raise MrtError(f"PEER_INDEX_TABLE length mismatch parsed={p - body} len={length}")
            st["peer_index_tables"] += 1
            st["peer_count"] = peer_count
            continue
        if subtype != ST_RIB_IPV4_UNICAST:
            k = str(subtype)
            st["skipped_subtypes"][k] = st["skipped_subtypes"].get(k, 0) + 1
            continue
        if peer_count is None:
            raise MrtError("RIB record before PEER_INDEX_TABLE")
        st["rib_ipv4_unicast_records"] += 1
        plen = mv[body + 4]
        if plen > 32:
            raise MrtError(f"IPv4 prefix length {plen} > 32")
        nb = (plen + 7) >> 3
        pfx = _prefix_str(mv[body + 5:body + 5 + nb], plen)
        if st["first_prefix"] is None:
            st["first_prefix"] = pfx
        st["last_prefix"] = pfx
        p = body + 5 + nb
        (n_entries,) = U16.unpack_from(mv, p)
        p += 2
        paths = []
        for _ in range(n_entries):
            if p + 8 > end:
                raise MrtError("RIB entry header overruns record")
            peer_idx, orig, alen = ENTRY_HDR.unpack_from(mv, p)
            p += 8
            if peer_idx >= peer_count:
                raise MrtError(f"peer index {peer_idx} >= peer count {peer_count}")
            aend = p + alen
            if aend > end:
                raise MrtError("attribute block overruns record")
            paths.append(_aspl_struct(mv, p, aend))
            p = aend
            if orig < VALUE_FLOOR or orig > dump_ts + MAX_FUTURE_S:
                raise MrtError(f"originated time {orig} outside [{VALUE_FLOOR}, {dump_ts + MAX_FUTURE_S}]")
            out.append(orig)
        if p != end:
            raise MrtError(f"RIB record length mismatch parsed={p - body} len={length}")
        if len(set(paths)) > 1:
            st["prefixes_multi_valued"] += 1
            if all(a <= b for a, b in zip(paths, paths[1:])):
                st["prefixes_nondecreasing"] += 1
    st["trailing_partial_bytes"] = n - off
    st["entries"] = len(out)
    _finish(st)
    return out.tobytes(), st


# ---------------------------------------------------------------------------
# verify decoder: chunked BZ2Decompressor + int.from_bytes over a sliding buffer
# ---------------------------------------------------------------------------

def _be(b, off: int, n: int) -> int:
    return int.from_bytes(b[off:off + n], "big")


def _iter_chunks(path: str, st: dict):
    dec = bz2.BZ2Decompressor()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(VERIFY_CHUNK)
            if not chunk:
                break
            while chunk:
                data = dec.decompress(chunk)
                if data:
                    yield data
                if dec.eof:
                    st["bz2_streams_completed"] += 1
                    chunk = dec.unused_data
                    dec = bz2.BZ2Decompressor()
                else:
                    chunk = b""


def derive_verify(path: str) -> tuple[bytes, dict]:
    st = new_stats()
    vals: list[int] = []
    buf = bytearray()
    pos = 0
    peer_count = None
    dump_ts = None

    def records():
        nonlocal buf, pos
        for data in _iter_chunks(path, st):
            st["decompressed_bytes"] += len(data)
            if pos:
                del buf[:pos]
                pos = 0
            buf += data
            while len(buf) - pos >= 12:
                length = _be(buf, pos + 8, 4)
                if len(buf) - pos < 12 + length:
                    break
                rec = bytes(buf[pos:pos + 12 + length])
                pos += 12 + length
                yield rec
        st["trailing_partial_bytes"] = len(buf) - pos

    for rec in records():
        st["mrt_records"] += 1
        ts = _be(rec, 0, 4)
        mtype = _be(rec, 4, 2)
        subtype = _be(rec, 6, 2)
        if dump_ts is None:
            dump_ts = ts
            st["first_timestamp"] = ts
        if mtype != MRT_TABLE_DUMP_V2:
            raise MrtError(f"unexpected MRT type {mtype}")
        if subtype == ST_PEER_INDEX_TABLE:
            if peer_count is not None or st["mrt_records"] != 1:
                raise MrtError("PEER_INDEX_TABLE must be the single first record")
            o = 16
            o += 2 + _be(rec, o, 2)
            peer_count = _be(rec, o, 2)
            o += 2
            for _ in range(peer_count):
                t = rec[o]
                o += 1 + 4 + (16 if t & 1 else 4) + (4 if t & 2 else 2)
            if o != len(rec):
                raise MrtError("PEER_INDEX_TABLE length mismatch")
            st["peer_index_tables"] += 1
            st["peer_count"] = peer_count
            continue
        if subtype != ST_RIB_IPV4_UNICAST:
            k = str(subtype)
            st["skipped_subtypes"][k] = st["skipped_subtypes"].get(k, 0) + 1
            continue
        if peer_count is None:
            raise MrtError("RIB record before PEER_INDEX_TABLE")
        st["rib_ipv4_unicast_records"] += 1
        o = 16
        plen = rec[o]
        if plen > 32:
            raise MrtError("IPv4 prefix length > 32")
        nbytes = (plen + 7) // 8
        pfx = _prefix_str(rec[o + 1:o + 1 + nbytes], plen)
        if st["first_prefix"] is None:
            st["first_prefix"] = pfx
        st["last_prefix"] = pfx
        o += 1 + nbytes
        count = _be(rec, o, 2)
        o += 2
        lens = []
        for _ in range(count):
            if o + 8 > len(rec):
                raise MrtError("RIB entry header overruns record")
            pidx = _be(rec, o, 2)
            t_orig = _be(rec, o + 2, 4)
            alen = _be(rec, o + 6, 2)
            o += 8
            if pidx >= peer_count:
                raise MrtError("peer index out of range")
            end = o + alen
            if end > len(rec):
                raise MrtError("attribute block overruns record")
            aspl = None
            a = o
            while a < end:
                fl, at = rec[a], rec[a + 1]
                if fl & 0x10:
                    vl = _be(rec, a + 2, 2)
                    a += 4
                else:
                    vl = rec[a + 2]
                    a += 3
                if a + vl > end:
                    raise MrtError("attribute overruns block")
                if at == 2:
                    if aspl is not None:
                        raise MrtError("duplicate AS_PATH attribute")
                    aspl = 0
                    s = a
                    while s < a + vl:
                        sty, c = rec[s], rec[s + 1]
                        if sty == 1:
                            aspl += 1
                        elif sty == 2:
                            aspl += c
                        elif sty not in (3, 4):
                            raise MrtError(f"unknown segment type {sty}")
                        s += 2 + 4 * c
                    if s != a + vl:
                        raise MrtError("AS_PATH segment overrun")
                a += vl
            if a != end:
                raise MrtError("attribute walk mismatch")
            o = end
            lens.append(-1 if aspl is None else aspl)
            if not (VALUE_FLOOR <= t_orig <= dump_ts + MAX_FUTURE_S):
                raise MrtError(f"originated time {t_orig} out of range")
            vals.append(t_orig)
        if o != len(rec):
            raise MrtError("RIB record length mismatch")
        if len(set(lens)) > 1:
            st["prefixes_multi_valued"] += 1
            if sorted(lens) == lens:
                st["prefixes_nondecreasing"] += 1
    st["entries"] = len(vals)
    _finish(st)
    out = b"".join(v.to_bytes(4, "little") for v in vals)
    return out, st


def _finish(st: dict) -> None:
    if st["peer_index_tables"] != 1:
        raise MrtError("expected exactly one PEER_INDEX_TABLE")
    if st["entries"] == 0:
        raise MrtError("no RIB_IPV4_UNICAST entries")


# ---------------------------------------------------------------------------
# value statistics (from the STORED uint32 bytes)
# ---------------------------------------------------------------------------

def value_stats(data: bytes) -> dict:
    a = array("I")
    a.frombytes(data)
    c = collections.Counter(a)
    mode, mode_n = c.most_common(1)[0]
    return {
        "value_count": len(a),
        "min": min(a),
        "max": max(a),
        "distinct": len(c),
        "distinct_low3": len({v & 0xFFFFFF for v in c}),
        "top_bytes": sorted({v >> 24 for v in c}),
        "mode": mode,
        "mode_count": mode_n,
    }


# ---------------------------------------------------------------------------
# recipe plumbing
# ---------------------------------------------------------------------------

def load_manifest(path: Path) -> dict:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def rib_resources(manifest: dict) -> list[dict]:
    res = [r for r in manifest["resources"] if r["id"].startswith("rib_")]
    if not res:
        raise SystemExit("manifest lists no rib_ resources")
    return res


def sample_name(res: dict) -> str:
    # rib.20250101.0000.prefix6000000.bz2 -> rib_20250101_0000.u32
    base = Path(res["local_path"]).name
    parts = base.split(".")
    if len(parts) != 5 or parts[0] != "rib" or parts[3] != f"prefix{PREFIX_BYTES}" or parts[4] != "bz2":
        raise SystemExit(f"unexpected resource file name {base}")
    return f"rib_{parts[1]}_{parts[2]}.u32"


def file_dump_ts(name: str) -> int:
    stamp = name.split("_")[1] if name.startswith("rib_") else name.split(".")[1]
    return calendar.timegm(time.strptime(stamp, "%Y%m%d"))


def _sha256_file(path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def _build_one(args: tuple) -> dict:
    src, sample_path, stats_path = args
    sample_path = Path(sample_path)
    stats_path = Path(stats_path)
    src_sha = _sha256_file(src)
    if stats_path.is_file() and sample_path.is_file():
        prev = json.loads(stats_path.read_text())
        if prev.get("source_sha256") == src_sha and prev.get("sample_size_bytes") == sample_path.stat().st_size:
            if hashlib.sha256(sample_path.read_bytes()).hexdigest() == prev.get("sha256"):
                prev["resumed"] = True
                return prev
    t0 = time.time()
    data, st = derive_build(src)
    tmp = sample_path.with_suffix(".part")
    tmp.write_bytes(data)
    os.replace(tmp, sample_path)
    st.update(value_stats(data))
    st.update(
        source=os.path.basename(src),
        source_sha256=src_sha,
        sample_size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        seconds=round(time.time() - t0, 1),
    )
    tmp = stats_path.with_suffix(".part")
    tmp.write_text(json.dumps(st, indent=1, sort_keys=True))
    os.replace(tmp, stats_path)
    return st


def _workers(n: int, jobs: int) -> int:
    return max(1, min(n, jobs or 16))


def cmd_build(a: argparse.Namespace) -> None:
    data_root = Path(a.data_root)
    manifest = load_manifest(Path(a.manifest))
    resources = rib_resources(manifest)
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    stats_dir = data_root / "filtered" / DATASET_ID / "stats"
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    for d in (samples_dir, stats_dir, index_path.parent):
        d.mkdir(parents=True, exist_ok=True)
    jobs = []
    for r in resources:
        src = data_root / r["local_path"]
        if not src.is_file():
            raise SystemExit(f"missing download {src}; run download.sh")
        if src.stat().st_size != int(r["size_bytes"]) or int(r["size_bytes"]) != PREFIX_BYTES:
            raise SystemExit(f"{src}: size {src.stat().st_size} != pinned prefix {r['size_bytes']}")
        if r.get("sha256") and _sha256_file(src) != r["sha256"]:
            raise SystemExit(f"{src}: sha256 differs from manifest pin")
        name = sample_name(r)
        jobs.append((str(src), str(samples_dir / name), str(stats_dir / (name + ".json"))))
    workers = _workers(len(jobs), a.jobs)
    print(f"build samples={len(jobs)} workers={workers}", flush=True)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        results = list(ex.map(_build_one, jobs))
    rows = []
    total = 0
    for (src, spath, _), st in zip(jobs, results):
        rel = os.path.relpath(spath, data_root)
        print(
            f"sample {os.path.basename(spath)} entries={st['entries']} distinct={st['distinct']} "
            f"distinct_low3={st['distinct_low3']} min={st['min']} max={st['max']} top_bytes={st['top_bytes']} "
            f"mode={st['mode']}x{st['mode_count']} peers={st['peer_count']} records={st['rib_ipv4_unicast_records']} "
            f"prefixes={st['first_prefix']}..{st['last_prefix']} trailing_partial_bytes={st['trailing_partial_bytes']} "
            f"nondecreasing_aspl_prefixes={st['prefixes_nondecreasing']}/{st['prefixes_multi_valued']} "
            f"skipped_subtypes={st['skipped_subtypes']} resumed={st.get('resumed', False)} seconds={st.get('seconds')}",
            flush=True,
        )
        total += st["sample_size_bytes"]
        rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": st["sample_size_bytes"],
                "value_count": st["value_count"],
                "min": st["min"],
                "max": st["max"],
                "distinct_values": st["distinct"],
                "distinct_low3_bytes": st["distinct_low3"],
                "sha256": st["sha256"],
                "source_file": st["source"],
                "source_sha256": st["source_sha256"],
                "mrt_dump_timestamp": st["first_timestamp"],
                "peer_count": st["peer_count"],
                "rib_ipv4_unicast_records": st["rib_ipv4_unicast_records"],
                "first_prefix": st["first_prefix"],
                "last_prefix": st["last_prefix"],
                "trailing_partial_bytes": st["trailing_partial_bytes"],
            }
        )
    if total > 1_000_000_000:
        raise SystemExit(f"primary output {total} exceeds 1,000,000,000 bytes")
    tmp = index_path.with_suffix(".part")
    tmp.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    os.replace(tmp, index_path)
    print(f"build_done samples={len(rows)} total_bytes={total} total_values={total // 4}")


def _verify_one(args: tuple) -> dict:
    src, sample_path = args
    data, st = derive_verify(src)
    stored = Path(sample_path).read_bytes()
    res = {"match": data == stored, "sha256": hashlib.sha256(stored).hexdigest(), "len": len(stored)}
    res.update(value_stats(stored))
    res.update({k: st[k] for k in (
        "entries", "peer_count", "first_timestamp", "prefixes_multi_valued", "prefixes_nondecreasing",
        "trailing_partial_bytes", "rib_ipv4_unicast_records", "first_prefix", "last_prefix", "skipped_subtypes")})
    return res


def cmd_verify(a: argparse.Namespace) -> None:
    data_root = Path(a.data_root)
    manifest = load_manifest(Path(a.manifest))
    resources = rib_resources(manifest)
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        raise SystemExit("manifest must declare exactly one primary series")
    series = series[0]
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in samples_dir.iterdir() if p.is_file())
    expected = sorted(sample_name(r) for r in resources)
    if on_disk != expected:
        raise SystemExit(f"sample dir mismatch: extra={set(on_disk) - set(expected)} missing={set(expected) - set(on_disk)}")
    if len(rows) != len(resources):
        raise SystemExit(f"index rows {len(rows)} != resources {len(resources)}")
    jobs = []
    for r in resources:
        src = data_root / r["local_path"]
        if src.stat().st_size != int(r["size_bytes"]) or src.stat().st_size != PREFIX_BYTES:
            raise SystemExit(f"{src}: size mismatch vs pinned prefix")
        sha = _sha256_file(src)
        if r.get("sha256") and sha != r["sha256"]:
            raise SystemExit(f"{src}: sha256 mismatch vs manifest pin")
        spath = samples_dir / sample_name(r)
        rel = os.path.relpath(spath, data_root)
        if rel not in by_path:
            raise SystemExit(f"index lacks {rel}")
        if by_path[rel].get("source_sha256") != sha:
            raise SystemExit(f"{rel}: index source_sha256 differs from the local prefix")
        jobs.append((str(src), str(spath)))
    workers = _workers(len(jobs), a.jobs)
    print(f"verify samples={len(jobs)} workers={workers} (independent chunked re-derivation)", flush=True)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        results = list(ex.map(_verify_one, jobs))
    total = 0
    stamps = []
    for (src, spath), res in zip(jobs, results):
        rel = os.path.relpath(spath, data_root)
        row = by_path[rel]
        name = os.path.basename(spath)
        if not res["match"]:
            raise SystemExit(f"{name}: re-derived bytes differ from stored sample")
        for key, want in (
            ("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"), ("bit_width", 32),
            ("endianness", "little"), ("element_size_bytes", 4),
        ):
            if row.get(key) != want:
                raise SystemExit(f"{name}: index {key}={row.get(key)!r} != {want!r}")
        if row["sample_size_bytes"] != res["len"] or row["value_count"] * 4 != res["len"] or row["value_count"] != res["entries"]:
            raise SystemExit(f"{name}: index size/value_count mismatch")
        for key, rkey in (("sha256", "sha256"), ("min", "min"), ("max", "max"), ("distinct_values", "distinct"),
                          ("distinct_low3_bytes", "distinct_low3"), ("trailing_partial_bytes", "trailing_partial_bytes"),
                          ("peer_count", "peer_count"), ("rib_ipv4_unicast_records", "rib_ipv4_unicast_records"),
                          ("mrt_dump_timestamp", "first_timestamp"), ("first_prefix", "first_prefix"),
                          ("last_prefix", "last_prefix")):
            if row.get(key) != res[rkey]:
                raise SystemExit(f"{name}: index {key}={row.get(key)!r} != re-derived {res[rkey]!r}")
        if res["entries"] < MIN_ENTRIES:
            raise SystemExit(f"{name}: implausibly few RIB entries ({res['entries']})")
        if res["distinct"] < MIN_DISTINCT or res["min"] == res["max"]:
            raise SystemExit(f"{name}: degenerate value set distinct={res['distinct']}")
        if res["mode_count"] > MAX_MODE_FRACTION * res["entries"]:
            raise SystemExit(f"{name}: one value fills >{MAX_MODE_FRACTION:.0%} of the sample")
        if res["skipped_subtypes"]:
            raise SystemExit(f"{name}: unexpected non-IPv4 subtypes inside the prefix {res['skipped_subtypes']}")
        if res["peer_count"] < MIN_PEERS:
            raise SystemExit(f"{name}: peer table too small ({res['peer_count']})")
        if res["prefixes_multi_valued"] < 10_000 or res["prefixes_nondecreasing"] < MIN_NONDECREASING_FRACTION * res["prefixes_multi_valued"]:
            raise SystemExit(
                f"{name}: dump-order regime mismatch {res['prefixes_nondecreasing']}/{res['prefixes_multi_valued']}"
            )
        want_ts = file_dump_ts(name)
        if not (want_ts <= res["first_timestamp"] <= want_ts + DUMP_TS_SLACK_S):
            raise SystemExit(
                f"{name}: MRT dump timestamp {res['first_timestamp']} outside [{want_ts}, {want_ts}+{DUMP_TS_SLACK_S}] "
                "(00:00 UTC of file date)"
            )
        if res["max"] > want_ts + MAX_FUTURE_S or res["min"] < VALUE_FLOOR:
            raise SystemExit(f"{name}: value range {res['min']}..{res['max']} implausible")
        stamps.append(want_ts)
        total += res["len"]
        print(
            f"ok {name} entries={res['entries']} distinct={res['distinct']} distinct_low3={res['distinct_low3']} "
            f"min={res['min']} max={res['max']} max_age_days={(want_ts - res['min']) / 86400:.1f} "
            f"mode_share={res['mode_count'] / res['entries']:.4f} peers={res['peer_count']} "
            f"prefixes={res['first_prefix']}..{res['last_prefix']} trailing_partial_bytes={res['trailing_partial_bytes']} "
            f"nondecreasing_aspl_prefixes={res['prefixes_nondecreasing']}/{res['prefixes_multi_valued']}",
            flush=True,
        )
    if len(set(stamps)) != len(stamps):
        raise SystemExit("duplicate snapshot timestamps")
    hashes = [r["sha256"] for r in rows]
    if len(set(hashes)) != len(hashes):
        raise SystemExit("duplicate sample payloads")
    if series["sample_count"] != len(rows):
        raise SystemExit(f"manifest sample_count {series['sample_count']} != {len(rows)}")
    if series["total_size_bytes"] != total:
        raise SystemExit(f"manifest total_size_bytes {series['total_size_bytes']} != {total}")
    if total > 1_000_000_000:
        raise SystemExit("primary output exceeds 1 GB cap")
    print(f"verify_ok samples={len(rows)} total_bytes={total} total_values={total // 4}")


def cmd_check(a: argparse.Namespace) -> None:
    """Validate a downloaded prefix (used by download.sh): size, bzip2 magic, first MRT record."""
    p = Path(a.file)
    size = p.stat().st_size
    if size != PREFIX_BYTES:
        raise SystemExit(f"{p.name}: {size} bytes != pinned prefix {PREFIX_BYTES}")
    raw = p.read_bytes()
    if raw[:3] != b"BZh" or raw[3:4] not in b"123456789" or len(raw) < 4:
        raise SystemExit(f"{p.name}: not a bzip2 stream (magic {raw[:4]!r})")
    dec = bz2.BZ2Decompressor()
    data = b""
    off = 0
    while len(data) < 12 and off < len(raw):
        data += dec.decompress(raw[off:off + (1 << 20)])
        off += 1 << 20
    if len(data) < 12:
        raise SystemExit(f"{p.name}: cannot decompress an MRT header")
    ts, mtype, subtype, length = HDR.unpack_from(data, 0)
    if mtype != MRT_TABLE_DUMP_V2 or subtype != ST_PEER_INDEX_TABLE:
        raise SystemExit(f"{p.name}: first MRT record type={mtype} subtype={subtype}, want 13/1")
    want = file_dump_ts(p.name)
    if not (want <= ts <= want + DUMP_TS_SLACK_S):
        raise SystemExit(f"{p.name}: MRT timestamp {ts} outside [{want}, {want}+{DUMP_TS_SLACK_S}] (file date 00:00 UTC)")
    print(f"mrt_header_ok file={p.name} ts={ts} type={mtype} subtype={subtype} len={length}")


# ---------------------------------------------------------------------------
# self-test on a synthetic truncated multi-block MRT stream
# ---------------------------------------------------------------------------

def _syn_attrs(rng: random.Random, aspl: int) -> bytes:
    segs = b""
    remaining = aspl
    while remaining > 0:
        c = min(remaining, rng.randint(1, 255))
        segs += bytes([2, c]) + b"".join(rng.getrandbits(32).to_bytes(4, "big") for _ in range(c))
        remaining -= c
    if rng.random() < 0.05:
        segs += bytes([1, 2]) + b"\x00" * 8  # AS_SET counts 1
    origin = bytes([0x40, 1, 1, rng.randint(0, 2)])
    if len(segs) > 255 or rng.random() < 0.3:
        aspath = bytes([0x50, 2]) + len(segs).to_bytes(2, "big") + segs  # extended length
    else:
        aspath = bytes([0x40, 2, len(segs)]) + segs
    nexthop = bytes([0x40, 3, 4]) + rng.getrandbits(32).to_bytes(4, "big")
    comm = b""
    if rng.random() < 0.5:
        n = rng.randint(1, 40)
        comm = bytes([0xC0, 8, 4 * n]) + rng.randbytes(4 * n)
    return origin + aspath + nexthop + comm


def _synthetic(rng: random.Random, n_prefixes: int, dump_ts: int, peers: int, extra_subtypes: bool):
    recs = []
    expect = []  # (record_end_offset, [values])
    pit = b"\x0a\x00\x00\x01" + (11).to_bytes(2, "big") + b"VRF default" + peers.to_bytes(2, "big")
    for i in range(peers):
        t = rng.choice([0, 2, 1, 3])
        pit += bytes([t]) + rng.randbytes(4) + rng.randbytes(16 if t & 1 else 4) + rng.randbytes(4 if t & 2 else 2)
    recs.append(HDR.pack(dump_ts, 13, 1, len(pit)) + pit)
    off = len(recs[0])
    expect.append((off, []))
    for seq in range(n_prefixes):
        if extra_subtypes and seq % 97 == 50:
            body = seq.to_bytes(4, "big") + bytes([48]) + rng.randbytes(6) + (0).to_bytes(2, "big")
            r = HDR.pack(dump_ts, 13, 4, len(body)) + body
            recs.append(r)
            off += len(r)
            expect.append((off, []))
            continue
        plen = rng.choice([0, 8, 16, 19, 22, 24, 24, 24, 32])
        body = seq.to_bytes(4, "big") + bytes([plen]) + rng.randbytes((plen + 7) // 8)
        n = rng.randint(1, min(peers, 60))
        lens = sorted(rng.randint(0, 12) for _ in range(n))
        if rng.random() < 0.01:
            lens[-1] = 300  # long prepending path, needs extended length
        body += n.to_bytes(2, "big")
        vals = []
        for L in lens:
            v = dump_ts - int(rng.expovariate(1 / 400000)) if rng.random() < 0.7 else dump_ts - 86400 * 3 - rng.randint(0, 5)
            attrs = _syn_attrs(rng, L)
            body += ENTRY_HDR.pack(rng.randrange(peers), v, len(attrs)) + attrs
            vals.append(v)
        r = HDR.pack(dump_ts, 13, 2, len(body)) + body
        recs.append(r)
        off += len(r)
        expect.append((off, vals))
    return b"".join(recs), expect


def cmd_selftest(a: argparse.Namespace) -> None:
    import tempfile
    rng = random.Random(1234)
    dump_ts = calendar.timegm((2025, 6, 1, 0, 0, 0))
    with tempfile.TemporaryDirectory(prefix="linx_mrt_selftest_") as tmpd:
        for case, (n_pref, level, cut_frac, extra) in enumerate(
            [(3000, 1, 0.6, False), (3000, 1, 1.0, False), (2500, 1, 0.37, True), (200, 9, 1.0, False)]
        ):
            stream, expect = _synthetic(rng, n_pref, dump_ts, peers=137, extra_subtypes=extra)
            comp = bz2.compress(stream, level)
            cut = int(len(comp) * cut_frac)
            path = Path(tmpd) / "rib.20250601.0000.prefix6000000.bz2"
            path.write_bytes(comp[:cut])
            dec_len = len(bz2.BZ2Decompressor().decompress(comp[:cut]))
            want = [v for end, vs in expect if end <= dec_len for v in vs]
            want_b = b"".join(v.to_bytes(4, "little") for v in want)
            b_out, b_st = derive_build(str(path))
            v_out, v_st = derive_verify(str(path))
            assert b_out == want_b, f"case {case}: build decoder mismatch ({len(b_out)} vs {len(want_b)})"
            assert v_out == want_b, f"case {case}: verify decoder mismatch"
            for k in ("entries", "trailing_partial_bytes", "prefixes_multi_valued", "prefixes_nondecreasing",
                      "skipped_subtypes", "first_prefix", "last_prefix", "peer_count", "rib_ipv4_unicast_records"):
                assert b_st[k] == v_st[k], f"case {case}: stat {k} differs {b_st[k]} vs {v_st[k]}"
            if cut_frac < 1.0:
                assert dec_len < len(stream) and b_st["trailing_partial_bytes"] > 0, f"case {case}: not truncated"
            else:
                assert b_st["trailing_partial_bytes"] == 0 and dec_len == len(stream), f"case {case}: full stream"
            print(f"selftest case {case}: comp={len(comp)} cut={cut} decompressed={dec_len}/{len(stream)} "
                  f"entries={b_st['entries']} trailing_partial={b_st['trailing_partial_bytes']} "
                  f"skipped={b_st['skipped_subtypes']} OK")
        # negative tests: corrupted entry length must be fatal in both decoders
        stream, expect = _synthetic(rng, 50, dump_ts, peers=10, extra_subtypes=False)
        bad = bytearray(stream)
        first_rib = expect[0][0]
        bad[first_rib + 4:first_rib + 6] = (99).to_bytes(2, "big")  # MRT type 99
        path = Path(tmpd) / "rib.20250601.0000.prefix6000000.bz2"
        path.write_bytes(bz2.compress(bytes(bad)))
        for fn in (derive_build, derive_verify):
            try:
                fn(str(path))
            except MrtError:
                pass
            else:
                raise AssertionError(f"{fn.__name__} accepted a non-TD2 record")
        # out-of-range originated time must be fatal
        stream, expect = _synthetic(rng, 50, dump_ts, peers=10, extra_subtypes=False)
        bad = bytearray(stream)
        o = expect[0][0] + 12 + 4
        plen = bad[o]
        o += 1 + (plen + 7) // 8 + 2 + 2
        bad[o:o + 4] = (dump_ts + 7200).to_bytes(4, "big")
        path.write_bytes(bz2.compress(bytes(bad)))
        for fn in (derive_build, derive_verify):
            try:
                fn(str(path))
            except MrtError:
                pass
            else:
                raise AssertionError(f"{fn.__name__} accepted a future originated time")
    print("selftest_ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--manifest", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--jobs", type=int, default=0)
    p = sub.add_parser("check")
    p.add_argument("file")
    sub.add_parser("selftest")
    a = ap.parse_args()
    {"build": cmd_build, "verify": cmd_verify, "check": cmd_check, "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    main()
