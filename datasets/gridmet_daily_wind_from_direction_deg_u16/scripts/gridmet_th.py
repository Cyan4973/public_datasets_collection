#!/usr/bin/env python3
"""Download checks, build and verify for gridMET (METDATA) daily mean 10 m
wind-from direction (variable ``wind_from_direction``, file prefix ``th``),
native UInt16 integer degrees, 1/24-degree CONUS grid (585 x 1386).

Network I/O is done by download.sh with curl; this script only parses what
curl fetched.  Each annual NetCDF4/HDF5 file th_YYYY.nc stores
``wind_from_direction`` as little-endian unsigned 16-bit integers with
dataspace (day, lat, lon) = (365|366, 585, 1386), chunked (61, 98, 231) with a
single deflate filter, indexed by a version-1 chunk B-tree.  Edge chunks
(the last day block of 60/61 days and the last latitude block of 95 rows) are
stored padded to the full chunk shape and are cropped here.

One primary sample is one selected day: the complete 585 x 1386 field in
stored C order (lat north->south from 49.4 N, lon west->east from
-124.7667 E), values unchanged (integer degrees 0..360, fill 32767 outside
CONUS kept), little-endian.  Selected days: the 1st and the 15th of every
month of the six pinned years.

Commands: years | size | check-head | check-file | check-downloads | build | verify
"""
from __future__ import annotations

import argparse
import array
import collections
import datetime as dt
import hashlib
import json
import re
import shutil
import sys
import tomllib
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import h5lite  # noqa: E402

DATASET_ID = "gridmet_daily_wind_from_direction_deg_u16"
SERIES_ID = "gridmet_th_daily_wind_from_direction_deg_u16"
NATURAL_RECORD_KIND = "gridmet_daily_conus_4km_wind_from_direction_field"
VARIABLE = "wind_from_direction"
BASE_URL = "https://www.northwestknowledge.net/metdata/data"

# Pinned 2026-12-23 by HEAD requests: (Content-Length, ETag, Last-Modified,
# sha256).  NKN publishes no checksums; sha256 is "" until the first complete
# download is observed (downloads/<id>/sha256.observed.tsv), after which the
# observed digest is pinned here and any change is fatal.  Size / ETag /
# Last-Modified drift is fatal already (NKN occasionally reprocesses files).
PINS: dict[int, tuple[int, str, str, str]] = {
    1980: (28044279, '"1abebf7-58f10b4cad05a"', "Thu, 01 Aug 2019 16:26:38 GMT",
           "cfd25a41b909035dab7b98edeead8cb1f8f02be41cc69bcdf40c54b5f827a48b"),
    1990: (27760726, '"1a79856-58f10b54e5879"', "Thu, 01 Aug 2019 16:26:47 GMT",
           "de2bca24f8876667878f0079b1902dcf3c13e77ac0fa9031d4f95f036e3c0092"),
    2000: (28138071, '"1ad5a57-58f10b5d2711f"', "Thu, 01 Aug 2019 16:26:56 GMT",
           "e462fa8788a27c331b329bad370946e15e5dea80a904d2c48844fa58de914ee3"),
    2010: (27969452, '"1aac7ac-58f10b674d7a2"', "Thu, 01 Aug 2019 16:27:06 GMT",
           "4888dccbca52539b4d118af57307c97bee8ce95c271eff1f4ecdc2ab9eae1330"),
    # 2020 is NOT used: th_2020.nc (written 2021-05-11) still carries
    # last_permanent_slice=306, i.e. Nov-Dec 2020 were never made permanent.
    2021: (28062942, '"1ac34de-5d955bfbd67df"', "Thu, 03 Mar 2022 19:53:15 GMT",
           "b8913d0e79d652323b73ce5ad6ae594e35130e53b2c5d0535b597d444e33540b"),
    2024: (28201155, '"1ae50c3-62f757d2e4fd0"', "Mon, 03 Mar 2025 19:51:58 GMT",
           "e17044c7f17b186287571dcd5eeccfef14370fc039f5627b98389587e76c2218"),
}
YEARS = sorted(PINS)
EXPECTED_SOURCE_BYTES = sum(p[0] for p in PINS.values())  # 168,176,625

