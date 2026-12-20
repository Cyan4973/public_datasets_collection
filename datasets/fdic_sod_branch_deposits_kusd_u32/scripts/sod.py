#!/usr/bin/env python3
"""FDIC Summary of Deposits (api.fdic.gov/banks/sod) shard validation and build.

Subcommands
  selftest                      parser self-test on synthetic shard payloads
  validate-shard --file F --year Y --lo L --hi H --expected N
                                semantic check of one downloaded shard JSON
  validate-years --dl-dir D --recipe-dir P
                                every shard present + valid, per-year sums equal
                                the pinned year totals, (CERT,BRNUM) unique
  build --data-root R --recipe-dir P
                                one little-endian uint32 sample per survey year

Pure standard library.
"""
import argparse
import array
import hashlib
import json
import os
import sys

DATASET_ID = "fdic_sod_branch_deposits_kusd_u32"
SERIES_ID = "depsumbr_kusd_u32"
FIELDS = {"CERT", "BRNUM", "DEPSUMBR", "ID"}
U32_MAX = 0xFFFFFFFF


class Bad(Exception):
    pass


def _int(v, what):
    if type(v) is not int:
        raise Bad("%s is not an integer: %r" % (what, v))
    return v


def parse_shard_bytes(raw, year, lo, hi, expected):
    """Return list of (CERT, BRNUM, DEPSUMBR) after full semantic validation."""
    try:
        d = json.loads(raw)
    except ValueError as e:
        raise Bad("not JSON: %s" % e)
    if not isinstance(d, dict) or "meta" not in d or "data" not in d:
        raise Bad("missing meta/data (API error payload?)")
    total = d["meta"].get("total")
    if total != expected:
        raise Bad("meta.total %r != pinned %d" % (total, expected))
    params = d["meta"].get("parameters", {})
    want_filter = "YEAR:%d AND CERT:[%d TO %d]" % (year, lo, hi)
    if params.get("filters") != want_filter:
        raise Bad("echoed filters %r != %r" % (params.get("filters"), want_filter))
    rows = d["data"]
    if not isinstance(rows, list) or len(rows) != expected:
        raise Bad("data length %r != pinned %d" % (len(rows) if isinstance(rows, list) else None, expected))
    out = []
    seen = set()
    for i, rec in enumerate(rows):
        r = rec.get("data") if isinstance(rec, dict) else None
        if not isinstance(r, dict) or set(r) != FIELDS:
            raise Bad("row %d has fields %r, expected %r" % (i, sorted(r) if isinstance(r, dict) else r, sorted(FIELDS)))
        cert = _int(r["CERT"], "CERT")
        brnum = _int(r["BRNUM"], "BRNUM")
        dep = r["DEPSUMBR"]
        if dep is None:
            raise Bad("row %d (CERT %d BRNUM %d) has null DEPSUMBR" % (i, cert, brnum))
        dep = _int(dep, "DEPSUMBR")
        if not (lo <= cert <= hi):
            raise Bad("row %d CERT %d outside shard [%d,%d]" % (i, cert, lo, hi))
        if brnum < 0:
            raise Bad("row %d negative BRNUM %d" % (i, brnum))
        if not (0 <= dep <= U32_MAX):
            raise Bad("row %d DEPSUMBR %d outside uint32" % (i, dep))
        # ID is YEAR_CERT_BRNUM; in the 2022 survey (part of the rows) the API
        # zero-pads CERT (e.g. '2022_00014_0'), so compare the parts numerically.
        if not id_matches(r["ID"], year, cert, brnum):
            raise Bad("row %d ID %r inconsistent with year/CERT/BRNUM" % (i, r["ID"]))
        key = (cert, brnum)
        if key in seen:
            raise Bad("duplicate (CERT,BRNUM) %r" % (key,))
        seen.add(key)
        out.append((cert, brnum, dep))
    return out


def id_matches(sid, year, cert, brnum):
    if not isinstance(sid, str):
        return False
    parts = sid.split("_")
    if len(parts) != 3 or not all(p.isdigit() and p.isascii() for p in parts):
        return False
    return tuple(int(p) for p in parts) == (year, cert, brnum)


def read_tsv(path):
    with open(path) as fh:
        head = fh.readline().rstrip("\n").split("\t")
        return [dict(zip(head, line.rstrip("\n").split("\t"))) for line in fh if line.strip()]


def shard_name(year, lo, hi):
    return "sod_%d_cert_%d_%d.json" % (year, lo, hi)


