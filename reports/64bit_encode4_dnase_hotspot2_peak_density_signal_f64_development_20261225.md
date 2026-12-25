# ENCODE4 DNase-seq hotspot2 peak density float64 development

## Outcome

Accepted `encode4_dnase_hotspot2_peak_density_signal_f64`. It is the corpus's first DNase-seq family at any width, and its first chromatin-accessibility quantity at 64 bits.

- **What a sample is:** the per-peak normalized DNase I cleavage density from hotspot2 (narrowPeak column 7) of one ENCODE4 DNase-seq experiment's preferred-default `peaks` file.
- **Accessibility elsewhere in the corpus:** only as dense ATAC fold-change bigWigs at f32 (`encode_atac_fold_change_signal_f32`).
- **Other ENCODE narrowPeak f64 families:** two exist, but they hold enrichment ratios, not count densities: `encode_histone_h3k4me3_macs2_narrowpeak_fold_enrichment_f64` and `encode_eclip_rbp_input_normalized_peak_log2_enrichment_f64`.

## Source and rights

- **Source:** ENCODE portal, lab `ENCODE Processing Pipeline`.
  - Released GRCh38 DNase-seq bed narrowPeak files, output_type `peaks`, `preferred_default=true`.
  - Analysis step `dnase-peak-calling-step-v-1-0` (analyses ENCODE4 v3.0.0-alpha.2 and v3.0.0).
  - Fetched through `/files/<acc>/@@download/<acc>.bed.gz`, which redirects to the public encode-public S3 bucket.
- **Population:** 1,458 files, one per experiment. A live portal count with these filters returned `total 1458`.
- **Selection:** sorted by accession, every 8th file kept, giving 183 files and 212,906,484 bytes of gzip. Each file is pinned by accession, file_size and md5 in `sources.tsv`.
- **Excluded:** the ENCODE3 `dnase-call-hotspots-{se,pe}-step-v-2-1` files, whose column 7 holds raw integer counts.
- **License:** ENCODE Data Use Policy for External Users: "External data users may freely download, analyze and publish results based on any ENCODE data without restrictions. This applies to all datasets, regardless of type or size".
  - `download.sh` re-checks this sentence on every run.
  - The same policy backs the other ENCODE recipes already accepted.

## Shape and conversion

- **One natural record = one file:** the column-7 vector of every row in stored (chrom, start) order.
- **Quantity:** hotspot2's `density-peaks.bash` computes `c*count` with `c = 1e6/totalTags` in awk (double) and prints it with `%.6g`. Every value in a file therefore lies on a k·c lattice with one per-file constant.
- **Conversion:** `float(token)` then `struct '<d'`. There is no rescaling and no reconstruction of the counts or of c.
- **Columns not emitted:** 5, 8 and 9 (always 0/-1/-1) and 10 (always 75) are validated only.
- **Width:** 6 significant digits would round-trip through float32, and the recipe discloses this. However:
  - the producer computes in double;
  - only 0.02% of stored doubles are float32-exact;
  - this is the accepted decimal-text-to-f64 precedent (MACS2 `%.5f` f64, NASA POWER f64), not the widening pattern behind the drifter and IMAP rejections.

## Accepted output

| Item | Value |
|---|---|
| Primary samples | 183 (147 alpha.2, 36 v3.0.0) |
| Biosample classes | 85 tissue, 57 primary cell, 32 cell line, 9 in vitro differentiated |
| Biosample terms | 117 |
| Primary values | 19,224,129 |
| Primary bytes | 153,793,032 (little-endian IEEE float64) |
| Peaks per sample (min / median / max) | 21,726 / 86,770 / 290,875 |
| Distinct values per sample (min / median / max) | 159 / 1,777 / 14,745 |
| Value range | 0.0103775 to 1944.02, no zeros |
| Integer-valued values | 62 |
| Strict v2 | OK |

Strict v2 detail:
- best_bf 6.857, gap -0.54%.
- Nearest family: `nasa_power_daily_wind` ws2m at fdist 0.152, d_bf 0.056, c_top3 0.089.
- No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** re-ran `gate.py`; PASS with no warnings.
- **Verify:** re-ran `verify.sh`; OK in 51 s. It re-derives every sample byte-for-byte with its own zlib/exact-rational parser, which does not import the build module.
- **Build:** `build.sh` and `build_samples.py` use only `sources.tsv` and local `.data/downloads` files.
- **Bytes, lattice and spread** (struct, 10 evenly spaced samples, then all 183):
  - k·c lattice confirmed in every file (relative deviation 2e-5 to 2e-4, i.e. `%.6g` rounding).
  - Implied depth 17.5M to 769M tags.
  - Per-file medians 0.118 to 5.59, all in one tags-per-million unit.
- **Bytes, regimes:** alpha.2 and v3.0.0 have similar distributions (median of medians 1.25 vs 0.95).
- **Bytes, the 1944.02 maximum:** ENCFF310GHH, a cell line, at chr2:16.09 Mb in the MYCN amplicon (neighbouring peaks 1376, 651, 453...). This is a genuine biological tail, not a parse artifact.
- **Width:** 756 of 3,561,552 subsampled values are float32-exact. Low-mantissa trailing zeros are mostly under 5 bits, which is correctly rounded decimal-to-double, not widened float32.
- **Degeneracy:**
  - the largest single-value share is 0.026 (median 0.0087);
  - no duplicate (n,min,max) tuples and no byte-identical samples;
  - only chr1-22, X and Y (no chrM or contigs).
- **Rights:** read the saved `citing-encode.json` and confirmed the no-restrictions sentence. No credentials in any script. The data are aggregate per-peak densities with no personal data.
- **Novelty:**
  - `novelty.py --terms` matched only this candidate.
  - `--type/--instrument/--archive` gave 0/0/0.
  - `--url` crashes on a bracketed URL in some existing recipe (a tool bug), so I grepped the manifests by hand. No DNase or hotspot2 recipe exists.
- **Remaining caveats:**
  - The Strict v2 margin to NASA POWER wind is thin. ws10m is compression-equivalent (d_bf 0.009) but fdist 0.193.
  - The manifest's `semantic_meaning` still quotes the scout's probe ranges, labelled as probes. The README records the realized ranges.
