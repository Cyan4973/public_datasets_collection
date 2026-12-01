#!/usr/bin/env python3
"""Decode OOI Cabled Array PHSEN-A (Sunburst SAMI-pH) raw daily port-agent files.

Pure standard library. Subcommands:
  plan-missing  write a curl config for pinned files not yet present
  finalize      size-check fetched .part files, validate containers,
                rename, SHA-256 them into download_plan.tsv
  build         decode every pinned file, keep eligible days, emit samples
                and the sample index
  selftest      run the decoder on synthetic inputs in all three containers

Containers seen in the archive (2014-2026), all carrying the same SAMI-pH
serial text:
  framed  OOI port-agent binary frames: sync a3 9d 7a, type (1 byte), length
          (2 bytes BE, incl. the 16-byte header), checksum (2 bytes BE, XOR of
          every frame byte except the checksum field), NTP time (8 bytes BE).
          Type-1 (data from instrument) payloads are concatenated in file
          order; records straddle frames. Printable-ASCII interludes between
          frames (`<OOI-CMD ...>...</OOI-CMD>` command echoes, `#### at ...`
          driver notes) are outside the instrument stream and are skipped.
  ts-text `<OOI-TS <iso time> TS>\\r\\n<payload><\\OOI-TS>\\r\\n` blocks
          (2014-2017) and
  raw-text plain instrument text (a few later days). For both, the wrapper
          tokens are removed in this order: `<OOI-CMD ...>...</OOI-CMD>`
          blocks, `<OOI-TS ... TS>` / `<OOI-TS ... XS>` opener lines, `<\\OOI-TS>` closers and
          `#### at ...` note lines; the remainder is the instrument stream.

SAMI-pH data record (OOI mi-instrument sunburst/sami2_ph/ooicore/driver.py,
PHSEN_SAMPLE_REGEX), uppercase hex text:
  '*' ID(2) LEN(2)=E7 TYPE(2)=0A TIME(8, s since 1904) START_THERM(4)
  REF(16 x 4)  MEAS(92 x 4)  RESERVED(4) BATTERY(4) END_THERM(4) CHECKSUM(2)
LEN counts the bytes from LEN through CHECKSUM (231). CHECKSUM is the sum of
the bytes from LEN up to (excluding) CHECKSUM, mod 256 (Sunburst calc_crc).
REF is 4 blank cycles and MEAS 23 indicator-mixing cycles of the 4 photodiode
channels (434 nm reference, 434 nm signal, 578 nm reference, 578 nm signal).
The sample keeps exactly these 108 words per record, in native order:
shape [records, 27, 4]. Thermistor, reserved, battery and checksum words and
every non-0A record (status ':' lines, control records, 0B, ...) are dropped.
"""
from __future__ import annotations

import argparse
import collections
import functools
import hashlib
import json
import operator
import os
import re
import statistics
import struct
import sys
from array import array
from datetime import datetime, timezone
from pathlib import Path

DATASET_ID = "ooi_profiler_phsen_sami_ph_light_counts_u16"
SERIES = "phsen_light_counts_u16"
PA_SYNC = b"\xa3\x9d\x7a"
PA_HEADER = 16
PA_TYPE_DATA = 1
REC_HEX = 464  # hex characters after '*'
REC_LEN_BYTE = 0xE7
REC_TYPE = 0x0A
N_WORDS = 108  # 16 blank + 92 indicator words
CYCLES = 27
CHANNELS = ("ref_434", "sig_434", "ref_578", "sig_578")
MAC_EPOCH = 2082844800  # 1904-01-01 -> 1970-01-01
ADC_MAX = 4095  # 12-bit photodiode counts
MIN_RECORDS = 12
# Day eligibility: the median over records of the indicator dip (see
# indicator_dip) must reach this on both signal channels. Probed days are
# bimodal: 0.55-0.97 with indicator mixing, 0.00-0.05 with no response.
MIN_MEDIAN_DIP = 0.30
INSTRUMENTS = ("PHSENA101", "PHSENA102", "PHSENA106", "PHSENA108", "PHSENA301", "PHSENA302")
HEADER_RE = re.compile(rb"\*([0-9A-Fa-f]{2})([0-9A-Fa-f]{2})([0-9A-Fa-f]{2})")
HEX_RE = re.compile(rb"[0-9A-F]+")
TS_OPEN_RE = re.compile(rb"<OOI-TS [^>\r\n]{0,64} [TX]S>\r?\n")
TS_CLOSE_RE = re.compile(rb"<\\OOI-TS>(?:\r?\n)?")
CMD_BLOCK_RE = re.compile(rb"\n?<OOI-CMD [^>\r\n]{0,64}>[^<]{0,200}</OOI-CMD>\n?")
NOTE_LINE_RE = re.compile(rb"\n?#### at [0-9.]+, [^\r\n]{0,80}\r*\n")
PRINTABLE = frozenset(b"\t\n\r" + bytes(range(0x20, 0x7F)))


