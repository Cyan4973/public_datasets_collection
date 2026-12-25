#!/usr/bin/env python3
"""RouteViews route-views.chicago MRT UPDATES -> announced IPv6 unicast prefix
network addresses, upper 64 bits (uint64).

Pure standard library. Two independently written decoders live here:

* ``derive_build``  - bz2.open() stream + struct.unpack_from parsing (build.sh,
  download.sh check)
* ``derive_verify`` - chunked bz2.BZ2Decompressor (multi-stream aware) +
  int.from_bytes parsing over a sliding bytearray, so MRT records that span
  decompressor-chunk boundaries are reassembled explicitly (verify.sh)

Both apply the same POLICY and must produce byte-identical output and identical
counters; verify re-derives every sample and compares bytes and SHA-256.

POLICY (identical for every file)
  * MRT types 16 (BGP4MP) and 17 (BGP4MP_ET, RFC 6396 4.4; the header length
    INCLUDES the 4-byte microsecond field that opens the body) are decoded.
    Walked subtypes (RFC 6396 / RFC 8050): 1 MESSAGE (2-byte AS), 4 MESSAGE_AS4
    (4-byte AS), 8 MESSAGE_ADDPATH (2-byte AS), 9 MESSAGE_AS4_ADDPATH (4-byte
    AS). Collector-originated subtypes 6, 7, 10, 11 (MESSAGE_LOCAL variants)
    and STATE_CHANGE 0/5 and any other subtype are counted and skipped. Other
    MRT types are counted and skipped (fatal above MAX_OTHER_FRACTION).
  * BGP4MP header: peer AS, local AS, ifindex, AFI (1 -> 4-byte IPs, 2 ->
    16-byte IPs), peer IP, local IP, then the BGP message (16 x 0xFF marker,
    length == bytes left in the MRT record, type). Only UPDATE (type 2) is
    walked; other BGP types are counted.
  * UPDATE: withdrawn routes (skipped), then path attributes walked one by one
    (flags, type, 1-byte length or 2-byte length when flag 0x10 is set).
    Attribute 14 MP_REACH_NLRI with AFI 2 / SAFI 1 (IPv6 unicast) is decoded:
    AFI(2) SAFI(1) next-hop length(1) next hop(n, 16 or 32 in practice; any n
    is skipped and the length histogram is counted) reserved(1), then NLRI to
    the end of the attribute. Other AFI/SAFI MP_REACH, MP_UNREACH (withdrawals)
    and the classic IPv4 NLRI field are NOT emitted (only counted).
  * Malformed records (BGP4MP header truncated, AFI not 1/2, missing marker,
    BGP length != MRT remainder, withdrawn/attribute overrun, MP_REACH shorter
    than its fixed part) are skipped deterministically and counted by reason in
    ``malformed_records``; more than MAX_MALFORMED_FRACTION of the MRT records
    is fatal. A truncated final MRT record (header or body cut short by the end
    of the decompressed stream) is counted in ``truncated_tail_bytes`` and
    ignored. A truncated bz2 stream is fatal.
  * NLRI encoding per peer: ADD-PATH (RFC 7911) puts a 4-byte path identifier
    before each NLRI entry. Records labelled 8/9 announce it, but collectors
    also log ADD-PATH-encoded peers under plain 1/4 (seen on route-views.eqix,
    AS57695 in updates.20220115.0000). The encoding is therefore decided per
    file and per key (peer AS, peer IP, ADD-PATH label) over ALL non-empty
    IPv6-unicast MP_REACH NLRI blocks of that key:
      C = every block is a valid classic encoding (length <= 128, exact fit)
      A = every block is a valid ADD-PATH encoding (4-byte id + classic entry)
      Z = some classic parse contains a length-0 entry (::/0, what a path id
          starting with a zero byte looks like when misread)
    label 8/9: ADD-PATH if A, else classic if C, else undecodable.
    label 1/4: classic if C and not (Z and A), else ADD-PATH if A, else
    undecodable. Blocks of an undecodable key are skipped and counted
    (undecodable_keys / undecodable_blocks); more than MAX_UNDECODABLE_FRACTION
    of all blocks is fatal. Path identifiers are dropped.
  * NLRI entry: length byte L (0..128) then ceil(L/8) prefix bytes. L > 64 is
    dropped and counted (long_prefixes_dropped; the upper 64 bits would not be
    lossless). For L <= 64 the prefix bytes are right-padded with zero bytes to
    8 and read as one big-endian 64-bit word, written as little-endian uint64
    in MRT record order, then attribute order, then NLRI order. Bits past L are
    copied verbatim and only counted (nonzero_host_bit_prefixes).
"""
from __future__ import annotations

import argparse
import array
import bz2
import calendar
import hashlib
import json
import os
import struct
import sys
import time
import tomllib
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

DATASET_ID = "routeviews_chicago_bgp4mp_update_announced_ipv6_prefix_net64_u64"
SERIES_ID = DATASET_ID
COLLECTOR_PREFIX = "https://archive.routeviews.org/route-views.chicago/bgpdata/"
BGP4MP, BGP4MP_ET = 16, 17
WALK_SUBTYPES = {1: (2, False), 4: (4, False), 8: (2, True), 9: (4, True)}  # subtype -> (AS width, ADD-PATH label)
MAX_OTHER_FRACTION = 0.01
MAX_MALFORMED_FRACTION = 0.001
MAX_UNDECODABLE_FRACTION = 0.01
MAX_LONG_FRACTION = 0.01
MIN_VALUES = 1_000
MIN_DISTINCT = 100
MAX_MODAL_SHARE = 0.5
MIN_GLOBAL_UNICAST_SHARE = 0.98  # 2000::/3
FIRST_YEAR, LAST_YEAR = 2020, 2026
SLOT_DAYS = ("01", "15")
READ_CHUNK = 1 << 20
MARKER = b"\xff" * 16
MASK64 = (1 << 64) - 1

HDR = struct.Struct(">IHHI")
U16 = struct.Struct(">H")
U64 = struct.Struct(">Q")
ZERO8 = b"\x00" * 8


class MrtError(Exception):
    pass


def slot_epoch(name: str) -> int:
    """updates.YYYYMMDD.HHMM.bz2 (or sample name updates_YYYYMMDD_HHMM.u64) -> epoch seconds."""
    base = os.path.basename(name).replace("_", ".")
    parts = base.split(".")
    return calendar.timegm(time.strptime(parts[1] + parts[2], "%Y%m%d%H%M"))


def new_stats() -> dict:
    return {
        "mrt_records": 0,
        "mrt_types": {},
        "bgp4mp_subtypes": {},
        "bgp_message_types": {},
        "malformed_records": {},
        "truncated_tail_bytes": 0,
        "updates": 0,
        "updates_with_v6u_reach": 0,
        "mp_reach_afi_safi": {},
        "mp_unreach_attrs": 0,
        "classic_nlri_updates": 0,
        "v6u_nexthop_lengths": {},
        "v6u_blocks": 0,
        "v6u_prefixes": 0,
        "long_prefixes_dropped": 0,
        "prefix_length_hist": {},
        "nonzero_host_bit_prefixes": 0,
        "nlri_keys": 0,
        "addpath_encoded_keys": 0,
        "addpath_encoded_prefixes": 0,
        "undecodable_keys": 0,
        "undecodable_blocks": 0,
        "emitted": 0,
        "decompressed_bytes": 0,
        "first_mrt_ts": None,
        "last_mrt_ts": None,
    }


def _bump(d: dict, k, n: int = 1) -> None:
    k = str(k)
    d[k] = d.get(k, 0) + n


