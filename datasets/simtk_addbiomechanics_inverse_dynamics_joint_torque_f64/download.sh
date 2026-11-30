#!/usr/bin/env bash
# Fetch the 42 pinned AddBiomechanics v1.0 No_Arm subject members (.b3d) of
# four source studies (Han2023, Uhlrich2023, Hamner2013, Fregly2012) by exact
# byte range from the single 417.7 GB SimTK ZIP: 2,796,702,077 bytes in total.
# members.tsv lists only members holding at least one kept trial (see
# discover.sh and expected_trials.tsv).
# Each member is stored as its raw ZIP range (local header + DEFLATE stream);
# nothing is inflated to disk. Every range is validated: HTTP 206 + exact
# Content-Range, local header name/size, full DEFLATE inflate in memory with
# CRC32 and uncompressed size, and a B3D header with num_dofs == 23.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$HERE/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="simtk_addbiomechanics_inverse_dynamics_joint_torque_f64"
DL_DIR="$DATA_DIR/downloads/$DATASET_ID"
MEM_DIR="$DL_DIR/members"
LOG_DIR="$DATA_DIR/logs/$DATASET_ID"
ARCHIVE_URL="http://archive.simtk.org/addbiomechanics/addbiomechanics.zip"
ARCHIVE_BYTES=417665422113
LICENSE_URL="https://addbiomechanics.org/download_data.html"
MEMBERS_TSV="$HERE/members.tsv"
UA="openzl-public-datasets-addbiomechanics/1.0"

mkdir -p "$MEM_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID data_dir=$DATA_DIR"

# 1. License page: must still state CC BY 4.0 and list the archive URL.
curl --fail --silent --show-error --location --retry 5 --retry-delay 3 \
  --max-time 120 --max-filesize 5000000 --user-agent "$UA" \
  --output "$DL_DIR/download_data.html.part" "$LICENSE_URL"
mv "$DL_DIR/download_data.html.part" "$DL_DIR/download_data.html"
python3 -I - "$DL_DIR/download_data.html" "$ARCHIVE_URL" <<'PY'
import html, re, sys
t = open(sys.argv[1], encoding="utf-8", errors="replace").read()
t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t)))
if "Creative Commons BY 4.0" not in t:
    raise SystemExit("license page no longer states 'Creative Commons BY 4.0'")
if sys.argv[2] not in t:
    raise SystemExit("license page no longer lists the archive URL")
print("license_page=ok CC-BY-4.0 archive_url_listed")
PY

# 2. Archive identity: size must match the pinned ZIP (central directory
#    offsets in members.tsv are only valid for this exact object).
live_bytes="$(curl --fail --silent --show-error --head --location --retry 5 \
  --retry-delay 3 --max-time 60 --user-agent "$UA" "$ARCHIVE_URL" \
  | tr -d '\r' | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
if [ "$live_bytes" != "$ARCHIVE_BYTES" ]; then
  echo "FATAL: archive size changed: live=$live_bytes pinned=$ARCHIVE_BYTES" >&2
  exit 1
fi
echo "archive_identity=ok bytes=$ARCHIVE_BYTES"

# 3. Member ranges. Manual append-resume: each attempt asks for the missing
#    tail of the range, and the chunk is appended only when the server answered
#    206 with a Content-Range starting exactly where the partial file ends.
fetch_range() {
  local out="$1" start="$2" end="$3"
  local want=$((end - start + 1)) have code got attempt=0
  touch "$out.part"
  while :; do
    have="$(stat -c %s "$out.part")"
    [ "$have" -eq "$want" ] && break
    if [ "$have" -gt "$want" ]; then
      echo "oversized partial $out.part ($have > $want); restarting" >&2
      : > "$out.part"; have=0
    fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 40 ]; then
      echo "FATAL: giving up on $out after $attempt attempts" >&2
      return 1
    fi
    rm -f "$out.chunk" "$out.hdr"
    code="$(curl --silent --show-error --location \
      --range "$((start + have))-$end" \
      --max-filesize "$((want - have + 1))" \
      --speed-limit 1024 --speed-time 120 --connect-timeout 60 \
      --user-agent "$UA" --dump-header "$out.hdr" --write-out '%{http_code}' \
      --output "$out.chunk" "$ARCHIVE_URL" 2>"$out.err")" || true
    got="$(tr -d '\r' < "$out.hdr" 2>/dev/null \
      | awk 'tolower($1)=="content-range:"{split($3,a,"[-/]"); v=a[1]"/"a[3]} END{print v}')" || got=""
    if [ "$code" = "206" ] && [ "$got" = "$((start + have))/$ARCHIVE_BYTES" ] && [ -f "$out.chunk" ]; then
      if [ "$have" -eq 0 ]; then mv "$out.chunk" "$out.part"; else cat "$out.chunk" >> "$out.part"; fi
    else
      echo "attempt $attempt $(basename "$out"): http=$code content_range=$got $(tr '\n' ' ' < "$out.err" 2>/dev/null)" >&2
      sleep 5
    fi
    if [ "$(stat -c %s "$out.part")" -lt "$want" ] && [ -s "$out.err" ]; then
      echo "resuming $(basename "$out") at $(stat -c %s "$out.part")/$want: $(tr '\n' ' ' < "$out.err")" >&2
    fi
  done
  rm -f "$out.chunk" "$out.hdr" "$out.err"
  mv "$out.part" "$out"
}

