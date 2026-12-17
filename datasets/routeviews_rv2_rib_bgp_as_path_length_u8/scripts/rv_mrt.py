#!/usr/bin/env python3
"""RouteViews route-views2 MRT TABLE_DUMP_V2 RIB -> per-entry BGP AS-path length (uint8).

Pure standard library. Two independent decoders live here:

* ``derive_build``  - bz2.open() stream + struct.unpack_from parsing (used by build)
* ``derive_verify`` - chunked bz2.BZ2Decompressor (multi-stream aware) +
  int.from_bytes parsing over a sliding bytearray (used by verify)

Both apply the same policy (see POLICY below) and must produce byte-identical
output; verify re-derives every sample and compares SHA-256.

POLICY
  * Only MRT type 13 (TABLE_DUMP_V2) records are accepted; any other MRT type
    is fatal. Exactly one PEER_INDEX_TABLE (subtype 1) must precede the RIB
    records. Only subtype 2 (RIB_IPV4_UNICAST) entries are emitted; subtype 4
    (RIB_IPV6_UNICAST) and every other subtype (multicast, generic, ADD-PATH
    8-12) are skipped and counted.
  * Entries are emitted in native file order (record order, then entry order
    inside each record). The 2025-2026 route-views2 dumps list each prefix's peer
    entries in ascending AS-path length; verify asserts that single ordering
    regime (>= MIN_NONDECREASING_FRACTION of multi-valued prefixes).
  * AS-path length = sum of ASN counts of AS_SEQUENCE (2) segments + 1 per
    AS_SET (1) segment; AS_CONFED_SEQUENCE (3) / AS_CONFED_SET (4) count 0
    (RFC 4271 9.1.2.2). TABLE_DUMP_V2 AS_PATH always carries 4-byte ASNs
    (RFC 6396 4.3.4). Any other segment type is fatal.
  * An entry whose attribute block has no AS_PATH (type 2) attribute is
    skipped (not emitted) and counted; more than MAX_MISSING_FRACTION of the
    entries missing AS_PATH is fatal. A present but empty AS_PATH emits 0.
  * An entry whose AS-path length exceeds 255 (cannot be stored in uint8;
    pathological AS prepending, 257-260 hops, seen 1-10 times per 2026 file)
    is skipped (not emitted), counted and its length recorded; more than
    MAX_OVER_255 such entries in one file is fatal. Nothing is clamped.
  * Any structural inconsistency (truncated record, attribute overrun, record
    length mismatch, peer index out of range) is fatal.
"""
from __future__ import annotations

import argparse
import bz2
import calendar
import collections
import hashlib
import json
import os
import struct
import sys
import time
import tomllib
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

DATASET_ID = "routeviews_rv2_rib_bgp_as_path_length_u8"
SERIES_ID = DATASET_ID
MRT_TABLE_DUMP_V2 = 13
ST_PEER_INDEX_TABLE = 1
ST_RIB_IPV4_UNICAST = 2
MAX_MISSING_FRACTION = 0.001
MAX_OVER_255 = 100
MIN_NONDECREASING_FRACTION = 0.999
READ_CHUNK = 1 << 20

HDR = struct.Struct(">IHHI")
U16 = struct.Struct(">H")
U32 = struct.Struct(">I")
ENTRY_HDR = struct.Struct(">HIH")


class MrtError(Exception):
    pass


def new_stats() -> dict:
    return {
        "mrt_records": 0,
        "peer_index_tables": 0,
        "peer_count": 0,
        "rib_ipv4_unicast_records": 0,
        "skipped_subtypes": {},
        "entries_seen": 0,
        "entries_emitted": 0,
        "entries_missing_as_path": 0,
        "entries_empty_as_path": 0,
        "entries_over_255": 0,
        "over_255_lengths": [],
        "segments": {"as_set": 0, "as_sequence": 0, "as_confed_sequence": 0, "as_confed_set": 0},
        "entries_with_confed_segments": 0,
        "decompressed_bytes": 0,
        "first_timestamp": None,
        # dump-order regime: prefixes whose emitted entries hold >1 distinct value,
        # and how many of those are non-decreasing in path length
        "prefixes_multi_valued": 0,
        "prefixes_nondecreasing": 0,
    }


def _order_stats(out: bytearray, start: int, st: dict) -> None:
    vals = out[start:]
    if len(set(vals)) > 1:
        st["prefixes_multi_valued"] += 1
        if all(x <= y for x, y in zip(vals, vals[1:])):
            st["prefixes_nondecreasing"] += 1


