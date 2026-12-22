#!/usr/bin/env bash
# Fetch the 46 pinned Red Eclipse 2 map world files (.mpz) and the 13 license
# texts listed in scripts/resources.tsv, from raw.githubusercontent.com at
# redeclipse/maps commit e6a7c394709abe731a38e958453bf44925caf949 (and
# redeclipse/base commit c5042ab407cc277dc47cda05658cb17733065272 for
# src/doc/all-licenses.txt).  Every file is checked against its pinned size
# and git blob SHA-1 (the object id in the pinned commit tree); every map must
# gunzip to a 'MAPZ' header with the pinned map version and headersize 44;
# the license texts must keep their CC license statements.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="github_redeclipse_maps_octree_cube_edge_codes_u8"
RESOURCES="$RECIPE_DIR/scripts/resources.tsv"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"

mkdir -p "$DOWNLOAD_DIR/maps" "$DOWNLOAD_DIR/text" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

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
while IFS=$'\t' read -r kind name url size sha ver; do
  [ "$kind" = "kind" ] && continue
  case "$kind" in
    map) out="$DOWNLOAD_DIR/maps/$name" ;;
    text) out="$DOWNLOAD_DIR/text/$name" ;;
    *) echo "FATAL: unknown resource kind $kind" >&2; exit 1 ;;
  esac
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
import hashlib, os, struct, sys, zlib
res, root = sys.argv[1], sys.argv[2]
rows = [l.split("\t") for l in open(res, encoding="utf-8").read().splitlines()[1:] if l.strip()]
sums = []
nmaps = ntext = 0
for kind, name, url, size, sha, ver in rows:
    path = os.path.join(root, "maps" if kind == "map" else "text", name)
    data = open(path, "rb").read()
    sums.append(f"{hashlib.sha256(data).hexdigest()}  {'maps' if kind == 'map' else 'text'}/{name}")
    if kind == "map":
        if data[:2] != b"\x1f\x8b":
            raise SystemExit(f"FATAL: {name} is not gzip")
        head = zlib.decompressobj(31).decompress(data, 64)
        if head[:4] != b"MAPZ":
            raise SystemExit(f"FATAL: {name} does not gunzip to a MAPZ world")
        version, headersize = struct.unpack_from("<ii", head, 4)
        if version != int(ver) or not (50 <= version <= 61) or headersize != 44:
            raise SystemExit(f"FATAL: {name} header version={version} headersize={headersize}, pinned {ver}/44")
        nmaps += 1
    else:
        text = data.decode("utf-8", "replace")
        if name == "readme.txt":
            need = ["In the absence of an explicit license, content is considered to be covered by",
                    "the CC-BY-SA license, either version 4.0 or (at your option) any later version"]
        elif name == "all-licenses.txt":
            need = ["Files: *\nCopyright: 2009-2025, Red Eclipse Team\nLicense: CC-BY-SA-4.0+",
                    "Files: data/maps/erosion* data/maps/suspended*",
                    "Files: data/maps/castle* data/maps/rooftop*"]
        else:
            need = []
            low = text.lower()
            if not ("attribution-sharealike" in low or "attribution sharealike" in low or "cc-by-sa" in low):
                raise SystemExit(f"FATAL: {name} lost its CC BY-SA statement")
            if "noncommercial" in low or "noderiv" in low:
                raise SystemExit(f"FATAL: {name} carries a NonCommercial/NoDerivatives term")
        for frag in need:
            if frag not in text:
                raise SystemExit(f"FATAL: {name} changed: missing {frag!r}")
        ntext += 1
with open(os.path.join(root, "SHA256SUMS"), "w") as fh:
    fh.write("\n".join(sums) + "\n")
print(f"payload_validation=ok maps={nmaps} texts={ntext}")
PY

total=$(du -sb "$DOWNLOAD_DIR" | cut -f1)
echo "[$(date -Is)] download done dataset=$DATASET_ID bytes_on_disk=$total"