LICENSE_PAGE = "gridmet.html"
LICENSE_NEEDLES = ("creativecommons.org/publicdomain/zero/1.0", "free of known copyright restrictions")

NLAT, NLON = 585, 1386
VALUE_COUNT = NLAT * NLON  # 810,810
SAMPLE_BYTES = 2 * VALUE_COUNT  # 1,621,620
CHUNK = (61, 98, 231)
CHUNK_BYTES = 2 * CHUNK[0] * CHUNK[1] * CHUNK[2]  # 2,761,836
FILL = 32767
VALID_MAX = 360
LAT0, LON0, STEP = 49.4, -124.7666666333333, 1.0 / 24.0
EPOCH = dt.date(1900, 1, 1)
DAYS_OF_MONTH = (1, 15)
EXPECTED_SAMPLES = len(YEARS) * 12 * len(DAYS_OF_MONTH)  # 144

# Degeneracy / sanity limits (fatal in build and verify).
MIN_NONFILL = 100_000
MIN_DISTINCT_NONFILL = 90
MAX_MODE_SHARE = 0.80
FILL_SHARE_RANGE = (0.30, 0.50)


class RecipeError(RuntimeError):
    pass


def fail(msg: str) -> None:
    raise RecipeError(msg)


# --------------------------------------------------------------- selection
def selected_dates(year: int) -> list[dt.date]:
    return [dt.date(year, m, d) for m in range(1, 13) for d in DAYS_OF_MONTH]


def day_index(day: dt.date) -> int:
    """0-based slice index in the annual file (Jan 1 = 0; leap years honoured)."""
    return (day - dt.date(day.year, 1, 1)).days


def year_length(year: int) -> int:
    return (dt.date(year + 1, 1, 1) - dt.date(year, 1, 1)).days


def file_name(year: int) -> str:
    return f"th_{year}.nc"


def sample_rel(day: dt.date) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{day.year}/gridmet_th_{day:%Y%m%d}.bin"


# ------------------------------------------------------------- HDF5 access
def check_wind_datatype(datatype: bytes) -> None:
    klass = datatype[0] & 0x0F
    bits = datatype[1]
    size = int.from_bytes(datatype[4:8], "little")
    if klass != 0 or bits & 0x01 or bits & 0x08 or size != 2:
        fail(f"{VARIABLE} is not little-endian unsigned 16-bit (class={klass} bits={bits:#x} size={size})")
    offset, precision = int.from_bytes(datatype[8:10], "little"), int.from_bytes(datatype[10:12], "little")
    if (offset, precision) != (0, 16):
        fail(f"{VARIABLE} bit field offset/precision {(offset, precision)} != (0, 16)")


def check_f64_datatype(datatype: bytes, name: str) -> None:
    klass = datatype[0] & 0x0F
    size = int.from_bytes(datatype[4:8], "little")
    if klass != 1 or datatype[1] & 0x01 or size != 8:
        fail(f"{name} is not little-endian float64")


def read_f64_vector(f: h5lite.H5File, addr: int, name: str, n: int) -> list[float]:
    info = f.dataset(addr)
    if info["shape"] != (n,):
        fail(f"{name} shape {info['shape']} != ({n},)")
    check_f64_datatype(info["datatype"], name)
    if info["layout_class"] != 2:
        fail(f"{name} layout class {info['layout_class']} is not chunked")
    if [fid for fid, _fl, _cd in info["filters"]] != [1]:
        fail(f"{name} filters {info['filters']} != deflate only")
    chunks, _final = f.chunk_index(info["chunk_btree"], 2)
    if len(chunks) != 1 or chunks[0][2] != (0, 0) or chunks[0][1] != 0:
        fail(f"{name} is not one unmasked chunk at offset 0")
    size, _mask, _off, caddr = chunks[0]
    raw = zlib.decompress(f.raw[caddr:caddr + size])
    cdim = info["chunk_dims"][0]
    if len(raw) != 8 * cdim or cdim < n:
        fail(f"{name} chunk inflates to {len(raw)} bytes, chunk dim {cdim}")
    vals = array.array("d")
    vals.frombytes(raw[:8 * n])
    if sys.byteorder != "little":
        vals.byteswap()
    return list(vals)


