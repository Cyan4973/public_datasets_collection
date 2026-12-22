#!/usr/bin/env bash
# Download the pinned raw PIONIER PICNIC-era FRINGE,OBJECT exposures (.fits.Z) listed in
# sources.tsv from the ESO Science Archive Facility, plus the ESO data access policy page
# (CC BY 4.0 evidence). Sequential (ESO asks for at most five concurrent downloads).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="eso_vlti_pionier_picnic_raw_fowler_fringe_scan_codes_i16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
RAW_DIR="$DOWNLOAD_DIR/raw"
EVIDENCE_DIR="$DOWNLOAD_DIR/evidence"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
PLAN="$DOWNLOAD_DIR/download_plan.tsv"
POLICY_URL="https://archive.eso.org/cms/eso-data-access-policy.html"
UA="openzl-public-datasets-pionier/1.0"
EXPECTED_PINS="$(awk 'NR>1 && NF' "$SOURCES" | wc -l | tr -d ' ')"

mkdir -p "$RAW_DIR" "$EVIDENCE_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_root=$DATA_ROOT pins=$EXPECTED_PINS"
command -v gzip >/dev/null || { echo "FATAL: gzip (reads compress(1) .Z) is required"; exit 1; }
[ "$EXPECTED_PINS" -ge 40 ] || { echo "FATAL: sources.tsv lists only $EXPECTED_PINS exposures"; exit 1; }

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
print("license_check=ok (ESO archive data distributed under CC BY 4.0, third-party redistribution allowed with credit)")
PY
fi

# --- exposures ---
python3 -I -B - "$SOURCES" <<'PY' > "$DOWNLOAD_DIR/.pins"
import sys
lines = [l for l in open(sys.argv[1], encoding="utf-8").read().splitlines() if l]
head = lines[0].split("\t")
for line in lines[1:]:
    row = dict(zip(head, line.split("\t")))
    if row["status"] != "ok":
        raise SystemExit(f"FATAL: non-ok row in sources.tsv: {row['dp_id']}")
    print(row["dp_id"], row["url"], row["size_bytes"], row["prefix_bytes"], row["prefix_sha256"], row["primary_header_sha256"])
PY

n_pins="$(wc -l < "$DOWNLOAD_DIR/.pins" | tr -d ' ')"
[ "$n_pins" = "$EXPECTED_PINS" ] || { echo "FATAL: expected $EXPECTED_PINS pinned exposures, found $n_pins"; exit 1; }

validate() {  # $1 = file, $2 = size, $3 = prefix bytes, $4 = prefix sha256, $5 = primary header sha256
  local f="$1" got psha line
  got="$(stat -c %s "$f")"
  [ "$got" = "$2" ] || { echo "size $got != pinned $2"; return 1; }
  [ "$(head -c 2 "$f" | od -An -tx1 | tr -d ' \n')" = "1f9d" ] || { echo "not a compress(1) .Z stream (magic)"; return 1; }
  psha="$(head -c "$3" "$f" | sha256sum | cut -d' ' -f1)"
  [ "$psha" = "$4" ] || { echo "prefix sha256 $psha != pinned $4"; return 1; }
  gzip -t < "$f" || { echo "gzip -t failed (corrupt .Z stream)"; return 1; }
  line="$(gzip -dc < "$f" | python3 -I -B "$RECIPE_DIR/scripts/pionier_fits.py" check-stream)" || { echo "$line"; return 1; }
  case "$line" in *"primary_header_sha256=$5 "*) ;; *) echo "primary header differs from pin: $line"; return 1 ;; esac
  echo "$line"
}

: > "$PLAN.part"
i=0
while read -r dp url size pbytes psha hsha <&3; do
  i=$((i + 1))
  name="$dp.fits.Z"
  dest="$RAW_DIR/$name"
  if [ -f "$dest" ] && [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -f "$dest"; fi
  if [ -f "$dest" ] && [ "$(stat -c %s "$dest")" != "$size" ]; then
    echo "WARN: $name final file has wrong size; re-fetching"
    rm -f "$dest"
  fi
  if [ ! -f "$dest" ]; then
    part="$dest.part"
    have=0
    [ -f "$part" ] && have="$(stat -c %s "$part")"
    if [ "$have" -gt "$size" ]; then rm -f "$part"; have=0; fi
    if [ "$have" -lt "$size" ]; then
      echo "[$(date -Is)] fetch $i/$n_pins $name ($size bytes, resume_from=$have)"
      attempt=0
      while :; do
        rc=0
        curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
          --connect-timeout 120 --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
          -sS -o "$part" "$url" || rc=$?
        [ "$rc" = "0" ] && break
        attempt=$((attempt + 1))
        if [ "$attempt" -ge 8 ]; then echo "FATAL: $name download failed repeatedly (curl rc=$rc)"; exit 1; fi
        if [ "$rc" = "33" ]; then
          echo "WARN: server refused to resume $name (curl rc=33); restarting from byte 0"
          rm -f "$part"
        else
          echo "WARN: curl failed for $name (rc=$rc, attempt $attempt); resuming in 30 s"
          sleep 30
        fi
      done
    fi
    if ! msg="$(validate "$part" "$size" "$pbytes" "$psha" "$hsha" 2>&1)"; then
      echo "FATAL: $name failed validation: $msg; removing payload"
      rm -f "$part"
      exit 1
    fi
    mv "$part" "$dest"
  fi
  if ! line="$(validate "$dest" "$size" "$pbytes" "$psha" "$hsha" 2>&1)"; then
    echo "FATAL: $name failed validation: $line"; exit 1
  fi
  echo "$name $line"
  zsha="$(sha256sum "$dest" | cut -d' ' -f1)"
  fbytes="$(printf '%s\n' "$line" | tr ' ' '\n' | sed -n 's/^fits_bytes=//p')"
  fsha="$(printf '%s\n' "$line" | tr ' ' '\n' | sed -n 's/^fits_sha256=//p')"
  printf '%s\t%s\t%s\t%s\t%s\n' "$dp" "$size" "$zsha" "$fbytes" "$fsha" >> "$PLAN.part"
done 3< "$DOWNLOAD_DIR/.pins"

{ printf 'dp_id\tsize_bytes\tsha256\tfits_bytes\tfits_sha256\n'; cat "$PLAN.part"; } > "$PLAN"
rm -f "$PLAN.part" "$DOWNLOAD_DIR/.pins"
total="$(awk -F'\t' 'NR>1{s+=$2} END{print s}' "$PLAN")"
dups="$(awk -F'\t' 'NR>1{print $5}' "$PLAN" | sort | uniq -d | wc -l)"
[ "$dups" = "0" ] || { echo "FATAL: duplicate payloads in download plan"; exit 1; }
echo "exposures=$(($(wc -l < "$PLAN") - 1)) total_bytes=$total plan=$PLAN"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
