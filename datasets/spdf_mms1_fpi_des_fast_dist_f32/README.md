# spdf_mms1_fpi_des_fast_dist_f32

MMS-1 FPI Dual Electron Spectrometer (DES) fast-survey Level-2 3-D electron
velocity distributions: native float32 phase-space density f(E, theta, phi) in
s^3/cm^6, 32 energies x 16 polar x 32 azimuth bins per 4.5 s record.

## What is collected

- Source: NASA SPDF/CDAWeb `mms/mms1/fpi/fast/l2/des-dist/`, read from the
  public HelioCloud S3 mirror `gov-nasa-hdrl-data1` (anonymous HTTPS).
- Product version: **v3.4.0 only**. 2018 is absent because every 2018 file on
  S3 is v3.3.0. Segments that also exist in another version (148 re-issued as
  v3.4.1, 9 with an older v3.3.x copy) are excluded, so each pinned v3.4.0
  file is the only version of its segment.
- Natural record: one fast-survey segment CDF file. Sample = that file's
  complete `mms1_des_dist_fast` variable, records x 16,384 float32, in stored
  order.
- Energy table: standard-range tables only (see "Energy tables" below). The
  low-energy table `energies_des_12-14.txt` and masked correction tables are
  excluded at selection time and rejected again by build and verify.
- Scope: 54 pinned segment files, 6 per year evenly spaced in time over 2015,
  2016, 2017, 2019-2024; 67-131 records each (5,720 records). Download:
  674,400,458 bytes. Realized primary output: 54 samples, 5,720
  records, 374,865,920 bytes (93,716,480 float32 values; 4.39-8.59 MB per
  sample).
- Excluded: `mms1_des_disterr_fast` (uncertainty of the same distribution),
  DIS ion distributions (another regime, ~69% zeros), burst mode (30 ms,
  separate product), and all support variables.

### Why short segments

A full 2 h fast-survey segment is ~1,600 records and ~186 MB on disk, so
about 10 of them would hit the budget and cover only a few days. The recipe
takes whole short segment files (8-15 MB) instead, which spreads the same byte
budget over 54 files and nine years. Files are never tiled or cut.
Short segments are fast-survey intervals that start or end early, so the
selection over-represents interval edges compared with a random record from
the mission. The instrument, mode, calibration and unit are the same.

A header pre-filter (first 64 KiB, `discover.sh`) requires at least 40,000
file bytes per record. Real distributions are nearly incompressible (85-140 KB
per record for dist + disterr), while empty segments shrink to a few KB per
record. Example: `20190502120000` is 70 records of exact 0.0 in 112 KB. One
8-15 MB candidate (`20190502100000`, 7 KB/record) was rejected this way.

### Energy tables

Each fast-survey energy is the geometric mean of the parity-0 and parity-1
energies of the 64-step FPI energy table (`VAR_NOTES` of
`mms1_des_energy_fast`). Each file carries one 32-step set, constant over the
file (verify checks this), and names its table in the global attribute
`Energy_table_name`. The pinned files use three standard tables:

| Energy table | Range (stored float32) | Samples | Years |
| --- | --- | --- | --- |
| `energies_des_0-2.txt` | 11.66 eV - 25.92 keV | 8 | all of 2015, two in 2016 |
| `energies_des_3-5.txt` | 6.52 eV - 27.525 keV | 27 | 2016-2024 |
| `energies_des_15-17.txt` | 6.52 eV - 27.525 keV | 19 | 2019-2024 |

The low-energy table `energies_des_12-14.txt` (4.38-868 eV) is a separate
regime and is excluded. All 32 of its steps lie below 868 eV, a different
energy coverage from the standard tables. In the acceptance review of the
earlier selection, exponent histograms of the stored float32 values put the
five 12-14 samples 0.26-0.30 (total variation) from the nearest
standard-table sample, while every standard sample had a neighbour within
0.229. The 0-2 samples fell inside the standard envelope (0.12-0.21).
Correction tables whose name contains `mask` are also excluded: e.g.
`mms1_des_fast_f1ct_v44-1454_1463_e10mask_p3-5.cdf` fills energy step 10 in
every record. Selection-time effect (`discover.sh`, 164 candidates): 15
rejected for the 12-14 table, 2 for an e10mask table, 1 for low bytes per
record, 146 eligible (2015: 11, 2016: 18, 2017: 11, 2019: 25, 2020: 16,
2021: 20, 2022: 14, 2023: 18, 2024: 13). `mms.py` and `verify_samples.py`
reject the same tables again, and verify fails on any sample whose maximum
energy is below 20 keV. Per-sample index fields: `energy_table_name`,
`correction_table_name`, `energy_min_ev`, `energy_max_ev`. Per-table sample
counts are in `filtered/<id>/ingest_stats.json`.