# ---------------------------------------------------------------------------
# build decoder: bz2.open + struct
# ---------------------------------------------------------------------------

def _peer_index_count_struct(body: bytes) -> int:
    # collector BGP ID (4), view name length (2), view name, peer count (2), peers
    if len(body) < 8:
        raise MrtError("PEER_INDEX_TABLE truncated")
    (vlen,) = U16.unpack_from(body, 4)
    off = 6 + vlen
    (count,) = U16.unpack_from(body, off)
    off += 2
    for _ in range(count):
        ptype = body[off]
        off += 1 + 4  # type + peer BGP ID
        off += 16 if ptype & 0x01 else 4
        off += 4 if ptype & 0x02 else 2
    if off != len(body):
        raise MrtError(f"PEER_INDEX_TABLE length mismatch parsed={off} len={len(body)}")
    return count


def _parse_rib_struct(body: bytes, peer_count: int, out: bytearray, st: dict) -> None:
    unpack_hdr = ENTRY_HDR.unpack_from
    plen = body[4]
    if plen > 32:
        raise MrtError(f"IPv4 prefix length {plen} > 32")
    off = 5 + ((plen + 7) >> 3)
    (n_entries,) = U16.unpack_from(body, off)
    off += 2
    segs = st["segments"]
    blen = len(body)
    start = len(out)
    for _ in range(n_entries):
        peer_idx, _orig, alen = unpack_hdr(body, off)
        off += 8
        if peer_idx >= peer_count:
            raise MrtError(f"peer index {peer_idx} >= peer count {peer_count}")
        aend = off + alen
        if aend > blen:
            raise MrtError("attribute block overruns record")
        st["entries_seen"] += 1
        p = off
        found = False
        length = 0
        while p < aend:
            flags = body[p]
            atype = body[p + 1]
            if flags & 0x10:
                (vlen,) = U16.unpack_from(body, p + 2)
                p += 4
            else:
                vlen = body[p + 2]
                p += 3
            vend = p + vlen
            if vend > aend:
                raise MrtError("attribute overruns attribute block")
            if atype == 2:
                if found:
                    raise MrtError("duplicate AS_PATH attribute")
                found = True
                confed = False
                q = p
                while q < vend:
                    stype = body[q]
                    cnt = body[q + 1]
                    q += 2 + 4 * cnt
                    if stype == 2:
                        length += cnt
                        segs["as_sequence"] += 1
                    elif stype == 1:
                        length += 1
                        segs["as_set"] += 1
                    elif stype == 3:
                        segs["as_confed_sequence"] += 1
                        confed = True
                    elif stype == 4:
                        segs["as_confed_set"] += 1
                        confed = True
                    else:
                        raise MrtError(f"unknown AS_PATH segment type {stype}")
                if q != vend:
                    raise MrtError("AS_PATH segment overrun")
                if confed:
                    st["entries_with_confed_segments"] += 1
            p = vend
        if p != aend:
            raise MrtError("attribute walk did not end at attribute block end")
        off = aend
        if not found:
            st["entries_missing_as_path"] += 1
            continue
        if length > 255:
            st["entries_over_255"] += 1
            st["over_255_lengths"].append(length)
            continue
        if length == 0:
            st["entries_empty_as_path"] += 1
        out.append(length)
    if off != blen:
        raise MrtError(f"RIB record length mismatch parsed={off} len={blen}")
    _order_stats(out, start, st)


def derive_build(path: str) -> tuple[bytes, dict]:
    st = new_stats()
    out = bytearray()
    peer_count = None
    with bz2.open(path, "rb") as fh:
        reader = fh
        while True:
            hdr = reader.read(12)
            if not hdr:
                break
            if len(hdr) != 12:
                raise MrtError("truncated MRT header")
            ts, mtype, subtype, length = HDR.unpack(hdr)
            body = reader.read(length)
            if len(body) != length:
                raise MrtError("truncated MRT body")
            st["decompressed_bytes"] += 12 + length
            st["mrt_records"] += 1
            if st["first_timestamp"] is None:
                st["first_timestamp"] = ts
            if mtype != MRT_TABLE_DUMP_V2:
                raise MrtError(f"unexpected MRT type {mtype}")
            if subtype == ST_PEER_INDEX_TABLE:
                if peer_count is not None or st["mrt_records"] != 1:
                    raise MrtError("PEER_INDEX_TABLE must be the single first record")
                peer_count = _peer_index_count_struct(body)
                st["peer_index_tables"] += 1
                st["peer_count"] = peer_count
            elif subtype == ST_RIB_IPV4_UNICAST:
                if peer_count is None:
                    raise MrtError("RIB record before PEER_INDEX_TABLE")
                st["rib_ipv4_unicast_records"] += 1
                _parse_rib_struct(body, peer_count, out, st)
            else:
                k = str(subtype)
                st["skipped_subtypes"][k] = st["skipped_subtypes"].get(k, 0) + 1
    _finish(st, out)
    return bytes(out), st


