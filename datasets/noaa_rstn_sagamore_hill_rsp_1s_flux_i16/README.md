# USAF RSTN Sagamore Hill RSP 1-second solar radio flux, 8800 / 15400 MHz, int16 (2013-01 to 2015-05)

Native integer solar radio flux density in Solar Flux Units
(1 SFU = 1e-22 W m^-2 Hz^-1), one reading per second, from the US Air Force
Radio Solar Telescope Network (RSTN) fixed-frequency total-power radiometers
(Radio Solar Polarimeter) at Sagamore Hill, Massachusetts, archived by NOAA
NCEI under `rstn-1-second/`.

- Scope: every Sagamore Hill day file NCEI lists from 2013-01 to 2015-05
  (365 + 363 + 143 = 871), minus five upstream-defective files pinned by name
  in `sources_excluded.tsv`, which leaves 866 station-days.
  - 14mar13 and 29may15 are empty 32-byte gzip members.
  - 25jun13, 26jun13 and 27jun13 decompress to NUL bytes only.

  Download: 222,536,941 bytes in total.
- Why the scope ends at 2015-05: from 2015-06 on, NCEI files use
  8-character fields over a full 24 h day (84-byte lines, 86,400 per day).
  That is a different layout and a different regime (all-night readings), so
  it is not mixed in. The candidate card assumed the 9-token layout held
  through 2015; discovery showed it does not.
- Primary series: `rsp_15400mhz_flux_sfu_i16` and `rsp_8800mhz_flux_sfu_i16`,
  one little-endian int16 sample per station-day per channel.
- Realized output (build of 2026-12-16):
  - `rsp_15400mhz_flux_sfu_i16`: 842 samples, 72,901,586 bytes,
    36,450,793 values
  - `rsp_8800mhz_flux_sfu_i16`: 852 samples, 74,210,312 bytes,
    37,105,156 values
  - Primary total: 1,694 samples and 147,111,898 bytes. The median is
    42,801.5 values per sample, ranging from 2,498 to 81,976.
  - 38 channel-days are excluded, as listed in `ingest_stats.json`:
    - 19 have a value outside int16. Each is a short glitch burst of 1-489
      readings above 32,767 (peaks 38,782-76,879 SFU) on a day whose
      median is normal (245-577 SFU).
    - 15 have fewer than 1,000 readings. Ten of them are the 15400 MHz
      outage from 2013-05-25 to 2013-06-03.
    - 4 have fewer than 16 distinct values.
  - Dropped blank fields: 641,652 at 8800 MHz and 718,067 at 15400 MHz.
- Auxiliary series: `rsp_<f>mhz_time_utc_s_i32`, the UT second of each kept
  reading (seconds since 00:00 UT of the file date; values above 86399 are
  the next UT day, and negative values are the previous UT day). Not counted toward acceptance.

## License

U.S. Government work (USAF RSTN), public domain. The NCEI ISO 19115 record
`gov.noaa.ngdc.stp.solar:solar-features_solar-features_solar-radio` lists
"1-sec solar flux measurements from the Radio Solar Telescope Netword (RSTN)"
and states "Access Constraints: None Use Constraints: None". `download.sh`
re-fetches the record and checks these phrases on every run. This is the same
rights basis as the accepted `noaa_rstn_sagamore_hill_srs_spectra_u8`. Only
Sagamore Hill is used. Learmonth, which is jointly operated with the
Australian Bureau of Meteorology, is excluded.

## Source format

Each day file `DDmonYY.k7o.gz` is gzip-compressed ASCII. Every line is
exactly 74 characters plus CRLF:

| chars (1-based) | content |
|---|---|
| 1-4 | `K7OL` (Sagamore Hill) |
| 5-18 | `YYYYMMDDhhmmss` UT |
| 19-74 | eight right-aligned 7-character integer fields: 245, 410, 610, 1415, 2695, 4995, **8800**, **15400** MHz |

A field of 7 blanks means "no reading" for that frequency at that second
(around calibrations, stow, and receiver dropouts). The NCEI readme
(`docs/AAREADME.txt`) says column widths are "not adhered to" in the new
format and suggests a whitespace split. From 2013-01 to 2015-05 the widths *are* exact,
and the recipe asserts that on every line (see below). Values are total power
in SFU. Small negatives and zeros come from calibration drift, stow and
off-Sun pointing (AAREADME "CALIBRATION").

## Conversion

1. `discover.sh` (metadata only) reads the 36 month listings and takes every
   listed `.k7o.gz` name, never constructing names. For each file it fetches
   a 4 KiB head range (layout check) and an 8-byte tail range (gzip CRC32 +
   ISIZE, total size, Last-Modified), then writes `sources.tsv`. A probe
   failure is fatal.
