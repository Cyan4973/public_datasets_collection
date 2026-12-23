#!/usr/bin/env bash
# Documentation / re-derivation of files.tsv (NOT run by the pipeline).
# Resolved 2026-12-23. Writes only under WORK (default /tmp/ebas_aeth_discover).
#
#  1. DataCite: all DOIs of prefix 10.48597 titled "Measurement of
#     Aerosol_absorption_coefficient" (10,461 records); keep latest versions
#     that have parts (HasPart, no IsPreviousVersionOf): 2,002.
#  2. DAS of each ebas_doi/<c1c2>/<c3c4>/<c6c7>/<DOI>.nc (2,002 exist):
#     1,342 have v_aerosol_absorption_coefficient_amean, all
#     filter_absorption_photometer. Models: PSAP 548, CLAP 294, MAAP 205,
#     AE31 83, AE33 76, others/unset. Keep: global license AND variable
#     ebas_data_license CC BY 4.0, ebas_instrument_type
#     filter_absorption_photometer, ebas_instrument_manufacturer Magee,
#     ebas_instrument_model exactly AE31 or AE33, ebas_data_level "2",
#     ebas_resolution_code 1h, ebas_statistics "arithmetic mean", units 1/Mm:
#     AE31 81, AE33 73.
#  3. DDS + wavelength coordinate (dimension name varies: d_Wavelength,
#     d_Wavelength_d0, d_Wavelength_d1): keep an exact 880.0 entry; the 880
#     index k is looked up per file: AE31 74, AE33 68.
#  4. Strided probe slice of the 880 nm row ([k:1:k][0:s:T-1], s=max(1,T//400)):
#     the decimal lattice differs by submission (2-6 decimals, some 7/8/17-dp
#     re-aggregated means), not by model. Regime = max decimals == 6, >= 85 %
#     of non-zero finite probe values with exactly 6 decimals, |probe median|
#     <= 100 1/Mm (drops four ~1000x / ~100x mis-scaled files). AE31 42,
#     AE33 23 -> AE31 is the dominant model; AE33 (DualSpot real-time loading
#     compensation, different processing chain) is NOT mixed in.
#  5. AE31 only, per station: greedy non-overlapping time coverage by
#     descending estimated finite count (T * probe finite share; ties: newer
#     revision, then DOI); drop files with < 1,000 estimated finite values.
set -euo pipefail
WORK="${WORK:-/tmp/ebas_aeth_discover}"
mkdir -p "$WORK/dc" "$WORK/das" "$WORK/dds" "$WORK/wl" "$WORK/probe"
cd "$WORK"
TDS="https://thredds.nilu.no/thredds/dodsC"
V="v_aerosol_absorption_coefficient_amean"
doipath() { local d="$1"; echo "ebas_doi/${d:0:2}/${d:2:2}/${d:5:2}/$d.nc"; }

if [ ! -s latest_dois.txt ]; then
  url='https://api.datacite.org/dois?prefix=10.48597&query=titles.title:%22Measurement%20of%20Aerosol_absorption_coefficient%22&page[size]=1000&page[cursor]=1'
  i=0
  while [ -n "$url" ]; do
    i=$((i + 1))
    curl -g -sS --fail --retry 3 --max-time 300 -o "dc/p$i.json" "$url"
    n="$(python3 -I -c 'import json,sys; print(len(json.load(open(sys.argv[1]))["data"]))' "dc/p$i.json")"
    [ "$n" = 0 ] && break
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
print("latest versions with parts", len(out))
PY
fi

while read -r d; do
  [ -s "das/$d.das" ] || curl -sS --fail --retry 3 --max-time 120 -o "das/$d.das" "$TDS/$(doipath "$d").das" || rm -f "das/$d.das"
done < latest_dois.txt

python3 -I - <<'PY'
import glob, json, os, re
def blk(das, name):
    m = re.search(r"\n    " + re.escape(name) + r" \{(.*?)\n    \}", das, re.S)
    return m.group(1) if m else None
def attr(b, k):
    m = re.search(r'\b' + re.escape(k) + r' "([^"]*)";', b or "")
    return m.group(1) if m else None
LIC = "https://creativecommons.org/licenses/by/4.0/"
keep = []
for p in sorted(glob.glob("das/*.das")):
    das = open(p, encoding="utf-8", errors="replace").read()
    v = blk(das, "v_aerosol_absorption_coefficient_amean")
    g = blk(das, "NC_GLOBAL")
    if v is None or g is None:
        continue
    r = dict(doi=os.path.basename(p)[:-4], model=attr(v, "ebas_instrument_model"),
             station=attr(v, "ebas_station_code"), matrix=attr(v, "ebas_matrix"),
             iname=attr(v, "ebas_instrument_name"), rev=attr(v, "ebas_revision_date") or "",
             tcs=attr(g, "time_coverage_start"), tce=attr(g, "time_coverage_end"))
    ok = (attr(g, "license") == LIC and attr(v, "ebas_data_license") == LIC
          and attr(v, "ebas_instrument_type") == "filter_absorption_photometer"
          and attr(v, "ebas_instrument_manufacturer") == "Magee"
          and r["model"] in ("AE31", "AE33") and attr(v, "ebas_data_level") == "2"
          and attr(g, "ebas_resolution_code") == "1h"
          and attr(v, "ebas_statistics") == "arithmetic mean" and attr(v, "units") == "1/Mm")
    if ok:
        keep.append(r)
