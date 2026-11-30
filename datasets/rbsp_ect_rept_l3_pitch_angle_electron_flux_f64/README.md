# Van Allen Probes RBSP-A ECT/REPT L3 Pitch-Angle-Resolved Electron Flux (FEDU) Float64

Native IEEE-754 float64 **unidirectional differential electron flux**
(cm-2 s-1 sr-1 MeV-1) of the outer radiation belt. It was measured by the
Relativistic Electron Proton Telescope (REPT) on Van Allen Probe A (RBSP-A) and
published by the RBSP-ECT Science Operations Center (LANL) in the Level-3
"sectors" product, release 03. Each ~10.9 s spin carries a 17 x 12 grid:
17 local pitch-angle bins (centres 5.3-174.7 degrees) by 12 electron energy
channels (centroids 1.8-20 MeV). One sample is one UTC day's spin records.

## Source

- Bucket: NASA GSFC HelioCloud,
  `https://gov-nasa-hdrl-data1.s3.amazonaws.com/spdf/cdaweb/data/rbsp/rbspa/l3/ect/rept/sectors/rel03/YYYY/rbspa_rel03_ect-rept-sci-l3_YYYYMMDD_vX.Y.Z.cdf`
  (anonymous HTTPS, not requester-pays; the SPDF/CDAWeb mirror). The same host
  serves the accepted ICON IVM, ISIS-2, IRIS and TRACE recipes, which use
  other missions.
- The prefix holds 2,595 daily files: one per day from 2012-09-01 to
  2019-10-14, versions v5.0.0-v5.7.0, about 51 MB each, single-part ETags
  (MD5). RBSP-B is a separate prefix and is never listed.
- File layout (checked per file): uncompressed CDF v3.6/3.7, IBMPC
  (little-endian) data encoding, row-major, 49 zVariables. `FEDU` is
  `CDF_DOUBLE [17,12]`, record-varying, GZIP-compressed (CPR cType 5). Its VXR
  tree points to about 190 CVVRs of 41 records each, interleaved with other
  variables across about 35 MB of the file. A day has 7,883-7,983 spin records.

## Rights

- NASA Science Data license page (<https://science.data.nasa.gov/about/license>,
  re-fetched and checked by `download.sh`): "Unless the data file is marked
  with a restrictive notice or license, data that is provided from a NASA-led
  mission including observations, engineering, calibration, and auxiliary data
  are licensed as Creative Commons Zero. There are no restrictions on the usage
  of these data."
- The Van Allen Probes are a NASA Living With a Star mission. Each file
  carries `Project = "LWS>Living With a Star"`,
  `Mission_group = "Van Allen Probes (RBSP)"`, and an `Acknowledgement` citing
  "NASA's Prime Contract No. NAS5-01072" (checked per file). The data.gov
  catalog entry for the REPT series lists License
  `https://www.usa.gov/government-works` and Access Level public.
- Caveat: the in-file `Rules_of_use` reads "See Usage Guidelines at:
  http://www.rbsp-ect.lanl.gov/DataProductsUsage.php". From the authoring
  environment that page returned a proxy 503, and the Wayback Machine has no
  snapshot, so its wording is **unread**. The recipe treats it as a pointer to
  citation and acknowledgement guidelines, not as a restrictive license that
  would displace NASA's CC0 default. This is the same reading the accepted
  ICON recipe applies to its `Rules_of_Use` attribute. A stricter reviewer may
  want the page read first.

## Selection

`discover.sh` (S3 ListObjectsV2 metadata only, run 2026-11-29) keeps the
2,473 daily keys dated 2013-01-01 or later. That excludes the 2012
commissioning months. It sorts them by date and takes indexes
`floor((2k+1)*2473/100)`, k = 0..49. The result is **50 days** from
2013-01-25 to 2019-09-20, 6-8 per year, about one every 7 weeks. Of these, 44 yield samples (4-8 per year); see "Realized build" below. Versions:
24 v5.0.0, 3 v5.0.1, 1 v5.0.2, 4 v5.2.0, 17 v5.3.0, 1 v5.4.0. Every file's
`Command_line` must run `REPT_L2_to_L3_v4` for that day (the probed files
report software 4.0.0), and the energy centroids and pitch grid must match
exactly. `sources.tsv` pins
each key's size, ETag and LastModified. Its SHA-256 is enforced by
`scripts/rept.py`.

