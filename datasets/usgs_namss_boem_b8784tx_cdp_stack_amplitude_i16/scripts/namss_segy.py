#!/usr/bin/env python3
"""NAMSS B-87-84-TX CDP-stack SEG-Y helper (pure standard library).

Subcommands
  selftest                       exact IBM decoder + SEG-Y walker on synthetic input
  check-cd FILE SHA256 ZIPSIZE   validate the fetched central-directory+EOCD tail,
                                 print one TSV row per Data/SEGY/*.segy member
  check-head FILE NAME LHO CS US CRC
                                 validate a member's local header + deflate prefix,
                                 print "conforming <data_offset> <traces>" or
                                 "excluded <reason>"
  check-member FILE CS US CRC TRACES
                                 inflate a fetched raw deflate stream, check CRC32,
                                 length and full SEG-Y structure
  build --data-dir D --recipe-dir R
                                 emit one little-endian int16 sample per line

Decoding rule: every trace sample is a big-endian IBM System/360 single
(sign bit, 7-bit excess-64 base-16 exponent, 24-bit fraction). The value
sign * frac * 16**(exp-64) / 2**24 is computed with exact integer arithmetic;
it MUST be an integer within [-32768, 32767] (the archive stores an int16
processing output in IBM-float words), otherwise the build fails.
"""
import array
import collections
import hashlib
import json
import os
import struct
import sys
import zlib

DATASET_ID = "usgs_namss_boem_b8784tx_cdp_stack_amplitude_i16"
SERIES_ID = "cdp_stack_amplitude_i16"
NS = 1725
DT_US = 4000
FMT = 1
SORT = 4
FOLD = 120
TRACE_BYTES = 240 + 4 * NS  # 7140
FILE_HEADER = 3600
ZIP_SIZE = 836136062
CD_OFFSET = 836129015
CD_SIZE = 7025
CD_ENTRIES = 102
SEGY_MEMBERS = 96


class DecodeError(ValueError):
    pass


def ibm_word_to_int16(w):
    """Exact integer decode of one IBM single; fail unless integral int16."""
    frac = w & 0xFFFFFF
    if frac == 0:
        return 0
    exp = (w >> 24) & 0x7F
    shift = 4 * (exp - 64) - 24
    if shift >= 0:
        if shift > 16:
            raise DecodeError("IBM word %08x is out of int16 range" % w)
        v = frac << shift
    else:
        if -shift >= 64 or frac & ((1 << -shift) - 1):
            raise DecodeError("IBM word %08x is not an integer" % w)
        v = frac >> -shift
    if w >> 31:
        v = -v
    if v < -32768 or v > 32767:
        raise DecodeError("IBM word %08x decodes to %d, outside int16" % (w, v))
    return v


def parse_binary_header(u):
    if len(u) < FILE_HEADER:
        raise DecodeError("SEG-Y file shorter than 3600 bytes")
    bh = u[3200:3600]
    dt, dt_orig, ns, ns_orig, fmt, fold, sort = struct.unpack(">hhhhhhh", bh[16:30])
    n_ext = struct.unpack(">h", bh[304:306])[0]
    return {"dt": dt, "ns": ns, "fmt": fmt, "fold": fold, "sort": sort, "n_ext": n_ext}


def conforming(h):
    return (h["fmt"], h["ns"], h["dt"], h["sort"], h["fold"]) == (FMT, NS, DT_US, SORT, FOLD)


def walk_traces(u, expected_traces=None):
    """Validate SEG-Y structure; return trace count. Raises on any deviation."""
    h = parse_binary_header(u)
    if not conforming(h):
        raise DecodeError("non-conforming binary header %r" % h)
    if h["n_ext"] not in (0,):
        raise DecodeError("unexpected extended textual headers %d" % h["n_ext"])
    body = len(u) - FILE_HEADER
    ntr, rem = divmod(body, TRACE_BYTES)
    if rem or ntr == 0:
        raise DecodeError("trace region %d bytes is not a positive multiple of %d" % (body, TRACE_BYTES))
    if expected_traces is not None and ntr != expected_traces:
        raise DecodeError("trace count %d != pinned %d" % (ntr, expected_traces))
    for t in range(ntr):
        o = FILE_HEADER + t * TRACE_BYTES
        tns, tdt = struct.unpack(">Hh", u[o + 114:o + 118])
        if tns != NS or tdt != DT_US:
            raise DecodeError("trace %d header ns/dt %d/%d" % (t, tns, tdt))
    return ntr


