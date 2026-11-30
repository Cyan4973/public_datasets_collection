#!/usr/bin/env python3
"""ZIP range helpers for the AusAEM 2020 TEMPEST EM recipe (pure stdlib).

Used by download.sh only to validate what curl fetched; no network I/O here.

Subcommands
  check-range  validate a curl range response (HTTP 206, exact Content-Range,
               file length)
  check-cd     parse the zip64 end records + central directory fetched from
               the archive tail, check its SHA-256 and that every pinned member
               (name, CRC-32, sizes, local-header offset) is present unchanged
  local-range  parse a fetched local file header and print the inclusive byte
               range "start end" of the whole entry (header + deflate stream)
  check-entry  stream-inflate a downloaded entry, check the deflate stream
               ends exactly at the compressed size, CRC-32 and uncompressed
               size; for .dat members also check the fixed 1218-byte ASCII
               record structure; optionally write the inflated text
"""
import argparse
import hashlib
import os
import re
import struct
import sys
import zlib

RECORD_BYTES = 1218          # 1216 fixed-width characters + CRLF
RECORD_CHARS = 1216
TOKENS_PER_ROW = 114


def die(msg):
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def load_members(path):
    rows = {}
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            rec = dict(zip(header, line.rstrip("\n").split("\t")))
            rows[rec["short"]] = {
                "name": rec["name"],
                "crc32": int(rec["crc32"], 16),
                "csize": int(rec["compressed_size"]),
                "usize": int(rec["uncompressed_size"]),
                "lho": int(rec["local_header_offset"]),
            }
    return rows


def parse_headers(path):
    text = open(path, "rb").read().decode("latin1").replace("\r", "")
    # The proxy may prepend a "200 Connection established" block; keep the last.
    blocks = [b for b in re.split(r"\n\n+", text) if b.strip().startswith("HTTP/")]
    if not blocks:
        die(f"{path}: no HTTP status line")
    last = blocks[-1].split("\n")
    status = int(last[0].split()[1])
    fields = {}
    for ln in last[1:]:
        if ":" in ln:
            k, v = ln.split(":", 1)
            fields[k.strip().lower()] = v.strip()
    return status, fields


def cmd_check_range(a):
    status, fields = parse_headers(a.headers)
    if status != 206:
        die(f"{a.headers}: HTTP status {status}, expected 206")
    want = f"bytes {a.start}-{a.end}/{a.total}"
    got = fields.get("content-range", "")
    if got != want:
        die(f"{a.headers}: Content-Range {got!r}, expected {want!r}")
    if a.file:
        size = os.path.getsize(a.file)
        if a.full_length and size != a.end - a.start + 1:
            die(f"{a.file}: {size} bytes, expected {a.end - a.start + 1}")
        if size > a.end - a.start + 1:
            die(f"{a.file}: {size} bytes exceeds the requested range")
    print(f"range_ok {want}")


