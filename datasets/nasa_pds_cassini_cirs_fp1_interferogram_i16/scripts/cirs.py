#!/usr/bin/env python3
"""Cassini CIRS IFGM (TSDR V4.0) helpers: DAT index, FP1 selection, range plans,
strict multipart/byteranges parsing, and extraction of FP1 VAX records.

Pure standard library. Subcommands (used by download.sh):
  plan <dat> <var_size>                         -> one line per request chunk: "<idx> <curl range spec>"
  extract <hdr> <body> <dat> <var_size> <idx> <out>
                                                -> validate one HTTP response and write the
                                                   chunk's FP1 records verbatim (lead word,
                                                   int16 data, trailer word) in DAT order
  assemble <dat> <var_size> <out> <chunk>...    -> concatenate chunk files, re-validate, print sha256
  checkfp1 <dat> <fp1var>                       -> re-validate an assembled FP1 record file
  selftest                                      -> synthetic round trip of every parser
"""
import hashlib
import re
import struct
import sys

ROW_BYTES = 11
FP1_DET = 0
NPTS_MIN, NPTS_MAX = 2700, 3000
MAX_PARTS_PER_REQUEST = 80


class FormatError(Exception):
    pass


def parse_dat(data, var_size=None):
    """Rows (scet, det, npts, ptr) of an IFGM .DAT table; checks the VAR record chain."""
    if len(data) == 0 or len(data) % ROW_BYTES:
        raise FormatError(f"DAT size {len(data)} is not a positive multiple of {ROW_BYTES}")
    rows = [struct.unpack_from("<IbhI", data, i) for i in range(0, len(data), ROW_BYTES)]
    pos = 0
    prev = None
    for scet, det, npts, ptr in rows:
        if ptr != pos:
            raise FormatError(f"VAR chain broken at scet={scet} det={det}: ptr {ptr} != {pos}")
        if npts <= 0:
            raise FormatError(f"non-positive NPTS {npts} at scet={scet} det={det}")
        key = (scet, det)
        if prev is not None and key <= prev:
            raise FormatError(f"DAT primary key (SCET, DET) not strictly increasing at {key}")
        prev = key
        pos = ptr + 4 + 2 * npts
    if var_size is not None and pos != var_size:
        raise FormatError(f"VAR chain end {pos} != VAR size {var_size}")
    return rows


def kept_rows(rows):
    """FP1 (DET 0) full-resolution interferograms, in DAT (SCET) order."""
    return [r for r in rows if r[1] == FP1_DET and NPTS_MIN <= r[2] <= NPTS_MAX]


def record_span(row):
    return row[3], row[3] + 4 + 2 * row[2]  # [start, end)


