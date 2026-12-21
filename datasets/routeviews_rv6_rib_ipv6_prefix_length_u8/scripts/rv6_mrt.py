#!/usr/bin/env python3
"""route-views6 MRT TABLE_DUMP_V2 RIB -> uint8 IPv6 prefix-length samples.

Pure standard library. Two independently written decoders:

* decoder A (build):  bz2.open streaming reader + struct.unpack
* decoder B (verify): chunked multi-stream BZ2Decompressor + int.from_bytes

Both walk every MRT record, require one PEER_INDEX_TABLE first, emit the
prefix-length byte of every TABLE_DUMP_V2 subtype 4 (RIB_IPV6_UNICAST) record
in file order, fully walk each record's RIB entries (peer index range check,
attribute-length consumption, entry count vs record length) and count the
skipped known subtypes. Unknown MRT types/subtypes are fatal.

Subcommands: check, build, verify, selftest.
"""
from __future__ import annotations

import argparse
import bz2
import calendar
import hashlib
import json
import os
import re
import struct
import sys
import tomllib
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

DATASET_ID = "routeviews_rv6_rib_ipv6_prefix_length_u8"
SERIES_ID = DATASET_ID
MRT_TD2 = 13
ST_PEER_INDEX = 1
ST_RIB_IPV6_UNICAST = 4
# Known TABLE_DUMP_V2 subtypes (RFC 6396, RFC 8050) that are skipped and counted.
SKIPPED_SUBTYPES = {
    2: "RIB_IPV4_UNICAST",
    3: "RIB_IPV4_MULTICAST",
    5: "RIB_IPV6_MULTICAST",
    6: "RIB_GENERIC",
    8: "RIB_IPV4_UNICAST_ADDPATH",
    9: "RIB_IPV4_MULTICAST_ADDPATH",
    10: "RIB_IPV6_UNICAST_ADDPATH",
    11: "RIB_IPV6_MULTICAST_ADDPATH",
    12: "RIB_GENERIC_ADDPATH",
}
NAME_RE = re.compile(r"rib\.(\d{8})\.(\d{4})\.bz2$")
MAX_INVERSION_FRACTION = 0.001
MAX_PRIMARY_BYTES = 1_000_000_000


class MrtError(Exception):
    pass


def name_epoch(name: str) -> int:
    m = NAME_RE.search(name)
    if not m:
        raise MrtError(f"unexpected file name {name}")
    d, hm = m.group(1), m.group(2)
    return calendar.timegm((int(d[:4]), int(d[4:6]), int(d[6:]), int(hm[:2]), int(hm[2:]), 0))


# --------------------------------------------------------------------------
# decoder A (build): bz2.open + struct
# --------------------------------------------------------------------------
_HDR = struct.Struct(">IHHI")
_U16 = struct.Struct(">H")
_U32 = struct.Struct(">I")


def _a_peer_count(body: bytes) -> int:
    off = 4  # collector BGP ID
    (vlen,) = _U16.unpack_from(body, off)
    off += 2 + vlen
    (n,) = _U16.unpack_from(body, off)
    off += 2
    for _ in range(n):
        ptype = body[off]
        off += 1 + 4 + (16 if ptype & 1 else 4) + (4 if ptype & 2 else 2)
    if off != len(body):
        raise MrtError(f"PEER_INDEX_TABLE length mismatch {off} != {len(body)}")
    return n


def _a_rib(body: bytes, peer_count: int) -> tuple[int, int, int, int]:
    """Return (seq, prefix_len, entry_count, address_int) after a full walk."""
    if len(body) < 7:
        raise MrtError("short RIB_IPV6_UNICAST record")
    (seq,) = _U32.unpack_from(body, 0)
    plen = body[4]
    if plen > 128:
        raise MrtError(f"IPv6 prefix length {plen} > 128")
    nb = (plen + 7) // 8
    off = 5 + nb
    addr = int.from_bytes(body[5:off].ljust(16, b"\0"), "big")
    (n,) = _U16.unpack_from(body, off)
    off += 2
    for _ in range(n):
        if off + 8 > len(body):
            raise MrtError("RIB entry header overruns record")
        (pidx,) = _U16.unpack_from(body, off)
        if pidx >= peer_count:
            raise MrtError(f"peer index {pidx} >= peer count {peer_count}")
        (alen,) = _U16.unpack_from(body, off + 6)
        off += 8 + alen
    if off != len(body):
        raise MrtError(f"RIB record length mismatch: walked {off}, record {len(body)} (entries {n})")
    return seq, plen, n, addr


