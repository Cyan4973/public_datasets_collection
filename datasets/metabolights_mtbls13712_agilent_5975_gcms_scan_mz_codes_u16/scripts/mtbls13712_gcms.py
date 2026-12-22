#!/usr/bin/env python3
"""MTBLS13712 helper: ZIP central-directory resolution, member-range
validation, and a strict decoder for the Agilent ChemStation GC/MS
``DATA.MS`` files of this study (Agilent 6890 GC + 5975 MSD, method
TH_STD_AUTO).  Pure standard library.

Subcommands
  resolve   parse one ZIP tail (suffix range + response headers) and print the
            members.tsv row of the run's ``<run>.D/DATA.MS`` entry (member name
            matched case-insensitively)
  member    validate one fetched member range.  Exit status 0 = ok,
            2 = transport / integrity failure (wrong Content-Range, local
            header, DEFLATE end, data descriptor, size or CRC32: refetch),
            3 = the archived file is intact (CRC matches) but its DATA.MS is
            structurally damaged (source damage: exclude the run, never pad)
  selftest  build a synthetic DATA.MS inside a real ZIP and round-trip it,
            then check that corruptions are rejected

DATA.MS layout as observed in all 333 TW runs of this study (integers
big-endian; header fields re-checked for every run, not assumed):
  0x000  pascal "2"                      file version
  0x004  pascal "GC / MS DATA FILE"      file type (upper case in this study)
  0x018  pascal data name, space padded  (== run name after strip)
  0x058  pascal operator
  0x0B2  pascal acquisition date
  0x0D0  pascal MS model ("MSD")
  0x0E4  pascal acquisition method ("TH_STD_AUTO", space padded)
  0x104  u32    index start word;  index_start = 2*w - 2
  0x10A  u16    data start word;   data_start  = 2*w - 2   (5768 here)
  0x116  u32    scan count N                               (8473 here)
  scan k at p:  u16 wc (scan length in words, = 14 + 2*npairs)
                u32 retention time (ms)
                u16 wc-8, u16 1, u16 0
                u16 npairs
                u16 base-peak mass word, u16 base-peak abundance word
                npairs x (u16 mass word = round(m/z*20), u16 abundance word)
                u16 5, u16 4, u16 TIC high word, u32 TIC low word
                next scan at p + 2*wc
  index 1 at index_start: N x (u32 scan start word, u32 rt ms, u32 TIC low)
  index 2 right after:    N x (u32 scan start word, u32 rt ms, u32 other)
  then zero padding (< 512 bytes) up to a file size multiple of 512.
  abundance word: abundance = (v & 0x3FFF) * 8**(v >> 14)  (checked vs TIC)
"""
import argparse
import os
import re
import struct
import sys
import zlib

EXPECTED_METHOD = "TH_STD_AUTO"
EXPECTED_MODEL = "MSD"
EXPECTED_FILE_TYPE = "GC / MS DATA FILE"
MASS_CODE_MIN = 40 * 20     # acqmeth.txt [Scan Parameters] Low Mass 40.0
MASS_CODE_MAX = 600 * 20    # acqmeth.txt [Scan Parameters] High Mass 600.0
TIC_REL_TOL = 0.01          # |sum(decoded abundances) - TIC| <= 1% TIC + npairs
                            # (probed worst case 0.43% on a low-TIC scan of TW322)
MEMBERS_HEADER = ["run", "zip_bytes", "member_offset", "range_end",
                  "compressed_bytes", "uncompressed_bytes", "crc32", "member_name"]


class FormatError(Exception):
    """Structural problem in an intact (CRC-valid) DATA.MS."""


class IntegrityError(Exception):
    """Transport / ZIP-level problem: the fetched bytes are not the pinned member."""


def pascal(d, off):
    n = d[off]
    return d[off + 1:off + 1 + n].decode("latin-1")


