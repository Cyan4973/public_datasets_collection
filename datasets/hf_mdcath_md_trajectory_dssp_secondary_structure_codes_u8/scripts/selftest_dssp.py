#!/usr/bin/env python3
"""Self-test for the dssp-specific decode path (no network, no files).

Builds a synthetic byte image laid out like an mdCATH file region: a shared
"carry-over" global heap collection before the reference extent, a 2-D
(frames, residues) vlen-string dssp dataset header, the 16-byte reference
extent, and a run of collections after it (one larger than the 64 KiB first
guess).  It checks:

* H5Reader.dataset() on the dssp header (dataspace, pinned vlen datatype,
  contiguous extent)
* ref_collections / parse_gcol / decode_refs reproduce the planted codes
  byte for byte, frame-major
* the planner helpers (subtract, is_covered, local_view coalescing of
  adjacent pieces) behave as download.sh relies on
* fatal rejection of: vlen length 2, a non-DSSP byte, a missing heap object,
  a bad GCOL signature, and a collection that is not available locally
"""
from __future__ import annotations

import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import mdcath_dssp as m  # noqa: E402
from h5range import H5Reader, SparseFile, lookup3  # noqa: E402

FAILURES: list[str] = []


def check(cond: bool, label: str) -> None:
    print(("ok   " if cond else "FAIL ") + label)
    if not cond:
        FAILURES.append(label)


def expect_fatal(fn, label: str) -> None:
    try:
        fn()
    except SystemExit as exc:
        check(exc.code not in (0, None), f"{label} (fatal)")
        return
    check(False, f"{label} (accepted, expected fatal)")


def q(v: int) -> bytes:
    return struct.pack("<Q", v)


def with_checksum(body: bytes) -> bytes:
    return body + struct.pack("<I", lookup3(body))


def msg(mtype: int, payload: bytes, flags: int = 0) -> bytes:
    return struct.pack("<BHB", mtype, len(payload), flags) + payload


def ohdr(messages: bytes) -> bytes:
    return with_checksum(b"OHDR" + bytes([2, 0x02]) + struct.pack("<I", len(messages)) + messages)


def gcol(objects: list[tuple[int, bytes]], size: int) -> bytes:
    body = b"GCOL" + bytes([1, 0, 0, 0]) + q(size)
    for index, data in objects:
        body += struct.pack("<HHIQ", index, 1, 0, len(data)) + data + b"\x00" * ((-len(data)) % 8)
    free = size - len(body)
    if free < 16:
        raise SystemExit("synthetic collection overflow")
    body += struct.pack("<HHIQ", 0, 0, 0, free) + b"\x00" * (free - 16)
    return body


FRAMES, RESIDUES = 7, 13
ALPHA = b" HGIPEBTS"
CODES = bytes(ALPHA[(f * 3 + r * 5 + (r * f) % 4) % len(ALPHA)] for f in range(FRAMES) for r in range(RESIDUES))


def image(bad: str = "") -> tuple[bytes, dict]:
    """Synthetic file region; returns (bytes, addresses)."""
    n = FRAMES * RESIDUES
    lay = {}
    lay["carry"] = 4096
    lay["header"] = lay["carry"] + 4096 + 64
    header_len = 600
    lay["refs"] = lay["header"] + header_len
    lay["run0"] = lay["refs"] + n * 16
    # Object placement: first 10 codes in the carry-over collection (indices
    # 7..16, as if earlier objects were used by a previous dataset), the next
    # 40 in run0 (a 4096-byte collection), the rest in run1 (larger than the
    # 64 KiB first guess, padded with a free-space object).
    lay["run1"] = lay["run0"] + 4096
    run1_size = 70000 - (70000 % 8)
    lay["eof"] = lay["run1"] + run1_size + 100
    carry_objs, run0_objs, run1_objs, refs = [], [], [], b""
    for i, code in enumerate(CODES):
        data = bytes([code])
        if bad == "len2" and i == 20:
            data = b"HH"
        if bad == "byte" and i == 60:
            data = b"X"
        if i < 10:
            idx = 7 + i
            carry_objs.append((idx, data))
            addr = lay["carry"]
        elif i < 50:
            idx = i - 9
            run0_objs.append((idx, data))
            addr = lay["run0"]
        else:
            idx = i - 49
            run1_objs.append((idx, data))
            addr = lay["run1"]
        if bad == "missing" and i == 70:
            idx = 999
        refs += struct.pack("<IQI", len(data), addr, idx)
    carry_objs = [(1, b"leftover1"), (2, b"x")] + carry_objs
    raw = bytearray(lay["eof"])
    raw[lay["carry"]:lay["carry"] + 4096] = gcol(carry_objs, 4096)
    raw[lay["run0"]:lay["run0"] + 4096] = gcol(run0_objs, 4096)
    raw[lay["run1"]:lay["run1"] + run1_size] = gcol(run1_objs, run1_size)
    if bad == "sig":
        raw[lay["run0"]:lay["run0"] + 4] = b"GCOX"
    raw[lay["refs"]:lay["refs"] + len(refs)] = refs
    space = bytes([2, 2, 0, 1]) + q(FRAMES) + q(RESIDUES)
    hdr = ohdr(msg(0x01, space) + msg(0x03, m.DSSP_DATATYPE, flags=1)
               + msg(0x08, bytes([4, 1]) + q(lay["refs"]) + q(len(refs))))
    if len(hdr) > header_len:
        raise SystemExit("synthetic header overflow")
    raw[lay["header"]:lay["header"] + len(hdr)] = hdr
    lay["run1_size"] = run1_size
    return bytes(raw), lay


