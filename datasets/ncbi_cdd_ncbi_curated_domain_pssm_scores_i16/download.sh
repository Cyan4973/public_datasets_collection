#!/usr/bin/env bash
# Fetch the NCBI CDD v3.22 NCBI-curated (scope C) preformatted little-endian
# RPS-BLAST database plus the cddid.tbl model table and cdd.info release card.
# Only these three resources are fetched; cdd.tar.gz (5.6 GB) is NOT needed.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="ncbi_cdd_ncbi_curated_domain_pssm_scores_i16"
BASE_URL="https://ftp.ncbi.nlm.nih.gov/pub/mmdb/cdd"
TAR_URL="$BASE_URL/little_endian/Cdd_NCBI_LE.tar.gz"
CDDID_URL="$BASE_URL/cddid.tbl.gz"
INFO_URL="$BASE_URL/cdd.info"
EXPECTED_TAR_BYTES=567444864
EXPECTED_TAR_LAST_MODIFIED="Tue, 27 Oct 2026 17:10:24 GMT"
# NCBI publishes no checksum for the tarball; the SHA-256 below was observed on
# the first full download (2026-12-22) and is pinned together with size,
# Last-Modified, full gzip and tar-structure validation.
EXPECTED_TAR_SHA256="${CDD_TAR_SHA256:-51cbd142c320e29787d63ec782b9286ac6d9e69b6ecb3129d24e55e782153f1d}"
EXPECTED_CDDID_BYTES=8921546
EXPECTED_CDDID_SHA256="8d6390e0e20e2ca1eae226e9d792d02bf1c9847ec342add15b3339012aa8819f"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-ncbi-cdd-pssm/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

# 1. cdd.info: release identity (content check; the file is re-touched upstream)
curl --fail --silent --show-error --location --retry 5 --retry-delay 2 --retry-all-errors \
  --max-time 120 --max-filesize 100000 --user-agent "$UA" \
  --output "$DOWNLOAD_DIR/cdd.info.part" "$INFO_URL"
mv "$DOWNLOAD_DIR/cdd.info.part" "$DOWNLOAD_DIR/cdd.info"
grep -q '^cdd version 3\.22$' "$DOWNLOAD_DIR/cdd.info" || { echo "FATAL: cdd.info is not CDD v3.22" >&2; exit 1; }
grep -q '^21403 models curated by NCBI/CDD$' "$DOWNLOAD_DIR/cdd.info" || { echo "FATAL: cdd.info NCBI-curated model count changed" >&2; exit 1; }
echo "cdd_info_ok=1"; cat "$DOWNLOAD_DIR/cdd.info"

# 2. cddid.tbl.gz: model table (PSSM-Id, accession, short name, description, length)
cddid="$DOWNLOAD_DIR/cddid.tbl.gz"
if [ ! -s "$cddid" ] || ! printf '%s  %s\n' "$EXPECTED_CDDID_SHA256" "$cddid" | sha256sum --check --status; then
  rm -f "$cddid" "$cddid.part"
  curl --fail --silent --show-error --location --retry 5 --retry-delay 2 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 --user-agent "$UA" --output "$cddid.part" "$CDDID_URL"
  mv "$cddid.part" "$cddid"
fi
[ "$(wc -c < "$cddid" | tr -d ' ')" = "$EXPECTED_CDDID_BYTES" ] || { echo "FATAL: cddid.tbl.gz size mismatch" >&2; exit 1; }
printf '%s  %s\n' "$EXPECTED_CDDID_SHA256" "$cddid" | sha256sum --check --status || { echo "FATAL: cddid.tbl.gz SHA-256 mismatch" >&2; exit 1; }
gzip -t "$cddid"
echo "cddid_ok=1 bytes=$EXPECTED_CDDID_BYTES sha256=$EXPECTED_CDDID_SHA256"

# 3. Cdd_NCBI_LE.tar.gz (resumable)
tarball="$DOWNLOAD_DIR/Cdd_NCBI_LE.tar.gz"
have_bytes=0
[ -s "$tarball" ] && have_bytes="$(wc -c < "$tarball" | tr -d ' ')"
if [ "$have_bytes" = "$EXPECTED_TAR_BYTES" ]; then
  echo "cache_hit path=$tarball"
