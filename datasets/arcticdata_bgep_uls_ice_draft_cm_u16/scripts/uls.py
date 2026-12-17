#!/usr/bin/env python3
"""BGEP moored upward-looking-sonar ice draft: discover / check / build / verify.

Pure standard library. The source is one ZIP per mooring-year holding a single
deflate member uls<YY><m>_draft.dat with two '%' header lines followed by fixed
22-byte lines 'YYYYMMDD hhmmss draft_m' (time right-justified, draft '%6.2f').
Each mooring-year becomes one little-endian uint16 sample of draft in integer
centimetres (draft_m * 100, exact on the 0.01 m lattice).
"""
from __future__ import annotations

import argparse
import array
import collections
import contextlib
import datetime
import hashlib
import io
import json
import os
import re
import struct
import sys
import tempfile
import tomllib
import urllib.parse
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

DATASET_ID = "arcticdata_bgep_uls_ice_draft_cm_u16"
SERIES_ID = "bgep_uls_ice_draft_cm_u16"
SOLR = "https://arcticdata.io/metacat/d1/mn/v2/query/solr/"
HEADER2 = "%date time(UTC) draft(m)"
HEADER1_RE = re.compile(r"^%BG (\d{4})-(\d{4}) Mooring ([ABCD]): .+ N, .+ W$")
LICENSE_RE = re.compile(
    r"<intellectualRights>\s*<para>\s*This work is licensed under the Creative Commons "
    r"Attribution 4\.0 International License\.\s*To view a copy of this license, visit "
    r"http://creativecommons\.org/licenses/by/4\.0/\.\s*</para>\s*</intellectualRights>"
)
DRAFT_RE = re.compile(rb"^[0-9]{1,3}\.[0-9]{2}$")
LINE_BYTES = 22
CADENCE_S = 2
TSV_COLUMNS = [
    "tag", "file_name", "object_id", "zip_size", "zip_sha256", "member_name",
    "member_size", "member_crc32", "header1", "expected_rows", "eml_doi",
    "eml_size", "eml_sha256", "title",
]
# 2 mooring-years per deployment year 2003-2012, 5 per mooring A/B/C/D.
SELECTION = [
    "03a", "03c", "04b", "04c", "05a", "05c", "06c", "06d", "07b", "07c",
    "08a", "08d", "09a", "09d", "10b", "10d", "11a", "11b", "12b", "12d",
]
MAX_ZERO_FRACTION = 0.95
MIN_DISTINCT = 200
HIGH_KEEL_CM = 3000  # reported, not filtered