## Layout and conversion

The CDFs are column-major with dims (phi, theta, energy), so phi varies
fastest. In C order each sample is `[record][energy 32][theta 16][phi 32]`.
This was confirmed on a real file: the zeros sit entirely in energy steps
20-31. The decoded float32 bytes are copied unchanged. Output path:
`samples/<id>/des_dist_fast_f32/<year>/mms1_des_dist_fast_<segment>_v3.4.0.bin`.

## Missing values, zeros, quality flags

- FILLVAL is float32(-1e31). A record containing any FILLVAL is dropped
  whole, and a file with no surviving record is skipped. Realized: no FILLVAL anywhere, no record dropped, no file skipped.
  The counts are recorded per sample and in `filtered/<id>/ingest_stats.json`.
- Exact 0.0 means no counts and is kept: 1,970,412 of 93,716,480 output
  values (2.10%); per sample 0.0-21.7%, median 0.47%. Positive values span
  2.55e-35 to 1.49e-24 s^3/cm^6. Every sample has at least 1,009,031 distinct
  nonzero values.
- NaN, inf and negative values are fatal.
- `mms1_des_errorflags_fast` is not applied: records are kept as stored in the
  L2 product. The index counts records with bit 0 (manually flagged interval),
  bit 1 (overcounting/saturation likely) and bit 2 (compression pipeline
  error). Realized: 73 flagged records, all in one file (`20151129220000`):
  all 73 of its records carry bit 0 and 14 also carry bit 1. Bit 2 is never
  set. The other 53 files have no flagged record.

## Integrity

`download.sh` checks:
- the pinned `sources.tsv` SHA-256;
- each file's size;
- each file's S3 ETag: MD5, or multipart MD5 over 8 MiB parts (confirmed on
  a pinned two-part object);
- the CDF MD5 trailer. MMS files set the CDR checksum flag, so the object is
  the GDR `eof` bytes plus a 16-byte MD5 of them;
- identity attributes (Logical_source, Logical_file_id, Data_version 3.4.0,
  Data_type, Source_name MMS1, Descriptor DES, 4.5 s) and the energy and
  correction table names (see above);
- the variable schema: CDF_FLOAT [32,16,32], GZIP, units, DEPENDs, FILLVAL
  and pinned record count.

`verify.sh` re-decodes every file with an independent CDF walk, byte-compares
the samples, and recomputes the index. It also re-reads the table names
and the energy variable on its own. It rejects constant, duplicate,
zero-dominated or low-diversity samples, requires all nine years, and checks
the manifest totals.

## Rights

The DataCite record of this exact product, DOI
[10.48322/cygs-gx59](https://doi.org/10.48322/cygs-gx59)
(`MMS1_FPI_FAST_L2_DES-DIST`), has rights identifier `cc0-1.0`. The NASA
Science Data license page says data from NASA-led missions "are licensed as
Creative Commons Zero. There are no restrictions on the usage of these data."
`download.sh` re-checks both documents. The in-file `Rules_of_use` points to
the FPI Version Release Notes, which contain caveats and usage guidance, not
a license restriction. Cite Pollock et al. (2016), Space Sci Rev 199:331, and
the DOI.

## Files

- `sources.tsv`: 54 pinned keys with size, ETag, LastModified and record
  count, written by `discover.sh` on 2026-11-30.
- `scripts/cdfread.py`: CDF v3 reader adapted from the accepted REPT recipe.
  It whole-file reads, checks the MD5 trailer, and accepts plain VVR leaves
  inside compressed variables.
- `scripts/mms.py`: license check, ETag check, per-file validation, build.
- `scripts/verify_samples.py`: independent decoder and verifier.
- `scripts/selftest.py`: synthetic CDF self-test, run by every script.
- `scripts/discover.py`, `discover.sh`: author-time selection. They are not
  part of the download/build/verify path.

## Similarity note

This is the first plasma velocity-distribution family in the corpus. It may
be byte-close to other wide-dynamic-range float32 spectra, such as the
EMFISIS wave PSD candidate. `zlsim` decides.
