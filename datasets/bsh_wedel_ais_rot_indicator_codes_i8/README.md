# BSH Wedel (Elbe) AIS receiver logs 2025: rate-of-turn codes, int8

This recipe collects the **AIS rate-of-turn field ROT_AIS** (ITU-R M.1371,
signed byte) of every Class-A position report (message types 1, 2 and 3)
received by the AIS receiver of the BSH ship-emission measurement station at
Wedel on the Elbe, downstream of Hamburg. There is one int8 sample per
published 2025 day log: all 351 days the publisher lists.

Source: **Bundesamt für Seeschifffahrt und Hydrographie (BSH)**, under the
Datenlizenz Deutschland – Namensnennung – Version 2.0 (dl-de/by-2-0).

## Source and license

- Series feed (INSPIRE Atom):
  `https://gdi.bsh.de/de/feed/AIS-data-for-ship-emission-measurement-on-the-mesurementsite-Wedel-2025-series.xml`.
  It lists 351 day-log hrefs
  `https://gdi.bsh.de/de/data/AIS-data-for-ship-emission-measurement-on-the-mesurementsite-Wedel-2025-MM_DD.log`.
  The 12 monthly feeds `...-Wedel-2025-MM.xml` list the same set.
- Each href redirects (302) to a static file
  `data/OpenData/ShipEmissions/ship_emissions_Wedel_AIS_shipdata/ship_emissions_Wedel_AIS_shipdata_YYYYMMDD.log`,
  which supports byte ranges.
- 14 days were never published, and their URLs return 404: 01-25/26, 03-15/16,
  04-20/21/22, 05-05/06, 06-29/30 and 08-03/04/05. The day list therefore
  comes from the feed, never from a calendar.
- Every day log is pinned by size, Last-Modified and static path in
  `scripts/pinned_files.tsv`, 2,283,492,653 bytes in total. The pins come from
  HEAD requests on 2026-12-20 and can be reproduced with `scripts/discover.sh`.
  BSH re-issued 345 of the files on 2026-01-22. The feeds give no checksums,
  so `download.sh` records the sha256 of every file in
  `downloads/<id>/download_inventory.tsv`.
- License: the `<rights>` element of every feed states *"Lizenz: Dieser
  Datensatz kann gemäß der "Datenlizenz Deutschland – Namensnennung – Version
  2.0" (www.govdata.de/dl-de/by-2-0) genutzt werden."* It also gives the
  attribution text *"Quelle: Bundesamt für Seeschifffahrt und Hydrographie"*.
  `validate_download.py` re-checks this on every run.

## Log format

Plain text, one decoded AIS message per line, `;`-separated, ending in
`serial#1(<A|B>)[<message type>]`. A type 1/2/3 line has 11 fields:

```
353025000;under way ;251°';12.6kt;53.564053N;9.720320E;277.8°;280°;03s; 250901 000005;serial#1(B)[1]
MMSI     ;nav status;ROT  ;SOG   ;lat       ;lon      ;COG   ;HDG ;UTC s; YYMMDD HHMMSS;channel/type
```

The files come in two variants, and both are accepted:

- CRLF line ends with the Latin-1 degree byte 0xB0 (`251\xb0'`), for example
  03-20, 06-10 and 09-01
- LF line ends with no degree byte (`251'`), for example 01-05 and 12-28

The ROT field means the same in both. The build counts each variant per day
(`line_ending`, `rot_field_forms`).

## Extraction (`scripts/bsh_rot.py`)

1. Read the bytes, split on LF and strip one trailing CR.
2. Keep only lines that end exactly in `[1]`, `[2]` or `[3]`. Every other
   line is counted by its tag and skipped:
   - `[5]` and `[24]` static lines have a different layout, e.g. `(0000000)`
   - `[18]` and `[19]` are Class B position reports, which print a constant
     `000` ROT placeholder
   - also `[8]`, `[9]`, `[11]`, `[13]` and `[15]`
3. A kept line must have exactly 11 fields, with these forms:
   - field 3 fullmatches `(\d{3})\xb0?'` with a value from 0 to 255
   - field 11 fullmatches `serial#1\((A|B)\)\[(1|2|3)\]`
   - field 10 fullmatches ` YYMMDD HHMMSS`

   Anything else is fatal. If more than 1% of a day's reports are dated
   another day, that is fatal too (no such report was seen in the probes).
