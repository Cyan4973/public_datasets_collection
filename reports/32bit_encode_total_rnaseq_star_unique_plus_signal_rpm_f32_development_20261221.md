# ENCODE total RNA-seq plus-strand unique-read RPM signal float32 development

## Outcome

Accepted `encode_total_rnaseq_star_unique_plus_signal_rpm_f32`.

It is the first RNA-seq coverage signal family in the corpus. It differs from these accepted recipes:

- `encode_atac_fold_change_signal_f32`: a different assay (ATAC-seq), with continuous MACS2 fold-change ratios.
- `encode_rnaseq_star_bam_template_length_i32`: integer fragment lengths read from BAMs.
- `ncbi_geo_grch38_rnaseq_raw_counts_u32`: integer read counts per gene.

Here each value is the reads-per-million-normalized plus-strand pile-up of uniquely mapped reads over one constant-coverage bedGraph interval of chr22. STAR writes it as `%.5f` text of `count × 1e6 / N_unique`, and bedGraphToBigWig stores it as IEEE binary32.

Strict v2 verdict: STRONG. The nearest family is the ENCODE ATAC fold-change recipe, at fdist 0.356 and d_bf 0.56, with a production gap of -34.3%.

## Source and rights

- Source: ENCODE Portal search for released GRCh38 total RNA-seq bigWig files with output_type "plus strand signal of unique reads", lab ENCODE Processing Pipeline. On 2026-12-21 it returned 1,236 files.
- Selection, frozen in `sources.tsv`:
  - analysis step `bulk-rna-seq-star-signal-generation-step-v-1-0` (ENCODE4 v1.1.0–v1.2.4, GRCh38 V29), 881 files; the 355 ENCODE3 V24 tracks are dropped;
  - one file per experiment (lowest replicate), leaving 607;
  - one experiment per biosample term, leaving 217, all kept.
- Biosample classes: 82 primary cells, 76 tissues, 40 cell lines, 19 in-vitro differentiated.
- Pipeline releases: v1.2.3 134, v1.2.1 51, v1.1.0 19, v1.2.4 13.
- Bytes: public S3 `encode-public.s3.amazonaws.com`, anonymous HTTPS range requests. Each file's header, full-resolution R-tree index and contiguous chr22 block span were fetched: 629,488,278 bytes in 651 HTTP-206 parts. The 217 whole files total 34.5 GB.
- Each part is checked for Content-Range against the pinned file size, and its sha256 is recorded in `download_plan.tsv`.
- License: ENCODE Data Use Policy for External Users: "External data users may freely download, analyze and publish results based on any ENCODE data without restrictions. This applies to all datasets, regardless of type or size." `download.sh` re-fetches the page and fails if this sentence is missing. It is the same basis as the three accepted ENCODE recipes.

## Shape and conversion

- Natural record: one bigWig track, restricted to the pinned chr22 subset, as in the ATAC precedent.
- Each chr22 data block is zlib-inflated in genomic order, and only type-1 (bedGraph) sections are accepted.
- The float of each `<IIf` item is written unchanged as little-endian float32.
- Interval coordinates are validated (monotone, non-overlapping, within chromosome bounds, agreeing with the R-tree leaves) but not emitted.
- Every file must fit one RPM lattice: `|v − k·step| ≤ 0.5e-5 + ½·ulp32(v)` for integer `k ≥ 1`, with the smallest value at `k = 1`. Download, build and verify all enforce this; verify uses its own implementation.
- Excluded:
  - minus strand (symmetric sibling);
  - "signal of all reads" tracks (multi-mapper weights break the lattice);
  - polyA, small RNA, eCLIP and PRO-cap assays.

## Accepted output

- Primary samples: 217
- Primary values: 102,866,547
- Primary bytes: 411,466,188

| Statistic | Min | Median | Max |
|---|---|---|---|
| Values per sample | 28,220 | 380,409 | 2,041,250 |
| RPM step | 0.002455 | 0.008695 | 0.06026 |
| Implied unique reads | 16.6M | 115.0M | 407.2M |
| lattice_k_max | 393 | 4,770 | 293,800 |
| Distinct values per sample | 367 | 2,312 | 7,795 |
| Mode fraction | 1.6% | 5.8% | 17.2% |
| Per-sample max | 5.84 RPM | 68.2 RPM | 1,295 RPM |

- Zero fraction: 0. STAR writes only covered intervals.
- Aggregate SHA-256 of the samples in index order: `b44728e44a6d0103b6ec0a00bccb9428ffced3ecfbc6d4b283050c08e0551554`

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** I re-ran it and it exited 0. Its parser is independent of the build's (R-tree overlap query, `struct.iter_unpack`, its own lattice fit), and it matched all 217 samples byte-for-byte.
- **Selection:** re-running `scripts/select_files.py` on the frozen search JSON reproduced `sources.tsv` byte-identically.
- **Scripts:** `build.sh` reads only `.data/downloads`. No script contains credentials.
- **Bytes:** I decoded 9 samples with `struct` (size extremes, quartiles, and the deepest libraries).
  - Values are positive near-multiples of a per-file step, with residual about 1e-5.
  - Shallow libraries are dominated by k=1–3. Deep libraries (step ≈ 0.0027) peak at k=4–9, which fits their depth.
  - Each sample uses 11–18 distinct float exponents.
  - float32 is the native bigWig storage, not a widened code.
- **Raw intervals:** I decoded the chr22 spans of 4 files. Contiguous intervals never repeat a value (0 of 4.4M pairs). The 1–9% of equal neighbours fall only across uncovered gaps, so the README's "adjacent items never repeat" means contiguous items.
- **Duplicates:** 217 distinct sha256 values, 217 distinct experiments, and no two RPM steps within 1e-5 relative. No library appears twice.
- **License:** I read the policy text in the downloaded page JSON; it covers all ENCODE datasets regardless of type.
- **Novelty:** `novelty.py` (URL, terms, type/instrument/archive, vocabulary) finds no RNA-seq coverage-track family locally or downstream.
- **Homogeneity:** one assay, output type, analysis-step version, unit and chromosome. The per-library step varies continuously with sequencing depth. That is inherent to RPM tracks, not a mix of separable regimes.
