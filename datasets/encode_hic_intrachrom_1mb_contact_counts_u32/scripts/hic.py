#!/usr/bin/env python3
"""Pure-stdlib reader for the parts of a Juicer .hic v9 file this recipe needs.

Layout follows https://github.com/aidenlab/hic-format/blob/master/HiCFormatV9.md
(all multi-byte fields little-endian, strings NUL-terminated):

  header        "HIC\\0", int32 version, int64 footerPosition, genome string,
                int64 normVectorIndexPosition, int64 normVectorIndexLength,
                attributes, chromosome table (name, int64 length),
                bp resolutions (int32), fragment resolutions (int32)
  footer        int64 nBytesV5, int32 nEntries, then (key "i_j", int64 pos,
                int32 size) master-index entries
  matrix meta   int32 chr1Idx, chr2Idx, nResolutions; per resolution: unit
                string, int32 resIdx, float sumCounts, int32 occupiedCellCount,
                float percent5, float percent95, int32 binSize, blockSize,
                blockColumnCount, blockCount, then blockCount x (int32
                blockNumber, int64 blockPosition, int32 blockSizeBytes)
  block (zlib)  int32 nRecords, int32 binXOffset, int32 binYOffset,
                byte useFloatContact, byte useIntXPos, byte useIntYPos,
                byte matrixRepresentation; type 1 = list of rows
                (rowCount, per row: rowNumber, recordCount, records of
                (binColumn, value)); type 2 = dense (int32 nPts, int16 w,
                nPts values; sentinel -32768 for short, NaN for float)

Sub-commands are used by download.sh / build.sh; `selftest` exercises every
code path on synthetic input.
"""
import math
import struct
import sys
import zlib

TARGET_BIN = 1000000


class Truncated(Exception):
    """The buffer ended before the structure was complete."""


class Cur:
    def __init__(self, buf, pos=0):
        self.b = buf
        self.p = pos

    def take(self, n):
        if self.p + n > len(self.b):
            raise Truncated(f"need {self.p + n} bytes, have {len(self.b)}")
        v = self.b[self.p:self.p + n]
        self.p += n
        return v

    def i8(self):
        return self.take(1)[0]

    def i16(self):
        return struct.unpack("<h", self.take(2))[0]

    def i32(self):
        return struct.unpack("<i", self.take(4))[0]

    def i64(self):
        return struct.unpack("<q", self.take(8))[0]

    def f32(self):
        return struct.unpack("<f", self.take(4))[0]

    def s(self, limit=1 << 22):
        end = self.b.find(b"\0", self.p, self.p + limit)
        if end < 0:
            if len(self.b) - self.p >= limit:
                raise ValueError("unterminated string")
            raise Truncated("string runs past buffer")
        v = self.b[self.p:end].decode("utf-8", "replace")
        self.p = end + 1
        return v


# ------------------------------------------------------------------ header --
def parse_header(buf):
    c = Cur(buf)
    if c.take(4) != b"HIC\0":
        raise ValueError("bad magic (not a .hic file)")
    h = {"version": c.i32()}
    h["footer_pos"] = c.i64()
    h["genome"] = c.s()
    if h["version"] != 9:
        raise ValueError(f"unsupported .hic version {h['version']} (need 9)")
    h["nvi_pos"] = c.i64()
    h["nvi_len"] = c.i64()
    nattr = c.i32()
    if not 0 <= nattr < 1000:
        raise ValueError(f"implausible nAttributes {nattr}")
    attrs = {}
    for _ in range(nattr):
        k = c.s()
        attrs[k] = c.s()
    h["attributes"] = attrs
    nchr = c.i32()
    if not 0 < nchr < 100000:
        raise ValueError(f"implausible nChrs {nchr}")
    h["chroms"] = []
    for _ in range(nchr):
        name = c.s(4096)
        h["chroms"].append((name, c.i64()))
    nbp = c.i32()
    if not 0 < nbp < 100:
        raise ValueError(f"implausible nBpResolutions {nbp}")
    h["bp_res"] = [c.i32() for _ in range(nbp)]
    nfrag = c.i32()
    if not 0 <= nfrag < 100:
        raise ValueError(f"implausible nFragResolutions {nfrag}")
    h["frag_res"] = [c.i32() for _ in range(nfrag)]
    h["header_len"] = c.p  # fragment site lists (if any) are not needed
    return h


