#!/usr/bin/env python3
"""ScienceDB Chinese-station atmospheric electric field (field mill) -> int16 V/m.

Subcommands:
  make-sources    build sources.tsv from discover.sh listings (documentation path)
  selftest        parser self-test on synthetic lines (both parsers must agree)
  check-download  validate sizes, MD5s and strict line syntax of every downloaded file
  build           emit one int16 sample per kept station-day file + samples.jsonl
  verify          independently re-derive every sample and check index/manifest

Each source line is 'HH:MM:SS<1 or 2 spaces><value>' with CRLF endings; value is
kV/m with at most 3 decimals. V/m = value * 1000, computed exactly from the
decimal string (never via binary floating point).
"""
from __future__ import annotations

import argparse
import collections
import csv
import decimal
import glob
import hashlib
import json
import os
import re
import struct
import sys
import tomllib
import urllib.parse
from array import array

DATASET_ID = "scidb_china_stations_atmospheric_electric_field_vpm_i16"
SERIES_ID = "efield_vpm_i16"
MIN_ROWS = 1000
I16_MIN, I16_MAX = -32768, 32767
EXPECTED_FILES = 763
EXPECTED_BYTES = 919495763

DATASETS = {
    "space02503": {
        "doi": "10.57760/sciencedb.space.02503",
        "dataset_id": "166c3a324c394d6c955bcb83fdc7df4f",
        "files": 418,
        "bytes": 458320735,
    },
    "space0033x": {
        "doi": "10.57760/sciencedb.space.0033x",
        "dataset_id": "01e5136d90c643048addb91e96a7f1b3",
        "files": 345,
        "bytes": 461175028,
    },
}

SOURCE_COLUMNS = [
    "dataset_key", "doi", "station", "date", "filename", "file_id",
    "size_bytes", "md5", "path", "url",
]

# ---------------------------------------------------------------- parsing (build)
LINE_RE = re.compile(
    rb"^([01][0-9]|2[0-3]):([0-5][0-9]):([0-5][0-9]) {1,2}(-?)([0-9]{1,3})(?:\.([0-9]{1,3}))?$"
)


class ParseError(ValueError):
    pass


def trailing_nul_pad(data: bytes) -> int:
    """Length of a trailing NUL run that follows the final CRLF (logger padding).

    Observed once (space0033x EF_123_20251013.dta: 160 NUL bytes after the last
    row 09:25:05). NUL anywhere else, or NUL not preceded by CRLF, is malformed.
    """
    n = len(data) - len(data.rstrip(b"\x00"))
    if n and not data[: len(data) - n].endswith(b"\r\n"):
        raise ParseError("trailing NUL run not preceded by CRLF")
    return n


def split_lines(data: bytes) -> list[bytes]:
    if not data:
        raise ParseError("empty file")
    pad = trailing_nul_pad(data)
    if pad:
        data = data[:-pad]
    lines = data.split(b"\r\n")
    if lines[-1] == b"":
        lines.pop()
    return lines


def parse_build(data: bytes) -> tuple[list[int], list[int]]:
    """Return (values_vpm, seconds_of_day) in file order. Raises on any malformed line."""
    vals: list[int] = []
    secs: list[int] = []
    for i, line in enumerate(split_lines(data)):
        m = LINE_RE.fullmatch(line)
        if m is None:
            raise ParseError(f"malformed line {i + 1}: {line[:80]!r}")
        hh, mm, ss, sign, ip, fp = m.groups()
        v = int(ip) * 1000 + int((fp or b"").ljust(3, b"0"))
        vals.append(-v if sign else v)
        secs.append(int(hh) * 3600 + int(mm) * 60 + int(ss))
    return vals, secs


