#!/usr/bin/env python3
"""Resolve files.tsv for nasa_pds_juno_uvs_edr_analog_count_rate_i32.

Documentation of how the pinned inventory was produced (run by discover.sh,
not by the pipeline).  Inputs:
  --listing  TSV of (orbit_dir, fit_name) scraped from the jnouvs_2001/DATA/
             directory listings
  --labels   directory holding the detached PDS3 .LBL of every selected product
  --probes   optional directory of range-fetched analog tables (<product>.bin,
             table bytes only) whose SHA-256 is recorded as a spot pin
Selection: every perijove observation product UVS_ENG_<sclk>_<yyyyddd>_PnnOBS_V01
(one per perijove pass).  Approach (APnOBS), synoptic (SY), calibration (CA),
raster (RA) and cruise products are not selected.
"""
import argparse
import hashlib
import os
import re
import sys

RECORD = 2880
NAME_RE = re.compile(r"^UVS_ENG_(\d{9})_(\d{7})_P(\d{2})OBS_V01\.FIT$")


def label_fields(text):
    out = {}
    m = re.search(r'\^ANALOG_COUNT_RATE_HEADER\s*=\s*\(\s*"([^"]+)"\s*,\s*(\d+)\s*\)', text)
    out["header_file"], out["header_record"] = (m.group(1), int(m.group(2))) if m else (None, None)
    m = re.search(r'\^ANALOG_COUNT_RATE_TABLE\s*=\s*\(\s*"([^"]+)"\s*,\s*(\d+)\s*\)', text)
    out["table_file"], out["table_record"] = (m.group(1), int(m.group(2))) if m else (None, None)
    o = re.search(r"OBJECT\s*=\s*ANALOG_COUNT_RATE_TABLE(.*?)END_OBJECT\s*=\s*ANALOG_COUNT_RATE_TABLE", text, re.S)
    if not o:
        raise ValueError("no ANALOG_COUNT_RATE_TABLE object")
    body = o.group(1)
    out["rows"] = int(re.search(r"^\s*ROWS\s*=\s*(\d+)", body, re.M).group(1))
    out["row_bytes"] = int(re.search(r"^\s*ROW_BYTES\s*=\s*(\d+)", body, re.M).group(1))
    out["columns"] = re.findall(r'NAME\s*=\s*"([^"]+)"', body)
    for key in ("PRODUCT_ID", "MD5_CHECKSUM", "START_TIME", "STOP_TIME", "RECORD_BYTES"):
        m = re.search(r"^" + key + r'\s*=\s*"?([^"\r\n]*?)"?\s*(/\*.*)?$', text, re.M)
        out[key] = m.group(1).strip() if m else ""
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--listing", required=True)
    ap.add_argument("--labels", required=True)
    ap.add_argument("--probes", default="")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    rows = []
    for line in open(a.listing, encoding="ascii"):
        parts = line.rstrip("\n").split("\t")
        if len(parts) < 2:
            continue
        orbit_dir, fit = parts[0], parts[1]
        m = NAME_RE.match(fit)
        if not m or not orbit_dir.startswith("ORBIT-"):
            continue
        product = fit[:-4]
        lbl_path = os.path.join(a.labels, product + ".LBL")
        raw = open(lbl_path, "rb").read()
        f = label_fields(raw.decode("ascii", "replace"))
        if f["table_file"] != fit or f["header_file"] != fit:
            raise SystemExit(f"{product}: pointer file mismatch")
        if f["header_record"] + 1 != f["table_record"]:
            raise SystemExit(f"{product}: header record does not precede table")
        if f["row_bytes"] != 12 or f["columns"] != ["SCLK_TIME", "COUNT_RATE"] or f["RECORD_BYTES"] != str(RECORD):
            raise SystemExit(f"{product}: unexpected analog table layout {f}")
        if f["PRODUCT_ID"] != fit:
            raise SystemExit(f"{product}: PRODUCT_ID {f['PRODUCT_ID']}")
        probe = "-"  # no probe pin (a trailing empty field would be trailing whitespace)
        if a.probes:
            pp = os.path.join(a.probes, product + ".bin")
            if os.path.isfile(pp):
                data = open(pp, "rb").read()
                if len(data) != f["rows"] * 12:
                    raise SystemExit(f"{product}: probe size mismatch")
                probe = hashlib.sha256(data).hexdigest()
        rows.append([
            orbit_dir, product, m.group(3), str(f["header_record"]), str(f["table_record"]), str(f["rows"]),
            str(RECORD + 12 * f["rows"]), str(len(raw)), hashlib.sha256(raw).hexdigest(), f["MD5_CHECKSUM"],
            f["START_TIME"], f["STOP_TIME"], probe,
        ])
    rows.sort(key=lambda r: int(r[2]))
    if len({r[2] for r in rows}) != len(rows):
        raise SystemExit("duplicate perijove numbers")
    header = ["orbit_dir", "product", "perijove", "analog_header_record", "analog_table_record", "rows",
              "slice_bytes", "label_bytes", "label_sha256", "fits_md5_full_file", "start_time", "stop_time",
              "probe_table_sha256"]
    with open(a.out, "w", encoding="ascii") as fh:
        fh.write("\t".join(header) + "\n")
        for r in rows:
            fh.write("\t".join(r) + "\n")
    print(f"products={len(rows)} rows={sum(int(r[5]) for r in rows)} slice_bytes={sum(int(r[6]) for r in rows)} "
          f"label_bytes={sum(int(r[7]) for r in rows)}", file=sys.stderr)


if __name__ == "__main__":
    main()
