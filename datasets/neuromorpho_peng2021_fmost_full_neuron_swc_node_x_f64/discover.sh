#!/usr/bin/env bash
# Documents how sources.tsv was resolved (2026-12-22). Not part of the
# download/build/verify contract; re-running it regenerates a candidate
# sources table under $DATA_DIR/discovery/<id>/ for comparison only.
#
# 1. Page the NeuroMorpho.Org API for every reconstruction citing
#    Peng et al. 2021 (bioRxiv DOI 10.1101/675280): size=500, pages 0..3,
#    checking the collected name count equals page.totalElements (1708).
# 2. Keep records with physical_Integrity == "Dendrites & Axon Complete"
#    (1707; the single "Dendrites Complete" record, neuron_id 165238
#    17302_00015-semi_r, has no axon and is excluded for homogeneity).
# 3. HEAD each Source-Version URL
#    https://neuromorpho.org/dableFiles/peng/Source-Version/<neuron_name>.swc
#    and record Content-Length, ETag, Last-Modified.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="neuromorpho_peng2021_fmost_full_neuron_swc_node_x_f64"
OUT="$REPO_ROOT/$DATA_DIR/discovery/$DATASET_ID"
mkdir -p "$OUT"
API="https://neuromorpho.org/api/neuron/select?q=reference_doi:10.1101%2F675280&size=500"

for page in 0 1 2 3; do
  curl -fsSL --retry 10 --retry-delay 5 --retry-all-errors --max-time 120 \
    -o "$OUT/api_page$page.json" "$API&page=$page"
  sleep 1
done

python3 -I - "$OUT" <<'PY'
import json, sys, urllib.parse
out = sys.argv[1]
recs = []
total = None
for p in range(4):
    d = json.load(open(f"{out}/api_page{p}.json"))
    total = d["page"]["totalElements"]
    recs += d["_embedded"]["neuronResources"]
names = {r["neuron_name"] for r in recs}
assert len(names) == len(recs) == total, (len(names), len(recs), total)
recs.sort(key=lambda r: r["neuron_id"])
with open(f"{out}/api_names.tsv", "w") as fh:
    for r in recs:
        if r["physical_Integrity"] != "Dendrites & Axon Complete":
            print("exclude", r["neuron_id"], r["neuron_name"], r["physical_Integrity"])
            continue
        q = urllib.parse.quote(r["neuron_name"], safe="")
        fh.write(f"{r['neuron_id']}\t{r['neuron_name']}\thttps://neuromorpho.org/dableFiles/peng/Source-Version/{q}.swc\n")
print("api total", total, "kept", sum(1 for _ in open(f"{out}/api_names.tsv")))
PY

printf 'neuron_id\tneuron_name\tsize_bytes\tetag\tlast_modified\turl\n' > "$OUT/sources.discovered.tsv"
while IFS=$'\t' read -r nid name url; do
  hdr="$(curl -sSIL --retry 6 --retry-delay 4 --retry-all-errors --max-time 60 "$url" | tr -d '\r')"
  len="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
  etag="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}')"
  lm="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}')"
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$nid" "$name" "$len" "$etag" "$lm" "$url" >> "$OUT/sources.discovered.tsv"
done < "$OUT/api_names.tsv"
echo "wrote $OUT/sources.discovered.tsv"