def read_pairs(h):
    """Sequenced read pairs from the Juicer statistics attribute (or None)."""
    for line in h["attributes"].get("statistics", "").splitlines():
        if line.strip().lower().startswith("sequenced read pairs:"):
            try:
                return int(line.split(":", 1)[1].strip().split()[0].replace(",", ""))
            except ValueError:
                return None
    return None


# ------------------------------------------------------------------ footer --
def parse_master_index(buf):
    c = Cur(buf)
    nbytes = c.i64()
    n = c.i32()
    if not 0 < n < 10_000_000:
        raise ValueError(f"implausible master-index nEntries {n}")
    ent = {}
    for _ in range(n):
        k = c.s(64)
        pos = c.i64()
        size = c.i32()
        if k in ent:
            raise ValueError(f"duplicate master-index key {k}")
        ent[k] = (pos, size)
    return {"nbytes_v5": nbytes, "entries": ent, "index_len": c.p}


# ------------------------------------------------------------- matrix meta --
def parse_matrix_meta(buf, want_bin=TARGET_BIN):
    """Parse resolution records until the BP resolution with binSize==want_bin.

    Raises Truncated when the buffer ends before that record is complete.
    """
    c = Cur(buf)
    m = {"chr1": c.i32(), "chr2": c.i32(), "n_res": c.i32()}
    if not 0 < m["n_res"] < 200:
        raise ValueError(f"implausible nResolutions {m['n_res']}")
    m["res_list"] = []
    for _ in range(m["n_res"]):
        r = {"unit": c.s(16), "res_idx": c.i32(), "sum_counts": c.f32(),
             "occupied": c.i32(), "p5": c.f32(), "p95": c.f32(),
             "bin_size": c.i32(), "block_size": c.i32(),
             "block_cols": c.i32(), "n_blocks": c.i32()}
        if r["unit"] not in ("BP", "FRAG"):
            raise ValueError(f"bad resolution unit {r['unit']!r}")
        if not 0 <= r["n_blocks"] < 50_000_000:
            raise ValueError(f"implausible blockCount {r['n_blocks']}")
        m["res_list"].append((r["unit"], r["bin_size"]))
        if r["unit"] == "BP" and r["bin_size"] == want_bin:
            blocks = []
            for _ in range(r["n_blocks"]):
                blocks.append((c.i32(), c.i64(), c.i32()))
            nums = [b[0] for b in blocks]
            if nums != sorted(nums) or len(set(nums)) != len(nums):
                raise ValueError("block index not strictly ordered by blockNumber")
            r["blocks"] = blocks
            m["target"] = r
            m["parsed_len"] = c.p
            return m
        c.take(16 * r["n_blocks"])
    raise ValueError(f"no BP resolution with binSize {want_bin}")


# ------------------------------------------------------------------- block --
def decode_block(raw):
    """Decompress and decode one block -> (info dict, [(binX, binY, value)])."""
    d = zlib.decompress(raw)
    c = Cur(d)
    n_rec = c.i32()
    x_off = c.i32()
    y_off = c.i32()
    use_float = c.i8()
    int_x = c.i8()
    int_y = c.i8()
    rep = c.i8()
    if use_float not in (0, 1) or int_x not in (0, 1) or int_y not in (0, 1):
        raise ValueError("bad block flags")
    vfmt = "<f" if use_float else "<h"
    vsz = 4 if use_float else 2
    out = []
    skipped = 0
    if rep == 1:
        rd_y = c.i32 if int_y else c.i16
        rd_x = c.i32 if int_x else c.i16
        rows = rd_y()
        for _ in range(rows):
            y = rd_y()
            k = rd_x()
            if k < 0:
                raise ValueError("negative recordCount")
            for _ in range(k):
                x = rd_x()
                v = struct.unpack(vfmt, c.take(vsz))[0]
                out.append((x_off + x, y_off + y, v))
        if len(out) != n_rec:
            raise ValueError(f"type-1 block: decoded {len(out)} records, header says {n_rec}")
    elif rep == 2:
        npts = c.i32()
        w = c.i16()
        if w <= 0 or npts < 0:
            raise ValueError("bad dense block geometry")
        for i in range(npts):
            v = struct.unpack(vfmt, c.take(vsz))[0]
            if (use_float and math.isnan(v)) or (not use_float and v == -32768):
                skipped += 1
                continue
            row, col = divmod(i, w)
            out.append((x_off + col, y_off + row, v))
    else:
        raise ValueError(f"unknown matrixRepresentation {rep}")
    if c.p != len(d):
        raise ValueError(f"block has {len(d) - c.p} trailing bytes")
    info = {"n_records": n_rec, "x_off": x_off, "y_off": y_off,
            "use_float": use_float, "int_x": int_x, "int_y": int_y,
            "type": rep, "sentinels": skipped}
    return info, out


