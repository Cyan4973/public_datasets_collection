#!/usr/bin/env python3
"""Semantic validation used by download.sh.

  check_payload.py evidence <html>
      The NASA SMD data-license page must still carry the CC0 sentence.
  check_payload.py all <fs46_dir> <sources.tsv> <plan.tsv>
      Validate every pinned file, delete any invalid file (so a re-run
      refetches it) and write <plan.tsv> (local name, size, naxis2, sha256).

Per-file checks: exact pinned gzip size, gzip magic and clean (CRC) decode,
FITS length a multiple of 2880, every HDU carrying CHECKSUM sums to -0,
XTE_SA DATASUM recomputed, pinned header values (NAXIS2, TSTART, TSTOP,
XTE_SA CHECKSUM/DATASUM, OBJECT), the pinned Standard-1b regime
(xte_fits.regime_errors: DATAMODE 'Standard1b', exact 41-column layout,
XeCntPcu2 1024I TZERO 32768 TDDES ...T[0.0;0.125;1024], OBJECT GRS1915*,
OBS_ID), row Time stamps increasing by at least 128 s (no overlapping rows), and the
XTE_SA data length equal to NAXIS1*NAXIS2.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import html
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import xte_fits as xf  # noqa: E402

CC0_SENTENCE = ("data that is provided from a NASA-led mission including observations, engineering, "
                "calibration, and auxiliary data are licensed as Creative Commons Zero")


# Upstream defect: these five archived files (all Last-Modified 2008-12-23,
# TIMEZERO 3.37842941) had their headers edited after creation without the
# CHECKSUM cards being refreshed.  Every HDU's DATASUM is still valid and
# re-fetches are byte-identical.  For exactly these files a header CHECKSUM
# mismatch is tolerated, provided every HDU's DATASUM verifies and the whole
# gzip payload matches the sha256 pinned here (probed 2026-12-22).
STALE_HEADER_CHECKSUM_SHA256 = {
    "90024-02-42-00_FS46_16988680-16988a00.gz": "d75a45038d3ca023d77ca90505b7f6f1864585ff4c5edb2f7ab95ee859e1591f",
    "91701-01-14-01_FS46_16985890-16985d78.gz": "34ea95e80713dc7ccc7bc835d744ad8202b0b11d0f73d3ea2a765bef3cb5579f",
    "91701-01-44-00_FS46_169841cb-16984770.gz": "b779bd6750b66cd40c44bf60fa3f056e4a97ebd20109811004b359f95399ee96",
    "91701-01-44-01_FS46_16986f90-16987308.gz": "1906e9162e5dae560ab36a395f75bed73c40b85f9edbbe8fc1c1fcacb6f0cd52",
    "91701-01-45-00_FS46_169d85c0-169d8884.gz": "103e777c221237d66454f08e5b5a93ed0de27d8cfdf4ec39dfe3e89e6fc4bb5b",
}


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


def local_name(pin: dict) -> str:
    return f"{pin['obsid']}_{pin['file_name']}"


def validate(path: Path, pin: dict) -> str:
    tag = local_name(pin)
    gz = path.read_bytes()
    if len(gz) != int(pin["size_bytes"]):
        fail(f"{tag}: size {len(gz)} != pinned {pin['size_bytes']}")
    if gz[:2] != b"\x1f\x8b":
        fail(f"{tag}: not a gzip payload")
    sha = hashlib.sha256(gz).hexdigest()
    stale_ok = STALE_HEADER_CHECKSUM_SHA256.get(tag)
    if stale_ok is not None and sha != stale_ok:
        fail(f"{tag}: sha256 {sha} differs from the pinned stale-checksum payload")
    try:
        raw = gzip.decompress(gz)
    except (OSError, EOFError, ValueError) as exc:
        fail(f"{tag}: gzip decode failed: {exc}")
    if len(raw) % xf.BLOCK:
        fail(f"{tag}: FITS length {len(raw)} not a multiple of 2880")
    try:
        for k, (hs, kv, ds, dl) in enumerate(xf.iter_hdus(raw)):
            if ds + xf.padded(dl) > len(raw):
                fail(f"{tag}: HDU {k} overruns the file")
            if "CHECKSUM" in kv and not xf.hdu_checksum_ok(raw, hs, ds, dl):
                if stale_ok is None:
                    fail(f"{tag}: HDU {k} ({kv.get('EXTNAME', 'PRIMARY')}) CHECKSUM mismatch")
                if "DATASUM" not in kv or xf.ones_sum(raw[ds:ds + xf.padded(dl)]) != int(kv["DATASUM"]):
                    fail(f"{tag}: HDU {k} stale CHECKSUM and DATASUM mismatch")
                print(f"known_stale_header_checksum {tag} HDU {k} (DATASUM ok, sha256 pinned)")
        hs, kv, ds, dl, _ = xf.find_xte_sa(raw)
    except (xf.NeedMore, ValueError, KeyError) as exc:
        fail(f"{tag}: FITS structure: {exc}")
    errs = xf.regime_errors(kv, pin["obsid"])
    if errs:
        fail(f"{tag}: regime {errs}")
    naxis1, naxis2 = int(kv["NAXIS1"]), int(kv["NAXIS2"])
    if dl != naxis1 * naxis2:
        fail(f"{tag}: XTE_SA data length {dl} != NAXIS1*NAXIS2")
    if "DATASUM" in kv and xf.ones_sum(raw[ds:ds + xf.padded(dl)]) != int(kv["DATASUM"]):
        fail(f"{tag}: XTE_SA DATASUM mismatch")
    for key, have in (("naxis2", kv["NAXIS2"]), ("tstart", kv["TSTART"]), ("tstop", kv["TSTOP"]),
                      ("xte_sa_checksum", kv.get("CHECKSUM", "")),
                      ("xte_sa_datasum", kv.get("DATASUM", "")), ("object", kv.get("OBJECT", ""))):
        if str(have) != pin[key]:
            fail(f"{tag}: {key}={have!r} differs from pin {pin[key]!r}")
    if naxis2 < 1:
        fail(f"{tag}: empty XTE_SA table")
    prev = None
    for r in range(naxis2):
        (t,) = struct.unpack_from(">d", raw, ds + r * naxis1)
        if prev is not None and t < prev + 128.0 - 1e-6:
            fail(f"{tag}: row {r} Time {t} overlaps the previous 128 s row (prev {prev})")
        prev = t
    return sha


def check_all(fs46_dir: Path, sources: Path, plan: Path) -> None:
    rows = load_sources(sources)
    if len({local_name(r) for r in rows}) != len(rows):
        fail("duplicate obsid/file in sources.tsv")
    out, bad = [], 0
    for i, pin in enumerate(rows, 1):
        path = fs46_dir / local_name(pin)
        try:
            sha = validate(path, pin)
        except (Invalid, OSError) as exc:
            print(f"INVALID {local_name(pin)}: {exc}", file=sys.stderr)
            path.unlink(missing_ok=True)
            bad += 1
            continue
        out.append(f"{local_name(pin)}\t{pin['size_bytes']}\t{pin['naxis2']}\t{sha}\n")
        if i % 500 == 0:
            print(f"validated {i}/{len(rows)}", flush=True)
    if bad:
        fail(f"{bad} files failed semantic validation and were deleted; re-run download.sh")
    plan.write_text("local_name\tsize_bytes\tnaxis2\tsha256\n" + "".join(out), encoding="utf-8")
    print(f"validated_all files={len(out)}")


def main() -> None:
    try:
        if len(sys.argv) == 3 and sys.argv[1] == "evidence":
            check_evidence(Path(sys.argv[2]))
        elif len(sys.argv) == 5 and sys.argv[1] == "all":
            check_all(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]))
        else:
            fail("usage: check_payload.py evidence <html> | all <dir> <sources.tsv> <plan.tsv>")
    except Invalid as exc:
        print(f"INVALID {exc}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