def _finish(st: dict, n: int) -> None:
    if st["mrt_records"] == 0:
        raise MrtError("no MRT records")
    other = sum(v for k, v in st["mrt_types"].items() if k not in ("16", "17"))
    if other > MAX_OTHER_FRACTION * st["mrt_records"]:
        raise MrtError(f"too many non-BGP4MP records: {st['mrt_types']}")
    bad = sum(st["malformed_records"].values())
    if bad > MAX_MALFORMED_FRACTION * st["mrt_records"]:
        raise MrtError(f"too many malformed records: {st['malformed_records']} of {st['mrt_records']}")
    if st["undecodable_blocks"] > MAX_UNDECODABLE_FRACTION * max(1, st["v6u_blocks"]):
        raise MrtError(f"too many undecodable NLRI blocks: {st['undecodable_blocks']} of {st['v6u_blocks']}")
    if st["long_prefixes_dropped"] > MAX_LONG_FRACTION * max(1, st["v6u_prefixes"]):
        raise MrtError(f"too many prefixes longer than /64: {st['long_prefixes_dropped']} of {st['v6u_prefixes']}")
    if n != st["emitted"] or n != st["v6u_prefixes"] - st["long_prefixes_dropped"]:
        raise MrtError("internal: value count != emitted prefix count")
    if n < MIN_VALUES:
        raise MrtError(f"only {n} announced IPv6 prefixes (< {MIN_VALUES})")
    for k in ("prefix_length_hist", "v6u_nexthop_lengths", "mp_reach_afi_safi", "malformed_records",
              "mrt_types", "bgp4mp_subtypes", "bgp_message_types"):
        st[k] = dict(sorted(st[k].items()))
    st["prefix_length_hist"] = dict(sorted(st["prefix_length_hist"].items(), key=lambda kv: int(kv[0])))


# ---------------------------------------------------------------------------
# build decoder: bz2.open + struct
# ---------------------------------------------------------------------------

def _update_build(body: bytes, off: int, key: tuple, st: dict, pending: list) -> str | None:
    """Walk the BGP message at body[off]; queue IPv6-unicast MP_REACH NLRI blocks. Returns a malformed reason or None."""
    if len(body) < off + 19 or body[off:off + 16] != MARKER:
        return "no_marker"
    (msglen,) = U16.unpack_from(body, off + 16)
    if msglen != len(body) - off:
        return "bgp_length_mismatch"
    mtype = body[off + 18]
    end = off + msglen
    if mtype != 2:
        _bump(st["bgp_message_types"], mtype)
        return None
    p = off + 19
    if p + 2 > end:
        return "update_truncated"
    (wlen,) = U16.unpack_from(body, p)
    p += 2 + wlen
    if p + 2 > end:
        return "withdrawn_overrun"
    (alen,) = U16.unpack_from(body, p)
    p += 2
    aend = p + alen
    if aend > end:
        return "attributes_overrun"
    blocks = []
    nh_lens = []
    afisafi = []
    unreach = 0
    while p < aend:
        if p + 3 > aend:
            return "attribute_header_overrun"
        flags = body[p]
        atype = body[p + 1]
        if flags & 0x10:
            if p + 4 > aend:
                return "attribute_header_overrun"
            (vlen,) = U16.unpack_from(body, p + 2)
            p += 4
        else:
            vlen = body[p + 2]
            p += 3
        vend = p + vlen
        if vend > aend:
            return "attribute_value_overrun"
        if atype == 14:
            if vlen < 5:
                return "mp_reach_short"
            (afi,) = U16.unpack_from(body, p)
            safi = body[p + 2]
            afisafi.append(f"{afi}.{safi}")
            if afi == 2 and safi == 1:
                nhl = body[p + 3]
                q = p + 4 + nhl + 1
                if q > vend:
                    return "mp_reach_short"
                nh_lens.append(nhl)
                if q < vend:
                    blocks.append(body[q:vend])
        elif atype == 15:
            unreach += 1
        p = vend
    # record is well-formed: commit counters
    _bump(st["bgp_message_types"], 2)
    st["updates"] += 1
    if aend < end:
        st["classic_nlri_updates"] += 1
    st["mp_unreach_attrs"] += unreach
    for a in afisafi:
        _bump(st["mp_reach_afi_safi"], a)
    for n in nh_lens:
        _bump(st["v6u_nexthop_lengths"], n)
    if blocks:
        st["updates_with_v6u_reach"] += 1
        for b in blocks:
            pending.append((key, b))
    return None


def _walk_build(blk: bytes, idlen: int):
    """Split an NLRI block into (plen, prefix bytes); idlen=4 skips an ADD-PATH id. None if invalid."""
    out = []
    p, n = 0, len(blk)
    while p < n:
        p += idlen
        if p >= n:
            return None
        plen = blk[p]
        if plen > 128:
            return None
        nb = (plen + 7) >> 3
        p += 1
        if p + nb > n:
            return None
        out.append((plen, blk[p:p + nb]))
        p += nb
    return out


def _decode_pending_build(pending: list, st: dict, out: array.array) -> None:
    flags: dict = {}  # key -> [all classic ok, all add-path ok, classic has /0]
    for key, blk in pending:
        f = flags.setdefault(key, [True, True, False])
        c = _walk_build(blk, 0)
        if c is None:
            f[0] = False
        elif any(plen == 0 for plen, _ in c):
            f[2] = True
        if f[1] and _walk_build(blk, 4) is None:
            f[1] = False
    mode = {}
    for key, (c_ok, a_ok, zero) in flags.items():
        labelled = key[2]
        if labelled:
            m = 4 if a_ok else (0 if c_ok else None)
        else:
            m = 0 if (c_ok and not (zero and a_ok)) else (4 if a_ok else None)
        mode[key] = m
        if m == 4:
            st["addpath_encoded_keys"] += 1
        elif m is None:
            st["undecodable_keys"] += 1
    st["nlri_keys"] = len(flags)
    st["v6u_blocks"] = len(pending)
    hist = st["prefix_length_hist"]
    for key, blk in pending:
        idlen = mode[key]
        if idlen is None:
            st["undecodable_blocks"] += 1
            continue
        entries = _walk_build(blk, idlen)
        st["v6u_prefixes"] += len(entries)
        if idlen:
            st["addpath_encoded_prefixes"] += len(entries)
        for plen, pb in entries:
            hist[plen] = hist.get(plen, 0) + 1
            if plen > 64:
                st["long_prefixes_dropped"] += 1
                continue
            (word,) = U64.unpack((pb + ZERO8)[:8])
            if plen < 64 and word & (MASK64 >> plen):
                st["nonzero_host_bit_prefixes"] += 1
            out.append(word)
            st["emitted"] += 1


