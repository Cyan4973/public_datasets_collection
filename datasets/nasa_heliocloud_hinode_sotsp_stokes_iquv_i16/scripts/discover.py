#!/usr/bin/env python3
"""Resolve the pinned Hinode SOT/SP level-1 SP3D map selection (sources.tsv).

Authoring-time tool; download.sh never runs it. All network access is curl
(subprocess) so the ~/.curlrc proxy applies.

  scan     one S3 listing per day 2006-11-01..2023-12-31 (prefix level1hao/YYYY/MM/DD/SP3D/,
           delimiter 'S', which rolls each map's SP3D*.fits keys into one common
           prefix but returns the per-map <map>_stksimg.save object). The HAO
           stksimg.save size is exactly 6012 + nsteps * (88 * nslit + 36) bytes
           (fitted on 2014-01-01 maps of 313/382 x 384 and 756 x 512 steps), which
           gives each map's step count for a 384-pixel slit. -> maps.tsv
  headers  for maps whose implied 384-slit step count is in range, list the map
           fully (all keys + sizes) and range-read the first and last slit file
           headers (14,400 bytes). -> pool.tsv
  select   walk the PREFERENCE list of complete maps: range-read the header of
           every slit file and apply the full per-file regime (sp_fits.REGIME) plus
           map completeness (files = NSLITPOS // 2, SLITINDX 0..n-1 in key order),
           HEAD each file for the S3 SHA-1 checksum, fetch the middle file for value
           statistics, and pin the first TARGET_MAPS passing maps -> sources.tsv
           (one row per slit file) and select_report.json.
"""

from __future__ import annotations

import argparse
import concurrent.futures as cf
import csv
import datetime as dt
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sp_fits  # noqa: E402

BUCKET = "https://gov-nasa-hdrl-data1.s3.amazonaws.com"
ROOT = "sdac/hinode/sot/level1hao"
FILE_SIZE = 365_760          # 14,400 header + 345,600 data + 5,760 DUMP HDU
HEADER_BYTES = 14_400
STK_B, STK_PER_PIX, STK_PER_STEP = 6012, 88, 36
NSLIT = 384

HDR_KEYS = [
    "BITPIX", "NAXIS", "NAXIS1", "NAXIS2", "NAXIS3", "BZERO", "BSCALE", "TELESCOP", "INSTRUME",
    "OBS_TYPE", "DATE_OBS", "SPBSHFT", "BITCOMP1", "BITCOMP2", "IMGCOMP1", "IMGCOMP2", "QTABLE1",
    "QTABLE2", "SCN_STEP", "SCN_SUM", "CAMSSUM", "CAMPSUM", "CAMGAIN", "SPNINT", "EXPTIME",
    "NSLITPOS", "SLITINDX", "SLITPOS", "NUM_SIDE", "SPCCDIX0", "SPCCDIX1", "SPCCDIY0", "SPCCDIY1",
    "ROISTART", "ROISTOP", "XCEN", "YCEN", "XSCALE", "YSCALE", "CDELT1", "CDELT2", "FOVX", "FOVY",
    "SAA", "HLZ", "PERCENTD", "MACROID", "OBS_MODE", "SPMAPCTR", "T_SPCCD", "WAVE",
]


def curl(args: list[str], binary: bool = False):
    proc = subprocess.run(
        ["curl", "--fail", "--silent", "--show-error", "--location",
         "--retry", "4", "--retry-delay", "3", "--max-time", "180", *args],
        capture_output=True)
    if proc.returncode != 0:
        raise RuntimeError(f"curl {' '.join(args)} failed: {proc.stderr.decode()[:300]}")
    return proc.stdout if binary else proc.stdout.decode()


def list_all(prefix: str, delimiter: str | None = None) -> tuple[list[tuple[str, int, str]], list[str]]:
    from urllib.parse import quote
    out, prefixes, token = [], [], None
    while True:
        url = f"{BUCKET}/?list-type=2&prefix={quote(prefix, safe='/')}"
        if delimiter:
            url += f"&delimiter={delimiter}"
        if token:
            url += "&continuation-token=" + quote(token, safe="")
        text = curl([url])
        for blk in re.findall(r"<Contents>(.*?)</Contents>", text, re.S):
            key = re.search(r"<Key>(.*?)</Key>", blk).group(1)
            size = int(re.search(r"<Size>(\d+)</Size>", blk).group(1))
            etag = re.search(r"<ETag>(?:&quot;|\")?([0-9a-f-]+)", blk).group(1)
            out.append((key, size, etag))
        prefixes += re.findall(r"<Prefix>(.*?)</Prefix></CommonPrefixes>", text)
        m = re.search(r"<NextContinuationToken>(.*?)</NextContinuationToken>", text)
        if not m:
            return out, prefixes
        token = m.group(1)


