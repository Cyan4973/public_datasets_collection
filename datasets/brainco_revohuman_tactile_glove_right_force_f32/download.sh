#!/usr/bin/env bash
# Selective range download of the right-glove tactile chunks of 99 pinned
# RevoHuman episodes (one median-size episode per task, see episodes.tsv).
#
# Per episode: the paired annotation JSON (git-blob SHA-1 pinned), the first 8
# bytes (MCAP magic), the summary section [summary_start, EOF) (size + sha256
# pinned; footer summary CRC checked), and exactly the zstd Chunk records whose
# ChunkIndex lists the /revohuman/pair/tactile_right channel. Image chunks are
# never fetched. Every chunk is validated (opcode, record length, zstd
# decompression, uncompressed size and CRC32) before it is kept.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$HERE/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) ;; *) DATA_DIR="$REPO_ROOT/$DATA_DIR" ;; esac
ID="brainco_revohuman_tactile_glove_right_force_f32"
REV="f7fb36d40e621c621c76dab4bfc1b633e756ac17"
BASE="https://huggingface.co/datasets/BrainCoTech/BrainCo-CoMaR-RevoHuman/resolve/$REV"
DL="$DATA_DIR/downloads/$ID"
LOG_DIR="$DATA_DIR/logs/$ID"
PARALLEL="${PARALLEL:-8}"
UA="openzl-public-datasets-revohuman-tactile/1.0"

mkdir -p "$DL/episodes" "$LOG_DIR"
TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start id=$ID revision=$REV"

python3 -I -B -c 'import sys; assert sys.version_info >= (3, 14); from compression import zstd' || {
  echo "FATAL needs_tooling: Python 3.14+ with stdlib compression.zstd is required" >&2
  exit 1
}

fetch_small() {  # url out expected_size
  local url="$1" out="$2" size="$3"
  if [ -s "$out" ] && [ "$(wc -c < "$out")" = "$size" ]; then return 0; fi
  rm -f "$out.part"
  curl --fail --silent --show-error --location --retry 8 --retry-delay 3 --retry-all-errors \
    --max-time 300 --max-filesize $((size + 4096)) --user-agent "$UA" \
    --output "$out.part" "$url"
  mv "$out.part" "$out"
}

fetch_range() {  # url out start end_inclusive
  local url="$1" out="$2" s="$3" e="$4" n=$(( $4 - $3 + 1 ))
  if [ -s "$out" ] && [ "$(wc -c < "$out")" = "$n" ]; then return 0; fi
  rm -f "$out.part"
  curl --fail --silent --show-error --location --retry 8 --retry-delay 3 --retry-all-errors \
    --max-time 600 --max-filesize $((n + 4096)) --range "$s-$e" --user-agent "$UA" \
    --output "$out.part" "$url"
  if [ "$(wc -c < "$out.part")" != "$n" ]; then
    echo "FATAL: range $s-$e of $url returned $(wc -c < "$out.part") bytes, expected $n" >&2
    exit 1
  fi
  mv "$out.part" "$out"
}

# Repository-level documents: license grant and format specification.
fetch_small "$BASE/README.md" "$DL/README.md" 38781
fetch_small "$BASE/FORMAT.md" "$DL/FORMAT.md" 11710
sha256sum --check --status <<EOF || { echo "FATAL: README/FORMAT sha256 mismatch" >&2; exit 1; }
66174dc120c942d89ed63448c3a9c52fb307da4083dc035861127dc5eda4674d  $DL/README.md
49cd06a94b56d95b97ef21713765d5782d1058efcc7561120e49c27fc17a3eda  $DL/FORMAT.md
EOF
grep -q "Creative Commons Attribution 4.0 International license (CC BY 4.0)" "$DL/README.md" \
  || { echo "FATAL: README lacks the CC BY 4.0 grant" >&2; exit 1; }
grep -q 'data\[241\]`, float32, force per tactile point in N' "$DL/FORMAT.md" \
  || { echo "FATAL: FORMAT.md lacks the tactile float32 definition" >&2; exit 1; }


tail -n +2 "$HERE/episodes.tsv" | while IFS=$'\t' read -r task episode _n _k mcap_path mcap_size \
    mcap_sha json_path json_size json_blob summary_start summary_size summary_sha \
    channel_id messages chunk_count chunk_bytes _end_ns; do
  ed="$DL/episodes/$task"
  mkdir -p "$ed/chunks"
  if [ -f "$ed/.complete" ]; then
    echo "cached task=$task episode=$episode"; continue
  fi
  url="$BASE/$mcap_path"

  fetch_small "$BASE/$json_path" "$ed/$episode.json" "$json_size"
  fetch_range "$url" "$ed/head8.bin" 0 7
  fetch_range "$url" "$ed/summary.bin" "$summary_start" "$((mcap_size - 1))"

  # Validate JSON + magic + summary, and emit the curl config for missing chunks.
  python3 -I -B - "$HERE/scripts" "$ed" "$task" "$episode" "$mcap_sha" "$json_blob" \
      "$summary_start" "$summary_size" "$summary_sha" "$channel_id" "$messages" \
      "$chunk_count" "$chunk_bytes" "$url" "$UA" <<'PY'
