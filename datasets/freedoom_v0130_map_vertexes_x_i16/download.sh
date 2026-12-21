#!/usr/bin/env bash
# Fetch the two pinned Freedoom v0.13.0 release zips (freedoom1.wad,
# freedoom2.wad, freedm.wad inside) and the tag's COPYING.adoc.
# Network I/O is curl only; Python only validates local files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="freedoom_v0130_map_vertexes_x_i16"
DL_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$DL_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

BASE="https://github.com/freedoom/freedoom/releases/download/v0.13.0"
UA="openzl-public-datasets-freedoom-maps/1.0"
LIC_URL="https://raw.githubusercontent.com/freedoom/freedoom/cfb8644b1a8dc7d7d2177e6a892ccaa2922bdaae/COPYING.adoc"
LIC_PATH="$DL_DIR/COPYING.adoc"
LIC_BLOB="57a9f63e95a8f66ac4edc7aa9d446f4297176355"

# name size sha256
FILES=(
  "freedoom-0.13.0.zip 24143781 3f9b264f3e3ce503b4fb7f6bdcb1f419d93c7b546f4df3e874dd878db9688f59"
  "freedm-0.13.0.zip 11331651 b420f13508ef745d7b38e83d15e55e0fc0b09d9a503c96741cddd9773d43f7c9"
)

fetch() {
  local name="$1" size="$2" path="$DL_DIR/$1"
  if [[ -s "$path" && "$(stat -c %s "$path")" == "$size" ]]; then
    echo "cache_hit $path"
    return
  fi
  if [[ -s "$path" ]]; then mv "$path" "$path.part"; fi
  curl -fL -C - --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
    -o "$path.part" "$BASE/$name"
  local got
  got="$(stat -c %s "$path.part")"
  if [[ "$got" != "$size" ]]; then
    echo "$name size mismatch: expected $size got $got" >&2
    rm -f "$path.part"
    exit 1
  fi
  mv "$path.part" "$path"
}

: > "$DL_DIR/zip.sha256.tmp"
for row in "${FILES[@]}"; do
  read -r name size sha <<<"$row"
  fetch "$name" "$size"
  got_sha="$(sha256sum "$DL_DIR/$name" | awk '{print $1}')"
  echo "$name sha256=$got_sha"
  echo "$got_sha  $name" >> "$DL_DIR/zip.sha256.tmp"
  if [[ -n "${sha:-}" && "$got_sha" != "$sha" ]]; then
    echo "$name sha256 mismatch (pinned $sha)" >&2
    exit 1
  fi
done
mv "$DL_DIR/zip.sha256.tmp" "$DL_DIR/zip.sha256"

if [[ ! -s "$LIC_PATH" ]]; then
  curl -fsSL --retry 5 --retry-delay 3 --max-time 120 --user-agent "$UA" \
    -o "$LIC_PATH.part" "$LIC_URL"
  mv "$LIC_PATH.part" "$LIC_PATH"
fi
lic_blob="$( { printf 'blob %s\0' "$(stat -c %s "$LIC_PATH")"; cat "$LIC_PATH"; } | sha1sum | awk '{print $1}')"
if [[ "$lic_blob" != "$LIC_BLOB" ]]; then
  echo "COPYING.adoc git blob mismatch: $lic_blob" >&2
  rm -f "$LIC_PATH"
  exit 1
fi
grep -q "Redistribution and use in source and binary forms" "$LIC_PATH"

# Semantic validation: each WAD member must have the pinned size and CRC-32
# (zipfile re-checks the CRC on inflate), the IWAD magic, a sane directory,
# the expected map markers, each followed by the vanilla binary lump
# sequence, and no UDMF/Hexen lumps. WAD sha256 digests are recorded in
# wad.sha256 for build/verify.
python3 -I - "$DL_DIR" <<'PY'
import hashlib, os, re, struct, sys, zipfile
dl = sys.argv[1]
SEQ = [b"THINGS", b"LINEDEFS", b"SIDEDEFS", b"VERTEXES", b"SEGS", b"SSECTORS",
       b"NODES", b"SECTORS", b"REJECT", b"BLOCKMAP"]
P1 = [f"E{e}M{m}".encode() for e in range(1, 5) for m in range(1, 10)]
P2 = [f"MAP{i:02d}".encode() for i in range(1, 33)]
members = [
    ("freedoom-0.13.0.zip", "freedoom-0.13.0/freedoom1.wad", 28795076, 0x5B55E156, P1),
    ("freedoom-0.13.0.zip", "freedoom-0.13.0/freedoom2.wad", 28787748, 0x68A76EB5, P2),
    ("freedm-0.13.0.zip", "freedm-0.13.0/freedm.wad", 22218796, 0xE5636B13, P2),
]
pins = {"freedoom1.wad": "7323bcc168c5a45ff10749b339960e98314740a734c30d4b9f3337001f9e703d",
        "freedoom2.wad": "a8772e088847032510d97ba2312406a6998f21cbab44d4ff10696faa9c0ecd4b",
        "freedm.wad": "d9adc4d792627e7fc47b09067b15486da724010c71dd12831e1cf8e0755b68ad"}
lines = []
for zname, member, size, crc, maps in members:
    with zipfile.ZipFile(os.path.join(dl, zname)) as z:
        info = z.getinfo(member)
        if info.file_size != size or info.CRC != crc:
            sys.exit(f"{member}: size/CRC mismatch {info.file_size} {info.CRC:#x}")
        data = z.read(member)
    if data[:4] != b"IWAD":
        sys.exit(f"{member} lacks IWAD magic")
    n, off = struct.unpack_from("<ii", data, 4)
    if not (0 < n < 100000 and off + 16 * n <= len(data)):
        sys.exit(f"{member}: bad WAD directory")
    ents = [struct.unpack_from("<ii8s", data, off + 16 * i) for i in range(n)]
    names = [e[2].split(b"\0")[0] for e in ents]
    if {b"TEXTMAP", b"BEHAVIOR", b"ENDMAP", b"ZNODES"} & set(names):
        sys.exit(f"{member}: non-vanilla map lumps present")
    found = []
    for i, nm in enumerate(names):
        if re.fullmatch(rb"E[1-9]M[1-9]|MAP\d\d", nm):
            if names[i + 1:i + 11] != SEQ:
                sys.exit(f"{member} {nm!r}: not a vanilla binary map")
            pos, sz, _ = ents[i + 4]
            if sz <= 0 or sz % 4 or pos + sz > len(data):
                sys.exit(f"{member} {nm!r}: bad VERTEXES lump")
            found.append(nm)
    if found != maps:
        sys.exit(f"{member}: map markers {found} != expected")
    wad = member.rsplit("/", 1)[1]
    sha = hashlib.sha256(data).hexdigest()
    if sha != pins[wad]:
        sys.exit(f"{wad} sha256 {sha} != pinned")
    lines.append(f"{sha} {wad}")
    print(f"{wad} ok: {len(data)} bytes, {n} lumps, {len(found)} maps, sha256={sha}")
with open(os.path.join(dl, "wad.sha256"), "w") as fh:
    fh.write("\n".join(lines) + "\n")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID bytes=$(du -sb "$DL_DIR" | awk '{print $1}')"
