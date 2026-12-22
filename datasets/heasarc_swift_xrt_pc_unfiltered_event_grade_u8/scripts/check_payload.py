#!/usr/bin/env python3
"""Semantic validation used by download.sh.

  check_payload.py evidence <html>
      The NASA SMD data-license page must still carry the CC0 sentence.
  check_payload.py all <evt_dir> <sources.tsv> <plan.tsv>
      Validate every pinned file, delete any invalid file (so a re-run
      refetches it) and write <plan.tsv> (file, size, naxis2, sha256).
  check_payload.py evt <file.gz> <sources.tsv> <obsid>
      Validate one downloaded file against its pinned sources.tsv row.

Per-file checks: exact pinned gzip size, clean gzip (CRC) decode, FITS
length a multiple of 2880, every HDU's FITS CHECKSUM sums to -0, EVENTS
DATASUM recomputed, pinned header values (NAXIS1/NAXIS2/data offset/GRADE
offset/CHECKSUM/DATASUM/TSTART/TSTOP/PROCVER/CALDBVER), the regime checks
(PROCVER 3.17.04, PC w3 pointed, grade subspace 0:32, last xrtpcgrade run
gradefile=CALDB thrfile=CALDB split=40 ascagrade=no, the single pinned
EVENTS layout), NAXIS2 >= 1000, and every GRADE (big-endian int16) in
[0, 32].
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import html
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import swift_fits as sf  # noqa: E402

CC0_SENTENCE = ("data that is provided from a NASA-led mission including observations, engineering, "
                "calibration, and auxiliary data are licensed as Creative Commons Zero")


class Invalid(Exception):
    pass


def fail(msg: str) -> None:
    raise Invalid(msg)


def check_evidence(path: Path) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    text = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)))
    text = re.sub(r"\s+([.,])", r"\1", text)
    if CC0_SENTENCE not in text:
        fail(f"{path}: NASA SMD CC0 sentence not found")
    print("evidence_ok nasa_smd_cc0")


def load_sources(sources: Path) -> list[dict]:
    with sources.open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def validate(path: Path, pin: dict) -> str:
    obsid = pin["obsid"]
    gz = path.read_bytes()
    if len(gz) != int(pin["size_bytes"]):
        fail(f"{obsid}: size {len(gz)} != pinned {pin['size_bytes']}")
    if gz[:2] != b"\x1f\x8b":
        fail(f"{obsid}: not a gzip payload")
    try:
        raw = gzip.decompress(gz)
    except (OSError, EOFError) as exc:
        fail(f"{obsid}: gzip decode failed: {exc}")
    if len(raw) % sf.BLOCK:
        fail(f"{obsid}: FITS length {len(raw)} not a multiple of 2880")
    try:
        pos, nhdu = 0, 0
        while pos < len(raw):
            cards, dpos = sf.read_header(raw, pos)
            end = dpos + sf.padded(sf.data_size(cards))
            if end > len(raw):
                fail(f"{obsid}: HDU {nhdu} overruns the file")
            if "CHECKSUM" in cards and sf.datasum(raw[pos:end]) != 0xFFFFFFFF:
                fail(f"{obsid}: HDU {nhdu} ({cards.get('EXTNAME', 'PRIMARY')}) CHECKSUM mismatch")
            pos, nhdu = end, nhdu + 1
        prim, ev, dpos = sf.find_events(raw)
        bad = sf.regime_problems(prim, ev, obsid)
        if bad:
            fail(f"{obsid}: regime {bad}")
        goff, naxis1, naxis2 = sf.grade_column(ev)
        if sf.datasum(raw[dpos:dpos + sf.padded(sf.data_size(ev))]) != int(ev["DATASUM"]):
            fail(f"{obsid}: EVENTS DATASUM mismatch")
        for key, have in (("naxis1", naxis1), ("naxis2", naxis2), ("events_data_offset", dpos),
                          ("grade_offset", goff), ("events_checksum", ev.get("CHECKSUM")),
                          ("events_datasum", ev.get("DATASUM")), ("tstart", ev.get("TSTART")),
                          ("tstop", ev.get("TSTOP")), ("procver", ev.get("PROCVER")),
                          ("caldbver", ev.get("CALDBVER"))):
            if str(have) != pin[key]:
                fail(f"{obsid}: {key}={have!r} differs from pin {pin[key]!r}")
        if naxis2 < sf.MIN_EVENTS:
            fail(f"{obsid}: NAXIS2={naxis2} below the {sf.MIN_EVENTS}-event cut")
        sf.extract_grade(raw, dpos, naxis1, naxis2, goff)
    except sf.FitsError as exc:
        fail(f"{obsid}: {exc}")
    return hashlib.sha256(gz).hexdigest()


def check_all(evt_dir: Path, sources: Path, plan: Path) -> None:
    rows = load_sources(sources)
    if len({r["obsid"] for r in rows}) != len(rows):
        fail("duplicate obsid in sources.tsv")
    out, bad = [], 0
    for i, pin in enumerate(rows, 1):
        path = evt_dir / pin["file_name"]
        try:
            sha = validate(path, pin)
        except (Invalid, OSError) as exc:
            print(f"INVALID {pin['file_name']}: {exc}", file=sys.stderr)
            path.unlink(missing_ok=True)
            bad += 1
            continue
        out.append(f"{pin['file_name']}\t{pin['size_bytes']}\t{pin['naxis2']}\t{sha}\n")
        if i % 100 == 0:
            print(f"validated {i}/{len(rows)}", flush=True)
    if bad:
        fail(f"{bad} files failed semantic validation and were deleted; re-run download.sh")
    plan.write_text("file_name\tsize_bytes\tnaxis2\tsha256\n" + "".join(out), encoding="utf-8")
    print(f"validated_all files={len(out)}")


def main() -> None:
    try:
        if len(sys.argv) == 3 and sys.argv[1] == "evidence":
            check_evidence(Path(sys.argv[2]))
        elif len(sys.argv) == 5 and sys.argv[1] == "all":
            check_all(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]))
        elif len(sys.argv) == 5 and sys.argv[1] == "evt":
            rows = [r for r in load_sources(Path(sys.argv[3])) if r["obsid"] == sys.argv[4]]
            if len(rows) != 1:
                fail(f"{sys.argv[4]}: expected one sources.tsv row, found {len(rows)}")
            print(validate(Path(sys.argv[2]), rows[0]))
        else:
            fail("usage: check_payload.py evidence <html> | all <dir> <sources.tsv> <plan.tsv> | "
                 "evt <file.gz> <sources.tsv> <obsid>")
    except Invalid as exc:
        print(f"INVALID {exc}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