def new_stats() -> dict:
    return {
        "first_mrt_timestamp": None,
        "peer_count": None,
        "prefix_records": 0,
        "rib_entries": 0,
        "skipped_subtypes": {},
        "adjacent_duplicate_prefix_records": 0,
        "address_order_inversions": 0,
        "sequence_mismatches": 0,
    }


def derive_build(path: str) -> tuple[bytes, dict]:
    out = bytearray()
    st = new_stats()
    skipped: Counter = Counter()
    prev = None
    peer_count = None
    with bz2.open(path, "rb") as f:
        while True:
            hdr = f.read(12)
            if not hdr:
                break
            if len(hdr) != 12:
                raise MrtError("truncated MRT header")
            ts, mtype, sub, length = _HDR.unpack(hdr)
            body = f.read(length)
            if len(body) != length:
                raise MrtError("truncated MRT record body")
            if st["first_mrt_timestamp"] is None:
                st["first_mrt_timestamp"] = ts
                if mtype != MRT_TD2 or sub != ST_PEER_INDEX:
                    raise MrtError(f"first record is type {mtype}/{sub}, expected TD2 PEER_INDEX_TABLE")
            if mtype != MRT_TD2:
                raise MrtError(f"non-TABLE_DUMP_V2 MRT type {mtype}")
            if sub == ST_RIB_IPV6_UNICAST:
                if peer_count is None:
                    raise MrtError("RIB record before PEER_INDEX_TABLE")
                seq, plen, n, addr = _a_rib(body, peer_count)
                if seq != st["prefix_records"]:
                    st["sequence_mismatches"] += 1
                key = (addr, plen)
                if prev is not None:
                    if key == prev:
                        st["adjacent_duplicate_prefix_records"] += 1
                    elif key < prev:
                        st["address_order_inversions"] += 1
                prev = key
                out.append(plen)
                st["prefix_records"] += 1
                st["rib_entries"] += n
            elif sub == ST_PEER_INDEX:
                if peer_count is not None:
                    raise MrtError("second PEER_INDEX_TABLE")
                peer_count = _a_peer_count(body)
                st["peer_count"] = peer_count
            elif sub in SKIPPED_SUBTYPES:
                skipped[sub] += 1
            else:
                raise MrtError(f"unknown TABLE_DUMP_V2 subtype {sub}")
    st["skipped_subtypes"] = {SKIPPED_SUBTYPES[k]: v for k, v in sorted(skipped.items())}
    return bytes(out), st


# --------------------------------------------------------------------------
# decoder B (verify): chunked BZ2Decompressor + int.from_bytes
# --------------------------------------------------------------------------
def _iter_decompressed(path: str, chunk: int = 1 << 20):
    with open(path, "rb") as fh:
        dec = bz2.BZ2Decompressor()
        pending = b""
        while True:
            data = pending or fh.read(chunk)
            pending = b""
            if not data:
                if not dec.eof:
                    raise MrtError("truncated bzip2 stream")
                return
            out = dec.decompress(data)
            if out:
                yield out
            if dec.eof:
                rest = dec.unused_data
                dec = bz2.BZ2Decompressor()
                if rest:
                    pending = rest
                else:
                    nxt = fh.read(chunk)
                    if not nxt:
                        return
                    pending = nxt


def _be(b, off: int, n: int) -> int:
    return int.from_bytes(b[off:off + n], "big")


