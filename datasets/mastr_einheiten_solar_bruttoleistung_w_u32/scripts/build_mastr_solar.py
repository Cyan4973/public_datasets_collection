#!/usr/bin/env python3
"""Build EinheitSolar/Bruttoleistung uint32 (watts) samples, one per commissioning year.

Reads only local files written by download.sh:
  downloads/<id>/central_directory_tail.bin   (EOCD + central directory, SHA-256 pinned)
  downloads/<id>/einheiten_solar_range.bin    (the 66 contiguous EinheitenSolar_N.xml members)
  downloads/<id>/dokumentation_gesamtdatenexport_2026-10-01.zip (XSD field definitions)

Each member is inflated in streaming fashion (raw DEFLATE), CRC32- and size-checked
against the central directory, decoded incrementally as UTF-16 text and split into
<EinheitSolar> elements. Members are processed in publisher numbering order 1..66 and
elements in file order.

Policy (mirrored independently in verify_mastr_solar.py):
  - value: the single <Bruttoleistung> of the element, text must match [0-9]+\\.[0-9]{3}
    (kW with exactly 3 decimals) -> exact integer watts = int(Decimal(text) * 1000),
    must be <= 2**32-1
  - group: year of the single <Inbetriebnahmedatum> (YYYY-MM-DD); elements without a
    commissioning date (units still in planning) are excluded and counted
  - malformed elements (Bruttoleistung count != 1 or bad format, >1 commissioning date or
    bad date format) are excluded and counted; more than 0.01% malformed is fatal
  - one sample per commissioning year with >= 1000 units; units of sparser years are
    excluded and counted
"""
from __future__ import annotations

import argparse
import codecs
import collections
import hashlib
import json
import re
import shutil
import struct
import sys
import zipfile
import zlib
from array import array
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_download import SOLAR_START, NAME_RE, parse_cd, solar_members, check_range  # noqa: E402

DATASET_ID = "mastr_einheiten_solar_bruttoleistung_w_u32"
SERIES_ID = "solar_bruttoleistung_w_u32"
MIN_YEAR_UNITS = 1000
MAX_MALFORMED_FRACTION = 1e-4
U32_MAX = 0xFFFFFFFF

RE_BRUTTO = re.compile(r"<Bruttoleistung>([^<]*)</Bruttoleistung>")
RE_BRUTTO_OK = re.compile(r"[0-9]+\.[0-9]{3}")
RE_DATE = re.compile(r"<Inbetriebnahmedatum>([^<]*)</Inbetriebnahmedatum>")
RE_DATE_OK = re.compile(r"([0-9]{4})-[0-9]{2}-[0-9]{2}")
RE_STATUS = re.compile(r"<EinheitBetriebsstatus>([0-9]+)</EinheitBetriebsstatus>")
RE_ET = re.compile(r"<Energietraeger>([0-9]+)</Energietraeger>")
OPEN = "<EinheitSolar>"
CLOSE = "</EinheitSolar>"


def check_xsd(doc_zip: Path) -> None:
    with zipfile.ZipFile(doc_zip) as z:
        name = [n for n in z.namelist() if n.endswith("xsd/EinheitenSolar.xsd")]
        if len(name) != 1:
            raise SystemExit("EinheitenSolar.xsd not found in documentation zip")
        xsd = z.read(name[0]).decode("utf-8", "replace")
    if '<xs:element type="xs:float" name="Bruttoleistung"/>' not in xsd:
        raise SystemExit("XSD no longer declares Bruttoleistung as a required xs:float")
    if '<xs:element type="xs:date" name="Inbetriebnahmedatum" minOccurs="0"/>' not in xsd:
        raise SystemExit("XSD Inbetriebnahmedatum declaration changed")