## What is emitted

Series `rept_a_l3_fedu_f64`, one primary series, one sample per day, shape
`kept_records x 17 x 12`, row-major (energy fastest). Each record is therefore
17 consecutive energy spectra, one per pitch-angle bin, falling steeply with
energy.

**Missing values.** `FILLVAL` is -1e31. It marks pitch-angle bins that a spin
did not sample: always complete 12-energy rows at the edge bins near 0 and
180 degrees, depending on the field direction. In the authoring probes,
56-84% of spins carry such rows, 8-27% of all values are fill, and no spin is
entirely fill. As the screener specified, **any spin record containing a
FILLVAL is dropped whole**, so every emitted record is a complete [17,12]
grid. No value is substituted, interpolated or reordered. The cost is that
about 16-44% of spins were kept in the authoring probes.

**Realized build.** Six of the 50 pinned days have fill rows in *every*
spin: 2015-05-19, 2015-07-09, 2017-05-31, 2017-07-19, 2019-06-13 and
2019-08-01. They keep 0 records, so they are skipped and listed in
`filtered/<id>/ingest_stats.json`. `verify.sh` re-derives that each one is
below the floor. That leaves **44 samples, 188,651,040 bytes**
(23,581,380 values, 0.24-7.7 MB per day). On the emitted days 1.9-59.6% of
spins are kept, 33.2% overall. The smallest sample is 2019-09-20, with 150 of
8,103 spins. Across the 44 days, the dropped spins held 35.6 M real values
and 11.8 M fill values. So the policy discards more real data than it keeps.
That is the price of a fixed, sentinel-free [17,12] grid. The kept spins also lean toward geometries with
full pitch coverage. Per-sample `dropped_fill_records`, `fill_values_dropped`
and `real_values_in_dropped_records` in the index record exactly what was
removed. An alternative that keeps all records is to drop only the fill rows,
but that breaks the fixed grid. Keeping the -1e31 in place would preserve the
grid at the cost of a large sentinel mass. This recipe takes neither.

**Zeros are a dominant value, and genuine.** Exact 0.0 makes up 42.5-78.2% of the
kept values per sample in the realized build. They concentrate in the high-energy channels: above
~5 MeV, 46-98% of bins are zero in the probed days. The smallest
positive value in a day is about 3.9-4.1, which is the single-count flux
level, so 0.0 means "no counts in this spin and bin". It is not a fill value,
even though it lies below the variable's `VALIDMIN` of 1e-20. Zeros are kept,
and no energy channel is cut to change the statistics. Per-sample
`zero_fraction` is in the index. `verify.sh` fails a sample only at 95% or
more zeros.

**Value character.** Nonzero values span about 4 to 1e6. None are
float32-exact in the probes, and 70-85% of a day's nonzero values are
distinct, so this is full-mantissa float64 rather than widened integers or
rounded readings.

**Index fields.** Beyond the required keys, each row carries `date`,
`sample_shape`, `source_key`, `source_version`, `source_variable`,
`source_records`, `kept_records`, `dropped_fill_records`,
`fill_values_dropped`, `real_values_in_dropped_records`, `zero_fraction`,
`distinct_values`, `nonzero_values`, `min`/`max` (from the stored float64) and
`sha256`.

**Not emitted.** `FPDU` (protons), `FEDU_0to180` / `FEDU_180to360` (the same
electron measurement split by hemisphere, which would duplicate FEDU), the
36-sector `*_Unbinned_*` grids, ephemeris, labels and support grids. `Epoch`
is not emitted as an auxiliary series.

## Scripts

