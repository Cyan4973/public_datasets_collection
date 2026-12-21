#!/usr/bin/env python3
"""AMPds2 apparent-power-factor (APF) helper: payload checks and build.

Subcommands
  selftest
  check-metadata <version_json> <sources.tsv>
  check-ddi <ddi.xml> <meter> <sources.tsv>
  check-subset <subset.tab> <meter> <sources.tsv>
  build <sources.tsv> <download_dir> <data_root> <dataset_id> <series_id>

The subset file is the Dataverse column-subset response
/api/access/datafile/<file_id>?variables=<apf_var_id>: a header line "APF"
followed by exactly case_qnty lines, one decimal value per line, in the
stored row order (unix_ts ascending). Each value must be finite, on the
0.01 lattice and inside [0, 1]; it is stored as uint8 round(x * 100).
Empty, NaN or malformed lines are fatal (no filling).

Content pin: the DDI of every datafile carries a Universal Numeric
Fingerprint (UNF v6) of the APF variable. Subset files are generated on the
fly, so there is no static checksum; instead the UNF of the downloaded
column is recomputed and must equal the pinned UNF in sources.tsv, and the
column mean must equal the DDI mean.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import json
import math
import os
import sys
import xml.etree.ElementTree as ET

DDI_NS = {"d": "http://www.icpsr.umich.edu/DDI"}
PIN_VERSION = (3, 1)
LICENSE_MARKERS = ("creativecommons.org/licenses/by/4.0", "Makonin", "160037")


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def load_sources(path: str) -> dict:
    with open(path, newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    out = {r["meter"]: r for r in rows}
    if len(out) != len(rows) or len(out) != 21:
        fail(f"{path}: expected 21 distinct meters, got {len(rows)} rows / {len(out)} meters")
    return out


# ---------------------------------------------------------------- UNF v6 --
def unf6_token(x: float) -> str:
    """UNF v6 normalisation of one numeric value at 7 significant digits.

    Zero is '+0.e+'; a zero exponent is written 'e+' (no digit); trailing
    zeros of the mantissa are removed. Matches the Dataverse implementation
    (validated against the DDI fingerprint of Electricity_HPE.tab APF).
    """
    if not math.isfinite(x):
        fail(f"non-finite value {x!r} in UNF")
    if x == 0.0:
        return "+0.e+" if math.copysign(1.0, x) > 0 else "-0.e+"
    s = "%+.6e" % x
    mant, exp = s.split("e")
    sign = mant[0]
    digits = mant[1:].replace(".", "").rstrip("0")
    e = int(exp)
    es = ("+" if e >= 0 else "-") + (str(abs(e)) if e != 0 else "")
    return f"{sign}{digits[0]}.{digits[1:]}e{es}"


def unf6(values) -> str:
    h = hashlib.sha256()
    for x in values:
        h.update(unf6_token(x).encode("ascii") + b"\n\0")
    return "UNF:6:" + base64.b64encode(h.digest()[:16]).decode("ascii")


# --------------------------------------------------------------- parsing --
def parse_subset(path: str, case_qnty: int):
    """Return (floats, uint8 bytes). Fatal on any policy violation."""
    with open(path, "rb") as fh:
        raw = fh.read()
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError:
        fail(f"{path}: non-ASCII bytes in subset payload")
    if not text.endswith("\n"):
        fail(f"{path}: payload does not end with a newline (truncated?)")
    lines = text[:-1].split("\n")
    if lines[0].strip("\r") != "APF":
        fail(f"{path}: header is {lines[0][:40]!r}, expected 'APF'")
    body = lines[1:]
    if len(body) != case_qnty:
        fail(f"{path}: {len(body)} value lines, expected exactly {case_qnty}")
    floats = []
    out = bytearray(len(body))
    for i, s in enumerate(body):
        s = s.strip("\r")
        if s == "":
            fail(f"{path}: empty value at row {i + 1}")
        try:
            x = float(s)
        except ValueError:
            fail(f"{path}: unparsable value {s[:30]!r} at row {i + 1}")
        if not math.isfinite(x):
            fail(f"{path}: non-finite value {s!r} at row {i + 1}")
        y = x * 100.0
        v = round(y)
        if abs(y - v) > 1e-6:
            fail(f"{path}: value {s!r} at row {i + 1} is off the 0.01 lattice")
        if not 0 <= v <= 100:
            fail(f"{path}: value {s!r} at row {i + 1} outside [0, 1]")
        floats.append(x)
        out[i] = v
    return floats, bytes(out)


def check_subset(path: str, meter: str, sources: dict) -> bytes:
    src = sources[meter]
    n = int(src["case_qnty"])
    floats, data = parse_subset(path, n)
    got = unf6(floats)
    if got != src["apf_unf"]:
        fail(f"{path}: UNF {got} != pinned DDI UNF {src['apf_unf']} for {meter}")
    mean = sum(data) / 100.0 / n
    if abs(mean - float(src["ddi_mean"])) > 1e-9:
        fail(f"{path}: mean {mean!r} != DDI mean {src['ddi_mean']}")
    vmin, vmax = min(data), max(data)
    if abs(vmin - round(float(src["ddi_min"]) * 100)) or abs(vmax - round(float(src["ddi_max"]) * 100)):
        fail(f"{path}: min/max {vmin}/{vmax} != DDI {src['ddi_min']}/{src['ddi_max']}")
    print(f"  ok {meter}: rows={n} unf={got} mean={mean:.6f} min={vmin} max={vmax}")
    return data


# ----------------------------------------------------------- metadata ----
def check_metadata(path: str, sources_path: str) -> None:
    sources = load_sources(sources_path)
    with open(path) as fh:
        d = json.load(fh)["data"]
    if (d.get("versionNumber"), d.get("versionMinorNumber")) != PIN_VERSION:
        fail(f"version {d.get('versionNumber')}.{d.get('versionMinorNumber')} != pinned 3.1")
    if d.get("versionState") != "RELEASED":
        fail(f"versionState {d.get('versionState')}")
    terms = d.get("termsOfUse") or ""
    lic = d.get("license") or {}
    lic_text = terms + " " + json.dumps(lic)
    for marker in LICENSE_MARKERS:
        if marker not in lic_text:
            fail(f"license/terms text lacks {marker!r}: {lic_text[:200]!r}")
    by_id = {f["dataFile"]["id"]: f for f in d["files"]}
    for meter, src in sorted(sources.items()):
        f = by_id.get(int(src["file_id"]))
        if f is None:
            fail(f"datafile {src['file_id']} ({meter}) not in version 3.1")
        if f.get("label") != src["filename"]:
            fail(f"datafile {src['file_id']} label {f.get('label')!r} != {src['filename']}")
        if f.get("restricted"):
            fail(f"datafile {src['file_id']} is restricted")
        if not f["dataFile"].get("tabularData"):
            fail(f"datafile {src['file_id']} is not ingested tabular data (no column subsetting)")
    print(f"  ok metadata: version 3.1 RELEASED, CC BY 4.0 terms, 21 unrestricted tabular meter files")


def check_ddi(path: str, meter: str, sources_path: str) -> None:
    src = load_sources(sources_path)[meter]
    root = ET.parse(path).getroot()
    fd = root.find(".//d:fileDscr", DDI_NS)
    if fd is None or fd.get("ID") != "f" + src["file_id"]:
        fail(f"{path}: fileDscr ID {fd.get('ID') if fd is not None else None} != f{src['file_id']}")
    name = root.findtext(".//d:fileName", namespaces=DDI_NS)
    if name != src["filename"]:
        fail(f"{path}: fileName {name!r} != {src['filename']}")
    cq = root.findtext(".//d:caseQnty", namespaces=DDI_NS)
    if cq != src["case_qnty"]:
        fail(f"{path}: caseQnty {cq} != {src['case_qnty']}")
    var = None
    for v in root.findall(".//d:var", DDI_NS):
        if v.get("ID") == src["apf_var_id"]:
            var = v
    if var is None or var.get("name") != "APF":
        fail(f"{path}: variable {src['apf_var_id']} missing or not named APF")
    st = {s.get("type"): s.text for s in var.findall("d:sumStat", DDI_NS)}
    unf = var.findtext("d:notes", namespaces=DDI_NS)
    if unf != src["apf_unf"]:
        fail(f"{path}: APF UNF {unf} != pinned {src['apf_unf']}")
    if float(st.get("vald", "nan")) != float(src["case_qnty"]) or float(st.get("invd", "nan")) != 0.0:
        fail(f"{path}: vald/invd {st.get('vald')}/{st.get('invd')} (expected all valid)")
    print(f"  ok ddi {meter}: file {src['file_id']} var {src['apf_var_id']} caseQnty {cq} {unf}")


# ----------------------------------------------------------------- build --
def build(sources_path: str, download_dir: str, data_root: str, dataset_id: str, series_id: str) -> None:
    sources = load_sources(sources_path)
    out_dir = os.path.join(data_root, "samples", dataset_id, series_id)
    idx_dir = os.path.join(data_root, "index", dataset_id)
    flt_dir = os.path.join(data_root, "filtered", dataset_id)
    for d in (out_dir, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(".bin"):
            os.remove(os.path.join(out_dir, name))
    rows = []
    seen = {}
    total = 0
    for meter in sorted(sources):
        src = sources[meter]
        tab = os.path.join(download_dir, "subsets", f"Electricity_{meter}_APF.tab")
        ddi = os.path.join(download_dir, "ddi", f"Electricity_{meter}.ddi.xml")
        if not os.path.isfile(tab) or not os.path.isfile(ddi):
            fail(f"missing local input for {meter}: {tab} / {ddi} (run download.sh)")
        check_ddi(ddi, meter, sources_path)
        data = check_subset(tab, meter, sources)
        digest = hashlib.sha256(data).hexdigest()
        if digest in seen:
            fail(f"{meter} is byte-identical to {seen[digest]}")
        seen[digest] = meter
        counts = [0] * 101
        for b in data:
            counts[b] += 1
        distinct = sum(1 for c in counts if c)
        top_code = max(range(101), key=lambda k: counts[k])
        top_share = counts[top_code] / len(data)
        if distinct < 2:
            fail(f"{meter}: constant series")
        rel = f"samples/{dataset_id}/{series_id}/{meter}.bin"
        tmp = os.path.join(data_root, rel + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, os.path.join(data_root, rel))
        total += len(data)
        rows.append({
            "dataset_id": dataset_id,
            "series_id": series_id,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(data),
            "value_count": len(data),
            "min": min(data),
            "max": max(data),
            "sha256": digest,
            "meter": meter,
            "meter_description": src["description"],
            "source_file_id": int(src["file_id"]),
            "source_filename": src["filename"],
            "source_var_id": src["apf_var_id"],
            "source_unf": src["apf_unf"],
            "unit": "APF hundredths (value/100 = dimensionless P/S)",
            "start_unix_ts": 1333263600,
            "cadence_seconds": 60,
            "distinct_codes": distinct,
            "top_code": top_code,
            "top_code_share": round(top_share, 6),
        })
        flag = "  FILL>=80%" if top_share >= 0.8 else ""
        print(f"  wrote {rel} values={len(data)} distinct={distinct} top={top_code} share={top_share:.4f}{flag}")
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=False) + "\n")
    with open(os.path.join(flt_dir, "meters.tsv"), "w") as fh:
        keys = ["meter", "value_count", "min", "max", "distinct_codes", "top_code", "top_code_share", "sha256", "source_unf"]
        fh.write("\t".join(keys) + "\n")
        for r in rows:
            r2 = dict(r, value_count=r["value_count"])
            fh.write("\t".join(str(r2[k]) for k in keys) + "\n")
    with open(os.path.join(flt_dir, "build_summary.json"), "w") as fh:
        json.dump({"dataset_id": dataset_id, "series_id": series_id, "sample_count": len(rows),
                   "total_size_bytes": total,
                   "sha256": {r["meter"]: r["sha256"] for r in rows}}, fh, indent=1)
    print(f"build_summary samples={len(rows)} total_bytes={total}")


# -------------------------------------------------------------- selftest --
def selftest() -> None:
    import tempfile
    # UNF token normalisation
    cases = {0.0: "+0.e+", 1.0: "+1.e+", 0.71: "+7.1e-1", 0.05: "+5.e-2", 0.1: "+1.e-1",
             0.83: "+8.3e-1", 12.5: "+1.25e+1", -0.5: "-5.e-1", 1234567.0: "+1.234567e+6"}
    for x, want in cases.items():
        got = unf6_token(x)
        if got != want:
            fail(f"selftest unf6_token({x}) = {got!r}, want {want!r}")
    # Known published UNF v6 example vector? Not available offline; the
    # recipe instead pins 21 real DDI UNFs that download.sh must reproduce.
    with tempfile.TemporaryDirectory() as td:
        good = os.path.join(td, "good.tab")
        with open(good, "w") as fh:
            fh.write("APF\n0.7\n0.72\n1\n1.0\n0\n0.0\n0.05\n0.99\n")
        floats, data = parse_subset(good, 8)
        if list(data) != [70, 72, 100, 100, 0, 0, 5, 99]:
            fail(f"selftest parse gave {list(data)}")
        bad_cases = ["APF\n0.7\n\n", "APF\n0.715\n", "APF\n1.01\n", "APF\n-0.01\n", "APF\nNaN\n",
                     "APF\n0.7", "DPF\n0.7\n", "APF\nabc\n"]
        for k, body in enumerate(bad_cases):
            p = os.path.join(td, f"bad{k}.tab")
            with open(p, "w") as fh:
                fh.write(body)
            n = body.count("\n") - 1 if body.endswith("\n") else 1
            try:
                parse_subset(p, max(n, 1))
            except SystemExit:
                continue
            fail(f"selftest accepted bad payload {body!r}")
        # wrong row count
        try:
            parse_subset(good, 9)
        except SystemExit:
            pass
        else:
            fail("selftest accepted wrong row count")
    print("selftest ok")


def main(argv) -> None:
    if len(argv) < 2:
        fail(__doc__)
    cmd = argv[1]
    if cmd == "selftest":
        selftest()
    elif cmd == "check-metadata" and len(argv) == 4:
        check_metadata(argv[2], argv[3])
    elif cmd == "check-ddi" and len(argv) == 5:
        check_ddi(argv[2], argv[3], argv[4])
    elif cmd == "check-subset" and len(argv) == 5:
        check_subset(argv[2], argv[3], load_sources(argv[4]))
    elif cmd == "build" and len(argv) == 7:
        build(*argv[2:7])
    else:
        fail(f"bad arguments: {argv[1:]}")


if __name__ == "__main__":
    main(sys.argv)