import hashlib, json, os, sys
sys.path.insert(0, sys.argv[1])
import revohuman_mcap as m
(ed, task, episode, mcap_sha, json_blob, s_start, s_size, s_sha, cid, msgs,
 nchunks, cbytes, url, ua) = sys.argv[2:]
jb = open(f"{ed}/{episode}.json", "rb").read()
if hashlib.sha1(b"blob %d\0" % len(jb) + jb).hexdigest() != json_blob:
    raise SystemExit(f"FATAL {task}: annotation JSON git blob sha1 mismatch")
j = json.loads(jb)
if j.get("task") != task or j.get("episode") != f"{episode}.mcap" or j.get("mcap_sha256") != mcap_sha:
    raise SystemExit(f"FATAL {task}: annotation JSON does not describe the pinned MCAP")
if open(f"{ed}/head8.bin", "rb").read() != m.MAGIC:
    raise SystemExit(f"FATAL {task}: leading MCAP magic missing")
sb = open(f"{ed}/summary.bin", "rb").read()
if len(sb) != int(s_size) or hashlib.sha256(sb).hexdigest() != s_sha:
    raise SystemExit(f"FATAL {task}: summary section size/sha256 mismatch")
s = m.parse_summary(sb)  # checks trailing magic, footer and summary CRC
if s["summary_start"] != int(s_start):
    raise SystemExit(f"FATAL {task}: footer summary_start mismatch")
ch_id = m.find_channel(s, "/revohuman/pair/tactile_right")
if ch_id != int(cid) or s["statistics"]["channel_message_counts"][ch_id] != int(msgs):
    raise SystemExit(f"FATAL {task}: tactile_right channel/count mismatch")
chunks = m.chunks_for_channel(s, ch_id)
if len(chunks) != int(nchunks) or sum(c["chunk_length"] for c in chunks) != int(cbytes):
    raise SystemExit(f"FATAL {task}: tactile chunk plan mismatch")
with open(f"{ed}/curl.cfg", "w") as cfg, open(f"{ed}/plan.tsv", "w") as plan:
    for c in chunks:
        if c["compression"] != "zstd":
            raise SystemExit(f"FATAL {task}: tactile chunk is not zstd")
        off, ln = c["chunk_start_offset"], c["chunk_length"]
        name = f"{ed}/chunks/{off:012d}.chunk"
        plan.write(f"{off}\t{ln}\n")
        if os.path.exists(name) and os.path.getsize(name) == ln:
            continue
        # "next" only BETWEEN operations: a trailing "next" creates an empty
        # operation that makes curl 7.x abort the remaining transfers.
        if cfg.tell():
            cfg.write("next\n")
        cfg.write(f'url = "{url}"\nrange = "{off}-{off + ln - 1}"\noutput = "{name}.part"\n'
                  f'fail\nlocation\nsilent\nshow-error\nretry = 8\nretry-delay = 3\n'
                  f'retry-all-errors\nmax-filesize = {ln + 4096}\nmax-time = 600\n'
                  f'user-agent = "{ua}"\n')
PY

  if [ -s "$ed/curl.cfg" ]; then
    # A failed transfer is reported by the validation pass below (rerun resumes).
    curl --parallel --parallel-max "$PARALLEL" --config "$ed/curl.cfg" \
      || echo "warning: curl exit $? for task=$task; validating what arrived"
  fi

  python3 -I -B - "$HERE/scripts" "$ed" "$task" <<'PY'
import os, sys
sys.path.insert(0, sys.argv[1])
import revohuman_mcap as m
ed, task = sys.argv[2], sys.argv[3]
bad = 0
for line in open(f"{ed}/plan.tsv"):
    off, ln = map(int, line.split())
    name = f"{ed}/chunks/{off:012d}.chunk"
    if os.path.exists(name) and os.path.getsize(name) == ln:
        continue
    part = name + ".part"
    try:
        m.decode_chunk_record(open(part, "rb").read(), ln)
    except (OSError, m.McapError) as exc:
        bad += 1
        print(f"invalid chunk task={task} offset={off}: {exc}", file=sys.stderr)
        if os.path.exists(part):
            os.remove(part)
        continue
    os.replace(part, name)
if bad:
    raise SystemExit(f"FATAL {task}: {bad} invalid chunk downloads (rerun to resume)")
PY
  touch "$ed/.complete"
  echo "ok task=$task episode=$episode chunks=$chunk_count chunk_bytes=$chunk_bytes frames=$messages"
done

python3 -I -B - "$HERE/episodes.tsv" "$DL/episodes" <<'PY'
import os, sys
rows = [l.rstrip("\n").split("\t") for l in open(sys.argv[1])][1:]
missing = [r[0] for r in rows if not os.path.exists(os.path.join(sys.argv[2], r[0], ".complete"))]
if missing:
    raise SystemExit(f"FATAL: {len(missing)} episodes incomplete: {missing[:5]}")
print(f"episodes_complete={len(rows)}")
PY
du -sb "$DL" | awk '{print "download_bytes=" $1}'
echo "[$(date -Is)] download done id=$ID"
