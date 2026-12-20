#!/usr/bin/env python3
"""Synthetic self-test for edx_h5.py, edx_common.py, verify.gather_check and check_zip.py.

A minimal pure-Python HDF5 writer emits files with the structural vocabulary
of the NIST mds2-3631 .hspy files: superblock v0, nested symbol-table groups
(``Experiments/EDS Spectrum Image/data``, names with spaces), version-1
object headers, a rank-3 uint16 dataset, chunked layout v3 with a version-1
chunk B-tree, shuffle + deflate filters, and padded edge chunks whose padding
is filled with non-zero garbage (so cropping errors cannot hide).  Variants:
edge chunks in every dimension, multi-level chunk B-trees, continuation
messages.  Each decode must equal the C-order bytes of the generated array,
the per-chunk kept sum must equal the assembled sum and the padding sum must
equal the injected garbage.  Unsupported or wrong inputs (float datatype,
big-endian, missing chunk, wrong path, fletcher32, counts > 255, flipped
sample byte, wrong tilt label, wrong zip size/hash/members) must be rejected.

Run: python3 selftest.py
"""
from __future__ import annotations

import hashlib
import io
import os
import random
import struct
import sys
import tempfile
import zipfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_zip  # noqa: E402
import edx_common as C  # noqa: E402
import edx_h5  # noqa: E402
import verify  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF


def pad8(data: bytes) -> bytes:
    return data + b"\x00" * (-len(data) % 8)


class Writer:
    def __init__(self) -> None:
        self.buf = bytearray(96)

    def alloc(self, data: bytes) -> int:
        while len(self.buf) % 8:
            self.buf.append(0)
        address = len(self.buf)
        self.buf += data
        return address


def message(mtype: int, body: bytes, flags: int = 0) -> bytes:
    body = pad8(body)
    return struct.pack("<HHB3x", mtype, len(body), flags) + body


def object_header(messages: list[bytes], nmsgs: int) -> bytes:
    block = b"".join(messages)
    return struct.pack("<BBHII", 1, 0, nmsgs, 1, len(block)) + b"\x00" * 4 + block


def dataspace(shape) -> bytes:
    return struct.pack("<BBBB4x", 1, len(shape), 1, 0) + struct.pack(f"<{len(shape)}Q", *shape) * 2


def datatype_u16(big_endian: bool = False, floating: bool = False) -> bytes:
    if floating:
        return struct.pack("<BBBBI", 0x11, 0x20, 15, 0, 2) + struct.pack("<HHBBBBI", 0, 16, 10, 5, 0, 10, 15)
    return struct.pack("<BBBBI", 0x10, 0x01 if big_endian else 0x00, 0, 0, 2) + struct.pack("<HH", 0, 16)


def filter_pipeline(filters) -> bytes:
    body = struct.pack("<BB6x", 1, len(filters))
    for filter_id, name, values in filters:
        name_bytes = pad8(name.encode() + b"\x00")
        body += struct.pack("<HHHH", filter_id, len(name_bytes), 1, len(values)) + name_bytes
        body += struct.pack(f"<{len(values)}I", *values)
        if len(values) % 2:
            body += b"\x00" * 4
    return body


def chunk_btree(w: Writer, entries, ndims: int, fanout: int) -> int:
    key_size = 8 + 8 * ndims

    def key(stored, mask, offsets) -> bytes:
        return struct.pack("<II", stored, mask) + struct.pack(f"<{ndims}Q", *offsets)

    final_key = key(0, 0, tuple([1 << 40] * (ndims - 1) + [0]))
    level = 0
    items = [(key(s, m, o), a) for s, m, o, a in entries]
    while True:
        nodes = []
        for i in range(0, len(items), fanout):
            group = items[i : i + fanout]
            body = b"TREE" + struct.pack("<BBH", 1, level, len(group)) + struct.pack("<QQ", UNDEF, UNDEF)
            for k, child in group:
                body += k + struct.pack("<Q", child)
            body += final_key
            assert len(body) == 24 + len(group) * (key_size + 8) + key_size
            nodes.append((group[0][0], w.alloc(body)))
        if len(nodes) == 1:
            return nodes[0][1]
        items = nodes
        level += 1


def shuffle(data: bytes, es: int) -> bytes:
    count = len(data) // es
    out = bytearray(len(data))
    for b in range(es):
        out[b * count : (b + 1) * count] = data[b : count * es : es]
    return bytes(out)


