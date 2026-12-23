#!/usr/bin/env bash
# Download, for each of the 40 pinned raw VISTA/VIRCAM UltraVISTA Ks exposures (sources.tsv),
# only the byte prefix [0, extent) of the archived .fits.fz: the primary HDU plus the complete
# DET1.CHIP1 tile-compressed extension (~7 MB of the ~110 MB file), via HTTP Range from the ESO
# Science Archive Facility, plus the ESO data access policy page (CC BY 4.0 evidence).
# Downloads are sequential (ESO asks for at most five concurrent downloads).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="eso_vista_vircam_ultravista_ks_raw_ndit_sum_counts_i32"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
RAW_DIR="$DOWNLOAD_DIR/raw"
EVIDENCE_DIR="$DOWNLOAD_DIR/evidence"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
PLAN="$DOWNLOAD_DIR/download_plan.tsv"
POLICY_URL="https://archive.eso.org/cms/eso-data-access-policy.html"
UA="openzl-public-datasets-vircam-ultravista/1.0"
EXPECTED_PINS="40"
CHECK="$RECIPE_DIR/scripts/vircam_fits.py"

mkdir -p "$RAW_DIR" "$EVIDENCE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT"

# --- license evidence (small; transport failure warns, changed content is fatal) ---
pol="$EVIDENCE_DIR/eso_data_access_policy.html"
if curl -fsS -L --retry 5 --retry-delay 5 --retry-all-errors --max-time 120 \
     --max-filesize 5000000 --user-agent "$UA" -o "$pol.part" "$POLICY_URL"; then
  mv "$pol.part" "$pol"
else
  rm -f "$pol.part"
  echo "WARN: could not fetch the ESO data access policy page (transport); keeping any earlier copy"
fi
if [ -s "$pol" ]; then
  python3 -I -B - "$pol" <<'PY'
import re, sys
text = open(sys.argv[1], encoding="utf-8", errors="replace").read()
flat = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text))
need = (
    "are distributed according to the terms of the Creative Commons Attribution 4.0 International license",
    "may be distributed by third parties",
    "Credit to the ESO provenance of the data must be acknowledged",
)
missing = [n for n in need if n not in flat]
if missing:
    raise SystemExit(f"FATAL: ESO data access policy page no longer carries: {missing}")
print("license_check=ok (ESO archive data distributed under CC BY 4.0, third-party redistribution with credit)")
PY
fi

# --- pins ---
python3 -I -B - "$SOURCES" <<'PY' > "$DOWNLOAD_DIR/.pins"
import datetime, sys
lines = [l for l in open(sys.argv[1], encoding="utf-8").read().splitlines() if l and not l.startswith("#")]
head = lines[0].split("\t")
now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
for line in lines[1:]:
    r = dict(zip(head, line.split("\t")))
    if not r["release_date"] or r["release_date"][:19] > now:
        raise SystemExit(f"FATAL: {r['dp_id']} still proprietary (release_date {r['release_date']})")
    print(r["dp_id"], r["url"], r["extent_bytes"], r["header_sha256"], r["datasum"], r["zdatasum"])
PY
n_pins="$(wc -l < "$DOWNLOAD_DIR/.pins" | tr -d ' ')"
[ "$n_pins" = "$EXPECTED_PINS" ] || { echo "FATAL: expected $EXPECTED_PINS pinned frames, found $n_pins"; exit 1; }

validate() {  # $1 file  $2 dp_id  $3 extent  $4 header sha256  $5 DATASUM  $6 ZDATASUM
  local line
  [ "$(stat -c %s "$1")" = "$3" ] || { echo "size $(stat -c %s "$1") != extent $3"; return 1; }
  # Header regime (VIRCAM SCIENCE, Ks, DIT 10, NDIT 6, UltraVISTA programme, EXTNAME DET1.CHIP1,
  # RICE_1, ZBITPIX 32, BYTEPIX 4, ZTILE 2048x1, no BZERO/BSCALE/BLANK/ZQUANTIZ), exact extent,
  # zero padding, DATASUM of the compressed table and the ext1 CHECKSUM.
  line="$(python3 -I -B "$CHECK" check-payload "$1" "$2" 2>&1)" || { echo "$line"; return 1; }
  case "$line" in *"header_sha256=$4"*) ;; *) echo "headers differ from pin: $line"; return 1 ;; esac
  case "$line" in *"	datasum=$5	"*) ;; *) echo "DATASUM differs from pin: $line"; return 1 ;; esac
  case "$line" in *"	zdatasum=$6	"*) ;; *) echo "ZDATASUM differs from pin: $line"; return 1 ;; esac
  echo "$line"
}