# ------------------------------------------------------- parsing (verify, independent)
def parse_verify(data: bytes) -> list[int]:
    """Independent re-derivation using str.split + decimal.Decimal."""
    text = data.decode("ascii")
    # Independent handling of logger NUL padding: allowed only as a pure
    # suffix after the final CRLF.
    head, sep, tail = text.rpartition("\r\n")
    if tail and set(tail) == {"\x00"}:
        text = head + sep
    if "\x00" in text:
        raise ParseError("NUL byte outside trailing pad")
    if "\n" in text.replace("\r\n", ""):
        raise ParseError("bare LF line ending")
    if "\r" in text.replace("\r\n", ""):
        raise ParseError("bare CR")
    rows = text.split("\r\n")
    if rows and rows[-1] == "":
        rows = rows[:-1]
    out: list[int] = []
    ctx = decimal.Context(prec=28, traps=[decimal.Inexact, decimal.InvalidOperation])
    for i, row in enumerate(rows):
        if row.count(" ") not in (1, 2) or row.startswith(" ") or row.endswith(" "):
            raise ParseError(f"bad spacing line {i + 1}: {row[:80]!r}")
        t, val = row.split()
        if len(t) != 8 or t[2] != ":" or t[5] != ":":
            raise ParseError(f"bad time line {i + 1}")
        h, m, s = (int(x) for x in t.split(":"))
        if not (0 <= h < 24 and 0 <= m < 60 and 0 <= s < 60) or not t.replace(":", "").isdigit():
            raise ParseError(f"bad time value line {i + 1}")
        body = val[1:] if val.startswith("-") else val
        if not body or not all(c.isdigit() or c == "." for c in body) or body.count(".") > 1:
            raise ParseError(f"bad value line {i + 1}: {val!r}")
        if "." in body:
            a, b = body.split(".")
            if not a or not b or len(b) > 3 or len(a) > 3:
                raise ParseError(f"bad decimals line {i + 1}: {val!r}")
        elif len(body) > 3:
            raise ParseError(f"bad integer part line {i + 1}: {val!r}")
        d = ctx.multiply(decimal.Decimal(val), decimal.Decimal(1000))
        iv = int(d)
        if d != iv:
            raise ParseError(f"non-integer V/m line {i + 1}: {val!r}")
        out.append(iv)
    return out


def classify(vals: list[int]) -> str:
    """Return '' to keep the day, else an exclusion reason."""
    if len(vals) < MIN_ROWS:
        return "thin_partial_day"
    if min(vals) < I16_MIN or max(vals) > I16_MAX:
        return "int16_overflow"
    if len(set(vals)) < 2:
        return "constant_day"
    return ""


# ---------------------------------------------------------------- helpers
def paths(repo_root: str, data_dir: str) -> dict[str, str]:
    base = data_dir if os.path.isabs(data_dir) else os.path.join(repo_root, data_dir)
    return {
        "base": base,
        "downloads": os.path.join(base, "downloads", DATASET_ID),
        "filtered": os.path.join(base, "filtered", DATASET_ID),
        "samples": os.path.join(base, "samples", DATASET_ID, SERIES_ID),
        "index": os.path.join(base, "index", DATASET_ID),
    }