validate_member() {
  python3 -I - "$@" <<'PY'
import struct, sys, zlib
path, name, crc_hex, cs, us, data_offset = sys.argv[1:7]
cs, us, data_offset = int(cs), int(us), int(data_offset)
with open(path, "rb") as fh:
    lh = fh.read(data_offset)
    if len(lh) != data_offset or lh[:4] != b"PK\x03\x04":
        raise SystemExit(f"{name}: missing ZIP local header")
    flags, method = struct.unpack_from("<HH", lh, 6)
    nl, el = struct.unpack_from("<HH", lh, 26)
    if lh[30:30 + nl].decode("utf-8") != name or 30 + nl + el != data_offset:
        raise SystemExit(f"{name}: local header name/extra mismatch")
    if method != 8 or flags & 0x9:
        raise SystemExit(f"{name}: unexpected method/flags {method}/{flags}")
    z = zlib.decompressobj(-15)
    crc = 0; n = 0; head = b""; left = cs
    while left:
        block = fh.read(min(left, 8 << 20))
        if not block:
            raise SystemExit(f"{name}: truncated compressed stream")
        left -= len(block)
        out = z.decompress(block)
        crc = zlib.crc32(out, crc); n += len(out)
        if len(head) < 64:
            head += out[:64]
    out = z.flush(); crc = zlib.crc32(out, crc); n += len(out)
    if fh.read(1):
        raise SystemExit(f"{name}: trailing bytes after member")
if not z.eof or z.unused_data:
    raise SystemExit(f"{name}: DEFLATE stream does not end at member boundary")
if n != us or f"{crc & 0xFFFFFFFF:08x}" != crc_hex:
    raise SystemExit(f"{name}: inflate mismatch bytes={n} crc={crc & 0xFFFFFFFF:08x}")
# B3D: int64 header length, then SubjectOnDiskHeader whose first field is num_dofs.
hlen = struct.unpack_from("<q", head, 0)[0]
if not (0 < hlen < us) or head[8] != 0x08 or head[9] != 23:
    raise SystemExit(f"{name}: not a 23-DOF No_Arm B3D file (hlen={hlen}, bytes={head[8:12].hex()})")
print(f"member_ok {name} inflated={n} crc32={crc_hex}")
PY
}

total=0; count=0
while IFS=$'\t' read -r -u 3 name crc cs us start end doff; do
  [ "$name" = "member" ] && continue
  key="${name//\//__}"
  out="$MEM_DIR/$key.zipr"
  if [ -s "$out" ] && [ -f "$out.ok" ] && [ "$(cat "$out.ok")" = "$crc" ] \
     && [ "$(stat -c %s "$out")" -eq "$((end - start + 1))" ]; then
    echo "cache_hit $name"
  else
    rm -f "$out.ok"
    if [ -s "$out" ] && [ "$(stat -c %s "$out")" -ne "$((end - start + 1))" ]; then rm -f "$out"; fi
    [ -s "$out" ] || fetch_range "$out" "$start" "$end"
    if ! validate_member "$out" "$name" "$crc" "$cs" "$us" "$doff"; then
      mv "$out" "$out.invalid"
      echo "FATAL: invalid member payload $name (moved to $out.invalid)" >&2
      exit 1
    fi
    printf '%s' "$crc" > "$out.ok"
  fi
  total=$((total + end - start + 1)); count=$((count + 1))
done 3< "$MEMBERS_TSV"

if [ "$count" -ne 42 ] || [ "$total" -ne 2796702077 ]; then
  echo "FATAL: member inventory mismatch count=$count bytes=$total" >&2
  exit 1
fi
echo "[$(date -Is)] download done dataset=$DATASET_ID members=$count bytes=$total"