def fail(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def read_table(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    if head != TSV_COLUMNS:
        fail(f"{path}: unexpected columns {head}")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        vals = line.split("\t")
        if len(vals) != len(head):
            fail(f"{path}: bad row {line!r}")
        row = dict(zip(head, vals))
        for k in ("zip_size", "member_size", "member_crc32", "expected_rows", "eml_size"):
            row[k] = int(row[k])
        rows.append(row)
    return rows


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------- zip

def open_member(zip_path: Path, member_name: str, member_size: int | None = None,
                member_crc: int | None = None):
    zf = zipfile.ZipFile(zip_path)
    infos = zf.infolist()
    if len(infos) != 1:
        fail(f"{zip_path.name}: expected exactly 1 member, found {len(infos)}")
    info = infos[0]
    if info.filename != member_name:
        fail(f"{zip_path.name}: member {info.filename!r} != {member_name!r}")
    if info.compress_type != zipfile.ZIP_DEFLATED:
        fail(f"{zip_path.name}: compress_type {info.compress_type} is not deflate (8); deflate64 etc. refused")
    if info.flag_bits & 0x1:
        fail(f"{zip_path.name}: encrypted member")
    if member_size is not None and info.file_size != member_size:
        fail(f"{zip_path.name}: member size {info.file_size} != pinned {member_size}")
    if member_crc is not None and info.CRC != member_crc:
        fail(f"{zip_path.name}: member CRC {info.CRC} != pinned {member_crc}")
    return zf, zf.open(info)


# ------------------------------------------------------------------ build parser

def parse_member(stream, header1: str | None):
    """Primary parser (build). Returns (array('H'), stats, gaps).

    Fatal on: header variants, '%' lines after the header, malformed lines,
    drafts not of the exact form d.dd (negative, NaN, sentinel text), and
    timestamps that are not valid calendar times.
    """
    out = array.array("H")
    draft_cache: dict[bytes, int] = {}
    day_cache: dict[bytes, int] = {}
    gaps = []
    nonpos = 0
    prev_t = None
    first_t = last_t = None
    headers = []
    row = 0
    epoch = datetime.date(1970, 1, 1)
    for lineno, raw in enumerate(stream, 1):
        if raw.startswith(b"%"):
            if row:
                fail(f"'%' line after data at line {lineno}")
            headers.append(raw.rstrip(b"\r\n").decode("ascii"))
            continue
        if len(headers) != 2:
            fail(f"expected 2 header lines, found {len(headers)}")
        parts = raw.split()
        if len(parts) != 3:
            fail(f"line {lineno}: expected 3 fields, got {raw!r}")
        d, t, v = parts
        cm = draft_cache.get(v)
        if cm is None:
            if not DRAFT_RE.match(v):
                fail(f"line {lineno}: draft {v!r} is not a non-negative 0.01 m lattice value")
            cm = int(v[:-3]) * 100 + int(v[-2:])
            if cm > 65535:
                fail(f"line {lineno}: draft {v!r} exceeds uint16 cm")
            draft_cache[v] = cm
        day = day_cache.get(d)
        if day is None:
            if len(d) != 8 or not d.isdigit():
                fail(f"line {lineno}: bad date {d!r}")
            try:
                day = (datetime.date(int(d[:4]), int(d[4:6]), int(d[6:])) - epoch).days
            except ValueError:
                fail(f"line {lineno}: invalid date {d!r}")
            day_cache[d] = day
        if not t.isdigit() or len(t) > 6:
            fail(f"line {lineno}: bad time {t!r}")
        ti = int(t)
        hh, rem = divmod(ti, 10000)
        mm, ss = divmod(rem, 100)
        if hh > 23 or mm > 59 or ss > 59:
            fail(f"line {lineno}: invalid time {t!r}")
        ts = day * 86400 + hh * 3600 + mm * 60 + ss
        if prev_t is not None:
            delta = ts - prev_t
            if delta != CADENCE_S:
                if delta <= 0:
                    nonpos += 1
                gaps.append((row, delta))
        else:
            first_t = ts
        prev_t = last_t = ts
        out.append(cm)
        row += 1
    if len(headers) != 2:
        fail(f"expected 2 header lines, found {len(headers)}")
    if not HEADER1_RE.match(headers[0]):
        fail(f"unexpected header line 1 {headers[0]!r}")
    if header1 is not None and headers[0] != header1:
        fail(f"header line 1 {headers[0]!r} != pinned {header1!r}")
    if headers[1] != HEADER2:
        fail(f"unexpected header line 2 {headers[1]!r}")
    if row == 0:
        fail("no data rows")
    if sys.byteorder != "little":
        out.byteswap()
    stats = summarize(out)
    stats.update({
        "header_line": headers[0],
        "start_utc": iso(first_t),
        "end_utc": iso(last_t),
        "cadence_s": CADENCE_S,
        "gap_count": len(gaps),
        "nonpositive_time_steps": nonpos,
        "max_time_step_s": max([CADENCE_S] + [g[1] for g in gaps]),
        "missing_seconds_in_gaps": sum(g[1] - CADENCE_S for g in gaps if g[1] > CADENCE_S),
    })
    return out, stats, gaps


def summarize(values: array.array) -> dict:
    n = len(values)
    hist = collections.Counter(values)
    zeros = hist.get(0, 0)
    return {
        "value_count": n,
        "min": min(hist),
        "max": max(hist),
        "distinct_values": len(hist),
        "zero_count": zeros,
        "zero_fraction": round(zeros / n, 6),
        "mode_value": hist.most_common(1)[0][0],
        "mode_fraction": round(hist.most_common(1)[0][1] / n, 6),
        "values_over_3000cm": sum(c for v, c in hist.items() if v > HIGH_KEEL_CM),
        "mean_cm": round(sum(v * c for v, c in hist.items()) / n, 3),
    }


def iso(ts: int) -> str:
    return datetime.datetime.fromtimestamp(ts, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ----------------------------------------------------------------- verify parser

def reparse_member(stream):
    """Independent parser (verify): text decode, float parse, datetime arithmetic."""
    vals = array.array("H")
    cache: dict[str, int] = {}
    days: dict[str, datetime.datetime] = {}
    gaps = 0
    prev = None
    nhead = 0
    for raw in io.TextIOWrapper(stream, encoding="ascii", newline=None):
        if raw[0] == "%":
            nhead += 1
            if len(vals):
                raise ValueError("header after data")
            continue
        date_s, time_s, draft_s = raw.split()
        cm = cache.get(draft_s)
        if cm is None:
            x = float(draft_s)
            if not (x == x) or x < 0:
                raise ValueError(f"bad draft {draft_s!r}")
            cm = int(round(x * 100.0))
            if abs(x * 100.0 - cm) > 1e-6 or f"{cm / 100:.2f}" != draft_s:
                raise ValueError(f"off-lattice draft {draft_s!r}")
            if not 0 <= cm <= 65535:
                raise ValueError(f"out of range {draft_s!r}")
            cache[draft_s] = cm
        base = days.get(date_s)
        if base is None:
            base = days[date_s] = datetime.datetime.strptime(date_s, "%Y%m%d")
        stamp = base + datetime.timedelta(
            hours=int(time_s[:-4] or 0), minutes=int(time_s[-4:-2] or 0), seconds=int(time_s[-2:]))
        if prev is not None and (stamp - prev).total_seconds() != CADENCE_S:
            gaps += 1
        prev = stamp
        vals.append(cm)
    if nhead != 2:
        raise ValueError(f"{nhead} header lines")
    if sys.byteorder != "little":
        vals.byteswap()
    return vals, gaps


# ---------------------------------------------------------------------- selftest

def synth_text(values_m: list[str], times: list[tuple[str, int]], h1: str) -> bytes:
    lines = [h1, HEADER2]
    for (d, t), v in zip(times, values_m):
        lines.append(f"{d} {t:6d} {v:>5s}")
    return ("\n".join(lines) + "\n").encode("ascii")


def selftest() -> None:
    h1 = "%BG 2009-2010 Mooring A: 75 0.002 N, 150 0.110 W"
    vals = ["0.00", "0.81", "1.09", "10.25", "29.99", "0.00", "3.40", "45.12"]
    times = [("20091231", 235956), ("20091231", 235958), ("20100101", 0), ("20100101", 2),
             ("20100101", 4), ("20100101", 10), ("20100101", 12), ("20100101", 14)]
    text = synth_text(vals, times, h1)
    assert all(len(l) == LINE_BYTES - 1 for l in text.split(b"\n")[2:-1]), "synthetic line width"
    with tempfile.TemporaryDirectory() as tmp:
        zp = Path(tmp) / "uls09a_draft.zip"
        with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("uls09a_draft.dat", text)
        zf, fh = open_member(zp, "uls09a_draft.dat", len(text))
        arr, stats, gaps = parse_member(io.BufferedReader(fh, 1 << 20), h1)
        zf.close()
        assert list(arr) == [0, 81, 109, 1025, 2999, 0, 340, 4512], list(arr)
        assert arr.tobytes()[:4] == struct.pack("<HH", 0, 81)
        assert gaps == [(5, 6)], gaps
        assert stats["zero_count"] == 2 and stats["gap_count"] == 1 and stats["missing_seconds_in_gaps"] == 4
        assert stats["start_utc"] == "2009-12-31T23:59:56Z" and stats["end_utc"] == "2010-01-01T00:00:14Z"
        zf, fh = open_member(zp, "uls09a_draft.dat")
        arr2, g2 = reparse_member(fh)
        zf.close()
        assert arr2 == arr and g2 == 1
        # stored (non-deflate) member must be refused
        zs = Path(tmp) / "stored.zip"
        with zipfile.ZipFile(zs, "w", zipfile.ZIP_STORED) as zf:
            zf.writestr("uls09a_draft.dat", text)
        if _fails(lambda: open_member(zs, "uls09a_draft.dat")) is False:
            raise AssertionError("stored member accepted")
    # malformed / negative / sentinel / third header line rejected
    for bad in (["-0.05"], ["NaN"], ["-9.99"], ["1.5"]):
        t = synth_text(bad, times[:1], h1)
        if _fails(lambda: parse_member(io.BytesIO(t), h1)) is False:
            raise AssertionError(f"accepted bad draft {bad}")
    t = synth_text(["0.10"], times[:1], h1).replace(HEADER2.encode(), HEADER2.encode() + b"\n%extra")
    if _fails(lambda: parse_member(io.BytesIO(t), h1)) is False:
        raise AssertionError("accepted 3 header lines")
    print("selftest_ok")


def _fails(fn) -> bool:
    try:
        with contextlib.redirect_stderr(io.StringIO()):
            fn()
    except SystemExit:
        return True
    except Exception:
        return True
    return False


# ---------------------------------------------------------------------- discover

def cmd_discover(args) -> None:
    listing = json.loads(Path(args.listing).read_text())["response"]["docs"]
    zips = {d["fileName"]: d for d in listing if d["fileName"].endswith("_draft.zip")}
    emls = json.loads(Path(args.eml_listing).read_text())["response"]["docs"]
    eml_by_id = {d["identifier"]: d for d in emls}
    rows = []
    for tag in SELECTION:
        name = f"uls{tag}_draft.zip"
        d = zips[name]
        if d.get("checksumAlgorithm") != "SHA-256":
            fail(f"{name}: checksum algorithm {d.get('checksumAlgorithm')}")
        tail = Path(args.probe_dir, f"{tag}.tail").read_bytes()
        head = Path(args.probe_dir, f"{tag}.head").read_bytes()
        size = int(d["size"])
        i = tail.rfind(b"PK\x05\x06")
        n = struct.unpack("<H", tail[i + 10:i + 12])[0]
        cdsize, cdoff = struct.unpack("<II", tail[i + 12:i + 20])
        cd = tail[cdoff - (size - len(tail)):][:cdsize]
        if n != 1 or cd[:4] != b"PK\x01\x02":
            fail(f"{name}: unexpected central directory")
        flag, meth = struct.unpack("<HH", cd[8:12])
        crc, _csz, usz, fnl = struct.unpack("<IIIH", cd[16:30])
        member = cd[46:46 + fnl].decode()
        if meth != 8:
            fail(f"{name}: method {meth}")
        lfnl, lexl = struct.unpack("<HH", head[26:30])
        import zlib
        txt = zlib.decompressobj(-15).decompress(head[30 + lfnl + lexl:]).decode("ascii")
        h1, h2 = txt.split("\n")[:2]
        if h2 != HEADER2 or not HEADER1_RE.match(h1):
            fail(f"{name}: header {h1!r} {h2!r}")
        body = usz - len(h1) - len(h2) - 2
        if body % LINE_BYTES:
            fail(f"{name}: body {body} not a multiple of {LINE_BYTES}")
        eml_doi = [x for x in d["isDocumentedBy"] if x.startswith("doi:") and x in eml_by_id
                   and not eml_by_id[x].get("obsoletedBy")]
        if len(eml_doi) != 1:
            fail(f"{name}: current DOI EML ambiguous {eml_doi}")
        eml_path = Path(args.eml_dir, eml_doi[0].replace("doi:10.18739/", "") + ".xml")
        eml_text = eml_path.read_text(encoding="utf-8")
        if not LICENSE_RE.search(eml_text):
            fail(f"{eml_doi[0]}: CC BY 4.0 sentence not found")
        rows.append([tag, name, d["identifier"], str(size), d["checksum"], member, str(usz),
                     str(crc), h1, str(body // LINE_BYTES), eml_doi[0],
                     str(eml_path.stat().st_size), sha256_file(eml_path), eml_by_id[eml_doi[0]]["title"]])
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("\t".join(TSV_COLUMNS) + "\n")
        for r in rows:
            fh.write("\t".join(r) + "\n")
    print(f"wrote {args.out} rows={len(rows)}")


LISTING_QUERY = ("fileName:uls*draft.zip AND -obsoletedBy:*")


def cmd_discover_urls(args) -> None:
    """Stage 1/2 of discover: print 'out_name<TAB>url<TAB>range' fetch plans."""
    if args.stage == "listing":
        print("listing.json\t" + SOLR + "?q=" + urllib.parse.quote(LISTING_QUERY, safe="") +
              "&fl=identifier,fileName,size,checksum,checksumAlgorithm,isDocumentedBy&rows=500&wt=json\t-")
        return
    docs = {d["fileName"]: d for d in json.loads(Path(args.listing).read_text())["response"]["docs"]}
    base = SOLR.replace("query/solr/", "object/")
    if args.stage == "probes":
        dois = []
        for tag in SELECTION:
            d = docs[f"uls{tag}_draft.zip"]
            size = int(d["size"])
            print(f"{tag}.head\t{base}{d['identifier']}\t0-131071")
            print(f"{tag}.tail\t{base}{d['identifier']}\t{size - 65536}-{size - 1}")
            dois += [x for x in d["isDocumentedBy"] if x.startswith("doi:")]
        q = "identifier:(" + " OR ".join(f'"{x}"' for x in dois) + ")"
        print("eml_listing.json\t" + SOLR + "?q=" + urllib.parse.quote(q, safe="") +
              "&fl=identifier,size,obsoletedBy,title&rows=500&wt=json\t-")
    else:  # emls
        emls = {d["identifier"]: d for d in json.loads(Path(args.eml_listing).read_text())["response"]["docs"]}
        for tag in SELECTION:
            for x in docs[f"uls{tag}_draft.zip"]["isDocumentedBy"]:
                if x in emls and not emls[x].get("obsoletedBy"):
                    print(f"eml/{x.replace('doi:10.18739/', '')}.xml\t{base}{x}\t-")


def cmd_listing_url(args) -> None:
    rows = read_table(Path(args.table))
    ids = [r["object_id"] for r in rows] + [r["eml_doi"] for r in rows]
    q = "identifier:(" + " OR ".join(f'"{i}"' for i in ids) + ")"
    print(SOLR + "?q=" + urllib.parse.quote(q, safe="") +
          "&fl=identifier,fileName,size,checksum,checksumAlgorithm,obsoletedBy&rows=200&wt=json")


def cmd_check_listing(args) -> None:
    rows = read_table(Path(args.table))
    docs = {d["identifier"]: d for d in json.loads(Path(args.listing).read_text())["response"]["docs"]}
    for r in rows:
        d = docs.get(r["object_id"])
        if d is None:
            fail(f"{r['file_name']}: object {r['object_id']} not in listing")
        if d.get("fileName") != r["file_name"] or int(d["size"]) != r["zip_size"] or d.get("checksum") != r["zip_sha256"]:
            fail(f"{r['file_name']}: listing drift {d}")
        if d.get("obsoletedBy"):
            fail(f"{r['file_name']}: object obsoleted by {d['obsoletedBy']}")
        e = docs.get(r["eml_doi"])
        if e is None:
            fail(f"{r['eml_doi']}: EML not in listing")
        if e.get("obsoletedBy"):
            print(f"WARNING: EML {r['eml_doi']} obsoleted by {e['obsoletedBy']}; the pinned version is still used")
    print(f"listing_ok objects={len(rows)}")


def cmd_check_eml(args) -> None:
    text = Path(args.eml).read_text(encoding="utf-8")
    if not LICENSE_RE.search(text):
        fail(f"{args.eml}: CC BY 4.0 intellectualRights sentence missing")
    if args.title and not re.search(r"<title>\s*" + re.escape(args.title) + r"\s*</title>", text):
        fail(f"{args.eml}: title {args.title!r} missing")
    print(f"eml_ok {Path(args.eml).name} license=CC-BY-4.0")


def cmd_check_zip(args) -> None:
    rows = {r["tag"]: r for r in read_table(Path(args.table))}
    r = rows[args.tag]
    zf, fh = open_member(Path(args.zip), r["member_name"], r["member_size"], r["member_crc32"])
    h1 = fh.readline().rstrip(b"\r\n").decode("ascii")
    h2 = fh.readline().rstrip(b"\r\n").decode("ascii")
    first = fh.readline().decode("ascii")
    fh.close()
    zf.close()
    if h1 != r["header1"] or h2 != HEADER2:
        fail(f"{args.zip}: header mismatch {h1!r} / {h2!r}")
    if len(first) != LINE_BYTES or len(first.split()) != 3:
        fail(f"{args.zip}: first data line {first!r}")
    print(f"zip_ok {r['file_name']} member={r['member_name']} deflate size={r['member_size']}")


# ------------------------------------------------------------------ build/verify

def build_one(job):
    r, dl, samples_dir, data_root = job
    zip_path = Path(dl) / r["file_name"]
    zf, fh = open_member(zip_path, r["member_name"], r["member_size"], r["member_crc32"])
    arr, stats, gaps = parse_member(io.BufferedReader(fh, 1 << 20), r["header1"])
    fh.close()
    zf.close()
    if len(arr) != r["expected_rows"]:
        fail(f"{r['file_name']}: rows {len(arr)} != expected {r['expected_rows']}")
    out = Path(samples_dir) / SERIES_ID / f"uls{r['tag']}_draft_cm.u16le.bin"
    tmp = out.with_suffix(".tmp")
    with tmp.open("wb") as fh:
        arr.tofile(fh)
    os.replace(tmp, out)
    m = re.match(HEADER1_RE, r["header1"])
    row = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": os.path.relpath(out, data_root),
        "numeric_kind": "uint",
        "bit_width": 16,
        "endianness": "little",
        "element_size_bytes": 2,
        "sample_size_bytes": out.stat().st_size,
        "value_count": len(arr),
        "source_file": r["file_name"],
        "source_member": r["member_name"],
        "source_object_id": r["object_id"],
        "eml_doi": r["eml_doi"],
        "mooring": m.group(3),
        "deployment": f"{m.group(1)}-{m.group(2)}",
        "unit": "cm",
        "sha256": sha256_file(out),
    }
    row.update(stats)
    return row, [(r["tag"], i, d) for i, d in gaps]


def cmd_build(args) -> None:
    selftest()
    rows = read_table(Path(args.table))
    if [r["tag"] for r in rows] != SELECTION:
        fail("table selection differs from SELECTION")
    data_root = Path(args.data_root)
    samples = Path(args.samples_dir)
    (samples / SERIES_ID).mkdir(parents=True, exist_ok=True)
    for stale in (samples / SERIES_ID).glob("*"):
        stale.unlink()
    Path(args.index).parent.mkdir(parents=True, exist_ok=True)
    Path(args.stats).parent.mkdir(parents=True, exist_ok=True)
    jobs = [(r, args.downloads, str(samples), str(data_root)) for r in rows]
    results = []
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        for row, gaps in ex.map(build_one, jobs):
            print(f"built {row['source_file']} values={row['value_count']} min={row['min']} max={row['max']} "
                  f"zero_fraction={row['zero_fraction']} distinct={row['distinct_values']} gaps={row['gap_count']} "
                  f"nonpos={row['nonpositive_time_steps']} over30m={row['values_over_3000cm']} "
                  f"{row['start_utc']}..{row['end_utc']}", flush=True)
            results.append((row, gaps))
    with open(args.index, "w", encoding="utf-8") as fh:
        for row, _ in results:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    gap_path = Path(args.index).parent / "time_gaps.jsonl"
    with gap_path.open("w", encoding="utf-8") as fh:
        for _, gaps in results:
            for tag, i, d in gaps:
                fh.write(json.dumps({"tag": tag, "row_index": i, "time_step_s": d}) + "\n")
    total_v = sum(r["value_count"] for r, _ in results)
    total_b = sum(r["sample_size_bytes"] for r, _ in results)
    summary = {
        "samples": len(results), "values": total_v, "bytes": total_b,
        "zeros": sum(r["zero_count"] for r, _ in results),
        "gaps": sum(r["gap_count"] for r, _ in results),
        "nonpositive_time_steps": sum(r["nonpositive_time_steps"] for r, _ in results),
        "values_over_3000cm": sum(r["values_over_3000cm"] for r, _ in results),
        "max_cm": max(r["max"] for r, _ in results),
    }
    Path(args.stats).write_text(json.dumps(summary, indent=1) + "\n")
    print("build_summary " + json.dumps(summary))


def verify_one(job):
    r, dl, data_root, idx = job
    zf, fh = open_member(Path(dl) / r["file_name"], r["member_name"], r["member_size"], r["member_crc32"])
    vals, gaps = reparse_member(fh)   # reading to EOF also checks the member CRC-32
    fh.close()
    zf.close()
    sample = Path(data_root) / idx["sample_path"]
    stored = array.array("H")
    with sample.open("rb") as f:
        stored.frombytes(f.read())
    problems = []
    if stored.tobytes() != vals.tobytes():
        problems.append("sample bytes differ from independent re-derivation")
    if len(vals) != r["expected_rows"] or len(vals) != idx["value_count"]:
        problems.append(f"value_count {len(vals)} vs expected {r['expected_rows']} / index {idx['value_count']}")
    if gaps != idx["gap_count"]:
        problems.append(f"gap count {gaps} != index {idx['gap_count']}")
    if sys.byteorder != "little":
        stored.byteswap()
    s = summarize(stored)
    for k in ("min", "max", "distinct_values", "zero_count", "values_over_3000cm", "mode_value"):
        if s[k] != idx[k]:
            problems.append(f"{k} {s[k]} != index {idx[k]}")
    if s["min"] == s["max"]:
        problems.append("constant series")
    if s["zero_fraction"] > MAX_ZERO_FRACTION:
        problems.append(f"zero fraction {s['zero_fraction']} > {MAX_ZERO_FRACTION}")
    if s["distinct_values"] < MIN_DISTINCT:
        problems.append(f"only {s['distinct_values']} distinct values")
    if sha256_file(sample) != idx["sha256"]:
        problems.append("sha256 mismatch")
    return r["file_name"], s, problems


def cmd_verify(args) -> None:
    rows = read_table(Path(args.table))
    index = [json.loads(l) for l in Path(args.index).read_text().splitlines() if l.strip()]
    by_file = {i["source_file"]: i for i in index}
    if len(index) != len(rows) or set(by_file) != {r["file_name"] for r in rows}:
        fail("index does not list exactly the pinned mooring-years")
    data_root = Path(args.data_root)
    expected_files = {Path(i["sample_path"]).name for i in index}
    on_disk = {p.name for p in (Path(args.samples_dir) / SERIES_ID).glob("*")}
    if on_disk != expected_files:
        fail(f"sample directory mismatch: extra={sorted(on_disk - expected_files)} missing={sorted(expected_files - on_disk)}")
    for i in index:
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 16), ("endianness", "little"), ("element_size_bytes", 2)):
            if i[k] != v:
                fail(f"{i['source_file']}: index {k}={i[k]!r}")
        if i["sample_size_bytes"] != 2 * i["value_count"] or (data_root / i["sample_path"]).stat().st_size != i["sample_size_bytes"]:
            fail(f"{i['source_file']}: size mismatch")
    jobs = [(r, args.downloads, str(data_root), by_file[r["file_name"]]) for r in rows]
    bad = 0
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        for name, s, problems in ex.map(verify_one, jobs):
            status = "FAIL" if problems else "ok"
            print(f"verify {status} {name} values={s['value_count']} zero_fraction={s['zero_fraction']} "
                  f"distinct={s['distinct_values']} range={s['min']}..{s['max']} {'; '.join(problems)}", flush=True)
            bad += bool(problems)
    if bad:
        fail(f"{bad} samples failed verification")
    total_v = sum(i["value_count"] for i in index)
    total_b = sum(i["sample_size_bytes"] for i in index)
    counts = sorted(i["value_count"] for i in index)
    median = (counts[len(counts) // 2] + counts[(len(counts) - 1) // 2]) / 2
    manifest = tomllib.loads(Path(args.manifest).read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    if series[0]["sample_count"] != len(index) or series[0]["total_size_bytes"] != total_b:
        fail(f"manifest totals {series[0]['sample_count']}/{series[0]['total_size_bytes']} != realized {len(index)}/{total_b}")
    if total_b > 1_000_000_000 or median < 1000 or total_v < 10000:
        fail("acceptance floor/cap violated")
    print(f"verify_ok samples={len(index)} values={total_v} bytes={total_b} median_values={median}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("discover")
    for a in ("--listing", "--eml-listing", "--probe-dir", "--eml-dir", "--out"):
        p.add_argument(a, required=True)
    p = sub.add_parser("discover-urls")
    p.add_argument("--stage", choices=["listing", "probes", "emls"], required=True)
    p.add_argument("--listing", default="")
    p.add_argument("--eml-listing", default="")
    p = sub.add_parser("listing-url")
    p.add_argument("--table", required=True)
    p = sub.add_parser("check-listing")
    p.add_argument("--table", required=True)
    p.add_argument("--listing", required=True)
    p = sub.add_parser("check-eml")
    p.add_argument("--eml", required=True)
    p.add_argument("--title", default="")
    p = sub.add_parser("check-zip")
    for a in ("--table", "--tag", "--zip"):
        p.add_argument(a, required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        for a in ("--table", "--downloads", "--samples-dir", "--index", "--data-root"):
            p.add_argument(a, required=True)
        p.add_argument("--workers", type=int, default=min(8, os.cpu_count() or 1))
        if name == "build":
            p.add_argument("--stats", required=True)
        else:
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
    elif args.cmd == "discover":
        cmd_discover(args)
    elif args.cmd == "discover-urls":
        cmd_discover_urls(args)
    elif args.cmd == "listing-url":
        cmd_listing_url(args)
    elif args.cmd == "check-listing":
        cmd_check_listing(args)
    elif args.cmd == "check-eml":
        cmd_check_eml(args)
    elif args.cmd == "check-zip":
        cmd_check_zip(args)
    elif args.cmd == "build":
        cmd_build(args)
    else:
        cmd_verify(args)


if __name__ == "__main__":
    main()
