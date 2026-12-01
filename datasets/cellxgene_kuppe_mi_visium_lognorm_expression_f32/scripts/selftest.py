#!/usr/bin/env python3
"""Synthetic end-to-end self-test for h5ad_reader.py and kuppe.py (stdlib only).

Writes tiny h5ad-shaped HDF5 files byte by byte: superblock v0 or v1, v1
object headers (one with a continuation block), symbol-table groups (root
behind a two-level group B-tree), an ``X`` csr_matrix group carrying
variable-length string and int64 array attributes, chunked ``X/data``
(float32) / ``X/indptr`` (int64) / ``X/indices`` datasets filtered by deflate
or shuffle+deflate with a padded last chunk, and ``uns`` scalar vlen-string
datasets.  It checks that the reader reproduces the exact arrays, that the
BlockStore fetch loop converges, that kuppe.decode_section and the log1p
ladder check accept a well-formed section, and that corrupted variants
(fletcher32 filter, big-endian data, missing chunk, filter mask, truncated
deflate, wrong encoding-type, integral counts, bad EOF) are rejected.
"""
from __future__ import annotations

import math
import shutil
import struct
import sys
import tempfile
import zlib
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5ad_reader as H  # noqa: E402
import kuppe as K  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF
F32LE = H.H5T_IEEE_F32LE
F32BE = bytes([0x11, 0x21]) + F32LE[2:]
I64LE = bytes.fromhex("1008000008000000" "00004000")
I32LE = bytes.fromhex("1008000004000000" "00002000")
VLEN_STR = bytes.fromhex("1901010010000000") + bytes.fromhex("13000000") + b"\x01\0\0\0"


def pad8(data: bytes) -> bytes:
    return data + b"\0" * (-len(data) % 8)


class Writer:
    def __init__(self, sb_version: int, strings: list[str]) -> None:
        self.sb_version = sb_version
        self.sb_size = 96 if sb_version == 0 else 100
        self.buf = bytearray(self.sb_size)
        # Global heap collection holding every vlen string, written first.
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


def group(w: Writer, entries: list[tuple[str, int]], two_level: bool = False) -> tuple[int, int]:
    entries = sorted(entries)
    heap, offsets = local_heap(w, [name for name, _ in entries])

    def leaf(chunk):
        body = bytearray(b"SNOD" + bytes([1, 0]) + struct.pack("<H", len(chunk)))
        for name, address in chunk:
            body += struct.pack("<QQII16s", offsets[name], address, 0, 0, b"\0" * 16)
        child = w.add(bytes(body))
        node = b"TREE" + bytes([0, 0]) + struct.pack("<HQQ", 1, UNDEF, UNDEF)
        return w.add(node + struct.pack("<QQQ", 0, child, offsets[chunk[-1][0]]))

    if not two_level or len(entries) < 2:
        return leaf(entries), heap
    half = len(entries) // 2
    left, right = leaf(entries[:half]), leaf(entries[half:])
    node = b"TREE" + bytes([0, 1]) + struct.pack("<HQQ", 2, UNDEF, UNDEF)
    node += struct.pack("<QQQQQ", 0, left, offsets[entries[half - 1][0]], right, offsets[entries[-1][0]])
    return w.add(node), heap


def attribute(name: str, dtype: bytes, dims: tuple[int, ...], data: bytes) -> bytes:
    raw_name = name.encode() + b"\0"
    if dims:
        space = struct.pack("<BBBB4x", 1, len(dims), 0, 0) + struct.pack("<" + "Q" * len(dims), *dims)
    else:
        space = bytes([1, 0, 0, 0, 0, 0, 0, 0])
    return (struct.pack("<BBHHH", 1, 0, len(raw_name), len(dtype), len(space))
            + pad8(raw_name) + pad8(dtype) + pad8(space) + data)


def vlen_attr(w: Writer, name: str, text: str) -> bytes:
    return attribute(name, VLEN_STR, (), w.vlen(text))