def main() -> None:
    raw, lay = image()
    n = FRAMES * RESIDUES
    full = SparseFile(len(raw), {0: raw})
    ds = H5Reader.dataset(type("R", (), {"messages": H5Reader.messages, "read": lambda self, a, k: full.read(a, k),
                                         "_signature": H5Reader._signature, "_checksum": H5Reader._checksum,
                                         "single": staticmethod(H5Reader.single), "checked_blocks": 0})(),
                          lay["header"])
    check(ds["shape"] == (FRAMES, RESIDUES), "dssp dataspace (frames, residues)")
    check(ds["datatype"] == m.DSSP_DATATYPE, "pinned vlen ASCII string datatype")
    check((ds["layout_class"], ds["address"], ds["storage_size"]) == (1, lay["refs"], n * 16), "contiguous extent")

    refs = raw[lay["refs"]:lay["refs"] + n * 16]
    check(m.ref_collections(refs, "syn") == {lay["carry"], lay["run0"], lay["run1"]}, "collection addresses from refs")
    check(sorted(m.parse_gcol(full, lay["carry"])) == list(range(1, 3)) + list(range(7, 17)), "carry-over collection objects")
    out = m.decode_refs(full, refs, {}, "syn")
    check(out == CODES, "decoded codes equal planted codes (frame-major)")
    check(m.code_stats(out, RESIDUES)["distinct_symbols"] == len(set(CODES)), "code_stats distinct symbols")

    # Planner helpers.
    check(m.subtract([(0, 100)], [(10, 20), (50, 60)]) == [(0, 10), (20, 50), (60, 100)], "subtract splits ranges")
    check(m.subtract([(0, 10), (5, 30)], [(0, 30)]) == [], "subtract fully covered")
    check(m.is_covered([(0, 16), (20, 40)], 20, 36) and not m.is_covered([(0, 16), (20, 40)], 10, 26), "is_covered")

    # Piece store round trip mimicking download.sh: the carry-over collection,
    # header and refs, run0 and the first 64 KiB guess of run1 as separate
    # adjacent pieces; then the remainder of run1.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        src = m.Source("9syn000", "data/x.h5", len(raw), "0" * 64, "", 0, RESIDUES, 1, 1, 1, n, 0, 0)

        def put(start: int, end: int, kind: str) -> None:
            path = m.piece_path(root, src.domain_id, start, end - 1, kind)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(raw[start:end])

        put(lay["carry"], lay["carry"] + 4096, "gcol")
        put(lay["refs"], lay["refs"] + n * 16, "refs")
        put(lay["run0"], lay["run1"], "gcol")
        put(lay["run1"], lay["run1"] + 65536, "gcol")
        traj = m.Traj(src.domain_id, "450", "0", FRAMES, RESIDUES, lay["refs"], n * 16)
        jobs, stats = m.plan_domain(root, src, [traj], [])
        want = (lay["run1"] + 65536, lay["run1"] + lay["run1_size"] - 1)
        check([(j[0], j[1], j[2]) for j in jobs] == [("gcol", *want)],
              f"planner asks for the remainder of the oversized collection {want} ({stats})")
        view = m.local_view(src, m.list_pieces(root, src.domain_id))
        expect_fatal(lambda: m.decode_refs(view, refs, {}, "syn-partial"), "collection not fully local")
        put(want[0], want[1] + 1, "gcol")
        jobs, _ = m.plan_domain(root, src, [traj], [])
        check(jobs == [], "planner done once every collection is local")
        view = m.local_view(src, m.list_pieces(root, src.domain_id))
        check(len(view.starts) == 2, f"adjacent pieces coalesced into {len(view.starts)} segments")
        check(m.decode_refs(view, m.read_refs(root, traj), {}, "syn-pieces") == CODES, "decode from piece store")

        # Unseen collections are first requested as a 64 KiB guess clipped to
        # the bytes not held yet.
        for path in m.list_pieces(root, src.domain_id):
            if path[2] == "gcol":
                path[3].unlink()
        jobs, _ = m.plan_domain(root, src, [traj], [])
        check([(j[1], j[2]) for j in jobs] == [(lay["carry"], lay["refs"] - 1),
                                               (lay["run0"], lay["run1"] + 65536 - 1)],
              "first-guess 64 KiB ranges clipped at held refs, merged when overlapping")

    for bad, label in (("len2", "vlen length 2"), ("byte", "non-DSSP byte"),
                       ("missing", "missing heap object"), ("sig", "bad GCOL signature")):
        braw, blay = image(bad)
        bfull = SparseFile(len(braw), {0: braw})
        brefs = braw[blay["refs"]:blay["refs"] + n * 16]
        expect_fatal(lambda v=bfull, r=brefs: m.decode_refs(v, r, {}, bad), f"reject {label}")
    braw, blay = image("len2")
    expect_fatal(lambda: m.ref_collections(braw[blay["refs"]:blay["refs"] + n * 16], "len2"),
                 "ref_collections rejects vlen length 2 at download time")

    if FAILURES:
        print(f"selftest FAILED: {len(FAILURES)} check(s)")
        sys.exit(1)
    print("selftest_dssp=ok")


if __name__ == "__main__":
    main()
