# Ensembl release 113 GTF exon start coordinates (uint32)

Exon start coordinates (GTF column 4, 1-based bp) of every annotated exon of
every transcript in the Ensembl release-113 **chromosome-level** gene
annotation of 118 vertebrate species, one little-endian `uint32` sample per
species file, in published file order.

## Source

- `https://ftp.ensembl.org/pub/release-113/gtf/<species_dir>/<Species>.<Assembly>.113.chr.gtf.gz`
  (EBI mirror `https://ftp.ebi.ac.uk/ensemblorg/pub/release-113/gtf/` as fallback).
- 118 files, 2,183,481,990 bytes, pinned in `scripts/pins.tsv` with exact size
  and the species `CHECKSUMS` entry (BSD `sum -r` checksum + 1 KiB blocks;
  Ensembl does not publish md5/sha for GTFs). `download.sh` additionally runs
  `gzip -t`, a header/record structure check, and records sha256 values.
  The header check requires `#!genome-build` and `#!genome-version`;
  `#!genome-build-accession` must be `GCA_...` when present but is optional,
  because the legacy pre-INSDC Tetraodon `TETRAODON8` (2007) assembly omits it.
- Only the `.chr.gtf.gz` variant is used: it is restricted to assembled
  chromosomes (plus MT). The plain `.gtf.gz` (adds unplaced scaffolds),
  `chr_patch_hapl_scaff` and `abinitio` variants are never fetched.

## Selection rule (pinned; `discover.sh` re-derives it)

1. Release-113 GTF species directories: 342; those publishing a `.chr.gtf.gz`: 169.
2. Drop the two non-vertebrate model organisms Ensembl hosts there
   (`drosophila_melanogaster`, `ciona_intestinalis`). EnsemblGenomes divisions
   are not used.
3. One assembly per Latin binomial (first two `_` tokens of the directory
   name), keeping the shortest directory name (ties alphabetical). This keeps
   the reference directory (`mus_musculus` = GRCm39, `sus_scrofa`,
   `ovis_aries` (Rambouillet v2.0), `gallus_gallus` (GRCg7b), ...) and drops 49
   strain, breed or haplotype assemblies: 15 extra mouse strains, 9 sheep, 6 pig, 4 dog,
   3 goat, 3 salmon, 3 rat, 2 chicken, and one each for cattle, duck, cod and naked
   mole-rat. `canis_lupus` resolves to `canis_lupus_familiaris`;
   `heterocephalus_glaber` to `_male`. These near-copies (same genome, often
   projected annotation) would otherwise dominate the family.
4. Result: 118 species: mammals, birds, reptiles, amphibians, and teleost and
   non-teleost fish. The whole distinct-species population is taken.
   There is no further cut.

## Conversion

`build.sh` → `scripts/build_samples.py`: gzip-decompress, split lines on TAB
(no csv module; column 9 contains quotes and semicolons), keep records with
column 3 == `exon`, and append `int(column 4)` as uint32 in file order. Then write
`samples/<id>/exon_start_u32/<Species>.<Assembly>.u32`. Fatal: wrong column
count, start < 1, start > end, end >= 2^32, exon strand not `+`/`-`, a missing
transcript_id, or a strand change inside a transcript. Nothing is dropped. The
index carries per-sample sha256, min/max, distinct count, fraction > 65535,
plus-strand fraction, seqname and transcript counts, and the number of
transcripts whose exons are not monotone in the strand direction
(informational; 0 in the prototypes).

Only one primary series is emitted. Exon end (column 5) is a sibling
coordinate of the same regime. Strand and seqname are not emitted.

`verify.sh` → `scripts/verify_samples.py` re-decodes every file with an
independent raw-zlib multi-member reader and its own field slicing. It requires
byte equality with each sample, and checks the index, orphan files, duplicate
samples, the manifest totals, the floors, a distinct fraction >= 5%, no identical
run > 1000, and that >= 90% of values exceed 65535.

## Prototype evidence (4 species, scratch run 2026-12-21)

| species | exons | distinct | > 65535 | max |
|---|---|---|---|---|
| Homo sapiens GRCh38 | 2,155,005 | 31.5% | 99.70% | 248,936,715 |
| Danio rerio GRCz11 | 481,079 | 61.6% | 99.78% | 78,066,177 |
| Gallus gallus GRCg7b | 638,954 | 44.2% | 99.67% | 196,439,086 |
| Takifugu rubripes fTakRub1.2 | 670,677 | 41.1% | 99.85% | 29,229,442 |

Strict v2 (`zlsim.py gate`) on these 4 samples gave verdict OK. The nearest
family was `tr_train:synthetic` at fdist 0.297; the next were
macrostrat_unit_b_age_f32 (0.329) and bro_cpt cone resistance (0.342). The
genomic-position families (ucsc softmask starts, kegg_hsa_genes,
gdc_somatic_mutations) were not among the nearest. Production gap was about 0%;
best ratio 3.93 (top op range_pack).

## Realized output (build 2026-12-21)

118 samples, 72,206,990 values, 288,827,960 bytes. Per sample: min 90,812,
median 495,097, max 2,155,005 values (human). 99.87% of values exceed 65535;
0 byte-identical samples dropped; 0 non-monotone transcripts in any species;
longest identical run in any sample is 3. `verify.sh` passes with 0 errors.

The full-output Strict v2 (`zlsim.py gate`) verdict was not redundant. The
nearest family was `tr_train:synthetic` (fdist 0.289), then
bro_cpt cone resistance (0.345) and macrostrat_unit_b_age (0.346). Own best
ratio was 3.51 (top op range_pack), with a production gap of 0%. There were
no sibling-clone, fill or interleave warnings.

## License

Ensembl disclaimer (https://www.ensembl.org/info/about/legal/disclaimer.html):
"Ensembl imposes no restrictions on access to, or use of, the data provided
and the software used to analyse and present it." `download.sh` fails if
that sentence (and the "available without restriction" sentence) is absent.
