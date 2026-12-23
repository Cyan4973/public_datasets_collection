#!/usr/bin/env python3
"""Pure-stdlib reader for the University of Utah MesoWest HRRR Zarr archive
(s3://hrrrzarr), float16 era (before 2024-06-01).

Each analysis field sfc/<D>/<D>_12z_anl.zarr/<level>/<var>/<level>/<var>/ is a
zarr v2 array: dtype '<f2', shape [1059, 1799], chunks [150, 150], order C,
compressor blosc (cname lz4, clevel 9, shuffle 1), no filters,
fill_value -10000.0. The 8 x 12 chunk objects are named 'i.j'.

A chunk object is one Blosc1 frame:
  header (16 bytes): version, versionlz, flags, typesize, nbytes (u32 LE),
                     blocksize (u32 LE), cbytes (u32 LE)
  flags: 0x01 byte shuffle, 0x02 memcpyed (raw payload follows the header),
         0x04 bit shuffle, 0x10 do-not-split, bits 5-7 codec (1 = LZ4)
  otherwise: u32 LE block-start table (one per block), then per block
  nsplits streams [i32 LE csize][LZ4 block]; nsplits = typesize unless the
  block is the final partial (leftover) block or 0x10 is set; a stream whose
  csize equals the stream length is stored raw. Each block is byte-unshuffled
  on its own.

Subcommands:
  selftest                         synthetic LZ4 / blosc / assembly tests
  dates                            the pinned winter 12Z date candidates
  listing XML OUT_TSV PREFIX       S3 ListObjectsV2 XML -> name size md5 tsv;
                                   prints the sha256 digest of the tsv
  check-zarray FILE                assert the pinned zarr array metadata
  validate-chunks TSV DIR          print chunk names that are absent or whose
                                   size/md5 differ from the listing
  check-field TSV DIR SERIES       full decode; print stats JSON
  build DATA_ROOT DATASET_ID PLAN  emit samples + index
"""
import hashlib
import json
import math
import os
import re
import struct
import sys

NY, NX = 1059, 1799
CH = 150
NCY = (NY + CH - 1) // CH  # 8
NCX = (NX + CH - 1) // CH  # 12
NCHUNK = NCY * NCX         # 96
CHUNK_BYTES = CH * CH * 2  # 45000
FILL = -10000.0
SAMPLE_BYTES = NY * NX * 2

SERIES = {
    "tmp_2m_anl_f16": ("2m_above_ground", "TMP"),
    "spfh_2m_anl_f16": ("2m_above_ground", "SPFH"),
}
CUTOFF = "20240601"  # first float32 day; everything used must be strictly before

EXPECTED_ZARRAY = {
    "chunks": [150, 150],
    "compressor": {"blocksize": 0, "clevel": 9, "cname": "lz4", "id": "blosc", "shuffle": 1},
    "dtype": "<f2",
    "fill_value": -10000.0,
    "filters": None,
    "order": "C",
    "shape": [1059, 1799],
    "zarr_format": 2,
}


def array_prefix(date, series):
    lev, var = SERIES[series]
    return f"sfc/{date}/{date}_12z_anl.zarr/{lev}/{var}/{lev}/{var}/"


def chunk_names():
    return [f"{i}.{j}" for i in range(NCY) for j in range(NCX)]


def candidate_dates():
    """Winter 12Z set (screener-specified): the 1st and 15th of December,
    January and February for the eight whole winters of the float16 era,
    2016-12-01 .. 2024-02-15 (48 dates; float32 from 2024-06-01)."""
    out = []
    for y in range(2016, 2024):  # winter Dec y .. Feb y+1
        out += [f"{y}1201", f"{y}1215", f"{y+1}0101", f"{y+1}0115", f"{y+1}0201", f"{y+1}0215"]
    assert len(out) == 48 and out[0] == "20161201" and out[-1] == "20240215"
    assert all(d < CUTOFF for d in out)
    return out


# ----------------------------------------------------------------------- LZ4

