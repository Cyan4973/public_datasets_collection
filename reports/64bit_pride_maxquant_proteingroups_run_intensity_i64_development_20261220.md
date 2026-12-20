# PRIDE MaxQuant proteinGroups raw run intensity int64 development

## Outcome

Accepted `pride_maxquant_proteingroups_run_intensity_i64`. The material is the raw label-free protein-group MS1 intensities that MaxQuant writes to the `Intensity <experiment>` columns of `proteinGroups.txt`. The source is the author-deposited tables of 150 CC0 PRIDE projects. Values are stored exactly as printed, as little-endian int64.

This family is distinct from the three accepted PRIDE recipes: `pride_pxd077146_exploris_ms1_profile_mz_f64`, `pride_pxd073787_timstof_scp_ms1_peak_intensity_u16` and `pride_pxd087434_timstof_ms1_tof_index_u32`. Those preserve raw spectral arrays decoded from mzML/TDF runs. This recipe preserves a protein-level quantification product: the summed precursor-ion intensity per protein group and experiment. It comes from different files and is a different quantity. Neither the local nor the downstream corpus has proteomics quantification tables at any width.

## Source and rights

- Source: PRIDE Archive REST API v3 (project records and file listings) plus the public FTP tree `ftp.pride.ebi.ac.uk/pride/data/archive/{yyyy}/{mm}/{PXD}/proteinGroups.txt`, read over HTTPS with HTTP fallback.
- Pins: 170 projects in `scripts/projects.tsv` (accession, fileSizeBytes, archive path, Intensity column count). The tables total 652,658,815 bytes. PRIDE publishes no checksums, so every index row records `source_sha256` and download writes `checksums.sha256`.
- License: every project record carries `"license": "Creative Commons Public Domain (CC0)"`. `download.sh` re-fetches each record and fails without that exact string. It also re-applies the instrument, quantification-method, size and path gates.
- Selection (`discover.sh`, 2026-12-20): v3 keyword search `proteinGroups` (2,987 projects); then published 2025-01-01..2026-12-20, modern quadrupole Orbitrap instruments only and no labeled method (434); then CC0 with exactly one uncompressed table of at most 15 MB (337); then a 256 KiB header probe for a MaxQuant layout, no SILAC/TMT/ratio columns, no Perseus row and integer-only cells (170).

## Shape and conversion

Each natural record is one project's `proteinGroups.txt`, a matrix of protein groups × experiments from one MaxQuant analysis. The primary columns are every `^Intensity .+` header, in header order. The bare `Intensity` sum column is used only for the 4 single-experiment tables that lack per-experiment columns.

Never used: `LFQ intensity`, `iBAQ`, SILAC `Intensity L/M/H`, `Reporter intensity` and ratio columns. Tables with labeled-design columns are rejected outright. Rows flagged `+` in Reverse, Potential contaminant (or Contaminant) or Only identified by site are dropped.

Every kept cell must be exact integer text that fits int64, otherwise the whole table is excluded and never rounded. Zeros are MaxQuant's "not quantified" value and are kept. Values are laid out column-major (experiment 1's protein vector, then experiment 2's, and so on) and packed with `<q`.

int64 is the smallest exact integer container. 2.1% of values exceed 2^32, up to 9.65e12. float32 cannot represent many of these 5-significant-digit integers exactly.

## Accepted output

- Pinned tables downloaded: 170 (652,658,815 bytes)
- Excluded whole for non-integer text found past the probe prefix: 19
  - 15 MaxQuant 2.x round-trip text (`1591799999.9999998`)
  - 2 exponent text (`2.1988E+11`)
  - 2 sub-1e4 5-significant-digit decimals (`9814.9`)
  - The README groups these as 17 + 2; the true split is 15/2/2.
- Skipped as a byte-identical duplicate: 1 (PXD046775 = PXD046773)
- Primary samples: 150 (1,786 experiment columns)
- Primary values: 3,164,200
- Primary bytes: 25,313,600
- Sample size: minimum 10 values, median 12,864, maximum 203,976
- Zeros: 1,051,035 (33.2%)
- Values at or above 2^32: 66,714 (2.1%)
- Maximum value: 9,653,300,000,000
- Aggregate decoded SHA-256, samples concatenated in accession order: `1e17b0929898b1ff0375e4d70d5c69417665341d13f5f1f632c29c6b797f4629`
- Instruments: Q Exactive HF 53, Q Exactive 32, Fusion Lumos 20, Exploris 480 15, HF-X 9, QE Plus 9, Fusion 8, Eclipse 2, Exploris 240 2

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** PASS, run by the judge. The independent csv-module re-parse matched all sample bytes, index fields, the exclusion set, the duplicate and the manifest totals.
- **build.sh:** local-only. No network calls and no credentials in any script.
- **Bytes:** all 150 samples read with `struct`.
  - Nonzero values have at most 5 significant digits: 5 in 90%, 4 in 9%, 3 in 0.9%.
  - Nonzero range is 1.03e4..9.65e12, median about 3.7e7.
  - High bytes: byte 4 is nonzero in 2.108% of values, byte 5 in 0.002%, and bytes 6-7 never. This is an honest roughly 40-bit integer quantity in its smallest exact container.
  - Duplicates: no repeated nonzero column within a sample, no all-zero column, and no identical run vector across projects.
  - Selected headers are per-experiment names only. Names such as `L1_1` are experiment labels, not SILAC channels.
- **Fill warning (mode share 0.80):** the maximum over the sampled files, from PXD088374 at 80.3% zeros. Only 4 of 150 samples are at or above 80% zeros, all sparse fractionated designs; the median is 25.7% and the corpus-wide share is 33.2%. Justified because MaxQuant writes 0 for "not quantified".
- **Sample shape:** each run column has a median of 1,575 values, so one matrix per project does not evade the median floor. The tiny samples are complete genuine tables, e.g. PXD074388: 94 rows, 83 contaminant-flagged, 1 site-only.
- **Rights:** all 150 emitted project records say CC0, and a live re-fetch of PXD088374 confirmed CC0 with MaxQuant.
- **Novelty:** `novelty.py` found URL and term matches only for this candidate. The type, instrument and archive queries returned 0.
- **Breadth:** Strict v2 STRONG. The nearest family is local `bitcoin_block_output_amounts_i64` (fdist 0.4146, d_bf 0.64, c_top3 0.79), and gap_pct is -14.07.
- **Known biases (documented, homogeneity-positive):** whole-table exclusion keeps only all-integer tables with no nonzero value below 1e4, which favours MaxQuant 1.x-style output. The 15 MB size cap skips very wide studies.