def derive_verify(path: str) -> tuple[bytes, dict]:
    vals = bytearray()
    st = new_stats()
    skipped: dict = {}
    buf = bytearray()
    pos = 0
    peers = -1
    last = None
    seen_first = False
    gen = _iter_decompressed(path)
    exhausted = False

    def need(k: int) -> bool:
        nonlocal buf, pos, exhausted
        while len(buf) - pos < k and not exhausted:
            try:
                chunk = next(gen)
            except StopIteration:
                exhausted = True
                break
            if pos:
                del buf[:pos]
                pos = 0
            buf += chunk
        return len(buf) - pos >= k

    while True:
        if not need(1):
            break
        if not need(12):
            raise MrtError("truncated MRT header (B)")
        ts = _be(buf, pos, 4)
        mtype = _be(buf, pos + 4, 2)
        sub = _be(buf, pos + 6, 2)
        length = _be(buf, pos + 8, 4)
        if not need(12 + length):
            raise MrtError("truncated MRT body (B)")
        b0 = pos + 12
        end = b0 + length
        if not seen_first:
            seen_first = True
            st["first_mrt_timestamp"] = ts
            if (mtype, sub) != (13, 1):
                raise MrtError("first record is not TD2 PEER_INDEX_TABLE (B)")
        if mtype != 13:
            raise MrtError(f"unexpected MRT type {mtype} (B)")
        if sub == 1:
            if peers >= 0:
                raise MrtError("duplicate PEER_INDEX_TABLE (B)")
            q = b0 + 4
            q += 2 + _be(buf, q, 2)
            peers = _be(buf, q, 2)
            q += 2
            for _ in range(peers):
                t = buf[q]
                q += 5
                q += 16 if (t & 0x01) else 4
                q += 4 if (t & 0x02) else 2
            if q != end:
                raise MrtError("PEER_INDEX_TABLE size mismatch (B)")
            st["peer_count"] = peers
        elif sub == 4:
            if peers < 0:
                raise MrtError("RIB before peer table (B)")
            if length < 7:
                raise MrtError("short RIB record (B)")
            seq = _be(buf, b0, 4)
            plen = buf[b0 + 4]
            if not 0 <= plen <= 128:
                raise MrtError("prefix length out of range (B)")
            nbytes = (plen + 7) >> 3
            pfx = bytes(buf[b0 + 5:b0 + 5 + nbytes]) + bytes(16 - nbytes)
            addr = int.from_bytes(pfx, "big")
            q = b0 + 5 + nbytes
            cnt = _be(buf, q, 2)
            q += 2
            k = 0
            while k < cnt:
                if q + 8 > end:
                    raise MrtError("entry overrun (B)")
                if _be(buf, q, 2) >= peers:
                    raise MrtError("peer index out of range (B)")
                q += 8 + _be(buf, q + 6, 2)
                k += 1
            if q != end:
                raise MrtError("RIB record size mismatch (B)")
            if seq != st["prefix_records"]:
                st["sequence_mismatches"] += 1
            cur = (addr, plen)
            if last is not None:
                if cur == last:
                    st["adjacent_duplicate_prefix_records"] += 1
                elif cur < last:
                    st["address_order_inversions"] += 1
            last = cur
            vals.append(plen)
            st["prefix_records"] += 1
            st["rib_entries"] += cnt
        elif sub in (2, 3, 5, 6, 8, 9, 10, 11, 12):
            skipped[sub] = skipped.get(sub, 0) + 1
        else:
            raise MrtError(f"unknown subtype {sub} (B)")
        pos = end
    st["skipped_subtypes"] = {SKIPPED_SUBTYPES[k]: skipped[k] for k in sorted(skipped)}
    return bytes(vals), st


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def histogram(data: bytes) -> dict:
    c = Counter(data)
    mode, mc = c.most_common(1)[0]
    return {
        "distinct_values": len(c),
        "mode_value": mode,
        "mode_fraction": round(mc / len(data), 6),
        "min_value": min(c),
        "max_value": max(c),
    }


def load_manifest(manifest_path: Path) -> dict:
    with open(manifest_path, "rb") as fh:
        return tomllib.load(fh)


def rib_resources(m: dict) -> list[dict]:
    return [r for r in m["resources"] if r["id"].startswith("rib_")]


def sample_name(res: dict) -> str:
    m = NAME_RE.search(res["local_path"])
    return f"rib_{m.group(1)}_{m.group(2)}.u8"


def _jobs(n: int, count: int) -> int:
    if n and n > 0:
        return n
    return max(1, min(8, os.cpu_count() or 1, count))


