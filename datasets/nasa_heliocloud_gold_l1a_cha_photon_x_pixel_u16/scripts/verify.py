#!/usr/bin/env python3
"""Independent verification of the GOLD L1A CHA Event_X samples.

Shares only the generic structure walk with the build (h5lite.H5File: object
header messages and the root group's link table). Everything else is
re-implemented here on a different code path: dataspace/datatype/layout/filter
message decoding, the v1 chunk B-tree walk, inflate, an arithmetic (struct-
based) unshuffle, the regime test, the photon-count cross-check against the
per-packet Total_Packet_Events, the missing-value policy, and the scope and
degeneracy checks. Every sample is re-derived and byte-compared.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import h5lite  # noqa: E402  (generic structure walk only)

DATASET_ID = "nasa_heliocloud_gold_l1a_cha_photon_x_pixel_u16"
SERIES_ID = "gold_cha_event_x_pixel_u16"
MIN_SAMPLES = 100
MIN_YEARS = 6          # 2021..2026
MIN_DISTINCT = 500     # per sample: a multi-line FUV spectrum spans >1,000 addresses
MAX_MODE_SHARE = 0.5   # the X=0 pile is 1-15% of a disk-scan minute


def u(buf: bytes, pos: int, n: int) -> int:
    return int.from_bytes(buf[pos:pos + n], "little")


class Var:
    """Minimal independent decoder of one netCDF4 variable's object header."""

    def __init__(self, f: h5lite.H5File, addr: int):
        self.f = f
        self.shape: tuple[int, ...] = ()
        self.dtype = None
        self.layout = None
        self.filters: list[tuple[int, list[int]]] = []
        for mtype, _flags, p in f.messages(addr):
            if mtype == 0x01:
                ver, rank = p[0], p[1]
                if ver == 2 and p[3] == 0:
                    self.shape = ()
                elif ver == 2 and p[3] == 2:
                    self.shape = (0,)
                else:
                    off = 4 if ver == 2 else 8
                    self.shape = tuple(u(p, off + 8 * i, 8) for i in range(rank))
            elif mtype == 0x03:
                self.dtype = (p[0] & 0x0F, p[1], u(p, 4, 4))
            elif mtype == 0x08:
                if p[0] != 3:
                    raise SystemExit("layout version != 3")
                if p[1] == 1:
                    self.layout = ("contig", u(p, 2, 8), u(p, 10, 8))
                elif p[1] == 2:
                    rank = p[2]
                    self.layout = ("chunk", u(p, 3, 8), tuple(u(p, 11 + 4 * i, 4) for i in range(rank)))
                else:
                    raise SystemExit(f"layout class {p[1]}")
            elif mtype == 0x0B:
                ver, count = p[0], p[1]
                pos = 8 if ver == 1 else 2
                for _ in range(count):
                    fid = u(p, pos, 2)
                    if ver == 1:
                        nlen, nval = u(p, pos + 2, 2), u(p, pos + 6, 2)
                        pos += 8 + ((nlen + 7) // 8) * 8
                    else:
                        nlen = 0
                        pos += 2
                        if fid >= 256:
                            nlen = u(p, pos, 2)
                            pos += 2
                        nval = u(p, pos + 2, 2)
                        pos += 4 + nlen
                    vals = [u(p, pos + 4 * i, 4) for i in range(nval)]
                    pos += 4 * nval + (4 if ver == 1 and nval % 2 else 0)
                    self.filters.append((fid, vals))

    def data(self) -> tuple[bytes, int, bool]:
        klass, bits0, size = self.dtype
        if klass not in (0, 1) or bits0 & 1:
            raise SystemExit("non little-endian numeric variable")
        total = 1
        for s in self.shape:
            total *= s
        raw = self.f.raw
        if self.layout[0] == "contig":
            _, addr, nbytes = self.layout
            if nbytes != total * size:
                raise SystemExit("contiguous size mismatch")
            return raw[addr:addr + nbytes], size, bool(bits0 & 0x08)
        _, btree, cdims = self.layout
        if total == 0:
            return b"", size, bool(bits0 & 0x08)
        clen = cdims[0]
        chunks: dict[int, bytes] = {}

        def walk(node: int) -> None:
            if raw[node:node + 4] != b"TREE" or raw[node + 4] != 1:
                raise SystemExit("bad chunk B-tree node")
            level, used = raw[node + 5], u(raw, node + 6, 2)
            rank = len(cdims)
            ksz = 8 + 8 * rank
            pos = node + 24
            for _ in range(used):
                csize, mask = u(raw, pos, 4), u(raw, pos + 4, 4)
                off0 = u(raw, pos + 8, 8)
                child = u(raw, pos + ksz, 8)
                if level:
                    walk(child)
                else:
                    buf = raw[child:child + csize]
                    for k in reversed(range(len(self.filters))):
                        if mask >> k & 1:
                            continue
                        fid, vals = self.filters[k]
                        if fid == 1:
                            buf = zlib.decompress(buf)
                        elif fid == 2:
                            buf = unshuffle_arith(buf, vals[0] if vals else size)
                        else:
                            raise SystemExit(f"filter {fid}")
                    if off0 % clen or off0 in chunks:
                        raise SystemExit("irregular chunk offset")
                    chunks[off0] = buf
                pos += ksz + 8

        walk(btree)
        expect = list(range(0, total, clen))
        if sorted(chunks) != expect:
            raise SystemExit("chunk set does not tile the dataspace")
        out = b"".join(chunks[o] for o in expect)
        if len(out) != len(expect) * clen * size:
            raise SystemExit("decoded chunk size mismatch")
        return out[:total * size], size, bool(bits0 & 0x08)


def unshuffle_arith(buf: bytes, size: int) -> bytes:
    """Unshuffle by gathering lanes per element (different algorithm from the build's slicing)."""
    n = len(buf) // size
    lanes = [buf[k * n:(k + 1) * n] for k in range(size)]
    body = bytes(b for i in range(n) for b in (lanes[k][i] for k in range(size)))
    return body + buf[n * size:]


def ints(f: h5lite.H5File, links: dict, name: str) -> list[int]:
    data, size, signed = Var(f, links[name]).data()
    return [int.from_bytes(data[i:i + size], "little", signed=signed) for i in range(0, len(data), size)]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data = Path(args.data_dir)
    recipe = Path(args.recipe_dir)
    rows = list(csv.DictReader(open(recipe / "sources.tsv", newline=""), delimiter="\t"))
    index = [json.loads(line) for line in open(data / "index" / DATASET_ID / "samples.jsonl", encoding="utf-8")]
    by_src = {r["source_file"]: r for r in index}
    if len(by_src) != len(index):
        raise SystemExit("duplicate source files in index")
    sample_dir = data / "samples" / DATASET_ID / SERIES_ID
    on_disk = {p.name for p in sample_dir.iterdir()}

    expected_names = set()
    kept = excluded = 0
    years = set()
    total_values = total_bytes = 0
    for row in rows:
        raw = (data / "downloads" / DATASET_ID / "nc" / row["filename"]).read_bytes()
        if hashlib.md5(raw).hexdigest() != row["md5_etag"]:
            raise SystemExit(f"{row['filename']}: MD5 mismatch")
        f = h5lite.H5File(raw)
        links = f.links(f.root_addr)
        regime = (ints(f, links, "Channel_ID") == [0]
                  and set(ints(f, links, "Obs_Type")) == {1}
                  and set(ints(f, links, "Slit_Position")) == {6})
        if not regime:
            excluded += 1
            if row["filename"] in by_src:
                raise SystemExit(f"{row['filename']}: outside the disk-scan regime but emitted")
            continue
        if row["filename"] not in by_src:
            raise SystemExit(f"{row['filename']}: disk-scan minute missing from the index")
        kept += 1
        xv = Var(f, links["Event_X"])
        if xv.dtype != (0, 0, 2) or xv.layout[0] != "chunk" or [fid for fid, _ in xv.filters] != [2, 1]:
            raise SystemExit(f"{row['filename']}: Event_X is not shuffle+deflate chunked uint16")
        xbytes, _, _ = xv.data()
        n = len(xbytes) // 2
        if n != xv.shape[0] or n != sum(ints(f, links, "Total_Packet_Events")):
            raise SystemExit(f"{row['filename']}: photon count disagrees with dataspace / packet totals")
        x = struct.unpack(f"<{n}H", xbytes)
        if 65535 in x or max(x) > 4095:
            raise SystemExit(f"{row['filename']}: fill or out-of-range X address")
        hist: dict[int, int] = {}
        for v in x:
            hist[v] = hist.get(v, 0) + 1
        if len(hist) < MIN_DISTINCT or max(hist.values()) > MAX_MODE_SHARE * n:
            raise SystemExit(f"{row['filename']}: degenerate X distribution")
        r = by_src[row["filename"]]
        sample_path = data / r["sample_path"]
        if sample_path.read_bytes() != xbytes:
            raise SystemExit(f"{row['filename']}: sample bytes differ from the re-derived Event_X")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": 2 * n, "value_count": n,
                "min": min(x), "max": max(x), "x0_count": hist.get(0, 0), "distinct_values": len(hist)}
        for k, v in want.items():
            if r.get(k) != v:
                raise SystemExit(f"{row['filename']}: index field {k}={r.get(k)!r}, expected {v!r}")
        if not r["sample_path"].startswith(f"samples/{DATASET_ID}/{SERIES_ID}/"):
            raise SystemExit("sample_path outside the series directory")
        expected_names.add(sample_path.name)
        years.add(row["day"][:4])
        total_values += n
        total_bytes += 2 * n

    if on_disk != expected_names:
        raise SystemExit(f"stray or missing sample files: {sorted(on_disk ^ expected_names)[:5]}")
    if len(index) != kept:
        raise SystemExit("index has rows for unpinned files")
    if kept < MIN_SAMPLES or len(years) < MIN_YEARS:
        raise SystemExit(f"scope too small: {kept} samples, years {sorted(years)}")
    sizes = sorted(r["value_count"] for r in index)
    median = sizes[len(sizes) // 2]
    if median < 1000 or total_bytes > 1_000_000_000:
        raise SystemExit("floor/cap violated")
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID][0]
    if series["sample_count"] != kept or series["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest counts {series['sample_count']}/{series['total_size_bytes']} "
                         f"!= realized {kept}/{total_bytes}")
    print(f"verify_ok samples={kept} excluded={excluded} years={sorted(years)} values={total_values} "
          f"bytes={total_bytes} median_values={median}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
