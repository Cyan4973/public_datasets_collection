#!/usr/bin/env bash
# Download the SV-COMP 2021-2026 verification-run result XMLs (BenchExec
# output, CC BY 4.0) that resources.tsv pins: 5,427 bz2 files, 338,688,570
# bytes, from https://sv-comp.sosy-lab.org/<year>/results/results-verified/.
# Also fetches the six yearly index pages (file discovery and published order)
# and the DataCite metadata of the six Zenodo result archives (license
# evidence). Network I/O is curl only; Python only parses what curl fetched.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="sosylab_svcomp_benchexec_run_peak_memory_bytes_u64"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-svcomp/1.0"
BASE="https://sv-comp.sosy-lab.org"
YEARS="2021 2022 2023 2024 2025 2026"
# Zenodo result archive of each year (record ids from the index pages).
declare -A ZENODO=([2021]=4458215 [2022]=5831008 [2023]=7627787 [2024]=10669731 [2025]=15012085 [2026]=18651757)
RESOURCES="$RECIPE_DIR/resources.tsv"

mkdir -p "$DL/index" "$DL/license" "$DL/results" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

small_get() {  # url output [extra curl args...]
  local url="$1" out="$2"
  shift 2
  rm -f "$out.part"
  curl --fail --silent --show-error --location \
    --retry 6 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
    --max-time 300 --user-agent "$UA" "$@" --output "$out.part" "$url" || return 1
  [[ -s "$out.part" ]] || return 1
  mv "$out.part" "$out"
}

need() {  # file fixed-string description
  grep -qF -- "$2" "$1" || { echo "FATAL: $(basename "$1") lacks $3" >&2; exit 1; }
}

# 1. License evidence: DataCite metadata of each yearly Zenodo archive (Zenodo
#    itself rejects this proxy), plus the 2021 web LICENSE.txt.
for y in $YEARS; do
  rec="${ZENODO[$y]}"
  out="$DL/license/datacite_zenodo_${rec}.json"
  small_get "https://api.datacite.org/dois/10.5281/zenodo.$rec" "$out" --max-filesize 2000000
  python3 -I - "$out" "$y" <<'PY'
import json, sys
path, year = sys.argv[1], sys.argv[2]
a = json.load(open(path, encoding="utf-8"))["data"]["attributes"]
title = a["titles"][0]["title"]
rights = [r.get("rightsIdentifier") for r in a.get("rightsList", [])]
desc = " ".join(d.get("description", "") for d in a.get("descriptions", []))
if f"(SV-COMP {year})" not in title or "Results of the" not in title:
    raise SystemExit(f"FATAL: unexpected DataCite title {title!r}")
if "cc-by-4.0" not in rights:
    raise SystemExit(f"FATAL: {year}: rightsList {rights} lacks cc-by-4.0")
if "SPDX-License-Identifier: CC-BY-4.0" not in desc or "results-verified" not in desc:
    raise SystemExit(f"FATAL: {year}: description lacks the SPDX CC-BY-4.0 line or results-verified/")
print(f"license_validation=ok year={year} title={title!r} rights=cc-by-4.0")
PY
done
small_get "$BASE/2021/results/LICENSE.txt" "$DL/license/svcomp2021_LICENSE.txt" --max-filesize 100000
need "$DL/license/svcomp2021_LICENSE.txt" "licensed as CC BY 4.0" "the CC BY 4.0 statement"
echo "license_validation=ok web LICENSE.txt (2021)"

# 2. Index pages -> discovered file list; must equal the pinned resources.tsv
#    (same kept names in the same published order).
disc_args=()
for y in $YEARS; do
  small_get "$BASE/$y/results/results-verified/" "$DL/index/$y.html" --max-filesize 20000000
  need "$DL/index/$y.html" "SV-COMP $y" "the SV-COMP $y title"
  need "$DL/index/$y.html" "zenodo.${ZENODO[$y]}" "the Zenodo archive link"
  disc_args+=("$y=$DL/index/$y.html")
done
python3 -I "$RECIPE_DIR/scripts/discover_svcomp.py" "$DL/discovered.tsv" "${disc_args[@]}"
python3 -I - "$DL/discovered.tsv" "$RESOURCES" <<'PY'
import csv, sys
disc = [(r["year"], r["seq"], r["name"]) for r in csv.DictReader(open(sys.argv[1]), delimiter="\t") if r["status"] == "kept"]
pin = [(r["year"], r["seq"], r["name"]) for r in csv.DictReader(open(sys.argv[2]), delimiter="\t")]
if disc != pin:
    a, b = set(disc), set(pin)
    raise SystemExit(f"FATAL: live index differs from resources.tsv: only_live={sorted(a-b)[:5]} only_pinned={sorted(b-a)[:5]} (live={len(disc)} pinned={len(pin)})")
print(f"index_vs_pin=ok kept_files={len(pin)}")
PY

