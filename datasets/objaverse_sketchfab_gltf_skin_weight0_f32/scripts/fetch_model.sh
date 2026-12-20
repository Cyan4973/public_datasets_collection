#!/usr/bin/env bash
# Fetch the GLB header and the WEIGHTS_0 byte spans of ONE Objaverse object.
# Called by download.sh (in parallel through xargs) as:
#   fetch_model.sh <shard> <uid>
# Environment: OBJ_BASE_URL, OBJ_DL, OBJ_SCRIPTS, OBJ_UA, optional OBJ_PIN_FILE.
#
# One Hugging Face "resolve" request (HEAD) per object gives the pinned
# object's size (x-linked-size), its LFS sha256 (x-linked-etag) and a signed
# CDN URL; every range GET then goes to that CDN URL, so the resolver rate
# limit (3000 requests / 300 s per IP) is touched once per object. 429
# answers back off and retry. A 403 from the CDN (expired signature)
# re-resolves. Whole .glb files are never fetched.
#
# Writes $OBJ_DL/status/<uid>.tsv last, so an object with a status file is
# complete and skipped on re-runs; partial headers/spans are re-validated.
set -euo pipefail
shard="$1"; uid="$2"
[[ "$uid" =~ ^([0-9a-f]{32}|[0-9A-Za-z]{20,31})$ ]] || { echo "bad uid $uid" >&2; exit 1; }
status_file="$OBJ_DL/status/$uid.tsv"
[[ -s "$status_file" ]] && exit 0
hdr_file="$OBJ_DL/headers/$shard/$uid.glbhead"
span_dir="$OBJ_DL/spans/$shard/$uid"
tmp="$OBJ_DL/tmp/$uid"
mkdir -p "$OBJ_DL/headers/$shard" "$tmp" "$OBJ_DL/status"
url="$OBJ_BASE_URL/glbs/$shard/$uid.glb"
LOC=""; SIZE=""; ETAG=""

resolve() {  # sets LOC SIZE ETAG; returns 0 ok, 3 not found, 1 failure
  local attempt code
  for attempt in $(seq 1 12); do
    code="$(curl -sS -I --max-time 60 --user-agent "$OBJ_UA" -D "$tmp/resolve.hdr" -o /dev/null \
      -w '%{http_code} %{redirect_url}' "$url" 2>/dev/null || echo "000 ")"
    case "${code%% *}" in
      302|307)
        LOC="${code#* }"
        SIZE="$(tr -d '\r' < "$tmp/resolve.hdr" | awk -F': ' 'tolower($1)=="x-linked-size"{print $2}')"
        ETAG="$(tr -d '\r"' < "$tmp/resolve.hdr" | awk -F': ' 'tolower($1)=="x-linked-etag"{print $2}')"
        if [[ "$LOC" =~ ^https?:// && "$SIZE" =~ ^[0-9]+$ && "$ETAG" =~ ^[0-9a-f]{64}$ ]]; then return 0; fi
        sleep 5 ;;
      404) return 3 ;;
      429) sleep $((20 * attempt)) ;;
      *) sleep $((3 * attempt)) ;;
    esac
  done
  return 1
}

fetch_range() {  # start end out ; validates 206 + exact Content-Range against SIZE
  local start="$1" end="$2" out="$3" attempt code cr want
  want="bytes $start-$end/$SIZE"
  for attempt in $(seq 1 8); do
    code="$(curl -sS --max-time 900 --speed-limit 1024 --speed-time 60 --user-agent "$OBJ_UA" \
      -r "$start-$end" -D "$out.hdr" -o "$out.part" -w '%{http_code}' "$LOC" 2>/dev/null || echo 000)"
    cr="$(tr -d '\r' < "$out.hdr" 2>/dev/null | awk -F': ' 'tolower($1)=="content-range"{print $2}' | tail -1)"
    if [[ "$code" == 206 && "$cr" == "$want" && "$(stat -c %s "$out.part")" == $((end - start + 1)) ]]; then
      mv "$out.part" "$out"; rm -f "$out.hdr"; return 0
    fi
    rm -f "$out.part" "$out.hdr"
    if [[ "$code" == 403 || "$code" == 400 ]]; then
      resolve || return 1
    elif [[ "$code" == 429 || "$code" == 503 ]]; then
      sleep $((20 * attempt))
    else
      sleep $((3 * attempt))
    fi
  done
  echo "range fetch failed: $uid $start-$end (last code $code, content-range '$cr')" >&2
  return 1
}