def load_plan(recipe_dir):
    sd = os.path.join(recipe_dir, "scripts")
    years = {int(r["year"]): int(r["total_rows"]) for r in read_tsv(os.path.join(sd, "years.tsv"))}
    shards = {}
    for r in read_tsv(os.path.join(sd, "shards.tsv")):
        shards.setdefault(int(r["year"]), []).append((int(r["cert_lo"]), int(r["cert_hi"]), int(r["expected_rows"])))
    if sorted(years) != list(range(1994, 2027)) or sorted(shards) != sorted(years):
        raise Bad("plan years are not exactly 1994..2026")
    for y, sh in shards.items():
        if sum(n for _, _, n in sh) != years[y]:
            raise Bad("plan shard sum != year total for %d" % y)
        sh.sort()
        for (a_lo, a_hi, _), (b_lo, _, _) in zip(sh, sh[1:]):
            if b_lo <= a_hi:
                raise Bad("overlapping shards in %d" % y)
    return years, shards


def year_rows(dl_dir, year, shards):
    rows = []
    for lo, hi, n in shards:
        with open(os.path.join(dl_dir, shard_name(year, lo, hi)), "rb") as fh:
            rows += parse_shard_bytes(fh.read(), year, lo, hi, n)
    keys = set((c, b) for c, b, _ in rows)
    if len(keys) != len(rows):
        raise Bad("duplicate (CERT,BRNUM) across shards in %d" % year)
    rows.sort(key=lambda t: (t[0], t[1]))
    return rows


def cmd_validate_shard(a):
    with open(a.file, "rb") as fh:
        rows = parse_shard_bytes(fh.read(), a.year, a.lo, a.hi, a.expected)
    print("valid %s rows=%d" % (os.path.basename(a.file), len(rows)))


def cmd_validate_years(a):
    years, shards = load_plan(a.recipe_dir)
    grand = 0
    for y in sorted(years):
        rows = year_rows(a.dl_dir, y, shards[y])
        if len(rows) != years[y]:
            raise Bad("year %d rows %d != pinned %d" % (y, len(rows), years[y]))
        grand += len(rows)
        print("year %d rows=%d shards=%d ok" % (y, len(rows), len(shards[y])), flush=True)
    print("all years ok rows=%d" % grand)