class DecodeError(Exception):
    pass


def data_root(repo_root: Path, data_dir: str) -> Path:
    p = Path(data_dir)
    return p if p.is_absolute() else repo_root / p


# ---------------------------------------------------------------- containers
def _printable(b: bytes) -> bool:
    return all(c in PRINTABLE for c in b)


def deframe(raw: bytes) -> tuple[bytes, dict]:
    """Walk port-agent frames; return the type-1 payload stream."""
    pos = 0
    n = len(raw)
    parts = []
    types = collections.Counter()
    interludes = 0
    while pos < n:
        if raw[pos:pos + 3] != PA_SYNC:
            nxt = raw.find(PA_SYNC, pos)
            if nxt < 0:
                nxt = n
            gap = raw[pos:nxt]
            if not _printable(gap):
                raise DecodeError(f"non-text bytes between port-agent frames at {pos}")
            interludes += 1
            pos = nxt
            continue
        if pos + PA_HEADER > n:
            raise DecodeError(f"truncated port-agent header at {pos}")
        ftype = raw[pos + 3]
        (length,) = struct.unpack_from(">H", raw, pos + 4)
        (stored,) = struct.unpack_from(">H", raw, pos + 6)
        if length < PA_HEADER or pos + length > n:
            raise DecodeError(f"bad port-agent length {length} at {pos}")
        x = functools.reduce(operator.xor, raw[pos:pos + 6], 0)
        x = functools.reduce(operator.xor, raw[pos + 8:pos + length], x)
        if x != stored:
            raise DecodeError(f"port-agent checksum mismatch at {pos}")
        types[ftype] += 1
        if ftype == PA_TYPE_DATA:
            parts.append(raw[pos + PA_HEADER:pos + length])
        pos += length
    return b"".join(parts), {"container": "framed", "frame_types": {str(k): v for k, v in sorted(types.items())},
                             "interludes": interludes}


def instrument_stream(raw: bytes) -> tuple[bytes, dict]:
    """Return the reassembled SAMI serial text of one daily file."""
    if not raw:
        raise DecodeError("empty file")
    if raw.find(PA_SYNC) >= 0:
        return deframe(raw)
    if not _printable(raw):
        raise DecodeError("unframed file contains non-text bytes")
    head = raw[:512].lower()
    if b"<html" in head or b"<!doctype" in head:
        raise DecodeError("HTML payload")
    container = "ts-text" if b"<OOI-TS " in raw else "raw-text"
    s, ncmd = CMD_BLOCK_RE.subn(b"", raw)
    s, nopen = TS_OPEN_RE.subn(b"", s)
    s, nclose = TS_CLOSE_RE.subn(b"", s)
    s, nnote = NOTE_LINE_RE.subn(b"", s)
    return s, {"container": container, "blocks": nopen, "closers": nclose, "cmd_blocks": ncmd, "notes": nnote}


