"""Pure-stdlib helpers for reading selected members of a remote zip64 archive
from byte ranges: parse the end-of-central-directory records and the central
directory from a tail range, then validate and inflate one member from a range
that starts at its local file header.

Usage (CLI, used by download.sh / discover.sh):
  zipcd.py headers <dump-header-file> <start> <end> <total> <etag> <last_modified>
      check that the final HTTP response block is a 206 with the exact
      Content-Range, ETag and Last-Modified.
  zipcd.py tail <tail.bin> <total_size> <selection.tsv>
      parse the central directory and check that every pinned selection row
      (member name, local header offset, range end, sizes, CRC-32) matches.
  zipcd.py member <range.bin> <selection.tsv> <member_name> <out.mat>
      validate the local header, inflate, check sizes and CRC-32, write out.mat.
"""
import os
import re
import struct
import sys
import zlib

SELECT_RE = re.compile(r"^data/([^/]+)/([^/]+)/stn_data/sliprate_data_stn_([0-9]+)\.mat$")


class ZipError(ValueError):
    pass


def parse_tail(tail, total_size):
    """Return (entries, cd_offset). entries: list of dicts in CD order."""
    base = total_size - len(tail)
    i = tail.rfind(b"PK\x05\x06")
    if i < 0 or i + 22 > len(tail):
        raise ZipError("EOCD not found in tail")
    _, disk, cdd, ne, nt, cds, cdo, cl = struct.unpack_from("<IHHHHIIH", tail, i)
    if i + 22 + cl != len(tail):
        raise ZipError("EOCD comment does not end the archive")
    j = i - 20
    if j < 0 or tail[j:j + 4] != b"PK\x06\x07":
        raise ZipError("zip64 EOCD locator not found")
    _, _d, z64off, _td = struct.unpack_from("<IIQI", tail, j)
    k = z64off - base
    if k < 0 or tail[k:k + 4] != b"PK\x06\x06":
        raise ZipError("zip64 EOCD record not in tail")
    (_s, _sz, _vm, _vn, _dn, _dcd, _nd, ntot, cdsize, cdoff) = struct.unpack_from("<IQHHIIQQQQ", tail, k)
    if cdoff + cdsize != z64off:
        raise ZipError("central directory does not end at the zip64 EOCD record")
    p = cdoff - base
    if p < 0:
        raise ZipError("central directory not contained in tail")
    ents = []
    for _ in range(ntot):
        if tail[p:p + 4] != b"PK\x01\x02":
            raise ZipError(f"bad central directory entry at tail offset {p}")
        (_sig, _vm, _vn, flags, meth, _mt, _md, crc, cs, us, fnl, exl, cml,
         _dsk, _ia, _ea, lho) = struct.unpack_from("<IHHHHHHIIIHHHHHII", tail, p)
        name = tail[p + 46:p + 46 + fnl].decode("utf-8")
        ex = tail[p + 46 + fnl:p + 46 + fnl + exl]
        q = 0
        while q + 4 <= len(ex):
            hid, hl = struct.unpack_from("<HH", ex, q)
            if hid == 1:
                o = q + 4
                if us == 0xFFFFFFFF:
                    us = struct.unpack_from("<Q", ex, o)[0]; o += 8
                if cs == 0xFFFFFFFF:
                    cs = struct.unpack_from("<Q", ex, o)[0]; o += 8
                if lho == 0xFFFFFFFF:
                    lho = struct.unpack_from("<Q", ex, o)[0]; o += 8
            q += 4 + hl
        ents.append({"name": name, "method": meth, "flags": flags, "crc": crc,
                     "csize": cs, "usize": us, "lho": lho})
        p += 46 + fnl + exl + cml
    if p != z64off - base:
        raise ZipError("central directory size mismatch")
    # range end of each member = byte before the next local header (or the CD)
    offs = sorted(e["lho"] for e in ents)
    nxt = {o: (offs[n + 1] if n + 1 < len(offs) else cdoff) for n, o in enumerate(offs)}
    for e in ents:
        e["range_end"] = nxt[e["lho"]] - 1
    return ents, cdoff


def selected(ents):
    out = []
    for e in ents:
        m = SELECT_RE.match(e["name"])
        if m:
            out.append((m.group(1), m.group(2), int(m.group(3)), e))
    out.sort(key=lambda r: (r[0], r[1], r[2]))
    return out


def read_selection(path):
    rows = []
    with open(path) as f:
        hdr = None
        for line in f:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if hdr is None:
                hdr = parts
                continue
            rows.append(dict(zip(hdr, parts)))
    return rows


