#!/usr/bin/env bash
# Download a fixed 32 MiB byte-range prefix of each of the 25 pinned HepMC2
# event files of ATLAS Open Data DSIDs 346639 / 346640 (POWHEG+Pythia8+EvtGen
# WH->qqbb, release 2025r-evgen-13tev, umbrella record 160000, CC0-1.0).
# Range requests are resumed manually (append from the current offset); every
# response must be HTTP 206 with a Content-Range whose total equals the pinned
# full object size. Each prefix is then decoded (gzip stream + HepMC2 event
# integrity) before it is accepted.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cern_opendata_atlas_evgen_powheg_pythia8_wh_hepmc_status_u8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RECORD_URL="https://opendata.cern.ch/api/records/160000"
MAGIC_API="https://atlasopenmagic-api.app.cern.ch"
RELEASE="2025r-evgen-13tev"
BASE_URL="https://opendata.cern.ch/eos/opendata/atlas/rucio/mc16_13TeV"
PREFIX_BYTES=33554432   # 32 MiB of gzip stream per file (~480 complete events)
MIN_EVENTS=200
UA="openzl-public-datasets-atlas-hepmc/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID prefix_bytes=$PREFIX_BYTES"

small_get() {  # url out
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --max-time 300 --max-filesize 20000000 --user-agent "$UA" \
    --header "Accept: application/json" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1) License / identity metadata (always refreshed; small JSON).
small_get "$RECORD_URL" "$DOWNLOAD_DIR/record_160000.json"
small_get "$MAGIC_API/releases/lean" "$DOWNLOAD_DIR/atlasopenmagic_releases.json"
for dsid in 346639 346640; do
  small_get "$MAGIC_API/metadata/$RELEASE/$dsid" "$DOWNLOAD_DIR/atlasopenmagic_$dsid.json"
done
python3 -I - "$DOWNLOAD_DIR" "$RECIPE_DIR/selection.tsv" <<'PY'
import json, os, sys
d, sel = sys.argv[1], sys.argv[2]
rec = json.load(open(os.path.join(d, "record_160000.json"), encoding="utf-8"))
md = rec.get("metadata") or {}
if str(md.get("recid")) != "160000":
    raise SystemExit(f"unexpected record id {md.get('recid')!r}")
if (md.get("license") or {}).get("attribution") != "CC0-1.0":
    raise SystemExit(f"record 160000 license changed: {md.get('license')!r}")
if "HEPMC" not in md.get("title", "") or "ATLAS" not in md.get("title", ""):
    raise SystemExit(f"record 160000 title changed: {md.get('title')!r}")
usage = json.dumps(md.get("usage") or {})
if "CC0" not in usage:
    raise SystemExit("record 160000 usage text no longer states CC0")
rels = json.load(open(os.path.join(d, "atlasopenmagic_releases.json"), encoding="utf-8"))
desc = {r.get("name"): r.get("description", "") for r in rels}
if "record/160000" not in desc.get("2025r-evgen-13tev", ""):
    raise SystemExit(f"release 2025r-evgen-13tev no longer points to record 160000: {desc.get('2025r-evgen-13tev')!r}")
pinned = {}
for line in open(sel, encoding="utf-8"):
    if line.strip() and not line.startswith("#"):
        dsid, name, _size, _etag = line.rstrip("\n").split("\t")
        pinned.setdefault(dsid, set()).add(name)
for dsid in ("346639", "346640"):
    m = json.load(open(os.path.join(d, f"atlasopenmagic_{dsid}.json"), encoding="utf-8"))
    checks = {
        "dataset_number": (str(m.get("dataset_number")), dsid),
        "generator": (m.get("generator"), "Powheg(v.2_r3376)+Pythia8(v.240p3)+EvtGen(v.1.6.0)"),
        "GenTune": (m.get("GenTune"), "AZNLO"),
        "PDF": (m.get("PDF"), "NNPDF30NLO"),
        "hepmc_version": (m.get("hepmc_version"), 2),
        "e_tag": (m.get("e_tag"), "e7745"),
        "release": ((m.get("release") or {}).get("name"), "2025r-evgen-13tev"),
    }
    for key, (got, want) in checks.items():
        if got != want:
            raise SystemExit(f"DSID {dsid}: metadata {key} = {got!r}, expected {want!r}")
    names = {u.rsplit("/", 1)[1] for u in m.get("file_list", [])}
    if names != pinned.get(dsid):
        raise SystemExit(f"DSID {dsid}: file_list changed: {sorted(names ^ pinned.get(dsid, set()))}")
