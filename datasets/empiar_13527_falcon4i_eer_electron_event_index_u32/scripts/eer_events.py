#!/usr/bin/env python3
"""EMPIAR-13527 Falcon 4i EER movies: per-frame electron event addresses (uint32).

Pure standard library. Each deposited .eer movie is a little-endian BigTIFF
(magic 43) whose IFDs sit at the end of the file. Every TIFF page is one EER
hardware frame: 4096 x 4096 sensor, compression 65001 (EER 7-bit run-length
code), one strip, plus a per-frame XML metadata blob (private tag 65002) stored
just before the strip; page 0 additionally carries the acquisition XML (tag
65001). Frames are written in reverse order (page 0 at the end of the file).

EER 65001 symbol stream (bits read LSB-first from the little-endian strip):
    pos = 0
    repeat: r = next 7 bits; pos += r
            if pos >= 4096*4096: stop           (must land exactly on 2^24)
            if r == 127: continue               (run continuation)
            s = next 4 bits                     (2x2 sub-pixel code)
            emit pos; pos += 1
The strip is then zero-padded to a 16-byte boundary. Each emitted pos is the
sensor address row*4096 + column of one detected electron. One sample = one
frame = the ascending uint32 little-endian list of its event addresses. The
sub-pixel codes are decoded and checked but not emitted.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import re
import struct
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "empiar_13527_falcon4i_eer_electron_event_index_u32"
SERIES_ID = "falcon4i_eer_event_index_u32"
ENTRY_KEY = "EMPIAR-13527"
ENTRY_TITLE = "Rabbit Aldolase, Laser Phase Plate TEM, Laser-OFF dataset 1 (A1)"
ENTRY_DOI = "10.6019/EMPIAR-13527"
BASE_URL = "https://ftp.ebi.ac.uk/empiar/world_availability/13527/data/A1_off/eer"
LICENSE_SENTENCE = (
    "All data in EMPIAR is freely and publicly available to the global community under the CC0 license"
)

SENSOR = 4096
NPIX = SENSOR * SENSOR  # 16,777,216
RLE_BITS = 7
RLE_CONT = (1 << RLE_BITS) - 1  # 127
SUB_BITS = 4
PAD_BYTES = 16  # strips are zero-padded to a 16-byte boundary
COMPRESSION_EER7 = 65001
TAG_ACQ_XML = 65001
TAG_FRAME_XML = 65002
N_MOVIES = 97
PAGE_FRACTIONS = (1, 2)  # selected pages: (k * n_frames) // 3 for k = 1, 2
PAGE_DIVISOR = 3
CAMERA = {"cameraName": "EF-Falcon", "commercialName": "Falcon 4i", "serialNumber": "23-17-A3L-KNT",
          "sensorImageHeight": "4096", "sensorImageWidth": "4096"}
FRAME_META = {"decompressionAlgorithmVersion": "V1", "nrOfSubPixelPerDirection": "2",
              "pixelFormat": "EerEncoding", "rleCodeLength": "7"}
NAME_RE = re.compile(r"^2025-08-(19|21)_\d{2}\.\d{2}\.\d{2}_[Aa]ldolase_(tuesday|thursday)(_\d+-\d+)?\.eer$")

# Semantic limits shared by download, build and verify.
COUNT_TOL = 12  # |events - frame_dose * 2^24|; frame dose is printed with 6 decimals (+-8.4 events)
MIN_EVENTS, MAX_EVENTS = 150_000, 900_000  # per frame; probes: 337,058 and 349,537
DETECTED_FRACTION = (0.60, 1.00)  # events / (totalDose / numberOfFrames * 2^24); probes ~0.81
MAX_EMPTY_ROWS = 64  # sensor rows with no event in a frame
MAX_SUBPIXEL_SKEW = 0.10  # each of the 16 sub-pixel codes within 10 % of uniform
DOSE_RATE_RANGE = (4.0, 12.0)  # meanDoseRate e/px/s
FRAMES_RANGE = (1000, 4000)

RECIPE_DIR = Path(__file__).resolve().parent.parent
PINS_PATH = RECIPE_DIR / "scripts" / "eer_movies.tsv"
FRAME_PINS_PATH = RECIPE_DIR / "scripts" / "eer_frame_sha256.tsv"  # optional; recorded after the first verified download
PIN_FIELDS = ["file_name", "size_bytes", "etag", "first_ifd_offset", "acq_xml_offset", "acq_xml_bytes",
              "acq_xml_sha256", "n_frames", "total_dose", "mean_dose_rate", "exposure_time_s", "timestamp"]


class SourceError(RuntimeError):
    pass


# ------------------------------------------------------------------ EER codec


def decode_frame(strip: bytes, npix: int = NPIX) -> tuple[array, list[int], int]:
    """Decode one EER 7-bit strip. Returns (positions uint32, sub-pixel histogram, consumed bits)."""
    nbits = len(strip) * 8
    buf = strip + b"\0\0\0\0"
    fb = int.from_bytes
    out = array("I")
    append = out.append
    hist = [0] * 16
    p = 0
    pos = 0
    while True:
        if p + RLE_BITS > nbits:
            raise SourceError(f"bitstream exhausted at pos {pos} before reaching {npix}")
        v = fb(buf[p >> 3:(p >> 3) + 3], "little") >> (p & 7)
        r = v & RLE_CONT
        p += RLE_BITS
        pos += r
        if pos >= npix:
            break
        if r == RLE_CONT:
            continue
        if p + SUB_BITS > nbits:
            raise SourceError("bitstream exhausted inside a sub-pixel code")
        hist[(v >> RLE_BITS) & 15] += 1
        p += SUB_BITS
        append(pos)
        pos += 1
    if pos != npix:
        raise SourceError(f"final run lands on {pos}, expected exactly {npix}")
    return out, hist, p


def decode_frame_bitstring(strip: bytes, npix: int = NPIX) -> tuple[list[int], int]:
    """Independent decoder for verify: expands the strip to an LSB-first '0'/'1' string."""
    table = [format(b, "08b")[::-1] for b in range(256)]
    bits = "".join(table[b] for b in strip)
    n = len(bits)
    p = 0
    pos = 0
    events: list[int] = []
    while True:
        if p + 7 > n:
            raise SourceError("bitstring exhausted")
        r = int(bits[p:p + 7][::-1], 2)
        p += 7
        pos += r
        if pos >= npix:
            break
        if r == 127:
            continue
        if p + 4 > n:
            raise SourceError("bitstring exhausted in sub-pixel code")
        p += 4
        events.append(pos)
        pos += 1
    if pos != npix:
        raise SourceError("bitstring decoder overshoot")
    if "1" in bits[p:]:
        raise SourceError("bitstring decoder: non-zero padding")
    return events, p


def encode_frame(events: list[tuple[int, int]], npix: int = NPIX) -> bytes:
    """Reference EER 7-bit encoder used only by the self-test."""
    acc = 0
    nb = 0
    pos = 0

    def put(value: int, width: int) -> None:
        nonlocal acc, nb
        acc |= value << nb
        nb += width

    for e, s in events:
        d = e - pos
        if d < 0:
            raise ValueError("events must be strictly increasing")
        while d >= RLE_CONT:
            put(RLE_CONT, RLE_BITS)
            d -= RLE_CONT
        put(d, RLE_BITS)
        put(s, SUB_BITS)
        pos = e + 1
    d = npix - pos
    while d >= RLE_CONT:
        put(RLE_CONT, RLE_BITS)
        d -= RLE_CONT
    put(d, RLE_BITS)
    nbytes = -(-nb // (8 * PAD_BYTES)) * PAD_BYTES
    return acc.to_bytes(nbytes, "little")


# ------------------------------------------------------------------ TIFF / XML


def parse_xml_items(raw: bytes) -> dict[str, str]:
    text = raw.rstrip(b"\0").decode("utf-8")
    if not text.startswith("<metadata>") or not text.endswith("</metadata>"):
        raise SourceError("EER XML blob is not a <metadata> document")
    return {m.group(1): html.unescape(m.group(2))
            for m in re.finditer(r'<item name="([^"]+)"(?: unit="[^"]*")?>([^<]*)</item>', text)}


def parse_header16(raw: bytes) -> int:
    if len(raw) < 16:
        raise SourceError("BigTIFF header shorter than 16 bytes")
    magic, version, bytesize, zero, first = struct.unpack_from("<2sHHHQ", raw, 0)
    if magic != b"II" or version != 43 or bytesize != 8 or zero != 0:
        raise SourceError("not a little-endian BigTIFF file")
    return first


def parse_ifd(buf: bytes, base: int, off: int) -> tuple[dict[int, tuple[int, int, bytes]], int]:
    p = off - base
    if p < 0 or p + 8 > len(buf):
        raise SourceError(f"IFD at {off} outside the fetched tail")
    (n,) = struct.unpack_from("<Q", buf, p)
    if not 1 <= n <= 64 or p + 8 + 20 * n + 8 > len(buf):
        raise SourceError(f"bad IFD entry count {n} at {off}")
    tags = {}
    for i in range(n):
        tag, typ, cnt = struct.unpack_from("<HHQ", buf, p + 8 + 20 * i)
        tags[tag] = (typ, cnt, buf[p + 8 + 20 * i + 12:p + 8 + 20 * i + 20])
    (nxt,) = struct.unpack_from("<Q", buf, p + 8 + 20 * n)
    return tags, nxt


def tag_scalar(tags: dict, tag: int) -> int:
    if tag not in tags:
        raise SourceError(f"missing TIFF tag {tag}")
    typ, cnt, val = tags[tag]
    fmt = {3: "<H", 4: "<I", 16: "<Q"}.get(typ)
    if fmt is None or cnt != 1:
        raise SourceError(f"tag {tag} has type {typ} count {cnt}, expected one SHORT/LONG/LONG8")
    return struct.unpack_from(fmt, val)[0]


def tag_blob(tags: dict, tag: int) -> tuple[int, int]:
    typ, cnt, val = tags[tag]
    if typ not in (1, 7) or cnt <= 8:
        raise SourceError(f"tag {tag} is not an out-of-line byte blob")
    return struct.unpack("<Q", val)[0], cnt


def parse_tail(tail: bytes, tail_start: int, pin: dict) -> list[dict[str, int]]:
    """Walk the IFD chain inside the fetched tail and validate every page."""
    size = int(pin["size_bytes"])
    if len(tail) != size - tail_start:
        raise SourceError(f"tail has {len(tail)} bytes, expected {size - tail_start}")
    off = int(pin["first_ifd_offset"])
    pages = []
    seen = set()
    while off:
        if off in seen:
            raise SourceError("IFD chain loops")
        seen.add(off)
        tags, nxt = parse_ifd(tail, tail_start, off)
        page = len(pages)
        if tag_scalar(tags, 259) != COMPRESSION_EER7:
            raise SourceError(f"page {page}: compression {tag_scalar(tags, 259)} is not 65001 (EER 7-bit)")
        for tag, want in ((256, SENSOR), (257, SENSOR), (278, SENSOR)):
            if tag_scalar(tags, tag) != want:
                raise SourceError(f"page {page}: tag {tag} = {tag_scalar(tags, tag)}, expected {want}")
        if (tags[273][1], tags[279][1]) != (1, 1):
            raise SourceError(f"page {page}: expected exactly one strip")
        meta_off, meta_len = tag_blob(tags, TAG_FRAME_XML)
        strip_off, strip_len = tag_scalar(tags, 273), tag_scalar(tags, 279)
        gap = strip_off - (meta_off + meta_len)
        if not 0 <= gap <= 16 or strip_len % PAD_BYTES or not 100_000 <= strip_len <= 4_000_000:
            raise SourceError(f"page {page}: unexpected metadata/strip layout")
        if strip_off + strip_len > int(pin["first_ifd_offset"]) and page != 0:
            raise SourceError(f"page {page}: strip overlaps the IFD region")
        has_acq = TAG_ACQ_XML in tags
        if has_acq != (page == 0):
            raise SourceError(f"page {page}: acquisition XML tag misplaced")
        pages.append({"page": page, "meta_offset": meta_off, "meta_bytes": meta_len,
                      "strip_offset": strip_off, "strip_bytes": strip_len})
        if page == 0:
            xo, xl = tag_blob(tags, TAG_ACQ_XML)
            if (xo, xl) != (int(pin["acq_xml_offset"]), int(pin["acq_xml_bytes"])):
                raise SourceError("acquisition XML location differs from the pin")
        off = nxt
    if len(pages) != int(pin["n_frames"]):
        raise SourceError(f"{len(pages)} pages, expected numberOfFrames {pin['n_frames']}")
    xo = int(pin["acq_xml_offset"]) - tail_start
    xml = tail[xo:xo + int(pin["acq_xml_bytes"])]
    if hashlib.sha256(xml).hexdigest() != pin["acq_xml_sha256"]:
        raise SourceError("acquisition XML SHA-256 differs from the pin")
    return pages


def check_acq_xml(raw: bytes) -> dict[str, object]:
    items = parse_xml_items(raw)
    for key, want in CAMERA.items():
        if items.get(key) != want:
            raise SourceError(f"acquisition XML {key} = {items.get(key)!r}, expected {want!r}")
    n = int(items["numberOfFrames"])
    rate = float(items["meanDoseRate"])
    if not FRAMES_RANGE[0] <= n <= FRAMES_RANGE[1] or not DOSE_RATE_RANGE[0] <= rate <= DOSE_RATE_RANGE[1]:
        raise SourceError(f"acquisition XML out of range: frames {n}, dose rate {rate}")
    return {"n_frames": n, "total_dose": float(items["totalDose"]), "mean_dose_rate": rate,
            "exposure_time_s": float(items["exposureTime"]), "timestamp": items["timestamp"]}


def selected_pages(n_frames: int) -> list[int]:
    return [(k * n_frames) // PAGE_DIVISOR for k in PAGE_FRACTIONS]


# ------------------------------------------------------------------ pins


def load_pins() -> list[dict[str, str]]:
    with PINS_PATH.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    if len(rows) != N_MOVIES or list(rows[0].keys()) != PIN_FIELDS:
        raise SourceError(f"pin table has {len(rows)} rows / unexpected columns")
    names = [r["file_name"] for r in rows]
    if names != sorted(names) or len(set(names)) != N_MOVIES:
        raise SourceError("pinned names must be unique and sorted")
    for r in rows:
        if not NAME_RE.match(r["file_name"]) or not re.fullmatch(r"[0-9a-f]{64}", r["acq_xml_sha256"]):
            raise SourceError(f"bad pin row {r['file_name']}")
        if int(r["acq_xml_offset"]) + int(r["acq_xml_bytes"]) > int(r["first_ifd_offset"]):
            raise SourceError(f"{r['file_name']}: acquisition XML is not before the IFD region")
    return rows


def pin_for(name: str) -> dict[str, str]:
    for pin in load_pins():
        if pin["file_name"] == name:
            return pin
    raise SourceError(f"{name} is not pinned")


def load_frame_pins() -> dict[tuple[str, int], str]:
    """SHA-256 of every selected frame byte range, once recorded (empty dict before)."""
    if not FRAME_PINS_PATH.exists():
        return {}
    pins = {}
    with FRAME_PINS_PATH.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle, delimiter="\t"):
            if not re.fullmatch(r"[0-9a-f]{64}", row["frame_range_sha256"]):
                raise SourceError(f"bad frame pin {row}")
            pins[(row["file_name"], int(row["page"]))] = row["frame_range_sha256"]
    if len(pins) != len(PAGE_FRACTIONS) * N_MOVIES:
        raise SourceError(f"frame pin table has {len(pins)} rows, expected {len(PAGE_FRACTIONS) * N_MOVIES}")
    return pins


def stem(name: str) -> str:
    return name[:-4]


def tail_start(pin: dict) -> int:
    return int(pin["acq_xml_offset"])


def frame_file(download_dir: Path, name: str, page: int) -> Path:
    return download_dir / "frames" / f"{stem(name)}_p{page:04d}.bin"


def tail_file(download_dir: Path, name: str) -> Path:
    return download_dir / "tails" / f"{stem(name)}.tail"


# ------------------------------------------------------------------ metadata checks


def check_entry(path: Path) -> None:
    doc = json.loads(path.read_text(encoding="utf-8"))
    entry = doc.get(ENTRY_KEY)
    if not isinstance(entry, dict):
        raise SourceError("entry JSON lacks EMPIAR-13527")
    if entry.get("title") != ENTRY_TITLE or entry.get("entry_doi") != ENTRY_DOI or entry.get("status") != "REL":
        raise SourceError(f"unexpected title/DOI/status {entry.get('title')!r} {entry.get('entry_doi')!r}")
    sets = entry.get("imagesets") or []
    if len(sets) != 1:
        raise SourceError(f"expected one imageset, got {len(sets)}")
    s = sets[0]
    expected = {"directory": "data/A1_off", "data_format": "EER", "num_images_or_tilt_series": N_MOVIES,
                "image_width": "4096", "image_height": "4096"}
    for key, value in expected.items():
        if s.get(key) != value:
            raise SourceError(f"imageset {key} = {s.get(key)!r}, expected {value!r}")


def check_license(path: Path) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text)))
    if LICENSE_SENTENCE not in text:
        raise SourceError("EMPIAR FAQ no longer states the CC0 licence sentence")


def listing_names(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    names = re.findall(r'<a href="([^"?/]+)">', text)
    eers = sorted(n for n in names if n.endswith(".eer"))
    others = [n for n in names if not n.endswith(".eer")]
    if len(eers) != N_MOVIES or others or not all(NAME_RE.match(n) for n in eers):
        raise SourceError(f"listing has {len(eers)} .eer files and unexpected entries {others[:5]}")
    return eers


def check_listing(path: Path) -> None:
    if listing_names(path) != [p["file_name"] for p in load_pins()]:
        raise SourceError("A1_off/eer listing no longer matches the pinned 97 movies")


# ------------------------------------------------------------------ frame validation


def frame_report(path: Path, name: str, page: int, layout: dict[str, int], pin: dict,
                 keep_events: bool = False) -> dict[str, object]:
    raw = path.read_bytes()
    span = layout["strip_offset"] + layout["strip_bytes"] - layout["meta_offset"]
    if len(raw) != span:
        raise SourceError(f"{path.name}: {len(raw)} bytes, expected {span}")
    frame_pins = load_frame_pins()
    if frame_pins:
        want = frame_pins.get((name, page))
        if want != hashlib.sha256(raw).hexdigest():
            raise SourceError(f"{path.name}: frame range SHA-256 differs from the recorded pin")
    meta = parse_xml_items(raw[:layout["meta_bytes"]])
    for key, want in FRAME_META.items():
        if meta.get(key) != want:
            raise SourceError(f"{path.name}: frame metadata {key} = {meta.get(key)!r}, expected {want!r}")
    if int(meta.get("frameID", -1)) != page:
        raise SourceError(f"{path.name}: frameID {meta.get('frameID')} != page {page}")
    if raw[layout["meta_bytes"]:layout["strip_offset"] - layout["meta_offset"]].strip(b"\0"):
        raise SourceError(f"{path.name}: non-zero bytes between metadata and strip")
    strip = raw[layout["strip_offset"] - layout["meta_offset"]:]
    events, hist, consumed = decode_frame(strip)
    tail_bits = len(strip) * 8 - consumed
    if not 0 <= tail_bits < 8 * PAD_BYTES:
        raise SourceError(f"{path.name}: {tail_bits} unconsumed bits (expected < 128 of padding)")
    if int.from_bytes(strip, "little") >> consumed:
        raise SourceError(f"{path.name}: non-zero padding after the final run")
    n = len(events)
    dose = float(meta["dose"])
    if abs(n - dose * NPIX) > COUNT_TOL:
        raise SourceError(f"{path.name}: {n} events vs frame dose {dose} ({dose * NPIX:.0f} expected)")
    nominal = float(pin["total_dose"]) / int(pin["n_frames"]) * NPIX
    frac = n / nominal
    if not MIN_EVENTS <= n <= MAX_EVENTS or not DETECTED_FRACTION[0] <= frac <= DETECTED_FRACTION[1]:
        raise SourceError(f"{path.name}: {n} events outside the dose band (fraction {frac:.3f})")
    if any(h < n / 16 * (1 - MAX_SUBPIXEL_SKEW) or h > n / 16 * (1 + MAX_SUBPIXEL_SKEW) for h in hist):
        raise SourceError(f"{path.name}: skewed sub-pixel histogram {hist}")
    rows = [0] * SENSOR
    prev = -1
    max_gap = 0
    for e in events:
        rows[e >> 12] += 1
        if e - prev > max_gap:
            max_gap = e - prev
        prev = e
    empty = rows.count(0)
    if empty > MAX_EMPTY_ROWS:
        raise SourceError(f"{path.name}: {empty} sensor rows without events")
    payload = events.tobytes() if sys.byteorder == "little" else _swap(events)
    rep = {
        "file_name": name, "page": page, "frame_id": page, "frame_dose": dose,
        "frame_timestamp": meta.get("timestamp", ""), "event_count": n,
        "min": events[0], "max": events[-1], "max_gap": max_gap,
        "mean_gap": round(events[-1] / max(n - 1, 1), 4),
        "min_row_events": min(rows), "max_row_events": max(rows), "empty_rows": empty,
        "detected_fraction": round(frac, 5), "subpixel_hist": hist,
        "consumed_bits": consumed, "strip_bytes": len(strip),
        "frame_range_sha256": hashlib.sha256(raw).hexdigest(),
        "sample_sha256": hashlib.sha256(payload).hexdigest(),
    }
    if keep_events:
        rep["_payload"] = payload
    return rep


def _swap(events: array) -> bytes:
    a = array("I", events)
    a.byteswap()
    return a.tobytes()


def movie_layouts(download_dir: Path, pin: dict) -> dict[int, dict[str, int]]:
    tail = tail_file(download_dir, pin["file_name"]).read_bytes()
    pages = parse_tail(tail, tail_start(pin), pin)
    return {p: pages[p] for p in selected_pages(int(pin["n_frames"]))}


def scan_all(download_dir: Path, keep: bool = False):
    for pin in load_pins():
        layouts = movie_layouts(download_dir, pin)
        for page, layout in layouts.items():
            yield pin, frame_report(frame_file(download_dir, pin["file_name"], page), pin["file_name"],
                                    page, layout, pin, keep_events=keep)


def output_name(name: str, page: int) -> str:
    return f"{stem(name)}_p{page:04d}.u32"


def index_row(rep: dict, pin: dict, sample_path: str) -> dict[str, object]:
    n = int(rep["event_count"])
    return {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": sample_path,
        "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
        "element_size_bytes": 4, "sample_size_bytes": 4 * n, "value_count": n,
        "sample_shape": [n], "source_file": pin["file_name"], "source_url": f"{BASE_URL}/{pin['file_name']}",
        "page": rep["page"], "frame_id": rep["frame_id"], "n_frames": int(pin["n_frames"]),
        "frame_dose_e_per_px": rep["frame_dose"], "frame_timestamp": rep["frame_timestamp"],
        "movie_total_dose_e_per_px": float(pin["total_dose"]), "movie_mean_dose_rate": float(pin["mean_dose_rate"]),
        "min": rep["min"], "max": rep["max"], "max_gap": rep["max_gap"], "mean_gap": rep["mean_gap"],
        "min_row_events": rep["min_row_events"], "max_row_events": rep["max_row_events"],
        "empty_rows": rep["empty_rows"], "detected_fraction": rep["detected_fraction"],
        "consumed_bits": rep["consumed_bits"], "strip_bytes": rep["strip_bytes"],
        "frame_range_sha256": rep["frame_range_sha256"], "sha256": rep["sample_sha256"],
    }


# ------------------------------------------------------------------ build / verify


def build(args: argparse.Namespace) -> None:
    root = args.data_root
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    flt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*"):
        old.unlink()
    rows = []
    digests = set()
    for pin, rep in scan_all(args.download_dir, keep=True):
        payload = rep.pop("_payload")
        if rep["sample_sha256"] in digests:
            raise SourceError(f"duplicate payload {pin['file_name']} page {rep['page']}")
        digests.add(rep["sample_sha256"])
        name = output_name(pin["file_name"], rep["page"])
        (out_dir / name).write_bytes(payload)
        rows.append(index_row(rep, pin, f"samples/{DATASET_ID}/{SERIES_ID}/{name}"))
        print(f"sample {name} events={rep['event_count']} max_gap={rep['max_gap']}", flush=True)
    with (flt_dir / "eer_frame_sha256.tsv").open("w", encoding="utf-8") as h:
        h.write("file_name\tpage\tframe_range_sha256\n")
        for r in rows:
            h.write(f"{r['source_file']}\t{r['page']}\t{r['frame_range_sha256']}\n")
    with (idx_dir / "samples.jsonl").open("w", encoding="utf-8") as h:
        for r in rows:
            h.write(json.dumps(r, sort_keys=True) + "\n")
    summary = summarize(rows)
    (flt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))


def summarize(rows: list[dict]) -> dict[str, object]:
    counts = sorted(r["value_count"] for r in rows)
    return {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(rows),
        "movies": len({r["source_file"] for r in rows}),
        "total_values": sum(counts), "total_size_bytes": 4 * sum(counts),
        "min_events": counts[0], "median_events": counts[len(counts) // 2], "max_events": counts[-1],
        "max_gap": max(r["max_gap"] for r in rows), "max_empty_rows": max(r["empty_rows"] for r in rows),
        "detected_fraction_range": [min(r["detected_fraction"] for r in rows),
                                    max(r["detected_fraction"] for r in rows)],
    }


def verify(args: argparse.Namespace) -> None:
    root = args.data_root
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in idx_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        raise SourceError("duplicate sample_path in index")
    expected_rows = []
    for k, (pin, rep) in enumerate(scan_all(args.download_dir, keep=True)):
        payload = rep.pop("_payload")
        name = output_name(pin["file_name"], rep["page"])
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
        row = index_row(rep, pin, rel)
        expected_rows.append(row)
        if by_path.get(rel) != row:
            raise SourceError(f"index row mismatch for {rel}")
        stored = (root / rel).read_bytes()
        if stored != payload:
            raise SourceError(f"{rel}: stored bytes differ from the re-decoded frame")
        vals = struct.unpack(f"<{len(stored) // 4}I", stored)
        if any(b <= a for a, b in zip(vals, vals[1:])) or vals[0] < 0 or vals[-1] >= NPIX:
            raise SourceError(f"{rel}: values not strictly increasing within the sensor")
        if len(set(vals[:1000])) < 1000 or vals[-1] - vals[0] < NPIX // 2:
            raise SourceError(f"{rel}: degenerate event list")
        if args.full_bitstring or k % args.bitstring_every == 0:
            frame = frame_file(args.download_dir, pin["file_name"], rep["page"]).read_bytes()
            layouts = movie_layouts(args.download_dir, pin)
            lay = layouts[rep["page"]]
            ev, _ = decode_frame_bitstring(frame[lay["strip_offset"] - lay["meta_offset"]:])
            if list(vals) != ev:
                raise SourceError(f"{rel}: independent bit-string decoder disagrees")
            print(f"bitstring-check ok {name}", flush=True)
    if len(expected_rows) != len(index):
        raise SourceError(f"index has {len(index)} rows, expected {len(expected_rows)}")
    on_disk = sorted(p.name for p in out_dir.iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in expected_rows):
        raise SourceError("sample directory does not match the index")
    if len({r["sha256"] for r in expected_rows}) != len(expected_rows):
        raise SourceError("duplicate sample payloads")
    summary = summarize(expected_rows)
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest.get("series", []) if s.get("role", "primary") == "primary"]
    if len(series) != 1 or series[0]["id"] != SERIES_ID:
        raise SourceError("manifest must declare exactly the one primary series")
    if (int(series[0]["sample_count"]) != summary["sample_count"]
            or int(series[0]["total_size_bytes"]) != summary["total_size_bytes"]):
        raise SourceError(f"manifest sample_count/total_size_bytes do not match realized output {summary}")
    print(json.dumps({"verified": True, **summary}, indent=2))


# ------------------------------------------------------------------ self-test


def selftest() -> None:
    import random
    rng = random.Random(13527)
    small = 64 * 64
    cases = [
        [],
        [(0, 3)],
        [(0, 1), (1, 2), (2, 15)],  # consecutive events (zero runs)
        [(126, 0), (254, 5), (381, 9)],  # gaps of 126, 127 (127+0) and 126
        [(127, 4)],  # first event needs one continuation then a zero run
        [(small - 1, 7)],  # last pixel; terminator is a zero run
        [(small - 128, 1)],  # terminal run is exactly 127 -> must stop on reaching npix
        [(small - 2, 1)],
    ]
    ev = sorted(rng.sample(range(small), 300))
    cases.append([(e, rng.randrange(16)) for e in ev])
    ev = sorted(rng.sample(range(small), 5))  # long runs with many continuations
    cases.append([(e, rng.randrange(16)) for e in ev])
    for case in cases:
        data = encode_frame(case, small)
        assert len(data) % PAD_BYTES == 0
        got, hist, used = decode_frame(data, small)
        assert list(got) == [e for e, _ in case], (case[:3], list(got)[:3])
        assert sum(hist) == len(case)
        assert len(data) * 8 - used < 8 * PAD_BYTES and not int.from_bytes(data, "little") >> used
        ev2, used2 = decode_frame_bitstring(data, small)
        assert ev2 == [e for e, _ in case] and used2 == used
        for k, (e, s) in enumerate(case):
            pass
    # sub-pixel codes are recovered in order
    case = [(10, 0), (20, 15), (300, 8)]
    data = encode_frame(case, small)
    _, hist, _ = decode_frame(data, small)
    assert hist[0] == 1 and hist[15] == 1 and hist[8] == 1
    # full-size frame with Poisson-like density
    ev = sorted(rng.sample(range(NPIX), 20000))
    data = encode_frame([(e, rng.randrange(16)) for e in ev])
    got, _, _ = decode_frame(data)
    assert list(got) == ev
    # truncation and overshoot are rejected
    for bad in (data[:len(data) // 2], encode_frame([(5, 1)], small + 3)):
        try:
            decode_frame(bad, small if len(bad) < 1000 else NPIX)
        except SourceError:
            pass
        else:
            raise AssertionError("corrupt stream accepted")
    # XML and selection helpers
    assert parse_xml_items(b'<metadata><item name="dose" unit="e/pixel">0.020090</item></metadata>\0') == {"dose": "0.020090"}
    assert selected_pages(1917) == [639, 1278]
    print("selftest ok")


# ------------------------------------------------------------------ CLI


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    sub.add_parser("count")
    s = sub.add_parser("check-entry"); s.add_argument("path", type=Path)
    s = sub.add_parser("check-license"); s.add_argument("path", type=Path)
    s = sub.add_parser("check-listing"); s.add_argument("path", type=Path)
    s = sub.add_parser("listing-names"); s.add_argument("path", type=Path)
    sub.add_parser("pins")
    s = sub.add_parser("probe-row")
    s.add_argument("--name", required=True); s.add_argument("--size", type=int, required=True)
    s.add_argument("--etag", default=""); s.add_argument("--header", type=Path, required=True)
    s.add_argument("--ifd0", type=Path); s.add_argument("--xml", type=Path)
    s.add_argument("--first-ifd", action="store_true")
    s = sub.add_parser("check-tail"); s.add_argument("path", type=Path); s.add_argument("name")
    s = sub.add_parser("check-frame"); s.add_argument("path", type=Path); s.add_argument("name")
    s.add_argument("page", type=int); s.add_argument("tail", type=Path)
    for name in ("build", "verify", "inventory"):
        s = sub.add_parser(name)
        s.add_argument("--download-dir", type=Path, required=True)
        if name != "inventory":
            s.add_argument("--data-root", type=Path, required=True)
        if name == "verify":
            s.add_argument("--manifest", type=Path, required=True)
            s.add_argument("--bitstring-every", type=int, default=1)
            s.add_argument("--full-bitstring", action="store_true")
    args = ap.parse_args()
    try:
        if args.cmd == "selftest":
            selftest()
        elif args.cmd == "count":
            print(N_MOVIES)
        elif args.cmd == "check-entry":
            check_entry(args.path); print("entry ok")
        elif args.cmd == "check-license":
            check_license(args.path); print("license ok")
        elif args.cmd == "check-listing":
            check_listing(args.path); print("listing ok")
        elif args.cmd == "listing-names":
            print("\n".join(listing_names(args.path)))
        elif args.cmd == "pins":
            for p in load_pins():
                print("\t".join([p["file_name"], p["size_bytes"], p["etag"], str(tail_start(p))]))
        elif args.cmd == "probe-row":
            first = parse_header16(args.header.read_bytes())
            if args.first_ifd:
                print(first)
                return
            tags, _ = parse_ifd(args.ifd0.read_bytes(), first, first)
            if tag_scalar(tags, 259) != COMPRESSION_EER7:
                raise SourceError("page 0 compression is not 65001")
            xo, xl = tag_blob(tags, TAG_ACQ_XML)
            if args.xml is None:
                print(xo, xl)
                return
            raw = args.xml.read_bytes()
            if len(raw) != xl:
                raise SourceError("acquisition XML length mismatch")
            info = check_acq_xml(raw)
            print("\t".join(str(v) for v in [args.name, args.size, args.etag, first, xo, xl,
                                              hashlib.sha256(raw).hexdigest(), info["n_frames"],
                                              info["total_dose"], info["mean_dose_rate"],
                                              info["exposure_time_s"], info["timestamp"]]))
        elif args.cmd == "check-tail":
            pin = pin_for(args.name)
            pages = parse_tail(args.path.read_bytes(), tail_start(pin), pin)
            xo = int(pin["acq_xml_offset"]) - tail_start(pin)
            check_acq_xml(args.path.read_bytes()[xo:xo + int(pin["acq_xml_bytes"])])
            for p in selected_pages(int(pin["n_frames"])):
                lay = pages[p]
                print(p, lay["meta_offset"], lay["strip_offset"] + lay["strip_bytes"] - 1)
        elif args.cmd == "check-frame":
            pin = pin_for(args.name)
            pages = parse_tail(args.tail.read_bytes(), tail_start(pin), pin)
            rep = frame_report(args.path, args.name, args.page, pages[args.page], pin)
            print(f"frame ok {args.name} page={args.page} events={rep['event_count']} "
                  f"dose={rep['frame_dose']} fraction={rep['detected_fraction']} max_gap={rep['max_gap']}")
        elif args.cmd == "inventory":
            total = 0
            files = sorted(p for p in args.download_dir.rglob("*") if p.is_file())
            for p in files:
                total += p.stat().st_size
            print(f"inventory files={len(files)} bytes={total}")
        elif args.cmd == "build":
            build(args)
        elif args.cmd == "verify":
            verify(args)
    except (SourceError, OSError, ValueError, KeyError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
