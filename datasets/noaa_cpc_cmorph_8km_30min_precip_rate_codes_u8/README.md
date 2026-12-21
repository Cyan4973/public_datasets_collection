# NOAA CPC CMORPH 8 km / 30-min precipitation-rate codes (legacy 1-byte format), uint8

Native 1-byte precipitation-rate codes of the operational CMORPH product
(CPC MORPHing technique, V0.x), global 60N-60S at 8 km and 30 minutes, taken
from the frozen legacy CPC directory
`https://ftp.cpc.ncep.noaa.gov/precip/global_CMORPH/30min_8km/`.

- One sample = one half-hourly global field of the `cmorph` variable:
  1649 rows (north to south, 59.96N first, as stored) x 4948 columns
  (eastward from 0.036E) = 8,159,252 uint8 values.
- Code `c` in 0..254 means `c x 0.2` mm/h. 255 = undefined (no estimate),
  kept as stored.
- 72 samples (36 files x 2 half hours), 587,466,144 bytes.

## Source and format

CPC stopped feeding `/precip/global_CMORPH` on 2017-04-13. `30min_8km/` still
holds 864 hourly files: 24 per day for 2017-03-01..2017-04-04 and for
2017-10-02. Each file `CMORPH_8KM-30MIN_YYYYMMDDHH.Z` is Unix `compress`
(LZW). Decompressed, it is a GrADS flat binary of exactly 6 x N bytes
(N = 4948 x 1649):

| block | byte offset | variable | half hour | used |
|---|---|---|---|---|
| 0 | 0 | cmorph | HH:00 | **kept** |
| 1 | N | time | HH:00 | dropped (offset check only) |
| 2 | 2N | satid | HH:00 | dropped (offset check only) |
| 3 | 3N | cmorph | HH:30 | **kept** |
| 4 | 4N | time | HH:30 | dropped (offset check only) |
| 5 | 5N | satid | HH:30 | dropped (offset check only) |

The layout comes from the pinned control file `CMORPH_8km-30-minute.ctl`
(`UNDEF 255`, `XDEF 4948`, `YDEF 1649` with `OPTIONS yrev`, `VARS 3`,
cmorph "mult. by 0.2 to get mm/hr units", `TDEF ... 30mn`). The CPC
termination notice confirms the legacy char*1 format, the 0.2 scaling, the
north-to-south orientation, and the timestamp and satellite-ID variables.

The successor `/precip/CMORPH_V0.x/RAW/8km-30min/` is float32 mm/h, stored
south to north and without time/satid. It is deliberately not used: this
recipe keeps the native 1-byte codes.

## Selection

`sources.tsv` pins all 36 files: one per available day, with UTC hour
`(7 * i) mod 24` for day index `i` (0..35, in date order). The first 24 days
cover each UTC hour once, so the diurnal cycle is sampled evenly. Both half
hours of every file are kept. Each row of `sources.tsv` pins the name, size,
SHA-256 and Last-Modified time. `scripts/cmorph.py` pins `sources.tsv` itself
by SHA-256. Download size: 38,843,897 bytes plus two small text files.

## Zero is a measurement, not fill

About 93% of every field is code 0. That is the measured no-rain rate:
rain covers only about 6-7% of the 60N-60S belt at any half hour. Zero is
not fill or padding. Missing data has its own code, 255, which covers only
0.02-1.3% of a field. So the gate's single-value share warning (>= 80%) is
expected for this quantity. The same shape appears in the accepted
`ncei_hpd_v2_coop_hourly_precip_hundredths_u8`. The recipe changes no
values: zero and 255 are both emitted as stored.

## Scripts

- `download.sh`: runs the self-test, then fetches the control file, the
  notice and the 36 pinned `.Z` files with resumable curl. It checks size and
  SHA-256, then decompresses each file with `gzip -dc` and checks its
  semantics (`check-file`). Any missing file or mismatch is fatal.
- `build.sh`: works from local files only. It runs the self-test, re-checks
  the pins, decompresses with `gzip -dc`, and requires exactly 6N bytes.
  Blocks 1/4 must look like `time` (codes 0..60 or 255) and blocks 2/5 like
  `satid` (only {16, 17, 18, 118, 119, 151, 152, 255}), which proves the
  offsets. It then applies the field policy to blocks 0 and 3 and writes them
  unchanged, plus `samples.jsonl` and `ingest_stats.json`.
- `verify.sh`: decodes each `.Z` again with an independent pure-Python LZW
  decoder (ncompress semantics: 9-16 bit codes, group padding on width change
  and CLEAR). It re-checks the time/satid blocks and compares blocks 0 and 3
  byte for byte with the samples. It recounts codes with a different counter
  under the same policy, then checks index fields, duplicates, family-level
  distinct codes and manifest totals.

Field policy (build and verify): 255 share <= 5%; zero share within 50-99%;
rain codes (1..254) >= 0.5%; >= 60 distinct codes; max rain code >= 60;
no duplicate fields; >= 150 distinct codes across the family.

Self-test: a synthetic `.Z` encoder (block mode, maxbits 9/12/13/16, with
and without CLEAR codes, plus a random input that fills the 16-bit table)
round-trips through both the pure-Python decoder and `gzip -dc`. Negative
cases (bad magic, swapped blocks, short file, all-zero field) must be
rejected. While authoring, the pure-Python decoder matched `gzip -dc` byte
for byte on all 36 pinned files.

Authoring statistics over all 72 fields: undefined 0.02-1.32%, zero share
92.4-94.5%, rain share 5.4-7.3%, 153-217 distinct codes per field, max code
191-250 (50 mm/h), 250 distinct codes across the family.

## License

U.S. Government work by NOAA NWS / NCEP Climate Prediction Center, in the
public domain. NWS disclaimer (https://www.weather.gov/disclaimer): "The
information on National Weather Service (NWS) Web pages are in the public
domain, unless specifically noted otherwise, and may be used without charge
for any lawful purpose so long as you do not: 1) claim it is your own ...,
2) use it in a manner that implies an endorsement or affiliation with
NOAA/NWS, or 3) modify its content and then present it as official
government material."

Attribution: NOAA CPC / NCEP. Cite Joyce, R. J., J. E. Janowiak, P. A.
Arkin, and P. Xie, 2004: CMORPH: A method that produces global precipitation
estimates from passive microwave and infrared data at high spatial and
temporal resolution. J. Hydrometeor., 5, 487-503
(https://ftp.cpc.ncep.noaa.gov/precip/CMORPH_V1.0/REF/Joyce_et_al_2004_JHM_CMORPHP.pdf).

## Caveats

- The source is a frozen leftover that CPC could delete. If it does, the pins
  make `download.sh` fail loudly rather than fetch something else.
- The 2017-10-02 day sits six months after the others. Its fields have the
  same layout, code set and statistics, and it is kept because it is part of
  the same frozen directory.
- The two half hours of one file are distinct morphed fields 30 minutes
  apart, so they are correlated but not identical (duplicates are fatal).
