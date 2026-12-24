# Ensembl Compara release 113: homology-pair percent identity (float64)

This recipe collects the query-side **percent identity** (`identity` column) of every
protein homology pair in the leading 8 MiB of each Ensembl release-113
`Compara.113.protein_default.homologies.tsv` species file. There is one
little-endian IEEE-754 `float64` sample per species, 200 species in all, and rows
stay in stored order.

## Source

- `https://ftp.ensembl.org/pub/release-113/tsv/ensembl-compara/homologies/<species_dir>/Compara.113.protein_default.homologies.tsv`
  (EBI mirror `https://ftp.ebi.ac.uk/ensemblorg/pub/release-113/...` as a fallback).
- Release 113 is pinned because it serves the plain uncompressed `.tsv` and honours
  HTTP byte ranges. Release 115 serves only `.tsv.gz`, where a prefix would need the
  whole gzip stream up to that point.
- `scripts/pins.tsv` (re-derivable with `discover.sh`) has one row per species:
  - directory;
  - full-file size (HTTP Content-Length);
  - the species `CHECKSUMS` entry (BSD `sum -r` + 1 KiB block count);
  - Last-Modified.

  The block counts all equal ceil(size/1024). The tree has no `MD5SUM`. The
  whole-file BSD sum pins the upstream object, but it cannot verify a prefix.
  The sha256 of each fetched prefix is therefore recorded in
  `downloads/<id>/SHA256SUMS` and in the sample index.
- Full files total 80.9 GB (9.3 MB for *Ciona savignyi* up to 1.98 GB for
  *Oncorhynchus mykiss*). The recipe fetches only bytes `0-8388607` of each, which is
  1,677,721,600 bytes in total. Every file is larger than 8 MiB (smallest 9,327,762 B).

## Selection

The release-113 homology tree has 234 species directories. Of these, 200 publish
`Compara.113.protein_default.homologies.tsv`. The other 34 are 15 mouse-strain and
19 pig-breed directories that publish only the `protein_murinae` / `protein_sus`
`.tsv.gz` collections, so they are excluded. All 200 are taken, sorted by directory
name (C locale).

## Download validation (`download.sh`)

- The disclaimer page must contain both no-restriction sentences.
- Each species `CHECKSUMS` must list the pinned BSD sum and block count.
- Each ranged chunk must be HTTP 206, with `Content-Range: bytes a-b/<pinned full size>`
  and the exact length. `--max-filesize` aborts if a server ignores Range.
  Partial prefixes resume from the bytes already held. Each chunk is validated
  before it is appended.
- `scripts/check_prefix.py` checks the content:
  - the exact 15-column header;
  - 15 fields and `species == directory` on every complete row;
  - a numeric identity in [0, 100];
  - at least 1000 rows.

## Conversion (`build.sh` → `scripts/build_samples.py`)

Each pinned prefix goes through these steps:

1. Re-check its sha256 against `SHA256SUMS`.
2. Cut at the last newline (the trailing partial line is dropped) and drop the header.
3. Locate the column named exactly `identity`. The partner-side column
   `homology_identity` is never used.
4. Pack `float(identity)` as `<d` in stored order.

**Missing-value policy:** these cases are all fatal, and nothing is dropped or imputed:
- NULL, NaN or non-numeric values;
- values outside [0, 100];
- more than 6 significant digits;
- a wrong field count or species.

**Homology types:** every type is kept, as published, in one series:
- `ortholog_one2one`, `ortholog_one2many`, `ortholog_many2many`;
- `within_species_paralog`, `other_paralog`;
- `gene_split`, which is rare.

The quantity and its print rule are the same for all types, and stored order
interleaves them within each gene's block. Per-sample type counts are in the index.
Restricting the rows to `ortholog_*` would be a one-line change if a reviewer prefers it.

**Columns not emitted:**
- `homology_identity`: for each pair it equals the `identity` value in the partner
  species' file, so emitting it would mirror data.
- `dn`/`ds`: NULL throughout.
- `goc_score`, `wga_coverage`: different quantities.

## Verification (`verify.sh` → `scripts/verify_samples.py`)

`verify.sh` re-derives every sample by a separate path: ASCII decode, then
`csv.DictReader` keyed on the header name, then a `Decimal` range and
significant-digit check. It requires byte equality with each sample. It also checks:
- index fields, sha256, min/max and counts;
- orphan or duplicate samples;
- manifest `sample_count` and `total_size_bytes`;
- the minimum sample and value counts and the 1 GB cap;
- degeneracy: non-constant, distinct fraction >= 5%, mode share <= 50%, longest
  identical run <= 1000.

## Value regime

The values are bounded percentages in 0-100, printed by Compara with `%g` at
6 significant digits. Values >= 10 have 4 decimals (38.6905) and values < 10 have
5 (9.16031). These are rationals with small denominators, so 100, 50, 66.6667,
33.3333 and 0 recur. Each query gene's block lists its homologs across about
200 species, so values cluster by gene and by taxonomic distance.

## Prototype evidence (scratch, 2026-12-24)

The prototype used the leading 1 MiB of 17 species: 101,584 values, 46,368 distinct.
Per sample, 36-82% of values were distinct, and the longest identical run was 25.
There were no NULLs. Homology types: 45% one2one, 28% one2many, 14% many2many,
8% other_paralog, 4.5% within_species_paralog, and 18 gene_split rows.

Strict v2 (`zlsim.py gate`) on these prototypes gave verdict **STRONG**: own best
ratio 2.72 (top op `range_pack`), production geomean 1.95, gap −19.2%. The nearest
families were hf_guitarset string f0 (fdist 0.222), HMDA discount points (0.241)
and Binance taker-buy volume (0.246). None were clones. The RRBS methylation-percent
f64 family was not among the 10 nearest.

## Expected output

About 48,000 values per species (about 6,000 rows per MiB), so about 9.6 M values
and about 77 MB of primary output. The manifest totals are filled from the realized
build.

## License

Ensembl disclaimer (https://www.ensembl.org/info/about/legal/disclaimer.html):
"Ensembl imposes no restrictions on access to, or use of, the data provided and
the software used to analyse and present it." `download.sh` fails if this
sentence or the "available without restriction" sentence is missing.
