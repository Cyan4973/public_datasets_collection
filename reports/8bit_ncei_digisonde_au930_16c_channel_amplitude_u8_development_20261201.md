# AU930 Digisonde DPS-4D 16-channel raw ionogram amplitude uint8 development

## Outcome

Accepted `ncei_digisonde_au930_16c_channel_amplitude_u8`: native 8-bit echo-amplitude codes from the 16-channel raw ionograms (`.16C`) of the Digisonde DPS-4D at Austin, Texas (URSI AU930), archived by NOAA NCEI.

How it relates to the nearest accepted families:
- `spdf_isis2_topside_ionogram_amplitude_u8` is a 1974 satellite topside sounder with one analog video-amplitude channel.
- `ncei_idd_ionosonde_hourly_critical_frequency_u8` holds hand-scaled hourly characteristics, not echoes.
- This recipe keeps the per-channel (Doppler line x polarization) complex-DFT spectral amplitude, on a log-code scale, of a modern ground-based digital ionosonde, for every range bin and sounding frequency.

Novelty is labelled `new_content_same_modality`: an 8-bit ionogram echo-amplitude raster already exists in ISIS-2. zlsim measured breadth `OK`: the nearest family is `ncei_idd_ionosonde_hourly_critical_frequency_u8:fxi_0p1mhz_u8` at distance 0.0714 with compression loss 0.1678, so it is not compression-equivalent.

## Source and rights

- Archive: `https://data.ngdc.noaa.gov/instruments/remote-sensing/active/profilers-sounders/ionosonde/data/AU930/2023/individual/<DOY>/raw/` (`www.ngdc.noaa.gov/ionosonde/data/...` 301-redirects here).
- 2023 has 327 day directories (DOY 001-051 and 090-365), each holding 288 five-minute soundings of exactly 778,240 bytes.
- Format reference: Bullett, Galkin & Kitrosser, *Digisonde 256 data decoding: 16 channel ionograms* (NCEI `D256 16C Specification.pdf`).
- Rights: NCEI ISO 19115-2 record `gov.noaa.ngdc.stp.ionosonde:G10145` ("Ionosonde Stations").
  - It lists `16C` among the distributed ionosonde file types.
  - It states "Use Constraints: None" and "Access Constraints: None", after a NOAA no-warranty disclaimer.
  - `download.sh` re-fetches the record and requires these phrases on every run.
  - This is the same NCEI rights basis as the accepted `ncei_idd_ionosonde_hourly_critical_frequency_u8`.
- The station operator is not named in the listing.
- 263 files are pinned by URL, size, listing Last-Modified, two probed block times and SHA-256 in `sources.tsv`.

## Shape and conversion

- **File layout:** each `.16C` file is one complete vertical-incidence sounding: 190 blocks of 4,096 bytes, one per frequency (1.0-19.9 MHz in 100 kHz steps). Each block holds 16 channel records of `[128 amplitude bytes][128 phase bytes]`.
- **Sample:** one sounding's amplitude halves in file order, a `(190 frequencies, 16 channels, 128 range bins)` uint8 array of 389,120 values.
- **Phase dropped:** phase bytes are a different, near-uniform quantity and are not emitted.
- **Preface bits kept:** the instrument encodes its ionogram preface serially in the LSB of the channel-1 and channel-2 amplitude bytes. These are block bytes 5-128 and 257-360 (1-based), 228 of 2,048 per block (spec routine `PREF_16C`, IRTYPE 12). The low nibble of block byte 0 is the record type. These bytes are kept as stored and documented.
- **Validation:** every block's decoded preface is checked against the file date, a monotonic time within 15 minutes of the file start, and frequency field (10 + b) x 100 kHz.
- **Selection:** the 5th and 20th of each month, each moved to the first archived day on or after it within the same month, and every even UT hour, taking the first file of the hour. DOY 051 (10 files) and DOY 090 (1 file) are short because of the archive gap at DOY 052-089.
- **Units:** amplitudes are instrument log codes. dB conversion needs preface-dependent scale factors and is not applied.

## Accepted output

- Source files validated: 263 (23 days, 204,677,120 bytes)
- Primary samples: 263
- Primary values: 102,338,560
- Primary bytes: 102,338,560
- Sample size: 389,120 values (every sample)
- Per-sample distinct codes: 97 / 151 / 219 (min / median / max)
- Per-sample maximum code: 133 / 195 / 255
- Per-sample mode share: 0.025 / 0.166 / 0.394
- Soundings with mode share above 0.25: 90, flagged but not degenerate
- Global code range: 8-255, 219 distinct
- Aggregate decoded SHA-256, samples concatenated in index order: `2f1731940ace84e35dc1d13bcece634f15831b8c6f4b77e3a752761d1999a2a6`

The local build and the independent byte-for-byte verification both completed successfully against the pinned downloads.

## Judge checks

- **Gate:** `gate.py` passes with no warnings: 102,338,560 primary values, 263 samples, median 389,120, width 8.
- **verify.sh:** I re-ran it myself and it passed; the independent parser re-derived all 263 samples byte for byte.
- **Local build:** build.sh is local-only and runs a synthetic selftest whose five negative cases all reject.
- **Pinning:** all 263 pinned SHA-256 values equal `downloads/<id>/sha256.tsv`. The current `download.sh` ran (00:15-00:22) and the license check passed.
- **Bytes (stdlib scripts in `/tmp/autocollect/<id>/`):**
  - The global histogram is a log-magnitude-table comb at low codes (8, 25, 32, 40, 42, 48-50, 53, 56) and dense above about 56.
  - Echoes are localized in range: in 171/06 UT, 3.0 MHz peaks at bin 48 with a second hop near bin 110, and 4.0 MHz peaks at bin 52 with a multi-hop echo at bins 115-121.
  - No 128-byte record or 2,048-byte block repeats across the dataset (799,520 and 49,970 distinct), and no channel pair is identical.
  - The preface LSB embedding lowers LSB=1 frequency at those positions from 41.5% to 23.5%, a change of at most one code.
- **Spec:** I extracted the 16C spec text myself. It confirms the 4K block, 16 x 128 amplitude/phase layout and the preface in the low-order bits of the first 360 amplitude values.
- **Homogeneity:**
  - Preface characters 12-18 are `1140000`/`1142000` in all files, and the trailing configuration is fixed apart from per-block setting nibbles and an hour-tracked schedule letter (A/B/C).
  - Raised-floor days, with modes 56/74 instead of 8, show the per-frequency automatic setting nibble at 2/3 about 19% of the time, against about 0.3% on code-8 days. That fits automatic gain or attenuation adaptation within one program and code space.
- **Rights:** I fetched G10145 myself. 'Use Constraints: None' and 'Access Constraints: None' are present, and `16C` is listed.
- **Novelty:**
  - URL check: no other recipe uses the raw `data/<station>/` 16C files.
  - Downstream: no term matches.
  - Breadth keys: 0 matches for type, instrument and archive.
  - Nearest vocabulary keys: `topside_sounder_ionogram` (ISIS-2 u8) and `radar_sounder_raw_echo` (SHARAD i8).
- **Fill warnings:** none. The flagged code-8 mode is the bottom of the DSP log table (the receiver floor), which is real data.
- **Minor note, no repair needed:** the README's probe sentence "real files reach 202-219" is stale. The realized per-sample maximum code ranges from 133 to 255, and the builder's summary gives the lower bound as 130 rather than 133.
