#!/usr/bin/env python3
"""MTBLS13943 helper: ZIP central-directory resolution, member-range
validation, and a strict Agilent ChemStation GC/MS ``data.ms`` (version 2)
decoder.  Pure standard library.

Subcommands
  resolve   parse one ZIP tail (suffix range) and print the members.tsv row of
            the run's ``<run>.D\\data.ms`` entry
  member    validate one fetched member range (local header, DEFLATE end,
            CRC32, size, full data.ms decode, method/instrument strings)
  selftest  build a synthetic data.ms inside a real ZIP and round-trip it

data.ms layout (all integers big-endian), as observed in this study and in
the public rainbow/aston readers:
  0x000  pascal "2"                      file version
  0x004  pascal "GC / MS Data File"      file type
  0x018  pascal data name (run name)
  0x0B2  pascal acquisition date
  0x0D0  pascal MS model ("5977B")
  0x0E4  pascal acquisition method ("ScanSIM_Trp_MSTFA_2")
  0x10A  u16    data start word; data_start = 2*w - 2
  0x116  u32    scan count N
  scan k at p:  u16 wc (scan length in words, = 14 + 2*npairs)
                u32 retention time (ms)
                u16 wc-8, u16 1, u16 0
                u16 npairs
                u16 base-peak mass code, u16 base-peak abundance code
                npairs x (u16 mass code = m/z*20, u16 abundance code)
                u16 5, u16 4, u16 TIC high word, u32 TIC low word
                next scan at p + 2*wc
  index:        N x (u32 scan start word, u32 retention ms, u32 TIC low), ending
                exactly at end of file; scan start word = p/2 + 1
  abundance code: abundance = (v & 0x3FFF) * 8**(v >> 14)
"""
import argparse
import os
import re
import struct
import sys
import zlib

EXPECTED_METHOD = "ScanSIM_Trp_MSTFA_2"
EXPECTED_MODEL = "5977B"
EXPECTED_ACQ_FOLDER = "ScanSIM_Trp_MSTFA_2_split_280_inlet_VF-5MS.M"
MASS_CODE_MIN = 50 * 20     # scan range starts at m/z 50
MASS_CODE_MAX = 600 * 20    # protocol states a 50-600 Da scan
TIC_REL_TOL = 0.005         # |sum(decoded abundances) - TIC| <= 0.5% of TIC + npairs
                            # (one count per peak absorbs instrument rounding; e.g.
                            # A-23 scan 334 has a single peak decoding to 15, TIC 14)
MEMBERS_HEADER = ["run", "zip_bytes", "member_offset", "range_end",
                  "compressed_bytes", "uncompressed_bytes", "crc32", "acq_folder"]


class FormatError(Exception):
    pass


def pascal(d, off):
    n = d[off]
    return d[off + 1:off + 1 + n].decode("ascii", "strict")


# --------------------------------------------------------------------------
# data.ms decoding
# --------------------------------------------------------------------------
def parse_header(d):
    if len(d) < 0x200:
        raise FormatError("data.ms too short")
    h = {
        "version": pascal(d, 0x000),
        "file_type": pascal(d, 0x004),
        "data_name": pascal(d, 0x018),
        "acq_date": pascal(d, 0x0B2),
        "ms_model": pascal(d, 0x0D0),
        "method": pascal(d, 0x0E4),
        "data_start": 2 * struct.unpack_from(">H", d, 0x10A)[0] - 2,
        "scan_count": struct.unpack_from(">I", d, 0x116)[0],
    }
    if h["version"] != "2" or h["file_type"] != "GC / MS Data File":
        raise FormatError(f"not a ChemStation GC/MS v2 data file: {h['version']!r} {h['file_type']!r}")
    if not (0x200 <= h["data_start"] < len(d)):
        raise FormatError(f"bad data_start {h['data_start']}")
    if h["scan_count"] <= 0:
        raise FormatError("zero scans")
    return h


