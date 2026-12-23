# DWD ICON Global NWP Significant Weather (WW) Codes, UInt8

This recipe collects complete global fields of **WW**, the significant-weather diagnostic
of the Deutscher Wetterdienst (DWD) ICON global model. WW is a WMO code table 4677
present-weather code per model cell, on the 2,949,120-cell R03B07 (~13 km) icosahedral
grid. Each sample is one GRIB2 message: one run at one forecast lead time, decoded to
the integer codes and stored as uint8 in native ICON cell order.

- Source: `https://opendata.dwd.de/weather/nwp/v1/m/icon/p/WW/r/<run>/s/PT<hhh>H00M.grib2`
  (DWD open data server, anonymous HTTPS, nginx autoindex).
- License: CC BY 4.0. `opendata.dwd.de/README.txt` says "Access is granted without
  registration. The following terms of use apply:
  https://www.dwd.de/EN/service/legal_notice/legal_notice_node.html". That legal notice
  says: "All open spatial data and spatial data services of the DWD as well as all DWD
  services that are defined as high-value datasets (HVD) may be re-used under the Creative
  Commons licence conditions CC BY 4.0 providing the source is acknowledged. Spatial data
  here includes any location-related weather and climate information offered for access."
  Attribution: Deutscher Wetterdienst.

## Rolling archive: the objects cannot be re-fetched

DWD keeps only the latest four or so runs (about 24 h) of ICON output. This recipe
therefore cannot pin URLs in advance, and **the exact objects it fetched cannot be
downloaded again later**. A later re-run of `download.sh` on an empty data directory
collects a different window of runs with the same layout. Unlike the accepted ECMWF
open-data recipes, which read a persistent AWS archive, nothing here is archival.

`download.sh` handles this as follows:

1. It lists `r/` and each run's `s/` directory at run time. The listings are saved
   under `downloads/<id>/listings/`.
2. It selects the most recent complete runs, at most 4 and at least 3. A run is complete
   when every target step is listed. If a newer run is still being published, it waits
   up to 2 h for that run to finish. If a run disappears mid-download (HTTP 404), it
   drops that run and plans again.
3. It downloads with `curl -L -C -` into `.part` files, using a stall-based abort and
   requiring the size given in the listing. It then fully decodes and checks every file
   (see below).
4. It pins the result in `downloads/<id>/sources.tsv`, which records the run, step, URL,
   size, sha256, binary scale factor and code statistics for each file. `build.sh` and
   `verify.sh` read only these pinned files and re-check every sha256. Once
   `sources.tsv` is complete, re-running `download.sh` only re-checks it.

Target steps (step 0 is excluded):

| runs | steps | fields per run |
| --- | --- | --- |
| 00 and 12 UTC | +12 h … +180 h every 12 h | 15 |
| 06 and 18 UTC | +12 h … +120 h every 12 h | 10 |

Four consecutive runs always include two of each kind, giving **50 fields =
147,456,000 bytes**. A planning probe against the 2026-12-22 06/12/18 UTC and 2026-12-23
00 UTC listings came to 50 files and 174,459,269 bytes to download. If only three runs
can be completed, the realized output is 35 or 40 fields; the manifest is then set to
the realized count.

**Realized (download 2026-12-23 04:22 UTC):** runs 2026-12-22T06, T12, T18 and
2026-12-23T00, all 50 fields, 174,542,008 bytes downloaded (pinned in sources.tsv),
147,456,000 bytes of output. Every field has E = -9, 25-27 distinct codes, the largest
single-code share is 0.328-0.355 (code 3, overcast) and precipitation codes cover
14-16% of cells. 27 of the 28 DWD codes occur across the collection (99 is absent).
Strict v2 verdict: STRONG. The production gap is -19.98%, the nearest family is
gooseex_alice_lidar_point_semantic_class_u8 at fdist 0.334, and there are no clones
and no fill warnings.

Step 0 (the analysis) is excluded for two reasons. It contains no precipitation states:
the probe field held only codes 0-3, 45 and 48. It is also packed with E = -10 instead
of -9. It is a different regime.

## Codes

The GRIB2 value is Y = (R + X·2^E)/10^D with R = 0, D = 0 and E = -9, so Y = X/512.
Y is the WW code. Every decoded X must be an exact multiple of 2^-E, and every Y must be
in the DWD WW subset of WMO 4677:

| code | meaning |
| --- | --- |
| 0, 1, 2, 3 | clear, mainly clear, partly cloudy, overcast |
| 45, 48 | fog, depositing rime fog |
| 51, 53, 55 | drizzle (slight, moderate, dense) |
| 56, 57 | freezing drizzle |
| 61, 63, 65 | rain (slight, moderate, heavy) |
| 66, 67 | freezing rain |
| 71, 73, 75, 77 | snow fall (slight, moderate, heavy), snow grains |
| 80, 81, 82 | rain showers |
| 85, 86 | snow showers |
| 95, 96, 99 | thunderstorm, with hail, heavy with hail |

Probe fields decoded during authoring (run 2026-12-22 12 UTC, plus one field each from
the 06 and 00 UTC runs) had 25-26 distinct codes. Typical shares at +24 h: 3 = 33.3%,
2 = 29.8%, 1 = 11.0%, 0 = 9.1%, 80 = 6.2%, 61 = 2.9%, 71 = 2.4%, 95 = 2.2%, 85 = 1.3%,
and the remaining codes below 1% each. The largest single-code share was 33-35%, far
from the 80% fill limit.