def check_semantics(path: str, st: dict, data: bytes) -> None:
    name = os.path.basename(path)
    delta = abs(st["first_mrt_timestamp"] - name_epoch(name))
    if delta > 3600:
        raise MrtError(f"{name}: first MRT timestamp {st['first_mrt_timestamp']} is {delta}s from file name time")
    if st["prefix_records"] < 1000:
        raise MrtError(f"{name}: only {st['prefix_records']} prefix records (<1000)")
    if st["address_order_inversions"] > MAX_INVERSION_FRACTION * st["prefix_records"]:
        raise MrtError(f"{name}: {st['address_order_inversions']} address-order inversions exceed {MAX_INVERSION_FRACTION:.1%}")


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------
def cmd_check(a: argparse.Namespace) -> None:
    """Cheap semantic check for download.sh: bzip2 magic, first MRT record is a
    TD2 PEER_INDEX_TABLE stamped within 1 h of the file-name time."""
    path = a.path
    with open(path, "rb") as fh:
        if fh.read(3) != b"BZh":
            raise SystemExit(f"FATAL: {path}: not a bzip2 file")
    head = bytearray()
    for chunk in _iter_decompressed(path):
        head += chunk
        if len(head) >= 12:
            break
    if len(head) < 12:
        raise SystemExit(f"FATAL: {path}: decompressed payload shorter than one MRT header")
    ts, mtype, sub, length = _HDR.unpack_from(head, 0)
    if (mtype, sub) != (MRT_TD2, ST_PEER_INDEX):
        raise SystemExit(f"FATAL: {path}: first MRT record {mtype}/{sub}, expected 13/1 (TD2 PEER_INDEX_TABLE)")
    delta = abs(ts - name_epoch(os.path.basename(path)))
    if delta > 3600:
        raise SystemExit(f"FATAL: {path}: MRT timestamp {ts} is {delta}s from the file-name time")
    print(f"mrt_ok {os.path.basename(path)} ts={ts} first=TD2/PEER_INDEX_TABLE")


def _build_one(args: tuple) -> dict:
    src, sample_path, stats_path, src_size = args
    sample_path = Path(sample_path)
    stats_path = Path(stats_path)
    if stats_path.is_file() and sample_path.is_file():
        prev = json.loads(stats_path.read_text())
        if prev.get("source_size_bytes") == src_size and prev.get("sample_size_bytes") == sample_path.stat().st_size:
            if hashlib.sha256(sample_path.read_bytes()).hexdigest() == prev.get("sample_sha256"):
                prev["resumed"] = True
                return prev
    data, st = derive_build(src)
    check_semantics(src, st, data)
    tmp = sample_path.with_suffix(".part")
    tmp.write_bytes(data)
    os.replace(tmp, sample_path)
    st.update(histogram(data))
    st["sample_size_bytes"] = len(data)
    st["sample_sha256"] = hashlib.sha256(data).hexdigest()
    st["source_file"] = os.path.basename(src)
    st["source_size_bytes"] = src_size
    stats_path.write_text(json.dumps(st, sort_keys=True, indent=1))
    st["resumed"] = False
    return st