def open_year(path: Path, year: int, link_index: str = "name") -> dict:
    """Open and structurally check one annual file; return chunk table and attrs."""
    raw = path.read_bytes()
    f = h5lite.H5File(raw)
    links = f.links(f.root_addr, link_index)
    if set(links) != {"lon", "lat", "day", "crs", VARIABLE}:
        fail(f"{path.name}: unexpected root links {sorted(links)}")
    root_attrs = f.attributes(f.root_addr)
    if root_attrs.get("Conventions") != "CF-1.6" or "Abatzoglou" not in str(root_attrs.get("author", "")):
        fail(f"{path.name}: root attributes are not the gridMET/METDATA ones")
    for key in ("last_permanent_slice", "last_provisional_slice", "last_early_slice"):
        if key in root_attrs:
            fail(f"{path.name}: provisional-slice attribute {key} present; only closed permanent years are pinned")
    ndays = year_length(year)
    info = f.dataset(links[VARIABLE])
    attrs = f.attributes(links[VARIABLE])
    if info["shape"] != (ndays, NLAT, NLON):
        fail(f"{path.name}: {VARIABLE} dataspace {info['shape']} != {(ndays, NLAT, NLON)}")
    check_wind_datatype(info["datatype"])
    if info["layout_class"] != 2 or tuple(info["chunk_dims"]) != CHUNK + (2,):
        fail(f"{path.name}: {VARIABLE} layout {info['layout_class']} chunk dims {info.get('chunk_dims')}")
    if [(fid, cd) for fid, _fl, cd in info["filters"]] != [(1, (9,))]:
        fail(f"{path.name}: {VARIABLE} filter pipeline {info['filters']} != [deflate level 9]")
    want_attrs = {
        "_FillValue": [FILL], "missing_value": [FILL], "scale_factor": [1.0], "add_offset": [0.0],
        "_Unsigned": "true", "units": "Degrees Clockwise from north", "long_name": "th", "standard_name": "th",
    }
    for key, value in want_attrs.items():
        if attrs.get(key) != value:
            fail(f"{path.name}: {VARIABLE} attribute {key}={attrs.get(key)!r} != {value!r}")
    if attrs.get("description") not in ("Daily mean wind direction", "Daily mean wind direction (10m)"):
        fail(f"{path.name}: unexpected description {attrs.get('description')!r}")
    # Coordinates: lat descending 49.4 -> 25.0667, lon ascending, consecutive days.
    lat = read_f64_vector(f, links["lat"], "lat", NLAT)
    lon = read_f64_vector(f, links["lon"], "lon", NLON)
    day = read_f64_vector(f, links["day"], "day", ndays)
    for i, v in enumerate(lat):
        if abs(v - (LAT0 - i * STEP)) > 1e-6:
            fail(f"{path.name}: lat[{i}]={v} not 49.4 - i/24 (descending)")
    for j, v in enumerate(lon):
        if abs(v - (LON0 + j * STEP)) > 1e-6:
            fail(f"{path.name}: lon[{j}]={v} not -124.7667 + j/24")
    first = (dt.date(year, 1, 1) - EPOCH).days
    for i, v in enumerate(day):
        if v != float(first + i):
            fail(f"{path.name}: day[{i}]={v} != {first + i} (days since 1900-01-01)")
    chunks, final_key = f.chunk_index(info["chunk_btree"], 4)
    table: dict[tuple[int, int, int], tuple[int, int]] = {}
    for size, mask, offsets, caddr in chunks:
        t0, y0, x0, z = offsets
        if mask != 0 or z != 0:
            fail(f"{path.name}: chunk {offsets} filter mask {mask}")
        if t0 % CHUNK[0] or y0 % CHUNK[1] or x0 % CHUNK[2] or t0 >= ndays or y0 >= NLAT or x0 >= NLON:
            fail(f"{path.name}: chunk offsets {offsets} off the chunk lattice")
        if (t0, y0, x0) in table:
            fail(f"{path.name}: duplicate chunk {offsets}")
        if caddr + size > len(raw):
            fail(f"{path.name}: chunk {offsets} exceeds file")
        table[(t0, y0, x0)] = (caddr, size)
    want = {(t, y, x) for t in range(0, ndays, CHUNK[0]) for y in range(0, NLAT, CHUNK[1]) for x in range(0, NLON, CHUNK[2])}
    if set(table) != want:
        fail(f"{path.name}: chunk set incomplete ({len(table)} of {len(want)})")
    return {"h5": f, "raw": raw, "table": table, "attrs": attrs, "root_attrs": root_attrs, "ndays": ndays,
            "description": attrs.get("description"), "final_key": final_key}


