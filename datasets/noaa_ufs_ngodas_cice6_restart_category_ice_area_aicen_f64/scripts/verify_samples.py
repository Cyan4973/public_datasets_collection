#!/usr/bin/env python3
"""Independent verifier for the NG-GODAS CICE6 aicen float64 samples.

Shares no code with cice_tool.py. For every pinned member it re-reads the
downloaded prefix, re-parses the ZIP local header and the netCDF-3 header
with its own reader, re-inflates aicen, byte-swaps with struct, and requires
byte equality with the emitted sample. It then recomputes the statistics,
checks the sample index and the manifest totals, and rejects degenerate
output (NaN, values outside [0,1], category sums > 1, constant samples,
non-zero fraction outside a plausible sea-ice band, duplicate samples).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "noaa_ufs_ngodas_cice6_restart_category_ice_area_aicen_f64"
SERIES_ID = "cice6_aicen_category_ice_area_fraction_f64"
N = 5 * 320 * 360
PLANE = 320 * 360
EXPECTED = 116
EXPECTED_PER_YEAR = {"1979": 12, "1980": 12, "1985": 12, "1990": 12, "1995": 12,
                     "2000": 12, "2005": 12, "2010": 12, "2015": 12, "2019": 8}
NONZERO_BAND = (0.08, 0.30)
REQUIRED_INDEX = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                  "element_size_bytes", "sample_size_bytes", "value_count"]

errors: list[str] = []


def err(msg: str) -> None:
    errors.append(msg)
    print("ERROR:", msg)


class Reader:
    def __init__(self, buf: bytes):
        self.buf, self.pos = buf, 0

    def u4(self) -> int:
        if self.pos + 4 > len(self.buf):
            raise EOFError
        v = int.from_bytes(self.buf[self.pos:self.pos + 4], "big")
        self.pos += 4
        return v

    def u8(self) -> int:
        if self.pos + 8 > len(self.buf):
            raise EOFError
        v = int.from_bytes(self.buf[self.pos:self.pos + 8], "big")
        self.pos += 8
        return v

    def skip_padded(self, n: int) -> bytes:
        padded = n + (-n % 4)
        if self.pos + padded > len(self.buf):
            raise EOFError
        b = self.buf[self.pos:self.pos + n]
        self.pos += padded
        return b

    def string(self) -> str:
        return self.skip_padded(self.u4()).decode()


SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 4, 6: 8}


def read_attr_list(r: Reader) -> dict:
    r.u4()
    out = {}
    for _ in range(r.u4()):
        key = r.string()
        typ, cnt = r.u4(), r.u4()
        raw = r.skip_padded(SIZES[typ] * cnt)
        if typ == 4:
            out[key] = [int.from_bytes(raw[i:i + 4], "big", signed=True) for i in range(0, len(raw), 4)]
        else:
            out[key] = raw
    return out


def nc_locate(buf: bytes) -> dict:
    """Return aicen placement and header facts; raises EOFError if buf too short."""
    r = Reader(buf)
    magic = r.skip_padded(4)
    if magic not in (b"CDF\x01", b"CDF\x02"):
        raise ValueError(f"magic {magic!r}")
    wide = magic[3] == 2
    r.u4()  # numrecs
    r.u4()
    dim_names, dim_lens = [], []
    for _ in range(r.u4()):
        dim_names.append(r.string())
        dim_lens.append(r.u4())
    gatt = read_attr_list(r)
    r.u4()
    found = None
    for _ in range(r.u4()):
        name = r.string()
        dimids = [r.u4() for _ in range(r.u4())]
        read_attr_list(r)
        typ, vsize = r.u4(), r.u4()
        begin = r.u8() if wide else r.u4()
        if name == "aicen":
            found = {"dims": [(dim_names[i], dim_lens[i]) for i in dimids], "type": typ,
                     "vsize": vsize, "begin": begin}
    if found is None:
        raise ValueError("aicen not found")
    found["gatt"] = gatt
    found["header_end"] = r.pos
    found["cdf"] = magic[3]
    return found


def inflate_aicen(prefix: bytes, member: str) -> tuple[bytes, dict]:
    if prefix[:4] != b"PK\x03\x04":
        raise ValueError("no local header")
    method = int.from_bytes(prefix[8:10], "little")
    nlen = int.from_bytes(prefix[26:28], "little")
    xlen = int.from_bytes(prefix[28:30], "little")
    if prefix[30:30 + nlen].decode() != member or method != 8:
        raise ValueError("local header mismatch")
    stream = zlib.decompressobj(wbits=-15)
    data = stream.decompress(prefix[30 + nlen + xlen:], 32_000_000)  # bounded output
    info = nc_locate(data)
    end = info["begin"] + info["vsize"]
    if len(data) < end:
        raise ValueError(f"prefix inflates to {len(data)} < {end}")
    return data[info["begin"]:end], info


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--expected", type=int, default=EXPECTED)
    args = ap.parse_args()
    data = Path(args.data_dir)
    recipe = Path(args.recipe_dir)
    lines = (recipe / "members.tsv").read_text().splitlines()
    cols = lines[0].split("\t")
    members = [dict(zip(cols, ln.split("\t"))) for ln in lines[1:] if ln]
    if len(members) != args.expected:
        err(f"members.tsv has {len(members)} rows, expected {args.expected}")
    if args.expected == EXPECTED:
        per_year: dict[str, int] = {}
        for m in members:
            per_year[m["year"]] = per_year.get(m["year"], 0) + 1
        if per_year != EXPECTED_PER_YEAR:
            err(f"per-year member counts {per_year}")
    index_path = data / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in index_path.read_text().splitlines() if x.strip()]
    by_member = {r.get("source_member"): r for r in rows}
    if len(rows) != len(members) or len(by_member) != len(rows):
        err(f"index rows {len(rows)} vs members {len(members)}")
    sample_dir = data / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if len(on_disk) != len(members):
        err(f"{len(on_disk)} files in {sample_dir}, expected {len(members)}")
    digests = set()
    total_bytes = 0
    zero_shares = []
    for m in members:
        row = by_member.get(m["member"])
        if row is None:
            err(f"no index row for {m['member']}")
            continue
        for k in REQUIRED_INDEX:
            if k not in row:
                err(f"{m['member']}: index lacks {k}")
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 64,
                  "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": N * 8,
                  "value_count": N, "float_format": "ieee754"}
        for k, v in expect.items():
            if row.get(k) != v:
                err(f"{m['member']}: index {k}={row.get(k)!r} != {v!r}")
        want_name = f"aicen_{m['year']}-{m['month']}-01T12.f64le.bin"
        if row["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{want_name}":
            err(f"{m['member']}: sample_path {row['sample_path']}")
        sample = (data / row["sample_path"]).read_bytes()
        total_bytes += len(sample)
        prefix = (data / "downloads" / DATASET_ID / "prefixes" / m["year"]
                  / (m["member"].rsplit("/", 1)[1] + ".zprefix")).read_bytes()
        try:
            be, info = inflate_aicen(prefix, m["member"])
        except (ValueError, EOFError) as exc:
            err(f"{m['member']}: {exc}")
            continue
        if [d for d in info["dims"]] != [("ncat", 5), ("nj", 320), ("ni", 360)] or info["type"] != 6 \
                or info["vsize"] != N * 8:
            err(f"{m['member']}: aicen layout {info['dims']} type {info['type']} vsize {info['vsize']}")
        g = info["gatt"]
        if g.get("month") != [int(m["month"])] or g.get("mday") != [1] or g.get("sec") != [43200]:
            err(f"{m['member']}: restart time attrs {g.get('month')} {g.get('mday')} {g.get('sec')}")
        if row.get("nc_begin") != info["begin"]:
            err(f"{m['member']}: index nc_begin {row.get('nc_begin')} != header {info['begin']}")
        values = struct.unpack(f">{N}d", be)
        rederived = struct.pack(f"<{N}d", *values)
        if rederived != sample:
            err(f"{m['member']}: sample bytes differ from re-derived aicen")
            continue
        if any(not (0.0 <= v <= 1.0) for v in values):
            err(f"{m['member']}: value outside [0,1] or NaN")
        nz = sum(1 for v in values if v != 0.0)
        share = nz / N
        if not NONZERO_BAND[0] <= share <= NONZERO_BAND[1]:
            err(f"{m['member']}: non-zero share {share:.4f} outside {NONZERO_BAND}")
        zero_shares.append(1 - share)
        csum = max(sum(values[c * PLANE + i] for c in range(5)) for i in range(PLANE))
        if csum > 1.0 + 1e-9:
            err(f"{m['member']}: category sum {csum}")
        if min(values) == max(values):
            err(f"{m['member']}: constant sample")
        for c in range(5):
            if not any(values[c * PLANE:(c + 1) * PLANE]):
                err(f"{m['member']}: thickness category {c + 1} entirely zero")
        if row.get("min") != min(values) or row.get("max") != max(values):
            err(f"{m['member']}: index min/max mismatch")
        dg = hashlib.sha256(sample).hexdigest()
        if row.get("sha256") != dg:
            err(f"{m['member']}: index sha256 mismatch")
        if dg in digests:
            err(f"{m['member']}: duplicate sample content")
        digests.add(dg)
        print(f"ok {want_name} cdf={info['cdf']} begin={info['begin']} zero_share={1 - share:.4f} "
              f"max={max(values)!r} max_cat_sum={csum!r}")
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    prim = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        err("manifest must declare exactly one primary series " + SERIES_ID)
    elif args.expected == EXPECTED:
        if prim[0]["sample_count"] != len(rows) or prim[0]["total_size_bytes"] != total_bytes:
            err(f"manifest sample_count/total_size_bytes {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} "
                f"!= realized {len(rows)}/{total_bytes}")
    if zero_shares:
        print(f"zero_share min={min(zero_shares):.4f} max={max(zero_shares):.4f} "
              f"mean={sum(zero_shares) / len(zero_shares):.4f}")
    print(f"samples={len(rows)} total_bytes={total_bytes} errors={len(errors)}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
