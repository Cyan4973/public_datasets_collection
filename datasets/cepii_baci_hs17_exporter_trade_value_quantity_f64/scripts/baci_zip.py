#!/usr/bin/env python3
"""ZIP range helpers for the CEPII BACI HS17 V202601 recipe (pure stdlib).

Subcommands (all network I/O stays in download.sh / curl):
  check-response  validate a curl --dump-header file: final status, ETag and
                  (for ranges) the exact Content-Range start/end/total
  locate          parse the EOCD (classic or ZIP64) out of a tail range and
                  print the central-directory start/end offsets
  members         parse the central directory, require it to equal the pinned
                  members.tsv (name, local header offset, sizes, CRC-32) and
                  the pinned central-directory SHA-256
  local-header    parse a member's local file header and print the absolute
                  offset of its first compressed byte
  inflate-check   stream-inflate a raw DEFLATE member, check exact boundary,
                  CRC-32, uncompressed size and the first CSV line
"""
import argparse
import hashlib
import re
import struct
import sys
import zlib

EOCD_SIG = b"PK\x05\x06"
Z64_LOC_SIG = b"PK\x06\x07"
Z64_EOCD_SIG = b"PK\x06\x06"
CD_SIG = 0x02014B50
LFH_SIG = 0x04034B50


def die(msg):
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def last_response(path):
    """Return (status, headers dict) of the final HTTP response in a dump."""
    text = open(path, "rb").read().decode("latin-1")
    blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip()]
    # Skip proxy CONNECT responses ("HTTP/1.1 200 Connection established").
    responses = []
    for block in blocks:
        lines = block.splitlines()
        if not lines or not lines[0].startswith("HTTP/"):
            continue
        status = int(lines[0].split()[1])
        headers = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()
        if status == 200 and "connection established" in lines[0].lower():
            continue
        responses.append((status, headers))
    if not responses:
        die(f"no HTTP response in {path}")
    return responses[-1]


def cmd_check_response(a):
    status, h = last_response(a.headers)
    etag = h.get("etag", "")
    if etag != a.etag:
        die(f"ETag {etag!r} != pinned {a.etag!r} (release replaced?)")
    if a.start is None:
        if status != 200:
            die(f"HEAD status {status} != 200")
        if int(h.get("content-length", "-1")) != a.total:
            die(f"content-length {h.get('content-length')} != pinned {a.total}")
        print(f"head ok status=200 size={a.total} etag={etag}")
        return
    if status != 206:
        die(f"range status {status} != 206")
    m = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", h.get("content-range", ""))
    if not m:
        die(f"bad content-range {h.get('content-range')!r}")
    s, e, t = map(int, m.groups())
    if t != a.total or s != a.start or e > a.end:
        die(f"content-range {s}-{e}/{t} does not match request {a.start}-{a.end}/{a.total}")
    print(f"{s}\t{e}")


def cmd_locate(a):
    d = open(a.tail, "rb").read()
    base = a.tail_start
    if base + len(d) != a.size:
        die(f"tail does not end at archive end ({base}+{len(d)} != {a.size})")
    i = d.rfind(EOCD_SIG)
    if i < 0 or i + 22 > len(d):
        die("EOCD not found in tail")
    (_, disk, cd_disk, n_disk, n_total, cd_size, cd_off, clen) = struct.unpack("<IHHHHIIH", d[i:i + 22])
    if base + i + 22 + clen != a.size:
        die("EOCD comment length inconsistent with archive size")
    if disk or cd_disk or n_disk != n_total:
        die("multi-disk archive")
    if cd_off == 0xFFFFFFFF or cd_size == 0xFFFFFFFF or n_total == 0xFFFF:
        j = i - 20
        if j < 0 or d[j:j + 4] != Z64_LOC_SIG:
            die("ZIP64 locator missing")
        z64_off = struct.unpack("<Q", d[j + 8:j + 16])[0]
        k = z64_off - base
        if k < 0 or d[k:k + 4] != Z64_EOCD_SIG:
            die("ZIP64 EOCD record not inside tail")
        n_total, cd_size, cd_off = struct.unpack("<QQQ", d[k + 32:k + 56])
    print(f"{cd_off}\t{cd_off + cd_size - 1}\t{n_total}")


