#!/usr/bin/env python3
"""Selection, byte-range discovery, download planning, checks and build for
the Sentinel-5P TROPOMI L2__NO2___ RPRO (processor 02.04.00) per-pixel
``PRODUCT/qa_value`` (native uint8, scale_factor 0.01, _FillValue 255).

Each L2__NO2___ granule is a 0.45-0.62 GB NetCDF4/HDF5 file, but qa_value is a
single stored chunk of ~130-160 KB.  The recipe therefore never fetches whole
files:

* ``discover`` (author time, run by discover.sh) walks the HDF5 metadata of
  each selected granule through a curl-backed 16 KiB page cache and pins every
  metadata page run it touched plus the exact byte extent of the qa_value
  chunk in scripts/ranges.tsv (offset, length, SHA-256), together with the
  object size and S3 ETag from the bucket listing.
* download.sh fetches exactly those ranges with ``curl -r`` (``If-Match`` on
  the pinned ETag); ``plan``/``check-downloads`` validate length + SHA-256 of
  every range and re-parse every granule from its local ranges only.
* ``build`` parses each granule from its local ranges (a sparse view: any read
  outside the pinned ranges is an error), checks the Fletcher-32 trailer of
  the chunk, inflates it (shuffle with 1-byte elements is the identity) and
  writes the (scanline, 450) uint8 array exactly as stored, fill 255 kept.

The HDF5 reader (h5lite) and the sparse range reader (SparseSource + struct
shim) are imported unchanged from the accepted recipe
datasets/meeo_s5p_tropomi_hcho_processing_quality_flag_word_u32/scripts.
Network I/O happens only in ``discover`` (curl subprocesses, author time) and
in download.sh (curl).  build/verify use local files only.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import re
import statistics
import sys
import tomllib
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[2]
HCHO_SCRIPTS = REPO_ROOT / "datasets" / "meeo_s5p_tropomi_hcho_processing_quality_flag_word_u32" / "scripts"
if not (HCHO_SCRIPTS / "h5lite.py").is_file() or not (HCHO_SCRIPTS / "s5p_pqf.py").is_file():
    raise SystemExit(f"FATAL: shared HDF5/range reader not found under {HCHO_SCRIPTS}")
sys.path.insert(0, str(HCHO_SCRIPTS))
import h5lite  # noqa: E402  (shared reader, unchanged)
import s5p_pqf as PQF  # noqa: E402  (SparseSource + struct shim for h5lite)

SparseSource = PQF.SparseSource

DATASET_ID = "meeo_s5p_tropomi_no2_rpro_qa_value_u8"
SERIES_ID = "s5p_tropomi_no2_qa_value_u8"
NATURAL_RECORD_KIND = "s5p_tropomi_l2_no2_orbit_granule_qa_value_swath"
BUCKET_URL = "https://meeo-s5p.s3.amazonaws.com"
PRODUCT = "L2__NO2___"
PROCESSOR = "020400"
PROCESSOR_ATTR = "2.4.0"
VAR_PATH = ("PRODUCT", "qa_value")
SOURCE_FIELD = "/".join(VAR_PATH)

# ----------------------------------------------------------------- selection
# RPRO L2__NO2___ processor 02.04.00 covers 2018-05-01 .. 2022-07-25 on the
# bucket (2018-04-30 and part of 2018 also hold the older 01.02.02 RPRO
# files; RPRO 2024+ is 02.06.00; OFFL 2022-07-26+ is 02.04.00..02.09.01 with
# changed qa definitions from 02.05).  Only 020400 RPRO files are used.
# Slot k (0..128) = listing day FIRST_DAY + 12*k (all <= LAST_DAY).
# Candidates of a day = keys under that day's prefix that match KEY_RE
# (stream RPRO, processor field exactly 020400, sensing start on that day),
# ordered by |sensing-start time of day - 10:00 UTC| (then key): the fixed
# orbit slot is the orbit starting closest to 10:00 UTC (daylight swath over
# Africa / Europe / the Indian Ocean); if it fails the row-count or content
# rule, the next-closest orbit of the same day is taken.
FIRST_DAY = dt.date(2018, 5, 1)
LAST_DAY = dt.date(2022, 7, 25)
STEP_DAYS = 12
TARGET_SECONDS = 10 * 3600
SWITCH_DAY = dt.date(2019, 8, 6)  # 7 km -> 5.5 km along-track sampling
KEY_RE = re.compile(
    r"^RPRO/L2__NO2___/(\d{4})/(\d{2})/(\d{2})/"
    r"(S5P_RPRO_L2__NO2____(\d{8})T(\d{6})_(\d{8}T\d{6})_(\d{5})_(\d{2})_020400_(\d{8}T\d{6}))\.nc$"
)

RANGES_PATH = SCRIPT_DIR / "ranges.tsv"
RANGES_HEADER = "granule_id\tkey\tobject_size\tetag\tkind\tstart\tlength\tsha256\n"
# Pinned from discover.sh output on 2026-12-24 (129 granules, 645 ranges).
RANGES_SHA256 = "18b71c0313bea0386c5b2d0e56f2ab0e57b1558d495b2644f867371413fc6a56"
EXPECTED_DOWNLOAD_BYTES = 34_181_608
SAMPLE_COUNT = 129

REGISTRY_NAME = "sentinel5p.yaml"
REGISTRY_NEEDLES = PQF.REGISTRY_NEEDLES
NOTICE_NAME = "Sentinel_Data_Legal_Notice.pdf"

# ---------------------------------------------------------- structure spec
U8_DATATYPE = bytes.fromhex("100000000100000000000800")  # fixed-point v1, LE, unsigned, 8 bit
FILTERS = [(2, 1, (1,)), (1, 1, (3,)), (3, 0, ())]  # shuffle(1) + deflate(3) + fletcher32
NCOLS = 450
ROWS_BEFORE_SWITCH = (3245, 3246)
ROWS_AFTER_SWITCH = (4172, 4173)
TITLE_BEFORE = "TROPOMI/S5P NO2 1-Orbit L2 Swath 7.0x3.5km"
TITLE_AFTER = "TROPOMI/S5P NO2 1-Orbit L2 Swath 5.5x3.5km"
FILL = 255
VALID_MAX = 100
LONG_NAME = "data quality value"
# Content rule (identical in discover, build and verify), on the stored codes.
MIN_DISTINCT = 15
MAX_MODAL_SHARE = 0.80  # modal share must be strictly below
MAX_FILL_SHARE = 0.10
MIN_POSITIVE_SHARE = 0.20  # share of codes 1..100


class LayoutError(h5lite.H5Error):
    """Unexpected type / filters / chunking: always fatal, never skipped."""


def fail(message: str) -> None:
    raise SystemExit(f"FATAL: {message}")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------- fletcher32
def fletcher32(data: bytes) -> int:
    """HDF5 H5_checksum_fletcher32: big-endian 16-bit words, odd trailing byte
    as the high half of a final word, one's-complement folding every 360
    words."""
    sum1 = sum2 = 0
    n = len(data) // 2
    pos = 0
    while n:
        t = min(n, 360)
        n -= t
        for _ in range(t):
            sum1 += (data[pos] << 8) | data[pos + 1]
            pos += 2
            sum2 += sum1
        sum1 = (sum1 & 0xFFFF) + (sum1 >> 16)
        sum2 = (sum2 & 0xFFFF) + (sum2 >> 16)
    if len(data) % 2:
        sum1 += data[pos] << 8
        sum2 += sum1
        sum1 = (sum1 & 0xFFFF) + (sum1 >> 16)
        sum2 = (sum2 & 0xFFFF) + (sum2 >> 16)
    sum1 = (sum1 & 0xFFFF) + (sum1 >> 16)
    sum2 = (sum2 & 0xFFFF) + (sum2 >> 16)
    return (sum2 << 16) | sum1


def unfilter_chunk(stored: bytes, expected: int) -> bytes:
    """Reverse fletcher32 (check + strip the little-endian trailer), deflate
    and shuffle(1) (identity) of the qa_value chunk."""
    if len(stored) < 8:
        raise h5lite.H5Error("stored chunk too short")
    body, trailer = stored[:-4], int.from_bytes(stored[-4:], "little")
    got = fletcher32(body)
    if got != trailer:
        raise h5lite.H5Error(f"Fletcher-32 mismatch: computed {got:#010x}, trailer {trailer:#010x}")
    out = zlib.decompress(body)
    if len(out) != expected:
        raise h5lite.H5Error(f"inflated chunk is {len(out)} bytes, expected rows*450 = {expected}")
    return out


# ---------------------------------------------------------------- decoding
def open_variable(h5: h5lite.H5File, link_index: str = "name") -> int:
    addr = h5.root_addr
    for name in VAR_PATH:
        links = h5.links(addr, index=link_index)
        if name not in links:
            raise LayoutError(f"link {name!r} not found")
        addr = links[name]
    return addr


def era_for(sensing_date: str) -> str:
    d = dt.date(int(sensing_date[:4]), int(sensing_date[4:6]), int(sensing_date[6:8]))
    return "7km" if d < SWITCH_DAY else "5.5km"


def granule_meta(h5: h5lite.H5File, var_addr: int, granule_id: str, era: str) -> dict:
    root = h5.attributes(h5.root_addr)
    title = TITLE_BEFORE if era == "7km" else TITLE_AFTER
    for key, want in (("processor_version", PROCESSOR_ATTR), ("title", title), ("id", granule_id)):
        if root.get(key) != want:
            raise LayoutError(f"root attribute {key}={root.get(key)!r}, expected {want!r}")
    attrs = h5.attributes(var_addr)
    checks = {
        "long_name": attrs.get("long_name") == LONG_NAME,
        "_FillValue": attrs.get("_FillValue") == [FILL],
        "valid_min": attrs.get("valid_min") == [0],
        "valid_max": attrs.get("valid_max") == [VALID_MAX],
        "add_offset": attrs.get("add_offset") == [0.0],
        "units": attrs.get("units") == "1",
        "scale_factor": isinstance(attrs.get("scale_factor"), list) and len(attrs["scale_factor"]) == 1
        and abs(attrs["scale_factor"][0] - 0.01) < 1e-7,
    }
    bad = [k for k, ok in checks.items() if not ok]
    if bad:
        raise LayoutError(f"qa_value attributes {bad} unexpected: { {k: attrs.get(k) for k in bad} }")
    return {
        "processor_version": root["processor_version"],
        "product_version": root.get("product_version"),
        "algorithm_version": root.get("algorithm_version"),
        "title": root["title"],
        "time_coverage_start": root.get("time_coverage_start"),
        "time_coverage_end": root.get("time_coverage_end"),
        "orbit": (root.get("orbit") or [None])[0],
        "scale_factor": attrs["scale_factor"][0],
    }


def chunk_layout(h5: h5lite.H5File, var_addr: int, era: str):
    info = h5.dataset(var_addr)
    shape = tuple(info["shape"])
    if len(shape) != 3 or shape[0] != 1 or shape[2] != NCOLS:
        raise LayoutError(f"unexpected shape {shape}")
    if info["datatype"] != U8_DATATYPE:
        raise LayoutError(f"unexpected datatype {info['datatype'].hex()}")
    if info["filters"] != FILTERS:
        raise LayoutError(f"unexpected filter pipeline {info['filters']}")
    rows = shape[1]
    want_chunk = (1, rows, NCOLS, 1)
    if info.get("layout_class") != 2 or tuple(info.get("chunk_dims", ())) != want_chunk:
        raise LayoutError(f"unexpected layout {info.get('layout_class')} {info.get('chunk_dims')}")
    entries, _final = h5.chunk_index(info["chunk_btree"], 4)
    if len(entries) != 1:
        raise LayoutError(f"{len(entries)} chunks, expected exactly 1")
    size, mask, offsets, addr = entries[0]
    if mask != 0 or tuple(offsets) != (0, 0, 0, 0):
        raise LayoutError(f"chunk mask {mask} offsets {offsets}")
    allowed = ROWS_BEFORE_SWITCH if era == "7km" else ROWS_AFTER_SWITCH
    if rows not in allowed:
        # off-nominal (partial) orbit: a selection skip, not a layout error
        raise h5lite.H5Error(f"off-nominal scanline count {rows} (allowed {allowed})")
    return shape, addr, size


def decode_granule(src, granule_id: str, sensing_date: str, prefetch: bool = False) -> tuple[bytes, dict]:
    era = era_for(sensing_date)
    h5 = h5lite.H5File(src)
    var = open_variable(h5)
    meta = granule_meta(h5, var, granule_id, era)
    shape, addr, size = chunk_layout(h5, var, era)
    if prefetch:
        # discover: also touch the link creation-order index used by
        # verify_qa.py so that its metadata pages are pinned as well
        if open_variable(h5, "creation_order") != var:
            raise LayoutError("name and creation-order indexes disagree")
        src.fetch_exact(addr, size)
    sample = unfilter_chunk(src.read(addr, addr + size), shape[1] * NCOLS)
    meta.update({"era": era, "shape": list(shape), "rows": shape[1], "chunk_addr": addr,
                 "stored_bytes": size, "fletcher32": int.from_bytes(src.read(addr + size - 4, addr + size), "little")})
    return sample, meta


def profile(sample: bytes) -> dict:
    n = len(sample)
    counts = collections.Counter(sample)
    fill = counts.get(FILL, 0)
    zero = counts.get(0, 0)
    out_of_range = sum(c for v, c in counts.items() if v > VALID_MAX and v != FILL)
    modal, modal_count = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    non_fill = sorted(v for v in counts if v != FILL)
    return {
        "value_count": n,
        "fill_count": fill,
        "zero_count": zero,
        "fill_fraction": round(fill / n, 8),
        "zero_fraction": round(zero / n, 8),
        "positive_fraction": round((n - fill - zero) / n, 8),
        "out_of_range_count": out_of_range,
        "distinct_values": len(counts),
        "modal_value": modal,
        "modal_fraction": round(modal_count / n, 8),
        "min": non_fill[0] if non_fill else None,
        "max_non_fill": non_fill[-1] if non_fill else None,
        "sha256": sha256_hex(sample),
    }


def content_problems(prof: dict) -> list[str]:
    problems = []
    if prof["out_of_range_count"]:
        problems.append(f"{prof['out_of_range_count']} codes outside 0..100 and != 255")
    if prof["distinct_values"] < MIN_DISTINCT:
        problems.append(f"distinct values {prof['distinct_values']} < {MIN_DISTINCT}")
    if prof["modal_fraction"] >= MAX_MODAL_SHARE:
        problems.append(f"modal share {prof['modal_fraction']} >= {MAX_MODAL_SHARE}")
    if prof["fill_fraction"] > MAX_FILL_SHARE:
        problems.append(f"fill share {prof['fill_fraction']} > {MAX_FILL_SHARE}")
    if prof["positive_fraction"] < MIN_POSITIVE_SHARE:
        problems.append(f"share of codes 1..100 {prof['positive_fraction']} < {MIN_POSITIVE_SHARE}")
    return problems


# --------------------------------------------------------------- selection
def slot_days() -> list[dt.date]:
    out = []
    d = FIRST_DAY
    while d <= LAST_DAY:
        out.append(d)
        d += dt.timedelta(days=STEP_DAYS)
    return out


def listing_prefix(d: dt.date) -> str:
    return f"RPRO/{PRODUCT}/{d.year:04d}/{d.month:02d}/{d.day:02d}/"


def cmd_prefixes(_args) -> None:
    for d in slot_days():
        print(listing_prefix(d))


def listing_file(listing_dir: Path, prefix: str) -> Path:
    return listing_dir / (prefix.strip("/").replace("/", "_") + ".xml")


def candidate_order(cands: list[dict]) -> list[dict]:
    def key(c):
        hh, mm, ss = int(c["start_time"][:2]), int(c["start_time"][2:4]), int(c["start_time"][4:6])
        return (abs(hh * 3600 + mm * 60 + ss - TARGET_SECONDS), c["key"])
    return sorted(cands, key=key)


def parse_listing(text: str, prefix: str) -> list[dict]:
    if "<IsTruncated>false</IsTruncated>" not in text:
        fail(f"listing for {prefix} is truncated or malformed")
    day = prefix.rstrip("/").split("/")[-3:]
    out = []
    for block in re.findall(r"<Contents>(.*?)</Contents>", text, re.S):
        key = re.search(r"<Key>([^<]*)</Key>", block).group(1)
        m = KEY_RE.match(key)
        if not m or not key.startswith(prefix) or m.group(5) != "".join(day):
            continue
        etag = re.search(r"<ETag>([^<]*)</ETag>", block).group(1).replace("&quot;", "").strip('"')
        size = int(re.search(r"<Size>(\d+)</Size>", block).group(1))
        out.append({"key": key, "granule_id": m.group(4), "sensing_date": m.group(5),
                    "start_time": m.group(6), "orbit": int(m.group(8)), "size": size, "etag": etag})
    return candidate_order(out)


def cmd_discover(args) -> None:
    listing_dir = Path(args.listing_dir)
    rows_out = [RANGES_HEADER]
    total = 0
    skips = 0
    for k, d in enumerate(slot_days()):
        prefix = listing_prefix(d)
        cands = parse_listing(listing_file(listing_dir, prefix).read_text(encoding="utf-8"), prefix)
        # Orbit completeness is enforced per candidate by the scanline-count
        # check (partial orbits have off-nominal row counts); some days list
        # fewer than the usual 14-15 orbits (e.g. 2019-04-02: 10).
        if not cands:
            fail(f"{prefix}: no RPRO 020400 orbits listed")
        if len(cands) < 12:
            print(f"slot {k:03d} note: only {len(cands)} 020400 orbits listed under {prefix}", file=sys.stderr)
        chosen = None
        for rank, cand in enumerate(cands):
            src = SparseSource(cand["size"], url=f"{BUCKET_URL}/{cand['key']}", etag=cand["etag"])
            try:
                sample, meta = decode_granule(src, cand["granule_id"], cand["sensing_date"], prefetch=True)
            except LayoutError as exc:
                fail(f"slot {k} {cand['granule_id']}: layout: {exc}")
            except h5lite.H5Error as exc:
                problems = [f"structure: {exc}"]
            else:
                prof = profile(sample)
                problems = content_problems(prof)
            if problems:
                skips += 1
                print(f"slot {k:03d} skip rank {rank} {cand['granule_id']}: {problems}", file=sys.stderr)
                continue
            chosen = (cand, src, meta, prof, rank)
            break
        if chosen is None:
            fail(f"slot {k}: no candidate under {prefix} passes")
        cand, src, meta, prof, rank = chosen
        pieces = [("meta", s, n) for s, n in src.page_runs()]
        pieces.append(("chunk", meta["chunk_addr"], meta["stored_bytes"]))
        for kind, start, length in pieces:
            data = src.read(start, start + length)
            rows_out.append("\t".join([cand["granule_id"], cand["key"], str(cand["size"]), cand["etag"],
                                       kind, str(start), str(length), sha256_hex(data)]) + "\n")
            total += length
        print(f"slot {k:03d} {cand['granule_id']} rank={rank} rows={meta['rows']} pieces={len(pieces)} "
              f"bytes={sum(p[2] for p in pieces)} distinct={prof['distinct_values']} "
              f"modal={prof['modal_value']}@{prof['modal_fraction']:.3f} zero={prof['zero_fraction']:.3f} "
              f"fill={prof['fill_count']}", file=sys.stderr)
    text = "".join(rows_out)
    Path(args.out).write_text(text, encoding="utf-8")
    print(f"ranges.tsv sha256={sha256_hex(text.encode())} download_bytes={total} "
          f"granules={len(slot_days())} skipped_candidates={skips}")


# -------------------------------------------------------------- inventory
def load_ranges() -> list[dict]:
    raw = RANGES_PATH.read_bytes()
    if sha256_hex(raw) != RANGES_SHA256:
        fail(f"ranges.tsv sha256 {sha256_hex(raw)} != pinned {RANGES_SHA256}")
    lines = raw.decode("utf-8").splitlines(keepends=True)
    if lines[0] != RANGES_HEADER:
        fail("ranges.tsv header mismatch")
    out = []
    for line in lines[1:]:
        g, key, size, etag, kind, start, length, sha = line.rstrip("\n").split("\t")
        if not KEY_RE.match(key) or not key.endswith(f"/{g}.nc"):
            fail(f"ranges.tsv key {key!r} is not an RPRO 020400 L2__NO2___ key of {g}")
        out.append({"granule_id": g, "key": key, "object_size": int(size), "etag": etag, "kind": kind,
                    "start": int(start), "length": int(length), "sha256": sha})
    if sum(r["length"] for r in out) != EXPECTED_DOWNLOAD_BYTES:
        fail("ranges.tsv byte total mismatch")
    return out


def granules(ranges: list[dict]) -> list[dict]:
    order: dict[str, dict] = {}
    for r in ranges:
        g = order.setdefault(r["granule_id"], {"granule_id": r["granule_id"], "key": r["key"],
                                                "object_size": r["object_size"], "etag": r["etag"],
                                                "ranges": []})
        g["ranges"].append(r)
    if len(order) != SAMPLE_COUNT:
        fail(f"ranges.tsv lists {len(order)} granules, expected {SAMPLE_COUNT}")
    for g in order.values():
        m = KEY_RE.match(g["key"])
        g["sensing_date"] = m.group(5)
        g["start_time"] = m.group(6)
        g["orbit"] = int(m.group(8))
    return list(order.values())


def range_path(downloads: Path, r: dict) -> Path:
    return downloads / "ranges" / r["granule_id"] / f"{r['start']:012d}_{r['length']}.bin"


def range_ok(path: Path, r: dict) -> bool:
    if not path.is_file() or path.stat().st_size != r["length"]:
        return False
    return sha256_hex(path.read_bytes()) == r["sha256"]


# Per-transfer curl options (each --config block is a separate operation).
CURL_BLOCK_OPTIONS = (
    "fail", "silent", "show-error", "location", "retry = 10", "retry-delay = 5",
    "retry-all-errors", "connect-timeout = 60", "speed-limit = 1024", "speed-time = 120",
    'user-agent = "openzl-public-datasets-s5p-no2-qa/1.0"',
)


def cmd_plan(args) -> None:
    downloads = Path(args.downloads)
    blocks = []
    for r in load_ranges():
        final = range_path(downloads, r)
        if range_ok(final, r):
            continue
        part = final.with_name(final.name + ".part")
        if range_ok(part, r):
            part.replace(final)
            continue
        final.parent.mkdir(parents=True, exist_ok=True)
        part.unlink(missing_ok=True)
        final.unlink(missing_ok=True)
        blocks.append("\n".join([
            f'url = "{BUCKET_URL}/{r["key"]}"',
            f'output = "{part}"',
            f'range = "{r["start"]}-{r["start"] + r["length"] - 1}"',
            f'header = "If-Match: \\"{r["etag"]}\\""',
            *CURL_BLOCK_OPTIONS,
        ]) + "\n")
    Path(args.config).write_text("next\n".join(blocks), encoding="utf-8")
    print(f"plan: {len(blocks)} ranges to fetch")


def local_source(downloads: Path, g: dict) -> SparseSource:
    segments = []
    for r in g["ranges"]:
        path = range_path(downloads, r)
        data = path.read_bytes()
        if len(data) != r["length"] or sha256_hex(data) != r["sha256"]:
            fail(f"range {path} failed its size/SHA-256 check")
        segments.append((r["start"], data))
    return SparseSource(g["object_size"], segments=segments)


def check_license(downloads: Path) -> None:
    text = (downloads / REGISTRY_NAME).read_text(encoding="utf-8")
    for needle in REGISTRY_NEEDLES:
        if needle not in text:
            fail(f"registry yaml lacks {needle!r}")
    pdf = (downloads / NOTICE_NAME).read_bytes()
    if not pdf.startswith(b"%PDF-") or len(pdf) < 20000:
        fail("legal notice is not a PDF of plausible size")


def decode_all(downloads: Path, consumer) -> None:
    for g in granules(load_ranges()):
        src = local_source(downloads, g)
        try:
            sample, meta = decode_granule(src, g["granule_id"], g["sensing_date"])
        except h5lite.H5Error as exc:
            fail(f"{g['granule_id']}: {exc}")
        prof = profile(sample)
        problems = content_problems(prof)
        if problems:
            fail(f"{g['granule_id']}: content rule failed: {problems}")
        consumer(g, sample, meta, prof)


def cmd_check_downloads(args) -> None:
    downloads = Path(args.downloads)
    check_license(downloads)
    n = [0]

    def consumer(g, sample, meta, prof):
        n[0] += 1

    decode_all(downloads, consumer)
    print(f"check-downloads: license evidence ok, {n[0]} granules decode (Fletcher-32 ok) "
          f"and pass the content rule")


# ------------------------------------------------------------------- build
def sample_rel(g: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{g['granule_id']}.bin"


def index_row(g: dict, meta: dict, prof: dict) -> dict:
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "role": "primary",
        "sample_path": sample_rel(g),
        "numeric_kind": "uint",
        "bit_width": 8,
        "endianness": "little",
        "element_size_bytes": 1,
        "sample_size_bytes": prof["value_count"],
        "value_count": prof["value_count"],
        "rows": meta["rows"],
        "sample_shape": [meta["rows"], NCOLS],
        "sample_axes": ["scanline", "ground_pixel"],
        "source_shape": meta["shape"],
        "along_track_era": meta["era"],
        "natural_record_kind": NATURAL_RECORD_KIND,
        "source_field": SOURCE_FIELD,
        "source_key": g["key"],
        "source_etag": g["etag"],
        "source_object_size": g["object_size"],
        "granule_id": g["granule_id"],
        "orbit": g["orbit"],
        "sensing_date": g["sensing_date"],
        "sensing_start_time": g["start_time"],
        "processor_version": meta["processor_version"],
        "product_version": meta["product_version"],
        "algorithm_version": meta["algorithm_version"],
        "title": meta["title"],
        "stored_chunk_bytes": meta["stored_bytes"],
        "fletcher32": meta["fletcher32"],
        "scale_factor": meta["scale_factor"],
        "fill_value": FILL,
        "fill_count": prof["fill_count"],
        "fill_fraction": prof["fill_fraction"],
        "zero_count": prof["zero_count"],
        "zero_fraction": prof["zero_fraction"],
        "distinct_values": prof["distinct_values"],
        "modal_value": prof["modal_value"],
        "modal_fraction": prof["modal_fraction"],
        "min": prof["min"],
        "max_non_fill": prof["max_non_fill"],
        "sha256": prof["sha256"],
    }


def cmd_build(args) -> None:
    import selftest_s5p_qa

    selftest_s5p_qa.main(quiet=True)
    downloads = Path(args.downloads)
    root = Path(args.data_root)
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    if out_dir.exists():
        for old in out_dir.glob("*.bin"):
            old.unlink()
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []

    def emit(g, sample, meta, prof):
        path = root / sample_rel(g)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(sample)
        tmp.replace(path)
        rows.append(index_row(g, meta, prof))
        print(f"{g['granule_id']} rows={meta['rows']} distinct={prof['distinct_values']} "
              f"modal={prof['modal_value']}@{prof['modal_fraction']:.3f} zero={prof['zero_count']} "
              f"fill={prof['fill_count']}")

    decode_all(downloads, emit)
    index_dir = root / "index" / DATASET_ID
    index_dir.mkdir(parents=True, exist_ok=True)
    (index_dir / "samples.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows),
                                             encoding="utf-8")
    filtered = root / "filtered" / DATASET_ID
    filtered.mkdir(parents=True, exist_ok=True)
    total_values = sum(r["value_count"] for r in rows)
    summary = {
        "samples": len(rows),
        "total_values": total_values,
        "total_size_bytes": total_values,
        "median_values": statistics.median(r["value_count"] for r in rows),
        "rows_histogram": dict(collections.Counter(str(r["rows"]) for r in rows)),
        "fill_values_total": sum(r["fill_count"] for r in rows),
        "zero_values_total": sum(r["zero_count"] for r in rows),
        "max_zero_fraction": max(r["zero_fraction"] for r in rows),
        "max_modal_fraction": max(r["modal_fraction"] for r in rows),
    }
    (filtered / "build_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n",
                                                 encoding="utf-8")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    print(f"build: {len(rows)} samples, {total_values} values/bytes; "
          f"manifest says {series[0].get('sample_count') if series else '?'} / "
          f"{series[0].get('total_size_bytes') if series else '?'}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("prefixes")
    p = sub.add_parser("discover")
    p.add_argument("--listing-dir", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--downloads", required=True)
    p.add_argument("--config", required=True)
    p = sub.add_parser("check-downloads")
    p.add_argument("--downloads", required=True)
    p = sub.add_parser("build")
    p.add_argument("--downloads", required=True)
    p.add_argument("--data-root", required=True)
    p.add_argument("--manifest", required=True)
    args = parser.parse_args()
    {"prefixes": cmd_prefixes, "discover": cmd_discover, "plan": cmd_plan,
     "check-downloads": cmd_check_downloads, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
