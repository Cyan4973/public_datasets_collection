# IMAP CoDICE-Lo L1A direct events: per-ion ESA energy-step index (uint8)

Native 7-bit electrostatic-analyzer (ESA) energy-per-charge step indices of
individual solar-wind and suprathermal ions recorded by CoDICE-Lo. CoDICE-Lo is
the low-energy head (ESA + time-of-flight + avalanche photodiodes) of the
Compact Dual Ion Composition Experiment on NASA's IMAP (Sun-Earth L1, launched
2025-09-24). The values come from the Level-1A direct-event product
`imap_codice_l1a_lo-direct-events` of the IMAP Science Data Center (SDC). Each
sample holds all valid events of one UTC day.

| | |
|---|---|
| Series | `energy_step_u8` (primary, `native_numeric`, uint8) |
| Natural record | one daily L1A lo-direct-events CDF |
| Pinned days | 181 (every released day, 2026-02-01..2026-07-31, highest version per day) |
| Realized samples | 173 (8 partial days dropped: 20260208, 0403, 0407, 0430, 0522, 0620, 0710, 0713 -- each had 215-339 records, below the 342 floor) |
| Events per kept day | 236,517-4,002,200 (median 1,976,712); 86-104 distinct values per day, values 0..103, max mode share 0.139 |
| Download | 1,231,674,326 bytes (181 files) plus two license pages |
| Realized primary output | 352,063,788 bytes = 352,063,788 uint8 values (0.29 byte per downloaded byte) |

## Source and access

- Query: `https://api.imap-mission.com/query?instrument=codice&data_level=l1a&descriptor=lo-direct-events`.
  On 2026-12-22 it listed 270 released files (`v001.0002`..`v001.0012`)
  covering 181 days with no missing day.
- Download: `https://api.imap-mission.com/download/<file_path>` returns a 302 to
  a presigned public S3 URL that expires after 24 h. A HEAD on the presigned
  URL is refused, so only GET and range GET are used. `download.sh` always
  requests the API path with `curl -L`, so resumed runs get a fresh URL. The S3
  object has a single-part MD5 ETag, and `sources.tsv` pins it with the size.
- `discover.sh` + `scripts/discover.py` regenerate `sources.tsv`. They keep
  released `.cdf` files and take the highest (major, minor) version per day,
  keeping all days; sizes and ETags come from one-byte range GETs.
  `download.sh` does not run discovery; it checks the SHA-256 of `sources.tsv`
  (`db8d31a3...`). The three probe files fetched while authoring matched their
  pinned ETags.

## License