finish() {  # status vertices spans
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$shard" "$uid" "${SIZE:-0}" "${ETAG:--}" "$1" "$2" "$3" > "$status_file.part"
  mv "$status_file.part" "$status_file"
  rm -rf "$tmp"
  echo "$shard $uid $1 vertices=$2 spans=$3"
}

rc=0; resolve || rc=$?
sleep "${OBJ_SLEEP:-0.2}"  # throttle: at most a few resolver calls per second overall
if (( rc == 3 )); then finish glb_not_found 0 0; exit 0; fi
(( rc == 0 )) || { echo "resolve failed for $url" >&2; exit 1; }

if [[ -n "${OBJ_PIN_FILE:-}" && -s "${OBJ_PIN_FILE:-}" ]]; then
  pin="$(awk -F'\t' -v u="$uid" '$2==u{print $3" "$4}' "$OBJ_PIN_FILE")"
  if [[ -n "$pin" && "$pin" != "$SIZE $ETAG" ]]; then
    echo "pinned glb changed: $uid pinned '$pin' remote '$SIZE $ETAG'" >&2; exit 1
  fi
fi

# 1) GLB header: first 64 KiB, then the rest of the JSON chunk if longer.
need=""
if [[ -s "$hdr_file" ]]; then
  need="$(python3 -I -B "$OBJ_SCRIPTS/plan_spans.py" need "$hdr_file" 2>/dev/null || true)"
  [[ "$need" == "$(stat -c %s "$hdr_file")" ]] || { rm -f "$hdr_file"; need=""; }
fi
if [[ ! -s "$hdr_file" ]]; then
  first_end=$(( SIZE < 65536 ? SIZE - 1 : 65535 ))
  fetch_range 0 "$first_end" "$tmp/head"
  if ! need="$(python3 -I -B "$OBJ_SCRIPTS/plan_spans.py" need "$tmp/head" 2>/dev/null)"; then
    finish malformed_header 0 0; exit 0
  fi
  got=$((first_end + 1))
  if (( need > got )); then
    fetch_range "$got" $((need - 1)) "$tmp/rest"
    cat "$tmp/rest" >> "$tmp/head"
  fi
  truncate -s "$need" "$tmp/head"
  mv "$tmp/head" "$hdr_file"
fi

# 2) Plan the WEIGHTS_0 spans from the header JSON.
if ! plan="$(python3 -I -B "$OBJ_SCRIPTS/plan_spans.py" plan "$hdr_file" "$SIZE" 2>"$tmp/plan.err")"; then
  echo "$uid: $(cat "$tmp/plan.err")" >&2
  finish malformed_header 0 0; exit 0
fi
read -r status vertices <<< "$(head -1 <<< "$plan")"
if [[ "$status" != ok ]]; then finish "$status" "$vertices" 0; exit 0; fi

# 3) Fetch each accessor span (skip ones already complete).
mkdir -p "$span_dir"
n=0
while read -r acc off len count stride; do
  out="$span_dir/a$acc.bin"
  if [[ ! -f "$out" || "$(stat -c %s "$out")" != "$len" ]]; then
    rm -f "$out"
    fetch_range "$off" $((off + len - 1)) "$out"
  fi
  n=$((n + 1))
done < <(tail -n +2 <<< "$plan")
finish ok "$vertices" "$n"