- `download.sh`
  1. Runs the self-test, fetches and checks the NASA license page, and does a
     one-byte liveness GET.
  2. Iterates `rept.py plan`. Each round, every unresolved day reports all
     16 KiB blocks its parser needs next: the CDR/GDR, the zVDR and attribute
     chains, the `FEDU_Energy`/`FEDU_Alpha` VVRs, the FEDU VXR tree level by
     level, and finally every FEDU CVVR. Contiguous blocks are coalesced into
     one ranged GET (`scripts/fetch_range.sh`), and runs are fetched 8 in
     parallel. The probes needed about 65-69 rounds and 3.3-5.5 MB per day.
     Every 206 response must report `Content-Range .../<pinned size>` and the
     pinned ETag.
  3. Downloads one complete **control file** (2014-07-26, 37.7 MB,
     resumable). Its MD5 must equal the pinned ETag.
  4. Runs `rept.py inventory`, which applies all identity and layout checks,
     inflates every CVVR, and checks the values. It also requires the control
     day's cached runs to equal the whole file's bytes, and its range decode
     to equal a whole-file decode.

  Expected transfer is about 0.27 GB, against 2.53 GB for the 50 whole
  objects.
- `build.sh`: runs the self-test, then decodes from local files only
  (`scripts/rept.py build`). It writes
  `samples/<id>/rept_a_l3_fedu_f64/<year>/rbspa_rept_l3_fedu_<date>_<version>.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: runs the self-test, then `scripts/verify_samples.py`.
  1. Re-derives every sample with its own CDF walk: zVDR search, recursive VXR
     traversal, `gzip.decompress`, and struct/bit-pattern fill filtering.
  2. Byte-compares every sample and recomputes every index field.
  3. Rejects NaN, inf, negative or fill values, constant, short or
     partial-record samples, samples with 95% or more zeros, samples where
     fewer than 25% of nonzero values are distinct, and duplicate samples.
  4. Checks that all seven years 2013-2019 are present, decodes the control
     file independently, and checks the manifest totals.
- `discover.sh` / `scripts/discover.py`: regenerate `sources.tsv` (authoring
  only; not run by the download).
- `scripts/cdfrange.py`: a pure-stdlib CDF v3 reader adapted from the
  accepted STEREO-A MAG recipe's `cdfread.py`. It adds IBMPC data encoding,
  GZIP CVVRs, a sparse block-run byte source that reports every missing block
  of one tree level at once, and a synthetic CDF writer for the self-test.
- `scripts/selftest.py`: builds synthetic REPT-like CDFs with a two-level VXR
  tree, five GZIP CVVRs, fill rows and zeros. It checks whole-file vs
  range-planned decode (97-byte and 4 KiB blocks) vs the independent
  decoder, MissingRange detection, the fill policy, and rejection of NaN,
  negative values, network encoding, a 17x8 grid, a wrong energy grid, a wrong
  day, wrong units and a corrupted gzip member.

## Notes

- Novelty: `tools/autocollect/novelty.py` finds no energetic-particle-flux
  family at any width in the local recipes, registry, ledger or downstream
  mirror. The only matches are same-host SPDF recipes for other missions.
  The nearest local families are space-physics fields and plasma (ICON IVM ion
  drift f64, STEREO-A IMPACT/MAG f32, GOES-16 XRS photon flux f32), which are
  other quantities. Whether it is byte-level novel is for `zlsim.py` to decide
  after the build.
- `Data_type` reads "pre>Preliminary" in every probed file (2013-2019,
  v5.0.0-v5.4.0). This is the label the archived rel03 L3 files carry. It is
  not checked or filtered on.
- Version drift: the energy centroids and pitch grid are identical across the
  selected versions, but the published channel half-widths
  (`FEDU_Energy_DELTA_*`) for channels 3-4 differ between the 2013 (v5.0.0)
  and 2019 (v5.4.0) files. That is a calibration revision inside the same
  product, so fluxes in those two channels may be scaled slightly differently
  across versions.
