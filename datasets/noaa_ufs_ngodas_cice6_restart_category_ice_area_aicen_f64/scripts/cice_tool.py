#!/usr/bin/env python3
"""ZIP64 / raw-DEFLATE / netCDF-3 helper for the NG-GODAS CICE6 aicen recipe.

Pure standard library. Network I/O is done by curl in the shell scripts; this
tool only parses bytes that curl already fetched.

Subcommands
  discover      tails dir -> zip_archives.tsv + members.tsv (pinned tables)
  check-tail    validate one archive tail (Content-Range total, ETag, EOCD,
                central-directory SHA-256) and re-derive its member rows
  compare       derived tables must equal the pinned tables byte for byte
  plan          print the member fetch plan (one TSV line per member)
  check-prefix  validate one fetched member prefix; exit 0 ok, 10 = prefix too
                short (fetch more), anything else fatal
  build         prefixes -> little-endian float64 samples + samples.jsonl
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import os
import re
import struct
import sys
import zlib
from pathlib import Path

DATASET_ID = "noaa_ufs_ngodas_cice6_restart_category_ice_area_aicen_f64"
SERIES_ID = "cice6_aicen_category_ice_area_fraction_f64"
BUCKET_URL = "https://noaa-ufs-rnrmarine-pds.s3.amazonaws.com/ng-godas-1deg/3dvar/rst"
YEARS = ["1979", "1980", "1985", "1990", "1995", "2000", "2005", "2010", "2015", "2019"]
# Only the regular monthly 3DVar cycle restarts: YYYYMM0112/ctrl/iced.YYYY-MM-01-43200.nc
MEMBER_RE = re.compile(r"^(\d{4})(\d{2})0112/ctrl/iced\.(\d{4})-(\d{2})-01-43200\.nc$")
DATM_RE = re.compile(r"^(\d{4})(\d{2})0112/ctrl/DATM_([A-Z0-9]+)\.cpl\.r\.(\d{4})-(\d{2})-01-43200\.nc$")
NI, NJ, NCAT = 360, 320, 5
VALUE_COUNT = NCAT * NJ * NI  # 576,000
VSIZE = VALUE_COUNT * 8  # 4,608,000
NC_DOUBLE = 6
NONZERO_MIN, NONZERO_MAX = 0.08, 0.30  # fraction of cells with aicen > 0 (probe: 0.134-0.170)
SUM_TOL = 1e-9  # sum over categories must stay <= 1 + SUM_TOL
MIN_DISTINCT = 20000

ARCHIVE_COLS = ["year", "size_bytes", "etag", "eocd_kind", "cd_offset", "cd_size", "entries", "cd_sha256"]
MEMBER_COLS = ["year", "month", "member", "local_header_offset", "compressed_size",
               "uncompressed_size", "crc32", "datm_forcing"]


class Short(Exception):
    """The fetched prefix does not reach the end of aicen yet."""


def fail(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


# ---------------------------------------------------------------- ZIP
def parse_central_directory(tail: bytes, total: int) -> dict:
    base = total - len(tail)
    i = tail.rfind(b"PK\x05\x06")
    if i < 0 or i + 22 > len(tail):
        raise ValueError("no EOCD record in tail")
    _sig, _d, _cdd, _nt, n, cdsize, cdoff, _cl = struct.unpack("<IHHHHIIH", tail[i:i + 22])
    kind = "classic"
    j = tail.rfind(b"PK\x06\x07", 0, i)
    if j >= 0:
        _s, _disk, z64off, _ndisk = struct.unpack("<IIQI", tail[j:j + 20])
        k = z64off - base
        if k < 0:
            raise ValueError("ZIP64 EOCD outside tail")
        rec = struct.unpack("<IQHHIIQQQQ", tail[k:k + 56])
        if rec[0] != 0x06064B50:
            raise ValueError("bad ZIP64 EOCD signature")
        n, cdsize, cdoff = rec[7], rec[8], rec[9]
        kind = "zip64"
    if cdoff < base or cdoff + cdsize > total:
        raise ValueError("central directory outside tail")
    cd = tail[cdoff - base:cdoff - base + cdsize]
    entries = []
    p = 0
    while p < len(cd):
        h = struct.unpack("<IHHHHHHIIIHHHHHII", cd[p:p + 46])
        if h[0] != 0x02014B50:
            raise ValueError(f"bad central header at {p}")
        meth, crc, cs, us = h[4], h[7], h[8], h[9]
        fl, el, cl, lho = h[10], h[11], h[12], h[16]
        name = cd[p + 46:p + 46 + fl].decode("utf-8")
        ex = cd[p + 46 + fl:p + 46 + fl + el]
        q = 0
        while q + 4 <= len(ex):
            tid, sz = struct.unpack("<HH", ex[q:q + 4])
            d = ex[q + 4:q + 4 + sz]
            if tid == 1:
                o = 0
                if us == 0xFFFFFFFF:
                    us = struct.unpack("<Q", d[o:o + 8])[0]
                    o += 8
                if cs == 0xFFFFFFFF:
                    cs = struct.unpack("<Q", d[o:o + 8])[0]
                    o += 8
                if lho == 0xFFFFFFFF:
                    lho = struct.unpack("<Q", d[o:o + 8])[0]
                    o += 8
            q += 4 + sz
        entries.append({"name": name, "method": meth, "crc32": crc, "csize": cs, "usize": us, "lho": lho})
        p += 46 + fl + el + cl
    if len(entries) != n:
        raise ValueError(f"entry count {len(entries)} != EOCD {n}")
    return {"kind": kind, "cd_offset": cdoff, "cd_size": cdsize, "entries": entries,
            "cd_sha256": hashlib.sha256(cd).hexdigest()}


def parse_headers(text: str) -> tuple[int, int, int, str]:
    """Last HTTP response block: status, range start, total size, ETag."""
    blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip().startswith("HTTP/")]
    if not blocks:
        raise ValueError("no HTTP response headers")
    blk = blocks[-1]
    status = int(blk.split()[1])
    m = re.search(r"^content-range:\s*bytes\s+(\d+)-(\d+)/(\d+)", blk, re.I | re.M)
    if not m:
        raise ValueError("no Content-Range")
    e = re.search(r"^etag:\s*(\S+)", blk, re.I | re.M)
    etag = e.group(1).strip('"') if e else ""
    return status, int(m.group(1)), int(m.group(3)), etag


def derive_rows(year: str, size: int, etag: str, cdinfo: dict) -> tuple[list[str], list[list[str]]]:
    forcing = {}
    for e in cdinfo["entries"]:
        m = DATM_RE.match(e["name"])
        if m and m.group(1) == m.group(4) and m.group(2) == m.group(5):
            forcing[(m.group(1), m.group(2))] = m.group(3)
    rows = []
    for e in cdinfo["entries"]:
        m = MEMBER_RE.match(e["name"])
        if not m or m.group(1) != m.group(3) or m.group(2) != m.group(4):
            continue
        if m.group(1) != year:
            raise ValueError(f"{e['name']} in {year}.zip")
        if e["method"] != 8:
            raise ValueError(f"{e['name']} method {e['method']} != 8")
        rows.append([year, m.group(2), e["name"], str(e["lho"]), str(e["csize"]), str(e["usize"]),
                     f"{e['crc32']:08x}", forcing.get((m.group(1), m.group(2)), "")])
    rows.sort(key=lambda r: r[1])
    arch = [year, str(size), etag, cdinfo["kind"], str(cdinfo["cd_offset"]), str(cdinfo["cd_size"]),
            str(len(cdinfo["entries"])), cdinfo["cd_sha256"]]
    return arch, rows


def read_tsv(path: Path) -> list[dict]:
    lines = path.read_text().splitlines()
    cols = lines[0].split("\t")
    return [dict(zip(cols, ln.split("\t"))) for ln in lines[1:] if ln.strip()]


def write_tsv(path: Path, cols: list[str], rows: list[list[str]]) -> None:
    path.write_text("\t".join(cols) + "\n" + "".join("\t".join(r) + "\n" for r in rows))


# ---------------------------------------------------------------- netCDF-3
_TSIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 4, 6: 8}
_TFMT = {1: "b", 3: "h", 4: "i", 5: "f", 6: "d"}


def parse_nc_header(b: bytes) -> dict:
    """Classic (CDF-1) or 64-bit-offset (CDF-2) netCDF header. Raises Short if b is too short."""
    if len(b) < 4:
        raise Short()
    if b[:3] != b"CDF" or b[3] not in (1, 2):
        raise ValueError(f"not a CDF-1/CDF-2 netCDF file: magic {b[:4]!r}")
    ver = b[3]
    off = 4

    def take(n: int) -> bytes:
        nonlocal off
        if off + n > len(b):
            raise Short()
        r = b[off:off + n]
        off += n
        return r

    def u32() -> int:
        return struct.unpack(">I", take(4))[0]

    def name() -> str:
        n = u32()
        s = take((n + 3) // 4 * 4)[:n]
        return s.decode("utf-8")

    def attrs() -> dict:
        tag, n = u32(), u32()
        if tag not in (0, 0x0C) or (tag == 0 and n != 0):
            raise ValueError("bad attribute list tag")
        out = {}
        for _ in range(n):
            nm = name()
            t, c = u32(), u32()
            if t not in _TSIZE:
                raise ValueError(f"attribute type {t}")
            raw = take((_TSIZE[t] * c + 3) // 4 * 4)[:_TSIZE[t] * c]
            out[nm] = raw.decode("latin1") if t == 2 else list(struct.unpack(">" + _TFMT[t] * c, raw))
        return out

    numrecs = u32()
    tag, nd = u32(), u32()
    if tag not in (0, 0x0A):
        raise ValueError("bad dim list tag")
    dims = [(name(), u32()) for _ in range(nd)]
    gattrs = attrs()
    tag, nv = u32(), u32()
    if tag not in (0, 0x0B):
        raise ValueError("bad var list tag")
    variables = {}
    for _ in range(nv):
        nm = name()
        ids = [u32() for _ in range(u32())]
        va = attrs()
        t, vsize = u32(), u32()
        begin = struct.unpack(">Q", take(8))[0] if ver == 2 else u32()
        variables[nm] = {"dims": [dims[i] for i in ids], "type": t, "vsize": vsize, "begin": begin, "attrs": va}
    return {"version": ver, "numrecs": numrecs, "dims": dims, "gattrs": gattrs, "vars": variables, "hdrlen": off}


# ---------------------------------------------------------------- member prefix
def local_header(raw: bytes, member: str) -> int:
    if len(raw) < 30:
        raise Short()
    sig, _ver, flags, meth, _t, _d, _crc, _cs, _us, nl, el = struct.unpack("<IHHHHHIIIHH", raw[:30])
    if sig != 0x04034B50:
        raise ValueError("bad local header signature")
    if len(raw) < 30 + nl + el:
        raise Short()
    name = raw[30:30 + nl].decode("utf-8")
    if name != member:
        raise ValueError(f"local header name {name!r} != {member!r}")
    if meth != 8:
        raise ValueError(f"method {meth} != 8")
    if flags & 1:
        raise ValueError("encrypted member")
    return 30 + nl + el


def extract_aicen(raw: bytes, member: str, month: str) -> tuple[bytes, dict]:
    """Return (big-endian aicen bytes, header info) from a member prefix."""
    doff = local_header(raw, member)
    d = zlib.decompressobj(-15)
    out = bytearray()
    pos = doff
    hdr = None
    need = None
    step = 1 << 20
    while True:
        if hdr is None:
            try:
                hdr = parse_nc_header(bytes(out))
                a = hdr["vars"].get("aicen")
                if a is None:
                    raise ValueError("no aicen variable")
                need = a["begin"] + a["vsize"]
            except Short:
                pass
        if need is not None and len(out) >= need:
            break
        if pos >= len(raw):
            raise Short()
        out += d.decompress(raw[pos:pos + step])
        pos += step
        if d.eof and (need is None or len(out) < need):
            raise ValueError("DEFLATE stream ended before end of aicen")
    check_header(hdr, month)
    a = hdr["vars"]["aicen"]
    return bytes(out[a["begin"]:a["begin"] + a["vsize"]]), {
        "nc_version": hdr["version"], "begin": a["begin"], "vsize": a["vsize"],
        "istep1": hdr["gattrs"].get("istep1", [None])[0], "inflated_bytes_used": need,
        "compressed_bytes_used": pos - doff,
    }


def check_header(hdr: dict, month: str) -> None:
    dims = dict(hdr["dims"])
    if dims.get("ni") != NI or dims.get("nj") != NJ or dims.get("ncat") != NCAT:
        raise ValueError(f"dims {hdr['dims']}")
    if any(length == 0 for _n, length in hdr["dims"]):
        raise ValueError("unexpected record (unlimited) dimension")
    a = hdr["vars"]["aicen"]
    if [n for n, _l in a["dims"]] != ["ncat", "nj", "ni"]:
        raise ValueError(f"aicen dims {a['dims']}")
    if a["type"] != NC_DOUBLE or a["vsize"] != VSIZE:
        raise ValueError(f"aicen type {a['type']} vsize {a['vsize']}")
    if a["begin"] < hdr["hdrlen"]:
        raise ValueError("aicen begins inside header")
    g = hdr["gattrs"]
    if g.get("month") != [int(month)] or g.get("mday") != [1] or g.get("sec") != [43200]:
        raise ValueError(f"global attrs month/mday/sec {g.get('month')} {g.get('mday')} {g.get('sec')} for month {month}")


def to_le(be: bytes) -> array.array:
    a = array.array("d")
    a.frombytes(be)
    if sys.byteorder == "little":
        a.byteswap()
    return a  # host order == little endian on supported hosts


def le_bytes(a: array.array) -> bytes:
    if sys.byteorder != "little":
        b = array.array("d", a)
        b.byteswap()
        return b.tobytes()
    return a.tobytes()


def value_stats(vals: array.array) -> dict:
    if len(vals) != VALUE_COUNT:
        raise ValueError("value count")
    nonzero = 0
    vmin, vmax = math.inf, -math.inf
    for x in vals:
        if not (0.0 <= x <= 1.0):  # also rejects NaN
            raise ValueError(f"aicen value {x!r} outside [0,1]")
        if x != 0.0:
            nonzero += 1
        if x < vmin:
            vmin = x
        if x > vmax:
            vmax = x
    plane = NJ * NI
    smax = 0.0
    for i in range(plane):
        s = vals[i] + vals[plane + i] + vals[2 * plane + i] + vals[3 * plane + i] + vals[4 * plane + i]
        if s > smax:
            smax = s
    if smax > 1.0 + SUM_TOL:
        raise ValueError(f"category sum {smax!r} > 1")
    frac = nonzero / len(vals)
    if not (NONZERO_MIN <= frac <= NONZERO_MAX):
        raise ValueError(f"non-zero fraction {frac:.4f} outside [{NONZERO_MIN},{NONZERO_MAX}]")
    distinct = len(set(vals))
    if distinct < MIN_DISTINCT:
        raise ValueError(f"only {distinct} distinct values")
    return {"min": vmin, "max": vmax, "nonzero_fraction": round(frac, 6),
            "zero_fraction": round(1 - frac, 6), "distinct_values": distinct, "max_category_sum": smax}


# ---------------------------------------------------------------- commands
def cmd_discover(args) -> int:
    archives, members = [], []
    for y in YEARS:
        hdr = Path(args.tails, f"{y}.headers").read_text(errors="replace")
        status, start, total, etag = parse_headers(hdr)
        if status != 206:
            fail(f"{y}: HTTP {status}")
        tail = Path(args.tails, f"{y}.tail").read_bytes()
        if start + len(tail) != total:
            fail(f"{y}: tail does not end at archive end")
        arch, rows = derive_rows(y, total, etag, parse_central_directory(tail, total))
        archives.append(arch)
        members.extend(rows)
    write_tsv(Path(args.archives_out), ARCHIVE_COLS, archives)
    write_tsv(Path(args.members_out), MEMBER_COLS, members)
    print(f"archives={len(archives)} members={len(members)}")
    return 0


def cmd_check_tail(args) -> int:
    pinned = {r["year"]: r for r in read_tsv(Path(args.archives))}[args.year]
    status, start, total, etag = parse_headers(Path(args.headers).read_text(errors="replace"))
    tail = Path(args.tail).read_bytes()
    if status != 206:
        fail(f"{args.year}: HTTP {status}")
    if total != int(pinned["size_bytes"]):
        fail(f"{args.year}: archive size {total} != pinned {pinned['size_bytes']}")
    if etag != pinned["etag"]:
        fail(f"{args.year}: ETag {etag} != pinned {pinned['etag']}")
    if start + len(tail) != total:
        fail(f"{args.year}: tail range does not end at archive end")
    try:
        arch, rows = derive_rows(args.year, total, etag, parse_central_directory(tail, total))
    except ValueError as exc:
        fail(f"{args.year}: {exc}")
    with open(args.archives_out, "a") as f:
        f.write("\t".join(arch) + "\n")
    with open(args.members_out, "a") as f:
        f.write("".join("\t".join(r) + "\n" for r in rows))
    print(f"tail_ok year={args.year} entries={arch[6]} iced_monthly={len(rows)} cd_sha256={arch[7][:16]}")
    return 0


def cmd_compare(args) -> int:
    for derived, pinned in ((args.derived_archives, args.archives), (args.derived_members, args.members)):
        d = Path(derived).read_text()
        p = Path(pinned).read_text()
        if d != p:
            fail(f"{derived} differs from pinned {pinned}")
    print("derived tables equal pinned tables")
    return 0


def cmd_plan(args) -> int:
    sizes = {r["year"]: r["size_bytes"] for r in read_tsv(Path(args.archives))}
    for r in read_tsv(Path(args.members)):
        lho, cs = int(r["local_header_offset"]), int(r["compressed_size"])
        # hard upper bound: local header (30 + name + extra <= 30+2*65535) + compressed data
        cap = min(lho + 30 + 1024 + cs, int(sizes[r["year"]])) - lho
        print("\t".join([r["year"], r["month"], r["member"], str(lho), str(cap)]))
    return 0


def cmd_check_range(args) -> int:
    """A 206 response must start at the requested offset of the pinned-size, pinned-ETag archive."""
    pinned = {r["year"]: r for r in read_tsv(Path(args.archives))}[args.year]
    try:
        status, start, total, etag = parse_headers(Path(args.headers).read_text(errors="replace"))
    except ValueError as exc:
        fail(f"{args.year} range {args.start}: {exc}")
    if status != 206 or start != int(args.start):
        fail(f"{args.year}: HTTP {status} range start {start} != requested {args.start}")
    if total != int(pinned["size_bytes"]) or etag != pinned["etag"]:
        fail(f"{args.year}: archive changed upstream (size {total}, ETag {etag})")
    return 0


def member_row(members: Path, member: str) -> dict:
    for r in read_tsv(members):
        if r["member"] == member:
            return r
    fail(f"{member} not in pinned members")
    return {}


def cmd_check_prefix(args) -> int:
    r = member_row(Path(args.members), args.member)
    raw = Path(args.prefix).read_bytes()
    try:
        be, info = extract_aicen(raw, r["member"], r["month"])
        st = value_stats(to_le(be))
    except Short:
        print(f"short prefix {len(raw)} bytes for {args.member}")
        return 10
    except ValueError as exc:
        fail(f"{args.member}: {exc}")
    print(f"prefix_ok {args.member} bytes={len(raw)} compressed_used={info['compressed_bytes_used']} "
          f"begin={info['begin']} cdf={info['nc_version']} nonzero={st['nonzero_fraction']:.4f} max={st['max']!r}")
    return 0


def cmd_build(args) -> int:
    data_dir = Path(args.data_dir)
    members = read_tsv(Path(args.members))
    out_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    keep = set()
    rows = []
    for r in members:
        prefix = Path(args.prefix_dir) / r["year"] / (Path(r["member"]).name + ".zprefix")
        if not prefix.is_file():
            fail(f"missing prefix {prefix}")
        try:
            be, info = extract_aicen(prefix.read_bytes(), r["member"], r["month"])
            vals = to_le(be)
            st = value_stats(vals)
        except Short:
            fail(f"{r['member']}: prefix too short")
        except ValueError as exc:
            fail(f"{r['member']}: {exc}")
        payload = le_bytes(vals)
        name = f"aicen_{r['year']}-{r['month']}-01T12.f64le.bin"
        keep.add(name)
        (out_dir / name).write_bytes(payload)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(payload), "value_count": VALUE_COUNT,
            "shape": [NCAT, NJ, NI], "axes": ["ncat", "nj", "ni"],
            "restart_time": f"{r['year']}-{r['month']}-01T12:00:00Z",
            "source_archive": f"{BUCKET_URL}/{r['year']}.zip", "source_member": r["member"],
            "member_crc32": r["crc32"], "member_compressed_size": int(r["compressed_size"]),
            "datm_forcing": r["datm_forcing"], "istep1": info["istep1"], "netcdf_version": info["nc_version"],
            "nc_begin": info["begin"], "nc_vsize": info["vsize"],
            "min": st["min"], "max": st["max"], "zero_fraction": st["zero_fraction"],
            "nonzero_fraction": st["nonzero_fraction"], "distinct_values": st["distinct_values"],
            "max_category_sum": st["max_category_sum"],
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
        print(f"sample {name} zero_fraction={st['zero_fraction']:.4f} distinct={st['distinct_values']} "
              f"forcing={r['datm_forcing']} istep1={info['istep1']}")
    for p in out_dir.iterdir():
        if p.name not in keep:
            p.unlink()
    idx = data_dir / "index" / DATASET_ID
    idx.mkdir(parents=True, exist_ok=True)
    with open(idx / "samples.jsonl.tmp", "w") as f:
        for row in rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(idx / "samples.jsonl.tmp", idx / "samples.jsonl")
    zf = [r["zero_fraction"] for r in rows]
    summary = {"samples": len(rows), "total_bytes": sum(r["sample_size_bytes"] for r in rows),
               "total_values": sum(r["value_count"] for r in rows),
               "zero_fraction_min": min(zf), "zero_fraction_max": max(zf),
               "zero_fraction_mean": round(sum(zf) / len(zf), 6),
               "forcing_counts": {k: sum(1 for r in rows if r["datm_forcing"] == k)
                                  for k in sorted({r["datm_forcing"] for r in rows})}}
    fdir = data_dir / "filtered" / DATASET_ID
    fdir.mkdir(parents=True, exist_ok=True)
    (fdir / "build_summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps(summary))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("discover")
    p.add_argument("--tails", required=True)
    p.add_argument("--archives-out", required=True)
    p.add_argument("--members-out", required=True)
    p = sub.add_parser("check-tail")
    for a in ("--year", "--tail", "--headers", "--archives", "--archives-out", "--members-out"):
        p.add_argument(a, required=True)
    p = sub.add_parser("compare")
    for a in ("--derived-archives", "--archives", "--derived-members", "--members"):
        p.add_argument(a, required=True)
    p = sub.add_parser("plan")
    p.add_argument("--archives", required=True)
    p.add_argument("--members", required=True)
    p = sub.add_parser("check-range")
    for a in ("--archives", "--year", "--headers", "--start"):
        p.add_argument(a, required=True)
    p = sub.add_parser("check-prefix")
    for a in ("--members", "--member", "--prefix"):
        p.add_argument(a, required=True)
    p = sub.add_parser("build")
    for a in ("--members", "--prefix-dir", "--data-dir"):
        p.add_argument(a, required=True)
    args = ap.parse_args()
    return {"discover": cmd_discover, "check-tail": cmd_check_tail, "compare": cmd_compare, "plan": cmd_plan,
            "check-range": cmd_check_range,
            "check-prefix": cmd_check_prefix, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
