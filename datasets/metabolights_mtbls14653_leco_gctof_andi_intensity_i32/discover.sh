#!/usr/bin/env bash
# Documentation / re-pinning aid (not part of the acceptance path).
# Re-derives runs.tsv: fetches the study sample sheet, GC-MS assay table and
# HASHES/data_sha256.json, keeps the 'experimental sample' GC-MS runs, takes 12
# evenly spaced runs per acquisition batch (index floor((k+0.5)*n/12) in
# run-name order), then reads a 64 KiB header range of each selected .cdf for
# the file size (Content-Range), numrecs and scan count.
# Usage: bash discover.sh [WORKDIR]   (default /tmp/autocollect/<id>/discover)
# Then diff WORKDIR/runs.tsv against the recipe's runs.tsv.
set -euo pipefail
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ID="metabolights_mtbls14653_leco_gctof_andi_intensity_i32"
STUDY="https://ftp.ebi.ac.uk/pub/databases/metabolights/studies/public/MTBLS14653"
WORK="${1:-/tmp/autocollect/${ID}/discover}"
UA="openzl-public-datasets-collection/1.0"
mkdir -p "${WORK}/hdr"
get() { curl -fsSL --retry 10 --retry-all-errors --retry-delay 3 --max-time 120 -A "${UA}" "$@"; }

get -o "${WORK}/s.txt" "${STUDY}/s_MTBLS14653.txt"
get -o "${WORK}/a.txt" "${STUDY}/a_MTBLS14653_GC-MS___metabolite_profiling.txt"
get -o "${WORK}/data_sha256.json" "${STUDY}/HASHES/data_sha256.json"

python3 -I - "${WORK}" <<'PY' > "${WORK}/selection.tsv"
import collections, csv, json, os, sys
w = sys.argv[1]
rd = lambda p: list(csv.reader(open(os.path.join(w, p), encoding="utf-8", newline=""), delimiter="\t"))
s, a = rd("s.txt"), rd("a.txt")
sh, ah = s[0], a[0]
ix = {k: sh.index(k) for k in ("Sample Name", "Characteristics[Sample type]", "Source Name",
                                "Characteristics[Organism part]", "Factor Value[Day sampled]",
                                "Factor Value[Treatment]")}
srow = {r[ix["Sample Name"]]: r for r in s[1:] if len(r) > max(ix.values())}
gc = sorted(r[ah.index("Sample Name")] for r in a[1:] if r)
sha = json.load(open(os.path.join(w, "data_sha256.json")))
by = collections.defaultdict(list)
for n in gc:
    if srow[n][ix["Characteristics[Sample type]"]] == "experimental sample":
        by[n[:11]].append(n)
for b in sorted(by):
    lst = by[b]
    for k in range(12):
        n = lst[int((k + 0.5) * len(lst) / 12)]
        r = srow[n]
        print("\t".join([n, b, sha[f"FILES/DERIVED_FILES/{n}.cdf"], r[ix["Source Name"]],
                         r[ix["Characteristics[Organism part]"]], r[ix["Factor Value[Day sampled]"]],
                         r[ix["Factor Value[Treatment]"]]]))
PY

out="${WORK}/runs.tsv"
printf 'run\tbatch\tsize_bytes\tsha256\tnumrecs\tscans\tsource_name\torganism_part\tday_sampled\ttreatment\n' > "${out}"
while IFS=$'\t' read -r run batch sha src part day trt; do
  get -r 0-65535 -D "${WORK}/hdr/${run}.h" -o "${WORK}/hdr/${run}.bin" "${STUDY}/FILES/DERIVED_FILES/${run}.cdf"
  size="$(grep -i '^content-range:' "${WORK}/hdr/${run}.h" | tail -1 | sed 's#.*/##' | tr -d '\r')"
  nr_sc="$(python3 -I - "${RECIPE_DIR}/scripts" "${WORK}/hdr/${run}.bin" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import andi_cdf
h = andi_cdf.parse_header(open(sys.argv[2], "rb").read())
print("%d\t%d" % (h["numrecs"], dict(h["dims"])["scan_number"]))
PY
)"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "${run}" "${batch}" "${size}" "${sha}" "${nr_sc}" "${src}" "${part}" "${day}" "${trt}" >> "${out}"
done < "${WORK}/selection.tsv"
echo "runs: $(($(wc -l < "${out}") - 1)); bytes: $(awk -F'\t' 'NR>1{s+=$3} END{print s}' "${out}"); primary bytes: $(awk -F'\t' 'NR>1{s+=4*$5} END{print s}' "${out}")"
