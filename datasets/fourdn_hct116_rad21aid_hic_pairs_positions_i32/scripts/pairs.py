#!/usr/bin/env python3
"""Streaming reader for 4DN DCIC .pairs.gz (BGZF) contact lists. Stdlib only.

iter_bgzf(path)          -> yields decompressed bytes, member by member
                            (zlib.decompressobj(31) looped over unused_data; every
                            gzip member's CRC32/ISIZE is checked by zlib)
parse_pairs(path)        -> (header dict, pos1 array('i'), pos2 array('i'), stats)
                            with strict structural validation (see below)

Validation (all fatal):
  * first line '## pairs format v1.0...'; header lines only before data rows
  * '#sorted: chr1-chr2-pos1-pos2', '#shape: upper triangle'
  * '#columns: readID chrom1 pos1 chrom2 pos2 strand1 strand2 pair_type mapq1 mapq2'
  * '#chromsize:' lines equal the 24 GRCh38 primary chromosomes (chr1-22, X, Y)
    with their GRCh38 lengths
  * every row has 10 tab-separated fields; chrom1/chrom2 are listed chromosomes;
    1 <= pos <= chromsize(chrom)
  * (chrom1, chrom2) blocks strictly increasing in byte-lexicographic order, each
    block contiguous; (pos1, pos2) non-decreasing inside a block
  * upper triangle: rank(chrom1) <= rank(chrom2) in karyotypic order (chr1..chr22,
    chrX, chrY; the @SQ order pairtools uses to flip mates), and pos1 <= pos2 when
    chrom1 == chrom2. Block order is lexicographic, so (chr2, chr10) is a valid
    upper-triangle block that sorts after (chr10, chr10).
  * the file ends with the 28-byte BGZF EOF block

Self-test: python3 -I pairs.py selftest
"""
import sys
import zlib
from array import array

BGZF_EOF = bytes.fromhex("1f8b08040000000000ff0600424302001b0003000000000000000000")
GRCH38 = {
    b"chr1": 248956422, b"chr2": 242193529, b"chr3": 198295559, b"chr4": 190214555,
    b"chr5": 181538259, b"chr6": 170805979, b"chr7": 159345973, b"chr8": 145138636,
    b"chr9": 138394717, b"chr10": 133797422, b"chr11": 135086622, b"chr12": 133275309,
    b"chr13": 114364328, b"chr14": 107043718, b"chr15": 101991189, b"chr16": 90338345,
    b"chr17": 83257441, b"chr18": 80373285, b"chr19": 58617616, b"chr20": 64444167,
    b"chr21": 46709983, b"chr22": 50818468, b"chrX": 156040895, b"chrY": 57227415,
}
RANK = {c: i for i, c in enumerate(GRCH38)}  # karyotypic order (dict insertion order)
COLUMNS = b"#columns: readID chrom1 pos1 chrom2 pos2 strand1 strand2 pair_type mapq1 mapq2"


def check_bgzf_magic(path):
    with open(path, "rb") as fh:
        head = fh.read(18)
        fh.seek(-28, 2)
        tail = fh.read(28)
    # gzip magic, deflate, FEXTRA flag, XLEN=6, 'BC' subfield (BGZF)
    if len(head) < 18 or head[:4] != b"\x1f\x8b\x08\x04" or head[10:12] != b"\x06\x00" or head[12:14] != b"BC":
        raise ValueError(f"{path}: not a BGZF file")
    if tail != BGZF_EOF:
        raise ValueError(f"{path}: missing BGZF EOF block (truncated?)")


def iter_bgzf(path, chunk=1 << 20):
    members = 0
    with open(path, "rb") as fh:
        d = zlib.decompressobj(31)
        pending = False  # bytes fed to d since the last member end
        while True:
            data = fh.read(chunk)
            if not data:
                break
            while data:
                pending = True
                out = d.decompress(data)
                if out:
                    yield out
                if d.eof:
                    members += 1
                    data = d.unused_data
                    d = zlib.decompressobj(31)
                    pending = False
                else:
                    data = b""
        if pending:
            tail = d.flush()
            raise ValueError(f"{path}: truncated gzip member at EOF ({len(tail)} bytes flushed)")
    if members == 0:
        raise ValueError(f"{path}: no gzip members")


def iter_lines(path):
    rem = b""
    for block in iter_bgzf(path):
        buf = rem + block
        lines = buf.split(b"\n")
        rem = lines.pop()
        yield from lines
    if rem:
        raise ValueError(f"{path}: last line has no newline terminator")


