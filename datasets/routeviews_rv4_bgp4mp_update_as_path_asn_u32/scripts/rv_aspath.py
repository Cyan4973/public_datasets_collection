#!/usr/bin/env python3
"""RouteViews route-views4 MRT UPDATES -> AS_PATH autonomous-system numbers (uint32).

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
    decoded.
  * Single encoding regime: only subtypes 4 MESSAGE_AS4 and 7
    MESSAGE_AS4_LOCAL (4-byte peer/local AS, RFC 6793 4-octet AS_PATH) are
    emitted. The legacy 2-byte MESSAGE subtypes 1 and 6 and the ADDPATH
    variants 8-11 are framed (AS width 2 or 4 by subtype) and their BGP UPDATEs
    counted (skipped_message_updates, per subtype) but never emitted.
    STATE_CHANGE subtypes 0/5 and any other BGP4MP subtype are skipped and
    counted. Records of any other MRT type are skipped and counted; more than
    MAX_OTHER_FRACTION of a file's records is fatal. AFI 1 -> 4-byte peer/local
    IPs, AFI 2 -> 16-byte IPs, any other AFI is fatal.
  * BGP message: the 16 x 0xFF marker is required and the BGP length field
    must equal the bytes remaining in the MRT record (fatal otherwise).
    Non-UPDATE messages are counted and skipped.
  * UPDATE (RFC 4271 4.3): withdrawn-routes length + withdrawn routes, then the
    total path attribute length; attributes are walked as flags (1), type (1),
    length (2 bytes if the Extended Length flag 0x10 is set, else 1). Any
    length overrunning its enclosing block is fatal. Withdraw-only UPDATEs and
    MP_UNREACH-only UPDATEs carry no AS_PATH; they are counted
    (updates_without_as_path) and contribute nothing.
  * Only attribute type 2 AS_PATH is emitted. Its value is a sequence of
    segments (type u8, count u8, count x 4-byte ASN). The segments must tile
    the attribute exactly at 4 bytes per ASN (fatal otherwise: that would mean
    a 2-byte AS_PATH inside an AS4 record). Segment types 2 AS_SEQUENCE and
    1 AS_SET are emitted (all ASNs, stored order; AS_SET segments and their
    ASNs are counted). Segment types 3/4 AS_CONFED_SEQUENCE/SET are skipped
    and counted (confed_segments, confed_asns). Any other segment type is
    fatal. Zero-length AS_PATH attributes (empty_as_paths) and UPDATEs carrying
    more than one AS_PATH attribute (multi_as_path_updates) are counted; every
    AS_PATH attribute is emitted in order. AS4_PATH (17) and AS4_AGGREGATOR
    (18) are never emitted; their occurrences in AS4 records are counted
    (as4_path_attrs). ASN values equal to AS_TRANS 23456 are counted.
  * Output: the ASNs as little-endian uint32 in MRT record order, then
    attribute order, then segment and stored ASN order (origin AS last,
    prepending runs kept).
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

DATASET_ID = "routeviews_rv4_bgp4mp_update_as_path_asn_u32"
SERIES_ID = DATASET_ID
COLLECTOR_PREFIX = "https://archive.routeviews.org/route-views4/bgpdata/"
BGP4MP, BGP4MP_ET = 16, 17
MESSAGE_SUBTYPES = {1: 2, 4: 4, 6: 2, 7: 4, 8: 2, 9: 4, 10: 2, 11: 4}  # subtype -> AS number width
EMIT_SUBTYPES = (4, 7)
ATTR_AS_PATH = 2
ATTR_AS4_PATH = 17
AS_SET, AS_SEQUENCE, AS_CONFED_SEQUENCE, AS_CONFED_SET = 1, 2, 3, 4
AS_TRANS = 23456
MAX_OTHER_FRACTION = 0.01
MIN_VALUES = 1_000
MIN_DISTINCT = 100
MAX_MODAL_SHARE = 0.5
MIN_UPDATES_WITH_AS_PATH = 100
FIRST_YEAR, LAST_YEAR = 2018, 2026
READ_CHUNK = 1 << 20
MARKER = b"\xff" * 16

HDR = struct.Struct(">IHHI")
U16 = struct.Struct(">H")


class MrtError(Exception):
    pass


def slot_epoch(name: str) -> int:
    """updates.YYYYMMDD.HHMM.bz2 (or sample name updates_YYYYMMDD_HHMM.u32) -> epoch seconds."""
    base = os.path.basename(name).replace("_", ".")
    parts = base.split(".")
    return calendar.timegm(time.strptime(parts[1] + parts[2], "%Y%m%d%H%M"))


COUNTER_KEYS = (
    "updates", "updates_with_as_path", "updates_without_as_path", "empty_as_paths",
    "multi_as_path_updates", "sequence_segments", "set_segments", "set_asns",
    "confed_segments", "confed_asns", "as4_path_attrs", "as_trans_values",
)


def new_stats() -> dict:
    st = {
        "mrt_records": 0,
        "mrt_types": {},
        "bgp4mp_subtypes": {},
        "bgp_message_types": {},
        "skipped_message_updates": {},
        "decompressed_bytes": 0,
        "first_mrt_ts": None,
        "last_mrt_ts": None,
    }
    for k in COUNTER_KEYS:
        st[k] = 0
    return st


def _bump(d: dict, k) -> None:
    k = str(k)
    d[k] = d.get(k, 0) + 1


def _finish(st: dict, n: int) -> None:
    if st["mrt_records"] == 0:
        raise MrtError("no MRT records")
    other = sum(v for k, v in st["mrt_types"].items() if k not in ("16", "17"))
    if other > MAX_OTHER_FRACTION * st["mrt_records"]:
        raise MrtError(f"too many non-BGP4MP records: {st['mrt_types']}")
    if n < MIN_VALUES:
        raise MrtError(f"only {n} AS_PATH ASNs (< {MIN_VALUES})")
    st["value_count_decoded"] = n


# ---------------------------------------------------------------------------
# build decoder: bz2.open + struct
# ---------------------------------------------------------------------------

def _as_path_build(body: bytes, p: int, ln: int, st: dict, out: array.array) -> None:
    end = p + ln
    while p < end:
        if p + 2 > end:
            raise MrtError("truncated AS_PATH segment header")
        stype = body[p]
        cnt = body[p + 1]
        p += 2
        if p + 4 * cnt > end:
            raise MrtError("AS_PATH segment overruns attribute (not a 4-octet AS_PATH)")
        if stype == AS_SEQUENCE or stype == AS_SET:
            vals = struct.unpack_from(">%dI" % cnt, body, p)
            out.extend(vals)
            st["as_trans_values"] += vals.count(AS_TRANS)
            if stype == AS_SET:
                st["set_segments"] += 1
                st["set_asns"] += cnt
            else:
                st["sequence_segments"] += 1
        elif stype == AS_CONFED_SEQUENCE or stype == AS_CONFED_SET:
            st["confed_segments"] += 1
            st["confed_asns"] += cnt
        else:
            raise MrtError(f"AS_PATH segment type {stype} invalid")
        p += 4 * cnt


def _update_build(body: bytes, off: int, st: dict, out: array.array, emit: bool, subkey: str) -> None:
    """Walk the BGP message starting at body[off]; append AS_PATH ASNs to out if emit."""
    if len(body) < off + 19 or body[off:off + 16] != MARKER:
        raise MrtError("BGP message marker missing")
    (msglen,) = U16.unpack_from(body, off + 16)
    if msglen != len(body) - off:
        raise MrtError(f"BGP length {msglen} != remaining MRT bytes {len(body) - off}")
    mtype = body[off + 18]
    _bump(st["bgp_message_types"], mtype)
    if mtype != 2:
        return
    if not emit:
        _bump(st["skipped_message_updates"], subkey)
        return
    st["updates"] += 1
    end = off + msglen
    p = off + 19
    if p + 2 > end:
        raise MrtError("UPDATE truncated before withdrawn length")
    (wlen,) = U16.unpack_from(body, p)
    p += 2 + wlen
    if p + 2 > end:
        raise MrtError("withdrawn routes overrun UPDATE")
    (alen,) = U16.unpack_from(body, p)
    p += 2
    aend = p + alen
    if aend > end:
        raise MrtError("path attributes overrun UPDATE")
    npath = 0
    while p < aend:
        if p + 2 > aend:
            raise MrtError("truncated attribute header")
        flags = body[p]
        atype = body[p + 1]
        if flags & 0x10:
            if p + 4 > aend:
                raise MrtError("truncated extended attribute length")
            (ln,) = U16.unpack_from(body, p + 2)
            p += 4
        else:
            if p + 3 > aend:
                raise MrtError("truncated attribute length")
            ln = body[p + 2]
            p += 3
        if p + ln > aend:
            raise MrtError("attribute overruns path attributes")
        if atype == ATTR_AS_PATH:
            npath += 1
            if ln == 0:
                st["empty_as_paths"] += 1
            else:
                _as_path_build(body, p, ln, st, out)
        elif atype == ATTR_AS4_PATH:
            st["as4_path_attrs"] += 1
        p += ln
    if npath:
        st["updates_with_as_path"] += 1
        if npath > 1:
            st["multi_as_path_updates"] += 1
    else:
        st["updates_without_as_path"] += 1


def derive_build(path: str) -> tuple[bytes, dict]:
    st = new_stats()
    vals = array.array("I")
    if vals.itemsize != 4:
        raise MrtError("array('I') is not 4 bytes on this platform")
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
            subkey = f"{mtype}.{subtype}"
            _bump(st["bgp4mp_subtypes"], subkey)
            as_w = MESSAGE_SUBTYPES.get(subtype)
            if as_w is None:
                continue
            off = 4 if mtype == BGP4MP_ET else 0
            off += 2 * as_w + 2  # peer AS, local AS, interface index
            if len(body) < off + 2:
                raise MrtError("BGP4MP header truncated")
            (afi,) = U16.unpack_from(body, off)
            off += 2
            if afi == 1:
                off += 8
            elif afi == 2:
                off += 32
            else:
                raise MrtError(f"BGP4MP AFI {afi} not 1/2")
            _update_build(body, off, st, vals, subtype in EMIT_SUBTYPES, subkey)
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


def _verify_segments(rec: bytes, q: int, alen: int, st: dict, out: bytearray) -> int:
    stop = q + alen
    emitted = 0
    while q != stop:
        if stop - q < 2:
            raise MrtError("truncated AS_PATH segment header")
        kind = rec[q]
        cnt = rec[q + 1]
        q += 2
        nbytes = cnt << 2
        if q + nbytes > stop:
            raise MrtError("AS_PATH segment overruns attribute (not a 4-octet AS_PATH)")
        if kind in (1, 2):
            for k in range(q, q + nbytes, 4):
                asn = _be(rec, k, 4)
                if asn == 23456:
                    st["as_trans_values"] += 1
                out += asn.to_bytes(4, "little")
            emitted += cnt
            if kind == 1:
                st["set_segments"] += 1
                st["set_asns"] += cnt
            else:
                st["sequence_segments"] += 1
        elif kind in (3, 4):
            st["confed_segments"] += 1
            st["confed_asns"] += cnt
        else:
            raise MrtError(f"AS_PATH segment type {kind} invalid")
        q += nbytes
    return emitted


def _verify_record(rec: bytes, st: dict, out: bytearray) -> int:
    """Decode one complete MRT record (header included); return #ASNs emitted."""
    mtype = _be(rec, 4, 2)
    subtype = _be(rec, 6, 2)
    if mtype != 16 and mtype != 17:
        return 0
    label = f"{mtype}.{subtype}"
    _bump(st["bgp4mp_subtypes"], label)
    if subtype not in (1, 4, 6, 7, 8, 9, 10, 11):
        return 0
    w = 4 if subtype in (4, 7, 9, 11) else 2
    o = 12 + (4 if mtype == 17 else 0) + w + w + 2
    if o + 2 > len(rec):
        raise MrtError("BGP4MP header truncated")
    afi = _be(rec, o, 2)
    if afi not in (1, 2):
        raise MrtError(f"BGP4MP AFI {afi} not 1/2")
    o += 2 + (8 if afi == 1 else 32)
    if o + 19 > len(rec) or any(x != 0xFF for x in rec[o:o + 16]):
        raise MrtError("BGP message marker missing")
    blen = _be(rec, o + 16, 2)
    if o + blen != len(rec):
        raise MrtError(f"BGP length {blen} != remaining MRT bytes {len(rec) - o}")
    btype = rec[o + 18]
    _bump(st["bgp_message_types"], btype)
    if btype != 2:
        return 0
    if subtype != 4 and subtype != 7:
        _bump(st["skipped_message_updates"], label)
        return 0
    st["updates"] += 1
    stop = len(rec)
    q = o + 19
    if q + 2 > stop:
        raise MrtError("UPDATE truncated before withdrawn length")
    q += 2 + _be(rec, q, 2)
    if q + 2 > stop:
        raise MrtError("withdrawn routes overrun UPDATE")
    attr_end = q + 2 + _be(rec, q, 2)
    q += 2
    if attr_end > stop:
        raise MrtError("path attributes overrun UPDATE")
    emitted = 0
    seen = 0
    while q < attr_end:
        if attr_end - q < 2:
            raise MrtError("truncated attribute header")
        ext = rec[q] & 0x10
        code = rec[q + 1]
        hl = 4 if ext else 3
        if attr_end - q < hl:
            raise MrtError("truncated attribute length")
        alen = _be(rec, q + 2, 2) if ext else rec[q + 2]
        q += hl
        if q + alen > attr_end:
            raise MrtError("attribute overruns path attributes")
        if code == 2:
            seen += 1
            if alen == 0:
                st["empty_as_paths"] += 1
            else:
                emitted += _verify_segments(rec, q, alen, st, out)
        elif code == 17:
            st["as4_path_attrs"] += 1
        q += alen
    if seen:
        st["updates_with_as_path"] += 1
        if seen > 1:
            st["multi_as_path_updates"] += 1
    else:
        st["updates_without_as_path"] += 1
    return emitted