def chunked_1d(w: Writer, raw: bytes, element: int, dtype: bytes, chunk: int, filters: str,
               mutate: str = "") -> int:
    count = len(raw) // element
    keys = []
    offsets = list(range(0, count, chunk))
    if mutate == "missing_chunk":
        offsets = offsets[:-1]
    for o in offsets:
        block = raw[o * element:(o + chunk) * element]
        block += b"\0" * (chunk * element - len(block))
        if "shuffle" in filters:
            n = len(block) // element
            block = b"".join(block[lane::element] for lane in range(element))[: n * element]
        stored = zlib.compress(block, 4)
        if mutate == "truncated_deflate" and o == offsets[-1]:
            stored = stored[:-6]
        address = w.add(stored)
        mask = 1 if mutate == "filter_mask" and o == 0 else 0
        keys.append((struct.pack("<IIQQ", len(stored), mask, o, 0), address))
    node = b"TREE" + bytes([1, 0]) + struct.pack("<HQQ", len(keys), UNDEF, UNDEF)
    for key, address in keys:
        node += key + struct.pack("<Q", address)
    node += struct.pack("<IIQQ", 0, 0, count, 0)
    btree = w.add(node)
    dataspace = struct.pack("<BBBB4xQ", 1, 1, 0, 0, count)
    layout = struct.pack("<BBBQII", 3, 2, 2, btree, chunk, element)
    deflate = struct.pack("<HHHH", 1, 8, 1, 1) + b"deflate\0" + struct.pack("<II", 4, 0)
    shuffle = struct.pack("<HHHH", 2, 8, 1, 1) + b"shuffle\0" + struct.pack("<II", element, 0)
    fletcher = struct.pack("<HHHH", 3, 16, 1, 0) + b"fletcher32\0".ljust(16, b"\0")
    pipe = {"deflate": [deflate], "shuffle+deflate": [shuffle, deflate], "fletcher": [deflate, fletcher]}[filters]
    pipeline = struct.pack("<BB6x", 1, len(pipe)) + b"".join(pipe)
    return object_header(w, [(H.MSG_DATASPACE, dataspace), (H.MSG_DATATYPE, dtype),
                             (H.MSG_LAYOUT, layout), (H.MSG_FILTER, pipeline)], split=2)


def string_dataset(w: Writer, text: str) -> int:
    data_address = w.add(w.vlen(text))
    dataspace = bytes([1, 0, 0, 0, 0, 0, 0, 0])
    layout = struct.pack("<BBQQ", 3, 1, data_address, 16)
    return object_header(w, [(H.MSG_DATASPACE, dataspace), (H.MSG_DATATYPE, VLEN_STR), (H.MSG_LAYOUT, layout)])


