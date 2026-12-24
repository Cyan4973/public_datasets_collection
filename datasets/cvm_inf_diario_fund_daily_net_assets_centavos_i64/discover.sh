#!/usr/bin/env bash
# Documentation of how resources.tsv was pinned (not part of the
# download/build/verify path). For every frozen monthly Informe Diario zip
# 2021-01..2025-12 it does one HEAD (size, ETag, Last-Modified) and one 1 KiB
# suffix-range GET (ZIP central directory: member name, method, CRC-32,
# compressed/uncompressed sizes) and writes a TSV to stdout.
#
# Why 2021-01..2025-12: the CKAN dataset notes say the portal re-publishes the
# last twelve months (M daily, M-1 daily, M-2..M-11 weekly); older files are
# "nao sujeitos a politica de atualizacao" (not subject to the update policy).
# At authoring (2026-12-24) M-11 = 2026-01, so 2025-12 is the newest frozen
# month. HIST/ (annual 2000-2020 zips) is deliberately not used.
set -euo pipefail
BASE="https://dados.cvm.gov.br/dados/FI/DOC/INF_DIARIO/DADOS"
RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
printf 'month\turl\tsize_bytes\tetag\tlast_modified\tmember\tmethod\tcrc32\tcompressed_size\tuncompressed_size\n'
for y in 2021 2022 2023 2024 2025; do
  for m in 01 02 03 04 05 06 07 08 09 10 11 12; do
    ym="$y$m"
    url="$BASE/inf_diario_fi_$ym.zip"
    curl -sS -fL --max-time 60 -I "$url" -o "$TMP/h"
    size="$(tr -d '\r' < "$TMP/h" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
    etag="$(tr -d '\r' < "$TMP/h" | awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}' | tr -d '"')"
    lm="$(tr -d '\r' < "$TMP/h" | awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}')"
    curl -sS -fL --max-time 60 -r -1024 "$url" -o "$TMP/t"
    cd_facts="$(python3 -I "$RECIPE_DIR/scripts/zip_tail.py" "$TMP/t" "$size")"
    printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$ym" "$url" "$size" "$etag" "$lm" "$cd_facts"
  done
done
