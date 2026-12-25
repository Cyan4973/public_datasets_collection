# Open Targets Platform 26.12 variant index: gnomAD per-population allele frequency (float64)

Primary payload: the gnomAD v4.1 alternate-allele frequency (AC/AN, a parquet
DOUBLE in [0, 1]) for nine of the ten genotype-QC'd ("_adj") genetic-ancestry
groups (afr_adj is omitted, see "Why one series per population"),
as integrated into the Open Targets Platform release 26.12 variant index. One
float64 sample per (variant-index part file, population): every variant of the
part that gnomAD covers, in stored (chromosome-position) order.

## Source

- Release directory, pinned (never `latest`):
  `https://ftp.ebi.ac.uk/pub/databases/opentargets/platform/26.12/output/variant/`
  (183 Polars-written parquet parts `part-<CC>-<KKKKK>.parquet`, ~10-16 MB each,
  ~4.0 GB in total; `ftp://ftp.ebi.ac.uk/...` serves the same paths and is the fallback).
  The Google Cloud bucket mirror (billed to the requester) is never used.
- Docs (variant index): "Alternate allelic frequencies from gnomAD variation database are
  reported for all major populations when available. Source: gnomAD 4.1"
  (https://platform-docs.opentargets.org/variant). The index holds variants reported by
  at least one Open Targets variant-to-phenotype source, so it is not all gnomAD sites.
  Variants absent from gnomAD have an empty list.
- Licence: https://platform-docs.opentargets.org/licence says: "Open Targets Platform is
  marked with CC0 1.0. This dedicates the data to the public domain, allowing downstream
  users to consume the data without restriction." Its source table lists "gnomAD CC0 1.0".
  `download.sh` re-checks the CC0 and public-domain wording.

## Scope and selection

`parts.tsv` pins 69 parts. Every 3rd chunk (KKKKK % 3 == 0) of each chromosome group
is kept, so chr1-22 and chrX are all represented (`discover.sh` documents and
reproduces the resolution). The groups are in lexicographic chromosome order:

| group | chromosome |
|---|---|
| 00000 | chr1 |
| 00001..00010 | chr10..19 |
| 00011 | chr2 |
| 00012..00014 | chr20..22 |
| 00015..00021 | chr3..9 |
| 00022 | chrMT |
| 00023 | chrX |
| 00024 | chrY |

Two groups are excluded:
- 00022 chrMT: one part, and every alleleFrequencies list in it is empty, because gnomAD
  v4 has no MT frequencies.
- 00024 chrY: one 125 KB part.

Chunks are about 50,000 position-sorted variants, except the last chunk of a group,
which can be small. The smallest selected part has 2,695 variants and about 2,000
values per population; at least 1,000 values per sample is enforced. The fetched
ranges total 143,557,904 bytes, out of 853,987,510 bytes for the 69 whole files.

Per part, only three byte ranges are fetched over HTTP Range:
1. bytes 0-3 (leading `PAR1`),
2. the footer (FileMetaData plus the 8-byte trailer, ~8.9 KB; sha256 pinned),
3. one contiguous span from the start of the
   `alleleFrequencies.list.element.populationName` chunk (~16 KB, sha256 pinned) to the
   end of the `alleleFrequencies.list.element.alleleFrequency` chunk (~2.1 MB). The
   ~100 bytes between them are Polars' inline column metadata and are never parsed.

The whole-file SHA-1s in the release's `release_data_integrity` cannot be used, because
the files are never fetched whole. Instead the pinned file size and ETag (from
Content-Range / ETag), the footer sha256 (which fixes every column offset, size and value
count) and the populationName chunk sha256 pin the version. The alleleFrequency chunk is
then checked by a full decode against the footer. `download.sh` logs that chunk's sha256.

## Decode

The schema is `alleleFrequencies: optional list<optional struct<populationName: optional
string, alleleFrequency: optional double>>`: max repetition level 1, max definition
level 4 for both leaves. The reader is `scripts/otpq.py`, pure stdlib Python, derived from
the accepted `minipq.py`. It parses the Thrift-compact footer, decompresses ZSTD pages via
the Python 3.14 stdlib `compression.zstd`, decodes RLE/bit-packed hybrid levels and handles
PLAIN and dictionary pages (BYTE_ARRAY and DOUBLE). In 26.12 every page is a v1 PLAIN
page, but dictionary pages are supported and allowed.

`scripts/otvariant.py`:
- requires identical repetition levels in the two leaves,
- allows only these (populationName def, alleleFrequency def) pairs: (0,0) null list,
  (1,1) empty list, (2,2) null struct, (4,3) labelled entry with null frequency, and
  (4,4) value,
- pairs each value with its label and appends the raw 8 bytes to that population's
  stream.

The labels must be exactly the ten gnomAD v4 `_adj` groups: afr, ami, amr, asj, eas, fin,
mid, nfe, remaining, sas. Any other label (e.g. a non-`_adj` or `all` group) is fatal. In
26.12 every variant lists all ten in the fixed order sas, remaining, nfe, mid, fin, eas,
asj, amr, ami, afr. Values must be finite and in [0, 1], and the decoded min/max must
equal the footer statistics.

Missing values are dropped, never filled: empty lists (variants not in gnomAD, ~8%) and
the rare null frequency (15 of 458,720 entries in part-00000-00000) are skipped.
Bytes are copied unchanged: IEEE-754 binary64, little-endian.

## Why one series per population

The source stores, for every variant, a 10-element list of (population, AF). Stored order
is therefore a period-10 interleave of ten populations whose allele numbers differ by more
than three orders of magnitude, so they are different compression regimes. Part
`part-00000-00000` alone shows this:

| population | zeros | distinct/n | smallest positive | xz ratio |
|---|---|---|---|---|
| nfe_adj | 8.0% | 0.84 | 1/1,180,062 | 1.30 |
| afr_adj | 19.9% | 0.74 | 1/75,086 | 1.43 |
| amr_adj | 22.0% | 0.69 | 1/60,036 | 1.61 |
| fin_adj | 37.8% | 0.58 | 1/64,046 | 1.90 |
| sas_adj | 26.5% | 0.57 | 1/91,096 | 1.97 |
| eas_adj | 38.0% | 0.50 | 1/44,904 | 2.19 |
| remaining_adj | 19.0% | 0.49 | 1/62,512 | 2.19 |
| asj_adj | 39.4% | 0.38 | 1/29,608 | 2.87 |
| mid_adj | 36.9% | 0.17 | 1/6,084 | 4.44 |
| ami_adj | 48.6% | 0.16 | 1/912 | 5.44 |

Each primary series is therefore one population's stream, a homogeneous scalar (same
callset, same AC/AN generation, one denominator family). The series a build emits are
exactly the `[[series]]` entries in `manifest.toml` (keyed by `source_population`). If
the Strict v2 gate finds intra-recipe sibling clones, the clones are removed from the
manifest and the build follows. Labels of populations without a series are still
validated, and their values are counted as dropped in `filtered/<id>/ingest_stats.json`.

Build-phase result: the Strict v2 gate found no intra-recipe sibling clones, but
`afr_adj` was a clone of an existing local family (`binance_ticker_24hr:binance_quote_volume`;
fdist 0.092, d_bf 0.031, c_top3 0.045, both near production parity). `afr_adj` was therefore
removed from the manifest. The recipe emits the other nine populations, and the afr_adj
values are still decoded and validated but counted as dropped.

## Outputs

- `samples/<id>/<population>_allele_frequency_f64/part-CC-KKKKK.bin`: raw `<f8`.
- `index/<id>/samples.jsonl`: required fields plus `source_part`, `chromosome`,
  `population`, `min`/`max` (from the stored doubles), `distinct_values`,
  `zero_fraction`, `sha256`.

`verify.sh` re-decodes every part and compares sample bytes and index fields. It checks:
- that the population streams plus dropped slots add up to the footer `num_values`,
- the [0, 1] value policy,
- per sample: at least 1,000 values and not constant,
- per series: at least 1,000 distinct values and no single value at 80% or more,
- the manifest totals.

## Requirements

Python ≥ 3.14 (stdlib `compression.zstd`) and curl. No other dependencies.
