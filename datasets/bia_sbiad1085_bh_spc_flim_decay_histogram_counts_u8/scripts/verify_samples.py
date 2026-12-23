#!/usr/bin/env python3
"""Independent verification of the S-BIAD1085 decay-histogram samples.

Does not import the build's parser. Re-reads each downloaded .sdt prefix with
its own fixed-offset reads, re-inflates data block 0 (streamed), and checks
that every uint16 count is <= 255 and that its low byte equals the emitted
uint8 sample byte-for-byte. Re-applies the build's drop policy (any count >
255 -> whole file dropped; constant or zero share > 0.995 -> dropped) and checks the index, the
manifest totals and non-degeneracy (decay structure along micro-time).
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "bia_sbiad1085_bh_spc_flim_decay_histogram_counts_u8"
SERIES_ID = "spc160_nadh_decay_histogram_counts_u8"
N_T = 256
N_VALUES = 512 * 512 * 256
MAX_ZERO_SHARE = 0.995


def die(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def u16(b, o): return struct.unpack_from("<H", b, o)[0]
def i16(b, o): return struct.unpack_from("<h", b, o)[0]
def i32(b, o): return struct.unpack_from("<i", b, o)[0]
def u32(b, o): return struct.unpack_from("<I", b, o)[0]


def locate_block0(buf: bytes, name: str) -> tuple[int, int, int]:
    """Return (payload_offset, compressed_size, crc32) of block 0's deflate member."""
    setup_offs, setup_len = i32(buf, 8), u16(buf, 12)
    setup = buf[setup_offs:setup_offs + setup_len].decode("latin-1")
    want = {"SP_MODE": "13", "SP_ADC_RE": "256", "SP_IMG_X": "512", "SP_IMG_Y": "512",
            "SP_TAC_R": "5.0033574e-08", "SP_TAC_G": "4", "SP_COL_T": "2"}
    for k, v in want.items():
        m = re.search(r"#SP \[%s,\w,([^\]]*)\]" % k, setup)
        if not m or m.group(1) != v:
            die(f"{name}: setup {k}={m.group(1) if m else None}")
    if u16(buf, 18) != 2 or u32(buf, 20) != 2 * N_VALUES:
        die(f"{name}: block count/length")
    b0 = i32(buf, 14)
    if i16(buf, b0) != 0 or u16(buf, b0 + 10) != 0x1069 or i16(buf, b0 + 12) != 0 or u32(buf, b0 + 18) != 2 * N_VALUES:
        die(f"{name}: block 0 header")
    data_offs, next_offs = i32(buf, b0 + 2), i32(buf, b0 + 6)
    if next_offs != len(buf):
        die(f"{name}: prefix length {len(buf)} != block-1 offset {next_offs}")
    if buf[data_offs:data_offs + 4] != b"PK\x03\x04" or u16(buf, data_offs + 8) != 8:
        die(f"{name}: block 0 is not a deflate PK member")
    crc, csize, usize = u32(buf, data_offs + 14), u32(buf, data_offs + 18), u32(buf, data_offs + 22)
    nlen, elen = u16(buf, data_offs + 26), u16(buf, data_offs + 28)
    if usize != 2 * N_VALUES or buf[data_offs + 30:data_offs + 30 + nlen] != b"data_block":
        die(f"{name}: PK member size/name")
    return data_offs + 30 + nlen + elen, csize, crc