def iter_scans(d, h):
    """Yield (rt_ms, mass_codes_tuple, abundance_codes_tuple, tic) with strict
    structural checks; raises FormatError on any inconsistency."""
    n = h["scan_count"]
    p = h["data_start"]
    size = len(d)
    # Up-front damage check: the first trailing index entry must point at the
    # first scan.  Source runs D-20 and H-14 (excluded) are zero-filled from a
    # 4 MiB-aligned offset to EOF, which this catches with a clear message.
    if size < p + 12 * n or struct.unpack_from(">I", d, size - 12 * n)[0] != p // 2 + 1:
        tail_zero = len(d) - len(d.rstrip(b"\0"))
        raise FormatError(f"trailing scan index does not point at data start "
                          f"(file ends with {tail_zero} zero bytes; damaged/truncated source?)")
    starts = []
    prev_rt = -1
    for k in range(n):
        if p + 28 > size:
            raise FormatError(f"scan {k} header past EOF at {p}")
        wc, rt, w6, w8, w10, npairs = struct.unpack_from(">HIHHHH", d, p)
        if wc != 14 + 2 * npairs:
            raise FormatError(f"scan {k}: word count {wc} != 14 + 2*{npairs}")
        if npairs * 4 + 18 > wc * 2:
            raise FormatError(f"scan {k}: pairs overflow scan")
        if w6 != wc - 8 or w8 != 1 or w10 != 0:
            raise FormatError(f"scan {k}: unexpected header words {w6},{w8},{w10} (wc={wc})")
        end = p + 2 * wc
        if end > size:
            raise FormatError(f"scan {k} runs past EOF")
        if rt <= prev_rt:
            raise FormatError(f"scan {k}: retention time not increasing ({prev_rt} -> {rt})")
        prev_rt = rt
        v = struct.unpack_from(">%dH" % (2 * npairs), d, p + 18)
        masses = v[0::2]
        abund = v[1::2]
        t5, t4, tic_hi, tic = struct.unpack_from(">HHHI", d, p + 18 + 4 * npairs)
        if (t5, t4) != (5, 4):
            raise FormatError(f"scan {k}: unexpected trailer words {t5},{t4}")
        # The stored TIC is the instrument's sum over the unpacked abundances:
        # it confirms the base-8 code decoding (observed agreement within 3e-4).
        tic_full = (tic_hi << 32) | tic
        dsum = sum((a & 0x3FFF) << (3 * (a >> 14)) for a in abund)
        if abs(dsum - tic_full) > TIC_REL_TOL * tic_full + npairs:
            raise FormatError(f"scan {k}: decoded abundance sum {dsum} disagrees with stored TIC {tic_full}")
        if npairs:
            if masses[-1] < MASS_CODE_MIN or masses[0] > MASS_CODE_MAX:
                raise FormatError(f"scan {k}: mass code out of range {masses[-1]}..{masses[0]}")
            for i in range(npairs - 1):
                if masses[i] <= masses[i + 1]:
                    raise FormatError(f"scan {k}: mass codes not strictly descending at pair {i}")
        starts.append((p, rt, tic))
        yield rt, masses, abund, tic
        p = end
    # trailing per-scan index must close the file exactly
    if p + 12 * n != size:
        raise FormatError(f"scan data ends at {p}; index of {n}x12 would end at {p + 12 * n}, file is {size}")
    for k, (sp, rt, tic) in enumerate(starts):
        iw, irt, itic = struct.unpack_from(">III", d, p + 12 * k)
        if iw != sp // 2 + 1 or irt != rt or itic != tic:
            raise FormatError(f"index entry {k} ({iw},{irt},{itic}) != scan ({sp // 2 + 1},{rt},{tic})")


def decode_abundance(v):
    return (v & 0x3FFF) * (8 ** (v >> 14))


def check_identity(h, run):
    if h["method"] != EXPECTED_METHOD:
        raise FormatError(f"method {h['method']!r} != {EXPECTED_METHOD!r}")
    if h["ms_model"] != EXPECTED_MODEL:
        raise FormatError(f"MS model {h['ms_model']!r} != {EXPECTED_MODEL!r}")
    if run is not None and h["data_name"] != run:
        raise FormatError(f"data name {h['data_name']!r} != run {run!r}")


# --------------------------------------------------------------------------
# ZIP handling
# --------------------------------------------------------------------------
def parse_central_directory(tail, zip_bytes):
    base = zip_bytes - len(tail)
    e = tail.rfind(b"PK\x05\x06")
    if e < 0:
        raise FormatError("no end-of-central-directory record in tail")
    if tail.rfind(b"PK\x06\x06") >= 0 or tail.rfind(b"PK\x06\x07") >= 0:
        raise FormatError("ZIP64 archive not expected")
    _, disk, cdd, nd, nt, cdsize, cdoff, clen = struct.unpack_from("<IHHHHIIH", tail, e)
    if disk or cdd or nd != nt:
        raise FormatError("multi-disk ZIP not supported")
    if base + e != cdoff + cdsize or base + e + 22 + clen != zip_bytes:
        raise FormatError("EOCD offsets inconsistent with archive size")
    p = cdoff - base
    if p < 0:
        raise FormatError("central directory not inside tail; enlarge tail")
    entries = []
    for _ in range(nt):
        f = struct.unpack_from("<IHHHHHHIIIHHHHHII", tail, p)
        if f[0] != 0x02014B50:
            raise FormatError("bad central directory signature")
        name = tail[p + 46:p + 46 + f[10]].decode("cp437")
        entries.append({"name": name, "flag": f[3], "method": f[4], "crc": f[7],
                        "csize": f[8], "usize": f[9], "lho": f[16]})
        p += 46 + f[10] + f[11] + f[12]
    if p != cdoff - base + cdsize:
        raise FormatError("central directory length mismatch")
    return entries, cdoff


