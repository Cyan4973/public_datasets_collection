#!/usr/bin/env bash
# Fetch the fixed leading 640 MiB byte range of the GSE92742 LINCS L1000
# Level-1 LXB tarball (1,305,567,214,133 bytes; never fetched in full), plus
# small metadata (README.ftp, SHA512SUMS, inst_info), then reject
# semantically invalid payloads.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncbi_geo_gse92742_l1000_flexmap3d_bead_event_adc_u16"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
HELPER="$RECIPE_DIR/scripts/l1000_lxb.py"
SUPPL="https://ftp.ncbi.nlm.nih.gov/geo/series/GSE92nnn/GSE92742/suppl"
TAR_URL="$SUPPL/GSE92742_Broad_LINCS_Level1_LXB_n1403502.tar.gz"
UA="openzl-public-datasets-l1000-lxb/1.0"
PREFIX_BYTES=671088640      # 640 MiB = bytes 0..671088639
SEGMENT_BYTES=67108864      # 64 MiB ranged requests
INST_INFO_BYTES=12046182
PREFIX_FILE="$DOWNLOAD_DIR/GSE92742_Broad_LINCS_Level1_LXB.prefix_0-671088639.tar.gz"
PART="$PREFIX_FILE.part"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I "$HELPER" selftest

file_size() {
  if [ -f "$1" ]; then wc -c < "$1" | tr -d ' '; else echo 0; fi
}

fetch_small() {
  local url="$1" out="$2" maxbytes="$3"
  rm -f "$out.part"
  curl --fail --silent --show-error --location \
    --retry 5 --retry-delay 3 --retry-all-errors \
    --max-time 600 --max-filesize "$maxbytes" \
    --user-agent "$UA" --output "$out.part" "$url"
  mv "$out.part" "$out"
  echo "fetched $(basename "$out") bytes=$(file_size "$out") sha256=$(sha256sum "$out" | cut -d' ' -f1)"
}

# Rights evidence, re-fetched each run and content-checked.
fetch_small "https://ftp.ncbi.nlm.nih.gov/README.ftp" "$DOWNLOAD_DIR/README.ftp" 1000000
python3 -I "$HELPER" check-license --readme "$DOWNLOAD_DIR/README.ftp"

# Submitter checksums (gz, 1,429 bytes) and the per-well instance metadata
# (11.5 MiB), the latter verified against its published SHA-512.
fetch_small "$SUPPL/GSE92742_SHA512SUMS.txt.gz" "$DOWNLOAD_DIR/GSE92742_SHA512SUMS.txt.gz" 100000
if [ "$(file_size "$DOWNLOAD_DIR/GSE92742_Broad_LINCS_inst_info.txt.gz")" != "$INST_INFO_BYTES" ] || [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  fetch_small "$SUPPL/GSE92742_Broad_LINCS_inst_info.txt.gz" "$DOWNLOAD_DIR/GSE92742_Broad_LINCS_inst_info.txt.gz" 20000000
fi
python3 -I "$HELPER" check-inst-info \
  --inst-info "$DOWNLOAD_DIR/GSE92742_Broad_LINCS_inst_info.txt.gz" \
  --sha512sums "$DOWNLOAD_DIR/GSE92742_SHA512SUMS.txt.gz"

# Bounded prefix of the 1.3 TB tarball. curl's --continue-at does not combine
# with --range, so resume is explicit: each request asks for the next
# <= 64 MiB window starting at the current .part size, must answer 206 with a
# Content-Range starting at exactly that offset, and is appended only then.
# --max-filesize aborts if a server ignores Range and announces the full
# 1.3 TB body. Stall-bounded (--speed-limit/--speed-time), no --max-time.
if [ -f "$PREFIX_FILE" ] && [ "$(file_size "$PREFIX_FILE")" = "$PREFIX_BYTES" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  echo "prefix cached: $(basename "$PREFIX_FILE")"
else
  rm -f "$PREFIX_FILE"
  if [ "$(file_size "$PART")" -gt "$PREFIX_BYTES" ]; then
    rm -f "$PART"
  fi
  CHUNK="$DOWNLOAD_DIR/.segment.tmp"
  HDR="$DOWNLOAD_DIR/.segment.hdr"
  failures=0
  while :; do
    have="$(file_size "$PART")"
    if [ "$have" -ge "$PREFIX_BYTES" ]; then
      break
    fi
    end=$((have + SEGMENT_BYTES - 1))
    if [ "$end" -ge "$PREFIX_BYTES" ]; then
      end=$((PREFIX_BYTES - 1))
    fi
    want=$((end - have + 1))
    rm -f "$CHUNK" "$HDR"
    rc=0
    code="$(curl --silent --show-error --location \
      --range "$have-$end" \
      --speed-limit 1024 --speed-time 120 \
      --max-filesize $((want + 4096)) \
      --dump-header "$HDR" --output "$CHUNK" --write-out '%{http_code}' \
      --user-agent "$UA" "$TAR_URL")" || rc=$?
    crange="$(grep -i '^content-range:' "$HDR" 2>/dev/null | tail -n 1 | tr -d '\r' || true)"
    got="$(file_size "$CHUNK")"
    if [ "$code" = "206" ] && printf '%s' "$crange" | grep -Eiq "^content-range: bytes $have-[0-9]+/1305567214133\$"; then
      if [ "$got" -gt "$want" ]; then
        echo "FATAL: segment at $have returned $got bytes > requested $want" >&2
        exit 1
      fi
      if [ "$got" -gt 0 ]; then
        cat "$CHUNK" >> "$PART"
      fi
    elif [ "$code" = "200" ]; then
      echo "FATAL: server ignored the Range header (HTTP 200); refusing to fetch the full 1.3 TB tarball" >&2
      exit 1
    else
      got=0
    fi
    rm -f "$CHUNK" "$HDR"
    if [ "$rc" != 0 ] || [ "$got" != "$want" ]; then
      failures=$((failures + 1))
      echo "segment retry offset=$have want=$want got=$got http=$code curl_rc=$rc failures=$failures"
      if [ "$failures" -gt 40 ]; then
        echo "FATAL: too many failed segment requests" >&2
        exit 1
      fi
      sleep 10
    else
      echo "segment ok offset=$have bytes=$got total=$(file_size "$PART")/$PREFIX_BYTES"
    fi
  done
  if [ "$(file_size "$PART")" != "$PREFIX_BYTES" ]; then
    echo "FATAL: prefix size $(file_size "$PART") != $PREFIX_BYTES" >&2
    exit 1
  fi
  mv "$PART" "$PREFIX_FILE"
fi

# Semantic validation: exact size, gzip magic and FNAME, pinned sha256 of the
# first 4 MiB, a clean zlib stream across the whole prefix, the expected first
# member, every complete .lxb member starting with FCS3.0, and >= 400
# complete members. A failing prefix is removed so a re-run refetches it.
if ! python3 -I "$HELPER" check-prefix --prefix "$PREFIX_FILE"; then
  echo "FATAL: prefix failed semantic validation; removing it" >&2
  rm -f "$PREFIX_FILE"
  exit 1
fi

echo "[$(date -Is)] download done dataset=$DATASET_ID"
