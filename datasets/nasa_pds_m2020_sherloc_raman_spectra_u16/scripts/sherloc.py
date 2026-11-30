#!/usr/bin/env python3
"""Mars 2020 SHERLOC ERA (raw active-frame science spectra) helpers.

Pure standard library. Network I/O is done by curl in discover.sh and
download.sh; this module only parses what curl fetched.

An ERA product is a PDS4 delimited-text CSV (CRLF records) with many
sections: state-of-health tables first, then three sections
``ACTIVE_SPECTRA_REGION_n:`` (n = 1, 2, 3), each followed by a header line
``Rn_Channel_0,...,Rn_Channel_2147`` and one line of 2148 comma-separated
ASCII integers per laser point. The detached PDS4 label (.xml) declares each
region as a Table_Delimited with ``offset`` (byte offset of the first data
record), ``records`` (laser points) and a 2148-repetition ASCII_Integer group.

Subcommands:
  select  bundle MD5 manifest + per-sol listings -> selection plan
  pin     selection plan + fetched labels -> sources.tsv
  check   validate downloaded CSV/XML pairs against sources.tsv
  build   decode the three regions into raw little-endian uint16 samples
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
from collections import defaultdict
from pathlib import Path

DATASET_ID = "nasa_pds_m2020_sherloc_raman_spectra_u16"
BASE_URL = "https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_sherloc/data_raw"
CHANNELS = 2148
REGIONS = (1, 2, 3)
SERIES = {n: f"sherloc_era_region{n}_counts_u16" for n in REGIONS}
MAX_CSV_BYTES = 10_000_000  # excludes the 1296-point detail maps (10-38 MB each)
U16_MAX = 65535
MIN_DISTINCT = 64  # quality policy: a region sample with fewer distinct values is dropped
NAME_RE = re.compile(r"SS__(\d{4})_\d{10}_\d{3}ERA__\w{17,40}_J\d\d\.CSV")
PDS_NS = "{http://pds.nasa.gov/pds4/pds/v1}"

SOURCES_FIELDS = [
    "ordinal", "sol", "product", "csv_url", "csv_bytes", "csv_md5", "xml_url", "xml_bytes", "xml_md5",
    "r1_records", "r1_offset", "r2_records", "r2_offset", "r3_records", "r3_offset",
]


# --------------------------------------------------------------------------- discovery
def era_from_md5(text: str) -> dict:
    """Return {csv_name: {sol, csv_md5, xml_md5}} for every data_raw ERA product."""
    csvs, xmls = {}, {}
    for line in text.splitlines():
        m = re.fullmatch(r"([0-9A-Fa-f]{32})\s+data_raw\\(sol_\d{5})\\([^\\]+)", line.strip())
        if not m:
            continue
        md5, sol, name = m.group(1).lower(), m.group(2), m.group(3)
        if "ERA__" not in name:
            continue
        if name.endswith(".CSV"):
            if not NAME_RE.fullmatch(name):
                raise ValueError(f"unexpected ERA name {name}")
            csvs[name] = (sol, md5)
        elif name.endswith(".xml"):
            xmls[name] = md5
    out = {}
    for name, (sol, md5) in csvs.items():
        xml = name[:-4] + ".xml"
        if xml not in xmls:
            raise ValueError(f"no label MD5 for {name}")
        if int(sol[4:]) != int(NAME_RE.fullmatch(name).group(1)):
            raise ValueError(f"sol directory / file name mismatch for {name}")
        out[name] = {"sol": sol, "csv_md5": md5, "xml_md5": xmls[xml]}
    return out


def listing_sizes(text: str) -> dict:
    """Parse an IIS directory listing: {file name: size in bytes}."""
    sizes = {}
    for m in re.finditer(r"(\d+)\s*<A HREF=\"[^\"]*/([^\"/]+)\">", text, re.I):
        sizes[html.unescape(m.group(2))] = int(m.group(1))
    return sizes


def cmd_select(a):
    era = era_from_md5(Path(a.md5).read_text(encoding="latin-1"))
    by_sol = defaultdict(list)
    for name, info in era.items():
        by_sol[info["sol"]].append(name)
    plan, n_total, n_big = [], 0, 0
    for sol in sorted(by_sol):
        sizes = listing_sizes((Path(a.listings) / f"{sol}.html").read_text(encoding="latin-1"))
        kept = []
        for name in sorted(by_sol[sol]):
            n_total += 1
            xml = name[:-4] + ".xml"
            if name not in sizes or xml not in sizes:
                raise SystemExit(f"{sol}/{name}: missing from directory listing")
            if sizes[name] > MAX_CSV_BYTES:
                n_big += 1
                continue
            kept.append((name, sizes[name], sizes[xml]))
        if not kept:
            continue
        name, cbytes, xbytes = kept[len(kept) // 2]  # middle product of the sol, in file-name order
        plan.append({"sol": sol, "product": name[:-4], "csv_bytes": cbytes, "xml_bytes": xbytes, **era[name]})
    with open(a.out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["sol", "product", "csv_bytes", "csv_md5", "xml_bytes", "xml_md5"],
                           delimiter="\t", lineterminator="\n")
        w.writeheader()
        for r in plan:
            w.writerow({k: r[k] for k in w.fieldnames})
    print(f"era_products={n_total} sols={len(by_sol)} over_size_cap={n_big} selected={len(plan)} "
          f"selected_csv_bytes={sum(r['csv_bytes'] for r in plan)}")


# --------------------------------------------------------------------------- label
def parse_label(raw: bytes, csv_name: str) -> dict:
    """Validate the PDS4 label of an ERA product; return {region: (records, offset)}."""
    root = ET.fromstring(raw)
    fao = root.find(f"{PDS_NS}File_Area_Observational")
    if fao is None:
        raise ValueError("no File_Area_Observational")
    fname = fao.findtext(f"{PDS_NS}File/{PDS_NS}file_name")
    if fname != csv_name:
        raise ValueError(f"label file_name {fname!r} != {csv_name!r}")
    title = root.findtext(f"{PDS_NS}Identification_Area/{PDS_NS}title") or ""
    if "SHERLOC_SPEC ERA" not in title:
        raise ValueError(f"label title is not a SHERLOC_SPEC ERA product: {title!r}")
    out = {}
    for t in fao.findall(f"{PDS_NS}Table_Delimited"):
        name = t.findtext(f"{PDS_NS}name") or ""
        m = re.fullmatch(r"ACTIVE SPECTRA REGION (\d)", name)
        if not m:
            continue
        n = int(m.group(1))
        rd = t.find(f"{PDS_NS}Record_Delimited")
        checks = {
            "record_delimiter": (t.findtext(f"{PDS_NS}record_delimiter"), "Carriage-Return Line-Feed"),
            "field_delimiter": (t.findtext(f"{PDS_NS}field_delimiter"), "Comma"),
        }
        if rd is not None and rd.findtext(f"{PDS_NS}groups") == "1":
            # current labels: one Group_Field_Delimited of 2148 repetitions
            g = rd.find(f"{PDS_NS}Group_Field_Delimited")
            checks.update({
                "fields": (rd.findtext(f"{PDS_NS}fields"), "0"),
                "repetitions": (g.findtext(f"{PDS_NS}repetitions") if g is not None else None, str(CHANNELS)),
                "field_name": (g.findtext(f"{PDS_NS}Field_Delimited/{PDS_NS}name") if g is not None else None,
                               f"R{n}_CHANNEL"),
                "data_type": (g.findtext(f"{PDS_NS}Field_Delimited/{PDS_NS}data_type") if g is not None else None,
                              "ASCII_Integer"),
            })
        elif rd is not None and rd.findtext(f"{PDS_NS}groups") == "0":
            # early labels (sols 11-~30): 2148 explicit Field_Delimited R{n}_CHANNEL_i
            fl = rd.findall(f"{PDS_NS}Field_Delimited")
            names = [x.findtext(f"{PDS_NS}name") for x in fl]
            types = {x.findtext(f"{PDS_NS}data_type") for x in fl}
            checks.update({
                "fields": (rd.findtext(f"{PDS_NS}fields"), str(CHANNELS)),
                "field_names": (names == [f"R{n}_CHANNEL_{i}" for i in range(CHANNELS)], True),
                "data_type": (types, {"ASCII_Integer"}),
            })
        else:
            raise ValueError(f"region {n}: unexpected Record_Delimited layout")
        for k, (got, want) in checks.items():
            if got != want:
                raise ValueError(f"region {n} {k} = {got!r}, expected {want!r}")
        off = t.find(f"{PDS_NS}offset")
        if off is None or off.get("unit") != "byte":
            raise ValueError(f"region {n} offset missing or not in bytes")
        out[n] = (int(t.findtext(f"{PDS_NS}records")), int(off.text))
    if sorted(out) != list(REGIONS):
        raise ValueError(f"expected ACTIVE SPECTRA REGION 1-3, got {sorted(out)}")
    return out


def cmd_pin(a):
    plan = list(csv.DictReader(open(a.plan, encoding="utf-8", newline=""), delimiter="\t"))
    rows = []
    for i, r in enumerate(plan, 1):
        name = r["product"] + ".CSV"
        raw = (Path(a.labels) / (r["product"] + ".xml")).read_bytes()
        if len(raw) != int(r["xml_bytes"]) or hashlib.md5(raw).hexdigest() != r["xml_md5"]:
            raise SystemExit(f"{name}: fetched label does not match listing size / bundle MD5")
        lay = parse_label(raw, name)
        row = {"ordinal": i, "sol": int(r["sol"][4:]), "product": r["product"],
               "csv_url": f"{BASE_URL}/{r['sol']}/{name}", "csv_bytes": r["csv_bytes"], "csv_md5": r["csv_md5"],
               "xml_url": f"{BASE_URL}/{r['sol']}/{r['product']}.xml", "xml_bytes": r["xml_bytes"],
               "xml_md5": r["xml_md5"]}
        for n in REGIONS:
            row[f"r{n}_records"], row[f"r{n}_offset"] = lay[n]
        rows.append(row)
    with open(a.out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=SOURCES_FIELDS, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    pts = [int(r[f"r{n}_records"]) for r in rows for n in REGIONS]
    print(f"pinned={len(rows)} csv_bytes={sum(int(r['csv_bytes']) for r in rows)} "
          f"xml_bytes={sum(int(r['xml_bytes']) for r in rows)} region_points_total={sum(pts)} "
          f"min_points={min(pts)} max_points={max(pts)}")


# --------------------------------------------------------------------------- decode
def header_line(n: int) -> bytes:
    return ",".join(f"R{n}_Channel_{i}" for i in range(CHANNELS)).encode("ascii")


INT_LINE = re.compile(rb"\d+(?:,\d+)*")


def decode_region(raw: bytes, n: int, records: int, offset: int) -> array.array:
    """Decode region n using the label offset/records; strict structural checks."""
    if offset < 2 or raw[offset - 2:offset] != b"\r\n":
        raise ValueError(f"region {n}: label offset {offset} is not at a record start")
    prev_end = offset - 2
    hstart = raw.rfind(b"\r\n", 0, prev_end) + 2
    if raw[hstart:prev_end] != header_line(n):
        raise ValueError(f"region {n}: channel header line not found before offset")
    tstart = raw.rfind(b"\r\n", 0, hstart - 2) + 2
    if raw[tstart:hstart - 2] != f"ACTIVE_SPECTRA_REGION_{n}:".encode():
        raise ValueError(f"region {n}: section title line not found")
    out = array.array("H")
    pos = offset
    for k in range(records):
        end = raw.find(b"\r\n", pos)
        if end < 0:
            end = len(raw)
        line = raw[pos:end]
        if not INT_LINE.fullmatch(line):
            raise ValueError(f"region {n} record {k}: not a line of unsigned ASCII integers")
        vals = [int(t) for t in line.split(b",")]
        if len(vals) != CHANNELS:
            raise ValueError(f"region {n} record {k}: {len(vals)} values, expected {CHANNELS}")
        if max(vals) > U16_MAX:
            raise ValueError(f"region {n} record {k}: value {max(vals)} outside 0..65535")
        out.extend(vals)
        pos = end + 2
    # The label must cover the whole section: the next line may not be another spectrum.
    if pos < len(raw):
        end = raw.find(b"\r\n", pos)
        nxt = raw[pos:end if end >= 0 else len(raw)]
        if INT_LINE.fullmatch(nxt) and nxt.count(b",") == CHANNELS - 1:
            raise ValueError(f"region {n}: more spectrum lines than the label's {records} records")
    return out


def decode_product(raw: bytes, row: dict) -> dict:
    return {n: decode_region(raw, n, int(row[f"r{n}_records"]), int(row[f"r{n}_offset"])) for n in REGIONS}


def load_sources(path) -> list:
    return list(csv.DictReader(open(path, encoding="utf-8", newline=""), delimiter="\t"))


def cmd_check(a):
    rows = load_sources(a.sources)
    ddir = Path(a.download_dir)
    records = []
    for r in rows:
        csvp, xmlp = ddir / (r["product"] + ".CSV"), ddir / (r["product"] + ".xml")
        craw, xraw = csvp.read_bytes(), xmlp.read_bytes()
        for raw, size, md5, what in ((craw, r["csv_bytes"], r["csv_md5"], "CSV"),
                                     (xraw, r["xml_bytes"], r["xml_md5"], "xml")):
            if len(raw) != int(size) or hashlib.md5(raw).hexdigest() != md5:
                raise SystemExit(f"{r['product']}.{what}: size/MD5 mismatch")
        lay = parse_label(xraw, r["product"] + ".CSV")
        for n in REGIONS:
            if lay[n] != (int(r[f"r{n}_records"]), int(r[f"r{n}_offset"])):
                raise SystemExit(f"{r['product']}: region {n} layout differs from sources.tsv")
        try:
            dec = decode_product(craw, r)
        except ValueError as e:
            raise SystemExit(f"{r['product']}: {e}")
        records.append({"product": r["product"], "csv_sha256": hashlib.sha256(craw).hexdigest(),
                        "points": [len(dec[n]) // CHANNELS for n in REGIONS]})
    inv = {"candidate_id": DATASET_ID, "products": len(records),
           "csv_bytes": sum(int(r["csv_bytes"]) for r in rows), "xml_bytes": sum(int(r["xml_bytes"]) for r in rows),
           "sources_sha256": hashlib.sha256(Path(a.sources).read_bytes()).hexdigest(), "records": records}
    (ddir / "download_inventory.json").write_text(json.dumps(inv, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"validated_products={inv['products']} csv_bytes={inv['csv_bytes']} xml_bytes={inv['xml_bytes']}")


# --------------------------------------------------------------------------- build
def sample_stats(vals: array.array) -> dict:
    zeros = vals.count(0)
    rows = len(vals) // CHANNELS
    lead = 0
    while lead < CHANNELS and all(vals[k * CHANNELS + lead] == 0 for k in range(rows)):
        lead += 1
    return {"min": min(vals), "max": max(vals), "distinct": len(set(vals)),
            "zero_fraction": round(zeros / len(vals), 6), "leading_zero_channels": lead}


def cmd_build(a):
    rows = load_sources(a.sources)
    ddir, sdir, root = Path(a.download_dir), Path(a.samples_dir), Path(a.data_root)
    index_rows, dropped = [], []
    for n in REGIONS:
        d = sdir / SERIES[n]
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*.bin"):
            old.unlink()
    for r in rows:
        raw = (ddir / (r["product"] + ".CSV")).read_bytes()
        if len(raw) != int(r["csv_bytes"]) or hashlib.md5(raw).hexdigest() != r["csv_md5"]:
            raise SystemExit(f"{r['product']}: local CSV does not match pinned size/MD5 (re-run download.sh)")
        dec = decode_product(raw, r)
        for n in REGIONS:
            vals = dec[n]
            if not vals:
                dropped.append({"product": r["product"], "region": n, "reason": "zero_records"})
                continue
            st = sample_stats(vals)
            if st["distinct"] < MIN_DISTINCT:
                dropped.append({"product": r["product"], "region": n, "reason": f"distinct={st['distinct']}"})
                continue
            if sys.byteorder != "little":
                vals.byteswap()
            data = vals.tobytes()
            path = sdir / SERIES[n] / f"{int(r['ordinal']):03d}_{r['product'].lower()}.bin"
            path.write_bytes(data)
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES[n],
                "sample_path": str(path.relative_to(root)),
                "numeric_kind": "uint", "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                "sample_size_bytes": len(data), "value_count": len(data) // 2,
                "shape": [len(data) // 2 // CHANNELS, CHANNELS], "axes": ["laser_point", "ccd_channel"],
                "ordinal": int(r["ordinal"]), "sol": int(r["sol"]), "product": r["product"], "region": n,
                "sha256": hashlib.sha256(data).hexdigest(), **st,
            })
    ip = Path(a.index)
    ip.parent.mkdir(parents=True, exist_ok=True)
    with open(ip, "w", encoding="utf-8") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {"candidate_id": DATASET_ID, "products": len(rows), "samples": len(index_rows), "dropped": dropped,
               "series": {}}
    for n in REGIONS:
        s = [x for x in index_rows if x["region"] == n]
        vc = sum(x["value_count"] for x in s)
        summary["series"][SERIES[n]] = {
            "sample_count": len(s), "total_size_bytes": sum(x["sample_size_bytes"] for x in s), "value_count": vc,
            "points_total": sum(x["shape"][0] for x in s),
            "min": min(x["min"] for x in s), "max": max(x["max"] for x in s),
            "zero_fraction": round(sum(x["zero_fraction"] * x["value_count"] for x in s) / vc, 6),
            "leading_zero_channels_median": sorted(x["leading_zero_channels"] for x in s)[len(s) // 2],
            "leading_zero_channels_max": max(x["leading_zero_channels"] for x in s),
        }
    sp = Path(a.stats)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    for sid, s in summary["series"].items():
        print(f"{sid}: samples={s['sample_count']} bytes={s['total_size_bytes']} points={s['points_total']} "
              f"range={s['min']}..{s['max']} zero_fraction={s['zero_fraction']} "
              f"leading_zero_channels median={s['leading_zero_channels_median']} max={s['leading_zero_channels_max']}")
    print(f"samples={len(index_rows)} dropped={len(dropped)}")


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("select"); s.add_argument("--md5"); s.add_argument("--listings"); s.add_argument("--out")
    s = sub.add_parser("pin"); s.add_argument("--plan"); s.add_argument("--labels"); s.add_argument("--out")
    s = sub.add_parser("check"); s.add_argument("--sources"); s.add_argument("--download-dir")
    s = sub.add_parser("build")
    for k in ("--sources", "--download-dir", "--samples-dir", "--index", "--stats", "--data-root"):
        s.add_argument(k, required=True)
    a = p.parse_args()
    {"select": cmd_select, "pin": cmd_pin, "check": cmd_check, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