# 3. Result files: small (median ~24 KB, max a few MB). Fetch missing or
#    wrong-size files with curl --parallel in passes until every size matches
#    the pin; .part files are only promoted when their size is exact.
expected_total=$(awk -F'\t' 'NR>1{s+=$4} END{print s}' "$RESOURCES")
for pass in 1 2 3 4 5 6 7 8; do
  cfg="$DL/curl_pass.cfg"
  : > "$cfg"
  missing=0
  while IFS=$'\t' read -r year seq name size lm sha; do
    [[ "$year" == "year" ]] && continue
    mkdir -p "$DL/results/$year"
    f="$DL/results/$year/$name"
    if [[ -f "$f" && "$(stat -c %s "$f")" == "$size" ]]; then continue; fi
    rm -f "$f" "$f.part"
    printf 'url = "%s"\noutput = "%s"\n' "$BASE/$year/results/results-verified/$name" "$f.part" >> "$cfg"
    missing=$((missing + 1))
  done < "$RESOURCES"
  echo "[$(date -Is)] pass=$pass files_to_fetch=$missing"
  (( missing == 0 )) && break
  curl --parallel --parallel-max 8 --fail --silent --show-error --location \
    --retry 5 --retry-delay 5 --retry-all-errors --connect-timeout 30 \
    --speed-limit 1024 --speed-time 120 --user-agent "$UA" --config "$cfg" \
    || echo "curl pass $pass exited $?; re-checking sizes"
  while IFS=$'\t' read -r year seq name size lm sha; do
    [[ "$year" == "year" ]] && continue
    f="$DL/results/$year/$name"
    if [[ -f "$f.part" ]]; then
      if [[ "$(stat -c %s "$f.part")" == "$size" ]]; then mv "$f.part" "$f"; else rm -f "$f.part"; fi
    fi
  done < "$RESOURCES"
  sleep 5
done
rm -f "$DL/curl_pass.cfg"

# 4. Sizes, sha256 (against the pin when present; recorded for pinning
#    otherwise) and semantic validation of every result XML.
python3 -I - "$RESOURCES" "$DL/results" "$DL/sha256.tsv" <<'PY'
import bz2, csv, hashlib, os, re, sys
res, root, out = sys.argv[1], sys.argv[2], sys.argv[3]
name_re = re.compile(r"^(.+?)\.(\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2})\.results\.([^.]+)\.(.+?)\.xml\.bz2(?:\.(?:fixed|merged)\.xml\.bz2)?$")
rows = list(csv.DictReader(open(res), delimiter="\t"))
bad = []
total = 0
runs_total = 0
mem_total = 0
with open(out, "w") as fh:
    fh.write("year\tname\tsize_bytes\tsha256\n")
    for r in rows:
        p = os.path.join(root, r["year"], r["name"])
        if not os.path.isfile(p) or os.path.getsize(p) != int(r["size_bytes"]):
            bad.append(("size", r["name"]))
            continue
        blob = open(p, "rb").read()
        total += len(blob)
        h = hashlib.sha256(blob).hexdigest()
        fh.write(f"{r['year']}\t{r['name']}\t{len(blob)}\t{h}\n")
        if r["sha256"] not in ("", "-") and r["sha256"] != h:
            bad.append(("sha256", r["name"]))
            continue
        try:
            xml = bz2.decompress(blob)
        except Exception as e:
            bad.append(("bz2", r["name"]))
            continue
        tool, ts, rundef, taskset = name_re.match(r["name"]).groups()
        head = xml[:20000].decode("utf-8", "replace")
        m = re.search(r"<result\b[^>]*>", head)
        if not m:
            bad.append(("no_result_root", r["name"]))
            continue
        tag = m.group(0)
        nm = re.search(r'\bname="([^"]*)"', tag)
        if not nm or nm.group(1) != f"{rundef}.{taskset}":
            bad.append(("name_attr", r["name"]))
            continue
        if not re.search(r'\bmemlimit="\d+B"', tag):
            bad.append(("no_memlimit", r["name"]))
            continue
        nruns = len(re.findall(rb"<run\b", xml))
        nmem = len(re.findall(rb'title="memory"', xml))
        if nruns == 0 or not xml.rstrip().endswith(b"</result>"):
            bad.append(("no_runs_or_truncated", r["name"]))
            continue
        runs_total += nruns
        mem_total += nmem
if bad:
    for b in bad[:20]:
        print("invalid", *b)
    raise SystemExit(f"FATAL: {len(bad)} invalid result files")
print(f"results_validation=ok files={len(rows)} bytes={total} runs={runs_total} memory_columns={mem_total}")
PY
pinned=$(awk -F'\t' 'NR>1 && $6!="" && $6!="-"' "$RESOURCES" | wc -l)
echo "sha256_pins_present=$pinned (sha256.tsv written for pinning)"
echo "expected_result_bytes=$expected_total"
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DL" | cut -f1)"
