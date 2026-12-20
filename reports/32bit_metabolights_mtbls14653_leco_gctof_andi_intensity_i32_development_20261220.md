# MetaboLights MTBLS14653 LECO GC-TOFMS ANDI intensity int32 development

## Outcome

Accepted `metabolights_mtbls14653_leco_gctof_andi_intensity_i32`. Each sample is the complete ANDI-MS `intensity_values` record variable of one LECO Pegasus IV GC-TOFMS electron-ionization run. The source stores it natively as big-endian `NC_INT` (`raw_data_intensity_format = 'Long'`), and it is emitted as little-endian int32.

This is new content in a known modality, not a new modality. Mass-spectrum ion abundance is already in the corpus:
- as u16: `metabolights_mtbls13943_agilent_gcms_abundance_codes_u16` (Agilent single-quadrupole packed codes) and `pride_pxd073787_timstof_scp_ms1_peak_intensity_u16`;
- as float32: `zenodo_marine_dom_positive_ms1_f32` locally and `zenodo_marine_dom_intensity_f32` downstream.

This recipe adds the first native integer GC-TOF detector-count stream at 32 bits. Strict v2 measured it OK: the nearest family is `tr_ood:imdb_num_votes_u32` at fdist 0.2145 (d_bf 0.19, c_top3 0.20, not a clone), and gap_pct is -6.44.

## Source and rights

- Source: EMBL-EBI MetaboLights study MTBLS14653, an exometabolomics study of *E. coli* O157:H7 in the lettuce phyllosphere. The files are `FILES/DERIVED_FILES/<run>.cdf`: ChromaTOF ANDI-MS (ASTM E2077) netCDF CDF-1 exports of the 185-run GC-MS assay.
- License: CC0 1.0. `i_Investigation.txt` contains `Comment[License]	CC0 1.0 Universal` (Study Identifier MTBLS14653, public release 2026-06-11, Revision 1). This is the study-level grant covering the study's data files. `download.sh` re-checks the exact line on every run.
- Pinning: 48 runs, each with its exact size and SHA-256 in `runs.tsv`. Each pinned SHA-256 equals the upstream `HASHES/data_sha256.json` value, and download.sh re-checks this.
- Metadata files (investigation, sample sheet, assay table, hash list) are checked by content but not hash-pinned. MetaboLights may revise metadata.
- Material: lettuce leaf apoplast and surface-wash extracts. No human subjects or personal data.

## Shape and conversion

- Natural record: one GC-TOFMS injection, i.e. one ANDI file. This matches the accepted `metabolights_mtbls13943` precedent (`gcms_full_scan_acquisition_run`).
- Each run has 14,726-14,756 scans at about 17 spectra/s. Nominal m/z is 85..500, ascending within each scan, and the exporter omits zero-intensity masses.
- The netCDF header is parsed per file; no offsets are hard-coded:
  - record variables are exactly `mass_values` (NC_SHORT, padded vsize 4; pad = `0x8001` NC_FILL_SHORT) and `intensity_values` (NC_INT, vsize 4), so recsize = 8;
  - file size = record start + numrecs × 8;
  - sum(`point_count`) == numrecs;
  - every scan's `total_intensity` equals the exact sum of its point intensities.
- Selection:
  - only `experimental sample` runs are used; the 17 pooled-QC injections are excluded, and batch 220427cmgsa is entirely QC;
  - 12 evenly spaced runs are taken per batch (220425cmgsa, 220426cmgsa, 220721cKCsa, 220722cKCsa);
  - the selection covers both timepoints, both tissues and both treatments.
- `mass_values` and the per-scan arrays are not emitted.
- The full experimental population (168 runs, about 2.5 GB of primary output) exceeds the 1 GB cap, which is why a subset is used.

## Accepted output

- Samples: 48 (one per run)
- Primary values: 181,717,497
- Primary bytes: 726,869,988
- Sample size: 3,416,601 to 4,363,002 values; median 3,743,382
- Download: 1,523,201,448 bytes (48 whole .cdf files)
- Value range: 1 to 26,252,562
  - per-run maxima: 7,417,187 to 26,252,562; all 48 runs exceed 2^16 and 18 reach 2^24
  - values above 65535: 1,648,393 (0.907%), between 0.121% and 2.639% per run
  - values above 255: 25.9%
- Degeneracy: at least 23,621 distinct values per run, top value share at most 1.09%, ANDI `flag_count` 0, no empty scans

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, run by me: rc=0. It re-derives every value through an independent header walker and `struct.iter_unpack('>h2si')`, and matches all sample SHA-256 values, index rows and manifest totals.
- Independent raw cross-check: my own minimal decode (numrecs at header offset 4, record start = size − 8·numrecs) of 20,000 random records in each of 4 runs gave 0 mismatches against the samples. Pad is `8001` and m/z is 85..500.
- Bytes:
  - quantiles of 4 runs across batches: p50 52-246, p99 9.8k-190k;
  - even share 0.497-0.499, near-uniform mod-16 residues, and all 256 low-byte values among values above 2^16, so there is no lattice and no widening;
  - the high tail shows smooth chromatographic peak shapes;
  - 48 of 48 distinct sample and source hashes, and no repeated biological sample.
- Width: native `Long` storage, with real abundant-ion peaks up to 2^24.6. About 99.1% of values would fit in u16. That is comparable to the accepted Hi-C u32 counts (1.20% above 2^16), so the width is not hollow.
- Homogeneity:
  - the ANDI globals are identical across batches (EI, electron multiplier, 250 °C source, constant resolution, 0.2 ms scan time);
  - detector potential takes 5 autotune settings (−1670 to −1806 V), and per-run intensity levels overlap across them, so these are not separate regimes;
  - the assay table's "TripleTOF 6600" MS block is a metadata copy-paste error, contradicted by the Pegasus IV chromatography column, the protocol's MS-parameter text and the ANDI headers.
- Rights: the live `i_Investigation.txt` re-probed and confirms the CC0 line. The scripts contain no credentials, and `build.sh` uses only local files.
- Novelty:
  - `novelty.py --terms` and a grep over `datasets/`, `attempts/` and `pipeline/` find only this candidate;
  - `--url` crashes on an existing manifest (a known IPv6-parse bug), so I fell back to grep;
  - `--type/--instrument/--archive` finds the same type only at 16 bits.
  - Strict v2 lists for redundant series, sibling clones, fill and interleave are all empty.
