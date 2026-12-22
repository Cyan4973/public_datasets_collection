# MSL SAM QMS raw Level-0 pulse-counter counts, solid-sample pyrolysis experiments (uint32)

Raw ion pulse-counter readings of the Sample Analysis at Mars (SAM) quadrupole
mass spectrometer (QMS) on the Curiosity rover. Each sample is one whole
solid-sample pyrolysis experiment (EGA plus GC-MS, mode `spyr`): the
`PULSE COUNTER` column of the Level-0 table
`sm<eid>f<sol>rdr0__spyr_qms_rawqmsx_<n>.tab`, every record in file order,
stored as little-endian `uint32`.

- Source: NASA PDS Geosciences Node, volume `MSL-M-SAM-2-RDR-L0-V1.0`
  (`mslsam_1xxx`, bundle `urn:nasa:pds:msl_sam`),
  https://pds-geosciences.wustl.edu/msl/msl-m-sam-2-rdr-l0-v1/mslsam_1xxx/data/
- License: CC0-1.0, under NASA's science data license
  (https://science.data.nasa.gov/about/license): "Unless the data file is marked
  with a restrictive notice or license, data that is provided from a NASA-led
  mission including observations, engineering, calibration, and auxiliary data
  are licensed as Creative Commons Zero." SAM was built and is operated by NASA
  GSFC. No pinned label or the volume readme carries a restrictive notice.
  This is the same archive as the accepted
  `nasa_pds_msl_sam_gc_tcd_raw_chromatogram_u16` and
  `nasa_pds_msl_sam_tls_laser_scans_i16` recipes, which use other files from
  it.

## Scope

- The pinned set is every `*__spyr_qms_rawqmsx` LID in
  `collection_data_level0_inventory.csv` (114 products, sols 83-4904,
  2012-2026). All 114 labels give `MSL:SAM_EXPERIMENT_DESCRIPTION = "Solid
  sample pyrolysis with GCMS"` and the same 65-byte, 5-column table geometry.
- Excluded on purpose: the other rawqmsx experiment types. These are `adir`
  (atmosphere direct ingest, 42), `sder` (derivatization, 13) and
  `ange`/`cgas`/`csol`/`scmb` (calibration and combustion, 10). Each is a
  different experiment regime.
- The download is 2,930,898,111 bytes (tables plus labels) and 555,332 bytes
  (inventory), about 2.93 GB in all. This is the whole spyr population. The
  card estimated 4.2 GB; the real sizes are pinned in `sources.tsv`.
- Primary output is at most 45,079,457 values x 4 B, about 180 MB before
  dead-run drops.

## Conversion

Each table is fixed-length ASCII. There is a header row, then `ROWS` records
of 65 bytes ending in CRLF:
`TIME(13),"DAC ID"(8),"DAC VALUE"(11),"PULSE COUNTER"(15),"RF COUNTER"(12)`.
`PULSE COUNTER` (label: "Raw value of pulse counter at TIME", ASCII_INTEGER,
START_BYTE 36, BYTES 15) is stripped and parsed as an unsigned decimal integer.
The parser asserts 0 <= v < 2^32 and writes values as LE uint32 in file order.

- One sample per experiment. Nothing is trimmed, resampled or reordered.
- Records are not de-interleaved by DAC ID. Every record is a reading of the
  same detector counter during one ~20 ms QMS step; DAC ID only says which
  DAC was stepping. Per-sample DAC ID histograms go into the index.
- `TIME`, `DAC ID`, `DAC VALUE` and `RF COUNTER` are not emitted. RF COUNTER
  is a slowly incrementing register.

**Dead-run rule.** A whole run is dropped when more than 95% of its values are
zero or it has fewer than 100 distinct values. Drops are listed in
`filtered/<id>/build_summary.json`. Range probes found early tables (EIDs 25030
and 25062, about 11.4 MB each) that are zero everywhere.

The screener suggested a >50%-zero threshold. I did not use it: uniform
40-chunk range probes of 14 live runs gave whole-run zero fractions of 0.36 to
0.86. A 50% cut would drop about 40% of genuine experiments, whose QMS sits
idle (DAC ID 0/20, zero counts) through long GC or oven phases. Kept runs
retain these zeros, because they are the real register output. The index
records `zero_fraction` and `gt_65535_fraction` for every sample.

## Realized build (2026-12-22)

- 114 products fetched (2,931,525,402 bytes under `.data/*/<id>`), 99 samples
  kept, 42,445,894 values, 169,783,576 bytes. Values per sample range from
  203,977 to 897,838, with a median of 381,101. Kept sols run from 85 to 4904.
- 15 runs were dropped by the dead-run rule, all from early in the mission
  (sols 83-352): EIDs 25030, 25035, 25039, 25042, 25046, 25057, 25062, 25065,
  25070, 25075, 25081, 25085, 25089, 25092 and 25113. In each one at least
  99.8% of values are zero and there are only 48-72 distinct values.
  I inspected EID 25030 directly: DAC ID is 0 and RF COUNTER is 0 in all
  176,778 records, so the QMS never stepped. The few nonzero pulse counts are
  idle detector noise (1-18 counts). These runs carry no mass scan and are
  not partial live runs. Live spyr runs from the same period are kept, for
  example EID 25032 at sol 85.
- Kept runs have whole-run zero fractions from 0.31 to 0.84 (median 0.41,
  overall 0.487), and 7 runs are above 0.8. Every kept run has some values
  above 65,535. Overall, 0.41% of values exceed 65,535, and the maximum is
  775,038.
- Strict v2 `zlsim gate` on the real build gives **STRONG**. The nearest
  neighbor is `eclipse_physical_dose_grid_u32` (local fdist 0.68, tr_train
  0.73). The MAVEN NGIMS counts are not among the 10 nearest. Best depth-3
  ratio is 5.62 (`zl.tokenize_numeric_sorted`), and the production gap is
  -2.47%. The gate raised a fill warning: on the gate's file subsample, zero
  is the most common value in 82% of positions. That is the genuine idle
  stretch of each run, described above, and has not been trimmed.

## Width honesty

In 14 probed live runs, maxima ranged from 72,493 to 206,877. About 0.1-0.9%
of values exceed 65,535, and later-mission runs reach higher counts. uint32 is
the narrowest standard width that holds the native counts. Most values are far
smaller, so the upper two bytes are sparsely used. `verify.sh` fails if no
value anywhere exceeds 65,535.

## Validation

- `download.sh` checks:
  - the pinned `sources.tsv` SHA-256;
  - that every LIDVID is still in the inventory;
  - each label against its SHA-256 and keywords. Two recently regenerated
    labels (eid25117 v2.0 and eid25839 v1.0, created 2026-10/11) carry
    `PDS_VERSION_ID = PDS4`, but they are ordinary ODL (PDS3-syntax) labels
    with the same keywords and table layout. Either value is accepted, and
    every other keyword check still applies;
  - each table: size = FILE_RECORDS x 65, exact header, and fixed layout in
    every record with an integer PULSE COUNTER below 2^32.

  It records each table's SHA-256 in `download_inventory.json`.
- `verify.sh` re-parses every table with an independent line/field parser
  (`scripts/verify_qms.py`, which does not import `samqms.py`). It then:
  - re-applies the dead-run rule;
  - compares every sample value and index statistic;
  - checks the manifest totals, the floors, and that no sample is duplicated or
    constant.

## Breadth (indicative)

Before writing the recipe, a Strict v2 `zlsim gate` was run on mock samples.
Each mock sample held 40 evenly spaced 200-record range excerpts from one of 14
live runs, about 8k values per run, taken from `/tmp` without touching `.data`.
Verdict: **STRONG**. The nearest family was
`tr_train:eclipse_physical_dose_grid_u32` (fdist 0.75), then
`nasa_pds_msl_chemin_eea_energy_histogram_counts_u32` (0.80). The MAVEN NGIMS
counts family was not among the 10 nearest. A fill warning (zeros) was raised.
The gate must be re-run on the real build.

## Files

- `discover.sh`: metadata-only resolution of `sources.tsv` (inventory,
  listings, labels; no tables).
- `sources.tsv`: the 114 pinned products (eid, directory, LIDVID version, stem,
  FILE_RECORDS, URLs, sizes, label SHA-256).
- `scripts/samqms.py`: the parser shared by download validation and build.
- `scripts/build_qms.py`: builds the samples.
- `scripts/verify_qms.py`: independent verification.

Run order: `bash download.sh && bash build.sh && bash verify.sh`. All scripts
honor `DATA_DIR` (default `.data`) and log to `$DATA_DIR/logs/<id>/`.
