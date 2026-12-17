# RHESSI observing-summary compressed count-rate codes (uint8) development

## Outcome

`rhessi_obssumm_compressed_count_rate_codes_u8` is accepted. The material is the archived RHESSI observing-summary count-rate codes:
- a byte-per-band encoding of the detector-averaged germanium count rate (counts/s/detector) at 4-s cadence;
- 4-bit exponent and 4-bit mantissa, monotone, decompressed in SSW by `hsi_obs_summ_decompress` and in SunPy by `uncompress_countrate`;
- two energy bands, each emitted as its own homogeneous series.

This is the first RHESSI or HESPERIA material in the local corpus, and nothing from it is downstream. Comparable count time series exist at other widths: Fermi GBM CSPEC (u16), BATSE CONT (i16) and GOES XRS (f32). Other instruments' 8-bit count codes also exist: POES MEPED, FAST ESA and Safecast. Novelty is therefore `new_source`.

## Source and rights

- **Archive.** RHESSI `hessidata/metadata/catalog/` at NASA GSFC HESPERIA, plus the official UC Berkeley SSL mirror.
  - The listing has 6,031 daily `hsi_obssumm_YYYYMMDD_NNN.fits` files from 2002-02-12 to 2018-08-05.
  - Every file is 1,569,600 bytes. The files were reprocessed on 2019-11-12 and carry Last-Modified 2020-01-03.
- **Selection.** 1,934 pinned file names: every 3rd UT day from 2002-02-12 to 2017-12-31, highest `_NNN` version per date.
  - `files.tsv` has SHA-256 `ae46a147b6869df3ddead446738b68d707b5938d387541cd5cd9db8c04c3caf9`.
- **Transfer.** Bytes 0-262143 of each file, about 507 MB in total.
  - 412 prefixes came from HESPERIA and 1,522 from the Berkeley mirror (HESPERIA started returning empty replies).
  - All prefixes are SHA-256 pinned in `pinned_ranges.sha256`.
- **License.** CC0-1.0 under the NASA Science Data license (https://science.data.nasa.gov/about/license): "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero."
  - RHESSI was a NASA Small Explorer.
  - The FITS headers carry no restrictive notice (`TELESCOP='HESSI'`, `OBSERVER='hessiops'`).

## Shape and conversion

- **Natural record.** One daily observing-summary file. Its extension `HSI_OBSSUMMRATEDATA` is a BINTABLE of 21,600 rows (4-s intervals over the UT day) with one column, `COUNTRATE`, of type `9B` (9 energy bands).
- **Asserted per prefix.** The FITS walk checks:
  - `TELESCOP` and `DATE_OBS`;
  - in RATEINFO: `N_TIME_INTV=21600`, `TIME_INTV=4.0`, `N_ENERGY_BANDS=9`, `ENERGY_EDGES` = 3, 6, 12, 25, 50, 100, 300, 800, 7000 and 15000 keV, and `UT_REF` equal to the day start;
  - in RATEDATA: the full header and a data extent inside the prefix.
- **Series.** Band indices are resolved from the edges: 6-12 keV is column 1 and 50-100 keV is column 4. Each day's column is taken with `data[b::9]` and written unchanged as one uint8 sample of 21,600 values.
- **Code 0.** Kept in place. It means no data (night, SAA, gaps) or a true zero rate; both decompress to 0 c/s/d.
- **Drop rule.** A day is dropped from a series when one code covers at least 80% of its intervals.
  - This dropped 86 days at 6-12 keV and 85 at 50-100 keV. All were zero-dominated, 80 were entirely zero, and they cluster in the anneal years.
  - `build_stats.json` lists every dropped day.

## Accepted output

| series | samples | bytes | code range | zero share p10/p50/p90 | median distinct codes |
|---|---|---|---|---|---|
| `rhessi_obssumm_rate_code_6_12kev_u8` | 1,848 | 39,916,800 | 0-169 | 0.148 / 0.301 / 0.413 | 71 |
| `rhessi_obssumm_rate_code_50_100kev_u8` | 1,849 | 39,938,400 | 0-162 | 0.146 / 0.156 / 0.408 | 47 |
| total | 3,697 | 79,855,200 | | | |

- Every sample holds 21,600 values. Each year from 2002 to 2017 keeps 93-122 days.
- Aggregate SHA-256 of the samples concatenated in index order: `befed926a8ac0d8a2134ff8772b0a5994a1db455ed8ec82f4ff34ae557aea079`.
- **Strict v2 (driver).** Verdict OK, with no redundant series, no sibling clones and no fill or interleave warnings.

| series | nearest family | fdist | best_bf | production gap |
|---|---|---|---|---|
| 6-12 keV | `household_power_uci:power_hvac` | 0.389 | 4.17 | -1.8% |
| 50-100 keV | `household_power_uci:power_hvac` | 0.347 | 4.71 | +0.5% |

## Caveats

- **"On-board compressed" wording is unverified.** The manifest and README describe the codes as compressed on board, and I could not confirm that.
  - The SSW source was unreachable: HESPERIA returned empty replies and the Berkeley path returned 404.
  - The per-file detector-segment selection (`SEG_INDEX_MASK`) and the 2019 reprocessing suggest the codes were produced by ground processing.
  - Either way the code is the archived, documented product field, so `native_numeric` holds.
- **Card typo.** The card lists a top band edge of 20000 keV. The files and the recipe use 15000 keV.
- **Late-mission noise.** The averaged detector set narrows from 2012 to 2017 as detectors degrade. Late-mission days have the same unit (per detector) but more noise.

## Judge checks

- **Gate and verify.**
  - `gate.py` passed with no warnings.
  - I ran `verify.sh` myself and it printed `verify ok`: 1,934 range pins checked, every sample re-derived and byte-compared, index and manifest counts exact.
  - `build.sh` and the parser make no network calls.
- **Pins and provenance.**
  - `discover.py`, re-run on the local listing, reproduces `files.tsv` byte-for-byte.
  - `pinned_ranges.sha256` is identical to the `ranges.sha256` written at download time.
  - I range-fetched `hsi_obssumm_20031002_136` (originally served by HESPERIA) from the Berkeley mirror: HTTP 206 with a matching SHA-256.
- **Bytes.**
  - I dumped every HDU header of a 2012 prefix with my own parser and decoded the RATEINFO row: edges, `DIM1_IDS` band labels, `N_TIME_INTV` and `TIME_INTV`.
  - An independent decode of 60 random days (locating the EXTNAME card, then the data block) matched every stored sample. The data offset was 34,560 in all of them.
  - The SunPy `uncompress_countrate` lookup (`ll*2**i + sum`) confirms the codes are monotone in count rate.
  - The samples show real instrument structure: zero runs of about 480 intervals (orbit night), ±1-2 code flicker on plateaus, attenuator steps and drift over the mission.
  - No two samples are identical (MD5), none has fewer than 10 distinct codes, and the maximum mode share is 0.787.
- **Rights.**
  - I opened the NASA license page and confirmed the quote.
  - No license, copyright or restriction text appears in the header region of 39 sampled prefixes.
  - The scripts contain no credentials.
- **Novelty.**
  - `novelty.py --terms` matches only this candidate. `--type`, `--instrument` and `--archive` each return 0.
  - `novelty.py --url` crashes on a pre-existing malformed URL in the corpus, so I grepped `datasets/`, `attempts/` and `reports/` for the hosts instead; nothing matched.
  - The MEPED, FAST ESA and Safecast count-code families are in the Strict v2 library and fall outside the top 10 neighbours.