# --------------------------------------------------------------------------
# DATA.MS decoding
# --------------------------------------------------------------------------
def parse_header(d):
    if len(d) < 0x200:
        raise FormatError("DATA.MS too short")
    h = {
        "version": pascal(d, 0x000),
        "file_type": pascal(d, 0x004),
        "data_name": pascal(d, 0x018).strip(),
        "operator": pascal(d, 0x058).strip(" \0"),
        "acq_date": pascal(d, 0x0B2).strip(),
        "ms_model": pascal(d, 0x0D0).strip(),
        "method": pascal(d, 0x0E4).strip(),
        "index_start": 2 * struct.unpack_from(">I", d, 0x104)[0] - 2,
        "data_start": 2 * struct.unpack_from(">H", d, 0x10A)[0] - 2,
        "scan_count": struct.unpack_from(">I", d, 0x116)[0],
    }
    if h["version"] != "2" or h["file_type"] != EXPECTED_FILE_TYPE:
        raise FormatError(f"not a ChemStation 'GC / MS DATA FILE': {h['version']!r} {h['file_type']!r}")
    if not (0x200 <= h["data_start"] < len(d)):
        raise FormatError(f"bad data_start {h['data_start']}")
    if h["scan_count"] <= 0:
        raise FormatError("zero scans")
    if not (h["data_start"] < h["index_start"] <= len(d) - 24 * h["scan_count"]):
        raise FormatError(f"index start {h['index_start']} inconsistent with file size {len(d)}")
    return h


def check_identity(h, run):
    if h["method"] != EXPECTED_METHOD:
        raise FormatError(f"method {h['method']!r} != {EXPECTED_METHOD!r}")
    if h["ms_model"] != EXPECTED_MODEL:
        raise FormatError(f"MS model {h['ms_model']!r} != {EXPECTED_MODEL!r}")
    if run is not None and h["data_name"] != run:
        raise FormatError(f"data name {h['data_name']!r} != run {run!r}")


