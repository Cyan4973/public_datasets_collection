# ENCODE4 H3K4me3 MACS2 narrowPeak summit fold enrichment float64 development

## Outcome

Accepted `encode_histone_h3k4me3_macs2_narrowpeak_fold_enrichment_f64`. It is the corpus's first histone ChIP-seq peak-call family at any width. Each sample is the per-peak MACS2 fold enrichment at the summit from one ENCODE4 H3K4me3 experiment's preferred-default pseudoreplicated narrowPeak file.

Its nearest relative is `encode_atac_fold_change_signal_f32`. That family holds the same MACS2 ChIP/control ratio for a different assay (ATAC), as a dense genome-wide bigWig track rather than called-peak summits, from different source files at 32 bits. Novelty is therefore labeled `new_content_same_modality`, not `new_quantity`. Strict v2 measured OK: the nearest family is `local:bia_sbiad3605_minflux_npc_detector_channel_ratio_f64` at fdist 0.1595, d_bf 0.28, c_top3 0.40.

## Source and rights

- Source: ENCODE portal file objects. Filter: bed narrowPeak, output_type `pseudoreplicated peaks`, lab `ENCODE Processing Pipeline`, Histone ChIP-seq, target H3K4me3, GRCh38, released, `preferred_default=true`. Fetched from the anonymous public bucket `encode-public.s3.amazonaws.com`.
- Selection was frozen in `sources.tsv` on 2026-12-24. The search returned 718 records over 522 experiments.
  - 196 ENCODE3-pipeline partition-concordance files were dropped. Every affected experiment also has an ENCODE4 file.
  - That leaves 522 ENCODE4 files (analyses v1.5.0-v1.9.0), one per experiment, each pinned by accession, size and md5.
  - The download is 435,831,658 bytes of gzip.
- License: ENCODE Data Use Policy for External Users. "External data users may freely download, analyze and publish results based on any ENCODE data without restrictions. This applies to all datasets, regardless of type or size". This is the same basis as the accepted `encode_*` recipes, and `download.sh` re-checks the sentence on every run.

## Shape and conversion

- Natural record: one experiment's narrowPeak file, emitted as one sample in stored row order (the pipeline's lexicographic chrom/start sort).
- Each column-7 `signalValue` token must match `^(0|[1-9][0-9]*)\.[0-9]{5}$`. It is converted with `float()` and written as `<d`.
- pValue and qValue are deterministic siblings of the same pileup/lambda pair. They are excluded, as are the score and the summit offset.
- Width: MACS2 2.2.x holds fc as C float32 and prints `%.5f`.
  - Below 64, the float32 ULP is finer than 1e-5. The published token is therefore a 1e-5 decimal quantization, not recoverable float32 bits.
  - The stored doubles are the correctly rounded values of the published decimals. Only 5,503 of 16,714,275 are float32-exact.
  - This follows the accepted decimal-text precedents: `mdpl2_nbody_dm_particle_xyz_f64` (float32 values published as 6-decimal text, kept at f64), `phenocam_db_roistats_per_image_gcc_f64` (1e-5 text) and `wwpdb_nmr_nef_cyana_noe_distance_upper_limit_f64`.
  - It does not resemble the widening rejections (`noaa_gdp_hourly_drifter_trajectory_latlon_f64`, `imap_spice_attitude_history_ck_body_rate_f64`), whose stored doubles were 100% float32-exact.

## Accepted output

| Measure | Value |
|---|---|
| Samples | 522 (293 tissue, 105 cell line, 94 primary cell, 30 in vitro differentiated; 212 biosample terms) |
| Values | 16,714,275 |
| Bytes | 133,714,200 |
| Peaks per sample (min / median / max) | 2,852 / 30,056 / 80,010 |
| Value range | 1.25282 to 292.60565 |
| Distinct values per sample | 295 to 24,217 |
| Top-value share per sample | 0.04% to 18.7%, median 0.77% |
| float32-exact values | 5,503 |
| Values >= 128 | 17,876 |

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS with no warnings.
- `bash staging/<id>/verify.sh`: passed in 41 s. The verifier is independent of the build parser:
  - it inflates the gzip with zlib and parses tokens as int/1e5;
  - it re-derives every sample byte for byte;
  - it checks md5, size, index fields, the 1e-5 lattice, degeneracy and duplicates.
- `build.sh` reads only `sources.tsv` and `.data/downloads`. No credentials appear in any script.
- Byte inspection with `struct`, from `/tmp/autocollect/<id>/`:
  - Read 9 samples in full, including the lowest-distinct and the extreme-max/min files. All values are plausible fold enrichments, and nothing is zero-padded (low 29 mantissa bits nonzero in more than 99.8% of values).
  - Reproduced the 100% `'%.5f'` float32 round-trip and the 5,503 float32-exact count.
  - Found no byte-identical samples and no identical prefixes. The 9 equal-length pairs share at most 0.1% of values.
  - A corpus-wide MinHash scan found no pair with estimated distinct-value Jaccard above 0.05.
- Rights: read the policy sentence in the saved `citing-encode.json` that `download.sh` fetched. Direct WebFetch returned 403.
- Novelty:
  - `novelty.py --terms` matched only the 32-bit ATAC track and the staging eCLIP candidate (a different assay). Downstream had no match.
  - `--type/--instrument/--archive` returned 0/0/0.
  - `--url` crashes inside the tool on another recipe's malformed URL, so I grepped the ENCODE hosts by hand. Nine accepted `encode_*` recipes use them, none with narrowPeak or ChIP-seq files.
- Non-blocking text nits:
  - The manifest `semantic_meaning` still quotes probe-era ranges ("2k-16k distinct", "top ~0.5-2%"); the full-build figures are in the table above.
  - The README justifies the 100 distinct-value floor with ENCFF165VDC (493 distinct), although ENCFF193WRD has only 295.