def derive_verify(path: str, chunk_size: int = READ_CHUNK) -> tuple[bytes, dict]:
    st = new_stats()
    out = bytearray()
    buf = bytearray()
    pos = 0
    n = 0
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
            n += _verify_record(rec, st, out)
    if len(buf) - pos:
        raise MrtError(f"{len(buf) - pos} trailing bytes after last MRT record (truncated record)")
    _finish(st, n)
    return bytes(out), st


# ---------------------------------------------------------------------------
# statistics on stored bytes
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
    gt16 = sum(cnt for v, cnt in c.items() if v > 0xFFFF)
    private32 = sum(cnt for v, cnt in c.items() if v >= 4200000000)
    rep = sum(1 for i in range(1, n) if a[i] == a[i - 1])
    return {
        "value_count": n,
        "min": min(a),
        "max": max(a),
        "distinct": len(c),
        "modal_value": modal_val,
        "modal_share": round(modal_cnt / n, 6),
        "share_gt_65535": round(gt16 / n, 6),
        "share_private_ge_4200000000": round(private32 / n, 6),
        "share_repeat_prev": round(rep / max(1, n - 1), 6),
        "top_asn": [[k, v] for k, v in c.most_common(5)],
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


def sample_name(res: dict) -> str:
    base = Path(res["local_path"]).name  # updates.20180101.0000.bz2
    if not (base.startswith("updates.") and base.endswith("01.0000.bz2")):
        raise SystemExit(f"unexpected resource file name {base}")
    return base[:-4].replace(".", "_") + ".u32"


INDEX_STAT_KEYS = (
    "mrt_records", "mrt_types", "bgp4mp_subtypes", "bgp_message_types", "skipped_message_updates",
) + COUNTER_KEYS


def _build_one(args: tuple) -> dict:
    src, sample_path, stats_path, expected_size = args
    sample_path = Path(sample_path)
    stats_path = Path(stats_path)
    if stats_path.is_file() and sample_path.is_file():
        prev = json.loads(stats_path.read_text())
        if prev.get("sample_size_bytes") == sample_path.stat().st_size and prev.get("source_size") == expected_size \
                and all(k in prev for k in INDEX_STAT_KEYS):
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
    # largest files first for better parallel packing
    order = sorted(range(len(jobs)), key=lambda i: -jobs[i][3])
    workers = max(1, min(len(jobs), int(a.jobs or os.cpu_count() or 1)))
    print(f"build samples={len(jobs)} workers={workers}", flush=True)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        res_sorted = list(ex.map(_build_one, [jobs[i] for i in order]))
    results = [None] * len(jobs)
    for i, st in zip(order, res_sorted):
        results[i] = st
    rows = []
    total = tot_vals = 0
    agg = Counter()
    for (src, spath, _, _), st in zip(jobs, results):
        rel = os.path.relpath(spath, data_root)
        print(
            f"sample {os.path.basename(spath)} values={st['value_count']} distinct={st['distinct']} "
            f"modal={st['modal_value']} modal_share={st['modal_share']} gt65535={st['share_gt_65535']} "
            f"private={st['share_private_ge_4200000000']} repeat_prev={st['share_repeat_prev']} "
            f"mrt_records={st['mrt_records']} subtypes={st['bgp4mp_subtypes']} "
            f"skipped_updates={st['skipped_message_updates']} updates={st['updates']} "
            f"with_path={st['updates_with_as_path']} without_path={st['updates_without_as_path']} "
            f"empty={st['empty_as_paths']} set_seg={st['set_segments']} set_asns={st['set_asns']} "
            f"confed={st['confed_segments']} as4_path={st['as4_path_attrs']} as_trans={st['as_trans_values']} "
            f"resumed={st.get('resumed', False)} seconds={st.get('seconds')}",
            flush=True,
        )
        total += st["sample_size_bytes"]
        tot_vals += st["value_count"]
        for k in COUNTER_KEYS:
            agg[k] += st[k]
        for k, v in st["skipped_message_updates"].items():
            agg["skipped_updates_" + k] += v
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
            "min": st["min"],
            "max": st["max"],
            "distinct": st["distinct"],
            "modal_share": st["modal_share"],
            "sha256": st["sha256"],
            "source_file": st["source"],
            "slot_start_epoch_s": slot_epoch(st["source"]),
        }
        for k in INDEX_STAT_KEYS:
            row[k] = st[k]
        rows.append(row)
    if total > 1_000_000_000:
        raise SystemExit(f"primary output {total} exceeds 1,000,000,000 bytes")
    tmp = index_path.with_suffix(".part")
    tmp.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    os.replace(tmp, index_path)
    print("aggregate_counters " + " ".join(f"{k}={v}" for k, v in sorted(agg.items())))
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
    return [f"{y}{m:02d}01" for y in range(FIRST_YEAR, LAST_YEAR + 1) for m in range(1, 13)]