def plan_chunks(kept):
    """Split kept records into balanced request chunks of coalesced byte ranges.

    Returns list of chunks; each chunk = list of (start, end_exclusive, [rows]).
    Adjacent records are coalesced into one range (Apache would merge them anyway).
    """
    ranges = []
    for row in kept:
        s, e = record_span(row)
        if ranges and ranges[-1][1] == s:
            ranges[-1][1] = e
            ranges[-1][2].append(row)
        else:
            ranges.append([s, e, [row]])
    if not ranges:
        return []
    n_chunks = -(-len(ranges) // MAX_PARTS_PER_REQUEST)
    base, extra = divmod(len(ranges), n_chunks)
    chunks, i = [], 0
    for c in range(n_chunks):
        size = base + (1 if c < extra else 0)
        chunks.append([tuple(r) for r in ranges[i:i + size]])
        i += size
    return chunks


def range_spec(chunk):
    return ",".join(f"{s}-{e - 1}" for s, e, _ in chunk)


def last_http_block(header_text):
    blocks = [b for b in re.split(r"\r?\n\r?\n", header_text) if b.strip()]
    blocks = [b for b in blocks if b.lstrip().upper().startswith("HTTP/")]
    if not blocks:
        raise FormatError("no HTTP status block in headers")
    block = blocks[-1]
    lines = block.strip().splitlines()
    m = re.match(r"HTTP/\S+\s+(\d{3})", lines[0])
    if not m:
        raise FormatError(f"bad status line {lines[0]!r}")
    fields = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            fields[k.strip().lower()] = v.strip()
    return int(m.group(1)), fields


CR_RE = re.compile(r"^bytes (\d+)-(\d+)/(\d+)$")


def parse_content_range(value, var_size):
    m = CR_RE.match(value.strip())
    if not m:
        raise FormatError(f"bad Content-Range {value!r}")
    a, b, total = map(int, m.groups())
    if total != var_size:
        raise FormatError(f"Content-Range total {total} != pinned VAR size {var_size}")
    return a, b + 1


def parse_response(header_text, body, chunk, var_size):
    """Return {start: bytes} for each requested range; strict validation."""
    status, fields = last_http_block(header_text)
    if status != 206:
        raise FormatError(f"HTTP status {status}, expected 206")
    wanted = {(s, e) for s, e, _ in chunk}
    if "content-length" in fields and int(fields["content-length"]) != len(body):
        raise FormatError(f"body length {len(body)} != Content-Length {fields['content-length']}")
    ctype = fields.get("content-type", "")
    parts = {}
    if len(chunk) == 1 and not ctype.lower().startswith("multipart/"):
        s, e = parse_content_range(fields.get("content-range", ""), var_size)
        if (s, e) not in wanted or len(body) != e - s:
            raise FormatError("single-range response does not match request")
        parts[s] = body
        return parts
    m = re.match(r'multipart/byteranges;\s*boundary="?([^";]+)"?', ctype, re.I)
    if not m:
        raise FormatError(f"expected multipart/byteranges, got {ctype!r}")
    delim = b"--" + m.group(1).encode("ascii")
    pos = 0
    while body.startswith(b"\r\n", pos):
        pos += 2
    while True:
        if not body.startswith(delim, pos):
            raise FormatError(f"missing boundary at offset {pos}")
        pos += len(delim)
        if body.startswith(b"--", pos):
            pos += 2
            if body[pos:].strip(b"\r\n") != b"":
                raise FormatError("trailing bytes after closing boundary")
            break
        if not body.startswith(b"\r\n", pos):
            raise FormatError("boundary not followed by CRLF")
        pos += 2
        hend = body.find(b"\r\n\r\n", pos)
        if hend < 0:
            raise FormatError("unterminated part headers")
        cr = None
        for line in body[pos:hend].decode("latin-1").split("\r\n"):
            k, _, v = line.partition(":")
            if k.strip().lower() == "content-range":
                cr = v
        if cr is None:
            raise FormatError("part without Content-Range")
        s, e = parse_content_range(cr, var_size)
        if (s, e) not in wanted or s in parts:
            raise FormatError(f"unexpected or duplicate part {s}-{e - 1}")
        pos = hend + 4
        if pos + (e - s) > len(body):
            raise FormatError("truncated part payload")
        parts[s] = body[pos:pos + (e - s)]
        pos += e - s
        if not body.startswith(b"\r\n", pos):
            raise FormatError("part payload not followed by CRLF")
        pos += 2
    if set(parts) != {s for s, _ in wanted}:
        raise FormatError(f"got {len(parts)} parts, expected {len(wanted)}")
    return parts


def check_record(buf, off, npts, label):
    lead, = struct.unpack_from("<H", buf, off)
    trail, = struct.unpack_from("<H", buf, off + 2 + 2 * npts)
    if lead != 2 * npts or trail != 2 * npts:
        raise FormatError(f"{label}: length words {lead}/{trail} != 2*NPTS {2 * npts}")


def extract_chunk(parts, chunk):
    out = bytearray()
    for s, e, rows in chunk:
        data = parts[s]
        for row in rows:
            rs, re_ = record_span(row)
            rec = data[rs - s:re_ - s]
            check_record(rec, 0, row[2], f"scet={row[0]}")
            out += rec
    return bytes(out)


def iter_fp1_values(fp1var, kept):
    """Yield (row, values_bytes) walking an assembled FP1 record file."""
    off = 0
    for row in kept:
        npts = row[2]
        if off + 4 + 2 * npts > len(fp1var):
            raise FormatError("FP1 record file truncated")
        check_record(fp1var, off, npts, f"scet={row[0]}")
        yield row, fp1var[off + 2:off + 2 + 2 * npts]
        off += 4 + 2 * npts
    if off != len(fp1var):
        raise FormatError(f"FP1 record file has {len(fp1var) - off} trailing bytes")


def read(path):
    with open(path, "rb") as fh:
        return fh.read()


def selftest():
    import random
    rnd = random.Random(7)
    dat, var = bytearray(), bytearray()
    scet = 1000
    for k in range(400):
        for det, npts in ((0, rnd.choice([2779, 2784, 2999, 3000, 2700, 140, 3500])), (1, 2226), (36, 2004)):
            if k % 50 == 7 and det != 0:
                continue  # some scans without FP3/FP4 -> adjacent FP1 records
            dat += struct.pack("<IbhI", scet, det, npts, len(var))
            vals = [rnd.randint(-9000, 3000) for _ in range(npts)]
            var += struct.pack("<H", 2 * npts) + struct.pack(f"<{npts}h", *vals) + struct.pack("<H", 2 * npts)
        scet += 50
    dat, var = bytes(dat), bytes(var)
    rows = parse_dat(dat, len(var))
    kept = kept_rows(rows)
    chunks = plan_chunks(kept)
    assert all(len(c) <= MAX_PARTS_PER_REQUEST for c in chunks) and len(chunks) >= 2
    assert sum(len(r[2]) for c in chunks for r in c) == len(kept)
    assert any(len(r[2]) > 1 for c in chunks for r in c), "coalescing not exercised"
    boundary = "d578d276e63223d1"
    got = bytearray()
    for chunk in chunks:
        body = bytearray(b"\r\n")
        order = list(chunk)
        for s, e, _ in order:
            body += f"--{boundary}\r\nContent-range: bytes {s}-{e - 1}/{len(var)}\r\n\r\n".encode() + var[s:e] + b"\r\n"
        body += f"--{boundary}--\r\n".encode()
        hdr = ("HTTP/1.1 200 Connection established\r\n\r\nHTTP/1.1 206 Partial Content\r\n"
               f"Content-Length: {len(body)}\r\nContent-Type: multipart/byteranges; boundary={boundary}\r\n\r\n")
        parts = parse_response(hdr, bytes(body), chunk, len(var))
        got += extract_chunk(parts, chunk)
        # negative cases
        bad = [
            (hdr.replace("206 Partial Content", "200 OK"), bytes(body)),
            (hdr, bytes(body).replace(f"/{len(var)}".encode(), f"/{len(var) + 1}".encode(), 1)),
            (hdr.replace(f"Content-Length: {len(body)}", f"Content-Length: {len(body) - 1}"), bytes(body)),
            (hdr.replace(f"Content-Length: {len(body)}\r\n", ""), bytes(body)[:len(body) // 2]),
            (hdr.replace(f"Content-Length: {len(body)}\r\n", ""),
             bytes(body).split(f"--{boundary}\r\n".encode(), 2)[0] + f"--{boundary}--\r\n".encode()),
        ]
        for h, b in bad:
            try:
                parse_response(h, b, chunk, len(var))
            except FormatError:
                continue
            raise AssertionError("negative multipart case accepted")
    expect = b"".join(var[record_span(r)[0]:record_span(r)[1]] for r in kept)
    assert bytes(got) == expect
    vals = b"".join(v for _, v in iter_fp1_values(bytes(got), kept))
    assert len(vals) == 2 * sum(r[2] for r in kept)
    # corrupted length word must be rejected
    corrupt = bytearray(got)
    corrupt[0] ^= 1
    try:
        list(iter_fp1_values(bytes(corrupt), kept))
        raise AssertionError("corrupt length word accepted")
    except FormatError:
        pass
    # single-range response path
    one = [chunks[0][0]]
    s, e, _ = one[0]
    hdr1 = f"HTTP/1.1 206 Partial Content\r\nContent-Range: bytes {s}-{e - 1}/{len(var)}\r\nContent-Length: {e - s}\r\n\r\n"
    assert extract_chunk(parse_response(hdr1, var[s:e], one, len(var)), one) == var[s:e]
    # broken chain must be rejected
    try:
        parse_dat(dat, len(var) + 2)
        raise AssertionError("bad VAR size accepted")
    except FormatError:
        pass
    print(f"selftest ok rows={len(rows)} kept={len(kept)} chunks={len(chunks)}")


def main(argv):
    cmd = argv[1]
    if cmd == "selftest":
        selftest()
    elif cmd == "plan":
        kept = kept_rows(parse_dat(read(argv[2]), int(argv[3])))
        for i, chunk in enumerate(plan_chunks(kept)):
            print(i, range_spec(chunk))
    elif cmd == "extract":
        hdr, body, dat, var_size, idx, out = argv[2:8]
        kept = kept_rows(parse_dat(read(dat), int(var_size)))
        chunk = plan_chunks(kept)[int(idx)]
        parts = parse_response(read(hdr).decode("latin-1"), read(body), chunk, int(var_size))
        with open(out, "wb") as fh:
            fh.write(extract_chunk(parts, chunk))
    elif cmd == "assemble":
        dat, var_size, out = argv[2:5]
        kept = kept_rows(parse_dat(read(dat), int(var_size)))
        blob = b"".join(read(p) for p in argv[5:])
        n = sum(1 for _ in iter_fp1_values(blob, kept))
        with open(out, "wb") as fh:
            fh.write(blob)
        print(hashlib.sha256(blob).hexdigest(), n, sum(r[2] for r in kept))
    elif cmd == "checkfp1":
        kept = kept_rows(parse_dat(read(argv[2])))
        blob = read(argv[3])
        n = sum(1 for _ in iter_fp1_values(blob, kept))
        print(hashlib.sha256(blob).hexdigest(), n, sum(r[2] for r in kept))
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    try:
        main(sys.argv)
    except FormatError as exc:
        print(f"FORMAT ERROR: {exc}", file=sys.stderr)
        sys.exit(2)