def derive_build(path: str) -> tuple[bytes, dict]:
    st = new_stats()
    vals = array.array("Q")
    if vals.itemsize != 8:
        raise MrtError("array('Q') is not 8 bytes on this platform")
    pending: list = []
    with bz2.open(path, "rb") as fh:
        read = fh.read
        while True:
            hdr = read(12)
            if not hdr:
                break
            if len(hdr) != 12:
                st["truncated_tail_bytes"] = len(hdr)
                st["decompressed_bytes"] += len(hdr)
                if read(1):
                    raise MrtError("internal: data after a short header")
                break
            ts, mtype, subtype, length = HDR.unpack(hdr)
            body = read(length)
            if len(body) != length:
                st["truncated_tail_bytes"] = 12 + len(body)
                st["decompressed_bytes"] += 12 + len(body)
                break
            st["mrt_records"] += 1
            st["decompressed_bytes"] += 12 + length
            _bump(st["mrt_types"], mtype)
            if st["first_mrt_ts"] is None:
                st["first_mrt_ts"] = ts
            st["last_mrt_ts"] = ts
            if mtype not in (BGP4MP, BGP4MP_ET):
                continue
            _bump(st["bgp4mp_subtypes"], f"{mtype}.{subtype}")
            walk = WALK_SUBTYPES.get(subtype)
            if walk is None:
                continue
            as_w, labelled = walk
            off = 4 if mtype == BGP4MP_ET else 0
            if len(body) < off + 2 * as_w + 4:
                _bump(st["malformed_records"], "bgp4mp_header_truncated")
                continue
            peer_as = int.from_bytes(body[off:off + as_w], "big")
            off += 2 * as_w + 2  # peer AS, local AS, interface index
            (afi,) = U16.unpack_from(body, off)
            off += 2
            if afi == 1:
                ipw = 4
            elif afi == 2:
                ipw = 16
            else:
                _bump(st["malformed_records"], "bgp4mp_bad_afi")
                continue
            if len(body) < off + 2 * ipw:
                _bump(st["malformed_records"], "bgp4mp_header_truncated")
                continue
            key = (peer_as, body[off:off + ipw], labelled)
            off += 2 * ipw
            reason = _update_build(body, off, key, st, pending)
            if reason:
                _bump(st["malformed_records"], reason)
    _decode_pending_build(pending, st, vals)
    st["prefix_length_hist"] = {str(k): v for k, v in st["prefix_length_hist"].items()}
    _finish(st, len(vals))
    if sys.byteorder != "little":
        vals.byteswap()
    return vals.tobytes(), st


# ---------------------------------------------------------------------------
# verify decoder: chunked BZ2Decompressor + int.from_bytes
# ---------------------------------------------------------------------------

def _iter_decompressed(path: str, chunk_size: int = READ_CHUNK):
    with open(path, "rb") as fh:
        dec = bz2.BZ2Decompressor()
        started = False
        streams = 0
        while True:
            chunk = fh.read(chunk_size)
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


def _verify_update(rec: bytes, o: int, peer: tuple, st: dict, queue: list):
    """BGP message starts at rec[o]. Returns a malformed reason (str) or None."""
    if o + 19 > len(rec) or any(x != 0xFF for x in rec[o:o + 16]):
        return "no_marker"
    blen = _be(rec, o + 16, 2)
    if o + blen != len(rec):
        return "bgp_length_mismatch"
    btype = rec[o + 18]
    if btype != 2:
        _bump(st["bgp_message_types"], btype)
        return None
    stop = len(rec)
    q = o + 19
    if q + 2 > stop:
        return "update_truncated"
    q += 2 + _be(rec, q, 2)
    if q + 2 > stop:
        return "withdrawn_overrun"
    attr_stop = q + 2 + _be(rec, q, 2)
    q += 2
    if attr_stop > stop:
        return "attributes_overrun"
    found = []      # (afi, safi, nhlen, nlri bytes or None)
    n_unreach = 0
    while q < attr_stop:
        if q + 3 > attr_stop:
            return "attribute_header_overrun"
        ext = rec[q] & 0x10
        code = rec[q + 1]
        if ext and q + 4 > attr_stop:
            return "attribute_header_overrun"
        size = _be(rec, q + 2, 2) if ext else rec[q + 2]
        q += 4 if ext else 3
        if q + size > attr_stop:
            return "attribute_value_overrun"
        if code == 15:
            n_unreach += 1
        elif code == 14:
            if size < 5:
                return "mp_reach_short"
            afi, safi = _be(rec, q, 2), rec[q + 2]
            if (afi, safi) == (2, 1):
                nh = rec[q + 3]
                start = q + 5 + nh
                if start > q + size:
                    return "mp_reach_short"
                found.append((afi, safi, nh, bytes(rec[start:q + size]) if start < q + size else None))
            else:
                found.append((afi, safi, None, None))
        q += size
    st["updates"] += 1
    _bump(st["bgp_message_types"], 2)
    if attr_stop != stop:
        st["classic_nlri_updates"] += 1
    st["mp_unreach_attrs"] += n_unreach
    any_block = False
    for afi, safi, nh, nl in found:
        _bump(st["mp_reach_afi_safi"], f"{afi}.{safi}")
        if nh is not None:
            _bump(st["v6u_nexthop_lengths"], nh)
        if nl is not None:
            queue.append((peer, nl))
            any_block = True
    if any_block:
        st["updates_with_v6u_reach"] += 1
    return None


def _verify_record(rec: bytes, st: dict, queue: list) -> None:
    mtype = _be(rec, 4, 2)
    subtype = _be(rec, 6, 2)
    if mtype != 16 and mtype != 17:
        return
    _bump(st["bgp4mp_subtypes"], f"{mtype}.{subtype}")
    if subtype not in (1, 4, 8, 9):
        return
    w = 4 if subtype in (4, 9) else 2
    o0 = 12 + (4 if mtype == 17 else 0)
    o = o0 + 2 * w + 2
    if o + 2 > len(rec):
        _bump(st["malformed_records"], "bgp4mp_header_truncated")
        return
    afi = _be(rec, o, 2)
    if afi not in (1, 2):
        _bump(st["malformed_records"], "bgp4mp_bad_afi")
        return
    iplen = 4 if afi == 1 else 16
    if o + 2 + 2 * iplen > len(rec):
        _bump(st["malformed_records"], "bgp4mp_header_truncated")
        return
    peer = (_be(rec, o0, w), bytes(rec[o + 2:o + 2 + iplen]), subtype >= 8)
    reason = _verify_update(rec, o + 2 + 2 * iplen, peer, st, queue)
    if reason is not None:
        _bump(st["malformed_records"], reason)


