#!/usr/bin/env python3
"""Resolve the pinned NuSTAR mast-aspect selection (writes sources.tsv).

Documents how sources.tsv was produced; download.sh does not run it.
Network I/O goes through the curl CLI. Steps:

1. List https://heasarc.gsfc.nasa.gov/FTP/nustar/data/obs/<cc>/<d>/ for every
   cycle directory cc (00..12) and program digit d, and collect the 11-digit
   obsid directories.
2. Survey mode (--survey N): probe N evenly spaced obsids per cycle and
   tabulate METSTATE and row cadence, to see which cadence dominates.
3. Select mode: sort each cycle's obsids, cut them into --per-cycle equal
   strata, and in each stratum walk forward to the first obsid whose
   event_cl/nu<obsid>_mast.fits.gz passes a prefix probe. The probe is a
   32 KiB range GET, gunzipped as far as it goes. The file must have the
   expected MAST_ASPECT schema (TIME 1D, T_FBOB 3D mm, Q_FBOB 4D, NAXIS1=64),
   (cycles 06..12 get --per-cycle strata, cycles 00..05 --early-per-cycle
   strata because nearly all of their files are at 0.0625 s),
   at least MIN_ROWS and at most MAX_ROWS rows (the cap bounds the total
   size without cutting any file), rows spaced at the pinned 0.25 s cadence (every
   step in at least 99% of the decoded prefix steps, none non-increasing), T_FBOB_z constant at 10545.8768 and
   Q_FBOB_x = Q_FBOB_y = 0. Files at any other cadence (for example the
   0.0625 s METSTATE=0 files) and slews or calibration stubs with fewer rows
   are skipped. Only the first matching obsid per target name (OBJECT) is
   kept, so one long campaign does not dominate. At most --max-walk obsids
   are probed per stratum.
   The full-file cadence check runs again in build.sh, which fails on
   mixed-cadence files.
"""

import argparse
import collections
import concurrent.futures as cf
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "scripts"))
import nustar_fits as N  # noqa: E402

UA = "openzl-public-datasets-nustar-mast/1.0"
CYCLES = ["%02d" % i for i in range(13)]


def curl(url, out, rng=None, headers=None):
    cmd = ["curl", "--silent", "--show-error", "--location", "--retry", "5",
           "--retry-delay", "3", "--retry-all-errors", "--max-time", "120",
           "--user-agent", UA, "--output", out, "--write-out", "%{http_code}"]
    if rng:
        cmd += ["--range", rng]
    if headers:
        cmd += ["--dump-header", headers]
    cmd.append(url)
    r = subprocess.run(cmd, capture_output=True, text=True)
    return r.stdout.strip()


def listing(url, path):
    if not os.path.exists(path):
        code = curl(url, path + ".part")
        if code != "200":
            raise SystemExit("listing %s failed: HTTP %s" % (url, code))
        os.replace(path + ".part", path)
    return open(path, encoding="latin-1").read()


def list_obsids(cache):
    out = {}
    for cc in CYCLES:
        html = listing(N.BASE_URL + cc + "/", os.path.join(cache, "list_%s.html" % cc))
        digits = sorted(set(re.findall(r'href="(\d)/"', html)))
        obs = []
        for d in digits:
            h = listing(N.BASE_URL + "%s/%s/" % (cc, d), os.path.join(cache, "list_%s_%s.html" % (cc, d)))
            obs += [(cc, d, o) for o in re.findall(r'href="(\d{11})/"', h)]
        out[cc] = sorted(set(obs), key=lambda t: t[2])
    return out


def mast_url(cc, d, obsid):
    return N.BASE_URL + "%s/%s/%s/event_cl/nu%s_mast.fits.gz" % (cc, d, obsid, obsid)


