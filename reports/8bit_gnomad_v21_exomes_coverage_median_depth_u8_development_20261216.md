# gnomAD v2.1 exomes per-base median coverage uint8 development

## Outcome

Accepted `gnomad_v21_exomes_coverage_median_depth_u8`. It holds the `median` column of the official gnomAD v2.1 exomes per-base coverage summary: for every covered GRCh37 base, the median read depth across the 125,748 gnomAD v2.1 exomes. The value is an integer from 0 to 100, with the cap set by gnomAD. There is one native uint8 track per whole autosome, chr1..chr22.

Along a chromosome the track traces the exome capture design:
- hill-shaped profiles over each padded capture interval (low at the edges, a plateau or the cap of 100 in the middle);
- about 69% zero steps and 27% ±1 steps between adjacent bases;
- runs of listed bases at least 100 bp long, about 230 bp at the median.

No per-base read-depth coverage profile existed in the local or downstream corpus at any width. The nearest local material is a different gnomAD quantity at 32 bits (`gnomad_v41_exomes_allele_number_all_sites_u32`, called-allele counts, GRCh38), plus genome-ordered signal tracks with other meanings (ENCODE ATAC fold change f32; UCSC phyloP/phastCons u8). Strict v2 measured the family STRONG:
- nearest fdist 0.404 (`tr_ood:air_temperature_degf_i8`, d_bf 0.44, c_top3 0.45);
- best depth-3 ratio 5.46 via `zl.sparse_num`;
- production Transformer gap +2.75%.

## Source and rights

- Object: `s3://gnomad-public-us-east-1/release/2.1/coverage/exomes/gnomad.exomes.coverage.summary.tsv.bgz`, served over anonymous HTTPS (AWS Open Data, not requester-pays).
- Pins: 1,688,344,712 bytes and S3 ETag `"2b1e7c859a3b220de421a4b59f12e839-101"`, checked before download. The sha256 `8fe82dba142d11efa42c63876c0f0bf6d44c1b569f52de5135bbdb8fa50755cd` comes from the first driver download, was confirmed by a second download, and is pinned in `download.sh` and the manifest. gnomAD publishes no checksum.
- Format: BGZF-compressed TSV with the header `chrom pos mean median over_1 over_5 over_10 over_15 over_20 over_25 over_30 over_50 over_100`. Chromosomes appear in the order 1..22, X, Y, MT.
- License: CC0 1.0. The gnomAD terms of use (`broadinstitute/gnomad-browser` `browser/about/policies/terms.md`, sha256 `d04bcf050eed4f4d78c571b59670d446bdae793c2d14d269dd6030ffba5e27ec`) state that "the primary data from the gnomAD exomes and genomes are available free of restrictions under the Creative Commons Zero Public Domain Dedication". The only restricted annotation named there (SpliceAI, CC BY-NC) is not in this file. Attribution is requested but not required.
- The output contains only cohort-level per-base medians, so there is no individual-level data.

## Shape and conversion

Each natural record is one complete autosome: the median of every listed base, in coordinate order. Per-target splitting was rejected because it would give records of about 290 values, below the median floor.

- **build.sh** streams the file through Python's multi-member `gzip` reader and splits rows on tabs. It writes `int(median)` as one byte per row. It rejects:
  - a header other than the 13 pinned columns;
  - rows without 13 fields;
  - non-integer medians or medians above 100;
  - non-numeric means;
  - positions that do not strictly increase;
  - any chromosome order other than exactly 1..22,X,Y,MT. This check also proves the file was read to the end.
- **Excluded material:**
  - `mean` and the `over_N` fractions are validated but not emitted, so there are no sibling series.
  - chrX (2,178,142 rows) and chrY (184,704 rows) are excluded because male hemizygosity roughly halves depth.
  - MT (12,143 rows) is a small high-copy contig and is also excluded.
- **Auxiliary:** a per-autosome uint32 `(start_pos, run_length)` table restores positions. It is 1,600,384 B in 200,048 runs and is not counted toward acceptance.
- **verify.sh** re-decodes the file a second, independent way: its own BGZF block walker (CRC32/ISIZE checked per block) and a regex row parser. It compares every sample and run table byte for byte. It checks the index and manifest totals, and rejects degenerate or duplicate tracks.

## Accepted output

- Primary samples: 22 (chr1..chr22)
- Primary values / bytes: 57,517,693 / 57,517,693
- Minimum sample: 602,380 values (chr21)
- Median sample: 2,519,772 values
- Maximum sample: 6,008,665 values (chr1)
- Every track uses all 101 values 0..100.
  - Zeros: 1.0–6.7%
  - At the cap of 100: 8.9–14.3%
  - Order-0 entropy: 6.16–6.34 bits
  - Step fraction: 0.297–0.322
- Auxiliary run tables: 22 files, 1,600,384 bytes
- Aggregate SHA-256 of the sample SHA-256s: `23279845979e0f6b7d7b334e0467b077d8bdcc2dc1290e7d2f5872505ca8f0be`

## Judge checks

- **Gate:** `gate.py` PASS with no warnings (values=bytes=57,517,693, 22 samples, median 2,519,772, width 8).
- **verify.sh:** I ran it myself. It exits 0 in 1m36s, and the independent re-decode matches the build byte for byte for every primary and auxiliary sample.
- **Third check against the source:** a separate `zcat | awk` pass extracted 1,292,792 source rows: chr1 rows 1–3,000, chr13 rows 500,001–503,000, and all of chr22. These were compared against the `.u8` files with 0 mismatches.
- **Byte inspection** with stdlib Python on chr1, chr9, chr19 and chr21:
  - The value histograms and delta distributions are near-identical across chromosomes (one regime).
  - A printed chr21 run of 280 bases shows the expected 0→4→0 capture hill.
  - Median and source mean are coherent: median 0 has mean 2.1, median 100 has mean 87.4.
  - Every run of listed bases is at least 100 bp.
  - The width is native: integers 0..100, not widened, not hollow.
- **Rights:** I fetched `terms.md` myself. Its sha256 equals the manifest pin and the CC0 quote is present verbatim. No credentials appear in any script; build.sh and verify.sh read only local files.
- **Novelty:** `novelty.py --url` shows same host only (the gnomAD v4.1 AN at 32 bits, and the in-flight HGDP+1KG per-sample FORMAT/DP candidate). Coverage terms have no downstream matches. `--type`, `--instrument` and `--archive` each return 0. Strict v2 is STRONG, with no redundant series, sibling clones, fill warnings or interleave warnings.
- **Volume:** the whole autosomal population of the file is kept. The 30:1 download-to-kept ratio is tolerated because the absolute signal is 57.5 MB and no leaner public form of the column exists.
- **Note:** the builder's summary quoted 1.2–6.7% zeros and 9.5–14.3% at the cap. The realized figures, which the README states correctly, are 1.0–6.7% and 8.9–14.3%.
