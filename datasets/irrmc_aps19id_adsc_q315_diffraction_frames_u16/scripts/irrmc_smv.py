#!/usr/bin/env python3
"""IRRMC / CSGID APS 19-ID ADSC Quantum 315r SMV frames: shared logic.

Pure standard library. Network I/O is done by download.sh with curl; this
module only parses what curl fetched.

Subcommands
  pins                         tab rows for download.sh (project, url, archive size, pinned prefix bytes)
  check-license FILE           IRRMC home page must carry the CC0 sentence
  check-page PROJECT FILE      project page must name the project, its DOI and 19-ID at APS
  check-range-headers HDR FROM END TOTAL
                               the last response in HDR must be 206 with exactly this Content-Range
  prefix-status PROJECT FILE   exit 0 if the bz2 prefix holds the complete, valid pinned frame,
                               10 if it is valid so far but truncated, 1 if invalid
  build                        decode every prefix and write samples, index and ingest stats
"""
from __future__ import annotations

import argparse
import array
import bz2
import collections
import csv
import hashlib
import html
import json
import re
import sys
from pathlib import Path

DATASET_ID = "irrmc_aps19id_adsc_q315_diffraction_frames_u16"
SERIES_ID = "adsc_q315r_sn914_diffraction_frame_u16"
SCRIPT_DIR = Path(__file__).resolve().parent
PINS_PATH = SCRIPT_DIR / "projects.tsv"

SIZE = 3072
PIXELS = SIZE * SIZE
FRAME_BYTES = PIXELS * 2
PREFIX_START = 6 * 1024 * 1024
PREFIX_STEP = 1024 * 1024
PREFIX_MAX = 24 * 1024 * 1024
LICENSE_SENTENCE = "Data downloaded from IRRMC may be freely used under the Creative Commons license CC0"

# Exact detector regime. Every key listed here must occur exactly with these
# values (lists = every occurrence, in header order).
REQUIRED_HEADER = {
    "DIM": ["2"],
    "TYPE": ["unsigned_short"],
    "SIZE1": ["3072"],
    "SIZE2": ["3072"],
    "BIN": ["2x2"],
    "BIN_TYPE": ["HW", "HW"],
    "PIXEL_SIZE": ["0.102588"],
    "DETECTOR_SN": ["914"],
    "CCD": ["TH7899"],
    "CREV": ["1"],
    "ADC": ["fast"],
    "UNIF_PED": ["1500"],
    "IMAGE_PEDESTAL": ["40"],
    "BEAMLINE_NAME": ["ID19_"],
    # The header states the byte order twice and contradicts itself; the
    # pixel statistics settle it as little-endian (see byte_order_evidence).
    "BYTE_ORDER": ["big_endian", "little_endian"],
}

# Degeneracy / plausibility floor, applied identically by build and verify.
MIN_DISTINCT = 256
MAX_MODAL_FRACTION = 0.5
MAX_ZERO_FRACTION = 0.5
MEDIAN_RANGE = (41, 4000)        # background must sit above the 40 ADU pedestal
MIN_SPOT_MAX = 1000              # Bragg signal well above background
MIN_PIXELS_ABOVE_1000 = 20   # weakest kept frame (IDP01865_3q94) has 60
MIN_BYTE_ORDER_RATIO = 10.0      # BE/LE neighbour-difference ratio
MAX_CONSTANT_ROWS = 64


class SourceError(Exception):
    pass


# ---------------------------------------------------------------- pins

def load_pins() -> list[dict[str, str]]:
    with PINS_PATH.open(newline="", encoding="utf-8") as handle:
        # "-" marks a pin column not yet filled (keeps the TSV free of trailing tabs)
        rows = [{k: ("" if v == "-" else v) for k, v in row.items()} for row in csv.DictReader(handle, delimiter="\t")]
    if not rows:
        raise SourceError("empty pin table")
    names = [row["project"] for row in rows]
    if len(set(names)) != len(names) or names != sorted(names):
        raise SourceError("pin table projects must be unique and sorted")
    return rows


