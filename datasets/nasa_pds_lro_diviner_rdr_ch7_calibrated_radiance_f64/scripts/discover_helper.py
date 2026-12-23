#!/usr/bin/env python3
"""Author-time helper for discover.sh: resolve the pinned RDR product list.

Not part of download/build/verify. Network access goes through the curl
binary (subprocess) so the ~/.curlrc proxy applies; the product list is
written to sources.tsv and committed with the recipe.

Selection rule (fixed, documented in README):
  * volume lrodlr_1001 only (data_calibrated1, 2009-2016), years 2015-2016;
  * target days 03, 10, 17, 24 of each month 2015-01 .. 2016-12 (96 days);
  * target k (0..95, chronological) wants the lunar DAY side when k is even
    and the NIGHT side when k is odd;
  * on its day, target k scans the 144 ten-minute slots starting at slot
    (53*k + 17) mod 144, wrapping around, and takes the first product whose
    PDS3 label has
      - DATA_SET_ID LRO-L-DLRE-4-RDR-V1.0, PRODUCT_VERSION_ID 1,
        SOFTWARE_VERSION_ID 1.8, LRO:CALIBRATION_SOFTWARE_VER_ID 4.1,
        ROW_BYTES 342, COLUMNS 33, ^STRUCTURE DLRE_RDR.FMT,
      - "ON MOON" in LRO:DLRE_ORIENTATION and "STANDARD NADIR" or
        "ROTATED NADIR" in OBSERVATION_TYPE (the table holds lunar nadir
        soundings at all),
      - regime DAY: LRO:DLRE_CSUNZEN_MAX < 90; NIGHT: LRO:DLRE_CSUNZEN_MIN > 90,
        and only if no slot of that day qualifies (orbit plane near the
        terminator), a second pass over the same slot order with the relaxed
        regime day_relaxed: CSUNZEN_MIN < 90 (some sunlit FOV) or
        night_relaxed: CSUNZEN_MAX > 90 (some dark FOV),
      - zip, lbl and xml all present in the collection MD5 list.

  discover_helper.py resolve --md5-subset FILE --work DIR  -> sources.tsv rows on stdout
"""
import argparse
import os
import re
import subprocess
import sys

BASE = "https://pds-geosciences.wustl.edu/lro/lro-l-dlre-4-rdr-v1/lrodlr_1001"
DAYS = (3, 10, 17, 24)
YEARS = (2015, 2016)
ROW_BYTES = 342
HEADER_BYTES = 1368
COLUMNS = ["product", "rel_dir", "regime", "zip_bytes", "zip_md5", "tab_bytes", "rows", "lbl_md5", "xml_md5",
           "start_time", "stop_time", "csunzen_min", "csunzen_max", "cloctime_min", "cloctime_max",
           "ch7_radiance_min", "ch7_radiance_max", "mission_phase"]


def curl(url, out):
    subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location", "--retry", "5", "--retry-delay", "5",
                    "--max-time", "300", "--output", out, url], check=True, stdin=subprocess.DEVNULL)


def md5_map(path):
    res = {}
    pat = re.compile(r"^([0-9A-Fa-f]{32})\s+lrodlr_1001\\data\\(\d{4})\\(\d{6})\\(\d{8})\\(\d{12}_rdr\.(?:zip|lbl|xml))\s*$")
    with open(path, "r", encoding="ascii", errors="replace") as fh:
        for line in fh:
            m = pat.match(line)
            if m:
                res[m.group(5)] = m.group(1).lower()
    return res


def label_get(text, key):
    m = re.search(r"^\s*" + re.escape(key) + r"\s*=\s*(.+?)\s*$", text, re.M)
    if not m:
        raise ValueError(f"label lacks {key}")
    return m.group(1).strip().strip('"')


def label_set(text, key):
    m = re.search(r"^\s*" + re.escape(key) + r"\s*=\s*\{(.*?)\}", text, re.M | re.S)
    if not m:
        return set()
    return {s.strip().strip('"') for s in m.group(1).split(",")}


