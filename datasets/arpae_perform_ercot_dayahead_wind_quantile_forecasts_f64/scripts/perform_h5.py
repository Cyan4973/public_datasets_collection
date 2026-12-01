#!/usr/bin/env python3
"""ARPA-E PERFORM ERCOT 2018 day-ahead site-level wind forecasts: HDF5 -> raw f64.

Pure standard-library HDF5 reader restricted to the exact structure NREL used
for the PERFORM forecast files (superblock v0, v1 object headers, symbol-table
root group, chunked v3 layout indexed by a v1 type-1 B-tree, deflate only).
Anything outside that structure is a fatal error, not a best-effort guess.

Subcommands:
  inspect   validate one or more downloaded .h5 files (used by download.sh)
  build     decode every pinned site into one little-endian f64 sample
  verify    independently re-decode and check the samples, index and manifest
  selftest  build synthetic HDF5 files by hand and check accept/reject paths
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import re
import struct
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "arpae_perform_ercot_dayahead_wind_quantile_forecasts_f64"
SERIES_ID = "perform_ercot_da_wind_site_percentiles_f64"
KEY_PREFIX = "ERCOT/2018/Wind/Forecasts/Day-ahead/Site_level/"
KEY_RE = re.compile(re.escape(KEY_PREFIX) + r"(Site_[A-Za-z0-9_.\-]+)_wind_day-ahead_fcst_2018\.h5")
HOURS = 8760
PERCENTILES = 99
VALUES = HOURS * PERCENTILES  # 867,240
SAMPLE_BYTES = VALUES * 8
UNDEF = 0xFFFFFFFFFFFFFFFF
SIGNATURE = b"\x89HDF\r\n\x1a\n"
TIME_START = dt.datetime(2018, 1, 1, tzinfo=dt.timezone.utc)


class H5Error(Exception):
    pass


# --------------------------------------------------------------------------
# HDF5 reader
# --------------------------------------------------------------------------
class H5File:
    def __init__(self, data: bytes):
        self.d = data
        if data[:8] != SIGNATURE:
            raise H5Error("missing HDF5 signature at offset 0")
        sb_version = data[8]
        if sb_version != 0:
            raise H5Error(f"superblock version {sb_version} unsupported (expected 0)")
        self.so = data[13]
        self.sl = data[14]
        if (self.so, self.sl) != (8, 8):
            raise H5Error(f"offset/length sizes {self.so}/{self.sl} unsupported")
        base, _freespace, eof, _driver = struct.unpack_from("<4Q", data, 24)
        if base != 0:
            raise H5Error(f"base address {base} != 0")
        if eof != len(data):
            raise H5Error(f"superblock EOF {eof} != file size {len(data)}")
        # root group symbol table entry at 56
        _name_off, self.root_header = struct.unpack_from("<QQ", data, 56)

    def _check(self, addr: int, size: int) -> None:
        if addr == UNDEF or addr < 0 or addr + size > len(self.d):
            raise H5Error(f"address {addr:#x}+{size} outside file of {len(self.d)} bytes")

    def messages(self, addr: int) -> list[tuple[int, int, bytes]]:
        self._check(addr, 16)
        version, _r, nmsgs, _refc, hsize = struct.unpack_from("<BBHII", self.d, addr)
        if version != 1:
            raise H5Error(f"object header version {version} at {addr:#x} unsupported")
        blocks = [(addr + 16, hsize)]
        out: list[tuple[int, int, bytes]] = []
        while blocks:
            start, size = blocks.pop(0)
            self._check(start, size)
            pos, end = start, start + size
            while pos + 8 <= end:
                mtype, msize, flags = struct.unpack_from("<HHB", self.d, pos)
                body = self.d[pos + 8 : pos + 8 + msize]
                if pos + 8 + msize > end:
                    raise H5Error(f"message at {pos:#x} overruns its header block")
                if mtype == 0x10:  # continuation
                    caddr, clen = struct.unpack_from("<QQ", body, 0)
                    blocks.append((caddr, clen))
                elif mtype != 0:
                    out.append((mtype, flags, body))
                pos += 8 + msize
        if len(out) > nmsgs:
            raise H5Error(f"object header {addr:#x}: {len(out)} messages > declared {nmsgs}")
        return out

    def _heap_name(self, heap_addr: int, offset: int) -> str:
        self._check(heap_addr, 32)
        if self.d[heap_addr : heap_addr + 4] != b"HEAP":
            raise H5Error(f"no local heap signature at {heap_addr:#x}")
        seg_size, _free, seg_addr = struct.unpack_from("<QQQ", self.d, heap_addr + 8)
        if offset >= seg_size:
            raise H5Error("heap name offset outside data segment")
        self._check(seg_addr, seg_size)
        raw = self.d[seg_addr + offset : seg_addr + seg_size]
        end = raw.find(b"\0")
        if end < 0:
            raise H5Error("unterminated heap name")
        return raw[:end].decode("ascii")

    def group_members(self, header_addr: int) -> dict[str, int]:
        stab = [body for mtype, _f, body in self.messages(header_addr) if mtype == 0x11]
        if len(stab) != 1:
            raise H5Error("group has no single symbol-table message")
        btree, heap = struct.unpack_from("<QQ", stab[0], 0)
        members: dict[str, int] = {}
        self._walk_group_btree(btree, heap, members, depth=0)
        return members

    def _walk_group_btree(self, addr: int, heap: int, members: dict[str, int], depth: int) -> None:
        if depth > 16:
            raise H5Error("group B-tree too deep")
        self._check(addr, 24)
        if self.d[addr : addr + 4] != b"TREE" or self.d[addr + 4] != 0:
            raise H5Error(f"no group B-tree node at {addr:#x}")
        level = self.d[addr + 5]
        used = struct.unpack_from("<H", self.d, addr + 6)[0]
        pos = addr + 24 + 8  # skip key 0
        for _ in range(used):
            child = struct.unpack_from("<Q", self.d, pos)[0]
            pos += 16
            if level > 0:
                self._walk_group_btree(child, heap, members, depth + 1)
            else:
                self._read_snod(child, heap, members)

    def _read_snod(self, addr: int, heap: int, members: dict[str, int]) -> None:
        self._check(addr, 8)
        if self.d[addr : addr + 4] != b"SNOD" or self.d[addr + 4] != 1:
            raise H5Error(f"no symbol-table node at {addr:#x}")
        count = struct.unpack_from("<H", self.d, addr + 6)[0]
        self._check(addr + 8, 40 * count)
        for i in range(count):
            name_off, obj = struct.unpack_from("<QQ", self.d, addr + 8 + 40 * i)
            name = self._heap_name(heap, name_off)
            if name in members:
                raise H5Error(f"duplicate group member {name}")
            members[name] = obj

    def dataset(self, header_addr: int) -> dict:
        info: dict = {"filters": [], "dims": None, "dtype": None, "layout": None}
        for mtype, _flags, body in self.messages(header_addr):
            if mtype == 0x01:
                info["dims"], info["maxdims"] = parse_dataspace(body)
            elif mtype == 0x03:
                info["dtype"] = parse_datatype(body)
            elif mtype == 0x0B:
                info["filters"] = parse_filters(body)
            elif mtype == 0x08:
                info["layout"] = parse_layout(body)
        for key in ("dims", "dtype", "layout"):
            if info[key] is None:
                raise H5Error(f"dataset at {header_addr:#x} lacks {key} message")
        return info

    def chunks(self, layout: dict) -> list[dict]:
        out: list[dict] = []
        if layout["btree"] == UNDEF:
            return out
        self._walk_chunk_btree(layout["btree"], len(layout["chunk_dims"]), out, depth=0, expect_level=None)
        return out

    def _walk_chunk_btree(self, addr: int, ndim: int, out: list[dict], depth: int, expect_level) -> None:
        if depth > 16:
            raise H5Error("chunk B-tree too deep")
        self._check(addr, 24)
        if self.d[addr : addr + 4] != b"TREE" or self.d[addr + 4] != 1:
            raise H5Error(f"no raw-data-chunk B-tree node at {addr:#x}")
        level = self.d[addr + 5]
        if expect_level is not None and level != expect_level:
            raise H5Error(f"B-tree node at {addr:#x} has level {level}, expected {expect_level}")
        used = struct.unpack_from("<H", self.d, addr + 6)[0]
        key_size = 8 + 8 * ndim
        self._check(addr + 24, used * (key_size + 8) + key_size)
        pos = addr + 24
        for _ in range(used):
            csize, mask = struct.unpack_from("<II", self.d, pos)
            offsets = struct.unpack_from(f"<{ndim}Q", self.d, pos + 8)
            child = struct.unpack_from("<Q", self.d, pos + key_size)[0]
            pos += key_size + 8
            if level > 0:
                self._walk_chunk_btree(child, ndim, out, depth + 1, level - 1)
            else:
                self._check(child, csize)
                out.append({"size": csize, "mask": mask, "offsets": offsets, "addr": child})


def parse_dataspace(body: bytes):
    version = body[0]
    rank = body[1]
    flags = body[2]
    if version == 1:
        pos = 8
    elif version == 2:
        pos = 4
    else:
        raise H5Error(f"dataspace version {version} unsupported")
    dims = struct.unpack_from(f"<{rank}Q", body, pos)
    maxdims = struct.unpack_from(f"<{rank}Q", body, pos + 8 * rank) if flags & 1 else None
    return tuple(dims), (tuple(maxdims) if maxdims else None)


def parse_datatype(body: bytes) -> dict:
    cls = body[0] & 0x0F
    version = body[0] >> 4
    bits = body[1] | (body[2] << 8) | (body[3] << 16)
    size = struct.unpack_from("<I", body, 4)[0]
    out = {"class": cls, "version": version, "bits": bits, "size": size}
    if cls == 1:
        offset, precision, eloc, esize, mloc, msize, bias = struct.unpack_from("<HHBBBBI", body, 8)
        out.update(
            {
                "byte_order": "big" if bits & 1 else "little",
                "sign_location": (bits >> 8) & 0xFF,
                "bit_offset": offset,
                "precision": precision,
                "exp_location": eloc,
                "exp_size": esize,
                "mantissa_location": mloc,
                "mantissa_size": msize,
                "exp_bias": bias,
            }
        )
    return out


def parse_filters(body: bytes) -> list[dict]:
    version, count = body[0], body[1]
    filters: list[dict] = []
    if version == 1:
        pos = 8
        for _ in range(count):
            fid, name_len, flags, nvals = struct.unpack_from("<HHHH", body, pos)
            pos += 8
            name = body[pos : pos + name_len].split(b"\0")[0].decode("ascii", "replace")
            pos += (name_len + 7) // 8 * 8
            vals = struct.unpack_from(f"<{nvals}I", body, pos)
            pos += 4 * nvals + (4 if nvals % 2 else 0)
            filters.append({"id": fid, "name": name, "flags": flags, "values": vals})
    elif version == 2:
        pos = 2
        for _ in range(count):
            fid = struct.unpack_from("<H", body, pos)[0]
            pos += 2
            name_len = 0
            if fid >= 256:
                name_len = struct.unpack_from("<H", body, pos)[0]
                pos += 2
            flags, nvals = struct.unpack_from("<HH", body, pos)
            pos += 4
            name = body[pos : pos + name_len].split(b"\0")[0].decode("ascii", "replace")
            pos += name_len
            vals = struct.unpack_from(f"<{nvals}I", body, pos)
            pos += 4 * nvals
            filters.append({"id": fid, "name": name, "flags": flags, "values": vals})
    else:
        raise H5Error(f"filter pipeline version {version} unsupported")
    return filters


def parse_layout(body: bytes) -> dict:
    version = body[0]
    if version != 3:
        raise H5Error(f"layout message version {version} unsupported (expected 3)")
    cls = body[1]
    if cls != 2:
        raise H5Error(f"layout class {cls} is not chunked")
    ndim = body[2]
    btree = struct.unpack_from("<Q", body, 3)[0]
    chunk_dims = struct.unpack_from(f"<{ndim}I", body, 11)
    return {"class": cls, "btree": btree, "chunk_dims": tuple(chunk_dims)}


def single_deflate_chunk(h5: H5File, info: dict, name: str, element: int) -> bytes:
    """Return the inflated bytes of a dataset stored as exactly one chunk
    covering the whole dataspace with only the deflate filter."""
    dims = info["dims"]
    if info.get("maxdims") not in (None, dims):
        raise H5Error(f"{name}: maxdims {info['maxdims']} differ from dims {dims}")
    filters = info["filters"]
    if [f["id"] for f in filters] != [1]:
        raise H5Error(f"{name}: filter pipeline {[(f['id'], f['name']) for f in filters]} is not deflate-only")
    layout = info["layout"]
    expected_chunk = tuple(dims) + (element,)
    if layout["chunk_dims"] != expected_chunk:
        raise H5Error(f"{name}: chunk dims {layout['chunk_dims']} != dataspace+element {expected_chunk}")
    chunks = h5.chunks(layout)
    if len(chunks) != 1:
        raise H5Error(f"{name}: expected exactly one chunk, found {len(chunks)}")
    chunk = chunks[0]
    if any(chunk["offsets"]):
        raise H5Error(f"{name}: chunk offsets {chunk['offsets']} are not the origin")
    if chunk["mask"] != 0:
        raise H5Error(f"{name}: filter mask {chunk['mask']:#x} skips filters")
    raw = h5.d[chunk["addr"] : chunk["addr"] + chunk["size"]]
    inflater = zlib.decompressobj()
    data = inflater.decompress(raw)
    if not inflater.eof or inflater.unused_data:
        raise H5Error(f"{name}: deflate stream incomplete or followed by trailing bytes")
    expected = element
    for dim in dims:
        expected *= dim
    if len(data) != expected:
        raise H5Error(f"{name}: inflated {len(data)} bytes, expected {expected}")
    return data


def decode_site(data: bytes) -> tuple[bytes, dict]:
    """Return (little-endian f64 bytes of forecasts, structure summary)."""
    h5 = H5File(data)
    members = h5.group_members(h5.root_header)
    for required in ("forecasts", "forecast_time"):
        if required not in members:
            raise H5Error(f"root group lacks dataset {required!r}; members={sorted(members)}")
    info = h5.dataset(members["forecasts"])
    if info["dims"] != (HOURS, PERCENTILES):
        raise H5Error(f"forecasts dims {info['dims']} != ({HOURS}, {PERCENTILES})")
    dtype = info["dtype"]
    want = {
        "class": 1,
        "size": 8,
        "byte_order": "little",
        "sign_location": 63,
        "bit_offset": 0,
        "precision": 64,
        "exp_location": 52,
        "exp_size": 11,
        "mantissa_location": 0,
        "mantissa_size": 52,
        "exp_bias": 1023,
    }
    bad = {k: dtype.get(k) for k, v in want.items() if dtype.get(k) != v}
    if bad:
        raise H5Error(f"forecasts datatype is not IEEE little-endian float64 ('<d'): {bad}")
    payload = single_deflate_chunk(h5, info, "forecasts", 8)

    tinfo = h5.dataset(members["forecast_time"])
    if tinfo["dims"] != (HOURS,):
        raise H5Error(f"forecast_time dims {tinfo['dims']} != ({HOURS},)")
    tdtype = tinfo["dtype"]
    if tdtype["class"] != 3:
        raise H5Error(f"forecast_time datatype class {tdtype['class']} is not a fixed string")
    width = tdtype["size"]
    traw = single_deflate_chunk(h5, tinfo, "forecast_time", width)
    for hour in range(HOURS):
        text = traw[hour * width : (hour + 1) * width].split(b"\0")[0].decode("ascii")
        expected = (TIME_START + dt.timedelta(hours=hour)).strftime("%Y-%m-%d %H:%M:%S+00:00")
        if text != expected:
            raise H5Error(f"forecast_time[{hour}] = {text!r}, expected {expected!r}")
    summary = {
        "members": sorted(members),
        "dims": list(info["dims"]),
        "chunk_dims": list(info["layout"]["chunk_dims"]),
        "filters": [f["name"] or str(f["id"]) for f in info["filters"]],
        "deflate_level": list(info["filters"][0]["values"]),
    }
    return payload, summary


# --------------------------------------------------------------------------
# value statistics shared by build and verify
# --------------------------------------------------------------------------
def value_stats(payload: bytes) -> dict:
    values = struct.unpack(f"<{VALUES}d", payload)
    nan = inf = zeros = negative = 0
    finite_min = math.inf
    finite_max = -math.inf
    for v in values:
        if v != v:
            nan += 1
        elif v in (math.inf, -math.inf):
            inf += 1
        else:
            if v == 0.0:
                zeros += 1
            elif v < 0.0:
                negative += 1
            if v < finite_min:
                finite_min = v
            if v > finite_max:
                finite_max = v
    decreasing = 0
    pairs = 0
    for row in range(HOURS):
        base = row * PERCENTILES
        prev = values[base]
        for j in range(1, PERCENTILES):
            cur = values[base + j]
            if prev == prev and cur == cur:
                pairs += 1
                if cur < prev:
                    decreasing += 1
            prev = cur
    distinct = len(set(payload[i : i + 8] for i in range(0, len(payload), 8)))
    at_max = sum(1 for v in values if v == finite_max)
    f32_exact = 0
    for v in values:
        if v == v and abs(v) < 3.0e38 and struct.unpack("<f", struct.pack("<f", v))[0] == v:
            f32_exact += 1
    return {
        "nan_count": nan,
        "inf_count": inf,
        "zero_count": zeros,
        "negative_count": negative,
        "min": None if finite_min == math.inf else finite_min,
        "max": None if finite_max == -math.inf else finite_max,
        "count_at_max": at_max,
        "distinct_values": distinct,
        "decreasing_adjacent_percentile_pairs": decreasing,
        "adjacent_pairs_checked": pairs,
        "f32_exact_count": f32_exact,
    }


def check_stats(name: str, stats: dict) -> None:
    if stats["inf_count"]:
        raise H5Error(f"{name}: {stats['inf_count']} infinite values")
    if stats["nan_count"] > VALUES // 2:
        raise H5Error(f"{name}: {stats['nan_count']} NaN values exceed half the matrix")
    if stats["distinct_values"] < 1000:
        raise H5Error(f"{name}: only {stats['distinct_values']} distinct values (degenerate)")
    if stats["min"] is None or stats["max"] is None or stats["max"] <= stats["min"]:
        raise H5Error(f"{name}: constant or empty finite range")
    if stats["adjacent_pairs_checked"] and stats["decreasing_adjacent_percentile_pairs"] > 0.01 * stats["adjacent_pairs_checked"]:
        raise H5Error(f"{name}: {stats['decreasing_adjacent_percentile_pairs']} decreasing percentile pairs (rows not quantile vectors)")


# --------------------------------------------------------------------------
# pinned site list
# --------------------------------------------------------------------------
def load_sites(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if lines[0].split("\t") != ["index", "key", "size_bytes", "md5"]:
        raise SystemExit("sites.tsv header mismatch")
    sites = []
    for line in lines[1:]:
        index, key, size, md5 = line.split("\t")
        match = KEY_RE.fullmatch(key)
        if not match:
            raise SystemExit(f"sites.tsv key does not match the day-ahead site pattern: {key}")
        sites.append({"index": int(index), "key": key, "size": int(size), "md5": md5, "site": match.group(1), "file": key.rsplit("/", 1)[1]})
    return sites


# --------------------------------------------------------------------------
# commands
# --------------------------------------------------------------------------
def cmd_inspect(args) -> None:
    for path in args.files:
        payload, summary = decode_site(Path(path).read_bytes())
        stats = value_stats(payload)
        check_stats(path, stats)
        print(f"inspect_ok file={Path(path).name} dims={summary['dims']} chunk={summary['chunk_dims']} filters={summary['filters']} zeros={stats['zero_count']} max={stats['max']} distinct={stats['distinct_values']}")


def sample_rel(site: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{site['site']}.f64le.bin"


def cmd_build(args) -> None:
    data_root = Path(args.data_root)
    sites = load_sites(Path(args.sites))
    downloads = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path = data_root / "filtered" / DATASET_ID / "build_stats.json"
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    totals = {"zero_count": 0, "nan_count": 0, "f32_exact_count": 0, "values": 0}
    for site in sites:
        src = downloads / site["file"]
        raw = src.read_bytes()
        if len(raw) != site["size"]:
            raise SystemExit(f"{src}: size {len(raw)} != pinned {site['size']}")
        if hashlib.md5(raw).hexdigest() != site["md5"]:
            raise SystemExit(f"{src}: MD5 mismatch")
        payload, summary = decode_site(raw)
        stats = value_stats(payload)
        check_stats(site["file"], stats)
        rel = sample_rel(site)
        (data_root / rel).write_bytes(payload)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": VALUES,
            "shape": [HOURS, PERCENTILES],
            "axes": ["forecast_hour_2018_utc", "percentile_1_to_99"],
            "site": site["site"],
            "source_key": site["key"],
            "source_md5": site["md5"],
            "listing_index": site["index"],
            "sha256": hashlib.sha256(payload).hexdigest(),
            **{k: stats[k] for k in ("min", "max", "zero_count", "nan_count", "count_at_max", "distinct_values", "decreasing_adjacent_percentile_pairs")},
        }
        rows.append(row)
        for k in ("zero_count", "nan_count", "f32_exact_count"):
            totals[k] += stats[k]
        totals["values"] += VALUES
        print(f"site={site['site']} zeros={stats['zero_count']} nan={stats['nan_count']} min={stats['min']} max={stats['max']} at_max={stats['count_at_max']} distinct={stats['distinct_values']} decreasing={stats['decreasing_adjacent_percentile_pairs']}")
    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "sample_count": len(rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "total_values": totals["values"],
        "zero_fraction": totals["zero_count"] / totals["values"],
        "nan_fraction": totals["nan_count"] / totals["values"],
        "f32_exact_fraction": totals["f32_exact_count"] / totals["values"],
        "aggregate_sha256": hashlib.sha256("".join(r["sha256"] for r in rows).encode()).hexdigest(),
    }
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("build_summary " + json.dumps(summary, sort_keys=True))


def cmd_verify(args) -> None:
    data_root = Path(args.data_root)
    sites = load_sites(Path(args.sites))
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["role"] != "primary":
        raise SystemExit("manifest must declare exactly one primary series " + SERIES_ID)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(sites):
        raise SystemExit(f"index has {len(rows)} rows, sites.tsv pins {len(sites)}")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.glob("*"))
    expected_names = sorted(Path(sample_rel(s)).name for s in sites)
    if on_disk != expected_names:
        raise SystemExit("sample directory contents differ from pinned site list")
    hashes = set()
    total = 0
    for site, row in zip(sites, rows):
        rel = sample_rel(site)
        fixed = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": SAMPLE_BYTES,
            "value_count": VALUES,
            "source_key": site["key"],
        }
        for key, value in fixed.items():
            if row.get(key) != value:
                raise SystemExit(f"index row for {site['site']}: {key}={row.get(key)!r}, expected {value!r}")
        sample = (data_root / rel).read_bytes()
        if len(sample) != SAMPLE_BYTES:
            raise SystemExit(f"{rel}: {len(sample)} bytes != {SAMPLE_BYTES}")
        raw = (data_root / "downloads" / DATASET_ID / site["file"]).read_bytes()
        if len(raw) != site["size"] or hashlib.md5(raw).hexdigest() != site["md5"]:
            raise SystemExit(f"{site['file']}: download no longer matches pinned size/MD5")
        payload, _summary = decode_site(raw)
        if payload != sample:
            raise SystemExit(f"{rel}: bytes differ from a fresh decode of {site['file']}")
        digest = hashlib.sha256(sample).hexdigest()
        if digest != row["sha256"]:
            raise SystemExit(f"{rel}: sha256 differs from index")
        if digest in hashes:
            raise SystemExit(f"{rel}: duplicate sample content")
        hashes.add(digest)
        stats = value_stats(sample)
        check_stats(rel, stats)
        for key in ("min", "max", "zero_count", "nan_count", "count_at_max", "distinct_values", "decreasing_adjacent_percentile_pairs"):
            if row.get(key) != stats[key]:
                raise SystemExit(f"{rel}: index {key}={row.get(key)!r} but recomputed {stats[key]!r}")
        total += len(sample)
        print(f"verify_ok site={site['site']} sha256={digest[:16]}")
    if series[0]["sample_count"] != len(rows):
        raise SystemExit(f"manifest sample_count {series[0]['sample_count']} != realized {len(rows)}")
    if series[0]["total_size_bytes"] != total:
        raise SystemExit(f"manifest total_size_bytes {series[0]['total_size_bytes']} != realized {total}")
    if total > 1_000_000_000:
        raise SystemExit("primary output exceeds 1 GB cap")
    print(f"verify_summary samples={len(rows)} bytes={total} values={len(rows) * VALUES}")


# --------------------------------------------------------------------------
# synthetic HDF5 writer for the self-test
# --------------------------------------------------------------------------
class _Writer:
    def __init__(self):
        self.buf = bytearray(96)  # superblock placeholder

    def align(self, n: int = 8) -> None:
        while len(self.buf) % n:
            self.buf.append(0)

    def put(self, blob: bytes) -> int:
        self.align()
        addr = len(self.buf)
        self.buf += blob
        return addr


def _msg(mtype: int, body: bytes, flags: int = 0) -> bytes:
    body = body + b"\0" * (-len(body) % 8)
    return struct.pack("<HHB3x", mtype, len(body), flags) + body


def _objheader(messages: list[bytes]) -> bytes:
    payload = b"".join(messages)
    return struct.pack("<BBHII4x", 1, 0, len(messages), 1, len(payload)) + payload


def _f64_dtype(big_endian: bool = False) -> bytes:
    bits = (1 if big_endian else 0) | 0x20 | (63 << 8)
    return bytes([0x11, bits & 0xFF, (bits >> 8) & 0xFF, 0]) + struct.pack("<I", 8) + struct.pack("<HHBBBBI", 0, 64, 52, 11, 0, 52, 1023)


def _str_dtype(width: int) -> bytes:
    return bytes([0x13, 0x01, 0, 0]) + struct.pack("<I", width)


def _filters(ids: list[int]) -> bytes:
    body = struct.pack("<BB6x", 1, len(ids))
    for fid in ids:
        name = {1: b"deflate\0", 2: b"shuffle\0", 3: b"fletcher32\0"}.get(fid, b"x\0")
        padded = name + b"\0" * (-len(name) % 8)
        nvals = 1 if fid == 1 else 0
        body += struct.pack("<HHHH", fid, len(name), 1, nvals) + padded
        if nvals:
            body += struct.pack("<I", 6) + b"\0" * 4
    return body


def _dataset(w: _Writer, dims: tuple, dtype: bytes, element: int, chunks: list[tuple[tuple, bytes]], chunk_dims: tuple,
             filter_ids: list[int], btree_levels: int) -> int:
    """chunks: list of (offsets, already-filtered bytes)."""
    ndim = len(chunk_dims)
    chunk_addrs = [(off, w.put(blob), len(blob)) for off, blob in chunks]

    def key(size: int, offs: tuple) -> bytes:
        return struct.pack("<II", size, 0) + struct.pack(f"<{ndim}Q", *offs)

    end_key = key(0, tuple(dims) + (element,))
    node = b"TREE" + bytes([1, 0]) + struct.pack("<H", len(chunk_addrs)) + struct.pack("<QQ", UNDEF, UNDEF)
    for off, addr, size in chunk_addrs:
        node += key(size, off) + struct.pack("<Q", addr)
    node += end_key
    root = w.put(node)
    for level in range(1, btree_levels + 1):
        first = key(chunk_addrs[0][2], chunk_addrs[0][0])
        parent = b"TREE" + bytes([1, level]) + struct.pack("<H", 1) + struct.pack("<QQ", UNDEF, UNDEF) + first + struct.pack("<Q", root) + end_key
        root = w.put(parent)
    rank = len(dims)
    space = struct.pack("<BBB5x", 1, rank, 1) + struct.pack(f"<{rank}Q", *dims) + struct.pack(f"<{rank}Q", *dims)
    layout = struct.pack("<BBB", 3, 2, ndim) + struct.pack("<Q", root) + struct.pack(f"<{ndim}I", *chunk_dims)
    msgs = [_msg(1, space), _msg(3, dtype, 1), _msg(5, bytes([2, 3, 0, 1, 0, 0, 0, 0]), 1)]
    if filter_ids:
        msgs.append(_msg(0x0B, _filters(filter_ids)))
    msgs.append(_msg(8, layout))
    return w.put(_objheader(msgs))


def synth_file(values: list[float], *, n_chunks: int = 1, filter_ids=(1,), big_endian: bool = False,
               chunk_dims=None, btree_levels: int = 1, bad_time: bool = False, truncate_chunk: bool = False,
               dup_entry: bool = False) -> bytes:
    w = _Writer()
    fmt = ">" if big_endian else "<"
    raw = struct.pack(f"{fmt}{len(values)}d", *values)
    if n_chunks == 1:
        blob = zlib.compress(raw, 6)
        if 2 in filter_ids:
            blob = zlib.compress(raw, 1)  # content irrelevant; must be rejected before decode
        if truncate_chunk:
            blob = blob[: len(blob) // 2]
        chunks = [((0, 0, 0), blob)]
        if dup_entry:
            chunks.append(((HOURS, 0, 0), blob))
        cdims = chunk_dims or (HOURS, PERCENTILES, 8)
    else:
        half = HOURS // 2
        rowb = PERCENTILES * 8
        chunks = [((0, 0, 0), zlib.compress(raw[: half * rowb])), ((half, 0, 0), zlib.compress(raw[half * rowb :]))]
        cdims = (half, PERCENTILES, 8)
    fc = _dataset(w, (HOURS, PERCENTILES), _f64_dtype(big_endian), 8, chunks, cdims, list(filter_ids), btree_levels)
    times = b"".join(
        (TIME_START + dt.timedelta(hours=h + (1 if bad_time and h == 100 else 0))).strftime("%Y-%m-%d %H:%M:%S+00:00").encode()
        for h in range(HOURS)
    )
    ft = _dataset(w, (HOURS,), _str_dtype(25), 25, [((0, 0), zlib.compress(times))], (HOURS, 25), [1], 0)
    names = [("forecast_time", ft), ("forecasts", fc)]
    heap_data = bytearray(8)
    offsets = {}
    for name, _ in names:
        offsets[name] = len(heap_data)
        heap_data += name.encode() + b"\0"
        heap_data += b"\0" * (-len(heap_data) % 8)
    heap_seg = w.put(bytes(heap_data))
    heap = w.put(b"HEAP" + bytes([0, 0, 0, 0]) + struct.pack("<QQQ", len(heap_data), UNDEF, heap_seg))
    snod = b"SNOD" + bytes([1, 0]) + struct.pack("<H", len(names))
    for name, addr in names:
        snod += struct.pack("<QQII16x", offsets[name], addr, 0, 0)
    snod_addr = w.put(snod)
    gtree = b"TREE" + bytes([0, 0]) + struct.pack("<H", 1) + struct.pack("<QQ", UNDEF, UNDEF)
    gtree += struct.pack("<Q", 0) + struct.pack("<Q", snod_addr) + struct.pack("<Q", offsets["forecasts"])
    gtree_addr = w.put(gtree)
    root = w.put(_objheader([_msg(0x11, struct.pack("<QQ", gtree_addr, heap))]))
    w.align()
    sb = SIGNATURE + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
    sb += struct.pack("<4Q", 0, UNDEF, len(w.buf), UNDEF)
    sb += struct.pack("<QQII", 0, root, 1, 0) + struct.pack("<QQ", gtree_addr, heap)
    assert len(sb) == 96
    w.buf[:96] = sb
    return bytes(w.buf)


def synth_values(seed: int = 7) -> list[float]:
    state = seed
    values = []
    for row in range(HOURS):
        state = (state * 6364136223846793005 + 1442695040888963407) % (1 << 64)
        level = (state >> 11) / float(1 << 53) * 150.0
        prev = 0.0
        for j in range(PERCENTILES):
            state = (state * 6364136223846793005 + 1442695040888963407) % (1 << 64)
            step = (state >> 11) / float(1 << 53)
            v = max(0.0, min(196.0, level - 40.0 + j * step * 0.9))
            v = max(prev, v)
            values.append(v)
            prev = v
    return values


def cmd_selftest(_args) -> None:
    values = synth_values()
    expected = struct.pack(f"<{VALUES}d", *values)
    for levels in (0, 1, 2):
        payload, summary = decode_site(synth_file(values, btree_levels=levels))
        assert payload == expected, f"decode mismatch at btree_levels={levels}"
    stats = value_stats(expected)
    check_stats("synthetic", stats)
    print(f"selftest decode ok: levels 0-2 byte-exact, zeros={stats['zero_count']} at_max={stats['count_at_max']} distinct={stats['distinct_values']}")
    bad_cases = {
        "two_chunks": dict(n_chunks=2),
        "two_btree_entries": dict(dup_entry=True),
        "shuffle_filter": dict(filter_ids=(2, 1)),
        "fletcher32_filter": dict(filter_ids=(1, 3)),
        "no_filter": dict(filter_ids=()),
        "big_endian": dict(big_endian=True),
        "chunk_dims_mismatch": dict(chunk_dims=(8760, 100, 8)),
        "bad_forecast_time": dict(bad_time=True),
        "truncated_chunk": dict(truncate_chunk=True),
    }
    for name, kwargs in bad_cases.items():
        try:
            decode_site(synth_file(values, **kwargs))
        except (H5Error, zlib.error, struct.error) as exc:
            print(f"selftest reject ok: {name}: {exc}")
        else:
            raise SystemExit(f"selftest FAILED: {name} was accepted")
    good = synth_file(values)
    try:
        H5File(good[:-8])
    except H5Error as exc:
        print(f"selftest reject ok: truncated_file: {exc}")
    else:
        raise SystemExit("selftest FAILED: truncated file accepted")
    try:
        check_stats("constant", value_stats(struct.pack(f"<{VALUES}d", *([5.0] * VALUES))))
    except H5Error as exc:
        print(f"selftest reject ok: constant_matrix: {exc}")
    else:
        raise SystemExit("selftest FAILED: constant matrix accepted")
    print("selftest passed")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("inspect")
    p.add_argument("files", nargs="+")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--data-root", required=True)
        p.add_argument("--sites", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    sub.add_parser("selftest")
    args = parser.parse_args()
    try:
        {"inspect": cmd_inspect, "build": cmd_build, "verify": cmd_verify, "selftest": cmd_selftest}[args.cmd](args)
    except H5Error as exc:
        raise SystemExit(f"FATAL: {exc}")


if __name__ == "__main__":
    main()