else
  rm -f "$tarball"
  head_out="$(curl --fail --silent --show-error --location --head --max-time 60 --user-agent "$UA" "$TAR_URL" | tr -d '\r')"
  remote_len="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
  remote_lm="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="last-modified:"{sub(/^[^:]*: */,""); v=$0} END{print v}')"
  echo "remote content_length=$remote_len last_modified=$remote_lm"
  if [ "$remote_len" != "$EXPECTED_TAR_BYTES" ] || [ "$remote_lm" != "$EXPECTED_TAR_LAST_MODIFIED" ]; then
    echo "FATAL: upstream Cdd_NCBI_LE.tar.gz changed (expected $EXPECTED_TAR_BYTES bytes, $EXPECTED_TAR_LAST_MODIFIED)" >&2
    exit 1
  fi
  echo "downloading url=$TAR_URL expected_bytes=$EXPECTED_TAR_BYTES"
  curl --fail --location --continue-at - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$tarball.part" "$TAR_URL"
  mv "$tarball.part" "$tarball"
fi
actual="$(wc -c < "$tarball" | tr -d ' ')"
[ "$actual" = "$EXPECTED_TAR_BYTES" ] || { echo "FATAL: tarball size $actual != $EXPECTED_TAR_BYTES" >&2; exit 1; }
gzip -t "$tarball" || { echo "FATAL: tarball gzip integrity failure" >&2; exit 1; }
tar_sha="$(sha256sum "$tarball" | awk '{print $1}')"
echo "$tar_sha  Cdd_NCBI_LE.tar.gz" > "$DOWNLOAD_DIR/Cdd_NCBI_LE.tar.gz.sha256"
echo "tarball_sha256=$tar_sha"
if [ -n "$EXPECTED_TAR_SHA256" ] && [ "$tar_sha" != "$EXPECTED_TAR_SHA256" ]; then
  echo "FATAL: tarball SHA-256 mismatch" >&2; exit 1
fi

# Semantic check: contiguous Cdd_NCBI.NN volumes, each with .rps/.pin/.phr/.aux,
# RPS magic 0x1e17 (28-letter alphabet), BLAST db v4/v5 protein index.
python3 -I - "$tarball" <<'PY'
import re, struct, sys, tarfile, collections
exts = collections.defaultdict(dict)
alias = None
with tarfile.open(sys.argv[1], mode="r|gz") as tf:
    for m in tf:
        if re.match(r"^(?:\./)?Cdd_NCBI\.pal$", m.name):
            # BLAST alias file listing the volumes and total sequence count
            alias = tf.extractfile(m).read(65536).decode("ascii")
            continue
        g = re.match(r"^(?:\./)?Cdd_NCBI\.(\d{2})\.([a-z]+)$", m.name)
        if not g:
            raise SystemExit(f"unexpected member {m.name!r}")
        vol, ext = g.groups()
        head = b""
        if ext in ("rps", "pin"):
            head = tf.extractfile(m).read(16)
        exts[vol][ext] = (m.size, head)
vols = sorted(exts)
if not vols or vols != [f"{i:02d}" for i in range(len(vols))]:
    raise SystemExit(f"bad volume set {vols}")
total = 0
for v in vols:
    for need in ("rps", "pin", "phr", "aux"):
        if need not in exts[v]:
            raise SystemExit(f"volume {v} lacks .{need}")
    size, head = exts[v]["rps"]
    magic, nprof = struct.unpack("<ii", head[:8])
    if magic != 0x1E17 or nprof <= 0:
        raise SystemExit(f"volume {v}: bad RPS header magic={magic:#x} n={nprof}")
    ver, typ = struct.unpack(">ii", exts[v]["pin"][1][:8])
    if ver not in (4, 5) or typ != 1:
        raise SystemExit(f"volume {v}: bad .pin version/type {ver}/{typ}")
    total += nprof
    print(f"volume={v} profiles={nprof} rps_bytes={size}")
if alias is None:
    raise SystemExit("missing alias file Cdd_NCBI.pal")
dblist = re.search(r"^DBLIST\s+(.*)$", alias, re.M)
nseq = re.search(r"^NSEQ\s+(\d+)\s*$", alias, re.M)
if not dblist or not nseq:
    raise SystemExit("alias file lacks DBLIST/NSEQ")
listed = re.findall(r'"?(Cdd_NCBI\.\d{2})"?', dblist.group(1))
if listed != [f"Cdd_NCBI.{v}" for v in vols]:
    raise SystemExit(f"alias DBLIST {listed} != archive volumes {vols}")
if int(nseq.group(1)) != total or total != 21403:
    raise SystemExit(f"alias NSEQ={nseq.group(1)} vs rps profiles={total} vs cdd.info 21403")
print(f"alias_ok=1 dblist={len(listed)} nseq={nseq.group(1)}")
print(f"tar_structure_ok=1 volumes={len(vols)} profiles={total}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID"