def cmd_verify(a: argparse.Namespace) -> None:
    data_root = Path(a.data_root)
    manifest = load_manifest(Path(a.manifest))
    resources = update_resources(manifest)
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        raise SystemExit("manifest must declare exactly one primary series")
    series = series[0]

    # schedule: every monthly 1st 00:00 slot 2018-01..2026-12 is either a resource or a declared skip
    sched = manifest["schedule"]
    have = {Path(r["local_path"]).name.split(".")[1] for r in resources}
    skipped = set(sched["skipped_slots"])
    if have & skipped or have | skipped != set(expected_slots()) or len(resources) != len(have):
        raise SystemExit(f"schedule mismatch: missing={set(expected_slots()) - have - skipped} overlap={have & skipped}")
    for r in resources:
        if not r["url"].startswith(COLLECTOR_PREFIX) or "/UPDATES/updates." not in r["url"]:
            raise SystemExit(f"resource {r['id']} is not a route-views4 UPDATES file")
        if not r["url"].endswith("01.0000.bz2"):
            raise SystemExit(f"resource {r['id']} is not a 1st-of-month 00:00 slot")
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
        jobs.append((str(src), str(spath), int(r["size_bytes"])))
    order = sorted(range(len(jobs)), key=lambda i: -jobs[i][2])
    workers = max(1, min(len(jobs), int(a.jobs or os.cpu_count() or 1)))
    print(f"verify samples={len(jobs)} workers={workers} (independent re-derivation)", flush=True)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        res_sorted = list(ex.map(_verify_one, [jobs[i][:2] for i in order]))
    results = [None] * len(jobs)
    for i, res in zip(order, res_sorted):
        results[i] = res
    total = tot_vals = 0
    for (src, spath, _), res in sorted(zip(jobs, results), key=lambda t: t[0][1]):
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
        if row["sha256"] != res["sha256"] or row["min"] != res["min"] or row["max"] != res["max"]:
            raise SystemExit(f"{name}: index sha256/min/max mismatch with stored bytes")
        if row["distinct"] != res["distinct"] or row["modal_share"] != res["modal_share"]:
            raise SystemExit(f"{name}: index distinct/modal_share mismatch with stored bytes")
        for k in INDEX_STAT_KEYS:
            if row[k] != res["decoder_stats"][k]:
                raise SystemExit(f"{name}: index {k}={row[k]} differs from independent re-derivation {res['decoder_stats'][k]}")
        # non-degeneracy
        if res["value_count"] < MIN_VALUES:
            raise SystemExit(f"{name}: only {res['value_count']} values")
        if res["min"] == res["max"] or res["distinct"] < MIN_DISTINCT:
            raise SystemExit(f"{name}: degenerate (distinct={res['distinct']})")
        if res["modal_share"] > MAX_MODAL_SHARE:
            raise SystemExit(f"{name}: one value fills {res['modal_share']:.1%} of the sample")
        if row["updates_with_as_path"] < MIN_UPDATES_WITH_AS_PATH:
            raise SystemExit(f"{name}: fewer than {MIN_UPDATES_WITH_AS_PATH} UPDATEs carry an AS_PATH")
        if res["share_gt_65535"] <= 0:
            raise SystemExit(f"{name}: no 4-byte-only ASNs (> 65535): not a 4-octet AS_PATH stream?")
        total += res["len"]
        tot_vals += res["value_count"]
        print(
            f"ok {name} values={res['value_count']} distinct={res['distinct']} modal={res['modal_value']} "
            f"modal_share={res['modal_share']} gt65535={res['share_gt_65535']} "
            f"private={res['share_private_ge_4200000000']} repeat_prev={res['share_repeat_prev']} "
            f"top_asn={res['top_asn']} updates={row['updates']} with_path={row['updates_with_as_path']} "
            f"subtypes={row['bgp4mp_subtypes']} skipped_updates={row['skipped_message_updates']}",
            flush=True,
        )
    hashes = [r["sha256"] for r in rows]
    if len(set(hashes)) != len(hashes):
        raise SystemExit("duplicate sample payloads")
    if series["sample_count"] != len(rows):
        raise SystemExit(f"manifest sample_count {series['sample_count']} != {len(rows)}")
    if series["total_size_bytes"] != total:
        raise SystemExit(f"manifest total_size_bytes {series['total_size_bytes']} != {total}")
    if total > 1_000_000_000:
        raise SystemExit("primary output exceeds 1 GB cap")
    print(f"verify_ok samples={len(rows)} values={tot_vals} total_bytes={total}")


