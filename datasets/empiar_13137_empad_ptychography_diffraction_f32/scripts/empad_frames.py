#!/usr/bin/env python3
"""EMPIAR-13137 EMPAD 4D-STEM diffraction frames: pins, validation, build, verify.

Pure standard library. The deposited EMPAD G1 ``scan_x300_y300.raw`` files hold
90,000 frames (300x300 raster, x fastest) of 130 rows x 128 columns of
little-endian float32 (66,560 bytes per frame). Rows 0-127 are the 128x128
background-subtracted detector frame; rows 128-129 are per-frame metadata
(row 128: small integer counts; row 129: header words, uint32-sized counters,
and finally 90000, 300, 300, frame_index). Only rows 0-127 are emitted.

Network I/O lives in download.sh / discover.sh (curl); this script only parses
local files.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import html
import json
import math
import os
import re
import struct
import sys
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

DATASET_ID = "empiar_13137_empad_ptychography_diffraction_f32"
SERIES_ID = "empad_cbed_frame_f32"
RECIPE_DIR = Path(__file__).resolve().parent.parent
PINS_TSV = RECIPE_DIR / "scripts" / "empad_ranges.tsv"

BASE_URL = "https://ftp.ebi.ac.uk/empiar/world_availability/13137/data/session1/241028_ptycho"
RAW_NAME = "scan_x300_y300.raw"
SCAN_NX = 300
SCAN_NY = 300
FRAMES_PER_SCAN = SCAN_NX * SCAN_NY
DET_ROWS = 128
DET_COLS = 128
META_ROWS = 2
FRAME_VALUES = (DET_ROWS + META_ROWS) * DET_COLS  # 16,640
FRAME_BYTES = FRAME_VALUES * 4  # 66,560
DET_VALUES = DET_ROWS * DET_COLS  # 16,384
DET_BYTES = DET_VALUES * 4  # 65,536
RAW_SIZE = FRAMES_PER_SCAN * FRAME_BYTES  # 5,990,400,000
FRAMES_PER_RANGE = SCAN_NX  # one whole raster row
RANGE_BYTES = FRAMES_PER_RANGE * FRAME_BYTES  # 19,968,000
ROWS_PER_SCAN = 2
ROW_BASE = 20
ROW_STRIDE_PER_SCAN = 7
ROW_SECOND_OFFSET = 150

ENTRY_KEY = "EMPIAR-13137"
ENTRY_DOI = "10.6019/EMPIAR-13137"
ENTRY_TITLE = "Cryo electron ptychography of the Thermoplasma acidophilum 20S proteasome"
LICENSE_SENTENCE = (
    "All data in EMPIAR is freely and publicly available to the global community "
    "under the CC0 license"
)

# The 18 scans of session1/241028_ptycho recorded at 320kx with spot 11 / gun
# lens 5 (S11G5). The two 450kx S11G6 scans (01_, 06_) of the same day are
# excluded: different gun lens, about 2.5x lower dose per frame.
SCAN_DIR_RE = re.compile(r"^(\d\d)_320kx_S11G5_2700mm_300x300_uf1000nm_3\.69mrad$")
EXCLUDED_DIR_RE = re.compile(r"^(\d\d)_450kx_S11G6_2700mm_300x300_uf1000nm_3\.69mrad$")
EXPECTED_SCAN_PREFIXES = [
    "15", "16", "17", "26", "27", "32", "34", "35", "36",
    "39", "48", "49", "52", "53", "62", "63", "73", "74",
]

# Acquisition-XML fields that must be identical for every selected scan.
# iom_measurements (nominal_camera_length, full_scan_field_of_view) are NOT
# compared: they vary (0.682 / 0.86 / 2.68 m) although every directory is
# named 2700mm and the measured bright-field disk radius is the same in all
# scans, so they are stale microscope readbacks (see README).
XML_EXPECT = {
    "software_version": "1.2.2  (2021-08-20)",
    "background_image": "/home/empad/backgrounds/img_exp_1_frm_0_cnt_10000_0201",
    "background_timestamp": "1730058097.993552",
    "exposure_time": "1",
    "post_exposure_time": "0",
    "raw_file": RAW_NAME,
    "scan_resolution_x": "300",
    "scan_resolution_y": "300",
    "scan_size": "1.0",
    "high_voltage": "300000.0",
    "spot_size_index": "11",
    "temperature_setpoint": "-5.00",
    "bias_setpoint": "150",
    "date": "2024-10-28",
}

# Frame validity thresholds (fatal; identical in download, build and verify).
DET_MIN_FLOOR = -500.0
DET_MAX_CEIL = 1.0e6
DET_MAX_FLOOR = 200.0  # the bright-field disk must be present
SUM_RANGE = (5.0e5, 1.0e7)
STD_FLOOR = 10.0
DISTINCT_FLOOR = 8000
INTEGRAL_FRACTION_CEIL = 0.05


class SourceError(Exception):
    pass


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ------------------------------------------------------------------ pins


def scan_rows(k: int) -> list[int]:
    y1 = ROW_BASE + ROW_STRIDE_PER_SCAN * k
    return [y1, y1 + ROW_SECOND_OFFSET]


def selected_ranges(scan_dirs: list[str]) -> list[tuple[int, str, int]]:
    out = []
    slot = 0
    for k, d in enumerate(sorted(scan_dirs)):
        for y in scan_rows(k):
            out.append((slot, d, y))
            slot += 1
    return out


def load_pins() -> list[dict[str, object]]:
    rows = []
    lines = PINS_TSV.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    want = ["slot", "scan_dir", "xml_name", "xml_sha256", "raster_y", "start_byte",
            "length_bytes", "first_frame_sha256"]
    if header != want:
        raise SourceError(f"pin header {header} != {want}")
    for line in lines[1:]:
        if not line.strip():
            continue
        f = line.split("\t")
        r = dict(zip(header, f))
        r["slot"] = int(r["slot"])
        r["raster_y"] = int(r["raster_y"])
        r["start_byte"] = int(r["start_byte"])
        r["length_bytes"] = int(r["length_bytes"])
        rows.append(r)
    scans = sorted({r["scan_dir"] for r in rows})
    if [s[:2] for s in scans] != EXPECTED_SCAN_PREFIXES:
        raise SourceError(f"pinned scans {scans} do not match the expected 18")
    expect = selected_ranges(scans)
    if [(r["slot"], r["scan_dir"], r["raster_y"]) for r in rows] != expect:
        raise SourceError("pin table does not follow the documented row-selection rule")
    for r in rows:
        if r["start_byte"] != r["raster_y"] * SCAN_NX * FRAME_BYTES:
            raise SourceError(f"slot {r['slot']} start byte mismatch")
        if r["length_bytes"] != RANGE_BYTES or r["length_bytes"] % FRAME_BYTES:
            raise SourceError(f"slot {r['slot']} length is not {RANGE_BYTES}")
        if r["start_byte"] + r["length_bytes"] > RAW_SIZE:
            raise SourceError(f"slot {r['slot']} range exceeds the raw file")
    return rows


def range_file_name(scan_dir: str, y: int) -> str:
    return f"{scan_dir[:2]}_y{y:03d}.raw"


def sample_name(scan_dir: str, y: int, x: int) -> str:
    return f"241028_{scan_dir[:2]}_y{y:03d}_x{x:03d}.f32"


# ------------------------------------------------------------------ metadata checks


def check_entry(path: Path) -> None:
    doc = json.loads(path.read_text(encoding="utf-8"))
    e = doc.get(ENTRY_KEY)
    if not isinstance(e, dict):
        raise SourceError("entry JSON lacks EMPIAR-13137")
    if e.get("title") != ENTRY_TITLE or e.get("entry_doi") != ENTRY_DOI or e.get("status") != "REL":
        raise SourceError("unexpected title, DOI or status")
    sets = [s for s in e.get("imagesets") or [] if s.get("directory") == "data/session1"]
    if len(sets) != 1:
        raise SourceError("no unique data/session1 imageset")
    s = sets[0]
    if s.get("voxel_type") != "32 BIT FLOAT":
        raise SourceError(f"voxel type {s.get('voxel_type')!r}")
    details = str(s.get("details", ""))
    for needle in ("EMPAD G1 data format (.raw)", "300 × 300", "128 × 128",
                   "3.69 mrad", "300 kV", "10.20"):
        if needle not in details:
            raise SourceError(f"session1 imageset details lack {needle!r}")


def check_license(path: Path) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text)))
    if LICENSE_SENTENCE not in text:
        raise SourceError("EMPIAR FAQ no longer states the CC0 licence sentence")


def listing_dirs(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    return sorted(set(re.findall(r'<a href="([^"?/][^"]*)/">', text)))


def check_day_listing(path: Path) -> list[str]:
    dirs = listing_dirs(path)
    scans = [d for d in dirs if SCAN_DIR_RE.match(d)]
    other = [d for d in dirs if not SCAN_DIR_RE.match(d) and not EXCLUDED_DIR_RE.match(d)]
    if other:
        raise SourceError(f"unexpected directories in 241028_ptycho: {other}")
    if [d[:2] for d in scans] != EXPECTED_SCAN_PREFIXES:
        raise SourceError(f"241028_ptycho S11G5 scans changed: {scans}")
    return scans


def check_scan_listing(path: Path, xml_name: str) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    names = set(re.findall(r'<a href="([^"?/]+)">', text))
    for need in (RAW_NAME, xml_name):
        if need not in names:
            raise SourceError(f"{path.name}: {need} not listed")


def parse_xml(path: Path) -> dict[str, str]:
    root = ET.parse(path).getroot()

    def text(p: str) -> str:
        el = root.find(p)
        if el is None or el.text is None:
            raise SourceError(f"{path.name}: missing {p}")
        return el.text.strip() if p != "software_version" else el.text

    acq = [s for s in root.findall("scan_parameters") if s.get("mode") == "acquire"]
    if len(acq) != 1:
        raise SourceError(f"{path.name}: no unique acquire scan_parameters")
    bg = root.find("background_image")
    ts = root.find("timestamp")
    raw = root.find("raw_file")
    if bg is None or ts is None or raw is None:
        raise SourceError(f"{path.name}: missing background_image/timestamp/raw_file")
    return {
        "software_version": text("software_version"),
        "background_image": (bg.get("absolute_filename") or "").strip(),
        "background_timestamp": bg.get("timestamp") or "",
        "exposure_time": text("exposure_time"),
        "post_exposure_time": text("post_exposure_time"),
        "raw_file": raw.get("filename") or "",
        "scan_resolution_x": acq[0].findtext("scan_resolution_x", "").strip(),
        "scan_resolution_y": acq[0].findtext("scan_resolution_y", "").strip(),
        "scan_size": acq[0].findtext("scan_size", "").strip(),
        "high_voltage": text("iom_measurements/high_voltage"),
        "spot_size_index": text("iom_measurements/spot_size_index"),
        "temperature_setpoint": text("temperature_controller/temperature_setpoint"),
        "bias_setpoint": text("grid_measurements/bias_setpoint"),
        "date": (ts.get("isoformat") or "")[:10],
        "isoformat": ts.get("isoformat") or "",
        "nominal_camera_length": root.findtext("iom_measurements/nominal_camera_length", ""),
    }


def check_xml(path: Path, scan_dir: str) -> dict[str, str]:
    info = parse_xml(path)
    for k, v in XML_EXPECT.items():
        if info[k] != v:
            raise SourceError(f"{scan_dir}: acquisition XML {k} = {info[k]!r}, expected {v!r}")
    root = ET.parse(path).getroot()
    # Root name equals the scan directory, except scan 73 whose XML (file and
    # root name) carries a duplicated '.69mrad' suffix typo.
    if root.get("name") is None or not root.get("name").startswith(scan_dir):
        raise SourceError(f"{scan_dir}: XML root name {root.get('name')!r}")
    return info


# ------------------------------------------------------------------ frames


def frame_stats(buf: bytes, frame_index: int, where: str) -> dict[str, object]:
    """Validate one 66,560-byte EMPAD frame (array path). Returns detector stats."""
    if len(buf) != FRAME_BYTES:
        raise SourceError(f"{where}: frame has {len(buf)} bytes")
    a = array.array("f")
    a.frombytes(buf)
    if sys.byteorder != "little":
        a.byteswap()
    det = a[:DET_VALUES]
    r128 = a[DET_VALUES:DET_VALUES + DET_COLS]
    r129 = a[DET_VALUES + DET_COLS:]
    # metadata rows: trailer words, integral counts
    trailer = tuple(r129[-4:])
    if trailer != (float(FRAMES_PER_SCAN), float(SCAN_NX), float(SCAN_NY), float(frame_index)):
        raise SourceError(f"{where}: metadata trailer {trailer} != (90000, 300, 300, {frame_index})")
    if r129[7] != 4095.0:
        raise SourceError(f"{where}: metadata word 129[7] = {r129[7]}, expected 4095")
    for v in r128[1:]:
        if not (v >= 0 and v == math.floor(v)):
            raise SourceError(f"{where}: metadata row 128 holds non-integral value {v}")
    # detector rows
    total = math.fsum(det)
    if not math.isfinite(total):
        raise SourceError(f"{where}: non-finite detector value")
    lo = min(det)
    hi = max(det)
    if not (DET_MIN_FLOOR < lo and hi < DET_MAX_CEIL and hi > DET_MAX_FLOOR):
        raise SourceError(f"{where}: detector range {lo}..{hi} out of bounds")
    if not (SUM_RANGE[0] <= total <= SUM_RANGE[1]):
        raise SourceError(f"{where}: detector sum {total} out of {SUM_RANGE}")
    mean = total / DET_VALUES
    var = math.fsum((v - mean) * (v - mean) for v in det) / DET_VALUES
    std = math.sqrt(var)
    if std < STD_FLOOR:
        raise SourceError(f"{where}: detector std {std} below {STD_FLOOR}")
    distinct = len(set(det))
    if distinct < DISTINCT_FLOOR:
        raise SourceError(f"{where}: only {distinct} distinct detector values")
    integral = sum(1 for v in det if v == math.floor(v))
    if integral > INTEGRAL_FRACTION_CEIL * DET_VALUES:
        raise SourceError(f"{where}: {integral} integral detector values (widened integers?)")
    return {
        "min": lo, "max": hi, "mean": mean, "std": std, "sum": total,
        "distinct": distinct, "integral": integral,
    }


def check_range(path: Path, pin: dict[str, object], quick: bool = False) -> list[dict[str, object]]:
    size = path.stat().st_size
    if size != pin["length_bytes"] or size % FRAME_BYTES:
        raise SourceError(f"{path.name}: {size} bytes, expected {pin['length_bytes']}")
    first_index = pin["raster_y"] * SCAN_NX
    stats = []
    with path.open("rb") as fh:
        for x in range(FRAMES_PER_RANGE):
            buf = fh.read(FRAME_BYTES)
            if x == 0 and sha256_bytes(buf) != pin["first_frame_sha256"]:
                raise SourceError(f"{path.name}: first-frame SHA-256 differs from the pin")
            if quick and x not in (0, FRAMES_PER_RANGE - 1):
                continue
            stats.append(frame_stats(buf, first_index + x, f"{path.name} x={x}"))
    return stats


# ------------------------------------------------------------------ commands


def cmd_constants(_a) -> None:
    print(FRAME_BYTES, RAW_SIZE, RANGE_BYTES, FRAMES_PER_RANGE)


def cmd_selected(a) -> None:
    scans = check_day_listing(Path(a.listing))
    for slot, d, y in selected_ranges(scans):
        print(f"{slot}\t{d}\t{y}\t{y * SCAN_NX * FRAME_BYTES}\t{RANGE_BYTES}")


def cmd_probe_row(a) -> None:
    buf = Path(a.frame).read_bytes()
    stats = frame_stats(buf, a.y * SCAN_NX, f"probe {a.scan_dir} y={a.y}")
    info = check_xml(Path(a.xml), a.scan_dir)
    print("\t".join(str(v) for v in (
        a.slot, a.scan_dir, a.xml_name, sha256_file(Path(a.xml)), a.y,
        a.y * SCAN_NX * FRAME_BYTES, RANGE_BYTES, sha256_bytes(buf))))
    print(f"probe {a.scan_dir} y={a.y} {info['isoformat']} cl={info['nominal_camera_length']} "
          f"min={stats['min']:.2f} max={stats['max']:.1f} sum={stats['sum']:.4g}", file=sys.stderr)


def cmd_pins(_a) -> None:
    for p in load_pins():
        print("\t".join(str(p[k]) for k in ("slot", "scan_dir", "xml_name", "xml_sha256",
                                            "raster_y", "start_byte", "length_bytes")))


def cmd_scans(_a) -> None:
    seen = []
    for p in load_pins():
        if p["scan_dir"] not in seen:
            seen.append(p["scan_dir"])
            print(f"{p['scan_dir']}\t{p['xml_name']}\t{p['xml_sha256']}")


def cmd_check_entry(a) -> None:
    check_entry(Path(a.path))
    print("entry ok")


def cmd_check_license(a) -> None:
    check_license(Path(a.path))
    print("licence sentence present")


def cmd_check_day_listing(a) -> None:
    scans = check_day_listing(Path(a.path))
    pinned = sorted({p["scan_dir"] for p in load_pins()})
    if scans != pinned:
        raise SourceError("listing scans differ from pinned scans")
    print(f"241028_ptycho listing ok: {len(scans)} S11G5 scans")


def cmd_check_scan_listing(a) -> None:
    check_scan_listing(Path(a.path), a.xml_name)
    print(f"listing ok {a.scan_dir}")


def cmd_check_xml(a) -> None:
    path = Path(a.path)
    if sha256_file(path) != a.sha256:
        raise SourceError(f"{a.scan_dir}: XML SHA-256 differs from the pin")
    info = check_xml(path, a.scan_dir)
    print(f"xml ok {a.scan_dir} {info['isoformat']}")


def cmd_check_range(a) -> None:
    pins = {p["slot"]: p for p in load_pins()}
    pin = pins[a.slot]
    stats = check_range(Path(a.path), pin, quick=a.quick)
    print(f"range ok slot={a.slot} frames_checked={len(stats)} "
          f"max={max(s['max'] for s in stats):.1f} min={min(s['min'] for s in stats):.2f}")


def check_all_metadata(dl: Path, pins: list[dict[str, object]]) -> None:
    check_entry(dl / "empiar_13137_entry.json")
    check_license(dl / "empiar_faq.html")
    scans = check_day_listing(dl / "listing_241028_ptycho.html")
    if scans != sorted({p["scan_dir"] for p in pins}):
        raise SourceError("downloaded listing differs from pins")
    for p in pins:
        xml = dl / "xml" / f"{p['scan_dir']}.xml"
        if sha256_file(xml) != p["xml_sha256"]:
            raise SourceError(f"{xml.name}: SHA-256 differs from the pin")
        check_xml(xml, p["scan_dir"])
        check_scan_listing(dl / "listings" / f"{p['scan_dir']}.html", p["xml_name"])


def index_row(scan_dir: str, y: int, x: int, rel: str, st: dict[str, object]) -> dict[str, object]:
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": rel,
        "numeric_kind": "float",
        "bit_width": 32,
        "endianness": "little",
        "element_size_bytes": 4,
        "sample_size_bytes": DET_BYTES,
        "value_count": DET_VALUES,
        "float_format": "ieee754",
        "sample_shape": [DET_ROWS, DET_COLS],
        "scan_dir": scan_dir,
        "raster_y": y,
        "raster_x": x,
        "frame_index": y * SCAN_NX + x,
        "min": st["min"],
        "max": st["max"],
        "mean": round(st["mean"], 6),
        "std": round(st["std"], 6),
        "distinct_values": st["distinct"],
    }


def cmd_build(a) -> None:
    dl = Path(a.download_dir)
    root = Path(a.data_root)
    pins = load_pins()
    check_all_metadata(dl, pins)
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    idx_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)
    expected = set()
    rows = []
    hashes = {}
    for p in pins:
        path = dl / "raw" / range_file_name(p["scan_dir"], p["raster_y"])
        size = path.stat().st_size
        if size != RANGE_BYTES:
            raise SourceError(f"{path.name}: {size} bytes")
        first_index = p["raster_y"] * SCAN_NX
        with path.open("rb") as fh:
            for x in range(FRAMES_PER_RANGE):
                buf = fh.read(FRAME_BYTES)
                if x == 0 and sha256_bytes(buf) != p["first_frame_sha256"]:
                    raise SourceError(f"{path.name}: first-frame SHA-256 differs from the pin")
                st = frame_stats(buf, first_index + x, f"{path.name} x={x}")
                det = buf[:DET_BYTES]
                h = sha256_bytes(det)
                if h in hashes:
                    raise SourceError(f"{path.name} x={x}: duplicate of {hashes[h]}")
                name = sample_name(p["scan_dir"], p["raster_y"], x)
                hashes[h] = name
                target = out_dir / name
                tmp = target.with_suffix(".part")
                tmp.write_bytes(det)
                os.replace(tmp, target)
                expected.add(name)
                rel = str(target.relative_to(root))
                rows.append(index_row(p["scan_dir"], p["raster_y"], x, rel, st))
        print(f"built slot={p['slot']} {p['scan_dir'][:2]} y={p['raster_y']} frames={FRAMES_PER_RANGE}")
    for f in out_dir.iterdir():
        if f.name not in expected:
            print(f"removing stale {f.name}")
            f.unlink()
    tmp = idx_dir / "samples.jsonl.part"
    with tmp.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(tmp, idx_dir / "samples.jsonl")
    summary = {
        "samples": len(rows),
        "total_bytes": len(rows) * DET_BYTES,
        "scans": len({p["scan_dir"] for p in pins}),
        "ranges": len(pins),
        "global_min": min(r["min"] for r in rows),
        "global_max": max(r["max"] for r in rows),
        "mean_of_means": math.fsum(r["mean"] for r in rows) / len(rows),
    }
    (filt_dir / "build_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary))


def verify_frame_struct(buf: bytes, frame_index: int, where: str) -> tuple[float, float, float]:
    """Independent struct-based re-check of one source frame."""
    vals = struct.unpack(f"<{FRAME_VALUES}f", buf)
    det = vals[:DET_VALUES]
    meta = vals[DET_VALUES:]
    if meta[-4:] != (90000.0, 300.0, 300.0, float(frame_index)):
        raise SourceError(f"{where}: metadata trailer mismatch")
    if any(not math.isfinite(v) for v in det):
        raise SourceError(f"{where}: non-finite value")
    lo, hi = min(det), max(det)
    total = math.fsum(det)
    if not (DET_MIN_FLOOR < lo and DET_MAX_FLOOR < hi < DET_MAX_CEIL):
        raise SourceError(f"{where}: range {lo}..{hi}")
    if not (SUM_RANGE[0] <= total <= SUM_RANGE[1]):
        raise SourceError(f"{where}: sum {total}")
    m = total / DET_VALUES
    sd = math.sqrt(math.fsum((v - m) ** 2 for v in det) / DET_VALUES)
    if sd < STD_FLOOR:
        raise SourceError(f"{where}: std {sd}")
    if len(set(det)) < DISTINCT_FLOOR:
        raise SourceError(f"{where}: too few distinct values")
    if sum(1 for v in det if float(v).is_integer()) > INTEGRAL_FRACTION_CEIL * DET_VALUES:
        raise SourceError(f"{where}: too many integral values")
    # no constant detector row
    for r in range(DET_ROWS):
        row = det[r * DET_COLS:(r + 1) * DET_COLS]
        if min(row) == max(row):
            raise SourceError(f"{where}: constant detector row {r}")
    return lo, hi, m


def cmd_verify(a) -> None:
    dl = Path(a.download_dir)
    root = Path(a.data_root)
    pins = load_pins()
    check_all_metadata(dl, pins)
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        raise SourceError("duplicate sample_path in index")
    seen = set()
    hashes = set()
    count = 0
    for p in pins:
        path = dl / "raw" / range_file_name(p["scan_dir"], p["raster_y"])
        if path.stat().st_size != RANGE_BYTES:
            raise SourceError(f"{path.name}: wrong size")
        with path.open("rb") as fh:
            for x in range(FRAMES_PER_RANGE):
                buf = fh.read(FRAME_BYTES)
                fi = p["raster_y"] * SCAN_NX + x
                where = f"{path.name} x={x}"
                if x == 0 and hashlib.sha256(buf).hexdigest() != p["first_frame_sha256"]:
                    raise SourceError(f"{where}: first-frame pin mismatch")
                lo, hi, m = verify_frame_struct(buf, fi, where)
                name = sample_name(p["scan_dir"], p["raster_y"], x)
                rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
                sample = (root / rel).read_bytes()
                if sample != buf[:DET_BYTES]:
                    raise SourceError(f"{rel}: bytes differ from source rows 0-127")
                h = hashlib.sha256(sample).digest()
                if h in hashes:
                    raise SourceError(f"{rel}: duplicate payload")
                hashes.add(h)
                r = by_path.get(rel)
                if r is None:
                    raise SourceError(f"{rel}: missing from index")
                want = {
                    "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
                    "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                    "sample_size_bytes": DET_BYTES, "value_count": DET_VALUES,
                    "float_format": "ieee754", "scan_dir": p["scan_dir"],
                    "raster_y": p["raster_y"], "raster_x": x, "frame_index": fi,
                    "sample_shape": [DET_ROWS, DET_COLS],
                }
                for k, v in want.items():
                    if r.get(k) != v:
                        raise SourceError(f"{rel}: index {k} = {r.get(k)!r}, expected {v!r}")
                if r["min"] != lo or r["max"] != hi or abs(r["mean"] - m) > 1e-5:
                    raise SourceError(f"{rel}: index statistics mismatch")
                seen.add(rel)
                count += 1
        print(f"verified slot={p['slot']} {p['scan_dir'][:2]} y={p['raster_y']}")
    if seen != set(by_path):
        raise SourceError(f"index has {len(set(by_path) - seen)} rows without a pinned source frame")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{f.name}" for f in out_dir.iterdir()}
    if on_disk != seen:
        raise SourceError(f"sample directory differs from index ({len(on_disk ^ seen)} paths)")
    total = count * DET_BYTES
    man = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise SourceError("manifest lacks the series")
    if series[0]["sample_count"] != count or series[0]["total_size_bytes"] != total:
        raise SourceError(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/"
                          f"{series[0]['total_size_bytes']} != realized {count}/{total}")
    print(f"verify ok: {count} samples, {total} bytes, {len(pins)} ranges, "
          f"{len({p['scan_dir'] for p in pins})} scans")


def cmd_selftest(_a) -> None:
    """Synthetic frame round-trip: layout, trailer check and rejection paths."""
    import random
    rnd = random.Random(7)
    fi = 1234
    det = [rnd.gauss(1.0, 3.0) + 0.123 for _ in range(DET_VALUES)]
    for r in range(50, 78):
        for c in range(50, 78):
            det[r * DET_COLS + c] += 1500.0
    r128 = [3.5] + [float(rnd.randint(0, 50)) for _ in range(DET_COLS - 1)]
    r129 = [0.0] * DET_COLS
    r129[7] = 4095.0
    r129[-4:] = [90000.0, 300.0, 300.0, float(fi)]
    buf = struct.pack(f"<{FRAME_VALUES}f", *(det + r128 + r129))
    assert len(buf) == FRAME_BYTES
    st = frame_stats(buf, fi, "synthetic")
    lo, hi, m = verify_frame_struct(buf, fi, "synthetic")
    assert st["min"] == lo and st["max"] == hi and abs(st["mean"] - m) < 1e-9
    assert struct.unpack("<f", buf[DET_BYTES - 4:DET_BYTES])[0] == struct.unpack("<f", struct.pack("<f", det[-1]))[0]
    for bad, why in ((struct.pack(f"<{FRAME_VALUES}f", *(det + r128 + r129[:-1] + [fi + 1.0])), "trailer"),
                     (struct.pack(f"<{FRAME_VALUES}f", *([float(int(v)) for v in det] + r128 + r129)), "integral"),
                     (buf[:-4], "length")):
        try:
            frame_stats(bad, fi, why)
        except SourceError:
            continue
        raise AssertionError(f"{why} corruption not rejected")
    print("selftest ok")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("constants").set_defaults(fn=cmd_constants)
    sub.add_parser("pins").set_defaults(fn=cmd_pins)
    sub.add_parser("scans").set_defaults(fn=cmd_scans)
    sub.add_parser("selftest").set_defaults(fn=cmd_selftest)
    s = sub.add_parser("selected"); s.add_argument("listing"); s.set_defaults(fn=cmd_selected)
    s = sub.add_parser("probe-row")
    for k in ("slot", "scan_dir", "xml_name", "xml", "frame"):
        s.add_argument(f"--{k.replace('_', '-')}", required=True)
    s.add_argument("--y", type=int, required=True)
    s.set_defaults(fn=cmd_probe_row)
    for name, fn in (("check-entry", cmd_check_entry), ("check-license", cmd_check_license),
                     ("check-day-listing", cmd_check_day_listing)):
        s = sub.add_parser(name); s.add_argument("path"); s.set_defaults(fn=fn)
    s = sub.add_parser("check-scan-listing"); s.add_argument("path"); s.add_argument("scan_dir")
    s.add_argument("xml_name"); s.set_defaults(fn=cmd_check_scan_listing)
    s = sub.add_parser("check-xml"); s.add_argument("path"); s.add_argument("scan_dir")
    s.add_argument("sha256"); s.set_defaults(fn=cmd_check_xml)
    s = sub.add_parser("check-range"); s.add_argument("path"); s.add_argument("slot", type=int)
    s.add_argument("--quick", action="store_true"); s.set_defaults(fn=cmd_check_range)
    for name, fn in (("build", cmd_build), ("verify", cmd_verify)):
        s = sub.add_parser(name)
        s.add_argument("--download-dir", required=True)
        s.add_argument("--data-root", required=True)
        if name == "verify":
            s.add_argument("--manifest", required=True)
        s.set_defaults(fn=fn)
    a = ap.parse_args()
    try:
        a.fn(a)
    except SourceError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
