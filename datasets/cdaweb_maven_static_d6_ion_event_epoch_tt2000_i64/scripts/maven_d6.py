#!/usr/bin/env python3
"""MAVEN STATIC L2 d6-events: license checks, file validation and build.

Commands (all local-file only; network I/O is done by download.sh with curl):

  check-license  HTML      NASA Science Data license page must carry the CC0
                           sentence for NASA-led mission data.
  check-datacite JSON      DataCite record of doi:10.17189/1517756 must be the
                           PDS 'MAVEN STATIC Raw Event Data Collection'
                           (urn:nasa:pds:maven.static.c:data.d6_events) with
                           rightsIdentifier cc0-1.0.
  md5 FILE ETAG            single-part S3 ETag (MD5) check.
  validate --file --day --revision
                           structural / semantic check of one daily CDF
                           (exit 0 if the file decodes and passes the record
                           policy, 2 if it decodes but the day would be dropped
                           by the record policy, 1 on structural failure).
  build                    decode every pinned day and write the samples,
                           samples.jsonl and filtered/<id>/ingest_stats.json.

Decoding policy (shared with verify_samples.py, implemented independently
there): the primary series is the zVariable ``epoch`` (CDF_TIME_TT2000, int64
nanoseconds since J2000 TT), one value per STATIC direct event, all MaxRec+1
records in archived order. A day yields no sample if the epoch contains its
FILLVAL or a value outside [VALIDMIN, VALIDMAX], steps backwards, falls
outside the file's UTC day (+-300 s), disagrees with the file's own
``time_unix`` by more than 512 ns after the TT2000-UTC leap-second offset, or
has fewer than MIN_EVENTS events. Equal consecutive epochs (ties) are kept
and counted. Values are never modified, sorted or deduplicated.
"""
from __future__ import annotations

import argparse
import calendar
import datetime as dt
import hashlib
import html
import json
import os
import re
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdf3  # noqa: E402

DATASET_ID = "cdaweb_maven_static_d6_ion_event_epoch_tt2000_i64"
SERIES_ID = "event_epoch_tt2000_i64"
LOGICAL_SOURCE = "mvn_sta_l2_d6-events"
PRODUCT_VERSION = "v02"
RULES_OF_USE = "Open Data for Scientific Use"
TT2000_FILL = -9223372036854775808
MIN_EVENTS = 1000
DAY_MARGIN_NS = 300 * 10**9
UNIX_TOLERANCE_NS = 512
# UTC leap seconds after 2000-01-01 that matter for 2014-2026 (TAI-UTC 32 s at J2000).
LEAP_DATES = (dt.date(2006, 1, 1), dt.date(2009, 1, 1), dt.date(2012, 7, 1),
              dt.date(2015, 7, 1), dt.date(2017, 1, 1))
LICENSE_SENTENCE = ("Unless the data file is marked with a restrictive notice or license, data that is "
                    "provided from a NASA-led mission including observations, engineering, calibration, "
                    "and auxiliary data are licensed as Creative Commons Zero")
DATACITE_TITLE = "MAVEN STATIC Raw Event Data Collection"
PDS_COLLECTION = "urn:nasa:pds:maven.static.c:data.d6_events"


class DayRejected(Exception):
    """The file decodes but the record policy drops the whole day."""

    def __init__(self, reason: str, detail: str):
        super().__init__(f"{reason}: {detail}")
        self.reason = reason
        self.detail = detail


def leaps_after_2000(day: dt.date) -> int:
    return sum(1 for d in LEAP_DATES if day >= d)


def tt2000_of_utc_midnight(day: dt.date) -> int:
    """TT2000 ns of 00:00:00 UTC on `day` (TT2000 0 = 2000-01-01T11:58:55.816 UTC)."""
    unix = calendar.timegm(day.timetuple())
    return (unix + leaps_after_2000(day) - 946727935) * 10**9 - 816_000_000