def trace_payload(u, ntr):
    """Concatenate the ns-word payloads (trace headers dropped)."""
    return b"".join(u[FILE_HEADER + t * TRACE_BYTES + 240:FILE_HEADER + (t + 1) * TRACE_BYTES] for t in range(ntr))


def decode_payload(payload, cache):
    """Big-endian IBM words -> array('h') via exact decode (memoized per word)."""
    words = array.array("I")
    if words.itemsize != 4:
        raise SystemExit("array('I') is not 32-bit on this platform")
    words.frombytes(payload)
    if sys.byteorder == "little":
        words.byteswap()
    counts = collections.Counter(words)
    for w in counts:
        if w not in cache:
            cache[w] = ibm_word_to_int16(w)
    out = array.array("h", [cache[w] for w in words])
    return counts, out


def inflate_member(path, cs, us, crc):
    raw = open(path, "rb").read()
    if len(raw) != cs:
        raise DecodeError("%s: %d bytes, expected compressed size %d" % (path, len(raw), cs))
    d = zlib.decompressobj(-15)
    u = d.decompress(raw) + d.flush()
    if not d.eof or d.unused_data:
        raise DecodeError("%s: deflate stream not cleanly terminated" % path)
    if len(u) != us:
        raise DecodeError("%s: inflated %d bytes, expected %d" % (path, len(u), us))
    got = "%08x" % (zlib.crc32(u) & 0xFFFFFFFF)
    if got != crc:
        raise DecodeError("%s: CRC32 %s != %s" % (path, got, crc))
    return u


def read_members(recipe_dir):
    rows = []
    with open(os.path.join(recipe_dir, "members.tsv")) as f:
        header = f.readline().rstrip("\n").split("\t")
        for line in f:
            r = dict(zip(header, line.rstrip("\n").split("\t")))
            for k in ("local_header_offset", "data_offset", "compressed_size", "uncompressed_size", "trace_count"):
                r[k] = int(r[k])
            rows.append(r)
    return rows


# ---------------------------------------------------------------- subcommands

def cmd_check_cd(path, sha, zipsize):
    d = open(path, "rb").read()
    if int(zipsize) != ZIP_SIZE:
        raise SystemExit("zip size %s != pinned %d" % (zipsize, ZIP_SIZE))
    if len(d) != CD_SIZE + 22:
        raise SystemExit("central directory tail is %d bytes, expected %d" % (len(d), CD_SIZE + 22))
    got = hashlib.sha256(d).hexdigest()
    if got != sha:
        raise SystemExit("central directory sha256 %s != pinned %s" % (got, sha))
    sig, dn, dcd, ne, nt, cs, co, cl = struct.unpack("<IHHHHIIH", d[CD_SIZE:CD_SIZE + 22])
    if (sig, nt, cs, co) != (0x06054B50, CD_ENTRIES, CD_SIZE, CD_OFFSET) or co + cs + 22 != ZIP_SIZE:
        raise SystemExit("EOCD mismatch: entries=%d size=%d offset=%d" % (nt, cs, co))
    p = 0
    n_segy = 0
    for _ in range(nt):
        f = struct.unpack("<IHHHHHHIIIHHHHHII", d[p:p + 46])
        if f[0] != 0x02014B50:
            raise SystemExit("bad central directory signature at %d" % p)
        name = d[p + 46:p + 46 + f[10]].decode("ascii")
        p += 46 + f[10] + f[11] + f[12]
        if name.startswith("Data/SEGY/") and name.endswith(".segy"):
            if f[4] != 8:
                raise SystemExit("%s: compression method %d, expected deflate" % (name, f[4]))
            n_segy += 1
            print("\t".join(map(str, (name, f[16], f[8], f[9], "%08x" % f[7]))))
    if p != CD_SIZE or n_segy != SEGY_MEMBERS:
        raise SystemExit("central directory walk ended at %d with %d SEG-Y members" % (p, n_segy))


