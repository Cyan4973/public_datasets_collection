#!/usr/bin/env python3
"""Resolve the pinned selection for cxc_chandra_acis_aspect_solution_pointing_f64.

Run by discover.sh (documentation tooling; download.sh never re-runs it).

Steps
1. Decode the HEASARC chanmaster TAP result (binary VOTable fetched by
   discover.sh) for: cycle=20, detector='ACIS-S', grating='NONE',
   status='archived', exposure 20-60 ks, ORDER BY obsid.
2. Walk ObsIDs in that order. For each, list
   cdaftp/byobsid/<last digit>/<obsid>/primary/ and keep every
   pcadf<obsid>_NNNNNNNN_asol1.fits.gz (one sample per file).
3. HEAD each file (size, Last-Modified, ETag) and range-fetch its first
   bytes to read the primary and ASPSOL headers; check the column layout and
   the regime (OBS_ID, GRATING=NONE, OBS_MODE=POINTING, SIM_Z at ACIS-S,
   PITCHAMP/YAWAMP > 1e-3 deg). An ObsID is skipped (with its reason logged)
   if any of its files fails.
4. Stop after --n accepted ObsIDs; write sources.tsv.

Network I/O goes through curl subprocesses (the environment proxy lives in
~/.curlrc).
"""
from __future__ import annotations

import argparse
import base64
import re
import struct
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import asol_fits as A  # noqa: E402

BASE = "https://cxc.cfa.harvard.edu/cdaftp/byobsid"
COLUMNS = [
    "obsid", "file_name", "url", "size_bytes", "last_modified", "etag",
    "naxis2", "datasum", "tstart", "tstop", "pitchamp_deg", "yawamp_deg",
    "sim_z_mm", "ra_nom_deg", "dec_nom_deg", "object", "chanmaster_exposure_s",
    "sha256",
]


def decode_votable(path: Path):
    text = path.read_text(encoding="utf-8")
    if 'QUERY_STATUS" value="OK"' not in text:
        raise SystemExit("TAP query did not return OK")
    blob = base64.b64decode(re.search(r'<STREAM encoding="base64">(.*?)</STREAM>', text, re.S).group(1))
    pos = 0

    def take(fmt):
        nonlocal pos
        size = struct.calcsize(fmt)
        value = struct.unpack(fmt, blob[pos : pos + size])[0]
        pos += size
        return value

    def text_field():
        nonlocal pos
        n = take(">i")
        value = blob[pos : pos + n].decode("utf-8")
        pos += n
        return value

    rows = []
    # Field order fixed by the query: obsid, detector, grating, exposure,
    # cycle, status, name (BINARY serialization, no null-flag prefix).
    while pos < len(blob):
        rows.append(
            {
                "obsid": take(">i"),
                "detector": text_field(),
                "grating": text_field(),
                "exposure": take(">d"),
                "cycle": take(">h"),
                "status": text_field(),
                "name": text_field(),
            }
        )
    return rows


def curl(*args: str, binary=False):
    out = subprocess.run(
        ["curl", "-sS", "-L", "--fail", "--connect-timeout", "30", "--max-time", "180", *args],
        check=True,
        capture_output=True,
    )
    return out.stdout if binary else out.stdout.decode("utf-8", "replace")


def head(url: str) -> dict[str, str]:
    text = curl("-I", url)
    # keep the last HTTP response block (after proxy CONNECT/redirects)
    blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip().upper().startswith("HTTP/")]
    fields = {}
    for line in blocks[-1].splitlines()[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            fields[k.strip().lower()] = v.strip()
    return fields


def read_headers(url: str):
    for nbytes in (98304, 393216, 1572864):
        prefix = curl("-r", f"0-{nbytes - 1}", url, binary=True)
        raw = A.decompress_prefix(prefix)
        try:
            return A.open_asol(raw)
        except A.FitsError as exc:
            if "incomplete" not in str(exc):
                raise
    raise A.FitsError("header longer than probe range")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--votable", required=True, type=Path)
    ap.add_argument("--n", type=int, default=100)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()

    rows = decode_votable(args.votable)
    for r in rows:
        if (r["detector"], r["grating"], r["cycle"], r["status"]) != ("ACIS-S", "NONE", 20, "archived"):
            raise SystemExit(f"unexpected chanmaster row {r}")
        if not 20000 <= r["exposure"] <= 60000:
            raise SystemExit(f"exposure outside 20-60 ks: {r}")
    obsids = [r["obsid"] for r in rows]
    if obsids != sorted(obsids) or len(set(obsids)) != len(obsids):
        raise SystemExit("chanmaster rows not strictly ordered by obsid")
    print(f"chanmaster candidates: {len(rows)}", file=sys.stderr)

    accepted = []
    for r in rows:
        if len({a["obsid"] for a in accepted}) >= args.n:
            break
        obsid = r["obsid"]
        dir_url = f"{BASE}/{obsid % 10}/{obsid}/primary/"
        try:
            listing = curl(dir_url)
        except subprocess.CalledProcessError as exc:
            print(f"skip {obsid}: listing failed ({exc.returncode})", file=sys.stderr)
            continue
        names = sorted(set(re.findall(rf'href="(pcadf{obsid}_\d{{3}}N\d{{3}}_asol1\.fits\.gz)"', listing)))
        if not names:
            print(f"skip {obsid}: no asol1 file in listing", file=sys.stderr)
            continue
        entries, reasons = [], []
        for name in names:
            url = dir_url + name
            h = head(url)
            primary, cards, data_off, nrows = read_headers(url)
            probs = A.check_aspsol_header(cards) + A.regime_problems(cards, obsid)
            if probs:
                reasons.append(f"{name}: {'; '.join(probs)}")
                continue
            entries.append(
                {
                    "obsid": obsid,
                    "file_name": name,
                    "url": url,
                    "size_bytes": h["content-length"],
                    "last_modified": h.get("last-modified", ""),
                    "etag": h.get("etag", "").strip('"'),
                    "naxis2": nrows,
                    "datasum": cards.get("DATASUM", ""),
                    "tstart": cards.get("TSTART", ""),
                    "tstop": cards.get("TSTOP", ""),
                    "pitchamp_deg": cards["PITCHAMP"],
                    "yawamp_deg": cards["YAWAMP"],
                    "sim_z_mm": cards["SIM_Z"],
                    "ra_nom_deg": cards.get("RA_NOM", ""),
                    "dec_nom_deg": cards.get("DEC_NOM", ""),
                    "object": cards.get("OBJECT", "").replace("\t", " "),
                    "chanmaster_exposure_s": f"{r['exposure']:.0f}",
                    "sha256": "-",
                }
            )
        if reasons:
            print(f"skip {obsid}: {' | '.join(reasons)}", file=sys.stderr)
            continue
        accepted.extend(entries)
        print(f"ok {obsid}: {len(entries)} file(s) " + ", ".join(f"{e['file_name']} {e['size_bytes']}B rows={e['naxis2']}" for e in entries), file=sys.stderr)

    with args.out.open("w", encoding="utf-8") as handle:
        handle.write("\t".join(COLUMNS) + "\n")
        for e in accepted:
            handle.write("\t".join(str(e[c]) for c in COLUMNS) + "\n")
    total = sum(int(e["size_bytes"]) for e in accepted)
    rows_total = sum(int(e["naxis2"]) for e in accepted)
    print(f"accepted obsids={len({e['obsid'] for e in accepted})} files={len(accepted)} gz_bytes={total} rows={rows_total}", file=sys.stderr)


if __name__ == "__main__":
    main()