# ---------------------------------------------------------------- records
def scan_records(s: bytes) -> tuple[list[bytes], collections.Counter, collections.Counter]:
    """Return accepted 0A record byte strings (LEN..CHECKSUM, 231 bytes)."""
    accepted = []
    reject = collections.Counter()
    other = collections.Counter()
    pos = 0
    while True:
        m = HEADER_RE.search(s, pos)
        if not m:
            break
        rlen = int(m.group(2), 16)
        rtype = int(m.group(3), 16)
        if rtype != REC_TYPE or rlen != REC_LEN_BYTE:
            other[f"{m.group(3).decode()}:{rlen}"] += 1
            pos = m.start() + 1
            continue
        body = s[m.start() + 3:m.start() + 1 + REC_HEX]
        if len(body) != REC_HEX - 2:
            reject["truncated"] += 1
            pos = m.start() + 1
            continue
        if not HEX_RE.fullmatch(body):
            reject["short_or_corrupt"] += 1
            pos = m.start() + 1
            continue
        rec = bytes.fromhex(body.decode("ascii"))
        if (sum(rec[:-1]) & 0xFF) != rec[-1]:
            reject["checksum"] += 1
            pos = m.start() + 1
            continue
        accepted.append(rec)
        pos = m.start() + 1 + REC_HEX
    return accepted, reject, other


def record_words(rec: bytes) -> tuple[int, ...]:
    # rec: LEN TYPE TIME(4) START_THERM(2) REF(32) MEAS(184) RES(2) BATT(2) END_THERM(2) CS(1)
    return struct.unpack_from(">108H", rec, 8)


def record_time(rec: bytes) -> int:
    return struct.unpack_from(">I", rec, 2)[0] - MAC_EPOCH


def file_start_epoch(filename: str) -> int:
    m = re.search(r"_(\d{8}T\d{4})_UTC\.dat$", filename)
    if not m:
        raise DecodeError(f"unexpected file name {filename}")
    return int(datetime.strptime(m.group(1), "%Y%m%dT%H%M").replace(tzinfo=timezone.utc).timestamp())


def to_le(words: list[int]) -> bytes:
    a = array("H", words)
    if sys.byteorder == "big":
        a.byteswap()
    return a.tobytes()


def decode_file(raw: bytes, filename: str) -> tuple[bytes | None, dict]:
    """Decode one daily file. Returns (sample or None if ineligible, stats)."""
    stream, cinfo = instrument_stream(raw)
    recs, reject, other = scan_records(stream)
    t0 = file_start_epoch(filename)
    stats = {"source_file": filename, "source_bytes": len(raw), **cinfo, "stream_bytes": len(stream),
             "accepted_records": len(recs), "rejected_0A": dict(sorted(reject.items())),
             "other_records": dict(sorted(other.items()))}
    words: list[int] = []
    over = 0
    times = []
    for rec in recs:
        w = record_words(rec)
        over += sum(1 for v in w if v > ADC_MAX)
        words.extend(w)
        times.append(record_time(rec))
    stats["words_above_4095"] = over
    if times:
        stats["record_time_offset_s"] = [min(times) - t0, max(times) - t0]
    reason = None
    if len(recs) < MIN_RECORDS:
        reason = ("thin_day", f"only {len(recs)} records (< {MIN_RECORDS})")
    elif over:
        reason = ("above_12bit", f"{over} words above 4095 (failed/blocked channel wraps below zero)")
    else:
        dips = {c: statistics.median(indicator_dip(record_words(r), c) for r in recs) for c in (1, 3)}
        stats["median_dip"] = {CHANNELS[c]: round(v, 4) for c, v in dips.items()}
        ch = []
        for c, name in enumerate(CHANNELS):
            vals = words[c::4]
            ch.append({"channel": name, "min": min(vals), "max": max(vals), "distinct": len(set(vals))})
        stats["channel_stats"] = ch
        if min(dips.values()) < MIN_MEDIAN_DIP:
            reason = ("no_indicator_response", f"median indicator dip {stats['median_dip']} < {MIN_MEDIAN_DIP}")
        elif min(c["distinct"] for c in ch) < 2:
            reason = ("constant_channel", "a channel is constant")
    if reason:
        stats["excluded"] = reason[0]
        stats["excluded_detail"] = reason[1]
        return None, stats
    return to_le(words), stats


