#!/usr/bin/env bash
# Download a fixed 8 MiB byte-range prefix of each of 100 pinned HepMC2 event
# files of ATLAS Open Data DSID 800028 (Pythia8 A3 inelastic minimum bias +
# EvtGen, release 2025r-evgen-13tev, umbrella record 160000, CC0-1.0).
# The 100 files are every 5th name of the 500-file DSID file list in sorted
# order (parts 000001 .. 000500). Range requests are resumed manually (append
# from the current offset) with stall detection; every response must be HTTP
# 206 with Content-Range total == pinned full object size and ETag == pinned
# ETag. Each prefix is then decoded (gzip stream + HepMC2 event integrity)
# before it is accepted; pinned prefix sha256 values are enforced.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="cern_opendata_atlas_evgen_pythia8_minbias_hepmc_vertex_x_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RECORD_URL="https://opendata.cern.ch/api/records/160000"
MAGIC_API="https://atlasopenmagic-api.app.cern.ch"
RELEASE="2025r-evgen-13tev"
DSID="800028"
BASE_URL="https://opendata.cern.ch/eos/opendata/atlas/rucio/mc16_13TeV"
PREFIX_BYTES=8388608   # 8 MiB of gzip stream per file (~450-500 complete events)
N_FILES=100
MIN_EVENTS=300
UA="openzl-public-datasets-atlas-hepmc/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID prefix_bytes=$PREFIX_BYTES files=$N_FILES"

small_get() {  # url out
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --max-time 300 --max-filesize 20000000 --user-agent "$UA" \
    --header "Accept: application/json" --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# 1) License / identity metadata (always refreshed; small JSON).
small_get "$RECORD_URL" "$DOWNLOAD_DIR/record_160000.json"
small_get "$MAGIC_API/releases/lean" "$DOWNLOAD_DIR/atlasopenmagic_releases.json"
small_get "$MAGIC_API/metadata/$RELEASE/$DSID" "$DOWNLOAD_DIR/atlasopenmagic_$DSID.json"
python3 -I - "$DOWNLOAD_DIR" "$RECIPE_DIR/selection.tsv" "$DSID" "$N_FILES" <<'PY'
import json, os, sys
d, sel, dsid, n_files = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4])
rec = json.load(open(os.path.join(d, "record_160000.json"), encoding="utf-8"))
md = rec.get("metadata") or {}
if str(md.get("recid")) != "160000":
    raise SystemExit(f"unexpected record id {md.get('recid')!r}")
if (md.get("license") or {}).get("attribution") != "CC0-1.0":
    raise SystemExit(f"record 160000 license changed: {md.get('license')!r}")
if "HEPMC" not in md.get("title", "") or "ATLAS" not in md.get("title", ""):
    raise SystemExit(f"record 160000 title changed: {md.get('title')!r}")
usage = json.dumps(md.get("usage") or {})
sentence = "The event generation output provided by the ATLAS experiment in HEPMC format is released under a CC0 license"
if sentence not in usage:
    raise SystemExit("record 160000 usage text no longer carries the CC0 sentence")
rels = json.load(open(os.path.join(d, "atlasopenmagic_releases.json"), encoding="utf-8"))
desc = {r.get("name"): r.get("description", "") for r in rels}
if "record/160000" not in desc.get("2025r-evgen-13tev", ""):
    raise SystemExit(f"release 2025r-evgen-13tev no longer points to record 160000: {desc.get('2025r-evgen-13tev')!r}")
m = json.load(open(os.path.join(d, f"atlasopenmagic_{dsid}.json"), encoding="utf-8"))
checks = {
    "dataset_number": (str(m.get("dataset_number")), dsid),
    "physics_short": (m.get("physics_short"), "Py8EG_A3NNPDF23LO_minbias_inelastic_low"),
    "generator": (m.get("generator"), "Pythia8(v.243p4)+EvtGen(v.1.7.0)"),
    "GenTune": (m.get("GenTune"), "A3"),
    "PDF": (m.get("PDF"), "NNPDF23LO"),
    "hepmc_version": (m.get("hepmc_version"), 2),
    "e_tag": (m.get("e_tag"), "e7793"),
    "release": ((m.get("release") or {}).get("name"), "2025r-evgen-13tev"),
}
for key, (got, want) in checks.items():
    if got != want:
        raise SystemExit(f"DSID {dsid}: metadata {key} = {got!r}, expected {want!r}")