def read_sources(path: str) -> list[dict[str, str]]:
    with open(path, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if not rows or list(rows[0].keys()) != SOURCE_COLUMNS:
        raise SystemExit("sources.tsv has unexpected columns")
    if len(rows) != EXPECTED_FILES:
        raise SystemExit(f"sources.tsv has {len(rows)} rows, expected {EXPECTED_FILES}")
    if sum(int(r["size_bytes"]) for r in rows) != EXPECTED_BYTES:
        raise SystemExit("sources.tsv byte total mismatch")
    for key, meta in DATASETS.items():
        sub = [r for r in rows if r["dataset_key"] == key]
        if len(sub) != meta["files"] or sum(int(r["size_bytes"]) for r in sub) != meta["bytes"]:
            raise SystemExit(f"sources.tsv per-DOI totals mismatch for {key}")
    names = [(r["dataset_key"], r["filename"]) for r in rows]
    if len(set(names)) != len(names):
        raise SystemExit("duplicate source filenames")
    return rows


def local_file(p: dict[str, str], row: dict[str, str]) -> str:
    return os.path.join(p["downloads"], row["dataset_key"], row["filename"])


def sample_name(row: dict[str, str]) -> str:
    return f"{row['dataset_key']}__{row['filename'][:-4]}.bin"


def md5_file(path: str) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- make-sources
def cmd_make_sources(args: argparse.Namespace) -> None:
    listed: dict[str, dict] = {}
    for f in sorted(glob.glob(os.path.join(args.discovery_dir, "list_*.json"))):
        key = os.path.basename(f).split("_")[1]
        with open(f, encoding="utf-8") as fh:
            doc = json.load(fh)
        if doc.get("code") != 20000:
            raise SystemExit(f"listing error in {f}")
        rows = doc["data"]
        if rows and rows[0]["parentFileCount"] != len(rows):
            raise SystemExit(f"listing {f} is paginated/incomplete")
        for r in rows:
            if r["dir"]:
                raise SystemExit("unexpected subdirectory")
            r["_key"] = key
            listed[r["path"]] = r
    out = []
    for key in DATASETS:
        with open(os.path.join(args.discovery_dir, f"getAllUrl_{key}.txt"), encoding="utf-8") as fh:
            urls = [x.strip() for x in fh if x.strip()]
        for u in urls:
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(u).query)
            path, fid, name = q["path"][0], q["fileId"][0], q["fileName"][0]
            r = listed[path]
            if r["id"] != fid or r["fileName"] != name or r["_key"] != key:
                raise SystemExit(f"getAllUrl/listing disagreement for {path}")
            m = re.fullmatch(r"EF_(\d{3})_(\d{8})\.dta", name)
            if not m:
                raise SystemExit(f"unexpected filename {name}")
            enc = "https://download.scidb.cn/download?" + urllib.parse.urlencode(
                {"fileId": fid, "path": path, "fileName": name}
            )
            out.append({
                "dataset_key": key, "doi": DATASETS[key]["doi"], "station": m.group(1),
                "date": m.group(2), "filename": name, "file_id": fid,
                "size_bytes": str(r["size"]), "md5": r["md5"], "path": path, "url": enc,
            })
    out.sort(key=lambda r: (r["dataset_key"], r["station"], r["date"]))
    with open(args.out, "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=SOURCE_COLUMNS, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(out)
    print(f"sources={len(out)} bytes={sum(int(r['size_bytes']) for r in out)}")


# ---------------------------------------------------------------- selftest
def cmd_selftest(_args: argparse.Namespace) -> None:
    good = (
        b"23:59:58 0.103\r\n23:59:59  -0.07\r\n00:00:00  0.27\r\n00:00:01  1\r\n"
        b"00:00:02  55.85\r\n00:00:03  -40.857\r\n00:00:03  -0.003\r\n00:00:05  0\r\n"
        b"00:00:06  -0.000\r\n00:00:07 32.767\r\n00:00:08 -32.768\r\n"
    )
    want = [103, -70, 270, 1000, 55850, -40857, -3, 0, 0, 32767, -32768]
    v, s = parse_build(good)
    assert v == want, v
    assert s[:3] == [86398, 86399, 0], s
    assert parse_verify(good) == want
    assert parse_build(good.rstrip(b"\r\n"))[0] == want  # missing final CRLF tolerated
    # trailing logger NUL padding after the final CRLF is tolerated by both parsers
    assert parse_build(good + b"\x00" * 160)[0] == want
    assert parse_verify(good + b"\x00" * 160) == want
    for badnul in (good.rstrip(b"\r\n") + b"\x00" * 8, good + b"\x00\x00\r\n00:00:09 0.1\r\n",
                   b"00:00:00 0.1\x00\r\n"):
        for fn in (parse_build, parse_verify):
            try:
                fn(badnul)
            except (ParseError, ValueError):
                continue
            raise AssertionError(f"{fn.__name__} accepted misplaced NUL {badnul[-24:]!r}")
    bad_lines = [
        b"24:00:00 0.1", b"00:60:00 0.1", b"00:00:00\t0.1", b"00:00:00   0.1",
        b"00:00:00 0.1234", b"00:00:00 .5", b"00:00:00 1.", b"00:00:00 +0.1",
        b"00:00:00 0.1 ", b"0:00:00 0.1", b"00:00:00 nan", b"00:00:00 1e3",
        b"00:00:00 0.1\n00:00:01 0.2", b"00:00:00 1234.5",
    ]
    for bl in bad_lines:
        for fn in (parse_build, parse_verify):
            try:
                fn(b"00:00:00 0.1\r\n" + bl + b"\r\n")
            except (ParseError, ValueError):
                continue
            raise AssertionError(f"{fn.__name__} accepted {bl!r}")
    assert classify(list(range(999))) == "thin_partial_day"
    assert classify([0, 1] * 600 + [32768]) == "int16_overflow"
    assert classify([5] * 2000) == "constant_day"
    assert classify([0, 1] * 600) == ""
    # struct/array round trip, little-endian
    in_range = [x for x in want if I16_MIN <= x <= I16_MAX]
    a = array("h", in_range)
    if sys.byteorder != "little":
        a.byteswap()
    assert a.tobytes() == struct.pack("<%dh" % len(in_range), *in_range)
    print("selftest ok")


# ---------------------------------------------------------------- check-download
def cmd_check_download(args: argparse.Namespace) -> None:
    p = paths(args.repo_root, args.data_dir)
    rows = read_sources(args.sources)
    total = 0
    report = []
    for r in rows:
        f = local_file(p, r)
        size = os.path.getsize(f)
        if size != int(r["size_bytes"]):
            raise SystemExit(f"size mismatch {f}")
        if md5_file(f) != r["md5"]:
            raise SystemExit(f"md5 mismatch {f}")
        with open(f, "rb") as fh:
            data = fh.read()
        try:
            vals, _ = parse_build(data)
        except ParseError as e:
            raise SystemExit(f"semantically invalid payload {f}: {e}")
        total += size
        report.append({"file": r["filename"], "dataset_key": r["dataset_key"], "rows": len(vals),
                       "min": min(vals), "max": max(vals), "decision": classify(vals) or "keep"})
    if total != EXPECTED_BYTES:
        raise SystemExit("downloaded byte total mismatch")
    with open(os.path.join(p["downloads"], "payload_check.json"), "w") as fh:
        json.dump({"files": len(rows), "bytes": total, "per_file": report}, fh, indent=1)
    c = collections.Counter(x["decision"] for x in report)
    print(f"payload check ok files={len(rows)} bytes={total} decisions={dict(c)}")


# ---------------------------------------------------------------- build
def cmd_build(args: argparse.Namespace) -> None:
    p = paths(args.repo_root, args.data_dir)
    rows = read_sources(args.sources)
    os.makedirs(p["samples"], exist_ok=True)
    os.makedirs(p["index"], exist_ok=True)
    os.makedirs(p["filtered"], exist_ok=True)
    for old in glob.glob(os.path.join(p["samples"], "*.bin")):
        os.remove(old)
    index = []
    excluded = []
    per_station = collections.Counter()
    total_bytes = total_values = 0
    for r in rows:
        f = local_file(p, r)
        with open(f, "rb") as fh:
            data = fh.read()
        if len(data) != int(r["size_bytes"]) or hashlib.md5(data).hexdigest() != r["md5"]:
            raise SystemExit(f"source identity changed: {f}")
        vals, secs = parse_build(data)
        reason = classify(vals)
        if reason:
            excluded.append({"dataset_key": r["dataset_key"], "filename": r["filename"],
                             "reason": reason, "rows": len(vals), "min": min(vals), "max": max(vals)})
            continue
        a = array("h", vals)
        if sys.byteorder != "little":
            a.byteswap()
        payload = a.tobytes()
        name = sample_name(r)
        out = os.path.join(p["samples"], name)
        with open(out, "wb") as fh:
            fh.write(payload)
        dts = collections.Counter(b - c for c, b in zip(secs, secs[1:]))
        index.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": os.path.relpath(out, p["base"]),
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": len(vals),
            "min_value": min(vals),
            "max_value": max(vals),
            "distinct_values": len(set(vals)),
            "doi": r["doi"],
            "station": r["station"],
            "date": r["date"],
            "source_file": r["filename"],
            "source_md5": r["md5"],
            "first_time_s": secs[0],
            "last_time_s": secs[-1],
            "non_unit_time_steps": len(secs) - 1 - dts.get(1, 0),
            "trailing_nul_pad_bytes": trailing_nul_pad(data),
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
        per_station[f"{r['dataset_key']}:{r['station']}"] += 1
        total_bytes += len(payload)
        total_values += len(vals)
    with open(os.path.join(p["index"], "samples.jsonl"), "w") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=False) + "\n")
    counts = sorted(x["value_count"] for x in index)
    stats = {
        "samples": len(index), "values": total_values, "bytes": total_bytes,
        "median_values": counts[len(counts) // 2] if counts else 0,
        "global_min": min(x["min_value"] for x in index), "global_max": max(x["max_value"] for x in index),
        "per_station_samples": dict(sorted(per_station.items())),
        "excluded": excluded,
        "excluded_counts": dict(collections.Counter(x["reason"] for x in excluded)),
    }
    with open(os.path.join(p["filtered"], "ingest_stats.json"), "w") as fh:
        json.dump(stats, fh, indent=1)
    print(json.dumps({k: v for k, v in stats.items() if k != "excluded"}))
    for x in excluded:
        print(f"excluded {x['dataset_key']}/{x['filename']} reason={x['reason']} rows={x['rows']} "
              f"range={x['min']}..{x['max']}")


# ---------------------------------------------------------------- verify
def cmd_verify(args: argparse.Namespace) -> None:
    p = paths(args.repo_root, args.data_dir)
    rows = read_sources(args.sources)
    with open(args.manifest, "rb") as fh:
        man = tomllib.load(fh)
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["role"] != "primary":
        raise SystemExit("manifest primary series missing")
    ser = series[0]
    pinned_excl = sorted(man["processing"].get("excluded_source_files", []))

    with open(os.path.join(p["index"], "samples.jsonl")) as fh:
        index = [json.loads(x) for x in fh if x.strip()]
    by_path = {x["sample_path"]: x for x in index}
    if len(by_path) != len(index):
        raise SystemExit("duplicate sample_path in index")

    expected_paths = set()
    realized_excl = []
    hashes = set()
    total_bytes = total_values = 0
    gmin, gmax = I16_MAX, I16_MIN
    for r in rows:
        f = local_file(p, r)
        with open(f, "rb") as fh:
            data = fh.read()
        if hashlib.md5(data).hexdigest() != r["md5"]:
            raise SystemExit(f"source md5 mismatch {f}")
        vals = parse_verify(data)
        # independent policy re-check
        keep = (len(vals) >= MIN_ROWS and all(I16_MIN <= v <= I16_MAX for v in vals)
                and max(vals) != min(vals))
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, sample_name(r))
        if not keep:
            realized_excl.append(f"{r['dataset_key']}/{r['filename']}")
            if os.path.exists(os.path.join(p["base"], rel)) or rel in by_path:
                raise SystemExit(f"excluded day was emitted: {rel}")
            continue
        expected_paths.add(rel)
        if rel not in by_path:
            raise SystemExit(f"missing index row {rel}")
        x = by_path[rel]
        with open(os.path.join(p["base"], rel), "rb") as fh:
            payload = fh.read()
        want = struct.pack("<%dh" % len(vals), *vals)
        if payload != want:
            raise SystemExit(f"sample bytes differ from source: {rel}")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
            "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(payload), "value_count": len(vals),
            "min_value": min(vals), "max_value": max(vals), "source_file": r["filename"],
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        for k, v in checks.items():
            if x.get(k) != v:
                raise SystemExit(f"index field {k} mismatch for {rel}: {x.get(k)!r} != {v!r}")
        if x["sha256"] in hashes:
            raise SystemExit(f"duplicate sample content {rel}")
        hashes.add(x["sha256"])
        total_bytes += len(payload)
        total_values += len(vals)
        gmin, gmax = min(gmin, min(vals)), max(gmax, max(vals))
    if set(by_path) != expected_paths:
        raise SystemExit("index has unexpected rows")
    on_disk = {os.path.join("samples", DATASET_ID, SERIES_ID, os.path.basename(q))
               for q in glob.glob(os.path.join(p["samples"], "*"))}
    if on_disk != expected_paths:
        raise SystemExit("sample directory has unexpected files")
    if sorted(realized_excl) != pinned_excl:
        raise SystemExit(f"excluded set differs from manifest pin: realized={sorted(realized_excl)}")
    n = len(expected_paths)
    if n != ser["sample_count"] or total_bytes != ser["total_size_bytes"]:
        raise SystemExit(f"manifest totals mismatch: realized samples={n} bytes={total_bytes}")
    counts = sorted(x["value_count"] for x in index)
    median = counts[len(counts) // 2]
    if total_values < 10000 or median < 1000 or gmin == gmax:
        raise SystemExit("floor or degeneracy check failed")
    print(f"verify ok samples={n} values={total_values} bytes={total_bytes} median_values={median} "
          f"range={gmin}..{gmax} excluded={len(realized_excl)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("make-sources")
    s.add_argument("--discovery-dir", required=True)
    s.add_argument("--out", required=True)
    sub.add_parser("selftest")
    for name in ("check-download", "build", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--repo-root", required=True)
        s.add_argument("--data-dir", required=True)
        s.add_argument("--sources", required=True)
        if name == "verify":
            s.add_argument("--manifest", required=True)
    args = ap.parse_args()
    {
        "make-sources": cmd_make_sources, "selftest": cmd_selftest,
        "check-download": cmd_check_download, "build": cmd_build, "verify": cmd_verify,
    }[args.cmd](args)


if __name__ == "__main__":
    main()
