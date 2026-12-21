#!/usr/bin/env bash
# Documentation / re-derivation of files.tsv (NOT run by the pipeline).
# Resolved 2026-12-20. Writes only under WORK (default /tmp/ebas_smps_discover).
#  1. DataCite: all DOIs of prefix 10.48597 titled "Measurement of
#     Particle_number_size_distribution" (7,759); keep latest versions that
#     have parts (HasPart, no IsPreviousVersionOf): 2,970.
#  2. DAS of each ebas_doi/<c1c2>/<c3c4>/<c6c7>/<DOI>.nc (2,969 exist; all
#     CC BY 4.0): keep instrument type exactly "smps", explicit
#     ebas_data_level "2", an amean variable: 305. DDS: amean on the single
#     d_D grid: 254.
#  3. Per station, greedy non-overlapping time coverage by descending D*T
#     (ties: newer ebas_revision_date, then DOI): 182; drop T < 720 h: 173.
#  4. Strided probe slice [0:1:D-1][0:stride:T-1], stride=max(1,T//120):
#     keep max decimals == 3 and >= 80 % of non-zero values with exactly 3
#     decimals: 46 files (38,867,520 values). Pin probe SHA-256 (BE bytes).
# The main thredds.nilu.no/ebas catalog (109 smps 1h lev2 files) was not
# used: only 10 of its files carry a CC BY 4.0 license attribute.
set -euo pipefail
WORK="${WORK:-/tmp/ebas_smps_discover}"
mkdir -p "$WORK/dc" "$WORK/das" "$WORK/dds" "$WORK/probe"
cd "$WORK"
TDS="https://thredds.nilu.no/thredds/dodsC"
V="v_particle_number_size_distribution_amean"
doipath() { local d="$1"; echo "ebas_doi/${d:0:2}/${d:2:2}/${d:5:2}/$d.nc"; }

url='https://api.datacite.org/dois?prefix=10.48597&query=titles.title:%22Measurement%20of%20Particle_number_size_distribution%22&page[size]=1000&page[cursor]=1'
i=0
while [ -n "$url" ]; do
  i=$((i + 1))
  curl -g -sS --fail --retry 3 --max-time 300 -o "dc/p$i.json" "$url"
  url="$(python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1]))["links"].get("next",""))' "dc/p$i.json")"
done
python3 -I - <<'PY'
import glob, json
out = set()
for f in glob.glob("dc/p*.json"):
    for x in json.load(open(f))["data"]:
        rels = {r["relationType"] for r in x["attributes"].get("relatedIdentifiers", [])}
        if "HasPart" in rels and "IsPreviousVersionOf" not in rels:
            out.add(x["id"].split("/")[1].upper())
open("latest_dois.txt", "w").write("\n".join(sorted(out)) + "\n")
print("latest versions", len(out))
PY

while read -r d; do
  [ -s "das/$d.das" ] || curl -sS --fail --retry 3 --max-time 120 -o "das/$d.das" "$TDS/$(doipath "$d").das" || rm -f "das/$d.das"
done < latest_dois.txt

python3 -I - <<'PY'
import glob, os, re
keep = []
for p in sorted(glob.glob("das/*.das")):
    das = open(p, encoding="utf-8", errors="replace").read()
    if set(re.findall(r'ebas_instrument_type "([^"]*)"', das)) != {"smps"}:
        continue
    if set(re.findall(r'ebas_data_level "([^"]*)"', das)) != {"2"}:
        continue
    if "\n    v_particle_number_size_distribution_amean {" not in das:
        continue
    keep.append(os.path.basename(p)[:-4])
open("cand1.txt", "w").write("\n".join(keep) + "\n")
print("smps level-2 amean", len(keep))
PY
while read -r d; do
  [ -s "dds/$d.dds" ] || curl -sS --fail --retry 3 --max-time 120 -o "dds/$d.dds" "$TDS/$(doipath "$d").dds"
done < cand1.txt