def parse_pairs(path):
    check_bgzf_magic(path)
    header = {"lines": 0, "chromsize": {}, "columns": None, "sorted": None, "shape": None, "format": None}
    pos1 = array("i")
    pos2 = array("i")
    ap1 = pos1.append
    ap2 = pos2.append
    sizes = None
    in_data = False
    prev_key = None
    prev_c1 = prev_c2 = None
    lim1 = lim2 = 0
    p1_prev = p2_prev = 0
    intra = 0
    pair_types = {}
    blocks = 0
    first = True
    for line in iter_lines(path):
        if first:
            first = False
            if not line.startswith(b"## pairs format v1.0"):
                raise ValueError(f"{path}: first line is not '## pairs format v1.0': {line[:60]!r}")
            header["format"] = line.decode()
            header["lines"] += 1
            continue
        if line[:1] == b"#":
            if in_data:
                raise ValueError(f"{path}: header line after data rows")
            header["lines"] += 1
            if line.startswith(b"#chromsize:"):
                f = line.split()
                if len(f) != 3:
                    raise ValueError(f"{path}: bad chromsize line {line!r}")
                header["chromsize"][f[1]] = int(f[2])
            elif line.startswith(b"#columns:"):
                header["columns"] = line.decode()
            elif line.startswith(b"#sorted:"):
                header["sorted"] = line.decode()
            elif line.startswith(b"#shape:"):
                header["shape"] = line.decode()
            continue
        if not in_data:
            in_data = True
            if header["columns"] is None or header["columns"].encode().rstrip() != COLUMNS:
                raise ValueError(f"{path}: unexpected #columns: {header['columns']!r}")
            if (header["sorted"] or "").strip() != "#sorted: chr1-chr2-pos1-pos2":
                raise ValueError(f"{path}: unexpected #sorted: {header['sorted']!r}")
            if (header["shape"] or "").strip() != "#shape: upper triangle":
                raise ValueError(f"{path}: unexpected #shape: {header['shape']!r}")
            if header["chromsize"] != GRCH38:
                raise ValueError(f"{path}: #chromsize lines are not the GRCh38 chr1-22,X,Y set")
            sizes = GRCH38
        f = line.split(b"\t")
        if len(f) != 10:
            raise ValueError(f"{path}: row with {len(f)} fields: {line[:120]!r}")
        c1 = f[1]
        c2 = f[3]
        a = int(f[2])
        b = int(f[4])
        if c1 != prev_c1 or c2 != prev_c2:
            key = (c1, c2)
            if prev_key is not None and key <= prev_key:
                raise ValueError(f"{path}: block order violation {prev_key} -> {key}")
            if c1 not in sizes or c2 not in sizes:
                raise ValueError(f"{path}: chromosome outside GRCh38 primary set: {key}")
            if RANK[c1] > RANK[c2]:
                raise ValueError(f"{path}: lower-triangle block {key}")
            prev_key = key
            blocks += 1
            lim1 = sizes[c1]
            lim2 = sizes[c2]
            p1_prev = p2_prev = 0
            same = c1 == c2
            prev_c1, prev_c2 = c1, c2
        if a < 1 or b < 1 or a > lim1 or b > lim2:
            raise ValueError(f"{path}: position out of range: {line[:120]!r}")
        if a < p1_prev or (a == p1_prev and b < p2_prev):
            raise ValueError(f"{path}: sort violation inside block {prev_key}: {line[:120]!r}")
        if same:
            if a > b:
                raise ValueError(f"{path}: intra-chromosomal row below diagonal: {line[:120]!r}")
            intra += 1
        p1_prev = a
        p2_prev = b
        ap1(a)
        ap2(b)
        t = f[7]
        pair_types[t] = pair_types.get(t, 0) + 1
    if not in_data:
        raise ValueError(f"{path}: no data rows")
    stats = {
        "rows": len(pos1),
        "header_lines": header["lines"],
        "format_line": header["format"],
        "blocks": blocks,
        "intra_chromosomal_rows": intra,
        "inter_chromosomal_rows": len(pos1) - intra,
        "pair_types": {k.decode(): v for k, v in sorted(pair_types.items())},
    }
    return header, pos1, pos2, stats


def to_le_bytes(arr):
    if sys.byteorder != "little":
        arr = array(arr.typecode, arr)
        arr.byteswap()
    return arr.tobytes()


