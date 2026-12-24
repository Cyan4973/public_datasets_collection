# austin_wavetronix_radar_15min_lane_volume_occupancy_u8

City of Austin (Texas) **Radar Traffic Counts**
(data.austintexas.gov view `i626-g7ub`, **Public Domain**). The data are Wavetronix
SmartSensor radar detectors on approaches of signalised arterial intersections.
Per detector and 15-minute bin, the source reports a vehicle **volume** (count)
and a percent **occupancy**. This is a historical table: the portal says
"12/16/2017-9/9/2021", but the realized rows run from 2017-06-18T23:15 to
2021-09-08T12:00 (detector first rows fall between 2017-06 and 2018-02). The
build records each detector's first and last timestamp. It has not been updated
since 2021-09-09 (`rowsUpdatedAt` 1631190607).

## Output

Two primary uint8 series, one sample per detector each (`det_<detid:03d>.bin`):

| series | source column | meaning | expected samples / bytes |
|---|---|---|---|
| `volume_u8` | `volume` | vehicles per 15-min bin **as published: count modulo 256** (upstream 8-bit wraparound, kept as is; 10,420 wrap dips) | 80 / 6,695,031 |
| `occupancy_u8` | `occupancy` | percent time occupied per bin, zero-inflated (~31% zeros), 69 rows >100 (36 exactly 255, likely an error/sentinel code) kept as stored | 77 / 6,559,258 |

A sample holds every row of one detector over its whole reporting life, in
stored order: year, month, day, hour, minute, then `row_id` as a tie-break.
Values are written unchanged, one byte per row. Lengths run from 13,608 to
110,931 values.

The realized build matches these counts exactly: 157 samples and 13,254,289
bytes, all 6,834,237 source rows of the 86 detectors, with 15 (detector,
series) samples dropped by the rule below. Over the table, 56,899 rows (0.83%)
have minutes off the quarter-hour grid and 8,155 rows repeat a timestamp. All of
them are kept as stored.

## Choices

- **Natural record**: one detector, which is one direction or lane group at one
  intersection, with its complete series. Detectors are not concatenated.
- **Excluded columns**: `speed` is left out on purpose, because it is the same
  regime as the existing MIDAS 15-minute speed u8 family. `curdatetime` is
  broken (it parses to 1970 or 156489). `timebin`, `day_of_week` and the
  calendar fields are calendar decompositions and are not emitted. Names and
  direction are metadata.
- **Stored order, no cleaning**: the minute lattice is not clean. In probed
  detectors 1 and 78, about 0.7-0.8% of rows have minutes off {0, 15, 30, 45}
  (for example 9, 29, 31). A few hundred rows per detector repeat a timestamp
  (201 in detid 78). Both are kept as stored, and `build_stats.json` counts them
  per detector. There is no padding or gap filling.
- **Volume is count modulo 256**: the published `volume` column wraps at 256
  upstream. Counts above 255 come back as small values, so for high-flow
  detectors the series is count mod 256, not a capped count. The evidence:
  - There is no pile-up at 255. The pooled histogram of kept volume samples
    falls smoothly: 250:2676, 251:2577, 252:2599, 253:2533, 254:2456,
    255:2464.
  - Isolated high→low→high dips occur while occupancy stays flat. For example,
    detid 49 at 2017-08-18T17:00 has volume `2.0` between 217 and 240, with
    occupancy 13 (neighbours 12).
  `build_stats.json` records `volume_wrap_dips` per detector: the indices i with
  vol[i-1] >= 200, vol[i] <= 30 and vol[i+1] >= 200, over the full series.
  The realized total is **10,420**, all in kept samples, across 39 detectors.
  detid 18 (1,349) and detid 93 (1,174) are the most affected. Values are kept
  exactly as published: no unwrapping (it cannot be done reliably), no clipping,
  and no detector is dropped for it.
- **Occupancy above 100**: 69 rows exceed 100, and 36 of them are exactly 255,
  which is likely an error or sentinel code. They are kept as stored and counted
  in `build_stats.json`.
- **Integrality**: the API serves numbers as `26.0` or `26`. download, build and
  verify accept only digits optionally followed by `.0…`, in the range 0..255.
  Anything else is fatal.
- **Drop rule (fixed)**: a (detector, series) sample is dropped when one value
  covers at least 80% of that detector's rows. Based on the probe this should
  drop volume for detids 63-67 and 73 (about 99-100% zeros) and occupancy for
  63-67, 73, 76, 77 and 97 (85% or more zeros). Detectors with fewer than 1,000
  rows would also be dropped; there are none.

## Acquisition

`download.sh` runs these steps:

1. Fetch the view metadata and require Public Domain, the pinned `rowsUpdatedAt`
   and the expected column types.
2. Run a GROUP BY `detid` query at download time. Its count, sum and max of
   volume and occupancy must equal `scripts/pinned_detectors.tsv`
   (86 detectors, 6,834,237 rows).
3. Send one SoQL CSV request per detector:
   `$where=detid=N&$order=year,month,day,hour,minute,row_id&$limit=200000`.
   There is no deep `$offset` paging. The largest detector has 110,931 rows, and
   a response that reaches the limit is rejected. Each file is checked for
   header, strict order, integer values in range, and a row count, sums and
   maxima equal to its pin. It is stored gzip-encoded (about 190 MB in total)
   and recorded with its SHA-256 in `download_summary.json`.

`discover.sh` documents how the pins were produced.

## Verification

`verify.sh` re-derives every sample with a separate decoder (zlib streaming plus
a byte-level field split). It re-sorts the rows to confirm the stored order and
applies the same integrality and drop rules. Then it requires:

- byte-identical samples (SHA-256)
- the pinned totals
- index schema and min/max
- manifest `sample_count` and `total_size_bytes`

It rejects constant samples, samples with fewer than 5 distinct values, and
duplicate samples.

## License

The view metadata has `"licenseId": "PUBLIC_DOMAIN"` and `"license": {"name": "Public Domain"}`,
with attribution "City of Austin, Texas - data.austintexas.gov".
