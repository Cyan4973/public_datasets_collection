# NOAA NCEI ASOS 5-minute lowest cloud-base height uint8 development

## Outcome

Accepted `ncei_asos_5min_metar_lowest_cloud_base_hft_u8`. The recipe emits the base height of the lowest reported sky-condition layer in every ASOS 5-minute METAR-format report. Each value is the native 3-digit hundreds-of-feet code, one uint8 sample per station-month.

This is a new quantity for the corpus. The nearest accepted families measure other things:

- `noaa_isd_lite` `isd_sky`: total sky-cover code.
- `dwd_cdc_hourly_cloud_layer1_genus_code_u8`: observer cloud-genus code; layer heights were explicitly left out.
- `dwd_cdc_hourly_total_cloud_cover_okta_u8`: cloud amount.
- Cloudnet ceilometers: raw backscatter profiles.
- `noaa_asos_1min_pg1/pg2`: wind and temperature from the DSI 6405/6406 products.

None of them is a coded cloud-base height series. Strict v2 measured STRONG: the nearest family is `tr_ood:cdr_seaice_conc_nh_daily_u8` at fdist 0.398, and the production gap is −12.0%.

## Source and rights

- **Source:** NOAA NCEI "5-Minute Surface Weather Observations from the ASOS Network", DSI 6401, at `https://www.ncei.noaa.gov/data/automated-surface-observing-system-five-minute/access/2024/{01,04,07,10}/asos-5min-<ICAO>-2024MM.dat`.
- **Pinned files:** 1,000 station-month files, 1,168,600,150 bytes. `sources.tsv` pins exact per-file sizes and listing timestamps. NCEI publishes no checksums for these files.
- **Documentation:** `asos-5min_documentation.pdf`, SHA-256 `34abd871…c86e`.
- **Rights:** U.S. Government work of NWS/FAA/DoD/NCEI, public domain (17 U.S.C. 105). The ISO record `gov.noaa.ncdc:C00418` has a citation request ("… NCEI DSI 6401_02") and distribution- and use-liability disclaimers in its constraints, with no use or access restriction. `download.sh` fetches the record and checks its content. This is the same basis as the accepted `noaa_asos_1min_pg1/pg2` recipes.

## Shape and conversion

**Natural record.** One natural record is one station-month `.dat` file. A sample is the sequence of valid 5-minute reports in file order, which is time order.

**Value per report:**
- The body is cut at the first ` RMK`.
- The first token matching `^(FEW|SCT|BKN|OVC|VV)(\d{3}|///)(CB|TCU|///)?$` gives the value: its `hhh` is stored unchanged (BKN019 → 19, OVC000 → 0).
- CLR/SKC becomes the reserved code 255. Lowest layers above 254 (above 25,400 ft) are also folded into 255; there are 2,584 of these, counted per sample.
- This follows the accepted DWD genus convention of in-stream reserved codes.

**Dropped and counted, never mapped to 255:**
- reports with no sky group and no CLR/SKC (108,415);
- unknown heights (0);
- duplicate LST timestamps (890);
- non-structural lines (44 of 8,101,039).

**Station selection.** The rule never reads file contents: 4-character ICAO ids whose four 2024 month files are all at least 900,000 bytes. That gives 533 eligible stations, and 250 are taken at evenly spaced sorted positions: 247 CONUS stations and 3 Alaska stations.

**Excluded station-months (151):**
- 143 where 255 covers at least 80%, mostly dry July/October months in the West and Plains;
- 8 from K2WX and KMTP, which report no sky groups at all.

## Accepted output

- Station-months pinned: 1,000. Station-months kept: 849.
- Stations with samples: 248.
- Samples per month: Jan 247, Apr 241, Jul 207, Oct 154.
- Primary values: 6,893,973, which is also the primary byte count.
- Sample size: minimum 4,986 values, median 8,432, maximum 8,828.
- Distinct values: 86. Share of 255: 50.23% overall; per sample, median 0.52 and maximum 0.797.
- Layers above 12,000 ft: 0.81% of values, from 43 observer-augmented stations.
- Aggregate SHA-256 of the samples, concatenated in index order: `2972e14535cbdda7b3544019943bfa724854fcf683b280160871698b9b953813`.

## Judge checks

- **Gate:** `gate.py` passes with no warnings: 849 samples, median 8,432, width 8.
- **Verification:** I ran `verify.sh` myself: 849 samples verified, 151 excluded, 0 errors. Its separate whole-line-regex parser re-derives every byte, sha256, per-sample counter and the exclusion set, and checks the manifest totals. `build.sh` reads only `.data/downloads`. The driver's download log shows 1,000 files fetched and the semantic validation with `bad=0`.
- **Value histogram:** the values sit on the ASOS reporting lattice (100 ft steps to 5,000 ft, then 500 ft and 1,000 ft steps). The 39 off-lattice values (51, 52, 58, 59, 63, 66, 72, 76, 79) trace to genuine augmented source groups, such as `BKN051` at KGPI and KMLU, `FEW058` at KBGR and `FEW066` at KIAD.
- **Sample-level checks:**
  - timestamps are monotonic in every kept file;
  - all 849 sha256 are unique;
  - entropy ranges from 1.39 to 5.8 bits per value, median 3.6;
  - the value changes at a median 14.8% of report steps.
- **Ordering rule:** I checked "the first group is the lowest" across all 1,321,047 multi-layer reports in the kept files. The 10 exceptions are all garbled or concatenated transmissions.
- **Rights:** I read the constraints of the downloaded C00418 record myself. No credentials appear in any script, and there is no personal data.
- **Novelty:** I ran `novelty.py` through a /tmp wrapper, because the stock tool crashes with "Invalid IPv6 URL" on some existing recipe's URL. It found only same-host NCEI recipes and no cloud-base height in any recipe, the registry, the ledger or downstream. The type, instrument and archive queries return 0 matches each.
- **Volume:** 6.9 MB sits between the accepted KNMI visibility-code family (2.2 MB) and the DWD genus family (17.9 MB). The ~170:1 download ratio is tolerable because no leaner source of 5-minute sky groups exists.
- **Non-blocking wording item:** the manifest `description` says "250 U.S. ASOS stations", which is the pinned set. The realized output is 248 stations and 849 station-months, as the README and `ingest_stats.json` state exactly.