def iter_member_text(fh, member: dict, chunk: int = 4 << 20):
    """Yield decoded UTF-16 text pieces of one member, checking CRC32 and size."""
    rel = member["lho"] - SOLAR_START
    fh.seek(rel)
    hdr = fh.read(30)
    fnl, exl = struct.unpack("<HH", hdr[26:30])
    fh.seek(rel + 30 + fnl + exl)
    remaining = member["csize"]
    inflater = zlib.decompressobj(-15)
    decoder = codecs.getincrementaldecoder("utf-16")()
    crc = 0
    total = 0
    first = True
    while remaining > 0:
        comp = fh.read(min(chunk, remaining))
        if not comp:
            raise SystemExit(f"{member['name']}: truncated compressed data")
        remaining -= len(comp)
        raw = inflater.decompress(comp)
        if first:
            if raw[:2] != b"\xff\xfe":
                raise SystemExit(f"{member['name']}: missing UTF-16LE BOM")
            first = False
        crc = zlib.crc32(raw, crc)
        total += len(raw)
        yield decoder.decode(raw)
    raw = inflater.flush()
    crc = zlib.crc32(raw, crc)
    total += len(raw)
    if not inflater.eof:
        raise SystemExit(f"{member['name']}: DEFLATE stream not terminated")
    tail = decoder.decode(raw, final=True)
    if crc != member["crc"] or total != member["usize"]:
        raise SystemExit(f"{member['name']}: CRC32/size mismatch crc={crc} size={total}")
    if tail:
        yield tail


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    dl = root / "downloads" / DATASET_ID
    cd_path = dl / "central_directory_tail.bin"
    range_path = dl / "einheiten_solar_range.bin"
    check_xsd(dl / "dokumentation_gesamtdatenexport_2026-10-01.zip")
    check_range(str(cd_path), str(range_path))
    members = solar_members(parse_cd(str(cd_path)))
    members.sort(key=lambda m: int(NAME_RE.fullmatch(m["name"]).group(1)))

    years: dict[int, array] = {}
    nodate_status = collections.Counter()
    malformed = collections.Counter()
    energietraeger = collections.Counter()
    zero_values = 0
    units_total = 0
    per_member = []
    with open(range_path, "rb") as fh:
        for m in members:
            buf = ""
            units = 0
            header_seen = False
            for piece in iter_member_text(fh, m):
                buf += piece
                start = 0
                while True:
                    end = buf.find(CLOSE, start)
                    if end < 0:
                        break
                    o = buf.rfind(OPEN, start, end)
                    if o < 0:
                        raise SystemExit(f"{m['name']}: </EinheitSolar> without opening tag")
                    if not header_seen:
                        if "<EinheitenSolar>" not in buf[:o]:
                            raise SystemExit(f"{m['name']}: missing <EinheitenSolar> root")
                        header_seen = True
                    elif buf[start:o].strip():
                        raise SystemExit(f"{m['name']}: unexpected text between elements")
                    blk = buf[o + len(OPEN):end]
                    start = end + len(CLOSE)
                    units += 1
                    if OPEN in blk:
                        raise SystemExit(f"{m['name']}: nested <EinheitSolar>")
                    et = RE_ET.findall(blk)
                    energietraeger[et[0] if len(et) == 1 else "missing_or_multiple"] += 1
                    bv = RE_BRUTTO.findall(blk)
                    if blk.count("<Bruttoleistung>") != 1 or len(bv) != 1 or not RE_BRUTTO_OK.fullmatch(bv[0]):
                        malformed["bruttoleistung"] += 1
                        continue
                    dv = RE_DATE.findall(blk)
                    if blk.count("<Inbetriebnahmedatum>") != len(dv) or len(dv) > 1:
                        malformed["inbetriebnahmedatum"] += 1
                        continue
                    if len(dv) == 1:
                        dm = RE_DATE_OK.fullmatch(dv[0])
                        if not dm:
                            malformed["inbetriebnahmedatum"] += 1
                            continue
                    watts = int(Decimal(bv[0]) * 1000)
                    if watts > U32_MAX:
                        raise SystemExit(f"{m['name']}: Bruttoleistung {bv[0]} exceeds uint32 watts")
                    if not dv:
                        st = RE_STATUS.findall(blk)
                        nodate_status[st[0] if len(st) == 1 else "missing"] += 1
                        continue
                    if watts == 0:
                        zero_values += 1
                    y = int(dm.group(1))
                    arr = years.get(y)
                    if arr is None:
                        arr = years[y] = array("I")
                    arr.append(watts)
                buf = buf[start:]
            if buf.strip() != "</EinheitenSolar>":
                raise SystemExit(f"{m['name']}: unexpected trailer {buf[-80:]!r}")
            units_total += units
            per_member.append({"member": m["name"], "units": units, "crc32": m["crc"],
                               "uncompressed_bytes": m["usize"]})
            print(f"member {m['name']} units={units} cumulative={units_total}", flush=True)

    n_malformed = sum(malformed.values())
    if n_malformed > MAX_MALFORMED_FRACTION * units_total:
        raise SystemExit(f"too many malformed elements: {dict(malformed)} of {units_total}")

    kept_years = sorted(y for y, a in years.items() if len(a) >= MIN_YEAR_UNITS)
    sparse_years = {str(y): len(a) for y, a in sorted(years.items()) if len(a) < MIN_YEAR_UNITS}

    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    idx_dir = root / "index" / DATASET_ID
    idx_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for y in kept_years:
        arr = years[y]
        if sys.byteorder != "little":
            arr = array("I", arr)
            arr.byteswap()
        data = arr.tobytes()
        if len(set(arr)) < 2:
            raise SystemExit(f"year {y}: constant sample")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/inbetriebnahme_{y}.bin"
        (root / rel).write_bytes(data)
        vals = years[y]
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(data),
            "value_count": len(vals),
            "commissioning_year": y,
            "min": min(vals),
            "max": max(vals),
            "distinct_values": len(set(vals)),
            "fraction_gt_65535": round(sum(1 for v in vals if v > 65535) / len(vals), 6),
            "sha256": hashlib.sha256(data).hexdigest(),
        })
    with open(idx_dir / "samples.jsonl", "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")

    stats = {
        "dataset_id": DATASET_ID,
        "units_total": units_total,
        "units_emitted": sum(r["value_count"] for r in rows),
        "units_without_commissioning_date_by_betriebsstatus": dict(sorted(nodate_status.items())),
        "units_in_sparse_years_excluded": sparse_years,
        "malformed_excluded": dict(malformed),
        "zero_valued_units_emitted": zero_values,
        "energietraeger_counts": dict(sorted(energietraeger.items())),
        "samples": len(rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "members": per_member,
    }
    fdir = root / "filtered" / DATASET_ID
    fdir.mkdir(parents=True, exist_ok=True)
    (fdir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "members"}, indent=2, sort_keys=True))
    for r in rows:
        print(f"year={r['commissioning_year']} values={r['value_count']} min={r['min']} max={r['max']} "
              f"distinct={r['distinct_values']} frac_gt_65535={r['fraction_gt_65535']}")


if __name__ == "__main__":
    main()