# ---------------------------------------------------------------------------
# verify decoder: chunked BZ2Decompressor + int.from_bytes
# ---------------------------------------------------------------------------

def _iter_decompressed(path: str):
    with open(path, "rb") as fh:
        dec = bz2.BZ2Decompressor()
        started = False
        streams = 0
        while True:
            chunk = fh.read(READ_CHUNK)
            if not chunk:
                break
            while chunk:
                started = True
                data = dec.decompress(chunk)
                if data:
                    yield data
                if dec.eof:
                    streams += 1
                    chunk = dec.unused_data
                    dec = bz2.BZ2Decompressor()
                    started = False
                else:
                    chunk = b""
        if started or streams == 0:
            raise MrtError("bz2 stream truncated (no end-of-stream marker)")


def _be(b, off: int, n: int) -> int:
    return int.from_bytes(b[off:off + n], "big")


def derive_verify(path: str) -> tuple[bytes, dict]:
    st = new_stats()
    out = bytearray()
    buf = bytearray()
    pos = 0
    peer_count = None
    segs = st["segments"]

    def records():
        nonlocal buf, pos
        for data in _iter_decompressed(path):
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
        if len(buf) - pos:
            raise MrtError(f"{len(buf) - pos} trailing bytes after last MRT record")

    for rec in records():
        st["mrt_records"] += 1
        ts = _be(rec, 0, 4)
        mtype = _be(rec, 4, 2)
        subtype = _be(rec, 6, 2)
        if st["first_timestamp"] is None:
            st["first_timestamp"] = ts
        if mtype != MRT_TABLE_DUMP_V2:
            raise MrtError(f"unexpected MRT type {mtype}")
        if subtype == ST_PEER_INDEX_TABLE:
            if peer_count is not None or st["mrt_records"] != 1:
                raise MrtError("PEER_INDEX_TABLE must be the single first record")
            o = 12 + 4
            vlen = _be(rec, o, 2)
            o += 2 + vlen
            peer_count = _be(rec, o, 2)
            o += 2
            for _ in range(peer_count):
                ptype = rec[o]
                o += 5 + (16 if ptype & 1 else 4) + (4 if ptype & 2 else 2)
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
        o = 12 + 4
        plen = rec[o]
        if plen > 32:
            raise MrtError("IPv4 prefix length > 32")
        o += 1 + (plen + 7) // 8
        n_entries = _be(rec, o, 2)
        o += 2
        first = len(out)
        for _ in range(n_entries):
            peer_idx = _be(rec, o, 2)
            alen = _be(rec, o + 6, 2)
            o += 8
            if peer_idx >= peer_count:
                raise MrtError("peer index out of range")
            end = o + alen
            if end > len(rec):
                raise MrtError("attribute block overruns record")
            st["entries_seen"] += 1
            values = []
            confed = False
            a = o
            while a < end:
                flags, atype = rec[a], rec[a + 1]
                if flags & 0x10:
                    vlen = _be(rec, a + 2, 2)
                    a += 4
                else:
                    vlen = rec[a + 2]
                    a += 3
                if a + vlen > end:
                    raise MrtError("attribute overruns block")
                if atype == 2:
                    total = 0
                    s = a
                    while s < a + vlen:
                        stype, cnt = rec[s], rec[s + 1]
                        if stype == 1:
                            total += 1
                            segs["as_set"] += 1
                        elif stype == 2:
                            total += cnt
                            segs["as_sequence"] += 1
                        elif stype in (3, 4):
                            segs["as_confed_sequence" if stype == 3 else "as_confed_set"] += 1
                            confed = True
                        else:
                            raise MrtError(f"unknown segment type {stype}")
                        s += 2 + cnt * 4
                    if s != a + vlen:
                        raise MrtError("AS_PATH segment overrun")
                    values.append(total)
                a += vlen
            if a != end:
                raise MrtError("attribute walk mismatch")
            o = end
            if len(values) > 1:
                raise MrtError("duplicate AS_PATH attribute")
            if confed:
                st["entries_with_confed_segments"] += 1
            if not values:
                st["entries_missing_as_path"] += 1
                continue
            if values[0] > 255:
                st["entries_over_255"] += 1
                st["over_255_lengths"].append(values[0])
                continue
            if values[0] == 0:
                st["entries_empty_as_path"] += 1
            out.append(values[0])
        if o != len(rec):
            raise MrtError("RIB record length mismatch")
        vals = out[first:]
        if len(set(vals)) > 1:
            st["prefixes_multi_valued"] += 1
            if sorted(vals) == list(vals):
                st["prefixes_nondecreasing"] += 1
    _finish(st, out)
    return bytes(out), st