CC0-1.0, under the NASA Science Data license
(<https://science.data.nasa.gov/about/license>, re-checked 2026-12-22):
"Unless the data file is marked with a restrictive notice or license, data that
is provided from a NASA-led mission including observations, engineering,
calibration, and auxiliary data are licensed as Creative Commons Zero. There are
no restrictions on the usage of these data."

- IMAP is a NASA Solar Terrestrial Probes mission (in-file
  `Project = STP>Solar Terrestrial Probes`).
- The SPASE record of an IMAP MAG product lists `CC0-1.0` (supporting evidence;
  no SPASE record for CoDICE exists yet).
- The in-file `Rules_of_use` ("All IMAP data products are publicly released and
  citable for use in publications...") is not a restrictive notice.
  `codice_lo.py` pins its exact text, so a change fails validation.
- `Acknowledgement` asks users to credit the IMAP PI and the data sources; the
  manifest citation records this. No product DOI exists yet.
- This is the same license basis as the accepted
  `imap_codice_hi_direct_event_ssd_energy_u16`.

## Decode

CDF v3, little-endian IBMPC encoding, row-major, per-variable GZIP compression
(one CVVR per record on the probe days). `scripts/cdf3.py` is the CDF reader of
the accepted CoDICE-Hi recipe, unchanged in logic.

Variables used (per record = one ~240 s acquisition, ~360 per day):

| variable | type / dims | role |
|---|---|---|
| `energy_step` | CDF_UINT1 [priority=8, event_num=10000] | emitted |
| `num_events` | CDF_UINT2 [8] | number of valid slots per priority bucket |
| `data_quality` | CDF_UINT2 [8] | packet `suspect` flag per bucket |
| `epoch` | CDF_TIME_TT2000 | full-day policy |

Output order is native: for each record (epoch order), priority bucket 0..7,
and slot 0..num_events-1, the recipe emits `energy_step[r, p, slot]` as one
byte to `samples/<id>/energy_step_u8/<YYYYMMDD>.u8`.

### Priority buckets are kept interleaved (native order)

The 8 buckets are onboard event classes (imap_processing
`LO_SW_PRIORITY_VARIABLE_NAMES` / `LO_NSW_PRIORITY_VARIABLE_NAMES`): solar-wind
p0 triple coincidences, p1 H+, p2 He++, p3 heavies, p4 double coincidences;
non-solar-wind p5 heavies, p6 H+/He++; bucket 7 was empty on every probe day.
All carry the same quantity (the ESA step at which an ion was detected) with
different energy populations. The recipe keeps them in their stored order inside
each record: it neither splits them into per-class series (sibling streams of one
variable) nor sorts them. Within a bucket the events are in onboard order, which
follows the ESA sweep, so the stream is made of staircase runs. On the probe days
72-77% of consecutive values are equal and 85-91% differ by at most 1.

### Fill and special values (measured on 3 probe days)

- **255**: unused slots (imap_processing `COD_LO_PHA` fillval = uint8 max; the
  `FILLVAL` attribute reads 0, a template value). In all ~8,600 buckets checked
  the valid events were exactly the `num_events` prefix and every later slot was
  255. build and verify treat any violation as fatal.
- **Range**: kept values were 0..92 (02-15) and 0..103 (04-09, 07-15), with 93-104
  distinct values per day. A kept value above 127 (the 7-bit field) is fatal.
- **0**: an ordinary low step. Counts fall smoothly toward 0 (steps 0-9 occur a
  few hundred to ~1,300 times each per day) and the zeros come from several
  event types and gains. Kept and counted (`zero_count`).
- No bucket had `data_quality != 0` on the probe days. Such buckets would be
  dropped whole and counted.

### Full-day policy (identical in build and verify)

A day yields a sample only if all of these hold:

- the epochs strictly increase and stay within the UTC day ± 600 s
  (TT2000, TAI-UTC = 37 s);
- there are at least 342 records;
- the first record starts by 00:30 UTC and the last is at or after 23:30 UTC;
- no gap between records is longer than 900 s;
- at least 1,000 events remain.

Otherwise the day is dropped and the reason is recorded in
`filtered/<id>/ingest_stats.json`. Structural surprises are fatal: a layout
change, a changed `Logical_file_id`, `Rules_of_use` or `Data_version`, a value
above 127, or a break in the fill structure. Several pinned files are small
(1.66-2.9 MB for 20260523, 0601, 0713, 0719, 0720, 0729). Only 0713 of those was
partial; the others are full days with low event rates. The realized build dropped
8 days, all for `partial_day_records` (215-339 records): 20260208, 0403, 0407,
0430, 0522, 0620, 0710 and 0713. No bucket had a nonzero `data_quality`, so
`suspect_buckets_dropped` is 0 on every day. Bucket 7 was empty on every day. Over
the whole build, buckets 0..6 hold 0.8 / 12.0 / 23.1 / 2.0 / 12.7 / 13.1 / 36.3 %
of the events.

## Verification

`verify.sh` runs `scripts/verify_samples.py`, which has its own CDF walker, uses
the `gzip` module, and shares no code with the build. It re-derives every day
byte for byte, checks the drop reasons against the build's, checks every index
field (min/max/zero/mode/distinct from the stored uint8), rejects degenerate
samples (fewer than 20 distinct values, one value above 50%, or fewer than 1,000
values), and checks the floors and manifest totals.

`scripts/selftest.py` runs first in all three scripts. It builds synthetic
little-endian CDFs with the real [8, 10000] shape, with records spanning 4 GZIP
CVVRs under a nested VXR and a VXRnext chain, and checks byte-exact output on
both paths and 12 rejection cases. On the three real probe days both paths gave
identical bytes.

## Novelty and nearest families

- No CoDICE-Lo quantity has been collected at any width. The accepted IMAP
  recipes are CoDICE-Hi `ssd_energy` (u16 SSD pulse heights, a different sensor
  head and file), GLOWS (u8 histogram counts, u32 DE ticks) and IDEX (u16
  waveforms).
- This is an ESA energy-step index per ion, not a pulse-height draw: it is a
  sweep coordinate that forms runs and tracks solar-wind speed from day to day.
- Strict v2 probe on 3 full probe days (02-15, 04-09, 07-15), run while
  authoring: verdict **OK**, best_bf 6.06 (top op `zl.delta_int`), gap +2.1%,
  mode_share 0.09, no fill or interleave warning. Nearest families by fdist:
  worldbank DMSP OLS VIS DN u8 0.166, tr_ood DMSP 0.229 (d_bf 0.07), Akebono PWS
  ionogram i8 0.264, AMPds2 power factor u8 0.265. None is a clone.
- The optional `spin_sector` series was probed too (OK, best_bf 9.40, not a
  sibling clone) but is **not** emitted: it is a 0..23 spin-phase address that
  increments with time within a bucket, which is weaker material.

## Caveats

- The data are young; newer file versions may appear. The recipe pins the
  versions listed on 2026-12-22, which stay downloadable.
- The SDC query API gives no sizes or checksums; they come from the S3 object
  headers (Content-Range, ETag) captured at discovery.
- The kept-to-download ratio is about 1:3.3: the CDFs carry 10 other
  direct-event fields.
- The bucket semantics come from imap_processing constants, not from the L1A
  CDF metadata (which labels the buckets only "0".."7").
