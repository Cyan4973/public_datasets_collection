# NOAA PSL HMT-West OTT Parsivel raw velocity x diameter counts (uint8)

## Material

The NOAA Physical Sciences Laboratory (PSL) ran first-generation OTT Parsivel
laser optical disdrometers at three Hydrometeorology Testbed (HMT-West) sites in
the California Sierra Nevada / American River basin during winter 2007-08:

| station | site | instrument serial | pinned hourly files |
|---|---|---|---|
| `ata` | Alta | 00213149 | 91 (2007) |
| `bbd` | Brownsville | 00213141 | 174 (2007) |
| `blu` | Blue Canyon | 00213142 | 137 (2007) + 20 (2008) |

The instrument passes falling hydrometeors through a 650 nm laser sheet and
sorts every particle into one of 32 equivalent-diameter classes and one of 32
fall-velocity classes. Each 10-s telegram reports, as field 93 ("raw data"),
the full 32 x 32 count matrix: 1024 non-negative integers, velocity-major
(diameter is the fast index; diameter classes 1-2 are never populated, which
confirms the orientation). PSL logged one telegram per line into hourly files
`<site><yyy><doy><hh>_raw.txt`, zipped, under
`https://downloads.psl.noaa.gov/psd2/data/realtime/DisdrometerParsivel/Raw/`.

Primary sample = one station-hour: that hour's valid field-93 matrices, in
native record order, one uint8 per count; shape `[valid_records, 32, 32]` is
stored in the index. A full hour is 360 records x 1024 = 368,640 bytes, but
PSL's logger wrote **only telegrams that saw at least one particle**: across
all 56,468 records in the 422 files, none has an all-zero field 93, and the
first three digits of each line's first token (read here as the minute plus the
tens-of-seconds slot, `MMS`, 000-595; the remaining four digits are not
documented and not interpreted) strictly increase within each file. Dry 10-s slots are
therefore missing from the file, not zero-filled. Realized samples have
30-360 records (median 357; 99 of 213 are full hours).

Not emitted: the 7 scalar telegram fields and the two 32-value float lists
(field 90 log10 number density, field 91 mean velocity per diameter class).

## Scope and selection

- Whole population of hourly zips at `ata/2007`, `bbd/2007`, `blu/2007`,
  `blu/2008` (422 files), pinned in `sources.tsv` (URL, exact
  Content-Length, Last-Modified, sha256). Sizes come from HEAD requests in the
  author phase. sha256 for all 422 files comes from the first full download
  on 2026-11-30; the 4 files hashed while probing matched. `discover.sh`
  documents how the listing was walked.
- Excluded: `czc/2010`, the only other station: one day, bare `.txt` files
  rather than zips, and a different instrument (SN 00254841).
- Wet-hour policy: a station-hour is emitted when at least **30** of its valid
  records (5 minutes of the hour) contain at least one particle. Because the
  logger dropped dry telegrams, this amounts to "at least 30 logged records".
  Drier hours are dropped and listed in `filtered/<id>/ingest_stats.json`:
  209 of the 422 hours, holding 1,204 of the 56,468 records (half of all
  hourly files have 0-34 lines). This is a documented minimum, not "at
  least one particle". The threshold depends only on record counts, never on
  count values.
- Record policy: a record is valid when its last whitespace token is a comma
  list of exactly 1024 unsigned decimal integers. Other lines (truncated or
  garbled telegrams, blank lines) are skipped and counted per hour
  (`skipped_records`). An hour with fewer than 360 valid records keeps the
  valid ones; `valid_records` is in the index.
- Width honesty: field 93 allows 0-999. `build.sh` decodes **every** pinned
  hour before writing anything. If any count anywhere exceeds 255, the build
  stops and lists the offending hours. There is no clipping and no
  value-based dropping. Across all 422 hours (dropped ones included) the
  global maximum is **181**, so no hour reaches 255.
- No record was skipped by the 1024-integer rule in the realized population
  (`skipped_records = 0` everywhere). The rule is still enforced.

## Realized output

213 station-hours (ata 51, bbd 79, blu 83), 55,264 records,
56,590,336 bytes. Per-sample maximum count ranges up to 181.

## Zeros

Most bytes are 0: per-sample `zero_fraction` is 0.837-0.999 (median 0.984,
mean 0.968), even though every record holds at least one particle. These are genuine empty velocity/diameter bins: particles
sit on a narrow band around the terminal-velocity relation, and most of the
32 x 32 lattice is physically unreachable during a 10-s interval. Field 93 has
no fill or missing sentinel.

## Scripts

- `download.sh`: fetches the PSL disclaimer (fails without the public-domain
  sentence), then every pinned zip (8 parallel curl workers, resumable,
  exact size check, sha256 check when pinned). It validates each zip: one
  member `<stem>.txt`, CRC, header `MM/DD/YYYY HH:00 OTT Parsivel (SN: ...)`
  whose date and hour match the file name, one serial per station. Writes
  `SHA256SUMS` next to the downloads.
- `build.sh` -> `scripts/parsivel.py build`: two passes as described above.
  Writes samples to `samples/<id>/parsivel_raw_velocity_diameter_counts_u8/<stem>.u8`
  and `index/<id>/samples.jsonl` with station, serial, header, valid, skipped and
  non-empty record counts, zero fraction, min/max, total particles, sha256.
- `verify.sh` -> `scripts/parsivel.py verify`: re-derives every hour with a
  second, byte-level parser, re-applies the record and wet-hour policies, and
  checks bytes, sha256, shapes, counts, the uint8 bound, non-constancy, the
  sample directory contents and the manifest totals.
- `scripts/parsivel.py selftest`: synthetic zip round trip covering
  truncated, blank and negative-token records and a header/file-name mismatch.

## License

US Government work. The PSL disclaimer (https://psl.noaa.gov/disclaimer/)
says: "The information on government servers are in the public domain,
unless specifically annotated otherwise, and may be used freely by the public
so long as you do not 1) claim it is your own ..., 2) use it in a manner that
implies an endorsement or affiliation with NOAA, or 3) modify it in content
and then present it as official government material." Acknowledgement
requested: "Data/image provided by the NOAA/OAR/PSL, Boulder, Colorado, USA,
from their Web site at https://psl.noaa.gov/".