def inflate_chunk(src: dict, key: tuple[int, int, int]) -> bytes:
    caddr, size = src["table"][key]
    data = zlib.decompress(src["raw"][caddr:caddr + size])
    if len(data) != CHUNK_BYTES:
        fail(f"chunk {key} inflates to {len(data)} != {CHUNK_BYTES} bytes")
    return data


# ------------------------------------------------------ route A (build)
def assemble_days_rowcopy(src: dict, days: list[int], shape=(NLAT, NLON), chunk=CHUNK,
                          inflate=None) -> dict[int, bytes]:
    """Build route: iterate chunks per day block, copy cropped rows by slice assignment."""
    nlat, nlon = shape
    ct, cy, cx = chunk
    inflate = inflate or (lambda key: inflate_chunk(src, key))
    out: dict[int, bytearray] = {d: bytearray(2 * nlat * nlon) for d in days}
    blocks = sorted({(d // ct) * ct for d in days})
    for t0 in blocks:
        in_block = [d for d in days if t0 <= d < t0 + ct]
        for y0 in range(0, nlat, cy):
            rows = min(cy, nlat - y0)
            for x0 in range(0, nlon, cx):
                cols = min(cx, nlon - x0)
                data = inflate((t0, y0, x0))
                for d in in_block:
                    base = (d - t0) * cy * cx * 2
                    dst = out[d]
                    for r in range(rows):
                        s = base + r * cx * 2
                        o = ((y0 + r) * nlon + x0) * 2
                        dst[o:o + 2 * cols] = data[s:s + 2 * cols]
    return {d: bytes(b) for d, b in out.items()}


# ----------------------------------------------------- route B (verify)
def assemble_day_gather(src: dict, day: int, cache: dict, shape=(NLAT, NLON), chunk=CHUNK,
                        inflate=None) -> bytes:
    """Verify route: per output row, gather typed segments from cached chunk arrays."""
    nlat, nlon = shape
    ct, cy, cx = chunk
    inflate = inflate or (lambda key: inflate_chunk(src, key))
    t0 = day - day % ct
    t = day - t0
    result = array.array("H")
    for y in range(nlat):
        y0, r = y - y % cy, y % cy
        for x0 in range(0, nlon, cx):
            key = (t0, y0, x0)
            arr = cache.get(key)
            if arr is None:
                arr = array.array("H")
                arr.frombytes(inflate(key))
                if sys.byteorder != "little":
                    arr.byteswap()
                cache[key] = arr
            start = (t * cy + r) * cx
            result.extend(arr[start:start + min(cx, nlon - x0)])
    if len(result) != nlat * nlon:
        fail(f"gathered {len(result)} values for day {day}")
    if sys.byteorder != "little":
        result.byteswap()
    return result.tobytes()


# ------------------------------------------------------------ statistics
def stats_counter(sample: bytes) -> dict:
    """Build-side statistics via a Counter over the typed array."""
    vals = array.array("H")
    vals.frombytes(sample)
    if sys.byteorder != "little":
        vals.byteswap()
    counts = collections.Counter(vals)
    fill = counts.pop(FILL, 0)
    if not counts:
        fail("sample holds only fill")
    bad = sorted(v for v in counts if v > VALID_MAX)
    if bad:
        fail(f"non-fill values outside 0..{VALID_MAX}: {bad[:10]}")
    mode_value, mode_count = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    top = max(mode_count, fill)
    return {
        "fill_count": fill,
        "nonfill_count": len(vals) - fill,
        "nonfill_min": min(counts),
        "nonfill_max": max(counts),
        "stored_min": min(counts),
        "stored_max": FILL if fill else max(counts),
        "distinct_nonfill": len(counts),
        "count_0": counts.get(0, 0),
        "count_360": counts.get(360, 0),
        "count_gt_255": sum(c for v, c in counts.items() if v > 255),
        "mode_share": round(top / len(vals), 6),
    }


def stats_bytes(sample: bytes) -> dict:
    """Verify-side statistics via bytes.count on each 2-byte pattern (independent of Counter)."""
    if len(sample) != SAMPLE_BYTES:
        fail(f"sample has {len(sample)} bytes")
    # Count each candidate value by scanning aligned 2-byte words with memoryview.
    words = memoryview(sample).cast("H") if sys.byteorder == "little" else None
    if words is None:
        arr = array.array("H")
        arr.frombytes(sample)
        arr.byteswap()
        words = memoryview(arr.tobytes()).cast("H")
    hist = [0] * 65536
    for w in words:
        hist[w] += 1
    fill = hist[FILL]
    present = [v for v in range(65536) if hist[v] and v != FILL]
    if not present:
        fail("sample holds only fill")
    if present[-1] > VALID_MAX:
        fail(f"non-fill values outside 0..{VALID_MAX}: {[v for v in present if v > VALID_MAX][:10]}")
    top = max(max(hist[v] for v in present), fill)
    return {
        "fill_count": fill,
        "nonfill_count": VALUE_COUNT - fill,
        "nonfill_min": present[0],
        "nonfill_max": present[-1],
        "stored_min": present[0],
        "stored_max": FILL if fill else present[-1],
        "distinct_nonfill": len(present),
        "count_0": hist[0],
        "count_360": hist[360],
        "count_gt_255": sum(hist[256:VALID_MAX + 1]),
        "mode_share": round(top / VALUE_COUNT, 6),
    }


def check_degeneracy(st: dict, label: str) -> None:
    if st["nonfill_count"] < MIN_NONFILL:
        fail(f"{label}: only {st['nonfill_count']} non-fill cells")
    if st["distinct_nonfill"] < MIN_DISTINCT_NONFILL:
        fail(f"{label}: only {st['distinct_nonfill']} distinct non-fill values")
    if st["mode_share"] >= MAX_MODE_SHARE:
        fail(f"{label}: one value holds {st['mode_share']:.3f} of the grid")
    share = st["fill_count"] / VALUE_COUNT
    if not FILL_SHARE_RANGE[0] <= share <= FILL_SHARE_RANGE[1]:
        fail(f"{label}: fill share {share:.4f} outside {FILL_SHARE_RANGE}")


# --------------------------------------------------------- download checks
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def cmd_years(_args) -> int:
    print(" ".join(str(y) for y in YEARS))
    return 0


def cmd_size(args) -> int:
    print(PINS[args.year][0])
    return 0


def cmd_check_head(args) -> int:
    size, etag, last_modified, _sha = PINS[args.year]
    text = Path(args.headers).read_text(encoding="latin-1")
    # Use the last response block (after redirects / proxy CONNECT lines).
    blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip().startswith("HTTP/")]
    if not blocks:
        fail("no HTTP response in HEAD output")
    last = blocks[-1]
    status = last.splitlines()[0]
    if " 200" not in status:
        fail(f"HEAD status {status!r}")
    headers = {}
    for line in last.splitlines()[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    got = (int(headers.get("content-length", "-1")), headers.get("etag"), headers.get("last-modified"))
    if got != (size, etag, last_modified):
        fail(f"th_{args.year}.nc upstream drift: HEAD {got} != pinned {(size, etag, last_modified)}")
    print(f"head ok th_{args.year}.nc size={size} etag={etag} last-modified={last_modified}")
    return 0


def cmd_check_file(args) -> int:
    path = Path(args.path)
    size, _etag, _lm, sha = PINS[args.year]
    if not path.is_file():
        return 1
    if path.stat().st_size != size:
        print(f"{path.name}: size {path.stat().st_size} != {size}", file=sys.stderr)
        return 1
    with path.open("rb") as fh:
        if fh.read(8) != h5lite.HDF5_SIGNATURE:
            print(f"{path.name}: missing HDF5 signature", file=sys.stderr)
            return 1
    if sha:
        got = sha256_file(path)
        if got != sha:
            print(f"{path.name}: sha256 {got} != pinned {sha}", file=sys.stderr)
            return 1
    return 0


def cmd_check_downloads(args) -> int:
    dl = Path(args.downloads)
    page = (dl / LICENSE_PAGE).read_text(encoding="utf-8", errors="replace")
    for needle in LICENSE_NEEDLES:
        if needle not in page:
            fail(f"licence page lacks {needle!r}")
    total = 0
    observed = []
    for year in YEARS:
        path = dl / file_name(year)
        if cmd_check_file(argparse.Namespace(year=year, path=str(path))) != 0:
            fail(f"{path.name} failed size/signature/sha256 check")
        src = open_year(path, year)
        days = [day_index(d) for d in selected_dates(year)]
        grids = assemble_days_rowcopy(src, days)
        for d, g in grids.items():
            st = stats_counter(g)
            check_degeneracy(st, f"{year} day {d}")
        observed.append((year, path.stat().st_size, sha256_file(path)))
        total += path.stat().st_size
        print(f"[check] {path.name}: {len(src['table'])} chunks, {len(days)} selected days decoded OK "
              f"(description={src['description']!r})")
    if total != EXPECTED_SOURCE_BYTES:
        fail(f"source bytes {total} != {EXPECTED_SOURCE_BYTES}")
    with (dl / "sha256.observed.tsv").open("w", encoding="utf-8") as fh:
        fh.write("year\tsize_bytes\tsha256\n")
        for row in observed:
            fh.write("\t".join(str(x) for x in row) + "\n")
    print(f"[check] all {len(YEARS)} files valid, {total} bytes; sha256 written to sha256.observed.tsv")
    return 0


# ------------------------------------------------------------------ build
def load_manifest_series(manifest: Path) -> dict:
    doc = tomllib.loads(manifest.read_text(encoding="utf-8"))
    for s in doc.get("series", []):
        if s.get("id") == SERIES_ID:
            return s
    fail(f"manifest has no series {SERIES_ID}")
    return {}


def cmd_build(args) -> int:
    dl = Path(args.downloads)
    root = Path(args.data_root)
    series_dir = root / "samples" / DATASET_ID / SERIES_ID
    index_dir = root / "index" / DATASET_ID
    filtered_dir = root / "filtered" / DATASET_ID
    if series_dir.exists():
        shutil.rmtree(series_dir)
    series_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    masks = set()
    per_year = {}
    for year in YEARS:
        path = dl / file_name(year)
        if cmd_check_file(argparse.Namespace(year=year, path=str(path))) != 0:
            fail(f"{path.name} missing or invalid; run download.sh")
        src = open_year(path, year, "name")
        dates = selected_dates(year)
        grids = assemble_days_rowcopy(src, [day_index(d) for d in dates])
        for day in dates:
            g = grids[day_index(day)]
            st = stats_counter(g)
            check_degeneracy(st, str(day))
            vals = array.array("H")
            vals.frombytes(g)
            masks.add(hashlib.sha256(bytes(1 if v == FILL else 0 for v in vals)).hexdigest())
            rel = sample_rel(day)
            out = root / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(g)
            rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
                "element_size_bytes": 2, "sample_size_bytes": len(g), "value_count": VALUE_COUNT,
                "shape": [NLAT, NLON], "axes": ["lat_north_to_south", "lon_west_to_east"],
                "date": day.isoformat(), "day_index": day_index(day), "source_file": file_name(year),
                "fill_value": FILL, **st, "sha256": hashlib.sha256(g).hexdigest(),
            })
        per_year[year] = {"description": src["description"], "chunks": len(src["table"]), "days": len(dates)}
        print(f"[build] {year}: {len(dates)} samples")
    total = sum(r["sample_size_bytes"] for r in rows)
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    fill_shares = [r["fill_count"] / VALUE_COUNT for r in rows]
    stats = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(rows), "total_size_bytes": total,
        "value_count": len(rows) * VALUE_COUNT, "distinct_fill_masks": len(masks),
        "fill_share_min": round(min(fill_shares), 6), "fill_share_max": round(max(fill_shares), 6),
        "nonfill_min": min(r["nonfill_min"] for r in rows), "nonfill_max": max(r["nonfill_max"] for r in rows),
        "samples_with_360": sum(1 for r in rows if r["count_360"]), "per_year": per_year,
        "share_gt_255_of_nonfill": round(sum(r["count_gt_255"] for r in rows) / sum(r["nonfill_count"] for r in rows), 6),
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"[build] {len(rows)} samples, {total} bytes; stats: {json.dumps(stats, sort_keys=True)}")
    series = load_manifest_series(Path(args.manifest))
    if (series.get("sample_count"), series.get("total_size_bytes")) != (len(rows), total):
        fail(f"manifest sample_count/total_size_bytes {(series.get('sample_count'), series.get('total_size_bytes'))} "
             f"!= realized {(len(rows), total)}")
    return 0