def unix_offsets_ns(day: dt.date) -> set[int]:
    """Allowed epoch - time_unix*1e9 offsets (leap count at the start or the end of the day)."""
    out = set()
    for d in (day, day + dt.timedelta(days=1)):
        out.add((leaps_after_2000(d) - 946727935) * 10**9 - 816_000_000)
    return out


def _text(cdf: cdf3.CDF, name: str) -> str:
    vals = cdf.global_attributes.get(name)
    if not vals or not isinstance(vals[0], str):
        raise cdf3.CDFError(f"global attribute {name} missing or not text")
    return vals[0]


def _char_var(cdf: cdf3.CDF, name: str) -> str:
    raw, _ = cdf.read_records(name)
    return raw.split(b"\x00", 1)[0].decode("ascii").strip()


def decode_day(raw: bytes, day: str) -> tuple[bytes, dict]:
    """Return (little-endian int64 epoch bytes, stats) or raise CDFError / DayRejected."""
    if len(raw) < 16 or struct.unpack_from(">II", raw, 0) != (0xCDF30001, 0x0000FFFF):
        raise cdf3.CDFError("not an uncompressed CDF v3 file (whole-file compression is refused)")
    cdf = cdf3.CDF(raw)
    if cdf.encoding != 1:
        raise cdf3.CDFError(f"data encoding {cdf.encoding}, expected 1 (network, big-endian)")
    if _text(cdf, "Logical_source") != LOGICAL_SOURCE:
        raise cdf3.CDFError(f"Logical_source {_text(cdf, 'Logical_source')!r}")
    want_id = f"{LOGICAL_SOURCE}_{day}_{PRODUCT_VERSION}"
    if _text(cdf, "Logical_file_id") != want_id:
        raise cdf3.CDFError(f"Logical_file_id {_text(cdf, 'Logical_file_id')!r}, expected {want_id!r}")
    if _text(cdf, "Project") != "MAVEN":
        raise cdf3.CDFError("Project is not MAVEN")
    rules = _text(cdf, "Rules_of_use")
    if rules != RULES_OF_USE:
        raise cdf3.CDFError(f"Rules_of_use changed to {rules!r}")
    apid = _char_var(cdf, "apid")
    if apid.lower() != "d6":
        raise cdf3.CDFError(f"apid {apid!r}, expected d6")
    var = cdf.variables.get("epoch")
    if var is None:
        raise cdf3.CDFError("no epoch zVariable")
    if var.data_type != 33 or var.dims or var.num_elems != 1 or not var.record_varies:
        raise cdf3.CDFError("epoch is not a scalar record-varying CDF_TIME_TT2000")
    if var.compressed or var.cpr_offset not in (-1, 0):
        raise cdf3.CDFError("epoch is compressed (CPR/CVVR); refused")
    if var.attributes.get("UNITS") != "nanosec" or var.attributes.get("FILLVAL") != TT2000_FILL:
        raise cdf3.CDFError("epoch UNITS/FILLVAL differ from the pinned layout")
    vmin, vmax = var.attributes.get("VALIDMIN"), var.attributes.get("VALIDMAX")
    if not isinstance(vmin, int) or not isinstance(vmax, int):
        raise cdf3.CDFError("epoch VALIDMIN/VALIDMAX missing")
    blob, bstats = cdf.read_records("epoch")
    if bstats["cvvr_blocks"]:
        raise cdf3.CDFError("epoch has CVVR blocks; refused")
    n = len(blob) // 8
    if n != var.max_rec + 1 or len(blob) != 8 * n:
        raise cdf3.CDFError(f"epoch has {len(blob)} bytes for MaxRec+1={var.max_rec + 1}")
    (num_dists,) = cdf.read_values("num_dists")[0][:1]
    if num_dists != n:
        raise cdf3.CDFError(f"num_dists {num_dists} != epoch count {n}")
    ep = struct.unpack(f">{n}q", blob)
    stats = {"events": n, "vvr_blocks": bstats["vvr_blocks"], "rules_of_use": rules,
             "generation_date": _text(cdf, "Generation_date"), "data_version_attr": _text(cdf, "Data_version")}
    if n < MIN_EVENTS:
        raise DayRejected("too_few_events", f"{n} < {MIN_EVENTS}")
    fills = sum(1 for v in ep if v == TT2000_FILL)
    if fills:
        raise DayRejected("fill_value", f"{fills} epoch FILLVAL records")
    bad = sum(1 for v in ep if v < vmin or v > vmax)
    if bad:
        raise DayRejected("outside_valid_range", f"{bad} epochs outside [{vmin}, {vmax}]")
    ties = back = 0
    for a, b in zip(ep, ep[1:]):
        if b < a:
            back += 1
        elif b == a:
            ties += 1
    if back:
        raise DayRejected("nonmonotonic", f"{back} backward epoch steps")
    date = dt.date(int(day[:4]), int(day[4:6]), int(day[6:]))
    lo = tt2000_of_utc_midnight(date) - DAY_MARGIN_NS
    hi = tt2000_of_utc_midnight(date + dt.timedelta(days=1)) + DAY_MARGIN_NS
    if ep[0] < lo or ep[-1] > hi:
        raise DayRejected("outside_utc_day", f"epoch span {ep[0]}..{ep[-1]} not within {lo}..{hi}")
    tu, _ = cdf.read_values("time_unix")
    if len(tu) != n:
        raise cdf3.CDFError(f"time_unix has {len(tu)} records, epoch {n}")
    offs = unix_offsets_ns(date)
    mismatch = 0
    for e, t in zip(ep, tu):
        d = e - round(t * 1e9)
        if not any(abs(d - o) <= UNIX_TOLERANCE_NS for o in offs):
            mismatch += 1
    if mismatch:
        raise DayRejected("time_unix_mismatch", f"{mismatch} epochs disagree with time_unix")
    acc = 0
    for e in ep:
        acc |= e
    # Lowest set bit of the OR of all values = the value grid (float64 ulp of
    # the nanosecond value in the L2 software: 64 ns below 2**59, 128 above).
    grid = acc & -acc
    stats.update({"ties": ties, "min": ep[0], "max": ep[-1],
                  "first_epoch": ep[0], "last_epoch": ep[-1], "value_grid_ns": grid})
    return struct.pack(f"<{n}q", *ep), stats


