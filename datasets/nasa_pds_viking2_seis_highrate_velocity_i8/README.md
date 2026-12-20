# Viking Lander 2 seismometer high-rate raw velocity waveform, X axis (int8)

The restored high-rate-mode record of the Viking Lander 2 three-axis
short-period seismometer (Utopia Planitia, Mars, sols 0 to 559, 1976-09-04 to
1978-03-16). In high-rate mode the instrument streamed **raw velocity
readings** at 20.2 samples/s per axis as small signed integers, packed 83
readings (4.11 s) per telemetry row. This recipe collects the X axis and
emits one int8 sample per contiguous high-rate acquisition session.

- Source: NASA PDS Geosciences Node, data set `VL2-M-SEIS-5-RDR-V1.0`, volume
  `VL_9020`, <https://pds-geosciences.wustl.edu/viking/vl2-m-seis-5-rdr-v1/vl_9020/>.
  Files: `data/vpds_high_xdat.csv` (10,339,072 B) + `.lbl`,
  `document/vpds_high_xyzdat_format.txt`, `vl_9020_240503.md5`.
- Citation (requested by the format document): R. D. Lorenz, Y. Nakamura,
  J. Murphy, *Viking Seismometer Data Restoration and Meteorological
  Application*, VL2-M-SEIS-5-RDR-V1.0, Planetary Data System, 2016.
