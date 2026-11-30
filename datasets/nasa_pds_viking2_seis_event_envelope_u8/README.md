# Viking Lander 2 seismometer event-mode envelope codes (uint8)

The restored event-mode record of the Viking Lander 2 three-axis short-period
seismometer (Utopia Planitia, Mars, sols 0 to about 560, 1976-09-04 to
1978-03-17). In event mode the instrument compressed its signal onboard: every
1.01 s it produced, per axis, a digitally filtered envelope value as a 7-bit
unsigned code, plus a zero-crossing counter. Frames of 51 readings (51.5 s)
were telemetered back to back. This recipe collects the envelope codes only.

- Source: NASA PDS Geosciences Node, data set `VL2-M-SEIS-5-RDR-V1.0`, volume
  `VL_9020`, <https://pds-geosciences.wustl.edu/viking/vl2-m-seis-5-rdr-v1/vl_9020/>.
  Files: `data/vpds_event_{x,y,z}amp.csv` (+ `.lbl`),
  `document/vpds_event_xyzamp_format.txt`, `vl_9020_240503.md5`.
- Citation (requested by the format document): R. D. Lorenz, Y. Nakamura,
  J. Murphy, *Viking Seismometer Data Restoration and Meteorological
  Application*, VL2-M-SEIS-5-RDR-V1.0, Planetary Data System, 2016.
- Rights: NASA SMD scientific information policy ("information produced from
  SMD-funded scientific research activities be made publicly available");
  the restoration was funded by NASA MDAP grant NNX12AJ47G and is archived
  anonymously in the PDS. No explicit CC/PD text accompanies the volume; this
  is the same basis as the accepted `nasa_pds_sharad_edr_raw_echo_i8` and
  `nasa_pds_mola_megdr_i16`.

## Source format

Each CSV is a PDS3 SPREADSHEET (CRLF lines, comma-delimited ASCII, label
ROWS = 256087): `ARCHIVED_RECORD_NUMBER, SEISMIC_SOL (decimal), sol, hour,
minute, second`, then 51 envelope readings (0..127). Rows are in archive
(tape) order; the record number increases by one per row. The CSVs were
generated in 2016 from the raw VUSA tapes held at JAXA.

Restoration artifacts seen in range probes (and handled):

- exact duplicate frames: a row repeating an earlier row's decimal-sol time
  tag and all 51 readings, typically the two frames straddling local
  midnight, and one re-read block of about 13 frames around sol 230. They are
  dropped (`duplicate_frames` in the build summary).
- a few frames carry a sol tag that disagrees with their neighbours in
  archive order (e.g. one sol-25 frame between sol-10 frames, a short
  sol-230/231/235/208 block inside sol 220). They are kept with the sol
  their own tag gives; such strays usually end up in small groups that the
  20-frame minimum drops.
- truncated rows (fewer than 51 readings) are dropped and counted.
- time tags occasionally step backwards. Samples keep archive order and are
  never re-sorted by time tag.

## Sample definition

One sample = one axis x one sol (`DATA_ACQUISITION_SOL`): the 51 readings of
every kept frame of that sol, concatenated in archive order, one byte per
reading, written as `<axis>_sol<NNNN>.bin`. Axes are never mixed in a sample
and single 51-value frames are never samples. Frames are consecutive pieces of
a continuous monitoring stream, and the sol is the instrument's day volume.
Gap-free runs would be too short to use: the event-mode schedule leaves
dozens of gaps over 60 s in most sols, so runs are often only a few frames
long. The time gaps between frames are not encoded.

Drop rules (identical in build and verify):

- sol groups with fewer than 20 frames (under 1,020 values) are dropped as
  fragments.
- sol groups whose most common code exceeds 90% of values are dropped as
  near-constant (quiet nights sit on codes 0-2).
- more than 0.5% malformed or out-of-range rows in a file is fatal.

`samples.jsonl` records, per sample, axis, sol, frame count, first and last
archived record, min, max, distinct codes, mode value and mode share.
`filtered/<id>/build_summary.json` records per-axis row, duplicate,
malformed, fragment and near-constant counts, and the mode-share
distribution.

## Not collected

- `vpds_event_{x,y,z}freq.csv`: the readings are a 5-bit cumulative
  zero-crossing counter that wraps mod 32 (the first X row reads
  16,16,17,17,...,22, the third ...,30,31,31,0,0,1,...). This is a dense
  cumulative proxy, not counts per interval, and differencing it locally
  would be a derived remap. It is left out (not even as an auxiliary series).
- `vpds_high_*dat.csv`: high-rate mode, signed 20.2 Hz waveforms, a different
  regime.
- `event_wind_summary.tab` / `high_wind_summary.tab`: meteorology tables.

## Scripts

- `download.sh`: fetches 8 files (104,350,805 CSV bytes + about 17 KB of
  labels, documents and the MD5 list) with resumable curl, checks pinned
  sizes and MD5s, cross-checks the MD5s against `vl_9020_240503.md5`, then runs
  `scripts/viking.py validate` (labels, format document, every row).
- `build.sh` -> `scripts/viking.py build`.
- `verify.sh` -> `scripts/verify.py`: an independent csv-module parse that
  re-applies the same policy, byte-compares every sample and checks the
  SHA-256, the index fields, the sample set, the floor and the manifest
  totals.

## Realized output

Build of 2026-11-30: 1,530 samples (510 sols per axis), 38,439,975 uint8
values = 38,439,975 bytes. Each axis CSV has 256,087 rows. None were
malformed or out of range. Per axis, 4,812 (x) or 4,814 (y, z) exact
duplicate frames were dropped, along with 8 fragment sol groups (32 frames)
of fewer than 20 frames. No sol group crossed the 0.90 mode-share threshold
(the highest is 0.890). Samples hold 1,020 to 87,006 values (median about
18,000) and 4 to 128 distinct codes (median 18). Mode share per sample is
0.26 at p10, 0.49 at p50 and 0.76 at p90, and 183 samples are above 0.75.
Across all samples, codes 1 and 2 make up 69% of values and every code
from 0 to 127 occurs.

## Caveats

- Daytime records are dominated by wind-driven lander vibration rather than
  marsquakes, so this is planetary seismometer envelope telemetry, not a
  catalogue of seismic events.
- The scout's zlsim probe placed the nearest library families (radar polar
  u8, ASOS wind gust, ionosonde fmin) at 0.07, above the 0.05 redundancy
  distance but below STRONG.
