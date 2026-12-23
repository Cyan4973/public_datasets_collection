# Sourced by the recipe scripts. Resolves DATA_DIR (relative to the repository
# root unless absolute) and the per-dataset directories.
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATASET_ID="wwpdb_nmr_nef_cyana_noe_distance_upper_limit_f64"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in
  /*) DATA_ROOT="$DATA_DIR" ;;
  *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;;
esac
DOWNLOAD_DIR="$DATA_ROOT/downloads/$DATASET_ID"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
BASE_URL="https://files.wwpdb.org/pub/pdb/data/structures/divided/nmr_chemical_shifts"
UA="openzl-public-datasets-wwpdb-nmr-nef/1.0"
