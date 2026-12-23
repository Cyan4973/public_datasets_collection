#!/usr/bin/env bash
# Fetch the 84 pinned MegaGlest map files (maps/*.gbm, maps/*.mgm) and three
# license/attribution texts listed in scripts/resources.tsv, from
# raw.githubusercontent.com at MegaGlest/megaglest-data commit
# f22554bcfa828545a8996e8f08a49c9f96848283 (no GitHub API use).  Every file is
# checked against its pinned size and git blob SHA-1 (the object id in the
# pinned commit tree).  Every map must have a version 1/2 header whose size
# identity 536 + 8*maxFactions + 6*w*h matches the file length, with surface
# codes in 1..5 and object codes in 0..15; the license texts must keep their
# CC BY-SA 3.0 Unported grant.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="megaglest_data_rts_map_object_resource_surface_codes_u8"
COMMIT="f22554bcfa828545a8996e8f08a49c9f96848283"
BASE_URL="https://raw.githubusercontent.com/MegaGlest/megaglest-data/$COMMIT"
RESOURCES="$RECIPE_DIR/scripts/resources.tsv"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$DOWNLOAD_DIR/maps" "$DOWNLOAD_DIR/text" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID commit=$COMMIT"

# prints "ok" when the file has the pinned size and git blob SHA-1
blob_ok() {
  python3 -I - "$1" "$2" "$3" <<'PY'
import hashlib, os, sys
path, size, sha = sys.argv[1], int(sys.argv[2]), sys.argv[3]
if os.path.isfile(path) and os.path.getsize(path) == size:
    data = open(path, "rb").read()
    if hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() == sha:
        print("ok")
PY
}

first=1
fetched=0
cached=0
while IFS=$'\t' read -r kind name repo_path size sha; do
  [ "$kind" = "kind" ] && continue
  case "$kind" in
    map) out="$DOWNLOAD_DIR/maps/$name" ;;
    text) out="$DOWNLOAD_DIR/text/$name" ;;
    *) echo "FATAL: unknown resource kind $kind" >&2; exit 1 ;;
  esac
  url="$BASE_URL/$repo_path"
  if [ "$(blob_ok "$out" "$size" "$sha")" = "ok" ]; then
    cached=$((cached + 1))
    continue
  fi
  rm -f "$out"
  if [ "$first" = 1 ]; then
    # liveness: one-byte range GET on the first missing file
    curl -fsSL --max-time 60 -r 0-0 -o /dev/null "$url"
    first=0
  fi
  if [ -f "$out.part" ] && [ "$(stat -c %s "$out.part")" -gt "$size" ]; then
    rm -f "$out.part"
  fi
  if [ ! -f "$out.part" ] || [ "$(stat -c %s "$out.part")" -lt "$size" ]; then
    curl -fsSL -C - --retry 10 --retry-delay 5 --retry-all-errors \
      --speed-limit 1024 --speed-time 120 -o "$out.part" "$url"
  fi
  if [ "$(blob_ok "$out.part" "$size" "$sha")" != "ok" ]; then
    echo "FATAL: $name does not match size=$size git_blob_sha1=$sha; removing partial file" >&2
    rm -f "$out.part"
    exit 1
  fi
  mv "$out.part" "$out"
  fetched=$((fetched + 1))
  echo "fetched $name bytes=$size"
done < "$RESOURCES"
echo "files fetched=$fetched cached=$cached"

# Semantic validation of every payload, and a SHA-256 list of what was kept.
python3 -I - "$RESOURCES" "$DOWNLOAD_DIR" <<'PY'
import hashlib, os, struct, sys
res, root = sys.argv[1], sys.argv[2]
rows = [l.split("\t") for l in open(res, encoding="utf-8").read().splitlines()[1:] if l.strip()]
sums = []
nmaps = ntext = 0
for kind, name, repo_path, size, sha in rows:
    sub = "maps" if kind == "map" else "text"
    data = open(os.path.join(root, sub, name), "rb").read()
    sums.append(f"{hashlib.sha256(data).hexdigest()}  {sub}/{name}")
    if kind == "map":
        version, factions, w, h = struct.unpack_from("<4i", data, 0)
        if version not in (1, 2) or not (1 <= factions <= 8) or not (1 <= w <= 4096 and 1 <= h <= 4096):
            raise SystemExit(f"FATAL: {name} bad header version={version} factions={factions} {w}x{h}")
        n = w * h
        if len(data) != 536 + 8 * factions + 6 * n:
            raise SystemExit(f"FATAL: {name} size {len(data)} != 536 + 8*{factions} + 6*{w}*{h}")
        surf, obj = data[-2 * n:-n], data[-n:]
        if min(surf) < 1 or max(surf) > 5:
            raise SystemExit(f"FATAL: {name} surface codes outside 1..5")
        if max(obj) > 15:
            raise SystemExit(f"FATAL: {name} object codes outside 0..15 (or negative int8)")
        nmaps += 1
    else:
        text = data.decode("utf-8", "replace")
        if name == "AUTHORS.data.txt":
            need = ["All files are released under the Terms of the Creative Commons",
                    "Attribution-ShareAlike 3.0 Unported license", "Maps:\n=====",
                    "2rivers                     by Titus Tscharntke(titi)"]
        elif name == "README.data-license.txt":
            need = ['Creative Commons "Attribution-ShareAlike 3.0 Unported" license']
        else:
            need = ["Attribution-ShareAlike 3.0 Unported"]
        for frag in need:
            if frag not in text:
                raise SystemExit(f"FATAL: {name} changed: missing {frag!r}")
        low = text.lower()
        if "noncommercial" in low or "noderiv" in low:
            raise SystemExit(f"FATAL: {name} mentions a NonCommercial/NoDerivatives term")
        ntext += 1
if nmaps != 84 or ntext != 3:
    raise SystemExit(f"FATAL: expected 84 maps and 3 texts, got {nmaps}/{ntext}")
with open(os.path.join(root, "SHA256SUMS"), "w") as fh:
    fh.write("\n".join(sums) + "\n")
print(f"payload_validation=ok maps={nmaps} texts={ntext}")
PY

total=$(du -sb "$DOWNLOAD_DIR" | cut -f1)
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes_on_disk=$total"