def make_section(values: list[float], indptr: list[int], n_var: int, title: str, *, sb_version: int = 0,
                 filters: str = "deflate", chunk: int = 7, mutate: str = "", indptr_dtype: str = "i64") -> bytes:
    enc = "dense_matrix" if mutate == "encoding" else "csr_matrix"
    w = Writer(sb_version, [enc, "0.1.0", "normal", "7.1.0", title])
    vals = array("f", values).tobytes()
    if mutate == "big_endian":
        a = array("f", values)
        a.byteswap()
        vals = a.tobytes()
    data_hdr = chunked_1d(w, vals, 4, F32BE if mutate == "big_endian" else F32LE, chunk, filters, mutate)
    if indptr_dtype == "i64":
        indptr_hdr = chunked_1d(w, array("q", indptr).tobytes(), 8, I64LE, 3, "deflate")
    else:
        indptr_hdr = chunked_1d(w, array("i", indptr).tobytes(), 4, I32LE, 3, "deflate")
    indices_hdr = chunked_1d(w, array("i", [i % n_var for i in range(len(values))]).tobytes(), 4, I32LE, 5, "deflate")
    xb, xh = group(w, [("data", data_hdr), ("indices", indices_hdr), ("indptr", indptr_hdr)])
    x_attrs = [vlen_attr(w, "encoding-type", enc), vlen_attr(w, "encoding-version", "0.1.0"),
               attribute("shape", I64LE, (2,), struct.pack("<qq", len(indptr) - 1, n_var))]
    x_hdr = object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", xb, xh))]
                          + [(H.MSG_ATTRIBUTE, a) for a in x_attrs], split=2)
    uns_entries = [("X_approximate_distribution", string_dataset(w, "normal")),
                   ("schema_version", string_dataset(w, "7.1.0")), ("title", string_dataset(w, title))]
    ub, uh = group(w, uns_entries)
    uns_hdr = object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", ub, uh))])
    eb, eh = group(w, [("dummy", uns_hdr)])
    obs_hdr = object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", eb, eh))])
    root_btree, root_heap = group(w, [("X", x_hdr), ("obs", obs_hdr), ("uns", uns_hdr)], two_level=True)
    root_hdr = object_header(w, [(H.MSG_SYMBOL_TABLE, struct.pack("<QQ", root_btree, root_heap))])
    w.buf += b"\0" * (-len(w.buf) % 8)
    eof = len(w.buf)
    head = H.HDF5_SIGNATURE + bytes([sb_version, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
    if sb_version == 1:
        head += struct.pack("<HH", 32, 0)
    head += struct.pack("<QQQQ", 0, UNDEF, eof, UNDEF)
    head += struct.pack("<QQII", 0, root_hdr, 1, 0) + struct.pack("<QQ", root_btree, root_heap)
    assert len(head) == w.sb_size, len(head)
    w.buf[0:w.sb_size] = head
    return bytes(w.buf)


def synthetic_section(spots: int = 6) -> tuple[list[float], list[int]]:
    values, indptr = [], [0]
    for s in range(spots):
        if s == 2:  # an empty (out-of-tissue) spot
            indptr.append(len(values))
            continue
        sf = 0.37 + 0.11 * s
        counts = [1 + ((s * 7 + g * 3) % 5) for g in range(9 + s)]
        counts[0] = 1
        values += [float(array("f", [math.log1p(c * sf)])[0]) for c in counts]
        indptr.append(len(values))
    return values, indptr


def expect_failure(label: str, fn) -> None:
    try:
        fn()
    except (H.H5Error, SystemExit) as exc:
        print(f"selftest reject_ok case={label} reason={str(exc)[:90]!r}")
        return
    raise SystemExit(f"selftest FAILED: corrupted case {label!r} was accepted")


def main() -> int:
    K.SPOTS = 6
    K.MIN_DISTINCT = 10
    values, indptr = synthetic_section()
    title = "SYN_P0 (X1)-Spatial multi-omic map of human myocardial infarction"
    src = {"section": "SYN", "title": title, "cell_count": "6"}
    expect_vals = array("f", values).tobytes()
    for sbv in (0, 1):
        for filters in ("deflate", "shuffle+deflate"):
            for ipd in ("i64", "i32"):
                payload = make_section(values, indptr, 40, title, sb_version=sbv, filters=filters, indptr_dtype=ipd)
                sec = K.decode_section(payload, len(payload), src)
                if sec["data_bytes"] != expect_vals or list(sec["indptr"]) != indptr:
                    raise SystemExit(f"selftest FAILED: decode mismatch sb={sbv} filters={filters} indptr={ipd}")
                nonempty, failing, worst = K.ladder_check(array("f", values), array("q", indptr))
                if nonempty != 5 or failing:
                    raise SystemExit(f"selftest FAILED: ladder check {nonempty} {failing} {worst}")
                print(f"selftest decode_ok superblock=v{sbv} filters={filters} indptr={ipd} values={len(values)}")
    # BlockStore fetch loop with tiny blocks: fetch only what the parser asks for.
    payload = make_section(values, indptr, 40, title, filters="shuffle+deflate")
    tmp = Path(tempfile.mkdtemp(prefix="kuppe_selftest_"))
    try:
        store_size = 64
        rounds = 0
        while True:
            store = H.BlockStore(tmp, len(payload), store_size)
            try:
                h5 = H.H5File(store, len(payload))
                layout = K.section_layout(h5)
                missing = sorted(i for i in K.payload_blocks(store, layout) if not store.block_path(i).is_file())
            except H.MissingBlock as exc:
                missing = [exc.index]
            if not missing:
                break
            for i in missing:
                a, b = store.block_span(i)
                store.block_path(i).write_bytes(payload[a:b])
            rounds += 1
            if rounds > 500:
                raise SystemExit("selftest FAILED: block loop did not converge")
        store = H.BlockStore(tmp, len(payload), store_size)
        sec = K.decode_section(store, len(payload), src)
        fetched = len(list(tmp.glob("blk_*.bin")))
        total = -(-len(payload) // store_size)
        if sec["data_bytes"] != expect_vals or fetched >= total:
            raise SystemExit(f"selftest FAILED: block decode mismatch or fetched every block ({fetched}/{total})")
        print(f"selftest blockstore_ok rounds={rounds} fetched_blocks={fetched}/{total}")
    finally:
        shutil.rmtree(tmp)
    for case in ("missing_chunk", "filter_mask", "truncated_deflate", "big_endian", "encoding"):
        bad = make_section(values, indptr, 40, title, mutate=case)
        expect_failure(case, lambda bad=bad: K.decode_section(bad, len(bad), src))
    bad = make_section(values, indptr, 40, title, filters="fletcher")
    expect_failure("fletcher32", lambda: K.decode_section(bad, len(bad), src))
    counts = [float(1 + i % 4) for i in range(len(values))]
    bad = make_section(counts, indptr, 40, title)
    expect_failure("integral_counts", lambda: K.decode_section(bad, len(bad), src))
    good = make_section(values, indptr, 40, title)
    expect_failure("bad_eof", lambda: K.decode_section(good + bytes(8), len(good) + 8, src))
    expect_failure("bad_signature", lambda: K.decode_section(b"\0" + good[1:], len(good), src))
    expect_failure("wrong_title", lambda: K.decode_section(good, len(good), {**src, "title": "other"}))
    broken = array("f", values)
    broken[4] = float(array("f", [broken[4] * 1.05])[0])
    n, failing, _ = K.ladder_check(broken, array("q", indptr))
    if failing != 1:
        raise SystemExit("selftest FAILED: ladder check missed a perturbed value")
    print("selftest reject_ok case=ladder_perturbation")
    print("selftest ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
