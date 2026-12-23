#!/usr/bin/env python3
"""Synthetic end-to-end self-test for mcool_h5.py and fourdn_mcool_count.py (stdlib only).

The HDF5 writer is copied from the accepted recipe
datasets/fourdn_rpe1_dixon_mcool_25kb_pixel_bin2_id_u32/scripts/selftest.py:
superblock v0, v1 object headers (some with continuation blocks),
symbol-table groups, vlen-string and int64 attributes,
/resolutions/<res>/{chroms,indexes,pixels} with a fixed-length string
chroms/name, int32 chroms/length, int64 indexes and pixel columns stored
chunked with shuffle+deflate (or deflate only, as cooler 0.7.x writes them)
behind a TWO-LEVEL v1 chunk B-tree, padded last chunk.  Checks that:

* decode_file reproduces the cis prefix of every target-chromosome row of
  pixels/count (bin2 < first bin of the next chromosome), for cooler format
  v3 (int and string format-version) and v2 (no storage-mode) headers, int32
  and int64 counts, several chunk sizes and both filter pipelines;
* the second, bisect-based extraction used by verify agrees;
* the BlockStore fetch loop (with the breadth-first B-tree prefetch)
  converges in few rounds and fetches fewer blocks than the file;
* files whose largest cis count is > 65535 or < 256, that store a row as
  disjoint ascending runs (cooler 0.7.x coarsening), or that hold a
  duplicated (bin1, bin2) pixel are classified skip_overflow / skip_hollow /
  skip_unsorted_rows / skip_duplicate_pixels (never clipped, re-sorted,
  summed or dropped), and both extraction paths agree on the class;
* corrupted variants are rejected: float count column, zero count,
  lower-triangle pixel, value >= nbins, missing bin2 or
  count chunk, filter mask, truncated deflate, wrong storage-mode, v2 header
  with storage-mode, wrong bin-size, wrong chromosome lengths, fletcher32
  filter, bad EOF.
"""
from __future__ import annotations

import random
import shutil
import struct
import sys
import tempfile
import zlib
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mcool_h5 as H  # noqa: E402
import fourdn_mcool_count as M  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
I64LE = bytes.fromhex("1008000008000000" "00004000")
I32LE = bytes.fromhex("1008000004000000" "00002000")
VLEN_STR = bytes.fromhex("1901010010000000") + bytes.fromhex("13000000") + b"\x01\0\0\0"


def str_dtype(size: int) -> bytes:
    return bytes([0x13, 0x00, 0x00, 0x00]) + struct.pack("<I", size)


def pad8(data: bytes) -> bytes:
    return data + b"\0" * (-len(data) % 8)


class Writer:
    def __init__(self, strings: list[str]) -> None:
        self.buf = bytearray(96)
        self.strings = list(dict.fromkeys(strings))
        body = b""
        for i, text in enumerate(self.strings, 1):
            blob = text.encode()
            body += struct.pack("<HHIQ", i, 1, 0, len(blob)) + pad8(blob)
        size = 16 + len(body) + 16
        self.gcol = self.add(b"GCOL" + bytes([1, 0, 0, 0]) + struct.pack("<Q", size) + body + bytes(16))

    def add(self, data: bytes) -> int:
        self.buf += b"\0" * (-len(self.buf) % 8)
        address = len(self.buf)
        self.buf += data
        return address

    def vlen(self, text: str) -> bytes:
        return struct.pack("<IQI", len(text.encode()), self.gcol, self.strings.index(text) + 1)


def message(kind: int, payload: bytes) -> bytes:
    payload = pad8(payload)
    return struct.pack("<HHB3x", kind, len(payload), 0) + payload


def object_header(w: Writer, messages: list[tuple[int, bytes]], split: int | None = None) -> int:
    if split is None:
        body = b"".join(message(k, p) for k, p in messages)
        return w.add(struct.pack("<BBHII4x", 1, 0, len(messages), 1, len(body)) + body)
    tail = b"".join(message(k, p) for k, p in messages[split:])
    tail_address = w.add(tail)
    head = b"".join(message(k, p) for k, p in messages[:split])
    head += message(H.MSG_CONTINUATION, struct.pack("<QQ", tail_address, len(tail)))
    return w.add(struct.pack("<BBHII4x", 1, 0, len(messages) + 1, 1, len(head)) + head)


