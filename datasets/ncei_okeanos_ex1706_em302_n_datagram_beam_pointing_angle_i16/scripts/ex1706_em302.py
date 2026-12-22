#!/usr/bin/env python3
"""Extract the per-beam beam pointing angle from the Kongsberg EM302 raw range
and angle datagram 'N' (0x4E, "raw range and angle 78") in the raw .all files
of NOAA Ship Okeanos Explorer cruise EX1706 (NOAA NCEI multibeam archive;
gzip-compressed MB-System format 58 = unmodified Kongsberg .all stream).

One primary series, one sample per survey-line file:
  em302_n_beam_pointing_angle_i16   beam pointing angle re receive array,
                                    int16, 0.01 degree, every receive beam
                                    (Nrx = 432) of every 'N' ping, in
                                    datagram order

Subcommands:
  files      print "name gz_bytes" for the pinned raw files
  listing    check the NCEI Apache listing against the pinned table
  infmissing print a curl config for absent/invalid .inf files (deleting invalid ones)
  infcheck   check every downloaded .inf (size, MD5, record and beam totals)
  check      stream-decode one .all.mb58.gz (gzip CRC + strict datagram framing + 'N' structure)
  selftest   run the parser on synthetic datagram streams (no network, no data)
  build      emit the series

The decompressed stream is never written to disk. Standard library only.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import shutil
import struct
import sys
import tempfile
import zlib
from pathlib import Path

DATASET_ID = "ncei_okeanos_ex1706_em302_n_datagram_beam_pointing_angle_i16"
SERIES_ID = "em302_n_beam_pointing_angle_i16"
NATURAL_RECORD_KIND = "raw_em302_survey_line_file_n_datagram_receive_beams"
NCEI_URL = "https://data.ngdc.noaa.gov/platforms/ocean/ships/okeanos_explorer/EX1706/multibeam/data/version1/MB/em302/"
INF_URL = NCEI_URL + "generated/"
PINS_PATH = Path(__file__).resolve().parent / "pins.tsv"
LINE_RE = re.compile(r"^(\d{4})_(\d{8})_(\d{6})_EX1706_MB\.all\.mb58\.gz$")

EXPECTED_MODEL = 302
EXPECTED_NRX = 432
N_TYPE = 0x4E  # 'N'
R_TYPE = 0x52  # 'R'
STX = 0x02
ETX = 0x03
MIN_LENGTH = 16
MAX_LENGTH = 1 << 22
N_HEADER_FMT = "<HIIHHHHHHfI"  # from STX+2: model, date, time ms, counter, serial, sound speed, Ntx, Nrx, Nvalid, fs, D-scale
N_HEADER_SIZE = 30
N_TX_OFFSET = 32  # from STX
N_TX_SIZE = 24
N_RX_SIZE = 16
N_TRAILER = 4  # spare byte, ETX, checksum
MAX_ABS_ANGLE = 9000  # 90 degrees in 0.01 degree units
INF_TOLERANCE_FRACTION = 0.01
MAX_PRIMARY_BYTES = 1_000_000_000
READ_CHUNK = 1 << 20

assert struct.calcsize(N_HEADER_FMT) == N_HEADER_SIZE


class DecodeError(ValueError):
    pass


# ---------------------------------------------------------------- pins


def load_pins() -> list[dict]:
    rows = []
    for line in PINS_PATH.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        name, gz_bytes, inf_bytes, inf_md5, records, beams = line.split("\t")
        if not LINE_RE.match(name):
            raise SystemExit(f"bad pinned name {name}")
        rows.append(
            {
                "name": name,
                "gz_bytes": int(gz_bytes),
                "inf_name": name[: -len(".gz")] + ".inf",
                "inf_bytes": int(inf_bytes),
                "inf_md5": inf_md5,
                "inf_records": int(records),
                "inf_beams": int(beams),
            }
        )
    rows.sort(key=lambda r: r["name"][5:20])  # chronological (date, time); line number 0161 occurs twice
    return rows


# ---------------------------------------------------------------- gzip + datagram walk


def iter_decompressed(path: Path):
    """Yield decompressed chunks of a (possibly multi-member) gzip file; CRC32/ISIZE checked by zlib."""
    members = 0
    with path.open("rb") as handle:
        d = zlib.decompressobj(31)
        pending = b""
        while True:
            data = pending or handle.read(READ_CHUNK)
            pending = b""
            if not data:
                break
            try:
                out = d.decompress(data)
            except zlib.error as error:
                raise DecodeError(f"{path.name}: gzip error: {error}") from error
            if out:
                yield out
            if d.eof:
                members += 1
                rest = d.unused_data
                if not rest:
                    rest = handle.read(READ_CHUNK)
                    if not rest:
                        return
                if rest[:2] != b"\x1f\x8b":
                    tail = rest + handle.read()
                    if tail.strip(b"\x00"):
                        raise DecodeError(f"{path.name}: {len(tail)} non-gzip trailing bytes after member {members}")
                    return
                d = zlib.decompressobj(31)
                pending = rest
    if not d.eof:
        raise DecodeError(f"{path.name}: truncated gzip stream")


def walk(chunks, label: str, stats: dict):
    """Yield every datagram (bytes from STX to checksum) of a little-endian Kongsberg .all stream.

    Strict: a bad length, STX, ETX, checksum or model is fatal (no resync).
    An incomplete final datagram at end of stream is recorded and skipped."""
    buf = bytearray()
    pos = 0
    offset = 0
    for chunk in chunks:
        if pos:
            del buf[:pos]
            offset += pos
            pos = 0
        buf += chunk
        n = len(buf)
        while n - pos >= 4:
            (length,) = struct.unpack_from("<I", buf, pos)
            if length < MIN_LENGTH or length > MAX_LENGTH:
                raise DecodeError(f"{label}: datagram length {length} out of bounds at byte {offset + pos}")
            if n - pos < 4 + length:
                break
            start = pos + 4
            end = start + length
            if buf[start] != STX or buf[end - 3] != ETX:
                raise DecodeError(f"{label}: bad STX/ETX at byte {offset + pos}")
            (checksum,) = struct.unpack_from("<H", buf, end - 2)
            if sum(buf[start + 1 : end - 3]) & 0xFFFF != checksum:
                raise DecodeError(f"{label}: checksum mismatch (type 0x{buf[start + 1]:02x}) at byte {offset + pos}")
            (model,) = struct.unpack_from("<H", buf, start + 2)
            if model != EXPECTED_MODEL:
                raise DecodeError(f"{label}: model {model} != {EXPECTED_MODEL} at byte {offset + pos}")
            yield bytes(buf[start:end])
            pos = end
    stats["stream_bytes"] = offset + len(buf)
    stats["truncated_tail_bytes"] = len(buf) - pos


def parse_n(g: bytes):
    """Return (header dict, little-endian int16 angle bytes) for one 'N' datagram (STX..checksum)."""
    model, date, time_ms, counter, serial, _ss, ntx, nrx, nvalid, _fs, _dscale = struct.unpack_from(N_HEADER_FMT, g, 2)
    if len(g) != N_TX_OFFSET + N_TX_SIZE * ntx + N_RX_SIZE * nrx + N_TRAILER:
        raise DecodeError(f"N length {len(g)} != 36 + 24*{ntx} + 16*{nrx}")
    if nrx != EXPECTED_NRX:
        raise DecodeError(f"N has Nrx={nrx}, expected {EXPECTED_NRX}")
    if nvalid > nrx or ntx == 0:
        raise DecodeError(f"N has Ntx={ntx}, Nvalid={nvalid} > Nrx={nrx}")
    rx = N_TX_OFFSET + N_TX_SIZE * ntx
    block = g[rx : rx + N_RX_SIZE * nrx]
    angles = bytearray(2 * nrx)
    angles[0::2] = block[0::N_RX_SIZE]
    angles[1::2] = block[1::N_RX_SIZE]
    return {"date": date, "time_ms": time_ms, "counter": counter, "serial": serial, "ntx": ntx, "nvalid": nvalid}, bytes(angles)


def int16_values(payload: bytes) -> list[int]:
    return [v for (v,) in struct.iter_unpack("<h", payload)]


def decode_file(path: Path) -> dict:
    stats: dict = {}
    types: dict[str, int] = {}
    pings = []
    angle_parts = []
    ntx_counts: dict[str, int] = {}
    runtime_counts: dict[str, int] = {}
    serials: dict[str, int] = {}
    runtime = None
    for g in walk(iter_decompressed(path), path.name, stats):
        kind = g[1]
        name = chr(kind) if 32 <= kind < 127 else f"0x{kind:02x}"
        types[name] = types.get(name, 0) + 1
        if kind == R_TYPE:
            if len(g) < 48:
                raise DecodeError(f"{path.name}: short R datagram ({len(g)} bytes)")
            # mode byte at STX+20, beam spacing byte at STX+40 (EM 'R' runtime parameters)
            runtime = f"mode=0x{g[20]:02x}/spacing={g[40]}"
            continue
        if kind != N_TYPE:
            continue
        try:
            header, angles = parse_n(g)
        except DecodeError as error:
            raise DecodeError(f"{path.name}: ping {len(pings)}: {error}") from error
        pings.append(header)
        angle_parts.append(angles)
        key = str(header["ntx"])
        ntx_counts[key] = ntx_counts.get(key, 0) + 1
        rkey = runtime or "none_yet"
        runtime_counts[rkey] = runtime_counts.get(rkey, 0) + 1
        skey = str(header["serial"])
        serials[skey] = serials.get(skey, 0) + 1
    payload = b"".join(angle_parts)
    return {
        "type_counts": dict(sorted(types.items())),
        "pings": pings,
        "payload": payload,
        "ntx_counts": dict(sorted(ntx_counts.items())),
        "runtime_counts": dict(sorted(runtime_counts.items(), key=lambda kv: -kv[1])),
        "serials": serials,
        **stats,
    }


def value_stats(payload: bytes) -> dict:
    counts: dict[int, int] = {}
    for value in int16_values(payload):
        counts[value] = counts.get(value, 0) + 1
    top = max(counts, key=lambda v: (counts[v], -v))
    return {
        "minimum": min(counts),
        "maximum": max(counts),
        "distinct_values": len(counts),
        "top_value": top,
        "top_value_fraction": round(counts[top] / (len(payload) // 2), 6),
    }


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def md5_file(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# ---------------------------------------------------------------- .inf and listing


def parse_inf(text: str) -> dict:
    records = re.search(r"Number of Records:\s+(\d+)", text)
    beams = re.search(r"Bathymetry Data \((\d+) beams\)", text)
    if not records or not beams:
        raise DecodeError("cannot parse .inf record/beam totals")
    return {"records": int(records.group(1)), "beams": int(beams.group(1))}


def command_infcheck(inf_dir: Path) -> None:
    for row in load_pins():
        path = inf_dir / row["inf_name"]
        if not path.is_file() or path.stat().st_size != row["inf_bytes"] or md5_file(path) != row["inf_md5"]:
            raise SystemExit(f"{row['inf_name']}: missing or size/MD5 differs from pin")
        info = parse_inf(path.read_text(encoding="utf-8", errors="replace"))
        if (info["records"], info["beams"]) != (row["inf_records"], row["inf_beams"]) or info["beams"] != EXPECTED_NRX:
            raise SystemExit(f"{row['inf_name']}: parsed totals {info} differ from pin")
    print(f"inf ok: {len(load_pins())} .inf files match their size/MD5 pins, all {EXPECTED_NRX}-beam")


def command_infmissing(inf_dir: Path) -> None:
    for row in load_pins():
        path = inf_dir / row["inf_name"]
        if path.is_file():
            if path.stat().st_size == row["inf_bytes"] and md5_file(path) == row["inf_md5"]:
                continue
            path.unlink()
        print(f'url = "{INF_URL}{row["inf_name"]}"')
        print(f'output = "{path}"')


def listed_bytes(token: str) -> float:
    token = token.strip()
    if token and token[-1] in "KMG":
        return float(token[:-1]) * 1024 ** ("KMG".index(token[-1]) + 1)
    return float(token)


def command_listing(path: Path) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    entries = dict(
        re.findall(
            r'<tr><td><a href="([^"/?][^"]*)">[^<]*</a></td><td align="right">[^<]*</td><td align="right">\s*([^<]*?)\s*</td>',
            text,
        )
    )
    lines = {name for name in entries if LINE_RE.match(name)}
    pins = load_pins()
    missing = sorted({row["name"] for row in pins} - lines)
    if missing:
        raise SystemExit(f"listing lacks {len(missing)} pinned files, e.g. {missing[:5]}")
    for row in pins:
        approx = listed_bytes(entries[row["name"]])
        if abs(approx - row["gz_bytes"]) > max(0.06 * row["gz_bytes"], 1024):
            raise SystemExit(f"listed size {entries[row['name']]} of {row['name']} inconsistent with pinned {row['gz_bytes']}")
    print(f"listing ok: {len(lines)} survey-line files listed (568 expected), all {len(pins)} pinned present with consistent sizes")


# ---------------------------------------------------------------- check / build


def inf_cross_check(row: dict, result: dict) -> int:
    diff = len(result["pings"]) - row["inf_records"]
    if abs(diff) > max(2, INF_TOLERANCE_FRACTION * row["inf_records"]):
        raise DecodeError(f"{row['name']}: {len(result['pings'])} N datagrams vs {row['inf_records']} MB-System .inf records")
    return diff


def command_check(path: Path, name: str) -> None:
    pins = {row["name"]: row for row in load_pins()}
    if name not in pins:
        raise SystemExit(f"{name} is not pinned")
    try:
        result = decode_file(path)
        diff = inf_cross_check(pins[name], result)
    except DecodeError as error:
        raise SystemExit(str(error)) from error
    if not result["pings"]:
        raise SystemExit(f"{name}: no N datagrams")
    print(
        f"{name}: ok pings={len(result['pings'])} inf_diff={diff} ntx={result['ntx_counts']} runtime={result['runtime_counts']} "
        f"tail={result['truncated_tail_bytes']} types={result['type_counts']}"
    )


def command_build(args: argparse.Namespace) -> None:
    out_dir = args.samples_dir / SERIES_ID
    if args.samples_dir.exists():
        shutil.rmtree(args.samples_dir)
    out_dir.mkdir(parents=True)
    rows = []
    reports = []
    total = 0
    seen_pings: dict[tuple, str] = {}
    seen_payloads: set[str] = set()
    runtime_total: dict[str, int] = {}
    ntx_total: dict[str, int] = {}
    for pin in load_pins():
        name = pin["name"]
        path = args.download_dir / name
        if not path.is_file() or path.stat().st_size != pin["gz_bytes"]:
            raise SystemExit(f"missing or wrong-size source {path}; run download.sh first")
        try:
            result = decode_file(path)
            diff = inf_cross_check(pin, result)
        except DecodeError as error:
            raise SystemExit(str(error)) from error
        pings = result["pings"]
        if not pings:
            raise SystemExit(f"{name}: no N datagrams")
        for ping in pings:
            key = (ping["date"], ping["time_ms"], ping["counter"], ping["serial"])
            if key in seen_pings:
                raise SystemExit(f"{name}: ping {key} duplicates one in {seen_pings[key]}")
            seen_pings[key] = name
        payload = result["payload"]
        if len(payload) != 2 * EXPECTED_NRX * len(pings):
            raise SystemExit(f"{name}: bookkeeping mismatch")
        stats = value_stats(payload)
        if stats["distinct_values"] < 50 or stats["top_value_fraction"] > 0.5:
            raise SystemExit(f"{name}: degenerate payload {stats}")
        if max(abs(stats["minimum"]), abs(stats["maximum"])) > MAX_ABS_ANGLE:
            raise SystemExit(f"{name}: angle beyond +-90 degrees {stats}")
        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen_payloads:
            raise SystemExit(f"{name}: duplicate payload")
        seen_payloads.add(digest)
        stem = name.split("_EX1706", 1)[0]
        sample = out_dir / f"{stem}.bin"
        sample.write_bytes(payload)
        total += len(payload)
        for key, value in result["runtime_counts"].items():
            runtime_total[key] = runtime_total.get(key, 0) + value
        for key, value in result["ntx_counts"].items():
            ntx_total[key] = ntx_total.get(key, 0) + value
        time_reversals = sum(1 for a, b in zip(pings, pings[1:]) if (b["date"], b["time_ms"]) < (a["date"], a["time_ms"]))
        rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": sample.relative_to(args.data_root).as_posix(),
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(payload),
                "value_count": len(payload) // 2,
                "sample_axes": ["ping_beam"],
                "natural_record_kind": NATURAL_RECORD_KIND,
                "role": "primary",
                "source_file": name,
                "source_url": NCEI_URL + name,
                "source_size_bytes": pin["gz_bytes"],
                "source_sha256": sha256_file(path),
                "pings": len(pings),
                "beams_per_ping": EXPECTED_NRX,
                "first_ping": [pings[0]["date"], pings[0]["time_ms"], pings[0]["counter"]],
                "last_ping": [pings[-1]["date"], pings[-1]["time_ms"], pings[-1]["counter"]],
                "sha256": digest,
                **stats,
            }
        )
        reports.append(
            {
                "source_file": name,
                "datagram_type_counts": result["type_counts"],
                "decompressed_bytes": result["stream_bytes"],
                "truncated_tail_bytes": result["truncated_tail_bytes"],
                "n_pings": len(pings),
                "inf_records": pin["inf_records"],
                "n_minus_inf_records": diff,
                "ntx_counts": result["ntx_counts"],
                "runtime_mode_counts": result["runtime_counts"],
                "serials": result["serials"],
                "nvalid_total": sum(p["nvalid"] for p in pings),
                "time_reversals": time_reversals,
                "stats": stats,
            }
        )
        print(
            f"{name}: pings={len(pings)} inf_diff={diff} ntx={result['ntx_counts']} runtime={result['runtime_counts']} "
            f"tail={result['truncated_tail_bytes']} range=[{stats['minimum']},{stats['maximum']}] distinct={stats['distinct_values']}",
            flush=True,
        )
    if total > MAX_PRIMARY_BYTES:
        raise SystemExit(f"primary bytes {total} exceed {MAX_PRIMARY_BYTES}")
    args.index.parent.mkdir(parents=True, exist_ok=True)
    with args.index.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "files": len(rows),
        "pings": sum(r["pings"] for r in rows),
        "sample_count": len(rows),
        "total_size_bytes": total,
        "value_count": total // 2,
        "runtime_mode_ping_counts": dict(sorted(runtime_total.items(), key=lambda kv: -kv[1])),
        "ntx_ping_counts": dict(sorted(ntx_total.items())),
        "per_file": reports,
    }
    args.stats.parent.mkdir(parents=True, exist_ok=True)
    args.stats.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "per_file"}, sort_keys=True))


# ---------------------------------------------------------------- self-test


def synth_datagram(kind: int, body: bytes, model: int = EXPECTED_MODEL, bad_checksum: bool = False) -> bytes:
    inner = bytes([kind]) + struct.pack("<H", model) + body
    checksum = (sum(inner) + (1 if bad_checksum else 0)) & 0xFFFF
    payload = bytes([STX]) + inner + bytes([ETX]) + struct.pack("<H", checksum)
    return struct.pack("<I", len(payload)) + payload


def synth_n(counter, time_ms, angles, ntx=8, nrx=None, serial=101):
    nrx = len(angles) if nrx is None else nrx
    header = struct.pack("<IIHHHHHHfI", 20170720, time_ms, counter, serial, 15404, ntx, nrx, nrx - 3, 590.3, 20000)
    tx = b"".join(struct.pack("<hHfffHBBf", 10 * i, 0, 0.01, 0.0, 26000.0, 50, 0, i, 900.0) for i in range(ntx))
    rx = b"".join(struct.pack("<hBBHBbfhbB", a, 1, 0x81 if i % 7 == 0 else 1, 30, 20, 0, 1.5, -300, 0, 0) for i, a in enumerate(angles))
    return synth_datagram(N_TYPE, header + tx + rx + b"\x00")


def synth_r(mode=0x24, spacing=3):
    body = struct.pack("<IIHH", 20170720, 0, 1, 101) + bytes([0, 0, 0, 0, mode, 0]) + b"\x00" * 18 + bytes([spacing]) + b"\x00" * 9
    return synth_datagram(R_TYPE, body)


def command_selftest(_args) -> None:
    import random

    assert struct.calcsize("<hHfffHBBf") == N_TX_SIZE and struct.calcsize("<hBBHBbfhbB") == N_RX_SIZE
    rng = random.Random(1706)
    stream = bytearray()
    expect = bytearray()
    stream += synth_datagram(ord("I"), struct.pack("<IIHH", 20170720, 0, 1, 101) + b"WLZ=1.9," + b"\0")
    stream += synth_r()
    for i in range(25):
        start = rng.randrange(3000, 6500)
        angles = [max(-9000, start - j * rng.randrange(10, 31)) for j in range(EXPECTED_NRX)]
        stream += synth_datagram(ord("n"), bytes(rng.randrange(256) for _ in range(rng.randrange(20, 400))))
        if i == 12:
            stream += synth_r(0x64, 1)
        stream += synth_n(16000 + i, 1000 * i, angles, ntx=8 if i < 20 else 6)
        expect += struct.pack(f"<{EXPECTED_NRX}h", *angles)

    def run(data: bytes, chunk=None, multi=False) -> dict:
        global READ_CHUNK
        saved = READ_CHUNK
        if chunk:
            READ_CHUNK = chunk
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "synth.all.mb58.gz"
                if multi:
                    cut = len(data) // 3
                    path.write_bytes(gzip.compress(bytes(data[:cut])) + gzip.compress(bytes(data[cut:])))
                else:
                    path.write_bytes(gzip.compress(bytes(data)))
                return decode_file(path)
        finally:
            READ_CHUNK = saved

    for chunk in (None, 997, 65536):
        for multi in (False, True):
            result = run(stream, chunk, multi)
            assert result["payload"] == bytes(expect), (chunk, multi)
            assert len(result["pings"]) == 25 and result["truncated_tail_bytes"] == 0
            assert result["ntx_counts"] == {"6": 5, "8": 20}, result["ntx_counts"]
            assert result["runtime_counts"] == {"mode=0x24/spacing=3": 12, "mode=0x64/spacing=1": 13}, result["runtime_counts"]
    # truncated final datagram -> recorded, not emitted
    result = run(stream + synth_n(1, 1, [1] * EXPECTED_NRX)[:-9])
    assert result["payload"] == bytes(expect) and result["truncated_tail_bytes"] > 0
    # fatal cases
    nd = synth_n(9, 9, list(range(EXPECTED_NRX)))
    bad_ck = bytearray(nd)
    bad_ck[60] ^= 0x01
    bad_etx = bytearray(nd)
    bad_etx[-3] = 0x04
    cases = {
        "checksum": stream + bad_ck,
        "etx": stream + bad_etx,
        "junk": stream[:50] + b"\x00\x01" + stream[50:],
        "model": stream + synth_datagram(ord("P"), b"\0" * 20, model=710),
        "nrx": stream + synth_n(9, 9, list(range(288))),
        "length": stream + synth_datagram(N_TYPE, struct.pack("<IIHHHHHHfI", 1, 1, 1, 101, 1, 8, 432, 1, 1.0, 1) + b"\0" * 40),
    }
    for label, data in cases.items():
        try:
            run(data)
        except DecodeError:
            continue
        raise AssertionError(f"{label} violation not rejected")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "t.gz"
        path.write_bytes(gzip.compress(bytes(stream))[:-20])
        try:
            decode_file(path)
        except DecodeError:
            pass
        else:
            raise AssertionError("truncated gzip not rejected")
        corrupt = bytearray(gzip.compress(bytes(stream)))
        corrupt[-6] ^= 0xFF  # CRC32 trailer
        path.write_bytes(bytes(corrupt))
        try:
            decode_file(path)
        except DecodeError:
            pass
        else:
            raise AssertionError("gzip CRC error not rejected")
    stats = value_stats(bytes(expect))
    assert stats["minimum"] < 0 < stats["maximum"]
    pins = load_pins()
    assert len(pins) == 60 and len({p["name"] for p in pins}) == 60
    print("selftest ok: header offsets, Ntx skip, angle extraction, R mode tally, multi-member gzip, chunking, truncated tail; checksum/ETX/junk/model/Nrx/length/gzip rejection")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("files")
    listing = sub.add_parser("listing")
    listing.add_argument("path", type=Path)
    infmissing = sub.add_parser("infmissing")
    infmissing.add_argument("inf_dir", type=Path)
    infcheck = sub.add_parser("infcheck")
    infcheck.add_argument("inf_dir", type=Path)
    check = sub.add_parser("check")
    check.add_argument("path", type=Path)
    check.add_argument("--name", required=True)
    sub.add_parser("selftest")
    build = sub.add_parser("build")
    build.add_argument("--download-dir", type=Path, required=True)
    build.add_argument("--samples-dir", type=Path, required=True)
    build.add_argument("--index", type=Path, required=True)
    build.add_argument("--stats", type=Path, required=True)
    build.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "files":
        for row in load_pins():
            print(f"{row['name']} {row['gz_bytes']}")
    elif args.command == "listing":
        command_listing(args.path)
    elif args.command == "infmissing":
        command_infmissing(args.inf_dir)
    elif args.command == "infcheck":
        command_infcheck(args.inf_dir)
    elif args.command == "check":
        command_check(args.path, args.name)
    elif args.command == "selftest":
        command_selftest(args)
    else:
        command_build(args)


if __name__ == "__main__":
    sys.exit(main())