def block_counts(raw):
    """Decode a block and return (info, list of uint32 counts) for nonzero cells.

    Every stored value must be a finite integer in [0, 2^32). Zero cells (only
    possible in dense blocks) and sentinel cells are skipped.
    """
    info, recs = decode_block(raw)
    vals = []
    zeros = 0
    for x, y, v in recs:
        if not math.isfinite(v) or v < 0 or v != int(v) or v >= 4294967296:
            raise ValueError(f"non-count value {v!r} at bin ({x},{y})")
        if v == 0:
            zeros += 1
            continue
        vals.append(int(v))
    info["zeros"] = zeros
    return info, vals


# --------------------------------------------------------------- self-test --
def _sz(s):
    return s.encode() + b"\0"


def _mk_block(rep, use_float, int_x, int_y, x_off, y_off, payload_rows=None,
              dense=None, w=None):
    vf = "<f" if use_float else "<h"
    body = b""
    n = 0
    if rep == 1:
        yf = "<i" if int_y else "<h"
        xf = "<i" if int_x else "<h"
        body += struct.pack(yf, len(payload_rows))
        for y, recs in payload_rows:
            body += struct.pack(yf, y) + struct.pack(xf, len(recs))
            for x, v in recs:
                body += struct.pack(xf, x) + struct.pack(vf, v)
                n += 1
    else:
        body += struct.pack("<ih", len(dense), w)
        for v in dense:
            body += struct.pack(vf, v)
        n = len(dense)
    head = struct.pack("<iiibbbb", n, x_off, y_off, use_float, int_x, int_y, rep)
    return zlib.compress(head + body)


