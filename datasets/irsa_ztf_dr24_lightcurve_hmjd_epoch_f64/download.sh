#!/usr/bin/env bash
# Download the pinned inputs of irsa_ztf_dr24_lightcurve_hmjd_epoch_f64:
#   * license / attribution evidence: IRSA "Terms of Use of Data Hosted by IRSA" (public data
#     are CC0), the AWS Open Data registry entry ztf.yaml (License: that IRSA page, for the
#     ZTF DR24 lightcurves), and the IRSA ZTF mission page (acknowledgement text)
#   * the ZTF DR24 lightcurve release README.txt and checksum.md5 (file list + whole-file MD5s;
#     15.8 MB), used to confirm that every pinned file is still part of the same release
#   * for each of the 50 pinned lightcurve Parquet files in resources.tsv (one field / CCD /
#     quadrant / filter each):
#       - the parquet footer (HTTP range: last footer_len+8 bytes), checked against the pinned
#         SHA-256
#       - only the hmjd column chunk, HTTP range [start, start+total_compressed_size) derived
#         from the footer
#     The files (0.5-150 MB each) are never fetched whole. Every range response must carry the
#     pinned ETag and total object size (Content-Range), so a rewritten upstream object is
#     rejected. Each file is then fully decoded and validated (scripts/ztf.py check: the page
#     walk consumes the chunk exactly, the lightcurve count equals the footer row count, every
#     value is finite, inside HMJD 58000-61500, on the 1e-5-day lattice, and min/max equal the
#     footer statistics) before it is marked complete.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="irsa_ztf_dr24_lightcurve_hmjd_epoch_f64"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
RESOURCES_TSV="$RECIPE_DIR/resources.tsv"
BASE="https://irsa.ipac.caltech.edu/data/ZTF/lc/lc_dr24"
TERMS_URL="https://irsa.ipac.caltech.edu/data_use_terms.html"
REGISTRY_URL="https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/ztf.yaml"
MISSION_URL="https://irsa.ipac.caltech.edu/Missions/ztf.html"
UA="openzl-public-datasets-ztf/1.0"
PY="python3 -I -B $RECIPE_DIR/scripts/ztf.py"

mkdir -p "$DOWNLOAD_DIR/license" "$DOWNLOAD_DIR/meta" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

python3 -I -B "$RECIPE_DIR/scripts/selftest_ztfpq.py"

# ---- small files: license evidence, release README and checksum list ---------------
fetch_small() {  # url dest max_bytes
  rm -f "$2.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --max-filesize "$3" --user-agent "$UA" --output "$2.part" "$1"
  mv "$2.part" "$2"
}
TERMS="$DOWNLOAD_DIR/license/irsa_data_use_terms.html"
REGISTRY="$DOWNLOAD_DIR/license/aws_open_data_registry_ztf.yaml"
MISSION="$DOWNLOAD_DIR/license/irsa_missions_ztf.html"
README="$DOWNLOAD_DIR/meta/lc_dr24_README.txt"
CHECKSUMS="$DOWNLOAD_DIR/meta/lc_dr24_checksum.md5"
fetch_small "$TERMS_URL" "$TERMS" 2000000
fetch_small "$REGISTRY_URL" "$REGISTRY" 2000000
fetch_small "$MISSION_URL" "$MISSION" 2000000
fetch_small "$BASE/README.txt" "$README" 2000000
fetch_small "$BASE/checksum.md5" "$CHECKSUMS" 40000000
python3 -I - "$TERMS" "$REGISTRY" "$MISSION" "$README" "$CHECKSUMS" "$RESOURCES_TSV" <<'PY'
import html, re, sys
terms, registry, mission, readme, checksums, res = sys.argv[1:7]

def flat(path):
    t = open(path, encoding="utf-8", errors="replace").read()
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return re.sub(r"\s+([.,])", r"\1", " ".join(t.split()))

t = flat(terms)
for n in ("Most data served by IRSA are public, with no usage restrictions, and fall under a CC0 license",
          "This license is conveyed with the data when it is shared with a third party",
          "These data can be used freely, without requesting permission, for either commercial or non-commercial purposes"):
    if n not in t:
        raise SystemExit(f"IRSA terms page no longer contains {n!r}")
# the only copyrighted exceptions IRSA lists must still be Euclid and DSS (not ZTF)
cr = t.split("Copyrighted Data", 2)[-1].split("Acknowledgments & Citations")[0]
if "ZTF" in cr or "Zwicky" in cr:
    raise SystemExit("IRSA terms page now lists ZTF among copyrighted data")
y = open(registry, encoding="utf-8").read()
for n in ("Name: 'Zwicky Transient Facility (ZTF)'", "License: https://irsa.ipac.caltech.edu/data_use_terms.html",
          "10.26131/IRSA598", "AccountRequired: False"):
    if n not in y:
        raise SystemExit(f"AWS registry ztf.yaml no longer contains {n!r}")