listed = sorted(u.rsplit("/", 1)[1] for u in m.get("file_list", []))
if len(listed) != 500:
    raise SystemExit(f"DSID {dsid}: file_list has {len(listed)} entries, expected 500")
pinned = [l.split("\t")[0] for l in open(sel, encoding="utf-8") if l.strip() and not l.startswith("#")]
expected = [listed[i] for i in range(0, 500, 5)]
if pinned != expected or len(pinned) != n_files:
    raise SystemExit(f"DSID {dsid}: pinned selection is no longer every 5th listed file: "
                     f"{sorted(set(pinned) ^ set(expected))[:10]}")
print(f"metadata_validation=ok record=160000 license=CC0-1.0 release=2025r-evgen-13tev dsid={dsid} "
      f"listed_files={len(listed)} pinned_files={len(pinned)}")
PY

SHA_LOG="$DOWNLOAD_DIR/prefix_sha256.tsv"

validate_prefix() {  # path pinned_sha name
  local p="$1" want="$2" name="$3" sz got
  sz=$(stat -c %s "$p")
  if [ "$sz" -ne "$PREFIX_BYTES" ]; then
    echo "prefix size $sz != $PREFIX_BYTES for $p" >&2
    return 1
  fi
  got=$(sha256sum "$p" | awk '{print $1}')
  if [ "$want" != "-" ] && [ "$got" != "$want" ]; then
    echo "prefix sha256 $got != pinned $want for $name" >&2
    return 1
  fi
  python3 -I "$RECIPE_DIR/scripts/hepmc_vertex_x.py" validate "$p" --min-events "$MIN_EVENTS" || return 1
  printf '%s\t%s\n' "$name" "$got" >> "$SHA_LOG.tmp"
}

fetch_prefix() {  # name full_size etag out
  local name="$1" full="$2" etag="$3" out="$4" part="$4.part" chunk="$4.chunk" hdr="$4.hdr"
  local end=$((PREFIX_BYTES - 1)) attempt=0 have rc cr et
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
    et=$(tr -d '\r"' < "$hdr" 2>/dev/null | grep -i '^etag:' | tail -n 1 | awk '{print $2}' || true)
    if [ -n "$cr" ] && [ -n "$et" ] && [ "$et" != "$etag" ]; then
      echo "FATAL: $name: ETag '$et' != pinned '$etag'; upstream object changed" >&2
      rm -f "$chunk" "$hdr"
      exit 1
    fi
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

: > "$SHA_LOG.tmp"
total=0
nfiles=0
while IFS=$'\t' read -r name full etag sha; do
  case "$name" in ''|'#'*) continue ;; esac
  out="$DOWNLOAD_DIR/$name.prefix.gz"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
    if validate_prefix "$out" "$sha" "$name"; then
      echo "cache_hit $name"
      total=$((total + PREFIX_BYTES)); nfiles=$((nfiles + 1))
      continue
    fi
    echo "cached prefix invalid; re-downloading $name"
    rm -f "$out"
  fi
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$out" "$out.part"
  echo "[$(date -Is)] fetching $name bytes 0-$((PREFIX_BYTES - 1)) of $full"
  fetch_prefix "$name" "$full" "$etag" "$out"
  if ! validate_prefix "$out.part" "$sha" "$name"; then
    echo "FATAL: validation failed for $name; removing partial payload" >&2
    rm -f "$out.part"
    exit 1
  fi
  mv "$out.part" "$out"
  total=$((total + PREFIX_BYTES)); nfiles=$((nfiles + 1))
done < "$RECIPE_DIR/selection.tsv"

if [ "$nfiles" -ne "$N_FILES" ]; then
  echo "FATAL: expected $N_FILES pinned files, got $nfiles" >&2
  exit 1
fi
mv "$SHA_LOG.tmp" "$SHA_LOG"
echo "downloaded_prefix_bytes_total=$total files=$nfiles prefix_sha256_list=$SHA_LOG"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
