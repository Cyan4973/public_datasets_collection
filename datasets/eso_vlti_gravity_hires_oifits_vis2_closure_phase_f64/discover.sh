#!/usr/bin/env bash
# Re-derive the pinned product list (products.tsv) from the ESO TAP ObsCore service.
# This is a metadata-only query (about 300 KB of CSV); it does not fetch any FITS data.
# The committed products.tsv is authoritative for download.sh; rerun this only to audit
# or deliberately refresh the pin (and then update manifest.toml / README.md).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CUTOFF="${CUTOFF:-2026-11-30T00:00:00Z}"
OUT="${1:-$RECIPE_DIR/products.tsv}"
TMP="$(mktemp -d /tmp/eso_gravity_discover.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

QUERY="SELECT dp_id, obs_creator_did, access_estsize, em_res_power, dataproduct_subtype, \
facility_name, obs_release_date, t_min, target_name, proposal_id \
FROM ivoa.ObsCore WHERE instrument_name='GRAVITY' AND dataproduct_type='visibility' \
AND em_res_power > 4133 AND em_res_power < 4134 AND dataproduct_subtype='calibrated' \
AND obs_creator_did LIKE '%GR_SVCS_%_SINGLE_HI_COMB.fits' AND obs_release_date < '$CUTOFF'"

curl --fail --silent --show-error --location --max-time 300 --retry 3 --retry-delay 5 -G \
  --data-urlencode "REQUEST=doQuery" --data-urlencode "LANG=ADQL" \
  --data-urlencode "FORMAT=csv" --data-urlencode "MAXREC=100000" \
  --data-urlencode "QUERY=$QUERY" \
  --output "$TMP/obscore.csv" "https://archive.eso.org/tap_obs/sync"

python3 -I - "$TMP/obscore.csv" "$OUT" "$CUTOFF" <<'PY'
import csv
import re
import sys

src, out, cutoff = sys.argv[1], sys.argv[2], sys.argv[3]
name_re = re.compile(r"^GR_SVCS_\d+_\d{4}-\d\d-\d\dT[\d:.]+_[AU]1234_SINGLE_HI_COMB\.fits$")
rows = []
with open(src, newline="", encoding="utf-8") as handle:
    for row in csv.DictReader(handle):
        origfile = row["obs_creator_did"].rsplit("?", 1)[-1]
        if not name_re.match(origfile):
            continue
        if not row["dp_id"].startswith("ADP."):
            continue
        if not (4133.0 < float(row["em_res_power"]) < 4134.0):
            continue
        if row["dataproduct_subtype"] != "calibrated" or row["obs_release_date"] >= cutoff:
            continue
        rows.append(
            (
                row["dp_id"],
                origfile,
                row["access_estsize"],
                row["facility_name"],
                row["obs_release_date"],
                row["t_min"],
                " ".join(row["target_name"].replace("\t", " ").split()),
                row["proposal_id"],
            )
        )
rows.sort()
if len(rows) < 100 or len({r[0] for r in rows}) != len(rows) or len({r[1] for r in rows}) != len(rows):
    raise SystemExit(f"unexpected product list: {len(rows)} rows")
with open(out, "w", encoding="utf-8") as handle:
    handle.write("dp_id\torigfile\taccess_estsize_kb\tfacility_name\tobs_release_date\tt_min_mjd\ttarget_name\tproposal_id\n")
    for row in rows:
        handle.write("\t".join(row) + "\n")
print(f"products={len(rows)} estsize_kb_total={sum(int(r[2]) for r in rows)} out={out}")
PY
