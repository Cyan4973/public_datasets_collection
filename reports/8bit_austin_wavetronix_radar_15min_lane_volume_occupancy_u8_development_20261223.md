# City of Austin Wavetronix radar 15-minute volume and occupancy uint8 development

## Outcome

Accepted `austin_wavetronix_radar_15min_lane_volume_occupancy_u8` from the City of
Austin "Radar Traffic Counts" open-data table (data.austintexas.gov view
`i626-g7ub`), after one documentation-only repair cycle.

The recipe emits two primary uint8 series. Each sample holds one Wavetronix
SmartSensor radar detector's complete 15-minute series in stored time order:

- `volume_u8`: the published vehicle count per bin.
- `occupancy_u8`: the percent of the bin during which the zone was occupied.

This is the first arterial radar-detector family in the corpus. The nearest
traffic families are different in shape:

- `usdot_dcm_portland_i205_loop_20s_volume_speed_u8`: 20-second freeway loop
  counts, 0..20.
- `madrid_urb_traffic_detector_15min_intensity_u16`: 16-bit.
- `usdot_dcm_seattle_wsdot_loop_20s_scan_count_u16`: occupancy scans, 16-bit.

Neither the downstream u8 corpus nor the le-u16 corpus has a traffic-detector
family.

The repair corrected the volume semantics. The first draft called the 2,464
rows at 255 an "8-bit bin-counter ceiling". The bytes show something else: the
published column is the 15-minute count modulo 256. Counts above 255 come back
as small values. The repair documents this and keeps the values exactly as
published.

## Source and rights

- Source: Socrata SODA 2 CSV endpoint, one request per detector:
  `/resource/i626-g7ub.csv?$select=row_id,year,month,day,hour,minute,volume,occupancy&$where=detid=N&$order=year,month,day,hour,minute,row_id&$limit=200000`
- Version pin: `rowsUpdatedAt` 1631190607 (2021-09-09). This is a historical
  table that is no longer updated.
- Detector pins: `scripts/pinned_detectors.tsv` holds the row count, sums and
  maxima of 86 detectors. They must match a GROUP BY query taken at download
  time.
- Download: 182,420,458 bytes of gzip CSV.
- License: Public Domain. The view metadata declares
  `"licenseId": "PUBLIC_DOMAIN"`, `"license": {"name": "Public Domain"}` and
  attribution "City of Austin, Texas - data.austintexas.gov". `download.sh`
  re-checks it.
- Safety: aggregate per-detector counts only, no personal data.

## Shape and conversion

Each natural record is one detector, meaning one approach or direction at one
signalised intersection, with its whole reporting life. The rows are ordered by
(year, month, day, hour, minute), with `row_id` as the tie-break. The integer
`volume` and `occupancy` fields arrive as `'26.0'`-style strings. Integrality
and the 0..255 range are asserted, and each value is written as one byte.
Nothing is unwrapped, clipped, padded, resampled or de-duplicated.

Over the table, 56,899 rows (0.83%) have minutes off the quarter-hour grid and
8,155 rows repeat a timestamp. Both are kept as stored and counted in
`build_stats.json`.

`speed`, the broken `curdatetime`, the calendar fields and the IDs are not
emitted.

Drop rule (fixed): a (detector, series) sample is dropped when one value covers
at least 80% of that detector's rows. This drops 15 samples:

- volume for detids 63-67 and 73
- occupancy for detids 63-67, 73, 76, 77 and 97

Volume wraparound: `build_stats.json` counts 10,420 isolated high→low→high
dips (vol[i-1] >= 200, vol[i] <= 30, vol[i+1] >= 200) across 39 detectors. The
most affected are detid 18 (1,349) and detid 93 (1,174). Occupancy: 69 rows
are above 100, and 36 of them are exactly 255 (likely an error or sentinel
code). They are kept as stored.

## Accepted output

| series | samples | bytes / values |
|---|---|---|
| `volume_u8` | 80 | 6,695,031 |
| `occupancy_u8` | 77 | 6,559,258 |
| **total primary** | **157** | **13,254,289** |

- Sample length: minimum 13,608 values, median 97,139, maximum 110,931.
- Source rows consumed: 6,834,237 rows of 86 detectors, spanning
  2017-06-18T23:15..2021-09-08T12:00.
- Aggregate SHA-256 of the sample bytes, concatenated in index path order:
  `21db33ce28b8e7d1af998ae735d117aa61fbccee843e312e8dd4b0edd4fd6bd1`
- Strict v2: OK for both series.

| series | nearest family | fdist | d_bf | best_bf | gap_pct |
|---|---|---|---|---|---|
| volume | noaa_wcsd_em302 water column i8 | 0.239 | 8.6% | 1.40 | -0.67 |
| occupancy | mpeg2 slice quantiser u8 | 0.274 | 16.2% | 3.56 | -3.19 |

There are no redundant series, sibling clones, fill warnings or interleave
warnings.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS with no warnings.
- `bash staging/<id>/verify.sh`: passed in 21 s. It re-derives all 157 samples
  byte-identically with a separate zlib and byte-split decoder.
- Bytes unchanged by the repair: the driver build logs before and after the
  repair differ only by the new stats line, and both Strict v2 outputs carry
  the same features and ratios.
- Byte inspection with stdlib Python:
  - Lengths and min/max match the index.
  - The pooled volume tail falls smoothly through 240..255 (3252→2464), so 255
    is not a ceiling.
  - Occupancy is 28% zeros pooled, with 36 values at 255.
  - The raw det_018 CSV rows match the sample bytes.
- Mod-256 claim checked on the bytes:
  - At all 10,420 dips, (v+256) minus the neighbour mean has deciles 13..44,
    and occupancy minus the neighbour mean has median +1.
  - So these are wrapped peaks, not dropouts.
  - Detid 18 on 2018-03-14 shows sparse single-bin wraps at 09:15 and 16:00,
    with true counts elsewhere.
- Near-duplicates: the highest equal-byte fraction between same-length
  detectors is 0.29 for volume and 0.61 for occupancy.
- Rights: I checked the pinned and the live view metadata, and both say
  PUBLIC_DOMAIN. No credentials appear in any script. build and verify have no
  network calls.
- Novelty:
  - `novelty.py --url` crashes on every URL with "Invalid IPv6 URL" from a
    corpus URL (a tool bug). Instead I grepped `datasets/`, `staging/`,
    `attempts/dataset_status.tsv` and `pipeline/candidates.tsv`: only this
    recipe uses `austintexas`, `i626-g7ub` or Wavetronix.
  - `--type/--instrument/--archive` match only the measurement type, in the
    Madrid u16 and Portland u8 recipes.
  - The downstream `transformer/source_data/u8` and `le-u16` have no traffic
    family.
