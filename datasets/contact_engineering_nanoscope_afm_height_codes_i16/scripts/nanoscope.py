#!/usr/bin/env python3
"""Nanoscope (Digital Instruments / Veeco / Bruker) AFM file reader, API resolver and builder.

Pure standard library.  Sub-commands:

  resolve    check publication licenses and map pinned topographies to the
             signed datafile URLs found in freshly fetched surface JSON
  check      validate one downloaded Nanoscope payload (header + first image)
  build      emit the first Height image of every pinned file as int16 codes
  selftest   run the parser on synthetic Nanoscope files

Nanoscope v5-v7 layout: a latin-1 text header of backslash lines,
"\\*File list" ... "\\*File list end", padded to the File list "\\Data length"
(the header size).  Sections start with "\\*<name>"; every "\\*Ciao image
list" section describes one stored image through "\\Data offset",
"\\Data length", "\\Bytes/pixel", "\\Samps/line", "\\Number of lines" and
"\\@2:Image Data: S [<channel>] \"<label>\"".  Image data is little-endian
signed integers, row-major, Samps/line values per row, Number of lines rows,
the first stored row being the bottom of the scan (Gwyddion flips on load).
This tool never flips, rescales or detrends: it copies the stored codes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import struct
import sys
from pathlib import Path

DATASET_ID = "contact_engineering_nanoscope_afm_height_codes_i16"
ALLOWED_LICENSES = {"ccby-4.0": "CC-BY-4.0", "cc0-1.0": "CC0-1.0"}
SERIES = {
    "capture": "nanoscope_capture_height_codes_i16",
    "offline_planefit": "nanoscope_offline_planefit_height_codes_i16",
}
# Saturation is counted at each map's own extremes: rail_low_count = codes
# equal to the map minimum, rail_high_count = codes equal to the map maximum.
# This catches the capture controller's high rail at +32766 (not +32767) and
# any clip value a re-quantizing program used.
MAX_RAIL_FRACTION = 0.01  # per rail; maps above this are dropped (saturated)
ROW_MEAN_ZERO_ABS = 1.0  # |row mean| below one code counts as a zeroed row
ROW_MEAN_ZERO_FRACTION = 0.9  # more than 90% zeroed rows -> row_means_zero
MIN_DISTINCT = 64  # smooth 100 nm scans legitimately span only ~200 codes
MAX_MODE_FRACTION = 0.5
HEADER_SCAN_LIMIT = 1 << 20
FULL_RANGE_REL_TOL = 1e-3

LINE_RE = re.compile(r"^\\((?:@\d+:)?[^:]+):\s?(.*)$")
ZSCALE_RE = re.compile(
    r"^V \[Sens\. ([^\]]+)\] \(([-+0-9.eE]+) V/LSB\)\s+([-+0-9.eE]+) V$"
)
SENS_RE_TMPL = r"^\\@Sens\. {name}: V ([-+0-9.eE]+) (\S+)$"


class NanoscopeError(ValueError):
    pass


# --------------------------------------------------------------------------
# Header parsing


def header_text(buf: bytes) -> str:
    end = buf.find(b"\\*File list end", 0, HEADER_SCAN_LIMIT)
    if end < 0:
        raise NanoscopeError("no '\\*File list end' marker in the first MiB")
    if not buf.startswith(b"\\*File list"):
        raise NanoscopeError("file does not start with '\\*File list'")
    return buf[:end].decode("latin-1").replace("\r", "")


def parse_sections(text: str) -> list[tuple[str, dict[str, str]]]:
    sections: list[tuple[str, dict[str, str]]] = []
    for line in text.split("\n"):
        if line.startswith("\\*"):
            sections.append((line[2:].strip(), {}))
            continue
        if not sections or not line.startswith("\\"):
            continue
        m = LINE_RE.match(line)
        if m:
            sections[-1][1].setdefault(m.group(1).strip(), m.group(2).strip())
    return sections


def _get(d: dict[str, str], *names: str) -> str | None:
    for name in names:
        if name in d:
            return d[name]
    lower = {k.lower(): v for k, v in d.items()}
    for name in names:
        if name.lower() in lower:
            return lower[name.lower()]
    return None


def _int(d: dict[str, str], name: str) -> int:
    v = _get(d, name)
    if v is None or not re.fullmatch(r"\d+", v):
        raise NanoscopeError(f"missing or non-integer '{name}': {v!r}")
    return int(v)


def parse_file(buf: bytes) -> dict:
    """Parse the header strictly and describe the first image section."""
    text = header_text(buf)
    sections = parse_sections(text)
    if not sections or sections[0][0] != "File list":
        raise NanoscopeError("first section is not 'File list'")
    file_list = sections[0][1]
    version = _get(file_list, "Version") or ""
    if not re.fullmatch(r"0x0[567][0-9a-fA-F]{6}", version):
        raise NanoscopeError(f"unsupported Nanoscope version {version!r} (need 5.x-7.x)")
    header_len = _int(file_list, "Data length")
    if len(text) > header_len:
        raise NanoscopeError("header text runs past the File list Data length")
    images = [d for name, d in sections if name == "Ciao image list"]
    if not images:
        raise NanoscopeError("no Ciao image list section")
    first = images[0]
    channel = _get(first, "@2:Image Data", "Image Data")
    if channel is None or not re.fullmatch(r'S \[Height\] "Height"', channel):
        raise NanoscopeError(f"first image is not the Height channel: {channel!r}")
    bpp = _int(first, "Bytes/pixel")
    if bpp != 2:
        raise NanoscopeError(f"first Height image has Bytes/pixel {bpp}, need 2")
    cols = _int(first, "Samps/line")
    rows = _int(first, "Number of lines")
    offset = _int(first, "Data offset")
    length = _int(first, "Data length")
    if length != rows * cols * 2:
        raise NanoscopeError(f"Data length {length} != {rows}*{cols}*2")
    if offset != header_len:
        raise NanoscopeError(f"first image Data offset {offset} != header length {header_len}")
    if offset + length > len(buf):
        raise NanoscopeError(f"image [{offset},{offset + length}) exceeds file size {len(buf)}")
    # Every image section must fit inside the file.
    for index, image in enumerate(images):
        o, n = _int(image, "Data offset"), _int(image, "Data length")
        if o < header_len or o + n > len(buf):
            raise NanoscopeError(f"image section {index} [{o},{o + n}) outside file")
    zscale_raw = _get(first, "@2:Z scale", "Z scale") or ""
    zm = ZSCALE_RE.match(zscale_raw)
    if not zm:
        raise NanoscopeError(f"unparsed Z scale {zscale_raw!r}")
    sens_name, hard, soft = zm.group(1), float(zm.group(2)), float(zm.group(3))
    sens_m = re.search(SENS_RE_TMPL.format(name=re.escape(sens_name)), text, re.M)
    if not sens_m:
        raise NanoscopeError(f"no '\\@Sens. {sens_name}' line for the Z scale")
    offline = _get(first, "Offline planefit") or ""
    planefit = _get(first, "Plane fit") or ""
    full_range = soft > 0 and abs(soft - hard * 65536.0) / soft < FULL_RANGE_REL_TOL
    # Capture = data as written at acquisition: no offline fit, and a plane-fit
    # record with all three coefficients zero (files edited after capture,
    # e.g. *_mod.00x, carry non-zero coefficients with the same "5" flag).
    if offline == "None" and planefit.split() == ["0", "0", "0", "5"] and full_range:
        regime = "capture"
    elif offline == "Full" and planefit.split()[-1:] == ["2"]:
        regime = "offline_planefit"
    else:
        regime = "unclassified"
    return {
        "version": version,
        "header_length": header_len,
        "image_sections": len(images),
        "image_channels": [(_get(d, "@2:Image Data", "Image Data") or "") for d in images],
        "data_offset": offset,
        "data_length": length,
        "samps_per_line": cols,
        "number_of_lines": rows,
        "z_scale_raw": zscale_raw,
        "z_sens_name": sens_name,
        "z_hard_v_per_lsb": hard,
        "z_soft_v": soft,
        "z_sens_value": float(sens_m.group(1)),
        "z_sens_unit": sens_m.group(2),
        "scan_size": _get(first, "Scan Size"),
        "line_direction": _get(first, "Line Direction"),
        "frame_direction": _get(first, "Frame direction"),
        "realtime_planefit": _get(first, "Realtime planefit"),
        "offline_planefit": offline,
        "plane_fit": planefit,
        "regime": regime,
    }


def image_stats(raw: bytes, cols: int) -> dict:
    n = len(raw) // 2
    if cols <= 0 or n % cols:
        raise NanoscopeError(f"{n} values do not form rows of {cols}")
    values = struct.unpack(f"<{n}h", raw)
    counts: dict[int, int] = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    mode_value, mode_count = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    lo, hi = min(counts), max(counts)
    zeroed_rows = 0
    rows = n // cols
    for r in range(rows):
        if abs(sum(values[r * cols : (r + 1) * cols]) / cols) < ROW_MEAN_ZERO_ABS:
            zeroed_rows += 1
    return {
        "value_count": n,
        "min": lo,
        "max": hi,
        "distinct": len(counts),
        "rail_low_count": counts[lo],
        "rail_high_count": counts[hi],
        "mode_value": mode_value,
        "mode_fraction": mode_count / n,
        "zeroed_rows": zeroed_rows,
        "row_means_zero": zeroed_rows > ROW_MEAN_ZERO_FRACTION * rows,
    }


def degenerate_reason(stats: dict) -> str | None:
    if stats["max"] <= stats["min"]:
        return "constant image"
    if stats["distinct"] < MIN_DISTINCT:
        return f"only {stats['distinct']} distinct codes"
    if stats["mode_fraction"] > MAX_MODE_FRACTION:
        return f"mode {stats['mode_value']} covers {stats['mode_fraction']:.3f}"
    return None


def rail_reason(stats: dict) -> str | None:
    n = stats["value_count"]
    lo = stats["rail_low_count"] / n
    hi = stats["rail_high_count"] / n
    if lo > MAX_RAIL_FRACTION or hi > MAX_RAIL_FRACTION:
        return (f"saturated: {lo:.4%} at map minimum {stats['min']}, {hi:.4%} at map maximum {stats['max']} "
                f"(limit {MAX_RAIL_FRACTION:.0%} per rail)")
    return None


# --------------------------------------------------------------------------
# Sources and API


def read_sources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    rows = [dict(zip(header, line.split("\t"))) for line in lines[1:] if line.strip()]
    for row in rows:
        for key in ("publication_id", "surface_id", "topography_id", "datafile_id", "size_bytes",
                    "samps_per_line", "number_of_lines"):
            row[key] = int(row[key])
        if row["series"] not in SERIES:
            raise SystemExit(f"unknown series {row['series']!r}")
    return rows


def local_name(row: dict) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", row["filename"])
    return f"{row['topography_id']}_{safe}"


def cmd_resolve(args: argparse.Namespace) -> int:
    api = Path(args.api_dir)
    sources = read_sources(Path(args.sources))
    pubs = sorted({(r["publication_id"], r["surface_id"]) for r in sources})
    for pub, surface in pubs:
        data = json.loads((api / f"publication_{pub}.json").read_text(encoding="utf-8"))
        lic = data.get("license")
        if data.get("id") != pub or lic not in ALLOWED_LICENSES:
            raise SystemExit(f"publication {pub}: license {lic!r} not in {sorted(ALLOWED_LICENSES)}")
        expected = {r["license"] for r in sources if r["publication_id"] == pub}
        if expected != {lic}:
            raise SystemExit(f"publication {pub}: license {lic!r} differs from pinned {expected}")
        if not str(data.get("surface", "")).rstrip("/").endswith(f"/surface/{surface}"):
            raise SystemExit(f"publication {pub}: surface {data.get('surface')!r} != {surface}")
        print(f"publication {pub} license={lic} doi={data.get('doi_name')} surface={surface}")
    topo: dict[int, dict] = {}
    for pub, surface in pubs:
        data = json.loads((api / f"surface_{surface}.json").read_text(encoding="utf-8"))
        if not str(data.get("publication", "")).rstrip("/").endswith(f"/publication/{pub}"):
            raise SystemExit(f"surface {surface}: publication {data.get('publication')!r} != {pub}")
        for item in data.get("topography_set", []):
            topo[int(item["id"])] = dict(item, _surface=surface, _publication=pub)
    out = ["topography_id\tlocal_name\tsize_bytes\tmd5\turl"]
    for row in sources:
        item = topo.get(row["topography_id"])
        if item is None:
            raise SystemExit(f"topography {row['topography_id']} not found in surface JSON")
        datafile = item.get("datafile") or {}
        problems = []
        if item["_surface"] != row["surface_id"] or item["_publication"] != row["publication_id"]:
            problems.append("surface/publication")
        if item.get("datafile_format") != "di":
            problems.append(f"format {item.get('datafile_format')!r}")
        if (item.get("resolution_x"), item.get("resolution_y")) != (row["samps_per_line"], row["number_of_lines"]):
            problems.append(f"resolution {item.get('resolution_x')}x{item.get('resolution_y')}")
        if datafile.get("id") != row["datafile_id"] or datafile.get("filename") != row["filename"]:
            problems.append(f"datafile {datafile.get('id')}/{datafile.get('filename')!r}")
        if datafile.get("kind") != "raw":
            problems.append(f"datafile kind {datafile.get('kind')!r}")
        url = datafile.get("file") or ""
        if not url.startswith("https://"):
            problems.append("no https datafile URL")
        if problems:
            raise SystemExit(f"topography {row['topography_id']}: {', '.join(problems)}")
        out.append(f"{row['topography_id']}\t{local_name(row)}\t{row['size_bytes']}\t{row['md5']}\t{url}")
    Path(args.plan).write_text("\n".join(out) + "\n", encoding="utf-8")
    print(f"resolved {len(sources)} pinned topographies on {len(pubs)} publications")
    return 0


def check_payload(buf: bytes, row: dict | None = None) -> tuple[dict, dict]:
    meta = parse_file(buf)
    if row is not None:
        if meta["version"] != row["version"]:
            raise NanoscopeError(f"version {meta['version']} != pinned {row['version']}")
        if (meta["samps_per_line"], meta["number_of_lines"]) != (row["samps_per_line"], row["number_of_lines"]):
            raise NanoscopeError("image dimensions differ from pinned values")
        if meta["regime"] != row["series"]:
            raise NanoscopeError(f"header regime {meta['regime']!r} != pinned series {row['series']!r}")
    raw = buf[meta["data_offset"] : meta["data_offset"] + meta["data_length"]]
    stats = image_stats(raw, meta["samps_per_line"])
    reason = degenerate_reason(stats)
    if reason:
        raise NanoscopeError(reason)
    return meta, stats


def cmd_check(args: argparse.Namespace) -> int:
    buf = Path(args.file).read_bytes()
    row = None
    if args.sources:
        for r in read_sources(Path(args.sources)):
            if r["topography_id"] == args.topography_id:
                row = r
        if row is None:
            print(f"topography {args.topography_id} not pinned", file=sys.stderr)
            return 1
    try:
        meta, stats = check_payload(buf, row)
    except NanoscopeError as exc:
        print(f"invalid Nanoscope payload {args.file}: {exc}", file=sys.stderr)
        return 1
    print(
        f"nanoscope_ok file={Path(args.file).name} version={meta['version']} regime={meta['regime']} "
        f"{meta['samps_per_line']}x{meta['number_of_lines']} range=[{stats['min']},{stats['max']}] "
        f"rails={stats['rail_low_count']}/{stats['rail_high_count']}"
    )
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    samples_root = Path(args.samples_dir)
    sources = read_sources(Path(args.sources))
    rows_out = []
    dropped = []
    seen: dict[str, str] = {}
    for row in sources:
        path = downloads / local_name(row)
        buf = path.read_bytes()
        if len(buf) != row["size_bytes"]:
            raise SystemExit(f"{path.name}: size {len(buf)} != pinned {row['size_bytes']}")
        if hashlib.md5(buf).hexdigest() != row["md5"]:
            raise SystemExit(f"{path.name}: md5 mismatch")
        try:
            meta, stats = check_payload(buf, row)
        except NanoscopeError as exc:
            raise SystemExit(f"{path.name}: {exc}")
        raw = buf[meta["data_offset"] : meta["data_offset"] + meta["data_length"]]
        sha = hashlib.sha256(raw).hexdigest()
        if sha in seen:
            raise SystemExit(f"{path.name}: Height image identical to {seen[sha]} (duplicate upload)")
        seen[sha] = path.name
        reason = rail_reason(stats)
        if reason:
            dropped.append({"topography_id": row["topography_id"], "series": SERIES[row["series"]],
                            "publication_id": row["publication_id"], "reason": reason,
                            "min": stats["min"], "max": stats["max"],
                            "rail_low_count": stats["rail_low_count"], "rail_high_count": stats["rail_high_count"],
                            "value_count": stats["value_count"]})
            print(f"drop topography={row['topography_id']} {reason}")
            continue
        series_id = SERIES[row["series"]]
        out_dir = samples_root / series_id
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"pub{row['publication_id']}_topo{row['topography_id']}_{meta['samps_per_line']}x{meta['number_of_lines']}.i16le"
        tmp = out_path.with_suffix(".part")
        tmp.write_bytes(raw)
        os.replace(tmp, out_path)
        rows_out.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": series_id,
                "sample_path": out_path.relative_to(data_root).as_posix(),
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(raw),
                "value_count": stats["value_count"],
                "shape": [meta["number_of_lines"], meta["samps_per_line"]],
                "axes": ["scan_line_bottom_to_top", "sample_along_line_fastest"],
                "publication_id": row["publication_id"],
                "doi": row["doi"],
                "license": ALLOWED_LICENSES[row["license"]],
                "surface_id": row["surface_id"],
                "topography_id": row["topography_id"],
                "source_file": row["filename"],
                "source_md5": row["md5"],
                "nanoscope_version": meta["version"],
                "image_sections_in_file": meta["image_sections"],
                "scan_size": meta["scan_size"],
                "line_direction": meta["line_direction"],
                "frame_direction": meta["frame_direction"],
                "realtime_planefit": meta["realtime_planefit"],
                "offline_planefit": meta["offline_planefit"],
                "plane_fit": meta["plane_fit"],
                "z_scale_header": meta["z_scale_raw"],
                "z_hard_v_per_lsb": meta["z_hard_v_per_lsb"],
                "z_soft_v": meta["z_soft_v"],
                "z_sensitivity_name": meta["z_sens_name"],
                "z_sensitivity": meta["z_sens_value"],
                "z_sensitivity_unit": meta["z_sens_unit"],
                "min": stats["min"],
                "max": stats["max"],
                "distinct_codes": stats["distinct"],
                "rail_low_count": stats["rail_low_count"],
                "rail_high_count": stats["rail_high_count"],
                "rail_definition": "rail_low_count = codes equal to the map minimum; rail_high_count = codes equal to the map maximum",
                "zeroed_rows": stats["zeroed_rows"],
                "row_means_zero": stats["row_means_zero"],
                "mode_fraction": round(stats["mode_fraction"], 8),
                "sha256": sha,
            }
        )
        print(
            f"map {rows_out[-1]['sample_path']} v={meta['version']} range=[{stats['min']},{stats['max']}] "
            f"distinct={stats['distinct']} rails={stats['rail_low_count']}/{stats['rail_high_count']}"
        )
    index = Path(args.index)
    index.parent.mkdir(parents=True, exist_ok=True)
    rows_out.sort(key=lambda r: (r["series_id"], r["sample_path"]))
    index.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows_out), encoding="utf-8")
    summary: dict = {"dataset_id": DATASET_ID, "pinned_files": len(sources), "maps": len(rows_out),
                     "rail_definition": "per map: rail_low_count = codes equal to the map minimum, rail_high_count = "
                                        "codes equal to the map maximum; dropped if either exceeds 1% of codes",
                     "dropped_saturated": dropped, "series": {}}
    for r in rows_out:
        s = summary["series"].setdefault(r["series_id"], {"samples": 0, "bytes": 0, "values": 0, "surfaces": set(),
                                                           "versions": {}, "shapes": {}, "rail_low": 0, "rail_high": 0,
                                                           "row_means_zero": 0, "realtime_planefit": {},
                                                           "line_direction": {}, "max_rail_low_fraction": 0.0,
                                                           "max_rail_high_fraction": 0.0})
        s["samples"] += 1
        s["bytes"] += r["sample_size_bytes"]
        s["values"] += r["value_count"]
        s["surfaces"].add(r["surface_id"])
        s["versions"][r["nanoscope_version"]] = s["versions"].get(r["nanoscope_version"], 0) + 1
        key = "x".join(map(str, r["shape"]))
        s["shapes"][key] = s["shapes"].get(key, 0) + 1
        s["rail_low"] += r["rail_low_count"]
        s["rail_high"] += r["rail_high_count"]
        s["row_means_zero"] += int(r["row_means_zero"])
        for key in ("realtime_planefit", "line_direction"):
            s[key][str(r[key])] = s[key].get(str(r[key]), 0) + 1
        s["max_rail_low_fraction"] = max(s["max_rail_low_fraction"], round(r["rail_low_count"] / r["value_count"], 6))
        s["max_rail_high_fraction"] = max(s["max_rail_high_fraction"], round(r["rail_high_count"] / r["value_count"], 6))
    for s in summary["series"].values():
        s["surfaces"] = len(s["surfaces"])
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, sort_keys=True))
    return 0


# --------------------------------------------------------------------------
# Synthetic self-test


def synth_file(images: list[tuple[str, int, list[int]]], cols: int, rows: int, version: str = "0x05120000",
               zscale: str = "V [Sens. Zsens] (0.006713765 V/LSB) 439.9866 V", offline: str = "None",
               planefit: str = "0 0 0 5", header_len: int = 8192) -> bytes:
    lines = ["\\*File list", f"\\Version: {version}", f"\\Data length: {header_len}",
             "\\*Scanner list", "\\@Sens. Zsens: V 23.10000 nm/V", "\\*Ciao scan list", f"\\Samps/line: {cols}"]
    offset = header_len
    blobs = []
    for channel, bpp, values in images:
        n = cols * rows * bpp
        lines += ["\\*Ciao image list", f"\\Data offset: {offset}", f"\\Data length: {n}", f"\\Bytes/pixel: {bpp}",
                  f"\\Plane fit: {planefit}", "\\Frame direction: Up", f"\\Samps/line: {cols}",
                  f"\\Number of lines: {rows}", "\\Scan Size: 10 10 ~m", "\\Line Direction: Trace",
                  "\\Realtime Planefit: Line", f"\\Offline Planefit: {offline}",
                  f"\\@2:Image Data: S [{channel}] \"{channel}\"", f"\\@2:Z scale: {zscale}"]
        fmt = "<%dh" % len(values) if bpp == 2 else "<%di" % len(values)
        blobs.append(struct.pack(fmt, *values))
        offset += n
    lines.append("\\*File list end")
    text = ("\r\n".join(lines) + "\r\n").encode("latin-1")
    assert len(text) <= header_len
    return text + b"\x00" * (header_len - len(text)) + b"".join(blobs)


def cmd_selftest(_args: argparse.Namespace) -> int:
    cols, rows = 32, 16
    height = [((i * 37) % 2001) - 1000 for i in range(cols * rows)]
    phase = [7] * (cols * rows)
    buf = synth_file([("Height", 2, height), ("Phase", 2, phase)], cols, rows)
    meta, stats = check_payload(buf)
    raw = buf[meta["data_offset"] : meta["data_offset"] + meta["data_length"]]
    assert list(struct.unpack(f"<{cols * rows}h", raw)) == height, "decoded codes differ"
    assert meta["regime"] == "capture" and meta["z_sens_value"] == 23.1 and meta["z_hard_v_per_lsb"] == 0.006713765
    assert stats["min"] == min(height) and stats["max"] == max(height) and stats["distinct"] == len(set(height)) and rail_reason(stats) is None
    # Offline plane-fit regime.
    buf = synth_file([("Height", 2, height)], cols, rows, zscale="V [Sens. Zsens] (0.005035400 V/LSB) 10.28312 V",
                     offline="Full", planefit="346 342 172.5 2")
    assert parse_file(buf)["regime"] == "offline_planefit"
    # Capture-like file edited after acquisition (non-zero plane-fit coefficients).
    buf = synth_file([("Height", 2, height)], cols, rows, planefit="2350.1 1165.2 2671.22 5")
    assert parse_file(buf)["regime"] == "unclassified"
    # Saturation detection at the low rail (-32768).
    sat = height[:]
    for i in range(0, 20):
        sat[i] = -32768
    buf = synth_file([("Height", 2, sat)], cols, rows)
    _, s2 = check_payload(buf)
    assert s2["rail_low_count"] == 20 and rail_reason(s2) is not None
    # Saturation at the capture controller's high rail (+32766, not +32767).
    sat = height[:]
    for i in range(100, 130):
        sat[i] = 32766
    _, s4 = check_payload(synth_file([("Height", 2, sat)], cols, rows))
    assert s4["max"] == 32766 and s4["rail_high_count"] == 30 and rail_reason(s4) is not None, s4
    # A single extreme pixel is not saturation.
    one = height[:]
    one[5] = 32766
    _, s5 = check_payload(synth_file([("Height", 2, one)], cols, rows))
    assert s5["rail_high_count"] == 1 and rail_reason(s5) is None
    # Row-mean flag: original synthetic rows have non-zero means; zero-mean rows are flagged.
    assert not stats["row_means_zero"], stats
    flat = []
    for r in range(rows):
        row = [((r * 37 + c * 113) % 401) - 200 for c in range(cols - 1)]
        row.append(-sum(row))
        flat += row
    _, s6 = check_payload(synth_file([("Height", 2, flat)], cols, rows))
    assert s6["row_means_zero"] and s6["zeroed_rows"] == rows, s6
    # Rejections: phase first, 4-byte height, v9 version, bad length, constant.
    bad_cases = {
        "phase first": synth_file([("Phase", 2, height), ("Height", 2, height)], cols, rows),
        "4-byte": synth_file([("Height", 4, height)], cols, rows),
        "v9": synth_file([("Height", 2, height)], cols, rows, version="0x09300200"),
        "constant": synth_file([("Height", 2, phase)], cols, rows),
        "few codes": synth_file([("Height", 2, [i % 10 for i in range(cols * rows)])], cols, rows),
    }
    # A smooth, low-range but genuine map (~200 codes) must be accepted.
    smooth = [-12010 + (i * 5) % 196 for i in range(cols * rows)]
    _, s3 = check_payload(synth_file([("Height", 2, smooth)], cols, rows))
    assert s3["distinct"] == 196, s3["distinct"]
    trunc = synth_file([("Height", 2, height)], cols, rows)[:-2]
    bad_cases["truncated"] = trunc
    bad_len = synth_file([("Height", 2, height)], cols, rows).replace(
        f"\\Data length: {cols * rows * 2}".encode(), f"\\Data length: {cols * rows * 2 + 2}".encode())
    bad_cases["length mismatch"] = bad_len
    for name, data in bad_cases.items():
        try:
            check_payload(data)
        except NanoscopeError as exc:
            print(f"selftest reject {name}: {exc}")
            continue
        raise SystemExit(f"selftest: {name} was not rejected")
    print("selftest ok")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("resolve")
    p.add_argument("--sources", required=True)
    p.add_argument("--api-dir", required=True)
    p.add_argument("--plan", required=True)
    p = sub.add_parser("check")
    p.add_argument("file")
    p.add_argument("--sources")
    p.add_argument("--topography-id", type=int)
    p = sub.add_parser("build")
    p.add_argument("--sources", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--samples-dir", required=True)
    p.add_argument("--index", required=True)
    p.add_argument("--stats", required=True)
    p.add_argument("--data-root", required=True)
    sub.add_parser("selftest")
    args = parser.parse_args()
    return {"resolve": cmd_resolve, "check": cmd_check, "build": cmd_build, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
