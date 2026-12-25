#!/usr/bin/env python3
"""RouteViews route-views.eqix MRT UPDATES -> announced IPv4 NLRI prefix addresses (uint32).

Pure standard library. Two independently written decoders live here:

* ``derive_build``  - bz2.open() stream + struct.unpack_from parsing (build.sh)
* ``derive_verify`` - chunked bz2.BZ2Decompressor (multi-stream aware) +
  int.from_bytes parsing over a sliding bytearray, so MRT records that span
  decompressor-chunk boundaries are reassembled explicitly (verify.sh)

Both apply the same POLICY and must produce byte-identical output; verify
re-derives every sample and compares bytes and SHA-256.

POLICY (identical for every file)
  * MRT types 16 (BGP4MP) and 17 (BGP4MP_ET, RFC 6396 section 4.4; the header
    length INCLUDES the 4-byte microsecond field that opens the body) are
    decoded. Subtypes 1 MESSAGE (2-byte AS) and 4 MESSAGE_AS4 (4-byte AS) are
    walked. STATE_CHANGE (0) and STATE_CHANGE_AS4 (5) are skipped and counted.
    MESSAGE_LOCAL / MESSAGE_AS4_LOCAL (6, 7) and the ADD-PATH subtypes 8-11
    (RFC 8050, whose NLRI carries a 4-byte path identifier before each prefix)
    are FATAL: they would need a different NLRI decoding / regime. Any other
    BGP4MP subtype is skipped and counted. AFI 1 -> 4-byte peer/local IPs,
    AFI 2 -> 16-byte IPs, any other AFI is fatal. Records of any other MRT type
    are skipped and counted; more than MAX_OTHER_FRACTION of a file is fatal.
  * BGP message: the 16 x 0xFF marker is required and the BGP length field
    must equal the bytes remaining in the MRT record (fatal otherwise).
    Non-UPDATE messages are counted and skipped.
  * UPDATE (RFC 4271 4.3): withdrawn-routes length + withdrawn routes (skipped,
    only counted), total path attribute length + path attributes (skipped as
    one block, including MP_REACH_NLRI / MP_UNREACH_NLRI), then the remaining
    bytes up to the end of the message are the classic IPv4 NLRI.
  * NLRI encoding per peer (RFC 7911 ADD-PATH mislabelled as subtype 1/4):
    some peers negotiate ADD-PATH with the collector, yet the collector logs
    their UPDATEs under the plain MESSAGE(_AS4) subtypes, so each NLRI entry is
    preceded by a 4-byte path identifier (seen e.g. for AS57695 /
    206.126.236.214 in updates.20220115.0000). The encoding is therefore
    decided per file and per peer (peer AS, peer IP) over ALL of that peer's
    non-empty NLRI blocks in the file:
      C = every block is a valid classic encoding (L <= 32, exact fit)
      A = every block is a valid ADD-PATH encoding (4-byte id + classic entry)
      Z = some classic parse contains L == 0 (0.0.0.0/0; what a path id that
          starts with zero bytes looks like when misread as classic NLRI)
    classic if C and not (Z and A); else ADD-PATH if A; else FATAL. ADD-PATH
    path identifiers are dropped: only the prefix address is stored, so the
    quantity is identical. Peers decoded as ADD-PATH and their prefixes are
    counted (addpath_encoded_peers / addpath_encoded_prefixes).
  * NLRI: repeated (length byte L, ceil(L/8) prefix bytes). L > 32 or a prefix
    overrunning the message is fatal (via the classification above). The prefix bytes are right-padded with
    zero bytes to 4 and read as one big-endian 32-bit word (the network
    address), written as little-endian uint32 in MRT record order, then NLRI
    order. Stored bits are copied verbatim; prefixes whose bits past L are
    non-zero are only counted (nonzero_host_bit_prefixes).
  * A truncated MRT header/record or a truncated bz2 stream is fatal.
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

DATASET_ID = "routeviews_eqix_bgp4mp_update_announced_ipv4_prefix_addr_u32"
SERIES_ID = DATASET_ID
COLLECTOR_PREFIX = "https://archive.routeviews.org/route-views.eqix/bgpdata/"
BGP4MP, BGP4MP_ET = 16, 17
WALK_SUBTYPES = {1: 2, 4: 4}  # subtype -> AS number width
FATAL_SUBTYPES = {6, 7, 8, 9, 10, 11}
MAX_OTHER_FRACTION = 0.01
MIN_VALUES = 1_000
MIN_DISTINCT = 100
MAX_MODAL_SHARE = 0.5
FIRST_YEAR, LAST_YEAR = 2020, 2026
SLOT_DAYS = ("01", "15")
READ_CHUNK = 1 << 20
MARKER = b"\xff" * 16

HDR = struct.Struct(">IHHI")
U16 = struct.Struct(">H")
U32 = struct.Struct(">I")


class MrtError(Exception):
    pass


def slot_epoch(name: str) -> int:
    """updates.YYYYMMDD.HHMM.bz2 (or sample name updates_YYYYMMDD_HHMM.u32) -> epoch seconds."""
    base = os.path.basename(name).replace("_", ".")
    parts = base.split(".")
    return calendar.timegm(time.strptime(parts[1] + parts[2], "%Y%m%d%H%M"))


def new_stats() -> dict:
    return {
        "mrt_records": 0,
        "mrt_types": {},
        "bgp4mp_subtypes": {},
        "bgp_message_types": {},
        "updates": 0,
        "updates_with_nlri": 0,
        "updates_with_withdrawn": 0,
        "withdrawn_bytes": 0,
        "nlri_prefixes": 0,
        "nlri_on_ipv6_sessions": 0,
        "nlri_peers": 0,
        "addpath_encoded_peers": 0,
        "addpath_encoded_prefixes": 0,
        "prefix_length_hist": {},
        "nonzero_host_bit_prefixes": 0,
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
    if n != st["nlri_prefixes"]:
        raise MrtError("internal: value count != NLRI prefix count")
    if n < MIN_VALUES:
        raise MrtError(f"only {n} announced prefixes (< {MIN_VALUES})")
    st["prefix_length_hist"] = {k: st["prefix_length_hist"][k] for k in sorted(st["prefix_length_hist"], key=int)}


# ---------------------------------------------------------------------------
# build decoder: bz2.open + struct
# ---------------------------------------------------------------------------

def _update_nlri_build(body: bytes, off: int, key: tuple, afi: int, st: dict, pending: list) -> None:
    """Walk the BGP message starting at body[off]; queue its NLRI block (decoded later per peer)."""
    if len(body) < off + 19 or body[off:off + 16] != MARKER:
        raise MrtError("BGP message marker missing")
    (msglen,) = U16.unpack_from(body, off + 16)
    if msglen != len(body) - off:
        raise MrtError(f"BGP length {msglen} != remaining MRT bytes {len(body) - off}")
    mtype = body[off + 18]
    _bump(st["bgp_message_types"], mtype)
    if mtype != 2:
        return
    st["updates"] += 1
    end = off + msglen
    p = off + 19
    if p + 2 > end:
        raise MrtError("UPDATE truncated before withdrawn length")
    (wlen,) = U16.unpack_from(body, p)
    if wlen:
        st["updates_with_withdrawn"] += 1
        st["withdrawn_bytes"] += wlen
    p += 2 + wlen
    if p + 2 > end:
        raise MrtError("withdrawn routes overrun UPDATE")
    (alen,) = U16.unpack_from(body, p)
    p += 2 + alen
    if p > end:
        raise MrtError("path attributes overrun UPDATE")
    if p == end:
        return
    st["updates_with_nlri"] += 1
    pending.append((key, afi, body[p:end]))


def _walk_build(blk: bytes, idlen: int):
    """Split an NLRI block into (plen, prefix bytes); idlen=4 skips an ADD-PATH id. None if invalid."""
    out = []
    p, n = 0, len(blk)
    while p < n:
        p += idlen
        if p >= n:
            return None
        plen = blk[p]
        if plen > 32:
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
    for key, _afi, blk in pending:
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
        if c_ok and not (zero and a_ok):
            mode[key] = 0
        elif a_ok:
            mode[key] = 4
            st["addpath_encoded_peers"] += 1
        else:
            bad = next(b for k, _, b in pending if k == key and _walk_build(b, 0) is None)
            raise MrtError(f"peer AS{key[0]} {key[1].hex()}: NLRI block is neither classic nor ADD-PATH "
                           f"encoded (NLRI prefix length > 32 or overrun), first bad block {bad[:24].hex()}")
    st["nlri_peers"] = len(flags)
    hist = st["prefix_length_hist"]
    for key, afi, blk in pending:
        idlen = mode[key]
        entries = _walk_build(blk, idlen)
        for plen, pb in entries:
            word = U32.unpack((pb + b"\x00\x00\x00\x00")[:4])[0]
            if plen < 32 and word & (0xFFFFFFFF >> plen):
                st["nonzero_host_bit_prefixes"] += 1
            out.append(word)
            hist[plen] = hist.get(plen, 0) + 1
        k = len(entries)
        st["nlri_prefixes"] += k
        if idlen:
            st["addpath_encoded_prefixes"] += k
        if afi == 2:
            st["nlri_on_ipv6_sessions"] += k


def derive_build(path: str) -> tuple[bytes, dict]:
    st = new_stats()
    vals = array.array("I")
    if vals.itemsize != 4:
        raise MrtError("array('I') is not 4 bytes on this platform")
    pending: list = []
    with bz2.open(path, "rb") as fh:
        read = fh.read
        while True:
            hdr = read(12)
            if not hdr:
                break
            if len(hdr) != 12:
                raise MrtError("truncated MRT header")
            ts, mtype, subtype, length = HDR.unpack(hdr)
            body = read(length)
            if len(body) != length:
                raise MrtError("truncated MRT body")
            st["mrt_records"] += 1
            st["decompressed_bytes"] += 12 + length
            _bump(st["mrt_types"], mtype)
            if st["first_mrt_ts"] is None:
                st["first_mrt_ts"] = ts
            st["last_mrt_ts"] = ts
            if mtype not in (BGP4MP, BGP4MP_ET):
                continue
            _bump(st["bgp4mp_subtypes"], f"{mtype}.{subtype}")
            if subtype in FATAL_SUBTYPES:
                raise MrtError(f"BGP4MP subtype {subtype} (LOCAL/ADD-PATH) not supported by this recipe")
            as_w = WALK_SUBTYPES.get(subtype)
            if as_w is None:
                continue
            off = 4 if mtype == BGP4MP_ET else 0
            if len(body) < off + 2 * as_w + 4:
                raise MrtError("BGP4MP header truncated")
            peer_as = int.from_bytes(body[off:off + as_w], "big")
            off += 2 * as_w + 2  # peer AS, local AS, interface index
            (afi,) = U16.unpack_from(body, off)
            off += 2
            if afi == 1:
                ipw = 4
            elif afi == 2:
                ipw = 16
            else:
                raise MrtError(f"BGP4MP AFI {afi} not 1/2")
            key = (peer_as, body[off:off + ipw])
            off += 2 * ipw
            _update_nlri_build(body, off, key, afi, st, pending)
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


def _verify_record(rec: bytes, st: dict, queue: list) -> None:
    """Decode one complete MRT record (header included); queue (peer, afi, NLRI bytes)."""
    mtype = _be(rec, 4, 2)
    subtype = _be(rec, 6, 2)
    if mtype != 16 and mtype != 17:
        return
    _bump(st["bgp4mp_subtypes"], f"{mtype}.{subtype}")
    if 6 <= subtype <= 11:
        raise MrtError(f"BGP4MP subtype {subtype} (LOCAL/ADD-PATH) not supported by this recipe")
    if subtype != 1 and subtype != 4:
        return
    w = 4 if subtype == 4 else 2
    o0 = 12 + (4 if mtype == 17 else 0)
    o = o0 + w + w + 2
    if o + 2 > len(rec):
        raise MrtError("BGP4MP header truncated")
    afi = _be(rec, o, 2)
    if afi not in (1, 2):
        raise MrtError(f"BGP4MP AFI {afi} not 1/2")
    iplen = 4 if afi == 1 else 16
    peer = (_be(rec, o0, w), bytes(rec[o + 2:o + 2 + iplen]))
    o += 2 + 2 * iplen
    if o + 19 > len(rec) or any(x != 0xFF for x in rec[o:o + 16]):
        raise MrtError("BGP message marker missing")
    blen = _be(rec, o + 16, 2)
    if o + blen != len(rec):
        raise MrtError(f"BGP length {blen} != remaining MRT bytes {len(rec) - o}")
    btype = rec[o + 18]
    _bump(st["bgp_message_types"], btype)
    if btype != 2:
        return
    st["updates"] += 1
    stop = len(rec)
    q = o + 19
    if q + 2 > stop:
        raise MrtError("UPDATE truncated before withdrawn length")
    wl = _be(rec, q, 2)
    if wl > 0:
        st["updates_with_withdrawn"] += 1
        st["withdrawn_bytes"] += wl
    q += 2 + wl
    if q + 2 > stop:
        raise MrtError("withdrawn routes overrun UPDATE")
    q = q + 2 + _be(rec, q, 2)
    if q > stop:
        raise MrtError("path attributes overrun UPDATE")
    if q == stop:
        return
    st["updates_with_nlri"] += 1
    queue.append((peer, afi, rec[q:stop]))


def _verify_scan(nl: bytes, path_id: bool) -> tuple[bool, bool]:
    """(valid, contains a zero-length prefix) for one NLRI block under one encoding."""
    q, stop, zero = 0, len(nl), False
    hop = 4 if path_id else 0
    while q < stop:
        if q + hop + 1 > stop:
            return False, zero
        bits = nl[q + hop]
        if bits > 32 or q + hop + 1 + -(-bits // 8) > stop:
            return False, zero
        zero = zero or bits == 0
        q += hop + 1 + -(-bits // 8)
    return True, zero


def _verify_emit(queue: list, st: dict, out: bytearray) -> int:
    classic_bad: set = set()
    addpath_bad: set = set()
    zero_peers: set = set()
    for peer, _afi, nl in queue:
        ok, z = _verify_scan(nl, False)
        if not ok:
            classic_bad.add(peer)
        elif z:
            zero_peers.add(peer)
        if not _verify_scan(nl, True)[0]:
            addpath_bad.add(peer)
    seen = {p for p, _, _ in queue}
    st["nlri_peers"] = len(seen)
    with_id = set()
    for peer in seen:
        classic = peer not in classic_bad and not (peer in zero_peers and peer not in addpath_bad)
        if classic:
            continue
        if peer in addpath_bad:
            raise MrtError(f"peer AS{peer[0]} {peer[1].hex()}: NLRI prefix length > 32 or overrun under both "
                           "classic and ADD-PATH encodings")
        with_id.add(peer)
    st["addpath_encoded_peers"] = len(with_id)
    emitted = 0
    for peer, afi, nl in queue:
        hop = 4 if peer in with_id else 0
        q, stop, k = 0, len(nl), 0
        while q < stop:
            q += hop
            bits = nl[q]
            nbytes = -(-bits // 8)
            addr = int.from_bytes(nl[q + 1:q + 1 + nbytes], "big") << (8 * (4 - nbytes))
            if addr % (1 << (32 - bits)):
                st["nonzero_host_bit_prefixes"] += 1
            out += addr.to_bytes(4, "little")
            _bump(st["prefix_length_hist"], bits)
            q += 1 + nbytes
            k += 1
        st["nlri_prefixes"] += k
        if hop:
            st["addpath_encoded_prefixes"] += k
        if afi == 2:
            st["nlri_on_ipv6_sessions"] += k
        emitted += k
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
    if len(buf) - pos:
        raise MrtError(f"{len(buf) - pos} trailing bytes after last MRT record (truncated record)")
    n = _verify_emit(queue, st, out)
    _finish(st, n)
    return bytes(out), st


# ---------------------------------------------------------------------------
# statistics on stored bytes (incl. address-space genuineness evidence)
# ---------------------------------------------------------------------------

def stored_stats(data: bytes) -> dict:
    if len(data) % 4:
        raise MrtError("sample size not a multiple of 4")
    a = array.array("I")
    a.frombytes(data)
    if sys.byteorder != "little":
        a.byteswap()
    n = len(a)
    c = Counter(a)
    modal_val, modal_cnt = c.most_common(1)[0]
    s8 = Counter(v >> 24 for v in a)
    s16 = Counter(v >> 16 for v in a)
    adj8 = sum(1 for i in range(1, n) if (a[i] ^ a[i - 1]) >> 24 == 0)
    adj16 = sum(1 for i in range(1, n) if (a[i] ^ a[i - 1]) >> 16 == 0)
    # expected adjacent-same share if the same multiset were randomly shuffled
    iid8 = sum(k * k for k in s8.values()) / (n * n)
    iid16 = sum(k * k for k in s16.values()) / (n * n)
    # /8s that are never routable on the public Internet (RFC 1122/1918/6890, class D/E)
    bogon8 = sum(s8.get(o, 0) for o in [0, 10, 127] + list(range(224, 256)))
    tz = Counter()
    for v in a:
        t = 32 if v == 0 else ((v & -v).bit_length() - 1)
        tz[min(t, 32)] += 1
    return {
        "value_count": n,
        "min": min(a),
        "max": max(a),
        "distinct": len(c),
        "modal_value": modal_val,
        "modal_share": round(modal_cnt / n, 6),
        "distinct_slash8": len(s8),
        "distinct_slash16": len(s16),
        "bogon_slash8_share": round(bogon8 / n, 6),
        "low_byte_zero_share": round(sum(1 for v in a if not v & 0xFF) / n, 6),
        "trailing_zero_bits_ge8_share": round(sum(k for t, k in tz.items() if t >= 8) / n, 6),
        "adjacent_same_slash8_share": round(adj8 / max(1, n - 1), 6),
        "shuffled_same_slash8_expectation": round(iid8, 6),
        "adjacent_same_slash16_share": round(adj16 / max(1, n - 1), 6),
        "shuffled_same_slash16_expectation": round(iid16, 6),
        "top_slash8": [[k, v] for k, v in s8.most_common(5)],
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
    base = Path(res["local_path"]).name  # updates.20200101.0000.bz2
    if not _slot_ok(base):
        raise SystemExit(f"unexpected resource file name {base}")
    return base[:-4].replace(".", "_") + ".u32"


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
    "mrt_records", "mrt_types", "bgp4mp_subtypes", "bgp_message_types", "updates",
    "updates_with_nlri", "updates_with_withdrawn", "withdrawn_bytes", "nlri_prefixes",
    "nlri_on_ipv6_sessions", "prefix_length_hist", "nonzero_host_bit_prefixes",
    "nlri_peers", "addpath_encoded_peers", "addpath_encoded_prefixes",
)
INDEX_STORED_KEYS = (
    "min", "max", "distinct", "modal_share", "distinct_slash8", "distinct_slash16",
    "bogon_slash8_share", "low_byte_zero_share", "trailing_zero_bits_ge8_share",
    "adjacent_same_slash8_share", "shuffled_same_slash8_expectation",
    "adjacent_same_slash16_share", "shuffled_same_slash16_expectation",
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
    total = tot_vals = 0
    for (src, spath, _, _), st in zip(jobs, results):
        rel = os.path.relpath(spath, data_root)
        print(
            f"sample {os.path.basename(spath)} values={st['value_count']} distinct={st['distinct']} "
            f"modal_share={st['modal_share']} min={st['min']} max={st['max']} /8s={st['distinct_slash8']} "
            f"adj16={st['adjacent_same_slash16_share']} shuf16={st['shuffled_same_slash16_expectation']} "
            f"hostbits={st['nonzero_host_bit_prefixes']} mrt_types={st['mrt_types']} subtypes={st['bgp4mp_subtypes']} "
            f"updates={st['updates']} with_nlri={st['updates_with_nlri']} v6sess={st['nlri_on_ipv6_sessions']} "
            f"resumed={st.get('resumed', False)} seconds={st.get('seconds')}",
            flush=True,
        )
        total += st["sample_size_bytes"]
        tot_vals += st["value_count"]
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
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
    print(f"build_done samples={len(rows)} values={tot_vals} total_bytes={total}")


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

    # schedule: every 1st/15th 00:00 slot 2020-01..2026-12 is either a resource or a declared skip
    sched = manifest["schedule"]
    have = {Path(r["local_path"]).name.split(".")[1] for r in resources}
    skipped = set(sched["skipped_slots"])
    if have & skipped or have | skipped != set(expected_slots()) or len(resources) != len(have):
        raise SystemExit(f"schedule mismatch: missing={set(expected_slots()) - have - skipped} overlap={have & skipped}")
    for r in resources:
        if not r["url"].startswith(COLLECTOR_PREFIX) or "/UPDATES/updates." not in r["url"]:
            raise SystemExit(f"resource {r['id']} is not a route-views.eqix UPDATES file")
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
    gmin, gmax = 0xFFFFFFFF, 0
    for (src, spath), res in sorted(zip(jobs, results), key=lambda t: t[0][1]):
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
        if row["sample_size_bytes"] != res["len"] or row["value_count"] != res["value_count"] or res["len"] != 4 * res["value_count"]:
            raise SystemExit(f"{name}: index size/value_count mismatch")
        if row["sha256"] != res["sha256"]:
            raise SystemExit(f"{name}: index sha256 mismatch with stored bytes")
        for k in INDEX_STORED_KEYS:
            if row[k] != res[k]:
                raise SystemExit(f"{name}: index {k}={row[k]} != stored-bytes value {res[k]}")
        for k in INDEX_STAT_KEYS:
            if row[k] != res["decoder_stats"][k]:
                raise SystemExit(f"{name}: index {k}={row[k]} differs from independent re-derivation {res['decoder_stats'][k]}")
        if row["nlri_prefixes"] != res["value_count"]:
            raise SystemExit(f"{name}: nlri_prefixes != value_count")
        # non-degeneracy and address-space sanity
        if res["value_count"] < MIN_VALUES:
            raise SystemExit(f"{name}: only {res['value_count']} values")
        if res["min"] == res["max"] or res["distinct"] < MIN_DISTINCT:
            raise SystemExit(f"{name}: degenerate (distinct={res['distinct']})")
        if res["modal_share"] > MAX_MODAL_SHARE:
            raise SystemExit(f"{name}: one value fills {res['modal_share']:.1%} of the sample")
        if res["distinct_slash8"] < 50:
            raise SystemExit(f"{name}: prefixes cover only {res['distinct_slash8']} /8 blocks")
        if res["bogon_slash8_share"] > 0.01:
            raise SystemExit(f"{name}: {res['bogon_slash8_share']:.2%} of prefixes in bogon /8s (parse misalignment?)")
        if res["low_byte_zero_share"] < 0.9:
            raise SystemExit(f"{name}: only {res['low_byte_zero_share']:.1%} of addresses have a zero low byte")
        gmin = min(gmin, res["min"])
        gmax = max(gmax, res["max"])
        total += res["len"]
        tot_vals += res["value_count"]
        print(
            f"ok {name} values={res['value_count']} distinct={res['distinct']} modal=0x{res['modal_value']:08x} "
            f"modal_share={res['modal_share']} /8s={res['distinct_slash8']} /16s={res['distinct_slash16']} "
            f"lowbyte0={res['low_byte_zero_share']} adj8={res['adjacent_same_slash8_share']}/shuf {res['shuffled_same_slash8_expectation']} "
            f"adj16={res['adjacent_same_slash16_share']}/shuf {res['shuffled_same_slash16_expectation']} "
            f"top8={res['top_slash8']} updates={row['updates']} with_nlri={row['updates_with_nlri']} "
            f"hostbits={row['nonzero_host_bit_prefixes']} subtypes={row['bgp4mp_subtypes']}",
            flush=True,
        )
    hashes = [r["sha256"] for r in rows]
    if len(set(hashes)) != len(hashes):
        raise SystemExit("duplicate sample payloads")
    if gmin >= 1 << 26 or gmax < 0xD0000000:
        raise SystemExit(f"value range {gmin}..{gmax} does not span the IPv4 unicast space")
    if series["sample_count"] != len(rows):
        raise SystemExit(f"manifest sample_count {series['sample_count']} != {len(rows)}")
    if series["total_size_bytes"] != total:
        raise SystemExit(f"manifest total_size_bytes {series['total_size_bytes']} != {total}")
    if total > 1_000_000_000:
        raise SystemExit("primary output exceeds 1 GB cap")
    print(f"verify_ok samples={len(rows)} values={tot_vals} total_bytes={total} min={gmin} max={gmax}")


def cmd_check(a: argparse.Namespace) -> None:
    """download.sh semantic check: bzip2 magic, then a full decode (framing, BGP
    lengths, NLRI prefix lengths/bounds, no truncation) with the build decoder."""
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
        f"subtypes={st['bgp4mp_subtypes']} updates={st['updates']} with_nlri={st['updates_with_nlri']} "
        f"values={len(data) // 4} hostbits={st['nonzero_host_bit_prefixes']} peers={st['nlri_peers']} "
        f"addpath_peers={st['addpath_encoded_peers']} addpath_prefixes={st['addpath_encoded_prefixes']} "
        f"first_ts={st['first_mrt_ts']} last_ts={st['last_mrt_ts']}"
    )


def cmd_stats(a: argparse.Namespace) -> None:
    """Probe helper: decode files and print decoder + stored-byte stats as JSON."""
    for f in a.files:
        data, st = derive_build(f)
        st.update(stored_stats(data))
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
    body += pas + local_as + struct.pack(">HH", 3, afi) + pip + b"\x0a" * ip + msg
    return HDR.pack(ts, mtype, subtype, len(body)) + body


def _enc_prefix(addr: int, plen: int, junk_host_bits: bool = False) -> bytes:
    nb = (plen + 7) // 8
    b = addr.to_bytes(4, "big")[:nb]
    if junk_host_bits and plen % 8:
        b = b[:-1] + bytes([b[-1] | ((1 << (8 - plen % 8)) - 1)])
    return bytes([plen]) + b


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
    n_updates = n_with = n_wd = n_junk = n_v6 = n_ap = 0
    hist: Counter = Counter()
    # hand-checked vectors: (prefix length, wire bytes after the length byte) -> stored value
    for plen, wire, want in ((0, b"", 0), (8, b"\x0a", 0x0A000000), (12, b"\xac\x10", 0xAC100000),
                             (24, b"\xc0\x00\x02", 0xC0000200), (32, b"\x08\x08\x08\x08", 0x08080808),
                             (17, b"\x81\x80\x80", 0x81808000), (23, b"\xdf\xff\xfe", 0xDFFFFE00)):
        recs.append(_mrt(slot, 17, 4, 1, _update(_attr(0x40, 1, b"\x00"), nlri=bytes([plen]) + wire)))
        expected.append(want)
        hist[plen] += 1
        n_updates += 1
        n_with += 1
    for i in range(6000):
        ts = slot + i // 10
        mtype = 17 if i % 3 else 16
        subtype = rnd.choice([1, 4, 4, 4])
        afi = rnd.choice([1, 1, 1, 2])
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
        if i % 53 == 5:  # KEEPALIVE: counted, skipped
            recs.append(_mrt(ts, mtype, subtype, afi, _bgp(4, b""), usec=i))
            continue
        n_updates += 1
        attrs = _attr(0x40, 1, b"\x00")                                   # ORIGIN
        attrs += _attr(0x50, 2, b"\x02\x02" + rnd.randbytes(8))           # AS_PATH, extended length
        attrs += _attr(0xC0, 8, rnd.randbytes(12))                        # COMMUNITIES (ignored)
        if i % 13 == 0:  # MP_REACH with an IPv6-looking NLRI, extended length (ignored)
            attrs += _attr(0x90, 14, b"\x00\x02\x01\x10" + rnd.randbytes(16) + b"\x00" + bytes([48]) + rnd.randbytes(6))
        if i % 17 == 0:  # MP_UNREACH (ignored)
            attrs += _attr(0x90, 15, b"\x00\x01\x01" + bytes([24, 9, 9, 9]))
        withdrawn = b""
        if i % 4 == 0:
            withdrawn = b"".join(_enc_prefix(rnd.getrandbits(32), rnd.choice([16, 24, 22])) for _ in range(rnd.randrange(1, 4)))
            n_wd += 1
        nlri = b""
        k = 0 if i % 9 == 0 else rnd.choice([1, 1, 2, 3, 8])
        if i % 500 == 7:
            k = 1500  # large record spanning decompressor chunks
        base = rnd.choice([0x0C000000, 0x2D000000, 0x67000000, 0xB9000000]) | (rnd.getrandbits(16) << 8)
        for j in range(k):
            plen = rnd.choice([24, 24, 24, 23, 22, 21, 20, 19, 16, 32, 25, 8, 0, 13, 31])
            addr = (base + (j << 8)) & 0xFFFFFFFF
            addr &= (0xFFFFFFFF << (32 - plen)) & 0xFFFFFFFF if plen else 0
            junk = (i + j) % 97 == 0 and plen % 8 != 0
            enc = _enc_prefix(addr, plen, junk)
            nlri += enc
            word = int.from_bytes((enc[1:] + b"\x00" * 4)[:4], "big")
            if junk:
                n_junk += 1
                if word == addr:
                    raise SystemExit("selftest FAILED: junk host bits not injected")
            expected.append(word)
            hist[plen] += 1
        if k:
            n_with += 1
            if afi == 2:
                n_v6 += k
        if not (withdrawn or k):
            withdrawn = b""
        recs.append(_mrt(ts, mtype, subtype, afi, _update(attrs, withdrawn, nlri), usec=i % 1_000_000))
        if i % 7 == 2:
            # ADD-PATH-encoded NLRI logged under plain subtype 4 (AS57695 in 20220115): 4-byte path id
            # before each prefix; small ids make some blocks look like classic 0.0.0.0/0 runs.
            n_updates += 1
            n_with += 1
            if i % 49 == 2:   # block that is ALSO a valid classic encoding: id 0, plen 0 -> five /0s
                ap = [(0, 0, 0)]
            else:
                ap = [(rnd.choice([1, 2, 3, 15, 0x97, 0x192E, 0x01000000]),
                       (base + (j << 8)) & (0xFFFFFFFF << 8) & 0xFFFFFFFF, rnd.choice([24, 22, 21, 23]))
                      for j in range(rnd.choice([1, 1, 2, 4]))]
            nl = b""
            for pid, addr, plen in ap:
                addr &= (0xFFFFFFFF << (32 - plen)) & 0xFFFFFFFF if plen else 0
                nl += struct.pack(">I", pid) + _enc_prefix(addr, plen)
                expected.append(addr)
                hist[plen] += 1
                n_ap += 1
            wd = struct.pack(">I", 5) + _enc_prefix(0x0B0C0000, 16) if i % 14 == 2 else b""
            if wd:
                n_wd += 1
            recs.append(_mrt(ts, 17, 4, 1, _update(attrs, wd, nl), usec=7, peer_as=57695, peer_ip=b"\xce\x7e\xec\xd6"))
    raw = b"".join(recs)
    exp_arr = array.array("I", expected)
    if sys.byteorder != "little":
        exp_arr.byteswap()
    exp_bytes = exp_arr.tobytes()
    if struct.unpack_from("<I", exp_bytes, 4)[0] != 0x0A000000 or exp_bytes[4:8] != b"\x00\x00\x00\x0a":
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
        want = {"updates": n_updates, "updates_with_nlri": n_with, "updates_with_withdrawn": n_wd,
                "nlri_prefixes": len(expected), "nonzero_host_bit_prefixes": n_junk, "nlri_on_ipv6_sessions": n_v6,
                "addpath_encoded_peers": 1, "addpath_encoded_prefixes": n_ap, "nlri_peers": 5,
                "prefix_length_hist": {str(k): hist[k] for k in sorted(hist)}}
        for k, v in want.items():
            if s1[k] != v:
                raise SystemExit(f"selftest FAILED: {k}={s1[k]} want {v}")
        if "13" not in s1["mrt_types"] or "4" not in s1["bgp_message_types"] or not any(k.endswith(".5") for k in s1["bgp4mp_subtypes"]) \
                or not any(k.endswith(".0") for k in s1["bgp4mp_subtypes"]):
            raise SystemExit(f"selftest FAILED: skip counters {s1['mrt_types']} {s1['bgp_message_types']} {s1['bgp4mp_subtypes']}")
        # rejections
        _selftest_expect_fail(bz2.compress(raw)[:-50], td, "trunc_bz2", "a truncated bz2 stream")
        _selftest_expect_fail(bz2.compress(raw[:-5]), td, "trunc_rec", "a truncated MRT record")
        bad = _mrt(slot, 17, 4, 1, _update(b"", nlri=bytes([33, 1, 2, 3, 4, 5])))
        _selftest_expect_fail(bz2.compress(raw + bad), td, "plen33", "an NLRI prefix length of 33")
        bad = _mrt(slot, 16, 1, 1, _update(b"", nlri=bytes([24, 1, 2])))
        _selftest_expect_fail(bz2.compress(bad + raw), td, "nlri_over", "an NLRI prefix overrunning the UPDATE")
        good = _update(_attr(0x40, 1, b"\x00"), nlri=bytes([24, 1, 2, 3]))
        over = bytearray(good)
        over[19 + 2: 19 + 4] = struct.pack(">H", 50)  # attribute length overruns the message
        _selftest_expect_fail(bz2.compress(raw + _mrt(slot, 17, 4, 1, bytes(over))), td, "attr_over", "path attributes overrunning the UPDATE")
        over = bytearray(good)
        over[19: 19 + 2] = struct.pack(">H", 40)  # withdrawn length overruns the message
        _selftest_expect_fail(bz2.compress(raw + _mrt(slot, 17, 4, 1, bytes(over))), td, "wd_over", "withdrawn routes overrunning the UPDATE")
        bad = _mrt(slot, 17, 4, 1, _update(b"", nlri=bytes([24, 1, 2, 3])))
        bad = bad[:-1]
        bad = bad[:8] + struct.pack(">I", struct.unpack_from(">I", bad, 8)[0] - 1) + bad[12:]
        _selftest_expect_fail(bz2.compress(raw + bad), td, "bgplen", "a BGP length disagreeing with the MRT length")
        bad = bytearray(_mrt(slot, 17, 4, 1, _update(b"")))
        bad[12 + 4 + 8 + 2: 12 + 4 + 8 + 4] = b"\x00\x07"  # AFI 7
        _selftest_expect_fail(bz2.compress(raw + bytes(bad)), td, "afi", "AFI 7")
        for st_ in (6, 7, 8, 9, 10, 11):
            bad = _mrt(slot, 17, st_, 1, _update(b"", nlri=b"\x00\x00\x00\x01" + bytes([24, 1, 2, 3])))
            _selftest_expect_fail(bz2.compress(raw + bad), td, f"sub{st_}", f"BGP4MP subtype {st_}")
        # a peer mixing a classic-only block and an ADD-PATH-only block: ambiguous -> fatal
        bad = _mrt(slot, 17, 4, 1, _update(b"", nlri=bytes([24, 1, 2, 3])), peer_as=64700, peer_ip=b"\x01\x02\x03\x04") \
            + _mrt(slot, 17, 4, 1, _update(b"", nlri=b"\x00\x00\x00\x01" + bytes([24, 1, 2, 3])), peer_as=64700, peer_ip=b"\x01\x02\x03\x04")
        _selftest_expect_fail(bz2.compress(raw + bad), td, "mixed_enc", "a peer mixing classic and ADD-PATH NLRI")
        # the ADD-PATH peer sending one block that fits neither encoding -> fatal
        bad = _mrt(slot, 17, 4, 1, _update(b"", nlri=b"\x00\x00\x00\x01" + bytes([40, 1, 2, 3, 4, 5])), peer_as=57695, peer_ip=b"\xce\x7e\xec\xd6")
        _selftest_expect_fail(bz2.compress(raw + bad), td, "ap_plen40", "an ADD-PATH prefix length of 40")
        bad = bytearray(_mrt(slot, 17, 4, 1, _update(b"", nlri=bytes([24, 1, 2, 3]))))
        bad[12 + 4 + 8 + 4 + 8] = 0xFE  # corrupt marker
        _selftest_expect_fail(bz2.compress(raw + bytes(bad)), td, "marker", "a corrupt BGP marker")
    print(
        f"selftest_ok values={len(expected)} updates={s1['updates']} with_nlri={s1['updates_with_nlri']} "
        f"peers={s1['nlri_peers']} addpath_peers={s1['addpath_encoded_peers']} addpath_prefixes={s1['addpath_encoded_prefixes']} "
        f"withdrawn={s1['updates_with_withdrawn']} hostbits={s1['nonzero_host_bit_prefixes']} v6sess={s1['nlri_on_ipv6_sessions']} "
        f"subtypes={s1['bgp4mp_subtypes']} mrt_types={s1['mrt_types']} bgp={s1['bgp_message_types']}"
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
