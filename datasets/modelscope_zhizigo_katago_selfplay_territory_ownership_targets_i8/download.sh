#!/usr/bin/env bash
# Fetch the pinned KataGo self-play tdata .npz members (56 files, ~58 MB) out of
# 14 ZhiziGo zzb28c512n* tars on ModelScope by HTTP range GETs, plus the dataset
# LICENSE and README (license evidence) and selfplay_zhizi.cfg (board-size
# provenance).
#
# ModelScope answers the repo file API with a 302 to a signed, expiring
# cdn-lfs-cn-1.modelscope.cn URL. The CDN URL is never pinned: every tar is
# re-resolved through the API at run time (and again if a range GET fails).
# Each member is fetched together with its 512-byte ustar header; the header
# name/size/checksum, the npz sha256, and the decoded valueTargetsNCHW layout
# and the binaryInputNCHWPacked on-board mask (top-left w x h board, zero
# off-board targets) are validated before the bare npz is kept. Re-runs skip members that already
# match their pinned sha256.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="modelscope_zhizigo_katago_selfplay_territory_ownership_targets_i8"
API="https://www.modelscope.cn/api/v1/datasets/sigmoid/KataGo_ZhiziGo_selfplay/repo?Revision=master&FilePath="
TREE="https://www.modelscope.cn/api/v1/datasets/sigmoid/KataGo_ZhiziGo_selfplay/repo/tree?Revision=master&Root=data&PageNumber=1&PageSize=50"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
MEMBERS="$RECIPE_DIR/scripts/members.tsv"
PY="$RECIPE_DIR/scripts/katago_vt.py"
UA="openzl-public-datasets-katago-zhizigo/1.0"

LICENSE_SHA256="694fb546a4b5857b4aaafaac99dad4a95747dc1b728dbb84dcb2e68c3c79f05e"
README_SHA256="c70bd7b293099cb9a0213b087bb3e145a30aabad75e8403cbe467cadf5b4843d"
CFG_SHA256="ee9de7336154898c329dde41fedc8b2fd88b59e89428974eab04994f5ccb53f1"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

small_get() {  # url out
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --connect-timeout 30 --max-time 120 --max-filesize 1000000 --user-agent "$UA" \
    --output "$2.part" "$1"
  mv "$2.part" "$2"
}

# ---- license evidence (exact bytes pinned) ----
small_get "${API}LICENSE" "$DOWNLOAD_DIR/LICENSE"
echo "$LICENSE_SHA256  $DOWNLOAD_DIR/LICENSE" | sha256sum --check --status \
  || { echo "FATAL: LICENSE sha256 mismatch" >&2; exit 1; }
grep -q "^MIT License" "$DOWNLOAD_DIR/LICENSE" || { echo "FATAL: LICENSE is not MIT" >&2; exit 1; }
small_get "${API}README.md" "$DOWNLOAD_DIR/README.md"
echo "$README_SHA256  $DOWNLOAD_DIR/README.md" | sha256sum --check --status \
  || { echo "FATAL: README.md sha256 mismatch" >&2; exit 1; }
grep -q "^license: MIT License" "$DOWNLOAD_DIR/README.md" \
  || { echo "FATAL: README front matter lacks 'license: MIT License'" >&2; exit 1; }
echo "license_ok=1"

# ---- provenance: self-play config that draws the per-game board size (3,441 bytes) ----
small_get "${API}selfplay_zhizi.cfg" "$DOWNLOAD_DIR/selfplay_zhizi.cfg"
echo "$CFG_SHA256  $DOWNLOAD_DIR/selfplay_zhizi.cfg" | sha256sum --check --status \
  || { echo "FATAL: selfplay_zhizi.cfg sha256 mismatch" >&2; exit 1; }
grep -q "^bSizes = 7,9,11,13,15,17,19,  8,10,12,14,16,18" "$DOWNLOAD_DIR/selfplay_zhizi.cfg" \
  || { echo "FATAL: selfplay_zhizi.cfg lacks the pinned bSizes line" >&2; exit 1; }
echo "config_ok=1"

# ---- tar identity: API tree must still list each pinned tar with its size and LFS sha256 ----
small_get "$TREE" "$DOWNLOAD_DIR/repo_tree.json"
python3 -I - "$DOWNLOAD_DIR/repo_tree.json" "$MEMBERS" <<'PY'
import json, sys
files = {f["Path"]: f for f in json.load(open(sys.argv[1]))["Data"]["Files"]}
for line in open(sys.argv[2]):
    if line.startswith("#") or not line.strip():
        continue
    t, size, sha = line.split("\t")[:3]
    f = files.get("data/" + t)
    if f is None:
        sys.exit(f"FATAL: tar {t} no longer listed")
    if int(f["Size"]) != int(size) or f.get("Sha256") != sha:
        sys.exit(f"FATAL: tar {t} size/sha256 changed upstream ({f['Size']}, {f.get('Sha256')})")
print("tar_identity_ok=1")
PY

resolve() {  # tar name -> signed CDN URL (via 302 Location); empty on failure
  curl --silent --show-error --retry 5 --retry-delay 3 --retry-all-errors --connect-timeout 30 \
    --max-time 60 --user-agent "$UA" --output /dev/null --write-out '%{redirect_url}' "${API}data/$1" || true
}

fetch_range() {  # url start end out
  curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
    --connect-timeout 30 --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
    --range "$2-$3" --output "$4" "$1"
}

prev_tar=""
url=""
n_ok=0
n_cache=0
while IFS=$'\t' read -r tar tar_size tar_sha member hoff doff size sha rows; do
  case "$tar" in "#"*|"") continue ;; esac
  out_dir="$DOWNLOAD_DIR/${tar%.tar}"
  out="$out_dir/$(basename "$member")"
  mkdir -p "$out_dir"
  if [ -s "$out" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ] \
     && [ "$(wc -c < "$out" | tr -d ' ')" = "$size" ] \
     && echo "$sha  $out" | sha256sum --check --status; then
    n_cache=$((n_cache + 1))
    continue
  fi
  ok=0
  for attempt in 1 2 3; do
    if [ "$tar" != "$prev_tar" ] || [ "$attempt" -gt 1 ]; then
      url="$(resolve "$tar")"
      prev_tar="$tar"
      case "$url" in https://*) ;; *) echo "  resolve failed for $tar (attempt $attempt)"; sleep $((attempt * 10)); continue ;; esac
    fi
    part="$out.slice.part"
    rm -f "$part"
    end=$((doff + size - 1))
    if fetch_range "$url" "$hoff" "$end" "$part" \
       && python3 -I "$PY" check-member --slice "$part" --member "$member" --size "$size" \
            --sha256 "$sha" --rows "$rows" --out "$out"; then
      ok=1
      rm -f "$part"
      break
    fi
    echo "  attempt $attempt failed for $member"
    rm -f "$part"
    sleep $((attempt * 10))
  done
  [ "$ok" = 1 ] || { echo "FATAL: could not fetch a valid $member" >&2; exit 1; }
  n_ok=$((n_ok + 1))
done < "$MEMBERS"

total="$(grep -vc '^#' "$MEMBERS")"
echo "members_fetched=$n_ok members_cached=$n_cache members_pinned=$total"
[ $((n_ok + n_cache)) = "$total" ] || { echo "FATAL: member count mismatch" >&2; exit 1; }
du -sb "$DOWNLOAD_DIR" | awk '{print "download_bytes=" $1}'
echo "[$(date -Is)] download done dataset=$DATASET_ID"
