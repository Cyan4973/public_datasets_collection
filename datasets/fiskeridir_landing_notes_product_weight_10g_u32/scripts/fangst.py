#!/usr/bin/env python3
"""Fiskeridirektoratet open data 'fangstdata (seddel) koblet med fartoydata':
zip validation and build of the Produktvekt (10 g units) uint32 samples.

Subcommands
  selftest                               parser self-test on a synthetic zip
  validate-zip --file F --year Y [--full] structure / pin check of one year zip
                                         (--full also inflates the member and
                                         checks its CRC32 and pinned sha256)
  build --data-root R --recipe-dir P     one little-endian uint32 sample per
                                         (year, Salgslag) for the included
                                         sales organisations

Sample policy (see README.md):
  * rows with Dokumenttype (kode) == 0 (sluttseddel, sales note) only;
    Dokumenttype 1 (landingsseddel) lines carry the not-yet-sold residual
    weight (almost always 0) and are excluded and counted; any other
    Dokumenttype is fatal (the documentation says the table holds only 0/1);
  * Salgslag (kode) in INCLUDED (organisations that report Produktvekt on the
    0.01 kg lattice) are emitted; COARSE organisations (0.1 kg / 1 kg
    reporting) and code 10 / any other code are excluded and counted;
  * Produktvekt is parsed with Decimal after ',' -> '.', must match
    ^-?[0-9]+(,[0-9]+)?$, must have at most 2 decimals (fatal otherwise),
    is multiplied by 100 and stored as uint32 (fatal if >= 2^32);
    empty and negative values are excluded and counted (fatal above 0.1 % of
    the included lines);
  * values keep the published row order inside each (year, Salgslag) group.

Pure standard library.
"""
import argparse
import array
import collections
import concurrent.futures
import csv
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import zipfile
from decimal import Decimal

DATASET_ID = "fiskeridir_landing_notes_product_weight_10g_u32"
SERIES_ID = "produktvekt_10g_u32"
YEARS = list(range(2018, 2024))
INCLUDED = ("2", "3", "4", "6")       # Skagerakfisk/Fiskehav, Rogaland, Vest-Norges, Sunnmore og Romsdal
COARSE = ("7", "8")                   # Norges Rafisklag (0.1 kg), Norges Sildesalgslag (1 kg)
REQUIRED = ("Dokumentnummer", "Dokumenttype (kode)", "Salgslag (kode)", "Salgslag",
            "Linjenummer", "Fangstår", "Landingsmåned (kode)", "Produktvekt")
U32_MAX = 0xFFFFFFFF
WEIGHT_RE = re.compile(r"^-?[0-9]+(,[0-9]+)?$")
MIN_INCLUDED_HUNDREDTHS_SHARE = 0.01  # included sample must really use the 0.01 kg digit (observed 3.1-26%)
MAX_COARSE_HUNDREDTHS_SHARE = 0.005   # excluded orgs must really be coarse
MAX_DROPPED_SHARE = 0.001             # empty + negative among included lines
# The only Produktvekt values in the pinned 2018-2023 files with more than two
# decimals (found by a full scan of all six years): one 2022 Sunnmore og Romsdal
# sales note of live wrasse. They are dropped and counted (not rounded); any other
# value with more than two decimals stays fatal. Key: (year, Salgslag, Dokumentnummer,
# Linjenummer) -> exact Produktvekt text.
KNOWN_OFF_LATTICE = {(2022, "6", "274712", "1"): "9,576",   # Berggylt, Levende
                     (2022, "6", "274712", "2"): "8,184"}   # Bergnebb, Levende
csv.field_size_limit(1 << 24)


class Bad(Exception):
    pass


