#!/usr/bin/env python3
"""Deterministic day selection for nasa_pds_lro_crater_pha_events_u16 (used by discover.sh).

Inputs (fetched by discover.sh with curl):
  CHECKSUMS.TXT       volume MD5 inventory -> every CRAT_L0_PRI_YYYYDDD_Vnn.DAT
  MODE_CHANGES.TAB    instrument mode log (DOCUMENT/)

Rule:
  1. Candidate days = every DATA/**/CRAT_L0_PRI_YYYYDDD_Vnn.DAT that has a PDS3
     label CRAT_L0_PRI_YYYYDDD_Vnn.LBL in the same directory (highest such Vnn
     per day). Unlabeled strays (all 183 V02 .DAT files on 2026-11-30, which
     coexist with labeled V01 products) and CALIB/ files are excluded.
  2. A day is ineligible when any non-nominal instrument state overlaps the UTC
     day: power-off (POWER_OFF..POWER_ON, plus the day of any POWER_ON), power-on
     self test (POST), stand-alone LLD sweep (LLDSWP), internal pulser sweep
     (PULSER), anomalous configuration (ANOM: HV bias off), elevated or extreme
     rate mode (ELEV/EXTREM: coincidence-only triggering, raised thin LLD), and
     off-nominal baseline LLD (LLD_CHANGE "to 72" .. "to 71").
  3. N_DAYS target dates evenly spaced over the eligible list by index
     (idx_k = floor((k + 0.5) * len / N_DAYS)); the selected day is the first
     eligible day at or after idx_k that is not already selected.
Prints "YYYYDDD<TAB>relative_path<TAB>md5" lines.
"""
from __future__ import annotations

import datetime as dt
import re
import sys

N_DAYS = int(sys.argv[3]) if len(sys.argv) > 3 else 48


def doy(d: dt.date) -> str:
    return f"{d.year}{d.timetuple().tm_yday:03d}"


def main() -> None:
    checksums, modes = sys.argv[1], sys.argv[2]
    pat = re.compile(r"^([0-9a-f]{32})\s+\./(DATA/(?:\d{4}/)+(\d{7})/CRAT_L0_PRI_(\d{7})_V(\d{2})\.DAT)$")
    lines = [ln.strip() for ln in open(checksums, encoding="ascii", errors="replace")]
    labels = {ln.split()[-1][2:] for ln in lines if ln.endswith(".LBL") and len(ln.split()) == 2}
    best: dict[str, tuple[int, str, str]] = {}
    for line in lines:
        m = pat.match(line)
        if not m:
            continue
        md5, path, d1, d2, ver = m.groups()
        if path[:-4] + ".LBL" not in labels:
            continue
        if d1 != d2:
            raise SystemExit(f"directory/day mismatch: {path}")
        v = int(ver)
        if d1 not in best or v > best[d1][0]:
            best[d1] = (v, path, md5)
    days = sorted(best)

    bad: set[str] = set()
    open_state: dict[str, dt.datetime] = {}
    pairs = {"POWER_OFF": ("POWER", 1), "POWER_ON": ("POWER", 0),
             "POST_START": ("POST", 1), "POST_END": ("POST", 0),
             "LLDSWP_START": ("LLDSWP", 1), "LLDSWP_STOP": ("LLDSWP", 0),
             "PULSER_START": ("PULSER", 1), "PULSER_STOP": ("PULSER", 0),
             "ANOM_START": ("ANOM", 1), "ANOM_STOP": ("ANOM", 0),
             "ELEV_START": ("ELEV", 1), "ELEV_STOP": ("ELEV", 0),
             "EXTREM_START": ("EXTREM", 1), "EXTREM_STOP": ("EXTREM", 0)}

    def mark(a: dt.datetime, b: dt.datetime) -> None:
        d = a.date()
        while d <= b.date():
            bad.add(doy(d))
            d += dt.timedelta(days=1)

    for line in open(modes, encoding="ascii"):
        f = [x.strip().strip('"').strip() for x in line.split(",", 3)]
        if len(f) < 4 or not f[0]:
            continue
        name, t = f[0], dt.datetime.fromisoformat(f[1])
        bad.add(doy(t.date()))  # any logged transition taints its day
        if name == "LLD_CHANGE":
            if "to 72" in f[3]:
                open_state["LLD72"] = t
            elif "to 71" in f[3] and "LLD72" in open_state:
                mark(open_state.pop("LLD72"), t)
            continue
        if name not in pairs:
            raise SystemExit(f"unknown mode {name!r}")
        key, start = pairs[name]
        if start:
            open_state.setdefault(key, t)
        elif key in open_state:
            mark(open_state.pop(key), t)
    if open_state:
        raise SystemExit(f"unterminated non-nominal state(s): {open_state}")

    elig = [d for d in days if d not in bad]
    chosen: list[str] = []
    for k in range(N_DAYS):
        i = (2 * k + 1) * len(elig) // (2 * N_DAYS)
        while elig[i] in chosen:
            i += 1
        chosen.append(elig[i])
    print(f"# candidate_days={len(days)} eligible_days={len(elig)} selected={len(chosen)}", file=sys.stderr)
    for d in chosen:
        v, path, md5 = best[d]
        print(f"{d}\t{path}\t{md5}")


if __name__ == "__main__":
    main()