def main() -> int:
    recipe_dir = Path(sys.argv[1])
    data_root = Path(sys.argv[2])
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    with (recipe_dir / "scripts" / "selection.tsv").open(newline="", encoding="utf-8") as fh:
        selection = list(csv.DictReader((l for l in fh if not l.startswith("#")), delimiter="\t"))
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_file = {Path(r["source_file"]).name: r for r in index}
    series_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in series_dir.iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in index):
        die("sample files on disk differ from index")

    emitted, dropped = 0, 0
    total_bytes = 0
    for row in selection:
        name = row["file_name"]
        stem = name[:-4]
        buf = (data_root / "downloads" / DATASET_ID / "sdt" / f"{stem}.block0.sdtprefix").read_bytes()
        if len(buf) != int(row["block0_end"]):
            die(f"{name}: prefix size")
        if row["range_sha256"] != "-" and hashlib.sha256(buf).hexdigest() != row["range_sha256"]:
            die(f"{name}: pinned SHA-256")
        poff, csize, crc = locate_block0(buf, name)
        d = zlib.decompressobj(-15)
        chunks, run_crc = [], 0
        view = memoryview(buf)[poff:poff + csize]
        for i in range(0, csize, 1 << 22):
            out = d.decompress(view[i:i + (1 << 22)])
            run_crc = zlib.crc32(out, run_crc)
            chunks.append(out)
        tail = d.flush()
        run_crc = zlib.crc32(tail, run_crc)
        chunks.append(tail)
        raw = b"".join(chunks)
        del chunks
        if len(raw) != 2 * N_VALUES or run_crc != crc:
            die(f"{name}: inflate size/CRC")
        high = raw[1::2]
        over = len(high) - high.count(0)
        rec = by_file.get(name)
        if over:
            if rec is not None:
                die(f"{name}: has {over} counts > 255 but was emitted")
            dropped += 1
            print(f"{stem}: correctly dropped ({over} counts > 255)")
            continue
        low = raw[0::2]
        if rec is None:
            if low.count(low[0]) == len(low) or low.count(0) / len(low) > MAX_ZERO_SHARE:
                dropped += 1
                print(f"{stem}: correctly dropped (constant or zero share > {MAX_ZERO_SHARE})")
                continue
            die(f"{name}: conforming file missing from index")
        sample = (data_root / rec["sample_path"]).read_bytes()
        if sample != low:
            die(f"{name}: sample bytes differ from re-derived low bytes")
        for k, v in (("numeric_kind", "uint"), ("bit_width", 8), ("endianness", "little"),
                     ("element_size_bytes", 1), ("value_count", N_VALUES), ("sample_size_bytes", N_VALUES),
                     ("dataset_id", DATASET_ID), ("series_id", SERIES_ID)):
            if rec.get(k) != v:
                die(f"{name}: index {k}={rec.get(k)!r}")
        mx = max(sample)
        zero = sample.count(0) / len(sample)
        if rec["max"] != mx or abs(rec["zero_share"] - zero) > 1e-6:
            die(f"{name}: index max/zero_share disagree")
        if mx == min(sample) or zero > MAX_ZERO_SHARE:
            die(f"{name}: degenerate cube (max={mx}, zero_share={zero:.4f})")
        # decay structure: photons concentrated after a rising edge, not flat in micro-time
        decay = [sum(sample[t::N_T]) for t in range(N_T)]
        peak = max(range(N_T), key=decay.__getitem__)
        first_q = sum(decay[:16]) / 16
        late = sum(decay[200:216]) / 16
        if not (16 <= peak <= 160) or not decay[peak] > 3 * max(first_q, late, 1):
            die(f"{name}: no TCSPC decay shape (peak bin {peak}, peak {decay[peak]}, pre {first_q:.1f}, late {late:.1f})")
        print(f"{stem}: ok max={mx} zero_share={zero:.4f} peak_bin={peak} peak/late={decay[peak] / max(late, 1):.1f}")
        emitted += 1
        total_bytes += len(sample)

    if emitted != len(index):
        die(f"emitted {emitted} != index rows {len(index)}")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        die("manifest series")
    s = series[0]
    if s["sample_count"] != emitted or s["total_size_bytes"] != total_bytes:
        die(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
            f"!= realized {emitted}/{total_bytes}")
    if total_bytes > 1_000_000_000 or emitted < 8:
        die("size/count bounds")
    if len({r["sample_sha256"] for r in index}) != emitted:
        die("duplicate samples")
    print(f"verify_summary emitted={emitted} dropped={dropped} total_bytes={total_bytes}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