4. Write the byte `v`. Read as two's complement, this byte is the spec's
   signed ROT_AIS (`v - 256` for `v > 127`). So 128 becomes -128 ("not
   available"), 129 becomes -127, and 251 becomes -5.
5. Keep file order, with channel A and B receptions interleaved as logged. They
   are **not deduplicated**: each is a separate reception of a separate
   transmission, not a copy of one message.

Output: `samples/<id>/rot_ais_i8/wedel_YYYY-MM-DD.bin` (raw int8), the index
`index/<id>/samples.jsonl`, and per-day counters in
`filtered/<id>/ingest_stats.json`.

## Value semantics and statistics

| code | meaning |
|---|---|
| 0 | not turning |
| ±1..±126 | ROT = (code/4.733)² deg/min, sign = direction (+ = starboard) |
| ±127 | turning > 5°/30 s, no turn indicator fitted |
| -128 | not available (native default) |

Probes of 5 days (01-05, 03-20, 06-10, 09-01, 12-28) gave:

- 42,184-68,257 reports per day
- 0 for 46-69% of values (the per-day mode share, under the 80% fill
  threshold), -128 for 9-37%, and ±127 for 4-7%
- 55-119 distinct codes per day, in a sparse, roughly symmetric
  sqrt-companded tail
- lag-1 autocorrelation from -0.14 to 0.02, because vessels are interleaved

Graded transponders (with a turn indicator) and ternary ones (0/±127 only)
share the field. That is inherent to AIS, not a mix of regimes. Because there
is a single station, Kiel harbour ferries are not mixed with Elbe traffic.

The smallest day, 2025-06-16 (193 KB), is a partial log, kept as published.
`verify.sh` warns on any day where one value reaches 80%, and fails if the
whole family does.

## Realized output (build of 2026-12-20)

- 351 samples, 18,063,196 int8 values = 18,063,196 bytes, from 2,283,492,653
  bytes of pinned logs
- reports per day: median 51,572, max 68k; smallest 2025-06-16 (1,388, a
  partial log), 2025-04-19 (1,778), 2025-07-14 (7,058); all others are at
  least 9,224
- whole year: 0 = 55.8% (family mode), -128 = 25.4%, 203 distinct codes
- per day: mode share 0.41-0.785 (no day reaches 0.80), -128 share
  0.03-0.54, ±127 share 0.01-0.17, 19-144 distinct codes (19 only on the
  partial 06-16 day), lag-1 autocorrelation -0.24 to 0.16
- line endings: 337 CRLF+0xB0 days, 14 LF-only days; no malformed
  position-report lines were found (any would have been fatal)
- `verify.sh` re-derived all 351 samples byte-identically

## Breadth check

Strict v2 (`tools/autocollect/strict_v2.py gate`) on the full build gave
**STRONG**:

- nearest families: `movebank_lotek_collar_activity_xy_u8` at fdist 0.60,
  then `freedoom flat_pixels_u8` at fdist 0.61 (d_bf 0.28, c_top3 0.54)
- no clones, no sibling clones, no fill warning
- best_bf 3.60 (top op `zl.sparse_num`), production gap -1.95%
- an advisory interleave lag of 7, ratio 0.07. This is weak and is
  attributed to the interleaving of many vessels' periodic reports, not to
  an interleaved tuple

The 5-day probe before download had also given STRONG (fdist 0.61, best_bf
3.69, gap -1.3%).

## Scope and caveats

- Only ROT is emitted: no MMSI, SOG, COG or heading side series.
- 0.79% of the downloaded bytes are kept (18.06 MB from 2.28 GB of text). No leaner source exists, because BSH publishes only these full
  logs.
- AIS messages are one-value records. The natural record used here is the
  publisher's station-day receiver log file, as in the accepted file-level
  event-stream recipes `rijdendetreinen_nl_train_departure_delay_minutes_u8`
  and `bts_ontime_airport_month_taxi_out_minutes_u8`.
- The only other AIS recipe, `noaa_marinecadastre_ais_2024_01_01_f32`, holds
  32-bit kinematic floats and has no ROT field.

## Scripts

- `download.sh`: downloads the feeds, then the 351 logs (resumable,
  size-pinned), then runs `scripts/validate_download.py`
- `build.sh`: runs `scripts/bsh_rot.py build`, using local files only
- `verify.sh`: runs `scripts/verify_rot.py`, an independent re-derivation
- `scripts/discover.sh`: regenerates the pin table (metadata only)