def pin_for(project: str) -> dict[str, str]:
    for row in load_pins():
        if row["project"] == project:
            return row
    raise SourceError(f"unknown project {project}")


def prefix_name(project: str) -> str:
    return f"{project}.tar.bz2.prefix"


# ---------------------------------------------------------------- bz2 + tar

def decode_prefix(data: bytes, need: int) -> tuple[bytes, int]:
    """Decode a (possibly truncated, possibly multi-stream) bzip2 prefix.

    Stops once at least `need` output bytes are available. Returns the output
    and the number of completed bz2 streams. Corrupt data raises SourceError.
    """
    out = bytearray()
    streams = 0
    dec = bz2.BZ2Decompressor()
    pos = 0
    piece = 256 * 1024
    try:
        while pos < len(data) and len(out) < need:
            chunk = data[pos:pos + piece]
            pos += len(chunk)
            out += dec.decompress(chunk)
            while dec.eof:
                streams += 1
                rest = dec.unused_data
                dec = bz2.BZ2Decompressor()
                if not rest:
                    break
                out += dec.decompress(rest)
    except (OSError, ValueError, EOFError) as exc:
        raise SourceError(f"bzip2 decode error: {exc}") from exc
    return bytes(out), streams


def _octal(field: bytes) -> int:
    text = field.split(b"\0", 1)[0].strip()
    return int(text, 8) if text else 0


def tar_header(block: bytes) -> dict[str, object]:
    if len(block) != 512:
        raise SourceError("short tar header")
    stored = _octal(block[148:156])
    calc = sum(block[:148]) + 8 * 32 + sum(block[156:])
    if stored != calc:
        raise SourceError(f"tar header checksum mismatch ({stored} != {calc})")
    name = block[0:100].split(b"\0", 1)[0].decode("utf-8")
    if block[257:263] == b"ustar\0":
        prefix = block[345:500].split(b"\0", 1)[0].decode("utf-8")
        if prefix:
            name = prefix + "/" + name
    typ = chr(block[156]) if block[156] else "0"
    return {"name": name, "size": _octal(block[124:136]), "type": typ}