def judge_label(text, product, want):
    checks = {
        "DATA_SET_ID": "LRO-L-DLRE-4-RDR-V1.0",
        "PRODUCT_VERSION_ID": "1",
        "SOFTWARE_VERSION_ID": "1.8",
        "LRO:CALIBRATION_SOFTWARE_VER_ID": "4.1",
        "ROW_BYTES": str(ROW_BYTES),
        "COLUMNS": "33",
        "^STRUCTURE": "DLRE_RDR.FMT",
        "PRODUCT_ID": f"{product}_RDR.TAB",
    }
    for k, v in checks.items():
        got = label_get(text, k)
        if got.upper() != v.upper():
            return None, f"{k}={got}"
    if "ON MOON" not in label_set(text, "LRO:DLRE_ORIENTATION"):
        return None, "no ON MOON"
    obs = label_set(text, "OBSERVATION_TYPE")
    if not ({"STANDARD NADIR", "ROTATED NADIR"} & obs):
        return None, "no nadir"
    zmin = float(label_get(text, "LRO:DLRE_CSUNZEN_MIN"))
    zmax = float(label_get(text, "LRO:DLRE_CSUNZEN_MAX"))
    if want == "day" and not zmax < 90:
        return None, "not day"
    if want == "night" and not zmin > 90:
        return None, "not night"
    if want == "day_relaxed" and not zmin < 90:
        return None, "no sunlit FOV"
    if want == "night_relaxed" and not zmax > 90:
        return None, "no dark FOV"
    rows = int(label_get(text, "ROWS"))
    tab_bytes = int(label_get(text, "REQUIRED_STORAGE_BYTES"))
    if tab_bytes != HEADER_BYTES + rows * ROW_BYTES:
        raise ValueError(f"{product}: REQUIRED_STORAGE_BYTES {tab_bytes} != 1368 + 342*ROWS")
    return {
        "tab_bytes": str(tab_bytes), "rows": str(rows),
        "start_time": label_get(text, "START_TIME"), "stop_time": label_get(text, "STOP_TIME"),
        "csunzen_min": f"{zmin:.5f}", "csunzen_max": f"{zmax:.5f}",
        "cloctime_min": label_get(text, "LRO:DLRE_CLOCTIME_MIN"),
        "cloctime_max": label_get(text, "LRO:DLRE_CLOCTIME_MAX"),
        "ch7_radiance_min": label_get(text, "LRO:DLRE_CH7_RADIANCE_MIN"),
        "ch7_radiance_max": label_get(text, "LRO:DLRE_CH7_RADIANCE_MAX"),
        "mission_phase": label_get(text, "MISSION_PHASE_NAME"),
    }, "ok"


def targets():
    out = []
    for y in YEARS:
        for m in range(1, 13):
            for d in DAYS:
                out.append(f"{y}{m:02d}{d:02d}")
    return out


def main():
    p = argparse.ArgumentParser()
    p.add_argument("cmd", choices=["resolve"])
    p.add_argument("--md5-subset", required=True)
    p.add_argument("--work", required=True)
    a = p.parse_args()
    md5s = md5_map(a.md5_subset)
    print("\t".join(COLUMNS))
    for k, day in enumerate(targets()):
        want = "day" if k % 2 == 0 else "night"
        rel_dir = f"{day[:4]}/{day[:6]}/{day}"
        listing = os.path.join(a.work, f"{day}.html")
        curl(f"{BASE}/data/{rel_dir}/", listing)
        html = open(listing, "r", encoding="ascii", errors="replace").read()
        start = (53 * k + 17) % 144
        chosen = None
        reasons = {}
        for step in range(288):
            if step == 144:
                want += "_relaxed"
            slot = (start + step) % 144
            product = f"{day}{slot // 6:02d}{(slot % 6) * 10:02d}"
            names = [f"{product}_rdr.{e}" for e in ("zip", "lbl", "xml")]
            if not all(n in md5s for n in names):
                reasons["absent"] = reasons.get("absent", 0) + 1
                continue
            m = re.search(r"\s(\d+)\s+<A HREF=\"[^\"]*/" + product + r"_rdr\.zip\">", html, re.I)
            if not m:
                reasons["unlisted"] = reasons.get("unlisted", 0) + 1
                continue
            lbl = os.path.join(a.work, f"{product}.lbl")
            if not os.path.exists(lbl):
                curl(f"{BASE}/data/{rel_dir}/{product}_rdr.lbl", lbl)
            text = open(lbl, "r", encoding="ascii", errors="strict").read()
            info, why = judge_label(text, product, want)
            if info is None:
                reasons[why] = reasons.get(why, 0) + 1
                continue
            row = dict(info, product=product, rel_dir=rel_dir, regime=want, zip_bytes=m.group(1),
                       zip_md5=md5s[names[0]], lbl_md5=md5s[names[1]], xml_md5=md5s[names[2]])
            chosen = row
            break
        if chosen is None:
            sys.exit(f"FATAL: no {want} product on {day} ({reasons})")
        print("\t".join(chosen[c] for c in COLUMNS), flush=True)
        print(f"resolved k={k} {chosen['product']} {want} start_slot={start} skipped={reasons}", file=sys.stderr)


if __name__ == "__main__":
    main()
