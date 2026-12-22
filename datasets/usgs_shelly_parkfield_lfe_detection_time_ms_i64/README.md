# USGS Parkfield low-frequency earthquake detection times (ms, int64)

Detection time of every low-frequency earthquake (LFE) in the USGS updated
Parkfield LFE catalog (Shelly 2024, doi:10.5066/P13CPJFU, ScienceBase item
`67069991d34ef5df0d802308`), April 2001 to April 2024. Each LFE was found by
cross-correlating continuous seismic data (Parkfield HRSN borehole and NCSN
stations) with the waveform template of one LFE *family*, a small fixed patch
of the deep San Andreas Fault (16-30 km depth). The recipe writes one sample
per family: the family's detection times as little-endian int64 milliseconds
since 1970-01-01 UTC, in published file order.

## Source and license

- Item: https://www.sciencebase.gov/catalog/item/67069991d34ef5df0d802308
- `LFEcat_Apr2001-Apr2024.csv`: 129,028,547 bytes, MD5
  `ab7c20aa07c8cb4b51c1d3991688de0c`. The server ignores Range requests, so
  the whole file is fetched.
- `SanAndreas_LFEcatalog.xml`: FGDC metadata, 16,051 bytes, MD5
  `5507cb79fcf5e0824ce5a265e751ec5e`.
- License: **CC0 1.0**. The item's `rights` field reads "This work is marked
  with Creative Commons Zero v1.0 Universal" and `download.sh` asserts it. The
  FGDC access and use constraints are both "None". Under the USGS
  copyright policy, USGS-produced data are U.S. public domain. Please cite
  Shelly (2024) and Shelly (2017, JGR 122, 3739-3753).

## Conversion

The CSV header is
`year,month,day,s_of_day,hr,min,sec,ccsum,meancc,med_cc,seqday,ID,latitude,longitude,depth,n_chan`.

- `s_of_day` (seconds of day, 2 decimals) is parsed from its string with
  integer arithmetic only, never with `float()`. The integer part times 100
  plus the fraction right-padded to 2 digits gives centiseconds.
- `ms = calendar.timegm((year, month, day, 0, 0, 0)) * 1000 + centis * 10`.
- The following are fatal: an off-lattice value (`centis % 5 != 0`, so every
  value must be a multiple of 50 ms), any disagreement with the
  redundant `hr`/`min`/`sec` columns, a time outside 2001-04-01..2024-04-30,
  an invalid date, or a malformed row.
- Each row goes to the sample of its own `ID` (for example `58459s`,
  `10824ss`), keeping file order. Nothing is sorted, deduplicated or delta-coded. The index
  and `filtered/<id>/build_stats.json` record within-family order
  inversions and equal neighbours.
- Families with fewer than 1,000 detections are skipped and listed. In the
  realized build none were (the smallest family has 5,333). Families are
  never merged.

Only the detection time is primary. Correlation scores (`ccsum`, `meancc`,
`med_cc`) are low-precision decimals. `seqday` is a calendar helper and
`n_chan` is a small count. `latitude`/`longitude`/`depth` give the family
location, which is constant per family and recorded in the index only. The
separately published Cascadia/Mendocino LFE catalog is not mixed in.

## Why one sample per family

The CSV interleaves all families in global time order. A family is the
catalog's own independent entity: one template, one fault patch, its own
recurrence behaviour. Splitting by `ID` therefore follows the source's
record boundary; it neither shards a record nor concatenates several.

## Realized scope (build of 2026-12-22)

- 1,528,117 CSV rows, all of them kept, in 88 families: 88 samples and
  12,224,936 bytes of int64. Per family: 5,333 minimum, 16,568 median,
  44,156 maximum.
- No within-family order inversions, no equal neighbours, so every family
  is strictly increasing and 100% distinct. No global file-order inversions,
  no `s_of_day` >= 86400, and each family has exactly one location.
- Values run from 986,558,219,350 (2001-04-06) to 1,714,516,942,600
  (2024-04-30), all on the 50 ms lattice.
- CSV sha256: f2cb745452afeadda0272ec3147b39c8b44652478f29f170fe2becb0870285af.

## Scripts

- `download.sh`: item JSON (rights + pinned file list check), the XML and the
  CSV, with stall-bounded curl into `.part` files. Size and MD5 are checked
  before the rename, then the CSV header, field count and lattice are
  validated. `download_inventory.tsv` records the sha256 of each file.
- `build.sh` runs `scripts/build_samples.py`. It writes
  `samples/<id>/lfe_detection_time_ms_i64/<ID>.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/build_stats.json`.
- `verify.sh` runs `scripts/verify_samples.py`, a separate re-derivation
  (bytes split, Hinnant days-from-civil, `struct '<q'`). It checks byte
  equality, all index fields, the skip list, pinned size/MD5, manifest
  totals, floors and degeneracy (non-constant, at least 90% distinct values).

Logs are written to `$DATA_DIR/logs/usgs_shelly_parkfield_lfe_detection_time_ms_i64/`.