def first_image_member(buf: bytes) -> tuple[str, int, int] | None:
    """Walk tar headers; return (name, data_offset, size) of the first regular
    *.img member, or None if the buffer ends before one is reached. Pax
    headers are skipped; GNU long names are honoured."""
    pos = 0
    long_name = None
    while pos + 512 <= len(buf):
        block = buf[pos:pos + 512]
        if block == b"\0" * 512:
            raise SourceError("tar end marker before any .img member")
        hdr = tar_header(block)
        size = int(hdr["size"])
        data_off = pos + 512
        nxt = data_off + ((size + 511) // 512) * 512
        typ = hdr["type"]
        name = long_name or str(hdr["name"])
        long_name = None
        if typ == "L":
            if nxt > len(buf):
                return None
            long_name = buf[data_off:data_off + size].split(b"\0", 1)[0].decode("utf-8")
        elif typ in ("x", "g") or "PaxHeaders" in name:
            pass
        elif typ in ("0", "\0") and name.endswith(".img"):
            return name, data_off, size
        pos = nxt
    return None


# ---------------------------------------------------------------- SMV header

def parse_smv_header(raw: bytes) -> tuple[list[tuple[str, str]], int]:
    if not raw.startswith(b"{\n"):
        raise SourceError("SMV header does not start with '{'")
    end = raw.find(b"}")
    if end < 0:
        raise SourceError("SMV header has no closing brace")
    text = raw[2:end].decode("ascii")
    pairs = []
    for line in text.split("\n"):
        if not line.strip():
            continue
        m = re.fullmatch(r"([A-Za-z0-9_]+)=(.*);", line)
        if not m:
            raise SourceError(f"malformed SMV header line {line!r}")
        pairs.append((m.group(1), m.group(2).strip()))
    return pairs, end


def header_values(pairs: list[tuple[str, str]]) -> dict[str, list[str]]:
    values: dict[str, list[str]] = collections.defaultdict(list)
    for key, value in pairs:
        values[key].append(value)
    return values


def check_header(raw: bytes, pin: dict[str, str]) -> dict[str, object]:
    pairs, end = parse_smv_header(raw)
    values = header_values(pairs)
    hb = values.get("HEADER_BYTES", [])
    if hb != [pin["header_bytes"]]:
        raise SourceError(f"HEADER_BYTES {hb} != pinned {pin['header_bytes']}")
    header_bytes = int(hb[0])
    if len(raw) < header_bytes:
        raise SourceError("SMV header truncated")
    if end >= header_bytes:
        raise SourceError("SMV closing brace beyond HEADER_BYTES")
    tail = raw[end + 1:header_bytes]
    if tail.strip(b" \n\x0c\0"):
        raise SourceError("non-padding bytes after the SMV header")
    for key, want in REQUIRED_HEADER.items():
        if values.get(key, []) != want:
            raise SourceError(f"SMV {key}={values.get(key)} != required {want}")
    for key, col in (("DATE", "smv_date"), ("DISTANCE", "distance_mm"), ("OSC_RANGE", "osc_range_deg"), ("TIME", "exposure_s")):
        got = values.get(key, [])
        if len(got) != 1 or got[0] != pin[col]:
            raise SourceError(f"SMV {key}={got} != pinned {pin[col]!r}")
    wl = values.get("WAVELENGTH", [])
    if not wl or any(w != pin["wavelength_a"] for w in wl):
        raise SourceError(f"SMV WAVELENGTH={wl} != pinned {pin['wavelength_a']!r}")
    def one(key: str) -> str:
        got = values.get(key, [])
        return got[0] if len(got) == 1 else ""
    return {
        "header_bytes": header_bytes,
        "header_sha256": hashlib.sha256(raw[:header_bytes]).hexdigest(),
        "smv_date": one("DATE"),
        "distance_mm": float(one("DISTANCE")),
        "osc_range_deg": float(one("OSC_RANGE")),
        "osc_start_deg": float(one("OSC_START")) if one("OSC_START") else None,
        "exposure_s": float(one("TIME")),
        "wavelength_a": float(wl[0]),
        "beam_center_x_mm": float(one("BEAM_CENTER_X")) if one("BEAM_CENTER_X") else None,
        "beam_center_y_mm": float(one("BEAM_CENTER_Y")) if one("BEAM_CENTER_Y") else None,
        "byte_order_keys": values["BYTE_ORDER"],
    }


# ---------------------------------------------------------------- frame extraction

def extract_frame(project: str, data: bytes) -> tuple[bytes | None, dict[str, object]]:
    """Return (pixel bytes or None if truncated, header report)."""
    pin = pin_for(project)
    member_size = int(pin["member_size"])
    header_bytes = int(pin["header_bytes"])
    if member_size != header_bytes + FRAME_BYTES:
        raise SourceError("pinned member size inconsistent with header bytes")
    head, _ = decode_prefix(data, 64 * 1024)
    found = first_image_member(head)
    if found is None:
        if len(head) < 64 * 1024:
            return None, {"bz2_streams_completed": 0}
        raise SourceError("no .img member within the first decoded 64 KiB")
    name, off, size = found
    if name != pin["member"]:
        raise SourceError(f"first .img member {name!r} != pinned {pin['member']!r}")
    if size != member_size:
        raise SourceError(f"member size {size} != pinned {member_size}")
    out, streams = decode_prefix(data, off + size)
    report = check_header(out[off:off + header_bytes], pin)
    report["bz2_streams_completed"] = streams
    if len(out) < off + size:
        return None, report
    return out[off + header_bytes:off + size], report


# ---------------------------------------------------------------- statistics

def frame_stats(pixels: bytes) -> dict[str, object]:
    if len(pixels) != FRAME_BYTES:
        raise SourceError(f"frame has {len(pixels)} bytes, expected {FRAME_BYTES}")
    le = array.array("H")
    le.frombytes(pixels)
    if sys.byteorder != "little":
        le.byteswap()
    hist = collections.Counter(le)
    distinct = len(hist)
    modal_value, modal_count = hist.most_common(1)[0]
    half = PIXELS // 2
    cum = 0
    median = None
    for value in sorted(hist):
        cum += hist[value]
        if cum > half:
            median = value
            break
    lo, hi = min(hist), max(hist)
    above_1000 = sum(c for v, c in hist.items() if v > 1000)
    constant_rows = 0
    for r in range(SIZE):
        row = le[r * SIZE:(r + 1) * SIZE]
        if min(row) == max(row):
            constant_rows += 1
    # Byte-order evidence on every 8th row: little-endian vs byte-swapped
    # median and mean absolute horizontal neighbour difference.
    be = array.array("H", le)
    be.byteswap()
    def evidence(a: array.array) -> tuple[float, int]:
        diff = 0
        n = 0
        vals = []
        for r in range(0, SIZE, 8):
            row = a[r * SIZE:(r + 1) * SIZE]
            diff += sum(abs(row[i + 1] - row[i]) for i in range(SIZE - 1))
            n += SIZE - 1
            vals.extend(row[::8])
        vals.sort()
        return diff / n, vals[len(vals) // 2]
    le_nd, le_med = evidence(le)
    be_nd, be_med = evidence(be)
    stats = {
        "min": lo,
        "max": hi,
        "median": median,
        "distinct_values": distinct,
        "modal_value": modal_value,
        "modal_fraction": round(modal_count / PIXELS, 6),
        "zero_fraction": round(hist.get(0, 0) / PIXELS, 6),
        "below_pedestal_fraction": round(sum(c for v, c in hist.items() if v < 40) / PIXELS, 6),
        "saturated_65535": hist.get(65535, 0),
        "pixels_above_1000": above_1000,
        "constant_rows": constant_rows,
        "byte_order_evidence": {
            "le_neighbour_mean_abs_diff": round(le_nd, 3),
            "be_neighbour_mean_abs_diff": round(be_nd, 3),
            "le_subsample_median": le_med,
            "be_subsample_median": be_med,
            "ratio_be_over_le": round(be_nd / le_nd, 3) if le_nd else None,
        },
    }
    return stats


def check_stats(stats: dict[str, object], label: str) -> None:
    problems = []
    if stats["min"] == stats["max"]:
        problems.append("constant frame")
    if stats["distinct_values"] < MIN_DISTINCT:
        problems.append(f"only {stats['distinct_values']} distinct values")
    if stats["modal_fraction"] > MAX_MODAL_FRACTION:
        problems.append(f"modal fraction {stats['modal_fraction']}")
    if stats["zero_fraction"] > MAX_ZERO_FRACTION:
        problems.append(f"zero fraction {stats['zero_fraction']}")
    if not (MEDIAN_RANGE[0] <= stats["median"] <= MEDIAN_RANGE[1]):
        problems.append(f"median {stats['median']} outside {MEDIAN_RANGE}")
    if stats["max"] < MIN_SPOT_MAX or stats["pixels_above_1000"] < MIN_PIXELS_ABOVE_1000:
        problems.append("no diffraction signal above background")
    ev = stats["byte_order_evidence"]
    if ev["ratio_be_over_le"] is None or ev["ratio_be_over_le"] < MIN_BYTE_ORDER_RATIO:
        problems.append(f"little-endian reading not clearly smoother than big-endian ({ev})")
    if stats["constant_rows"] > MAX_CONSTANT_ROWS:
        problems.append(f"{stats['constant_rows']} constant rows")
    if problems:
        raise SourceError(f"{label}: " + "; ".join(problems))


# ---------------------------------------------------------------- small checks

def page_text(path: Path) -> str:
    raw = path.read_text(encoding="utf-8", errors="replace")
    raw = re.sub(r"<script.*?</script>", " ", raw, flags=re.S | re.I)
    raw = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(raw))


def cmd_check_license(path: Path) -> None:
    if LICENSE_SENTENCE not in page_text(path):
        raise SourceError("IRRMC home page lacks the CC0 sentence")
    print("license ok: " + LICENSE_SENTENCE)


def cmd_check_page(project: str, path: Path) -> None:
    pin = pin_for(project)
    text = page_text(path)
    if f"Diffraction project datasets {project}" not in text:
        raise SourceError(f"{path.name}: not the page of {project}")
    if "19-ID at APS" not in text:
        raise SourceError(f"{path.name}: no '19-ID at APS' dataset")
    if pin["doi"].lower() not in text.lower():
        raise SourceError(f"{path.name}: DOI {pin['doi']} missing")
    if pin["url"] not in path.read_text(encoding="utf-8", errors="replace"):
        raise SourceError(f"{path.name}: download URL {pin['url']} missing")


def cmd_check_range_headers(path: Path, start: int, end: int, total: int) -> None:
    text = path.read_text(encoding="latin1")
    blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip()]
    if not blocks:
        raise SourceError("no response headers")
    last = blocks[-1]
    status = re.match(r"HTTP/\S+\s+(\d+)", last)
    if not status or status.group(1) != "206":
        raise SourceError(f"expected 206, got {last.splitlines()[0]!r}")
    cr = re.search(r"(?im)^content-range:\s*bytes\s+(\d+)-(\d+)/(\d+)\s*$", last)
    if not cr or (int(cr.group(1)), int(cr.group(2)), int(cr.group(3))) != (start, end, total):
        raise SourceError(f"Content-Range mismatch (want {start}-{end}/{total})")


