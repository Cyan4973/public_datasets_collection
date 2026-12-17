# Fermi GBM daily CSPEC NaI-n0 channel counts (uint16)

Native unsigned-16-bit gamma-ray count spectra from the Gamma-ray Burst
Monitor (GBM) on NASA's Fermi Gamma-ray Space Telescope (2008-present). GBM
has 12 NaI(Tl) detectors (n0-nb, ~8 keV-1 MeV) and 2 BGO detectors (b0, b1).
The continuous-spectroscopy (CSPEC) data type accumulates, for each detector,
a 128-channel pulse-height spectrum every 4.096 s (1.024 s during on-board
burst triggers). The daily CSPEC file of one detector holds one day of these
spectra as the `COUNTS` column of the OGIP PHA-II `SPECTRUM` binary table.

## Scope

- One detector, one regime: NaI detector **n0** only. BGO detectors (b0, b1:
  different crystal, energy range and spectral shape) and the other 11 NaI
  detectors (identical hardware, different pointing; sibling clones of n0
  for compression purposes) are not collected.
- 72 daily files, evenly spaced over 2008-08-01 .. 2026-11-30 (one day every
  ~93 days, 2008-09-16 through 2026-10-15). All 72 targets landed on the target
  day itself.
- One sample per day: the whole COUNTS column in native row order,
  time-major, shape `[rows, 128]`. Rows = SPECTRUM NAXIS2, 17,911-25,883
  (median 18,841).
- 1,376,310 rows, 176,167,680 uint16 values, 352,335,360 bytes of output;
  384,791,040 bytes downloaded (plus an 18.7 KB policy page).

A full day at 4.096 s is ~21,094 accumulations. Most days have ~18,000-20,000
rows because CSPEC stops during South Atlantic Anomaly passages. 2021-09-11
(25,883 rows) and 2011-04-04 (21,829) exceed a full day of 4.096 s rows. Two
causes are likely: triggered 1.024 s accumulations, and files that span slightly
more than 24 h (DATE-OBS/DATE-END run past midnight). The build records both
effects per sample (`short_accumulation_rows`, `date_obs`, `date_end`).

## Source and selection

- Archive: NASA HEASARC, anonymous S3 mirror
  `https://nasa-heasarc.s3.amazonaws.com/fermi/data/gbm/daily/YYYY/MM/DD/current/`
  (mirrors `https://heasarc.gsfc.nasa.gov/FTP/fermi/data/gbm/daily/`).
- Selection (`discover.sh` -> `scripts/select_days.py`): 72 targets
  `t_k = 2008-08-01 + floor((k + 0.5) * 6696 / 72)` days. For each target, the
  S3 ListObjectsV2 API (`list-type=2`) is queried for the prefix
  `.../YYYY/MM/DD/current/glg_cspec_n0_`. The script takes the **highest
  version** key (the version is not hard-coded; 2008-12-18 is `_v01`, the rest
  are `_v00`) and range-fetches its first 64 KiB. The FITS headers must
  validate and NAXIS2 must be >= 15,000. Otherwise the script steps to
  neighbouring days (0, -1, +1, ... 15). No fallback was needed.
- Pins per file in `sources.tsv`: key, exact size, single-part S3 ETag
  (= content MD5, checked by download and build), NAXIS2, S3 LastModified,
  and SHA-256. The SHA-256 was recorded from the first validated download,
  after the MD5 matched the ETag, and is enforced by later downloads and builds.
  70 keys carry LastModified 2026-05-04..09, from a mission-wide re-upload. The
  two most recent days are 2026-07-16 and 2026-10-22. Recent days could still
  be reprocessed to a new version. In that case the pinned key disappears,
  download fails loudly, and `discover.sh` must be re-run.

## FITS layout and checks

Every file is checked for this HDU sequence:

1. PRIMARY (NAXIS 0): TELESCOP GLAST, INSTRUME GBM, DETNAM NAI_00,
   DATATYPE CSPEC, and FILENAME equal to the key basename.
2. EBOUNDS: 128 rows of CHANNEL/E_MIN/E_MAX, DETCHANS 128.
3. SPECTRUM: NAXIS1 278, DETCHANS 128, TFIELDS 5:
   `COUNTS 128I` (TZERO1 32768, TSCAL1 1, TUNIT 'count', no TNULL),
   `EXPOSURE 1E`, `QUALITY 1I`, `TIME 1D`, `ENDTIME 1D`. Column offsets
   are computed from the TFORMn widths. COUNTS sits at offset 0, and the
   widths must sum to NAXIS1.
4. Trailing BINTABLE HDU(s) (GTI). The HDU walk must end exactly at the end
   of the file, and the table padding must be zero.