json.dump(keep, open("cand1.json", "w"))
print("Magee AE31/AE33 level-2 1h amean CC-BY:", len(keep))
PY

python3 -I -c 'import json; [print(r["doi"]) for r in json.load(open("cand1.json"))]' |
while read -r d; do
  [ -s "dds/$d.dds" ] || curl -sS --fail --retry 3 --max-time 120 -o "dds/$d.dds" "$TDS/$(doipath "$d").dds"
  dim="$(grep -o -E "Float64 $V\[d_Wavelength[A-Za-z0-9_]*" "dds/$d.dds" | head -1 | sed 's/.*\[//')"
  [ -s "wl/$d.txt" ] || curl -g -sS --fail --retry 3 --max-time 120 -o "wl/$d.txt" "$TDS/$(doipath "$d").ascii?$dim"
done

python3 -I - <<'PY'
import json, re
rows = []
for r in json.load(open("cand1.json")):
    dds = open(f"dds/{r['doi']}.dds").read()
    m = re.search(r"Float64 v_aerosol_absorption_coefficient_amean\[(d_Wavelength\w*) = (\d+)\]\[time = (\d+)\];", dds)
    wl = [float(x) for x in open(f"wl/{r['doi']}.txt").read().strip().splitlines()[-1].split(",")]
    if not m or len(wl) != int(m[2]) or 880.0 not in wl:
        continue
    r.update(dim=m[1], W=int(m[2]), T=int(m[3]), k=wl.index(880.0), stride=max(1, int(m[3]) // 400))
    rows.append(r)
json.dump(rows, open("cand2.json", "w"))
print("with exact 880.0 nm:", len(rows))
PY

python3 -I -c '
import json
for r in json.load(open("cand2.json")): print(r["doi"], r["k"], r["T"] - 1, r["stride"])' |
while read -r d k tmax s; do
  [ -s "probe/$d.dods" ] || curl -sS --fail --retry 3 --max-time 300 -o "probe/$d.dods" \
    "$TDS/$(doipath "$d").dods?$V.$V%5B$k:1:$k%5D%5B0:$s:$tmax%5D"
done

python3 -I - "$WORK/files.tsv.discovered" <<'PY'
import collections, hashlib, json, statistics, struct, sys
def dec(v):
    r = repr(v)
    if "e" in r:
        m, e = r.split("e"); f = len(m.partition(".")[2]) if m.partition(".")[2] != "0" else 0
        return max(0, f - int(e))
    fr = r.partition(".")[2]
    return 0 if fr in ("", "0") else len(fr)
reg = {"AE31": [], "AE33": []}
for o in json.load(open("cand2.json")):
    b = open(f"probe/{o['doi']}.dods", "rb").read(); i = b.find(b"\nData:\n") + 7
    n = struct.unpack_from(">I", b, i)[0]; raw = b[i + 8:i + 8 + 8 * n]
    vals = struct.unpack(f">{n}d", raw)
    fin = [v for v in vals if v == v]; nz = [v for v in fin if v != 0]
    ds = [dec(v) for v in nz]
    if not nz or max(ds) != 6 or ds.count(6) / len(nz) < 0.85 or abs(statistics.median(fin)) > 100:
        continue
    o.update(pfin=len(fin), pn=n, estfin=round(o["T"] * len(fin) / n), sha=hashlib.sha256(raw).hexdigest())
    reg[o["model"]].append(o)
print("6-dp regime: AE31", len(reg["AE31"]), "AE33", len(reg["AE33"]))
dominant = max(reg, key=lambda m: len(reg[m]))
by = collections.defaultdict(list)
for o in reg[dominant]:
    by[o["station"]].append(o)
sel = []
for st, v in sorted(by.items()):
    v.sort(key=lambda o: (-o["estfin"], -int(o["rev"][:10].replace("-", "") or 0), o["doi"]))
    chosen = []
    for o in v:
        if all(o["tce"] <= c["tcs"] or o["tcs"] >= c["tce"] for c in chosen):
            chosen.append(o)
    sel += [o for o in chosen if o["estfin"] >= 1000]
sel.sort(key=lambda o: (o["station"], o["tcs"]))
hdr = ("# doi\turl_path\tstation\ttime_coverage_start\ttime_coverage_end\tmodel\twl_dim\tn_wavelength\t"
       "k880\tn_time\tmatrix\tinstrument_name\trevision_date\tprobe_time_stride\tprobe_finite\tprobe_sha256_be")
lines = [hdr]
for o in sel:
    d = o["doi"]
    lines.append("\t".join([d, f"ebas_doi/{d[0:2]}/{d[2:4]}/{d[5:7]}/{d}.nc", o["station"], o["tcs"], o["tce"],
                            o["model"], o["dim"], str(o["W"]), str(o["k"]), str(o["T"]), o["matrix"], o["iname"],
                            o["rev"], str(o["stride"]), str(o["pfin"]), o["sha"]]))
open(sys.argv[1], "w").write("\n".join(lines) + "\n")
print(f"dominant {dominant}: {len(sel)} files, {len({o['station'] for o in sel})} stations, "
      f"T={sum(o['T'] for o in sel)}, est. finite={sum(o['estfin'] for o in sel)} -> {sys.argv[1]}")
PY
# compare with: diff <(grep -v "^#" "$WORK/files.tsv.discovered") <(grep -v "^#" files.tsv)
