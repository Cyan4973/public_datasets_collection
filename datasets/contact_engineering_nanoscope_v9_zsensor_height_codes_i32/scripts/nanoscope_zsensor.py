#!/usr/bin/env python3
"""Nanoscope v9/v10 ZSensor (closed-loop 'Height Sensor') AFM reader, API resolver and builder.

Pure standard library.  Sub-commands:

  licenses     check every pinned publication's license and surface link
  resolve-one  print the fresh signed datafile URL of one pinned topography
               (from a just-fetched surface JSON), after checking its metadata
  check-fetch  validate one ranged download: HTTP 206, Content-Range total ==
               pinned file size, S3 ETag == pinned ETag, length == pinned
               prefix, SHA-256 of the first 96 KiB == pinned, header and
               first image structurally valid, regime == pinned series
  build        emit the first image (ZSensor) of every pinned file as raw
               little-endian int32 codes, one series per header regime
  selftest     run the parser on synthetic Nanoscope v9 files

Only the prefix [0, header length + first image Data length) of each file is
downloaded.  Nanoscope v9/v10 layout: a latin-1 text header of backslash
lines, "\\*File list" ... "\\*File list end", padded to the File list
"\\Data length" (the header size, 80960 in every pinned file, but read, not
assumed).  Each "\\*Ciao image list" section describes one stored image
through "\\Data offset", "\\Data length", "\\Bytes/pixel", "\\Samps/line",
"\\Number of lines" and "\\@2:Image Data: S [<channel>] \"<label>\"".  The
first section here is always '[ZSensor] "Height Sensor"' with 4 bytes/pixel:
little-endian signed int32, row-major, Samps/line values per row.  This tool
never flips, rescales or detrends: it copies the stored codes.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
import re
import struct
import sys
from array import array
from pathlib import Path

DATASET_ID = "contact_engineering_nanoscope_v9_zsensor_height_codes_i32"
ALLOWED_LICENSES = {"ccby-4.0": "CC-BY-4.0", "cc0-1.0": "CC0-1.0"}
SERIES = {
    "capture": "zsensor_capture_height_codes_i32",
    "offline_planefit": "zsensor_offline_planefit_height_codes_i32",
}
FIRST_CHANNEL = 'S [ZSensor] "Height Sensor"'
HEAD_HASH_BYTES = 98304  # SHA-256 of the first 96 KiB is pinned per file
MAX_RAIL_FRACTION = 0.01  # per rail (map minimum / map maximum); above -> dropped
MIN_DISTINCT = 1024
MAX_MODE_FRACTION = 0.5
HEADER_SCAN_LIMIT = 1 << 20
FULL_RANGE_REL_TOL = 1e-3
INT32_RAILS = (-2147483648, -2147483647, 2147483647)

LINE_RE = re.compile(r"^\\((?:@\d+:)?[^:]+):\s?(.*)$")
ZSCALE_RE = re.compile(r"^V \[Sens\. ([^\]]+)\] \(([-+0-9.eE]+) V/LSB\)\s+([-+0-9.eE]+) V$")
SENS_RE_TMPL = r"^\\@Sens\. {name}: V ([-+0-9.eE]+) (\S+)$"

assert array("i").itemsize == 4, "array('i') is not 32-bit on this platform"


class NanoscopeError(ValueError):
    pass


# --------------------------------------------------------------------------
# Header parsing


def header_text(buf: bytes) -> str:
    if not buf.startswith(b"\\*File list"):
        raise NanoscopeError("file does not start with '\\*File list'")
    end = buf.find(b"\\*File list end", 0, HEADER_SCAN_LIMIT)
    if end < 0:
        raise NanoscopeError("no '\\*File list end' marker in the first MiB")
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


def parse_file(buf: bytes, file_size: int | None = None) -> dict:
    """Parse the header strictly and describe the first image section.

    buf is the downloaded prefix (header + first image); file_size, when
    given, is the full object size used to bound the other image sections.
    """
    text = header_text(buf)
    sections = parse_sections(text)
    if not sections or sections[0][0] != "File list":
        raise NanoscopeError("first section is not 'File list'")
    file_list = sections[0][1]
    version = _get(file_list, "Version") or ""
    if not re.fullmatch(r"0x(09|10)[0-9a-fA-F]{6}", version):
        raise NanoscopeError(f"unsupported Nanoscope version {version!r} (need 9.x/10.x)")
    header_len = _int(file_list, "Data length")
    if len(text) > header_len:
        raise NanoscopeError("header text runs past the File list Data length")
    images = [d for name, d in sections if name == "Ciao image list"]
    if not images:
        raise NanoscopeError("no Ciao image list section")
    first = images[0]
    channel = _get(first, "@2:Image Data", "Image Data")
    if channel != FIRST_CHANNEL:
        raise NanoscopeError(f"first image is not the ZSensor Height Sensor channel: {channel!r}")
    bpp = _int(first, "Bytes/pixel")
    if bpp != 4:
        raise NanoscopeError(f"first ZSensor image has Bytes/pixel {bpp}, need 4")
    cols = _int(first, "Samps/line")
    rows = _int(first, "Number of lines")
    offset = _int(first, "Data offset")
    length = _int(first, "Data length")
    if length != rows * cols * 4:
        raise NanoscopeError(f"Data length {length} != {rows}*{cols}*4")
    if offset != header_len:
        raise NanoscopeError(f"first image Data offset {offset} != header length {header_len}")
    if len(buf) != offset + length:
        raise NanoscopeError(f"payload is {len(buf)} bytes, expected header+first image = {offset + length}")
    limit = file_size if file_size is not None else None
    for index, image in enumerate(images):
        o, n = _int(image, "Data offset"), _int(image, "Data length")
        if o < header_len or (limit is not None and o + n > limit):
            raise NanoscopeError(f"image section {index} [{o},{o + n}) outside file of {limit} bytes")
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
    full_range = soft > 0 and abs(soft - hard * 4294967296.0) / soft < FULL_RANGE_REL_TOL
    # Capture = data as written at acquisition: no offline fit, a plane-fit
    # record with all three coefficients zero, and the fixed full-range Z
    # scale (soft value = hard V/LSB x 2^32 = 24.576 V).
    if offline == "None" and planefit.split() == ["0", "0", "0", "5"] and full_range:
        regime = "capture"
    elif offline == "Full" and planefit.split()[-1:] == ["2"] and not full_range:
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
        "microscope": _get(sections[1][1], "Microscope") if len(sections) > 1 else None,
        "scan_size": _get(first, "Scan Size"),
        "line_direction": _get(first, "Line Direction"),
        "frame_direction": _get(first, "Frame direction"),
        "realtime_planefit": _get(first, "Realtime planefit"),
        "offline_planefit": offline,
        "plane_fit": planefit,
        "invalid_data_flag": _get(first, "Invalid Data Flag"),
        "regime": regime,
    }


def decode_codes(raw: bytes) -> array:
    if len(raw) % 4:
        raise NanoscopeError("image byte length is not a multiple of 4")
    values = array("i")
    values.frombytes(raw)
    if sys.byteorder == "big":
        values.byteswap()
    return values


def image_stats(raw: bytes, cols: int) -> dict:
    values = decode_codes(raw)
    n = len(values)
    if cols <= 0 or n % cols:
        raise NanoscopeError(f"{n} values do not form rows of {cols}")
    counts = collections.Counter(values)
    mode_value, mode_count = max(counts.items(), key=lambda kv: (kv[1], -kv[0]))
    lo, hi = min(counts), max(counts)
    return {
        "value_count": n,
        "min": lo,
        "max": hi,
        "distinct": len(counts),
        "rail_low_count": counts[lo],
        "rail_high_count": counts[hi],
        "int32_rail_count": sum(counts.get(r, 0) for r in INT32_RAILS),
        "mode_value": mode_value,
        "mode_fraction": mode_count / n,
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

INT_FIELDS = ("publication_id", "surface_id", "topography_id", "datafile_id", "file_size_bytes", "prefix_bytes",
              "samps_per_line", "number_of_lines")


def read_sources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    rows = [dict(zip(header, line.split("\t"))) for line in lines[1:] if line.strip()]
    for row in rows:
        for key in INT_FIELDS:
            row[key] = int(row[key])
        if row["series"] not in SERIES:
            raise SystemExit(f"unknown series {row['series']!r}")
        if row["license"] not in ALLOWED_LICENSES:
            raise SystemExit(f"unknown license {row['license']!r}")
    return rows


def source_row(sources: list[dict], topography_id: int) -> dict:
    for r in sources:
        if r["topography_id"] == topography_id:
            return r
    raise SystemExit(f"topography {topography_id} is not pinned")


def local_name(row: dict) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", row["filename"])
    return f"{row['topography_id']}_{safe}.prefix"


def cmd_licenses(args: argparse.Namespace) -> int:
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
        dois = {r["doi"] for r in sources if r["publication_id"] == pub}
        if dois != {data.get("doi_name")}:
            raise SystemExit(f"publication {pub}: DOI {data.get('doi_name')!r} differs from pinned {dois}")
        if not str(data.get("surface", "")).rstrip("/").endswith(f"/surface/{surface}"):
            raise SystemExit(f"publication {pub}: surface {data.get('surface')!r} != {surface}")
        print(f"publication {pub} license={lic} doi={data.get('doi_name')} surface={surface}")
    print(f"licenses ok for {len(pubs)} publications")
    return 0


def cmd_resolve_one(args: argparse.Namespace) -> int:
    row = source_row(read_sources(Path(args.sources)), args.topography_id)
    data = json.loads(Path(args.surface_json).read_text(encoding="utf-8"))
    if data.get("id") != row["surface_id"]:
        raise SystemExit(f"surface JSON id {data.get('id')} != {row['surface_id']}")
    if not str(data.get("publication", "")).rstrip("/").endswith(f"/publication/{row['publication_id']}"):
        raise SystemExit(f"surface {row['surface_id']}: publication {data.get('publication')!r}")
    item = next((t for t in data.get("topography_set", []) if int(t.get("id", -1)) == row["topography_id"]), None)
    if item is None:
        raise SystemExit(f"topography {row['topography_id']} not in surface {row['surface_id']}")
    datafile = item.get("datafile") or {}
    problems = []
    if item.get("datafile_format") != "di":
        problems.append(f"format {item.get('datafile_format')!r}")
    names = item.get("channel_names") or []
    if not names or names[0][0] != "ZSensor":
        problems.append(f"channel_names {names[:1]!r}")
    if (item.get("resolution_x"), item.get("resolution_y")) != (row["samps_per_line"], row["number_of_lines"]):
        problems.append(f"resolution {item.get('resolution_x')}x{item.get('resolution_y')}")
    if datafile.get("id") != row["datafile_id"] or datafile.get("filename") != row["filename"]:
        problems.append(f"datafile {datafile.get('id')}/{datafile.get('filename')!r}")
    if datafile.get("kind") != "raw":
        problems.append(f"datafile kind {datafile.get('kind')!r}")
    url = datafile.get("file") or ""
    if not url.startswith("https://") or any(c in url for c in "\t\n\r "):
        problems.append("no usable https datafile URL")
    if problems:
        raise SystemExit(f"topography {row['topography_id']}: {', '.join(problems)}")
    print(url)
    return 0


def parse_http_headers(text: str) -> dict:
    """Last response block of a curl -D dump (after redirects/retries)."""
    blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip().startswith("HTTP/")]
    if not blocks:
        raise NanoscopeError("no HTTP response headers recorded")
    lines = blocks[-1].strip().splitlines()
    status = int(lines[0].split()[1])
    fields = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            fields[k.strip().lower()] = v.strip()
    return {"status": status, **fields}


def check_payload(buf: bytes, row: dict) -> tuple[dict, dict]:
    if len(buf) != row["prefix_bytes"]:
        raise NanoscopeError(f"payload {len(buf)} bytes != pinned prefix {row['prefix_bytes']}")
    if hashlib.sha256(buf[:HEAD_HASH_BYTES]).hexdigest() != row["head_sha256"]:
        raise NanoscopeError("SHA-256 of the first 96 KiB differs from the pinned value")
    meta = parse_file(buf, row["file_size_bytes"])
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


def check_http(headers_path: Path, row: dict) -> None:
    h = parse_http_headers(headers_path.read_text(encoding="latin-1"))
    if h["status"] != 206:
        raise NanoscopeError(f"HTTP status {h['status']} (need 206 Partial Content)")
    want = f"bytes 0-{row['prefix_bytes'] - 1}/{row['file_size_bytes']}"
    if h.get("content-range") != want:
        raise NanoscopeError(f"Content-Range {h.get('content-range')!r} != {want!r}")
    etag = (h.get("etag") or "").strip('"')
    if etag != row["s3_etag"]:
        raise NanoscopeError(f"ETag {etag!r} != pinned {row['s3_etag']!r}")


def cmd_check_fetch(args: argparse.Namespace) -> int:
    row = source_row(read_sources(Path(args.sources)), args.topography_id)
    try:
        if args.headers:
            check_http(Path(args.headers), row)
        meta, stats = check_payload(Path(args.file).read_bytes(), row)
    except NanoscopeError as exc:
        print(f"invalid payload topography={row['topography_id']}: {exc}", file=sys.stderr)
        return 1
    print(
        f"zsensor_ok topography={row['topography_id']} version={meta['version']} regime={meta['regime']} "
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
        try:
            check_http(path.with_suffix(".http"), row)
            meta, stats = check_payload(path.read_bytes(), row)
        except (NanoscopeError, OSError) as exc:
            raise SystemExit(f"{path.name}: {exc}")
        buf = path.read_bytes()
        raw = buf[meta["data_offset"] : meta["data_offset"] + meta["data_length"]]
        sha = hashlib.sha256(raw).hexdigest()
        if sha in seen:
            raise SystemExit(f"{path.name}: ZSensor image identical to {seen[sha]} (duplicate upload)")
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
        out_path = out_dir / (f"pub{row['publication_id']}_topo{row['topography_id']}_"
                              f"{meta['samps_per_line']}x{meta['number_of_lines']}.i32le")
        tmp = out_path.with_suffix(".part")
        tmp.write_bytes(raw)
        os.replace(tmp, out_path)
        rows_out.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": series_id,
                "sample_path": out_path.relative_to(data_root).as_posix(),
                "numeric_kind": "int",
                "bit_width": 32,
                "endianness": "little",
                "element_size_bytes": 4,
                "sample_size_bytes": len(raw),
                "value_count": stats["value_count"],
                "shape": [meta["number_of_lines"], meta["samps_per_line"]],
                "axes": ["scan_line_file_order", "sample_along_line_fastest"],
                "publication_id": row["publication_id"],
                "doi": row["doi"],
                "license": ALLOWED_LICENSES[row["license"]],
                "surface_id": row["surface_id"],
                "topography_id": row["topography_id"],
                "datafile_id": row["datafile_id"],
                "source_file": row["filename"],
                "source_file_size_bytes": row["file_size_bytes"],
                "source_s3_etag": row["s3_etag"],
                "nanoscope_version": meta["version"],
                "image_sections_in_file": meta["image_sections"],
                "image_channels_in_file": meta["image_channels"],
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
                "int32_rail_count": stats["int32_rail_count"],
                "rail_definition": "rail_low_count = codes equal to the map minimum; rail_high_count = codes equal to "
                                   "the map maximum; int32_rail_count = codes equal to -2^31, -(2^31-1) or 2^31-1",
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
                                                           "publications": set(), "versions": {}, "shapes": {},
                                                           "z_sensitivity": {}, "realtime_planefit": {},
                                                           "maps_touching_int32_rail": 0,
                                                           "min_code": None, "max_code": None,
                                                           "max_rail_low_fraction": 0.0,
                                                           "max_rail_high_fraction": 0.0})
        s["samples"] += 1
        s["bytes"] += r["sample_size_bytes"]
        s["values"] += r["value_count"]
        s["surfaces"].add(r["surface_id"])
        s["publications"].add(r["publication_id"])
        s["versions"][r["nanoscope_version"]] = s["versions"].get(r["nanoscope_version"], 0) + 1
        key = "x".join(map(str, r["shape"]))
        s["shapes"][key] = s["shapes"].get(key, 0) + 1
        zk = f"{r['z_sensitivity']} {r['z_sensitivity_unit']}"
        s["z_sensitivity"][zk] = s["z_sensitivity"].get(zk, 0) + 1
        s["realtime_planefit"][str(r["realtime_planefit"])] = s["realtime_planefit"].get(str(r["realtime_planefit"]), 0) + 1
        s["maps_touching_int32_rail"] += int(r["int32_rail_count"] > 0)
        s["min_code"] = r["min"] if s["min_code"] is None else min(s["min_code"], r["min"])
        s["max_code"] = r["max"] if s["max_code"] is None else max(s["max_code"], r["max"])
        s["max_rail_low_fraction"] = max(s["max_rail_low_fraction"], round(r["rail_low_count"] / r["value_count"], 6))
        s["max_rail_high_fraction"] = max(s["max_rail_high_fraction"], round(r["rail_high_count"] / r["value_count"], 6))
    for s in summary["series"].values():
        s["surfaces"] = len(s["surfaces"])
        s["publications"] = sorted(s["publications"])
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, sort_keys=True))
    return 0


# --------------------------------------------------------------------------
# Synthetic self-test


def synth_file(images: list[tuple[str, str, int, list[int]]], cols: int, rows: int, version: str = "0x09400105",
               zscale: str = "V [Sens. ZsensSens] (0.00000000572205 V/LSB) 24.57600 V", offline: str = "None",
               planefit: str = "0 0 0 5", header_len: int = 8192) -> bytes:
    lines = ["\\*File list", f"\\Version: {version}", f"\\Data length: {header_len}",
             "\\*Equipment list", "\\Microscope: Dimension Icon", "\\*Scanner list",
             "\\@Sens. ZsensSens: V 842.6266 nm/V", "\\@Sens. DeflSens: V 70.0 nm/V",
             "\\*Ciao scan list", f"\\Samps/line: {cols}"]
    offset = header_len
    blobs = []
    for channel, label, bpp, values in images:
        n = cols * rows * bpp
        lines += ["\\*Ciao image list", f"\\Data offset: {offset}", f"\\Data length: {n}", f"\\Bytes/pixel: {bpp}",
                  f"\\Plane fit: {planefit}", "\\Frame direction: Down", f"\\Samps/line: {cols}",
                  f"\\Number of lines: {rows}", "\\Scan Size: 2 2 ~m", "\\Line Direction: Retrace",
                  "\\Realtime Planefit: Line", f"\\Offline Planefit: {offline}", "\\Invalid Data Flag: None",
                  f"\\@2:Image Data: S [{channel}] \"{label}\"", f"\\@2:Z scale: {zscale}"]
        blobs.append(struct.pack(("<%dh" if bpp == 2 else "<%di") % len(values), *values))
        offset += n
    lines.append("\\*File list end")
    text = ("\r\n".join(lines) + "\r\n").encode("latin-1")
    assert len(text) <= header_len
    return text + b"\x00" * (header_len - len(text)) + b"".join(blobs)


def synth_row(buf: bytes, series: str, cols: int, rows: int, version: str = "0x09400105",
              total: int | None = None) -> tuple[bytes, dict]:
    meta_len = int(re.search(rb"\\Data length: (\d+)", buf).group(1))
    prefix = buf[: meta_len + cols * rows * 4]
    row = {"series": series, "prefix_bytes": len(prefix), "file_size_bytes": total or len(buf),
           "head_sha256": hashlib.sha256(prefix[:HEAD_HASH_BYTES]).hexdigest(), "version": version,
           "samps_per_line": cols, "number_of_lines": rows}
    return prefix, row


def cmd_selftest(_args: argparse.Namespace) -> int:
    cols, rows = 64, 40
    zs = [130_000_000 + ((i * 7919) % 4_000_001) - 2_000_000 + (i // cols) * 9_001 for i in range(cols * rows)]
    defl = [((i * 37) % 2001) - 1000 for i in range(cols * rows)]
    buf = synth_file([("ZSensor", "Height Sensor", 4, zs), ("DeflectionError", "Deflection Error", 2, defl)],
                     cols, rows)
    prefix, row = synth_row(buf, "capture", cols, rows)
    meta, stats = check_payload(prefix, row)
    raw = prefix[meta["data_offset"] : meta["data_offset"] + meta["data_length"]]
    assert list(decode_codes(raw)) == zs, "decoded codes differ"
    assert list(struct.unpack(f"<{cols * rows}i", raw)) == zs, "array/struct disagreement"
    assert meta["regime"] == "capture" and meta["z_sens_value"] == 842.6266 and meta["z_hard_v_per_lsb"] == 5.72205e-9
    assert meta["image_sections"] == 2 and meta["microscope"] == "Dimension Icon"
    assert stats["min"] == min(zs) and stats["max"] == max(zs) and stats["distinct"] == len(set(zs))
    assert rail_reason(stats) is None and stats["int32_rail_count"] == 0
    # Offline plane-fit regime, rescaled to full int32 range (one pixel at each extreme).
    off = [((i * 2654435761) % 4294967295) - 2147483647 for i in range(cols * rows)]
    off[3], off[9] = -2147483647, 2147483647
    obuf = synth_file([("ZSensor", "Height Sensor", 4, off)], cols, rows,
                      zscale="V [Sens. ZsensSens] (0.00000000572205 V/LSB) 0.03380731 V", offline="Full",
                      planefit="3.76415e+07 3.72283e+07 -6.57173e+07 2")
    oprefix, orow = synth_row(obuf, "offline_planefit", cols, rows)
    ometa, ostats = check_payload(oprefix, orow)
    assert ometa["regime"] == "offline_planefit" and ostats["int32_rail_count"] >= 2 and rail_reason(ostats) is None
    # Capture-like file with non-zero plane-fit coefficients -> unclassified.
    assert parse_file(synth_file([("ZSensor", "Height Sensor", 4, zs)], cols, rows,
                                 planefit="2350.1 1165.2 2671.22 5"))["regime"] == "unclassified"
    # Offline flag but full-range soft scale -> unclassified.
    assert parse_file(synth_file([("ZSensor", "Height Sensor", 4, zs)], cols, rows, offline="Full",
                                 planefit="1 2 3 2"))["regime"] == "unclassified"
    # Saturation at the int32 low rail.
    sat = zs[:]
    for i in range(0, 40):
        sat[i] = -2147483647
    sp, sr = synth_row(synth_file([("ZSensor", "Height Sensor", 4, sat)], cols, rows), "capture", cols, rows)
    _, s2 = check_payload(sp, sr)
    assert s2["rail_low_count"] == 40 and s2["int32_rail_count"] == 40 and rail_reason(s2) is not None
    # Clip at an arbitrary high value (map's own maximum).
    sat = zs[:]
    for i in range(100, 140):
        sat[i] = 200_000_000
    sp, sr = synth_row(synth_file([("ZSensor", "Height Sensor", 4, sat)], cols, rows), "capture", cols, rows)
    _, s3 = check_payload(sp, sr)
    assert s3["rail_high_count"] == 40 and rail_reason(s3) is not None
    # HTTP header parsing (redirect then 206).
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        hp = Path(td) / "h"
        hp.write_text("HTTP/1.1 302 Found\r\nLocation: x\r\n\r\nHTTP/1.1 206 Partial Content\r\n"
                      f"Content-Range: bytes 0-{row['prefix_bytes'] - 1}/{row['file_size_bytes']}\r\n"
                      "ETag: \"abc\"\r\n\r\n", encoding="latin-1")
        check_http(hp, dict(row, s3_etag="abc"))
        for bad in (dict(row, s3_etag="abd"), dict(row, s3_etag="abc", file_size_bytes=row["file_size_bytes"] + 1)):
            try:
                check_http(hp, bad)
            except NanoscopeError as exc:
                print(f"selftest reject http: {exc}")
            else:
                raise SystemExit("selftest: bad HTTP headers accepted")
    # Rejections.
    bad_cases = {
        "height-first (v5-style)": synth_row(synth_file([("Height", "Height", 4, zs)], cols, rows), "capture", cols, rows),
        "2-byte zsensor": synth_row(synth_file([("ZSensor", "Height Sensor", 2, defl)], cols, rows), "capture", cols, rows),
        "v7 version": synth_row(synth_file([("ZSensor", "Height Sensor", 4, zs)], cols, rows, version="0x07300000"),
                                "capture", cols, rows, version="0x07300000"),
        "constant": synth_row(synth_file([("ZSensor", "Height Sensor", 4, [5] * (cols * rows))], cols, rows),
                              "capture", cols, rows),
        "few codes": synth_row(synth_file([("ZSensor", "Height Sensor", 4, [i % 100 for i in range(cols * rows)])],
                                          cols, rows), "capture", cols, rows),
        "regime mismatch": (prefix, dict(row, series="offline_planefit")),
        "head hash": (prefix, dict(row, head_sha256="0" * 64)),
        "truncated": (prefix[:-4], dict(row, prefix_bytes=len(prefix) - 4)),
    }
    bad_len = buf.replace(f"\\Data length: {cols * rows * 4}".encode(), f"\\Data length: {cols * rows * 4 + 4}".encode(), 1)
    bad_cases["length mismatch"] = synth_row(bad_len, "capture", cols, rows)
    for name, (data, r) in bad_cases.items():
        try:
            check_payload(data, r)
        except NanoscopeError as exc:
            print(f"selftest reject {name}: {exc}")
            continue
        raise SystemExit(f"selftest: {name} was not rejected")
    print("selftest ok")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("licenses")
    p.add_argument("--sources", required=True)
    p.add_argument("--api-dir", required=True)
    p = sub.add_parser("resolve-one")
    p.add_argument("--sources", required=True)
    p.add_argument("--surface-json", required=True)
    p.add_argument("--topography-id", type=int, required=True)
    p = sub.add_parser("check-fetch")
    p.add_argument("file")
    p.add_argument("--sources", required=True)
    p.add_argument("--topography-id", type=int, required=True)
    p.add_argument("--headers")
    p = sub.add_parser("build")
    p.add_argument("--sources", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--samples-dir", required=True)
    p.add_argument("--index", required=True)
    p.add_argument("--stats", required=True)
    p.add_argument("--data-root", required=True)
    sub.add_parser("selftest")
    args = parser.parse_args()
    return {"licenses": cmd_licenses, "resolve-one": cmd_resolve_one, "check-fetch": cmd_check_fetch,
            "build": cmd_build, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