def parse_cd(blob, base, total):
    """Return (entries, cd_offset, cd_size) from a tail blob starting at base."""
    i = blob.rfind(b"PK\x05\x06")
    if i < 0:
        die("no end-of-central-directory record")
    _d, _cd, _nd, n, cdsize, cdoff, _cl = struct.unpack("<HHHHIIH", blob[i + 4:i + 22])
    j = blob.rfind(b"PK\x06\x07", 0, i)
    if j >= 0:
        _disk, z64off, _ndisks = struct.unpack("<IQI", blob[j + 4:j + 20])
        k = z64off - base
        if k < 0 or blob[k:k + 4] != b"PK\x06\x06":
            die("zip64 end record not found where the locator points")
        (_sz, _vm, _vn, _dk, _cdk, _ne, n, cdsize, cdoff) = struct.unpack(
            "<QHHIIQQQQ", blob[k + 4:k + 56])
    if cdoff < base:
        die(f"central directory at {cdoff} starts before fetched tail {base}")
    entries = {}
    p = cdoff - base
    for _ in range(n):
        if blob[p:p + 4] != b"PK\x01\x02":
            die(f"bad central directory signature at {base + p}")
        (_vm, _vn, flag, meth, _mt, _md, crc, cs, us, nl, el, cl, _dn, _ia, _ea,
         lho) = struct.unpack("<HHHHHHIIIHHHHHII", blob[p + 4:p + 46])
        name = blob[p + 46:p + 46 + nl].decode("cp437")
        extra = blob[p + 46 + nl:p + 46 + nl + el]
        q = 0
        while q + 4 <= len(extra):
            hid, hs = struct.unpack("<HH", extra[q:q + 4])
            if hid == 1:
                vals = list(struct.unpack("<" + "Q" * (hs // 8), extra[q + 4:q + 4 + hs // 8 * 8]))
                if us == 0xFFFFFFFF:
                    us = vals.pop(0)
                if cs == 0xFFFFFFFF:
                    cs = vals.pop(0)
                if lho == 0xFFFFFFFF:
                    lho = vals.pop(0)
            q += 4 + hs
        entries[name] = {"crc32": crc, "csize": cs, "usize": us, "lho": lho,
                         "method": meth, "flag": flag}
        p += 46 + nl + el + cl
    if base + p != cdoff + cdsize:
        die(f"central directory size mismatch: parsed to {base + p}, expected {cdoff + cdsize}")
    if cdoff + cdsize > total:
        die("central directory runs past archive end")
    return entries, cdoff, cdsize


def cmd_check_cd(a):
    blob = open(a.cd, "rb").read()
    sha = hashlib.sha256(blob).hexdigest()
    if sha != a.sha256:
        die(f"central directory tail sha256 {sha} != pinned {a.sha256}")
    if a.cd_offset + len(blob) != a.total:
        die(f"tail length {len(blob)} does not reach archive end {a.total}")
    entries, cdoff, cdsize = parse_cd(blob, a.cd_offset, a.total)
    if cdoff != a.cd_offset:
        die(f"central directory offset {cdoff} != pinned {a.cd_offset}")
    for short, m in load_members(a.members).items():
        e = entries.get(m["name"])
        if e is None:
            die(f"member {m['name']} missing from central directory")
        for key in ("crc32", "csize", "usize", "lho"):
            if e[key] != m[key]:
                die(f"{short}: central directory {key}={e[key]} != pinned {m[key]}")
        if e["method"] != 8 or e["flag"] & 0x1:
            die(f"{short}: method {e['method']} flag {e['flag']} (want deflate, unencrypted)")
    print(f"central_directory_ok entries={len(entries)} offset={cdoff} size={cdsize} sha256={sha}")


def read_local_header(buf, m, short):
    if buf[:4] != b"PK\x03\x04":
        die(f"{short}: no local file header signature")
    (_ver, flag, meth, _mt, _md, crc, cs, us, nl, el) = struct.unpack("<HHHHHIIIHH", buf[4:30])
    name = buf[30:30 + nl].decode("cp437")
    if name != m["name"]:
        die(f"{short}: local header name {name!r} != {m['name']!r}")
    if meth != 8 or flag & 0x1:
        die(f"{short}: local header method {meth} flag {flag}")
    if not flag & 0x8:
        if crc != m["crc32"]:
            die(f"{short}: local header CRC {crc:08x} != pinned {m['crc32']:08x}")
        if cs != 0xFFFFFFFF and cs != m["csize"]:
            die(f"{short}: local header compressed size {cs} != pinned {m['csize']}")
        if us != 0xFFFFFFFF and us != m["usize"]:
            die(f"{short}: local header size {us} != pinned {m['usize']}")
    return 30 + nl + el


def cmd_local_range(a):
    m = load_members(a.members)[a.member]
    buf = open(a.probe, "rb").read()
    hdr = read_local_header(buf, m, a.member)
    start = m["lho"]
    end = m["lho"] + hdr + m["csize"] - 1
    print(start, end)


def cmd_check_entry(a):
    m = load_members(a.members)[a.member]
    with open(a.entry, "rb") as fh:
        head = fh.read(65536 + 30)
        hdr = read_local_header(head, m, a.member)
        fh.seek(0, 2)
        size = fh.tell()
        if size != hdr + m["csize"]:
            die(f"{a.member}: entry file {size} B != header {hdr} + compressed {m['csize']}")
        fh.seek(hdr)
        dec = zlib.decompressobj(-15)
        crc = 0
        usize = 0
        out = open(a.text_out, "wb") if a.text_out else None
        state = {"pending": b"", "rows": 0, "first_tokens": None}

        def feed(data):
            if out:
                out.write(data)
            if not a.dat:
                return
            pending = state["pending"] + data
            n = len(pending) // RECORD_BYTES
            for r in range(n):
                o = r * RECORD_BYTES
                if pending[o + RECORD_CHARS:o + RECORD_BYTES] != b"\r\n":
                    die(f"{a.member}: record {state['rows'] + r} not CRLF-terminated at column {RECORD_CHARS}")
            if n and state["first_tokens"] is None:
                state["first_tokens"] = len(pending[:RECORD_CHARS].split())
            state["rows"] += n
            state["pending"] = pending[n * RECORD_BYTES:]

        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            data = dec.decompress(chunk)
            if dec.unused_data:
                die(f"{a.member}: deflate stream ended before the declared compressed size")
            crc = zlib.crc32(data, crc)
            usize += len(data)
            feed(data)
        tail = dec.flush()
        crc = zlib.crc32(tail, crc)
        usize += len(tail)
        feed(tail)
        if out:
            out.close()
        if not dec.eof:
            die(f"{a.member}: deflate stream did not terminate")
    if usize != m["usize"]:
        die(f"{a.member}: inflated {usize} B != pinned {m['usize']}")
    if crc != m["crc32"]:
        die(f"{a.member}: CRC-32 {crc:08x} != pinned {m['crc32']:08x}")
    if a.dat:
        if state["pending"]:
            die(f"{a.member}: trailing partial record ({len(state['pending'])} B)")
        if state["first_tokens"] != TOKENS_PER_ROW:
            die(f"{a.member}: first record has {state['first_tokens']} tokens, expected {TOKENS_PER_ROW}")
        print(f"entry_ok {a.member} bytes={usize} crc32={crc:08x} records={state['rows']}")
    else:
        print(f"entry_ok {a.member} bytes={usize} crc32={crc:08x}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-range")
    p.add_argument("--headers", required=True)
    p.add_argument("--file")
    p.add_argument("--full-length", action="store_true")
    p.add_argument("--start", type=int, required=True)
    p.add_argument("--end", type=int, required=True)
    p.add_argument("--total", type=int, required=True)
    p.set_defaults(fn=cmd_check_range)
    p = sub.add_parser("check-cd")
    p.add_argument("--cd", required=True)
    p.add_argument("--sha256", required=True)
    p.add_argument("--cd-offset", type=int, required=True)
    p.add_argument("--total", type=int, required=True)
    p.add_argument("--members", required=True)
    p.set_defaults(fn=cmd_check_cd)
    p = sub.add_parser("local-range")
    p.add_argument("--probe", required=True)
    p.add_argument("--member", required=True)
    p.add_argument("--members", required=True)
    p.set_defaults(fn=cmd_local_range)
    p = sub.add_parser("check-entry")
    p.add_argument("--entry", required=True)
    p.add_argument("--member", required=True)
    p.add_argument("--members", required=True)
    p.add_argument("--text-out")
    p.add_argument("--dat", action="store_true")
    p.set_defaults(fn=cmd_check_entry)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
