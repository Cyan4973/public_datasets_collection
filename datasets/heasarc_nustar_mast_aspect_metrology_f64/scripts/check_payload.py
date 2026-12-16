#!/usr/bin/env python3
"""Semantic validation used by download.sh.

  check_payload.py evidence <license.html> <policy.html>
  check_payload.py mast <file.gz> <obsid> <size_bytes> <naxis2> <datasum>

`mast` gunzips the file in memory, verifies the FITS CHECKSUM/DATASUM of every
HDU, the MAST_ASPECT schema, the pinned NAXIS2 and DATASUM, the pinned 0.25 s
row cadence and the fixed layout (T_FBOB_z constant, Q_FBOB_x/y zero). On
success it prints the SHA-256 of the .gz file.
"""

import hashlib
import html
import os
import re
import struct
import zlib
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nustar_fits as N  # noqa: E402

LICENSE_SENTENCE = ("data that is provided from a NASA-led mission including observations, "
                    "engineering, calibration, and auxiliary data are licensed as Creative Commons Zero")
POLICY_SENTENCE = "HEASARC materials are all available freely for your use"


def text_of(path):
    t = open(path, encoding="utf-8", errors="replace").read()
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\s+", " ", t)


def validate_layout(cols, where):
    t, x, y, tz, qx, qy, qz, qw = cols
    n = len(t)
    good, nonincr = N.cadence_stats(t)
    if nonincr:
        raise N.FitsError("%s: %d non-increasing TIME steps" % (where, nonincr))
    if good < N.MIN_CADENCE_SHARE * (n - 1):
        raise N.FitsError("%s: only %d of %d TIME steps at %.4f s" % (where, good, n - 1, N.CADENCE_S))
    if any(v != N.TZ_CONST for v in tz):
        raise N.FitsError("%s: T_FBOB_z is not the constant %.4f" % (where, N.TZ_CONST))
    if any(v != 0.0 for v in qx) or any(v != 0.0 for v in qy):
        raise N.FitsError("%s: Q_FBOB_x/y are not zero" % where)
    for name, col, lo, hi in (("T_FBOB_x", x, -20.0, 20.0), ("T_FBOB_y", y, 140.0, 180.0), ("Q_FBOB_z", qz, -0.05, 0.05)):
        mn, mx = min(col), max(col)
        if not (lo < mn and mx < hi):  # also rejects NaN
            raise N.FitsError("%s: %s out of range [%r, %r]" % (where, name, mn, mx))
    bad = max(abs(a * a + b * b - 1.0) for a, b in zip(qz, qw))
    if bad > 1e-12:
        raise N.FitsError("%s: Q_FBOB not normalised (max dev %g)" % (where, bad))
    return good


def main():
    mode = sys.argv[1]
    if mode == "evidence":
        lic, pol = sys.argv[2], sys.argv[3]
        if LICENSE_SENTENCE not in text_of(lic):
            raise SystemExit("license evidence: NASA SMD CC0 sentence not found in %s" % lic)
        if POLICY_SENTENCE not in text_of(pol):
            raise SystemExit("license evidence: HEASARC policy sentence not found in %s" % pol)
        if re.search(r"NuSTAR", text_of(pol)):
            raise SystemExit("HEASARC data policy now mentions NuSTAR specifically; review the terms")
        print("evidence_ok")
        return
    if mode != "mast":
        raise SystemExit("unknown mode %s" % mode)
    path, obsid, size_bytes, naxis2, datasum = sys.argv[2:7]
    if os.path.getsize(path) != int(size_bytes):
        raise SystemExit("%s: size %d != pinned %s" % (path, os.path.getsize(path), size_bytes))
    with open(path, "rb") as fh:
        if fh.read(2) != b"\x1f\x8b":
            raise SystemExit("%s: not a gzip payload" % path)
    try:
        prim, cards, cols = N.read_mast(path, verify_checksums=True)
        if prim.get("OBS_ID", "").strip() != obsid or cards.get("OBS_ID", "").strip() != obsid:
            raise N.FitsError("%s: OBS_ID %r != %s" % (path, prim.get("OBS_ID"), obsid))
        if int(cards["NAXIS2"]) != int(naxis2):
            raise N.FitsError("%s: NAXIS2 %s != pinned %s" % (path, cards["NAXIS2"], naxis2))
        if cards.get("DATASUM", "").strip() != datasum:
            raise N.FitsError("%s: DATASUM %r != pinned %s" % (path, cards.get("DATASUM"), datasum))
        validate_layout(cols, path)
    except (N.FitsError, OSError, EOFError, ValueError, KeyError, IndexError, struct.error, zlib.error) as e:
        raise SystemExit("invalid payload: %s" % e)
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    print(h.hexdigest())


if __name__ == "__main__":
    main()
