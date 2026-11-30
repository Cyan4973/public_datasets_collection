#!/usr/bin/env python3
"""Decode Roche/454 SFF (Standard Flowgram Format) v1 files to raw flowgram matrices.

Only the per-read flowgram arrays are kept: number_of_flows big-endian uint16
values per read (flowgram_format_code 1 = 100 x estimated homopolymer length).
Read names, bases, qualities, flow indices, clip points and the index block are
parsed for structural validation only and never emitted.

Subcommands:
  selftest   decode a synthetic SFF written by this script and compare
  build      decode the pinned downloads into samples + samples.jsonl
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
import struct
import sys
import tempfile
from array import array
from pathlib import Path

DATASET_ID = "ena_prjeb2065_454_sff_flowgrams_u16"
SERIES_ID = "sff_flowgram_u16"
NFLOWS = 400
COMMON = struct.Struct(">I4sQIIHHHB")
READ_HDR = struct.Struct(">HHIHHHH")
MAGIC = 0x2E736666


def pad8(n: int) -> int:
    return (n + 7) & ~7


def decode_sff(buf: bytes, stem: str | None = None) -> tuple[dict, bytearray]:
    """Return (header info, big-endian flowgram bytes in [read, flow] order)."""
    if len(buf) < COMMON.size:
        raise ValueError("truncated common header")
    magic, version, index_offset, index_length, nreads, header_len, key_len, nflows, fmt = COMMON.unpack_from(buf, 0)
    if magic != MAGIC or version != b"\x00\x00\x00\x01":
        raise ValueError("not an SFF v1 file")
    if nflows != NFLOWS or fmt != 1:
        raise ValueError(f"unexpected nflows={nflows} format={fmt}")
    if header_len != pad8(COMMON.size + nflows + key_len):
        raise ValueError("bad common header length")
    flow_chars = buf[COMMON.size:COMMON.size + nflows]
    key = buf[COMMON.size + nflows:COMMON.size + nflows + key_len]
    if any(buf[COMMON.size + nflows + key_len:header_len]):
        raise ValueError("nonzero common header padding")
    fbytes = 2 * nflows
    out = bytearray()
    pos = header_len
    index_end = index_offset + pad8(index_length) if index_length else index_offset
    name_mismatch = 0
    max_flow_reach = 0
    for _ in range(nreads):
        if index_length and pos == index_offset:
            pos = index_end
        rhl, nlen, nbases, cql, cqr, cal, car = READ_HDR.unpack_from(buf, pos)
        if rhl != pad8(READ_HDR.size + nlen):
            raise ValueError(f"bad read header length at offset {pos}")
        if cqr > nbases or car > nbases:
            raise ValueError(f"clip point beyond read length at offset {pos}")
        if stem is not None and buf[pos + 16:pos + 16 + nlen][: len(stem)] != stem.encode():
            name_mismatch += 1
        data = pos + rhl
        data_len = fbytes + 3 * nbases
        end = data + pad8(data_len)
        if end > len(buf):
            raise ValueError("read record runs past end of file")
        reach = sum(buf[data + fbytes:data + fbytes + nbases])
        if reach > nflows:
            raise ValueError(f"flow_index_per_base exceeds number of flows at offset {pos}")
        if reach > max_flow_reach:
            max_flow_reach = reach
        if any(buf[data + data_len:end]):
            raise ValueError(f"nonzero read padding at offset {pos}")
        out += buf[data:data + fbytes]
        pos = end
    if index_length and pos == index_offset:
        pos = index_end
    if index_length and index_offset + index_length != len(buf):
        raise ValueError("index block is not the file tail")
    if pos != pad8(len(buf)) and pos != len(buf):
        raise ValueError(f"trailing bytes after reads: pos={pos} size={len(buf)}")
    info = {
        "number_of_reads": nreads,
        "number_of_flows": nflows,
        "flowgram_format_code": fmt,
        "flow_chars_head": flow_chars[:8].decode("ascii"),
        "key_sequence": key.decode("ascii"),
        "index_offset": index_offset,
        "index_length": index_length,
        "read_name_prefix_mismatches": name_mismatch,
        "max_flow_reach": max_flow_reach,
    }
    return info, out


def be_to_le(be: bytearray) -> bytes:
    values = array("H")
    values.frombytes(bytes(be))
    if sys.byteorder == "big":
        return values.tobytes()
    values.byteswap()
    return values.tobytes()


# ---------------------------------------------------------------- selftest

def synth_sff(reads: list[tuple[str, list[int], str]], with_index: bool) -> bytes:
    key = b"TCAG"
    flow_chars = b"TACG" * 100
    header_len = pad8(COMMON.size + NFLOWS + len(key))
    body = bytearray()
    for name, flows, bases in reads:
        nb = len(bases)
        rh = READ_HDR.pack(pad8(16 + len(name)), len(name), nb, 5, nb, 0, 0) + name.encode()
        rh += b"\0" * (pad8(len(rh)) - len(rh))
        fi = bytes([1] * nb)
        q = bytes([30] * nb)
        data = struct.pack(f">{NFLOWS}H", *flows) + fi + bases.encode() + q
        data += b"\0" * (pad8(len(data)) - len(data))
        body += rh + data
    index = b".mft1.00" + b"\x00" * 13 if with_index else b""
    index_offset = header_len + len(body) if with_index else 0
    hdr = COMMON.pack(MAGIC, b"\0\0\0\1", index_offset, len(index), len(reads), header_len, len(key), NFLOWS, 1)
    hdr += flow_chars + key
    hdr += b"\0" * (header_len - len(hdr))
    return bytes(hdr + body + index)


def selftest() -> None:
    rng = random.Random(2065)
    reads = []
    expected = []
    for i in range(37):
        flows = [rng.choice([rng.randint(0, 40), rng.randint(80, 120), rng.randint(180, 230), rng.randint(0, 65535)])
                 for _ in range(NFLOWS)]
        nb = rng.randint(0, 120)
        bases = "".join(rng.choice("ACGT") for _ in range(nb))
        name = f"SYNTH0101{i:05d}"[: rng.choice([14, 9, 21])]
        reads.append((name, flows, bases))
        expected.extend(flows)
    expected_le = array("H", expected)
    if sys.byteorder == "big":
        expected_le.byteswap()
    for with_index in (False, True):
        blob = synth_sff(reads, with_index)
        info, be = decode_sff(blob, stem="SYNTH0101")
        le = be_to_le(be)
        assert info["number_of_reads"] == 37 and len(le) == 37 * NFLOWS * 2
        assert le == expected_le.tobytes(), "flowgram mismatch"
        # independent struct-based check of a few values
        for r in (0, 18, 36):
            for f in (0, 199, 399):
                got = struct.unpack_from("<H", le, 2 * (r * NFLOWS + f))[0]
                assert got == reads[r][1][f]
        # corrupted magic must be rejected
        bad = b"XXXX" + blob[4:]
        try:
            decode_sff(bad)
        except ValueError:
            pass
        else:
            raise AssertionError("bad magic accepted")
        # wrong number of flows must be rejected
        bad = bytearray(blob)
        struct.pack_into(">H", bad, 28, 800)
        try:
            decode_sff(bytes(bad))
        except ValueError:
            pass
        else:
            raise AssertionError("wrong flow count accepted")
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "s.sff"
        p.write_bytes(synth_sff(reads, True))
        info, be = decode_sff(p.read_bytes(), stem="SYNTH0101")
        assert be_to_le(be) == expected_le.tobytes()
    print("selftest ok: synthetic SFF (with and without index) decoded byte-exact; bad magic/flows rejected")


# ---------------------------------------------------------------- build

def load_sources(path: Path) -> list[dict]:
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle, delimiter="\t"))


def md5_bytes(blob: bytes) -> str:
    return hashlib.md5(blob).hexdigest()


def build(data_root: Path, sources_path: Path) -> None:
    sources = load_sources(sources_path)
    download_dir = data_root / "downloads" / DATASET_ID
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for d in (sample_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in sample_dir.glob("*.bin"):
        stale.unlink()
    rows = []
    stats = []
    for i, src in enumerate(sources, 1):
        path = download_dir / src["sff_file"]
        blob = path.read_bytes()
        if len(blob) != int(src["submitted_bytes"]) or md5_bytes(blob) != src["submitted_md5"].lower():
            raise SystemExit(f"{src['sff_file']}: local file does not match pinned size/md5; rerun download.sh")
        stem = src["sff_file"][:-4]
        info, be = decode_sff(blob, stem=stem)
        del blob
        if info["number_of_reads"] != int(src["number_of_reads"]):
            raise SystemExit(f"{stem}: read count drift")
        if info["read_name_prefix_mismatches"]:
            raise SystemExit(f"{stem}: {info['read_name_prefix_mismatches']} read names lack the region prefix")
        if info["key_sequence"] != "TCAG" or info["flow_chars_head"] != "TACGTACG":
            raise SystemExit(f"{stem}: unexpected key/flow order")
        le = be_to_le(be)
        del be
        values = array("H")
        values.frombytes(le)
        if sys.byteorder == "big":
            values.byteswap()
        vmin, vmax = min(values), max(values)
        if vmin == vmax:
            raise SystemExit(f"{stem}: constant flowgram matrix")
        out = sample_dir / f"{stem}.bin"
        out.write_bytes(le)
        rel = out.relative_to(data_root).as_posix()
        nvals = len(values)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(le),
            "value_count": nvals,
            "shape": [info["number_of_reads"], NFLOWS],
            "axes": ["read", "flow"],
            "source_file": src["sff_file"],
            "run_accession": src["run_accession"],
            "library_name": src["library_name"],
            "sample_accession": src["sample_accession"],
            "source_md5": src["submitted_md5"],
            "min": vmin,
            "max": vmax,
            "sha256": hashlib.sha256(le).hexdigest(),
        }
        rows.append(row)
        near100 = sum(1 for v in values[::97] if abs(v - 100 * round(v / 100)) <= 15)
        stats.append({**info, "sff_file": src["sff_file"], "min": vmin, "max": vmax,
                      "sampled_frac_within_15_of_multiple_of_100": round(near100 / len(values[::97]), 4)})
        print(f"[{i}/{len(sources)}] {stem}: reads={info['number_of_reads']} values={nvals} "
              f"range={vmin}..{vmax} max_flow_reach={info['max_flow_reach']}")
    rows.sort(key=lambda r: r["sample_path"])
    with (index_dir / "samples.jsonl").open("w") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    (filtered_dir / "build_stats.json").write_text(json.dumps(
        {"samples": len(rows), "total_size_bytes": total,
         "total_values": sum(r["value_count"] for r in rows), "files": stats}, indent=2) + "\n")
    print(f"build complete samples={len(rows)} total_size_bytes={total}")


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    b = sub.add_parser("build")
    b.add_argument("--data-root", type=Path, required=True)
    b.add_argument("--sources", type=Path, required=True)
    args = parser.parse_args()
    if args.cmd == "selftest":
        selftest()
    else:
        selftest()
        build(args.data_root, args.sources)


if __name__ == "__main__":
    main()