def lz4_block_decompress(src, want):
    """LZ4 block format (no frame). Raises on malformed input or wrong size."""
    out = bytearray()
    i = 0
    n = len(src)
    while True:
        if i >= n:
            raise ValueError("lz4: truncated before token")
        tok = src[i]
        i += 1
        lit = tok >> 4
        if lit == 15:
            while True:
                if i >= n:
                    raise ValueError("lz4: truncated literal length")
                b = src[i]
                i += 1
                lit += b
                if b != 255:
                    break
        if i + lit > n:
            raise ValueError("lz4: literal overrun")
        out += src[i:i + lit]
        i += lit
        if i == n:
            break  # last sequence carries literals only
        if i + 2 > n:
            raise ValueError("lz4: truncated offset")
        off = src[i] | (src[i + 1] << 8)
        i += 2
        if off == 0 or off > len(out):
            raise ValueError("lz4: bad offset")
        ml = tok & 15
        if ml == 15:
            while True:
                if i >= n:
                    raise ValueError("lz4: truncated match length")
                b = src[i]
                i += 1
                ml += b
                if b != 255:
                    break
        ml += 4
        start = len(out) - off
        if off >= ml:
            out += out[start:start + ml]
        else:
            pat = bytes(out[start:])
            reps = ml // off + 1
            out += (pat * reps)[:ml]
        if len(out) > want:
            raise ValueError("lz4: output overrun")
    if len(out) != want:
        raise ValueError(f"lz4: decoded {len(out)} bytes, want {want}")
    return bytes(out)


# --------------------------------------------------------------------- blosc1

def byte_unshuffle(blk, typesize):
    n = len(blk) // typesize
    if typesize <= 1 or n == 0:
        return bytes(blk)
    out = bytearray(len(blk))
    for k in range(typesize):
        out[k:n * typesize:typesize] = blk[k * n:(k + 1) * n]
    out[n * typesize:] = blk[n * typesize:]
    return bytes(out)


def blosc_decode(frame, expect_typesize=2, expect_nbytes=CHUNK_BYTES):
    if len(frame) < 16:
        raise ValueError("blosc: short frame")
    version, versionlz, flags, typesize = frame[0], frame[1], frame[2], frame[3]
    nbytes, blocksize, cbytes = struct.unpack_from("<III", frame, 4)
    if version not in (1, 2):
        raise ValueError(f"blosc: unexpected version {version}")
    if cbytes != len(frame):
        raise ValueError(f"blosc: cbytes {cbytes} != object length {len(frame)}")
    if typesize != expect_typesize:
        raise ValueError(f"blosc: typesize {typesize}")
    if nbytes != expect_nbytes:
        raise ValueError(f"blosc: nbytes {nbytes} != {expect_nbytes}")
    if flags & 0x04:
        raise ValueError("blosc: bit shuffle not expected (zarr shuffle=1)")
    if flags & 0x08:
        raise ValueError("blosc: delta filter not expected")
    if flags & 0x02:
        raw = bytes(frame[16:16 + nbytes])
        if len(raw) != nbytes or 16 + nbytes != len(frame):
            raise ValueError("blosc: bad memcpyed frame")
        return raw
    codec = flags >> 5
    if codec != 1:
        raise ValueError(f"blosc: codec {codec} is not LZ4")
    if blocksize == 0:
        raise ValueError("blosc: zero blocksize")
    nblocks = (nbytes + blocksize - 1) // blocksize
    leftover = nbytes % blocksize
    bstarts = struct.unpack_from(f"<{nblocks}I", frame, 16)
    out = bytearray()
    for b in range(nblocks):
        last_partial = (b == nblocks - 1 and leftover != 0)
        bsize = leftover if last_partial else blocksize
        nsplits = 1
        if not (flags & 0x10) and not last_partial and bsize % typesize == 0:
            nsplits = typesize
        ne = bsize // nsplits
        pos = bstarts[b]
        parts = []
        for _ in range(nsplits):
            if pos + 4 > len(frame):
                raise ValueError("blosc: truncated stream header")
            (csize,) = struct.unpack_from("<i", frame, pos)
            pos += 4
            if csize < 0 or pos + csize > len(frame):
                raise ValueError("blosc: bad stream csize")
            payload = frame[pos:pos + csize]
            pos += csize
            if csize == ne:
                parts.append(bytes(payload))
            else:
                parts.append(lz4_block_decompress(payload, ne))
        blk = b"".join(parts)
        if flags & 0x01:
            blk = byte_unshuffle(blk, typesize)
        out += blk
    if len(out) != nbytes:
        raise ValueError("blosc: size mismatch")
    return bytes(out)


