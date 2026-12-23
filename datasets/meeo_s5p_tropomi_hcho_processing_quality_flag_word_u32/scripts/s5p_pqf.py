#!/usr/bin/env python3
"""Selection, byte-range discovery, download planning, checks and build for
the Sentinel-5P TROPOMI L2__HCHO__ (processor 02.04.01) per-pixel
``processing_quality_flags`` word.

Each L2__HCHO__ granule is a ~750 MB NetCDF4/HDF5 file; the flag variable is
only ~350 KB stored.  The recipe therefore never fetches whole files:

* ``discover`` (author time, run by discover.sh) walks the HDF5 metadata of
  each selected granule through a curl-backed page cache (16 KiB pages) and
  pins every metadata page run it touched plus the exact byte extent of each
  stored chunk of PRODUCT/SUPPORT_DATA/DETAILED_RESULTS/processing_quality_flags
  in scripts/ranges.tsv (offset, length, SHA-256), together with the object
  size and S3 ETag from the bucket listing.
* download.sh fetches exactly those ranges with ``curl -r`` (``If-Match`` on
  the pinned ETag) and ``plan``/``check-downloads`` validate length + SHA-256
  of every range, then re-parse every granule from the local ranges only.
* ``build`` parses each granule from its local ranges (a sparse view: any read
  outside the pinned ranges is an error), inflates each chunk, reverses the
  HDF5 shuffle filter (4-byte elements), assembles the full stored array
  (1, scanline, ground_pixel=450) in row-major order and writes it unchanged
  as little-endian uint32, 0xFFFFFFFF fill words kept in place.

Network I/O happens only in ``discover`` (curl subprocesses, author time) and
in download.sh (curl).  build/verify use local files only.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import statistics
import struct
import subprocess
import sys
import tomllib
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import h5lite  # noqa: E402

DATASET_ID = "meeo_s5p_tropomi_hcho_processing_quality_flag_word_u32"
SERIES_ID = "s5p_tropomi_hcho_processing_quality_flags_u32"
NATURAL_RECORD_KIND = "s5p_tropomi_l2_hcho_orbit_granule_processing_quality_flags_swath"
BUCKET_URL = "https://meeo-s5p.s3.amazonaws.com"
PRODUCT = "L2__HCHO__"
PROCESSOR = "020401"
PROCESSOR_ATTR = "02.04.01"
TITLE = "TROPOMI/S5P Tropospheric Formaldehyde HCHO"
VAR_PATH = ("PRODUCT", "SUPPORT_DATA", "DETAILED_RESULTS", "processing_quality_flags")

# ----------------------------------------------------------------- selection
# Processor 02.04.01 HCHO exists on the bucket as RPRO 2018-05 .. 2022-07
# (mixed with 01.01.05 files until 2018-11) and as OFFL 2022-08 .. 2023-07
# (OFFL 2023-08 .. 2023-11 is 02.05.00, later months 02.06.01+).  Orbits
# before 2019-08-06 use the original 7 x 3.5 km along-track sampling (about
# 3245 scanlines per orbit); from 2019-08-06 TROPOMI runs at 5.5 x 3.5 km
# (4172-4173 scanlines).  Only the 5.5 km regime is kept.  Window:
# 2019-08 .. 2023-07 = 48 calendar months, stream RPRO up to 2022-07, OFFL
# from 2022-08.  Granule i (0..47) comes from month i of the window, listing
# day 15 (2019-08-15 is after the switch), and the candidate list = keys of
# that day whose filename matches KEY_RE (processor field exactly 020401,
# stream folder = filename stream) sorted by sensing start; the first
# candidate at position (5*i + j) mod n, j = 0, 1, ..., that passes the
# structural checks and the content rule is pinned.
SAMPLE_COUNT = 48
WINDOW_START = (2019, 8)
WINDOW_MONTHS = 48
OFFL_FROM = (2022, 8)
LISTING_DAY = 15
KEY_RE = re.compile(
    r"^(RPRO|OFFL)/L2__HCHO__/(\d{4})/(\d{2})/(\d{2})/"
    r"(S5P_(RPRO|OFFL)_L2__HCHO___(\d{8}T\d{6})_(\d{8}T\d{6})_(\d{5})_(\d{2})_020401_(\d{8}T\d{6}))\.nc$"
)

PAGE = 16384
RANGES_PATH = SCRIPT_DIR / "ranges.tsv"
RANGES_HEADER = "granule_id\tkey\tobject_size\tetag\tkind\tstart\tlength\tsha256\n"
# Pinned from discover.sh output on 2026-12-23 (48 granules, 576 ranges).
RANGES_SHA256 = "a72263c80ed0935d81dfe6bfbf0a87c2a8d9a86b5abbdd19f1c319154f6910c5"
EXPECTED_DOWNLOAD_BYTES = 26_911_689

REGISTRY_NAME = "sentinel5p.yaml"
REGISTRY_NEEDLES = (
    "Name: Sentinel-5P Level 2",
    "License: https://sentinel.esa.int/documents/247904/690755/Sentinel_Data_Legal_Notice",
    "arn:aws:s3:::meeo-s5p/OFFL/",
    "arn:aws:s3:::meeo-s5p/RPRO/",
)
NOTICE_NAME = "Sentinel_Data_Legal_Notice.pdf"

# ---------------------------------------------------------- structure spec
U32_LE_DATATYPE = bytes.fromhex("100000000400000000002000")  # fixed-point v1, LE, unsigned, 32 bit
FILTERS = [(2, 1, (4,)), (1, 1, (9,))]  # shuffle(element size 4), deflate(level 9); no fletcher32
CHUNK_COLS = 225
# Chunk rows = ceil(rows / 2): (1, 2086, 225) for 4172-scanline orbits and
# (1, 2087, 225) for 4173-scanline orbits (one padded row in the second
# row-chunk), always 2 x 2 = 4 chunks.  Layout chunk dims carry the element
# size as a trailing 4.
NCOLS = 450
ALLOWED_ROWS = (4172, 4173)
FILL = 0xFFFFFFFF
LONG_NAME = "Processing quality flags"
# Content rule (identical in discover, build and verify), on the stored words.
MIN_DISTINCT = 20
MAX_MODAL_SHARE = 0.70
MAX_FILL_SHARE = 0.10
MIN_UPPER16_SHARE = 0.05  # share of non-fill words with bits 16..31 set


def fail(message: str) -> None:
    raise SystemExit(f"FATAL: {message}")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ------------------------------------------------------------ sparse source
class SparseSource:
    """Read-only, length-``size`` view of a remote object of which only some
    byte ranges are present.  Local mode: ``segments`` = [(start, bytes)];
    a read must fall inside one segment.  Remote mode (discover only):
    ``url`` given; missing 16 KiB pages are fetched with curl and recorded."""

    def __init__(self, size: int, segments=None, url: str | None = None, etag: str | None = None):
        self.size = size
        self.segments: list[tuple[int, bytes]] = sorted(segments or [])
        self.url = url
        self.etag = etag
        self.pages: dict[int, bytes] = {}
        self.exact: list[tuple[int, bytes]] = []
        self.fetched_bytes = 0
        self.requests = 0

    # -- remote helpers (discover)
    def _curl(self, lo: int, hi: int) -> bytes:
        cmd = ["curl", "--fail", "--silent", "--show-error", "--location", "--retry", "8",
               "--retry-delay", "3", "--retry-all-errors", "--max-time", "300", "-r", f"{lo}-{hi - 1}"]
        if self.etag:
            cmd += ["-H", f'If-Match: "{self.etag}"']
        data = subprocess.run(cmd + [self.url], capture_output=True, check=True).stdout
        if len(data) != hi - lo:
            raise h5lite.H5Error(f"range {lo}-{hi - 1}: got {len(data)} bytes")
        self.fetched_bytes += len(data)
        self.requests += 1
        return data

    def _ensure_pages(self, a: int, b: int) -> None:
        need = [p for p in range(a // PAGE, (b - 1) // PAGE + 1) if p not in self.pages]
        i = 0
        while i < len(need):
            j = i
            while j + 1 < len(need) and need[j + 1] == need[j] + 1:
                j += 1
            lo, hi = need[i] * PAGE, min((need[j] + 1) * PAGE, self.size)
            data = self._curl(lo, hi)
            for p in range(need[i], need[j] + 1):
                self.pages[p] = data[(p - need[i]) * PAGE:(p - need[i] + 1) * PAGE]
            i = j + 1

    def fetch_exact(self, start: int, length: int) -> None:
        if not any(s <= start and start + length <= s + len(d) for s, d in self.exact):
            self.exact.append((start, self._curl(start, start + length)))

    def page_runs(self) -> list[tuple[int, int]]:
        runs: list[list[int]] = []
        for p in sorted(self.pages):
            if runs and runs[-1][1] == p:
                runs[-1][1] = p + 1
            else:
                runs.append([p, p + 1])
        return [(a * PAGE, min(b * PAGE, self.size) - a * PAGE) for a, b in runs]

    # -- common interface
    def read(self, a: int, b: int) -> bytes:
        if a < 0 or b > self.size or a > b:
            raise h5lite.H5Error(f"read {a}..{b} outside object of {self.size} bytes")
        if a == b:
            return b""
        for start, data in self.segments if self.url is None else self.exact:
            if start <= a and b <= start + len(data):
                return data[a - start:b - start]
        if self.url is None:
            raise h5lite.H5Error(f"bytes {a}..{b} are not inside any pinned range")
        self._ensure_pages(a, b)
        first = a // PAGE
        blob = b"".join(self.pages[p] for p in range(first, (b - 1) // PAGE + 1))
        return blob[a - first * PAGE:b - first * PAGE]

    def __len__(self) -> int:
        return self.size

    def __getitem__(self, key):
        if isinstance(key, slice):
            if key.step not in (None, 1):
                raise h5lite.H5Error("strided read")
            a = 0 if key.start is None else key.start
            b = self.size if key.stop is None else min(key.stop, self.size)
            return self.read(a, b)
        return self.read(key, key + 1)[0]


class _StructShim:
    """``struct`` stand-in for h5lite: unpack_from on a SparseSource reads the
    needed bytes first; everything else is the real module."""

    def __getattr__(self, name):
        return getattr(struct, name)

    @staticmethod
    def unpack_from(fmt, buffer, offset=0):
        if isinstance(buffer, SparseSource):
            return struct.unpack(fmt, buffer.read(offset, offset + struct.calcsize(fmt)))
        return struct.unpack_from(fmt, buffer, offset)


h5lite.struct = _StructShim()


# ---------------------------------------------------------------- decoding
def unshuffle4(planes: bytes) -> bytes:
    """Reverse the HDF5 shuffle filter for 4-byte elements: byte plane k
    (bytes k of every element, stored contiguously) -> byte k of each word."""
    if len(planes) % 4:
        raise h5lite.H5Error("shuffled chunk length is not a multiple of 4")
    n = len(planes) // 4
    out = bytearray(len(planes))
    for k in range(4):
        out[k::4] = planes[k * n:(k + 1) * n]
    return bytes(out)


def assemble(rows: int, ncols: int, chunk_rows: int, chunk_cols: int, chunks: dict) -> bytearray:
    """Place unshuffled chunk word bytes (full padded chunk, C order) into a
    C-order [rows][ncols] uint32 array; every chunk key must be present."""
    expected = {(r0, c0) for r0 in range(0, rows, chunk_rows) for c0 in range(0, ncols, chunk_cols)}
    if set(chunks) != expected:
        raise h5lite.H5Error(
            f"chunk keys {sorted(set(chunks) ^ expected)[:6]} missing or unexpected"
        )
    out = bytearray(4 * rows * ncols)
    row_bytes = 4 * chunk_cols
    for (r0, c0), words in chunks.items():
        if len(words) != 4 * chunk_rows * chunk_cols:
            raise h5lite.H5Error("decoded chunk has the wrong size")
        width = min(chunk_cols, ncols - c0) * 4
        for r in range(min(chunk_rows, rows - r0)):
            dst = 4 * ((r0 + r) * ncols + c0)
            out[dst:dst + width] = words[r * row_bytes:r * row_bytes + width]
    return out


def open_variable(h5: h5lite.H5File, link_index: str = "name") -> int:
    addr = h5.root_addr
    for name in VAR_PATH:
        links = h5.links(addr, index=link_index)
        if name not in links:
            raise h5lite.H5Error(f"link {name!r} not found")
        addr = links[name]
    return addr


def granule_meta(h5: h5lite.H5File, var_addr: int, granule_id: str) -> dict:
    root = h5.attributes(h5.root_addr)
    for key, want in (("processor_version", PROCESSOR_ATTR), ("title", TITLE), ("id", granule_id)):
        if root.get(key) != want:
            raise h5lite.H5Error(f"root attribute {key}={root.get(key)!r}, expected {want!r}")
    attrs = h5.attributes(var_addr)
    if attrs.get("long_name") != LONG_NAME:
        raise h5lite.H5Error(f"long_name {attrs.get('long_name')!r}")
    if attrs.get("_FillValue") != [FILL]:
        raise h5lite.H5Error(f"_FillValue {attrs.get('_FillValue')!r}")
    meanings = attrs.get("flag_meanings")
    values = attrs.get("flag_values")
    masks = attrs.get("flag_masks")
    if not isinstance(meanings, str) or not isinstance(values, list):
        raise h5lite.H5Error("flag_meanings/flag_values missing")
    return {
        "processor_version": root["processor_version"],
        "product_version": root.get("product_version"),
        "time_coverage_start": root.get("time_coverage_start"),
        "time_coverage_end": root.get("time_coverage_end"),
        "orbit": root.get("orbit"),
        "flag_table_sha256": sha256_hex(json.dumps(
            {"meanings": meanings, "values": values, "masks": masks}, sort_keys=True).encode()),
        "flag_value_count": len(values),
        "flag_values": values,
        "flag_masks": masks,
    }


def chunk_layout(h5: h5lite.H5File, var_addr: int):
    info = h5.dataset(var_addr)
    shape = info["shape"]
    if len(shape) != 3 or shape[0] != 1 or shape[2] != NCOLS or shape[1] not in ALLOWED_ROWS:
        raise h5lite.H5Error(f"unexpected shape {shape}")
    if info["datatype"] != U32_LE_DATATYPE:
        raise h5lite.H5Error(f"unexpected datatype {info['datatype'].hex()}")
    want_chunk = (1, (shape[1] + 1) // 2, CHUNK_COLS, 4)
    if info.get("layout_class") != 2 or tuple(info.get("chunk_dims", ())) != want_chunk:
        raise h5lite.H5Error(f"unexpected layout {info.get('layout_class')} {info.get('chunk_dims')}")
    if info["filters"] != FILTERS:
        raise h5lite.H5Error(f"unexpected filters {info['filters']}")
    entries, _final = h5.chunk_index(info["chunk_btree"], 4)
    if len(entries) != 4:
        raise h5lite.H5Error(f"{len(entries)} chunks, expected 4")
    out = []
    for size, mask, offsets, addr in entries:
        if mask != 0:
            raise h5lite.H5Error(f"chunk {offsets} has filter mask {mask}")
        if offsets[0] != 0 or offsets[3] != 0 or offsets[1] % want_chunk[1] or offsets[2] % CHUNK_COLS:
            raise h5lite.H5Error(f"unaligned chunk offsets {offsets}")
        out.append((offsets[1], offsets[2], addr, size))
    return shape, want_chunk, out


def decode_granule(src: SparseSource, granule_id: str, prefetch: bool = False) -> tuple[bytes, dict]:
    h5 = h5lite.H5File(src)
    var = open_variable(h5)
    meta = granule_meta(h5, var, granule_id)
    shape, chunk_dims, chunks = chunk_layout(h5, var)
    if prefetch:
        # discover: also touch the link creation-order index used by
        # verify_pqf.py so that its metadata pages are pinned as well
        if open_variable(h5, "creation_order") != var:
            raise h5lite.H5Error("name and creation-order indexes disagree")
        for _r0, _c0, addr, size in chunks:
            src.fetch_exact(addr, size)
    words = {}
    for r0, c0, addr, size in chunks:
        if (r0, c0) in words:
            raise h5lite.H5Error(f"duplicate chunk {(r0, c0)}")
        planes = zlib.decompress(src.read(addr, addr + size))
        words[(r0, c0)] = unshuffle4(planes)
    sample = assemble(shape[1], NCOLS, chunk_dims[1], CHUNK_COLS, words)
    meta.update({
        "shape": list(shape),
        "rows": shape[1],
        "chunk_dims": list(chunk_dims[:3]),
        "chunks": [{"row0": r0, "col0": c0, "addr": a, "size": s} for r0, c0, a, s in sorted(chunks)],
        "stored_bytes": sum(s for _r, _c, _a, s in chunks),
    })
    return bytes(sample), meta


def profile(sample: bytes, flag_values: list[int]) -> dict:
    n = len(sample) // 4
    words = struct.unpack(f"<{n}I", sample)
    counts = collections.Counter(words)
    fill = counts.get(FILL, 0)
    valid = n - fill
    allowed_low = {v for v in flag_values if v < 256}
    bad_low = sum(c for w, c in counts.items() if w != FILL and (w & 0xFF) not in allowed_low)
    upper = sum(c for w, c in counts.items() if w != FILL and w >> 16)
    bit31 = sum(c for w, c in counts.items() if w != FILL and w >> 31)
    modal, modal_count = counts.most_common(1)[0]
    non_fill = sorted(w for w in counts if w != FILL)
    bits = collections.Counter()
    for w, c in counts.items():
        if w != FILL:
            for b in range(32):
                if w >> b & 1:
                    bits[b] += c
    return {
        "value_count": n,
        "fill_count": fill,
        "fill_fraction": round(fill / n, 8),
        "distinct_words": len(counts),
        "modal_word": modal,
        "modal_fraction": round(modal_count / n, 8),
        "success_fraction": round(sum(c for w, c in counts.items() if w != FILL and w & 0xFF == 0) / n, 8),
        "upper16_fraction_of_valid": round(upper / valid, 8) if valid else 0.0,
        "low_byte_codes_outside_flag_values": bad_low,
        "non_fill_words_with_bit31": bit31,
        "min": non_fill[0] if non_fill else None,
        "max_non_fill": non_fill[-1] if non_fill else None,
        "highest_bit_set": max(bits) if bits else None,
        "bits_set": sorted(bits),
        "sha256": sha256_hex(sample),
    }


def content_problems(prof: dict) -> list[str]:
    problems = []
    if prof["distinct_words"] < MIN_DISTINCT:
        problems.append(f"distinct words {prof['distinct_words']} < {MIN_DISTINCT}")
    if prof["modal_fraction"] > MAX_MODAL_SHARE:
        problems.append(f"modal share {prof['modal_fraction']} > {MAX_MODAL_SHARE}")
    if prof["fill_fraction"] > MAX_FILL_SHARE:
        problems.append(f"fill share {prof['fill_fraction']} > {MAX_FILL_SHARE}")
    if prof["upper16_fraction_of_valid"] < MIN_UPPER16_SHARE:
        problems.append(f"upper-16-bit share {prof['upper16_fraction_of_valid']} < {MIN_UPPER16_SHARE}")
    if prof["non_fill_words_with_bit31"]:
        problems.append(f"{prof['non_fill_words_with_bit31']} non-fill words set undeclared bit 31")
    if prof["low_byte_codes_outside_flag_values"]:
        problems.append(f"{prof['low_byte_codes_outside_flag_values']} words with undeclared low-byte code")
    return problems


# --------------------------------------------------------------- selection
def window_months() -> list[tuple[int, int]]:
    y, m = WINDOW_START
    out = []
    for _ in range(WINDOW_MONTHS):
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def stream_for(y: int, m: int) -> str:
    return "OFFL" if (y, m) >= OFFL_FROM else "RPRO"


def selected_slots() -> list[tuple[int, int, int, str]]:
    months = window_months()
    out = []
    for i in range(SAMPLE_COUNT):
        y, m = months[i]
        out.append((i, y, m, stream_for(y, m)))
    return out


def listing_prefix(y: int, m: int, stream: str) -> str:
    return f"{stream}/{PRODUCT}/{y:04d}/{m:02d}/{LISTING_DAY:02d}/"


def cmd_prefixes(_args) -> None:
    seen = set()
    for _i, y, m, stream in selected_slots():
        p = listing_prefix(y, m, stream)
        if p not in seen:
            seen.add(p)
            print(p)


def listing_file(listing_dir: Path, prefix: str) -> Path:
    return listing_dir / (prefix.strip("/").replace("/", "_") + ".xml")


def parse_listing(text: str, prefix: str) -> list[dict]:
    if "<IsTruncated>false</IsTruncated>" not in text:
        fail(f"listing for {prefix} is truncated or malformed")
    out = []
    for block in re.findall(r"<Contents>(.*?)</Contents>", text, re.S):
        key = re.search(r"<Key>([^<]*)</Key>", block).group(1)
        m = KEY_RE.match(key)
        if not m or not key.startswith(prefix) or m.group(1) != m.group(6):
            continue
        etag = re.search(r"<ETag>([^<]*)</ETag>", block).group(1).replace("&quot;", "").strip('"')
        size = int(re.search(r"<Size>(\d+)</Size>", block).group(1))
        out.append({"key": key, "granule_id": m.group(5), "sensing_start": m.group(7),
                    "orbit": int(m.group(9)), "size": size, "etag": etag})
    return sorted(out, key=lambda r: (r["sensing_start"], r["key"]))


def cmd_discover(args) -> None:
    listing_dir = Path(args.listing_dir)
    rows_out = [RANGES_HEADER]
    flag_sha = None
    used = set()
    total = 0
    for i, y, m, stream in selected_slots():
        prefix = listing_prefix(y, m, stream)
        cands = parse_listing(listing_file(listing_dir, prefix).read_text(encoding="utf-8"), prefix)
        if not cands:
            fail(f"no 020401 candidates under {prefix}")
        n = len(cands)
        chosen = None
        for j in range(n):
            cand = cands[(5 * i + j) % n]
            if cand["key"] in used:
                continue
            src = SparseSource(cand["size"], url=f"{BUCKET_URL}/{cand['key']}", etag=cand["etag"])
            try:
                sample, meta = decode_granule(src, cand["granule_id"], prefetch=True)
                prof = profile(sample, meta["flag_values"])
                problems = content_problems(prof)
                if flag_sha is None:
                    flag_sha = meta["flag_table_sha256"]
                if meta["flag_table_sha256"] != flag_sha:
                    problems.append("flag table differs from the first granule")
            except h5lite.H5Error as exc:
                problems = [f"structure: {exc}"]
            if problems:
                print(f"slot {i:02d} skip {cand['granule_id']}: {problems}", file=sys.stderr)
                continue
            chosen = (cand, src, meta, prof)
            break
        if chosen is None:
            fail(f"slot {i}: no candidate under {prefix} passes")
        cand, src, meta, prof = chosen
        used.add(cand["key"])
        pieces = [("meta", s, l) for s, l in src.page_runs()]
        pieces += [("chunk", c["addr"], c["size"]) for c in meta["chunks"]]
        for kind, start, length in pieces:
            data = src.read(start, start + length)
            rows_out.append("\t".join([cand["granule_id"], cand["key"], str(cand["size"]), cand["etag"],
                                       kind, str(start), str(length), sha256_hex(data)]) + "\n")
            total += length
        print(f"slot {i:02d} {cand['granule_id']} rows={meta['rows']} pieces={len(pieces)} "
              f"bytes={sum(p[2] for p in pieces)} distinct={prof['distinct_words']} "
              f"modal={prof['modal_word']:#x}@{prof['modal_fraction']:.3f} fill={prof['fill_count']}",
              file=sys.stderr)
    text = "".join(rows_out)
    Path(args.out).write_text(text, encoding="utf-8")
    print(f"ranges.tsv sha256={sha256_hex(text.encode())} download_bytes={total} flag_table_sha256={flag_sha}")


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
    return list(order.values())


def range_path(downloads: Path, r: dict) -> Path:
    return downloads / "ranges" / r["granule_id"] / f"{r['start']:012d}_{r['length']}.bin"


def range_ok(path: Path, r: dict) -> bool:
    if not path.is_file() or path.stat().st_size != r["length"]:
        return False
    return sha256_hex(path.read_bytes()) == r["sha256"]


# Per-transfer curl options: in a --config file with several transfers each
# block is a separate operation (separated by "next"), so range, If-Match and
# the retry/stall options must be repeated in every block.
CURL_BLOCK_OPTIONS = (
    "fail", "silent", "show-error", "location", "retry = 10", "retry-delay = 5",
    "retry-all-errors", "connect-timeout = 60", "speed-limit = 1024", "speed-time = 120",
    'user-agent = "openzl-public-datasets-s5p-hcho-pqf/1.0"',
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


def decode_all(downloads: Path, consumer) -> dict:
    flag_sha = None
    for g in granules(load_ranges()):
        src = local_source(downloads, g)
        try:
            sample, meta = decode_granule(src, g["granule_id"])
        except h5lite.H5Error as exc:
            fail(f"{g['granule_id']}: {exc}")
        prof = profile(sample, meta["flag_values"])
        problems = content_problems(prof)
        if problems:
            fail(f"{g['granule_id']}: content rule failed: {problems}")
        if flag_sha is None:
            flag_sha = meta["flag_table_sha256"]
        if meta["flag_table_sha256"] != flag_sha:
            fail(f"{g['granule_id']}: flag table differs")
        consumer(g, sample, meta, prof)
    return {"flag_table_sha256": flag_sha}


def cmd_check_downloads(args) -> None:
    downloads = Path(args.downloads)
    check_license(downloads)
    n = [0]

    def consumer(g, sample, meta, prof):
        n[0] += 1

    decode_all(downloads, consumer)
    print(f"check-downloads: license evidence ok, {n[0]} granules decode and pass the content rule")


# ------------------------------------------------------------------- build
def sample_rel(g: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{g['granule_id']}.bin"


def index_row(g: dict, meta: dict, prof: dict) -> dict:
    m = KEY_RE.match(g["key"])
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "role": "primary",
        "sample_path": sample_rel(g),
        "numeric_kind": "uint",
        "bit_width": 32,
        "endianness": "little",
        "element_size_bytes": 4,
        "sample_size_bytes": 4 * prof["value_count"],
        "value_count": prof["value_count"],
        "sample_shape": [meta["rows"], NCOLS],
        "sample_axes": ["scanline", "ground_pixel"],
        "source_shape": meta["shape"],
        "natural_record_kind": NATURAL_RECORD_KIND,
        "source_field": "/".join(VAR_PATH),
        "source_key": g["key"],
        "source_etag": g["etag"],
        "source_object_size": g["object_size"],
        "granule_id": g["granule_id"],
        "stream": m.group(1),
        "orbit": int(m.group(9)),
        "sensing_start": m.group(7),
        "processor_version": meta["processor_version"],
        "product_version": meta["product_version"],
        "flag_table_sha256": meta["flag_table_sha256"],
        "stored_chunk_bytes": meta["stored_bytes"],
        "fill_value": FILL,
        "fill_count": prof["fill_count"],
        "fill_fraction": prof["fill_fraction"],
        "distinct_words": prof["distinct_words"],
        "modal_word": prof["modal_word"],
        "modal_fraction": prof["modal_fraction"],
        "success_fraction": prof["success_fraction"],
        "upper16_fraction_of_valid": prof["upper16_fraction_of_valid"],
        "min": prof["min"],
        "max_non_fill": prof["max_non_fill"],
        "highest_bit_set": prof["highest_bit_set"],
        "sha256": prof["sha256"],
    }


def cmd_build(args) -> None:
    import selftest_s5p_pqf

    selftest_s5p_pqf.main(quiet=True)
    # the self-test imports this file as module ``s5p_pqf``, which re-installs
    # a shim bound to *that* module's SparseSource class; restore ours.
    h5lite.struct = _StructShim()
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
        print(f"{g['granule_id']} rows={meta['rows']} distinct={prof['distinct_words']} "
              f"modal={prof['modal_word']:#x}@{prof['modal_fraction']:.3f} fill={prof['fill_count']}")

    summary = decode_all(downloads, emit)
    index_dir = root / "index" / DATASET_ID
    index_dir.mkdir(parents=True, exist_ok=True)
    (index_dir / "samples.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows),
                                             encoding="utf-8")
    filtered = root / "filtered" / DATASET_ID
    filtered.mkdir(parents=True, exist_ok=True)
    total_values = sum(r["value_count"] for r in rows)
    summary.update({
        "samples": len(rows),
        "total_values": total_values,
        "total_size_bytes": 4 * total_values,
        "median_values": statistics.median(r["value_count"] for r in rows),
        "fill_words_total": sum(r["fill_count"] for r in rows),
    })
    (filtered / "build_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n",
                                                 encoding="utf-8")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    print(f"build: {len(rows)} samples, {total_values} values, {4 * total_values} bytes; "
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