def _finish(st: dict, out: bytearray) -> None:
    st["entries_emitted"] = len(out)
    if st["peer_index_tables"] != 1:
        raise MrtError("expected exactly one PEER_INDEX_TABLE")
    if st["entries_seen"] == 0:
        raise MrtError("no RIB_IPV4_UNICAST entries")
    if st["entries_missing_as_path"] > MAX_MISSING_FRACTION * st["entries_seen"]:
        raise MrtError(f"too many entries without AS_PATH: {st['entries_missing_as_path']}/{st['entries_seen']}")
    if st["entries_over_255"] > MAX_OVER_255:
        raise MrtError(f"too many entries with AS-path length > 255: {st['entries_over_255']}")
    st["over_255_lengths"].sort()


def histogram(data: bytes) -> dict:
    c = collections.Counter(data)
    return {str(k): c[k] for k in sorted(c)}


# ---------------------------------------------------------------------------
# recipe plumbing
# ---------------------------------------------------------------------------

def load_resources(manifest_path: Path) -> list[dict]:
    manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    res = [r for r in manifest["resources"] if r["id"].startswith("rib_")]
    if not res:
        raise SystemExit("manifest lists no rib_ resources")
    return res


def sample_name(res: dict) -> str:
    # rib.20250101.0000.bz2 -> rib_20250101_0000.u8
    base = Path(res["local_path"]).name
    if not (base.startswith("rib.") and base.endswith(".bz2")):
        raise SystemExit(f"unexpected resource file name {base}")
    return base[:-4].replace(".", "_") + ".u8"


def _build_one(args: tuple) -> dict:
    src, sample_path, stats_path, expected_size = args
    sample_path = Path(sample_path)
    stats_path = Path(stats_path)
    if stats_path.is_file() and sample_path.is_file():
        prev = json.loads(stats_path.read_text())
        if "entries_over_255" in prev and prev.get("sample_size_bytes") == sample_path.stat().st_size:
            h = hashlib.sha256(sample_path.read_bytes()).hexdigest()
            if h == prev.get("sha256"):
                prev["resumed"] = True
                return prev
    if os.path.getsize(src) != expected_size:
        raise SystemExit(f"{src}: size {os.path.getsize(src)} != pinned {expected_size}")
    t0 = time.time()
    data, st = derive_build(src)
    tmp = sample_path.with_suffix(".part")
    tmp.write_bytes(data)
    os.replace(tmp, sample_path)
    st.update(
        source=os.path.basename(src),
        sample_size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        min=min(data),
        max=max(data),
        histogram=histogram(data),
        seconds=round(time.time() - t0, 1),
    )
    tmp = stats_path.with_suffix(".part")
    tmp.write_text(json.dumps(st, indent=1, sort_keys=True))
    os.replace(tmp, stats_path)
    return st