def indicator_dip(w: tuple[int, ...], c: int) -> float:
    """1 - (min signal over the 23 mixing cycles) / (mean blank signal), channel c."""
    blank = sum(w[c:16:4]) / 4.0
    if blank <= 0:
        return 0.0
    return 1.0 - min(w[16 + c::4]) / blank


# ---------------------------------------------------------------- io helpers
def read_tsv(path: Path) -> list[dict]:
    rows = []
    with path.open() as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def local_path(dl: Path, src: dict) -> Path:
    return dl / src["instrument"] / src["filename"]


# Small files: no max-time; stalls are bounded by speed-limit/speed-time.
CURL_TRANSFER_OPTS = ("globoff\nsilent\nshow-error\nfail\nlocation\nretry = 10\nretry-delay = 5\n"
                      "retry-all-errors\nconnect-timeout = 60\nspeed-limit = 512\nspeed-time = 120\n")


def cmd_plan_missing(args) -> int:
    dl = Path(args.download_dir)
    sources = read_tsv(Path(args.sources))
    n = 0
    with open(args.out, "w") as fh:
        for src in sources:
            p = local_path(dl, src)
            if p.is_file() and p.stat().st_size == int(src["size_bytes"]):
                continue
            p.parent.mkdir(parents=True, exist_ok=True)
            part = p.with_name(p.name + ".part")
            hdr = p.with_name(p.name + ".hdr")
            for q in (part, hdr):
                if q.exists():
                    q.unlink()
            if n:
                fh.write("next\n")
            # Per-transfer options: curl resets them after every `next`.
            fh.write(f'url = "{src["url"]}"\noutput = "{part}"\ndump-header = "{hdr}"\n'
                     f'user-agent = "{args.user_agent}"\n{CURL_TRANSFER_OPTS}')
            n += 1
    print(f"missing_files={n}")
    return 0


def last_header(hdr_text: str, name: str) -> str | None:
    val = None
    for line in hdr_text.replace("\r", "").split("\n"):
        k, sep, v = line.partition(":")
        if sep and k.strip().lower() == name:
            val = v.strip().strip('"')
    return val


def check_container(raw: bytes, src: dict) -> dict:
    """Container integrity of one pinned file (framing, XOR checksums, text-only interludes)."""
    if len(raw) != int(src["size_bytes"]):
        raise DecodeError(f"size {len(raw)} != pinned {src['size_bytes']}")
    if not src["filename"].startswith(src["instrument"] + "_"):
        raise DecodeError("file name does not match instrument")
    _, info = instrument_stream(raw)
    return info