# ----------------------------------------------------------------- verify
def cmd_verify(args) -> int:
    dl = Path(args.downloads)
    root = Path(args.data_root)
    series = load_manifest_series(Path(args.manifest))
    for key, want in (("numeric_kind", "uint"), ("bit_width", 16), ("endianness", "little"), ("role", "primary")):
        if series.get(key) != want:
            fail(f"manifest series {key}={series.get(key)!r} != {want!r}")
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        fail("duplicate sample_path in index")
    expected_paths = []
    seen_hashes = set()
    total = 0
    for year in YEARS:
        path = dl / file_name(year)
        if cmd_check_file(argparse.Namespace(year=year, path=str(path))) != 0:
            fail(f"{path.name} missing or invalid")
        src = open_year(path, year, "creation_order")
        cache: dict = {}
        current_block = None
        for day in selected_dates(year):
            di = day_index(day)
            if di >= src["ndays"]:
                fail(f"{day} beyond file length")
            block = di - di % CHUNK[0]
            if block != current_block:
                cache.clear()
                current_block = block
            ref = assemble_day_gather(src, di, cache)
            rel = sample_rel(day)
            expected_paths.append(rel)
            sample_file = root / rel
            got = sample_file.read_bytes()
            if got != ref:
                fail(f"{rel}: bytes differ from independent re-decode")
            st = stats_bytes(got)
            check_degeneracy(st, str(day))
            row = by_path.get(rel)
            if row is None:
                fail(f"{rel}: missing from index")
            want_row = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": SAMPLE_BYTES,
                "value_count": VALUE_COUNT, "date": day.isoformat(), "day_index": di,
                "source_file": file_name(year), "fill_value": FILL, **st,
                "sha256": hashlib.sha256(got).hexdigest(),
            }
            for k, v in want_row.items():
                if row.get(k) != v:
                    fail(f"{rel}: index {k}={row.get(k)!r} != recomputed {v!r}")
            h = want_row["sha256"]
            if h in seen_hashes:
                fail(f"{rel}: duplicate sample content")
            seen_hashes.add(h)
            total += len(got)
        print(f"[verify] {year}: {len(selected_dates(year))} samples match")
    if sorted(expected_paths) != sorted(by_path):
        fail("index rows do not match the expected selection")
    on_disk = sorted(str(p.relative_to(root)) for p in (root / "samples" / DATASET_ID).rglob("*") if p.is_file())
    if on_disk != sorted(expected_paths):
        fail(f"sample tree has {len(on_disk)} files, expected {len(expected_paths)}")
    if len(rows) != EXPECTED_SAMPLES:
        fail(f"{len(rows)} samples != {EXPECTED_SAMPLES}")
    if (series.get("sample_count"), series.get("total_size_bytes")) != (len(rows), total):
        fail(f"manifest sample_count/total_size_bytes != realized {(len(rows), total)}")
    print(f"[verify] OK: {len(rows)} samples, {total} bytes, all byte-identical to the independent decode")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("years")
    p = sub.add_parser("size"); p.add_argument("--year", type=int, required=True)
    p = sub.add_parser("check-head"); p.add_argument("--year", type=int, required=True); p.add_argument("--headers", required=True)
    p = sub.add_parser("check-file"); p.add_argument("--year", type=int, required=True); p.add_argument("--path", required=True)
    p = sub.add_parser("check-downloads"); p.add_argument("--downloads", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--manifest", required=True)
    args = ap.parse_args(argv)
    fn = {"years": cmd_years, "size": cmd_size, "check-head": cmd_check_head, "check-file": cmd_check_file,
          "check-downloads": cmd_check_downloads, "build": cmd_build, "verify": cmd_verify}[args.cmd]
    try:
        return fn(args)
    except (RecipeError, h5lite.H5Error) as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