def selftest():
    # header
    hdr = (b"HIC\0" + struct.pack("<iq", 9, 123456789) + _sz("hg38")
           + struct.pack("<qq", 1, 2) + struct.pack("<i", 2)
           + _sz("software") + _sz("Juicer Tools Version 2.13.06")
           + _sz("statistics") + _sz("Sequenced Read Pairs:  152235750\nx: 1")
           + struct.pack("<i", 3) + _sz("ALL") + struct.pack("<q", 3000)
           + _sz("chr1") + struct.pack("<q", 248956422)
           + _sz("chr2") + struct.pack("<q", 242193529)
           + struct.pack("<i", 3) + struct.pack("<iii", 2500000, 1000000, 500000)
           + struct.pack("<i", 0))
    h = parse_header(hdr)
    assert h["footer_pos"] == 123456789 and h["genome"] == "hg38"
    assert h["chroms"][1] == ("chr1", 248956422)
    assert h["bp_res"] == [2500000, 1000000, 500000] and h["header_len"] == len(hdr)
    assert read_pairs(h) == 152235750
    for cut in (3, 20, len(hdr) - 1):
        try:
            parse_header(hdr[:cut])
            raise AssertionError("truncation not detected")
        except Truncated:
            pass
    try:
        parse_header(hdr[:4] + struct.pack("<i", 8) + hdr[8:])
        raise AssertionError("version 8 accepted")
    except ValueError:
        pass
    # master index
    mi = struct.pack("<qi", 999, 2) + _sz("1_1") + struct.pack("<qi", 1000, 77) \
        + _sz("1_2") + struct.pack("<qi", 2000, 88)
    m = parse_master_index(mi + b"junk")
    assert m["entries"] == {"1_1": (1000, 77), "1_2": (2000, 88)} and m["index_len"] == len(mi)
    # matrix metadata: 2.5M (2 blocks), FRAG decoy, 1M (3 blocks), 500k
    def res(unit, idx, s, bs, blocks):
        b = _sz(unit) + struct.pack("<ififfiiii", idx, s, 0, 0.0, 0.0, bs, 1000, 2, len(blocks))
        for num, pos, size in blocks:
            b += struct.pack("<iqi", num, pos, size)
        return b
    mm = struct.pack("<iii", 1, 1, 4) + res("BP", 0, 5e7, 2500000, [(0, 10, 5), (3, 20, 6)]) \
        + res("FRAG", 0, 1.0, 1000000, [(0, 1, 1)]) \
        + res("BP", 1, 4.5e7, 1000000, [(0, 100, 50), (1, 150, 60), (5, 210, 70)]) \
        + res("BP", 2, 4e7, 500000, [(0, 300, 9)])
    meta = parse_matrix_meta(mm)
    t = meta["target"]
    assert t["unit"] == "BP" and t["bin_size"] == 1000000 and t["res_idx"] == 1
    assert t["blocks"] == [(0, 100, 50), (1, 150, 60), (5, 210, 70)]
    assert abs(t["sum_counts"] - 4.5e7) < 10
    end_1m = len(struct.pack("<iii", 1, 1, 4)) + len(res("BP", 0, 5e7, 2500000, [(0, 10, 5), (3, 20, 6)])) \
        + len(res("FRAG", 0, 1.0, 1000000, [(0, 1, 1)])) + len(res("BP", 1, 4.5e7, 1000000, [(0, 100, 50), (1, 150, 60), (5, 210, 70)]))
    assert meta["parsed_len"] == end_1m
    try:
        parse_matrix_meta(mm[:end_1m - 1])
        raise AssertionError("truncated meta accepted")
    except Truncated:
        pass
    # blocks: type 1 short counts + short positions
    b1 = _mk_block(1, 0, 0, 0, 10, 10, payload_rows=[(0, [(0, 32000), (1, 7)]), (2, [(0, 1)])])
    info, recs = decode_block(b1)
    assert info["type"] == 1 and info["use_float"] == 0
    assert recs == [(10, 10, 32000), (11, 10, 7), (10, 12, 1)]
    # type 1 float counts + int positions (values above int16 and u16)
    b2 = _mk_block(1, 1, 1, 1, 0, 70000, payload_rows=[(1, [(5, 577557.0), (70001, 3.0)])])
    info, vals = block_counts(b2)
    assert info["use_float"] == 1 and info["int_x"] == 1 and vals == [577557, 3]
    info, recs = decode_block(b2)
    assert recs == [(5, 70001, 577557.0), (70001, 70001, 3.0)]
    # type 2 dense short with sentinel and zero
    b3 = _mk_block(2, 0, 0, 0, 4, 8, dense=[5, -32768, 0, 9, 1, 2], w=3)
    info, recs = decode_block(b3)
    assert info["type"] == 2 and info["sentinels"] == 1
    assert recs == [(4, 8, 5), (6, 8, 0), (4, 9, 9), (5, 9, 1), (6, 9, 2)]
    info, vals = block_counts(b3)
    assert vals == [5, 9, 1, 2] and info["zeros"] == 1
    # type 2 dense float with NaN
    b4 = _mk_block(2, 1, 0, 0, 0, 0, dense=[float("nan"), 100000.0, 0.0, 4.0], w=2)
    info, vals = block_counts(b4)
    assert vals == [100000, 4] and info["sentinels"] == 1 and info["zeros"] == 1
    # rejections: fractional, negative, record-count mismatch, trailing bytes
    for bad in (_mk_block(1, 1, 0, 0, 0, 0, payload_rows=[(0, [(0, 1.5)])]),
                _mk_block(1, 1, 0, 0, 0, 0, payload_rows=[(0, [(0, -2.0)])]),
                _mk_block(2, 1, 0, 0, 0, 0, dense=[float("inf")], w=1)):
        try:
            block_counts(bad)
            raise AssertionError("bad value accepted")
        except ValueError:
            pass
    raw = zlib.decompress(b1)
    for bad in (zlib.compress(struct.pack("<i", 4) + raw[4:]), zlib.compress(raw + b"\0")):
        try:
            decode_block(bad)
            raise AssertionError("bad block accepted")
        except ValueError:
            pass
    print("hic.py selftest ok")


# ------------------------------------------------------ download.sh helpers --
CHROMS = [f"chr{i}" for i in range(1, 23)] + ["chrX"]
META_PREFIX = 2048


def _rd(path):
    with open(path, "rb") as fh:
        return fh.read()


def chrom_keys(h, mi):
    """chrom name -> (master-index pos, size) of its intra-chromosomal matrix."""
    names = [c[0] for c in h["chroms"]]
    out = {}
    for ch in CHROMS:
        if names.count(ch) != 1:
            raise ValueError(f"chromosome {ch} missing or duplicated in header")
        i = names.index(ch)
        key = f"{i}_{i}"
        if key not in mi["entries"]:
            raise ValueError(f"master index lacks {key} ({ch})")
        out[ch] = mi["entries"][key]
    return out


