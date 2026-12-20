# IDEAL household whole-house mains apparent power, 1 Hz, uint16 watts

This recipe collects whole-house mains electricity readings from the IDEAL
Household Energy Dataset (University of Edinburgh DataShare, handle
10283/3647, doi:10.7488/ds/2836). It uses the `electric-mains` sensorbox's
`electric-combined` stream: the readings of a 30 A and a 100 A current clamp,
which the publisher amalgamated into one stream. The units are integer watts
of apparent power, at about one reading per second.

- `IDEALdata.md`: "electric-mains and electric-combined readings are in
  Watts; 1-second data".
- `IDEALoverview.pdf`: "1-second apparent power in all homes".

Each home's complete recording becomes one uint16 little-endian sample, in
file (time) order.

- Primary series: `ideal_mains_combined_power_w_u16`, 18 samples (one per
  home).
- Auxiliary series: `ideal_mains_segment_start_unix_s_u32` and
  `ideal_mains_segment_length_u32`. These are a lossless run-length timing
  layout. A segment is a maximal run of readings stepping by exactly +1 s, so
  every gap, duplicate or backward step starts a new segment. Together they
  reconstruct each reading's UTC timestamp. They do not count toward
  acceptance.

## Source and licence

- Archive: `household_sensors.zip`, 15,863,138,394 B, ZIP64 with 1,595
  entries. The DSpace MD5 is `11e484d8eca21697c163721cf625c53e`, which is
  also the HTTP ETag. Last-Modified is `Wed, 10 Mar 2021 14:40:44 GMT`.
  Bitstream URL:
  `https://datashare.ed.ac.uk/server/api/core/bitstreams/32316855-78ab-4279-8543-2992b12d322f/content`.
- Licence: CC BY 4.0. The item's `dc.rights` reads: "The IDEAL Household
  Energy Corpus is released under the Creative Commons Attribution 4.0
  license agreement (also called CC BY 4.0)." `download.sh` re-checks it
  through the DSpace REST API.
- Citation: Goddard, N. et al. (2021), *IDEAL Household Energy Dataset*,
  University of Edinburgh, School of Informatics,
  https://doi.org/10.7488/ds/2836. Attribute IDEAL / University of Edinburgh.

## Scope and selection

The archive holds 254 `electric-mains_electric-combined` members, one per
home. Home 223 has no mains data, according to the publisher. The recipe
keeps a bounded subset chosen on the home id alone, never on value
statistics: **every home whose id is a multiple of 13**. That gives 18 homes:
65, 78, 91, 117, 143, 156, 169, 182, 195, 208, 221, 234, 247, 260, 273, 286,
299 and 325. Their ids run across the whole recruitment period, from late-2016
installs to 2018 installs.

- Fetched ranges: 870,182,098 B, listed in `members.tsv`.
- Inflated `.csv.gz` content: 1,031,016,148 B.
- Realized output: 326,923,243 readings, so the primary series is
  653,846,486 B as uint16 (18 samples). Per home the count runs from 2.91 M
  readings (home 143, 5.8 MB) to 47.6 M (home 65, 95.3 MB). The auxiliary
  segment series hold 12,863,607 segments each, 51,454,428 B per series.
- Member sizes range from 9.9 MB compressed (home 143, a short recording) to
  129 MB (home 65).

Excluded:

- The other 236 homes. All 254 would be about 10 GB as uint16, ten times
  the 1 GB cap. Taking every 10th home id would reach about 955 MB, too close to
  the cap.
- `electric-subcircuit_*` members, which hold 5 s real power from enhanced
  homes: a different quantity and cadence.
- Gas-pulse, tempprobe and weather members.
- `room_and_appliance_sensors.zip` and `auxiliarydata.zip`.

Homogeneity: every sample comes from the same sensor type (the IDEAL
electric-mains clamp pair, amalgamated by the publisher), reports the same
quantity (whole-house apparent power, integer W), at the same nominal 1 s
cadence, through the same IDEAL sensorbox/base-station pipeline. Home 78's member
lists a single sensor id (`sensor2978`) instead of a `c`-combined pair. It is
still published under the same `electric-combined` sensor type and is kept.