def _selftest():
    import gzip
    import os
    import struct
    import tempfile

    def bgzf_block(payload):
        comp = zlib.compressobj(6, zlib.DEFLATED, -15)
        cdata = comp.compress(payload) + comp.flush()
        bsize = 18 + len(cdata) + 8 - 1
        hdr = b"\x1f\x8b\x08\x04\x00\x00\x00\x00\x00\xff\x06\x00BC\x02\x00" + struct.pack("<H", bsize)
        return hdr + cdata + struct.pack("<II", zlib.crc32(payload) & 0xFFFFFFFF, len(payload))

    hdr_lines = [b"## pairs format v1.0.0", b"#sorted: chr1-chr2-pos1-pos2", b"#shape: upper triangle",
                 b"#genome_assembly: unknown"]
    hdr_lines += [b"#chromsize: %s %d" % (c, n) for c, n in sorted(GRCH38.items())]
    hdr_lines += [b"#samheader: @PG\tID:bwa", COLUMNS]
    rows = [
        (b"chr1", 10, b"chr1", 10), (b"chr1", 10, b"chr1", 500), (b"chr1", 77, b"chr1", 248956422),
        (b"chr1", 5, b"chr10", 133797422), (b"chr1", 9, b"chr10", 3), (b"chr10", 1, b"chr10", 2),
        (b"chr2", 50, b"chr10", 9), (b"chr2", 4, b"chrX", 1), (b"chrX", 100, b"chrY", 7),
    ]
    body = b"".join(b"%d\t%s\t%d\t%s\t%d\t+\t-\tUU\t60\t60\n" % (i, c1, p1, c2, p2)
                    for i, (c1, p1, c2, p2) in enumerate(rows))
    text = b"\n".join(hdr_lines) + b"\n" + body
    tmp = tempfile.mkdtemp(prefix="pairs_selftest_")
    try:
        # split payload at awkward offsets so lines cross member boundaries
        cuts = [0, 7, 300, 301, len(text) - 20, len(text)]
        blob = b"".join(bgzf_block(text[a:b]) for a, b in zip(cuts, cuts[1:])) + BGZF_EOF
        good = os.path.join(tmp, "good.pairs.gz")
        open(good, "wb").write(blob)
        assert gzip.decompress(blob) == text
        _, p1, p2, st = parse_pairs(good)
        assert list(p1) == [r[1] for r in rows] and list(p2) == [r[3] for r in rows], (list(p1), list(p2))
        assert st["rows"] == len(rows) and st["blocks"] == 6 and st["intra_chromosomal_rows"] == 4, st
        assert to_le_bytes(p1)[:4] == struct.pack("<i", 10)

        def expect_fail(name, data, tag):
            p = os.path.join(tmp, name)
            open(p, "wb").write(data)
            try:
                parse_pairs(p)
            except (ValueError, zlib.error) as e:
                assert tag in str(e), (tag, str(e))
                return
            raise AssertionError(f"{name}: expected failure '{tag}'")

        def mk(rows_, hdr=hdr_lines):
            b_ = b"".join(b"%d\t%s\t%d\t%s\t%d\t+\t-\tUU\t60\t60\n" % (i, c1, p1_, c2, p2_)
                          for i, (c1, p1_, c2, p2_) in enumerate(rows_))
            t_ = b"\n".join(hdr) + b"\n" + b_
            return bgzf_block(t_) + BGZF_EOF

        expect_fail("trunc", blob[:-28], "EOF block")
        expect_fail("trunc2", blob[:-40] + BGZF_EOF, "")
        expect_fail("sort", mk([(b"chr1", 10, b"chr1", 20), (b"chr1", 9, b"chr1", 20)]), "sort violation")
        expect_fail("block", mk([(b"chr2", 1, b"chr2", 2), (b"chr1", 1, b"chr1", 2)]), "block order")
        expect_fail("lower", mk([(b"chr10", 1, b"chr2", 2)]), "lower-triangle")
        expect_fail("lowerXY", mk([(b"chrY", 1, b"chrX", 2)]), "lower-triangle")
        expect_fail("diag", mk([(b"chr1", 30, b"chr1", 2)]), "below diagonal")
        expect_fail("range", mk([(b"chr21", 1, b"chr21", 46709984)]), "out of range")
        expect_fail("zero", mk([(b"chr21", 0, b"chr21", 5)]), "out of range")
        expect_fail("chrM", mk([(b"chr1", 1, b"chrM", 5)]), "outside GRCh38")
        bad_hdr = [h for h in hdr_lines if not h.startswith(b"#sorted")]
        expect_fail("nosort", mk([(b"chr1", 1, b"chr1", 5)], bad_hdr), "#sorted")
        bad_hdr = [h if not h.startswith(b"#chromsize: chr1 ") else b"#chromsize: chr1 1000" for h in hdr_lines]
        expect_fail("hg19", mk([(b"chr1", 1, b"chr1", 5)], bad_hdr), "GRCh38")
        crc = bytearray(mk([(b"chr1", 1, b"chr1", 5)]))
        crc[-28 - 8] ^= 0xFF
        try:
            open(os.path.join(tmp, "crc"), "wb").write(bytes(crc))
            parse_pairs(os.path.join(tmp, "crc"))
            raise AssertionError("crc corruption not detected")
        except zlib.error:
            pass
    finally:
        for n in os.listdir(tmp):
            os.unlink(os.path.join(tmp, n))
        os.rmdir(tmp)
    print("pairs.py selftest ok")


if __name__ == "__main__":
    if sys.argv[1:] == ["selftest"]:
        _selftest()
    else:
        raise SystemExit("usage: pairs.py selftest")