def iter_scans(d, h):
    """Walk the scan length chain.  Yield (rt_ms, mass_words, abundance_words)
    with strict structural checks; raise FormatError on any inconsistency."""
    n = h["scan_count"]
    p = h["data_start"]
    size = len(d)
    ix = h["index_start"]
    # Up-front damage check: the first entry of each index table must point at
    # the first scan.  A zero-filled tail (seen in the sibling study
    # MTBLS13943) fails here with a clear message.
    if (struct.unpack_from(">I", d, ix)[0] != p // 2 + 1
            or struct.unpack_from(">I", d, ix + 12 * n)[0] != p // 2 + 1):
        tail_zero = size - len(d.rstrip(b"\0"))
        raise FormatError(f"scan index does not point at data start (file ends with "
                          f"{tail_zero} zero bytes; damaged/truncated source?)")
    starts = []
    prev_rt = -1
    for k in range(n):
        if p + 28 > ix:
            raise FormatError(f"scan {k} header past index start at {p}")
        wc, rt, w6, w8, w10, npairs = struct.unpack_from(">HIHHHH", d, p)
        if wc != 14 + 2 * npairs:
            raise FormatError(f"scan {k}: word count {wc} != 14 + 2*{npairs}")
        if w6 != wc - 8 or w8 != 1 or w10 != 0:
            raise FormatError(f"scan {k}: unexpected header words {w6},{w8},{w10} (wc={wc})")
        end = p + 2 * wc
        if end > ix:
            raise FormatError(f"scan {k} runs into the index")
        if rt <= prev_rt:
            raise FormatError(f"scan {k}: retention time not increasing ({prev_rt} -> {rt})")
        prev_rt = rt
        v = struct.unpack_from(">%dH" % (2 * npairs), d, p + 18)
        masses = v[0::2]
        abund = v[1::2]
        t5, t4, tic_hi, tic = struct.unpack_from(">HHHI", d, p + 18 + 4 * npairs)
        if (t5, t4) != (5, 4):
            raise FormatError(f"scan {k}: unexpected trailer words {t5},{t4}")
        tic_full = (tic_hi << 32) | tic
        dsum = sum((a & 0x3FFF) << (3 * (a >> 14)) for a in abund)
        if abs(dsum - tic_full) > TIC_REL_TOL * tic_full + npairs:
            raise FormatError(f"scan {k}: decoded abundance sum {dsum} disagrees with stored TIC {tic_full}")
        if npairs:
            if masses[-1] < MASS_CODE_MIN or masses[0] > MASS_CODE_MAX:
                raise FormatError(f"scan {k}: mass word out of range {masses[-1]}..{masses[0]}")
            for i in range(npairs - 1):
                if masses[i] <= masses[i + 1]:
                    raise FormatError(f"scan {k}: mass words not strictly descending at pair {i}")
        starts.append((p // 2 + 1, rt, tic))
        yield rt, masses, abund
        p = end
    # the scan chain must end exactly where the index tables begin
    if p != ix:
        raise FormatError(f"scan data ends at {p}, header index start is {ix}")
    for k, (sw, rt, tic) in enumerate(starts):
        a = struct.unpack_from(">III", d, ix + 12 * k)
        b = struct.unpack_from(">III", d, ix + 12 * (n + k))
        if a != (sw, rt, tic):
            raise FormatError(f"index-1 entry {k} {a} != scan ({sw},{rt},{tic})")
        if b[:2] != (sw, rt):
            raise FormatError(f"index-2 entry {k} {b[:2]} != scan ({sw},{rt})")
    tail = d[ix + 24 * n:]
    if len(tail) >= 512 or len(d) % 512 or tail.count(0) != len(tail):
        raise FormatError(f"{len(tail)} bytes after the index tables are not zero padding to a 512-byte block "
                          f"(file size {len(d)})")


def decode_abundance(v):
    return (v & 0x3FFF) * (8 ** (v >> 14))


# --------------------------------------------------------------------------
# ZIP handling
# --------------------------------------------------------------------------
def parse_central_directory(tail, zip_bytes):
    base = zip_bytes - len(tail)
    e = tail.rfind(b"PK\x05\x06")
    if e < 0:
        raise IntegrityError("no end-of-central-directory record in tail")
    if tail.rfind(b"PK\x06\x06") >= 0 or tail.rfind(b"PK\x06\x07") >= 0:
        raise IntegrityError("ZIP64 archive not expected")
    _, disk, cdd, nd, nt, cdsize, cdoff, clen = struct.unpack_from("<IHHHHIIH", tail, e)
    if disk or cdd or nd != nt:
        raise IntegrityError("multi-disk ZIP not supported")
    if base + e != cdoff + cdsize or base + e + 22 + clen != zip_bytes:
        raise IntegrityError("EOCD offsets inconsistent with archive size")
    p = cdoff - base
    if p < 0:
        raise IntegrityError("central directory not inside tail; enlarge tail")
    entries = []
    for _ in range(nt):
        f = struct.unpack_from("<IHHHHHHIIIHHHHHII", tail, p)
        if f[0] != 0x02014B50:
            raise IntegrityError("bad central directory signature")
        name = tail[p + 46:p + 46 + f[10]].decode("utf-8" if f[3] & 0x800 else "cp437")
        entries.append({"name": name, "flag": f[3], "method": f[4], "crc": f[7],
                        "csize": f[8], "usize": f[9], "lho": f[16]})
        p += 46 + f[10] + f[11] + f[12]
    if p != cdoff - base + cdsize:
        raise IntegrityError("central directory length mismatch")
    return entries, cdoff


def resolve(tail, zip_bytes, run):
    entries, cdoff = parse_central_directory(tail, zip_bytes)
    pat = re.compile(re.escape(run) + r"\.D[/\\]DATA\.MS", re.IGNORECASE)
    hits = [x for x in entries if pat.fullmatch(x["name"])]
    if len(hits) != 1:
        raise IntegrityError(f"{run}: {len(hits)} entries matching {run}.D/DATA.MS")
    m = hits[0]
    if m["method"] != 8 or m["flag"] & 0x01:
        raise IntegrityError(f"{run}: DATA.MS method {m['method']} flag {m['flag']:#x} not plain DEFLATE")
    later = sorted(x["lho"] for x in entries if x["lho"] > m["lho"])
    nxt = later[0] if later else cdoff
    return [run, str(zip_bytes), str(m["lho"]), str(nxt - 1), str(m["csize"]),
            str(m["usize"]), "%08x" % m["crc"], m["name"]]


def inflate_member(buf, row):
    """buf = bytes [member_offset, range_end] of the archive.  Raises
    IntegrityError unless it is exactly the pinned member."""
    off, end = int(row["member_offset"]), int(row["range_end"])
    csz, usz, crc = int(row["compressed_bytes"]), int(row["uncompressed_bytes"]), int(row["crc32"], 16)
    if len(buf) != end - off + 1:
        raise IntegrityError(f"range length {len(buf)} != {end - off + 1}")
    sig, _ver, flag, meth, _t, _dt, lcrc, lcs, lus, nl, el = struct.unpack_from("<IHHHHHIIIHH", buf, 0)
    if sig != 0x04034B50:
        raise IntegrityError("bad local header signature")
    name = buf[30:30 + nl].decode("utf-8" if flag & 0x800 else "cp437")
    if name != row["member_name"]:
        raise IntegrityError(f"local header name {name!r} != {row['member_name']!r}")
    if meth != 8 or flag & 0x01:
        raise IntegrityError(f"local header method {meth} flag {flag:#x}")
    start = 30 + nl + el
    if flag & 0x08:
        # sizes/CRC live in the data descriptor after the compressed data
        dd = buf[start + csz:]
        if dd[:4] == b"PK\x07\x08":
            dd = dd[4:]
        if len(dd) != 12 or struct.unpack("<III", dd) != (crc, csz, usz):
            raise IntegrityError("data descriptor does not match pinned crc/sizes or does not end the range")
        if (lcrc, lcs, lus) not in ((0, 0, 0), (crc, csz, usz)):
            raise IntegrityError("local header crc/sizes inconsistent")
    else:
        if (lcrc, lcs, lus) != (crc, csz, usz):
            raise IntegrityError("local header crc/sizes differ from central directory")
        if start + csz != len(buf):
            raise IntegrityError("compressed data does not end at next member")
    o = zlib.decompressobj(-15)
    try:
        raw = o.decompress(buf[start:start + csz]) + o.flush()
    except zlib.error as exc:
        raise IntegrityError(f"DEFLATE error: {exc}")
    if not o.eof or o.unused_data:
        raise IntegrityError("DEFLATE stream not terminated exactly at compressed size")
    if len(raw) != usz or (zlib.crc32(raw) & 0xFFFFFFFF) != crc:
        raise IntegrityError("inflated size or CRC32 mismatch")
    return raw


def read_members(path):
    rows = []
    with open(path, encoding="utf-8") as f:
        header = f.readline().rstrip("\n").split("\t")
        if header != MEMBERS_HEADER:
            raise SystemExit(f"FATAL: unexpected members.tsv header {header}")
        for line in f:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def decode_run(range_path, row):
    """Return (header, scans list) for one fetched member range."""
    with open(range_path, "rb") as f:
        buf = f.read()
    raw = inflate_member(buf, row)
    h = parse_header(raw)
    check_identity(h, row["run"])
    scans = list(iter_scans(raw, h))
    return h, scans


# --------------------------------------------------------------------------
# synthetic self-test
# --------------------------------------------------------------------------
DATA_START = 5768


def synth_datams(run, scans, method=EXPECTED_METHOD, model=EXPECTED_MODEL):
    hdr = bytearray(DATA_START)

    def put_pascal(off, s):
        b = s.encode("latin-1")
        hdr[off] = len(b)
        hdr[off + 1:off + 1 + len(b)] = b

    put_pascal(0x000, "2")
    put_pascal(0x004, EXPECTED_FILE_TYPE)
    put_pascal(0x018, run.rjust(22))
    put_pascal(0x058, "Synthetic".rjust(20))
    put_pascal(0x0B2, " 5 Sep 18   7:33 am")
    put_pascal(0x0D0, model)
    put_pascal(0x0E4, method.ljust(19))
    struct.pack_into(">H", hdr, 0x10A, DATA_START // 2 + 1)
    struct.pack_into(">I", hdr, 0x116, len(scans))
    body = bytearray()
    idx1 = bytearray()
    idx2 = bytearray()
    for rt, pairs in scans:
        p = DATA_START + len(body)
        n = len(pairs)
        wc = 14 + 2 * n
        tic = sum(decode_abundance(a) for _, a in pairs)
        bp = max(pairs, key=lambda x: decode_abundance(x[1])) if pairs else (0, 0)
        body += struct.pack(">HIHHHHHH", wc, rt, wc - 8, 1, 0, n, bp[0], bp[1])
        for m, a in pairs:
            body += struct.pack(">HH", m, a)
        body += struct.pack(">HHHI", 5, 4, tic >> 32, tic & 0xFFFFFFFF)
        idx1 += struct.pack(">III", p // 2 + 1, rt, tic & 0xFFFFFFFF)
        idx2 += struct.pack(">III", p // 2 + 1, rt, bp[1])
    ix = DATA_START + len(body)
    struct.pack_into(">I", hdr, 0x104, ix // 2 + 1)
    raw = bytes(hdr) + bytes(body) + bytes(idx1) + bytes(idx2)
    return raw + b"\0" * ((-len(raw)) % 512)


def selftest(workdir):
    import io
    import random
    import zipfile
    rnd = random.Random(13712)
    run = "TW999a"
    scans = []
    rt = 245585
    for k in range(80):
        rt += rnd.randint(380, 384)
        if k in (10, 11):
            scans.append((rt, []))
            continue
        ms = sorted(rnd.sample(range(MASS_CODE_MIN, MASS_CODE_MAX + 1), rnd.randint(1, 127)), reverse=True)
        scans.append((rt, [(m, rnd.choice([rnd.randint(150, 0x3FFF), rnd.randint(0, 0xFFFF)])) for m in ms]))
    raw = synth_datams(run, scans)
    zb = io.BytesIO()
    with zipfile.ZipFile(zb, "w") as z:
        z.writestr(f"{run}.D/acqmeth.txt", b"x" * 500, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr(f"{run}.D/DATA.MS", raw, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr(f"{run}.D/tic_front.csv", b"y" * 999, compress_type=zipfile.ZIP_DEFLATED)
    zbytes = zb.getvalue()
    # mixed-case lookup must also resolve
    row = dict(zip(MEMBERS_HEADER, resolve(zbytes[-8192:], len(zbytes), run)))
    assert row["member_name"] == f"{run}.D/DATA.MS", row
    rng = zbytes[int(row["member_offset"]):int(row["range_end"]) + 1]
    path = os.path.join(workdir, "selftest.zipmember")
    with open(path, "wb") as f:
        f.write(rng)
    h, got = decode_run(path, row)
    assert h["scan_count"] == len(scans) and h["data_name"] == run
    assert len(got) == len(scans)
    for (rt0, pairs), (rt1, ms, ab) in zip(scans, got):
        assert rt0 == rt1
        assert list(ms) == [m for m, _ in pairs] and list(ab) == [a for _, a in pairs]

    # data-descriptor variant (flag bit 3, as written by the upstream archiver)
    dd_row, dd_rng = _with_data_descriptor(row, rng)
    with open(path, "wb") as f:
        f.write(dd_rng)
    h2, got2 = decode_run(path, dd_row)
    assert [g[1] for g in got2] == [g[1] for g in got]

    # structural corruptions of an intact file must raise FormatError
    def patched(off, fmt, val):
        b = bytearray(raw)
        struct.pack_into(fmt, b, off, val)
        return bytes(b)

    p0 = DATA_START
    np0 = struct.unpack_from(">H", raw, p0 + 12)[0]
    cases = [
        ("scan count", patched(0x116, ">I", len(scans) + 1)),
        ("truncated", raw[:-512]),
        ("extra block", raw + b"\0" * 512),
        ("nonzero padding", raw[:-1] + b"\x01"),
        ("mass order", patched(p0 + 18, ">H", struct.unpack_from(">H", raw, p0 + 22)[0]) if np0 > 1 else None),
        ("mass range", patched(p0 + 18, ">H", MASS_CODE_MAX + 2)),
        ("abundance exponent", patched(p0 + 20, ">H", struct.unpack_from(">H", raw, p0 + 20)[0] ^ 0xC000)),
        ("record size", patched(p0, ">H", 14 + 2 * np0 + 2)),
        ("zero-filled tail", raw[:0x2000] + b"\0" * (len(raw) - 0x2000)),
        ("method", synth_datams(run, scans[:3], method="OTHER")),
    ]
    for label, blob in cases:
        if blob is None:
            continue
        try:
            hh = parse_header(blob)
            check_identity(hh, run)
            list(iter_scans(blob, hh))
        except FormatError:
            pass
        else:
            raise AssertionError(f"corruption not detected: {label}")
    # a damaged member range must raise IntegrityError
    for label, bad in (("flipped byte", rng[:200] + bytes([rng[200] ^ 1]) + rng[201:]),
                       ("short", rng[:-1])):
        try:
            inflate_member(bad, row)
        except IntegrityError:
            pass
        else:
            raise AssertionError(f"integrity failure not detected: {label}")
    os.remove(path)
    print(f"selftest ok: {len(scans)} scans, {sum(len(p) for _, p in scans)} pairs round-tripped "
          f"(plain and data-descriptor members); {len([c for c in cases if c[1]])} structural and 2 integrity corruptions rejected")


def _with_data_descriptor(row, rng):
    """Rewrite a plain member range as flag-bit-3 member with zeroed local
    sizes and a signed data descriptor."""
    nl, el = struct.unpack_from("<HH", rng, 26)
    csz, usz, crc = int(row["compressed_bytes"]), int(row["uncompressed_bytes"]), int(row["crc32"], 16)
    lh = bytearray(rng[:30 + nl + el])
    flag = struct.unpack_from("<H", lh, 6)[0] | 0x08
    struct.pack_into("<H", lh, 6, flag)
    struct.pack_into("<III", lh, 14, 0, 0, 0)
    data = rng[30 + nl + el:30 + nl + el + csz]
    out = bytes(lh) + data + b"PK\x07\x08" + struct.pack("<III", crc, csz, usz)
    r = dict(row)
    r["range_end"] = str(int(row["member_offset"]) + len(out) - 1)
    return r, out


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("resolve")
    r.add_argument("--tail", required=True)
    r.add_argument("--headers", required=True)
    r.add_argument("--run", required=True)
    m = sub.add_parser("member")
    m.add_argument("--range-file", required=True)
    m.add_argument("--headers", required=True)
    m.add_argument("--members", required=True)
    m.add_argument("--run", required=True)
    s = sub.add_parser("selftest")
    s.add_argument("--workdir", required=True)
    a = ap.parse_args()

    try:
        if a.cmd == "resolve":
            hdr = open(a.headers, encoding="latin-1").read()
            cr = re.findall(r"(?im)^content-range:\s*bytes\s+(\d+)-(\d+)/(\d+)", hdr)
            if not cr or not re.search(r"(?m)^HTTP/\S+\s+206", hdr):
                raise IntegrityError("tail response is not a 206 partial with Content-Range")
            s0, e0, total = map(int, cr[-1])
            tail = open(a.tail, "rb").read()
            if e0 != total - 1 or len(tail) != e0 - s0 + 1:
                raise IntegrityError("tail range does not end at archive end")
            print("\t".join(resolve(tail, total, a.run)))
        elif a.cmd == "member":
            rows = {x["run"]: x for x in read_members(a.members)}
            row = rows[a.run]
            hdr = open(a.headers, encoding="latin-1").read()
            # every (possibly resumed) response must be a 206 inside the pinned archive size
            crs = re.findall(r"(?im)^content-range:\s*bytes\s+(\d+)-(\d+)/(\d+)", hdr)
            codes = re.findall(r"(?m)^HTTP/\S+\s+(\d+)", hdr)
            if not crs or any(int(t) != int(row["zip_bytes"]) or int(e) != int(row["range_end"]) for _s, e, t in crs) \
                    or not codes or codes[-1] != "206":
                raise IntegrityError(f"responses are not 206 with Content-Range .../{row['zip_bytes']} "
                                     f"ending at {row['range_end']}")
            h, scans = decode_run(a.range_file, row)
            pairs = sum(len(x[1]) for x in scans)
            print(f"member ok {a.run}: scans={len(scans)} pairs={pairs} method={h['method']} "
                  f"model={h['ms_model']} acq_date={h['acq_date']!r}")
        elif a.cmd == "selftest":
            selftest(a.workdir)
    except IntegrityError as exc:
        print(f"INTEGRITY: {exc}", file=sys.stderr)
        sys.exit(2)
    except FormatError as exc:
        print(f"SOURCE-DAMAGE: {exc}", file=sys.stderr)
        sys.exit(3)


if __name__ == "__main__":
    main()