def scan_day(day: dt.date) -> list[dict]:
    prefix = f"{ROOT}/{day:%Y/%m/%d}/SP3D/"
    try:
        objs, prefixes = list_all(prefix, "S")
    except RuntimeError:
        return []
    rows = []
    stk = {k.split("/")[-2]: s for k, s, _ in objs if k.endswith("_stksimg.save")}
    with_fits = {p.split("/")[-2] for p in prefixes}
    for m in sorted(with_fits):
        size = stk.get(m)
        steps = ""
        if size is not None and (size - STK_B) % (STK_PER_PIX * NSLIT + STK_PER_STEP) == 0:
            steps = (size - STK_B) // (STK_PER_PIX * NSLIT + STK_PER_STEP)
        rows.append({"day": day.isoformat(), "map": m, "stksimg_size": size or "", "steps384": steps})
    return rows


def cmd_scan(args) -> None:
    cache = Path(args.cache)
    cache.mkdir(parents=True, exist_ok=True)
    days = []
    d = dt.date(2006, 11, 1)
    while d <= dt.date(2023, 12, 31):
        days.append(d)
        d += dt.timedelta(days=1)
    rows = []
    with cf.ThreadPoolExecutor(12) as ex:
        for r in ex.map(scan_day, days):
            rows += r
    with open(cache / "maps.tsv", "w", newline="") as fh:
        w = csv.DictWriter(fh, ["day", "map", "stksimg_size", "steps384"], delimiter="\t")
        w.writeheader()
        w.writerows(rows)
    print(f"scanned_days={len(days)} maps={len(rows)} maps_384={sum(1 for r in rows if r['steps384'] != '')}")


def header_of(key: str) -> dict:
    blob = curl(["--range", f"0-{HEADER_BYTES - 1}", f"{BUCKET}/{key}"], binary=True)
    cards, _ = sp_fits.read_header(blob, 0)
    return {k: cards.get(k, "") for k in HDR_KEYS}


def map_facts(row: dict) -> dict:
    day = dt.date.fromisoformat(row["day"])
    prefix = f"{ROOT}/{day:%Y/%m/%d}/SP3D/{row['map']}/"
    objs, _ = list_all(prefix)
    fits = sorted((k, s, e) for k, s, e in objs if k.endswith(".fits"))
    sizes = sorted({s for _, s, _ in fits})
    out = {"day": row["day"], "map": row["map"], "steps384": row["steps384"],
           "nfits": len(fits), "sizes": ",".join(map(str, sizes))}
    if not fits:
        return out
    first, last = header_of(fits[0][0]), header_of(fits[-1][0])
    out["first"] = json.dumps(first)
    out["last"] = json.dumps(last)
    out["files"] = json.dumps(fits)
    return out


def cmd_headers(args) -> None:
    cache = Path(args.cache)
    maps = list(csv.DictReader(open(cache / "maps.tsv"), delimiter="\t"))
    cand = []
    per = STK_PER_PIX * NSLIT + STK_PER_STEP
    for r in maps:
        if not r["stksimg_size"]:
            continue
        size = int(r["stksimg_size"])
        steps = round((size - STK_B) / per)
        # the save-file overhead varies with the HAO processing version (seen 5,140-6,012)
        if args.min_steps <= steps <= args.max_steps and 4000 <= size - steps * per <= 8000:
            r["steps384"] = steps
            cand.append(r)
    print(f"candidate maps={len(cand)}")
    res = []
    with cf.ThreadPoolExecutor(8) as ex:
        for r in ex.map(map_facts, cand):
            res.append(r)
    with open(cache / "pool.jsonl", "w") as fh:
        for r in res:
            fh.write(json.dumps(r) + "\n")
    print(f"pool maps={len(res)}")


# Preference order (QTABLE 7/7 regime, complete 140/156-step maps, first and last file
# SAA = HLZ = OUT in the headers scan, one map per day, spread over years and targets).
# The first TARGET_MAPS maps that pass the full per-file check are pinned.
# 20150319_183251 / 20150320_040535 (limb pointings, XCEN up to ~917 arcsec) were dropped:
# the slit's southern end reaches ~973 arcsec from disk centre, i.e. off-limb, which
# would put sky pixels into a family whose verify requires Stokes I > 0 everywhere.
PREFERENCE = [
    "20091022_133131", "20091025_133429", "20150108_102836", "20150113_143506",
    "20151024_193017", "20160428_061452", "20160602_133503", "20160610_140533",
    "20160614_073522", "20170502_133518",
    # alternates
    "20150115_144534", "20160603_131533", "20150110_150218",
]
TARGET_MAPS = 10