Width: across all 18 homes, **37.6% of readings are above 255** W (per
home from 6.5% for home 299 to 94.7% for home 156). The global maximum is
19,406 W, and per-home maxima run from 8,983 to 19,406 W. Base-load plateaus
often sit below 256, and appliance steps go well above. Zeros are rare
(0.0012% of readings). Per home there are 3,024 to 6,573 distinct values.
Values never come near 65535, so uint16 is the natural lossless width, and
uint8 would truncate more than a third of the readings. The figures come from
`filtered/<id>/ingest_stats.json`.

## Decode path

1. `download.sh`:
   - Checks `dc.rights` (CC BY 4.0) and the bitstream size and MD5 through
     the DSpace REST API.
   - Fetches the last 256 KiB of the archive. The response must be HTTP 206
     with the exact Content-Range and the pinned ETag.
   - Parses the ZIP64 end records and the central directory (1,595 entries,
     252,337 B at offset 15,862,885,959).
   - Re-derives the multiple-of-13 selection, which must equal `members.tsv`.
   - Fetches each member as one exact range (local header plus DEFLATE data)
     with curl `--speed-limit/--speed-time` and no `--max-time`.
   - Resumes interrupted ranges by requesting only the missing suffix. Every
     chunk must come back 206 with the exact Content-Range and the pinned
     ETag.
   - Validates each completed range: the local header must match the central
     directory (method 8, no data descriptor), the DEFLATE stream must end
     exactly at the range end, the CRC32 and size of the inflated `.csv.gz`
     must match, the gzip stream must decode cleanly, and the first line must
     have the right shape.
   - Discards and refetches a range that fails validation.
   - Keeps members compressed. The download footprint is about 870 MB.
2. `build.sh` (`scripts/ideal_build.py`, local only):
   - Stream-decodes each member: raw DEFLATE, then gzip, then text. It never
     writes the decompressed CSV.
   - Requires every line to match `YYYY-MM-DD hh:mm:ss,<digits>`.
   - Writes the values as uint16 LE. A value above 65535 or any malformed
     line is fatal.
   - Writes the timestamp segments as uint32 LE.
   - Writes `index/<id>/samples.jsonl` with per-sample min, max, SHA-256,
     home, source member and first/last unix time.
   - Writes per-home statistics to `filtered/<id>/ingest_stats.json`:
     fraction above 255, zero fraction, distinct values, segments, duplicate,
     backward and gap steps, longest gap, and the count of readings in the
     known-issue hour.
3. `verify.sh` (`scripts/ideal_verify.py`, independent of the build code):
   - Re-inflates every member with its own reader and parses line by line
     with a separate parser under the same strict policy.
   - Re-encodes with `struct` and compares SHA-256 digests of all three
     series against the files and the index.
   - Checks index fields, manifest counts and sizes, the floors and the 1 GB
     cap.
   - Rejects constant samples.

`discover.sh` shows how `members.tsv` was produced, from one tail range and
1 KiB local-header ranges.

## Data notes

- **Order and duplicates.** Values are kept exactly in file order. Nothing is
  resampled, imputed, de-duplicated or reordered. The realized data has **no
  duplicate and no backward timestamp steps**: every step in all 18 files is
  +1 s or a forward gap.
- **Gaps.** Readings are nominally 1 s apart. 12,863,589 steps (3.9% of all
  steps) are gaps; segments average about 25 readings. By step size:
  - 2 s: 10,449,719
  - 3 s: 1,246,854
  - 4-9 s: 938,181
  - 10 s to 1 h: 226,452
  - over 1 h: 2,383

  Long gaps (sensor or base-station outages) reach 68 days (home 91). They are
  left as-is; the auxiliary segment series record them.
- **Known issue.** The publisher flags all data between 08:50 and 09:50 UTC on
  2018-04-17 as unreliable: a server error recorded too many points. The 53,772
  readings in that hour are kept as published.

```bash
bash staging/edinburgh_ideal_household_mains_apparent_power_1hz_u16/download.sh
bash staging/edinburgh_ideal_household_mains_apparent_power_1hz_u16/build.sh
bash staging/edinburgh_ideal_household_mains_apparent_power_1hz_u16/verify.sh
```
