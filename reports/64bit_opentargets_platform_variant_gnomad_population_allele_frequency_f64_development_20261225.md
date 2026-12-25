# Open Targets gnomAD per-population allele frequency float64 development

## Outcome

Accepted `opentargets_platform_variant_gnomad_population_allele_frequency_f64` from the pinned Open Targets Platform release 26.12 variant index.

The primary payload is the gnomAD v4.1 alternate-allele frequency (AC/AN, stored upstream as a parquet DOUBLE) for nine genotype-QC'd `_adj` genetic-ancestry groups: ami, amr, asj, eas, fin, mid, nfe, remaining and sas. Each group is its own series. The corpus already has gnomAD families, but they are all integer counts or depths from other gnomAD files: v4.1 exomes allele number (u32), v2.1 and v3.0.1 coverage (u8/u32), and HGDP+1KG FORMAT DP (u8). This is the first allele-frequency family at any width, locally or downstream.

`afr_adj` is decoded and label-validated but not emitted. In the build-phase Strict v2 check it met all four clone tests against `binance_ticker_24hr:binance_quote_volume` (fdist 0.092, d_bf 0.031, c_top3 0.045).

## Source and rights

- Source: `https://ftp.ebi.ac.uk/pub/databases/opentargets/platform/26.12/output/variant/`, with `ftp://` on the same path as fallback. The release has 183 Polars 2.0.0 parquet parts, about 50,000 position-sorted variants each, one row group per part.
- Selection: 69 parts, every 3rd chunk (KKKKK % 3 == 0) of each chromosome group for chr1-22 and chrX. chrMT has no gnomAD v4 frequencies, and chrY is a single 125 KB part. `discover.sh` reproduces the list.
- Pins per part in `parts.tsv`: whole-file size, ETag, footer sha256, row count, chromosome, column chunk offsets and lengths, level count, and populationName chunk sha256. The alleleFrequency chunk is validated by a full decode against the pinned footer:
  - pages tile the chunk;
  - ZSTD sizes are exact;
  - value counts equal num_values;
  - min/max equal the footer statistics.
- Fetched: 143,557,904 range bytes (4-byte head, footer, and one populationName+alleleFrequency span per part), out of 853,987,510 bytes for the 69 whole files. The requester-pays GCS mirror is never used.
- License: CC0 1.0. The Open Targets licence page states "Open Targets Platform is marked with CC0 1.0. This dedicates the data to the public domain, allowing downstream users to consume the data without restriction", and its source table lists "gnomAD CC0 1.0". `download.sh` re-checks this wording at each run.
- The data are population-level aggregate frequencies. There are no individual genotypes and no personal data.

## Shape and conversion

- Schema: `alleleFrequencies: optional list<optional struct<populationName: string, alleleFrequency: double>>`, with max_rep 1 and max_def 4 for both leaves.
- Decoder: `scripts/otpq.py`, a pure-stdlib reader for Thrift-compact footers, ZSTD via the Python 3.14 stdlib `compression.zstd`, RLE/bit-packed levels, and PLAIN or dictionary pages. In 26.12 every page is v1 PLAIN. A synthetic self-test runs before both build and verify.
- Pairing: `scripts/otvariant.py` requires identical repetition levels in the two leaves and allows only the definition-level pairs (0,0), (1,1), (2,2), (4,3) and (4,4). It pairs each value with its label and appends the unchanged 8 bytes to that population's stream.
- Fatal checks: a label outside the ten `_adj` groups, a population repeated within one variant, NaN, a value outside [0,1], a footer mismatch, a sample under 1,000 values, or a constant sample.
- Missing values are dropped, never filled: 321,977 empty-list slots (variants absent from gnomAD) and 949 null frequencies across all 69 parts.
- Sample: one per (part, population). Each holds every gnomAD-covered variant of that part in stored chromosome-position order, as raw `<f8`.
- Why per-population series: the stored list is a period-10 interleave of groups whose allele numbers differ by more than three orders of magnitude (ami about 912, nfe about 1.18M), so they are different compression regimes. Strict v2 found no intra-recipe sibling clones; best_bf runs from 1.29 (nfe) to 4.40 (mid).

