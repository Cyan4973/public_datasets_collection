#!/usr/bin/env python3
"""Helpers for the USGS Erda 92-2 / 92-4 digitized analog boomer SEG-Y recipe.

Pure standard library. Subcommands:

  check-metadata FILE SHA256          FGDC metadata identity + public-domain phrases
  check-range HEADERS FROM END BYTES  206 Content-Range of one range chunk
  check-tail TAIL HEADERS ARCHIVE_BYTES CD_OFFSET CD_SIZE CD_SHA256
                                      archive identity via its central directory
  derive --tail ARCHIVE=TAIL ... --sources SOURCES
                                      re-derive the selection from both central
                                      directories and compare with sources.tsv
  check-member RANGE_FILE MEMBER      stream-inflate one fetched member range and
                                      validate ZIP + CRC32 + SEG-Y structure
  build --data-root DIR --sources SOURCES
                                      emit one uint8 sample per SEG-Y line + index
  selftest                            synthetic ZIP/SEG-Y round trip

SEG-Y facts used (rev 0, Chesapeake Technology Image to SEG-Y V2.2): 3200-byte
EBCDIC textual header, 400-byte big-endian binary header (sample interval at
file offset 3216, ns at 3220, format code at 3224; rev at 3500, fixed-length
flag at 3502, extended-textual-header count at 3504), then traces of a
240-byte header plus ns big-endian int16 samples (format code 3). Every stored
sample is the scan pixel grey level times 128, so pixel = v >> 7 exactly.
"""
from __future__ import annotations

import argparse
import binascii
import collections
import hashlib
import json
import os
import re
import struct
import sys
import zlib
from pathlib import Path

DATASET_ID = "usgs_spcmsc_erda92_digitized_analog_boomer_profile_u8"
SERIES_ID = "boomer_scan_grey_u8"
TEXT_BYTES = 3200
BIN_BYTES = 400
FILE_HEADER = TEXT_BYTES + BIN_BYTES
TRACE_HEADER = 240
INFLATE_CHUNK = 1 << 20

# Regime guard: the background-removed Erda 92 scans have mode 0 on every
# probed line (zero share 58-94% on 1 MB prefixes). The paper-texture regime
# (e.g. Erda 91-3, a different release) has mode ~37 and almost no zeros.
MIN_ZERO_SHARE = 0.40
MIN_DISTINCT = 64

# translate tables for the exact int16 (pixel*128, big-endian) -> uint8 narrowing
HI_DOUBLE = bytes(((2 * x) & 0xFF) for x in range(256))      # hi byte = pixel >> 1
LO_BIT = bytes((1 if x == 0x80 else 0) for x in range(256))  # lo byte = (pixel & 1) << 7
HI_ALLOWED_DELETE = bytes(range(128))                         # hi must be 0..127 (v >= 0)
LO_ALLOWED_DELETE = b"\x00\x80"                               # lo must be 0x00 or 0x80 (v % 128 == 0)

SOURCE_COLUMNS = ["archive", "member", "local_header_offset", "range_end", "compressed_size",
                  "uncompressed_size", "crc32", "dt_us", "ns", "traces", "u8_bytes"]
CD_COLUMNS = SOURCE_COLUMNS[:7]
SELECT_COUNT = 13


def fail(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def read_sources(path: str) -> list[dict]:
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    if header != SOURCE_COLUMNS:
        fail(f"unexpected sources.tsv header {header}")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        values = line.split("\t")
        row = dict(zip(header, values))
        for key in header[2:]:
            row[key] = int(row[key])
        rows.append(row)
    return rows


# ---------------------------------------------------------------- metadata

def cmd_check_metadata(args) -> None:
    data = Path(args.file).read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    if digest != args.sha256:
        fail(f"metadata sha256 {digest} != pinned {args.sha256}")
    text = data.decode("utf-8", "replace")
    for phrase in ("These data are held in the public domain",
                   "Public domain data from the U.S. Government are freely redistributable",
                   "doi:10.5066/F7RV0N0X", "Image to SEG-Y", "Huntec"):
        norm = re.sub(r"\s+", " ", text)
        if phrase.lower() not in norm.lower():
            fail(f"metadata lacks phrase {phrase!r}")
    print(f"metadata ok sha256={digest} bytes={len(data)}")


# ---------------------------------------------------------------- HTTP ranges

def parse_content_range(headers_path: str) -> tuple[int, int, int]:
    text = Path(headers_path).read_text(encoding="latin-1")
    blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip()]
    if not blocks:
        fail(f"empty headers {headers_path}")
    last = blocks[-1]
    status = last.splitlines()[0]
    if " 206" not in status:
        fail(f"expected HTTP 206, got {status!r}")
    m = re.search(r"(?im)^content-range:\s*bytes\s+(\d+)-(\d+)/(\d+)\s*$", last)
    if not m:
        fail("missing Content-Range")
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