def cmd_build(a: argparse.Namespace) -> None:
    data_root = Path(a.data_root)
    resources = load_resources(Path(a.manifest))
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
        name = sample_name(r)
        jobs.append((str(src), str(samples_dir / name), str(stats_dir / (name + ".json")), int(r["size_bytes"])))
    workers = max(1, min(len(jobs), int(a.jobs or os.cpu_count() or 1)))
    print(f"build samples={len(jobs)} workers={workers}", flush=True)
    rows = []
    with ProcessPoolExecutor(max_workers=workers) as ex:
        results = list(ex.map(_build_one, jobs))
    total = 0
    agg = collections.Counter()
    for (src, spath, _, _), st in zip(jobs, results):
        rel = os.path.relpath(spath, data_root)
        print(
            f"sample {os.path.basename(spath)} entries_seen={st['entries_seen']} emitted={st['entries_emitted']} "
            f"missing_as_path={st['entries_missing_as_path']} empty={st['entries_empty_as_path']} "
            f"over_255={st['entries_over_255']}{st['over_255_lengths']} "
            f"confed_entries={st['entries_with_confed_segments']} as_set={st['segments']['as_set']} "
            f"peers={st['peer_count']} nondecreasing_prefixes={st['prefixes_nondecreasing']}/{st['prefixes_multi_valued']} "
            f"skipped_subtypes={st['skipped_subtypes']} min={st['min']} max={st['max']} "
            f"resumed={st.get('resumed', False)} seconds={st.get('seconds')}",
            flush=True,
        )
        total += st["sample_size_bytes"]
        for k, v in st["histogram"].items():
            agg[int(k)] += v
        rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": st["sample_size_bytes"],
                "value_count": st["sample_size_bytes"],
                "min": st["min"],
                "max": st["max"],
                "sha256": st["sha256"],
                "source_file": st["source"],
                "mrt_first_timestamp": st["first_timestamp"],
                "peer_count": st["peer_count"],
                "entries_missing_as_path": st["entries_missing_as_path"],
                "entries_over_255_skipped": st["entries_over_255"],
            }
        )
    if total > 1_000_000_000:
        raise SystemExit(f"primary output {total} exceeds 1,000,000,000 bytes")
    tmp = index_path.with_suffix(".part")
    tmp.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    os.replace(tmp, index_path)
    print(f"build_done samples={len(rows)} total_bytes={total}")
    print(f"aggregate_histogram={dict(sorted(agg.items()))}")


def _verify_one(args: tuple) -> dict:
    src, sample_path = args
    data, st = derive_verify(src)
    stored = Path(sample_path).read_bytes()
    return {
        "match": data == stored,
        "sha256": hashlib.sha256(stored).hexdigest(),
        "len": len(stored),
        "min": min(stored) if stored else None,
        "max": max(stored) if stored else None,
        "distinct": len(set(stored)),
        "hist": histogram(stored),
        "missing": st["entries_missing_as_path"],
        "over255": st["entries_over_255"],
        "over255_lengths": st["over_255_lengths"],
        "seen": st["entries_seen"],
        "peer_count": st["peer_count"],
        "first_timestamp": st["first_timestamp"],
        "multi": st["prefixes_multi_valued"],
        "nondec": st["prefixes_nondecreasing"],
    }