def cmd_check_head(path, name, lho, cs, us, crc):
    lho, cs, us = int(lho), int(cs), int(us)
    h = open(path, "rb").read()
    if len(h) < 30 or h[:4] != b"PK\x03\x04":
        raise SystemExit("%s: no local file header signature" % name)
    _, ver, flag, meth, _, _, lcrc, lcs, lus, nl, el = struct.unpack("<IHHHHHIIIHH", h[:30])
    lname = h[30:30 + nl].decode("ascii", "replace")
    if lname != name or meth != 8:
        raise SystemExit("%s: local header name/method mismatch (%s, %d)" % (name, lname, meth))
    if not flag & 8 and ("%08x" % lcrc, lcs, lus) != (crc, cs, us):
        raise SystemExit("%s: local header crc/sizes disagree with central directory" % name)
    data_offset = lho + 30 + nl + el
    d = zlib.decompressobj(-15)
    u = d.decompress(h[30 + nl + el:], FILE_HEADER + 240)
    if len(u) < FILE_HEADER + 240:
        raise SystemExit("%s: deflate prefix too short for the SEG-Y headers" % name)
    bh = parse_binary_header(u)
    if (us - FILE_HEADER) % (240 + 4 * max(bh["ns"], 1)) != 0:
        print("excluded fmt=%d ns=%d dt=%d sort=%d fold=%d irregular_size" % (bh["fmt"], bh["ns"], bh["dt"], bh["sort"], bh["fold"]))
        return
    if not conforming(bh):
        print("excluded fmt=%d ns=%d dt=%d sort=%d fold=%d" % (bh["fmt"], bh["ns"], bh["dt"], bh["sort"], bh["fold"]))
        return
    tns, tdt = struct.unpack(">Hh", u[FILE_HEADER + 114:FILE_HEADER + 118])
    if (tns, tdt) != (NS, DT_US):
        raise SystemExit("%s: first trace header ns/dt %d/%d disagree with binary header" % (name, tns, tdt))
    print("conforming %d %d" % (data_offset, (us - FILE_HEADER) // TRACE_BYTES))


def cmd_check_member(path, cs, us, crc, traces):
    u = inflate_member(path, int(cs), int(us), crc)
    ntr = walk_traces(u, int(traces))
    print("member ok %s traces=%d bytes=%d crc32=%s" % (os.path.basename(path), ntr, len(u), crc))


def cmd_build(data_root, recipe_dir):
    members = read_members(recipe_dir)
    if len(members) != 74:
        raise SystemExit("members.tsv lists %d lines, expected 74" % len(members))
    dl = os.path.join(data_root, "downloads", DATASET_ID, "members")
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(data_root, "index", DATASET_ID)
    filt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (out_dir, index_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for stale in os.listdir(out_dir):
        if stale.endswith(".bin") or stale.endswith(".tmp"):
            os.remove(os.path.join(out_dir, stale))
    cache = {}
    rows = []
    totals = {"lines": 0, "traces": 0, "values": 0, "bytes": 0, "n_min_clip": 0, "n_max_clip": 0,
              "zeros": 0, "zero_traces": 0, "noncanonical_words": 0, "nonzero_low_byte_words": 0}
    canon = {}
    for m in members:
        line = m["line"]
        u = inflate_member(os.path.join(dl, line + ".deflate"), m["compressed_size"], m["uncompressed_size"], m["crc32"])
        ntr = walk_traces(u, m["trace_count"])
        payload = trace_payload(u, ntr)
        try:
            counts, out = decode_payload(payload, cache)
        except DecodeError as e:
            raise SystemExit("FATAL %s: %s" % (line, e))
        n = len(out)
        assert n == ntr * NS
        if sys.byteorder != "little":
            out.byteswap()
        blob = out.tobytes()
        if sys.byteorder != "little":
            out.byteswap()
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, line + ".bin")
        tmp = os.path.join(data_root, rel + ".tmp")
        with open(tmp, "wb") as f:
            f.write(blob)
        os.replace(tmp, os.path.join(data_root, rel))
        zeros = out.count(0)
        zero_traces = sum(1 for t in range(ntr) if not any(out[t * NS:(t + 1) * NS]))
        noncanon = 0
        lowbyte = 0
        for w, k in counts.items():
            if w & 0xFF:
                lowbyte += k
            v = cache[w]
            c = canon.get(v)
            if c is None:
                c = canon[v] = _canonical_word(v)
            if c != w:
                noncanon += k
        st = {
            "min": min(out), "max": max(out), "n_min_clip": out.count(-32768), "n_max_clip": out.count(32767),
            "zero_fraction": round(zeros / n, 6), "zero_traces": zero_traces, "distinct_values": len(set(out)),
            "noncanonical_words": noncanon, "nonzero_low_byte_words": lowbyte,
        }
        if st["min"] == st["max"] or st["distinct_values"] < 1000 or st["zero_fraction"] >= 0.2 or zero_traces > ntr // 20:
            raise SystemExit("FATAL %s: degenerate line %r" % (line, st))
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "int", "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(blob), "value_count": n, "shape": [ntr, NS],
            "axes": ["trace_cdp_order", "two_way_time_sample_4ms"], "line": line,
            "source_member": "Data/SEGY/%s.segy" % line, "source_member_crc32": m["crc32"],
            "trace_count": ntr, "samples_per_trace": NS, "sample_interval_us": DT_US,
            "sha256": hashlib.sha256(blob).hexdigest(),
        }
        row.update(st)
        rows.append(row)
        totals["lines"] += 1
        totals["traces"] += ntr
        totals["values"] += n
        totals["bytes"] += len(blob)
        totals["n_min_clip"] += st["n_min_clip"]
        totals["n_max_clip"] += st["n_max_clip"]
        totals["zeros"] += zeros
        totals["zero_traces"] += zero_traces
        totals["noncanonical_words"] += noncanon
        totals["nonzero_low_byte_words"] += lowbyte
        print("line %-12s traces=%5d min=%6d max=%6d clip-=%4d clip+=%4d zero_frac=%.4f zero_traces=%d distinct=%5d noncanon=%d lowbyte=%d"
              % (line, ntr, st["min"], st["max"], st["n_min_clip"], st["n_max_clip"], st["zero_fraction"],
                 zero_traces, st["distinct_values"], noncanon, lowbyte), flush=True)
    tmp = os.path.join(index_dir, "samples.jsonl.tmp")
    with open(tmp, "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(tmp, os.path.join(index_dir, "samples.jsonl"))
    totals["distinct_ibm_words"] = len(cache)
    with open(os.path.join(filt_dir, "build_stats.json"), "w") as f:
        json.dump({"totals": totals, "lines": [{k: r[k] for k in ("line", "trace_count", "min", "max", "n_min_clip", "n_max_clip",
                                                                   "zero_fraction", "zero_traces", "distinct_values",
                                                                   "noncanonical_words", "nonzero_low_byte_words")} for r in rows]},
                  f, indent=1, sort_keys=True)
    print("build summary: " + " ".join("%s=%s" % kv for kv in sorted(totals.items())))


def _canonical_word(v):
    """Normalized IBM encoding of an integer (bookkeeping only)."""
    if v == 0:
        return 0
    a = -v if v < 0 else v
    e = (a.bit_length() + 3) // 4
    return ((1 << 31) if v < 0 else 0) | ((64 + e) << 24) | (a << (4 * (6 - e)))


# ------------------------------------------------------------------ selftest

def ibm_encode_float(x):
    """Reference float -> normalized IBM single (test fixture only)."""
    if x == 0:
        return 0
    s = 0x80000000 if x < 0 else 0
    x = abs(x)
    e = 64
    while x >= 1:
        x /= 16
        e += 1
    while x < 1 / 16:
        x *= 16
        e -= 1
    frac = int(round(x * (1 << 24)))
    if frac == 1 << 24:
        frac >>= 4
        e += 1
    return s | (e << 24) | frac


def cmd_selftest():
    cases = {0: 0x00000000, 1: 0x41100000, -1: 0xC1100000, 15: 0x41F00000, 16: 0x42100000,
             255: 0x42FF0000, 256: 0x43100000, 4095: 0x43FFF000, 4096: 0x44100000,
             32767: 0x447FFF00, -32768: 0xC4800000, 100: 0x42640000, -2: 0xC1200000}
    for v, w in cases.items():
        assert ibm_word_to_int16(w) == v, (v, hex(w))
        assert _canonical_word(v) == w, (v, hex(_canonical_word(v)), hex(w))
        assert ibm_encode_float(float(v)) == w, (v, hex(ibm_encode_float(float(v))))
    # every int16 round-trips through the reference encoder and the exact decoder
    for v in range(-32768, 32768, 7):
        assert ibm_word_to_int16(ibm_encode_float(float(v))) == v
    # unnormalized but integral (5 = 0x42050000), negative zero, zero with junk exponent
    assert ibm_word_to_int16(0x42050000) == 5
    assert ibm_word_to_int16(0x80000000) == 0 and ibm_word_to_int16(0x7F000000) == 0
    for bad in (0x40800000, ibm_encode_float(2.5), ibm_encode_float(-0.25), 0x44800000, 0xC4800100,
                ibm_encode_float(40000.0), 0x7F100000, 0x01100000):
        try:
            ibm_word_to_int16(bad)
        except DecodeError:
            continue
        raise AssertionError("accepted bad word %08x" % bad)
    # synthetic SEG-Y: 3 traces, payload/trace-header separation, byte order
    import random
    rnd = random.Random(7)
    vals = [rnd.randint(-32768, 32767) for _ in range(3 * NS)]
    vals[0], vals[1], vals[NS] = -32768, 32767, 0
    bh = bytearray(400)
    struct.pack_into(">hhhhhhh", bh, 16, DT_US, DT_US, NS, NS, FMT, FOLD, SORT)
    u = bytearray(b"\x40" * 3200 + bytes(bh))
    for t in range(3):
        th = bytearray(240)
        struct.pack_into(">i", th, 0, t + 1)
        struct.pack_into(">Hh", th, 114, NS, DT_US)
        u += th + struct.pack(">%dI" % NS, *[ibm_encode_float(float(v)) for v in vals[t * NS:(t + 1) * NS]])
    u = bytes(u)
    ntr = walk_traces(u, 3)
    _, out = decode_payload(trace_payload(u, ntr), {})
    assert list(out) == vals
    le = out.tobytes() if sys.byteorder == "little" else (lambda a: (a.byteswap(), a.tobytes())[1])(array.array("h", out))
    assert struct.unpack("<%dh" % len(vals), le) == tuple(vals)
    # a single non-integral word in the payload must abort decoding
    bad = bytearray(u)
    struct.pack_into(">I", bad, FILE_HEADER + 240 + 4 * 10, ibm_encode_float(12.5))
    try:
        decode_payload(trace_payload(bytes(bad), 3), {})
        raise AssertionError("non-integral payload accepted")
    except DecodeError:
        pass
    # broken structure must be rejected
    for broken in (u[:-1], u[:FILE_HEADER] + u[FILE_HEADER:FILE_HEADER + 114] + b"\x06\xbb" + u[FILE_HEADER + 116:]):
        try:
            walk_traces(broken, 3)
            raise AssertionError("broken SEG-Y accepted")
        except DecodeError:
            pass
    # deflate round trip as stored in the zip (raw, wbits=-15)
    c = zlib.compressobj(6, zlib.DEFLATED, -15)
    raw = c.compress(u) + c.flush()
    path = os.path.join(os.environ.get("TMPDIR", "/tmp"), "namss_selftest_%d.deflate" % os.getpid())
    with open(path, "wb") as f:
        f.write(raw)
    try:
        u2 = inflate_member(path, len(raw), len(u), "%08x" % zlib.crc32(u))
        assert u2 == u
        try:
            inflate_member(path, len(raw), len(u), "%08x" % (zlib.crc32(u) ^ 1))
            raise AssertionError("CRC mismatch accepted")
        except DecodeError:
            pass
    finally:
        os.remove(path)
    print("selftest ok: %d fixed words, int16 sweep, bad-word rejection, synthetic SEG-Y, deflate/CRC" % len(cases))


def main(argv):
    if not argv:
        raise SystemExit(__doc__)
    cmd, args = argv[0], argv[1:]
    if cmd == "selftest":
        cmd_selftest()
    elif cmd == "check-cd":
        cmd_check_cd(*args)
    elif cmd == "check-head":
        cmd_check_head(*args)
    elif cmd == "check-member":
        try:
            cmd_check_member(*args)
        except DecodeError as e:
            raise SystemExit("FATAL: %s" % e)
    elif cmd == "build":
        import argparse
        p = argparse.ArgumentParser()
        p.add_argument("--data-dir", required=True)
        p.add_argument("--recipe-dir", required=True)
        a = p.parse_args(args)
        cmd_selftest()
        cmd_build(a.data_dir, a.recipe_dir)
    else:
        raise SystemExit("unknown command %s" % cmd)


if __name__ == "__main__":
    main(sys.argv[1:])