def make_group(w: Writer, links: dict[str, int], extra_msgs: list[bytes] | None = None) -> tuple[int, int, int]:
    """Write a symbol-table group; return (object header, btree, heap) addresses."""
    heap_data = b"\x00" * 8
    offsets = {}
    for name in links:
        offsets[name] = len(heap_data)
        heap_data += pad8(name.encode() + b"\x00")
    heap_data_addr = w.alloc(heap_data)
    heap_addr = w.alloc(b"HEAP" + b"\x00" * 4 + struct.pack("<QQQ", len(heap_data), UNDEF, heap_data_addr))
    names = sorted(links)
    snod = b"SNOD" + struct.pack("<BBH", 1, 0, len(names))
    for name in names:
        snod += struct.pack("<QQII16x", offsets[name], links[name], 0, 0)
    snod_addr = w.alloc(snod)
    gtree = b"TREE" + struct.pack("<BBH", 0, 0, 1) + struct.pack("<QQ", UNDEF, UNDEF)
    gtree += struct.pack("<QQQ", 0, snod_addr, offsets[names[-1]])
    gtree_addr = w.alloc(gtree)
    msgs = [message(0x11, struct.pack("<QQ", gtree_addr, heap_addr))] + (extra_msgs or [])
    oh = w.alloc(object_header(msgs, len(msgs)))
    return oh, gtree_addr, heap_addr


def make_file(words, shape, chunk, *, filters="shuffle+deflate", fanout=64, continuation=False,
              drop_chunk=False, big_endian=False, floating=False, extra_filter=None,
              group_name="EDS Spectrum Image", tilt_label: bytes | None = None,
              garbage_rng: random.Random | None = None) -> tuple[bytes, int]:
    """Return (file bytes, sum of the garbage written into edge-chunk padding)."""
    es = 2
    d0, d1, d2 = shape
    w = Writer()
    filt = []
    if "shuffle" in filters:
        filt.append((2, "shuffle", (es,)))
    if "deflate" in filters:
        filt.append((1, "deflate", (4,)))
    if extra_filter is not None:
        filt.append((extra_filter, "other", ()))
    entries = []
    garbage = 0
    for a in range(0, d0, chunk[0]):
        for b in range(0, d1, chunk[1]):
            for c in range(0, d2, chunk[2]):
                if drop_chunk and (a, b, c) == (0, 0, 0):
                    continue
                block = []
                for i in range(chunk[0]):
                    for j in range(chunk[1]):
                        for k in range(chunk[2]):
                            if a + i < d0 and b + j < d1 and c + k < d2:
                                block.append(words[((a + i) * d1 + b + j) * d2 + c + k])
                            else:
                                g = garbage_rng.randrange(1, 300) if garbage_rng else 0
                                garbage += g
                                block.append(g)
                data = struct.pack(f"<{len(block)}H", *block)
                for fid, _n, _v in filt:
                    if fid == 2:
                        data = shuffle(data, es)
                    elif fid == 1:
                        data = zlib.compress(data, 4)
                entries.append((len(data), 0, (a, b, c, 0), w.alloc(data)))
    btree = chunk_btree(w, entries, 4, fanout)
    layout = struct.pack("<BBBQ", 3, 2, 4, btree) + struct.pack("<4I", *chunk, es)
    main = [message(1, dataspace(shape)), message(3, datatype_u16(big_endian, floating), 1),
            message(5, struct.pack("<BBBBI", 2, 2, 2, 1, 0), 1)]
    if filt:
        main.append(message(0x0B, filter_pipeline(filt), 1))
    tail = [message(8, layout), message(0x12, struct.pack("<B3xI", 1, 1730836334))]
    if continuation:
        block = b"".join(tail)
        addr = w.alloc(block)
        msgs = main + [message(0x10, struct.pack("<QQ", addr, len(block)))]
        nmsgs = len(msgs) + len(tail)
    else:
        msgs = main + tail
        nmsgs = len(msgs)
    ds_addr = w.alloc(object_header(msgs, nmsgs))
    if tilt_label is not None:
        w.alloc(b"original_filename\x00" + tilt_label + b"\x00")
    sig_oh, _, _ = make_group(w, {"data": ds_addr, "metadata": make_group(w, {"x": ds_addr})[0]})
    exp_oh, _, _ = make_group(w, {group_name: sig_oh})
    root_oh, root_bt, root_heap = make_group(w, {"Experiments": exp_oh})
    while len(w.buf) % 8:
        w.buf.append(0)
    sb = b"\x89HDF\r\n\x1a\n" + struct.pack("<8B", 0, 0, 0, 0, 0, 8, 8, 0)
    sb += struct.pack("<HHI", 4, 16, 0) + struct.pack("<4Q", 0, UNDEF, len(w.buf), UNDEF)
    sb += struct.pack("<QQII", 0, root_oh, 1, 0) + struct.pack("<QQ", root_bt, root_heap)
    assert len(sb) == 96
    w.buf[0:96] = sb
    return bytes(w.buf), garbage


