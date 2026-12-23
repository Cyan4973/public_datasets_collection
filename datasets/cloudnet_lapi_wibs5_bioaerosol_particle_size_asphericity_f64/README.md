# ACTRIS Cloudnet LAPI WIBS-5/NEO: per-particle Size_um and Asphericity (float64)

Raw single-particle HDF5 files from the WIBS-5/NEO Wideband Integrated
Bioaerosol Sensor (Droplet Measurement Technologies) operated by EPFL LAPI with
FORTH-C-STACC. ACTRIS Cloudnet archives them as raw instrument files, as
instrument `wibs-5`, "LAPI WIBS-5", uuid `43291806-c31c-4a99-8316-9ae7f410ca28`,
PID `https://hdl.handle.net/21.12132/3.43291806c31c4a99`. They come from two
campaigns:

| site | period | days | files | bytes |
|---|---|---|---|---|
| villum (Villum Research Station, Greenland, 81.6 N) | 2024-03-26 .. 2024-08-10 | 130 | 6,228 | 6.71 GB |
| mt-helmos (Mt Helmos, Greece) | 2024-10-01 .. 2024-12-13 | 71 | 3,273 | 5.93 GB |

Each file covers about 30 minutes of acquisition, so a full day has about 48
files. Every detected particle is one row of the 1-D datasets under
`/NEO/ParticleData`.

## What is collected

Each pinned file with at least 1,000 particles yields two samples:

- `wibs5_particle_size_um_f64`: `/NEO/ParticleData/Size_um`, the particle's
  optical equivalent diameter in micrometres.
- `wibs5_particle_asphericity_f64`: `/NEO/ParticleData/Asphericity`, the
  instrument's shape asymmetry factor (0 to 100), with NaN where the
  instrument writes NaN.

A handful of particle rows are null records (see below). They are kept in place in
both series so the two samples of a file stay aligned particle by particle.

Both samples hold every particle of the file in stored order. They are
raw little-endian IEEE float64, the same bytes as the HDF5 dataset. No value
is converted.

### Is Size_um native?

Yes. `Size_um` is the instrument's own calibrated physical output. The
WIBS-5/NEO acquisition software computes it from the forward-scatter sizer
peak with its piecewise power-law sizing calibration (the
`SizingCalculationParams.*` attributes on `/NEO`), then writes it into the raw
file as a full-mantissa float64. The recipe applies no calibration: it copies
the stored doubles. The calibration is deterministic, so `Size_um` is a function of
the integer-valued sizer peak (`NF_Sizer_Relative_Peak`). That makes it a dictionary of
distinct irrational doubles with no f32-exact values (probe: zlib 1.3x to 1.5x).
Across the emitted samples there are 72,291 distinct values in 0.4669 to
44.49 um, almost all particles below about 13 um.

### Same calibration at both campaigns

All `/NEO` attributes are identical, byte for byte, in the probed Villum file
(2024-03-29) and the probed Mt Helmos file (2024-11-28). This includes sizing,
inverse sizing, shape detector scaling, PMT settings and thresholds. In those
two files, 1,563 sizer peaks occur at both sites, and every one maps to the
identical `Size_um`.

The build enforces this on every emitted file. It requires the pinned
sizing and shape calibration attributes, and it fails if the mapping from sizer
peak to `Size_um` has any conflict within a site or across the two sites. The
two campaigns therefore share one quantity, unit, calibration and value lattice. They
differ only in ambient particle population (Arctic background versus a
mountain-top site), which is natural content variation.

### Asphericity

The acquisition software computes Asphericity from the instrument's
four-quadrant forward-scatter shape detector (raw quadrant values
`NF_Shape_0..3`, not emitted). The result is a low-cardinality dictionary of
irrational values, such as `57.73502691896258`, `63.828473850422554` and
`70.71067811865476`, with `100.0` as a frequent cap (about 18% in probes).

### Missing values (identical in download, build and verify)

Two NaN bit patterns occur in the raw files, and both are kept in place:

- **Instrument no-shape NaN**, `0xfff8000000000000`. It appears only in
  Asphericity, on particles with a valid Size_um. It is the common case, about
  5.7% of particles.
