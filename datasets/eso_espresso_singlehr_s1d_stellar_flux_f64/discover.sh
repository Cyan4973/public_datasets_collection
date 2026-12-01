#!/usr/bin/env bash
# Re-derive the pinned product list (products.tsv) from the ESO TAP ObsCore service and
# per-product FITS header checks. Metadata only: one ~1 MB TAP CSV plus one ~96 KiB
# header range per examined product (about 10 MB in total). No FLUX/ERR data is fetched.
# The committed products.tsv is authoritative for download.sh; rerun this only to audit
# or deliberately refresh the pin (and then update manifest.toml / README.md).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
HELPER="$RECIPE_DIR/scripts/espresso_s1d.py"
CUTOFF="${CUTOFF:-2026-11-30T00:00:00Z}"
OUT="${1:-$RECIPE_DIR/products.tsv}"
TMP="$(mktemp -d /tmp/eso_espresso_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT
UA="openzl-public-datasets-eso-espresso-s1d/1.0"
BASE_URL="https://dataportal.eso.org/dataPortal/file"

python3 -I "$HELPER" selftest >/dev/null

QUERY="SELECT dp_id, obs_creator_did, access_estsize, em_res_power, snr, obs_release_date, t_min, \
target_name, proposal_id, s_ra, s_dec FROM ivoa.ObsCore WHERE obs_collection='ESPRESSO' \
AND dataproduct_type='spectrum' AND em_res_power=140000 AND access_estsize<20000 \
AND obs_release_date < '$CUTOFF'"

curl --fail --silent --show-error --location --max-time 300 --retry 3 --retry-delay 5 -G \
  --user-agent "$UA" \
  --data-urlencode "REQUEST=doQuery" --data-urlencode "LANG=ADQL" \
  --data-urlencode "FORMAT=csv" --data-urlencode "MAXREC=100000" \
  --data-urlencode "QUERY=$QUERY" \
  --output "$TMP/obscore.csv" "https://archive.eso.org/tap_obs/sync"

python3 -I "$HELPER" candidates --cutoff "$CUTOFF" "$TMP/obscore.csv" "$TMP/candidates.tsv"

printf 'dp_id\torigfile\ttarget_name\tproposal_id\tsnr\tobs_release_date\tt_min_mjd\ts_ra\ts_dec\tprocsoft\tpipe_id\tbinning\tdata_start\tfile_bytes\theader_sha256\n' > "$TMP/products.tsv"

done_cluster=""
examined=0
rejected=0
while IFS=$'\t' read -r cluster dp_id origfile target proposal snr rel tmin ra dec; do
  [ "$cluster" = "$done_cluster" ] && continue
  examined=$((examined + 1))
  want=98304
  status=""
  for _try in 1 2 3; do
    hdr_file="$TMP/hdr.bin"
    code="$(curl --fail --silent --show-error --location --retry 5 --retry-delay 5 --retry-all-errors \
      --connect-timeout 30 --speed-limit 1024 --speed-time 120 --user-agent "$UA" \
      --range "0-$((want - 1))" --dump-header "$TMP/hdr.headers" --output "$hdr_file" \
      --write-out '%{http_code}' "$BASE_URL/$dp_id")"
    [ "$code" = "206" ] || { echo "HTTP $code for $dp_id" >&2; exit 1; }
    status="$(python3 -I "$HELPER" header --expect-origfile "$origfile" "$hdr_file")"
    case "$status" in
      MORE*) want="${status#MORE }" ;;
      *) break ;;
    esac
  done
  case "$status" in
    OK*)
      read -r _ ds fbytes procsoft pipe binning <<< "$status"
      total="$(tr -d '\r' < "$TMP/hdr.headers" | awk 'tolower($1)=="content-range:" {print $3}' | tail -n 1)"
      total="${total#*/}"
      if [ "$total" != "$fbytes" ]; then
        echo "skip $dp_id: remote size $total != expected $fbytes" >&2
        rejected=$((rejected + 1))
        continue
      fi
      sha="$(head -c "$ds" "$hdr_file" | sha256sum | cut -d' ' -f1)"
      printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
        "$dp_id" "$origfile" "$target" "$proposal" "$snr" "$rel" "$tmin" "$ra" "$dec" \
        "$procsoft" "$pipe" "$binning" "$ds" "$fbytes" "$sha" >> "$TMP/products.tsv"
      done_cluster="$cluster"
      ;;
    *)
      echo "skip $dp_id ($target): $status" >&2
      rejected=$((rejected + 1))
      ;;
  esac
done < "$TMP/candidates.tsv"

python3 -I - "$TMP/products.tsv" "$OUT" <<'PY'
import csv, sys
src, out = sys.argv[1], sys.argv[2]
with open(src, newline="", encoding="utf-8") as fh:
    reader = csv.reader(fh, delimiter="\t")
    header = next(reader)
    rows = sorted(reader, key=lambda r: r[0])
if len(rows) < 20 or len({r[0] for r in rows}) != len(rows):
    raise SystemExit(f"unexpected product list: {len(rows)} rows")
with open(out, "w", encoding="utf-8") as fh:
    fh.write("\t".join(header) + "\n")
    for r in rows:
        fh.write("\t".join(r) + "\n")
print(f"products={len(rows)} out={out}")
PY
echo "examined=$examined rejected=$rejected"
