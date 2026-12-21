#!/usr/bin/env bash
# Fetch the single pinned basis_set_exchange 0.12 wheel from PyPI (it ships the
# curated BSE JSON data directory and the BSD-3-Clause LICENSE) and validate it.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="molssi_bse_gaussian_basis_exponents_coefficients_f64"
WHEEL_NAME="basis_set_exchange-0.12-py3-none-any.whl"
WHEEL_URL="https://files.pythonhosted.org/packages/9a/64/6e8f5d1bd239ea91c0e8658b77183249cfe5106c97142711d168dbd04376/basis_set_exchange-0.12-py3-none-any.whl"
EXPECTED_BYTES=40139376
EXPECTED_SHA256="8d20ea9075fa100bff28f7562333c1fc75c9723215ba4d498e05e6fa8e1594a8"
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
UA="openzl-public-datasets-bse/1.0"

mkdir -p "$DOWNLOAD_DIR" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID"

wheel="$DOWNLOAD_DIR/$WHEEL_NAME"
if [ "${FORCE_DOWNLOAD:-0}" = "1" ]; then
  rm -f "$wheel" "$wheel.part"
fi
if [ -s "$wheel" ]; then
  echo "cache_hit path=$wheel"
else
  echo "downloading url=$WHEEL_URL expected_bytes=$EXPECTED_BYTES"
  curl --fail --location --continue-at - \
    --retry 10 --retry-delay 5 --retry-all-errors \
    --speed-limit 1024 --speed-time 120 \
    --user-agent "$UA" --output "$wheel.part" "$WHEEL_URL"
  mv "$wheel.part" "$wheel"
fi

actual_bytes="$(wc -c < "$wheel" | tr -d ' ')"
if [ "$actual_bytes" != "$EXPECTED_BYTES" ]; then
  echo "FATAL: wheel size mismatch expected=$EXPECTED_BYTES actual=$actual_bytes" >&2
  mv "$wheel" "$wheel.rejected"
  exit 1
fi
printf '%s  %s\n' "$EXPECTED_SHA256" "$wheel" | sha256sum --check --status || {
  echo "FATAL: wheel sha256 mismatch" >&2
  mv "$wheel" "$wheel.rejected"
  exit 1
}

# Semantic validation: zip integrity, version, license grant, data schema.
python3 -I - "$wheel" <<'PY'
import json
import sys
import zipfile

path = sys.argv[1]
with zipfile.ZipFile(path) as zf:
    bad = zf.testzip()
    if bad is not None:
        raise SystemExit(f"corrupt zip member: {bad}")
    names = set(zf.namelist())
    meta_txt = zf.read("basis_set_exchange-0.12.dist-info/METADATA").decode("utf-8")
    if "\nVersion: 0.12\n" not in meta_txt or "Name: basis_set_exchange" not in meta_txt.replace("-", "_"):
        raise SystemExit("dist-info METADATA does not identify basis_set_exchange 0.12")
    lic = " ".join(zf.read("basis_set_exchange-0.12.dist-info/licenses/LICENSE").decode("utf-8").split())
    for needle in ("The Molecular Sciences Software Institute",
                   "Redistribution and use in source and binary forms, with or without modification, are permitted"):
        if needle not in lic:
            raise SystemExit(f"LICENSE text missing expected BSD-3 clause: {needle!r}")
    bse_meta = json.loads(zf.read("basis_set_exchange/data/METADATA.json"))
    roles = [v.get("role") for v in bse_meta.values()]
    n_orbital = sum(1 for r in roles if r == "orbital")
    if len(bse_meta) < 700 or n_orbital < 600:
        raise SystemExit(f"unexpected METADATA.json scope: {len(bse_meta)} sets, {n_orbital} orbital")
    probe = json.loads(zf.read("basis_set_exchange/data/dunning/cc-pVTZ.1.json"))
    if probe["molssi_bse_schema"]["schema_type"] != "component" or "electron_shells" not in probe["elements"]["1"]:
        raise SystemExit("probe component has unexpected schema")
    n_json = sum(1 for n in names if n.startswith("basis_set_exchange/data/") and n.endswith(".json"))
print(f"wheel_validation=ok basis_sets={len(bse_meta)} orbital={n_orbital} data_json_members={n_json} license=BSD-3-Clause")
PY

echo "wheel_ok bytes=$actual_bytes sha256=$EXPECTED_SHA256"
echo "[$(date -Is)] download done dataset=$DATASET_ID"
