#!/usr/bin/env python3
"""ANSSI ASCADv2 raw STM32F303 power traces: HDF5 byte ranges -> int8 traces.

Pure standard library. Network I/O is done by download.sh with curl; this
script only plans ranges and parses what curl fetched.

Subcommands:
  plan          print one line per raw file: idx url etag header_sha256
                header_file block_file
  check-header  parse a fetched 2,048-byte HDF5 header, assert the /traces
                layout, print the contiguous data address
  block-range   print "start end" byte offsets of the pinned row block
  check-block   validate a fetched row block (size, non-zero, non-degenerate)
  build         emit one raw int8 sample per trace + index + stats
  verify        independently re-parse, byte-compare and re-check everything
  selftest      exercise the HDF5 parser and trace checks on synthetic input
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
from pathlib import Path
import shutil
import struct
import sys
import tomllib

DATASET_ID = "anssi_ascadv2_stm32f303_raw_power_traces_i8"
SERIES_ID = "ascadv2_stm32f303_raw_trace_i8"
NATURAL_RECORD_KIND = "single_aes_execution_power_consumption_trace"
URL_TEMPLATE = "https://anssi.s3.sbg.io.cloud.ovh.net/ascadv2/ascadv2-stm32-conso-raw-traces{i}.h5"

CONTENT_LENGTH = 100_008_602_048          # every raw file (HEAD, 2026-12-23)
HEADER_BYTES = 2048                        # superblock .. /traces object header
EXPECTED_DIMS = (100_000, 1_000_000)
ROW_LEN = EXPECTED_DIMS[1]
ROW0 = 40_000                              # first pinned row of each file
N_ROWS = 25                                # rows ROW0 .. ROW0+N_ROWS-1 per file
ZEROED_ROW = 99_999                        # documented as zero by ANSSI; never fetched
TRACES1_ADDRESS = 8_602_048                # probed for traces1; others read from header

# Probed 2026-12-23 (HEAD etag; sha256 of bytes 0..2047).
FILES = {
    1: ("0cd1ef4c79f265cc21c83be8f50553de-9538", "1f3d7a20291ea70412560dd638dffebb421d4482baf8c350fc6060670deada60"),
    2: ("ef67bdd9e1134ab36d365e8a6ffc17ab-9538", "f4f865a061068b894f08480061579f236093bf3a69bbcfbf749f9ae3cce2d386"),
    3: ("68f2ca3f739a12e72e1018d1577961eb-9538", "8522f40ef45a4f3a247c71c8391c4e392c0ecb14d431db4461e16fe8b8ca8755"),
    4: ("82a1e2191c05b23f3fa62ea47a2f2463-9538", "89959e8b5d7086a538784f54b3b30b69098d9dce62b03437901360cc158e7285"),
    5: ("c0b0cfa9a491b4a4090521506dcc5206-9538", "e8d3e74b1d29808d41dd44b5917266604a6a1a0cdbea6bfd591fde3bc69d6785"),
    6: ("6e18419f436df77912c4478da92208ed-9538", "84b179d6862df66a72332b337242f0e28435bcbdc8ee6c5bd4f390ab91da29b3"),
    7: ("2778aa632e2b6882d55ac1f19a909076-9538", "88da43e74cd407ee038f8dcb7f6ffd832edf1ef7e52d190fc7df6ee00140c3ff"),
    8: ("d7631ef0f67f58e5a7b29aa4658381fb-9538", "e4f1f8838dfc9b23937adc7bcf339ee92e9fe14a35a645b29e36d556acd566ce"),
}
# sha256 of each fetched row block (rows 40000..40024), pinned from the first
# driver download's range_receipt.tsv on 2026-12-23.
BLOCK_SHA256: dict[int, str] = {
    1: "e9788f8606a57355e35c3695b864b38bae07be296ec8abc750a16b18e3fa4e09",
    2: "4c0e5ea006a701e8f69ccd6ce4abbd8a6428bcd43ae8c0070c83d73d796b6216",
    3: "8ebf020c2a5da0b03f7a808d78df8caa51daba8f350db11038eaff4042f8cc17",
    4: "2392030991947214319ec7859459da56b33ce11bdbafbdd992a25cc519823086",
    5: "00313dc5380c9c3905b897ec2a31c458fa6f7de4c62b237f506197fb9f224e23",
    6: "e74f272b4215f76d632e564e818c31d57e2dc1acb6d3522c1a0c645a399dacef",
    7: "01470cab26def95dd5f27f6b88ae168c46af750869948ae621136447ab3d6100",
    8: "f1ff44d57bad42908fc22099ca0fd04c059236347722ebe04e7c1d9b895a2aae",
}

HDF5_SIGNATURE = b"\x89HDF\r\n\x1a\n"


def header_name(i: int) -> str:
    return f"traces{i}.header{HEADER_BYTES}.bin"


def block_name(i: int) -> str:
    return f"traces{i}.rows{ROW0:05d}-{ROW0 + N_ROWS - 1:05d}.bin"


def sample_name(i: int, row: int) -> str:
    return f"traces{i}_row{row:05d}.bin"


# -------------------------------------------------------------------- hdf5


def _u16(b: bytes, o: int) -> int:
    return struct.unpack_from("<H", b, o)[0]


def _u32(b: bytes, o: int) -> int:
    return struct.unpack_from("<I", b, o)[0]


def _u64(b: bytes, o: int) -> int:
    return struct.unpack_from("<Q", b, o)[0]


def _need(b: bytes, o: int, n: int, what: str) -> None:
    if o < 0 or o + n > len(b):
        raise ValueError(f"{what} at {o}+{n} lies outside the fetched HDF5 header ({len(b)} B)")


def _object_messages(b: bytes, addr: int) -> list[tuple[int, bytes]]:
    _need(b, addr, 16, "object header")
    if b[addr] != 1:
        raise ValueError(f"object header at {addr} is not version 1")
    count = _u16(b, addr + 2)
    size = _u32(b, addr + 8)
    _need(b, addr + 16, size, "object header body")
    out: list[tuple[int, bytes]] = []
    blocks = [(addr + 16, size)]
    while blocks and len(out) < count:
        cur, length = blocks.pop(0)
        end = cur + length
        while cur + 8 <= end and len(out) < count:
            mtype, msize = _u16(b, cur), _u16(b, cur + 2)
            if cur + 8 + msize > end:
                raise ValueError("object header message overruns its block")
            payload = bytes(b[cur + 8 : cur + 8 + msize])
            if mtype == 0x10:  # continuation
                caddr, clen = _u64(payload, 0), _u64(payload, 8)
                _need(b, caddr, clen, "object header continuation")
                blocks.append((caddr, clen))
            out.append((mtype, payload))
            cur += 8 + msize
    return out


def _cstr(b: bytes, o: int) -> str:
    end = b.index(b"\0", o)
    return b[o:end].decode("ascii")


def _group_links(b: bytes, btree: int, heap: int) -> dict[str, int]:
    _need(b, heap, 32, "local heap")
    if b[heap : heap + 4] != b"HEAP" or b[heap + 4] != 0:
        raise ValueError("bad local heap")
    seg = _u64(b, heap + 24)
    links: dict[str, int] = {}

    def walk(node: int) -> None:
        _need(b, node, 24, "group B-tree node")
        if b[node : node + 4] != b"TREE" or b[node + 4] != 0:
            raise ValueError("bad group B-tree node")
        level, entries = b[node + 5], _u16(b, node + 6)
        for k in range(entries):
            child = _u64(b, node + 24 + 8 + k * 16)
            if level > 0:
                walk(child)
                continue
            _need(b, child, 8, "symbol table node")
            if b[child : child + 4] != b"SNOD" or b[child + 4] != 1:
                raise ValueError("bad symbol table node")
            for e_i in range(_u16(b, child + 6)):
                e = child + 8 + 40 * e_i
                links[_cstr(b, seg + _u64(b, e))] = _u64(b, e + 8)

    walk(btree)
    return links


def parse_traces_dataset(b: bytes, eof_expected: int) -> dict:
    """HDF5 superblock v0 -> root group -> '/traces' dataspace, datatype, layout."""
    _need(b, 0, 96, "superblock")
    if b[:8] != HDF5_SIGNATURE:
        raise ValueError("missing HDF5 signature")
    if b[8] != 0:
        raise ValueError(f"superblock version {b[8]} is not 0")
    if b[13] != 8 or b[14] != 8:
        raise ValueError("HDF5 offsets/lengths are not 8 bytes")
    base, eof = _u64(b, 24), _u64(b, 40)
    if base != 0:
        raise ValueError("non-zero HDF5 base address")
    if eof != eof_expected:
        raise ValueError(f"HDF5 end-of-file address {eof} != object Content-Length {eof_expected}")
    root_msgs = _object_messages(b, _u64(b, 64))
    stabs = [p for t, p in root_msgs if t == 0x11]
    if len(stabs) != 1:
        raise ValueError("root group lacks a single symbol table message")
    links = _group_links(b, _u64(stabs[0], 0), _u64(stabs[0], 8))
    if "traces" not in links:
        raise ValueError(f"root group has no 'traces' link: {sorted(links)}")
    msgs = _object_messages(b, links["traces"])
    if any(t == 0x0B for t, _ in msgs):
        raise ValueError("'traces' has a filter pipeline; expected unfiltered storage")

    def one(t: int) -> bytes:
        found = [p for k, p in msgs if k == t]
        if len(found) != 1:
            raise ValueError(f"'traces' has {len(found)} messages of type {t:#x}, expected 1")
        return found[0]

    sp, dt, ly = one(0x01), one(0x03), one(0x08)
    if sp[0] == 1:
        rank, dims_at = sp[1], 8
    elif sp[0] == 2:
        rank, dims_at = sp[1], 4
    else:
        raise ValueError(f"unsupported dataspace version {sp[0]}")
    dims = tuple(_u64(sp, dims_at + 8 * k) for k in range(rank))
    dclass, dsize, bits0 = dt[0] & 0x0F, _u32(dt, 4), dt[1]
    if dclass != 0 or dsize != 1:
        raise ValueError(f"'traces' datatype is not 1-byte fixed point (class={dclass} size={dsize})")
    signed, big_endian = bool(bits0 & 0x08), bool(bits0 & 0x01)
    bit_offset, precision = _u16(dt, 8), _u16(dt, 10)
    if not signed or big_endian or bit_offset != 0 or precision != 8:
        raise ValueError("'traces' datatype is not signed little-endian 8-bit")
    if ly[0] != 3 or ly[1] != 1:
        raise ValueError(f"'traces' layout is not v3 contiguous (version={ly[0]} class={ly[1]})")
    address, storage = _u64(ly, 2), _u64(ly, 10)
    if storage != math.prod(dims) * dsize:
        raise ValueError("contiguous storage size disagrees with dims")
    if address + storage > eof:
        raise ValueError("contiguous storage exceeds the HDF5 file")
    return {"root_links": sorted(links), "dims": list(dims), "signed": signed,
            "element_bytes": dsize, "address": address, "storage_bytes": storage}


def check_header(path: Path, i: int) -> dict:
    data = path.read_bytes()
    if len(data) != HEADER_BYTES:
        raise ValueError(f"{path.name}: {len(data)} B, expected {HEADER_BYTES}")
    digest = hashlib.sha256(data).hexdigest()
    if digest != FILES[i][1]:
        raise ValueError(f"{path.name}: sha256 {digest} != pinned {FILES[i][1]}")
    info = parse_traces_dataset(data, CONTENT_LENGTH)
    if tuple(info["dims"]) != EXPECTED_DIMS:
        raise ValueError(f"traces{i}: dims {info['dims']} != {list(EXPECTED_DIMS)}")
    if info["root_links"] != ["info", "metadata", "traces"]:
        raise ValueError(f"traces{i}: unexpected root links {info['root_links']}")
    # The trace matrix is the tail of the file: address + 1e11 == Content-Length.
    if info["address"] + info["storage_bytes"] != CONTENT_LENGTH:
        raise ValueError(f"traces{i}: /traces does not end at the object end")
    if i == 1 and info["address"] != TRACES1_ADDRESS:
        raise ValueError(f"traces1: address {info['address']} != probed {TRACES1_ADDRESS}")
    if not ROW0 + N_ROWS <= ZEROED_ROW < EXPECTED_DIMS[0]:
        raise ValueError("pinned row block must exclude the zeroed last row")
    info["header_sha256"] = digest
    return info


def block_range(address: int) -> tuple[int, int]:
    start = address + ROW0 * ROW_LEN
    return start, start + N_ROWS * ROW_LEN - 1


# ------------------------------------------------------------------ traces


def trace_stats(payload: bytes) -> dict:
    counts = collections.Counter(payload)
    n = len(payload)
    present = sorted((v if v < 128 else v - 256, c) for v, c in counts.items())
    mean = sum(v * c for v, c in present) / n
    var = sum(c * (v - mean) ** 2 for v, c in present) / n
    h0 = -sum(c / n * math.log2(c / n) for _, c in present)
    return {
        "min": present[0][0], "max": present[-1][0], "distinct_values": len(present),
        "mean": round(mean, 6), "std": round(math.sqrt(var), 6), "entropy_bits": round(h0, 6),
        "dominant_value_fraction": round(max(c for _, c in present) / n, 6),
        "rail_fraction": round((counts.get(0x80, 0) + counts.get(0x7F, 0)) / n, 6),
    }


def check_trace(payload: bytes, label: str) -> dict:
    if len(payload) != ROW_LEN:
        raise ValueError(f"{label}: {len(payload)} bytes, expected {ROW_LEN}")
    if payload.count(0) == ROW_LEN:
        raise ValueError(f"{label}: all-zero trace (acquisition failure)")
    st = trace_stats(payload)
    if st["min"] == st["max"]:
        raise ValueError(f"{label}: constant trace")
    if st["distinct_values"] < 32:
        raise ValueError(f"{label}: degenerate, {st['distinct_values']} distinct values")
    if st["dominant_value_fraction"] > 0.5:
        raise ValueError(f"{label}: one value is {st['dominant_value_fraction']} of samples")
    if st["rail_fraction"] > 0.2:
        raise ValueError(f"{label}: saturated, {st['rail_fraction']} of samples at -128/127")
    return st


def iter_block(path: Path):
    size = path.stat().st_size
    if size != N_ROWS * ROW_LEN:
        raise ValueError(f"{path.name}: {size} B, expected {N_ROWS * ROW_LEN}")
    with path.open("rb") as fh:
        for k in range(N_ROWS):
            yield ROW0 + k, fh.read(ROW_LEN)


def adjacent_mad(a: bytes, b: bytes, stride: int = 8) -> float:
    va = memoryview(a).cast("b")[::stride].tolist()
    vb = memoryview(b).cast("b")[::stride].tolist()
    return sum(abs(x - y) for x, y in zip(va, vb)) / len(va)


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while blk := fh.read(8 << 20):
            h.update(blk)
    return h.hexdigest()


# --------------------------------------------------------------- commands


def cmd_plan(_args: argparse.Namespace) -> None:
    for i, (etag, hsha) in FILES.items():
        print(i, URL_TEMPLATE.format(i=i), etag, hsha, header_name(i), block_name(i))


def cmd_check_header(args: argparse.Namespace) -> None:
    info = check_header(args.header, args.file)
    print(info["address"])


def cmd_block_range(args: argparse.Namespace) -> None:
    start, end = block_range(args.address)
    if end >= CONTENT_LENGTH - ROW_LEN:  # never touch the zeroed last row
        raise ValueError("block reaches the zeroed last row")
    print(start, end)


def cmd_check_block(args: argparse.Namespace) -> None:
    seen: set[bytes] = set()
    for row, payload in iter_block(args.block):
        check_trace(payload, f"traces{args.file} row {row}")
        d = hashlib.sha256(payload).digest()
        if d in seen:
            raise ValueError(f"traces{args.file} row {row}: exact duplicate within block")
        seen.add(d)
    digest = file_sha256(args.block)
    pinned = BLOCK_SHA256.get(args.file)
    if pinned and digest != pinned:
        raise ValueError(f"{args.block.name}: sha256 {digest} != pinned {pinned}")
    print(f"block_validation=ok file=traces{args.file} rows={ROW0}..{ROW0 + N_ROWS - 1} sha256={digest}")


def _paths(root: Path) -> tuple[Path, Path, Path, Path]:
    return (root / "downloads" / DATASET_ID, root / "samples" / DATASET_ID / SERIES_ID,
            root / "index" / DATASET_ID / "samples.jsonl",
            root / "filtered" / DATASET_ID / "ingest_stats.json")


def cmd_build(args: argparse.Namespace) -> None:
    root = args.data_root.resolve()
    dl, out_dir, index_path, stats_path = _paths(root)
    tmp_dir = out_dir.parent / f".{SERIES_ID}.tmp"
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)
    tmp_dir.mkdir(parents=True)
    rows, headers, blocks = [], {}, {}
    agg = hashlib.sha256()
    seen: dict[bytes, str] = {}
    mads: list[float] = []
    try:
        for i in FILES:
            info = check_header(dl / header_name(i), i)
            headers[i] = info
            bpath = dl / block_name(i)
            blocks[i] = {"file": bpath.name, "sha256": file_sha256(bpath),
                         "byte_range": list(block_range(info["address"]))}
            if BLOCK_SHA256.get(i) and blocks[i]["sha256"] != BLOCK_SHA256[i]:
                raise ValueError(f"{bpath.name}: sha256 differs from pinned value")
            prev = None
            for row, payload in iter_block(bpath):
                label = f"traces{i} row {row}"
                st = check_trace(payload, label)
                d = hashlib.sha256(payload)
                if d.digest() in seen:
                    raise ValueError(f"{label}: exact duplicate of {seen[d.digest()]}")
                seen[d.digest()] = label
                if prev is not None:
                    mads.append(adjacent_mad(prev, payload))
                prev = payload
                agg.update(payload)
                name = sample_name(i, row)
                (tmp_dir / name).write_bytes(payload)
                rows.append({
                    "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary",
                    "sample_path": (out_dir / name).relative_to(root).as_posix(),
                    "numeric_kind": "int", "bit_width": 8, "endianness": "little",
                    "element_size_bytes": 1, "sample_size_bytes": ROW_LEN,
                    "value_count": ROW_LEN, "shape": [ROW_LEN],
                    "natural_record_kind": NATURAL_RECORD_KIND,
                    "source_file": f"ascadv2-stm32-conso-raw-traces{i}.h5",
                    "source_field": "/traces", "trace_row": row,
                    "source_byte_offset": info["address"] + row * ROW_LEN,
                    "sample_sha256": d.hexdigest(), **st,
                })
            print(f"traces{i}: {N_ROWS} traces written", flush=True)
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise
    if out_dir.exists():
        shutil.rmtree(out_dir)
    tmp_dir.replace(out_dir)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    mads.sort()
    stats = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID,
        "headers": {str(k): v for k, v in headers.items()},
        "blocks": {str(k): v for k, v in blocks.items()},
        "sample_count": len(rows), "total_values": len(rows) * ROW_LEN,
        "total_size_bytes": len(rows) * ROW_LEN, "aggregate_sha256": agg.hexdigest(),
        "min": min(r["min"] for r in rows), "max": max(r["max"] for r in rows),
        "distinct_values_per_trace": sorted(r["distinct_values"] for r in rows)[::len(rows) // 4 or 1],
        "std_per_trace_min_max": [min(r["std"] for r in rows), max(r["std"] for r in rows)],
        "mean_per_trace_min_max": [min(r["mean"] for r in rows), max(r["mean"] for r in rows)],
        "rail_fraction_max": max(r["rail_fraction"] for r in rows),
        "adjacent_trace_mean_abs_diff_stride8": {
            "min": round(mads[0], 4), "median": round(mads[len(mads) // 2], 4), "max": round(mads[-1], 4)},
    }
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k not in ("headers", "blocks")}, indent=2, sort_keys=True))


def cmd_verify(args: argparse.Namespace) -> None:
    root = args.data_root.resolve()
    dl, out_dir, index_path, stats_path = _paths(root)
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        raise SystemExit("manifest must declare exactly the one primary series")
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line]
    expected_names = [sample_name(i, ROW0 + k) for i in FILES for k in range(N_ROWS)]
    if len(rows) != len(expected_names):
        raise SystemExit(f"index has {len(rows)} rows, expected {len(expected_names)}")
    if sorted(p.name for p in out_dir.iterdir()) != sorted(expected_names):
        raise SystemExit("sample directory does not hold exactly the expected trace files")
    if series[0]["sample_count"] != len(rows):
        raise SystemExit(f"manifest sample_count {series[0]['sample_count']} != {len(rows)}")
    total = sum(r["sample_size_bytes"] for r in rows)
    if series[0]["total_size_bytes"] != total:
        raise SystemExit(f"manifest total_size_bytes {series[0]['total_size_bytes']} != {total}")
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    agg = hashlib.sha256()
    seen: set[str] = set()
    n = 0
    for i in FILES:
        info = check_header(dl / header_name(i), i)  # independent re-parse
        bdig = hashlib.sha256((dl / block_name(i)).read_bytes()).hexdigest()
        if bdig != BLOCK_SHA256[i]:
            raise SystemExit(f"{block_name(i)} sha256 {bdig} != pinned {BLOCK_SHA256[i]}")
        for row, ref in iter_block(dl / block_name(i)):
            r = rows[n]
            name = expected_names[n]
            expect = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "role": "primary",
                "numeric_kind": "int", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": ROW_LEN, "value_count": ROW_LEN,
                "trace_row": row, "source_field": "/traces",
                "source_byte_offset": info["address"] + row * ROW_LEN,
                "natural_record_kind": NATURAL_RECORD_KIND,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            }
            for k, v in expect.items():
                if r.get(k) != v:
                    raise SystemExit(f"index row {n} field {k}={r.get(k)!r}, expected {v!r}")
            sample = (root / r["sample_path"]).read_bytes()
            if sample != ref:
                raise SystemExit(f"{name} differs from the fetched source bytes")
            digest = hashlib.sha256(sample).hexdigest()
            if digest != r["sample_sha256"]:
                raise SystemExit(f"{name} sha256 mismatch")
            if digest in seen:
                raise SystemExit(f"{name} duplicates an earlier trace exactly")
            seen.add(digest)
            try:
                st = check_trace(sample, name)
            except ValueError as exc:
                raise SystemExit(str(exc)) from exc
            # min/max recomputed from the stored int8 bytes
            vals = memoryview(sample).cast("b")
            if (min(vals), max(vals)) != (r["min"], r["max"]) or st["distinct_values"] != r["distinct_values"]:
                raise SystemExit(f"{name} min/max/distinct disagree with index")
            agg.update(sample)
            n += 1
    if agg.hexdigest() != stats["aggregate_sha256"]:
        raise SystemExit("aggregate sha256 mismatch")
    print(f"verify=ok samples={n} total_bytes={total} aggregate_sha256={agg.hexdigest()}")


# ---------------------------------------------------------------- selftest


def _synthetic_hdf5(n: int, length: int, eof: int | None = None, signed: bool = True,
                    filtered: bool = False, chunked: bool = False) -> bytes:
    """Minimal HDF5 v0 header with root links {info, metadata, traces}."""
    b = bytearray(0x800)
    b[0:8] = HDF5_SIGNATURE
    b[13], b[14] = 8, 8
    struct.pack_into("<HH", b, 16, 4, 16)
    root_oh, btree, heap, seg, snod, traces_oh, data = 0x60, 0x88, 0x2A8, 0x2C8, 0x460, 0x5A8, 0x800
    storage = n * length
    struct.pack_into("<QQQQ", b, 24, 0, 2**64 - 1, eof if eof is not None else data + storage, 2**64 - 1)
    struct.pack_into("<QQII", b, 56, 0, root_oh, 1, 0)
    struct.pack_into("<QQ", b, 80, btree, heap)
    struct.pack_into("<BBHII", b, root_oh, 1, 0, 1, 1, 24)
    struct.pack_into("<HHB3x", b, root_oh + 16, 0x11, 16, 1)
    struct.pack_into("<QQ", b, root_oh + 24, btree, heap)
    b[btree:btree + 4] = b"TREE"
    struct.pack_into("<BBHQQ", b, btree + 4, 0, 0, 1, 2**64 - 1, 2**64 - 1)
    struct.pack_into("<QQQ", b, btree + 24, 0, snod, 24)
    b[heap:heap + 4] = b"HEAP"
    struct.pack_into("<QQQ", b, heap + 8, 40, 2**64 - 1, seg)
    b[seg + 8:seg + 13] = b"info\0"
    b[seg + 16:seg + 25] = b"metadata\0"
    b[seg + 32:seg + 39] = b"traces\0"
    b[snod:snod + 4] = b"SNOD"
    struct.pack_into("<BBH", b, snod + 4, 1, 0, 3)
    struct.pack_into("<QQII", b, snod + 8, 8, 0x700, 0, 0)
    struct.pack_into("<QQII", b, snod + 48, 16, 0x740, 0, 0)
    struct.pack_into("<QQII", b, snod + 88, 32, traces_oh, 0, 0)
    msgs = [(0x01, struct.pack("<BBB5xQQQQ", 1, 2, 1, n, length, n, length)),
            (0x03, bytes([0x10, 0x08 if signed else 0x00, 0, 0]) + struct.pack("<IHH", 1, 0, 8))]
    if filtered:
        msgs.append((0x0B, b"\x01\x00" + b"\x00" * 14))
    msgs.append((0x08, struct.pack("<BBQQ", 3, 2 if chunked else 1, data, storage) + b"\0" * 6))
    body = b"".join(struct.pack("<HHB3x", t, len(p), 0) + p for t, p in msgs)
    struct.pack_into("<BBHII", b, traces_oh, 1, 0, len(msgs), 1, len(body))
    b[traces_oh + 16:traces_oh + 16 + len(body)] = body
    return bytes(b)


def cmd_selftest(_args: argparse.Namespace) -> None:
    h = _synthetic_hdf5(5, 300)
    info = parse_traces_dataset(h, 0x800 + 1500)
    assert info["dims"] == [5, 300] and info["address"] == 0x800 and info["storage_bytes"] == 1500, info
    assert info["root_links"] == ["info", "metadata", "traces"], info
    # the real geometry: 1e5 x 1e6 int8 ending exactly at Content-Length
    big = _synthetic_hdf5(*EXPECTED_DIMS)
    ib = parse_traces_dataset(big, 0x800 + 10**11)
    assert ib["dims"] == list(EXPECTED_DIMS) and ib["storage_bytes"] == 10**11
    s, e = block_range(TRACES1_ADDRESS)
    assert (s, e) == (40_008_602_048, 40_033_602_047), (s, e)
    for bad, why in ((_synthetic_hdf5(5, 300, signed=False), "unsigned"),
                     (_synthetic_hdf5(5, 300, filtered=True), "filtered"),
                     (_synthetic_hdf5(5, 300, chunked=True), "chunked"),
                     (_synthetic_hdf5(5, 300, eof=7), "wrong eof")):
        try:
            parse_traces_dataset(bad, 0x800 + 1500)
        except ValueError:
            pass
        else:
            raise AssertionError(f"parser accepted {why} header")
    good = bytes(((k * 37) % 230 - 110) & 0xFF for k in range(ROW_LEN))
    st = check_trace(good, "good")
    assert st["distinct_values"] == 230 and st["min"] == -110 and st["max"] == 119, st
    for bad, why in ((bytes(ROW_LEN), "all-zero"), (bytes([1, 2] * (ROW_LEN // 2)), "2-valued"),
                     (b"\x80" * (ROW_LEN // 2) + good[: ROW_LEN // 2], "saturated"),
                     (good[:-1], "short")):
        try:
            check_trace(bad, why)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted {why} trace")
    print("selftest=ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("plan")
    sub.add_parser("selftest")
    p = sub.add_parser("check-header")
    p.add_argument("--header", type=Path, required=True)
    p.add_argument("--file", type=int, choices=sorted(FILES), required=True)
    p = sub.add_parser("block-range")
    p.add_argument("--address", type=int, required=True)
    p = sub.add_parser("check-block")
    p.add_argument("--block", type=Path, required=True)
    p.add_argument("--file", type=int, choices=sorted(FILES), required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-root", type=Path, required=True)
        if name == "verify":
            p.add_argument("--manifest", type=Path, required=True)
    args = ap.parse_args()
    {"plan": cmd_plan, "selftest": cmd_selftest, "check-header": cmd_check_header,
     "block-range": cmd_block_range, "check-block": cmd_check_block,
     "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    try:
        main()
    except ValueError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)
