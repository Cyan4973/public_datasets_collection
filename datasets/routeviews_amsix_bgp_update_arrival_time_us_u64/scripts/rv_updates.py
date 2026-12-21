#!/usr/bin/env python3
"""RouteViews route-views.amsix MRT UPDATES -> per-message receive time (uint64 us).

Pure standard library. Two independently written decoders live here:

* ``derive_build``  - bz2.open() stream + struct.unpack_from parsing (build.sh)
* ``derive_verify`` - chunked bz2.BZ2Decompressor (multi-stream aware) +
  int.from_bytes parsing over a sliding bytearray, so MRT records that span
  decompressor-chunk boundaries are reassembled explicitly (verify.sh)

Both apply the same POLICY and must produce byte-identical output; verify
re-derives every sample and compares bytes and SHA-256.

POLICY (identical for every file)
  * Every MRT type 17 (BGP4MP_ET, RFC 6396 section 3) record is kept, whatever
    its subtype (MESSAGE / MESSAGE_AS4 / *_LOCAL / *_ADDPATH and
    STATE_CHANGE / STATE_CHANGE_AS4): all are events the collector stamped
    with the same clock. For ET records the MRT header length INCLUDES the
    4-byte microsecond field that opens the body.
  * Value = header timestamp_s * 1_000_000 + body[0:4] (big-endian usec),
    stored as little-endian uint64, in native file order. Nothing is sorted,
    deduplicated or filtered.
  * usec >= 1_000_000, a body shorter than 4 bytes, a truncated record or a
    truncated bz2 stream are fatal.
  * For MESSAGE-family subtypes (1, 4, 6, 7, 8, 9, 10, 11) the BGP4MP header
    (peer AS, local AS, ifindex, AFI, peer IP, local IP) is walked and the BGP
    message marker (16 x 0xFF) and BGP message type are checked; a bad marker
    or AFI is fatal. BGP message types are counted (informational).
  * Records of any other MRT type (e.g. 16 BGP4MP without microseconds, whose
    seconds-only stamps would be a different tick lattice) are skipped and
    counted, never widened; more than MAX_OTHER_FRACTION of the records is
    fatal.
  * Ties (zero deltas) and negative deltas are counted and reported, never
    corrected; more than MAX_NEGATIVE_DELTAS negative deltas in a file is fatal.
  * Every value must lie in the slot window [slot - WINDOW_SLACK_S,
    slot + 900 + WINDOW_SLACK_S] seconds (slot = file's 12:00 UTC); otherwise
    fatal.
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
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

DATASET_ID = "routeviews_amsix_bgp_update_arrival_time_us_u64"
SERIES_ID = DATASET_ID
MRT_BGP4MP_ET = 17
MESSAGE_SUBTYPES = {1: 2, 4: 4, 6: 2, 7: 4, 8: 2, 9: 4, 10: 2, 11: 4}  # subtype -> AS number width
STATE_SUBTYPES = {0, 5}
MAX_OTHER_FRACTION = 0.01
MAX_NEGATIVE_DELTAS = 10
WINDOW_SLACK_S = 120
SLOT_LEN_S = 900
READ_CHUNK = 1 << 20
MIN_VALUES = 10_000
MARKER = b"\xff" * 16

HDR = struct.Struct(">IHHI")
U16 = struct.Struct(">H")
U32 = struct.Struct(">I")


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
        "et_records": 0,
        "et_subtypes": {},
        "bgp_message_types": {},
        "other_mrt_types": {},
        "decompressed_bytes": 0,
        "ties": 0,
        "negative_deltas": 0,
        "min_negative_delta_us": 0,
        "first_value": None,
        "last_value": None,
    }


def _bump(d: dict, k) -> None:
    k = str(k)
    d[k] = d.get(k, 0) + 1


def _finish(st: dict, vals: array.array, slot: int) -> None:
    n = len(vals)
    if n < MIN_VALUES:
        raise MrtError(f"only {n} BGP4MP_ET records (< {MIN_VALUES})")
    other = sum(st["other_mrt_types"].values())
    if other > MAX_OTHER_FRACTION * st["mrt_records"]:
        raise MrtError(f"too many non-BGP4MP_ET records: {st['other_mrt_types']}")
    if st["negative_deltas"] > MAX_NEGATIVE_DELTAS:
        raise MrtError(f"too many negative deltas: {st['negative_deltas']}")
    lo = (slot - WINDOW_SLACK_S) * 1_000_000
    hi = (slot + SLOT_LEN_S + WINDOW_SLACK_S) * 1_000_000
    vmin, vmax = min(vals), max(vals)
    if vmin < lo or vmax > hi:
        raise MrtError(f"values outside slot window: min={vmin} max={vmax} window=[{lo},{hi}]")
    st["et_records"] = n
    st["first_value"] = vals[0]
    st["last_value"] = vals[-1]


# ---------------------------------------------------------------------------
# build decoder: bz2.open + struct
# ---------------------------------------------------------------------------

def _check_message_struct(body: bytes, as_w: int, st: dict) -> None:
    off = 4 + 2 * as_w + 2  # usec, peer AS, local AS, ifindex
    (afi,) = U16.unpack_from(body, off)
    off += 2
    if afi == 1:
        off += 8
    elif afi == 2:
        off += 32
    else:
        raise MrtError(f"BGP4MP AFI {afi} not 1/2")
    if len(body) < off + 19 or body[off:off + 16] != MARKER:
        raise MrtError("BGP message marker missing")
    _bump(st["bgp_message_types"], body[off + 18])


def derive_build(path: str) -> tuple[bytes, dict]:
    st = new_stats()
    slot = slot_epoch(path)
    vals = array.array("Q")
    append = vals.append
    prev = None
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
            if mtype != MRT_BGP4MP_ET:
                _bump(st["other_mrt_types"], mtype)
                continue
            if length < 4:
                raise MrtError("BGP4MP_ET body shorter than the microsecond field")
            (usec,) = U32.unpack_from(body, 0)
            if usec >= 1_000_000:
                raise MrtError(f"microsecond field {usec} >= 1e6")
            _bump(st["et_subtypes"], subtype)
            as_w = MESSAGE_SUBTYPES.get(subtype)
            if as_w is not None:
                _check_message_struct(body, as_w, st)
            v = ts * 1_000_000 + usec
            if prev is not None:
                if v == prev:
                    st["ties"] += 1
                elif v < prev:
                    st["negative_deltas"] += 1
                    st["min_negative_delta_us"] = min(st["min_negative_delta_us"], v - prev)
            prev = v
            append(v)
    _finish(st, vals, slot)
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


def derive_verify(path: str, chunk_size: int = READ_CHUNK) -> tuple[bytes, dict]:
    st = new_stats()
    slot = slot_epoch(path)
    out = bytearray()
    vals = array.array("Q")
    buf = bytearray()
    pos = 0
    prev = -1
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
            mtype = _be(rec, 4, 2)
            if mtype != MRT_BGP4MP_ET:
                _bump(st["other_mrt_types"], mtype)
                continue
            if length < 4:
                raise MrtError("BGP4MP_ET body shorter than the microsecond field")
            sec = _be(rec, 0, 4)
            subtype = _be(rec, 6, 2)
            usec = _be(rec, 12, 4)
            if usec > 999_999:
                raise MrtError(f"microsecond field {usec} >= 1e6")
            _bump(st["et_subtypes"], subtype)
            if subtype in (1, 6, 8, 10, 4, 7, 9, 11):
                w = 4 if subtype in (4, 7, 9, 11) else 2
                o = 16 + w + w + 2
                afi = _be(rec, o, 2)
                o += 2
                if afi not in (1, 2):
                    raise MrtError(f"BGP4MP AFI {afi} not 1/2")
                o += 2 * (4 if afi == 1 else 16)
                if len(rec) < o + 19 or any(x != 0xFF for x in rec[o:o + 16]):
                    raise MrtError("BGP message marker missing")
                _bump(st["bgp_message_types"], rec[o + 18])
            v = sec * 1_000_000 + usec
            if prev >= 0:
                d = v - prev
                if d == 0:
                    st["ties"] += 1
                elif d < 0:
                    st["negative_deltas"] += 1
                    if d < st["min_negative_delta_us"]:
                        st["min_negative_delta_us"] = d
            prev = v
            vals.append(v)
            out += v.to_bytes(8, "little")
    if len(buf) - pos:
        raise MrtError(f"{len(buf) - pos} trailing bytes after last MRT record")
    _finish(st, vals, slot)
    return bytes(out), st


# ---------------------------------------------------------------------------
# statistics on stored bytes
# ---------------------------------------------------------------------------

def stored_stats(data: bytes) -> dict:
    if len(data) % 8:
        raise MrtError("sample size not a multiple of 8")
    a = array.array("Q")
    a.frombytes(data)
    if sys.byteorder != "little":
        a.byteswap()
    n = len(a)
    deltas = sorted(a[i + 1] - a[i] for i in range(n - 1)) if n > 1 else [0]
    q = lambda f: deltas[int(f * (len(deltas) - 1))]
    return {
        "value_count": n,
        "min": min(a),
        "max": max(a),
        "first": a[0],
        "last": a[-1],
        "distinct": len(set(a)),
        "delta_median_us": q(0.5),
        "delta_p90_us": q(0.9),
        "delta_p99_us": q(0.99),
        "delta_max_us": deltas[-1],
        "delta_min_us": deltas[0],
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
    base = Path(res["local_path"]).name  # updates.20240101.1200.bz2
    if not (base.startswith("updates.") and base.endswith(".1200.bz2")):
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
    except MrtError as e:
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
    workers = max(1, min(len(jobs), int(a.jobs or os.cpu_count() or 1)))
    print(f"build samples={len(jobs)} workers={workers}", flush=True)
    with ProcessPoolExecutor(max_workers=workers) as ex:
        results = list(ex.map(_build_one, jobs))
    rows = []
    total = 0
    tot_vals = tot_ties = tot_neg = 0
    for (src, spath, _, _), st in zip(jobs, results):
        rel = os.path.relpath(spath, data_root)
        print(
            f"sample {os.path.basename(spath)} values={st['value_count']} mrt_records={st['mrt_records']} "
            f"et_subtypes={st['et_subtypes']} bgp_msg_types={st['bgp_message_types']} other_mrt={st['other_mrt_types']} "
            f"ties={st['ties']} negative_deltas={st['negative_deltas']} "
            f"delta_us med={st['delta_median_us']} p90={st['delta_p90_us']} p99={st['delta_p99_us']} max={st['delta_max_us']} "
            f"resumed={st.get('resumed', False)} seconds={st.get('seconds')}",
            flush=True,
        )
        total += st["sample_size_bytes"]
        tot_vals += st["value_count"]
        tot_ties += st["ties"]
        tot_neg += st["negative_deltas"]
        rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 64,
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": st["sample_size_bytes"],
                "value_count": st["value_count"],
                "min": st["min"],
                "max": st["max"],
                "sha256": st["sha256"],
                "source_file": st["source"],
                "slot_start_epoch_s": slot_epoch(st["source"]),
                "et_subtypes": st["et_subtypes"],
                "other_mrt_types_skipped": st["other_mrt_types"],
                "ties": st["ties"],
                "negative_deltas": st["negative_deltas"],
            }
        )
    if total > 1_000_000_000:
        raise SystemExit(f"primary output {total} exceeds 1,000,000,000 bytes")
    tmp = index_path.with_suffix(".part")
    tmp.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    os.replace(tmp, index_path)
    print(f"build_done samples={len(rows)} values={tot_vals} total_bytes={total} ties={tot_ties} negative_deltas={tot_neg}")


def _verify_one(args: tuple) -> dict:
    src, sample_path = args
    try:
        data, st = derive_verify(src)
    except MrtError as e:
        raise SystemExit(f"{src}: {e}")
    stored = Path(sample_path).read_bytes()
    res = {"match": data == stored, "sha256": hashlib.sha256(stored).hexdigest(), "len": len(stored)}
    res.update(stored_stats(stored))
    res.update(
        ties=st["ties"], negative_deltas=st["negative_deltas"], et_subtypes=st["et_subtypes"],
        other=st["other_mrt_types"], bgp=st["bgp_message_types"], mrt_records=st["mrt_records"],
    )
    return res


def cmd_verify(a: argparse.Namespace) -> None:
    data_root = Path(a.data_root)
    manifest = load_manifest(Path(a.manifest))
    resources = update_resources(manifest)
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        raise SystemExit("manifest must declare exactly one primary series")
    series = series[0]

    # schedule: every 1st/15th 12:00 slot 2024-01..2026-12 is either a resource or a declared skip
    sched = manifest["schedule"]
    slots = [f"{y}{m:02d}{d}" for y in range(2024, 2027) for m in range(1, 13) for d in ("01", "15")]
    have = {Path(r["local_path"]).name.split(".")[1] for r in resources}
    skipped = set(sched["skipped_slots"])
    if have & skipped or have | skipped != set(slots) or len(resources) != len(have):
        raise SystemExit(f"schedule mismatch: missing={set(slots) - have - skipped} overlap={have & skipped}")
    for r in resources:
        if not r["url"].startswith("https://archive.routeviews.org/route-views.amsix/bgpdata/") or "/UPDATES/updates." not in r["url"]:
            raise SystemExit(f"resource {r['id']} is not a route-views.amsix UPDATES file")
        if not r["url"].endswith(".1200.bz2"):
            raise SystemExit(f"resource {r['id']} is not a 12:00 slot")

    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    samples_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in samples_dir.iterdir() if p.is_file())
    expected_names = sorted(sample_name(r) for r in resources)
    if on_disk != expected_names:
        raise SystemExit(f"sample directory mismatch: extra={set(on_disk) - set(expected_names)} missing={set(expected_names) - set(on_disk)}")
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
    tot_vals = tot_ties = tot_neg = 0
    prev_last = None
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
        if row["sha256"] != res["sha256"] or row["min"] != res["min"] or row["max"] != res["max"]:
            raise SystemExit(f"{name}: index sha256/min/max mismatch with stored bytes")
        if row["ties"] != res["ties"] or row["negative_deltas"] != res["negative_deltas"]:
            raise SystemExit(f"{name}: index tie/negative-delta counts differ from independent re-derivation")
        if row["et_subtypes"] != res["et_subtypes"] or row["other_mrt_types_skipped"] != res["other"]:
            raise SystemExit(f"{name}: index subtype/skip counts differ from independent re-derivation")
        # non-degeneracy
        if res["value_count"] < MIN_VALUES:
            raise SystemExit(f"{name}: only {res['value_count']} values")
        if res["min"] == res["max"] or res["distinct"] < 0.5 * res["value_count"]:
            raise SystemExit(f"{name}: degenerate timestamps distinct={res['distinct']}/{res['value_count']}")
        if res["ties"] > 0.2 * res["value_count"]:
            raise SystemExit(f"{name}: zero deltas fill >20% of the sample")
        # stored-bytes regime checks: microsecond epoch inside the 12:00 slot window
        slot = slot_epoch(name)
        lo, hi = (slot - WINDOW_SLACK_S) * 1_000_000, (slot + SLOT_LEN_S + WINDOW_SLACK_S) * 1_000_000
        if res["min"] < lo or res["max"] > hi:
            raise SystemExit(f"{name}: values outside the slot window")
        if res["last"] - res["first"] < 60 * 1_000_000:
            raise SystemExit(f"{name}: file spans < 60 s")
        if res["negative_deltas"] > MAX_NEGATIVE_DELTAS:
            raise SystemExit(f"{name}: too many negative deltas")
        if prev_last is not None and res["first"] <= prev_last:
            raise SystemExit(f"{name}: slots not in chronological order")
        prev_last = res["last"]
        total += res["len"]
        tot_vals += res["value_count"]
        tot_ties += res["ties"]
        tot_neg += res["negative_deltas"]
        print(
            f"ok {name} values={res['value_count']} distinct={res['distinct']} ties={res['ties']} "
            f"negative_deltas={res['negative_deltas']} et_subtypes={res['et_subtypes']} bgp_msg_types={res['bgp']} "
            f"other_mrt={res['other']} span_s={(res['last'] - res['first']) / 1e6:.1f} "
            f"delta_us med={res['delta_median_us']} p90={res['delta_p90_us']} p99={res['delta_p99_us']} max={res['delta_max_us']}",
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
    print(f"verify_ok samples={len(rows)} values={tot_vals} total_bytes={total} ties={tot_ties} negative_deltas={tot_neg}")


def cmd_check(a: argparse.Namespace) -> None:
    """Validate magic and first MRT record of a downloaded .bz2 (used by download.sh)."""
    with open(a.file, "rb") as fh:
        head = fh.read(4)
        if head[:3] != b"BZh" or head[3:4] not in b"123456789":
            raise SystemExit(f"{a.file}: not a bzip2 stream (magic {head!r})")
    data = b""
    for chunk in _iter_decompressed(a.file, 1 << 16):
        data += chunk
        if len(data) >= 16:
            break
    if len(data) < 16:
        raise SystemExit(f"{a.file}: cannot decompress an MRT header")
    ts, mtype, subtype, length = HDR.unpack_from(data, 0)
    if mtype != MRT_BGP4MP_ET:
        raise SystemExit(f"{a.file}: first MRT record type={mtype}, want 17 (BGP4MP_ET)")
    slot = slot_epoch(a.file)
    if not slot - WINDOW_SLACK_S <= ts <= slot + SLOT_LEN_S:
        raise SystemExit(f"{a.file}: first MRT timestamp {ts} outside slot {slot}")
    print(f"mrt_header_ok file={Path(a.file).name} ts={ts} type={mtype} subtype={subtype} len={length}")


# ---------------------------------------------------------------------------
# synthetic self-test
# ---------------------------------------------------------------------------

def _synth_record(ts: int, mtype: int, subtype: int, body: bytes) -> bytes:
    return HDR.pack(ts, mtype, subtype, len(body)) + body


def _synth_message(usec: int, subtype: int, afi: int, bgp_type: int, payload: bytes) -> bytes:
    w = MESSAGE_SUBTYPES[subtype]
    ip = 4 if afi == 1 else 16
    msg = MARKER + struct.pack(">HB", 19 + len(payload), bgp_type) + payload
    return struct.pack(">I", usec) + b"\x00" * (2 * w) + struct.pack(">HH", 0, afi) + b"\x01" * (2 * ip) + msg


def cmd_selftest(a: argparse.Namespace) -> None:
    import random
    import tempfile

    rnd = random.Random(1234)
    slot = calendar.timegm(time.strptime("202401151200", "%Y%m%d%H%M"))
    expected = []
    recs = []
    t = slot * 1_000_000 + 150_000
    for i in range(30_000):
        if i:
            t += 1_500_000 if i % 500 == 0 else rnd.choice([0, 3, 17, 40, 900, 25_000])
        sec, usec = divmod(t, 1_000_000)
        if i % 211 == 5:
            recs.append(_synth_record(sec, 16, 4, b"\x00" * 40))  # BGP4MP without ET: skipped
            continue
        if i % 97 == 7:
            body = struct.pack(">I", usec) + b"\x00" * 8 + struct.pack(">HH", 0, 1) + b"\x02" * 8 + struct.pack(">HH", 1, 6)
            recs.append(_synth_record(sec, 17, 5, body))  # STATE_CHANGE_AS4: kept
        else:
            st = rnd.choice([1, 4, 4, 4, 9])
            afi = rnd.choice([1, 2])
            size = 60_000 if i % 1000 == 3 else (4000 if i % 50 == 1 else rnd.choice([0, 23, 300]))
            payload = rnd.randbytes(size)
            recs.append(_synth_record(sec, 17, st, _synth_message(usec, st, afi, 2, payload)))
        expected.append(t)
    raw = b"".join(recs)
    exp_bytes = array.array("Q", expected)
    if sys.byteorder != "little":
        exp_bytes.byteswap()
    exp_bytes = exp_bytes.tobytes()
    with tempfile.TemporaryDirectory() as td:
        # single stream and two concatenated streams (split mid-record)
        p1 = os.path.join(td, "updates.20240115.1200.bz2")
        Path(p1).write_bytes(bz2.compress(raw, 9))
        cut = len(raw) // 2 + 7
        p2dir = os.path.join(td, "multi")
        os.mkdir(p2dir)
        p2 = os.path.join(p2dir, "updates.20240115.1200.bz2")
        Path(p2).write_bytes(bz2.compress(raw[:cut]) + bz2.compress(raw[cut:]))
        for p in (p1, p2):
            b1, s1 = derive_build(p)
            for cs in (READ_CHUNK, 4096, 777):
                b2, s2 = derive_verify(p, cs)
                if b1 != exp_bytes or b2 != exp_bytes:
                    raise SystemExit(f"selftest FAILED: decoded bytes differ from expected (chunk={cs})")
                for k in ("ties", "negative_deltas", "et_subtypes", "other_mrt_types", "bgp_message_types", "mrt_records"):
                    if s1[k] != s2[k]:
                        raise SystemExit(f"selftest FAILED: stat {k} differs {s1[k]} vs {s2[k]}")
        ties = sum(1 for x, y in zip(expected, expected[1:]) if x == y)
        if s1["ties"] != ties or s1["other_mrt_types"] != {"16": sum(1 for i in range(30_000) if i % 211 == 5)}:
            raise SystemExit(f"selftest FAILED: counts ties={s1['ties']}/{ties} other={s1['other_mrt_types']}")
        # truncated stream must fail in both decoders
        p3dir = os.path.join(td, "trunc")
        os.mkdir(p3dir)
        p3 = os.path.join(p3dir, "updates.20240115.1200.bz2")
        Path(p3).write_bytes(Path(p1).read_bytes()[:-50])
        for fn in (derive_build, derive_verify):
            try:
                fn(p3)
            except (MrtError, EOFError, OSError):
                pass
            else:
                raise SystemExit(f"selftest FAILED: {fn.__name__} accepted a truncated stream")
        # usec >= 1e6 must fail
        bad = _synth_record(slot, 17, 4, _synth_message(1_000_000, 4, 1, 2, b""))
        p4dir = os.path.join(td, "badusec")
        os.mkdir(p4dir)
        p4 = os.path.join(p4dir, "updates.20240115.1200.bz2")
        Path(p4).write_bytes(bz2.compress(raw + bad))
        for fn in (derive_build, derive_verify):
            try:
                fn(p4)
            except MrtError:
                pass
            else:
                raise SystemExit(f"selftest FAILED: {fn.__name__} accepted usec >= 1e6")
    print(f"selftest_ok values={len(expected)} ties={s1['ties']} et_subtypes={s1['et_subtypes']} other={s1['other_mrt_types']} bgp={s1['bgp_message_types']}")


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
