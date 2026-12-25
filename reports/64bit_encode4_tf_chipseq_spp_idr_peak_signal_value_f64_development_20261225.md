# ENCODE4 TF ChIP-seq SPP + IDR peak signal float64 development

## Outcome

Accepted `encode4_tf_chipseq_spp_idr_peak_signal_value_f64`. It is the corpus's first transcription-factor ChIP-seq family at any width, and its first SPP peak-caller score.

- **What a sample is:** the per-peak SPP signal score (narrowPeak column 7) of one ENCODE4 TF ChIP-seq experiment's preferred-default pooled-pseudoreplicated "IDR thresholded peaks" file.
- **Row order:** the rows stay in the order ENCODE stores them. The pipeline sorts the file by descending signal (`sort -grk7`).
- **Other ENCODE narrowPeak f64 families:** three exist, all from other assays and peak callers:
  - `encode_histone_h3k4me3_macs2_narrowpeak_fold_enrichment_f64` (MACS2 fold enrichment, coordinate order);
  - `encode4_dnase_hotspot2_peak_density_signal_f64` (hotspot2 cut density);
  - `encode_eclip_rbp_input_normalized_peak_log2_enrichment_f64` (eCLIP log2 enrichment).
- **Novelty label:** new content in a known modality, not a new modality.

## Source and rights

- **Source:** ENCODE portal, lab `ENCODE Processing Pipeline`.
  - Released GRCh38 TF ChIP-seq bed narrowPeak files, output_type `IDR thresholded peaks`, `preferred_default=true`.
  - One `ENCODE4 … GRCh38` analysis per file (v1.4.0 to v2.1.2).
  - Analysis step `tf-chip-seq-pooled-pseudoreplicated-idr-step-v-1-0`.
  - Fetched through `/files/<acc>/@@download/<acc>.bed.gz`, which redirects to the public encode-public S3 bucket.
- **Population:** 2,780 files over 2,778 experiments, out of 3,212 records for the unfiltered search. The judge re-probed both counts on 2026-12-25.
- **Excluded upstream:**
  - the 432 files from the unreplicated `tf-chip-seq-pseudoreplicated-idr-step-v-1-0` step;
  - the ENCODE3 optimal/conservative IDR files, which are coordinate-sorted.
- **Selection:** sorted by accession, every 3rd file kept. That gives 927 files from 927 distinct experiments and 282,513,778 bytes of gzip. Each file is pinned by accession, file_size and md5 in `sources.tsv`. No value-based selection.
- **License:** ENCODE Data Use Policy for External Users: "External data users may freely download, analyze and publish results based on any ENCODE data without restrictions. This applies to all datasets, regardless of type or size".
  - `download.sh` re-checks this sentence on every run.
  - The same policy backs the other accepted `encode_*` recipes.

## Shape and conversion

- **One natural record = one file:** the column-7 vector of every row, in stored order. Each sample is the complete IDR-passing peak set, not a top-N cut.
- **Quantity:** the SPP (run_spp.R) signal value of the pooled oracle peak. IDR reads it as a Python double and writes it with `%.5f`, so every value lies on an exact 1e-5 lattice.
- **Conversion:** `float(token)` then `struct '<d'`. No rescaling, re-sorting or dedupe.
- **Columns not emitted:** 5 (score), 8 (always -1.00000, enforced, which proves SPP rather than MACS2), 9 (qValue) and 10 (summit offset). They are validated only.
- **Admission in build:** files with fewer than 1,000 peaks are excluded whole and listed in `excluded.tsv`. The same goes for any file whose column 7 is not non-increasing; none failed that check.
- **Width:** float64 is the producer's type.
  - Only 0.032% of the stored doubles are float32-exact.
  - This follows the accepted `%.5f`-to-f64 precedent (`encode_histone_h3k4me3_macs2_narrowpeak_fold_enrichment_f64`).
  - Disclosed caveat: a 1e-5-scaled int32 could also hold the values.

## Accepted output

| Item | Value |
|---|---|
| Pinned files | 927 (282,513,778 gzip bytes) |
| Excluded (< 1,000 peaks) | 54 (37 to 943 peaks); 0 excluded for order |
| Primary samples | 873 |
| Biosamples / targets | 67 / 510 (HepG2 224, K562 214, A549 80, HEK293 63, GM12878 54, MCF-7 49; CTCF 40) |
| Biosample classes | 831 cell line, 18 tissue, 17 primary cell, 7 in vitro differentiated |
| Primary values | 16,070,281 |
| Primary bytes | 128,562,248 (little-endian IEEE float64) |
| Peaks per sample (min / median / max) | 1,013 / 14,171 / 103,218 |
| Value range | 2.00013 to 93,408.21534 |
| Per-file median (min / p50 / max) | 16.06 / 42.21 / 240.98 |
| Distinct/n (min / p10 / median) | 0.703 / 0.9976 / 0.999 |
| float32-exact values | 5,110 (0.032%) |
| Strict v2 | STRONG |

**Strict v2 detail:**
- best_bf 4.286, top op `zl.delta_int`, gap +5.37%, mode share 0.0005.
- Nearest family: `molssi_bse_gaussian_basis_exponents_coefficients_f64` at fdist 0.517, d_bf 1.264, c_top3 1.278.
- The ENCODE narrowPeak siblings are at fdist 1.17 to 1.93.
- No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** re-ran `gate.py`; PASS with no warnings.
- **Verify:** re-ran `verify.sh`; OK in 41 s.
  - It does not import the build module.
  - It re-derives every sample byte for byte with its own zlib and integer fixed-point parser.
  - It re-decides admission for all 927 files against `excluded.tsv`.
- **Build:** `build.sh` and `build_samples.py` use only `sources.tsv` and the local `.data/downloads` files.
- **Bytes** (struct, 12 evenly spaced samples, then all 873):
  - every sample is non-increasing and on the 1e-5 lattice;
  - the version groups v1.4.0 to v2.1.2 have median-of-medians 31 to 54, so there is no regime split;
  - no two samples share their first or last 20 values;
  - the largest single-value share is 0.0084.
- **Bytes against the source:** ENCFF679GGX, ENCFF099RDJ and ENCFF643FQU match float(column 7) of the gzip rows exactly, in order.
- **Outliers:**
  - The 93,408 maximum is ENCFF099RDJ (PKNOX1, K562), with neighbouring peaks at 66,428 and 64,027. PKNOX1 gives the top three maxima across three cell lines, so this is a genuine heavy tail.
  - The lowest distinct ratio, 0.70, is ENCFF679GGX (CTCF, GM13976): fixed 160 bp peaks with coarse signal levels. This is a natural sample.
- **Rights:** read the saved `citing-encode.json` and confirmed the no-restrictions sentence. No credentials in any script. No personal data.
- **Novelty:**
  - `novelty.py --terms` found no matches anywhere.
  - `--type/--instrument/--archive` gave 0/0/0.
  - `--url` crashes on a bracketed URL in an existing recipe (a tool bug), so I grepped the manifests by hand. None of the 12 ENCODE recipes is TF ChIP-seq, SPP or IDR.
- **Remaining caveats:**
  - Each sample is a monotone, quantile-like curve. That is ENCODE's own stored order, not a ranked top-N feed.
  - About half the samples are HepG2 or K562.
  - The manifest's `semantic_meaning` and the README still quote the scout's probe figures (range 3.36 to 7,780; "ties 0-8 per file"), labelled as probes. The realized range is 2.00013 to 93,408.2, and one file has about 9.9k ties.
