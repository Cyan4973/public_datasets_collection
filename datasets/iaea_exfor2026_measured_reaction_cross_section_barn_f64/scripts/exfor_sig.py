#!/usr/bin/env python3
"""Build measured EXFOR cross sections in barns (float64) from the EXFOR Master File.

Pure standard library. The 2.39 GB member exfor-2026.txt is streamed line by
line from the zip; it is never extracted to disk.

Selection (one sample per qualifying EXFOR data subentry):
  * not SUBENT xxxxx001 (the common subentry of an entry);
  * exactly one REACTION keyword in the subentry's own BIB, no pointer in
    column 11 on any of its records, and exactly one coded reaction;
  * the reaction code is a single reaction with quantity exactly ',,SIG)':
    '(<target>(<proj>,<process>)<product>,,SIG)' -- no SF5 branch, no SF7
    particle, no SF8 modifier (RAW, REL, ...), no SF9 data type (DERIV, ...),
    no ratios/sums (nested parentheses);
  * no STATUS code SPSDD (superseded) or CURVE (digitized from a figure) in
    the subentry or in SUBENT 001 of the entry;
  * no heading 'DATA' in the COMMON section of the subentry or of SUBENT 001;
  * the DATA section has exactly one heading field equal to 'DATA' (pointer
    column blank), and its unit field is exactly 'B';
  * at least MIN_POINTS numeric (non-blank) values in that column;
  * exact duplicate value vectors keep the first subentry in file order.

Values: each 11-character field is parsed with the EXFOR float rule
('1.234+5' == 1.234E+5, '.2661E+01', '-1.2', ' 12', embedded blanks removed)
and converted by Python float() (correctly rounded binary64). Blank fields are
missing values and are skipped, never zero-filled. Values are written as
little-endian float64 in stored row order.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import re
import struct
import sys
import zipfile
from pathlib import Path

DATASET_ID = "iaea_exfor2026_measured_reaction_cross_section_barn_f64"
SERIES_ID = "measured_sig_barn_f64"
MEMBER = "exfor-2026.txt"
MIN_POINTS = 1000
EXCLUDED_STATUS = {"SPSDD", "CURVE"}

_NUM_RE = re.compile(r"^([+-]?(?:\d+\.?\d*|\.\d+))(?:[EeDd]([+-]?\d+)|([+-]\d+))?$")
_SIMPLE_SIG_RE = re.compile(r"^\(([^(),]+)\(([^()]+,[^()]+)\)([^(),]*),,SIG\)$")
_STATUS_CODE_RE = re.compile(r"^\(([A-Z]+)")


class ExforFormatError(Exception):
    pass


def parse_exfor_float(field: str):
    """Return float, or None for a blank field. Raise ValueError if malformed."""
    s = field.replace(" ", "")
    if not s:
        return None
    m = _NUM_RE.match(s)
    if not m:
        raise ValueError(f"malformed EXFOR number {field!r}")
    mant, exp1, exp2 = m.groups()
    exp = exp1 if exp1 is not None else exp2
    text = mant if exp is None else f"{mant}e{exp}"
    v = float(text)
    if not math.isfinite(v):
        raise ValueError(f"non-finite EXFOR number {field!r}")
    return v


def split_fields(lines, nf):
    """Concatenate ceil(nf/6) records into nf 11-character fields (cols 1-66)."""
    out = []
    for ln in lines:
        body = ln[:66].ljust(66)
        for k in range(6):
            out.append(body[11 * k: 11 * k + 11])
    return out[:nf]


def extract_reaction_code(records):
    """Return (code, n_codes, has_pointer) for the REACTION keyword records."""
    has_pointer = any(len(r) > 10 and r[10] != " " for r in records)
    code = ""
    depth = 0
    started = False
    done = False
    n_codes = 0
    for r in records:
        content = r[11:66].ljust(55)
        if done:
            if content[0] == "(":
                n_codes += 1
            continue
        if not started:
            if content[0] != "(":
                return None, 0, has_pointer
            started = True
            n_codes = 1
        for ch in content.rstrip():
            code += ch
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    done = True
                    break
    if not done:
        return None, n_codes, has_pointer
    return code, n_codes, has_pointer


def status_codes(records):
    codes = set()
    for r in records:
        m = _STATUS_CODE_RE.match(r[11:66])
        if m:
            codes.add(m.group(1))
    return codes


def read_section(it, header, kind):
    """Consume a COMMON/DATA section after its header record.

    Returns (headings, units, rows) where rows is a list of field lists; the
    rows are only materialised when kind == 'keep'; otherwise an int count.
    """
    try:
        nf = int(header[11:22])
        nr = int(header[22:33])
    except ValueError as exc:
        raise ExforFormatError(f"bad section header {header!r}") from exc
    nl = (nf + 5) // 6
    head = [next(it) for _ in range(nl)]
    unit = [next(it) for _ in range(nl)]
    headings = split_fields(head, nf)
    units = split_fields(unit, nf)
    return nf, nr, nl, headings, units


class Stats(dict):
    def bump(self, key, n=1):
        self[key] = self.get(key, 0) + n


def iter_selected(lines, stats: Stats, min_points=MIN_POINTS, tolerate_truncation=False):
    """Yield (subent_id, reaction_code, values, nf, nr) for qualifying subentries."""
    it = iter(lines)
    entry = None
    sub001_status = set()
    sub001_common_data = False
    in_sub = False
    sub_id = None
    in_bib = False
    cur_kw = None
    reaction_records = []
    reaction_count = 0
    status_records = []
    common_data = False
    in_dict = False
    try:
        for line in it:
            kw = line[:10].rstrip()
            if in_dict:
                # the dictionary block closes with ENDDICTION (keyword field
                # 'ENDDICTION' fills all ten columns)
                if kw in ("ENDDICTION", "ENDDICT"):
                    in_dict = False
                continue
            if not in_sub:
                if kw == "ENTRY":
                    entry = line[11:22].strip()
                    sub001_status = set()
                    sub001_common_data = False
                    stats.bump("entries")
                elif kw == "SUBENT":
                    in_sub = True
                    sub_id = line[11:22].strip()
                    in_bib = False
                    cur_kw = None
                    reaction_records = []
                    reaction_count = 0
                    status_records = []
                    common_data = False
                    stats.bump("subentries")
                elif kw == "DICTION":
                    in_dict = True
                continue
            # inside a subentry
            if in_bib:
                if kw == "ENDBIB":
                    in_bib = False
                    cur_kw = None
                    if sub_id.endswith("001"):
                        sub001_status = status_codes(status_records)
                    continue
                if kw:
                    cur_kw = kw
                    if kw == "REACTION":
                        reaction_count += 1
                if cur_kw == "REACTION":
                    reaction_records.append(line)
                elif cur_kw == "STATUS":
                    status_records.append(line)
                continue
            if kw == "BIB":
                in_bib = True
                continue
            if kw == "ENDSUBENT":
                in_sub = False
                continue
            if kw == "COMMON":
                nf, nr, nl, headings, units = read_section(it, line, "common")
                # COMMON N2 counts records (headings + units + values).
                if nr < 2 * nl:
                    raise ExforFormatError(f"{sub_id}: bad COMMON record count {line[:33]!r}")
                for _ in range(nr - 2 * nl):
                    next(it)
                has_data = any(h[:10].strip() == "DATA" for h in headings)
                if sub_id.endswith("001"):
                    sub001_common_data = sub001_common_data or has_data
                else:
                    common_data = common_data or has_data
                end = next(it)
                if end[:10].rstrip() != "ENDCOMMON":
                    raise ExforFormatError(f"{sub_id}: expected ENDCOMMON, got {end[:20]!r}")
                continue
            if kw == "DATA":
                nf, nr, nl, headings, units = read_section(it, line, "data")
                stats.bump("data_sections")
                reason = None
                code = None
                col = None
                if sub_id.endswith("001"):
                    reason = "subent_001"
                elif reaction_count != 1:
                    reason = "reaction_keyword_count_not_1"
                else:
                    code, n_codes, has_pointer = extract_reaction_code(reaction_records)
                    if has_pointer:
                        reason = "reaction_pointer"
                    elif code is None or n_codes != 1:
                        reason = "reaction_not_single_code"
                    elif not _SIMPLE_SIG_RE.match(code):
                        reason = "quantity_not_simple_sig"
                    elif (status_codes(status_records) | sub001_status) & EXCLUDED_STATUS:
                        reason = "status_spsdd_or_curve"
                    elif common_data or sub001_common_data:
                        reason = "data_heading_in_common"
                    else:
                        idx = [k for k, h in enumerate(headings) if h[:10].strip() == "DATA" and h[10:11] in ("", " ")]
                        if len(idx) != 1:
                            reason = "data_heading_count_not_1"
                        else:
                            col = idx[0]
                            if units[col].strip() != "B":
                                reason = "data_unit_not_B"
                values = None
                if reason is None:
                    values = []
                    bad = False
                    for _ in range(nr):
                        row = split_fields([next(it) for _ in range(nl)], nf)
                        if bad:
                            continue
                        try:
                            v = parse_exfor_float(row[col])
                        except ValueError:
                            bad = True
                            continue
                        if v is not None:
                            values.append(v)
                        else:
                            stats.bump("blank_data_fields_skipped")
                    if bad:
                        reason = "malformed_number"
                    elif len(values) < min_points:
                        reason = "fewer_than_min_points"
                else:
                    for _ in range(nl * nr):
                        next(it)
                end = next(it)
                if end[:10].rstrip() != "ENDDATA":
                    raise ExforFormatError(f"{sub_id}: expected ENDDATA, got {end[:20]!r}")
                if reason is None:
                    stats.bump("qualifying_subentries")
                    yield sub_id, code, values, nf, nr
                else:
                    stats.bump("reject." + reason)
                continue
    except StopIteration:
        if not tolerate_truncation:
            raise ExforFormatError("unexpected end of file inside a section")
        stats.bump("truncated_tail")
        return
    if (in_dict or in_sub) and not tolerate_truncation:
        raise ExforFormatError(f"end of file inside a {'DICTION' if in_dict else 'SUBENT'} block")


def open_member_lines(archive: Path):
    zf = zipfile.ZipFile(archive)
    names = zf.namelist()
    if names != [MEMBER]:
        raise SystemExit(f"unexpected archive members: {names}")
    raw = zf.open(MEMBER)
    return zf, io.TextIOWrapper(raw, encoding="ascii", errors="strict", newline=None)


def cmd_build(args):
    data_root = Path(args.data_root).resolve()
    samples_dir = Path(args.samples_dir)
    series_dir = samples_dir / SERIES_ID
    if samples_dir.exists():
        for p in sorted(samples_dir.rglob("*.bin")):
            p.unlink()
    series_dir.mkdir(parents=True, exist_ok=True)
    Path(args.index).parent.mkdir(parents=True, exist_ok=True)
    Path(args.stats).parent.mkdir(parents=True, exist_ok=True)

    stats = Stats()
    if args.text:
        fh = open(args.text, encoding="ascii")
        lines = fh
        zf = None
    else:
        zf, lines = open_member_lines(Path(args.archive))
    first = next(lines)
    if not first.startswith("LIB") or "2026" not in first[11:22]:
        raise SystemExit(f"first record is not 'LIB 2026': {first!r}")
    seen = {}
    rows = []
    total_values = 0
    for sub_id, code, values, nf, nr in iter_selected(lines, stats, args.min_points, args.tolerate_truncation):
        payload = struct.pack(f"<{len(values)}d", *values)
        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen:
            stats.bump("duplicate_vectors_dropped")
            continue
        seen[digest] = sub_id
        out = series_dir / f"{sub_id}.bin"
        out.write_bytes(payload)
        stored = struct.unpack(f"<{len(values)}d", payload)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.resolve().relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "min": min(stored),
            "max": max(stored),
            "sha256": digest,
            "exfor_subentry": sub_id,
            "exfor_entry": sub_id[:5],
            "reaction_code": code,
            "data_section_fields": nf,
            "data_section_rows": nr,
        })
        total_values += len(values)
    if zf is not None:
        zf.close()
    with open(args.index, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in rows)
    stats["samples"] = len(rows)
    stats["total_values"] = total_values
    stats["total_bytes"] = total_values * 8
    stats["median_values"] = counts[len(counts) // 2] if counts else 0
    stats["max_values"] = counts[-1] if counts else 0
    stats["min_points"] = args.min_points
    areas = {}
    for r in rows:
        areas[r["exfor_entry"][0]] = areas.get(r["exfor_entry"][0], 0) + 1
    stats["samples_by_area"] = dict(sorted(areas.items()))
    with open(args.stats, "w", encoding="utf-8") as fh:
        json.dump(dict(sorted(stats.items())), fh, indent=2)
        fh.write("\n")
    print(json.dumps(dict(sorted(stats.items())), indent=2))
    if not rows:
        raise SystemExit("no qualifying subentries")


def cmd_selftest(_args):
    cases = {
        "1.234+5": 1.234e5, "1.234-5": 1.234e-5, " .2661E+01": 2.661, "-1.2": -1.2,
        " 12": 12.0, "1.2 34E+0 2": 123.4, "  1.11444  ": 1.11444, "5.": 5.0,
        "-.5-3": -0.5e-3, "+3.0D+02": 300.0, "0.0": 0.0, "1E5": 1e5, "7-2": 7e-2,
    }
    for s, want in cases.items():
        got = parse_exfor_float(s)
        assert got == want, (s, got, want)
    assert parse_exfor_float("           ") is None
    for bad in ("nan", "inf", "1_000", "1.2.3", "E5", "1.2E", "abc", "--1", "1+"):
        try:
            parse_exfor_float(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted malformed {bad!r}")

    def rec(kw, content=""):
        return f"{kw:<11}{content:<55}".ljust(66) + "9999999999999\n"

    def data_rows(rows):
        out = []
        for row in rows:
            fields = [f"{f:>11}" if f else " " * 11 for f in row]
            for k in range(0, len(fields), 6):
                out.append("".join(fields[k:k + 6]).ljust(66) + "9999999999999\n")
        return out

    def section(kind, heads, units, rows):
        nf = len(heads)
        nl = (nf + 5) // 6
        n2 = len(rows) if kind == "DATA" else nl * (2 + len(rows))
        out = [f"{kind:<11}{nf:>11}{n2:>11}".ljust(66) + "\n"]
        for grp in (heads, units):
            fields = [f"{h:<11}" for h in grp]
            for k in range(0, nf, 6):
                out.append("".join(fields[k:k + 6]).ljust(66) + "\n")
        out += data_rows(rows)
        out.append(rec("END" + kind))
        return out

    n = 1200
    lines = [rec("LIB", "       2026")]
    lines.append(rec("ENTRY", "      99001"))
    lines += [rec("SUBENT", "   99001001"), rec("BIB"), rec("TITLE", "x"), rec("ENDBIB"), rec("NOCOMMON"), rec("ENDSUBENT")]
    # 002: qualifying, 7 columns (continuation lines), with blanks and odd numbers
    rows = []
    want = []
    for i in range(n):
        dv = f"{1 + i / 1000:.4f}+1" if i % 3 else f" .{2661 + i}E+01"
        if i == 5:
            dv = ""
        rows.append([f"{i + 1}.0", "x", "y", "z", "w", "v", dv])
        if dv:
            want.append(parse_exfor_float(dv))
    lines += [rec("SUBENT", "   99001002"), rec("BIB"), rec("REACTION", "(26-FE-56(N,TOT),,SIG)"),
              rec("", " free text continuation"), rec("STATUS", "(TABLE) table"), rec("ENDBIB"),
              rec("NOCOMMON")]
    lines += section("DATA", ["EN", "A", "B", "C", "D", "E", "DATA"], ["EV", "NO-DIM", "NO-DIM", "NO-DIM", "NO-DIM", "NO-DIM", "B"], rows)
    lines.append(rec("ENDSUBENT"))
    # 003: RAW modifier -> reject
    lines += [rec("SUBENT", "   99001003"), rec("BIB"), rec("REACTION", "(26-FE-56(N,G)26-FE-57,,SIG,,RAW)"), rec("ENDBIB"), rec("NOCOMMON")]
    lines += section("DATA", ["EN", "DATA"], ["EV", "B"], [[str(i + 1), "1.0"] for i in range(n)])
    lines.append(rec("ENDSUBENT"))
    # 004: unit MB -> reject
    lines += [rec("SUBENT", "   99001004"), rec("BIB"), rec("REACTION", "(26-FE-56(N,P)25-MN-56,,SIG)"), rec("ENDBIB"), rec("NOCOMMON")]
    lines += section("DATA", ["EN", "DATA"], ["MEV", "MB"], [[str(i + 1), "1.0"] for i in range(n)])
    lines.append(rec("ENDSUBENT"))
    # 005: pointer reaction -> reject
    lines += [rec("SUBENT", "   99001005"), rec("BIB"), rec("REACTION  1", "(26-FE-56(N,TOT),,SIG)"), rec("          2", "(26-FE-56(N,EL)26-FE-56,,SIG)"), rec("ENDBIB"), rec("NOCOMMON")]
    lines += section("DATA", ["EN", "DATA      1", "DATA      2"], ["MEV", "B", "B"], [[str(i + 1), "1.0", "2.0"] for i in range(n)])
    lines.append(rec("ENDSUBENT"))
    # 006: DATA-CM heading only -> reject; with COMMON section
    lines += [rec("SUBENT", "   99001006"), rec("BIB"), rec("REACTION", "(26-FE-56(N,EL)26-FE-56,,SIG)"), rec("ENDBIB")]
    lines += section("COMMON", ["EN-RSL"], ["PER-CENT"], [["1.0"]])
    lines += section("DATA", ["EN", "DATA-CM"], ["MEV", "B"], [[str(i + 1), "1.0"] for i in range(n)])
    lines.append(rec("ENDSUBENT"))
    # 007: too few points
    lines += [rec("SUBENT", "   99001007"), rec("BIB"), rec("REACTION", "(26-FE-56(N,TOT),,SIG)"), rec("ENDBIB"), rec("NOCOMMON")]
    lines += section("DATA", ["EN", "DATA"], ["MEV", "B"], [[str(i + 1), "1.0"] for i in range(10)])
    lines.append(rec("ENDSUBENT"))
    # 008: superseded
    lines += [rec("SUBENT", "   99001008"), rec("BIB"), rec("REACTION", "(26-FE-56(N,TOT),,SIG)"), rec("STATUS", "(SPSDD,99001002)"), rec("ENDBIB"), rec("NOCOMMON")]
    lines += section("DATA", ["EN", "DATA"], ["MEV", "B"], [[str(i + 1), f"{i}.5"] for i in range(n)])
    lines.append(rec("ENDSUBENT"))
    # 009: ratio -> reject
    lines += [rec("SUBENT", "   99001009"), rec("BIB"), rec("REACTION", "((94-PU-239(N,F),,SIG)/(92-U-235(N,F),,SIG))"), rec("ENDBIB"), rec("NOCOMMON")]
    lines += section("DATA", ["EN", "DATA"], ["MEV", "B"], [[str(i + 1), "1.0"] for i in range(n)])
    lines.append(rec("ENDSUBENT"))
    # 010: code split over two records, qualifying (identical vector to 002 -> duplicate)
    lines += [rec("SUBENT", "   99001010"), rec("BIB"), rec("REACTION", "(26-FE-56(N,"), rec("", "TOT),,SIG) split code"), rec("ENDBIB"), rec("NOCOMMON")]
    lines += section("DATA", ["EN", "A", "B", "C", "D", "E", "DATA"], ["EV", "NO-DIM", "NO-DIM", "NO-DIM", "NO-DIM", "NO-DIM", "B"], rows)
    lines.append(rec("ENDSUBENT"))
    lines.append(rec("ENDENTRY"))
    # dictionary block (as in the master file, between area 4 and area A);
    # its text lines may start with keywords such as ENTRY and must be skipped
    lines += [rec("DICTION", "      90001"), rec("ENTRY", "First record of each work"),
              rec("SUBENT", "   fake"), rec("ENDDICTION", "        42          0")]
    # 011: letter-area entry after the dictionary, qualifying
    lines.append(rec("ENTRY", "      C9001"))
    lines += [rec("SUBENT", "   C9001001"), rec("BIB"), rec("TITLE", "x"), rec("ENDBIB"), rec("NOCOMMON"), rec("ENDSUBENT")]
    lines += [rec("SUBENT", "   C9001002"), rec("BIB"), rec("REACTION", "(29-CU-63(P,N)30-ZN-63,,SIG)"), rec("ENDBIB"), rec("NOCOMMON")]
    lines += section("DATA", ["EN", "DATA"], ["MEV", "B"], [[str(i + 1), f"{i}.25-3"] for i in range(n)])
    lines.append(rec("ENDSUBENT"))
    lines.append(rec("ENDENTRY"))
    lines.append(rec("ENDLIB"))

    stats = Stats()
    it = iter(lines)
    next(it)
    got = list(iter_selected(it, stats))
    ids = [g[0] for g in got]
    assert ids == ["99001002", "99001010", "C9001002"], (ids, stats)
    assert stats["entries"] == 2, stats
    assert got[0][2] == want, "value mismatch"
    assert got[0][1] == "(26-FE-56(N,TOT),,SIG)"
    assert got[1][1] == "(26-FE-56(N,TOT),,SIG)", got[1][1]
    assert stats["blank_data_fields_skipped"] == 2
    for key in ("reject.quantity_not_simple_sig", "reject.data_unit_not_B", "reject.reaction_pointer",
                "reject.data_heading_count_not_1", "reject.fewer_than_min_points", "reject.status_spsdd_or_curve"):
        assert stats.get(key, 0) >= 1, (key, stats)
    assert stats["reject.quantity_not_simple_sig"] == 2
    print("selftest ok", json.dumps(dict(sorted(stats.items()))))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--archive")
    b.add_argument("--text", help="debug: read an uncompressed text prefix instead of the zip")
    b.add_argument("--tolerate-truncation", action="store_true")
    b.add_argument("--min-points", type=int, default=MIN_POINTS)
    b.add_argument("--samples-dir", required=True)
    b.add_argument("--index", required=True)
    b.add_argument("--stats", required=True)
    b.add_argument("--data-root", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    if args.cmd == "build":
        cmd_build(args)
    else:
        cmd_selftest(args)


if __name__ == "__main__":
    main()