The codes are categorical but ordered by WMO by increasing significance. What makes
them compressible is the spatial structure in ICON cell order: cloud regimes, frontal
precipitation bands, snow at high latitudes and convection in the tropics.

## Decoding (pure standard library)

`scripts/icon_ww.py` walks the GRIB2 sections and requires every message to have:

- edition 2, discipline 0, centre 78, one message per file, a `7777` trailer;
- grid template 3.101 with 2,949,120 points, numberOfGridUsed 26 and grid UUID
  `a27b8de618c411e4820ab5b098c6a5c0` (ICON-EU and ICON-D2 files are rejected);
- product template 4.0 with category 19, parameter 25, generating process 2 and surface
  type 1; the reference time must equal the run directory and the forecast time must
  equal the step;
- data template 5.42 with R = 0.0, E ∈ {-9, -10}, D = 0, 16 bits, CCSDS flags 0x0e
  (MSB, 3-byte, preprocessing), block size 32, RSI 128;
- bitmap indicator 255.

`scripts/aec.py` is a CCSDS 121.0-B adaptive Rice decoder with libaec semantics:

- **Option ids:** 4 bits. id 0 is low entropy: one more bit, 0 for a zero-block run and
  1 for second extension. id 15 is uncompressed. Otherwise the block is split-sample
  with k = id-1: FS parts first, then k-bit LSB parts.
- **Reference sample:** the 16-bit reference sample of each RSI follows the full option
  id and occupies slot 0 of the first block.
- **Zero-block runs:** count = FS+1. FS+1 = 5 means ROS: the rest of the 64-block segment
  or of the RSI, whichever ends first. Counts above 5 are decremented by one.
- **RSI boundaries:** there is no byte alignment between RSIs. The 2,949,120 samples are
  exactly 720 RSIs of 4096 samples.
- **Post-processing:** the CCSDS inverse mapping and the unit-delay predictor are
  inverted per RSI.

The decoder fails on:

- a value count other than 2,949,120;
- an overrun, or more than 7 trailing bits, or non-zero padding;
- a value that is not a multiple of 2^-E;
- any code outside the set above.

Real probe streams used every option type except second extension: zero runs with
explicit counts, ROS at both segment ends and RSI ends, k = 4..13, and uncompressed.
Second extension never appears because the residuals are multiples of 512. Each field
decodes in about 1 s.

The self-test (`icon_ww.py selftest`, run by download and build) has three parts:

- A test encoder (`aec.encode`) writes synthetic streams that cover every option type:
  all 14 k values, second extension, uncompressed, explicit zero runs, and ROS at
  segment and at RSI ends. The decoder must reproduce them exactly.
- 20 of 20 random bit flips must be detected.
- Synthetic GRIB2 messages with E = -9 and -10 must decode. Messages with a wrong
  parameter, a wrong UUID, a missing trailer, a wrong run or step, or a non-WW code must
  be rejected.

No reference libaec was available, so correctness on real data rests on several
independent invariants:

- every one of the 2.9 M decoded values per field is an exact multiple of 512;
- the stream ends exactly at the byte padding;
- all codes fall in the 28-code WW set;
- the fields have plausible meteorology.

A decoding error would break these almost surely.

`verify.sh` (`scripts/verify_ww.py`) re-derives every sample with a separately written
section walker and a second AEC decoder. This decoder uses a byte-window bit reader and
the explicit CCSDS theta/delta inverse mapping, and shares no code with `aec.py`; the two
decoders agreed byte-for-byte on four probe fields. It requires equality with the built
samples, and checks:

- index fields;
- manifest totals;
- 3-4 consecutive 6-hourly runs with complete step lists;
- per-field non-degeneracy: at least 10 distinct codes, a top code below 80%, and
  precipitation codes on at least 1% of cells;
- no duplicate fields;
- at least 20 distinct codes across the collection;
- source sha256 values.

## Output

- `samples/<id>/ww_codes_u8/<YYYYMMDDHH>_PT<hhh>.bin`: 2,949,120 uint8 codes.
- `index/<id>/samples.jsonl`: one row per field, giving the run, step, E, the source URL
  and sha256, the sample sha256, and code statistics.
- `filtered/<id>/field_stats.tsv`: the per-field code histograms.

## Novelty and nearest families

No accepted recipe uses DWD NWP model output (`weather/nwp`). The nearest families are:

- `dwd_cdc_hourly_present_weather_ww_code_u8`: the same WMO 4677 code table, but
  human-observed station time series, not a model-diagnosed global field.
- `noaa_mrms_conus_precipflag_codes_u8`: radar precipitation type over CONUS on a
  regular grid. It has no cloud or fog states and a different code alphabet.

An early Strict v2 run (`zlsim.py gate`) on four decoded probe fields gave **STRONG**:

- the production model gap was -19.9%;
- the nearest family was `gooseex_alice_lidar_point_semantic_class_u8` at fdist 0.33
  (d_bf 0.76);
- there were no clones and no fill warning (mode share 0.41).

## Caveats

- Consecutive 12 h steps of one run are correlated, and runs overlap in valid time.
  This is the natural population the server offers at any moment.
- `sources.tsv` and the listings are generated at download time and are not committed.
  They are the provenance record of the realized window.
