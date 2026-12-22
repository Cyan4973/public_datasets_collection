#!/usr/bin/env python3
"""Resolve the pinned record list (sources.tsv) for the AIA 171 A spikes recipe.

Run via discover.sh (author time only; download.sh never re-pins). Steps:
  1. jsoc_info op=rs_list metadata queries (fetched with curl, sequential,
     retried, paced) over aia.lev1_euv_12s[<start>/60d@2d][171] for 60-day
     chunks aligned on one fixed 2-day grid anchored at 2010-05-01T00:00:00Z
     and ending 2026-11-30 (so every chunk continues the same grid);
  2. keeps the record of each grid slot that passes the selection rule:
     WAVELNTH 171, WAVE_STR 171_THIN, IMG_TYPE LIGHT, LVL_NUM 1, QUALITY
     0x00000000, 1.99 s <= EXPTIME <= 2.01 s (full exposure; rejects AEC
     flare-mode short exposures and the 2.9 s exposures of the 2010
     commissioning period), NSPIKES >= 1, spikes segment dims == NSPIKES x 3
     and a well-formed SUMS path;
  3. writes sources.tsv sorted by T_REC and a per-reason drop report.
No HEAD or GET of segment files and no export requests are issued here.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import subprocess
import sys
import time
import urllib.parse

DS = "aia.lev1_euv_12s"
JSOC = "http://jsoc.stanford.edu"
GRID_START = dt.date(2010, 5, 1)
GRID_END = dt.date(2026, 11, 30)
STEP_DAYS = 2
CHUNK_DAYS = 60
KEYS = "T_REC,T_OBS,FSN,QUALITY,NSPIKES,EXPTIME,WAVELNTH,WAVE_STR,IMG_TYPE,LVL_NUM,INSTRUME"
PATH_RE = re.compile(r"^/SUM\d+(/D\d+)+/S\d{5}/spikes\.fits$")


def chunk_url(start: dt.date, days: int) -> str:
    ds = f"{DS}[{start.isoformat()}T00:00:00Z/{days}d@{STEP_DAYS}d][171]"
    q = {"ds": ds, "op": "rs_list", "key": KEYS, "seg": "spikes"}
    return f"{JSOC}/cgi-bin/ajax/jsoc_info?" + urllib.parse.urlencode(q, safe=":,/@")


def fetch_json(url: str, tries: int = 6) -> dict:
    for attempt in range(tries):
        r = subprocess.run(["curl", "-sf", "--max-time", "180", url], capture_output=True)
        if r.returncode == 0:
            try:
                d = json.loads(r.stdout)
                if d.get("status") == 0:
                    return d
            except json.JSONDecodeError:
                pass
        time.sleep(15 * (attempt + 1))
    raise SystemExit(f"jsoc_info failed after {tries} tries: {url}")


def select(kw: dict, seg: dict, i: int) -> str:
    """Return '' when record i passes the selection rule, else the drop reason."""
    if kw["WAVELNTH"][i] != "171" or kw["WAVE_STR"][i] != "171_THIN" or kw["IMG_TYPE"][i] != "LIGHT":
        return "not_171_light"
    try:
        if float(kw["LVL_NUM"][i]) != 1.0:
            return "lvl_num"
    except ValueError:
        return "lvl_num"
    if kw["QUALITY"][i] != "0x00000000":
        return "quality_nonzero"
    try:
        exptime = float(kw["EXPTIME"][i])
    except ValueError:
        return "exptime_missing"
    if not 1.99 <= exptime <= 2.01:
        return "exptime_not_full"
    if not kw["NSPIKES"][i].isdigit() or int(kw["NSPIKES"][i]) < 1:
        return "nspikes_missing"
    if seg["dims"][i] != f"{int(kw['NSPIKES'][i])}x3":
        return "dims_mismatch"
    if not PATH_RE.match(seg["values"][i]):
        return "no_sums_path"
    return ""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--json-dir", required=True)
    ap.add_argument("--pace", type=float, default=2.0)
    a = ap.parse_args()
    rows, drops, slots = [], {}, 0
    start = GRID_START
    while start <= GRID_END:
        days = min(CHUNK_DAYS, (GRID_END - start).days + 1)
        cache = f"{a.json_dir}/chunk_{start.isoformat()}.json"
        try:
            d = json.load(open(cache))
        except (OSError, json.JSONDecodeError):
            d = fetch_json(chunk_url(start, days))
            json.dump(d, open(cache, "w"))
            time.sleep(a.pace)
        n = int(d.get("count", 0))
        slots += n
        if n:
            kw = {k["name"]: k["values"] for k in d["keywords"]}
            seg = d["segments"][0]
            for i in range(n):
                why = select(kw, seg, i)
                if why:
                    drops[why] = drops.get(why, 0) + 1
                    print(f"drop {kw['T_REC'][i]} {why} q={kw['QUALITY'][i]} exp={kw['EXPTIME'][i]} "
                          f"nsp={kw['NSPIKES'][i]}", file=sys.stderr)
                    continue
                rows.append((kw["T_REC"][i], kw["T_OBS"][i], kw["FSN"][i], kw["EXPTIME"][i],
                             int(kw["NSPIKES"][i]), seg["values"][i].rsplit("/", 1)[0]))
        print(f"chunk {start} days={days} records={n} kept_total={len(rows)}", file=sys.stderr)
        start += dt.timedelta(days=CHUNK_DAYS)
    rows.sort()
    if len({r[0] for r in rows}) != len(rows):
        raise SystemExit("duplicate T_REC in selection")
    with open(a.out, "w") as f:
        f.write("t_rec\tt_obs\tfsn\texptime\tnspikes\tsums_dir_at_discovery\n")
        for r in rows:
            f.write("\t".join(str(x) for x in r) + "\n")
    print(f"slots_returned={slots} kept={len(rows)} drops={json.dumps(drops, sort_keys=True)} "
          f"spikes={sum(r[4] for r in rows)}", file=sys.stderr)


if __name__ == "__main__":
    main()
