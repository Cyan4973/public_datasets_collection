#!/usr/bin/env bash
# Regenerate resources.tsv (the pins used by download.sh) with metadata-only
# requests: one HEAD per yearly file (Content-Length, Last-Modified, ETag),
# the 65-byte upstream .hash file (sha256 of the DECOMPRESSED payload, as
# checked on SICOR_GLEBAS_WKT_2013 during authoring), and an 8-byte range GET
# of the gzip trailer (CRC-32 and ISIZE mod 2^32 of the decompressed payload).
# No data payload is downloaded. Usage:
#   bash discover.sh > resources.tsv.new && diff resources.tsv resources.tsv.new
# BCB regenerates every yearly file on Wednesdays and Sundays (page text:
# "DADOS ATUALIZADOS ... AS QUARTAS APOS AS 9HS E AOS DOMINGOS"), so the pins
# drift; download.sh fails loudly on drift and this script is the re-pin path.
set -euo pipefail
BASE="https://www.bcb.gov.br/htms/sicor/DadosBrutos"
UA="openzl-public-datasets-bcb-sicor/1.0"
printf 'year\turl\tsize\tlast_modified\tetag\tsha256_uncompressed\tgzip_crc32\tgzip_isize_mod32\n'
for y in $(seq 2013 2026); do
  url="$BASE/SICOR_OPERACAO_BASICA_ESTADO_$y.gz"
  hdr="$(curl -fsSIL --retry 5 --retry-delay 3 --max-time 60 -A "$UA" "$url" | tr -d '\r')"
  size="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="content-length"{v=$2} END{print v}')"
  lm="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="last-modified"{v=$2} END{print v}')"
  etag="$(printf '%s\n' "$hdr" | awk -F': ' 'tolower($1)=="etag"{v=$2} END{print v}' | tr -d '"')"
  hash="$(curl -fsSL --retry 5 --retry-delay 3 --max-time 60 -A "$UA" "$BASE/SICOR_OPERACAO_BASICA_ESTADO_$y.hash" | tr -d '\r\n ')"
  case "$hash" in *[!0-9a-f]*|"") echo "bad hash for $y: $hash" >&2; exit 1 ;; esac
  [ "${#hash}" = 64 ] || { echo "bad hash length for $y" >&2; exit 1; }
  read -r crc isize < <(curl -fsSL --retry 5 --retry-delay 3 --max-time 60 -A "$UA" -r -8 "$url" | od -An -tu4 | tr -s ' ' | sed 's/^ //')
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$y" "$url" "$size" "$lm" "$etag" "$hash" "$crc" "$isize"
done