- Rights: NASA SMD scientific information policy ("information produced from
  SMD-funded scientific research activities be made publicly available");
  the restoration was funded by NASA MDAP grant NNX12AJ47G and is archived
  anonymously in the PDS. No explicit CC/PD text accompanies the volume; this
  is the same basis as the accepted `nasa_pds_viking2_seis_event_envelope_u8`
  (same volume) and `nasa_pds_sharad_edr_raw_echo_i8`.

## Difference from `nasa_pds_viking2_seis_event_envelope_u8`

Same instrument and PDS volume, but a different product, operating mode and
quantity, with no overlapping bytes:

| | event envelope (accepted) | this recipe |
|---|---|---|
| files | `vpds_event_{x,y,z}amp.csv` | `vpds_high_xdat.csv` |
| mode | event mode (onboard compression) | high-rate mode |
| quantity | onboard digitally filtered **envelope** (amplitude detector output) | **raw velocity waveform** |
| sign | unsigned 7-bit codes 0..127 | signed readings, -128..127 |
| rate | 1 value per 1.01 s | 20.2 values per s |
| row | 51 values / 51.5 s | 83 values / 4.11 s |

The envelope is a rectified, smoothed, non-negative magnitude; the high-rate
stream is an oscillating zero-centred waveform (values cluster around 0..3
with symmetric negative excursions). They have different statistics and
different compression behaviour. The event-envelope recipe explicitly lists
the `vpds_high_*` files as "not collected, a different regime".

## Source format

`VPDS_HIGH_XDAT.CSV` is a PDS3 SPREADSHEET (CRLF lines, comma-delimited ASCII,
no header, label ROWS = FILE_RECORDS = 47361): `ARCHIVED_RECORD_NUMBER,
SEISMIC_SOL (decimal), sol, hour, minute, second` (lander local time, start of
the row, 1 s resolution), then 83 X-axis readings. Rows are in archive (tape)
order, record numbers increase by one, and archive order is **not**
time-sorted (the restoration appended tape blocks out of sol order). Local
time runs to hour 24 (a Mars sol is 88,775.24 s = 24 h 39 m 35 s).

The format document calls the readings "7 bit signed integers". In range
probes of 3.5 MB (about 1.3 M readings) about 0.5% fell outside -64..63;
in the realized output 6,393 of 3,775,670 readings (0.17%) do, spread over
the whole int8 range, 137 of them at the -128 and +127 rails.
They are kept as archived (only values outside int8 would be rejected).
Probe value distribution: 1, 0, 2, 3, -1, 4 most common, 256 distinct values.

Restoration artifacts seen in range probes (and handled):

- **all-zero rows** (about 0.3% of rows), often 1-3 in a row at the start of
  a nightly session (e.g. 23:17:4x) or inside very quiet periods. A row of 83
  exact zeros is implausible for a sensor whose quiet floor sits at 0/1
  with small excursions, so they are treated as telemetry dropouts:
  dropped, counted, and they end the current session (never bridged).
- **exact duplicate rows**: a row repeating an earlier row's time tag and
  all 83 readings (adjacent restoration duplicates, and re-read tape blocks
  such as records 47120-47121 repeating 47102-47103). They are dropped and
  counted; dropping them does not break a session.
- a few rows carry `second = 60` (rounded); they are accepted as valid time
  tags (0..60).
- around sol 405 the time tags of consecutive rows sometimes step by only 1-2
  s. Those steps fail the continuity rule and split sessions there.

## Sample definition

One sample = one **contiguous high-rate acquisition session**: a maximal run
of kept rows, in archive order, in which each row starts 3.0 to 6.2 s after
the previous one (one row lasts 83 / 20.2 = 4.11 s; the 1-second tags give
4 or 5 s steps; 6.2 s is 1.5 x the row duration). Row time is
`t = sol * 88775.24 + hour*3600 + minute*60 + second`, so a session running
through local midnight (24:39:3x -> next sol 00:00:0x, step about 4.2 s) stays
one session. Any larger gap (8-9 s when one row is missing, 17-23 s, hours),
a backward step, a dropout row or a malformed row starts a new session.
Sessions are never merged or padded. The readings of every row of the session
are concatenated in time order, one byte per reading, written as
`x_sol<SSSS>_<HHMMSS>_r<first archived record>.bin`.

Drop rules (identical in build and verify):

- sessions with fewer than 6 rows (under 498 readings, about 25 s) are
  dropped as short: 721 sessions holding 1,284 rows (2.7% of kept rows).
  These are isolated single rows and 2-5-row fragments cut out by clock-tag
  glitches or missing rows. 6 rows is the length of the scheduled nightly
  high-rate snapshot, the natural record on most sols after sol 59, so it is
  kept.
- sessions whose most common value has a share of 0.90 or more are dropped
  as near-constant: 18 sessions, 330 rows.
- more than 0.5% malformed or out-of-range rows is fatal.

`samples.jsonl` records, per sample, sol, start local time, decimal sol,
row count, span in seconds, first/last archived record, min, max, distinct
values, mode value and mode share. `filtered/<id>/build_summary.json` records
row, dropout, duplicate, malformed, short-session and near-constant counts.

## Realized scope (full build, 2026-12-20)

All 47,361 label rows parsed (0 malformed, 0 out of int8). 108 all-zero
dropout rows and 149 exact duplicate rows were dropped, leaving 47,104 rows in
1,818 sessions. 721 short sessions (1,284 rows) and 18 near-constant sessions
(330 rows) were not emitted. Emitted: **1,079 samples, 45,490 rows,
3,775,670 int8 readings (3,775,670 bytes)**, 498 to 7,470 readings per sample
(median 2,739, about 33 rows or 2.3 minutes), spans about 25 s to 6.5 min
(median 141 s), covering 412 distinct sols from sol 0 to sol 559.

Structure of the population:

- The source records high-rate data in contiguous blocks of at most 90 rows
  (about 6.2 min of readings, 7,470 values). Consecutive blocks are separated
  by row-start steps of 17-23 s (about 13-16 s with no data), which the
  3.0-6.2 s continuity rule treats as session breaks. This is why samples cap
  at 7,470 readings; 94 samples are full 90-row blocks.
- Sols 0-59 hold long multi-block acquisitions: 647 samples, 3,266,880 bytes
  (87% of the output).
- After sol 59 most sols carry one scheduled 6-row (about 25 s) snapshot per
  night: 362 samples are exactly 6 rows, 284 of them starting in local hour
  01. These contribute 355 of the 412 sols.

Of the emitted readings, 6,393 (0.17%) lie outside the documented 7-bit range
-64..63, 137 of them at the -128/+127 rails. Mode share per sample: median
0.21, max 0.886; 15 samples are above 0.75 (very quiet periods, mostly the
0/1 floor). The whole population is collected; it is small because the
high-rate mode was used sparingly.

## Not collected

- `vpds_high_ydat.csv`, `vpds_high_zdat.csv`: Y and Z axes of the same
  instrument, mode and unit. They are symmetric siblings of X (one
  representative axis per regime).
- `vpds_event_*`: event mode, already collected (envelope) or a cumulative
  counter (zero-crossing FREQ files).
- `high_wind_summary.tab` / `event_wind_summary.tab`: meteorology tables.

## Scripts

- `download.sh`: fetches 4 files (10,348,884 bytes) with resumable curl,
  checks pinned sizes and MD5s, cross-checks the MD5s against
  `vl_9020_240503.md5`, then runs `scripts/viking_high.py validate` (label,
  format document, every row).
- `build.sh` -> `scripts/viking_high.py build`.
- `verify.sh` -> `scripts/verify.py`: an independent csv-module, two-pass
  parse that re-applies the same policy, byte-compares every sample and
  checks the SHA-256, the index fields, the sample set, the floor and the
  manifest totals.

## Caveats

- Daytime records are dominated by wind-driven lander vibration, not
  marsquakes: this is planetary seismometer waveform telemetry, not an
  event catalogue.
- Every 83-reading row carries a recurring transient near readings 18-30
  (e.g. `...,0,2,5,9,12,11,7,1,-3,-5,-4,...`), synchronous with the telemetry
  row, which is likely a lander/electronics artifact. It is part of the
  archived signal and is kept.
- One missing row produces a step of at least about 8 s, so it cannot hide
  inside the 6.2 s continuity bound. Clock-tag glitches that make steps fall
  outside 3.0-6.2 s split sessions conservatively (sol 405 above).
- Sessions are short in absolute terms (25 s to 6.5 min), so the median
  sample is 2,739 readings and a third of the samples are 498-reading
  nightly snapshots. This is the natural acquisition length (onboard 90-row
  blocks, 6-row nightly snapshots), not a choice of the recipe.
- The byte mass is skewed toward sols 0-59 (87%), while the later sols
  contribute many small samples.
