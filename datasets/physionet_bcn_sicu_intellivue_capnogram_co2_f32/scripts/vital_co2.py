#!/usr/bin/env python3
"""Builder for physionet_bcn_sicu_intellivue_capnogram_co2_f32.

Pure-stdlib decoder for the VitalDB `.vital` container (gzip-compressed packet
stream) restricted to what this recipe needs: the track-info packets (type 0)
and the record packets (type 1) of the single waveform track named `CO2`
(rectype 1 = waveform, recfmt 1 = float32, 62.5 Hz) of each recording.

Container layout (VitalRecorder format version 3, as served by PhysioNet
barcelona-sicu-signals 1.0.0):

  gzip( "VITA" | u32 format_ver | u16 header_len | header[header_len] |
        packet* )
  packet  = u8 type | u32 payload_len | payload[payload_len]
  type 0  = trkinfo: u16 tid, u8 rectype, u8 recfmt, str name, str unit,
            f32 mindisp, f32 maxdisp, u32 color, f32 srate, f64 adc_gain,
            f64 adc_offset, u8 montype, u32 did           (str = u32 len + bytes)
  type 1  = rec: u16 infolen, f64 dt, u16 tid, ... ; data starts at 2+infolen.
            For a waveform track: u32 num, then num samples of recfmt.

Subcommands:
  selftest          parse a synthetic .vital stream built here (incl. a
                    truncated trailing packet and a gzip multi-member split)
  check-downloads   validate the downloaded files against sources.tsv
  build             emit one float32 sample per kept recording + index
"""

from __future__ import annotations

import argparse
import array
import gzip
import hashlib
import io
import json
import math
import os
import struct
import sys
import zlib
from pathlib import Path

DATASET_ID = "physionet_bcn_sicu_intellivue_capnogram_co2_f32"
SERIES_ID = "co2_capnogram_mmhg_f32"
SRATE = 62.5

# Pinned degeneracy rule (re-derived independently by verify_co2.py).
MIN_VALUES = 112_500          # 30 min at 62.5 Hz
MIN_DISTINCT = 20
PLATEAU_MMHG = 20.0           # expiratory plateau threshold
MIN_PLATEAU_SHARE = 0.05      # >= 5% of samples at or above 20 mmHg
MAX_MODE_SHARE = 0.80         # no single value may fill >= 80% of a sample

CHUNK = 1 << 20


class VitalError(Exception):
    pass


