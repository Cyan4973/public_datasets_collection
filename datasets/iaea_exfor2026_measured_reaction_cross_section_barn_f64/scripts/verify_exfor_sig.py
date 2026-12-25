#!/usr/bin/env python3
"""Independent re-derivation of the EXFOR measured-SIG-in-barns samples.

Written separately from exfor_sig.py: subentries are buffered whole and parsed
by record position, reaction codes are matched on the joined REACTION text,
and numbers are converted through decimal.Decimal instead of float(str).
Checks: the selected subentry list (same rules: single non-pointer REACTION
with quantity exactly ',,SIG)', no SPSDD/CURVE status, no DATA in COMMON,
exactly one 'DATA' heading with unit 'B', >= 1000 non-blank values, blanks
skipped, first-of-duplicates kept), byte-for-byte sample content, index
fields, stored-double min/max, non-degeneracy, and manifest totals.
"""
from __future__ import annotations

import argparse
import decimal
import hashlib
import io
import json
import math
import re
import struct
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "iaea_exfor2026_measured_reaction_cross_section_barn_f64"
SERIES_ID = "measured_sig_barn_f64"
MEMBER = "exfor-2026.txt"
MIN_POINTS = 1000
# EXFOR-2026 holds 27,206 ENTRY records (areas 1-4 and A-V); a parse that
# stops early (e.g. stuck inside the DICTION block) must fail.
EXPECTED_ENTRIES = 27206
ENTRY_COUNT = [0]

NUM = re.compile(r"([+-]?)(\d*)\.?(\d*)(?:[EeDd]?([+-]?\d+))?")
CODE_OK = re.compile(r"\([^(),]+\([^()]+,[^()]+\)[^(),]*,,SIG\)")


def to_double(field: str):
    s = "".join(field.split())
    if s == "":
        return None
    # exponent written without E: a sign that is not the leading character
    m = re.fullmatch(r"([+-]?)(\d+\.?\d*|\.\d+)(?:([EeDd])([+-]?\d+)|([+-]\d+))?", s)
    if not m:
        raise ValueError(s)
    sign, mant, _e, exp_a, exp_b = m.groups()
    exp = int(exp_a if exp_a is not None else (exp_b if exp_b is not None else "0"))
    d = decimal.Decimal(sign + mant).scaleb(exp)
    v = float(d)
    if not math.isfinite(v):
        raise ValueError(s)
    return v


def fields_of(records, nf):
    joined = "".join(r[:66].ljust(66) for r in records)
    return [joined[11 * k: 11 * (k + 1)] for k in range(nf)]


def subentries(text_lines):
    """Yield (entry_status_codes, entry_common_has_data, sub_id, records)."""
    sub = None
    entry_status = set()
    entry_common_data = False
    in_dictionary = False
    entries = 0
    for line in text_lines:
        line = line.rstrip("\n")
        kw = line[:10].rstrip()
        if in_dictionary:
            in_dictionary = not kw.startswith("ENDDICT")
            continue
        if sub is None and kw == "DICTION":
            in_dictionary = True
            continue
        if sub is None and kw == "ENTRY":
            entries += 1
            ENTRY_COUNT[0] = entries
        if sub is None:
            if kw == "ENTRY":
                entry_status = set()
                entry_common_data = False
            elif kw == "SUBENT":
                sub = [line]
            continue
        sub.append(line)
        if kw == "ENDSUBENT":
            sid = sub[0][11:22].strip()
            if sid.endswith("001"):
                info = analyse_bib(sub)
                entry_status = info["status"]
                entry_common_data = info["common_data"]
            else:
                yield entry_status, entry_common_data, sid, sub
            sub = None