def cmd_finalize(args) -> int:
    """Promote complete .part files, then validate every pinned file.

    A file whose container check fails is deleted and re-fetched on the next
    pass. If a re-fetch yields byte-identical content (same SHA-256, pinned
    size and ETag) the defect is the archive's own; the file is kept with
    status container_error and the build excludes it.
    """
    dl = Path(args.download_dir)
    sources = read_tsv(Path(args.sources))
    fail_log = dl / "container_failures.tsv"
    seen_fail = {}
    if fail_log.is_file():
        for line in fail_log.read_text().splitlines():
            fn, sha = line.split("\t")[:2]
            seen_fail[fn] = sha
    plan_rows = []
    bad = 0
    total = 0
    containers = collections.Counter()
    for src in sources:
        p = local_path(dl, src)
        part = p.with_name(p.name + ".part")
        hdr = p.with_name(p.name + ".hdr")
        if part.is_file():
            etag = last_header(hdr.read_text(errors="replace"), "etag") if hdr.is_file() else None
            if etag is not None and etag != src["etag"]:
                print(f"ETAG MISMATCH {src['filename']}: pinned {src['etag']} remote {etag}", file=sys.stderr)
                return 3
            if part.stat().st_size == int(src["size_bytes"]) and etag == src["etag"]:
                os.replace(part, p)
            else:
                print(f"incomplete {src['filename']}: {part.stat().st_size} of {src['size_bytes']} bytes", file=sys.stderr)
                part.unlink()
            if hdr.is_file():
                hdr.unlink()
        if not p.is_file():
            bad += 1
            continue
        raw = p.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        status = "ok"
        try:
            info = check_container(raw, src)
            containers[info["container"]] += 1
        except DecodeError as exc:
            if len(raw) == int(src["size_bytes"]) and seen_fail.get(src["filename"]) == sha:
                status = "container_error"
                containers["container_error"] += 1
                print(f"archive-side container defect kept {src['filename']}: {exc}", file=sys.stderr)
            else:
                print(f"invalid payload {src['filename']}: {exc}; removing for re-fetch", file=sys.stderr)
                with fail_log.open("a") as fh:
                    fh.write(f"{src['filename']}\t{sha}\t{exc}\n")
                p.unlink()
                bad += 1
                continue
        total += len(raw)
        plan_rows.append((src["instrument"], src["filename"], src["size_bytes"], src["etag"], sha, status, src["url"]))
    if bad:
        print(f"finalize_incomplete missing_or_invalid={bad}")
        return 2
    with open(Path(args.plan), "w") as fh:
        fh.write("instrument\tfilename\tsize_bytes\tetag\tsha256\tstatus\turl\n")
        for r in plan_rows:
            fh.write("\t".join(r) + "\n")
    print(f"finalize_ok files={len(plan_rows)} bytes={total} containers={dict(sorted(containers.items()))}")
    return 0


