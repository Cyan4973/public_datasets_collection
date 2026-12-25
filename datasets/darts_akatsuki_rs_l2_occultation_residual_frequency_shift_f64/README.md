# Akatsuki RS L2 Venus radio-occultation residual X-band frequency shift (UDSC64), float64

Recipe id: `darts_akatsuki_rs_l2_occultation_residual_frequency_shift_f64`

## Source

- Archive: ISAS/JAXA DARTS PDS3, data set `VCO-V-RS-3-OCC-V1.0` (*Venus Climate
  Orbiter RS Doppler Profiles V1.0*), volumes `vcors_1001`..`vcors_1005`.
  <https://data.darts.isas.jaxa.jp/pub/pds3/vco-v-rs-3-occ-v1.0/>
- Dataset page: <https://darts.isas.jaxa.jp/datasets/darts:vco-v-rs-3-occ-v1.0>
- DOI: <https://doi.org/10.17597/isas.darts/vco-00014>
- Citation: Murakami, S., H. Ando, T. Imamura, Y. Yamamoto, G. L. Hashimoto,
  VENUS CLIMATE ORBITER RS DOPPLER PROFILES V1.0, VCO-V-RS-3-OCC-V1.0,
  NASA Planetary Data System, 2017.

Akatsuki (PLANET-C / VCO) transmits a one-way X-band (8410.932 MHz) carrier
stabilised by an onboard ultra-stable oscillator while the spacecraft passes
behind Venus. The ground station records it open-loop. The VCO/RS team
heterodynes the recording, fits sinc spectra, and publishes one Level-2 Doppler
table per pass and station, sampled about every 65.5 ms. Each table is
fixed-width ASCII with 276-byte CRLF records and 17 columns, and has a
detached PDS3 label.

## What is collected

One series, `akatsuki_rs_udsc64_residual_xband_frequency_shift_f64`. It is
**column 12, `RESIDUAL CALIBRATED X-BAND FREQUENCY SHIFT`** (Hz, `F15.6`),
defined in the label as observed antenna frequency (column 9) minus
predicted antenna frequency (column 10). The prediction uses the JAXA
reconstructed trajectory and does not correct for the Earth's troposphere.
This residual is the atmospheric Doppler excess:

- Above the atmosphere it stays near a constant offset of 0.5-6 Hz plus fit
  noise.
- During ingress and egress it swings smoothly by hundreds to thousands of Hz.
  The probed passes span -1262..+1039 Hz and -7128..+6939 Hz.
- In the deep part of most passes the residual follows a smooth trend of
  tens of kHz, and carries row-to-row noise of about 0.5-1 kHz (median
  |step| in 1/20-pass blocks). The realized extremes are -208,083 Hz and
  +201,375 Hz. The catalogue (`dataset.cat`) says no information is obtained
  below about 32 km and quality declines below about 40 km. So this segment is
  most likely the sinc fit on a weak or absent carrier, tracking the
  first-stage frequency model, rather than atmospheric signal. It is
  published as-is and no column flags it; the SIGNAL LEVEL invalid constant
  covers only part of it. In the realized build, 819,417 of 2,730,152 values
  (30.0%) have |residual| > 10 kHz, in 43 of the 52 passes. 460,878 rows
  (16.9%) have an invalid signal level. Per pass, the >10 kHz count is in the
  build log, and the signal-level count is in both the build log and
  `selection.tsv`.

- One sample = one complete Level-2 table (one occultation pass) = all of its
  rows in row (time) order, written as raw little-endian IEEE-754 float64.
  Each sample holds 20,141-87,890 values (median about 54,900).
- Scope: all **52** passes recorded at **UDSC64** (Usuda 64 m), from
  2016-03-03 to 2024-04-24. That is 2,730,152 values and 21,841,216 bytes
  if no row is dropped (see the missing-value policy).
- Download: five whole volume zips, 176,389,730 bytes. DARTS has no Range
  support. The tables are kept compressed inside the zips; nothing is
  extracted to disk.

### Why only UDSC64

The archive also holds 25 WHM30 (Weilheim 30 m) and 7 IDSN32 (Indian DSN
32 m) passes. In the probes, the UDSC64 residuals sit on a 2^-16 Hz lattice:
99.98% and 100% of rows in two passes. A WHM30 pass had only 6.5% of rows on
it, a zlib ratio of 1.23 against about 2.0 for UDSC64, and no valid signal
level. The receiver chain and noise regime therefore differ. In addition,
7 WHM30/IDSN32 products are simultaneous recordings of passes that UDSC64
also recorded, which would make them near-duplicate signals. Mixing stations
would raise the sample count at the cost of homogeneity, so the recipe keeps
one station.

### Columns not collected

The absolute observed and predicted frequencies (~8.41 GHz) are not
collected. Their deep-space sky-frequency material is already covered by
`pds_ppi_maven_rose_tnf_carrier_frequency_observable_f64`. Signal level,
sigma, quality and time columns are not collected either.

## Missing-value policy

- Column 12 declares no MISSING or INVALID constant, and none of the 84
  labels adds one. All 84 were checked; a label that declares one is fatal.