def analyse_bib(recs):
    """Split a buffered subentry into BIB keyword blocks, COMMON and DATA."""
    out = {"reaction_blocks": [], "status": set(), "common_data": False, "data": None}
    i = 1
    n = len(recs)
    while i < n:
        kw = recs[i][:10].rstrip()
        if kw == "BIB":
            i += 1
            current = None
            while recs[i][:10].rstrip() != "ENDBIB":
                k = recs[i][:10].rstrip()
                if k:
                    current = [k, []]
                    if k == "REACTION":
                        out["reaction_blocks"].append(current)
                if current is not None:
                    current[1].append(recs[i])
                    if current[0] == "STATUS":
                        mm = re.match(r"\(([A-Z]+)", recs[i][11:66])
                        if mm:
                            out["status"].add(mm.group(1))
                i += 1
            i += 1
        elif kw == "COMMON":
            nf = int(recs[i][11:22])
            nrec = int(recs[i][22:33])
            nl = -(-nf // 6)
            heads = fields_of(recs[i + 1: i + 1 + nl], nf)
            if any(h[:10].strip() == "DATA" for h in heads):
                out["common_data"] = True
            i += 1 + nrec
            assert recs[i][:10].rstrip() == "ENDCOMMON", recs[i]
            i += 1
        elif kw == "DATA":
            nf = int(recs[i][11:22])
            nrow = int(recs[i][22:33])
            nl = -(-nf // 6)
            heads = fields_of(recs[i + 1: i + 1 + nl], nf)
            units = fields_of(recs[i + 1 + nl: i + 1 + 2 * nl], nf)
            body = recs[i + 1 + 2 * nl: i + 1 + 2 * nl + nl * nrow]
            out["data"] = (nf, heads, units, [body[r * nl:(r + 1) * nl] for r in range(nrow)])
            i += 1 + 2 * nl + nl * nrow
            assert recs[i][:10].rstrip() == "ENDDATA", recs[i]
            i += 1
        else:
            i += 1
    return out


def reaction_code(block):
    recs = block[1]
    if any(r[10:11] not in ("", " ") for r in recs):
        return None
    if recs[0][11:12] != "(":
        return None
    # the coded part: shortest balanced prefix, possibly over several records
    text = ""
    used = 0
    code = None
    for r in recs:
        text += r[11:66].rstrip()
        used += 1
        depth = 0
        for pos, ch in enumerate(text):
            depth += (ch == "(") - (ch == ")")
            if depth == 0:
                code = text[: pos + 1]
                break
        if code is not None:
            break
    if code is None:
        return None
    # a second code would start in column 12 of a later record
    if any(r[11:12] == "(" for r in recs[used:]):
        return None
    return code


def derive(archive: Path):
    zf = zipfile.ZipFile(archive)
    assert zf.namelist() == [MEMBER], zf.namelist()
    fh = io.TextIOWrapper(zf.open(MEMBER), encoding="ascii")
    first = fh.readline()
    assert first.startswith("LIB") and first[11:22].strip() == "2026", first
    seen = set()
    selected = []
    for est, ecd, sid, recs in subentries(fh):
        info = analyse_bib(recs)
        if info["data"] is None or len(info["reaction_blocks"]) != 1:
            continue
        code = reaction_code(info["reaction_blocks"][0])
        if code is None or not CODE_OK.fullmatch(code):
            continue
        if (info["status"] | est) & {"SPSDD", "CURVE"}:
            continue
        if info["common_data"] or ecd:
            continue
        nf, heads, units, rows = info["data"]
        cols = [k for k, h in enumerate(heads) if h[:10].strip() == "DATA" and h[10:11] in ("", " ")]
        if len(cols) != 1 or units[cols[0]].strip() != "B":
            continue
        c = cols[0]
        try:
            vals = [to_double(fields_of(row, nf)[c]) for row in rows]
        except ValueError:
            continue
        vals = [v for v in vals if v is not None]
        if len(vals) < MIN_POINTS:
            continue
        blob = struct.pack(f"<{len(vals)}d", *vals)
        h = hashlib.sha256(blob).hexdigest()
        if h in seen:
            continue
        seen.add(h)
        selected.append((sid, code, blob))
    zf.close()
    assert ENTRY_COUNT[0] == EXPECTED_ENTRIES, f"parsed {ENTRY_COUNT[0]} entries, expected {EXPECTED_ENTRIES}"
    return selected


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--archive", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = Path(args.data_root)
    rows = [json.loads(l) for l in open(args.index, encoding="utf-8")]
    expected = derive(Path(args.archive))
    errors = []
    if [r["exfor_subentry"] for r in rows] != [e[0] for e in expected]:
        a = {r["exfor_subentry"] for r in rows}
        b = {e[0] for e in expected}
        errors.append(f"selection mismatch: index-only={sorted(a - b)[:10]} derived-only={sorted(b - a)[:10]} n_index={len(rows)} n_derived={len(expected)}")
    total_bytes = 0
    total_values = 0
    for r, (sid, code, blob) in zip(rows, expected):
        p = root / r["sample_path"]
        data = p.read_bytes()
        n = len(data) // 8
        checks = {
            "dataset_id": r["dataset_id"] == DATASET_ID,
            "series_id": r["series_id"] == SERIES_ID,
            "path": r["sample_path"] == f"samples/{DATASET_ID}/{SERIES_ID}/{sid}.bin",
            "kind": (r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"], r.get("float_format")) == ("float", 64, "little", 8, "ieee754"),
            "bytes": data == blob,
            "size": r["sample_size_bytes"] == len(data) and r["value_count"] == n and len(data) % 8 == 0,
            "reaction": r["reaction_code"] == code,
            "sha256": r["sha256"] == hashlib.sha256(data).hexdigest(),
        }
        vals = struct.unpack(f"<{n}d", data)
        checks["finite"] = all(math.isfinite(v) for v in vals)
        checks["min_points"] = n >= MIN_POINTS
        checks["minmax"] = r["min"] == min(vals) and r["max"] == max(vals)
        checks["nonconstant"] = min(vals) != max(vals) and len(set(vals)) >= 10
        bad = [k for k, ok in checks.items() if not ok]
        if bad:
            errors.append(f"{sid}: failed {bad}")
        total_bytes += len(data)
        total_values += n
    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).glob("*.bin"))
    if on_disk != sorted(f"{r['exfor_subentry']}.bin" for r in rows):
        errors.append("sample directory contains files not in the index (or is missing some)")
    man = tomllib.loads(Path(args.manifest).read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total_bytes:
        errors.append(f"manifest totals differ: manifest=({ser['sample_count']},{ser['total_size_bytes']}) realized=({len(rows)},{total_bytes})")
    counts = sorted(r["value_count"] for r in rows)
    summary = {
        "samples": len(rows), "total_values": total_values, "total_bytes": total_bytes,
        "median_values": counts[len(counts) // 2] if counts else 0,
        "distinct_reaction_codes": len({r["reaction_code"] for r in rows}),
        "distinct_entries": len({r["exfor_entry"] for r in rows}),
    }
    print(json.dumps(summary, indent=2))
    if len(rows) < 20 or total_values < 10000 or summary["median_values"] < 1000:
        errors.append("below floor")
    if errors:
        for e in errors[:50]:
            print("ERROR:", e, file=sys.stderr)
        raise SystemExit(f"verify failed with {len(errors)} errors")
    print("verify ok")


if __name__ == "__main__":
    main()