2. `download.sh` fetches each file resumably (`curl -C -`, stall-based
   `--speed-limit 1024 --speed-time 120`, no `--max-time`). It rejects a file
   on any of: size, gzip trailer, line count, or the full layout validation
   below. It also checks the license record.
3. `build.sh` / `scripts/rsp.py` checks every line and treats any violation
   as fatal for the file, which is never partially used:
   - length 74 + CRLF
   - `K7OL` prefix
   - timestamp within one day of the file date, with a valid time of day.
     +1 covers summer afternoons past 00 UT and overnight recording; -1
     covers 2013-06-18..22, whose first 18-34 lines are the last seconds of
     the previous UT day, continuing the previous file without overlap.
   - each field either 7 blanks or a right-aligned, optionally signed integer
   - the whitespace tokens equal the non-blank fields in order, so no column
     can shift

   For each channel, every line whose field is non-blank contributes
   `int(field)` in file order, packed as `<i2`. Blank fields are dropped for
   that channel only and counted (`dropped_blank_rows` in the index).
4. Channel-day exclusion uses the same rule in build and verify, and every
   exclusion is logged in `filtered/<id>/ingest_stats.json`. A channel-day is
   excluded if it has fewer than 1,000 readings (outage day), any value
   outside int16 (never clipped), or fewer than 16 distinct values (a
   stow-only day).
5. `verify.sh` / `scripts/verify_samples.py` shares no code with the builder.
   It streams each file through zlib and assigns whitespace tokens to columns
   by their right-edge character position. It then re-derives every sample
   and time series byte for byte, re-applies the exclusion rule, and checks
   index fields, manifest totals and floors. It also rejects degenerate
   samples (constant, or one value covering more than 90%).

### Deviation from the screener's row rule (deliberate)

The screener suggested keeping only lines with exactly 9 whitespace tokens.
Blanks are per column, however. On 2014-09-10, 3,399 lines (7.7% of 44,372)
have only the 245 MHz field blank. On 2015-03-11, 4,697 lines (11%) have only
the 1415 MHz field blank. A 9-token filter would discard valid 8800/15400
readings on all of those lines. The fixed-width parse keeps them. It is
stricter about the screener's actual concern, "never shift columns": the
fixed-width layout is asserted on every line, the token/field agreement check
makes a shifted column impossible, and any violation stops the build. Drop
counts are still recorded per sample.

Other screener points are kept as written, apart from the end of the scope
(see above). Later layouts cannot be mixed in. The
timestamp is auxiliary. Zeros and negatives are kept native. A channel-day
that overflows int16 is excluded whole, never clipped. The data are from
Sagamore Hill only.

## Known properties

- Timestamps are kept in file order. The upstream files contain occasional
  duplicate seconds (a few to ~40 per day) and rare one-second back-steps.
  These are recorded per day in `ingest_stats.json` and preserved in the
  auxiliary series.
- About 35 files (e.g. 2013-02-15/16, 2014-04-03/04/05) kept recording
  overnight. These files run to ~03-04 UT, and the next file starts where
  they stop: no overlap, up to 85,188 lines. During the night, 245 MHz is
  blank and 8800/15400 sit at a steady off-Sun level (about 102 / 260 SFU on
  2014-04-04). This is part of the native station-day record and is kept.
  On some days a channel stays at such a level all day (2013-02-15 at
  15400 MHz: 272-301 SFU).
- Rare spikes far above any flare level occur (2014-04-03, 15400 MHz:
  52,274 SFU; 2014-04-04, 8800 MHz: 25,102 SFU). The first overflows int16,
  so that channel-day is excluded whole. The second is kept native.
- The gate did not flag the two channels as sibling clones, so both are kept.
  8800 and 15400 MHz have different quiet-Sun levels (about 260-330 vs
  520-650 SFU), different off-Sun baselines, and different burst spectra.

## Files

- `discover.sh`: regenerates `sources.tsv` (metadata probes only)
- `sources.tsv`: pinned name, URL, size, Last-Modified, gzip CRC32/ISIZE,
  line count, and SHA-256. The SHA-256 values were pinned from the 2026-12-15
  driver download. `download.sh` re-runs and `build.sh` check them. Re-running
  `discover.sh` resets the column to `-`.
- `sources_excluded.tsv`: the five upstream-defective files and their defects
- `download.sh`, `build.sh`, `verify.sh`
- `scripts/rsp.py` (builder), `scripts/verify_samples.py` (independent
  verifier)