## Accepted output

- Series: 9
- Primary samples: 621 (69 per series)
- Primary values: 25,854,173
- Primary bytes: 206,833,384
- Smallest sample: 2,092 values
- Median sample: 45,334 values
- Largest sample: 48,931 values
- Values dropped with afr_adj: 2,872,748

| series | values | bytes | distinct | zero / top share |
|---|---|---|---|---|
| ami_adj | 2,872,541 | 22,980,328 | 79,077 | 0.3486 |
| amr_adj | 2,872,730 | 22,981,840 | 1,135,457 | 0.1467 |
| asj_adj | 2,872,698 | 22,981,584 | 398,397 | 0.2645 |
| eas_adj | 2,872,713 | 22,981,704 | 610,992 | 0.2830 |
| fin_adj | 2,872,702 | 22,981,616 | 1,022,290 | 0.2610 |
| mid_adj | 2,872,630 | 22,981,040 | 130,443 | 0.2481 |
| nfe_adj | 2,872,736 | 22,981,888 | 1,863,546 | 0.0597 |
| remaining_adj | 2,872,715 | 22,981,720 | 431,539 | 0.1313 |
| sas_adj | 2,872,708 | 22,981,664 | 620,860 | 0.1845 |

In every series the most common value is exact 0.0.

Strict v2 verdict: OK. There are no redundant series, sibling clones, fill warnings or interleave warnings. The nearest corpus neighbours, none of them clones, are:

| series | neighbour | fdist |
|---|---|---|
| amr | binance quote volume | 0.072 |
| sas | binance quote volume | 0.156 |
| remaining | WHO GISAH | 0.192 |
| nfe | PUDL mercury mass | 0.232 |
| asj, mid | HMDA origination charges | 0.250, 0.360 |
| ami | RRBS methylation percent | 0.317 |

## Judge checks

- `gate.py staging/<id>`: PASS with no warnings.
- `bash verify.sh` re-run: PASS. It re-decoded all 69 parts and checked bytes, index fields, conservation and the manifest totals.
- Download log: 69/69 `span_validation=ok`, licence validation ok, transient 502/503 errors retried.
- Bytes, inspected with struct on chr1, chr2 and chrX parts for all nine series:
  - All values are in [0,1], and every nonzero value is an exact k/AN double (`Fraction.limit_denominator`).
  - Maximum denominators match group sizes: ami 912, mid 6,084, asj 29,608, eas 44,902, amr 60,036, fin 64,048, remaining 62,512, sas 91,096, nfe 1,180,054. chrX denominators are lower (hemizygous males). This confirms the population labels are paired correctly.
  - Only 0.0 and 1.0 are float32-exact, so float64 is the native, honest width.
- Per-variant pairing on part-00000-00000 (chr1) and part-00023-00000 (chrX): every variant lists the ten groups in the same fixed order. Among the 7-8.5k variants with AF > 0.2 in all other groups, ami, mid, asj, fin and nfe never show AF = 0, so zeros are genuine AC = 0 and not missing-data fill. Nulls are rare: at most 6 per part, in ami.
- No duplicate sample sha256 among the 621 rows.
- `build.sh` and `verify.sh` are local-only. No credentials appear in any script.
- Licence: I read the fetched licence page myself and confirmed the CC0 Platform statement and the "gnomAD CC0 1.0" row.
- Novelty:
  - `novelty.py --terms` found no Open Targets or allele-frequency family; the one gwascatalog hit only names an AF column and emits p_value.
  - `--type`, `--instrument` and `--archive` each returned 0 families.
  - `--url` crashes on an unrelated malformed corpus URL, so I grepped the manifests by hand: no opentargets source.

Minor notes, not blocking:
- The alleleFrequency chunk sha256 is logged rather than pinned. The file version is still fixed by size, ETag, footer sha256 and the full decode against footer statistics.
- verify.sh shares the decoder with build.sh, but it adds independent conservation and footer-statistics checks.
