#!/usr/bin/env bash
# Documents how sources.tsv was produced (run once at authoring time; not part
# of the download/build path).
#
# 1. Fetch the Cloudnet raw-files listing of the Vaisala CL51 instrument type
#    for the three sites whose CL51 uploads ONE raw log file per day:
#      GET /api/raw-files?instrument=cl51&site=ny-alesund   (AWI CL51 F0520002,
#          instrument 38c84797-..., files naYYMMDD.cl, 2016-06-10 ..)
#      GET /api/raw-files?instrument=cl51&site=neumayer     (AWI CL51 F3460002,
#          instrument f9703e0d-..., files nmYYMMDD.cl, 2023-01-01 ..)
#      GET /api/raw-files?instrument=cl51&site=chilbolton   (UKRI CL51 K0150001,
#          instrument 1ca2b7d6-..., files CYMMDD00.DAT, 2014-07-22 ..)
#    The other CL51 sites are not used: Potenza (6-hour files), Norunda
#    (hourly), Sonnblick and L'Aquila (5-minute files of ~20 profiles).
# 2. For each site, seven nominal dates spread over seasons and years of the
#    site's record.  For each nominal date take the first date within
#    [nominal, nominal + 13 days] that has exactly one eligible file:
#    status "processed", the site's instrument uuid, the site's daily filename
#    pattern for that date, and a full-day size (ny-alesund >= 40,000,000 B;
#    neumayer >= 42,000,000 B; chilbolton == 22,671,453 B, the 2,880-profile
#    30-s day that is the modal size).  A nominal date with no eligible file
#    in its window is fatal (pick another nominal date).
#
#   bash discover.sh [listing_dir] > sources.tsv
set -euo pipefail

WORK="$(mktemp -d /tmp/cl51_discover.XXXXXX)"
trap 'rm -rf "$WORK"' EXIT
LDIR="${1:-}"
if [ -z "$LDIR" ]; then
  LDIR="$WORK"
  for s in ny-alesund neumayer chilbolton; do
    curl --fail --silent --show-error --max-time 600 --output "$LDIR/list_$s.json" \
      "https://cloudnet.fmi.fi/api/raw-files?instrument=cl51&site=$s"
  done
fi

python3 -I - "$LDIR" <<'PY'
import datetime as dt, json, re, sys
ldir = sys.argv[1]
SITES = {
    "ny-alesund": dict(
        inst="38c84797-7e76-4f16-96cf-6bc31142ac71",
        pat=lambda d: re.compile(r"na%s\.cl" % d.strftime("%y%m%d")),
        size_ok=lambda n: n >= 40_000_000,
        nominal=["2017-02-15", "2018-06-15", "2019-10-15", "2021-03-15",
                 "2022-08-15", "2024-01-15", "2025-05-15"]),
    "neumayer": dict(
        inst="f9703e0d-f4d1-43ee-9288-1b5d8a9bf98b",
        pat=lambda d: re.compile(r"nm%s\.cl" % d.strftime("%y%m%d")),
        size_ok=lambda n: n >= 42_000_000,
        nominal=["2023-02-15", "2023-08-15", "2024-01-15", "2024-06-15",
                 "2025-03-15", "2025-10-15", "2026-05-15"]),
    "chilbolton": dict(
        inst="1ca2b7d6-323f-486b-9853-e16460ec59d3",
        pat=lambda d: re.compile(r"C%d%s00(-[0-9a-f]+)?\.DAT" % (d.year % 10, d.strftime("%m%d"))),
        size_ok=lambda n: n == 22_671_453,
        nominal=["2015-05-15", "2016-12-15", "2018-04-15", "2019-09-15",
                 "2021-02-15", "2023-06-15", "2025-10-15"]),
}
print("site\tnominal\tdate\tuuid\tfilename\tsize\tmd5")
for site, cfg in SITES.items():
    rows = json.load(open(f"{ldir}/list_{site}.json"))
    by_date = {}
    for r in rows:
        if r["site"]["id"] != site or r["instrument"]["uuid"] != cfg["inst"]:
            raise SystemExit(f"unexpected site/instrument in {site} listing: {r['uuid']}")
        by_date.setdefault(r["measurementDate"], []).append(r)
    for nom in cfg["nominal"]:
        d0 = dt.date.fromisoformat(nom)
        for k in range(14):
            d = d0 + dt.timedelta(days=k)
            pat = cfg["pat"](d)
            ok = [r for r in by_date.get(d.isoformat(), [])
                  if r["status"] == "processed" and pat.fullmatch(r["filename"])
                  and cfg["size_ok"](int(r["size"]))]
            if len(ok) == 1:
                r = ok[0]
                print("\t".join([site, nom, d.isoformat(), r["uuid"], r["filename"], r["size"], r["checksum"]]))
                break
        else:
            raise SystemExit(f"no eligible file for {site} {nom}")
PY
