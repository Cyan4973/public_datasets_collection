#!/usr/bin/env bash
# Fetch the pinned Mutopia pieces listed in sources.tsv: for every piece its
# .rdf metadata file (exact size + SHA-256 pinned) and its MIDI resource (the
# single .mid, or the -mids.zip with one .mid per movement; exact size pinned,
# SHA-256 pinned when the midi_sha256 column is filled).
# Files are tiny, so they are fetched in paced batches of 25 URLs per curl
# invocation (connection reuse); every file is then validated individually
# and invalid ones are re-fetched.  Re-runs keep valid files.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="mutopia_lilypond_midi_event_delta_ticks_u16"
DL="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
SOURCES="$RECIPE_DIR/sources.tsv"
PREFIX="https://www.mutopiaproject.org/ftp/"
UA="openzl-public-datasets-mutopia-download/1.0"

mkdir -p "$DL/rdf" "$DL/midi" "$DL/tmp" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# Legal page liveness (licence evidence), small.
curl -fsSL --retry 5 --retry-delay 5 --max-time 60 -A "$UA" \
  -o "$DL/legal.html" "https://www.mutopiaproject.org/legal.html"
grep -q "Creative Commons" "$DL/legal.html" || { echo "legal.html lacks licence text" >&2; exit 1; }

# Job list: kind \t target \t url \t size \t sha256 ("-" = not pinned) \t mutopia_id
JOBS="$DL/tmp/jobs.tsv"
python3 -I - "$SOURCES" "$PREFIX" > "$JOBS" <<'EOF'
import sys
src, prefix = sys.argv[1], sys.argv[2]
lines = open(src, encoding="utf-8").read().splitlines()
cols = lines[0].split("\t")
need = ["mutopia_id", "kind", "size_bytes", "url", "rdf_size", "rdf_sha256", "rdf_url"]
for c in need:
    if c not in cols:
        sys.exit("sources.tsv lacks column " + c)
ids = []
for l in lines[1:]:
    if not l.strip():
        continue
    r = dict(zip(cols, l.split("\t")))
    pid = int(r["mutopia_id"]); ids.append(pid)
    for u in (r["url"], r["rdf_url"]):
        if not u.startswith(prefix) or any(ch in u for ch in "\t\n\" "):
            sys.exit("unexpected url %r" % u)
    if r["kind"] == "mid":
        assert r["url"].endswith(".mid"), r["url"]
        tgt = "midi/%d.mid" % pid
    elif r["kind"] == "zip":
        assert r["url"].endswith("-mids.zip"), r["url"]
        tgt = "midi/%d-mids.zip" % pid
    else:
        sys.exit("bad kind " + r["kind"])
    print("rdf\trdf/%d.rdf\t%s\t%s\t%s\t%d" % (pid, r["rdf_url"], r["rdf_size"], r["rdf_sha256"], pid))
    print("%s\t%s\t%s\t%s\t%s\t%d" % (r["kind"], tgt, r["url"], r["size_bytes"], r.get("midi_sha256") or "-", pid))
if ids != sorted(set(ids)):
    sys.exit("sources.tsv not sorted by unique mutopia_id")
EOF
expected_files="$(wc -l < "$JOBS")"
expected_bytes="$(awk -F'\t' '{s+=$4} END {printf "%d", s}' "$JOBS")"
echo "pinned pieces=$((expected_files / 2)) files=$expected_files bytes=$expected_bytes"

valid() { # kind target size sha
  local kind="$1" f="$DL/$2" size="$3" sha="$4"
  [[ -f "$f" ]] || return 1
  [[ "$(stat -c %s "$f")" == "$size" ]] || return 1
  if [[ "$sha" != "-" ]]; then
    [[ "$(sha256sum "$f" | awk '{print $1}')" == "$sha" ]] || return 1
  fi
  case "$kind" in
    rdf) grep -q '<mp:licence>' "$f" || return 1 ;;
    mid) [[ "$(head -c 4 "$f")" == "MThd" ]] || return 1 ;;
    zip) python3 -I - "$f" <<'EOF' || return 1
import sys, zipfile
z = zipfile.ZipFile(sys.argv[1])
if z.testzip() is not None:
    sys.exit(1)
mids = [n for n in z.namelist() if n.lower().endswith((".mid", ".midi"))]
if not mids or any(z.read(n)[:4] != b"MThd" for n in mids):
    sys.exit(1)
EOF
    ;;
  esac
  return 0
}

for pass in 1 2 3 4 5; do
  TODO="$DL/tmp/todo.tsv"
  : > "$TODO"
  while IFS=$'\t' read -r kind target url size sha pid; do
    valid "$kind" "$target" "$size" "$sha" || printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$kind" "$target" "$url" "$size" "$sha" "$pid" >> "$TODO"
  done < "$JOBS"
  ntodo="$(wc -l < "$TODO")"
  echo "[$(date -Is)] pass=$pass files_to_fetch=$ntodo"
  [[ "$ntodo" == 0 ]] && break
  split -l 25 -d -a 4 "$TODO" "$DL/tmp/batch."
  done_batches=0
  for b in "$DL"/tmp/batch.*; do
    cfg="$b.curlcfg"
    : > "$cfg"
    while IFS=$'\t' read -r kind target url size sha pid; do
      rm -f "$DL/$target"
      printf 'url = "%s"\noutput = "%s.part"\n' "$url" "$DL/$target" >> "$cfg"
    done < "$b"
    curl --globoff --fail --silent --show-error --location \
      --retry 5 --retry-delay 5 --retry-all-errors \
      --speed-limit 512 --speed-time 120 \
      --user-agent "$UA" -K "$cfg" || echo "curl batch $(basename "$b") returned non-zero; validating"
    while IFS=$'\t' read -r kind target url size sha pid; do
      [[ -f "$DL/$target.part" ]] && mv "$DL/$target.part" "$DL/$target"
    done < "$b"
    rm -f "$b" "$cfg"
    done_batches=$((done_batches + 1))
    (( done_batches % 20 == 0 )) && echo "[$(date -Is)] pass=$pass batches_done=$done_batches"
    sleep 1
  done
done

count=0; bytes=0; bad=0
while IFS=$'\t' read -r kind target url size sha pid; do
  if valid "$kind" "$target" "$size" "$sha"; then
    count=$((count + 1)); bytes=$((bytes + size))
  else
    echo "INVALID after retries: $target ($url, expected size $size)" >&2
    bad=$((bad + 1))
  fi
done < "$JOBS"
[[ "$bad" == 0 ]] || { echo "$bad files failed validation" >&2; exit 1; }
[[ "$count" == "$expected_files" && "$bytes" == "$expected_bytes" ]] || { echo "count/bytes mismatch" >&2; exit 1; }

# Record SHA-256 of every fetched file (durable evidence; MIDI hashes are also
# pinned in the sources.tsv midi_sha256 column and enforced by valid()).
( cd "$DL" && find rdf midi -type f ! -name '*.part' | LC_ALL=C sort | xargs sha256sum ) > "$DL/sha256.lock"
rm -rf "$DL/tmp"
echo "[$(date -Is)] download done dataset=$DATASET_ID files=$count bytes=$bytes"
