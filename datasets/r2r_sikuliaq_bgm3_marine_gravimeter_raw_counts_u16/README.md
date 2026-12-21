# R2R R/V Sikuliaq Bell BGM-3 marine gravimeter raw counts (uint16)

Native 1 Hz raw sensor counts of the Bell BGM-3 marine gravimeter (S/N 222)
aboard R/V Sikuliaq, as logged in the raw underway gravimeter filesets of
the Rolling Deck to Repository (R2R). Each daily log
`data/grav_bgm3_222.YYYYMMDDThhmmZ` becomes one little-endian `uint16`
sample, holding about 86,400 values for a full day (first and last cruise
days are partial).

## Material

- Instrument: Bell Aerospace BGM-3 forced-feedback marine gravity sensor,
  S/N 222, on R/V Sikuliaq (UAF). R2R format 100051 "Bell BGM-3 rawdata".
- Line format (tab-separated, `#` header block per file):
  `grav_bgm3_222  2016-07-06T03:27:12.3186Z  04:025283 00`, which holds the
  logger name, UTC time, `Interface_Counter_period:Raw_Counts` and `Status`.
- Primary series `bgm3_raw_counts_u16` holds the 6-digit raw count. It is
  proportional to total vertical specific force (gravity plus ship vertical
  acceleration). In port it holds within a few counts of a fixed level
  (e.g. 25,026-25,033). Underway it swings by hundreds to thousands of counts
  at swell periods (probe ranges 18,775-30,365). The logger occasionally
  records `000000`, and those values are kept as logged.
- Auxiliary series `bgm3_status_code_u8` holds the per-record status code
  (00 good, 01 platform issue, 02 sensor issue, 03 both), one-to-one with the
  counts. It is alignment and quality metadata only.

## Scope and selection

- The R2R fileset API (`/api/fileset/?device_type=gravimeter`) lists 140
  Sikuliaq Bell BGM-3 raw filesets (format 100051, 2014-2023). The
  Sikuliaq DgS AT1M meter that replaced it in 2024 is a different instrument
  and is excluded.
- The license is declared per bag in `bag-info.txt`. 112 bags declare
  "Creative Commons - Public Domain Mark 1.0", 2 declare "CC0 1.0 Universal",
  and 22 declare "CC BY-NC-SA 3.0 US" (excluded). The remaining 4 were
  unreachable at discovery (their redirect host did not resolve) and are
  excluded.
- Of the 114 eligible bags, ordered by cruise id, every second one is kept
  (indices 0, 2, ...). That gives 57 bags from SKQ201402S to SKQ202313S,
  1,023 daily logs (4.42 GB of text) and 555,809,678 tar.gz bytes. The
  realized primary output is 1,021 samples, 83,384,961 values and
  166,769,922 bytes (median 86,400 values per sample). Two short days were
  dropped for having fewer than 1,000 records: SKQ201705S 20170423T2350Z
  (569) and SKQ202217T 20221214T0000Z (21). This fits the downstream ~100 MB per-family subsample without fetching all
  1.1 GB of eligible bags.
- `sources.tsv` pins each bag (cruise, fileset, service URL, resolved Globus
  URL, Content-Length, license). `files.tsv` pins each payload member (size
  and md5 from the bag's own `file-info.txt` and `manifest-md5.txt`).
  `discover.sh` together with `scripts/discover.py` regenerates both lists
  from the API, a 64 KB head of every bag, and HEAD requests.

## Scripts

- `download.sh`: for each pinned bag it first range-GETs 64 KB and checks
  `bag-info.txt`: the license must be PDM 1.0 or CC0, the model Bell BGM-3,
  the format 100051, the process type raw, the cruise and fileset must
  match, and `file-info.txt` must equal the pinned rows. Only then does it
  fetch the bag with resumable curl (`-C -`, stall-based speed limit, no
  max-time), and it checks the exact size. Finally it streams every bag
  (`tarfile` `r|gz`) and checks the tag-manifest md5s and the exact payload
  member set, sizes and md5s.
- `build.sh` (`scripts/bgm3_build.py`): streams each bag without
  extracting anything, re-checks the md5 of every member, and asserts the
  `Sensor: Gravimeter BGM-3, Serial Number: 222` and parameter headers. It
  parses data lines with a strict regex and emits
  `samples/<id>/bgm3_raw_counts_u16/<cruise>_<stamp>.u16` plus the aligned
  `.u8` status sample. A whole file is dropped, never clipped, when it has
  fewer than 1,000 valid records, any counter-period prefix other than
  `04`, any count above 65,535, more than 1% malformed lines, or constant
  counts. Decisions go to `filtered/<id>/file_decisions.tsv` and
  `dropped_files.tsv`, and the totals to `build_stats.json`.
- `verify.sh` (`scripts/bgm3_verify.py`): re-reads the bags and re-parses
  them with an independent byte-level parser that uses no regex. It
  re-applies the drop policy, then checks that the sample bytes, the index
  fields (sha256, min/max from the stored dtype) and the manifest
  `sample_count`/`total_size_bytes` all match. It also checks the floors,
  the absence of constant or duplicate primary samples, and the alignment
  of the auxiliary series.

All scripts honour `DATA_DIR` (default `.data`, relative to the repo root or
absolute) and log to `$DATA_DIR/logs/<id>/`.

## Notes and risks

- The manifest `sample_count`/`total_size_bytes` values are the realized
  build output (`filtered/<id>/build_stats.json`), and verify enforces the
  match. The build saw 0 malformed lines, 0 backward time steps, 1,621
  recorded zero counts (kept as logged) and 995,341 records with a
  non-zero status code (about 1.2%, kept).
- Ships' BGM-3 units differ in serial number and offset, so only this one
  sensor is collected. Port days and underway days are two regimes of one
  sensor stream, not mixed sources.
- Raw counts are pre-calibration (no scale factor, Eötvös, drift or
  filtering applied). This is the native machine-facing telemetry, not the
  R2R processed gravity product.
- Citation: one DOI per fileset (`doi:10.7284/<fileset_id>`), Rolling Deck to
  Repository (R2R) Program.