def local_heap(w: Writer, names: list[str]) -> tuple[int, dict[str, int]]:
    data = bytearray(8)
    offsets = {}
    for name in names:
        offsets[name] = len(data)
        data += pad8(name.encode() + b"\0")
    data_address = w.add(bytes(data))
    return w.add(b"HEAP" + bytes(4) + struct.pack("<QQQ", len(data), UNDEF, data_address)), offsets


def group_tables(w: Writer, entries: list[tuple[str, int]]) -> tuple[int, int]:
    entries = sorted(entries)
    heap, offsets = local_heap(w, [name for name, _ in entries])
    body = bytearray(b"SNOD" + bytes([1, 0]) + struct.pack("<H", len(entries)))
    for name, address in entries:
        body += struct.pack("<QQII16s", offsets[name], address, 0, 0, b"\0" * 16)
    child = w.add(bytes(body))
    node = b"TREE" + bytes([0, 0]) + struct.pack("<HQQ", 1, UNDEF, UNDEF)
    return w.add(node + struct.pack("<QQQ", 0, child, offsets[entries[-1][0]])), heap


def attribute(name: str, dtype: bytes, dims: tuple[int, ...], data: bytes) -> bytes:
    raw_name = name.encode() + b"\0"
    if dims:
        space = struct.pack("<BBBB4x", 1, len(dims), 0, 0) + struct.pack("<" + "Q" * len(dims), *dims)
    else:
        space = bytes([1, 0, 0, 0, 0, 0, 0, 0])
    return (struct.pack("<BBHHH", 1, 0, len(raw_name), len(dtype), len(space))
            + pad8(raw_name) + pad8(dtype) + pad8(space) + data)


def attrs_of(w: Writer, items: dict) -> list[bytes]:
    out = []
    for key, value in items.items():
        if isinstance(value, str):
            out.append(attribute(key, VLEN_STR, (), w.vlen(value)))
        else:
            out.append(attribute(key, I64LE, (), struct.pack("<q", value)))
    return out