- **Null particle record**, `0x7fffffffffffffff`, written into Size_um,
  Asphericity and NF_Sizer_Relative_Peak of the same row. There are 248 such
  rows among the 7,882,758 particles of the pinned files (229 of them in
  emitted files). They fall in 58 of the 1,614 files (50 emitted), at both sites, at most 31 per file. The first download run
  found them, because `check-files` treated a Size_um NaN as fatal. These are
  the only NaN values in Size_um, a fraction of about 3.1e-5.

Anything else is fatal:

- `0x7fffffffffffffff` in only some columns of a row
- any other NaN payload
- any infinity
- Size_um outside 0.40–100 µm, or Asphericity outside 0–100

The null rows are not dropped, because the samples are the stored dataset
bytes, unchanged. `samples.jsonl` gives `nan_count` per sample, counting both
kinds. `ingest_stats.json` reports `asphericity_nan_fraction`,
`asphericity_instrument_nan_fraction`, `null_rows_emitted`,
`files_with_null_rows` and `size_nan_fraction`, and the verify log repeats
these totals.

### Not collected

- `Xe1_FluorPeak`, `Xe2_FluorPeak`, `NF_Sizer_Relative_Peak` and
  `NF_Sizer_Transit_Time_nsec`: integer-valued counts stored as f64. Emitting
  them would be widened integers.
- `Seconds` (LabVIEW-epoch detection time): only a timestamp, so it is not
  emitted even as an auxiliary series.
- `Density_g_cm3` and `Mass_ug`: `Density_g_cm3` is the constant 1.0, and
  `Mass_ug` is exactly pi/6 * d^3 * density, a recomputation of Size_um
  (checked on the probe file).
- `NF_Shape_0..3`, flags, and `/NEO/MonitoringData` housekeeping: not
  collected.

## Relation to existing recipes

The closest accepted recipes are `ebas_actris_smps_aerosol_number_size_distribution_f64`,
which holds time-binned, inverted number size distributions (dN/dlogDp per size
bin), and the other `cloudnet_*` recipes, which hold remote-sensing profiles
(ceilometer, lidar, Doppler, disdrometer). This recipe holds per-particle
event records instead: one value per detected particle in arrival order.
Size_um is a calibrated dictionary of irrational doubles drawn from a
heavy-tailed size distribution. Asphericity is a few-thousand-value dictionary
with a 100.0 cap and NaN runs. Neither shape appears in those recipes. It is
still the same broad domain (aerosol measurement, f64), so it should be read
as a gap in a known family rather than a new modality.

## Subset (bounded; the server ignores HTTP Range)

The download endpoint ignores `Range` and always returns the whole file, so
any sample needs its whole file. The two kept datasets are about 9% to 13% of
each file's bytes (16 of 123 bytes per particle, plus fixed overhead). The recipe
pins all files of every 6th measurement day of each campaign. That is 22
Villum days (1,060 files, 1.05 GB) and 12 Mt Helmos days (554 files,
0.72 GB), for 1,614 files and 1,766,213,144 bytes in total. A stride of 6 days
rather than 7 avoids always sampling the same weekday.

Realized output (build of 2026-12-23): 1,371 of the 1,614 files are emitted
(947 Villum, 424 Mt Helmos); 243 files are below 1,000 particles and none are
degenerate. That is 7,741,332 particles, 1,371 samples per series and
61,930,656 bytes per series (123,861,312 bytes in total). The authoring-time
estimate of about 190 to 200 MB was too high because many files hold only a
few thousand particles. Asphericity NaN is 5.704% of emitted particles
(441,340 instrument NaN plus 229 null records); Size_um NaN is 229 null records
in 50 emitted files (0.00296%).

`discover.sh` documents the selection and produces `sources.tsv`, with
columns site, date, uuid, filename, size and md5. The SHA-256 of
`sources.tsv` is pinned in `scripts/wibs.py`.

Files with fewer than 1,000 particles are skipped, counted and listed in
`ingest_stats.json`. These include the 45,216-byte files that contain zero particles. A file is also skipped as degenerate if either series
has fewer than 2 distinct finite values. The build fails if more than 5% of
eligible files are degenerate. Verify rejects any emitted sample with fewer
than 2 distinct finite values.

