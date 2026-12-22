# MSL SAM QMS raw pulse-counter uint32 development

## Outcome

Accepted `nasa_pds_msl_sam_qms_spyr_raw_pulse_counts_u32`. This is the raw ion pulse-counter register of the Sample Analysis at Mars (SAM) quadrupole mass spectrometer (QMS) on Curiosity, kept for every solid-sample pyrolysis (EGA plus GC-MS, mode `spyr`) experiment in the PDS Level-0 volume.

It is a new quantity within the MSL SAM archive. The accepted SAM recipes cover different instruments and files: the GC thermal-conductivity detector (`nasa_pds_msl_sam_gc_tcd_raw_chromatogram_u16`) and the tunable laser spectrometer (`nasa_pds_msl_sam_tls_laser_scans_i16`). Quadrupole mass-spectrometer counts already exist at 32 bits through `nasa_pds_maven_ngims_l1b_neutral_counts_u32`. That recipe holds calibrated peak-top counts per integer mass from orbit; this one holds raw per-DAC-step counts that trace across peak profiles during oven ramps. The novelty is therefore labelled new content in a known modality. Strict v2 measures it as STRONG: the nearest family is `eclipse_physical_dose_grid_u32` at fdist 0.676, and NGIMS is not among the 10 nearest.

## Source and rights

- Source: NASA PDS Geosciences Node, volume `MSL-M-SAM-2-RDR-L0-V1.0` (`mslsam_1xxx`, bundle `urn:nasa:pds:msl_sam`), https://pds-geosciences.wustl.edu/msl/msl-m-sam-2-rdr-l0-v1/mslsam_1xxx/data/
- Product set: every `sm<eid>f<sol>rdr0__spyr_qms_rawqmsx` LIDVID in `collection_data_level0_inventory.csv` (114 products, sols 83-4904).
  - Pinned in `sources.tsv` (SHA-256 `4f716fa615bf628805d148ae79213ac92baf09737626079d8df2821494c19d42`) with label SHA-256s, FILE_RECORDS and table sizes.
  - Table SHA-256s are recorded at download time.
- Downloaded: 2,931,525,402 bytes. That is 114 PDS3 labels plus 114 fixed-length 65-byte-record ASCII tables, and the inventory.
- License: CC0-1.0 under NASA's science data license (https://science.data.nasa.gov/about/license). Data from NASA-led missions, "including observations, engineering, calibration, and auxiliary data", are CC0 unless the file carries a restrictive notice.
  - SAM was built and is operated by NASA GSFC; label `PRODUCER_INSTITUTION_NAME = "GODDARD SPACE FLIGHT CENTER"`.
  - No label and not the volume `aareadme.txt` carries a restrictive notice.

## Shape and conversion

- Natural record: one SAM experiment's raw QMS table. One sample per experiment, every record in file order, at a constant 20 ms per record.
- Primary field: `PULSE COUNTER`, label ASCII_INTEGER at START_BYTE 36, BYTES 15, "Raw value of pulse counter at TIME".
  - Leading spaces are stripped and the text is parsed as an unsigned decimal, asserted to satisfy 0 <= v < 2^32.
  - Values are written as little-endian uint32. Nothing is trimmed, resampled, de-interleaved or rescaled.
- Not emitted: TIME, DAC ID, DAC VALUE and RF COUNTER.
- The stream follows the instrument's own step sequence:
  - DAC 1 mass scans (about 61% of records);
  - short DAC 2/5/6 reference or tuning phases;
  - a 256-step DAC 29 sweep in 54 later runs;
  - DAC 0/20 idle states.

  All of these are readings of the same detector counter in the same unit.
- Dead-run rule: drop a run when more than 95% of its values are zero or it has fewer than 100 distinct values.
  - It removed 15 early runs (EIDs 25030-25113, sols 83-352). Every one is DAC ID 0 in all of its records (the QMS never stepped), 99.8% zero, with 48-72 distinct values.
  - Live runs from the same period, such as EID 25032 at sol 85, are kept.
- Width: every kept sample has values above 65,535. Values need up to 20 bits (maximum 775,038), so uint32 is the narrowest standard type that holds them; the top byte is never used.

## Accepted output

- Products pinned and fetched: 114
- Runs dropped by the dead-run rule: 15
- Primary samples: 99 (sols 85-4904)
- Primary values: 42,445,894
- Primary bytes: 169,783,576
- Minimum sample: 203,977 values
- Median sample: 381,101 values
- Maximum sample: 897,838 values
- Value range: 0 to 775,038
- Values above 65,535: 173,959 (0.41%), present in all 99 samples
- Zeros: 20,650,390 (48.65%); per sample 0.31-0.84, median 0.41
- Aggregate decoded SHA-256 (samples concatenated in index order): `e6a6cee87139598e61a7100fd270c7f41cab680efa055be9ad045b3e24f3f141`
- Strict v2: STRONG.
  - best_bf 5.62 (`zl.tokenize_numeric_sorted`), gap -2.47%.
  - Nearest family `eclipse_physical_dose_grid_u32`, fdist 0.676.
  - No redundant series, sibling clones or interleave warnings. One fill warning (mode share 0.82 on the gate's subsample); see Judge checks.

## Judge checks

- Mechanics: `gate.py` passes with no warnings, and the manifest totals equal the index and the files on disk.
- Reproducibility: I ran `verify.sh` myself and it passed. Its parser is independent of the build parser; it re-applies the dead-run rule and compares every value and every index statistic. `build.sh` reads only local downloads.
- Bytes: I decoded 7 samples (sols 85-4904) with `struct('<I')`, and every value equals the PULSE COUNTER column re-parsed from the .tab files.
  - Bit lengths are heavy-tailed, roughly log-uniform up to 16 bits, with about 0.8% of values at 17-20 bits.
  - Cadence is 0.02 s in every run I checked, apart from rare data gaps.
  - Consecutive samples share at most 0.74% equal nonzero positions, so there are no near-duplicates.
- Fill warning, justified: the zeros are real register readings.
  - Within DAC 1 mass scans, 17-36% of steps are empty m/z.
  - The rest are DAC 0/20 idle states. In the 7 runs above 80% zero, one contiguous DAC 0 block covers about 73% of the run, but each of those runs still holds about 155k scan records, as many as a typical run.
  - Trimming inside a record would go against collect-not-prepare. I accepted it as native, following the precedents of the Azure invocation zeros and segmentation background.
- Rights: I fetched the NASA license page and read the CC0 sentence. A grep of all 114 labels and the live `aareadme.txt` for licen/copyright/restrict returns nothing. There are no credentials and no personal data.
- Novelty:
  - `novelty.py --url` crashes on a known tool bug, so I grepped instead. Only the two accepted SAM recipes use this volume, and they read other files.
  - The term, type, instrument and archive queries found no rawqmsx or SAM QMS material locally or downstream.
  - The labelling is honest: QMS counts already exist at u32 through MAVEN NGIMS.
- Minor documentation nit, not blocking: the manifest's `representation_notes` still quote the pre-build probe ("most live runs", maxima 72k-207k). The realized build has values above 65,535 in all 99 runs and per-run maxima of 68,574-775,038, as the README states correctly.