def resolve(tail, zip_bytes, run):
    entries, cdoff = parse_central_directory(tail, zip_bytes)
    want = f"{run}.D\\data.ms"
    hits = [x for x in entries if x["name"] == want]
    if len(hits) != 1:
        raise FormatError(f"{run}: {len(hits)} entries named {want!r}")
    m = hits[0]
    if m["method"] != 8 or m["flag"] & 0x09:
        raise FormatError(f"{run}: data.ms method {m['method']} flag {m['flag']:#x} not plain DEFLATE")
    later = sorted(x["lho"] for x in entries if x["lho"] > m["lho"])
    nxt = later[0] if later else cdoff
    # method folder: AcqData\<name>.M\ (as a directory entry and/or holding acq.ms)
    folders = sorted({mm.group(1) for x in entries
                      for mm in [re.match(r"^[^\\]+\.D\\AcqData\\([^\\]+\.M)\\", x["name"])] if mm})
    if not any(x["name"] == f"{run}.D\\dataSim.ms" for x in entries):
        raise FormatError(f"{run}: no dataSim.ms (not a ScanSIM run?)")
    folder = folders[0] if len(folders) == 1 else "|".join(folders) or "-"
    return [run, str(zip_bytes), str(m["lho"]), str(nxt - 1), str(m["csize"]),
            str(m["usize"]), "%08x" % m["crc"], folder]