def cmd_check_range(args) -> None:
    start, end, _total = parse_content_range(args.headers)
    if start != args.start or end > args.end or end - start + 1 != args.bytes:
        print(f"bad range: got {start}-{end} ({args.bytes} B), wanted from {args.start} to <= {args.end}",
              file=sys.stderr)
        sys.exit(1)


# ---------------------------------------------------------------- ZIP central directory

def parse_central_directory(blob: bytes, base: int) -> list[dict]:
    """Parse a classic (non-ZIP64) central directory found in an archive tail."""
    eocd = blob.rfind(b"PK\x05\x06")
    if eocd < 0:
        fail("no end-of-central-directory record")
    entries, cd_size, cd_offset = struct.unpack("<HII", blob[eocd + 10:eocd + 20])
    if blob.rfind(b"PK\x06\x07") >= 0:
        fail("unexpected ZIP64 locator")
    pos = cd_offset - base
    if pos < 0:
        fail("tail does not contain the whole central directory")
    out = []
    for _ in range(entries):
        if blob[pos:pos + 4] != b"PK\x01\x02":
            fail("bad central directory signature")
        (_ver, _need, flag, method, _t, _d, crc, csize, usize, nlen, elen, clen,
         _disk, _ia, _ea, lho) = struct.unpack("<HHHHHHIIIHHHHHII", blob[pos + 4:pos + 46])
        name = blob[pos + 46:pos + 46 + nlen].decode("cp437")
        out.append({"member": name, "flag": flag, "method": method, "crc32": crc,
                    "compressed_size": csize, "uncompressed_size": usize, "local_header_offset": lho})
        pos += 46 + nlen + elen + clen
    return out


def tail_info(tail: str, archive_bytes: int) -> tuple[bytes, int]:
    blob = Path(tail).read_bytes()
    return blob, archive_bytes - len(blob)


def cmd_check_tail(args) -> None:
    _s, end, total = parse_content_range(args.headers)
    if total != args.archive_bytes or end != args.archive_bytes - 1:
        fail(f"archive size changed: Content-Range total {total}, pinned {args.archive_bytes}")
    blob, base = tail_info(args.tail, args.archive_bytes)
    cd = blob[args.cd_offset - base:args.cd_offset - base + args.cd_size]
    digest = hashlib.sha256(cd).hexdigest()
    if len(cd) != args.cd_size or digest != args.cd_sha256:
        fail(f"central directory sha256 {digest} != pinned {args.cd_sha256}")
    entries = parse_central_directory(blob, base)
    print(f"central directory ok entries={len(entries)} sha256={digest}")