def parse_cd(cd, n_expected):
    out = []
    p = 0
    while p < len(cd):
        f = struct.unpack("<IHHHHHHIIIHHHHHII", cd[p:p + 46])
        if f[0] != CD_SIG:
            die(f"bad central directory signature at +{p}")
        flags, method, crc, csize, usize = f[3], f[4], f[7], f[8], f[9]
        nl, el, cl, lho = f[10], f[11], f[12], f[16]
        name = cd[p + 46:p + 46 + nl].decode("utf-8")
        extra = cd[p + 46 + nl:p + 46 + nl + el]
        q = 0
        while q + 4 <= len(extra):
            hid, hlen = struct.unpack("<HH", extra[q:q + 4])
            body = extra[q + 4:q + 4 + hlen]
            if hid == 0x0001:
                vals = list(struct.unpack("<" + "Q" * (len(body) // 8), body[:len(body) // 8 * 8]))
                if usize == 0xFFFFFFFF:
                    usize = vals.pop(0)
                if csize == 0xFFFFFFFF:
                    csize = vals.pop(0)
                if lho == 0xFFFFFFFF:
                    lho = vals.pop(0)
            q += 4 + hlen
        out.append({"name": name, "flags": flags, "method": method, "crc": crc,
                    "csize": csize, "usize": usize, "lho": lho})
        p += 46 + nl + el + cl
    if len(out) != n_expected:
        die(f"central directory has {len(out)} entries, EOCD says {n_expected}")
    return out


def cmd_members(a):
    cd = open(a.cd, "rb").read()
    digest = hashlib.sha256(cd).hexdigest()
    if digest != a.cd_sha256:
        die(f"central directory sha256 {digest} != pinned {a.cd_sha256}")
    entries = {e["name"]: e for e in parse_cd(cd, a.n)}
    rows = [line.rstrip("\n").split("\t") for line in open(a.pinned) if line.strip()]
    header, rows = rows[0], rows[1:]
    if header != ["member", "local_header_offset", "compressed_size", "uncompressed_size", "crc32"]:
        die("unexpected members.tsv header")
    for name, lho, csize, usize, crc in rows:
        e = entries.get(name)
        if e is None:
            die(f"pinned member {name} not in central directory")
        if e["method"] != 8:
            die(f"{name}: method {e['method']} != 8 (deflate)")
        got = (e["lho"], e["csize"], e["usize"], f"{e['crc']:08x}")
        want = (int(lho), int(csize), int(usize), crc.lower())
        if got != want:
            die(f"{name}: central directory {got} != pinned {want}")
        print(f"member ok {name} lho={lho} csize={csize} usize={usize} crc={crc}")
    print(f"central directory ok entries={len(entries)} sha256={digest}")


def cmd_local_header(a):
    d = open(a.file, "rb").read()
    if len(d) < 30:
        die("local header range too short")
    f = struct.unpack("<IHHHHHIIIHH", d[:30])
    if f[0] != LFH_SIG:
        die("bad local file header signature")
    method, nl, el = f[3], f[9], f[10]
    if method != 8:
        die(f"local header method {method} != 8")
    if 30 + nl > len(d):
        die("local header name truncated")
    name = d[30:30 + nl].decode("utf-8")
    if name != a.name:
        die(f"local header name {name!r} != {a.name!r}")
    print(a.lho + 30 + nl + el)


def cmd_inflate_check(a):
    z = zlib.decompressobj(-15)
    crc = 0
    usize = 0
    consumed = 0
    first = b""
    with open(a.deflate, "rb") as fh:
        while True:
            chunk = fh.read(1 << 22)
            if not chunk:
                break
            if z.eof:
                die("data after end of DEFLATE stream")
            consumed += len(chunk)
            out = z.decompress(chunk)
            if len(first) < 256:
                first += out[:256]
            crc = zlib.crc32(out, crc)
            usize += len(out)
        out = z.flush()
        crc = zlib.crc32(out, crc)
        usize += len(out)
    if consumed != a.csize:
        die(f"compressed bytes {consumed} != {a.csize}")
    if not z.eof or z.unused_data:
        die("DEFLATE stream does not end exactly at the member boundary")
    if usize != a.usize:
        die(f"uncompressed size {usize} != {a.usize}")
    if f"{crc & 0xFFFFFFFF:08x}" != a.crc.lower():
        die(f"CRC-32 {crc & 0xFFFFFFFF:08x} != {a.crc}")
    line = first.split(b"\n", 1)[0].rstrip(b"\r").decode("utf-8", "replace")
    if line != a.first_line:
        die(f"first line {line!r} != {a.first_line!r}")
    print(f"inflate ok csize={consumed} usize={usize} crc={crc & 0xFFFFFFFF:08x} first_line={line}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-response")
    p.add_argument("--headers", required=True)
    p.add_argument("--etag", required=True)
    p.add_argument("--total", type=int, required=True)
    p.add_argument("--start", type=int)
    p.add_argument("--end", type=int)
    p.set_defaults(fn=cmd_check_response)
    p = sub.add_parser("locate")
    p.add_argument("--tail", required=True)
    p.add_argument("--tail-start", type=int, required=True)
    p.add_argument("--size", type=int, required=True)
    p.set_defaults(fn=cmd_locate)
    p = sub.add_parser("members")
    p.add_argument("--cd", required=True)
    p.add_argument("--n", type=int, required=True)
    p.add_argument("--cd-sha256", required=True)
    p.add_argument("--pinned", required=True)
    p.set_defaults(fn=cmd_members)
    p = sub.add_parser("local-header")
    p.add_argument("--file", required=True)
    p.add_argument("--name", required=True)
    p.add_argument("--lho", type=int, required=True)
    p.set_defaults(fn=cmd_local_header)
    p = sub.add_parser("inflate-check")
    p.add_argument("--deflate", required=True)
    p.add_argument("--csize", type=int, required=True)
    p.add_argument("--usize", type=int, required=True)
    p.add_argument("--crc", required=True)
    p.add_argument("--first-line", required=True)
    p.set_defaults(fn=cmd_inflate_check)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