python3 -I - <<'PY'
import json, re
sel_in = []
for d in open("cand1.txt").read().split():
    dds = open(f"dds/{d}.dds").read()
    das = open(f"das/{d}.das", encoding="utf-8", errors="replace").read()
    m = re.search(r"Float64 v_particle_number_size_distribution_amean\[d_D = (\d+)\]\[time = (\d+)\];", dds)
    if not m:
        continue
    g = das[das.find("NC_GLOBAL"):]
    v = das[das.find("\n    v_particle_number_size_distribution_amean {"):]
    v = v[:v.find("\n    }", 5)]
    a = lambda k, s: (re.search(r"\b" + k + r' "([^"]*)"', s) or [None, None])[1]
    sel_in.append(dict(doi=d, D=int(m[1]), T=int(m[2]), station=a("ebas_station_code", g),
                       tcs=a("time_coverage_start", g), tce=a("time_coverage_end", g),
                       matrix=a("ebas_matrix", v), iname=a("ebas_instrument_name", v),
                       rev=a("ebas_revision_date", v) or ""))
by = {}
for o in sel_in:
    by.setdefault(o["station"], []).append(o)
sel = []
for st, v in sorted(by.items()):
    v.sort(key=lambda o: (-o["D"] * o["T"], -int(o["rev"][:10].replace("-", "") or 0), o["doi"]))
    chosen = []
    for o in v:
        if all(o["tce"] <= c["tcs"] or o["tcs"] >= c["tce"] for c in chosen):
            chosen.append(o)
    sel += [o for o in chosen if o["T"] >= 720]
json.dump(sel, open("sel.json", "w"))
print("non-overlapping, T>=720 h:", len(sel))
PY

python3 -I -c '
import json
for o in json.load(open("sel.json")):
    print(o["doi"], o["D"] - 1, o["T"] - 1, max(1, o["T"] // 120))' |
while read -r d dmax tmax stride; do
  [ -s "probe/$d.dods" ] || curl -sS --fail --retry 3 --max-time 300 -o "probe/$d.dods" \
    "$TDS/$(doipath "$d").dods?$V.$V%5B0:1:$dmax%5D%5B0:$stride:$tmax%5D"
done

python3 -I - "$WORK/files.tsv.discovered" <<'PY'
import hashlib, json, math, struct, sys
def dec(v):
    r = repr(v)
    if "e" in r:
        m, e = r.split("e"); f = len(m.partition(".")[2]) if m.partition(".")[2] != "0" else 0
        return max(0, f - int(e))
    fr = r.partition(".")[2]
    return 0 if fr in ("", "0") else len(fr)
rows = []
for o in json.load(open("sel.json")):
    b = open(f"probe/{o['doi']}.dods", "rb").read(); i = b.find(b"\nData:\n") + 7
    n = struct.unpack_from(">I", b, i)[0]; raw = b[i + 8:i + 8 + 8 * n]
    nz = [v for v in struct.unpack(f">{n}d", raw) if v == v and v != 0]
    ds = [dec(v) for v in nz]
    if not nz or max(ds) != 3 or sum(1 for k in ds if k == 3) / len(nz) < 0.8:
        continue
    d = o["doi"]
    rows.append("\t".join([d, f"ebas_doi/{d[0:2]}/{d[2:4]}/{d[5:7]}/{d}.nc", o["station"], o["tcs"], o["tce"],
                           str(o["D"]), str(o["T"]), o["matrix"], o["iname"], o["rev"],
                           str(max(1, o["T"] // 120)), hashlib.sha256(raw).hexdigest()]))
rows.sort(key=lambda r: (r.split("\t")[2], r.split("\t")[3]))
hdr = "# doi\turl_path\tstation\ttime_coverage_start\ttime_coverage_end\tn_diameter\tn_time\tmatrix\tinstrument_name\trevision_date\tprobe_time_stride\tprobe_sha256_be"
open(sys.argv[1], "w").write(hdr + "\n" + "\n".join(rows) + "\n")
print("3-decimal lattice files:", len(rows), "->", sys.argv[1])
PY
# compare with: diff <(grep -v "^#" "$WORK/files.tsv.discovered") <(grep -v "^#" files.tsv)