# ---------------------------------------------------------------------------
def check_license(path: str) -> None:
    text = html.unescape(re.sub(r"<[^>]+>", " ", Path(path).read_text(errors="replace")))
    text = re.sub(r"\s+", " ", text)
    if LICENSE_SENTENCE not in text:
        raise SystemExit(f"{path}: NASA CC0 sentence not found")
    print("license page ok: NASA-led mission data are CC0")


def check_datacite(path: str) -> None:
    attrs = json.loads(Path(path).read_text())["data"]["attributes"]
    titles = [t.get("title") for t in attrs.get("titles", [])]
    if DATACITE_TITLE not in titles:
        raise SystemExit(f"{path}: title {titles!r}")
    rights = [r.get("rightsIdentifier", "").lower() for r in attrs.get("rightsList", [])]
    if "cc0-1.0" not in rights:
        raise SystemExit(f"{path}: rightsList {attrs.get('rightsList')!r} lacks cc0-1.0")
    ids = [i.get("alternateIdentifier", "") for i in attrs.get("alternateIdentifiers") or []]
    ids += [i.get("identifier", "") for i in attrs.get("identifiers") or []]
    if not any(i.startswith(PDS_COLLECTION) for i in ids):
        raise SystemExit(f"{path}: no {PDS_COLLECTION} identifier in {ids!r}")
    print(f"datacite ok: {DATACITE_TITLE!r}, cc0-1.0, {PDS_COLLECTION}")


def md5_ok(path: str, etag: str) -> bool:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest() == etag


def read_sources(recipe_dir: Path) -> list[dict]:
    lines = (recipe_dir / "sources.tsv").read_text().splitlines()
    head = lines[0].split("\t")
    if head != ["day", "revision", "key", "size_bytes", "s3_etag", "last_modified"]:
        raise SystemExit("sources.tsv header changed")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln]