def median(sorted_vals):
    n = len(sorted_vals)
    return sorted_vals[n // 2] if n % 2 else (sorted_vals[n // 2 - 1] + sorted_vals[n // 2]) // 2


def cmd_build(a):
    if sys.byteorder != "little":
        raise Bad("big-endian host not supported")
    years, shards = load_plan(a.recipe_dir)
    dl_dir = os.path.join(a.data_root, "downloads", DATASET_ID)
    sdir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(a.data_root, "index", DATASET_ID)
    os.makedirs(sdir, exist_ok=True)
    os.makedirs(idir, exist_ok=True)
    index, report = [], {"years": {}}
    for y in sorted(years):
        rows = year_rows(dl_dir, y, shards[y])
        if len(rows) != years[y]:
            raise Bad("year %d rows %d != pinned %d" % (y, len(rows), years[y]))
        vals = array.array("I", (d for _, _, d in rows))
        if vals.itemsize != 4:
            raise Bad("array('I') itemsize != 4")
        rel = "samples/%s/%s/sod_%d.bin" % (DATASET_ID, SERIES_ID, y)
        raw = vals.tobytes()
        with open(os.path.join(a.data_root, rel), "wb") as fh:
            fh.write(raw)
        sv = sorted(vals)
        st = {"rows": len(vals), "zeros": sum(1 for v in vals if v == 0),
              "min": sv[0], "max": sv[-1], "median": median(sv),
              "gt_65535": sum(1 for v in vals if v > 65535),
              "banks": len(set(c for c, _, _ in rows)), "shards": len(shards[y]),
              "sha256": hashlib.sha256(raw).hexdigest()}
        st["share_gt_65535"] = round(st["gt_65535"] / st["rows"], 6)
        report["years"][str(y)] = st
        index.append({"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                      "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
                      "element_size_bytes": 4, "sample_size_bytes": len(raw), "value_count": len(vals),
                      "survey_year": y, "institutions": st["banks"], "min": st["min"], "max": st["max"],
                      "sha256": st["sha256"]})
        print("%d: rows=%d banks=%d zeros=%d median=%d max=%d share_gt_65535=%.4f"
              % (y, st["rows"], st["banks"], st["zeros"], st["median"], st["max"], st["share_gt_65535"]), flush=True)
    with open(os.path.join(idir, "samples.jsonl"), "w") as fh:
        for r in index:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    tv = sum(r["value_count"] for r in index)
    tg = sum(s["gt_65535"] for s in report["years"].values())
    report["totals"] = {"samples": len(index), "values": tv, "bytes": 4 * tv,
                        "zeros": sum(s["zeros"] for s in report["years"].values()),
                        "gt_65535": tg, "share_gt_65535": round(tg / tv, 6),
                        "max": max(s["max"] for s in report["years"].values())}
    with open(os.path.join(idir, "build_report.json"), "w") as fh:
        json.dump(report, fh, indent=1, sort_keys=True)
    print("totals", json.dumps(report["totals"], sort_keys=True))


def synth(year, lo, hi, rows, total=None, filters=None):
    return json.dumps({
        "meta": {"total": len(rows) if total is None else total,
                 "parameters": {"filters": filters or "YEAR:%d AND CERT:[%d TO %d]" % (year, lo, hi),
                                "fields": "CERT,BRNUM,DEPSUMBR", "limit": "10000", "offset": "0"}},
        "data": [{"data": {"DEPSUMBR": d, "CERT": c, "BRNUM": b, "ID": "%d_%d_%d" % (year, c, b)}, "score": 0}
                 for c, b, d in rows],
        "totals": {"count": len(rows)}}).encode()


def cmd_selftest(_a):
    good = [(14, 30, 0), (14, 0, 164785000), (35, 10, 49405), (35, 0, 491215), (900, 2, U32_MAX)]
    got = parse_shard_bytes(synth(2023, 0, 1000, good), 2023, 0, 1000, 5)
    assert got == good, got
    assert sorted(got, key=lambda t: (t[0], t[1]))[0] == (14, 0, 164785000)
    v = array.array("I", [164785000, U32_MAX, 0])
    assert v.tobytes() == (164785000).to_bytes(4, "little") + b"\xff\xff\xff\xff" + b"\0\0\0\0"
    bad_cases = [
        synth(2023, 0, 1000, good, total=6),                     # meta total drift
        synth(2023, 0, 1000, good[:4] + [(1001, 0, 1)]),         # CERT outside shard
        synth(2023, 0, 1000, good[:4] + [(35, 10, 7)]),          # duplicate key
        synth(2023, 0, 1000, good[:4] + [(36, 0, -1)]),          # negative
        synth(2023, 0, 1000, good[:4] + [(36, 0, U32_MAX + 1)]), # overflow
        synth(2023, 0, 1000, good[:4] + [(36, 0, None)]),        # null
        synth(2023, 0, 1000, good, filters="YEAR:2023"),         # wrong echo
        synth(2022, 0, 1000, good),                              # wrong year in ID/echo
        b'{"error":"rate limited"}',
        b"<html>",
    ]
    for i, raw in enumerate(bad_cases):
        try:
            parse_shard_bytes(raw, 2023, 0, 1000, 5)
        except Bad:
            continue
        raise SystemExit("selftest: bad case %d accepted" % i)
    # zero-padded CERT in ID (API format for part of the 2022 survey rows) must be accepted
    raw = synth(2023, 0, 1000, good).replace(b'"2023_14_0"', b'"2023_00014_0"')
    assert b"2023_00014_0" in raw
    assert parse_shard_bytes(raw, 2023, 0, 1000, 5) == good
    # mismatched / malformed IDs must be rejected
    for bad_id in (b'"2023_00015_0"', b'"2023_14"', b'"2023_14_x"', b'"2023_-14_0"'):
        raw = synth(2023, 0, 1000, good).replace(b'"2023_14_0"', bad_id)
        try:
            parse_shard_bytes(raw, 2023, 0, 1000, 5)
            raise SystemExit("selftest: bad ID %r accepted" % bad_id)
        except Bad:
            pass
    # float-typed value must be rejected
    raw = synth(2023, 0, 1000, good).replace(b'"DEPSUMBR": 49405', b'"DEPSUMBR": 49405.0')
    try:
        parse_shard_bytes(raw, 2023, 0, 1000, 5)
        raise SystemExit("selftest: float DEPSUMBR accepted")
    except Bad:
        pass
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("validate-shard")
    p.add_argument("--file", required=True)
    for k in ("year", "lo", "hi", "expected"):
        p.add_argument("--" + k, type=int, required=True)
    p = sub.add_parser("validate-years")
    p.add_argument("--dl-dir", required=True)
    p.add_argument("--recipe-dir", required=True)
    p = sub.add_parser("build")
    p.add_argument("--data-root", required=True)
    p.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    try:
        {"selftest": cmd_selftest, "validate-shard": cmd_validate_shard,
         "validate-years": cmd_validate_years, "build": cmd_build}[a.cmd](a)
    except Bad as e:
        sys.exit("ERROR: %s" % e)


if __name__ == "__main__":
    main()
