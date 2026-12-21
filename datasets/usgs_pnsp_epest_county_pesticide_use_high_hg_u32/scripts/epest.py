#!/usr/bin/env python3
"""USGS PNSP EPest county pesticide-use estimates (final release, 1992-2012).

Subcommands:
  validate --file F --year Y   semantic check of one downloaded annual file
  build --data-root D          emit one uint32 sample per annual file + index
  selftest                     parser self-test on synthetic input

Primary series: EPEST_HIGH_KG of every non-California row whose HIGH cell is
published, in published row order (compound, state FIPS, county FIPS),
converted exactly to integer hectograms (kg x 10) with decimal arithmetic.
Pure standard library.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
from array import array
from decimal import Decimal

DATASET_ID = "usgs_pnsp_epest_county_pesticide_use_high_hg_u32"
SERIES_ID = "epest_high_hg_u32"
HEADER = "COMPOUND\tYEAR\tSTATE_FIPS_CODE\tCOUNTY_FIPS_CODE\tEPEST_LOW_KG\tEPEST_HIGH_KG"
CA_STATE = "06"
U32_MAX = 0xFFFFFFFF
NUM_RE = re.compile(r"\d+(\.\d+)?")  # syntactic shape; fraction width checked via Decimal
YEARS = list(range(1992, 2013))
HERE = os.path.dirname(os.path.abspath(__file__))


def file_name(year: int) -> str:
    return f"EPest.county.estimates.{year}.txt"


def sample_name(year: int) -> str:
    return f"epest_county_high_{year}.bin"


def load_resources():
    rows = []
    with open(os.path.join(HERE, "resources.tsv"), encoding="ascii") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            rows.append(dict(zip(hdr, line.rstrip("\n").split("\t"))))
    years = [int(r["year"]) for r in rows]
    if years != YEARS:
        raise SystemExit(f"resources.tsv years {years} != {YEARS}")
    return rows


def to_hg(text: str, where: str) -> int:
    """Exact kg (<= 1 fractional digit) -> integer hectograms."""
    if not NUM_RE.fullmatch(text):
        raise ValueError(f"{where}: malformed kg value {text!r}")
    d = Decimal(text)
    if d.as_tuple().exponent < -1:
        raise ValueError(f"{where}: more than one fractional digit {text!r}")
    if d < 0:
        raise ValueError(f"{where}: negative value {text!r}")
    scaled = d * 10
    v = int(scaled)
    if Decimal(v) != scaled:
        raise ValueError(f"{where}: not on the 0.1 kg lattice {text!r}")
    if v > U32_MAX:
        raise ValueError(f"{where}: {text!r} kg does not fit uint32 hectograms")
    return v


def parse_file(path: str, year: int):
    """Return (values array('I'), stats dict). Raises on any structural fault."""
    with open(path, "rb") as fh:
        raw = fh.read()
    try:
        text = raw.decode("ascii")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{path}: non-ASCII byte at offset {exc.start}") from None
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    crlf = sum(1 for l in lines if l.endswith("\r"))
    lines = [l[:-1] if l.endswith("\r") else l for l in lines]
    if not lines or lines[0] != HEADER:
        raise ValueError(f"{path}: header {lines[0] if lines else ''!r} != pinned header")
    ystr = str(year)
    vals = array("I")
    st = {
        "year": year, "source_file": file_name(year), "source_bytes": len(raw),
        "data_rows": 0, "crlf_lines": crlf,
        "ca_rows_dropped": 0, "ca_rows_low_ne_high": 0,
        "blank_high_skipped": 0, "blank_high_with_low_present": 0,
        "blank_low_kept": 0, "kept": 0, "kept_zero": 0,
        "integer_formatted": 0, "one_decimal_formatted": 0,
        "order_violations": 0, "compound_reentries": 0,
    }
    compounds, counties = [], set()
    seen_compounds = set()
    prev_key = None
    for ln, line in enumerate(lines[1:], start=2):
        f = line.split("\t")
        where = f"{file_name(year)}:{ln}"
        if len(f) != 6:
            raise ValueError(f"{where}: {len(f)} fields, expected 6")
        comp, y, s, c, lo, hi = f
        if not comp or comp != comp.strip():
            raise ValueError(f"{where}: bad COMPOUND {comp!r}")
        if y != ystr:
            raise ValueError(f"{where}: YEAR {y!r} != {ystr}")
        if not (len(s) == 2 and s.isdigit() and len(c) == 3 and c.isdigit()):
            raise ValueError(f"{where}: bad FIPS {s!r} {c!r}")
        st["data_rows"] += 1
        # row-order bookkeeping (reported, not fatal)
        if not compounds or compounds[-1] != comp:
            if comp in seen_compounds:
                st["compound_reentries"] += 1
            seen_compounds.add(comp)
            compounds.append(comp)
        elif prev_key is not None and (s, c) <= prev_key:
            st["order_violations"] += 1
        prev_key = (s, c)
        lo_v = to_hg(lo, where + ":LOW") if lo != "" else None
        if s == CA_STATE:
            st["ca_rows_dropped"] += 1
            if lo != hi:
                st["ca_rows_low_ne_high"] += 1
            if hi != "":
                to_hg(hi, where + ":HIGH")  # CA must still parse cleanly
            continue
        if hi == "":
            st["blank_high_skipped"] += 1
            if lo_v is not None:
                st["blank_high_with_low_present"] += 1
            continue
        if lo == "":
            st["blank_low_kept"] += 1
        v = to_hg(hi, where + ":HIGH")
        if "." in hi:
            st["one_decimal_formatted"] += 1
        else:
            st["integer_formatted"] += 1
        if v == 0:
            st["kept_zero"] += 1
        vals.append(v)
        counties.add(s + c)
    st["kept"] = len(vals)
    st["compounds"] = len(seen_compounds)
    st["counties"] = len(counties)
    if len(vals):
        srt = sorted(vals)
        st["min_hg"] = srt[0]
        st["median_hg"] = srt[len(srt) // 2]
        st["max_hg"] = srt[-1]
        gt = sum(1 for v in vals if v > 65535)
        st["gt_65535"] = gt
        st["share_gt_65535"] = round(gt / len(vals), 6)
        hist = [0] * 33
        for v in vals:
            hist[v.bit_length()] += 1
        st["bit_length_hist"] = {str(i): n for i, n in enumerate(hist) if n}
    return vals, st


def cmd_validate(path: str, year: int, size: int | None):
    if size is not None and os.path.getsize(path) != size:
        raise SystemExit(f"{path}: size {os.path.getsize(path)} != pinned {size}")
    vals, st = parse_file(path, year)
    if st["kept"] < 100000:
        raise SystemExit(f"{path}: only {st['kept']} kept values; truncated or wrong payload")
    if st["compounds"] < 200 or st["counties"] < 2500:
        raise SystemExit(f"{path}: implausible scope compounds={st['compounds']} counties={st['counties']}")
    if st["ca_rows_dropped"] == 0:
        raise SystemExit(f"{path}: no California rows; unexpected file variant")
    print("validated", json.dumps({k: st[k] for k in (
        "year", "data_rows", "kept", "ca_rows_dropped", "blank_high_skipped",
        "compounds", "counties", "max_hg", "share_gt_65535")}))


def cmd_build(data_root: str):
    res = load_resources()
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    sdir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(data_root, "index", DATASET_ID)
    os.makedirs(sdir, exist_ok=True)
    os.makedirs(idir, exist_ok=True)
    rows, report = [], {"years": []}
    tot = {"values": 0, "bytes": 0, "ca_rows_dropped": 0, "blank_high_skipped": 0,
           "gt_65535": 0, "kept_zero": 0, "data_rows": 0}
    hist_all = [0] * 33
    for r in res:
        year = int(r["year"])
        src = os.path.join(dl, file_name(year))
        if not os.path.isfile(src):
            raise SystemExit(f"missing local file {src}; run download.sh")
        if os.path.getsize(src) != int(r["size_bytes"]):
            raise SystemExit(f"{src}: size mismatch vs resources.tsv")
        vals, st = parse_file(src, year)
        if sys.byteorder != "little":
            vals.byteswap()
        out = os.path.join(sdir, sample_name(year))
        with open(out, "wb") as fh:
            vals.tofile(fh)
        n = len(vals)
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": os.path.relpath(out, data_root),
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": 4 * n, "value_count": n,
            "year": year, "source_file": file_name(year),
            "min": st["min_hg"], "max": st["max_hg"],
        })
        for k in ("ca_rows_dropped", "blank_high_skipped", "gt_65535", "kept_zero", "data_rows"):
            tot[k] += st[k]
        tot["values"] += n
        tot["bytes"] += 4 * n
        for b, c in st["bit_length_hist"].items():
            hist_all[int(b)] += c
        report["years"].append(st)
        print(f"{year}: rows={st['data_rows']} kept={n} ca_drop={st['ca_rows_dropped']} "
              f"blank_high={st['blank_high_skipped']} max_hg={st['max_hg']} "
              f"share>65535={st['share_gt_65535']:.4f} compounds={st['compounds']}")
    tot["share_gt_65535"] = round(tot["gt_65535"] / tot["values"], 6)
    tot["bit_length_hist"] = {str(i): n for i, n in enumerate(hist_all) if n}
    tot["samples"] = len(rows)
    report["totals"] = tot
    with open(os.path.join(idir, "samples.jsonl"), "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(os.path.join(idir, "build_report.json"), "w") as fh:
        json.dump(report, fh, indent=1, sort_keys=True)
    print("totals", json.dumps(tot, sort_keys=True))


def selftest():
    assert to_hg("0.1", "t") == 1
    assert to_hg("882", "t") == 8820
    assert to_hg("10680.1", "t") == 106801
    assert to_hg("429496729.5", "t") == U32_MAX
    for bad in ("1.25", "-1.0", "1e3", "", " 1", "429496729.6", "1.", ".5", "0x1"):
        try:
            to_hg(bad, "t")
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted {bad!r}")
    body = [HEADER,
            "2,4-D\t1999\t01\t001\t233.3\t913.8",
            "2,4-D\t1999\t01\t003\t\t3821.3",
            "2,4-D\t1999\t06\t019\t50.5\t50.5",
            "2,4-D\t1999\t06\t021\t7\t7",
            "2,4-D\t1999\t55\t141\t1.0\t",
            "ZIRAM\t1999\t01\t001\t\t882",
            "ZIRAM\t1999\t56\t045\t0.1\t165093.8"]
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "x.txt")
        with open(p, "wb") as fh:
            fh.write(("\r\n".join(body) + "\r\n").encode("ascii"))
        vals, st = parse_file(p, 1999)
        assert list(vals) == [9138, 38213, 8820, 1650938], list(vals)
        assert st["ca_rows_dropped"] == 2 and st["blank_high_skipped"] == 1
        assert st["blank_high_with_low_present"] == 1 and st["blank_low_kept"] == 2
        assert st["gt_65535"] == 1 and st["order_violations"] == 0
        assert st["compounds"] == 2 and st["crlf_lines"] == len(body)
        assert vals.tobytes()[:4] == (9138).to_bytes(4, "little")
        # LF-only and no trailing newline must parse identically
        with open(p, "wb") as fh:
            fh.write("\n".join(body).encode("ascii"))
        assert list(parse_file(p, 1999)[0]) == list(vals)
        for broken in (body[:1] + ["2,4-D\t1999\t01\t001\t1.0\t2.25"],
                       body[:1] + ["2,4-D\t2000\t01\t001\t1.0\t2.2"],
                       body[:1] + ["2,4-D\t1999\t1\t001\t1.0\t2.2"],
                       body[:1] + ["2,4-D\t1999\t01\t001\t1.0"],
                       ["COMPOUND\tYEAR"] + body[1:]):
            with open(p, "wb") as fh:
                fh.write(("\r\n".join(broken) + "\r\n").encode("ascii"))
            try:
                parse_file(p, 1999)
            except ValueError:
                pass
            else:
                raise AssertionError(f"accepted broken input {broken}")
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--file", required=True)
    v.add_argument("--year", type=int, required=True)
    v.add_argument("--size", type=int)
    b = sub.add_parser("build")
    b.add_argument("--data-root", required=True)
    sub.add_parser("selftest")
    a = ap.parse_args()
    if a.cmd == "validate":
        cmd_validate(a.file, a.year, a.size)
    elif a.cmd == "build":
        cmd_build(a.data_root)
    else:
        selftest()


if __name__ == "__main__":
    main()
