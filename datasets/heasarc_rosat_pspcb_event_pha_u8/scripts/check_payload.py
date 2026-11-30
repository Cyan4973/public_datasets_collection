#!/usr/bin/env python3
"""Semantic validation used by download.sh (and reused by build.py).

  check_payload.py evidence <data_policy.html>
  check_payload.py bas <file.Z> <filename> <size> <nevents> <checksum> <datasum> <date_obs>
      -> prints the SHA-256 of the .Z file on success, exits non-zero otherwise.
"""

import hashlib
import html
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rosat_fits as R  # noqa: E402


def die(msg):
    print("INVALID: %s" % msg, file=sys.stderr)
    sys.exit(1)


def gunzip_z(path):
    """Decompress a Unix-compress .Z file with the gzip CLI (reads only)."""
    with open(path, "rb") as fh:
        if fh.read(3)[:2] != b"\x1f\x9d":
            raise R.FitsError("missing 1f9d compress magic")
    with open(path, "rb") as fh:
        r = subprocess.run(["gzip", "-dc"], stdin=fh, capture_output=True)
    if r.returncode != 0:
        raise R.FitsError("gzip -dc failed (%d): %s" % (r.returncode, r.stderr.decode(errors="replace").strip()))
    return r.stdout


def validate_fits(buf, filename, nevents, checksum, datasum, date_obs):
    """Full-file structural, checksum and schema validation.
    Returns (primary cards, STDEVT hdu, events info, pha bytes, time decreases)."""
    if len(buf) % R.BLOCK:
        raise R.FitsError("FITS length %d not a multiple of 2880" % len(buf))
    hdus = list(R.walk_hdus(buf, complete=True))
    if hdus[-1]["dend"] != len(buf):
        raise R.FitsError("trailing bytes after last HDU")
    for h in hdus:
        if not R.ones_complement_ok(buf[h["start"]:h["dend"]]):
            raise R.FitsError("FITS CHECKSUM failure in HDU %s" % h["cards"].get("EXTNAME", "PRIMARY"))
        if "CHECKSUM" not in h["cards"]:
            raise R.FitsError("HDU %s lacks CHECKSUM" % h["cards"].get("EXTNAME", "PRIMARY"))
    prim = hdus[0]["cards"]
    ok, why, date = R.check_primary(prim)
    if not ok:
        raise R.FitsError("primary header: %s" % why)
    if date.isoformat() != date_obs:
        raise R.FitsError("DATE-OBS %s != pinned %s" % (date, date_obs))
    seq = filename.split("_bas.fits")[0]
    if prim.get("ROR_NUM") != str(int(seq[2:8])):
        raise R.FitsError("ROR_NUM %r does not match %s" % (prim.get("ROR_NUM"), seq))
    evts = [h for h in hdus if h["cards"].get("EXTNAME") == R.EVENT_EXT]
    if len(evts) != 1:
        raise R.FitsError("expected exactly one %s, found %d" % (R.EVENT_EXT, len(evts)))
    ev = evts[0]
    ok, why, info = R.check_events_header(ev["cards"])
    if not ok:
        raise R.FitsError("STDEVT header: %s" % why)
    if info["naxis2"] != int(nevents):
        raise R.FitsError("NAXIS2 %d != pinned %s" % (info["naxis2"], nevents))
    if info["checksum"] != checksum or info["datasum"] != datasum:
        raise R.FitsError("STDEVT CHECKSUM/DATASUM differ from pins")
    if any(buf[ev["hend"] + ev["dsize"]:ev["dend"]]):
        raise R.FitsError("nonzero padding after event table")
    pha, dec = R.read_pha(buf, ev, info)
    return prim, ev, info, pha, dec


def check_evidence(path):
    raw = open(path, encoding="utf-8", errors="replace").read()
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", raw)))
    if "HEASARC materials are all available freely for your use" not in text:
        die("HEASARC data policy sentence not found")
    tail = text.split("Specific wording", 1)[-1]
    if "ROSAT" in tail:
        die("HEASARC data policy now lists ROSAT-specific terms; review rights")
    print("evidence_ok %s" % path)


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "evidence" and len(sys.argv) == 3:
        check_evidence(sys.argv[2])
        return
    if len(sys.argv) == 9 and sys.argv[1] == "bas":
        path, filename, size, nevents, checksum, datasum, date_obs = sys.argv[2:]
        if os.path.getsize(path) != int(size):
            die("size %d != pinned %s" % (os.path.getsize(path), size))
        try:
            buf = gunzip_z(path)
            validate_fits(buf, filename, nevents, checksum, datasum, date_obs)
        except (R.FitsError, KeyError, ValueError) as exc:
            die("%s: %s" % (filename, exc))
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        print(h.hexdigest())
        return
    die("usage: check_payload.py evidence <html> | bas <file> <filename> <size> <nevents> <checksum> <datasum> <date_obs>")


if __name__ == "__main__":
    main()
