#!/usr/bin/env python3
"""Synthetic end-to-end self-test for mcool_h5.py and fourdn_mcool.py (stdlib only).

Writes tiny cooler-shaped HDF5 files byte by byte (writer adapted from the
cellxgene_kuppe recipe's selftest): superblock v0, v1 object headers (some
with continuation blocks), symbol-table groups, vlen-string and int64
attributes, /resolutions/<res>/{chroms,indexes,pixels} with a fixed-length
string chroms/name, int32 chroms/length, int64 indexes and int64 pixel
columns stored chunked with shuffle+deflate (or deflate) behind a TWO-LEVEL
v1 chunk B-tree, padded last chunk.  Checks that:

* the selective B-tree descent returns exactly the chunks covering a span and
  read_range_1d reproduces every span of the source array;
* decode_file reproduces the target chromosome's bin2_id row block;
* the BlockStore fetch loop converges and fetches fewer blocks than the file;
* corrupted variants are rejected: lower-triangle pixel, non-increasing row,
  value >= nbins, missing chunk,
  filter mask, truncated deflate, wrong storage-mode, wrong bin-size, wrong
  chromosome lengths, fletcher32 filter, bad EOF.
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
import fourdn_mcool as M  # noqa: E402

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


def synthetic_pixels(seed: int = 7) -> tuple[list[int], list[int], list[int]]:
    rng = random.Random(seed)
    nbins = SYN_SPEC["nbins"]
    bin1, bin2, offs = [], [], [0]
    for row in range(nbins):
        cols = sorted({row} | {c for c in range(row, nbins) if rng.random() < (0.9 if c - row < 3 else 0.35)})
        if row == 12:
            cols = []  # an empty row inside the target chromosome
        bin1 += [row] * len(cols)
        bin2 += cols
        offs.append(len(bin2))
    return bin1, bin2, offs


def make_cooler(bin1: list[int], bin2: list[int], offs: list[int], *, chunk: int = 7, filters: str = "shuffle+deflate",
                mutate: str = "", attrs_override: dict | None = None, lengths: list[int] | None = None) -> bytes:
    spec = SYN_SPEC
    res_attrs = {"format": "HDF5::Cooler", "format-version": 3, "bin-type": "fixed",
                 "bin-size": spec["resolution"], "storage-mode": "symmetric-upper",
                 "nchroms": len(spec["chroms"]), "nbins": spec["nbins"], "nnz": len(bin2),
                 "generated-by": "cooler-0.9.3", "creation-date": "2024-12-05T01:32:04"}
    res_attrs.update(attrs_override or {})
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
    b2_h = chunked_1d(w, array("q", bin2).tobytes(), 8, I64LE, chunk, filters,
                      mutate if mutate in ("missing_chunk", "filter_mask", "truncated_deflate") else "",
                      mutate_at=offs[13])
    cnt_h = chunked_1d(w, array("i", [1 + i % 5 for i in range(len(bin2))]).tobytes(), 4, I32LE, chunk, filters)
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


def main() -> int:
    bin1, bin2, offs = synthetic_pixels()
    lo, hi = 10, 17  # chr2 bins
    want = bin2[offs[lo]:offs[hi]]
    for filters in ("shuffle+deflate", "deflate"):
        for chunk in (4, 7, 64):
            payload = make_cooler(bin1, bin2, offs, chunk=chunk, filters=filters)
            dec = M.decode_file(payload, len(payload), SYN_SPEC)
            if list(dec["bin2"]) != want:
                raise SystemExit(f"selftest FAILED: chr2 block mismatch filters={filters} chunk={chunk}")
            if dec["stats"]["nonempty_rows"] != 6 or dec["stats"]["min"] < lo:
                raise SystemExit(f"selftest FAILED: stats {dec['stats']}")
            # Every span of the source array through the selective descent.
            h5 = H.H5File(payload, len(payload))
            info = h5.dataset(h5.resolve("/resolutions/100/pixels/bin2_id"))
            for first in range(0, len(bin2)):
                for stop in range(first + 1, len(bin2) + 1, 3):
                    code, raw = H.read_range_1d(h5, info, first, stop)
                    got = array("q")
                    got.frombytes(raw)
                    if code != "q" or list(got) != bin2[first:stop]:
                        raise SystemExit(f"selftest FAILED: span [{first},{stop}) filters={filters} chunk={chunk}")
            print(f"selftest decode_ok filters={filters} chunk={chunk} pixels={len(bin2)} chr2_pixels={len(want)}")
    # BlockStore loop with tiny blocks: fetch only what the parser asks for.
    payload = make_cooler(bin1, bin2, offs, chunk=4)
    tmp = Path(tempfile.mkdtemp(prefix="fourdn_mcool_selftest_"))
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
        if list(dec["bin2"]) != want or fetched >= total:
            raise SystemExit(f"selftest FAILED: block decode mismatch or fetched every block ({fetched}/{total})")
        print(f"selftest blockstore_ok rounds={rounds} fetched_blocks={fetched}/{total}")
    finally:
        shutil.rmtree(tmp)
    # Corrupted variants.
    def bad_pixels(kind):
        b1, b2, of = list(bin1), list(bin2), list(offs)
        row = 13
        a, b = of[row], of[row + 1]
        if kind == "lower_triangle":
            b2[a] = row - 1
        elif kind == "not_increasing":
            b2[a + 1] = b2[a]
        elif kind == "bin1_mismatch":
            b1[a] = row + 1
        elif kind == "value_ge_nbins":
            b2[b - 1] = SYN_SPEC["nbins"]
        return make_cooler(b1, b2, of)
    for kind in ("lower_triangle", "not_increasing", "value_ge_nbins"):
        bad = bad_pixels(kind)
        expect_failure(kind, lambda bad=bad: M.decode_file(bad, len(bad), SYN_SPEC))
    for case in ("missing_chunk", "filter_mask", "truncated_deflate"):
        bad = make_cooler(bin1, bin2, offs, chunk=4, mutate=case)
        expect_failure(case, lambda bad=bad: M.decode_file(bad, len(bad), SYN_SPEC))
    bad = make_cooler(bin1, bin2, offs, attrs_override={"storage-mode": "square"})
    expect_failure("storage_mode", lambda: M.decode_file(bad, len(bad), SYN_SPEC))
    bad = make_cooler(bin1, bin2, offs, attrs_override={"bin-size": 50})
    expect_failure("bin_size", lambda: M.decode_file(bad, len(bad), SYN_SPEC))
    bad = make_cooler(bin1, bin2, offs, lengths=[1000, 701, 450])
    expect_failure("chrom_lengths", lambda: M.decode_file(bad, len(bad), SYN_SPEC))
    bad = make_cooler(bin1, bin2, offs, filters="fletcher")
    expect_failure("fletcher32", lambda: M.decode_file(bad, len(bad), SYN_SPEC))
    good = make_cooler(bin1, bin2, offs)
    expect_failure("bad_eof", lambda: M.decode_file(good + bytes(8), len(good) + 8, SYN_SPEC))
    print("selftest ok")
    return 0


if __name__ == "__main__":
    M.MIN_VALUES = 10
    M.MIN_DISTINCT = 5
    raise SystemExit(main())