def inflate_member(buf, name, csize, usize, crc):
    if buf[:4] != b"PK\x03\x04":
        raise ZipError("range does not start with a local file header")
    (_sig, _ver, _fl, meth, _mt, _md, _crc, _cs, _us, fnl, exl) = struct.unpack_from("<IHHHHHIIIHH", buf, 0)
    lname = buf[30:30 + fnl].decode("utf-8")
    if lname != name:
        raise ZipError(f"local header name {lname!r} != {name!r}")
    if meth != 8:
        raise ZipError(f"unsupported compression method {meth}")
    start = 30 + fnl + exl
    if start + csize > len(buf):
        raise ZipError("range shorter than local header + compressed size")
    d = zlib.decompressobj(-15)
    data = d.decompress(buf[start:start + csize]) + d.flush()
    if not d.eof:
        raise ZipError("deflate stream truncated")
    if len(data) != usize:
        raise ZipError(f"inflated {len(data)} bytes, expected {usize}")
    if zlib.crc32(data) & 0xFFFFFFFF != crc:
        raise ZipError("CRC-32 mismatch")
    return data


def check_headers(path, start, end, total, etag, last_modified):
    text = open(path, "rb").read().decode("latin-1")
    blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip()]
    if not blocks:
        raise ZipError("no response headers")
    last = blocks[-1].splitlines()
    status = last[0].split()
    if len(status) < 2 or status[1] != "206":
        raise ZipError(f"final status {last[0]!r}, expected 206")
    h = {}
    for line in last[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            h[k.strip().lower()] = v.strip()
    want = f"bytes {start}-{end}/{total}"
    if h.get("content-range") != want:
        raise ZipError(f"Content-Range {h.get('content-range')!r} != {want!r}")
    if h.get("etag") != etag:
        raise ZipError(f"ETag {h.get('etag')!r} != {etag!r} (archive changed?)")
    if h.get("last-modified") != last_modified:
        raise ZipError(f"Last-Modified {h.get('last-modified')!r} != {last_modified!r}")


def main(argv):
    cmd = argv[1]
    if cmd == "headers":
        check_headers(argv[2], int(argv[3]), int(argv[4]), int(argv[5]), argv[6], argv[7])
    elif cmd == "tail":
        tail = open(argv[2], "rb").read()
        ents, _ = parse_tail(tail, int(argv[3]))
        sel = {e["name"]: e for _g, _c, _k, e in selected(ents)}
        rows = read_selection(argv[4])
        if len(rows) != len(sel):
            raise ZipError(f"archive has {len(sel)} slip-rate members, selection pins {len(rows)}")
        for r in rows:
            e = sel.get(r["member"])
            if e is None:
                raise ZipError(f"pinned member {r['member']} missing from archive")
            for key, col in (("lho", "range_start"), ("range_end", "range_end"), ("csize", "csize"),
                             ("usize", "usize"), ("crc", "crc32")):
                if int(r[col]) != e[key]:
                    raise ZipError(f"{r['member']}: {col} pinned {r[col]}, archive {e[key]}")
            if e["method"] != 8:
                raise ZipError(f"{r['member']}: method {e['method']}")
        print(f"tail ok: {len(ents)} central-directory entries, {len(rows)} pinned slip-rate members match")
    elif cmd == "checkmat":
        rows = {r["member"]: r for r in read_selection(argv[3])}
        r = rows[argv[4]]
        data = open(argv[2], "rb").read()
        if len(data) != int(r["usize"]) or zlib.crc32(data) & 0xFFFFFFFF != int(r["crc32"]):
            raise ZipError(f"{argv[2]}: size/CRC-32 mismatch")
    elif cmd == "record":
        import json
        d = json.load(open(argv[2]))
        md = d["metadata"]
        rights = [x.get("id") for x in md.get("rights", [])]
        if rights != ["cc0-1.0"]:
            raise ZipError(f"record rights {rights}, expected ['cc0-1.0']")
        if d["pids"]["doi"]["identifier"] != "10.22002/0dxnv-ax608":
            raise ZipError("record DOI mismatch")
        ent = d["files"]["entries"]
        f = ent.get("supershear_transition.zip")
        if len(ent) != 1 or f is None:
            raise ZipError(f"record files {list(ent)}")
        if f["size"] != int(argv[3]) or f["checksum"] != "md5:" + argv[4]:
            raise ZipError(f"archive size/checksum changed: {f['size']} {f['checksum']}")
        names = [c["person_or_org"].get("family_name") for c in md["creators"]]
        if names != ["Agajanian", "Lapusta"]:
            raise ZipError(f"creators {names}")
        print(f"record ok: {md['title'][:60]}... rights=cc0-1.0 size={f['size']} {f['checksum']}")
    elif cmd == "member":
        rows = {r["member"]: r for r in read_selection(argv[3])}
        r = rows[argv[4]]
        buf = open(argv[2], "rb").read()
        if len(buf) != int(r["range_end"]) - int(r["range_start"]) + 1:
            raise ZipError("range length mismatch")
        data = inflate_member(buf, r["member"], int(r["csize"]), int(r["usize"]), int(r["crc32"]))
        tmp = argv[5] + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, argv[5])
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    try:
        main(sys.argv)
    except (ZipError, KeyError, OSError) as exc:
        print(f"zipcd: FATAL: {exc}", file=sys.stderr)
        sys.exit(1)