def cmd_build(a: argparse.Namespace) -> None:
    m = load_manifest(Path(a.manifest))
    root = Path(a.data_root)
    res = rib_resources(m)
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    stats_dir = root / "filtered" / DATASET_ID / "stats"
    index_dir = root / "index" / DATASET_ID
    for d in (sample_dir, stats_dir, index_dir):
        d.mkdir(parents=True, exist_ok=True)
    jobs_args = []
    for r in res:
        src = root / r["local_path"]
        if not src.is_file() or src.stat().st_size != r["size_bytes"]:
            raise SystemExit(f"FATAL: missing or wrong-size local download {src}; run download.sh")
        name = sample_name(r)
        jobs_args.append((str(src), str(sample_dir / name), str(stats_dir / (name + ".json")), r["size_bytes"]))
    expected = {a_[1] for a_ in jobs_args}
    for p in sample_dir.iterdir():
        if str(p) not in expected:
            print(f"removing stale sample {p.name}")
            p.unlink()
    with ProcessPoolExecutor(max_workers=_jobs(a.jobs, len(jobs_args))) as ex:
        results = list(ex.map(_build_one, jobs_args))
    rows = []
    total = 0
    for r, (src, sp, _, _), st in zip(res, jobs_args, results):
        rel = os.path.relpath(sp, root)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": st["sample_size_bytes"],
            "value_count": st["sample_size_bytes"],
            "min_value": st["min_value"],
            "max_value": st["max_value"],
            "distinct_values": st["distinct_values"],
            "mode_value": st["mode_value"],
            "mode_fraction": st["mode_fraction"],
            "sample_sha256": st["sample_sha256"],
            "source_resource": r["id"],
            "source_url": r["url"],
            "mrt_first_timestamp": st["first_mrt_timestamp"],
            "peer_count": st["peer_count"],
            "prefix_records": st["prefix_records"],
            "rib_entries": st["rib_entries"],
            "adjacent_duplicate_prefix_records": st["adjacent_duplicate_prefix_records"],
            "address_order_inversions": st["address_order_inversions"],
            "sequence_mismatches": st["sequence_mismatches"],
            "skipped_subtypes": st["skipped_subtypes"],
        })
        total += st["sample_size_bytes"]
        print(f"sample {os.path.basename(sp)} values={st['sample_size_bytes']} entries={st['rib_entries']} peers={st['peer_count']} "
              f"mode={st['mode_value']}({st['mode_fraction']:.3f}) distinct={st['distinct_values']} dups={st['adjacent_duplicate_prefix_records']} "
              f"inv={st['address_order_inversions']} seqmis={st['sequence_mismatches']} skipped={st['skipped_subtypes']} resumed={st['resumed']}")
    if total > MAX_PRIMARY_BYTES:
        raise SystemExit(f"FATAL: primary output {total} exceeds 1 GB cap")
    tmp = index_dir / "samples.jsonl.part"
    with open(tmp, "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, index_dir / "samples.jsonl")
    vc = sorted(r["value_count"] for r in rows)
    print(f"samples={len(rows)} total_bytes={total} min={vc[0]} median={vc[len(vc)//2]} max={vc[-1]}")


def _verify_one(args: tuple) -> dict:
    src, sample_path = args
    stored = Path(sample_path).read_bytes()
    data, st = derive_verify(src)
    if data != stored:
        raise MrtError(f"{sample_path}: decoder B output differs from stored sample ({len(data)} vs {len(stored)} bytes)")
    check_semantics(src, st, data)
    st.update(histogram(data))
    st["len"] = len(data)
    st["sha256"] = hashlib.sha256(stored).hexdigest()
    return st


def cmd_verify(a: argparse.Namespace) -> None:
    m = load_manifest(Path(a.manifest))
    root = Path(a.data_root)
    res = rib_resources(m)
    idx = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx.read_text().splitlines() if l.strip()]
    if len(rows) != len(res):
        raise SystemExit(f"FATAL: index has {len(rows)} rows, manifest {len(res)} RIB resources")
    by_res = {r["source_resource"]: r for r in rows}
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(sample_name(r) for r in res):
        raise SystemExit("FATAL: sample directory content does not match manifest resources")
    args = []
    for r in res:
        row = by_res.get(r["id"])
        if row is None:
            raise SystemExit(f"FATAL: no index row for {r['id']}")
        args.append((str(root / r["local_path"]), str(root / row["sample_path"])))
    with ProcessPoolExecutor(max_workers=_jobs(a.jobs, len(args))) as ex:
        results = list(ex.map(_verify_one, args))
    series = [s for s in m["series"] if s["id"] == SERIES_ID][0]
    total = 0
    shas = set()
    stamps = set()
    for r, st in zip(res, results):
        row = by_res[r["id"]]
        fixed = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                 "endianness": "little", "element_size_bytes": 1}
        for k, v in fixed.items():
            if row[k] != v:
                raise SystemExit(f"FATAL: {r['id']} index {k}={row[k]!r} != {v!r}")
        checks = {
            "sample_size_bytes": st["len"], "value_count": st["len"], "min_value": st["min_value"],
            "max_value": st["max_value"], "distinct_values": st["distinct_values"], "mode_value": st["mode_value"],
            "sample_sha256": st["sha256"], "prefix_records": st["prefix_records"], "rib_entries": st["rib_entries"],
            "peer_count": st["peer_count"], "adjacent_duplicate_prefix_records": st["adjacent_duplicate_prefix_records"],
            "address_order_inversions": st["address_order_inversions"], "sequence_mismatches": st["sequence_mismatches"],
            "skipped_subtypes": st["skipped_subtypes"], "mrt_first_timestamp": st["first_mrt_timestamp"],
        }
        for k, v in checks.items():
            if row[k] != v:
                raise SystemExit(f"FATAL: {r['id']} index {k}={row[k]!r} but decoder B gives {v!r}")
        if st["prefix_records"] != st["len"]:
            raise SystemExit(f"FATAL: {r['id']} prefix_records != value count")
        # value domain and non-degeneracy
        if st["max_value"] > 128:
            raise SystemExit(f"FATAL: {r['id']} prefix length {st['max_value']} > 128")
        if st["distinct_values"] < 10:
            raise SystemExit(f"FATAL: {r['id']} only {st['distinct_values']} distinct prefix lengths")
        if st["mode_value"] not in (32, 48):
            raise SystemExit(f"FATAL: {r['id']} mode {st['mode_value']} not in {{32,48}}")
        if st["mode_fraction"] > 0.80:
            raise SystemExit(f"FATAL: {r['id']} mode fraction {st['mode_fraction']} > 0.80")
        if st["len"] < 1000:
            raise SystemExit(f"FATAL: {r['id']} only {st['len']} values")
        if st["sha256"] in shas:
            raise SystemExit(f"FATAL: {r['id']} duplicate sample payload")
        shas.add(st["sha256"])
        if st["first_mrt_timestamp"] in stamps:
            raise SystemExit(f"FATAL: {r['id']} duplicate MRT timestamp")
        stamps.add(st["first_mrt_timestamp"])
        total += st["len"]
        print(f"ok {r['id']} values={st['len']} entries={st['rib_entries']} mode={st['mode_value']}({st['mode_fraction']:.3f}) "
              f"distinct={st['distinct_values']} range={st['min_value']}..{st['max_value']} inv={st['address_order_inversions']} "
              f"dups={st['adjacent_duplicate_prefix_records']} skipped={st['skipped_subtypes']}")
    if series["sample_count"] != len(rows):
        raise SystemExit(f"FATAL: manifest sample_count {series['sample_count']} != {len(rows)}")
    if series["total_size_bytes"] != total:
        raise SystemExit(f"FATAL: manifest total_size_bytes {series['total_size_bytes']} != {total}")
    if total > MAX_PRIMARY_BYTES:
        raise SystemExit("FATAL: over 1 GB cap")
    vc = sorted(st["len"] for st in results)
    print(f"verify_ok samples={len(rows)} total_bytes={total} median={vc[len(vc)//2]}")


