#!/usr/bin/env bash
# Documents how accessions.tsv was resolved. Not part of the download/build path:
# accessions.tsv is committed so later UniProt releases cannot drift the scope.
#
# Query: UniProtKB reviewed (Swiss-Prot) entries with sequence length 1000..2700,
# sorted by accession, via the UniProt REST stream endpoint (one response, no
# deep paging). Fragment entries are dropped so every record is a complete
# protein. The 2700-residue upper bound is AlphaFold DB's single-model limit:
# within it every protein is one full-length F1 model (no fragment tiling).
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${TMPDIR:-/tmp}/alphafold_plddt_discover.$$"
mkdir -p "$WORK"
trap 'rm -rf "$WORK"' EXIT

URL='https://rest.uniprot.org/uniprotkb/stream?query=reviewed:true+AND+length:%5B1000+TO+2700%5D&format=tsv&fields=accession,length,organism_id,sequence_version,date_sequence_modified,fragment&sort=accession+asc'
COUNT_URL='https://rest.uniprot.org/uniprotkb/search?query=reviewed:true+AND+length:%5B1000+TO+2700%5D&format=list&size=1'

curl --fail --silent --show-error --location --retry 5 --retry-delay 3 --max-time 600 \
  --user-agent "openzl-public-datasets-alphafold-plddt-discover/1.0" \
  --dump-header "$WORK/headers.txt" --output "$WORK/stream.tsv" "$URL"
release="$(grep -i '^x-uniprot-release:' "$WORK/headers.txt" | tr -d '\r' | awk '{print $2}')"
total="$(curl --fail --silent --show-error --head --max-time 120 \
  --user-agent "openzl-public-datasets-alphafold-plddt-discover/1.0" "$COUNT_URL" \
  | grep -i '^x-total-results:' | tr -d '\r' | awk '{print $2}')"
rows=$(( $(wc -l < "$WORK/stream.tsv") - 1 ))
if [[ "$rows" != "$total" ]]; then
  echo "stream returned $rows rows but X-Total-Results=$total" >&2
  exit 1
fi

{
  printf '# uniprot_release=%s query="reviewed:true AND length:[1000 TO 2700]" fragments_excluded=1 stream_rows=%s\n' "$release" "$rows"
  printf 'accession\tlength\torganism_id\tsequence_version\tdate_sequence_modified\n'
  awk -F'\t' 'NR > 1 && $6 == "" { print $1 "\t" $2 "\t" $3 "\t" $4 "\t" $5 }' "$WORK/stream.tsv"
} > "$RECIPE_DIR/accessions.tsv"
kept=$(( $(wc -l < "$RECIPE_DIR/accessions.tsv") - 2 ))
echo "uniprot_release=$release stream_rows=$rows kept_non_fragment=$kept"