## Conversion

Each row has 256 bytes at the COUNTS offset: 128 big-endian int16 words.
TZERO 32768 is applied as XOR 0x8000 on each word, which equals +32768
modulo 2^16 and gives the FITS unsigned-16 convention. The words are written
as little-endian uint16 and appended in row order. No calibration, rebinning,
dead-time correction or channel-to-energy mapping is applied.
`verify.sh` re-derives every sample with a separate parser and arithmetic
(`struct '>128h'` + 32768) and checks byte equality.

Channel structure: counts rise from channel 0 to a peak around channels
3-10, then fall steeply through the 100 keV range to single digits per
accumulation at high channels. **Channel 127 is the overflow bin**. It
collects every event above the top channel edge, so it jumps back up (mean
289.7 counts per row over all 1,376,310 rows). This 128-periodic row structure is
the main structural difference from the 16-channel BATSE CONT family.

## Missing values and anomalies (documented, not dropped)

- SAA passages: the detector high voltage is off and no rows are written.
  These appear only as TIME gaps (`time_gaps_gt10s`, `time_gap_seconds` per
  sample). Nothing is padded.
- All-zero rows, e.g. at SAA boundaries, are kept and counted per sample
  (`all_zero_rows`). Per-sample `zero_count`, `minimum`, `maximum`,
  `distinct_values` and `quality_nonzero_rows` are in the index.
- Bright episodes (SAA exit, solar flares, GRBs) give high counts in low
  channels. Two days in the selection hold solar flares:
  - 2014-10-27 (GOES X2.0 flare, peak 14:47 UTC): 321 rows from about
    14:51 UTC have per-channel counts up to 65,497, close to the uint16
    ceiling. EXPOSURE falls to ~2.7 of 4.096 s there (dead time) and the
    spectrum shape is distorted, likely by pile-up.
  - 2012-07-12 (X1.4 flare): counts up to 59,138.

  Values are stored exactly as the FITS file holds them. I found no
  evidence of counter wrap-around, but none can be ruled out at those rates.
  Every other day peaks at or below 15,557.
- Short accumulations (ENDTIME-TIME < 2 s): 2-9,862 per day (median 592),
  76,719 rows in total (5.6%). Most are triggered 1.024 s accumulations; a
  few at SAA boundaries are millisecond fragments. Nine days carry slightly
  negative EXPOSURE on such fragments (minimum -1.495 s). EXPOSURE is not
  emitted.

## Homogeneity notes

- One quantity, unit, lattice and detector: raw NaI n0 counts per CSPEC
  accumulation per channel.
- Short 1.024 s triggered accumulations measure the same quantity over a
  shorter interval, so their counts are roughly 4x lower. The build counts
  them (5.6% of rows); they are not removed.
- Gain and channel edges drift slowly over the mission (per-file EBOUNDS).
  The stored quantity (pulse-height channel counts) and format are unchanged.
- Auxiliary columns (EXPOSURE, QUALITY, TIME, ENDTIME) are not emitted and
  do not count toward any floor.

## Novelty

- The nearest local families are `nasa_heasarc_batse_cont_counts_i16`
  (CGRO BATSE CONT: 16 channels x 8 detectors, 2.048 s, signed int16, 1991-2000)
  and `nasa_pds_messenger_grs_hpge_gamma_spectra_u16` (planetary HPGe
  spectra). Both are binned gamma-ray count spectra, so this recipe is a **new
  source/instrument within the known `gamma_binned_counts` modality**, not a
  new modality. Its distinguishing points are 128 channels per row, the
  overflow bin, a different time base, and lower per-channel counts at high
  energy. Strict v2 clone risk against these two families is real, and the
  gate must decide it.
- `fermi_gbm_tte_nai_photon_arrival_times_f64` uses a different GBM product
  (burst TTE photon times, 64-bit, `gbm/bursts/`). No local recipe uses
  `gbm/daily/`.

## License

NASA SMD Open Scientific Data Policy (public NASA mission data). The FSSC data
policy says: "GBM data were not proprietary at any time during the mission
and are released as early as possible during science operations."
`download.sh` re-fetches that page as soft provenance. See `manifest.toml`
for the quotes and AI-usage conditions.

## Running

```bash
bash staging/fermi_gbm_daily_cspec_nai_channel_counts_u16/download.sh   # ~385 MB
bash staging/fermi_gbm_daily_cspec_nai_channel_counts_u16/build.sh
bash staging/fermi_gbm_daily_cspec_nai_channel_counts_u16/verify.sh
```

`DATA_DIR` defaults to `.data`. Logs go to `$DATA_DIR/logs/<id>/`.