## Decode

The recipe uses the repository's standard-library HDF5 reader,
`datasets/dandi_001076_zebrafish_calcium_fluorescence_f32/scripts/nwb_hdf5.py`.
It imports the reader and does not copy it. The read path is:

1. Superblock v0, then the symbol-table groups root, `NEO` and
   `ParticleData`, then the v1 object headers.
2. Each emitted dataset must meet all of these conditions:
   - its datatype message is exactly `H5T_IEEE_F64LE`, with
     no filter pipeline message
   - it has a chunked layout with 1-D chunks of 8-byte elements (1,000 rows
     in the real files)
   - the chunk offsets are exactly `0, c, 2c, ...` covering `shape[0]`
   - each chunk has `stored_bytes == 8c` and filter mask 0

   Anything else is fatal.
3. The build sorts the chunks by offset, concatenates them and truncates to
   `shape[0]`. HDF5 pre-allocates whole chunks, so the unused tail of the last
   chunk is discarded.

Each file is also checked in these ways:

- `Size_um`, `Asphericity` and `NF_Sizer_Relative_Peak` must have equal
  lengths.
- The HDF5 end-of-file address must equal the file size.
- The file size must equal the pinned size.

## Scripts

- `discover.sh`: authoring-time selection, listing to `sources.tsv`.
- `download.sh`:
  1. Runs the self-test and checks the `sources.tsv` pin.
  2. Fetches the listing once (about 10.7 MB) and checks every pin
     (uuid, filename, date, size, md5, site, instrument). This also serves as
     the liveness check.
  3. Downloads each file whole into a `.part` file using
     `curl -fL --retry 10 --speed-limit 1024 --speed-time 120`, with no
     `--max-time`. A leftover `.part` is offered to `-C -`. Because the
     server ignores Range, a refused resume restarts the file from byte 0. Each
     file must match its pinned size and the md5 from the API before it is
     renamed.
  4. Fully decodes every file and checks its values (`check-files`).
- `build.sh`: self-test, then `scripts/wibs.py build`. It writes
  `samples/<id>/<series>/<site>/<file stem>.f64`,
  `index/<id>/samples.jsonl` and `index/<id>/ingest_stats.json`.
  `ingest_stats.json` holds the skips, per-site counts, NaN fraction,
  calibration-set count, sizer-peak to size dictionary size and conflicts, and
  global distinct counts.
- `verify.sh` runs `scripts/verify_wibs.py`. It decodes every sample again on
  a separate path: datatype fields are decoded one by one, chunks are placed
  by offset into a preallocated buffer with coverage tracking, and values are
  unpacked with `array`. It then:
  - compares the samples byte for byte with the build output
  - re-checks the NaN and null-record policy (decoding the peak column too)
    and the value ranges
  - recomputes the index statistics
  - confirms every skipped file really is below 1,000 particles (or
    degenerate)
  - rejects degenerate samples and series with fewer than 100 distinct values
  - checks the manifest `sample_count` and `total_size_bytes`
- The self-test (`scripts/wibs.py selftest`) writes synthetic WIBS-shaped
  HDF5 files with the writer helpers of the reader's own self-test. It covers
  4 sizes, a shuffled chunk-B-tree order and garbage edge padding, and it
  checks exact bytes. It must reject 12 cases: missing, duplicate, short and
  filter-masked chunks, big-endian and float32 datatypes, a deflate filter,
  a foreign NaN payload, an infinity, asphericity above 100, NaN size and
  negative size. It also round-trips a file with two null records, and it
  rejects 5 malformed null-record cases: null pattern only in Size_um, only in
  Size_um and Asphericity, only in Asphericity, only in the peak, and the
  instrument NaN in Size_um inside an otherwise null row.

## License

`https://docs.cloudnet.fmi.fi/license.html` says: "Cloudnet data is licensed
under a Creative Commons Attribution 4.0 international licence."

Cite the ACTRIS Cloudnet CLU and the instrument PID; see `manifest.toml`.