def assemble(tiles):
    """tiles: dict 'i.j' -> 45000 decoded bytes (150x150 '<f2', C order).
    Returns the cropped 1059x1799 field as bytes, C order."""
    rows = []
    for i in range(NCY):
        r0 = i * CH
        nr = min(CH, NY - r0)
        for r in range(nr):
            parts = []
            for j in range(NCX):
                c0 = j * CH
                nc = min(CH, NX - c0)
                t = tiles[f"{i}.{j}"]
                o = r * CH * 2
                parts.append(t[o:o + nc * 2])
            rows.append(b"".join(parts))
    out = b"".join(rows)
    assert len(out) == SAMPLE_BYTES
    return out


# ------------------------------------------------------------- metadata I/O

def parse_listing(xml_text, prefix):
    if "<ListBucketResult" not in xml_text:
        raise ValueError("not an S3 ListBucketResult")
    if re.search(r"<IsTruncated>true</IsTruncated>", xml_text):
        raise ValueError("listing truncated")
    items = re.findall(
        r"<Contents><Key>(.*?)</Key><LastModified>.*?</LastModified><ETag>(.*?)</ETag><Size>(\d+)</Size>",
        xml_text)
    rows = []
    for key, etag, size in items:
        if not key.startswith(prefix):
            raise ValueError(f"key outside prefix: {key}")
        name = key[len(prefix):]
        if "/" in name:
            continue
        md5 = etag.replace("&quot;", "").replace('"', "")
        if not re.fullmatch(r"[0-9a-f]{32}", md5):
            raise ValueError(f"non-MD5 ETag for {key}: {md5}")
        rows.append((name, int(size), md5))

    def sort_key(r):
        m = re.fullmatch(r"(\d+)\.(\d+)", r[0])
        return (1, int(m.group(1)), int(m.group(2)), "") if m else (0, 0, 0, r[0])

    rows.sort(key=sort_key)
    return rows


def listing_text(rows):
    return "".join(f"{n}\t{s}\t{m}\n" for n, s, m in rows)


def read_listing(tsv):
    rows = []
    with open(tsv) as f:
        for line in f:
            n, s, m = line.rstrip("\n").split("\t")
            rows.append((n, int(s), m))
    return rows