# --------------------------------------------------------------------------
# synthetic self-test
# --------------------------------------------------------------------------
def _mk_rec(ts: int, sub: int, body: bytes, mtype: int = 13) -> bytes:
    return _HDR.pack(ts, mtype, sub, len(body)) + body


def _mk_peer_table(peers: int) -> bytes:
    b = b"\x0a\x00\x00\x01" + _U16.pack(4) + b"rv6x" + _U16.pack(peers)
    for i in range(peers):
        t = 3 if i % 2 else 0  # type 0: IPv4 + 2-byte AS, type 3: IPv6 + 4-byte AS
        b += bytes([t]) + bytes(4) + (bytes(16) if t & 1 else bytes(4)) + (bytes(4) if t & 2 else bytes(2))
    return b


def _mk_rib(seq: int, plen: int, addr: bytes, entries: list[tuple[int, int]]) -> bytes:
    nb = (plen + 7) // 8
    b = _U32.pack(seq) + bytes([plen]) + addr[:nb] + _U16.pack(len(entries))
    for pidx, alen in entries:
        b += _U16.pack(pidx) + _U32.pack(0) + _U16.pack(alen) + bytes(alen)
    return b


def cmd_selftest(a: argparse.Namespace) -> None:
    import tempfile
    ts = calendar.timegm((2026, 12, 1, 0, 0, 0))
    plens = [0, 32, 48, 48, 32, 40, 128, 64, 29, 48]
    addrs = [bytes(16)] + [bytes([0x20, 0x01, i, 0]) + bytes(12) for i in range(1, 10)]
    recs = [_mk_rec(ts, 1, _mk_peer_table(3))]
    for i, (p, ad) in enumerate(zip(plens, addrs)):
        recs.append(_mk_rec(ts, 4, _mk_rib(i, p, ad, [(i % 3, 7 + i), (0, 300)])))
    recs.append(_mk_rec(ts, 10, b"\x00" * 9))  # ADDPATH: skipped and counted
    recs.append(_mk_rec(ts, 2, b"\x00" * 9))   # IPv4: skipped and counted
    recs.append(_mk_rec(ts, 4, _mk_rib(12, 48, addrs[-1], [(1, 5)])))  # adjacent duplicate + seq mismatch
    raw = b"".join(recs)
    with tempfile.TemporaryDirectory() as td:
        good = os.path.join(td, "rib.20261201.0000.bz2")
        half = len(raw) // 2
        with open(good, "wb") as fh:  # multi-stream bzip2
            fh.write(bz2.compress(raw[:half]) + bz2.compress(raw[half:]))
        da, sa = derive_build(good)
        db, sb = derive_verify(good)
        exp = bytes(plens + [48])
        assert da == exp, (da, exp)
        assert db == exp, (db, exp)
        assert sa == sb, (sa, sb)
        assert sa["prefix_records"] == 11 and sa["rib_entries"] == 21 and sa["peer_count"] == 3
        assert sa["skipped_subtypes"] == {"RIB_IPV4_UNICAST": 1, "RIB_IPV6_UNICAST_ADDPATH": 1}, sa
        assert sa["adjacent_duplicate_prefix_records"] == 1 and sa["address_order_inversions"] == 0
        assert sa["sequence_mismatches"] == 1
        ns = argparse.Namespace(path=good)
        cmd_check(ns)

        def expect_fail(name: str, payload: bytes, compress=True) -> None:
            p = os.path.join(td, name)
            with open(p, "wb") as fh:
                fh.write(bz2.compress(payload) if compress else payload)
            for fn in (derive_build, derive_verify):
                try:
                    fn(p)
                except (MrtError, EOFError, OSError, struct.error, IndexError):
                    continue
                raise AssertionError(f"{fn.__name__} accepted bad input {name}")

        pt = recs[0]
        expect_fail("rib.20261201.0001.bz2", pt + _mk_rec(ts, 4, _mk_rib(0, 129, bytes(17), [])))  # plen > 128
        expect_fail("rib.20261201.0002.bz2", pt + _mk_rec(ts, 4, _mk_rib(0, 48, addrs[1], [(3, 1)])))  # peer idx
        expect_fail("rib.20261201.0003.bz2", pt + _mk_rec(ts, 7, b"\x00" * 4))  # unknown subtype
        expect_fail("rib.20261201.0004.bz2", pt + _mk_rec(ts, 2, b"\x00" * 4, mtype=16))  # non-TD2
        expect_fail("rib.20261201.0005.bz2", _mk_rec(ts, 4, _mk_rib(0, 48, addrs[1], [])))  # no peer table
        bad = bytearray(_mk_rec(ts, 4, _mk_rib(0, 48, addrs[1], [(0, 4)])))
        bad[8:12] = _U32.pack(len(bad) - 12 + 3)
        expect_fail("rib.20261201.0006.bz2", pt + bytes(bad) + b"\x00" * 3)  # entry count vs length mismatch
        expect_fail("rib.20261201.0007.bz2", pt + recs[1][:-5])  # truncated record
        expect_fail("rib.20261201.0008.bz2", bz2.compress(raw)[:-20], compress=False)  # truncated bz2
        expect_fail("rib.20261201.0009.bz2", pt + pt)  # second peer table
        # address-order inversion counting
        inv = pt + _mk_rec(ts, 4, _mk_rib(0, 48, addrs[5], [(0, 1)])) + _mk_rec(ts, 4, _mk_rib(1, 48, addrs[2], [(0, 1)]))
        p = os.path.join(td, "rib.20261201.0010.bz2")
        with open(p, "wb") as fh:
            fh.write(bz2.compress(inv))
        assert derive_build(p)[1]["address_order_inversions"] == 1 == derive_verify(p)[1]["address_order_inversions"]
    print("selftest_ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    c = sp.add_parser("check")
    c.add_argument("path")
    for name in ("build", "verify"):
        p = sp.add_parser(name)
        p.add_argument("--manifest", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--jobs", type=int, default=0)
    sp.add_parser("selftest")
    a = ap.parse_args()
    try:
        {"check": cmd_check, "build": cmd_build, "verify": cmd_verify, "selftest": cmd_selftest}[a.cmd](a)
    except MrtError as e:
        raise SystemExit(f"FATAL: {e}")


if __name__ == "__main__":
    main()
