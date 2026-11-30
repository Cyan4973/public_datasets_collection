#!/usr/bin/env python3
"""Mars 2020 PIXL ENA (detector A, normal histogram) products -> uint16 spectra.

Subcommands:
  select  metadata-only selection used by discover.sh (sol listings + bundle MD5)
  check   semantic validation of downloaded CSV + XML label pairs (download.sh)
  build   one little-endian uint16 sample of 4096 channels per PMC row (build.sh)

Pure standard library. Network I/O is never done here (curl in the shell
scripts); this module only parses local files.
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import html
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

DATASET_ID = "nasa_pds_m2020_pixl_xrf_histograms_u16"
SERIES_ID = "pixl_ena_pmc_xrf_histogram_u16"
CHANNELS = 4096
# A PMC row whose 4096 channels sum to fewer counts than this is a dark /
# X-ray-tube-off reading (observed 19-43 counts in ~53 s live time; the
# lowest genuine XRF spectrum in the selection has 188) and is dropped.
MIN_TOTAL_COUNTS = 100
U16_MAX = 65535
BASE_URL = "https://pds-geosciences.wustl.edu"
COLLECTION_PATH = "/m2020/urn-nasa-pds-mars2020_pixl/data_raw_spectroscopy/"
NAME_RE = re.compile(r"PS__(\d{4})_(\d{10})_\d{3}ENA__\d{20}___[A-Z]\d{2}\.CSV")
PDS_NS = "{http://pds.nasa.gov/pds4/pds/v1}"
SOURCE_COLUMNS = [
    "ordinal", "sol", "csv_filename", "csv_url", "csv_bytes", "csv_md5",
    "xml_filename", "xml_url", "xml_bytes", "xml_md5",
]


# --------------------------------------------------------------------------
# selection (discover.sh)
# --------------------------------------------------------------------------
def parse_listing(text: str) -> dict[str, tuple[int, str]]:
    """IIS directory listing -> {file name: (bytes, href)}."""
    out = {}
    for m in re.finditer(r"\s(\d+) <A HREF=\"([^\"]+)\">([^<]+)</A>", text):
        out[html.unescape(m.group(3))] = (int(m.group(1)), html.unescape(m.group(2)))
    return out


def parse_md5_manifest(path: Path) -> dict[str, str]:
    """Bundle MD5 manifest ('HEX  dir\\sub\\file') -> {posix relpath: md5 lower}."""
    out = {}
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.strip().split(None, 1)
        if len(parts) == 2 and re.fullmatch(r"[0-9A-Fa-f]{32}", parts[0]):
            out[parts[1].strip().replace("\\", "/")] = parts[0].lower()
    return out


def cmd_select(args: argparse.Namespace) -> None:
    md5s = parse_md5_manifest(Path(args.md5))
    candidates = []
    seen_products = {}
    for listing in sorted(Path(args.listing_dir).glob("sol_*.html")):
        sol_dir = listing.stem
        files = parse_listing(listing.read_text(encoding="utf-8", errors="replace"))
        for name, (size, href) in files.items():
            if not NAME_RE.fullmatch(name):
                continue
            stem = name[:-4]
            product = stem.rsplit("___", 1)[0]
            if product in seen_products:
                raise SystemExit(f"several versions of {product}: {seen_products[product]} {name}")
            seen_products[product] = name
            xml_name = stem + ".xml"
            if xml_name not in files:
                raise SystemExit(f"no label for {name}")
            expected_href = f"{COLLECTION_PATH}{sol_dir}/{name}"
            if href != expected_href or files[xml_name][1] != f"{COLLECTION_PATH}{sol_dir}/{xml_name}":
                raise SystemExit(f"unexpected href for {name}: {href}")
            rel = f"data_raw_spectroscopy/{sol_dir}/"
            csv_md5 = md5s.get(rel + name)
            xml_md5 = md5s.get(rel + xml_name)
            if not csv_md5 or not xml_md5:
                raise SystemExit(f"{name} missing from bundle MD5 manifest")
            sol = int(NAME_RE.fullmatch(name).group(1))
            if f"sol_{sol:05d}" != sol_dir:
                raise SystemExit(f"{name} listed under {sol_dir}")
            candidates.append({
                "sol": str(sol), "csv_filename": name, "csv_url": BASE_URL + expected_href,
                "csv_bytes": str(size), "csv_md5": csv_md5, "xml_filename": xml_name,
                "xml_url": BASE_URL + files[xml_name][1], "xml_bytes": str(files[xml_name][0]),
                "xml_md5": xml_md5,
            })
    candidates.sort(key=lambda r: r["csv_filename"])
    n = len(candidates)
    if n != args.expect_candidates:
        raise SystemExit(f"expected {args.expect_candidates} ENA products, found {n}")
    picks = [int((i + 0.5) * n / args.count) for i in range(args.count)]
    with open(args.out, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=SOURCE_COLUMNS, delimiter="\t", lineterminator="\n")
        w.writeheader()
        for ordinal, i in enumerate(picks, 1):
            w.writerow({"ordinal": str(ordinal), **candidates[i]})
    total = sum(int(candidates[i]["csv_bytes"]) + int(candidates[i]["xml_bytes"]) for i in picks)
    print(f"candidates={n} picked={len(picks)} indices={picks} bytes={total}")


# --------------------------------------------------------------------------
# validation (download.sh, build.sh)
# --------------------------------------------------------------------------
def load_sources(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def _text(elem, tag: str) -> str:
    child = elem.find(PDS_NS + tag)
    if child is None or child.text is None:
        raise ValueError(f"label: missing <{tag}>")
    return child.text.strip()


def parse_label(xml_bytes: bytes, csv_filename: str) -> dict:
    """Validate the PDS4 label and return table layout facts."""
    root = ET.fromstring(xml_bytes)
    areas = root.findall(PDS_NS + "File_Area_Observational")
    if len(areas) != 1:
        raise ValueError("label: expected one File_Area_Observational")
    area = areas[0]
    if _text(area.find(PDS_NS + "File"), "file_name") != csv_filename:
        raise ValueError("label: file_name mismatch")
    tables = area.findall(PDS_NS + "Table_Delimited")
    if len(tables) != 1:
        raise ValueError("label: expected one Table_Delimited")
    t = tables[0]
    tname = _text(t, "name").upper()
    if "HISTOGRAM NORMAL A" not in tname:
        raise ValueError(f"label: table is not a detector-A normal histogram: {tname}")
    if _text(t, "field_delimiter") != "Comma" or _text(t, "record_delimiter") != "Carriage-Return Line-Feed":
        raise ValueError("label: unexpected delimiters")
    offset = int(_text(t, "offset"))
    records = int(_text(t, "records"))
    rec = t.find(PDS_NS + "Record_Delimited")
    nfields = int(_text(rec, "fields"))
    ngroups = int(_text(rec, "groups"))
    fields = rec.findall(PDS_NS + "Field_Delimited")
    groups = rec.findall(PDS_NS + "Group_Field_Delimited")
    if ngroups == 1 and nfields == 15 and len(fields) == 15 and len(groups) == 1:
        g = groups[0]
        gf = g.findall(PDS_NS + "Field_Delimited")
        if (int(_text(g, "repetitions")) != CHANNELS or int(_text(g, "fields")) != 1 or len(gf) != 1
                or _text(gf[0], "name") != "HISTOGRAM" or _text(gf[0], "data_type") != "ASCII_Integer"):
            raise ValueError("label: HISTOGRAM group is not 4096 x ASCII_Integer")
        style = "group"
    elif ngroups == 0 and nfields == 15 + CHANNELS and len(fields) == nfields and not groups:
        for i in range(CHANNELS):
            f = fields[15 + i]
            if (_text(f, "name").lower() != f"channel_{i + 1}" or int(_text(f, "field_number")) != 16 + i
                    or _text(f, "data_type") != "ASCII_Integer"):
                raise ValueError(f"label: channel field {i + 1} malformed")
        style = "fields"
    else:
        raise ValueError(f"label: unexpected record layout fields={nfields} groups={ngroups}")
    names = [_text(f, "name").upper() for f in fields[:15]]
    if names[:2] != ["SCLK", "PMC"] or "LIVE_TIME" not in names:
        raise ValueError(f"label: unexpected leading fields {names[:3]}")
    return {"offset": offset, "records": records, "label_style": style}


def check_csv_structure(csv_bytes: bytes, label: dict) -> dict:
    """Header names, row count and field counts against the label."""
    if csv_bytes[:1] == b"<" or b"<html" in csv_bytes[:200].lower():
        raise ValueError("csv: HTML payload")
    nl = csv_bytes.find(b"\r\n")
    if nl < 0:
        raise ValueError("csv: no CRLF header line")
    if nl + 2 != label["offset"]:
        raise ValueError(f"csv: header length {nl + 2} != label offset {label['offset']}")
    header = csv_bytes[:nl].decode("ascii").split(",")
    if len(header) != 15 + CHANNELS:
        raise ValueError(f"csv: {len(header)} header fields")
    pos = {name: i for i, name in enumerate(header)}
    try:
        channel_idx = [pos[f"channel_{i}"] for i in range(1, CHANNELS + 1)]
    except KeyError as e:
        raise ValueError(f"csv: missing header column {e}") from None
    for key in ("SCLK", "PMC", "live_time"):
        if key not in pos:
            raise ValueError(f"csv: missing {key}")
    body = csv_bytes[nl + 2:]
    if not body.endswith(b"\r\n"):
        raise ValueError("csv: truncated last record")
    lines = body[:-2].split(b"\r\n") if body else []
    if len(lines) != label["records"]:
        raise ValueError(f"csv: {len(lines)} rows != label records {label['records']}")
    for k, line in enumerate(lines):
        if line.count(b",") != len(header) - 1:
            raise ValueError(f"csv: row {k} has {line.count(b',') + 1} fields")
    return {"rows": len(lines), "channel_idx": channel_idx, "pos": pos}


def check_product(csv_bytes: bytes, xml_bytes: bytes, row: dict) -> dict:
    if len(csv_bytes) != int(row["csv_bytes"]) or hashlib.md5(csv_bytes).hexdigest() != row["csv_md5"]:
        raise ValueError("csv size/md5 mismatch")
    if len(xml_bytes) != int(row["xml_bytes"]) or hashlib.md5(xml_bytes).hexdigest() != row["xml_md5"]:
        raise ValueError("xml size/md5 mismatch")
    label = parse_label(xml_bytes, row["csv_filename"])
    st = check_csv_structure(csv_bytes, label)
    return {**label, "rows": st["rows"]}


def cmd_check(args: argparse.Namespace) -> None:
    rows = load_sources(Path(args.sources))
    ddir = Path(args.download_dir)
    records = []
    for r in rows:
        c = (ddir / r["csv_filename"]).read_bytes()
        x = (ddir / r["xml_filename"]).read_bytes()
        try:
            info = check_product(c, x, r)
        except (ValueError, ET.ParseError, UnicodeDecodeError) as e:
            raise SystemExit(f"{r['csv_filename']}: {e}")
        records.append({"csv_filename": r["csv_filename"], "rows": info["rows"],
                        "label_style": info["label_style"], "csv_md5": r["csv_md5"],
                        "csv_sha256": hashlib.sha256(c).hexdigest()})
        print(f"valid {r['csv_filename']} rows={info['rows']} label={info['label_style']}")
    inv = {"candidate_id": DATASET_ID, "products": len(records),
           "rows": sum(x["rows"] for x in records),
           "sources_sha256": hashlib.sha256(Path(args.sources).read_bytes()).hexdigest(),
           "records": records}
    (ddir / "download_inventory.json").write_text(json.dumps(inv, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"validated_products={inv['products']} rows={inv['rows']}")


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------
def decode_product(csv_bytes: bytes, xml_bytes: bytes, row: dict):
    """Return (spectra, meta, reject_reason). spectra: list of array('H')."""
    info = check_product(csv_bytes, xml_bytes, row)
    label = parse_label(xml_bytes, row["csv_filename"])
    st = check_csv_structure(csv_bytes, label)
    idx = st["channel_idx"]
    pos = st["pos"]
    text = csv_bytes.decode("ascii")
    reader = csv.reader(text.splitlines()[1:])
    spectra, meta = [], []
    for k, rec in enumerate(reader):
        vals = []
        for i in idx:
            s = rec[i]
            if not (s.isascii() and s.isdigit()):
                return None, None, f"row {k} channel value {s!r} is not a non-negative ASCII integer"
            v = int(s)
            if v > U16_MAX:
                return None, None, f"row {k} channel value {v} exceeds 65535"
            vals.append(v)
        spectra.append(array.array("H", vals))
        meta.append({"row": k, "sclk": int(rec[pos["SCLK"]]), "pmc": int(rec[pos["PMC"]]),
                     "live_time": float(rec[pos["live_time"]])})
    if len(spectra) != info["rows"]:
        raise ValueError("row count drift")
    return spectra, meta, None


def cmd_build(args: argparse.Namespace) -> None:
    rows = load_sources(Path(args.sources))
    ddir = Path(args.download_dir)
    sdir = Path(args.samples_dir)
    root = Path(args.data_root).resolve()
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    if sdir.exists():
        for old in sorted(sdir.rglob("*.bin")):
            old.unlink()
        for d in sorted((d for d in sdir.iterdir() if d.is_dir()), reverse=True):
            if not any(d.iterdir()):
                d.rmdir()
    sdir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    rejected_products, dropped_rows, products = [], [], []
    n_samples = n_bytes = 0
    zero_total = value_total = 0
    gmax = 0
    with open(index_path, "w", encoding="utf-8") as idx:
        for r in rows:
            c = (ddir / r["csv_filename"]).read_bytes()
            x = (ddir / r["xml_filename"]).read_bytes()
            spectra, meta, reason = decode_product(c, x, r)
            if reason:
                rejected_products.append({"csv_filename": r["csv_filename"], "reason": reason})
                print(f"REJECT product {r['csv_filename']}: {reason}")
                continue
            stem = r["csv_filename"][:-4]
            pdir = sdir / stem
            kept = 0
            for spec, m in zip(spectra, meta):
                lo, hi = min(spec), max(spec)
                if lo == hi:
                    dropped_rows.append({"csv_filename": r["csv_filename"], "row": m["row"],
                                         "pmc": m["pmc"], "reason": f"constant spectrum (all {lo})"})
                    print(f"DROP row {r['csv_filename']} row={m['row']} pmc={m['pmc']}: constant {lo}")
                    continue
                total = sum(spec)
                if total < MIN_TOTAL_COUNTS:
                    dropped_rows.append({"csv_filename": r["csv_filename"], "row": m["row"], "pmc": m["pmc"],
                                         "reason": f"dark/tube-off reading ({total} counts < {MIN_TOTAL_COUNTS})"})
                    print(f"DROP row {r['csv_filename']} row={m['row']} pmc={m['pmc']}: {total} counts")
                    continue
                if sys.byteorder != "little":
                    spec.byteswap()
                out = pdir / f"row{m['row']:05d}_pmc{m['pmc']:05d}.bin"
                pdir.mkdir(parents=True, exist_ok=True)
                out.write_bytes(spec.tobytes())
                zeros = spec.count(0)
                zero_total += zeros
                value_total += CHANNELS
                gmax = max(gmax, hi)
                idx.write(json.dumps({
                    "dataset_id": DATASET_ID, "series_id": SERIES_ID,
                    "sample_path": out.resolve().relative_to(root).as_posix(),
                    "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
                    "element_size_bytes": 2, "sample_size_bytes": 2 * CHANNELS, "value_count": CHANNELS,
                    "source_product": r["csv_filename"], "sol": int(r["sol"]), "row": m["row"],
                    "sclk": m["sclk"], "pmc": m["pmc"], "live_time_s": m["live_time"],
                    "min": lo, "max": hi, "zero_fraction": round(zeros / CHANNELS, 6),
                }, sort_keys=True) + "\n")
                kept += 1
                n_samples += 1
                n_bytes += 2 * CHANNELS
            products.append({"csv_filename": r["csv_filename"], "rows": len(spectra), "kept": kept})
            print(f"built {r['csv_filename']} rows={len(spectra)} kept={kept}")
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "products_pinned": len(rows),
        "products_used": len(products), "products_with_samples": sum(1 for p in products if p["kept"]), "rejected_products": rejected_products,
        "dropped_rows": dropped_rows, "sample_count": n_samples, "total_size_bytes": n_bytes,
        "max_value": gmax, "zero_fraction": round(zero_total / value_total, 6) if value_total else None,
        "products": products,
    }
    stats_path.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"samples={n_samples} bytes={n_bytes} products_used={len(products)} "
          f"products_with_samples={summary['products_with_samples']} "
          f"rejected_products={len(rejected_products)} dropped_rows={len(dropped_rows)} "
          f"max={gmax} zero_fraction={summary['zero_fraction']}")
    if n_samples == 0:
        raise SystemExit("no samples built")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select")
    s.add_argument("--listing-dir", required=True)
    s.add_argument("--md5", required=True)
    s.add_argument("--count", type=int, required=True)
    s.add_argument("--expect-candidates", type=int, required=True)
    s.add_argument("--out", required=True)
    s.set_defaults(func=cmd_select)
    c = sub.add_parser("check")
    c.add_argument("--sources", required=True)
    c.add_argument("--download-dir", required=True)
    c.set_defaults(func=cmd_check)
    b = sub.add_parser("build")
    for k in ("--sources", "--download-dir", "--samples-dir", "--index", "--stats", "--data-root"):
        b.add_argument(k, required=True)
    b.set_defaults(func=cmd_build)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