def probe(cc, d, obsid, cache):
    url = mast_url(cc, d, obsid)
    pfx = os.path.join(cache, "pfx_%s.bin" % obsid)
    hdr = os.path.join(cache, "pfx_%s.hdr" % obsid)
    if not (os.path.exists(pfx) and os.path.exists(hdr)):
        code = curl(url, pfx + ".part", rng="0-32767", headers=hdr + ".part")
        if code not in ("206", "200"):
            return {"obsid": obsid, "status": "http_%s" % code}
        os.replace(pfx + ".part", pfx)
        os.replace(hdr + ".part", hdr)
    headers = open(hdr, encoding="latin-1").read()
    m = re.findall(r"(?im)^content-range:\s*bytes\s+\d+-\d+/(\d+)", headers)
    if not m:
        return {"obsid": obsid, "status": "no_content_range"}
    size = int(m[-1])
    lm = re.findall(r"(?im)^last-modified:\s*(.+?)\s*$", headers)
    try:
        prim, cards, cols = N.probe_prefix(open(pfx, "rb").read())
        N.check_mast_header(cards, obsid)
    except (N.FitsError, Exception) as e:  # noqa: BLE001
        return {"obsid": obsid, "status": "parse_error:%s" % str(e)[:60]}
    t = cols[0]
    steps = collections.Counter(round(t[i + 1] - t[i], 4) for i in range(len(t) - 1))
    rec = {
        "obsid": obsid, "cycle": cc, "digit": d, "url": url, "size_bytes": size,
        "last_modified": lm[-1] if lm else "",
        "naxis2": int(cards["NAXIS2"]), "datasum": cards.get("DATASUM", "").strip(),
        "checksum": cards.get("CHECKSUM", "").strip(),
        "metstate": cards.get("METSTATE", ""), "date_obs": cards.get("DATE-OBS", ""),
        "tstart": cards.get("TSTART", ""), "tstop": cards.get("TSTOP", ""),
        "object": prim.get("OBJECT", "").strip(), "creator": cards.get("CREATOR", ""),
        "step": steps.most_common(1)[0][0] if steps else None,
        "prefix_rows": len(t),
    }
    good, nonincr = N.cadence_stats(t)
    ok_cad = len(t) > 100 and nonincr == 0 and good >= N.MIN_CADENCE_SHARE * (len(t) - 1)
    if rec["naxis2"] < N.MIN_ROWS:
        rec["status"] = "short"
    elif rec["naxis2"] > N.MAX_ROWS:
        rec["status"] = "too_long"
    elif not ok_cad:
        rec["status"] = "cadence_%s" % rec["step"]
    elif any(v != N.TZ_CONST for v in cols[3]) or any(v != 0.0 for v in cols[4]) or any(v != 0.0 for v in cols[5]):
        rec["status"] = "layout"
    elif len(set(cols[1])) < 10:
        rec["status"] = "flat_prefix"
    else:
        rec["status"] = "ok"
    return rec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", default="/tmp/autocollect/heasarc_nustar_mast_aspect_metrology_f64/discover_cache")
    ap.add_argument("--survey", type=int, default=0)
    ap.add_argument("--per-cycle", type=int, default=16, help="strata per cycle 06..12")
    ap.add_argument("--early-per-cycle", type=int, default=3, help="strata per cycle 00..05 (0.25 s files are rare there)")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "sources.tsv"))
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--max-walk", type=int, default=160, help="max obsids probed per stratum")
    a = ap.parse_args()
    os.makedirs(a.cache, exist_ok=True)
    obs = list_obsids(a.cache)
    print("obsids per cycle:", {k: len(v) for k, v in obs.items()}, "total", sum(len(v) for v in obs.values()), file=sys.stderr)

    if a.survey:
        jobs = []
        for cc, lst in obs.items():
            for k in range(a.survey):
                jobs.append(lst[(2 * k + 1) * len(lst) // (2 * a.survey)])
        with cf.ThreadPoolExecutor(a.workers) as ex:
            res = list(ex.map(lambda j: probe(*j, a.cache), jobs))
        tab = collections.Counter()
        for r in res:
            key = (r.get("cycle", "?"), r.get("metstate", ""), r.get("step"), r["status"].split(":")[0])
            tab[key] += 1
            print(r["obsid"], r.get("cycle"), r.get("metstate"), r.get("step"), r.get("naxis2"), r.get("size_bytes"), r["status"], r.get("object"), file=sys.stderr)
        for k, v in sorted(tab.items(), key=lambda kv: str(kv[0])):
            print(k, v)
        return

    selected = []
    seen_objects = set()
    stats = collections.Counter()
    for cc, lst in obs.items():
        n = len(lst)
        k = a.per_cycle if int(cc) >= 6 else a.early_per_cycle
        for s in range(k):
            lo, hi = s * n // k, (s + 1) * n // k
            chosen = None
            walked = 0
            for i in range(lo, min(hi, lo + a.max_walk), 4):
                batch = lst[i:min(i + 4, hi)]
                with cf.ThreadPoolExecutor(a.workers) as ex:
                    res = list(ex.map(lambda j: probe(*j, a.cache), batch))
                for r in res:
                    walked += 1
                    stats[r["status"].split(":")[0]] += 1
                    if r["status"] == "ok" and r["object"].upper() not in seen_objects:
                        chosen = r
                        break
                if chosen:
                    break
            if chosen:
                chosen["stratum"] = "%s_%02d" % (cc, s)
                chosen["walked"] = walked
                seen_objects.add(chosen["object"].upper())
                selected.append(chosen)
                print("selected", chosen["stratum"], chosen["obsid"], chosen["naxis2"], chosen["size_bytes"], chosen["object"], file=sys.stderr)
            else:
                print("stratum %s_%02d: no eligible obsid" % (cc, s), file=sys.stderr)
    cols = ["obsid", "cycle", "digit", "url", "size_bytes", "naxis2", "datasum", "checksum", "metstate",
            "date_obs", "tstart", "tstop", "object", "creator", "last_modified", "stratum", "walked"]
    with open(a.out, "w") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in sorted(selected, key=lambda r: r["obsid"]):
            fh.write("\t".join(str(r[c]).replace("\t", " ") for c in cols) + "\n")
    print("probe status counts:", dict(stats), file=sys.stderr)
    print("selected %d files, %d bytes, %d rows" % (
        len(selected), sum(r["size_bytes"] for r in selected), sum(r["naxis2"] for r in selected)), file=sys.stderr)


if __name__ == "__main__":
    main()
