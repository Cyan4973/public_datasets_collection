#!/usr/bin/env python3
"""Resolve the pinned selection for cxc_chandra_acis_evt1_faint_phas_island_i16.

Run by discover.sh (documentation tooling; download.sh never re-runs it).

Steps
1. Decode the HEASARC chanmaster TAP result (binary VOTable fetched by
   discover.sh): status='archived', grating='NONE', detector ACIS-S or ACIS-I,
   type <> 'CAL', exposure 8-12 ks, ORDER BY obsid.
2. Visit the candidates in a deterministic strided order that spreads the
   probes over the whole ObsID range (and so over the mission years): with
   stride S = N // PROBES, visit indices i with i % S == 0 first (ascending),
   then i % S == 1, and so on.
3. For each visited ObsID, list cdaftp/byobsid/<last digit>/<obsid>/secondary/
   and require exactly one acisf<obsid>_NNNN<version>_evt1.fits.gz (multi-OBI
   ObsIDs are skipped), and skip the ObsID if an ObsID of the same proposal
   (chanmaster 'proposal') was already accepted, so that one observing
   program contributes at most one file. HEAD it; skip it if the stored gzip size is outside
   [MIN_GZ, MAX_GZ]. Range-fetch its first bytes and read the EVENTS header:
   reject anything that is not READMODE=TIMED, DATAMODE=FAINT, phas 9I (3,3)
   adu, GRATING=NONE, SUM_2X2=0, CYCLE=P, CONTENT=EVT1.
4. Stop after --n accepted files or when the next file would push the
   cumulative gzip size over --budget bytes. Write sources.tsv in ObsID order.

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
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evt1_fits as F  # noqa: E402

BASE = "https://cxc.cfa.harvard.edu/cdaftp/byobsid"
COLUMNS = [
    "obsid", "file_name", "url", "size_bytes", "last_modified", "etag", "naxis2",
    "datasum", "detnam", "nrows_readout", "date_obs", "exposure_s", "ascdsver",
    "object", "chanmaster_detector", "chanmaster_cycle", "chanmaster_proposal", "sha256",
]


def decode_votable(path: Path):
    text = path.read_text(encoding="utf-8")
    if 'QUERY_STATUS" value="OK"' not in text:
        raise SystemExit("TAP query did not return OK")
    fields = []
    for attrs in re.findall(r"<FIELD([^>]*)>", text):
        name = re.search(r'name="([^"]*)"', attrs).group(1)
        dtype = re.search(r'datatype="([^"]*)"', attrs).group(1)
        size = re.search(r'arraysize="([^"]*)"', attrs)
        fields.append((name, dtype, size.group(1) if size else None))
    binary2 = "<BINARY2>" in text
    blob = base64.b64decode(re.search(r'<STREAM encoding="base64">(.*?)</STREAM>', text, re.S).group(1))
    scalar = {"int": ">i", "short": ">h", "long": ">q", "double": ">d", "float": ">f",
              "unsignedByte": ">B"}
    pos, rows = 0, []
    while pos < len(blob):
        if binary2:
            pos += (len(fields) + 7) // 8  # null-flag bitmap
        row = {}
        for name, dtype, size in fields:
            if dtype == "char":
                if size and not size.endswith("*"):
                    n = int(size)
                else:
                    n = struct.unpack_from(">i", blob, pos)[0]
                    pos += 4
                row[name] = blob[pos:pos + n].decode("utf-8", "replace").rstrip("\x00 ")
                pos += n
            elif size is None:
                fmt = scalar[dtype]
                row[name] = struct.unpack_from(fmt, blob, pos)[0]
                pos += struct.calcsize(fmt)
            else:
                raise SystemExit(f"unexpected array field {name}")
        rows.append(row)
    return rows


def curl(*args: str, binary=False):
    out = subprocess.run(
        ["curl", "-sS", "-L", "--fail", "--connect-timeout", "30", "--max-time", "180", *args],
        check=True, capture_output=True,
    )
    return out.stdout if binary else out.stdout.decode("utf-8", "replace")


def head(url: str) -> dict[str, str]:
    text = curl("-I", url)
    blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip().upper().startswith("HTTP/")]
    fields = {}
    for line in blocks[-1].splitlines()[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            fields[k.strip().lower()] = v.strip()
    return fields


def read_headers(url: str):
    for nbytes in (65536, 262144, 1048576):
        raw = F.decompress_prefix(curl("-r", f"0-{nbytes - 1}", url, binary=True))
        try:
            return F.open_events(raw)
        except F.FitsError as exc:
            if "incomplete" not in str(exc):
                raise
    raise F.FitsError("header longer than probe range")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--votable", required=True, type=Path)
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--budget", type=int, default=900_000_000)
    ap.add_argument("--probes", type=int, default=140)
    ap.add_argument("--min-gz", type=int, default=1_000_000)
    ap.add_argument("--max-gz", type=int, default=40_000_000)
    ap.add_argument("--max-visits", type=int, default=1500)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()

    rows = decode_votable(args.votable)
    for r in rows:
        if r["status"] != "archived" or r["grating"] != "NONE" or r["detector"] not in ("ACIS-S", "ACIS-I"):
            raise SystemExit(f"unexpected chanmaster row {r}")
        if not 8000 <= r["exposure"] <= 12000 or r["type"] == "CAL":
            raise SystemExit(f"row outside selection: {r}")
    obsids = [r["obsid"] for r in rows]
    if obsids != sorted(obsids) or len(set(obsids)) != len(obsids):
        raise SystemExit("chanmaster rows not strictly ordered by obsid")
    n = len(rows)
    stride = max(1, n // args.probes)
    order = sorted(range(n), key=lambda i: (i % stride, i))
    print(f"chanmaster candidates: {n}; stride {stride}", file=sys.stderr)

    accepted, total, visits = [], 0, 0
    proposals_used = set()
    reasons = Counter()
    for i in order:
        if len(accepted) >= args.n or visits >= args.max_visits:
            break
        visits += 1
        r = rows[i]
        obsid = r["obsid"]
        if r["proposal"] in proposals_used:
            reasons["same_proposal"] += 1
            continue
        dir_url = f"{BASE}/{obsid % 10}/{obsid}/secondary/"
        try:
            listing = curl(dir_url)
        except subprocess.CalledProcessError as exc:
            print(f"skip {obsid}: listing failed ({exc.returncode})", file=sys.stderr)
            reasons["listing_failed"] += 1
            continue
        names = sorted(set(re.findall(rf'href="(acisf0*{obsid}_\d{{3}}N\d{{3}}_evt1\.fits\.gz)"', listing)))
        if len(names) != 1:
            print(f"skip {obsid}: {len(names)} evt1 files", file=sys.stderr)
            reasons[f"evt1_files_{min(len(names), 2)}"] += 1
            continue
        name = names[0]
        url = dir_url + name
        h = head(url)
        size = int(h["content-length"])
        if not args.min_gz <= size <= args.max_gz:
            print(f"skip {obsid}: gz size {size} outside [{args.min_gz},{args.max_gz}]", file=sys.stderr)
            reasons["size"] += 1
            continue
        try:
            _p, cards, _off, nrows = read_headers(url)
        except (F.FitsError, KeyError, ValueError, UnicodeDecodeError) as exc:
            print(f"skip {obsid}: header parse failed: {exc}", file=sys.stderr)
            reasons["parse"] += 1
            continue
        probs = F.regime_problems(cards, obsid) + F.events_problems(cards)
        if probs:
            print(f"skip {obsid}: {name}: {'; '.join(probs)}", file=sys.stderr)
            reasons[f"mode_{cards.get('READMODE')}_{cards.get('DATAMODE')}"] += 1
            continue
        if total + size > args.budget:
            print(f"stop: {name} ({size} B) would exceed the budget", file=sys.stderr)
            break
        total += size
        proposals_used.add(r["proposal"])
        accepted.append({
            "obsid": obsid, "file_name": name, "url": url, "size_bytes": size,
            "last_modified": h.get("last-modified", ""), "etag": h.get("etag", "").strip('"'),
            "naxis2": nrows, "datasum": cards.get("DATASUM", ""), "detnam": cards.get("DETNAM", ""),
            "nrows_readout": cards.get("NROWS", ""), "date_obs": cards.get("DATE-OBS", ""),
            "exposure_s": cards.get("EXPOSURE", ""), "ascdsver": cards.get("ASCDSVER", ""),
            "object": cards.get("OBJECT", "").replace("\t", " "),
            "chanmaster_detector": r["detector"], "chanmaster_cycle": r["cycle"],
            "chanmaster_proposal": r["proposal"], "sha256": "-",
        })
        reasons["accepted"] += 1
        print(f"ok {obsid}: {name} {size}B rows={nrows} {cards.get('DETNAM')} {cards.get('DATE-OBS')}",
              file=sys.stderr)

    accepted.sort(key=lambda e: e["obsid"])
    with args.out.open("w", encoding="utf-8") as handle:
        handle.write("\t".join(COLUMNS) + "\n")
        for e in accepted:
            handle.write("\t".join(str(e[c]) for c in COLUMNS) + "\n")
    rows_total = sum(int(e["naxis2"]) for e in accepted)
    print(f"visited={visits} outcomes={dict(reasons)}", file=sys.stderr)
    print(f"accepted files={len(accepted)} gz_bytes={total} events={rows_total} "
          f"phas_bytes={rows_total * 18}", file=sys.stderr)


if __name__ == "__main__":
    main()
