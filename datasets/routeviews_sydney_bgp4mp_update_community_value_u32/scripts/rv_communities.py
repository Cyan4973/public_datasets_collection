#!/usr/bin/env python3
"""RouteViews route-views.sydney MRT UPDATES -> RFC 1997 COMMUNITIES words (uint32).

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
    decoded. MESSAGE-family subtypes 1 MESSAGE, 4 MESSAGE_AS4, 6 MESSAGE_LOCAL,
    7 MESSAGE_AS4_LOCAL and the ADDPATH variants 8-11 (RFC 8050) carry a BGP
    message; the peer/local AS fields are 2 bytes (1, 6, 8, 10) or 4 bytes
    (4, 7, 9, 11); AFI 1 -> 4-byte peer/local IPs, AFI 2 -> 16-byte IPs, any
    other AFI is fatal. STATE_CHANGE subtypes 0/5 and any other BGP4MP subtype
    are skipped and counted. Records of any other MRT type are skipped and
    counted; more than MAX_OTHER_FRACTION of a file's records is fatal.
  * BGP message: the 16 x 0xFF marker is required and the BGP length field
    must equal the bytes remaining in the MRT record (fatal otherwise).
    Non-UPDATE messages (OPEN, NOTIFICATION, KEEPALIVE, ROUTE-REFRESH) are
    counted and skipped.
  * UPDATE (RFC 4271 4.3): withdrawn-routes length + withdrawn routes, then the
    total path attribute length; attributes are walked as flags (1), type (1),
    length (2 bytes if the Extended Length flag 0x10 is set, else 1). Any
    length overrunning its enclosing block is fatal.
  * Only attribute type 8 COMMUNITIES (RFC 1997) is emitted: its value is a
    sequence of big-endian 32-bit words, written as little-endian uint32 in
    MRT record order and then stored order. A type-8 length that is not a
    multiple of 4 is fatal. LARGE_COMMUNITY (32), EXTENDED COMMUNITIES (16),
    AS_PATH, MED and every other attribute are ignored. Zero-length type-8
    attributes and UPDATEs carrying more than one type-8 attribute are counted
    (all words of every type-8 attribute are emitted, in order).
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

DATASET_ID = "routeviews_sydney_bgp4mp_update_community_value_u32"
SERIES_ID = DATASET_ID
COLLECTOR_PREFIX = "https://archive.routeviews.org/route-views.sydney/bgpdata/"
BGP4MP, BGP4MP_ET = 16, 17
MESSAGE_SUBTYPES = {1: 2, 4: 4, 6: 2, 7: 4, 8: 2, 9: 4, 10: 2, 11: 4}  # subtype -> AS number width
ATTR_COMMUNITIES = 8
MAX_OTHER_FRACTION = 0.01
MIN_VALUES = 1_000
MIN_DISTINCT = 100
MAX_MODAL_SHARE = 0.5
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


def new_stats() -> dict:
    return {
        "mrt_records": 0,
        "mrt_types": {},
        "bgp4mp_subtypes": {},
        "bgp_message_types": {},
        "updates": 0,
        "updates_with_communities": 0,
        "community_attributes": 0,
        "empty_community_attributes": 0,
        "multi_community_updates": 0,
        "decompressed_bytes": 0,
        "first_mrt_ts": None,
        "last_mrt_ts": None,
    }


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
        raise MrtError(f"only {n} community values (< {MIN_VALUES})")
    st["value_count_decoded"] = n


# ---------------------------------------------------------------------------
# build decoder: bz2.open + struct
# ---------------------------------------------------------------------------

def _update_communities_build(body: bytes, off: int, st: dict, out: array.array) -> None:
    """Walk the BGP message starting at body[off]; append COMMUNITIES words to out."""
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
    p += 2 + wlen
    if p + 2 > end:
        raise MrtError("withdrawn routes overrun UPDATE")
    (alen,) = U16.unpack_from(body, p)
    p += 2
    aend = p + alen
    if aend > end:
        raise MrtError("path attributes overrun UPDATE")
    ncomm = 0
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
        if atype == ATTR_COMMUNITIES:
            if ln % 4:
                raise MrtError(f"COMMUNITIES length {ln} not a multiple of 4")
            ncomm += 1
            if ln == 0:
                st["empty_community_attributes"] += 1
            else:
                out.extend(struct.unpack_from(">%dI" % (ln // 4), body, p))
        p += ln
    if ncomm:
        st["updates_with_communities"] += 1
        st["community_attributes"] += ncomm
        if ncomm > 1:
            st["multi_community_updates"] += 1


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
            _bump(st["bgp4mp_subtypes"], f"{mtype}.{subtype}")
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
            _update_communities_build(body, off, st, vals)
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


def _verify_record(rec: bytes, st: dict, out: bytearray) -> int:
    """Decode one complete MRT record (header included); return #words emitted."""
    mtype = _be(rec, 4, 2)
    subtype = _be(rec, 6, 2)
    if mtype != 16 and mtype != 17:
        return 0
    _bump(st["bgp4mp_subtypes"], f"{mtype}.{subtype}")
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
        if code == 8:
            if alen & 3:
                raise MrtError(f"COMMUNITIES length {alen} not a multiple of 4")
            seen += 1
            if alen == 0:
                st["empty_community_attributes"] += 1
            for k in range(q, q + alen, 4):
                out += _be(rec, k, 4).to_bytes(4, "little")
            emitted += alen >> 2
        q += alen
    if seen:
        st["updates_with_communities"] += 1
        st["community_attributes"] += seen
        if seen > 1:
            st["multi_community_updates"] += 1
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
    asns = Counter(v >> 16 for v in a)
    return {
        "value_count": n,
        "min": min(a),
        "max": max(a),
        "distinct": len(c),
        "modal_value": modal_val,
        "modal_share": round(modal_cnt / n, 6),
        "distinct_high16_asn": len(asns),
        "share_ge_2p31": round(sum(1 for v in a if v >= 0x80000000) / n, 6),
        "top_asn": [[k, v] for k, v in asns.most_common(5)],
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
    "updates_with_communities", "community_attributes", "empty_community_attributes",
    "multi_community_updates",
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
            f"modal_share={st['modal_share']} asns={st['distinct_high16_asn']} ge2^31={st['share_ge_2p31']} "
            f"mrt_records={st['mrt_records']} mrt_types={st['mrt_types']} subtypes={st['bgp4mp_subtypes']} "
            f"bgp_msg_types={st['bgp_message_types']} updates={st['updates']} with_comm={st['updates_with_communities']} "
            f"empty_comm={st['empty_community_attributes']} multi_comm={st['multi_community_updates']} "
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
            raise SystemExit(f"resource {r['id']} is not a route-views.sydney UPDATES file")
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
        jobs.append((str(src), str(spath)))
    workers = max(1, min(len(jobs), int(a.jobs or os.cpu_count() or 1)))
    print(f"verify samples={len(jobs)} workers={workers} (independent re-derivation)", flush=True)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        results = list(ex.map(_verify_one, jobs))
    total = tot_vals = 0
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
        if row["updates_with_communities"] < 100:
            raise SystemExit(f"{name}: fewer than 100 UPDATEs carry COMMUNITIES")
        total += res["len"]
        tot_vals += res["value_count"]
        print(
            f"ok {name} values={res['value_count']} distinct={res['distinct']} modal=0x{res['modal_value']:08x} "
            f"modal_share={res['modal_share']} asns={res['distinct_high16_asn']} ge2^31={res['share_ge_2p31']} "
            f"top_asn={res['top_asn']} updates={row['updates']} with_comm={row['updates_with_communities']} "
            f"subtypes={row['bgp4mp_subtypes']}",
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
    lengths, COMMUNITIES length multiple of 4, no truncation) with the build decoder."""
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
        f"updates={st['updates']} with_comm={st['updates_with_communities']} values={len(data) // 4} "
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
    n_updates = n_with = n_attr = n_empty = n_multi = 0
    for i in range(6000):
        ts = slot + i // 10
        mtype = 17 if i % 3 else 16
        subtype = rnd.choice([1, 4, 4, 6, 7, 9])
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
        n_updates += 1
        attrs = _attr(0x40, 1, b"\x00")                                   # ORIGIN
        attrs += _attr(0x50, 2, b"\x02\x02" + rnd.randbytes(8))           # AS_PATH, extended length
        attrs += _attr(0x80, 4, rnd.randbytes(4))                         # MED (ignored)
        words: list[int] = []
        ncomm = 0
        kind = i % 7
        if kind in (0, 1, 2):
            k = rnd.choice([1, 2, 5, 9])
            words = sorted(rnd.choice([(3356 << 16) | rnd.randrange(65536), (4826 << 16) | 500, 0xFFFFFF01, rnd.getrandbits(32)]) for _ in range(k))
            attrs += _attr(0xC0, 8, struct.pack(">%dI" % k, *words))
            ncomm = 1
        elif kind == 3:  # long list -> extended length flag
            k = 80
            words = [rnd.getrandbits(32) for _ in range(k)]
            attrs += _attr(0xD0, 8, struct.pack(">%dI" % k, *words))
            ncomm = 1
        elif kind == 4:  # extended-length flag on a short list
            words = [(7575 << 16) | 1000, (7575 << 16) | 1001]
            attrs += _attr(0xD0, 8, struct.pack(">2I", *words))
            ncomm = 1
        elif kind == 5 and i % 2:  # empty COMMUNITIES + a second non-empty one (duplicate attribute)
            attrs += _attr(0xC0, 8, b"")
            words = [0xFFFF0000 | 0xFF02]
            attrs += _attr(0xC0, 8, struct.pack(">I", words[0]))
            ncomm = 2
            n_empty += 1
        attrs += _attr(0xC0, 16, rnd.randbytes(16))                       # EXTENDED COMMUNITIES (ignored)
        attrs += _attr(0xC0, 32, rnd.randbytes(24))                       # LARGE_COMMUNITY (ignored)
        if i % 13 == 0:
            attrs += _attr(0x90, 14, rnd.randbytes(300))                  # MP_REACH, extended length (ignored)
        withdrawn = bytes([24, 10, 0, rnd.randrange(256)]) if i % 4 == 0 else b""
        nlri = bytes([16, 10, rnd.randrange(256)]) * rnd.randrange(3)
        if i % 500 == 7:
            nlri += bytes([24, 1, 2, 3]) * 1000  # large record spanning decompressor chunks
        recs.append(_mrt(ts, mtype, subtype, afi, _update(attrs, withdrawn, nlri), usec=i % 1_000_000))
        expected.extend(words)
        if ncomm:
            n_with += 1
            n_attr += ncomm
            n_multi += ncomm > 1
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
        want = {"updates": n_updates, "updates_with_communities": n_with, "community_attributes": n_attr,
                "empty_community_attributes": n_empty, "multi_community_updates": n_multi}
        for k, v in want.items():
            if s1[k] != v:
                raise SystemExit(f"selftest FAILED: {k}={s1[k]} want {v}")
        if "13" not in s1["mrt_types"] or "4" not in s1["bgp_message_types"] or not any(k.endswith(".5") for k in s1["bgp4mp_subtypes"]):
            raise SystemExit(f"selftest FAILED: skip counters {s1['mrt_types']} {s1['bgp_message_types']}")
        # rejections
        _selftest_expect_fail(bz2.compress(raw)[:-50], td, "trunc_bz2", "a truncated bz2 stream")
        _selftest_expect_fail(bz2.compress(raw[:-5]), td, "trunc_rec", "a truncated MRT record")
        bad = _mrt(slot, 17, 4, 1, _update(_attr(0xC0, 8, b"\x00\x01\x02\x03\x04\x05")))
        _selftest_expect_fail(bz2.compress(raw + bad), td, "len6", "a COMMUNITIES length of 6")
        bad = _mrt(slot, 16, 1, 2, _update(_attr(0xC0, 8, b"\x00\x01\x02")))
        _selftest_expect_fail(bz2.compress(bad + raw), td, "len3", "a COMMUNITIES length of 3")
        over = _attr(0xC0, 8, b"\x00\x01\x02\x03")
        over = over[:2] + bytes([8]) + over[3:]  # declared length 8 > available 4
        bad = _mrt(slot, 17, 4, 1, _update(over))
        _selftest_expect_fail(bz2.compress(raw + bad), td, "overrun", "an attribute overrunning the path attributes")
        bad = _mrt(slot, 17, 4, 1, _update(_attr(0xC0, 8, b"\x00" * 4)))
        bad = bad[:-1]
        bad = bad[:8] + struct.pack(">I", struct.unpack_from(">I", bad, 8)[0] - 1) + bad[12:]
        _selftest_expect_fail(bz2.compress(raw + bad), td, "bgplen", "a BGP length disagreeing with the MRT length")
        bad = bytearray(_mrt(slot, 17, 4, 1, _update(b"")))
        bad[12 + 4 + 8 + 2: 12 + 4 + 8 + 4] = b"\x00\x07"  # AFI 7
        _selftest_expect_fail(bz2.compress(raw + bytes(bad)), td, "afi", "AFI 7")
    print(
        f"selftest_ok values={len(expected)} updates={s1['updates']} with_comm={s1['updates_with_communities']} "
        f"empty={s1['empty_community_attributes']} multi={s1['multi_community_updates']} subtypes={s1['bgp4mp_subtypes']} "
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