def sparse_counts(rng: random.Random, n: int, top: int = 90) -> list[int]:
    out = []
    for _ in range(n):
        r = rng.random()
        out.append(0 if r < 0.9 else (1 + int(rng.expovariate(0.15)) % top))
    return out


def expect_ok(label, words, shape, chunk, **kw) -> None:
    rng = random.Random(label)
    data, garbage = make_file(words, shape, chunk, garbage_rng=rng, **kw)
    dec = edx_h5.decode_path(data, C.H5_PATH)
    want = struct.pack(f"<{len(words)}H", *words)
    assert dec.dataset.shape == shape and dec.dataset.element_size == 2 and not dec.dataset.signed, label
    assert dec.raw == want, f"{label}: decoded bytes differ"
    assert dec.kept_sum == sum(words), f"{label}: kept sum {dec.kept_sum} != {sum(words)}"
    assert dec.pad_sum == garbage, f"{label}: pad sum {dec.pad_sum} != garbage {garbage}"
    n_chunks = 1
    for d, c in zip(shape, chunk):
        n_chunks *= -(-d // c)
    pad = n_chunks * chunk[0] * chunk[1] * chunk[2] - len(words)
    assert dec.pad_elements == pad, (label, dec.pad_elements, pad)
    print(f"ok   {label}: shape={shape} chunk={chunk} chunks={dec.chunk_count} pad={pad} garbage_sum={garbage}")


def expect_fail(label, words, shape, chunk, needle, path=C.H5_PATH, **kw) -> None:
    data, _ = make_file(words, shape, chunk, **kw)
    try:
        edx_h5.decode_path(data, path)
    except edx_h5.H5Error as exc:
        assert needle in str(exc), f"{label}: unexpected error {exc}"
        print(f"ok   {label}: rejected ({exc})")
        return
    raise AssertionError(f"{label}: malformed file was accepted")


def expect_exit(label, fn, needle) -> None:
    try:
        fn()
    except SystemExit as exc:
        assert needle in str(exc), f"{label}: unexpected exit {exc}"
        print(f"ok   {label}: rejected ({exc})")
        return
    raise AssertionError(f"{label}: accepted")


def main() -> int:
    rng = random.Random(20261220)
    shape = (17, 13, 40)
    words = sparse_counts(rng, shape[0] * shape[1] * shape[2])
    # --- reader
    expect_ok("hspy-like layout, padded edge chunks (full energy axis per chunk)", words, shape, (5, 4, 40))
    expect_ok("edge chunks in every dim", words, shape, (5, 4, 15))
    expect_ok("multi-level chunk btree", words, shape, (3, 3, 40), fanout=3)
    expect_ok("continuation message", words, shape, (5, 4, 40), continuation=True)
    expect_ok("deflate only", words, shape, (5, 4, 40), filters="deflate")
    expect_ok("single chunk bigger than dataset", words, shape, (20, 20, 40))
    expect_fail("float datatype rejected", words, shape, (5, 4, 40), "not fixed-point", floating=True)
    expect_fail("big-endian rejected", words, shape, (5, 4, 40), "big-endian", big_endian=True)
    expect_fail("missing chunk rejected", words, shape, (5, 4, 40), "chunk grid mismatch", drop_chunk=True)
    expect_fail("wrong group rejected", words, shape, (5, 4, 40), "not found", group_name="EELS Spectrum Image")
    expect_fail("fletcher32 rejected", words, shape, (5, 4, 40), "unsupported HDF5 filter id 3", extra_filter=3)

    # --- narrowing
    raw = struct.pack(f"<{len(words)}H", *words)
    assert C.narrow_u16_le(raw, "t") == bytes(words)
    try:
        C.narrow_u16_le(struct.pack("<4H", 1, 2, 256, 3), "t")
        raise AssertionError("count 256 accepted")
    except C.CubeError as exc:
        print(f"ok   count > 255 rejected ({exc})")

    # --- verify.gather_check (independent low-lane gather path)
    data, _ = make_file(words, shape, (5, 4, 40), garbage_rng=random.Random(1))
    sample = bytes(words)
    nch, cmp_ = verify.gather_check(data, sample, "synthetic", shape=shape)
    assert cmp_ == len(words)
    print(f"ok   gather_check matches: chunks={nch} compared={cmp_}")
    bad = bytearray(sample)
    bad[len(bad) // 2] ^= 0x01
    expect_exit("gather_check flipped byte", lambda: verify.gather_check(data, bytes(bad), "s", shape=shape),
                "differs from source")
    big = list(words)
    big[7] = 300
    data_big, _ = make_file(big, shape, (5, 4, 40))
    expect_exit("gather_check high byte", lambda: verify.gather_check(data_big, bytes(w & 0xFF for w in big), "s",
                                                                       shape=shape), "non-zero high byte")

    # --- tilt label
    for k in (0, 20, 90, 180):
        lab = f"{C.tilt_deg(k)}Tilt.spd".encode()
        f, _ = make_file(words, shape, (5, 4, 40), tilt_label=lab)
        assert C.check_tilt_label(f + b"\x00" + lab.replace(b".spd", b"_Img.bmp"), k)
    # upstream +10 deg member uses the alternate 'Tilt10.spd' form
    f, _ = make_file(words, shape, (5, 4, 40), tilt_label=b"Tilt10.spd")
    assert C.check_tilt_label(f + b"\x00Tilt10_Img.bmp", 100) == "Tilt10.spd"
    for k in (80, 110):
        try:
            C.check_tilt_label(f, k)
            raise AssertionError("wrong alternate-form tilt label accepted")
        except C.CubeError:
            pass
    f, _ = make_file(words, shape, (5, 4, 40), tilt_label=b"-70Tilt.spd")
    for k in (0, 40):
        try:
            C.check_tilt_label(f, k)
            raise AssertionError("wrong tilt label accepted")
        except C.CubeError:
            pass
    try:
        C.check_tilt_label(f + b"\x00-90Tilt.spd", 20)
        raise AssertionError("two tilt labels accepted")
    except C.CubeError:
        pass
    print("ok   tilt labels: matching accepted, wrong/ambiguous rejected")

    # --- check_zip
    with tempfile.TemporaryDirectory(prefix="edx_selftest_") as tmp:
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for k in C.ALL_TILT_INDICES:
                f, _ = make_file(words, shape, (5, 4, 40), tilt_label=f"{C.tilt_deg(k)}Tilt.spd".encode())
                zf.writestr(C.member_name(k), f)
        blob = bio.getvalue()
        zp = os.path.join(tmp, "good.zip")
        Path(zp).write_bytes(blob)
        sha = hashlib.sha256(blob).hexdigest()
        assert check_zip.check(zp, len(blob), sha) is None
        assert "size" in check_zip.check(zp, len(blob) + 1, sha)
        assert "sha256" in check_zip.check(zp, len(blob), "0" * 64)
        assert "size" in check_zip.check(zp, C.ZIP_SIZE, C.ZIP_SHA256)
        trunc = os.path.join(tmp, "trunc.zip")
        Path(trunc).write_bytes(blob[:-100])
        assert "size" in check_zip.check(trunc, len(blob), sha)
        # wrong member set
        bio2 = io.BytesIO()
        with zipfile.ZipFile(bio2, "w") as zf:
            zf.writestr("EDX_SI_0.hdf5", b"\x89HDF\r\n\x1a\n")
        blob2 = bio2.getvalue()
        z2 = os.path.join(tmp, "few.zip")
        Path(z2).write_bytes(blob2)
        assert "member list" in check_zip.check(z2, len(blob2), hashlib.sha256(blob2).hexdigest())
        # swapped tilt label
        bio3 = io.BytesIO()
        with zipfile.ZipFile(bio3, "w") as zf:
            for k in C.ALL_TILT_INDICES:
                lab = f"{C.tilt_deg(180 - k if k == 20 else k)}Tilt.spd".encode()
                f, _ = make_file(words[:], shape, (5, 4, 40), tilt_label=lab)
                zf.writestr(C.member_name(k), f)
        blob3 = bio3.getvalue()
        z3 = os.path.join(tmp, "swap.zip")
        Path(z3).write_bytes(blob3)
        assert "tilt labels" in check_zip.check(z3, len(blob3), hashlib.sha256(blob3).hexdigest())
    print("ok   check_zip: valid accepted; wrong size/sha/truncation/member list/tilt label rejected")
    print("selftest passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