- Rows whose observed frequency (column 9) equals its `INVALID_CONSTANT`
  `-999999999.999999` are dropped, because the residual is undefined there.
  The probed passes have none. Counts per pass are in `selection.tsv`.
- During the deepest part of some passes, the SIGNAL LEVEL column carries its
  invalid constant: 11,584 of 65,917 rows in the first pass. The published
  residual still continues smoothly there, and it is kept unchanged.
- Each pass may contain at most one residual exactly equal to a fill-like
  constant (`-9.999999`, `-999.999999`, `-9999.999999`, ...). More than one
  is fatal. None has been seen.
- A residual beyond ±1,000,000 Hz is fatal (loose sanity bound only).
  Published residuals beyond 50 kHz do exist: rs_20160415_031000_udsc64
  row 18204 is -50063.883484 Hz and matches observed − predicted exactly.
  They are kept unchanged; the build log counts rows above 10 kHz per pass.
- Malformed fields are fatal.
- A residual that differs from observed − predicted by more than 2e-6 Hz is
  fatal. The check uses exact decimal arithmetic.

## Conversion

1. Locate the label column whose `NAME` is
   `RESIDUAL CALIBRATED X-BAND FREQUENCY SHIFT`. Assert that it is column 12
   with `START_BYTE` 192, `BYTES` 15, `F15.6`, `HERTZ`, and no fill constant.
2. Slice that field from every record and apply `float()`.
3. Pack the values with `struct` as `<d` and write
   `samples/<id>/<series>/rs_<YYYYMMDD>_<HHMMSS>_udsc64.f64`.

Index `min`/`max` come from the stored doubles. The decimal values carry up
to 10 significant digits, so float32 cannot hold them exactly: only 0.2-0.9%
of values are float32-exact.

## Files

- `volumes.tsv`: URL, Content-Length, Last-Modified and ETag of the five zips.
- `products.tsv`: all 84 Level-2 products (volume, product, station,
  FILE_RECORDS, START/STOP_TIME), read from every detached label on
  2026-12-25. `selected=1` marks the 52 UDSC64 products.
- `discover.sh`: how both tables were resolved. It reads directory listings,
  the small labels and HEAD responses. It is not part of the acquisition path.
- `download.sh`: whole-file GETs into `.part` files with stall limits and
  4 attempts. It then checks the exact size, the zip magic, a full CRC test,
  the exact pinned `data/l2` members, every label against its pin, the table
  sizes, and a deep parse of every selected table. It writes `SHA256SUMS`.
- `build.sh`: runs the synthetic self-test, then
  `scripts/akatsuki_rs.py build`. The build writes the samples,
  `index/<id>/samples.jsonl` and `filtered/<id>/selection.tsv`. Per pass,
  `selection.tsv` records rows, kept, dropped, sentinel-like,
  signal-level-invalid, lattice share, min, max, distinct and sha256.
- `verify.sh`: runs `scripts/verify_akatsuki.py`, which does not import the
  build module. It re-reads labels with flat regexes and re-decodes every
  table by whitespace tokens (17 per row). It cross-checks token 12 against
  the label byte slice and against token 9 − token 10, then byte-compares
  every sample. It also checks the index and selection rows, the download
  checksums, distinct ≥ 1000 and modal share ≤ 0.5 per sample, duplicate
  contents, the floors, and the manifest totals.

## License

ISAS/JAXA Data Policy (<https://www.isas.jaxa.jp/en/researchers/data-policy/>,
fetched 2026-12-25):

> In principle, open data can be used free of charge, either for commercial
> or non-commercial purposes. They may be copied, forwarded or modified. [...]
> When using data, please indicate origin of the data as "ISAS/JAXA". [...]
> These rules follow Government of Japan Standard Terms of Use (Version 2.0)
> [...], and are compatible with Creative Commons BY 4.0.

The policy notes that third parties involved in producing the data may impose
other restrictions. The volume documents (`aareadme.txt`, `errata.txt`,
`catalog/dataset.cat`) state none. The volumes are also catalogued as a NASA
PDS (Atmospheres Node) data set. Origin of the data: **ISAS/JAXA**.

## Caveats

- The residual equals observed − predicted. Its fractional digits therefore
  inherit the receiver's 2^-16 Hz quantisation, and roughly half of the
  predicted values sit on a 1/16 Hz grid. The residual is still the
  publisher-native Level-2 column, not a local derivation.
- After loss of signal, rows carry fit noise rather than signal. This is
  about 30% of values, the >10 kHz deep segment described above. They are
  published values with no flag column, so they are kept. Downstream users
  who want only the atmospheric profile would need their own cut.
- With only 52 natural records the recipe has little headroom, and the
  archive does not offer more UDSC64 passes.
- Early Strict v2 probe on two passes (2026-12-25): verdict `OK`. The nearest
  family is `bkg_igs_galileo_broadcast_ephemeris_f64:galileo_inav_cuc_rad_f64`
  with fdist 0.095, but d_bf 0.41 and c_top3 0.42, so it is not a clone.
  `hamsci_grape1_wwv10_doppler_frequency_f64` is not among the ten nearest
  families.