def cmd_check(a: argparse.Namespace) -> None:
    """download.sh semantic check: bzip2 magic, then a full decode (framing, BGP
    lengths, 4-octet AS_PATH segment tiling, no truncation) with the build decoder."""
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
        f"subtypes={st['bgp4mp_subtypes']} updates={st['updates']} with_path={st['updates_with_as_path']} "
        f"skipped_updates={st['skipped_message_updates']} values={len(data) // 4} "
        f"first_ts={st['first_mrt_ts']} last_ts={st['last_mrt_ts']}"
    )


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


def _mrt(ts: int, mtype: int, subtype: int, afi: int, msg: bytes, usec: int = 0) -> bytes:
    w = MESSAGE_SUBTYPES[subtype]
    ip = 4 if afi == 1 else 16
    body = (struct.pack(">I", usec) if mtype == 17 else b"")
    body += (b"\x00\x01" if w == 2 else b"\x00\x00\xfd\xe9") * 2 + struct.pack(">HH", 3, afi) + b"\x0a" * (2 * ip) + msg
    return HDR.pack(ts, mtype, subtype, len(body)) + body


def _seg4(stype: int, asns: list[int]) -> bytes:
    return struct.pack(">BB%dI" % len(asns), stype, len(asns), *asns)


def _seg2(stype: int, asns: list[int]) -> bytes:
    return struct.pack(">BB%dH" % len(asns), stype, len(asns), *asns)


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

    rnd = random.Random(20261229)
    slot = calendar.timegm(time.strptime("202401010000", "%Y%m%d%H%M"))
    pool = [3356, 1299, 174, 6939, 2914, 23456, 63956, 38726, 199524, 401307, 4200000123, 4294967294, 65535, 65536]
    expected: list[int] = []
    recs: list[bytes] = []
    want = Counter()
    skipped_upd = Counter()
    for i in range(6000):
        ts = slot + i // 10
        mtype = 17 if i % 3 else 16
        subtype = rnd.choice([1, 4, 4, 4, 6, 7, 9])
        afi = rnd.choice([1, 1, 2])
        if i % 101 == 3:  # STATE_CHANGE_AS4: skipped
            body = (struct.pack(">I", 5) if mtype == 17 else b"") + b"\x00" * 8 + struct.pack(">HH", 0, 1) + b"\x02" * 8 + struct.pack(">HH", 1, 6)
            recs.append(HDR.pack(ts, mtype, 5, len(body)) + body)
            continue
        if i % 700 == 4:  # TABLE_DUMP_V2-like foreign record: skipped, counted
            recs.append(HDR.pack(ts, 13, 2, 20) + b"\x00" * 20)
            continue
        if i % 53 == 5:  # KEEPALIVE: counted, skipped
            recs.append(_mrt(ts, mtype, subtype, afi, _bgp(4, b""), usec=i))
            continue
        emit = subtype in EMIT_SUBTYPES
        attrs = _attr(0x40, 1, b"\x00")                                   # ORIGIN
        words: list[int] = []
        npath = 0
        kind = i % 9
        if subtype in (1, 6):  # legacy 2-byte AS_PATH (+ AS4_PATH): never emitted
            attrs += _attr(0x40, 2, _seg2(2, [3356, 23456, 1299]))
            attrs += _attr(0xC0, 17, _seg4(2, [3356, 401307, 1299]))
            npath = 1
        elif kind in (0, 1, 2, 3):
            seq = [rnd.choice(pool) for _ in range(rnd.randrange(1, 8))]
            if kind == 1:
                seq += [seq[-1]] * 4                                       # prepending run
            attrs += _attr(0x40, 2, _seg4(2, seq))
            words = seq
            npath = 1
        elif kind == 4:  # AS_SEQUENCE + AS_SET, extended length flag
            seq = [rnd.choice(pool) for _ in range(3)]
            st_ = [rnd.choice(pool) for _ in range(2)]
            attrs += _attr(0x50, 2, _seg4(2, seq) + _seg4(1, st_))
            words = seq + st_
            npath = 1
            if emit:
                want["set_segments"] += 1
                want["set_asns"] += 2
                want["sequence_segments"] += 1
        elif kind == 5:  # confed segments skipped, sequence kept
            seq = [rnd.choice(pool) for _ in range(2)]
            attrs += _attr(0x40, 2, _seg4(3, [64512, 64513]) + _seg4(2, seq) + _seg4(4, [64514]))
            words = seq
            npath = 1
            if emit:
                want["confed_segments"] += 2
                want["confed_asns"] += 3
                want["sequence_segments"] += 1
        elif kind == 6:  # long path (> 255 bytes) -> extended length, two segments
            seq = [rnd.choice(pool) for _ in range(255)]
            seq2 = [rnd.choice(pool) for _ in range(10)]
            attrs += _attr(0x50, 2, _seg4(2, seq) + _seg4(2, seq2))
            words = seq + seq2
            npath = 1
            if emit:
                want["sequence_segments"] += 2
        elif kind == 7 and i % 2:  # empty AS_PATH + second AS_PATH attr; AS4_PATH present (counted, not emitted)
            attrs += _attr(0x40, 2, b"")
            seq = [rnd.choice(pool)]
            attrs += _attr(0x40, 2, _seg4(2, seq))
            attrs += _attr(0xC0, 17, _seg4(2, [999999]))
            words = seq
            npath = 2
            if emit:
                want["empty_as_paths"] += 1
                want["multi_as_path_updates"] += 1
                want["as4_path_attrs"] += 1
                want["sequence_segments"] += 1
        # kind 7 even / kind 8: withdraw-only or MP_UNREACH-only UPDATE without AS_PATH
        if emit and kind in (0, 1, 2, 3):
            want["sequence_segments"] += 1
        attrs += _attr(0xC0, 8, rnd.randbytes(8))                         # COMMUNITIES (ignored)
        if i % 13 == 0:
            attrs += _attr(0x90, 14, rnd.randbytes(300))                  # MP_REACH, extended length (ignored)
        if kind == 8:
            attrs = _attr(0x90, 15, rnd.randbytes(20))                    # MP_UNREACH only
        withdrawn = bytes([24, 10, 0, rnd.randrange(256)]) if i % 4 == 0 else b""
        nlri = bytes([16, 10, rnd.randrange(256)]) * rnd.randrange(3)
        if i % 500 == 7:
            nlri += bytes([24, 1, 2, 3]) * 1000  # large record spanning decompressor chunks
        if kind == 7 and not i % 2:
            attrs, nlri, withdrawn = b"", b"", bytes([24, 10, 1, 2])     # withdraw-only
        recs.append(_mrt(ts, mtype, subtype, afi, _update(attrs, withdrawn, nlri), usec=i % 1_000_000))
        if not emit:
            skipped_upd[f"{mtype}.{subtype}"] += 1
            continue
        want["updates"] += 1
        if npath:
            want["updates_with_as_path"] += 1
        else:
            want["updates_without_as_path"] += 1
        want["as_trans_values"] += words.count(AS_TRANS)
        expected.extend(words)
    raw = b"".join(recs)
    exp_bytes = array.array("I", expected)
    if sys.byteorder != "little":
        exp_bytes.byteswap()
    exp_bytes = exp_bytes.tobytes()
    if struct.unpack_from("<I", exp_bytes, 0)[0] != expected[0]:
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
        for k in COUNTER_KEYS:
            if s1[k] != want[k]:
                raise SystemExit(f"selftest FAILED: {k}={s1[k]} want {want[k]}")
        if s1["skipped_message_updates"] != {k: v for k, v in skipped_upd.items()}:
            raise SystemExit(f"selftest FAILED: skipped_message_updates {s1['skipped_message_updates']} want {dict(skipped_upd)}")
        if "13" not in s1["mrt_types"] or "4" not in s1["bgp_message_types"] or not any(k.endswith(".5") for k in s1["bgp4mp_subtypes"]):
            raise SystemExit(f"selftest FAILED: skip counters {s1['mrt_types']} {s1['bgp_message_types']}")
        if 999999 in expected or max(expected) != 4294967294:
            raise SystemExit("selftest FAILED: expected-value construction")
        # rejections
        _selftest_expect_fail(bz2.compress(raw)[:-50], td, "trunc_bz2", "a truncated bz2 stream")
        _selftest_expect_fail(bz2.compress(raw[:-5]), td, "trunc_rec", "a truncated MRT record")
        bad = _mrt(slot, 17, 4, 1, _update(_attr(0x40, 2, _seg2(2, [3356, 1299, 174]))))
        _selftest_expect_fail(bz2.compress(raw + bad), td, "as2path", "a 2-octet AS_PATH inside a MESSAGE_AS4 record")
        bad = _mrt(slot, 16, 7, 2, _update(_attr(0x40, 2, _seg4(2, [3356]) + b"\x02")))
        _selftest_expect_fail(bz2.compress(bad + raw), td, "segtrunc", "a truncated AS_PATH segment header")
        bad = _mrt(slot, 17, 4, 1, _update(_attr(0x40, 2, _seg4(5, [3356]))))
        _selftest_expect_fail(bz2.compress(raw + bad), td, "segtype", "AS_PATH segment type 5")
        over = _attr(0x40, 2, _seg4(2, [1]))
        over = over[:2] + bytes([12]) + over[3:]  # declared length 12 > available 6
        bad = _mrt(slot, 17, 4, 1, _update(over))
        _selftest_expect_fail(bz2.compress(raw + bad), td, "overrun", "an attribute overrunning the path attributes")
        bad = _mrt(slot, 17, 4, 1, _update(_attr(0x40, 2, _seg4(2, [7]))))
        bad = bad[:-1]
        bad = bad[:8] + struct.pack(">I", struct.unpack_from(">I", bad, 8)[0] - 1) + bad[12:]
        _selftest_expect_fail(bz2.compress(raw + bad), td, "bgplen", "a BGP length disagreeing with the MRT length")
        bad = bytearray(_mrt(slot, 17, 4, 1, _update(b"")))
        bad[12 + 4 + 8 + 2: 12 + 4 + 8 + 4] = b"\x00\x07"  # AFI 7
        _selftest_expect_fail(bz2.compress(raw + bytes(bad)), td, "afi", "AFI 7")
    print(
        f"selftest_ok values={len(expected)} updates={s1['updates']} with_path={s1['updates_with_as_path']} "
        f"without_path={s1['updates_without_as_path']} set_asns={s1['set_asns']} confed={s1['confed_segments']} "
        f"skipped_updates={s1['skipped_message_updates']} subtypes={s1['bgp4mp_subtypes']} "
        f"mrt_types={s1['mrt_types']} bgp={s1['bgp_message_types']}"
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
    sub.add_parser("selftest")
    a = ap.parse_args()
    {"build": cmd_build, "verify": cmd_verify, "check": cmd_check, "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    main()