def cmd_verify(a: argparse.Namespace) -> None:
    data_root = Path(a.data_root)
    manifest = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    resources = load_resources(Path(a.manifest))
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        raise SystemExit("manifest must declare exactly one primary series")
    series = series[0]
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in samples_dir.iterdir() if p.is_file())
    expected_names = sorted(sample_name(r) for r in resources)
    if on_disk != expected_names:
        raise SystemExit(f"sample directory mismatch: extra={set(on_disk)-set(expected_names)} missing={set(expected_names)-set(on_disk)}")
    if len(rows) != len(resources):
        raise SystemExit(f"index rows {len(rows)} != resources {len(resources)}")
    jobs = []
    for r in resources:
        src = data_root / r["local_path"]
        if src.stat().st_size != int(r["size_bytes"]):
            raise SystemExit(f"{src} size mismatch vs manifest")
        if r.get("sha256"):
            h = hashlib.sha256()
            with open(src, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 22), b""):
                    h.update(chunk)
            if h.hexdigest() != r["sha256"]:
                raise SystemExit(f"{src} sha256 mismatch vs manifest")
        spath = samples_dir / sample_name(r)
        rel = os.path.relpath(spath, data_root)
        if rel not in by_path:
            raise SystemExit(f"index lacks {rel}")
        jobs.append((str(src), str(spath)))
    workers = max(1, min(len(jobs), int(a.jobs or os.cpu_count() or 1)))
    print(f"verify samples={len(jobs)} workers={workers} (independent re-derivation)", flush=True)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        results = list(ex.map(_verify_one, jobs))
    total = 0
    agg = collections.Counter()
    timestamps = []
    for (src, spath), res in zip(jobs, results):
        rel = os.path.relpath(spath, data_root)
        row = by_path[rel]
        name = os.path.basename(spath)
        if not res["match"]:
            raise SystemExit(f"{name}: re-derived bytes differ from stored sample")
        for key, want in (
            ("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"), ("bit_width", 8),
            ("endianness", "little"), ("element_size_bytes", 1),
        ):
            if row.get(key) != want:
                raise SystemExit(f"{name}: index {key}={row.get(key)!r} != {want!r}")
        if row["sample_size_bytes"] != res["len"] or row["value_count"] != res["len"]:
            raise SystemExit(f"{name}: index size/value_count mismatch")
        if row.get("entries_missing_as_path") != res["missing"] or row.get("entries_over_255_skipped") != res["over255"]:
            raise SystemExit(f"{name}: index skip counts differ from independent re-derivation")
        if row["sha256"] != res["sha256"] or row["min"] != res["min"] or row["max"] != res["max"]:
            raise SystemExit(f"{name}: index sha256/min/max mismatch with stored bytes")
        if res["len"] < 1_000_000:
            raise SystemExit(f"{name}: implausibly small RIB ({res['len']} entries)")
        if res["distinct"] < 10 or res["min"] == res["max"]:
            raise SystemExit(f"{name}: degenerate value set distinct={res['distinct']}")
        hist = {int(k): v for k, v in res["hist"].items()}
        mode = max(hist, key=hist.get)
        if not 2 <= mode <= 6:
            raise SystemExit(f"{name}: implausible AS-path length mode {mode}")
        if hist[mode] > 0.8 * res["len"]:
            raise SystemExit(f"{name}: one value fills >80% of the sample")
        # single dump-order regime (2025-2026 route-views2 dumps list each prefix's
        # peer entries in ascending AS-path length; 2024 dumps did not)
        if res["multi"] < 100_000 or res["nondec"] < MIN_NONDECREASING_FRACTION * res["multi"]:
            raise SystemExit(
                f"{name}: dump-order regime mismatch nondecreasing={res['nondec']}/{res['multi']} multi-valued prefixes"
            )
        if res["peer_count"] < 5:
            raise SystemExit(f"{name}: peer table too small ({res['peer_count']})")
        # file name date must match the MRT dump timestamp (00:00 UTC on the 1st, +/- 1 h)
        stamp = name.split("_")[1]
        want_ts = calendar.timegm(time.strptime(stamp, "%Y%m%d"))
        if abs(res["first_timestamp"] - want_ts) > 3600:
            raise SystemExit(f"{name}: MRT timestamp {res['first_timestamp']} far from {stamp} 00:00 UTC")
        timestamps.append(res["first_timestamp"])
        total += res["len"]
        for k, v in hist.items():
            agg[k] += v
        print(
            f"ok {name} entries={res['len']} missing_as_path={res['missing']} "
            f"over_255_skipped={res['over255']}{res['over255_lengths']} peers={res['peer_count']} "
            f"min={res['min']} max={res['max']} mode={mode} distinct={res['distinct']} "
            f"nondecreasing_prefixes={res['nondec']}/{res['multi']}",
            flush=True,
        )
    if len(set(timestamps)) != len(timestamps):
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
    print(f"verify_ok samples={len(rows)} total_bytes={total}")
    print(f"aggregate_histogram={dict(sorted(agg.items()))}")


def cmd_check(a: argparse.Namespace) -> None:
    """Validate the first MRT record of a downloaded .bz2 (used by download.sh)."""
    dec = bz2.BZ2Decompressor()
    with open(a.file, "rb") as fh:
        head = fh.read(4)
        if head[:3] != b"BZh" or head[3:4] not in b"123456789":
            raise SystemExit(f"{a.file}: not a bzip2 stream (magic {head!r})")
        fh.seek(0)
        data = b""
        while len(data) < 12:
            chunk = fh.read(1 << 16)
            if not chunk:
                break
            data += dec.decompress(chunk)
    if len(data) < 12:
        raise SystemExit(f"{a.file}: cannot decompress an MRT header")
    ts, mtype, subtype, length = HDR.unpack_from(data, 0)
    if mtype != MRT_TABLE_DUMP_V2 or subtype != ST_PEER_INDEX_TABLE:
        raise SystemExit(f"{a.file}: first MRT record type={mtype} subtype={subtype}, want 13/1")
    stamp = Path(a.file).name.split(".")[1]
    want_ts = calendar.timegm(time.strptime(stamp, "%Y%m%d"))
    if abs(ts - want_ts) > 3600:
        raise SystemExit(f"{a.file}: MRT timestamp {ts} does not match file date {stamp}")
    print(f"mrt_header_ok file={Path(a.file).name} ts={ts} type={mtype} subtype={subtype} len={length}")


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
    a = ap.parse_args()
    {"build": cmd_build, "verify": cmd_verify, "check": cmd_check}[a.cmd](a)


if __name__ == "__main__":
    main()