def group_header(w: Writer, entries: list[tuple[str, int]], attrs: dict | None = None) -> int:
    btree, heap = group_tables(w, entries)
    msgs = [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", btree, heap))]
    msgs += [(H.MSG_ATTRIBUTE, a) for a in attrs_of(w, attrs or {})]
    return object_header(w, msgs, split=1 if len(msgs) > 2 else None)


def chunked_1d(w: Writer, raw: bytes, element: int, dtype: bytes, chunk: int, filters: str = "shuffle+deflate",
               mutate: str = "", leaf_entries: int = 3, mutate_at: int = 0) -> int:
    count = len(raw) // element
    offsets = list(range(0, count, chunk))
    target = (mutate_at // chunk) * chunk
    keys = []
    for o in offsets:
        if mutate == "missing_chunk" and o == target:
            continue
        block = raw[o * element:(o + chunk) * element]
        block += b"\0" * (chunk * element - len(block))
        if "shuffle" in filters:
            n = len(block) // element
            block = b"".join(block[lane::element] for lane in range(element))[: n * element]
        stored = zlib.compress(block, 6)
        if mutate == "truncated_deflate" and o == target:
            stored = stored[:-6]
        address = w.add(stored)
        mask = 1 if mutate == "filter_mask" and o == target else 0
        keys.append((struct.pack("<IIQQ", len(stored), mask, o, 0), address, o))
    # Two-level B-tree: leaves of `leaf_entries` chunks under one level-1 root.
    leaves = []
    for i in range(0, len(keys), leaf_entries):
        part = keys[i:i + leaf_entries]
        node = b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", len(part), UNDEF, UNDEF)
        for key, address, _ in part:
            node += key + struct.pack("<Q", address)
        end = keys[i + leaf_entries][2] if i + leaf_entries < len(keys) else count
        node += struct.pack("<IIQQ", 0, 0, end, 0)
        leaves.append((w.add(node), part[0][2]))
    root = b"TREE" + bytes([1, 1]) + struct.pack("<HQQ", len(leaves), UNDEF, UNDEF)
    for address, first in leaves:
        root += struct.pack("<IIQQ", 0, 0, first, 0) + struct.pack("<Q", address)
    root += struct.pack("<IIQQ", 0, 0, count, 0)
    btree = w.add(root)
    dataspace = struct.pack("<BBBB4xQ", 1, 1, 0, 0, count)
    layout = struct.pack("<BBBQII", 3, 2, 2, btree, chunk, element)
    deflate = struct.pack("<HHHH", 1, 8, 1, 1) + b"deflate\0" + struct.pack("<II", 6, 0)
    shuffle = struct.pack("<HHHH", 2, 8, 1, 1) + b"shuffle\0" + struct.pack("<II", element, 0)
    fletcher = struct.pack("<HHHH", 3, 16, 1, 0) + b"fletcher32\0".ljust(16, b"\0")
    pipe = {"deflate": [deflate], "shuffle+deflate": [shuffle, deflate],
            "fletcher": [shuffle, deflate, fletcher]}[filters]
    pipeline = struct.pack("<BB6x", 1, len(pipe)) + b"".join(pipe)
    return object_header(w, [(H.MSG_DATASPACE, dataspace), (H.MSG_DATATYPE, dtype),
                             (H.MSG_LAYOUT, layout), (H.MSG_FILTER, pipeline)], split=2)


SYN_CHROMS = [("chr1", 1000), ("chr2", 700), ("chr3", 450)]
SYN_SPEC = {"resolution": 100, "chroms": SYN_CHROMS, "target": "chr2", "nbins": 10 + 7 + 5}
LO, HI = 10, 17  # chr2 bins
F32LE = H.H5T_IEEE_F32LE
I64COUNT = I64LE


def synthetic_pixels(seed: int = 7, peak: int = 900) -> tuple[list[int], list[int], list[int], list[int]]:
    rng = random.Random(seed)
    nbins = SYN_SPEC["nbins"]
    bin1, bin2, cnt, offs = [], [], [], [0]
    for row in range(nbins):
        cols = sorted({row} | {c for c in range(row, nbins) if rng.random() < (0.95 if c - row < 3 else 0.4)})
        if row == 12:
            cols = []  # an empty row inside the target chromosome
        if row == 14:
            cols = [c for c in cols if c != row]  # a row without its diagonal pixel
        for c in cols:
            bin1.append(row)
            bin2.append(c)
            cnt.append(1 if rng.random() < 0.15 else max(1, int(peak / (1 + c - row) ** 1.5) + rng.randrange(0, 3)))
        offs.append(len(bin2))
    return bin1, bin2, cnt, offs


def expected_cis(bin2, cnt, offs):
    out = []
    for row in range(LO, HI):
        for i in range(offs[row], offs[row + 1]):
            if bin2[i] < HI:
                out.append(cnt[i])
    return out


def make_cooler(bin1, bin2, cnt, offs, *, chunk: int = 7, filters: str = "shuffle+deflate", mutate: str = "",
                attrs_override: dict | None = None, drop_attrs: tuple = (), lengths: list[int] | None = None,
                count_dtype: str = "i32") -> bytes:
    spec = SYN_SPEC
    res_attrs = {"format": "HDF5::Cooler", "format-version": 3, "bin-type": "fixed",
                 "bin-size": spec["resolution"], "storage-mode": "symmetric-upper",
                 "nchroms": len(spec["chroms"]), "nbins": spec["nbins"], "nnz": len(bin2),
                 "generated-by": "cooler-0.9.3", "creation-date": "2024-12-05T01:32:04"}
    res_attrs.update(attrs_override or {})
    for key in drop_attrs:
        res_attrs.pop(key)
    strings = [v for v in res_attrs.values() if isinstance(v, str)] + ["HDF5::MCOOL"]
    w = Writer(strings)
    names = b"".join(c.encode().ljust(5, b"\0") for c, _ in spec["chroms"])
    lens = lengths or [n for _, n in spec["chroms"]]
    co = [0]
    for _, n in spec["chroms"]:
        co.append(co[-1] + -(-n // spec["resolution"]))
    name_h = chunked_1d(w, names, 5, str_dtype(5), 3, "deflate")
    len_h = chunked_1d(w, array("i", lens).tobytes(), 4, I32LE, 3)
    co_h = chunked_1d(w, array("q", co).tobytes(), 8, I64LE, 3)
    off_h = chunked_1d(w, array("q", offs).tobytes(), 8, I64LE, 5)
    b1_h = chunked_1d(w, array("q", bin1).tobytes(), 8, I64LE, chunk, filters)
    chunk_mut = ("missing_chunk", "filter_mask", "truncated_deflate")
    b2_h = chunked_1d(w, array("q", bin2).tobytes(), 8, I64LE, chunk, filters,
                      mutate if mutate in chunk_mut else "", mutate_at=offs[13])
    if count_dtype == "f32":
        craw, celem, cdt = array("f", cnt).tobytes(), 4, F32LE
    elif count_dtype == "i64":
        craw, celem, cdt = array("q", cnt).tobytes(), 8, I64COUNT
    else:
        craw, celem, cdt = array("i", cnt).tobytes(), 4, I32LE
    cnt_h = chunked_1d(w, craw, celem, cdt, chunk, filters,
                       "missing_chunk" if mutate == "missing_count_chunk" else "", mutate_at=offs[15])
    chroms = group_header(w, [("length", len_h), ("name", name_h)])
    indexes = group_header(w, [("bin1_offset", off_h), ("chrom_offset", co_h)])
    pixels = group_header(w, [("bin1_id", b1_h), ("bin2_id", b2_h), ("count", cnt_h)])
    res = group_header(w, [("chroms", chroms), ("indexes", indexes), ("pixels", pixels)], res_attrs)
    resolutions = group_header(w, [(str(spec["resolution"]), res)])
    root_btree, root_heap = group_tables(w, [("resolutions", resolutions)])
    root_attrs = attrs_of(w, {"format": "HDF5::MCOOL", "format-version": 2})
    root_hdr = object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", root_btree, root_heap))]
                             + [(H.MSG_ATTRIBUTE, a) for a in root_attrs])
    w.buf += b"\0" * (-len(w.buf) % 8)
    eof = len(w.buf)
    head = H.HDF5_SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
    head += struct.pack("<QQQQ", 0, UNDEF, eof, UNDEF)
    head += struct.pack("<QQII", 0, root_hdr, 1, 0) + struct.pack("<QQ", root_btree, root_heap)
    assert len(head) == 96, len(head)
    w.buf[0:96] = head
    return bytes(w.buf)


def expect_failure(label: str, fn) -> None:
    try:
        fn()
    except (H.H5Error, SystemExit) as exc:
        print(f"selftest reject_ok case={label} reason={str(exc)[:90]!r}")
        return
    raise SystemExit(f"selftest FAILED: corrupted case {label!r} was accepted")


def check_decode(payload: bytes, want: list[int], label: str, status: str = "keep") -> dict:
    dec = M.decode_file(payload, len(payload), SYN_SPEC)
    if list(dec["cis"]) != want:
        raise SystemExit(f"selftest FAILED: cis block mismatch ({label})")
    lay = dec["layout"]
    alt, alt_dups, alt_unsorted = M.independent_cis(dec["bin2"], dec["count"], lay["bin1_offset"],
                                                    lay["row_lo"], lay["row_hi"])
    if list(alt) != want or alt_dups or bool(alt_unsorted) != (status == "skip_unsorted_rows"):
        raise SystemExit(f"selftest FAILED: independent cis extraction mismatch ({label})")
    if dec["status"] != status:
        raise SystemExit(f"selftest FAILED: status {dec['status']} != {status} ({label})")
    st = dec["stats"]
    if st["nonempty_rows"] != 6 or st["diag_rows"] != 5 or st["trans_pixels"] <= 0:
        raise SystemExit(f"selftest FAILED: stats {st} ({label})")
    return dec


def main() -> int:
    bin1, bin2, cnt, offs = synthetic_pixels()
    want = expected_cis(bin2, cnt, offs)
    assert max(want) >= 256 and min(want) >= 1 and want.count(1) > 0
    for filters in ("shuffle+deflate", "deflate"):
        for chunk in (4, 7, 64):
            payload = make_cooler(bin1, bin2, cnt, offs, chunk=chunk, filters=filters)
            check_decode(payload, want, f"filters={filters} chunk={chunk}")
            print(f"selftest decode_ok filters={filters} chunk={chunk} pixels={len(bin2)} cis={len(want)}")
    # Header variants written by cooler 0.7.x (v2, no storage-mode) and 0.8.x ("3").
    v2 = make_cooler(bin1, bin2, cnt, offs, filters="deflate", drop_attrs=("storage-mode",),
                     attrs_override={"format-version": 2, "generated-by": "cooler-0.7.6"})
    check_decode(v2, want, "cooler v2 header")
    v3s = make_cooler(bin1, bin2, cnt, offs, attrs_override={"format-version": "3", "generated-by": "cooler-0.8.3"})
    check_decode(v3s, want, "format-version '3'")
    check_decode(make_cooler(bin1, bin2, cnt, offs, count_dtype="i64"), want, "int64 count")
    print("selftest header_variants_ok v2 v3str int64")
    # Skip classes: overflow (> 65535) and hollow (< 256) are skipped, not clipped.
    b1o, b2o, co, oo = synthetic_pixels(peak=70000)
    check_decode(make_cooler(b1o, b2o, co, oo), expected_cis(b2o, co, oo), "overflow", "skip_overflow")
    b1h, b2h, ch, oh = synthetic_pixels(peak=150)
    check_decode(make_cooler(b1h, b2h, ch, oh), expected_cis(b2h, ch, oh), "hollow", "skip_hollow")
    # cooler 0.7.x coarsened rows: disjoint ascending runs in stored order ->
    # detected and the whole file skipped (never re-sorted).
    b1r, b2r, cr, orr = list(bin1), list(bin2), list(cnt), list(offs)
    for row in range(LO, HI):
        a, b = orr[row], orr[row + 1]
        if b - a >= 4:
            pix = list(zip(b2r[a:b], cr[a:b]))
            runs = pix[1::2] + pix[0::2]  # two disjoint ascending runs
            b2r[a:b] = [c for c, _ in runs]
            cr[a:b] = [v for _, v in runs]
    dec = check_decode(make_cooler(b1r, b2r, cr, orr, filters="deflate"), want, "unsorted runs",
                       "skip_unsorted_rows")
    if dec["stats"]["rows_unsorted"] < 3:
        raise SystemExit("selftest FAILED: unsorted rows not detected")
    # duplicate (bin1, bin2) pixels (cooler 0.8.x coarsening artifact) -> skipped, never summed.
    b1d, b2d, cd, od = list(bin1), list(bin2), list(cnt), list(offs)
    a = od[13]
    b1d.insert(a + 2, 13); b2d.insert(a + 2, b2d[a]); cd.insert(a + 2, 5)
    od = od[:14] + [o + 1 for o in od[14:]]
    dup = make_cooler(b1d, b2d, cd, od)
    dec = M.decode_file(dup, len(dup), SYN_SPEC)
    alt, alt_dups, _ = M.independent_cis(dec["bin2"], dec["count"], dec["layout"]["bin1_offset"], LO, HI)
    if dec["status"] != "skip_duplicate_pixels" or dec["stats"]["duplicate_pixels"] != 1 or alt_dups != 1:
        raise SystemExit(f"selftest FAILED: duplicate pixel not flagged ({dec['status']})")
    print("selftest skip_classes_ok overflow hollow unsorted_rows duplicate_pixels")
    # BlockStore loop with tiny blocks: fetch only what the parser asks for.
    payload = make_cooler(bin1, bin2, cnt, offs, chunk=4)
    tmp = Path(tempfile.mkdtemp(prefix="fourdn_mcool_count_selftest_"))
    try:
        bsize = 64
        rounds = 0
        while True:
            store = H.BlockStore(tmp, len(payload), bsize)
            missing: set[int] = set()
            try:
                res = M.Resolver(H.H5File(store, len(payload)), SYN_SPEC)
                lay = res.layout()
                missing |= res.missing
                if lay is not None:
                    missing |= {i for i in M.payload_blocks(store, lay) if not store.block_path(i).is_file()}
            except H.MissingBlock as exc:
                missing.add(exc.index)
            if not missing:
                break
            for i in missing:
                a, b = store.block_span(i)
                store.block_path(i).write_bytes(payload[a:b])
            rounds += 1
            if rounds > 500:
                raise SystemExit("selftest FAILED: block loop did not converge")
        dec = M.decode_file(H.BlockStore(tmp, len(payload), bsize), len(payload), SYN_SPEC)
        fetched = len(list(tmp.glob("blk_*.bin")))
        total = -(-len(payload) // bsize)
        if list(dec["cis"]) != want or fetched >= total:
            raise SystemExit(f"selftest FAILED: block decode mismatch or fetched every block ({fetched}/{total})")
        print(f"selftest blockstore_ok rounds={rounds} fetched_blocks={fetched}/{total}")
    finally:
        shutil.rmtree(tmp)
    # Corrupted variants.
    def bad_pixels(kind):
        b1, b2, c, of = list(bin1), list(bin2), list(cnt), list(offs)
        row = 13
        a, b = of[row], of[row + 1]
        if kind == "lower_triangle":
            b2[a] = row - 1
        elif kind == "value_ge_nbins":
            b2[b - 1] = SYN_SPEC["nbins"]
        elif kind == "zero_count":
            c[a + 1] = 0
        return make_cooler(b1, b2, c, of)
    for kind in ("lower_triangle", "value_ge_nbins", "zero_count"):
        bad = bad_pixels(kind)
        expect_failure(kind, lambda bad=bad: M.decode_file(bad, len(bad), SYN_SPEC))
    bad = make_cooler(bin1, bin2, cnt, offs, count_dtype="f32")
    expect_failure("float_count", lambda: M.decode_file(bad, len(bad), SYN_SPEC))
    for case in ("missing_chunk", "missing_count_chunk", "filter_mask", "truncated_deflate"):
        bad = make_cooler(bin1, bin2, cnt, offs, chunk=4, mutate=case)
        expect_failure(case, lambda bad=bad: M.decode_file(bad, len(bad), SYN_SPEC))
    bad = make_cooler(bin1, bin2, cnt, offs, attrs_override={"storage-mode": "square"})
    expect_failure("storage_mode", lambda: M.decode_file(bad, len(bad), SYN_SPEC))
    bad = make_cooler(bin1, bin2, cnt, offs, drop_attrs=("storage-mode",))
    expect_failure("v3_without_storage_mode", lambda: M.decode_file(bad, len(bad), SYN_SPEC))
    bad = make_cooler(bin1, bin2, cnt, offs, attrs_override={"format-version": 2})
    expect_failure("v2_with_storage_mode", lambda: M.decode_file(bad, len(bad), SYN_SPEC))
    bad = make_cooler(bin1, bin2, cnt, offs, attrs_override={"bin-size": 50})
    expect_failure("bin_size", lambda: M.decode_file(bad, len(bad), SYN_SPEC))
    bad = make_cooler(bin1, bin2, cnt, offs, lengths=[1000, 701, 450])
    expect_failure("chrom_lengths", lambda: M.decode_file(bad, len(bad), SYN_SPEC))
    bad = make_cooler(bin1, bin2, cnt, offs, filters="fletcher")
    expect_failure("fletcher32", lambda: M.decode_file(bad, len(bad), SYN_SPEC))
    good = make_cooler(bin1, bin2, cnt, offs)
    expect_failure("bad_eof", lambda: M.decode_file(good + bytes(8), len(good) + 8, SYN_SPEC))
    print("selftest ok")
    return 0


if __name__ == "__main__":
    M.MIN_VALUES = 10
    M.MIN_DISTINCT = 5
    raise SystemExit(main())
