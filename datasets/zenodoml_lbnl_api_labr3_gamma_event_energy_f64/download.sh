#!/usr/bin/env bash
# Fetch, from the pinned Hugging Face mirror of Zenodo 10.5281/zenodo.16755967,
# only the Parquet footers of the 13 RUN-2024-08-21-000NN-00001-pandas.parquet
# files and their `energy`, `energy_orig` and `LaBr[y/n]` column chunks listed
# in chunks.tsv (HTTP range requests, ~233.7 MB in total), plus the DataCite
# license record, the mirror README and the mirror file tree at the pinned
# revision. Every payload is validated semantically.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATASET_ID="zenodoml_lbnl_api_labr3_gamma_event_energy_f64"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

HF_REPO_ID="Zenodo-ML/In-Situ-3D-Elemental-Imager-Planetary-Missions-Active-Neutron-Interrogation"
HF_REPO="https://huggingface.co/datasets/$HF_REPO_ID"
HF_REV="5e6c9adef4e3fa791275ff2e13053480b1dc9212"
TREE_URL="https://huggingface.co/api/datasets/$HF_REPO_ID/tree/$HF_REV"
README_SHA256="7cfbf8a9aca630fdc47b7d83f3bcf615ae98011ae291f99c1e60ba3609a2ac6a"
README_BYTES=3142
DATACITE_URL="https://api.datacite.org/dois/10.5281/zenodo.16755967"
UA="openzl-public-datasets-lbnl-api/1.0"
FILES="$RECIPE_DIR/files.tsv"
PLAN="$RECIPE_DIR/chunks.tsv"
PY=(python3 -I -B "$RECIPE_DIR/scripts/lbnl.py")

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

