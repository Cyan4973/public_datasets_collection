#!/usr/bin/env python3
"""Resolve the pinned BRO GLD dossier list (sources.tsv) from metadata only.

Run by discover.sh, never by download.sh/build.sh. All network I/O goes
through curl (subprocess) so the script honours the user's curl config.

Subcommands
  pool   PAGES_DIR OUT_TSV         PDOK cursor-page snapshot -> candidate pool
  probe  POOL_TSV CACHE_DIR OUT    observationsSummary + 2-day TVP probe

Selection (all metadata, nothing from the payload CSVs):
  pool  : number_of_observations >= 2, not under review, research span
          (research_last_date - research_first_date) >= 548 days; ordered by
          sha256(bro_id) so the walk is deterministic but not register-ordered.
  probe : walk the pool in that order, at most PARTY_CAP accepted dossiers per
          delivery_accountable_party; a dossier is accepted when its
          observationsSummary lists 'reguliereMeting'/'volledigBeoordeeld'
          observations covering >= 365 days in total and a 2-day TVP window
          in the middle of its longest such observation holds >= 12 points
          with a median spacing of 45..75 minutes (hourly logger).
"""
import concurrent.futures
import datetime
import hashlib
import json
import os
import re
import statistics
import subprocess
import sys

SUMMARY_URL = "https://publiek.broservices.nl/gm/gld/v1/objects/{id}/observationsSummary"
OBS_URL = ("https://publiek.broservices.nl/gm/gld/v1/objects/{id}/observations/{obs}"
           "?startTVPTime={a}&endTVPTime={b}")
PARTY_CAP = 6
MIN_ASSESSED_DAYS = 365
UA = "openzl-public-datasets-bro-gld-discover/1.0"


def curl(url, out):
    if os.path.exists(out) and os.path.getsize(out) > 0:
        return True
    tmp = out + ".part"
    r = subprocess.run(["curl", "-s", "-f", "--globoff", "--retry", "4", "--retry-delay", "3",
                        "--max-time", "120", "-A", UA, "-o", tmp, url])
    if r.returncode != 0:
        if os.path.exists(tmp):
            os.remove(tmp)
        return False
    os.replace(tmp, out)
    return True


def cmd_pool(pages_dir, out_tsv):
    feats = []
    stamps = []
    for fn in sorted(os.listdir(pages_dir)):
        if not fn.endswith(".json"):
            continue
        d = json.load(open(os.path.join(pages_dir, fn)))
        stamps.append(d.get("timeStamp"))
        feats += [f["properties"] for f in d["features"]]
    pool = []
    for p in feats:
        if (p.get("number_of_observations") or 0) < 2 or p.get("under_review_time"):
            continue
        if not p.get("research_first_date") or not p.get("research_last_date"):
            continue
        a = datetime.date.fromisoformat(p["research_first_date"])
        b = datetime.date.fromisoformat(p["research_last_date"])
        if (b - a).days < 548:
            continue
        pool.append(p)
    pool.sort(key=lambda p: hashlib.sha256(p["bro_id"].encode()).hexdigest())
    with open(out_tsv, "w") as f:
        f.write("bro_id\tparty\tquality_regime\tresearch_first_date\tresearch_last_date\tnumber_of_observations\n")
        for p in pool:
            f.write("\t".join([p["bro_id"], p["delivery_accountable_party"], p["quality_regime"],
                               p["research_first_date"], p["research_last_date"],
                               str(p["number_of_observations"])]) + "\n")
    print(json.dumps({"features": len(feats), "pool": len(pool), "pages": len(stamps),
                      "first_page_time": stamps[0] if stamps else None,
                      "last_page_time": stamps[-1] if stamps else None,
                      "max_bro_id": max(p["bro_id"] for p in feats)}))


def dmy(s):
    return datetime.datetime.strptime(s, "%d-%m-%Y").date()