def derive_rows(tails: dict[str, tuple[str, int]]) -> list[dict]:
    segs = []
    for archive, (tail, size) in tails.items():
        blob, base = tail_info(tail, size)
        entries = sorted(parse_central_directory(blob, base), key=lambda e: e["local_header_offset"])
        cd_offset = struct.unpack("<I", blob[blob.rfind(b"PK\x05\x06") + 16:][:4])[0]
        for i, e in enumerate(entries):
            nxt = entries[i + 1]["local_header_offset"] if i + 1 < len(entries) else cd_offset
            e = dict(e, archive=archive, range_end=nxt - 1)
            if e["member"].endswith(".seg"):
                if e["method"] != 8 or e["flag"] & 0x0009:
                    fail(f"{e['member']}: unsupported method/flags {e['method']}/{e['flag']}")
                segs.append(e)
    segs.sort(key=lambda e: e["member"].encode())
    n = len(segs)
    # evenly spaced by sorted member name: index floor((i + 0.5) * n / N)
    return [segs[(2 * i + 1) * n // (2 * SELECT_COUNT)] for i in range(SELECT_COUNT)], n


def cmd_derive(args) -> None:
    tails = {}
    for spec in args.tail:
        archive, rest = spec.split("=", 1)
        tail, size = rest.rsplit(":", 1)
        tails[archive] = (tail, int(size))
    derived, n = derive_rows(tails)
    pinned = read_sources(args.sources)
    if n != args.expect_seg:
        fail(f"{n} .seg members in the central directories, expected {args.expect_seg}")
    if len(derived) != len(pinned):
        fail("selection length mismatch")
    for d, p in zip(derived, pinned):
        for key in CD_COLUMNS:
            if str(d[key]) != str(p[key]):
                fail(f"selection drift for {p['member']}: {key} derived {d[key]} pinned {p[key]}")
    print(f"selection ok: {len(pinned)} of {n} .seg members match sources.tsv")


# ---------------------------------------------------------------- member streaming

def iter_member(range_path: str, row: dict):
    """Yield inflated chunks of one member range, validating ZIP framing + CRC."""
    with open(range_path, "rb") as fh:
        head = fh.read(30)
        if len(head) != 30 or head[:4] != b"PK\x03\x04":
            fail(f"{row['member']}: bad local header")
        _v, flag, method, _t, _d, crc, csize, usize, nlen, elen = struct.unpack("<HHHHHIIIHH", head[4:30])
        name = fh.read(nlen).decode("cp437")
        fh.read(elen)
        if name != row["member"] or method != 8 or flag & 0x0009:
            fail(f"{row['member']}: local header mismatch ({name}, method {method}, flag {flag})")
        if (crc, csize, usize) != (row["crc32"], row["compressed_size"], row["uncompressed_size"]):
            fail(f"{row['member']}: local header sizes/CRC differ from pins")
        remaining = row["compressed_size"]
        data_end = 30 + nlen + elen + remaining
        expected_file = row["range_end"] - row["local_header_offset"] + 1
        if os.path.getsize(range_path) != expected_file or data_end != expected_file:
            fail(f"{row['member']}: range file size {os.path.getsize(range_path)} != {expected_file}")
        inflater = zlib.decompressobj(-15)
        crc_run = 0
        total = 0
        while remaining:
            comp = fh.read(min(INFLATE_CHUNK, remaining))
            if not comp:
                fail(f"{row['member']}: truncated deflate stream")
            remaining -= len(comp)
            out = inflater.decompress(comp)
            if out:
                crc_run = binascii.crc32(out, crc_run)
                total += len(out)
                yield out
        out = inflater.flush()
        if out:
            crc_run = binascii.crc32(out, crc_run)
            total += len(out)
            yield out
        if not inflater.eof or inflater.unused_data:
            fail(f"{row['member']}: deflate stream does not end exactly at compressed_size")
        if total != row["uncompressed_size"] or crc_run != row["crc32"]:
            fail(f"{row['member']}: inflated size/CRC mismatch ({total}, {crc_run})")


def check_file_header(head: bytes, row: dict) -> dict:
    text = head[:TEXT_BYTES].decode("cp500", "replace")
    if "Image to SEG-Y" not in text or "Chesapeake" not in text:
        fail(f"{row['member']}: textual header is not Chesapeake Image to SEG-Y")
    b = head[TEXT_BYTES:FILE_HEADER]
    dt, _dto, ns, _nso, fmt = struct.unpack(">HHHHH", b[16:26])
    rev, fixed, ext = struct.unpack(">Hhh", b[300:306])
    if fmt != 3:
        fail(f"{row['member']}: format code {fmt} != 3 (int16)")
    if ext != 0:
        fail(f"{row['member']}: extended textual headers present ({ext})")
    if fixed != 0 or rev != 0:
        fail(f"{row['member']}: unexpected revision/fixed-length flags {rev}/{fixed}")
    if ns != row["ns"] or dt != row["dt_us"]:
        fail(f"{row['member']}: ns/dt {ns}/{dt} != pinned {row['ns']}/{row['dt_us']}")
    if FILE_HEADER + row["traces"] * (TRACE_HEADER + 2 * ns) != row["uncompressed_size"]:
        fail(f"{row['member']}: size != 3600 + n*(240 + 2*ns)")
    return {"ns": ns, "dt_us": dt, "text_line1": text[:80].strip()}


def iter_traces(range_path: str, row: dict):
    """Yield (file_header_info, None) first, then raw trace (header, samples) pairs."""
    buf = bytearray()
    stream = iter_member(range_path, row)
    while len(buf) < FILE_HEADER:
        buf += next(stream)
    info = check_file_header(bytes(buf[:FILE_HEADER]), row)
    yield info, None
    del buf[:FILE_HEADER]
    ns = row["ns"]
    tlen = TRACE_HEADER + 2 * ns
    count = 0
    for chunk in _prepend(b"", stream):
        buf += chunk
        k = len(buf) // tlen
        for t in range(k):
            off = t * tlen
            yield bytes(buf[off:off + TRACE_HEADER]), bytes(buf[off + TRACE_HEADER:off + tlen])
        count += k
        del buf[:k * tlen]
    if buf:
        fail(f"{row['member']}: {len(buf)} trailing bytes after last whole trace")
    if count != row["traces"]:
        fail(f"{row['member']}: {count} traces != pinned {row['traces']}")


def _prepend(first: bytes, stream):
    """Yield `first` (possibly empty) before the rest, so bytes already buffered
    after the file header are drained even when the stream has no more chunks."""
    yield first
    yield from stream


def narrow_trace(samples: bytes, member: str, index: int) -> bytes:
    """Exact int16 (pixel*128, big-endian) -> uint8 pixel, with range checks."""
    hi = samples[0::2]
    lo = samples[1::2]
    if hi.translate(None, HI_ALLOWED_DELETE) or lo.translate(None, LO_ALLOWED_DELETE):
        fail(f"{member}: trace {index} has a sample that is negative or not a multiple of 128")
    a = int.from_bytes(hi.translate(HI_DOUBLE), "big")
    b = int.from_bytes(lo.translate(LO_BIT), "big")
    return (a | b).to_bytes(len(hi), "big")


def cmd_check_member(args) -> None:
    rows = {r["member"]: r for r in read_sources(args.sources)}
    row = rows.get(args.member) or fail(f"{args.member} not in sources.tsv")
    traces = 0
    info = None
    for th, samples in iter_traces(args.range_file, row):
        if samples is None:
            info = th
            continue
        tns = struct.unpack(">H", th[114:116])[0]
        if tns not in (0, row["ns"]):
            fail(f"{row['member']}: trace {traces} header ns {tns} != {row['ns']}")
        traces += 1
    print(f"member ok {row['member']} traces={traces} ns={info['ns']} dt={info['dt_us']}us '{info['text_line1']}'")


# ---------------------------------------------------------------- build

def cmd_build(args) -> None:
    data_root = Path(args.data_root)
    rows = read_sources(args.sources)
    range_dir = data_root / "downloads" / DATASET_ID / "members"
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (sample_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    keep = {Path(r["member"]).stem + ".bin" for r in rows}
    for stale in sample_dir.glob("*.bin"):
        if stale.name not in keep:
            stale.unlink()
    records = []
    for row in rows:
        member = row["member"]
        out_path = sample_dir / (Path(member).stem + ".bin")
        tmp = out_path.with_suffix(".bin.part")
        hist = collections.Counter()
        sha = hashlib.sha256()
        written = 0
        traces = 0
        bad_tns = 0
        with open(tmp, "wb") as out:
            for th, samples in iter_traces(str(range_dir / f"{member}.zip-range"), row):
                if samples is None:
                    continue
                tns = struct.unpack(">H", th[114:116])[0]
                if tns not in (0, row["ns"]):
                    bad_tns += 1
                u8 = narrow_trace(samples, member, traces)
                hist.update(u8)
                sha.update(u8)
                out.write(u8)
                written += len(u8)
                traces += 1
        if bad_tns:
            fail(f"{member}: {bad_tns} trace headers disagree with ns")
        if written != row["u8_bytes"] or written != row["traces"] * row["ns"]:
            fail(f"{member}: wrote {written} bytes, expected {row['u8_bytes']}")
        zero_share = hist[0] / written
        mode = hist.most_common(1)[0][0]
        if mode != 0 or zero_share < MIN_ZERO_SHARE:
            fail(f"{member}: not the background-removed regime (mode {mode}, zero share {zero_share:.3f})")
        if len(hist) < MIN_DISTINCT:
            fail(f"{member}: only {len(hist)} distinct grey levels")
        os.replace(tmp, out_path)
        rec = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out_path.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": written,
            "value_count": written,
            "shape": [row["traces"], row["ns"]],
            "axes": ["trace_scan_column", "sample_chart_row_two_way_time"],
            "source_archive": row["archive"],
            "source_member": member,
            "source_crc32": row["crc32"],
            "segy_dt_us": row["dt_us"],
            "min": min(hist),
            "max": max(hist),
            "distinct_values": len(hist),
            "zero_share": round(zero_share, 6),
            "share_255": round(hist[255] / written, 6),
            "sha256": sha.hexdigest(),
        }
        records.append(rec)
        print(f"built {out_path.name} traces={traces} ns={row['ns']} bytes={written} "
              f"zero={zero_share:.3f} distinct={len(hist)}", flush=True)
    index_path = index_dir / "samples.jsonl"
    tmp_index = index_path.with_suffix(".jsonl.part")
    with open(tmp_index, "w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    os.replace(tmp_index, index_path)
    total = sum(r["sample_size_bytes"] for r in records)
    (filt_dir / "build_stats.json").write_text(json.dumps(
        {"samples": len(records), "total_bytes": total}, indent=1), encoding="utf-8")
    print(f"index {index_path} samples={len(records)} total_bytes={total}")


# ---------------------------------------------------------------- self-test

def cmd_selftest(_args) -> None:
    import random
    import tempfile
    rng = random.Random(7)
    ns, ntr = 37, 11
    pixels = [[0 if rng.random() < 0.6 else rng.randrange(256) for _ in range(ns)] for _ in range(ntr)]
    pixels[0][0] = 255
    pixels[0][1] = 1
    text = ("C 1 Converted X.tif to SEG-Y".ljust(80) +
            "C 2 Image to SEG-Y V2.2: Is a product of Chesapeake Technology, Inc.".ljust(80)).ljust(3200)
    binh = bytearray(400)
    struct.pack_into(">HHHHH", binh, 16, 61, 0, ns, 0, 3)
    seg = bytearray(text.encode("cp500")) + binh
    for t in range(ntr):
        th = bytearray(240)
        struct.pack_into(">H", th, 114, ns)
        seg += th + struct.pack(f">{ns}h", *[p * 128 for p in pixels[t]])
    comp = zlib.compressobj(9, zlib.DEFLATED, -15)
    payload = comp.compress(bytes(seg)) + comp.flush()
    crc = binascii.crc32(bytes(seg))
    name = b"syn.seg"
    local = b"PK\x03\x04" + struct.pack("<HHHHHIIIHH", 20, 0, 8, 0, 0, crc, len(payload), len(seg), len(name), 0)
    rng_bytes = local + name + payload
    row = {"member": "syn.seg", "crc32": crc, "compressed_size": len(payload), "uncompressed_size": len(seg),
           "local_header_offset": 1000, "range_end": 1000 + len(rng_bytes) - 1, "ns": ns, "dt_us": 61,
           "traces": ntr, "u8_bytes": ns * ntr}
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "syn.zip-range"
        p.write_bytes(rng_bytes)
        global INFLATE_CHUNK
        saved = INFLATE_CHUNK
        want = bytes(v for tr in pixels for v in tr)
        for chunk in (saved, 7, 100, 4096):
            INFLATE_CHUNK = chunk
            got = bytearray()
            for i, (th, samples) in enumerate(iter_traces(str(p), row)):
                if samples is None:
                    continue
                got += narrow_trace(samples, "syn", i)
            assert bytes(got) == want, f"narrowing mismatch at inflate chunk {chunk}"
        INFLATE_CHUNK = saved
        # rejection: a sample that is not a multiple of 128 must fail
        try:
            narrow_trace(struct.pack(">2h", 128, 129), "syn", 0)
        except SystemExit:
            pass
        else:
            raise AssertionError("non-multiple of 128 accepted")
        try:
            narrow_trace(struct.pack(">2h", -128, 0), "syn", 0)
        except SystemExit:
            pass
        else:
            raise AssertionError("negative sample accepted")
    print("selftest ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-metadata"); p.add_argument("file"); p.add_argument("sha256")
    p.set_defaults(fn=cmd_check_metadata)
    p = sub.add_parser("check-range"); p.add_argument("headers"); p.add_argument("start", type=int)
    p.add_argument("end", type=int); p.add_argument("bytes", type=int); p.set_defaults(fn=cmd_check_range)
    p = sub.add_parser("check-tail"); p.add_argument("tail"); p.add_argument("headers")
    p.add_argument("archive_bytes", type=int); p.add_argument("cd_offset", type=int)
    p.add_argument("cd_size", type=int); p.add_argument("cd_sha256"); p.set_defaults(fn=cmd_check_tail)
    p = sub.add_parser("derive"); p.add_argument("--tail", action="append", required=True,
                                                 help="ARCHIVE=TAILFILE:ARCHIVE_BYTES")
    p.add_argument("--sources", required=True); p.add_argument("--expect-seg", type=int, default=99)
    p.set_defaults(fn=cmd_derive)
    p = sub.add_parser("check-member"); p.add_argument("range_file"); p.add_argument("member")
    p.add_argument("--sources", required=True); p.set_defaults(fn=cmd_check_member)
    p = sub.add_parser("build"); p.add_argument("--data-root", required=True)
    p.add_argument("--sources", required=True); p.set_defaults(fn=cmd_build)
    p = sub.add_parser("selftest"); p.set_defaults(fn=cmd_selftest)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
