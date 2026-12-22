#!/usr/bin/env python3
"""Builder for physionet_vet_anesthesia_drager_medibus_capnogram_co2_codes_u16.

Pure-stdlib reader for the VitalDB `.vital` container (gzip-compressed packet
stream), restricted to what this recipe needs: the device-info packets
(type 9), the track-info packets (type 0) and the record packets (type 1) of
the waveform track named `CO2` on the device `MedibusX` (Draeger Atlan A350
anesthesia workstation, MedibusX protocol).

Container layout (VitalRecorder format version 3, as served by PhysioNet
veterinary-vitals-anesthesia 1.0.0):

  gzip( "VITA" | u32 format_ver | u16 header_len | header[header_len] |
        packet* )
  packet  = u8 type | u32 payload_len | payload[payload_len]
  type 9  = devinfo: u32 did, str type_name [, str name [, str port]]
  type 0  = trkinfo: u16 tid, u8 rectype, u8 recfmt, str name, str unit,
            f32 mindisp, f32 maxdisp, u32 color, f32 srate, f64 adc_gain,
            f64 adc_offset, u8 montype, u32 did           (str = u32 len + bytes)
  type 1  = rec: u16 infolen, f64 dt, u16 tid, ... ; data starts at 2+infolen.
            For a waveform track: u32 num, then num samples of recfmt
            (recfmt 6 = u16 little-endian).
  type 6  = cmd (track order etc.), ignored.

Subcommands:
  selftest          decode a synthetic .vital stream built here
  head-check        reject a downloaded file whose head lacks the expected track
  check-downloads   validate the downloaded files against sources.tsv
  build             emit one u16 sample per kept record file + index
  inspect           print decode stats for ad-hoc files
"""

from __future__ import annotations

import argparse
import array
import gzip
import hashlib
import io
import json
import os
import struct
import sys
import zlib
from pathlib import Path

DATASET_ID = "physionet_vet_anesthesia_drager_medibus_capnogram_co2_codes_u16"
SERIES_ID = "co2_capnogram_code_u16"
DEVICE = "MedibusX"
TRACK = "CO2"
SRATE = 50.0
GAIN = 120.0 / 4095.0          # 0.029304029304029304 mmHg per code
GAIN_TOL = 1e-12
RECFMT_U16 = 6

# Pinned degeneracy rule (re-derived independently by verify_co2u16.py).
MIN_VALUES = 1_500             # 30 s of 50 Hz waveform
MIN_DISTINCT = 20
PLATEAU_CODE = 683             # code 683 = 20.015 mmHg (first code >= 20 mmHg)
MIN_PLATEAU_SHARE = 0.05       # >= 5% of codes at or above 20 mmHg
MAX_MODE_SHARE = 0.80          # no single code may fill >= 80% of a sample

CHUNK = 1 << 20


class VitalError(Exception):
    pass


def iter_packets(stream):
    """Yield (type, payload) from a gzip .vital byte stream.

    The generator's return value (StopIteration.value) is a dict with format
    version, header length and the number of trailing bytes that did not form
    a complete packet. Concatenated gzip members are supported.
    """
    d = zlib.decompressobj(31)
    buf = bytearray()
    pos = 0
    header_done = False
    info = {"format_ver": None, "header_len": None, "truncated_tail_bytes": 0}
    eof = False
    while True:
        if not eof:
            chunk = stream.read(CHUNK)
            if chunk:
                data = d.decompress(chunk)
                while d.eof and d.unused_data:
                    rest = d.unused_data
                    d = zlib.decompressobj(31)
                    data += d.decompress(rest)
                buf += data
            else:
                eof = True
                try:
                    buf += d.flush()
                except zlib.error:
                    pass
        if not header_done:
            if len(buf) < 10:
                if eof:
                    raise VitalError("stream shorter than the VITA header")
                continue
            if bytes(buf[:4]) != b"VITA":
                raise VitalError("missing VITA magic")
            ver, hlen = struct.unpack_from("<IH", buf, 4)
            if len(buf) < 10 + hlen:
                if eof:
                    raise VitalError("truncated VITA header")
                continue
            info["format_ver"] = ver
            info["header_len"] = hlen
            pos = 10 + hlen
            header_done = True
        while pos + 5 <= len(buf):
            typ, ln = struct.unpack_from("<BI", buf, pos)
            end = pos + 5 + ln
            if end > len(buf):
                break
            yield typ, bytes(buf[pos + 5:end])
            pos = end
        if pos > CHUNK:
            del buf[:pos]
            pos = 0
        if eof:
            info["truncated_tail_bytes"] = len(buf) - pos
            return info