def probe_one(row, cache):
    bro = row["bro_id"]
    sfile = os.path.join(cache, bro + ".summary.json")
    if not curl(SUMMARY_URL.format(id=bro), sfile):
        return {"status": "summary_fetch_failed"}
    try:
        summ = json.load(open(sfile))
    except ValueError:
        return {"status": "summary_bad_json"}
    obs = []
    for o in summ:
        if o.get("observationType") != "reguliereMeting" or o.get("observationStatus") != "volledigBeoordeeld":
            continue
        try:
            a, b = dmy(o["startDate"]), dmy(o["endDate"])
        except (KeyError, TypeError, ValueError):
            continue
        obs.append((a, b, o["observationId"]))
    days = sum((b - a).days + 1 for a, b, _ in obs)
    if days < MIN_ASSESSED_DAYS:
        return {"status": "assessed_days_short", "assessed_days": days}
    a, b, oid = max(obs, key=lambda t: ((t[1] - t[0]).days, t[2]))
    mid = a + datetime.timedelta(days=max(0, ((b - a).days - 2) // 2))
    w0 = mid.isoformat() + "T00:00:00"
    w1 = (mid + datetime.timedelta(days=2)).isoformat() + "T00:00:00"
    pfile = os.path.join(cache, bro + ".probe.xml")
    if not curl(OBS_URL.format(id=bro, obs=oid, a=w0, b=w1), pfile):
        return {"status": "probe_fetch_failed", "assessed_days": days}
    xml = open(pfile, encoding="utf-8", errors="replace").read()
    times = [datetime.datetime.fromisoformat(t) for t in re.findall(r"<waterml:time>([^<]+)</waterml:time>", xml)]
    gaps = [(y - x).total_seconds() / 60 for x, y in zip(times, times[1:])]
    med = statistics.median(gaps) if gaps else None
    res = {"assessed_days": days, "probe_obs": oid, "probe_window": w0[:10], "probe_points": len(times),
           "probe_median_gap_min": med}
    if len(times) >= 12 and med is not None and 45 <= med <= 75:
        res["status"] = "accepted"
    else:
        res["status"] = "not_hourly"
    return res


def cmd_probe(pool_tsv, cache, out, target):
    os.makedirs(cache, exist_ok=True)
    rows = []
    with open(pool_tsv) as f:
        hdr = f.readline().rstrip("\n").split("\t")
        for line in f:
            rows.append(dict(zip(hdr, line.rstrip("\n").split("\t"))))
    accepted = []
    per_party = {}
    log = open(out + ".probe_log.tsv", "w")
    i = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        while i < len(rows) and len(accepted) < target:
            batch = []
            pending = dict(per_party)
            while i < len(rows) and len(batch) < 24:
                r = rows[i]
                i += 1
                if pending.get(r["party"], 0) >= PARTY_CAP:
                    continue
                pending[r["party"]] = pending.get(r["party"], 0) + 1
                batch.append(r)
            results = list(ex.map(lambda r: probe_one(r, cache), batch))
            for r, res in zip(batch, results):
                log.write("\t".join([r["bro_id"], r["party"], res["status"], json.dumps(res)]) + "\n")
                if res["status"] != "accepted" or len(accepted) >= target:
                    continue
                if per_party.get(r["party"], 0) >= PARTY_CAP:
                    continue
                per_party[r["party"]] = per_party.get(r["party"], 0) + 1
                accepted.append((r, res))
            log.flush()
            print(f"walked={i} accepted={len(accepted)} parties={len(per_party)}", file=sys.stderr)
    accepted.sort(key=lambda t: t[0]["bro_id"])
    with open(out, "w") as f:
        f.write("bro_id\tparty\tquality_regime\tresearch_first_date\tresearch_last_date\t"
                "assessed_days\tprobe_obs\tprobe_window\tprobe_points\tprobe_median_gap_min\n")
        for r, res in accepted:
            f.write("\t".join([r["bro_id"], r["party"], r["quality_regime"], r["research_first_date"],
                               r["research_last_date"], str(res["assessed_days"]), res["probe_obs"],
                               res["probe_window"], str(res["probe_points"]),
                               "%g" % res["probe_median_gap_min"]]) + "\n")
    print(json.dumps({"walked": i, "accepted": len(accepted), "parties": len(per_party)}))


if __name__ == "__main__":
    if sys.argv[1] == "pool":
        cmd_pool(sys.argv[2], sys.argv[3])
    elif sys.argv[1] == "probe":
        cmd_probe(sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5]) if len(sys.argv) > 5 else 320)
    else:
        sys.exit("usage: discover.py pool|probe ...")