def cmd_build(args) -> int:
    repo_root = Path(args.repo_root)
    root = data_root(repo_root, args.data_dir)
    sources = read_tsv(Path(args.sources))
    dl = root / "downloads" / DATASET_ID
    plan = {r["filename"]: r for r in read_tsv(dl / "download_plan.tsv")}
    samples = root / "samples" / DATASET_ID / SERIES
    index_dir = root / "index" / DATASET_ID
    filtered = root / "filtered" / DATASET_ID
    for d in (samples, index_dir, filtered):
        d.mkdir(parents=True, exist_ok=True)
    for old in samples.glob("*.bin*"):
        old.unlink()
    rows = []
    per_file = []
    excluded = collections.Counter()
    for src in sources:
        path = local_path(dl, src)
        if not path.is_file():
            raise DecodeError(f"missing download {path}")
        raw = path.read_bytes()
        if len(raw) != int(src["size_bytes"]):
            raise DecodeError(f"{path.name}: size differs from pinned {src['size_bytes']}")
        rec = plan.get(src["filename"])
        digest = hashlib.sha256(raw).hexdigest()
        if rec is None or rec["sha256"] != digest:
            raise DecodeError(f"{path.name}: sha256 absent from or differs from download_plan.tsv")
        if rec["status"] == "container_error":
            sample, stats = None, {"source_file": src["filename"], "excluded": "container_error"}
        else:
            sample, stats = decode_file(raw, src["filename"])
        stats["instrument"] = src["instrument"]
        stats["source_sha256"] = digest
        per_file.append(stats)
        if sample is None:
            excluded[stats["excluded"]] += 1
            continue
        stem = src["filename"][:-len("_UTC.dat")]
        name = f"{src['instrument']}_{stem.rsplit('_', 1)[1]}.bin"
        out = samples / name
        tmp = out.with_suffix(".bin.part")
        tmp.write_bytes(sample)
        os.replace(tmp, out)
        nrec = stats["accepted_records"]
        cs = stats["channel_stats"]
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES,
            "sample_path": f"samples/{DATASET_ID}/{SERIES}/{name}",
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(sample),
            "value_count": len(sample) // 2,
            "shape": [nrec, CYCLES, 4],
            "axes": ["record", "cycle", "channel"],
            "channel_order": list(CHANNELS),
            "min": min(c["min"] for c in cs),
            "max": max(c["max"] for c in cs),
            "sha256": hashlib.sha256(sample).hexdigest(),
            "instrument": src["instrument"],
            "source_file": src["filename"],
            "source_sha256": digest,
        })
    if not rows:
        raise DecodeError("no eligible files")
    with (index_dir / "samples.jsonl").open("w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    counts = sorted(r["shape"][0] for r in rows)
    per_inst = collections.Counter(r["instrument"] for r in rows)
    totals = {"sample_count": len(rows), "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
              "value_count": sum(r["value_count"] for r in rows), "files_pinned": len(sources),
              "files_excluded": dict(sorted(excluded.items())),
              "samples_per_instrument": dict(sorted(per_inst.items())),
              "records_per_sample": {"min": counts[0], "p10": counts[len(counts) // 10],
                                     "median": counts[len(counts) // 2], "p90": counts[9 * len(counts) // 10],
                                     "max": counts[-1]}}
    (filtered / "ingest_stats.json").write_text(
        json.dumps({"dataset_id": DATASET_ID, "series_id": SERIES, "totals": totals, "files": per_file},
                   indent=1, sort_keys=True) + "\n")
    print("totals", json.dumps(totals, sort_keys=True))
    return 0


# ---------------------------------------------------------------- selftest
def _pa_frame(payload: bytes, ftype: int = 1, ts: int = 0) -> bytes:
    hdr = bytearray(PA_SYNC + bytes([ftype]) + struct.pack(">H", PA_HEADER + len(payload)) + b"\x00\x00"
                    + struct.pack(">Q", ts))
    x = 0
    for b in bytes(hdr[:6]) + bytes(hdr[8:]) + payload:
        x ^= b
    hdr[6:8] = struct.pack(">H", x)
    return bytes(hdr) + payload


def _record(i: int, t: int, words: list[int] | None = None) -> tuple[bytes, list[int]]:
    if words is None:
        words = []
        for k in range(CYCLES):
            words += [3400 + (3 * i + k) % 19, 2900 - 60 * max(0, k - 4) + i % 7, 1800 + (i * k + k) % 17,
                      2800 - 70 * max(0, k - 4) + (i + 2 * k) % 11]
    rec = bytes([REC_LEN_BYTE, REC_TYPE]) + struct.pack(">I", t + MAC_EPOCH) + struct.pack(">H", 0x0875)
    rec += struct.pack(">108H", *words) + struct.pack(">HHH", 0, 0x0C35, 0x0874)
    rec += bytes([sum(rec) & 0xFF])
    assert len(rec) == 231
    return b"*A5" + rec.hex().upper().encode(), words


def synthetic(fname: str, nrec: int = 24):
    t0 = file_start_epoch(fname)
    stream = bytearray()
    expected: list[int] = []
    for i in range(nrec):
        rec, w = _record(i, t0 + 3600 * i + 60)
        if i == 5:
            bad = bytearray(rec)
            bad[200] = ord("0") if bad[200] != ord("0") else ord("1")
            stream += b"^0A\r" + bytes(bad) + b"\r"
            continue
        if i == 9:
            stream += b"^0A\r" + rec[:300] + b"\r"  # truncated record
            continue
        stream += b"^0A\r" + rec + b"\r:E1BA5B61004100081F000000074A53A5\r"
        expected += w
    stream += b"*A504C2DEADBE\r"  # control record, not 0A
    return bytes(stream), to_le(expected), nrec - 2


def cmd_selftest(args) -> int:
    fname = "PHSENA108_10.33.10.197_2101_20240103T0000_UTC.dat"
    stream, expected, nok = synthetic(fname)
    # framed with command interludes, records split across frames
    raw = bytearray()
    sizes = [16, 32, 7, 100, 3, 64]
    pos = k = 0
    while pos < len(stream):
        chunk = stream[pos:pos + sizes[k % len(sizes)]]
        raw += _pa_frame(chunk, 1, k)
        if k % 50 == 7:
            raw += b"\n<OOI-CMD 2024-01-03T00:30:00.238Z 002>\nS\r\n</OOI-CMD>\n"
        if k % 80 == 3:
            raw += _pa_frame(b"status", 3, k)
        pos += len(chunk)
        k += 1
    sample, st = decode_file(bytes(raw), fname)
    assert sample == expected, ("framed mismatch", st)
    assert st["accepted_records"] == nok and st["rejected_0A"] == {"checksum": 1, "short_or_corrupt": 1}, st
    assert st["other_records"] == {"C2:4": 1}, st
    # OOI-TS text container
    ts = bytearray(b"\n#### at 1704240000.000, sending R0\r\r\n")
    pos = k = 0
    while pos < len(stream):
        chunk = stream[pos:pos + sizes[k % len(sizes)]]
        ts += b"<OOI-TS 2024-01-03T00:00:00.286441Z TS>\r\n" + chunk + b"<\\OOI-TS>\r\n"
        if k % 40 == 1:
            ts += b"\n#### at 1704243600.000, sending R0\r\r\n"
        pos += len(chunk)
        k += 1
    sample2, st2 = decode_file(bytes(ts), fname)
    assert sample2 == expected, ("ts-text mismatch", st2)
    # raw text container
    rt = b"\n<OOI-CMD 2024-01-03T00:00:00.269Z 003>\nR0\r\n</OOI-CMD>\n" + stream
    sample3, st3 = decode_file(rt, fname)
    assert sample3 == expected and st3["container"] == "raw-text", st3
    # corruption of a frame byte is detected
    bad = bytearray(raw)
    bad[40] ^= 0x01
    try:
        instrument_stream(bytes(bad))
    except DecodeError:
        pass
    else:
        raise AssertionError("port-agent corruption not detected")
    # fault day (wrapped negative counts) is excluded
    t0 = file_start_epoch(fname)
    fault = b"".join(_record(i, t0 + 3600 * i, [3400 + i, 65534 + (i % 2), 1800, 900 + i] * CYCLES)[0] + b"\r"
                     for i in range(20))
    s4, st4 = decode_file(fault, fname)
    assert s4 is None and st4["excluded"] == "above_12bit", st4
    # thin day excluded
    s5, st5 = decode_file(stream[:stream.find(b"*A5", 3000)], fname)
    assert s5 is None and st5["excluded"] == "thin_day", st5
    # byte order: first word of the first record is little-endian on disk
    assert struct.unpack_from("<H", sample, 0)[0] == 3400
    print(f"selftest_ok framed={st['frame_types']} accepted={st['accepted_records']} "
          f"rejected={st['rejected_0A']} ts_blocks={st2['blocks']}")
    return 0


def cmd_probe(args) -> int:
    for f in args.files:
        raw = Path(f).read_bytes()
        try:
            sample, st = decode_file(raw, Path(f).name)
        except DecodeError as exc:
            print(Path(f).name, "ERROR", exc)
            continue
        st.pop("channel_stats", None)
        print(json.dumps(st, sort_keys=True))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan-missing")
    p.add_argument("--sources", required=True)
    p.add_argument("--download-dir", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--user-agent", required=True)
    f = sub.add_parser("finalize")
    f.add_argument("--sources", required=True)
    f.add_argument("--download-dir", required=True)
    f.add_argument("--plan", required=True)
    b = sub.add_parser("build")
    b.add_argument("--repo-root", required=True)
    b.add_argument("--data-dir", required=True)
    b.add_argument("--sources", required=True)
    sub.add_parser("selftest")
    pr = sub.add_parser("probe")
    pr.add_argument("files", nargs="+")
    args = ap.parse_args()
    try:
        return {"plan-missing": cmd_plan_missing, "finalize": cmd_finalize, "build": cmd_build,
                "selftest": cmd_selftest, "probe": cmd_probe}[args.cmd](args)
    except DecodeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