fetch_range() {  # $1 url  $2 part file  $3 extent ; resumable: appends the missing tail of [0, extent)
  local url="$1" part="$2" extent="$3" have chunk code attempt=0 rc
  chunk="$part.chunk"
  while :; do
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    if [ "$have" -gt "$extent" ]; then rm -f "$part"; have=0; fi
    [ "$have" -eq "$extent" ] && return 0
    rm -f "$chunk"
    rc=0
    code="$(curl -fL -sS --retry 10 --retry-delay 5 --retry-all-errors --connect-timeout 120 \
        --speed-limit 1024 --speed-time 120 --max-filesize "$((extent - have + 1))" \
        --user-agent "$UA" -r "$have-$((extent - 1))" -w '%{http_code}' -o "$chunk" "$url")" || rc=$?
    if [ -s "$chunk" ]; then
      if [ "$code" = "206" ] || { [ "$rc" != "0" ] && [ "$code" != "200" ]; }; then
        cat "$chunk" >> "$part"
      else
        echo "WARN: server answered HTTP $code instead of 206 for a range request; discarding"
      fi
    fi
    rm -f "$chunk"
    [ "$rc" = "0" ] && [ "$code" = "206" ] && continue
    attempt=$((attempt + 1))
    if [ "$attempt" -ge 8 ]; then echo "FATAL: range fetch of $url failed repeatedly (curl rc=$rc http=$code)"; return 1; fi
    echo "WARN: range fetch rc=$rc http=$code (attempt $attempt); resuming in 30 s"
    sleep 30
  done
}

: > "$PLAN.part"
i=0
while read -r dp url extent hsha dsum zsum <&3; do
  i=$((i + 1))
  dest="$RAW_DIR/$dp.det1chip1.fits.fz"
  if [ -f "$dest" ] && [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -f "$dest"; fi
  if [ -f "$dest" ] && ! validate "$dest" "$dp" "$extent" "$hsha" "$dsum" "$zsum" >/dev/null 2>&1; then
    echo "WARN: $dp existing payload invalid; re-fetching"
    rm -f "$dest"
  fi
  if [ ! -f "$dest" ]; then
    part="$dest.part"
    echo "[$(date -Is)] fetch $i/$n_pins $dp bytes 0-$((extent - 1)) (resume_from=$([ -f "$part" ] && stat -c %s "$part" || echo 0))"
    fetch_range "$url" "$part" "$extent" || exit 1
    if ! msg="$(validate "$part" "$dp" "$extent" "$hsha" "$dsum" "$zsum" 2>&1)"; then
      echo "FATAL: $dp failed validation: $msg; removing payload"
      rm -f "$part"
      exit 1
    fi
    mv "$part" "$dest"
  fi
  line="$(validate "$dest" "$dp" "$extent" "$hsha" "$dsum" "$zsum")" || { echo "FATAL: $dp failed validation: $line"; exit 1; }
  echo "$dp ok $(printf '%s' "$line" | tr '\t' ' ' | cut -c1-160)"
  printf '%s\t%s\t%s\n' "$dp" "$extent" "$(sha256sum "$dest" | cut -d' ' -f1)" >> "$PLAN.part"
done 3< "$DOWNLOAD_DIR/.pins"

{ printf 'dp_id\textent_bytes\tsha256\n'; cat "$PLAN.part"; } > "$PLAN"
rm -f "$PLAN.part" "$DOWNLOAD_DIR/.pins"
dups="$(awk -F'\t' 'NR>1{print $3}' "$PLAN" | sort | uniq -d | wc -l)"
[ "$dups" = "0" ] || { echo "FATAL: duplicate payloads in download plan"; exit 1; }
total="$(awk -F'\t' 'NR>1{s+=$2} END{print s}' "$PLAN")"
echo "frames=$(($(wc -l < "$PLAN") - 1)) total_bytes=$total plan=$PLAN"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