def inflate_member(buf, row):
    """buf = bytes [member_offset, range_end] of the archive."""
    off, end = int(row["member_offset"]), int(row["range_end"])
    csz, usz, crc = int(row["compressed_bytes"]), int(row["uncompressed_bytes"]), int(row["crc32"], 16)
    if len(buf) != end - off + 1:
        raise FormatError(f"range length {len(buf)} != {end - off + 1}")
    sig, _ver, flag, meth, _t, _dt, lcrc, lcs, lus, nl, el = struct.unpack_from("<IHHHHHIIIHH", buf, 0)
    if sig != 0x04034B50:
        raise FormatError("bad local header signature")
    name = buf[30:30 + nl].decode("cp437")
    if name != f"{row['run']}.D\\data.ms":
        raise FormatError(f"local header name {name!r}")
    if meth != 8 or flag & 0x09:
        raise FormatError(f"local header method {meth} flag {flag:#x}")
    if (lcrc, lcs, lus) != (crc, csz, usz):
        raise FormatError("local header crc/sizes differ from central directory")
    start = 30 + nl + el
    if start + csz != len(buf):
        raise FormatError(f"compressed data ({start}+{csz}) does not end at next member ({len(buf)})")
    o = zlib.decompressobj(-15)
    raw = o.decompress(buf[start:start + csz]) + o.flush()
    if not o.eof or o.unused_data:
        raise FormatError("DEFLATE stream not terminated exactly at compressed size")
    if len(raw) != usz or (zlib.crc32(raw) & 0xFFFFFFFF) != crc:
        raise FormatError("inflated size or CRC32 mismatch")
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
def synth_datams(run, scans, method=EXPECTED_METHOD, model=EXPECTED_MODEL):
    data_start = 0x1688
    hdr = bytearray(data_start)

    def put_pascal(off, s):
        b = s.encode("ascii")
        hdr[off] = len(b)
        hdr[off + 1:off + 1 + len(b)] = b

    put_pascal(0x000, "2")
    put_pascal(0x004, "GC / MS Data File")
    put_pascal(0x018, run)
    put_pascal(0x0B2, "06 Dec 23  05:14 pm")
    put_pascal(0x0D0, model)
    put_pascal(0x0E4, method)
    struct.pack_into(">H", hdr, 0x10A, data_start // 2 + 1)
    struct.pack_into(">I", hdr, 0x116, len(scans))
    body = bytearray()
    index = bytearray()
    for rt, pairs in scans:
        p = data_start + len(body)
        n = len(pairs)
        wc = 14 + 2 * n
        tic = sum(decode_abundance(a) for _, a in pairs)
        bp = max(pairs, key=lambda x: decode_abundance(x[1])) if pairs else (0, 0)
        body += struct.pack(">HIHHHHHH", wc, rt, wc - 8, 1, 0, n, bp[0], bp[1])
        for m, a in pairs:
            body += struct.pack(">HH", m, a)
        body += struct.pack(">HHHI", 5, 4, tic >> 32, tic & 0xFFFFFFFF)
        tic &= 0xFFFFFFFF
        index += struct.pack(">III", p // 2 + 1, rt, tic)
    return bytes(hdr) + bytes(body) + bytes(index)


def selftest(workdir):
    import io
    import random
    import zipfile
    rnd = random.Random(13943)
    run = "Z-01"
    scans = []
    rt = 150000
    for k in range(60):
        rt += rnd.randint(400, 500)
        if k in (10, 11):
            scans.append((rt, []))
            continue
        ms = sorted(rnd.sample(range(MASS_CODE_MIN, 550 * 20), rnd.randint(1, 300)), reverse=True)
        scans.append((rt, [(m, rnd.randint(0, 0xFFFF)) for m in ms]))
    raw = synth_datams(run, scans)
    zb = io.BytesIO()
    with zipfile.ZipFile(zb, "w") as z:
        z.writestr(f"{run}.D\\acqmeth.txt", b"x" * 500, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr(f"{run}.D\\data.ms", raw, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr(f"{run}.D\\dataSim.ms", b"y" * 999, compress_type=zipfile.ZIP_DEFLATED)
        z.writestr(f"{run}.D\\AcqData\\{EXPECTED_ACQ_FOLDER}\\acq.ms", b"z" * 50,
                   compress_type=zipfile.ZIP_DEFLATED)
    zbytes = zb.getvalue()
    tail = zbytes[-8192:]
    row = dict(zip(MEMBERS_HEADER, resolve(tail, len(zbytes), run)))
    assert row["acq_folder"] == EXPECTED_ACQ_FOLDER, row
    rng = zbytes[int(row["member_offset"]):int(row["range_end"]) + 1]
    path = os.path.join(workdir, "selftest.zipmember")
    with open(path, "wb") as f:
        f.write(rng)
    h, got = decode_run(path, row)
    assert h["scan_count"] == len(scans)
    assert len(got) == len(scans)
    for (rt0, pairs), (rt1, ms, ab, _tic) in zip(scans, got):
        assert rt0 == rt1
        assert list(ms) == [m for m, _ in pairs] and list(ab) == [a for _, a in pairs]
    # corruptions must be rejected
    bad = bytearray(raw)
    struct.pack_into(">I", bad, 0x116, len(scans) + 1)
    bad_code = bytearray(raw)
    p0 = 0x1688 + 18 + 2  # abundance code of the first pair of scan 0
    struct.pack_into(">H", bad_code, p0, struct.unpack_from(">H", raw, p0)[0] ^ 0xC000)
    for label, blob in (("scan count", bytes(bad)), ("truncated", raw[:-12]), ("extra", raw + b"\0" * 12),
                        ("abundance exponent", bytes(bad_code)),
                        ("zero-filled tail", raw[:0x2000] + b"\0" * (len(raw) - 0x2000))):
        try:
            list(iter_scans(blob, parse_header(blob)))
        except FormatError:
            pass
        else:
            raise AssertionError(f"corruption not detected: {label}")
    try:
        check_identity(parse_header(synth_datams(run, scans[:3], method="Other")), run)
    except FormatError:
        pass
    else:
        raise AssertionError("method mismatch not detected")
    try:
        inflate_member(rng[:-1] + bytes([rng[-1] ^ 1]), row)
    except (FormatError, zlib.error):
        pass
    else:
        raise AssertionError("corrupted member not detected")
    os.remove(path)
    print(f"selftest ok: {len(scans)} scans, {sum(len(p) for _, p in scans)} pairs round-tripped; corruptions rejected")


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
                raise FormatError("tail response is not a 206 partial with Content-Range")
            s0, e0, total = map(int, cr[-1])
            tail = open(a.tail, "rb").read()
            if e0 != total - 1 or len(tail) != e0 - s0 + 1:
                raise FormatError("tail range does not end at archive end")
            print("\t".join(resolve(tail, total, a.run)))
        elif a.cmd == "member":
            rows = {x["run"]: x for x in read_members(a.members)}
            row = rows[a.run]
            hdr = open(a.headers, encoding="latin-1").read()
            want = f"bytes {row['member_offset']}-{row['range_end']}/{row['zip_bytes']}"
            if not re.search(r"(?m)^HTTP/\S+\s+206", hdr) or want.lower() not in hdr.lower():
                raise FormatError(f"response is not 206 with Content-Range {want}")
            h, scans = decode_run(a.range_file, row)
            pairs = sum(len(x[1]) for x in scans)
            print(f"member ok {a.run}: scans={len(scans)} pairs={pairs} method={h['method']} "
                  f"model={h['ms_model']} acq_date={h['acq_date']!r}")
        elif a.cmd == "selftest":
            selftest(a.workdir)
    except FormatError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
