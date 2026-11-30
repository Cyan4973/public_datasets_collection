# LRO Diviner EDR raw thermopile detector counts (uint16)

Raw, uncalibrated 16-bit ADC counts of the 189 thermopile detectors of the
Diviner Lunar Radiometer Experiment (DLRE) on NASA's Lunar Reconnaissance
Orbiter. There are 9 channels, 21 detectors each: solar channels A1 and A2,
thermal-IR channels A3-A6 and B1-B3. One sounding is recorded every 0.128 s.
The data come from the PDS collection `LRO-L-DLRE-2-EDR-V1.0` (NASA PDS
Geosciences Node).

## Source

- Collection: <https://pds-geosciences.wustl.edu/lro/lro-l-dlre-2-edr-v1/lrodlr_0001/>
  (data_raw1, 2009-2016), one fixed-width ASCII table per UTC hour:
  `data/YYYY/YYYYMM/YYYYMMDD/YYYYMMDDHH_edr.tab` with a PDS3 `.lbl` (and a
  PDS4 `.xml`, not used).
- Structure file: `label/dlre_edr.fmt`, 283 columns in a 2656-byte CRLF
  record. Columns 1-94 hold time and housekeeping. Columns 95-283 are the
  detector counts `A1_01..A1_21, A2_01, ..., B3_21` (ASCII_INTEGER, 5 bytes,
  START_BYTE 1334 + 7k).
- Each table has a 4-record text header: three `#` comment lines plus the
  column-heading line `Q, DATE, UTC, SCLK, ...`. Then come ROWS records of
  about 28,1xx soundings. Q is the quality indicator: `0` means good data and
  `>=2` means bad data.
- License: NASA SMD open scientific information policy (public NASA PDS
  archive). See `manifest.toml`.

## Selection (pinned in `sources.tsv`)

24 hourly tables from 2012, two per month. For month m, the files are day 05
at hour 2m-2 and day 20 at hour (2m+11) mod 24. The hour of day therefore
walks through all 24 hours, which spreads the samples over orbit phases and
lunar local times. All 24 are present in the collection (2012 alone has 8,719
hourly tables). `discover.sh` (author-time, metadata only) resolves each
product's directory listing size, row count from the label, and MD5 from the
collection list `lrodlr_0001_260915.md5`. The download is 1,792,991,232
bytes of tables plus 24 labels and the format file (~1.79 GB total).

## Output

- `samples/<id>/detector_counts_u16/<YYYYMMDDHH>.u16`: primary. All Q == 0
  soundings of the hourly table in table order x 189 detectors in format-file
  order, row-major `[soundings, 189]`, little-endian uint16. One sample per
  hourly table, which is the natural record. Hours are not tiled.
- `samples/<id>/sclk_f64/<YYYYMMDDHH>.f64`: auxiliary. SCLK (decimal
  spacecraft clock at the sounding midpoint) per kept sounding, as float64.
- `index/<id>/samples.jsonl`: one row per sample, with per-sample min/max,
  per-channel min/max/distinct-level counts, table rows and dropped bad-Q
  rows.

Expected scope: about 24 samples x ~28.1k soundings x 189 = ~127.6 M values,
about 255 MB primary.

### Layout choice

The layout is row-major (sounding-major), the order in which the instrument
emits a sounding frame of 189 detector words and the order of the archived
table. A column-major per-channel layout would be a local re-arrangement, so
the native interleave is kept. Each channel has its own DC offset (A2 ~22k,
B1 ~28k...), and detectors within a channel share it. Consecutive soundings
are strongly correlated.

### View modes and MODE column

Surface, space and blackbody/solar-target calibration views are interleaved in
the native observing sequence, and they are all kept. The `MODE` column the
screener suggested is not a per-sounding view flag. It is a packet-level
housekeeping hex string (`"0x00 "`) filled only about once per 16 soundings
(`"-9999"` otherwise), like the azimuth/elevation commands. Storing it would
add an almost-constant sentinel stream, so it is not emitted. SCLK is emitted
instead, so rows can be aligned with Diviner geometry/RDR products.

## Conversion and missing values

- The build (`scripts/diviner_edr.py`) locates Q, SCLK and the 189 detector
  columns **by name** in `dlre_edr.fmt`, using their START_BYTE/BYTES. It
  checks order, width, the column-heading line names, the label
  (RECORD_BYTES, FILE_RECORDS = header + ROWS, COLUMNS, DATA_SET_ID,
  ^STRUCTURE) and that file size = FILE_RECORDS x 2656.
- It keeps rows with Q == `0`. Rows with Q in 2..9 are dropped and counted
  (`dropped_bad_q_rows`). Any other Q is fatal.
- In kept rows, every detector field must be a plain non-negative integer
  <= 65535. A `-9999`, a blank or an out-of-range value is fatal (no
  silent filtering).
- `download.sh` applies the same full parse (`check-tab`) plus the size and
  MD5 pins to every table before accepting it.

## Verification

`scripts/verify_samples.py` does not import the build module. It re-derives
every sample by another route (CRLF line split, comma split, column lookup by
the table's own heading line), applies the same Q/missing-value policy and
compares bytes. It also checks the index fields and the manifest
`sample_count`/`total_size_bytes`, and rejects degenerate output: a
most-common value above 20% of a sample, or fewer than 16 distinct levels in
any channel of a sample. It prints per-channel distinct-level counts.

The parser self-test (`diviner_edr.py self-test`) builds a synthetic
fmt/label/table triple with the real geometry and checks exact decoding,
dropped bad-Q rows, and rejection of `-9999` and of values > 65535.

## Run

```bash
bash staging/nasa_pds_lro_diviner_edr_detector_counts_u16/download.sh   # ~1.79 GB
bash staging/nasa_pds_lro_diviner_edr_detector_counts_u16/build.sh
bash staging/nasa_pds_lro_diviner_edr_detector_counts_u16/verify.sh
```

## Probe notes (author phase)

On a 200-record prefix of `2012010100_edr.tab`, all 196 rows were Q == 0.
Detector values ranged 21627..29771. Distinct levels per channel in those
196 rows: A1 2315, A2 839, A3 874, A4 500, A5 508, A6 1856, B1 1372, B2 482,
B3 149. The label-level channel ranges for that hour reach up to 33246 (A1).

## Caveats

- The values are a high-offset, low-variance ADC signal. That shape is
  similar to other u16 ADC families, so the zlsim breadth gate decides
  novelty.
- The download/primary ratio is ~7x because of the ASCII overhead. No
  binary EDR exists in PDS, and the kept signal (~255 MB) is large in
  absolute terms.
