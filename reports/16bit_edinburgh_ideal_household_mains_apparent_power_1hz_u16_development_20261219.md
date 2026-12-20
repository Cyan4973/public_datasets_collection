# IDEAL household whole-house mains apparent power uint16 development

## Outcome

Accepted `edinburgh_ideal_household_mains_apparent_power_1hz_u16` from the University of Edinburgh DataShare release of the IDEAL Household Energy Dataset (handle 10283/3647, doi:10.7488/ds/2836).

The family is whole-house mains electricity power in integer watts at about one reading per second. It comes from the IDEAL `electric-mains` sensorbox, whose 30 A and 100 A current clamps the publisher merged into one `electric-combined` stream. Nearby local families differ:

- `ceda_ukdale_iam_appliance_power_u16`: 6 s plug-level appliance monitors, zero-heavy.
- `london_lcl_smart_meter_halfhourly_wh_u16`: half-hourly energy.
- `household_power_uci`: 1-minute kW from a single house.

This family is a 1 Hz whole-house aggregate from a new source and archive.

## Source and rights

- Source: DataShare bitstream `household_sensors.zip`, `https://datashare.ed.ac.uk/server/api/core/bitstreams/32316855-78ab-4279-8543-2992b12d322f/content`.
- Archive: 15,863,138,394 B, DSpace MD5 = ETag `11e484d8eca21697c163721cf625c53e`, ZIP64 with 1,595 entries, central directory 252,337 B at offset 15,862,885,959.
- Licence: CC BY 4.0. The DSpace item `dc.rights` reads: "The IDEAL Household Energy Corpus is released under the Creative Commons Attribution 4.0 license agreement (also called CC BY 4.0)." It is item-level and covers every bitstream, including `household_sensors.zip`. `download.sh` re-checks it on every run.
- Citation: Goddard, N. et al. (2021), IDEAL Household Energy Dataset, University of Edinburgh, School of Informatics.
- Safety: consented, anonymised homes keyed by numeric id. The survey and participant metadata archive is not fetched.

## Shape and conversion

- Natural record: one home's complete `sensordata/home<id>_*_electric-mains_electric-combined.csv.gz` member, with all readings in file (time) order.
- Selection: the 18 homes whose id is a multiple of 13 (65 to 325), chosen on id only. `download.sh` re-derives the selection from the live central directory and requires it to equal `members.tsv`.
- Fetch: each member is one exact byte range (local header plus DEFLATE data). Each range must return 206 with the exact Content-Range and the pinned ETag, and is validated against the pinned CRC32 and inflated size.
- Decode: raw inflate, then gzip, then strict `YYYY-MM-DD hh:mm:ss,<digits>` parsing, then uint16 LE. There is no scaling, clipping, resampling, de-duplication or reordering, and no decompressed CSV is written to disk.
- Timing: two auxiliary uint32 run-length series (segment start in unix seconds, segment length) reconstruct every timestamp. They do not count toward acceptance.
- Excluded: the other 236 homes (all 254 would be about 10 GB), the 5 s subcircuit members, gas, temperature, appliance and weather streams.

## Accepted output

- Fetched ranges: 870,182,098 B (inflated `.csv.gz`: 1,031,016,148 B)
- Primary samples: 18
- Primary values: 326,923,243
- Primary bytes: 653,846,486
- Minimum sample: 2,911,664 values (home 143)
- Median sample: 14,173,268.5 values
- Maximum sample: 47,641,210 values (home 65)
- Value range: 0-19,406 W. 37.6% of readings are above 255, and zeros are 0.0012% of readings.
- Auxiliary segments: 12,863,607 per series, 51,454,428 B each.
- Strict v2: STRONG, best_bf 4.48, gap -4.06%, nearest `cor2a_total_brightness_dn_u16` at fdist 0.486. No redundant series, sibling clones, fill or interleave warnings.

## Judge checks

- `gate.py` PASS with no warnings.
- Re-ran `verify.sh`: VERIFY OK (6m08s). Its independent parser and `struct` re-encode match the SHA-256 of all three series for all 18 homes. `build.sh` uses local files only.
- Decoded the first CSV lines of homes 91, 117 and 234 directly from the fetched ranges; the samples match value for value.
  - The leading `0` reading in each file and the half-values after a skipped second (262 then 131) are in the publisher's data.
- Per-home statistics from all 18 samples:
  - p50 82-657 W, p99 1,676-8,895 W.
  - 3,024-6,573 distinct values; value entropy 3.9-9.3 bits.
  - Low values fill the integer grid densely, high values sparsely.
  - Longest constant run 7,819 s, so no sensor is stuck.
  - Timestamps are monotone and the auxiliary segment lengths add up to the primary counts.
  - Spans 55-598 days, coverage 0.37-0.92.
  - All 18 sample digests are distinct.
- Confirmed the units and cadence in the publisher's `IDEALdata.md`, pulled with a small range request into `documentation.zip`: "electric-mains and electric-combined readings are in Watts; 1-second data", with the 30A/100A clamps "amalgamated".
- Confirmed the item-level CC BY 4.0 `dc.rights` in the fetched `item.json`, and the bitstream size and MD5 in `bundles.json`.
- novelty.py:
  - URL and term searches (run from a `/tmp` copy patched only to skip an unparseable URL in an existing recipe) found no prior IDEAL or DataShare use in recipes, registry, ledger or downstream.
  - `--type/--instrument/--archive` found five `energy_load_series` families and no same instrument line or archive.
  - Downstream u16 has the UCI 1-minute `power_global_active`, so the novelty kind is `new_source`.
- Known limits: 18 of 254 homes, bounded by the 1 GB cap at whole-recording boundaries. Range integrity rests on the pinned CRC32 and sizes plus the archive ETag/MD5; there is no SHA-256.