def _str_at(p: bytes, o: int):
    (n,) = struct.unpack_from("<I", p, o)
    o += 4
    if o + n > len(p):
        raise VitalError("string runs past packet end")
    return p[o:o + n].decode("utf-8", "replace"), o + n


def parse_devinfo(p: bytes) -> dict:
    (did,) = struct.unpack_from("<I", p, 0)
    type_name, o = _str_at(p, 4)
    name = ""
    if o + 4 <= len(p):
        name, o = _str_at(p, o)
    return {"did": did, "type_name": type_name, "name": name, "label": name or type_name}


def parse_trkinfo(p: bytes) -> dict:
    tid, rectype, recfmt = struct.unpack_from("<HBB", p, 0)
    name, o = _str_at(p, 4)
    unit, o = _str_at(p, o)
    mindisp, maxdisp, color, srate, gain, offset, montype, did = struct.unpack_from("<ffIfddBI", p, o)
    return {"tid": tid, "rectype": rectype, "recfmt": recfmt, "name": name, "unit": unit,
            "srate": srate, "gain": gain, "offset": offset, "did": did}


def track_ok(t: dict) -> bool:
    return (t["rectype"] == 1 and t["recfmt"] == RECFMT_U16 and t["srate"] == SRATE
            and abs(t["gain"] - GAIN) < GAIN_TOL and t["offset"] == 0.0 and t["unit"] == "mmHg")


def pick_track(devs: dict, tracks: dict, where: str) -> dict:
    """The single CO2 track whose device label is MedibusX, with pinned trkinfo."""
    cands = [t for t in tracks.values()
             if t["name"] == TRACK and devs.get(t["did"], {}).get("label") == DEVICE]
    if len(cands) != 1:
        raise VitalError(f"{where}: {len(cands)} {DEVICE}/{TRACK} tracks (devices {sorted(d['label'] for d in devs.values())})")
    t = cands[0]
    if not track_ok(t):
        raise VitalError(f"{where}: unexpected {DEVICE}/{TRACK} trkinfo {t}")
    return t