def iter_packets(stream):
    """Yield (type, payload) from a gzip .vital byte stream.

    Returns via StopIteration value a dict with format version, header length,
    and the number of trailing bytes that did not form a complete packet.
    Supports concatenated gzip members.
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


def parse_trkinfo(p: bytes) -> dict:
    tid, rectype, recfmt = struct.unpack_from("<HBB", p, 0)
    o = 4
    (n,) = struct.unpack_from("<I", p, o); o += 4
    name = p[o:o + n].decode("utf-8", "replace"); o += n
    (n,) = struct.unpack_from("<I", p, o); o += 4
    unit = p[o:o + n].decode("utf-8", "replace"); o += n
    mindisp, maxdisp, color, srate, gain, offset = struct.unpack_from("<ffIfdd", p, o)
    return {"tid": tid, "rectype": rectype, "recfmt": recfmt, "name": name,
            "unit": unit, "srate": srate, "gain": gain, "offset": offset}


def extract_co2(path: Path, expected_tid: int | None = None) -> dict:
    """Decode the CO2 waveform track of one .vital file.

    Returns dict(values=array('f'), stats=...). Values are the stored float32
    samples, packets ordered by dt with a stable sort (file order on ties).
    """
    tracks = {}
    co2_tid = None
    recs = []  # (dt, seq, bytes)
    other_rec = 0
    seq = 0
    with open(path, "rb") as fh:
        gen = iter_packets(fh)
        while True:
            try:
                typ, p = next(gen)
            except StopIteration as stop:
                info = stop.value
                break
            if typ == 0:
                t = parse_trkinfo(p)
                if t["tid"] in tracks and tracks[t["tid"]] != t:
                    raise VitalError(f"{path.name}: conflicting trkinfo for tid {t['tid']}")
                tracks[t["tid"]] = t
                if t["name"] == "CO2":
                    if co2_tid is not None and co2_tid != t["tid"]:
                        raise VitalError(f"{path.name}: more than one CO2 track")
                    co2_tid = t["tid"]
            elif typ == 1:
                if len(p) < 12:
                    raise VitalError(f"{path.name}: short rec packet")
                infolen, dt, tid = struct.unpack_from("<HdH", p, 0)
                if co2_tid is None or tid != co2_tid:
                    other_rec += 1
                    continue
                o = 2 + infolen
                (num,) = struct.unpack_from("<I", p, o)
                body = p[o + 4:o + 4 + 4 * num]
                if len(body) != 4 * num:
                    raise VitalError(f"{path.name}: CO2 rec packet shorter than its sample count")
                recs.append((dt, seq, body))
                seq += 1
    if co2_tid is None:
        raise VitalError(f"{path.name}: no CO2 track")
    t = tracks[co2_tid]
    if (t["rectype"], t["recfmt"], t["srate"], t["gain"], t["offset"], t["unit"]) != (1, 1, SRATE, 1.0, 0.0, "mmHg"):
        raise VitalError(f"{path.name}: unexpected CO2 trkinfo {t}")
    if expected_tid is not None and co2_tid != expected_tid:
        raise VitalError(f"{path.name}: CO2 tid {co2_tid} != pinned {expected_tid}")
    out_of_order = sum(1 for a, b in zip(recs, recs[1:]) if b[0] < a[0])
    recs.sort(key=lambda r: (r[0], r[1]))
    vals = array.array("f")
    kept = []
    dup_exact = 0
    same_dt_diff = 0
    seen_at_dt = []
    cur_dt = None
    for dt, _, body in recs:
        if dt != cur_dt:
            cur_dt = dt
            seen_at_dt = []
        if body in seen_at_dt:
            dup_exact += 1          # exact re-emission of an already kept packet
            continue
        if seen_at_dt:
            same_dt_diff += 1       # same timestamp, different samples: kept
        seen_at_dt.append(body)
        kept.append(dt)
        vals.frombytes(body)
    if sys.byteorder != "little":
        vals.byteswap()
    dts = kept
    stats = {
        "co2_tid": co2_tid,
        "n_tracks": len(tracks),
        "co2_packets": len(recs),
        "co2_packets_kept": len(kept),
        "other_rec_packets": other_rec,
        "out_of_order_packets": out_of_order,
        "exact_duplicate_packets_dropped": dup_exact,
        "same_dt_different_packets_kept": same_dt_diff,
        "truncated_tail_bytes": info["truncated_tail_bytes"],
        "format_ver": info["format_ver"],
        "span_seconds": (dts[-1] - dts[0]) if dts else 0.0,
    }
    return {"values": vals, "stats": stats}


def describe(vals: array.array) -> dict:
    n = len(vals)
    counts = {}
    nonfinite = 0
    plateau = 0
    for v in vals:
        if not math.isfinite(v):
            nonfinite += 1
        if v >= PLATEAU_MMHG:
            plateau += 1
        counts[v] = counts.get(v, 0) + 1
    mode_v, mode_c = max(counts.items(), key=lambda kv: (kv[1], -kv[0])) if counts else (0.0, 0)
    finite = sorted(v for v in counts if math.isfinite(v))
    repeats = sum(1 for a, b in zip(vals, vals[1:]) if a == b)
    steps = {}
    for a, b in zip(finite, finite[1:]):
        k = round(b - a, 5)
        steps[k] = steps.get(k, 0) + 1
    top_steps = sorted(steps.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    return {
        "value_count": n,
        "distinct": len(counts),
        "nonfinite": nonfinite,
        "min": min(finite) if finite else None,
        "max": max(finite) if finite else None,
        "mode_value": mode_v,
        "mode_share": mode_c / n if n else 1.0,
        "plateau_share": plateau / n if n else 0.0,
        "zero_share": counts.get(0.0, 0) / n if n else 1.0,
        "repeat_share": repeats / (n - 1) if n > 1 else 1.0,
        "lattice_top_steps": [[k, c] for k, c in top_steps],
    }


def keep_reason(d: dict) -> str:
    if d["nonfinite"]:
        return "nonfinite_values"
    if d["value_count"] < MIN_VALUES:
        return "shorter_than_30min"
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

def _str(s: str) -> bytes:
    b = s.encode()
    return struct.pack("<I", len(b)) + b


def _trk(tid, rectype, recfmt, name, unit, srate):
    p = struct.pack("<HBB", tid, rectype, recfmt) + _str(name) + _str(unit)
    p += struct.pack("<ffIfdd", 0.0, 50.0, 0xFF00FF00, srate, 1.0, 0.0) + struct.pack("<BI", 0, 0)
    return struct.pack("<BI", 0, len(p)) + p


def _rec_wave(tid, dt, vals):
    p = struct.pack("<HdH", 10, dt, tid) + struct.pack("<I", len(vals)) + struct.pack(f"<{len(vals)}f", *vals)
    return struct.pack("<BI", 1, len(p)) + p


def _rec_num(tid, dt, v):
    p = struct.pack("<HdH", 10, dt, tid) + struct.pack("<f", v)
    return struct.pack("<BI", 1, len(p)) + p


def selftest() -> None:
    hdr = struct.pack("<H", 0) + b"\x00" * 24
    raw = b"VITA" + struct.pack("<IH", 3, len(hdr)) + hdr
    raw += _trk(1, 1, 1, "ECG_WAV", "mV", 500.0)
    raw += _trk(7, 1, 1, "CO2", "mmHg", 62.5)
    raw += _trk(3, 2, 1, "AWAY_CO2_ET", "mmHg", 0.0)
    a = [9.4, 9.57094, 35.0, 36.5]
    b = [10.0, 40.0]
    c = [41.0, 11.0, 0.0]
    raw += _rec_wave(1, 100.0, [0.1] * 5)
    raw += _rec_wave(7, 100.0, a)
    raw += _rec_num(3, 100.5, 38.0)
    raw += _rec_wave(7, 102.0, c)      # out of order on purpose
    raw += _rec_wave(7, 101.0, b)
    raw += _rec_wave(7, 100.0, a)      # exact duplicate packet: dropped
    raw += _rec_wave(1, 101.0, [0.2] * 5)
    tail = _rec_wave(7, 103.0, [1.0, 2.0])[:-3]   # truncated trailing packet
    raw += tail
    half = len(raw) // 2
    gz = gzip.compress(raw[:half]) + gzip.compress(raw[half:])  # two members
    tmp = Path(os.environ.get("TMPDIR", "/tmp")) / f"{DATASET_ID}.selftest.{os.getpid()}.vital"
    tmp.write_bytes(gz)
    try:
        r = extract_co2(tmp, expected_tid=7)
    finally:
        tmp.unlink()
    exp = array.array("f", a + b + c)
    assert r["values"] == exp, (list(r["values"]), list(exp))
    s = r["stats"]
    assert s["co2_tid"] == 7 and s["co2_packets"] == 4 and s["co2_packets_kept"] == 3, s
    assert s["out_of_order_packets"] == 2 and s["exact_duplicate_packets_dropped"] == 1, s
    assert s["truncated_tail_bytes"] == len(tail), s
    assert s["other_rec_packets"] == 3, s
    d = describe(r["values"])
    assert d["distinct"] == 9 and d["value_count"] == 9 and d["zero_share"] == 1 / 9, d
    assert keep_reason(d) == "shorter_than_30min"
    print("selftest ok: synthetic .vital (2 gzip members, out-of-order and truncated packets) decoded exactly")


# ---------------------------------------------------------------- downloads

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
        total += size
        ledger.append(f"{r['filename']}\t{size}\t{digest}")
    if total != args.expected_bytes:
        raise SystemExit(f"total bytes {total} != {args.expected_bytes}")
    Path(args.ledger).write_text("filename\tsize_bytes\tsha256\n" + "\n".join(ledger) + "\n")
    print(f"downloads ok: {len(rows)} files, {total} bytes")


def head_check(args) -> None:
    """Reject a file whose gzip head is not a VITA stream or lacks the pinned CO2 track."""
    p = Path(args.file)
    with open(p, "rb") as fh:
        head = fh.read(1 << 16)
    try:
        buf = zlib.decompressobj(31).decompress(head)
    except zlib.error as e:
        raise SystemExit(f"{p.name}: not gzip ({e})")
    if buf[:4] != b"VITA":
        raise SystemExit(f"{p.name}: no VITA magic")
    found = None
    has_et = False
    for typ, payload in iter_packets(io.BytesIO(head)):
        if typ == 0:
            t = parse_trkinfo(payload)
            if t["name"] == "CO2":
                found = t
            elif t["name"] == "AWAY_CO2_ET":
                has_et = True
    if found is None or found["tid"] != args.tid or (found["rectype"], found["recfmt"], found["srate"]) != (1, 1, SRATE):
        raise SystemExit(f"{p.name}: CO2 waveform track (tid {args.tid}, rectype 1, float32, 62.5 Hz) not in header: {found}")
    if not has_et:
        raise SystemExit(f"{p.name}: AWAY_CO2_ET track missing from header (selection rule)")
    print(f"head ok {p.name}: CO2 tid {found['tid']} rectype 1 float32 62.5 Hz, AWAY_CO2_ET present")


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
    drops = {}
    for r in rows:
        fn = r["filename"]
        res = extract_co2(Path(args.download_dir) / fn, expected_tid=int(r["co2_tid"]))
        vals = res["values"]
        d = describe(vals)
        reason = keep_reason(d)
        rec = {"filename": fn, "reason": reason, **res["stats"], **d}
        per_file.append(rec)
        if reason != "keep":
            drops[reason] = drops.get(reason, 0) + 1
            print(f"drop {fn}: {reason} n={d['value_count']} distinct={d['distinct']} plateau={d['plateau_share']:.3f} mode={d['mode_share']:.3f}")
            continue
        stem = fn[:-len(".vital")]
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{stem}_co2.bin"
        data = vals.tobytes() if sys.byteorder == "little" else _swapped(vals)
        (root / rel).write_bytes(data)
        index.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(data),
            "value_count": len(vals),
            "source_file": f"vitals/{fn}",
            "co2_tid": res["stats"]["co2_tid"],
            "sampling_rate_hz": SRATE,
            "min": d["min"],
            "max": d["max"],
            "distinct_values": d["distinct"],
            "sha256": hashlib.sha256(data).hexdigest(),
        })
        print(f"keep {fn}: n={len(vals)} distinct={d['distinct']} range=[{d['min']:.4f},{d['max']:.4f}] plateau={d['plateau_share']:.3f} mode={d['mode_share']:.3f} tail={res['stats']['truncated_tail_bytes']}")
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
        "rule": {"min_values": MIN_VALUES, "min_distinct": MIN_DISTINCT, "plateau_mmHg": PLATEAU_MMHG,
                 "min_plateau_share": MIN_PLATEAU_SHARE, "max_mode_share": MAX_MODE_SHARE},
        "per_file": per_file,
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    if len(index) < 20:
        raise SystemExit(f"only {len(index)} recordings kept")
    print(f"build ok: kept {len(index)} of {len(rows)} recordings, {summary['total_values']} values, {summary['total_bytes']} bytes, drops={drops}")


def _swapped(vals):
    v = array.array("f", vals)
    v.byteswap()
    return v.tobytes()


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
    h.add_argument("--tid", type=int, required=True)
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