print("metadata_validation=ok record=160000 license=CC0-1.0 release=2025r-evgen-13tev dsids=346639,346640 pinned_files="
      + str(sum(len(v) for v in pinned.values())))
PY

validate_prefix() {  # path
  local p="$1" sz
  sz=$(stat -c %s "$p")
  if [ "$sz" -ne "$PREFIX_BYTES" ]; then
    echo "prefix size $sz != $PREFIX_BYTES for $p" >&2
    return 1
  fi
  python3 -I "$RECIPE_DIR/scripts/hepmc_status.py" validate "$p" --min-events "$MIN_EVENTS"
}

fetch_prefix() {  # name full_size out
  local name="$1" full="$2" out="$3" part="$3.part" chunk="$3.chunk" hdr="$3.hdr"
  local end=$((PREFIX_BYTES - 1)) attempt=0 have rc cr
  if [ -f "$part" ] && [ "$(stat -c %s "$part")" -gt "$PREFIX_BYTES" ]; then rm -f "$part"; fi
  touch "$part"
  while :; do
    have=$(stat -c %s "$part")
    [ "$have" -eq "$PREFIX_BYTES" ] && return 0
    rm -f "$chunk" "$hdr"
    rc=0
    curl --fail --silent --show-error --location \
      --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 \
      --max-filesize $((PREFIX_BYTES - have)) \
      --user-agent "$UA" --range "$have-$end" \
      --dump-header "$hdr" --output "$chunk" "$BASE_URL/$name" || rc=$?
    if [ "$rc" -eq 63 ]; then
      echo "FATAL: $name: server response larger than the requested range (range ignored?)" >&2
      exit 1
    fi
    cr=$(tr -d '\r' < "$hdr" 2>/dev/null | grep -i '^content-range:' | tail -n 1 | awk '{print $2, $3}' || true)
    if [ "$cr" = "bytes $have-$end/$full" ] && [ -f "$chunk" ]; then
      cat "$chunk" >> "$part"
    elif [ -n "$cr" ] || [ "$rc" -eq 0 ]; then
      echo "FATAL: $name: unexpected Content-Range '$cr' (want 'bytes $have-$end/$full'); object changed or range ignored" >&2
      rm -f "$chunk" "$hdr"
      exit 1
    fi
    rm -f "$chunk" "$hdr"
    [ "$(stat -c %s "$part")" -eq "$PREFIX_BYTES" ] && return 0
    attempt=$((attempt + 1))
    if [ "$attempt" -ge 8 ]; then
      echo "FATAL: $name: range download failed repeatedly (curl rc=$rc)" >&2
      exit 1
    fi
    echo "curl interrupted for $name (rc=$rc, have=$(stat -c %s "$part")); resuming in 15 s"
    sleep 15
  done
}

total=0
nfiles=0
while IFS=$'\t' read -r dsid name full etag; do
  case "$dsid" in ''|'#'*) continue ;; esac
  out="$DOWNLOAD_DIR/$name.prefix.gz"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if validate_prefix "$out"; then
      echo "cache_hit $name"
      total=$((total + PREFIX_BYTES)); nfiles=$((nfiles + 1))
      continue
    fi
    echo "cached prefix invalid; re-downloading $name"
    rm -f "$out"
  fi
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$out" "$out.part"
  echo "[$(date -Is)] fetching $name bytes 0-$((PREFIX_BYTES - 1)) of $full (DSID $dsid)"
  fetch_prefix "$name" "$full" "$out"
  if ! validate_prefix "$out.part"; then
    echo "FATAL: validation failed for $name; removing partial payload" >&2
    rm -f "$out.part"
    exit 1
  fi
  mv "$out.part" "$out"
  total=$((total + PREFIX_BYTES)); nfiles=$((nfiles + 1))
done < "$RECIPE_DIR/selection.tsv"

if [ "$nfiles" -ne 25 ]; then
  echo "FATAL: expected 25 pinned files, got $nfiles" >&2
  exit 1
fi
echo "downloaded_prefix_bytes_total=$total files=$nfiles"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