def build(downloads: Path, recipe_dir: Path, data_root: Path) -> None:
    rows = read_sources(recipe_dir)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.i64"):
        old.unlink()
    index_rows, dropped = [], []
    total_ties = 0
    for i, row in enumerate(rows, 1):
        day = row["day"]
        path = downloads / "days" / Path(row["key"]).name
        if not path.is_file() or path.stat().st_size != int(row["size_bytes"]):
            raise SystemExit(f"{day}: missing or wrong-size local file {path}")
        try:
            payload, st = decode_day(path.read_bytes(), day)
        except DayRejected as exc:
            dropped.append({"day": day, "reason": exc.reason, "detail": exc.detail})
            print(f"[{i}/{len(rows)}] {day}: DROPPED {exc}")
            continue
        rel = Path("samples") / DATASET_ID / SERIES_ID / f"{day}.i64"
        tmp = data_root / (str(rel) + ".tmp")
        tmp.write_bytes(payload)
        os.replace(tmp, data_root / rel)
        total_ties += st["ties"]
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": str(rel),
            "numeric_kind": "int", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(payload), "value_count": st["events"],
            "day": day, "revision": row["revision"], "source_key": row["key"],
            "source_size_bytes": int(row["size_bytes"]), "min": st["min"], "max": st["max"],
            "tied_consecutive_epochs": st["ties"], "vvr_blocks": st["vvr_blocks"],
            "value_grid_ns": st["value_grid_ns"],
        })
        if i % 10 == 0:
            print(f"[{i}/{len(rows)}] through {day}: {st['events']} events, ties {st['ties']}")
    with open(idx_dir / "samples.jsonl.tmp", "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(idx_dir / "samples.jsonl.tmp", idx_dir / "samples.jsonl")
    values = sum(r["value_count"] for r in index_rows)
    stats = {"pinned_days": len(rows), "emitted_days": len(index_rows), "dropped_days": dropped,
             "total_values": values, "total_bytes": 8 * values, "tied_consecutive_epochs": total_ties}
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "dropped_days"}) + f" dropped={len(dropped)}")
    if not index_rows:
        raise SystemExit("no samples emitted")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-license"); p.add_argument("path")
    p = sub.add_parser("check-datacite"); p.add_argument("path")
    p = sub.add_parser("md5"); p.add_argument("path"); p.add_argument("etag")
    p = sub.add_parser("validate"); p.add_argument("--file", required=True)
    p.add_argument("--day", required=True); p.add_argument("--revision", required=True)
    p = sub.add_parser("build"); p.add_argument("--downloads", required=True, type=Path)
    p.add_argument("--recipe-dir", required=True, type=Path); p.add_argument("--data-root", required=True, type=Path)
    a = ap.parse_args()
    if a.cmd == "check-license":
        check_license(a.path)
    elif a.cmd == "check-datacite":
        check_datacite(a.path)
    elif a.cmd == "md5":
        return 0 if md5_ok(a.path, a.etag) else 1
    elif a.cmd == "validate":
        name = Path(a.file).name.removesuffix(".part")
        want = f"{LOGICAL_SOURCE}_{a.day}_{PRODUCT_VERSION}_{a.revision}.cdf"
        if name != want:
            print(f"file name {name} != {want}", file=sys.stderr)
            return 1
        try:
            _, st = decode_day(Path(a.file).read_bytes(), a.day)
        except DayRejected as exc:
            print(f"{a.day}: decodes, but the record policy would drop the day: {exc}", file=sys.stderr)
            return 2
        except (cdf3.CDFError, struct.error) as exc:
            print(f"{a.day}: invalid CDF: {exc}", file=sys.stderr)
            return 1
        print(json.dumps({"day": a.day, **st}))
    elif a.cmd == "build":
        build(a.downloads, a.recipe_dir, a.data_root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
