# encode4_tf_chipseq_spp_idr_peak_signal_value_f64

Per-peak **SPP signal score** (narrowPeak `signalValue`, column 7) of every
IDR-reproducible transcription-factor binding peak from ENCODE4 uniform-pipeline
**TF ChIP-seq** "IDR thresholded peaks" files (GRCh38), stored as
little-endian IEEE float64. Each sample is one experiment's preferred-default
peak file, with one value per peak in the stored row order.

## Material

- Quantity: SPP (`phantompeakqualtools` `run_spp.R`) signal value of the
  peak called on the pooled replicates. This is the ChIP tag-enrichment
  strength of a TF binding site. IDR uses the pooled peaks as the oracle list
  and keeps the peaks that are reproducible between the two pseudoreplicates
  at IDR 0.05. The probes span 3.36 to 7,780, and nearly every value in a
  file is distinct (for example 44,111 distinct out of 44,515 peaks).
- Source: ENCODE portal files of type bed narrowPeak, output_type
  `IDR thresholded peaks`, assay `TF ChIP-seq`, lab
  `ENCODE Processing Pipeline`, GRCh38, released, `preferred_default=true`.
- One pipeline step only: `tf-chip-seq-pooled-pseudoreplicated-idr-step-v-1-0`,
  with a single `ENCODE4 ... GRCh38` analysis. Two kinds of file are excluded:
  - the 432 files from the `tf-chip-seq-pseudoreplicated-idr-step-v-1-0` step,
    which come from unreplicated experiments;
  - every ENCODE3 "optimal/conservative IDR thresholded peaks" file. These
    are coordinate-sorted, so they form a different regime. The scout checked
    ENCFF710CRT and ENCFF789ZAT: only 0.04-0.09% of adjacent pairs are
    non-increasing.
- Biosamples are mostly cell lines (HepG2 235, K562 234, A549 83, HEK293 69,
  GM12878 56, MCF-7 53, ...). The selection covers 543 TF targets.

### Stored order: complete peak set in publisher order, not a ranked top-N feed

The ENCODE `chip-seq-pipeline2` IDR task (`src/encode_task_idr.py`) writes the
file as `awk '$12>=-log10(0.05)' | sort | uniq | sort -grk7 | cut 1-10`.
The published rows are therefore sorted by descending signalValue.

- Every sample is the **complete** set of peaks that passed the IDR
  threshold for that experiment. Nothing is truncated: in the probes, peak
  counts ranged from 37 to 60,005.
- The bytes keep the publisher's order. The build never re-sorts and never
  dedupes.
- As a result, each sample is a monotone, quantile-like curve over a
  heavy-tailed score. This is the main shape risk for a judge to weigh. The
  Strict v2 numbers below show that it is not a clone of any existing family.

The build **checks** the order instead of assuming it. A file whose column 7
is not non-increasing would be excluded whole and recorded in
`index/<id>/excluded.tsv`, not re-sorted. All 20 probe files were
non-increasing. Ties occur but are rare (0-8 per file).

## Selection (frozen in `sources.tsv`; see `discover.sh` and `scripts/select_files.py`)

- The search returned 3,212 records. 2,780 of them come from the pooled IDR
  step, over 2,778 experiments.
- Sorted by file accession, every 3rd file is kept (indices 0, 3, 6, ...).
  That gives **927 files from 927 distinct experiments**, 282,513,778 bytes of
  gzip (793 B to 1.85 MB each, median 239 KB).
- Analysis versions: v1.6.1 499, v1.5.1 119, v1.4.0 96, v1.8.0 66, v1.5.0 58,
  v1.8.1 43, v1.9.0 23, v1.7.0 9, v1.7.1 9, unversioned "ENCODE4 GRCh38" 3,
  v2.1.2 2. I probed at least one file of every version (20 files in all),
  and all had the same format.
- The stride keeps the output near the downstream ~100 MB per family. Taking
  all 2,780 files would roughly triple the output and add no new regime.
- Admission happens in build, because the portal does not expose peak
  counts. Files with **fewer than 1,000 peaks are excluded** and listed with
  their peak count in `index/<id>/excluded.tsv`. Gzip size runs at about
  16-21 bytes per peak. In the realized build **54 of the 927 files** fell
  below 1,000 peaks and were excluded; **0** failed the non-increasing order
  check.
- Realized output (build 2026-12-25): **873 samples, 16,070,281 values,
  128,562,248 bytes** of float64.

## Conversion

`float(column-7 token)` -> `struct.pack('<d')`, with no scaling and no
reordering.

