# ENCODE eCLIP input-normalized peak log2 fold enrichment (float64)

Per-peak log2 fold enrichment of eCLIP reads over a size-matched input
library. One sample per ENCODE3 per-biological-replicate peak file.

## Source

- ENCODE portal, eCLIP assay (Gene Yeo lab, UCSD), GRCh38, `output_type`
  `peaks`, bed narrowPeak. The data is on the public `encode-public` S3
  bucket.
- License: ENCODE Data Use Policy for External Users: "External data users
  may freely download, analyze and publish results based on any ENCODE data
  without restrictions." (https://www.encodeproject.org/help/citing-encode/).
  `download.sh` re-checks this sentence. Same basis as the accepted ENCODE
  recipes.
- Safety: only the immortalized K562 and HepG2 cell lines. The peak files hold
  intervals and statistics, with no reads, sequences, genotypes or personal
  data.

## Selection (`scripts/select_files.py`, frozen in `sources.tsv`)

The search returned 756 GRCh38 eCLIP bed files. 446 were kept:

- Only per-replicate files from the ENCODE3 input-normalization step
  `eclip-normalization-step-v-1-0` (the Yeo-lab Perl implementation).
- The 54 files of `encode4-eclip-normalization-step-v-1-0` (the ENCODE4
  Python reimplementation) are excluded. They are a different
  compression regime: their rows are coordinate-sorted and use 17-digit
  reprs, and xz compresses them about 7x in stored and shuffled order alike,
  versus 10-47x for stored ENCODE3 files. They were removed from the frozen
  `sources.tsv` at repair; the portal was not re-queried.
- `biological_replicates` must be `[1]` or `[2]`. The 252 `[1,2]`
  merged/IDR files (median 41 KB) are a thresholded subset of the same peaks
  and are excluded.
- K562 (240 files) and HepG2 (206 files). The two adrenal-gland tissue
  experiments are excluded.
- 223 experiments, each with 2 replicate files. Total 695,922,189 gzip bytes.

`discover.sh` documents how the search was resolved. It is not part of the
acceptance path.

## Format and conversion

Each row has 10 columns: `chrom start end name score strand log2FC -log10p -1 -1`.
Column 7 is printed with at most 15 significant digits (`%.15g` style, e.g.
`1.93183011181204`). `float(token)` gives the nearest binary64 to that
decimal, which is stored unchanged as little-endian float64.

Rows stay in stored file order. Each file is made of 48-59 contiguous
`(chrom, strand)` blocks. Within each block, rows are sorted by `-log10 p`
descending, not by coordinate. So log2FC is non-increasing at about 68-99%
(median about 94%) of adjacent pairs, in long runs that restart roughly 50
times per file. This ordering is part of the published files and is kept.
Negative log2FC rows (about 8-30% per file, where present) are kept.

The values form a strong dictionary: about 460-9,800 distinct values per
file. Within one file, values recur at exact +1 offsets (log2 k + constant).

Not emitted: the `-log10 p` column (column 8; capped at 400, with many exact
0.0). It is the sort key of the stored order, and the screener flagged it as
a likely sibling of log2FC. Coordinates, strand and names are only validated.

## Validation

- `download.sh` checks each file's pinned ENCODE `file_size` and `md5sum`,
  then parses it fully with `scripts/eclip_bed.py check`.
- The parser rejects a row unless it has 10 columns, columns 9 and 10 equal
  `-1`, integer coordinates with end > start, strand `+` or `-`, a finite
  log2FC of at most 15 significant digits and a finite, non-negative
  -log10 p that does not increase within its `(chrom, strand)` block. It
  also rejects files with fewer than 100 rows or a constant log2FC column.
- `verify.sh` does not import the build parser. It re-derives every sample
  with zlib and byte splitting, re-checks md5, compares bytes, and recomputes
  every index statistic. It enforces the regime independently: every
  `sources.tsv` row has `analysis_step == eclip-normalization-step-v-1-0`, no
  log2FC token has more than 15 significant digits, and `-log10 p` is
  non-increasing within every maximal `(chrom, strand)` run. It rejects
  samples with fewer than 20 distinct values or with one value at 80% or
  more, and it checks the manifest totals and the 1 GB cap.

## Scale

Realized build: 446 samples and 58,470,810 peaks, or 467,766,480 bytes of
float64.

- Peaks per sample: median 103,936, minimum 1,750.
- Negative values: about 14.5% overall. Range -12.54 to +13.99.
- Top-value share: at most 0.49 in a single file.

Upload batches differ in sign coverage, and this split is exact:

| Batch | Files | Negative log2FC rows |
| --- | --- | --- |
| ENCODE3, uploaded 2016 | 336 | present |
| ENCODE3, uploaded 2018 | 110 | none (every value > 0) |

The 2018 ENCODE portal outputs therefore hold only positively enriched
peaks. The quantity, the value lattice, the print format and the stored
order are the same; the distribution is only truncated at 0. These files are
kept as published.