def extract_co2(path: Path) -> dict:
    """Decode the MedibusX CO2 waveform track of one .vital file.

    Returns dict(values=array('H'), stats=...). Packets are ordered by dt with
    a stable sort (file order on ties); a packet whose sample bytes equal an
    already kept packet at the same dt is skipped as an exact re-emission.
    """
    devs: dict = {}
    tracks: dict = {}
    raw_recs = []  # (tid, dt, seq, body)
    seq = 0
    with open(path, "rb") as fh:
        gen = iter_packets(fh)
        while True:
            try:
                typ, p = next(gen)
            except StopIteration as stop:
                info = stop.value
                break
            if typ == 9:
                dv = parse_devinfo(p)
                if dv["did"] in devs and devs[dv["did"]] != dv:
                    raise VitalError(f"{path.name}: conflicting devinfo for did {dv['did']}")
                devs[dv["did"]] = dv
            elif typ == 0:
                t = parse_trkinfo(p)
                if t["tid"] in tracks and tracks[t["tid"]] != t:
                    raise VitalError(f"{path.name}: conflicting trkinfo for tid {t['tid']}")
                tracks[t["tid"]] = t
            elif typ == 1:
                if len(p) < 12:
                    raise VitalError(f"{path.name}: short rec packet")
                infolen, dt, tid = struct.unpack_from("<HdH", p, 0)
                if tracks.get(tid, {}).get("name") != TRACK:
                    continue  # cheap pre-filter; device checked below
                o = 2 + infolen
                (num,) = struct.unpack_from("<I", p, o)
                body = p[o + 4:o + 4 + 2 * num]
                if len(body) != 2 * num:
                    raise VitalError(f"{path.name}: CO2 rec packet shorter than its sample count")
                extra = len(p) - (o + 4 + 2 * num)
                raw_recs.append((tid, dt, seq, body, extra))
                seq += 1
    t = pick_track(devs, tracks, path.name)
    co2_tid = t["tid"]
    recs = [(dt, s, body, extra) for tid, dt, s, body, extra in raw_recs if tid == co2_tid]
    out_of_order = sum(1 for a, b in zip(recs, recs[1:]) if b[0] < a[0])
    trailing_extra = sum(1 for r in recs if r[3])
    recs.sort(key=lambda r: (r[0], r[1]))
    vals = array.array("H")
    kept = []  # (dt, num)
    dup_exact = 0
    same_dt_diff = 0
    seen_at_dt: list = []
    cur_dt = None
    for dt, _, body, _ in recs:
        if dt != cur_dt:
            cur_dt = dt
            seen_at_dt = []
        if body in seen_at_dt:
            dup_exact += 1
            continue
        if seen_at_dt:
            same_dt_diff += 1
        seen_at_dt.append(body)
        kept.append((dt, len(body) // 2))
        vals.frombytes(body)
    if sys.byteorder != "little":
        vals.byteswap()
    bursts = 0
    prev_end = None
    for dt, num in kept:
        if prev_end is None or abs(dt - prev_end) > 0.05:
            bursts += 1
        prev_end = dt + num / SRATE
    span = (kept[-1][0] + kept[-1][1] / SRATE - kept[0][0]) if kept else 0.0
    stats = {
        "co2_tid": co2_tid,
        "co2_device_id": t["did"],
        "devices": sorted(d["label"] for d in devs.values()),
        "co2_named_tracks": sum(1 for x in tracks.values() if x["name"] == TRACK),
        "n_tracks": len(tracks),
        "co2_packets": len(recs),
        "co2_packets_kept": len(kept),
        "out_of_order_packets": out_of_order,
        "exact_duplicate_packets_dropped": dup_exact,
        "same_dt_different_packets_kept": same_dt_diff,
        "packets_with_trailing_bytes": trailing_extra,
        "truncated_tail_bytes": info["truncated_tail_bytes"],
        "format_ver": info["format_ver"],
        "bursts": bursts,
        "span_seconds": round(span, 3),
        "coverage": round(len(vals) / (SRATE * span), 4) if span > 0 else 0.0,
    }
    return {"values": vals, "stats": stats}


def describe(vals: array.array) -> dict:
    n = len(vals)
    counts: dict = {}
    for v in vals:
        counts[v] = counts.get(v, 0) + 1
    plateau = sum(c for v, c in counts.items() if v >= PLATEAU_CODE)
    mode_v, mode_c = max(counts.items(), key=lambda kv: (kv[1], -kv[0])) if counts else (0, 0)
    repeats = sum(1 for a, b in zip(vals, vals[1:]) if a == b)
    return {
        "value_count": n,
        "distinct": len(counts),
        "min": min(counts) if counts else None,
        "max": max(counts) if counts else None,
        "mode_value": mode_v,
        "mode_share": mode_c / n if n else 1.0,
        "plateau_share": plateau / n if n else 0.0,
        "zero_share": counts.get(0, 0) / n if n else 1.0,
        "repeat_share": repeats / (n - 1) if n > 1 else 1.0,
    }


def keep_reason(d: dict) -> str:
    if d["value_count"] < MIN_VALUES:
        return "fewer_than_1500_values"
    if d["distinct"] < MIN_DISTINCT:
        return "fewer_than_20_distinct"
    if d["plateau_share"] < MIN_PLATEAU_SHARE:
        return "no_plateau_above_20mmHg"
    if d["mode_share"] >= MAX_MODE_SHARE:
        return "mode_fills_80pct"
    return "keep"


def read_sources(path: Path):
    rows = []
    with open(path) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- selftest

def _s(s: str) -> bytes:
    b = s.encode()
    return struct.pack("<I", len(b)) + b


def _pkt(typ: int, p: bytes) -> bytes:
    return struct.pack("<BI", typ, len(p)) + p


def _dev(did, type_name, name=None):
    p = struct.pack("<I", did) + _s(type_name)
    if name is not None:
        p += _s(name) + _s("COM1")
    return _pkt(9, p)


def _trk(tid, rectype, recfmt, name, unit, srate, gain, did):
    p = struct.pack("<HBB", tid, rectype, recfmt) + _s(name) + _s(unit)
    p += struct.pack("<ffIfddBI", 0.0, 120.0, 0xFF00FF00, srate, gain, 0.0, 0, did)
    return _pkt(0, p)


def _rec_u16(tid, dt, vals, infolen=10):
    p = struct.pack("<HdH", infolen, dt, tid) + b"\x00" * (infolen - 10)
    p += struct.pack("<I", len(vals)) + struct.pack(f"<{len(vals)}H", *vals)
    return _pkt(1, p)


def _rec_f32(tid, dt, vals):
    p = struct.pack("<HdH", 10, dt, tid) + struct.pack("<I", len(vals)) + struct.pack(f"<{len(vals)}f", *vals)
    return _pkt(1, p)


def selftest() -> None:
    hdr = b"\x00" * 26
    raw = b"VITA" + struct.pack("<IH", 3, len(hdr)) + hdr
    raw += _dev(1, "SNUADCM", "SNUADCM") + _dev(2, "Infinity", "") + _dev(3, "MedibusX")
    raw += _trk(4, 1, 1, "CO2", "mmHg", 50.0, 1.0, 2)          # same name, other device
    raw += _trk(9, 1, RECFMT_U16, "CO2", "mmHg", 50.0, GAIN, 3)  # the target
    raw += _trk(5, 1, RECFMT_U16, "AWP", "cmH2O", 50.0, 0.05, 3)
    raw += _trk(6, 2, 1, "ETCO2", "mmHg", 0.0, 1.0, 3)
    a = list(range(10, 40))
    b = [700, 701, 702]
    c = [65535, 0, 683]
    e = [5, 6]
    raw += _rec_f32(4, 100.0, [1.5] * 4)
    raw += _rec_u16(9, 100.0, a, infolen=14)
    raw += _rec_u16(5, 100.0, [1] * 30)
    raw += _rec_u16(9, 200.0, c)          # out of order on purpose
    raw += _rec_u16(9, 100.6, b)
    raw += _rec_u16(9, 100.0, a)          # exact duplicate: dropped
    raw += _rec_u16(9, 200.0, e)          # same dt, different bytes: kept after c
    raw += _pkt(6, b"\x05\x02\x00\x09\x00")
    tail = _rec_u16(9, 300.0, [1, 2])[:-3]   # truncated trailing packet
    raw += tail
    half = len(raw) // 2
    gz = gzip.compress(raw[:half]) + gzip.compress(raw[half:])  # two members
    tmp = Path(os.environ.get("TMPDIR", "/tmp")) / f"{DATASET_ID}.selftest.{os.getpid()}.vital"
    tmp.write_bytes(gz)
    try:
        r = extract_co2(tmp)
        head = head_info(tmp)
    finally:
        tmp.unlink()
    exp = array.array("H", a + b + c + e)
    assert r["values"] == exp, (list(r["values"]), list(exp))
    s = r["stats"]
    assert s["co2_tid"] == 9 and s["co2_named_tracks"] == 2, s
    assert s["co2_packets"] == 5 and s["co2_packets_kept"] == 4, s
    assert s["out_of_order_packets"] == 2 and s["exact_duplicate_packets_dropped"] == 1, s
    assert s["same_dt_different_packets_kept"] == 1, s
    assert s["truncated_tail_bytes"] == len(tail), s
    assert s["bursts"] == 3, s            # 100.0..100.66 contiguous; 200.0 new; same-dt 200.0 restarts
    assert head["tid"] == 9, head
    d = describe(r["values"])
    assert d["value_count"] == 38 and d["min"] == 0 and d["max"] == 65535, d
    assert keep_reason(d) == "fewer_than_1500_values"
    # Device matching: a file with no MedibusX device must be rejected.
    bad = b"VITA" + struct.pack("<IH", 3, len(hdr)) + hdr + _dev(2, "Infinity") + _trk(4, 1, RECFMT_U16, "CO2", "mmHg", 50.0, GAIN, 2)
    tmp.write_bytes(gzip.compress(bad))
    try:
        try:
            extract_co2(tmp)
            raise AssertionError("missing MedibusX device not rejected")
        except VitalError:
            pass
    finally:
        tmp.unlink()
    # Wrong rate must be rejected.
    bad = b"VITA" + struct.pack("<IH", 3, len(hdr)) + hdr + _dev(3, "MedibusX") + _trk(9, 1, RECFMT_U16, "CO2", "mmHg", 62.5, GAIN, 3)
    tmp.write_bytes(gzip.compress(bad))
    try:
        try:
            extract_co2(tmp)
            raise AssertionError("62.5 Hz track not rejected")
        except VitalError:
            pass
    finally:
        tmp.unlink()
    print("selftest ok: synthetic .vital (2 gzip members, decoy CO2 track, out-of-order, duplicate, same-dt and truncated packets) decoded exactly")


# ---------------------------------------------------------------- downloads

def head_info(path: Path) -> dict:
    """Parse devinfo/trkinfo packets from the head of a file (they precede all rec packets)."""
    with open(path, "rb") as fh:
        head = fh.read(1 << 16)
    try:
        buf = zlib.decompressobj(31).decompress(head)
    except zlib.error as e:
        raise VitalError(f"{path.name}: not gzip ({e})")
    if buf[:4] != b"VITA":
        raise VitalError(f"{path.name}: no VITA magic")
    devs: dict = {}
    tracks: dict = {}
    gen = iter_packets(io.BytesIO(head))
    try:
        for typ, payload in gen:
            if typ == 9:
                dv = parse_devinfo(payload)
                devs[dv["did"]] = dv
            elif typ == 0:
                t = parse_trkinfo(payload)
                tracks[t["tid"]] = t
            elif typ == 1:
                break
    except VitalError:
        pass
    return pick_track(devs, tracks, path.name)


def head_check(args) -> None:
    p = Path(args.file)
    try:
        t = head_info(p)
    except VitalError as e:
        raise SystemExit(f"head check failed: {e}")
    print(f"head ok {args.name or p.name}: {DEVICE}/{TRACK} tid {t['tid']} rectype 1 u16 50 Hz gain 120/4095 offset 0")


def check_downloads(args) -> None:
    rows = read_sources(Path(args.sources))
    if len(rows) != args.expected_files:
        raise SystemExit(f"sources.tsv has {len(rows)} rows, expected {args.expected_files}")
    total = 0
    ledger = []
    for r in rows:
        p = Path(args.download_dir) / r["filename"]
        if not p.is_file():
            raise SystemExit(f"missing {p}")
        size = p.stat().st_size
        if size != int(r["size_bytes"]):
            raise SystemExit(f"{p.name}: size {size} != {r['size_bytes']}")
        digest = sha256_file(p)
        if digest != r["sha256"]:
            raise SystemExit(f"{p.name}: sha256 mismatch")
        try:
            t = head_info(p)
        except VitalError as e:
            raise SystemExit(str(e))
        total += size
        ledger.append(f"{r['filename']}\t{size}\t{digest}\t{t['tid']}")
    if total != args.expected_bytes:
        raise SystemExit(f"total bytes {total} != {args.expected_bytes}")
    Path(args.ledger).write_text("filename\tsize_bytes\tsha256\tco2_tid\n" + "\n".join(ledger) + "\n")
    print(f"downloads ok: {len(rows)} files, {total} bytes")


# ---------------------------------------------------------------- build

def build(args) -> None:
    root = Path(args.data_root)
    rows = read_sources(Path(args.sources))
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    index = []
    per_file = []
    drops: dict = {}
    for r in rows:
        fn = r["filename"]
        res = extract_co2(Path(args.download_dir) / fn)
        vals = res["values"]
        d = describe(vals)
        reason = keep_reason(d)
        per_file.append({"filename": fn, "reason": reason, **res["stats"], **d})
        if reason != "keep":
            drops[reason] = drops.get(reason, 0) + 1
            print(f"drop {fn}: {reason} n={d['value_count']} distinct={d['distinct']} plateau={d['plateau_share']:.3f} mode={d['mode_share']:.3f}")
            continue
        stem = fn[:-len(".vital")]
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{stem}_co2.bin"
        if sys.byteorder == "little":
            data = vals.tobytes()
        else:
            v2 = array.array("H", vals)
            v2.byteswap()
            data = v2.tobytes()
        (root / rel).write_bytes(data)
        index.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(data),
            "value_count": len(vals),
            "source_file": f"vital/{fn}",
            "case_id": r["case_id"],
            "segment_index": int(r["segment_index"]),
            "segments_in_case": int(r["segments_in_case"]),
            "co2_tid": res["stats"]["co2_tid"],
            "sampling_rate_hz": SRATE,
            "adc_gain_mmhg_per_code": GAIN,
            "bursts": res["stats"]["bursts"],
            "min": d["min"],
            "max": d["max"],
            "distinct_values": d["distinct"],
            "sha256": hashlib.sha256(data).hexdigest(),
        })
        st = res["stats"]
        print(f"keep {fn}: n={len(vals)} bursts={st['bursts']} cov={st['coverage']:.3f} distinct={d['distinct']} "
              f"range=[{d['min']},{d['max']}] plateau={d['plateau_share']:.3f} mode={d['mode_share']:.3f} "
              f"rep={d['repeat_share']:.3f} dup={st['exact_duplicate_packets_dropped']} tail={st['truncated_tail_bytes']}")
    with open(idx_dir / "samples.jsonl", "w") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "source_files": len(rows),
        "kept": len(index),
        "dropped": drops,
        "total_values": sum(r["value_count"] for r in index),
        "total_bytes": sum(r["sample_size_bytes"] for r in index),
        "rule": {"min_values": MIN_VALUES, "min_distinct": MIN_DISTINCT, "plateau_code": PLATEAU_CODE,
                 "min_plateau_share": MIN_PLATEAU_SHARE, "max_mode_share": MAX_MODE_SHARE},
        "per_file": per_file,
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    if len(index) < 20:
        raise SystemExit(f"only {len(index)} record files kept")
    print(f"build ok: kept {len(index)} of {len(rows)} record files, {summary['total_values']} values, "
          f"{summary['total_bytes']} bytes, drops={drops}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    c = sub.add_parser("check-downloads")
    c.add_argument("--sources", required=True)
    c.add_argument("--download-dir", required=True)
    c.add_argument("--ledger", required=True)
    c.add_argument("--expected-files", type=int, required=True)
    c.add_argument("--expected-bytes", type=int, required=True)
    h = sub.add_parser("head-check")
    h.add_argument("--file", required=True)
    h.add_argument("--name", default="")
    b = sub.add_parser("build")
    b.add_argument("--sources", required=True)
    b.add_argument("--download-dir", required=True)
    b.add_argument("--data-root", required=True)
    e = sub.add_parser("inspect")
    e.add_argument("files", nargs="+")
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
    elif args.cmd == "check-downloads":
        check_downloads(args)
    elif args.cmd == "head-check":
        head_check(args)
    elif args.cmd == "build":
        build(args)
    elif args.cmd == "inspect":
        for f in args.files:
            r = extract_co2(Path(f))
            d = describe(r["values"])
            print(Path(f).name, keep_reason(d), json.dumps(r["stats"]), json.dumps(d))


if __name__ == "__main__":
    main()
