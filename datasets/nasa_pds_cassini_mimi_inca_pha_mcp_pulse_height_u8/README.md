# Cassini MIMI INCA PHA: front/rear MCP encoded pulse heights (uint8)

Per-event pulse heights from the pulse-height-analysis (PHA) telemetry of the
Cassini MIMI Ion and Neutral Camera (INCA, JHU/APL). INCA is the
energetic-neutral-atom and ion time-of-flight camera that imaged Saturn's
magnetosphere. Every analysed event carries the encoded charge-pulse
amplitude of the front (Start) and the rear (Stop) microchannel plate.

- Source: NASA PDS PPI, PDS4 bundle `cassini-mimi-inca-raw`, collection
  `data-pha` (`https://pds-ppi.igpp.ucla.edu/data/cassini-mimi-inca-raw/data-pha/`).
  This is the PDS4 migration of `CO-E/J/S/SW-MIMI-2-INCA-UNCALIB-V1.1`
  (doi:10.17189/1519597). The PDS3 volume holds the same days and is not used.
- License: NASA Science Data license (CC0 for data from NASA-led missions),
  under NASA SMD open-data policy. No restrictive notice appears in the
  labels or in the bundle readme.

## Scope

- 60 whole daily products `IPHA0_<yyyyddd>_0004.CSV` (plus their PDS4 `.xml`
  labels), evenly spaced over the Saturn orbital tour 2004-183 .. 2017-252
  (3-5 days per year). Days are pinned in `days.tsv`, with size, MD5 (as in
  the label), `sci` record count and label sha256.
- Selection (`discover.sh`, `scripts/select_days.py`): take the tour products
  listed at >= 2.0 MB, pick 60 slots at index `round(i*(n-1)/59)`, and keep a
  slot only if the label reports >= 10,000 `sci` records (every rank-0
  product qualified). Cruise, Earth, Venus and Jupiter days are excluded.
- 62,600 .. 761,743 events per day, 15,406,362 events in total (about 2.12 GB
  of CSV). Output: 2 series x 60 samples x 15,406,362 bytes = 30,812,724
  bytes.

## Series (both primary, uint8, one value per PHA event, stored order)

| series | source field (PDS4 field_number) | observed |
|---|---|---|
| `inca_pha_front_start_mcp_pulse_height_u8` | `Pulse_Height_Front` (17) | 0..63, mode 1-2, H0 ~2.0-3.2 bits |
| `inca_pha_rear_stop_mcp_pulse_height_u8` | `Pulse_Height_Rear` (18) | 0..63, mode 3-5, H0 ~3.2-3.8 bits |

The front and rear plates are two different detectors in series, not
symmetric clones: their distributions differ clearly. An early Strict v2 run
on 3 MB prefixes of 9 tour days found no sibling clone, nearest front
neighbour at fdist 0.45 and nearest rear neighbour at fdist 0.27, verdict
STRONG.

Strict v2 on the full realized output (2026-12-23) gives verdict OK, with no
redundant series and no sibling clones:

- front: best_bf 2.96 (top op `zl.fse`). Nearest neighbour is
  `avg_speed_mph_u8` (fdist 0.208, d_bf 0.014, c_top3 0.34).
- rear: best_bf 2.19 (top op `zl.range_pack`). Nearest neighbour is the
  Qwen3.6 nvfp4 e4m3 block-scale u8 family (fdist 0.215, d_bf 0.002,
  c_top3 0.002). The two compress almost identically, but the feature
  distance is above the 0.15 clone threshold.
- The FUSE TTAG raw PHA u8 family is at fdist 0.236.

Other PHA fields (Time_of_Flight, Azimuth, Elevation, Mass_Range) are
different quantities and widths and are deliberately not included.

## Conversion

The CSV is laid out as a PDS4 Header object (row 1 holds 22 quoted column
names; rows 2-7 hold the `valid_min`, `valid_max`, `min`, `max`, `mean` and
`stdev` summary rows), followed by the `Table_Delimited` data rows. Every
data row has Purpose `"sci"`. For each `sci` row, columns 16 and 17 (0-based)
are parsed as decimal integers and written as one byte each, giving one
`.bin` per day per series. Nothing is scaled, offset or calibrated. The
header and summary rows are never emitted. Header names differ slightly from
the label (e.g. `Start_Ephemeris_s` vs `Start_Ephermeris_S`), so the parser
checks positions 16/17 and the exact names `Pulse_Height_Front` and
`Pulse_Height_Rear`.

## Validation

- `download.sh` checks the label sha256 and the CSV size and MD5. It then
  runs `scripts/inca_pha.py validate`, which checks the label layout
  (fields 17/18, valid range 0..255, Header length and table offset), the
  header names and summary rows, 22 fields per row, `sci`-only data rows,
  integer values in 0..255, the `sci` count against the label `records`,
  and the observed min/max against the file's own summary rows.
- `build.sh` repeats the same validation and also rejects constant samples.
- `verify.sh` (`scripts/verify.py`, which does not import the build parser)
  re-parses every CSV at byte level, compares the samples byte-exactly, and
  checks index fields, sha256, range, more than one distinct value per
  sample, series-level degeneracy (>= 16 distinct values, mode < 80%),
  floors and manifest totals.

## Caveats

- The onboard pulse-height encoding is not documented in the label (it says
  "encoded pulse height data"). Values are monotone instrument codes. Only 6
  of the 8 bits are used in practice (max 63), although the label range is
  0..255.
- Operating states are kept as recorded and mix within and across days:
  INCA alternates ENA and ion modes, `Sensor_Bitrate` takes values 2/3/4,
  and the coincidence fraction varies (about 0.05-2% on probed days).
  Per-day `Sensor_Bitrate` counts and coincidence fractions are written to
  `filtered/<id>/ingest_stats.json`. These states change the event rate and
  mix, not the code lattice. If homogeneity is questioned, the repair is to
  pin one mode or one bitrate.
- Download-to-kept ratio is about 69:1 (ASCII CSV, no leaner source exists).
  The absolute kept signal is 30.8 MB.