def head_sha1(key: str) -> str:
    text = curl(["--head", "-H", "x-amz-checksum-mode: ENABLED", f"{BUCKET}/{key}"])
    m = re.search(r"(?im)^x-amz-checksum-sha1:\s*(\S+)", text)
    if not m:
        raise RuntimeError(f"no SHA-1 for {key}")
    return m.group(1)


def deep_check(r: dict) -> dict:
    files = json.loads(r["files"])
    problems, rows = [], []
    def one(item):
        key, size, etag = item
        blob = curl(["--range", "0-20159", f"{BUCKET}/{key}"], binary=True)
        cards, _ = sp_fits.read_header(blob, 0)
        return key, size, etag, cards, head_sha1(key)
    with cf.ThreadPoolExecutor(8) as ex:
        got = list(ex.map(one, files))
    nslit = {c.get("NSLITPOS") for *_, c, _ in got}
    if len(nslit) != 1:
        problems.append(f"NSLITPOS varies {nslit}")
    n_exp = next(iter(nslit)) // 2 if len(nslit) == 1 else -1
    if len(got) != n_exp:
        problems.append(f"{len(got)} files != NSLITPOS//2 = {n_exp}")
    for i, (key, size, etag, cards, sha1) in enumerate(got):
        p = sp_fits.regime_problems(cards)
        if size != FILE_SIZE:
            p.append(f"size {size}")
        if cards.get("SLITINDX") != i:
            p.append(f"SLITINDX {cards.get('SLITINDX')} != {i}")
        if p:
            problems.append(f"{key.rsplit('/', 1)[1]}: {'; '.join(p)}")
        rows.append({
            "map": r["map"], "filename": key.rsplit("/", 1)[1], "key": key, "size_bytes": size,
            "md5_etag": etag, "sha1_b64": sha1, "slitindx": cards.get("SLITINDX"),
            "nslitpos": cards.get("NSLITPOS"), "date_obs": cards.get("DATE_OBS"),
            "xcen": cards.get("XCEN"), "ycen": cards.get("YCEN"), "t_spccd": cards.get("T_SPCCD"),
        })
    # one full middle file for value statistics
    mid = got[len(got) // 2][0]
    blob = curl([f"{BUCKET}/{mid}"], binary=True)
    prim, ds, _ = sp_fits.walk(blob)
    cube = sp_fits.decode_cube(blob, ds)
    n = sp_fits.NX * sp_fits.NY
    stats = {}
    for s, name in enumerate("IQUV"):
        plane = sorted(cube[s * n:(s + 1) * n])
        stats[name] = (plane[0], plane[n // 2], plane[-1], len(set(plane)))
    return {"map": r["map"], "problems": problems, "rows": rows, "mid_stats": stats}


def cmd_select(args) -> None:
    cache = Path(args.cache)
    pool = {json.loads(l)["map"]: json.loads(l) for l in open(cache / "pool.jsonl")}
    chosen, report = [], []
    for m in PREFERENCE:
        if len(chosen) >= TARGET_MAPS:
            break
        res = deep_check(pool[m])
        status = "ok" if not res["problems"] else "rejected"
        print(m, status, len(res["rows"]), res["mid_stats"], res["problems"][:5], flush=True)
        report.append({"map": m, "status": status, "nfiles": len(res["rows"]),
                       "mid_stats": res["mid_stats"], "problems": res["problems"]})
        if status == "ok":
            chosen.append(res)
    (cache / "select_report.json").write_text(json.dumps(report, indent=1))
    if len(chosen) < TARGET_MAPS:
        raise SystemExit(f"only {len(chosen)} maps passed")
    fields = ["map", "filename", "key", "size_bytes", "md5_etag", "sha1_b64", "slitindx",
              "nslitpos", "date_obs", "xcen", "ycen", "t_spccd"]
    rows = sorted((row for c in chosen for row in c["rows"]), key=lambda x: (x["map"], x["slitindx"]))
    with open(args.out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fields, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    print(f"pinned maps={len(chosen)} files={len(rows)} bytes={sum(r['size_bytes'] for r in rows)}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan"); s.add_argument("--cache", required=True)
    h = sub.add_parser("headers"); h.add_argument("--cache", required=True)
    h.add_argument("--min-steps", type=int, default=20); h.add_argument("--max-steps", type=int, default=400)
    sl = sub.add_parser("select"); sl.add_argument("--cache", required=True); sl.add_argument("--out", required=True)
    args = ap.parse_args()
    {"scan": cmd_scan, "headers": cmd_headers, "select": cmd_select}[args.cmd](args)


if __name__ == "__main__":
    main()