def listing_digest_file(tsv):
    with open(tsv, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def chunk_rows(rows):
    d = {n: (s, m) for n, s, m in rows if re.fullmatch(r"\d+\.\d+", n)}
    return d


def check_zarray(path):
    with open(path) as f:
        z = json.load(f)
    if z != EXPECTED_ZARRAY:
        raise ValueError(f"zarray mismatch: {json.dumps(z, sort_keys=True)}")


def bad_chunks(tsv, d):
    ch = chunk_rows(read_listing(tsv))
    bad = []
    for name in chunk_names():
        if name not in ch:
            raise ValueError(f"listing lacks chunk {name}")
        size, md5 = ch[name]
        p = os.path.join(d, name)
        if not os.path.isfile(p) or os.path.getsize(p) != size:
            bad.append(name)
            continue
        with open(p, "rb") as f:
            if hashlib.md5(f.read()).hexdigest() != md5:
                bad.append(name)
    return bad


def decode_field(tsv, d):
    ch = chunk_rows(read_listing(tsv))
    if sorted(ch) != sorted(chunk_names()):
        raise ValueError(f"listing chunk set is not the 96 '{NCY}x{NCX}' chunks")
    tiles = {}
    for name in chunk_names():
        with open(os.path.join(d, name), "rb") as f:
            frame = f.read()
        size, md5 = ch[name]
        if len(frame) != size or hashlib.md5(frame).hexdigest() != md5:
            raise ValueError(f"chunk {name} does not match listing size/md5")
        tiles[name] = blosc_decode(frame)
    return assemble(tiles)


DOMAIN = {
    # (min allowed, max allowed) for non-fill values
    "tmp_2m_anl_f16": (180.0, 340.0),
    "spfh_2m_anl_f16": (0.0, 0.05),
}


def field_stats(series, raw):
    n = len(raw) // 2
    codes = struct.unpack(f"<{n}H", raw)
    hist = {}
    for c in codes:
        hist[c] = hist.get(c, 0) + 1
    fill_code = struct.unpack("<H", struct.pack("<e", FILL))[0]
    nan_codes = [c for c in hist if (c & 0x7C00) == 0x7C00]
    if nan_codes:
        raise ValueError(f"{series}: Inf/NaN f16 codes present ({len(nan_codes)} distinct)")
    vals = {c: struct.unpack("<e", struct.pack("<H", c))[0] for c in hist}
    lo_ok, hi_ok = DOMAIN[series]
    nonfill = [vals[c] for c in hist if c != fill_code]
    for c in hist:
        if c == fill_code:
            continue
        v = vals[c]
        if not (lo_ok <= v <= hi_ok):
            raise ValueError(f"{series}: value {v} outside domain {lo_ok}..{hi_ok}")
    top_code, top_n = max(hist.items(), key=lambda kv: kv[1])
    zero_n = hist.get(0, 0) + hist.get(0x8000, 0)
    return {
        "min": min(vals.values()),
        "max": max(vals.values()),
        "nonfill_min": min(nonfill) if nonfill else None,
        "nonfill_max": max(nonfill) if nonfill else None,
        "distinct_codes": len(hist),
        "fill_count": hist.get(fill_code, 0),
        "fill_fraction": round(hist.get(fill_code, 0) / n, 6),
        "zero_fraction": round(zero_n / n, 6),
        "top_value": vals[top_code],
        "top_fraction": round(top_n / n, 6),
    }


# ------------------------------------------------------------------ selftest

def _lz4_compress_greedy(data):
    """Test-only LZ4 block encoder (greedy hash matcher), exercises long
    literal/match length extensions and overlapping matches."""
    out = bytearray()
    n = len(data)
    i = 0
    anchor = 0
    table = {}
    def emit(lit_start, lit_end, off, ml):
        litlen = lit_end - lit_start
        tok_l = min(litlen, 15)
        tok_m = 0 if ml is None else min(ml - 4, 15)
        out.append((tok_l << 4) | tok_m)
        if litlen >= 15:
            r = litlen - 15
            while r >= 255:
                out.append(255); r -= 255
            out.append(r)
        out.extend(data[lit_start:lit_end])
        if ml is None:
            return
        out.extend(struct.pack("<H", off))
        if ml - 4 >= 15:
            r = ml - 4 - 15
            while r >= 255:
                out.append(255); r -= 255
            out.append(r)
    while i + 12 <= n:
        key = bytes(data[i:i + 4])
        cand = table.get(key)
        table[key] = i
        if cand is not None and i - cand <= 65535 and data[cand:cand + 4] == data[i:i + 4]:
            ml = 4
            while i + ml < n - 5 and data[cand + ml] == data[i + ml]:
                ml += 1
            emit(anchor, i, i - cand, ml)
            i += ml
            anchor = i
        else:
            i += 1
    emit(anchor, n, None, None)
    return bytes(out)


def _shuffle(blk, ts):
    n = len(blk) // ts
    out = bytearray()
    for k in range(ts):
        out += blk[k:n * ts:ts]
    out += blk[n * ts:]
    return bytes(out)


def _blosc_encode(data, typesize, blocksize, shuffle=True, split=True, memcpy=False, raw_streams=False):
    nbytes = len(data)
    flags = (1 << 5) | (0x01 if shuffle else 0) | (0 if split else 0x10)
    if memcpy:
        flags |= 0x02
        hdr = struct.pack("<BBBBIII", 2, 1, flags, typesize, nbytes, blocksize, 16 + nbytes)
        return hdr + data
    nblocks = (nbytes + blocksize - 1) // blocksize
    leftover = nbytes % blocksize
    body = bytearray()
    starts = []
    base = 16 + 4 * nblocks
    for b in range(nblocks):
        last_partial = (b == nblocks - 1 and leftover != 0)
        bsize = leftover if last_partial else blocksize
        blk = data[b * blocksize:b * blocksize + bsize]
        if shuffle:
            blk = _shuffle(blk, typesize)
        nsplits = typesize if (split and not last_partial and bsize % typesize == 0) else 1
        ne = bsize // nsplits
        starts.append(base + len(body))
        for k in range(nsplits):
            s = blk[k * ne:(k + 1) * ne]
            c = s if raw_streams else _lz4_compress_greedy(s)
            if len(c) >= ne:
                c = s
            body += struct.pack("<i", len(c)) + c
    hdr = struct.pack("<BBBBIII", 2, 1, flags, typesize, nbytes, blocksize, base + len(body))
    return hdr + struct.pack(f"<{nblocks}I", *starts) + bytes(body)


def selftest():
    import random
    rng = random.Random(20261223)
    # LZ4 hand-made: literal 'abc', then overlapping match off=1 len=10 -> 'c'*10, then literals.
    blk = bytes([0x36]) + b"abc" + struct.pack("<H", 1) + bytes([0x50]) + b"hello"
    assert lz4_block_decompress(blk, 3 + 10 + 5) == b"abc" + b"c" * 10 + b"hello"
    # greedy round trips on assorted data
    samples = [b"", b"x", bytes(range(256)) * 3, b"ab" * 5000, bytes(rng.getrandbits(8) for _ in range(3000)),
               bytes((i // 37) % 7 for i in range(70000))]
    for s in samples:
        if not s:
            continue
        assert lz4_block_decompress(_lz4_compress_greedy(s), len(s)) == s
    for bad in (b"\x10", b"\x00\x01\x00", b"\x40ab"):
        try:
            lz4_block_decompress(bad, 10)
            raise AssertionError("malformed lz4 accepted")
        except ValueError:
            pass
    # blosc frames with smooth f16-like data
    vals = [struct.pack("<e", 250.0 + 0.25 * ((i * 7) % 97) + (i // 150) * 0.125) for i in range(CH * CH)]
    data = b"".join(vals)
    variants = [
        dict(blocksize=CHUNK_BYTES),
        dict(blocksize=8192),            # multiple blocks + leftover block
        dict(blocksize=16384, split=False),
        dict(blocksize=CHUNK_BYTES, raw_streams=True),
        dict(blocksize=CHUNK_BYTES, memcpy=True),
        dict(blocksize=12000, shuffle=False),
    ]
    for v in variants:
        fr = _blosc_encode(data, 2, **v)
        assert blosc_decode(fr) == data, v
    try:
        blosc_decode(_blosc_encode(data, 2, CHUNK_BYTES)[:-3])
        raise AssertionError("truncated blosc accepted")
    except (ValueError, struct.error):
        pass
    # assembly / crop: tile value encodes global (row, col)
    tiles = {}
    for i in range(NCY):
        for j in range(NCX):
            t = bytearray()
            for r in range(CH):
                for c in range(CH):
                    R, C = i * CH + r, j * CH + c
                    t += struct.pack("<H", (R * 7 + C * 13) & 0xFFFF)
            tiles[f"{i}.{j}"] = bytes(t)
    out = assemble(tiles)
    for (R, C) in [(0, 0), (0, 1798), (1058, 0), (1058, 1798), (149, 150), (150, 149), (900, 1650)]:
        assert struct.unpack_from("<H", out, (R * NX + C) * 2)[0] == (R * 7 + C * 13) & 0xFFFF
    # listing parser
    xml = ('<ListBucketResult><IsTruncated>false</IsTruncated>'
           '<Contents><Key>p/1.0</Key><LastModified>x</LastModified><ETag>&quot;' + "a" * 32 +
           '&quot;</ETag><Size>5</Size></Contents>'
           '<Contents><Key>p/.zarray</Key><LastModified>x</LastModified><ETag>&quot;' + "b" * 32 +
           '&quot;</ETag><Size>7</Size></Contents>'
           '<Contents><Key>p/0.10</Key><LastModified>x</LastModified><ETag>&quot;' + "c" * 32 +
           '&quot;</ETag><Size>6</Size></Contents></ListBucketResult>')
    rows = parse_listing(xml, "p/")
    assert [r[0] for r in rows] == [".zarray", "0.10", "1.0"], rows
    print("selftest ok")


# --------------------------------------------------------------------- build

def read_plan(plan):
    rows = []
    with open(plan) as f:
        header = f.readline().rstrip("\n").split("\t")
        assert header == ["date", "series", "chunk_count", "chunk_bytes", "listing_sha256"], header
        for line in f:
            if not line.strip():
                continue
            d, s, n, b, h = line.rstrip("\n").split("\t")
            rows.append((d, s, int(n), int(b), h))
    return rows


def build(data_root, dataset_id, plan):
    rows = read_plan(plan)
    dl = os.path.join(data_root, "downloads", dataset_id)
    samples_root = os.path.join(data_root, "samples", dataset_id)
    idx_dir = os.path.join(data_root, "index", dataset_id)
    filt_dir = os.path.join(data_root, "filtered", dataset_id)
    os.makedirs(idx_dir, exist_ok=True)
    os.makedirs(filt_dir, exist_ok=True)
    for s in SERIES:
        sd = os.path.join(samples_root, s)
        os.makedirs(sd, exist_ok=True)
        for fn in os.listdir(sd):
            if fn.endswith(".bin"):
                os.remove(os.path.join(sd, fn))
    index_rows = []
    stats_lines = ["date\tseries\tmin\tmax\tdistinct_codes\tfill_fraction\tzero_fraction\ttop_value\ttop_fraction"]
    for date, series, nch, nbytes, digest in rows:
        if not (date < CUTOFF) or series not in SERIES:
            raise ValueError(f"plan row out of scope: {date} {series}")
        fdir = os.path.join(dl, series, date)
        tsv = os.path.join(fdir, "listing.tsv")
        if listing_digest_file(tsv) != digest:
            raise ValueError(f"{date} {series}: local listing digest differs from plan")
        check_zarray(os.path.join(fdir, ".zarray"))
        ch = chunk_rows(read_listing(tsv))
        if len(ch) != nch or sum(s for s, _ in ch.values()) != nbytes:
            raise ValueError(f"{date} {series}: chunk count/bytes differ from plan")
        raw = decode_field(tsv, os.path.join(fdir, "chunks"))
        st = field_stats(series, raw)
        rel = f"samples/{dataset_id}/{series}/{date}.bin"
        with open(os.path.join(data_root, rel), "wb") as f:
            f.write(raw)
        lev, var = SERIES[series]
        index_rows.append({
            "dataset_id": dataset_id,
            "series_id": series,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 16,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(raw),
            "value_count": len(raw) // 2,
            "shape": [NY, NX],
            "valid_time": f"{date[:4]}-{date[4:6]}-{date[6:]}T12:00:00Z",
            "source_object": "s3://hrrrzarr/" + array_prefix(date, series),
            "zarr_field": f"{lev}/{var}",
            "sha256": hashlib.sha256(raw).hexdigest(),
            "min": st["min"],
            "max": st["max"],
            "distinct_codes": st["distinct_codes"],
            "fill_fraction": st["fill_fraction"],
            "zero_fraction": st["zero_fraction"],
        })
        stats_lines.append("\t".join(str(x) for x in (date, series, st["min"], st["max"], st["distinct_codes"],
                                                       st["fill_fraction"], st["zero_fraction"],
                                                       st["top_value"], st["top_fraction"])))
        print(f"built {series} {date} min={st['min']} max={st['max']} distinct={st['distinct_codes']} "
              f"fill={st['fill_fraction']} zero={st['zero_fraction']} top={st['top_value']}@{st['top_fraction']}",
              flush=True)
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    with open(os.path.join(filt_dir, "field_stats.tsv"), "w") as f:
        f.write("\n".join(stats_lines) + "\n")
    for s in SERIES:
        n = sum(1 for r in index_rows if r["series_id"] == s)
        print(f"series {s}: samples={n} bytes={n * SAMPLE_BYTES}")


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    cmd = argv[0]
    if cmd == "selftest":
        selftest()
    elif cmd == "dates":
        print("\n".join(candidate_dates()))
    elif cmd == "listing":
        xml_path, out_tsv, prefix = argv[1:4]
        with open(xml_path, encoding="utf-8") as f:
            rows = parse_listing(f.read(), prefix)
        with open(out_tsv, "w") as f:
            f.write(listing_text(rows))
        ch = chunk_rows(rows)
        print(f"{listing_digest_file(out_tsv)}\t{len(ch)}\t{sum(s for s, _ in ch.values())}")
    elif cmd == "check-zarray":
        check_zarray(argv[1])
    elif cmd == "validate-chunks":
        for name in bad_chunks(argv[1], argv[2]):
            print(name)
    elif cmd == "check-field":
        raw = decode_field(argv[1], argv[2])
        st = field_stats(argv[3], raw)
        st["sha256"] = hashlib.sha256(raw).hexdigest()
        print(json.dumps(st, sort_keys=True))
    elif cmd == "build":
        build(argv[1], argv[2], argv[3])
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