The other columns are not emitted:

- column 5 is an integer score derived from IDR;
- column 8 is always `-1.00000`, because SPP reports no p-value. It is
  validated, not emitted;
- column 9 is the qValue;
- column 10 is the summit offset.

### Width: why float64

- IDR 2.0.x reads the oracle peak's signalValue with Python `float()`
  (binary64) and prints it with `"%.5f"` (`idr/idr.py`,
  `build_idr_output_line_with_bed6`). SPP computes the signal in R doubles.
  So the producer's value type is binary64, and the 5-decimal text is the
  archival form. Float64 is the native width here, which is a stronger case
  than the accepted H3K4me3 MACS2 recipe, where MACS2 holds a C float.
- The stored doubles are the correctly rounded binary64 values of the
  published decimals. Only 0-4 values per probe file (about 0.03%) are
  float32-exact.
- Disclosed caveat: the values sit on an exact 1e-5 lattice, so a 1e-5-scaled
  int32 would also hold them losslessly. Most tokens would also survive a
  float32 text round trip.

## Validation

- `download.sh`:
  - checks that the ENCODE data-use policy sentence is present;
  - fetches each file from `@@download`. The signed S3 redirect expires, so
    it is never pinned;
  - requires the pinned size and md5 plus a full format parse: 10 fields per
    row, a `chrN` interval with start < end, column 7 matching
    `^(0|[1-9][0-9]*)\.[0-9]{5}$`, and column 8 equal to `-1.00000`.
- `build.sh`:
  - repeats the format checks, which are fatal;
  - applies admission (at least 1,000 peaks, non-increasing column 7);
  - writes the samples, `samples.jsonl` and `excluded.tsv`;
  - treats fewer than 100 distinct values or byte-identical samples as fatal.
- `verify.sh` does not import the build parser:
  - it inflates the gzip members with zlib and re-derives every value as
    integer 1e-5 fixed point / 100000.0, which equals `float(token)`;
  - it re-decides admission for **all 927 files**, which must match
    `excluded.tsv` exactly, and compares the sample bytes;
  - it also checks the md5, column 8, the 1e-5 lattice, the stored
    non-increasing order, the index min/max (from the stored float64) and the
    distinct counts, duplicates, degeneracy (one value above 80%) and the
    manifest totals.

The parser selftest runs in download and build. An end-to-end scratch run on
the 20 probe files gave 16 samples and 4 exclusions, and passed both verify
and `gate.py`. Verify caught a single flipped byte, and it caught an
`excluded.tsv` with one row removed.

## Strict v2 check (full build, 873 samples)

`strict_v2.py gate` (width 64) on the realized build:

- Verdict: **STRONG**, with no redundant series and no fill or interleave
  warnings. best_bf is 4.29, the top op is `zl.delta_int`, the production
  geomean is 4.07 and the gap is +5.4%. The largest mode share is 0.05%.

| family | fdist | d_bf | c_top3 | clone? |
|---|---|---|---|---|
| `local:molssi_bse_gaussian_basis_exponents_coefficients_f64` | 0.517 | 1.264 | 1.278 | no |
| `local:usgs_nshm2023r2_conus_hazard_curve_afe_f64` | 0.549 | 1.213 | 1.213 | no |
| `local:usgs_nhd_hu8_flowline_route_measure_f64` | 0.607 | 0.246 | 0.264 | no |
| `local:openmc_fendl32_neutron_reaction_xs_f64` | 0.625 | 0.433 | 0.459 | no |

- fdist, d_bf and c_top3 to the other ENCODE families, from the same
  standardized library:
  - `encode_histone_h3k4me3_macs2_narrowpeak_fold_enrichment_f64`: 1.17,
    0.165, 0.729. That family is coordinate-sorted, with a heavy repeat
    dictionary.
  - `encode4_dnase_hotspot2_peak_density_signal_f64` (the sibling, now
    accepted): 1.26, 0.723, 1.286.
  - `encode_eclip_rbp_input_normalized_peak_log2_enrichment_f64`: 1.93,
    1.875, 2.651.
  - `encode_rsem_total_rnaseq_transcript_expected_count_f64`: 1.74, 0.833,
    1.397.
- The author phase pre-check used 16 probe files and gave the same verdict
  (best_bf 3.33, gap +7.9%).

## License

ENCODE Data Use Policy for External Users: "External data users may freely
download, analyze and publish results based on any ENCODE data without
restrictions. This applies to all datasets, regardless of type or size"
(https://www.encodeproject.org/help/citing-encode/). Cite the file accessions
in `sources.tsv`.