def cmd_head_check(head, footer_pos):
    try:
        h = parse_header(_rd(head))
    except Truncated:
        print("more")
        return
    if h["footer_pos"] != int(footer_pos):
        raise SystemExit(f"footerPosition {h['footer_pos']} != pinned {footer_pos}")
    if h["genome"] != "hg38":
        raise SystemExit(f"genome {h['genome']!r} != hg38")
    if TARGET_BIN not in h["bp_res"]:
        raise SystemExit(f"no {TARGET_BIN} bp resolution in {h['bp_res']}")
    names = [c[0] for c in h["chroms"]]
    for ch in CHROMS:
        if names.count(ch) != 1:
            raise SystemExit(f"chromosome {ch} missing")
    print("ok")


def cmd_master_check(head, master):
    h = parse_header(_rd(head))
    try:
        mi = parse_master_index(_rd(master))
    except Truncated:
        print("more")
        return
    chrom_keys(h, mi)
    print("ok")


def cmd_meta_plan(head, master, metadir, total):
    """Print 'first last path' per chromosome metadata record (prefix first;
    the full record if an existing prefix is too short)."""
    h = parse_header(_rd(head))
    mi = parse_master_index(_rd(master))
    for ch, (pos, size) in chrom_keys(h, mi).items():
        if pos + size > int(total):
            raise SystemExit(f"{ch} matrix record beyond end of file")
        path = f"{metadir}/{ch}.bin"
        want = min(size, META_PREFIX)
        try:
            buf = _rd(path)
            try:
                parse_matrix_meta(buf)
                want = len(buf)
            except Truncated:
                if len(buf) >= size:
                    raise SystemExit(f"{ch} matrix metadata incomplete at full size")
                want = size
        except FileNotFoundError:
            pass
        print(pos, pos + want - 1, path)


def load_meta(h, metadir, ch):
    m = parse_matrix_meta(_rd(f"{metadir}/{ch}.bin"))
    names = [c[0] for c in h["chroms"]]
    i = names.index(ch)
    if m["chr1"] != i or m["chr2"] != i:
        raise ValueError(f"{ch}: matrix metadata is for {m['chr1']}_{m['chr2']}, expected {i}_{i}")
    t = m["target"]
    if h["bp_res"][t["res_idx"]] != TARGET_BIN:
        raise ValueError(f"{ch}: resIdx {t['res_idx']} does not point at {TARGET_BIN}")
    if not t["blocks"]:
        raise ValueError(f"{ch}: no 1 Mb blocks")
    return m


def cmd_block_plan(head, metadir, blockdir, chr1_sum, total):
    h = parse_header(_rd(head))
    for ch in CHROMS:
        m = load_meta(h, metadir, ch)
        t = m["target"]
        if ch == "chr1" and int(t["sum_counts"]) != int(chr1_sum):
            raise SystemExit(f"chr1 1 Mb sumCounts {int(t['sum_counts'])} != pinned {chr1_sum}")
        for num, pos, size in t["blocks"]:
            if size <= 0 or pos + size > int(total):
                raise SystemExit(f"{ch} block {num} out of file bounds")
            print(pos, pos + size - 1, f"{blockdir}/{ch}_{num}.bin")


def cmd_check_file(head, metadir, blockdir):
    """Decode every planned block; print one summary line per chromosome."""
    h = parse_header(_rd(head))
    for ch in CHROMS:
        t = load_meta(h, metadir, ch)["target"]
        n = mx = big = 0
        flags = []
        for num, _pos, _size in t["blocks"]:
            info, vals = block_counts(_rd(f"{blockdir}/{ch}_{num}.bin"))
            n += len(vals)
            mx = max([mx] + vals)
            big += sum(1 for v in vals if v > 65535)
            flags.append(f"{num}:t{info['type']}{'f' if info['use_float'] else 's'}")
        if n == 0:
            raise SystemExit(f"{ch}: no nonzero counts")
        print(f"  {ch} blocks={','.join(flags)} values={n} max={mx} gt_u16={big} sum_1mb={int(t['sum_counts'])}")


if __name__ == "__main__":
    a = sys.argv[1:]
    cmds = {"selftest": (selftest, 0), "head-check": (cmd_head_check, 2),
            "master-check": (cmd_master_check, 2), "meta-plan": (cmd_meta_plan, 4),
            "block-plan": (cmd_block_plan, 5), "check-file": (cmd_check_file, 3)}
    if not a or a[0] not in cmds or len(a) - 1 != cmds[a[0]][1]:
        sys.exit("usage: hic.py selftest | head-check HEAD FOOTER_POS | master-check HEAD MASTER | "
                 "meta-plan HEAD MASTER METADIR TOTAL | block-plan HEAD METADIR BLOCKDIR CHR1_SUM TOTAL | "
                 "check-file HEAD METADIR BLOCKDIR")
    cmds[a[0]][0](*a[1:])