small_get() {  # url output max_bytes
  rm -f "$2.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --connect-timeout 30 --max-time 180 --max-filesize "$3" \
    --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# Range fetch [offset, offset+length) of $url into $out, resuming a partial
# .part by requesting only the missing tail. Each attempt must answer HTTP 206
# (after the 302 to the CDN); --max-filesize stops a server that ignores the
# Range header from streaming a whole file. Stall-based limits, no --max-time.
fetch_range() {  # url offset length out
  local url="$1" off="$2" len="$3" out="$4"
  if [[ -f "$out" && "$(stat -c %s "$out")" == "$len" ]]; then
    return 0
  fi
  rm -f "$out"
  local attempt=0 have seg code
  seg="$out.seg"
  while :; do
    have=0
    [[ -f "$out.part" ]] && have="$(stat -c %s "$out.part")"
    if (( have > len )); then rm -f "$out.part"; have=0; fi
    (( have == len )) && break
    attempt=$((attempt + 1))
    if (( attempt > 10 )); then
      echo "FATAL: giving up on $(basename "$out") at $have/$len bytes" >&2
      exit 1
    fi
    local a=$((off + have)) b=$((off + len - 1))
    rm -f "$seg"
    local rc=0
    code="$(curl --fail --location --silent --show-error \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 --connect-timeout 30 \
      --max-filesize $((len - have + 4096)) \
      --range "$a-$b" --user-agent "$UA" \
      --write-out '%{http_code}' --output "$seg" "$url" < /dev/null)" || rc=$?
    # A 206 body (complete, or cut short by a stall) is exactly the bytes from
    # offset $a onward, so it can be appended; anything else is discarded.
    if [[ "$code" == "206" && -f "$seg" ]]; then
      cat "$seg" >> "$out.part"
    else
      echo "HTTP ${code:-none} (curl exit $rc) for $(basename "$out") range $a-$b; discarding segment"
    fi
    (( rc == 0 )) || echo "curl exit=$rc for $(basename "$out") at $(stat -c %s "$out.part" 2>/dev/null || echo 0)/$len bytes; resuming"
    rm -f "$seg"
  done
  mv "$out.part" "$out"
}

# 1. License evidence: DataCite record of the original Zenodo deposit.
datacite="$DOWNLOAD_DIR/datacite_10.5281_zenodo.16755967.json"
small_get "$DATACITE_URL" "$datacite" 2000000
python3 -I - "$datacite" <<'PY'
import json, sys
a = json.load(open(sys.argv[1]))["data"]["attributes"]
assert a["doi"].lower() == "10.5281/zenodo.16755967", a["doi"]
rights = [r.get("rightsIdentifier", "").lower() for r in a.get("rightsList", [])]
assert "cc-by-4.0" in rights, f"license not CC-BY-4.0: {a.get('rightsList')}"
title = a["titles"][0]["title"]
assert "3D elemental imager" in title and "active neutron interrogation" in title, title
creators = [c["name"] for c in a["creators"]]
assert any("Ayllon Unzueta" in c for c in creators) and any("Persaud" in c for c in creators), creators
print(f"datacite_ok doi={a['doi']} rights={rights} creators={creators} title={title!r}")
PY

# 2. Mirror README at the pinned revision (hash-pinned): license cc-by-4.0,
#    DOI and authors of the original Zenodo deposit.
readme="$DOWNLOAD_DIR/README.hf.md"
small_get "$HF_REPO/resolve/$HF_REV/README.md" "$readme" 100000
[[ "$(stat -c %s "$readme")" == "$README_BYTES" ]] || { echo "FATAL: README size mismatch" >&2; exit 1; }
printf '%s  %s\n' "$README_SHA256" "$readme" | sha256sum --check --status \
  || { echo "FATAL: README sha256 mismatch" >&2; exit 1; }
grep -q '^license: cc-by-4.0' "$readme" || { echo "FATAL: README lacks license: cc-by-4.0" >&2; exit 1; }
grep -q 'Original License:\*\* cc-by-4.0' "$readme" || { echo "FATAL: README lacks original cc-by-4.0" >&2; exit 1; }
grep -q '10.5281/zenodo.16755967' "$readme" || { echo "FATAL: README lacks the Zenodo DOI" >&2; exit 1; }
echo "readme_ok sha256=$README_SHA256"

# 3. Mirror file tree at the pinned revision: exactly the 13 pinned run files,
#    with the pinned sizes and LFS sha256 oids.
tree="$DOWNLOAD_DIR/hf_tree_$HF_REV.json"
small_get "$TREE_URL" "$tree" 1000000
python3 -I - "$tree" "$FILES" <<'PY'
import json, sys
tree = {e["path"]: e for e in json.load(open(sys.argv[1]))}
rows = [l.rstrip("\n").split("\t") for l in open(sys.argv[2])][1:]
pinned = {r[1]: (int(r[2]), r[3]) for r in rows if r and r[0]}
parquets = {p for p in tree if p.endswith(".parquet")}
assert parquets == set(pinned), f"mirror parquet set differs: {sorted(parquets ^ set(pinned))}"
for f, (size, oid) in pinned.items():
    e = tree[f]
    assert e["size"] == size and (e.get("lfs") or {}).get("oid") == oid, f"{f}: tree {e} != pinned {size} {oid}"
print(f"tree_ok files={len(pinned)} bytes={sum(s for s, _ in pinned.values())}")
PY

# 4. Per run: the footer (FileMetaData + length + PAR1, sha256-pinned and
#    compared with chunks.tsv), then the run's column chunks, each fully
#    decoded (page walk, codec sizes, value count, no nulls, energy envelope,
#    integer energy_orig, LaBr always True).
n=0
while IFS=$'\t' read -r run file size lfs fbytes fsha nrows nrg codec; do
  [[ "$run" == "run" || -z "$run" ]] && continue
  url="$HF_REPO/resolve/$HF_REV/$file"
  footer="$DOWNLOAD_DIR/r$run.footer.bin"
  fetch_range "$url" $((size - fbytes)) "$fbytes" "$footer"
  if ! printf '%s  %s\n' "$fsha" "$footer" | sha256sum --check --status; then
    echo "FATAL: footer sha256 mismatch for run $run; removing" >&2
    rm -f "$footer"
    exit 1
  fi
  "${PY[@]}" check-footer --run "$run" --footer "$footer" --files "$FILES" --plan "$PLAN" < /dev/null
  while IFS=$'\t' read -r prun rg col off len unc nval pcodec name; do
    [[ "$prun" == "$run" ]] || continue
    out="$DOWNLOAD_DIR/$name"
    fetch_range "$url" "$off" "$len" "$out"
    if ! "${PY[@]}" check-chunk --file "$out" --plan "$PLAN" < /dev/null; then
      echo "FATAL: $name failed semantic validation; removing" >&2
      rm -f "$out"
      exit 1
    fi
    n=$((n + 1))
  done < "$PLAN"
done < "$FILES"

echo "[$(date -Is)] download done dataset=$DATASET_ID chunks=$n bytes=$(du -sb "$DOWNLOAD_DIR" | cut -f1)"