def read_pins(recipe_dir):
    path = os.path.join(recipe_dir, "scripts", "pins.tsv")
    with open(path, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    head = lines[0].split("\t")
    pins = {}
    for ln in lines[1:]:
        if not ln.strip():
            continue
        r = dict(zip(head, ln.split("\t")))
        pins[int(r["year"])] = r
    if sorted(pins) != YEARS:
        raise Bad("pins.tsv years %r != %r" % (sorted(pins), YEARS))
    return pins


def parse_weight(s):
    """Return ('ok', int 10 g units) | ('missing', None) | ('negative', None).

    Raises Bad on malformed text, > 2 decimals or uint32 overflow."""
    if s == "":
        return "missing", None
    if not WEIGHT_RE.match(s):
        raise Bad("malformed Produktvekt %r" % s)
    if s.startswith("-"):
        return "negative", None
    if "," in s and len(s.split(",", 1)[1]) > 2:
        raise Bad("Produktvekt %r has more than 2 decimals" % s)
    d = Decimal(s.replace(",", ".")) * 100
    if d != d.to_integral_value():
        raise Bad("Produktvekt %r is not on the 0.01 kg lattice" % s)
    v = int(d)
    if not 0 <= v <= U32_MAX:
        raise Bad("Produktvekt %r -> %d outside uint32" % (s, v))
    return "ok", v


def header_index(header):
    header = [h.strip().lstrip("\ufeff").strip('"').strip() for h in header]
    ix = {}
    for name in REQUIRED:
        hits = [i for i, h in enumerate(header) if h == name]
        if len(hits) != 1:
            raise Bad("column %r found %d times in header" % (name, len(hits)))
        ix[name] = hits[0]
    return ix, len(header)


def open_member_text(zip_path, member):
    zf = zipfile.ZipFile(zip_path)
    raw = zf.open(member)
    return zf, io.TextIOWrapper(raw, encoding="utf-8-sig", newline="")


def process_year(zip_path, year, member):
    """Stream one year CSV; return (groups, stats). groups[code] = (bytes, names, months)."""
    zf, txt = open_member_text(zip_path, member)
    try:
        rd = csv.reader(txt, delimiter=";", quotechar='"', strict=True)
        ix, ncol = header_index(next(rd))
        i_dt, i_sl, i_sn = ix["Dokumenttype (kode)"], ix["Salgslag (kode)"], ix["Salgslag"]
        i_doc, i_line, i_pv = ix["Dokumentnummer"], ix["Linjenummer"], ix["Produktvekt"]
        i_yr, i_mo = ix["Fangstår"], ix["Landingsmåned (kode)"]
        vals = {c: array.array("I") for c in INCLUDED}
        names = {c: collections.Counter() for c in INCLUDED}
        months = {c: collections.defaultdict(lambda: [0, 0]) for c in INCLUDED}
        st = {"rows": 0, "doc_type": collections.Counter(), "sales_rows_by_code": collections.Counter(),
              "fangstar": collections.Counter(), "missing": collections.Counter(),
              "negative": collections.Counter(), "coarse": {c: [0, 0, 0] for c in COARSE},
              "dup_keys": 0, "off_lattice_dropped": []}
        keys = set()
        for n, row in enumerate(rd, start=2):
            if len(row) != ncol:
                raise Bad("%d line %d: %d fields != %d" % (year, n, len(row), ncol))
            st["rows"] += 1
            dt = row[i_dt].strip()
            st["doc_type"][dt] += 1
            if dt == "1":
                continue
            if dt != "0":
                raise Bad("%d line %d: unexpected Dokumenttype %r" % (year, n, dt))
            code = row[i_sl].strip()
            st["sales_rows_by_code"][code] += 1
            pv = row[i_pv].strip()
            ol = (year, code, row[i_doc].strip(), row[i_line].strip())
            if KNOWN_OFF_LATTICE.get(ol) == pv:
                st["off_lattice_dropped"].append(list(ol[1:]) + [pv])
                continue
            kind, v = parse_weight(pv)
            if code in INCLUDED:
                st["fangstar"][row[i_yr].strip()] += 1
                if kind != "ok":
                    st[kind][code] += 1
                    continue
                vals[code].append(v)
                names[code][row[i_sn].strip()] += 1
                m = months[code][row[i_mo].strip()]
                m[0] += 1
                if v % 10:
                    m[1] += 1
                k = "%s|%s|%s" % (code, row[i_doc].strip(), row[i_line].strip())
                if k in keys:
                    st["dup_keys"] += 1
                else:
                    keys.add(k)
            elif code in COARSE and kind == "ok":
                c = st["coarse"][code]
                c[0] += 1
                if v % 10:
                    c[1] += 1
                if v % 100:
                    c[2] += 1
    finally:
        txt.close()
        zf.close()
    want = sorted([list(k[1:]) + [t] for k, t in KNOWN_OFF_LATTICE.items() if k[0] == year])
    if sorted(st["off_lattice_dropped"]) != want:
        raise Bad("%d: allow-listed off-lattice lines seen %r != expected %r"
                  % (year, st["off_lattice_dropped"], want))
    groups = {}
    for c in INCLUDED:
        if len(vals[c]):
            groups[c] = (vals[c].tobytes(), dict(names[c]), {k: list(v) for k, v in months[c].items()})
    for k in ("doc_type", "sales_rows_by_code", "fangstar", "missing", "negative"):
        st[k] = dict(st[k])
    return groups, st


def check_year(year, groups, st, min_incl=MIN_INCLUDED_HUNDREDTHS_SHARE,
               max_coarse=MAX_COARSE_HUNDREDTHS_SHARE, max_drop=MAX_DROPPED_SHARE):
    if not groups:
        raise Bad("%d: no included rows" % year)
    for c, (raw, _, _) in groups.items():
        v = array.array("I")
        v.frombytes(raw)
        share = sum(1 for x in v if x % 10) / len(v)
        if share < min_incl:
            raise Bad("%d Salgslag %s: only %.4f of values use the 0.01 kg digit" % (year, c, share))
    for c, (n, n10, _) in st["coarse"].items():
        if n and n10 / n > max_coarse:
            raise Bad("%d Salgslag %s (excluded as coarse) has %.4f values with a 0.01 kg digit; "
                      "exclusion rationale no longer holds" % (year, c, n10 / n))
    kept = sum(len(raw) // 4 for raw, _, _ in groups.values())
    dropped = sum(st["missing"].values()) + sum(st["negative"].values())
    if dropped > max_drop * (kept + dropped):
        raise Bad("%d: %d empty/negative Produktvekt among %d included lines" % (year, dropped, kept + dropped))


def cmd_validate_zip(a):
    pins = read_pins(a.recipe_dir)
    p = pins[a.year]
    size = os.path.getsize(a.file)
    if size != int(p["zip_bytes"]):
        raise Bad("%s: size %d != pinned %s" % (a.file, size, p["zip_bytes"]))
    try:
        zf = zipfile.ZipFile(a.file)
    except zipfile.BadZipFile as e:
        raise Bad("%s: not a zip (%s)" % (a.file, e))
    with zf:
        infos = zf.infolist()
        if len(infos) != 1 or infos[0].filename != p["member"]:
            raise Bad("members %r != [%s]" % ([i.filename for i in infos], p["member"]))
        info = infos[0]
        if "%08x" % info.CRC != p["crc32"] or info.file_size != int(p["uncompressed_bytes"]):
            raise Bad("member crc/size %08x/%d != pinned %s/%s" % (info.CRC, info.file_size, p["crc32"], p["uncompressed_bytes"]))
        if info.compress_type != zipfile.ZIP_DEFLATED:
            raise Bad("unexpected compression %d" % info.compress_type)
        with zf.open(info) as raw:
            head = io.TextIOWrapper(raw, encoding="utf-8-sig", newline="").readline()
        header_index(next(csv.reader([head], delimiter=";", quotechar='"')))
        if a.full:
            with zf.open(info) as raw:   # zipfile raises BadZipFile on CRC mismatch at EOF
                n = 0
                while True:
                    b = raw.read(1 << 22)
                    if not b:
                        break
                    n += len(b)
            if n != info.file_size:
                raise Bad("inflated %d bytes != %d" % (n, info.file_size))
    if a.full and p.get("sha256"):
        h = hashlib.sha256()
        with open(a.file, "rb") as fh:
            for b in iter(lambda: fh.read(1 << 22), b""):
                h.update(b)
        if h.hexdigest() != p["sha256"]:
            raise Bad("sha256 %s != pinned %s" % (h.hexdigest(), p["sha256"]))
    print("valid %s%s" % (os.path.basename(a.file), " (full)" if a.full else ""))


def median(sv):
    n = len(sv)
    return sv[n // 2] if n % 2 else (sv[n // 2 - 1] + sv[n // 2]) // 2


def _worker(args):
    zip_path, year, member = args
    groups, st = process_year(zip_path, year, member)
    check_year(year, groups, st)
    return year, groups, st


def cmd_build(a):
    if sys.byteorder != "little":
        raise Bad("big-endian host not supported")
    pins = read_pins(a.recipe_dir)
    dl = os.path.join(a.data_root, "downloads", DATASET_ID)
    sdir = os.path.join(a.data_root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(a.data_root, "index", DATASET_ID)
    os.makedirs(sdir, exist_ok=True)
    os.makedirs(idir, exist_ok=True)
    jobs = [(os.path.join(dl, "fangstdata_%d.csv.zip" % y), y, pins[y]["member"]) for y in YEARS]
    for j in jobs:
        if not os.path.isfile(j[0]):
            raise Bad("missing download %s (run download.sh)" % j[0])
    results = {}
    with concurrent.futures.ProcessPoolExecutor(max_workers=min(len(jobs), os.cpu_count() or 1)) as ex:
        for year, groups, st in ex.map(_worker, jobs):
            results[year] = (groups, st)
            print("%d parsed rows=%d doc_types=%s" % (year, st["rows"], st["doc_type"]), flush=True)
    index, report = [], {"years": {}, "samples": {}}
    for y in YEARS:
        groups, st = results[y]
        report["years"][str(y)] = st
        for c in INCLUDED:
            if c not in groups:
                continue
            raw, names, months = groups[c]
            v = array.array("I")
            v.frombytes(raw)
            rel = "samples/%s/%s/%d_salgslag%s.bin" % (DATASET_ID, SERIES_ID, y, c)
            with open(os.path.join(a.data_root, rel), "wb") as fh:
                fh.write(raw)
            sv = sorted(v)
            cnt = collections.Counter(v)
            name = max(names.items(), key=lambda kv: (kv[1], kv[0]))[0]
            s = {"values": len(v), "zeros": cnt.get(0, 0), "min": sv[0], "max": sv[-1], "median": median(sv),
                 "distinct": len(cnt), "top_fill": round(cnt.most_common(1)[0][1] / len(v), 6),
                 "share_hundredths_digit": round(sum(1 for x in v if x % 10) / len(v), 6),
                 "share_whole_kg": round(sum(1 for x in v if x % 100 == 0) / len(v), 6),
                 "gt_65535": sum(1 for x in v if x > 65535), "salgslag_names": names,
                 "months": {m: {"n": n, "hundredths": h} for m, (n, h) in sorted(months.items())},
                 "sha256": hashlib.sha256(raw).hexdigest()}
            report["samples"][rel] = s
            index.append({"dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
                          "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
                          "element_size_bytes": 4, "sample_size_bytes": len(raw), "value_count": len(v),
                          "year": y, "salgslag_code": int(c), "salgslag_name": name,
                          "source_member": pins[y]["member"], "min": s["min"], "max": s["max"],
                          "sha256": s["sha256"]})
            print("%d salgslag %s (%s): values=%d zeros=%d median=%d max=%d hundredths=%.3f whole_kg=%.3f"
                  % (y, c, name, s["values"], s["zeros"], s["median"], s["max"],
                     s["share_hundredths_digit"], s["share_whole_kg"]), flush=True)
        print("%d excluded: landing-note lines=%d coarse=%s other_codes=%s missing=%s negative=%s "
              "off_lattice=%s dup_keys=%d fangstar=%s"
              % (y, st["doc_type"].get("1", 0), st["coarse"],
                 {k: n for k, n in st["sales_rows_by_code"].items() if k not in INCLUDED + COARSE},
                 st["missing"], st["negative"], st["off_lattice_dropped"], st["dup_keys"], st["fangstar"]), flush=True)
    with open(os.path.join(idir, "samples.jsonl"), "w") as fh:
        for r in index:
            fh.write(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n")
    tv = sum(r["value_count"] for r in index)
    sizes = sorted(r["value_count"] for r in index)
    report["totals"] = {"samples": len(index), "values": tv, "bytes": 4 * tv,
                        "median_sample_values": median(sizes), "min_sample_values": sizes[0],
                        "max": max(r["max"] for r in index),
                        "gt_65535": sum(s["gt_65535"] for s in report["samples"].values())}
    with open(os.path.join(idir, "build_report.json"), "w") as fh:
        json.dump(report, fh, indent=1, sort_keys=True, ensure_ascii=False)
    print("totals", json.dumps(report["totals"], sort_keys=True))


# ---------------------------------------------------------------- selftest

def _synth_zip(path, lines, member="fangstdata_2018.csv"):
    body = "\ufeff" + "\n".join(lines) + "\n"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(member, body.encode("utf-8"))


def _row(dt, code, name, doc, line, pv, extra='"x;y"'):
    # columns: Dokumentnummer;Dokumenttype (kode);Salgslag (kode);Salgslag;Fangstår;
    #          Landingsmåned (kode);Linjenummer;Fritekst;Produktvekt;Rundvekt
    return '%s;%s;%s;"%s";2018;"03";%s;%s;%s;0' % (doc, dt, code, name, line, extra, pv)


HEAD = ('"Dokumentnummer";"Dokumenttype (kode)";"Salgslag (kode)";"Salgslag";"Fangstår";'
        '"Landingsmåned (kode)";"Linjenummer";"Fritekst";"Produktvekt";"Rundvekt"')


def cmd_selftest(_a):
    assert parse_weight("12") == ("ok", 1200)
    assert parse_weight("12,5") == ("ok", 1250)
    assert parse_weight("12,34") == ("ok", 1234)
    assert parse_weight("0") == ("ok", 0)
    assert parse_weight("3497220") == ("ok", 349722000)
    assert parse_weight("42949672,95") == ("ok", U32_MAX)
    assert parse_weight("") == ("missing", None)
    assert parse_weight("-3,5") == ("negative", None)
    for bad in ("1,234", "1.5", "abc", "1e3", "42949672,96", " 1", "1,", ",5"):
        try:
            parse_weight(bad)
        except Bad:
            continue
        raise SystemExit("selftest: parse_weight accepted %r" % bad)
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "y.zip")
        good = [HEAD,
                _row(0, 4, "Vest-Norges Fiskesalslag", 1, 1, "12,34"),
                _row(1, 4, "Vest-Norges Fiskesalslag", 2, 1, "0"),           # landing note: excluded
                _row(0, 7, "Norges Råfisklag", 3, 1, "100,55"),                # coarse: excluded
                _row(0, 6, "Sunnmøre og Romsdal Fiskesalslag", 4, 1, "18600"),
                _row(0, 4, "Vest-Norges Fiskesalslag", 1, 2, "7,1", extra='"multi\nline ""q"""'),
                _row(0, 10, "Fangst registrert på annen måte", 5, 1, "3"),    # other: excluded
                _row(0, 4, "Vest-Norges Fiskesalslag", 1, 3, "-2,5"),         # negative: excluded
                _row(0, 6, "Sunnmøre og Romsdal Fiskesalslag", 4, 2, "")]     # missing: excluded
        _synth_zip(p, good)
        groups, st = process_year(p, 2018, "fangstdata_2018.csv")
        v4 = array.array("I"); v4.frombytes(groups["4"][0])
        v6 = array.array("I"); v6.frombytes(groups["6"][0])
        assert list(v4) == [1234, 710], list(v4)
        assert list(v6) == [1860000], list(v6)
        assert set(groups) == {"4", "6"}
        assert st["doc_type"] == {"0": 7, "1": 1}, st["doc_type"]
        assert st["coarse"]["7"] == [1, 1, 1] and st["negative"] == {"4": 1} and st["missing"] == {"6": 1}
        assert st["sales_rows_by_code"]["10"] == 1
        assert groups["4"][0] == (1234).to_bytes(4, "little") + (710).to_bytes(4, "little")
        # check_year thresholds: Sunnmore sample has no hundredths digit -> must fail at default threshold
        try:
            check_year(2018, groups, st)
            raise SystemExit("selftest: check_year accepted a sample without 0.01 kg digits")
        except Bad:
            pass
        try:
            check_year(2018, groups, st, min_incl=0.0, max_drop=1.0)
            raise SystemExit("selftest: check_year accepted a coarse org with 0.01 kg digits")
        except Bad:
            pass
        check_year(2018, groups, st, min_incl=0.0, max_coarse=1.0, max_drop=1.0)
        bad_sets = [
            [HEAD, _row(0, 4, "V", 1, 1, "1,234")],                # 3 decimals
            [HEAD, _row(3, 4, "V", 1, 1, "1")],                    # unknown doc type
            [HEAD, _row(0, 4, "V", 1, 1, "1") + ";extra"],         # field count
            [HEAD.replace('"Produktvekt"', '"Produktvekt2"'), _row(0, 4, "V", 1, 1, "1")],
            [HEAD, _row(0, 4, "V", 1, 1, "99999999")],             # overflow
        ]
        for i, lines in enumerate(bad_sets):
            _synth_zip(p, lines)
            try:
                process_year(p, 2018, "fangstdata_2018.csv")
            except (Bad, csv.Error):
                continue
            raise SystemExit("selftest: bad set %d accepted" % i)
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    v = sub.add_parser("validate-zip")
    v.add_argument("--file", required=True)
    v.add_argument("--year", type=int, required=True)
    v.add_argument("--recipe-dir", required=True)
    v.add_argument("--full", action="store_true")
    b = sub.add_parser("build")
    b.add_argument("--data-root", required=True)
    b.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    try:
        {"selftest": cmd_selftest, "validate-zip": cmd_validate_zip, "build": cmd_build}[a.cmd](a)
    except Bad as e:
        sys.exit("ERROR: %s" % e)


if __name__ == "__main__":
    main()