mt = flat(mission)
for n in ("Supported by the National Science Foundation", "Data Release 24"):
    if n not in mt:
        raise SystemExit(f"IRSA ZTF mission page no longer contains {n!r}")
r = " ".join(open(readme, encoding="utf-8").read().split())
for n in ("ZTF DR24 lightcurves in parquet format", "187,936 parquet files",
          "one for each field / chip / quadrant / filter combination"):
    if n not in r:
        raise SystemExit(f"lc_dr24 README.txt lacks {n!r}")
md5 = {}
for line in open(checksums, encoding="utf-8"):
    h, _, name = line.rstrip("\n").partition("  ")
    md5[name.strip().removeprefix("./")] = h
if len(md5) != 187936:
    raise SystemExit(f"checksum.md5 lists {len(md5)} files, expected 187,936")
n = 0
for line in open(res):
    if line.startswith("#") or not line.strip():
        continue
    f = line.rstrip("\n").split("\t")
    if md5.get(f[0]) != f[3]:
        raise SystemExit(f"{f[0]}: checksum.md5 entry {md5.get(f[0])} != pinned {f[3]} (release changed)")
    n += 1
print(f"license_validation=ok spdx=CC0-1.0 release_validation=ok pinned_files={n}")
PY

# ---- ranged GET with ETag / object-size pinning ------------------------------------
range_get() {  # url range dest expected_len etag object_size
  local url="$1" rng="$2" dest="$3" len="$4" etag="$5" osize="$6" hdr="$3.hdr"
  rm -f "$dest.part" "$hdr"
  curl --fail --silent --show-error --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --max-filesize $((len + 1)) \
    --range "$rng" --user-agent "$UA" --dump-header "$hdr" --output "$dest.part" "$url"
  local got_etag got_total got_len
  got_etag="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="etag:"{print $2}' | tail -n 1 | tr -d '"')"
  got_total="$(tr -d '\r' < "$hdr" | awk 'tolower($1)=="content-range:"{print $3}' | tail -n 1 | sed 's#.*/##')"
  got_len="$(wc -c < "$dest.part")"
  rm -f "$hdr"
  if [ "$got_etag" != "$etag" ]; then
    echo "ERROR: $url ETag '$got_etag' != pinned '$etag'"; rm -f "$dest.part"; return 1
  fi
  if [ "$got_total" != "$osize" ]; then
    echo "ERROR: $url object size '$got_total' != pinned '$osize'"; rm -f "$dest.part"; return 1
  fi
  if [ "$got_len" != "$len" ]; then
    echo "ERROR: $url range $rng returned $got_len bytes, expected $len"; rm -f "$dest.part"; return 1
  fi
  mv "$dest.part" "$dest"
}

# ---- per-file footer + hmjd column chunk -------------------------------------------
files=0
bytes=0
while IFS=$'\t' read -r path size etag md5 flen fsha nrows cstart clen cunc nvals smin smax; do
  case "$path" in ''|'#'*) continue ;; esac
  files=$((files + 1))
  bytes=$((bytes + clen + flen + 8))
  tag="$(basename "$path" _dr24.parquet)"
  fdir="$DOWNLOAD_DIR/$tag"
  mark="$fdir/.complete"
  stamp="$path $etag $fsha $cstart $clen"
  if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then rm -rf "$fdir"; fi
  if [ -f "$mark" ] && [ "$(cat "$mark")" = "$stamp" ]; then
    echo "cache_hit $tag"
    continue
  fi
  rm -f "$mark"
  mkdir -p "$fdir"
  url="$BASE/$path"
  footer="$fdir/footer.bin"
  if [ ! -f "$footer" ] || [ "$(sha256sum "$footer" | cut -d' ' -f1)" != "$fsha" ]; then
    range_get "$url" "$((size - flen - 8))-$((size - 1))" "$footer" "$((flen + 8))" "$etag" "$size"
  fi
  if [ "$(sha256sum "$footer" | cut -d' ' -f1)" != "$fsha" ]; then
    echo "ERROR: $tag footer sha256 differs from pinned $fsha"; rm -f "$footer"; exit 1
  fi
  IFS=$'\t' read -r start end len <<< "$($PY plan "$RESOURCES_TSV" "$DOWNLOAD_DIR" "$tag")"
  chunk="$fdir/hmjd.chunk.bin"
  if [ ! -f "$chunk" ] || [ "$(wc -c < "$chunk")" != "$len" ]; then
    range_get "$url" "$start-$end" "$chunk" "$len" "$etag" "$size"
  fi
  if ! $PY check "$RESOURCES_TSV" "$DOWNLOAD_DIR" "$tag"; then
    echo "ERROR: $tag failed decode validation; removing its column chunk"
    rm -f "$chunk"
    exit 1
  fi
  echo "$stamp" > "$mark"
  echo "[$(date -Is)] $tag chunk_bytes=$len"
done < "$RESOURCES_TSV"

echo "[$(date -Is)] download done dataset=$DATASET_ID files=$files pinned_range_bytes=$bytes"
