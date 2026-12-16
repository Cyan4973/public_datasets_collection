# USAF RSTN Sagamore Hill RSP 1-second solar radio flux int16 development

## Outcome

Accepted `noaa_rstn_sagamore_hill_rsp_1s_flux_i16`. It holds native integer solar radio flux density in Solar Flux Units (1 SFU = 1e-22 W m^-2 Hz^-1), one reading per second, from the USAF Radio Solar Telescope Network (RSTN) fixed-frequency total-power radiometers (Radio Solar Polarimeter) at Sagamore Hill, MA, archived by NOAA NCEI under `rstn-1-second/`.

This family is distinct from the accepted `noaa_rstn_sagamore_hill_srs_spectra_u8`:

- **SRS sibling:** a swept 25-180 MHz spectrograph (Solar Radio Spectrograph), stored as 8-bit log-power dynamic spectra from the `rstn-spectral/` product.
- **This recipe:** absolute calibrated flux density from fixed-frequency GHz radiometers, stored as int16 one-second time series.

The measurement type `solar_radio_flux_density` is new to the vocabulary, and the downstream corpus has no equivalent.

## Source and rights

- **Source:** NOAA NCEI Solar Radio archive, `rstn-1-second/sagamore-hill/YYYY/MM/DDmonYY.k7o.gz`. File names are resolved from the Apache month listings, never constructed.
- **Scope:** every listed day file from 2013-01-01 to 2015-05-31.
  - 871 files are listed.
  - 5 upstream-defective files are pinned in `sources_excluded.tsv`:
    - 14mar13 and 29may15 are empty gzip members.
    - 25jun13, 26jun13 and 27jun13 decompress to NUL bytes only.
  - That leaves 866 station-days.
- **Size:** 222,536,941 gzip bytes, 2,903,837,412 decompressed bytes, 38,208,387 lines.
- **Pinning:** each file's size, Last-Modified, gzip CRC32/ISIZE, line count and SHA-256 are pinned in `sources.tsv`.
- **Rights:** the NCEI ISO 19115 record `gov.noaa.ngdc.stp.solar:solar-features_solar-features_solar-radio` lists "1-sec solar flux measurements from the Radio Solar Telescope Netword (RSTN)" and states "Access Constraints: None Use Constraints: None". `download.sh` re-checks this on every run.
  - Sagamore Hill is a USAF station, so the data are US Government works (17 U.S.C. 105).
  - This is the same basis as the accepted SRS recipe.
  - Learmonth (jointly operated with the Australian BoM) is excluded.

## Shape and conversion

Each natural record is one station-day file. A sample is one frequency channel's non-blank per-second readings in file order.

**Layout.** Lines are exactly 74 characters plus CRLF: `K7OL`, then `YYYYMMDDhhmmss`, then eight right-aligned 7-character integer fields (245 … 8800, 15400 MHz). The builder asserts this on every line; any violation is fatal for the whole file:

- valid timestamp within ±1 day of the file date
- each field blank or a right-aligned integer
- the whitespace tokens equal the non-blank fields

**Extraction.**

- 8800 MHz is chars [60:67) and 15400 MHz is chars [67:74).
- Each value is parsed with `int()` and packed as `<i2`, with no scaling, offset or clipping.
- A blank field drops that line for that channel only: 641,652 lines at 8800 MHz and 718,067 at 15400 MHz, counted per sample in `dropped_blank_rows`.

**Channel-day exclusion.** A channel-day is excluded whole and logged if it has fewer than 1,000 readings, any value outside int16, or fewer than 16 distinct values. This removed 38 channel-days:

- 19 interference bursts above int16, including a synthetic all-channel test ramp on 2015-05-19
- 15 outage days, 10 of them the 15400 MHz outage of 2013-05-25..06-03
- 4 stow-only days

**Scope end.** From 2015-06 the archive switches to 82-character, 8-character-field, full-24-h lines, a different layout and regime. The scope therefore ends at 2015-05.

**Auxiliary series.** An int32 time series per channel-day (UT seconds from the file date's midnight) is emitted for alignment only.

## Accepted output

| Series | Samples | Values | Bytes | Min / median / max values per sample |
|---|---|---|---|---|
| `rsp_15400mhz_flux_sfu_i16` | 842 | 36,450,793 | 72,901,586 | 2,498 / 42,588.5 / 81,504 |
| `rsp_8800mhz_flux_sfu_i16` | 852 | 37,105,156 | 74,210,312 | 2,500 / 42,893.5 / 81,976 |
| **Primary total** | **1,694** | **73,555,949** | **147,111,898** | median 42,801.5 |

- Value ranges: 8800 MHz 0..25,102 SFU; 15400 MHz 0..7,609 SFU. No negatives occur in this period.
- Auxiliary `rsp_*_time_utc_s_i32` totals 145,803,172 + 148,420,624 bytes (not counted).
- Aggregate SHA-256 of the primary samples (concatenated in sample_path order):
  - 15400 MHz: `243c5a5f35ac339cdf9eaa6ab817227bda819dd3bf7e63d8c35db4a54157dd66`
  - 8800 MHz: `7d25021c57c9553fbddd7657c7f9a30af8894f7daf6ad009556e1038698e5448`
- Strict v2: STRONG.
  - 15400 MHz: best_bf 10.46, gap -0.04%, nearest `tr_ood:tumvie_left_event_y_u16` at fdist 0.4257.
  - 8800 MHz: best_bf 12.52, gap 5.81%, nearest `tr_train:appl_pressmmhg` at fdist 0.4263.
  - No redundant, sibling-clone, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself: VERIFY OK, 866 days and 3,388 index rows, byte-for-byte re-derivation by a parser that shares no code with the builder.
- **Local-only build:** `build.sh` reads only `.data/downloads`. All 866 SHA-256 values are pinned, and the scripts contain no credentials.
- **Byte inspection:** I decoded 16 samples with `struct` and computed corpus-wide stats over all 1,694.
  - Quiet-Sun plateaus, calibration ramps to 0, and flare peaks up to 3,961 / 7,609 SFU.
  - More than 255 is the common case, so int16 is honest.
  - No duplicate sample hashes.
  - Monthly p90 level is stable across 29 months (8800: 269-329; 15400: 561-596): one calibration regime.
  - Ten off-Sun-all-day channel-days (17-27 distinct values) and one 25,102 SFU interference spike are kept as native, minor content.
- **Test patterns:** I scanned every kept channel-day for injected test patterns (identical values on all channels) and found none.
- **Day boundaries:** the apparent overlaps on 2013-06-18 and 2013-06-23 are single-line clock glitches in the source files, not duplicated readings.
- **Exclusions:** I inspected the raw lines of the excluded days. 2014-10-18 has a 75,613 SFU burst on all channels; 2015-05-19 has a 3500/4000/4500 test ramp. Excluding them whole is correct.
- **Scope end:** I confirmed by a 2 KB range probe of `17jun15.k7o.gz` that 2015-06 uses a different 82-character layout from 04:00 UT.
- **Format docs:** I read the NCEI `AAREADME.txt` and `rstn-format-new.txt`. Total power is in SFU, negatives come from calibration and stow, and no sentinel values are defined.
- **Rights:** I read the downloaded ISO record text ("Access Constraints: None Use Constraints: None").
- **Novelty:** `novelty.py --url/--terms/--type/--vocabulary` finds only the SRS sibling (different instrument and product) and nothing downstream.
