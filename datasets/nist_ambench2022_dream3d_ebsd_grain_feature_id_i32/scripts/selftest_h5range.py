#!/usr/bin/env python3
"""Self-test for h5range.py on synthetic HDF5 bytes (no network, no files).

The synthetic file mirrors the mdCATH layout and exercises every path the
recipe relies on:

* superblock v3, root OHDR v2 with stored times and an OCHK continuation
* compact Link messages (root, replica group)
* dense links through a fractal heap with a root *direct* block and a depth-0
  v2 B-tree (domain group)
* dense links through a fractal heap with a root *indirect* block of two
  direct blocks and a depth-1 v2 B-tree (BTIN + 2 BTLF) (temperature group)
* dense attributes (type-8 v2 B-tree, 8-byte heap IDs) and compact int64
  scalar attributes
* a variable-length string attribute stored in a global heap (GCOL)
* Dataspace v2 with max dims, IEEE F32LE datatype, Fill Value message and a
  version-4 contiguous Data Layout message (plus a version-3 variant)

It also checks the Jenkins lookup3 reference vectors, strict sparse reads
(missing byte ranges are fatal), checksum corruption detection, and the
authoring-time fetch/coalesce path.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

from h5range import (  # noqa: E402
    F32LE_DATATYPE,
    UNDEF,
    H5Error,
    H5Reader,
    SparseFile,
    lookup3,
    merge_ranges,
)

FAILURES: list[str] = []


def check(cond: bool, label: str) -> None:
    print(("ok   " if cond else "FAIL ") + label)
    if not cond:
        FAILURES.append(label)


def expect_error(fn, needle: str, label: str) -> None:
    try:
        fn()
    except H5Error as exc:
        check(needle in str(exc), f"{label} ({exc})")
        return
    check(False, f"{label} (no H5Error raised)")


# ----------------------------------------------------------------- encoders
def q(v: int) -> bytes:
    return struct.pack("<Q", v)


def with_checksum(body: bytes) -> bytes:
    return body + struct.pack("<I", lookup3(body))


def msg(mtype: int, payload: bytes, flags: int = 0) -> bytes:
    return struct.pack("<BHB", mtype, len(payload), flags) + payload


def ohdr(messages: bytes, times: bool = False) -> bytes:
    flags = 0x02  # 4-byte chunk-0 size field
    head = b"OHDR" + bytes([2, flags | (0x20 if times else 0)])
    if times:
        head += struct.pack("<4I", 1, 2, 3, 4)
    head += struct.pack("<I", len(messages))
    return with_checksum(head + messages)


def ochk(messages: bytes) -> bytes:
    return with_checksum(b"OCHK" + messages)


def link_msg(name: str, addr: int) -> bytes:
    raw = name.encode()
    return bytes([1, 0, len(raw)]) + raw + q(addr)


def link_info(heap: int, btree: int) -> bytes:
    return bytes([0, 0]) + q(heap) + q(btree)


def attr_info(heap: int, btree: int) -> bytes:
    return bytes([0, 0]) + q(heap) + q(btree)


INT64_TYPE = bytes([0x10, 0x08, 0, 0]) + struct.pack("<I", 8) + struct.pack("<HH", 0, 64)
SCALAR_SPACE = bytes([2, 0, 0, 0])
VLEN_STR_TYPE = bytes([0x19, 0x01, 0, 0]) + struct.pack("<I", 16) + bytes([0x10, 0, 0, 0]) + struct.pack("<I", 1) + struct.pack("<HH", 0, 8)


def attribute(name: str, datatype: bytes, space: bytes, data: bytes) -> bytes:
    raw = name.encode() + b"\x00"
    return bytes([3, 0]) + struct.pack("<HHH", len(raw), len(datatype), len(space)) + bytes([0]) + raw + datatype + space + data


def int_attr(name: str, value: int) -> bytes:
    return attribute(name, INT64_TYPE, SCALAR_SPACE, struct.pack("<q", value))


def vlen_attr(name: str, length: int, gcol: int, index: int) -> bytes:
    return attribute(name, VLEN_STR_TYPE, SCALAR_SPACE, struct.pack("<IQI", length, gcol, index))


def dataspace(dims: tuple[int, ...], maxdims: bool = True) -> bytes:
    body = bytes([2, len(dims), 1 if maxdims else 0, 1]) + b"".join(q(d) for d in dims)
    if maxdims:
        body += b"".join(q(d) for d in dims)
    return body


def layout(version: int, addr: int, size: int) -> bytes:
    return bytes([version, 1]) + q(addr) + q(size)


def gcol(objects: list[tuple[int, bytes]], size: int = 4096) -> bytes:
    body = b"GCOL" + bytes([1, 0, 0, 0]) + q(size)
    for index, data in objects:
        body += struct.pack("<HHIQ", index, 1, 0, len(data)) + data + b"\x00" * ((-len(data)) % 8)
    free = size - len(body)
    body += struct.pack("<HHIQ", 0, 0, 0, free) + b"\x00" * (free - 16)
    return body


# Fractal heap geometry used by every synthetic heap.
HEAP_START_BLOCK = 256
HEAP_MAX_DIRECT = 65536
HEAP_MAX_BITS = 32          # off_size 4
HEAP_MAX_MANAGED = 4096     # len_size min(2, 2) = 2
OFF_SIZE = 4
LEN_SIZE = 2
DBLOCK_HEADER = 4 + 1 + 8 + OFF_SIZE + 4


def frhp(id_len: int, n_objects: int, root: int, rows: int, width: int = 2) -> bytes:
    fields = [0, UNDEF, 0, UNDEF, 0, 0, 0, n_objects, 0, 0, 0, 0]
    body = b"FRHP" + bytes([0]) + struct.pack("<HH", id_len, 0) + bytes([0x02])
    body += struct.pack("<I", HEAP_MAX_MANAGED) + b"".join(q(v) for v in fields)
    body += struct.pack("<H", width) + q(HEAP_START_BLOCK) + q(HEAP_MAX_DIRECT)
    body += struct.pack("<HH", HEAP_MAX_BITS, 0) + q(root) + struct.pack("<H", rows)
    return with_checksum(body)


def fhdb(heap_addr: int, block_offset: int, objects: list[bytes]) -> tuple[bytes, list[tuple[int, int]]]:
    """Checksummed direct block; returns (bytes, [(heap offset, length)])."""
    data = b""
    spans = []
    for obj in objects:
        spans.append((block_offset + DBLOCK_HEADER + len(data), len(obj)))
        data += obj
    if DBLOCK_HEADER + len(data) > HEAP_START_BLOCK:
        raise SystemExit("synthetic direct block overflow")
    block = bytearray(b"FHDB" + bytes([0]) + q(heap_addr) + struct.pack("<I", block_offset) + b"\x00" * 4 + data)
    block += b"\x00" * (HEAP_START_BLOCK - len(block))
    chk = lookup3(bytes(block))
    block[13 + OFF_SIZE:17 + OFF_SIZE] = struct.pack("<I", chk)
    return bytes(block), spans


def fhib(heap_addr: int, children: list[int]) -> bytes:
    body = b"FHIB" + bytes([0]) + q(heap_addr) + struct.pack("<I", 0) + b"".join(q(c) for c in children)
    return with_checksum(body)


def heap_id(offset: int, length: int, id_len: int) -> bytes:
    raw = bytes([0]) + struct.pack("<I", offset) + struct.pack("<H", length)
    return raw + b"\x00" * (id_len - len(raw))


BT_NODE = 512


def bthd(btype: int, record_size: int, depth: int, root: int, root_records: int, total: int) -> bytes:
    body = b"BTHD" + bytes([0, btype]) + struct.pack("<IHH", BT_NODE, record_size, depth)
    body += bytes([100, 40]) + q(root) + struct.pack("<H", root_records) + q(total)
    return with_checksum(body)


def btlf(btype: int, records: list[bytes]) -> bytes:
    return with_checksum(b"BTLF" + bytes([0, btype]) + b"".join(records))


def btin(btype: int, records: list[bytes], children: list[tuple[int, int]]) -> bytes:
    # depth-1 internal node: child pointer = address + 1-byte record count
    body = b"BTIN" + bytes([0, btype]) + b"".join(records)
    for addr, count in children:
        body += q(addr) + bytes([count])
    return with_checksum(body)


# ------------------------------------------------------------ file assembly
DOMAIN = "9xyzA00"
FRAMES, ATOMS = 4, 5
FORCES = [((i * 7919) % 2003 - 1001) / 37.0 for i in range(FRAMES * ATOMS * 3)]
FORCES_BYTES = struct.pack(f"<{len(FORCES)}f", *FORCES)
UNIT = b"kcal/mol/Angstrom"
DOMAIN_LINKS = ["320", "348", "chain", "element", "pdb", "psf", "resid", "resname", "z", "379"]
TEMP_LINKS = ["0", "1", "2", "3", "4"]
TEMP_ATTRS = ["alpha", "beta"]


def build(addr: dict[str, int], layout_version: int = 4) -> dict[str, bytes]:
    a = lambda name: addr.get(name, 0)  # noqa: E731
    blocks: dict[str, bytes] = {}
    blocks["superblock"] = with_checksum(
        b"\x89HDF\r\n\x1a\n" + bytes([3, 8, 8, 0]) + q(0) + q(UNDEF) + q(a("eof")) + q(a("root"))
    )
    # Root group: compact link to the domain + continuation holding an attribute.
    blocks["root_ochk"] = ochk(msg(0x0C, int_attr("rootattr", 7)))
    blocks["root"] = ohdr(
        msg(0x02, link_info(UNDEF, UNDEF)) + msg(0x06, link_msg(DOMAIN, a("domain")))
        + msg(0x10, q(a("root_ochk")) + q(len(blocks["root_ochk"]))),
        times=True,
    )
    # Domain group: dense links (root direct block, depth-0 B-tree) + compact attrs.
    targets = {name: a("dummy") for name in DOMAIN_LINKS}
    targets["348"] = a("temp")
    objs = [link_msg(name, targets[name]) for name in DOMAIN_LINKS]
    dom_db, spans = fhdb(a("dom_heap"), 0, objs)
    blocks["dom_db"] = dom_db
    blocks["dom_heap"] = frhp(7, len(objs), a("dom_db"), 0)
    recs = [struct.pack("<I", 1000 + i) + heap_id(off, ln, 7) for i, (off, ln) in enumerate(spans)]
    blocks["dom_leaf"] = btlf(5, recs)
    blocks["dom_bt"] = bthd(5, 11, 0, a("dom_leaf"), len(recs), len(recs))
    blocks["domain"] = ohdr(
        msg(0x02, link_info(a("dom_heap"), a("dom_bt"))) + msg(0x15, attr_info(UNDEF, UNDEF))
        + msg(0x0C, int_attr("numProteinAtoms", ATOMS)) + msg(0x0C, int_attr("numResidues", 2))
    )
    # Temperature group: dense links via a root indirect block (1 row x 2
    # direct blocks) indexed by a depth-1 B-tree, and dense attributes.
    tobjs = [link_msg(name, a("replica") if name == "0" else a("dummy")) for name in TEMP_LINKS]
    db0, spans0 = fhdb(a("temp_heap"), 0, tobjs[:3])
    db1, spans1 = fhdb(a("temp_heap"), HEAP_START_BLOCK, tobjs[3:])
    blocks["temp_db0"], blocks["temp_db1"] = db0, db1
    blocks["temp_ib"] = fhib(a("temp_heap"), [a("temp_db0"), a("temp_db1")])
    blocks["temp_heap"] = frhp(7, len(tobjs), a("temp_ib"), 1)
    trecs = [struct.pack("<I", 2000 + i) + heap_id(off, ln, 7) for i, (off, ln) in enumerate(spans0 + spans1)]
    blocks["temp_leaf0"] = btlf(5, trecs[:2])
    blocks["temp_leaf1"] = btlf(5, trecs[3:])
    blocks["temp_in"] = btin(5, [trecs[2]], [(a("temp_leaf0"), 2), (a("temp_leaf1"), 2)])
    blocks["temp_bt"] = bthd(5, 11, 1, a("temp_in"), 1, 5)
    aobjs = [int_attr(name, 10 + i) for i, name in enumerate(TEMP_ATTRS)]
    adb, aspans = fhdb(a("tattr_heap"), 0, aobjs)
    blocks["tattr_db"] = adb
    blocks["tattr_heap"] = frhp(8, len(aobjs), a("tattr_db"), 0)
    arecs = [heap_id(off, ln, 8) + bytes([0]) + struct.pack("<II", i, 3000 + i) for i, (off, ln) in enumerate(aspans)]
    blocks["tattr_leaf"] = btlf(8, arecs)
    blocks["tattr_bt"] = bthd(8, 17, 0, a("tattr_leaf"), len(arecs), len(arecs))
    blocks["temp"] = ohdr(
        msg(0x02, link_info(a("temp_heap"), a("temp_bt"))) + msg(0x15, attr_info(a("tattr_heap"), a("tattr_bt")))
    )
    # Replica group: compact links + numFrames attribute.
    blocks["replica"] = ohdr(
        msg(0x02, link_info(UNDEF, UNDEF)) + msg(0x06, link_msg("coords", a("dummy")))
        + msg(0x06, link_msg("forces", a("forces"))) + msg(0x15, attr_info(UNDEF, UNDEF))
        + msg(0x0C, int_attr("numFrames", FRAMES))
    )
    # Forces dataset.
    blocks["gcol"] = gcol([(1, b"Angstrom"), (2, UNIT)])
    blocks["forces"] = ohdr(
        msg(0x01, dataspace((FRAMES, ATOMS, 3))) + msg(0x03, F32LE_DATATYPE, flags=1)
        + msg(0x05, bytes([3, 0x0A])) + msg(0x08, layout(layout_version, a("forces_data"), len(FORCES_BYTES)))
        + msg(0x15, attr_info(UNDEF, UNDEF), flags=4) + msg(0x0C, vlen_attr("unit", len(UNIT), a("gcol"), 2))
    )
    blocks["dummy"] = ohdr(msg(0x02, link_info(UNDEF, UNDEF)))
    blocks["forces_data"] = FORCES_BYTES
    return blocks


ORDER = [
    "superblock", "root", "domain", "dom_heap", "dom_db", "dom_bt", "dom_leaf", "temp", "temp_heap",
    "temp_ib", "temp_db0", "temp_db1", "temp_bt", "temp_in", "temp_leaf0", "temp_leaf1", "tattr_heap",
    "tattr_db", "tattr_bt", "tattr_leaf", "replica", "gcol", "forces", "dummy", "forces_data", "root_ochk",
]


def assemble(layout_version: int = 4) -> tuple[bytes, dict[str, int]]:
    sizes = {name: len(blob) for name, blob in build({}, layout_version).items()}
    addr: dict[str, int] = {}
    pos = 0
    for name in ORDER:
        if name != "superblock":
            pos += 40  # unused gap between objects (tests sparse coverage)
        addr[name] = pos
        pos += sizes[name]
    addr["eof"] = pos
    blocks = build(addr, layout_version)
    raw = bytearray(pos)
    for name in ORDER:
        if len(blocks[name]) != sizes[name]:
            raise SystemExit(f"size of {name} changed between passes")
        raw[addr[name]:addr[name] + sizes[name]] = blocks[name]
    return bytes(raw), addr


def walk(reader: H5Reader) -> dict:
    root_msgs = reader.messages(reader.root_addr)
    root_links = reader.links(reader.root_addr, root_msgs)
    root_attrs = reader.attributes(reader.root_addr, root_msgs)
    dom = root_links[DOMAIN]
    dom_msgs = reader.messages(dom)
    dom_links = reader.links(dom, dom_msgs)
    dom_attrs = reader.attributes(dom, dom_msgs)
    temp = dom_links["348"]
    temp_msgs = reader.messages(temp)
    temp_links = reader.links(temp, temp_msgs)
    temp_attrs = reader.attributes(temp, temp_msgs)
    rep = temp_links["0"]
    rep_msgs = reader.messages(rep)
    rep_links = reader.links(rep, rep_msgs)
    rep_attrs = reader.attributes(rep, rep_msgs)
    f_msgs = reader.messages(rep_links["forces"])
    ds = reader.dataset(rep_links["forces"], f_msgs)
    f_attrs = reader.attributes(rep_links["forces"], f_msgs, wanted={"unit"})
    return {
        "root_links": root_links, "root_attrs": root_attrs, "dom_links": dom_links, "dom_attrs": dom_attrs,
        "temp_links": temp_links, "temp_attrs": temp_attrs, "rep_links": rep_links, "rep_attrs": rep_attrs,
        "dataset": ds, "forces_attrs": f_attrs,
    }


def main() -> None:
    # lookup3 reference vectors from Bob Jenkins' lookup3.c driver5().
    check(lookup3(b"") == 0xDEADBEEF, "lookup3('') == deadbeef")
    check(lookup3(b"Four score and seven years ago") == 0x17770551, "lookup3('Four score...', 0) == 17770551")
    check(lookup3(b"Four score and seven years ago", 1) == 0xCD628161, "lookup3('Four score...', 1) == cd628161")

    for layout_version in (4, 3):
        raw, addr = assemble(layout_version)
        full = SparseFile(len(raw), {0: raw})
        reader = H5Reader(full)
        out = walk(reader)
        tag = f"[layout v{layout_version}]"
        check(out["root_links"] == {DOMAIN: addr["domain"]}, f"{tag} compact root link")
        check(out["root_attrs"] == {"rootattr": [7]}, f"{tag} OCHK continuation attribute")
        check(sorted(out["dom_links"]) == sorted(DOMAIN_LINKS) and out["dom_links"]["348"] == addr["temp"],
              f"{tag} dense links via root direct block + depth-0 B-tree")
        check(out["dom_attrs"] == {"numProteinAtoms": [ATOMS], "numResidues": [2]}, f"{tag} compact int64 attributes")
        check(sorted(out["temp_links"]) == TEMP_LINKS and out["temp_links"]["0"] == addr["replica"],
              f"{tag} dense links via root indirect block + depth-1 B-tree")
        check(out["temp_attrs"] == {"alpha": [10], "beta": [11]}, f"{tag} dense attributes")
        check(out["rep_attrs"] == {"numFrames": [FRAMES]}, f"{tag} numFrames attribute")
        ds = out["dataset"]
        check(ds["shape"] == (FRAMES, ATOMS, 3), f"{tag} dataspace v2 with max dims")
        check(ds["datatype"] == F32LE_DATATYPE and ds["filters"] == [], f"{tag} F32LE datatype, no filters")
        check((ds["layout_version"], ds["layout_class"]) == (layout_version, 1), f"{tag} contiguous layout version")
        check((ds["address"], ds["storage_size"]) == (addr["forces_data"], len(FORCES_BYTES)), f"{tag} contiguous extent")
        check(out["forces_attrs"] == {"unit": UNIT.decode()}, f"{tag} vlen string attribute via GCOL")
        payload = raw[ds["address"]:ds["address"] + ds["storage_size"]]
        check(list(struct.unpack(f"<{len(FORCES)}f", payload)) == [struct.unpack("<f", struct.pack("<f", v))[0] for v in FORCES],
              f"{tag} payload round-trips as float32")
        check(reader.checked_blocks >= 20, f"{tag} lookup3-checked blocks: {reader.checked_blocks}")

    # Strict sparse view built from exactly the bytes the walk touched.
    raw, addr = assemble(4)
    full = SparseFile(len(raw), {0: raw})
    walk(H5Reader(full))
    ranges = merge_ranges(full.reads)
    data_lo, data_hi = addr["forces_data"], addr["forces_data"] + len(FORCES_BYTES)
    check(all(e <= data_lo or s >= data_hi for s, e in ranges), "metadata walk never reads the forces payload")
    check(sum(e - s for s, e in ranges) < len(raw), f"walk footprint {sum(e - s for s, e in ranges)} < file {len(raw)}")
    strict = SparseFile(len(raw), {s: raw[s:e] for s, e in ranges})
    out = walk(H5Reader(strict))
    check(out["dataset"]["address"] == addr["forces_data"], "strict sparse walk reproduces the extent")
    # Dropping the segment that holds the GCOL must make the walk fail.
    missing = {s: raw[s:e] for s, e in ranges if not (s <= addr["gcol"] < e)}
    expect_error(lambda: walk(H5Reader(SparseFile(len(raw), missing))), "not available locally",
                 "missing metadata range is fatal")

    # Corruption in each checksummed structure is detected.
    for name, offset, needle in (
        ("superblock", 20, "superblock checksum"),
        ("root_ochk", 6, "object header chunk checksum"),
        ("dom_db", DBLOCK_HEADER + 3, "direct block checksum"),
        ("temp_ib", 20, "indirect block checksum"),
        ("temp_in", 8, "v2 B-tree node checksum"),
        ("tattr_bt", 7, "v2 B-tree header checksum"),
        ("forces", 30, "object header chunk checksum"),
        ("dom_heap", 40, "fractal heap header checksum"),
    ):
        bad = bytearray(raw)
        bad[addr[name] + offset] ^= 0x01
        expect_error(lambda b=bytes(bad): walk(H5Reader(SparseFile(len(b), {0: b}))), needle, f"corrupt {name}")

    # Authoring-time fetch path: tiny blocks force many fills and coalescing.
    calls = []

    def fetch(lo: int, hi: int) -> bytes:
        calls.append((lo, hi))
        return raw[lo:hi]

    fetched = SparseFile(len(raw), fetch=fetch, fetch_block=64)
    out = walk(H5Reader(fetched))
    check(out["dataset"]["address"] == addr["forces_data"] and len(calls) > 5,
          f"fetch-on-miss walk ({len(calls)} fetches, {len(fetched.starts)} coalesced segments)")
    segs = sorted((s, s + len(fetched.data[s])) for s in fetched.starts)
    check(all(a[1] <= b[0] for a, b in zip(segs, segs[1:])), "fetched segments do not overlap")
    check(all(fetched.data[s] == raw[s:s + len(fetched.data[s])] for s in fetched.starts), "fetched segments match source bytes")
    expect_error(lambda: SparseFile(10, {0: b"abcd", 2: b"xy"}), "overlapping", "overlapping segments rejected")
    expect_error(lambda: SparseFile(10, {8: b"abcd"}), "outside file", "out-of-file segment rejected")

    if FAILURES:
        print(f"selftest FAILED: {len(FAILURES)} check(s)")
        sys.exit(1)
    print("selftest_h5range=ok")


if __name__ == "__main__":
    main()