def cmd_prefix_status(project: str, path: Path) -> int:
    pin = pin_for(project)
    data = path.read_bytes()
    pixels, report = extract_frame(project, data)
    if pixels is None:
        print(f"{project}: incomplete at {len(data)} bytes (frame member not yet covered)")
        return 10
    sha = hashlib.sha256(pixels).hexdigest()
    if pin.get("prefix_bytes") and int(pin["prefix_bytes"]) != len(data):
        raise SourceError(f"prefix length {len(data)} != pinned {pin['prefix_bytes']}")
    if pin.get("prefix_sha256") and hashlib.sha256(data).hexdigest() != pin["prefix_sha256"]:
        raise SourceError("prefix SHA-256 != pin")
    if pin.get("frame_sha256") and sha != pin["frame_sha256"]:
        raise SourceError("frame SHA-256 != pin")
    print(f"{project}: complete at {len(data)} bytes, frame sha256 {sha}")
    return 0


# ---------------------------------------------------------------- build

def sample_name(pin: dict[str, str]) -> str:
    stem = Path(pin["member"]).name[:-4]
    return f"{pin['project']}__{stem}.u16le"


def index_row(pin: dict[str, str], report: dict[str, object], stats: dict[str, object], sha: str, sample_path: str) -> dict[str, object]:
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": sample_path,
        "numeric_kind": "uint",
        "bit_width": 16,
        "endianness": "little",
        "element_size_bytes": 2,
        "sample_size_bytes": FRAME_BYTES,
        "value_count": PIXELS,
        "shape": [SIZE, SIZE],
        "axes": ["detector_slow_y", "detector_fast_x"],
        "sha256": sha,
        "min": stats["min"],
        "max": stats["max"],
        "project": pin["project"],
        "doi": pin["doi"],
        "source_url": pin["url"],
        "source_member": pin["member"],
        "detector": "ADSC Quantum 315r SN 914 (TH7899, 2x2 HW binning), APS SBC 19-ID",
        "smv_date": report["smv_date"],
        "distance_mm": report["distance_mm"],
        "osc_range_deg": report["osc_range_deg"],
        "exposure_s": report["exposure_s"],
        "wavelength_a": report["wavelength_a"],
        "header_sha256": report["header_sha256"],
        "median": stats["median"],
        "saturated_65535": stats["saturated_65535"],
        "zero_fraction": stats["zero_fraction"],
    }