def _verify_scan(nl: bytes, path_id: bool) -> tuple[bool, bool]:
    """(valid, contains a zero-length prefix) for one NLRI block under one encoding."""
    q, stop, zero = 0, len(nl), False
    hop = 4 if path_id else 0
    while q < stop:
        if q + hop + 1 > stop:
            return False, zero
        bits = nl[q + hop]
        if bits > 128 or q + hop + 1 + -(-bits // 8) > stop:
            return False, zero
        zero = zero or bits == 0
        q += hop + 1 + -(-bits // 8)
    return True, zero


def _verify_emit(queue: list, st: dict, out: bytearray) -> int:
    classic_bad: set = set()
    addpath_bad: set = set()
    zero_keys: set = set()
    for peer, nl in queue:
        ok, z = _verify_scan(nl, False)
        if not ok:
            classic_bad.add(peer)
        elif z:
            zero_keys.add(peer)
        if not _verify_scan(nl, True)[0]:
            addpath_bad.add(peer)
    seen = {p for p, _ in queue}
    st["nlri_keys"] = len(seen)
    st["v6u_blocks"] = len(queue)
    hop_of = {}
    for peer in seen:
        c_ok = peer not in classic_bad
        a_ok = peer not in addpath_bad
        if peer[2]:
            hop_of[peer] = 4 if a_ok else (0 if c_ok else -1)
        elif c_ok and not (peer in zero_keys and a_ok):
            hop_of[peer] = 0
        else:
            hop_of[peer] = 4 if a_ok else -1
    st["addpath_encoded_keys"] = sum(1 for v in hop_of.values() if v == 4)
    st["undecodable_keys"] = sum(1 for v in hop_of.values() if v < 0)
    emitted = 0
    for peer, nl in queue:
        hop = hop_of[peer]
        if hop < 0:
            st["undecodable_blocks"] += 1
            continue
        q, stop = 0, len(nl)
        while q < stop:
            q += hop
            bits = nl[q]
            nbytes = -(-bits // 8)
            st["v6u_prefixes"] += 1
            if hop:
                st["addpath_encoded_prefixes"] += 1
            _bump(st["prefix_length_hist"], bits)
            if bits <= 64:
                addr = int.from_bytes(nl[q + 1:q + 1 + nbytes], "big") << (8 * (8 - nbytes))
                if addr % (1 << (64 - bits)):
                    st["nonzero_host_bit_prefixes"] += 1
                out += addr.to_bytes(8, "little")
                emitted += 1
            else:
                st["long_prefixes_dropped"] += 1
            q += 1 + nbytes
    st["emitted"] = emitted
    return emitted


def derive_verify(path: str, chunk_size: int = READ_CHUNK) -> tuple[bytes, dict]:
    st = new_stats()
    out = bytearray()
    buf = bytearray()
    queue: list = []
    pos = 0
    for data in _iter_decompressed(path, chunk_size):
        st["decompressed_bytes"] += len(data)
        if pos:
            del buf[:pos]
            pos = 0
        buf += data
        while len(buf) - pos >= 12:
            length = _be(buf, pos + 8, 4)
            if len(buf) - pos < 12 + length:
                break  # record continues in the next decompressed chunk
            rec = bytes(buf[pos:pos + 12 + length])
            pos += 12 + length
            st["mrt_records"] += 1
            _bump(st["mrt_types"], _be(rec, 4, 2))
            ts = _be(rec, 0, 4)
            if st["first_mrt_ts"] is None:
                st["first_mrt_ts"] = ts
            st["last_mrt_ts"] = ts
            _verify_record(rec, st, queue)
    st["truncated_tail_bytes"] = len(buf) - pos
    n = _verify_emit(queue, st, out)
    _finish(st, n)
    return bytes(out), st


# ---------------------------------------------------------------------------
# statistics on stored bytes (incl. address-space genuineness evidence)
# ---------------------------------------------------------------------------

def stored_stats(data: bytes) -> dict:
    if len(data) % 8:
        raise MrtError("sample size not a multiple of 8")
    a = array.array("Q")
    a.frombytes(data)
    if sys.byteorder != "little":
        a.byteswap()
    n = len(a)
    c = Counter(a)
    modal_val, modal_cnt = c.most_common(1)[0]
    s16 = Counter(v >> 48 for v in a)   # /16 blocks
    s32 = Counter(v >> 32 for v in a)   # /32 (typical LIR allocation)
    adj32 = sum(1 for i in range(1, n) if (a[i] ^ a[i - 1]) >> 32 == 0)
    iid32 = sum(k * k for k in s32.values()) / (n * n)
    adj16 = sum(1 for i in range(1, n) if (a[i] ^ a[i - 1]) >> 48 == 0)
    iid16 = sum(k * k for k in s16.values()) / (n * n)
    gu = sum(1 for v in a if v >> 61 == 1)  # 2000::/3 global unicast
    tz = Counter()
    for v in a:
        tz[64 if v == 0 else ((v & -v).bit_length() - 1)] += 1
    return {
        "value_count": n,
        "min": min(a),
        "max": max(a),
        "distinct": len(c),
        "modal_value": modal_val,
        "modal_share": round(modal_cnt / n, 6),
        "distinct_slash16": len(s16),
        "distinct_slash32": len(s32),
        "global_unicast_share": round(gu / n, 6),
        "trailing_zero_bits_ge16_share": round(sum(k for t, k in tz.items() if t >= 16) / n, 6),
        "low_32_bits_zero_share": round(sum(k for t, k in tz.items() if t >= 32) / n, 6),
        "adjacent_same_slash16_share": round(adj16 / max(1, n - 1), 6),
        "shuffled_same_slash16_expectation": round(iid16, 6),
        "adjacent_same_slash32_share": round(adj32 / max(1, n - 1), 6),
        "shuffled_same_slash32_expectation": round(iid32, 6),
        "top_slash16": [[f"{k:04x}", v] for k, v in s16.most_common(5)],
    }


# ---------------------------------------------------------------------------
# recipe plumbing
# ---------------------------------------------------------------------------

def load_manifest(path: Path) -> dict:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def update_resources(manifest: dict) -> list[dict]:
    res = [r for r in manifest["resources"] if r["id"].startswith("updates_")]
    if not res:
        raise SystemExit("manifest lists no updates_ resources")
    return res


def _slot_ok(base: str) -> bool:
    parts = base.split(".")
    return (len(parts) == 4 and parts[0] == "updates" and parts[2] == "0000" and parts[3] == "bz2"
            and len(parts[1]) == 8 and parts[1][6:] in SLOT_DAYS)


def sample_name(res: dict) -> str:
    base = Path(res["local_path"]).name  # updates.20170101.0000.bz2
    if not _slot_ok(base):
        raise SystemExit(f"unexpected resource file name {base}")
    return base[:-4].replace(".", "_") + ".u64"


def _build_one(args: tuple) -> dict:
    src, sample_path, stats_path, expected_size = args
    sample_path = Path(sample_path)
    stats_path = Path(stats_path)
    if stats_path.is_file() and sample_path.is_file():
        prev = json.loads(stats_path.read_text())
        if prev.get("sample_size_bytes") == sample_path.stat().st_size and prev.get("source_size") == expected_size:
            if hashlib.sha256(sample_path.read_bytes()).hexdigest() == prev.get("sha256"):
                prev["resumed"] = True
                return prev
    if os.path.getsize(src) != expected_size:
        raise SystemExit(f"{src}: size {os.path.getsize(src)} != pinned {expected_size}")
    t0 = time.time()
    try:
        data, st = derive_build(src)
    except (MrtError, EOFError, OSError) as e:
        raise SystemExit(f"{src}: {e}")
    tmp = sample_path.with_suffix(".part")
    tmp.write_bytes(data)
    os.replace(tmp, sample_path)
    st.update(stored_stats(data))
    st.update(
        source=os.path.basename(src),
        source_size=expected_size,
        sample_size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        seconds=round(time.time() - t0, 1),
    )
    tmp = stats_path.with_suffix(".part")
    tmp.write_text(json.dumps(st, indent=1, sort_keys=True))
    os.replace(tmp, stats_path)
    return st


INDEX_STAT_KEYS = (
    "mrt_records", "mrt_types", "bgp4mp_subtypes", "bgp_message_types", "malformed_records",
    "truncated_tail_bytes", "updates", "updates_with_v6u_reach", "mp_reach_afi_safi", "mp_unreach_attrs",
    "classic_nlri_updates", "v6u_nexthop_lengths", "v6u_blocks", "v6u_prefixes", "long_prefixes_dropped",
    "prefix_length_hist", "nonzero_host_bit_prefixes", "nlri_keys", "addpath_encoded_keys",
    "addpath_encoded_prefixes", "undecodable_keys", "undecodable_blocks", "emitted",
)
INDEX_STORED_KEYS = (
    "min", "max", "distinct", "modal_share", "distinct_slash16", "distinct_slash32",
    "global_unicast_share", "trailing_zero_bits_ge16_share", "low_32_bits_zero_share",
    "adjacent_same_slash16_share", "shuffled_same_slash16_expectation",
    "adjacent_same_slash32_share", "shuffled_same_slash32_expectation",
)


def cmd_build(a: argparse.Namespace) -> None:
    data_root = Path(a.data_root)
    manifest = load_manifest(Path(a.manifest))
    resources = update_resources(manifest)
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    stats_dir = data_root / "filtered" / DATASET_ID / "stats"
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    for d in (samples_dir, stats_dir, index_path.parent):
        d.mkdir(parents=True, exist_ok=True)
    expected = {sample_name(r) for r in resources}
    for p in samples_dir.iterdir():
        if p.is_file() and p.name not in expected:
            print(f"removing stale sample {p.name}")
            p.unlink()
    jobs = []
    for r in resources:
        src = data_root / r["local_path"]
        if not src.is_file():
            raise SystemExit(f"missing download {src}; run download.sh")
        name = sample_name(r)
        jobs.append((str(src), str(samples_dir / name), str(stats_dir / (name + ".json")), int(r["size_bytes"])))
    workers = max(1, min(len(jobs), int(a.jobs or os.cpu_count() or 1)))
    print(f"build samples={len(jobs)} workers={workers}", flush=True)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        results = list(ex.map(_build_one, jobs))
    rows = []
    total = tot_vals = tot_long = tot_malformed = tot_undec = 0
    for (src, spath, _, _), st in zip(jobs, results):
        rel = os.path.relpath(spath, data_root)
        print(
            f"sample {os.path.basename(spath)} values={st['value_count']} distinct={st['distinct']} "
            f"modal_share={st['modal_share']} min=0x{st['min']:016x} max=0x{st['max']:016x} /16s={st['distinct_slash16']} "
            f"/32s={st['distinct_slash32']} gu={st['global_unicast_share']} adj32={st['adjacent_same_slash32_share']} "
            f"shuf32={st['shuffled_same_slash32_expectation']} long_dropped={st['long_prefixes_dropped']} "
            f"hostbits={st['nonzero_host_bit_prefixes']} malformed={st['malformed_records']} "
            f"trunc_tail={st['truncated_tail_bytes']} undecodable={st['undecodable_blocks']} "
            f"addpath_keys={st['addpath_encoded_keys']} nh={st['v6u_nexthop_lengths']} subtypes={st['bgp4mp_subtypes']} "
            f"resumed={st.get('resumed', False)} seconds={st.get('seconds')}",
            flush=True,
        )
        total += st["sample_size_bytes"]
        tot_vals += st["value_count"]
        tot_long += st["long_prefixes_dropped"]
        tot_malformed += sum(st["malformed_records"].values())
        tot_undec += st["undecodable_blocks"]
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": st["sample_size_bytes"],
            "value_count": st["value_count"],
            "sha256": st["sha256"],
            "source_file": st["source"],
            "slot_start_epoch_s": slot_epoch(st["source"]),
        }
        for k in INDEX_STORED_KEYS + INDEX_STAT_KEYS:
            row[k] = st[k]
        rows.append(row)
    if total > 1_000_000_000:
        raise SystemExit(f"primary output {total} exceeds 1,000,000,000 bytes")
    tmp = index_path.with_suffix(".part")
    tmp.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    os.replace(tmp, index_path)
    print(f"build_done samples={len(rows)} values={tot_vals} total_bytes={total} "
          f"long_prefixes_dropped={tot_long} malformed_records={tot_malformed} undecodable_blocks={tot_undec}")


def _verify_one(args: tuple) -> dict:
    src, sample_path = args
    try:
        data, st = derive_verify(src)
    except (MrtError, EOFError, OSError) as e:
        raise SystemExit(f"{src}: {e}")
    stored = Path(sample_path).read_bytes()
    res = {"match": data == stored, "sha256": hashlib.sha256(stored).hexdigest(), "len": len(stored)}
    res.update(stored_stats(stored))
    res["decoder_stats"] = {k: st[k] for k in INDEX_STAT_KEYS}
    return res


def expected_slots() -> list[str]:
    return [f"{y}{m:02d}{d}" for y in range(FIRST_YEAR, LAST_YEAR + 1) for m in range(1, 13) for d in SLOT_DAYS]


def cmd_verify(a: argparse.Namespace) -> None:
    data_root = Path(a.data_root)
    manifest = load_manifest(Path(a.manifest))
    resources = update_resources(manifest)
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        raise SystemExit("manifest must declare exactly one primary series")
    series = series[0]

    sched = manifest["schedule"]
    have = {Path(r["local_path"]).name.split(".")[1] for r in resources}
    skipped = set(sched.get("skipped_slots", []))
    if have & skipped or have | skipped != set(expected_slots()) or len(resources) != len(have):
        raise SystemExit(f"schedule mismatch: missing={set(expected_slots()) - have - skipped} overlap={have & skipped}")
    for r in resources:
        if not r["url"].startswith(COLLECTOR_PREFIX) or "/UPDATES/updates." not in r["url"]:
            raise SystemExit(f"resource {r['id']} is not a route-views.chicago UPDATES file")
        if not _slot_ok(r["url"].rsplit("/", 1)[1]):
            raise SystemExit(f"resource {r['id']} is not a 1st/15th 00:00 slot")
    if set(series["source_resources"]) != {r["id"] for r in resources}:
        raise SystemExit("series source_resources != updates_ resources")

    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in samples_dir.iterdir() if p.is_file())
    expected_names = sorted(sample_name(r) for r in resources)
    if on_disk != expected_names:
        raise SystemExit(f"sample directory mismatch: extra={set(on_disk) - set(expected_names)} missing={set(expected_names) - set(on_disk)}")
    if len(rows) != len(resources) or len(by_path) != len(rows):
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
    total = tot_vals = 0
    gmin, gmax = MASK64, 0
    for (src, spath), res in sorted(zip(jobs, results), key=lambda t: t[0][1]):
        rel = os.path.relpath(spath, data_root)
        row = by_path[rel]
        name = os.path.basename(spath)
        if not res["match"]:
            raise SystemExit(f"{name}: re-derived bytes differ from stored sample")
        for key, want in (
            ("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"), ("bit_width", 64),
            ("endianness", "little"), ("element_size_bytes", 8),
        ):
            if row.get(key) != want:
                raise SystemExit(f"{name}: index {key}={row.get(key)!r} != {want!r}")
        if row["sample_size_bytes"] != res["len"] or row["value_count"] != res["value_count"] or res["len"] != 8 * res["value_count"]:
            raise SystemExit(f"{name}: index size/value_count mismatch")
        if row["sha256"] != res["sha256"]:
            raise SystemExit(f"{name}: index sha256 mismatch with stored bytes")
        for k in INDEX_STORED_KEYS:
            if row[k] != res[k]:
                raise SystemExit(f"{name}: index {k}={row[k]} != stored-bytes value {res[k]}")
        for k in INDEX_STAT_KEYS:
            if row[k] != res["decoder_stats"][k]:
                raise SystemExit(f"{name}: index {k}={row[k]} differs from independent re-derivation {res['decoder_stats'][k]}")
        if row["emitted"] != res["value_count"]:
            raise SystemExit(f"{name}: emitted != value_count")
        # non-degeneracy and address-space sanity
        if res["value_count"] < MIN_VALUES:
            raise SystemExit(f"{name}: only {res['value_count']} values")
        if res["min"] == res["max"] or res["distinct"] < MIN_DISTINCT:
            raise SystemExit(f"{name}: degenerate (distinct={res['distinct']})")
        if res["modal_share"] > MAX_MODAL_SHARE:
            raise SystemExit(f"{name}: one value fills {res['modal_share']:.1%} of the sample")
        if res["global_unicast_share"] < MIN_GLOBAL_UNICAST_SHARE:
            raise SystemExit(f"{name}: only {res['global_unicast_share']:.2%} of prefixes in 2000::/3 (parse misalignment?)")
        if res["trailing_zero_bits_ge16_share"] < 0.9:
            raise SystemExit(f"{name}: only {res['trailing_zero_bits_ge16_share']:.1%} of values have >= 16 trailing zero bits")
        if res["distinct_slash16"] < 20:
            raise SystemExit(f"{name}: prefixes cover only {res['distinct_slash16']} /16 blocks")
        gmin = min(gmin, res["min"])
        gmax = max(gmax, res["max"])
        total += res["len"]
        tot_vals += res["value_count"]
        print(
            f"ok {name} values={res['value_count']} distinct={res['distinct']} modal=0x{res['modal_value']:016x} "
            f"modal_share={res['modal_share']} /16s={res['distinct_slash16']} /32s={res['distinct_slash32']} "
            f"gu={res['global_unicast_share']} tz16={res['trailing_zero_bits_ge16_share']} "
            f"adj32={res['adjacent_same_slash32_share']}/shuf {res['shuffled_same_slash32_expectation']} "
            f"top16={res['top_slash16']} long_dropped={row['long_prefixes_dropped']} malformed={row['malformed_records']} "
            f"undecodable={row['undecodable_blocks']} hostbits={row['nonzero_host_bit_prefixes']} subtypes={row['bgp4mp_subtypes']}",
            flush=True,
        )
    hashes = [r["sha256"] for r in rows]
    if len(set(hashes)) != len(hashes):
        raise SystemExit("duplicate sample payloads")
    if gmin >= 0x2002_0000_0000_0000 or gmax < 0x2c00_0000_0000_0000:
        raise SystemExit(f"value range 0x{gmin:016x}..0x{gmax:016x} does not span the RIR-allocated IPv6 space")
    if series["sample_count"] != len(rows):
        raise SystemExit(f"manifest sample_count {series['sample_count']} != {len(rows)}")
    if series["total_size_bytes"] != total:
        raise SystemExit(f"manifest total_size_bytes {series['total_size_bytes']} != {total}")
    if total > 1_000_000_000:
        raise SystemExit("primary output exceeds 1 GB cap")
    print(f"verify_ok samples={len(rows)} values={tot_vals} total_bytes={total} min=0x{gmin:016x} max=0x{gmax:016x}")


def cmd_check(a: argparse.Namespace) -> None:
    """download.sh semantic check: bzip2 magic, then a full decode with the build decoder."""
    with open(a.file, "rb") as fh:
        head = fh.read(4)
        if head[:3] != b"BZh" or head[3:4] not in b"123456789":
            raise SystemExit(f"{a.file}: not a bzip2 stream (magic {head!r})")
    try:
        data, st = derive_build(a.file)
    except (MrtError, EOFError, OSError) as e:
        raise SystemExit(f"{a.file}: {e}")
    slot = slot_epoch(a.file)
    if not slot - 120 <= st["first_mrt_ts"] <= slot + 900:
        raise SystemExit(f"{a.file}: first MRT timestamp {st['first_mrt_ts']} outside slot {slot}")
    print(
        f"mrt_ok file={Path(a.file).name} records={st['mrt_records']} types={st['mrt_types']} "
        f"subtypes={st['bgp4mp_subtypes']} updates={st['updates']} v6u_updates={st['updates_with_v6u_reach']} "
        f"values={len(data) // 8} long_dropped={st['long_prefixes_dropped']} malformed={st['malformed_records']} "
        f"trunc_tail={st['truncated_tail_bytes']} keys={st['nlri_keys']} addpath_keys={st['addpath_encoded_keys']} "
        f"undecodable_blocks={st['undecodable_blocks']} nh={st['v6u_nexthop_lengths']} "
        f"first_ts={st['first_mrt_ts']} last_ts={st['last_mrt_ts']}"
    )


def cmd_stats(a: argparse.Namespace) -> None:
    """Probe helper: decode files and print decoder + stored-byte stats as JSON."""
    for f in a.files:
        data, st = derive_build(f)
        st.update(stored_stats(data))
        st["sample_size_bytes"] = len(data)
        print(json.dumps({"file": os.path.basename(f), **st}, sort_keys=True))


# ---------------------------------------------------------------------------
# synthetic self-test
# ---------------------------------------------------------------------------

def _attr(flags: int, atype: int, value: bytes) -> bytes:
    if flags & 0x10:
        return struct.pack(">BBH", flags, atype, len(value)) + value
    return struct.pack(">BBB", flags, atype, len(value)) + value


def _bgp(bgp_type: int, payload: bytes) -> bytes:
    return MARKER + struct.pack(">HB", 19 + len(payload), bgp_type) + payload


def _update(attrs: bytes, withdrawn: bytes = b"", nlri: bytes = b"") -> bytes:
    return _bgp(2, struct.pack(">H", len(withdrawn)) + withdrawn + struct.pack(">H", len(attrs)) + attrs + nlri)


def _mrt(ts: int, mtype: int, subtype: int, afi: int, msg: bytes, usec: int = 0,
         peer_as: int | None = None, peer_ip: bytes | None = None) -> bytes:
    w = 4 if subtype in (4, 5, 7, 9, 11) else 2
    ip = 4 if afi == 1 else 16
    body = (struct.pack(">I", usec) if mtype == 17 else b"")
    local_as = b"\x00\x01" if w == 2 else b"\x00\x00\xfd\xe9"
    pas = local_as if peer_as is None else peer_as.to_bytes(w, "big")
    pip = b"\x0a" * ip if peer_ip is None else peer_ip
    assert len(pip) == ip
    body += pas + local_as + struct.pack(">HH", 3, afi) + pip + b"\x0b" * ip + msg
    return HDR.pack(ts, mtype, subtype, len(body)) + body


def _enc6(addr: int, plen: int, junk_host_bits: bool = False) -> bytes:
    """addr is the full 128-bit integer."""
    nb = (plen + 7) // 8
    b = addr.to_bytes(16, "big")[:nb]
    if junk_host_bits and plen % 8:
        b = b[:-1] + bytes([b[-1] | ((1 << (8 - plen % 8)) - 1)])
    return bytes([plen]) + b


def _mp_reach(nlri: bytes, nh_len: int = 16, afi: int = 2, safi: int = 1, ext: bool = True) -> bytes:
    val = struct.pack(">HBB", afi, safi, nh_len) + b"\x20\x01\x0d\xb8" * (nh_len // 4) + b"\x00" + nlri
    return _attr(0x90 if ext else 0x80, 14, val)


def _selftest_expect_fail(raw: bytes, td: str, tag: str, what: str) -> None:
    d = os.path.join(td, tag)
    os.mkdir(d)
    p = os.path.join(d, "updates.20240101.0000.bz2")
    Path(p).write_bytes(raw)
    for fn in (derive_build, derive_verify):
        try:
            fn(p)
        except (MrtError, EOFError, OSError):
            pass
        else:
            raise SystemExit(f"selftest FAILED: {fn.__name__} accepted {what}")


def cmd_selftest(a: argparse.Namespace) -> None:
    import random
    import tempfile

    rnd = random.Random(20261224)
    slot = calendar.timegm(time.strptime("202401010000", "%Y%m%d%H%M"))
    expected: list[int] = []
    recs: list[bytes] = []
    cnt = Counter()
    hist: Counter = Counter()
    nh_hist: Counter = Counter()
    keys = set()
    origin = _attr(0x40, 1, b"\x00")

    def add_entries(entries, sink):
        for plen, addr128, junk in entries:
            enc = _enc6(addr128, plen, junk)
            hist[plen] += 1
            cnt["v6u_prefixes"] += 1
            if plen > 64:
                cnt["long"] += 1
            else:
                word = int.from_bytes((enc[1:] + ZERO8)[:8], "big")
                if junk:
                    cnt["junk"] += 1
                sink.append(word)
            yield enc

    # hand-checked vectors: (prefix length, wire bytes after the length byte) -> stored value
    for plen, wire, want in ((0, b"", 0), (16, b"\x20\x01", 0x2001000000000000),
                             (32, b"\x20\x01\x0d\xb8", 0x20010DB800000000),
                             (48, b"\x26\x05\x9c\xc0\x0c\x0c", 0x26059CC00C0C0000),
                             (29, b"\x2a\x06\x30\x40", 0x2A06304000000000),
                             (64, b"\x28\x04\x39\x3c\x77\x00\x00\x01", 0x2804393C77000001),
                             (19, b"\x24\x00\xe0", 0x2400E00000000000)):
        recs.append(_mrt(slot, 17, 4, 2, _update(origin + _mp_reach(bytes([plen]) + wire)), peer_as=65001,
                         peer_ip=b"\x20" * 16))
        keys.add((65001, b"\x20" * 16, False))
        expected.append(want)
        hist[plen] += 1
        cnt["v6u_prefixes"] += 1
        cnt["v6u_blocks"] += 1
        cnt["updates"] += 1
        cnt["v6u_updates"] += 1
        nh_hist[16] += 1
    bases = [0x2001_0DB8_0000_0000, 0x2600_1F00_0000_0000, 0x2A01_0400_0000_0000, 0x2804_0000_0000_0000,
             0x2C0F_F000_0000_0000]
    for i in range(6000):
        ts = slot + i // 10
        mtype = 17 if i % 3 else 16
        subtype = rnd.choice([1, 4, 4, 4])
        afi = rnd.choice([1, 2, 2, 2])
        pas = rnd.choice([64512, 65000, 65010])
        pip = (b"\x0a" * 4) if afi == 1 else (b"\x2a" + bytes([pas & 0xFF]) * 15)
        if i % 101 == 3:  # STATE_CHANGE_AS4: skipped
            body = (struct.pack(">I", 5) if mtype == 17 else b"") + b"\x00" * 8 + struct.pack(">HH", 0, 1) + b"\x02" * 8 + struct.pack(">HH", 1, 6)
            recs.append(HDR.pack(ts, mtype, 5, len(body)) + body)
            continue
        if i % 211 == 9:  # STATE_CHANGE (AS2): skipped
            body = (struct.pack(">I", 5) if mtype == 17 else b"") + b"\x00" * 4 + struct.pack(">HH", 0, 1) + b"\x02" * 8 + struct.pack(">HH", 3, 6)
            recs.append(HDR.pack(ts, mtype, 0, len(body)) + body)
            continue
        if i % 700 == 4:  # TABLE_DUMP_V2-like foreign record: skipped, counted
            recs.append(HDR.pack(ts, 13, 2, 20) + b"\x00" * 20)
            continue
        if i % 53 == 5:  # KEEPALIVE
            recs.append(_mrt(ts, mtype, subtype, afi, _bgp(4, b""), usec=i, peer_as=pas, peer_ip=pip))
            continue
        if i % 997 == 11:  # MESSAGE_LOCAL (collector-sent): skipped, counted
            recs.append(_mrt(ts, 17, 7, 2, _update(origin + _mp_reach(_enc6(0x2001 << 112, 32))), usec=1))
            continue
        cnt["updates"] += 1
        attrs = origin
        attrs += _attr(0x50, 2, b"\x02\x02" + rnd.randbytes(8))        # AS_PATH, extended length
        attrs += _attr(0xC0, 8, rnd.randbytes(12))                     # COMMUNITIES (ignored)
        if i % 5 == 0:
            attrs += _attr(0xC0, 32, rnd.randbytes(300 if i % 15 == 0 else 24) if i % 15 else rnd.randbytes(12))
        withdrawn = b""
        classic = b""
        if i % 4 == 0:   # classic IPv4 withdrawn routes (ignored)
            withdrawn = bytes([24, 1, 2, 3])
        if i % 6 == 0:   # classic IPv4 NLRI (ignored, counted)
            classic = bytes([24, 9, 9, 9, 16, 8, 8])
            cnt["classic"] += 1
        if i % 17 == 0:  # MP_UNREACH IPv6 (withdrawals, ignored)
            attrs += _attr(0x90, 15, b"\x00\x02\x01" + _enc6(0x2001 << 112, 32))
            cnt["unreach"] += 1
        if i % 19 == 0:  # MP_REACH IPv4 unicast (ignored, counted)
            attrs += _mp_reach(bytes([24, 1, 1, 1]), nh_len=4, afi=1, safi=1)
            cnt["afi1"] += 1
        if i % 23 == 0:  # MP_REACH IPv6 multicast (ignored, counted)
            attrs += _mp_reach(_enc6(0x2001 << 112, 32), afi=2, safi=2)
            cnt["safi2"] += 1
        k = 0 if i % 9 == 0 else rnd.choice([1, 1, 2, 3, 8])
        if i % 500 == 7:
            k = 3000  # large record spanning decompressor chunks (extended length needed)
        base = rnd.choice(bases) | (rnd.getrandbits(16) << 16)
        entries = []
        for j in range(k):
            plen = rnd.choice([48, 48, 48, 44, 40, 36, 32, 32, 29, 24, 64, 56, 19, 47, 0])
            if (i + j) % 389 == 0:
                plen = rnd.choice([96, 128, 65])
            addr = ((base + (j << 16)) & MASK64) << 64
            if plen > 64:
                addr |= rnd.getrandbits(64)
            addr &= ((1 << 128) - 1) ^ ((1 << (128 - plen)) - 1)
            junk = (i + j) % 97 == 0 and plen % 8 != 0 and plen <= 64
            entries.append((plen, addr, junk))
        nh_len = 32 if i % 3 == 0 else 16
        if k:
            nl = b"".join(add_entries(entries, expected))
            attrs += _mp_reach(nl, nh_len=nh_len, ext=(len(nl) > 200 or i % 2 == 0))
            cnt["v6u_blocks"] += 1
            cnt["v6u_updates"] += 1
            nh_hist[nh_len] += 1
            keys.add((pas, pip, subtype >= 8))
        elif i % 9 == 0 and i % 2:  # MP_REACH IPv6 unicast with no NLRI (counted nh, no block)
            attrs += _mp_reach(b"", nh_len=nh_len)
            nh_hist[nh_len] += 1
        recs.append(_mrt(ts, mtype, subtype, afi, _update(attrs, withdrawn, classic), usec=i % 1_000_000,
                         peer_as=pas, peer_ip=pip))
        if i % 7 == 2:
            # ADD-PATH: alternate between a labelled subtype-9 peer and a mislabelled subtype-4 peer
            labelled = i % 14 == 2
            sub = 9 if labelled else 4
            ap_as = 57695 if not labelled else 6939
            ap_ip = bytes([0x20, 0x01, 0x05, 0x04]) + bytes([ap_as & 0xFF]) * 12
            if not labelled and i % 49 == 2:
                ap = [(0, 0, 0)]   # also a valid classic encoding (id 0 + ::/0 -> five ::/0)
            else:
                ap = [(rnd.choice([1, 2, 3, 15, 0x97, 0x192E, 0x01000000]),
                       (((base + (j << 16)) & MASK64) << 64), rnd.choice([48, 32, 44, 36]) if j or i % 91 else 112)
                      for j in range(rnd.choice([1, 1, 2, 4]))]
            nl = b""
            for pid, addr, plen in ap:
                addr &= ((1 << 128) - 1) ^ ((1 << (128 - plen)) - 1)
                nl += struct.pack(">I", pid) + b"".join(add_entries([(plen, addr, False)], expected))
                cnt["ap"] += 1
            cnt["updates"] += 1
            cnt["v6u_blocks"] += 1
            cnt["v6u_updates"] += 1
            nh_hist[32] += 1
            keys.add((ap_as, ap_ip, labelled))
            recs.append(_mrt(ts, 17, sub, 2, _update(origin + _mp_reach(nl, nh_len=32)), usec=7,
                             peer_as=ap_as, peer_ip=ap_ip))
    # malformed records (skipped, counted) at a rate below MAX_MALFORMED_FRACTION
    good = _update(origin + _mp_reach(_enc6(0x2001 << 112, 32)))
    bad_attr = bytearray(good)
    bad_attr[19 + 2:19 + 4] = struct.pack(">H", 500)   # attribute length overruns the message
    recs.insert(100, _mrt(slot, 17, 4, 2, bytes(bad_attr)))
    bad_mark = bytearray(_mrt(slot, 17, 4, 2, good))
    bad_mark[12 + 4 + 8 + 4 + 32] = 0xFE
    recs.insert(2000, bytes(bad_mark))
    bad_val = _update(origin + struct.pack(">BBH", 0x90, 14, 400) + b"\x00\x02\x01\x10" + b"\x00" * 16)
    recs.insert(3000, _mrt(slot, 16, 1, 1, bad_val))   # attribute value overruns the attribute block
    n_malformed = 3
    raw_full = b"".join(recs)
    tail = _mrt(slot + 600, 17, 4, 2, good)[:-9]   # truncated final record (collector cut-off)
    raw = raw_full + tail
    exp_arr = array.array("Q", expected)
    if sys.byteorder != "little":
        exp_arr.byteswap()
    exp_bytes = exp_arr.tobytes()
    if struct.unpack_from("<Q", exp_bytes, 8)[0] != 0x2001000000000000 or exp_bytes[8:16] != b"\x00" * 6 + b"\x01\x20":
        raise SystemExit("selftest FAILED: little-endian packing")
    with tempfile.TemporaryDirectory() as td:
        p1 = os.path.join(td, "updates.20240101.0000.bz2")
        Path(p1).write_bytes(bz2.compress(raw, 9))
        cut = len(raw) // 2 + 7
        p2dir = os.path.join(td, "multi")
        os.mkdir(p2dir)
        p2 = os.path.join(p2dir, "updates.20240101.0000.bz2")
        Path(p2).write_bytes(bz2.compress(raw[:cut]) + bz2.compress(raw[cut:]))
        for p in (p1, p2):
            b1, s1 = derive_build(p)
            for cs in (READ_CHUNK, 4096, 777):
                b2, s2 = derive_verify(p, cs)
                if b1 != exp_bytes or b2 != exp_bytes:
                    raise SystemExit(f"selftest FAILED: decoded bytes differ from expected (chunk={cs})")
                for k in INDEX_STAT_KEYS + ("first_mrt_ts", "last_mrt_ts", "decompressed_bytes"):
                    if s1[k] != s2[k]:
                        raise SystemExit(f"selftest FAILED: stat {k} differs {s1[k]} vs {s2[k]}")
        want = {
            "updates": cnt["updates"], "updates_with_v6u_reach": cnt["v6u_updates"], "v6u_blocks": cnt["v6u_blocks"],
            "v6u_prefixes": cnt["v6u_prefixes"], "long_prefixes_dropped": cnt["long"], "emitted": len(expected),
            "nonzero_host_bit_prefixes": cnt["junk"], "addpath_encoded_keys": 2, "addpath_encoded_prefixes": cnt["ap"],
            "nlri_keys": len(keys), "undecodable_keys": 0, "undecodable_blocks": 0,
            "classic_nlri_updates": cnt["classic"], "mp_unreach_attrs": cnt["unreach"],
            "truncated_tail_bytes": len(tail), "malformed_records": {"attribute_value_overrun": 1, "attributes_overrun": 1, "no_marker": 1},
            "prefix_length_hist": {str(k): hist[k] for k in sorted(hist)},
            "v6u_nexthop_lengths": {str(k): nh_hist[k] for k in sorted(nh_hist, key=str)},
        }
        for k, v in want.items():
            if s1[k] != v:
                raise SystemExit(f"selftest FAILED: {k}={s1[k]} want {v}")
        if s1["mp_reach_afi_safi"].get("1.1") != cnt["afi1"] or s1["mp_reach_afi_safi"].get("2.2") != cnt["safi2"]:
            raise SystemExit(f"selftest FAILED: mp_reach_afi_safi {s1['mp_reach_afi_safi']}")
        if "13" not in s1["mrt_types"] or "4" not in s1["bgp_message_types"] or "17.7" not in s1["bgp4mp_subtypes"] \
                or "17.9" not in s1["bgp4mp_subtypes"] or not any(k.endswith(".0") for k in s1["bgp4mp_subtypes"]):
            raise SystemExit(f"selftest FAILED: skip counters {s1['mrt_types']} {s1['bgp_message_types']} {s1['bgp4mp_subtypes']}")
        if sum(s1["malformed_records"].values()) != n_malformed:
            raise SystemExit("selftest FAILED: malformed count")
        # rejections
        _selftest_expect_fail(bz2.compress(raw)[:-50], td, "trunc_bz2", "a truncated bz2 stream")
        many_bad = b"".join(_mrt(slot, 17, 4, 2, bytes(bad_attr)) for _ in range(30))
        _selftest_expect_fail(bz2.compress(raw_full + many_bad), td, "malformed", "malformed records above the threshold")
        # a peer mixing classic-only and ADD-PATH-only blocks: undecodable; above 1% of blocks -> fatal
        mixed = b""
        for j in range(200):
            nl = (_enc6(0x2001 << 112, 32) + _enc6(0x2002 << 112, 48)) if j % 2 else (b"\x00\x00\x00\xc8" + _enc6(0x2003 << 112, 40))
            mixed += _mrt(slot, 17, 4, 2, _update(origin + _mp_reach(nl)), peer_as=64700, peer_ip=b"\x30" * 16)
        _selftest_expect_fail(bz2.compress(raw_full + mixed), td, "mixed_enc", "a peer mixing classic and ADD-PATH NLRI")
        # many prefixes longer than /64 -> fatal (> 1%)
        longs = b"".join(_mrt(slot, 17, 4, 2, _update(origin + _mp_reach(_enc6((0x2001 << 112) | 5, 128) * 50)))
                         for _ in range(100))
        _selftest_expect_fail(bz2.compress(raw_full + longs), td, "long", "too many prefixes longer than /64")
        _selftest_expect_fail(bz2.compress(b"".join(recs[:5])), td, "few", "fewer than MIN_VALUES prefixes")
    print(
        f"selftest_ok values={len(expected)} updates={s1['updates']} v6u_updates={s1['updates_with_v6u_reach']} "
        f"keys={s1['nlri_keys']} addpath_keys={s1['addpath_encoded_keys']} addpath_prefixes={s1['addpath_encoded_prefixes']} "
        f"long_dropped={s1['long_prefixes_dropped']} hostbits={s1['nonzero_host_bit_prefixes']} "
        f"malformed={s1['malformed_records']} trunc_tail={s1['truncated_tail_bytes']} nh={s1['v6u_nexthop_lengths']} "
        f"afisafi={s1['mp_reach_afi_safi']} subtypes={s1['bgp4mp_subtypes']} mrt_types={s1['mrt_types']} "
        f"bgp={s1['bgp_message_types']}"
    )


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
    p = sub.add_parser("stats")
    p.add_argument("files", nargs="+")
    sub.add_parser("selftest")
    a = ap.parse_args()
    {"build": cmd_build, "verify": cmd_verify, "check": cmd_check, "stats": cmd_stats, "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    main()