def cmd_build(download_dir: Path, data_root: Path) -> None:
    pins = load_pins()
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    sample_dir.mkdir(parents=True, exist_ok=True)
    for stale in sample_dir.iterdir():
        stale.unlink()
    rows, reports = [], []
    seen: dict[str, str] = {}
    for pin in pins:
        project = pin["project"]
        path = download_dir / prefix_name(project)
        if not path.is_file():
            raise SourceError(f"missing {path}; run download.sh")
        data = path.read_bytes()
        pixels, report = extract_frame(project, data)
        if pixels is None:
            raise SourceError(f"{project}: prefix does not cover the frame member")
        sha = hashlib.sha256(pixels).hexdigest()
        for col, value in (("prefix_bytes", str(len(data))), ("prefix_sha256", hashlib.sha256(data).hexdigest()), ("frame_sha256", sha)):
            if pin.get(col) and pin[col] != value:
                raise SourceError(f"{project}: {col} {value} != pinned {pin[col]}")
        if sha in seen:
            raise SourceError(f"{project}: frame identical to {seen[sha]}")
        seen[sha] = project
        stats = frame_stats(pixels)
        check_stats(stats, project)
        out = sample_dir / sample_name(pin)
        out.write_bytes(pixels)
        rel = out.relative_to(data_root).as_posix()
        rows.append(index_row(pin, report, stats, sha, rel))
        reports.append({"project": project, "prefix_bytes": len(data), "prefix_sha256": hashlib.sha256(data).hexdigest(),
                        "frame_sha256": sha, "header": report, "stats": stats})
        ev = stats["byte_order_evidence"]
        print(f"ok {project} median={stats['median']} max={stats['max']} sat={stats['saturated_65535']} "
              f"zero={stats['zero_fraction']} le_nd={ev['le_neighbour_mean_abs_diff']} be_nd={ev['be_neighbour_mean_abs_diff']}", flush=True)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_size_bytes": FRAME_BYTES * len(rows),
        "total_values": PIXELS * len(rows),
        "global_min": min(r["min"] for r in rows),
        "global_max": max(r["max"] for r in rows),
        "frames_with_saturation": sum(1 for r in rows if r["saturated_65535"] > 0),
        "download_prefix_bytes": sum(r["prefix_bytes"] for r in reports),
    }
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps({**summary, "frames": reports}, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    pins_path = data_root / "filtered" / DATASET_ID / "realized_pins.tsv"
    with pins_path.open("w", encoding="utf-8") as handle:
        handle.write("project\tprefix_bytes\tprefix_sha256\tframe_sha256\n")
        for r in reports:
            handle.write(f"{r['project']}\t{r['prefix_bytes']}\t{r['prefix_sha256']}\t{r['frame_sha256']}\n")
    print(json.dumps(summary, indent=2, sort_keys=True))


# ---------------------------------------------------------------- main

def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("pins")
    p = sub.add_parser("check-license"); p.add_argument("path", type=Path)
    p = sub.add_parser("check-page"); p.add_argument("project"); p.add_argument("path", type=Path)
    p = sub.add_parser("check-range-headers"); p.add_argument("path", type=Path)
    p.add_argument("start", type=int); p.add_argument("end", type=int); p.add_argument("total", type=int)
    p = sub.add_parser("prefix-status"); p.add_argument("project"); p.add_argument("path", type=Path)
    p = sub.add_parser("build"); p.add_argument("--download-dir", type=Path, required=True)
    p.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.cmd == "pins":
            for row in load_pins():
                print("\t".join([row["project"], row["url"], row["archive_size"], row.get("prefix_bytes", "") or "-"]))
        elif args.cmd == "check-license":
            cmd_check_license(args.path)
        elif args.cmd == "check-page":
            cmd_check_page(args.project, args.path)
        elif args.cmd == "check-range-headers":
            cmd_check_range_headers(args.path, args.start, args.end, args.total)
        elif args.cmd == "prefix-status":
            return cmd_prefix_status(args.project, args.path)
        elif args.cmd == "build":
            cmd_build(args.download_dir, args.data_root)
    except SourceError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
