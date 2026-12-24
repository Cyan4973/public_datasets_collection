# R2R R/V Sikuliaq DgS AT1-M marine gravimeter raw dgravity counts (int32)

Native 1 Hz raw `dgravity` sensor counts of the Dynamic Gravity Systems
AT1-M marine gravimeter (S/N 33, installed on R/V Sikuliaq on 28 November 2023),
as logged in the raw underway gravimeter filesets of the Rolling Deck to
Repository (R2R). Each daily log `data/grav_dgs_33_raw.YYYYMMDDThhmmZ` becomes
one little-endian `int32` sample, about 86,400 values for a full day (the
first and last days of a cruise are partial).

## Material

- Instrument: DGS AT1-M ("Advanced Technology Marine Gravimeter"), S/N 33,
  aft inboard wall of the tech workshop, R/V Sikuliaq (UAF). R2R format
  100558 "Dynamic Gravity Systems AT1", fileset label `DgS AT1M [raw]`.
- Line format (tab-separated, `#` header block per file):
  `grav_dgs_33_raw  2026-03-26T13:41:16.8966Z  $AT1M_3.64_3349882,-16035,-254235,...,1774532669`.
  The header documents the serial-string fields:
  `$head2, dgravity, dlong, dcross, dbeam, dtemp, dpressure, detemp, rvcc, rve, ral, rax, status, check, latitude, longitude, speed, course, datestamp`.
- **Field-index trap**: comma token 0 is `$AT1M_<firmware>_<record counter>`.
  The counter rises by 1 per record (3349882, 3349883, ...) and belongs to
  `$head2`. `dgravity` is token **1**. A record has 19 tokens (head+counter
  counted as the first). Build and verify abort if any emitted series rises
  by exactly +1 per step.
- Integrity: token 13 (`check`) equals the sum of tokens 1-11 (dgravity
  through rax). This held on every probe record, and lines failing it are
  dropped as malformed.
- **Status-word rule** (token 12, `status`): a record is emitted only when
  the sensor is operating, i.e. bits 1 and 3 are both set
  (`(status & 0x0A) == 0x0A`). In the selection the operating codes are 330
  and 266 (most records), plus 458, 394 and 8522. 266 differs from 330 only
  by bit 6, and it is the same regime: underway sd about 150k-200k counts,
  lag-1 autocorrelation about 0.75-0.77 for both. The non-operating codes
  321, 257, 385 and 449 have bit 0 set and bits 1 and 3 clear. They always
  come with `rvcc` = 0, `dgravity` frozen near -12,800 +/- 12 counts (sd
  10-32, 74-141 distinct values per day) and `dlong` stuck near -206,000.
  That is a clamped or idle sensor, not gravimeter output, so a second
  generation process like this would contaminate the series. Non-operating
  records are never emitted. A file where they exceed 1% of the
  checksum-valid records is dropped whole. Below that, only the sporadic
  records themselves are skipped, which leaves time gaps; nothing is filled.
- Primary series `at1m_dgravity_counts_i32`: the dgravity counts. These are
  pre-filter, pre-calibration sensor output, dominated by ship vertical
  acceleration. Probe ranges: in port at Seward (2024-02-13, 17,342
  records): -30,153 to 116,167, with 77% of values outside int16. Underway
  (2024-02-14, first 78,280 records): -2,161,960 to 1,996,397, with 81%
  outside int16. The upper bytes of int32 are genuinely used.
- Not emitted: the record counter, `dlong`/`dcross` (cross-coupling
  accelerometer channels of the same sensor head, likely sibling regimes),
  `dbeam`, the temperature, pressure and voltage housekeeping channels,
  status (used only for filtering), checksum, lat/lon/speed/course (zero in the probed records, no
  navigation feed) and the datestamp. Only one primary series is emitted.

## Scope and selection

- The R2R fileset API (`/api/fileset/?device_type=gravimeter`) lists 37
  Sikuliaq `DgS AT1M [raw]` filesets (format 100558, cruises SKQ202402T to
  SKQ2606S). 27 of them are bagged and have a download URL. The other 10 are
  not bagged yet and are excluded. The 40 `DgS AT1M [processed]` filesets
  (format 100569) and the AT1M meters on other ships (different serials,
  different log formats) are excluded. So is the older Sikuliaq Bell BGM-3,
  which is collected separately as
  `r2r_sikuliaq_bgm3_marine_gravimeter_raw_counts_u16`.
- All 27 bagged filesets declare a permissive license in `bag-info.txt`: 6
  in the selection declare "Creative Commons - Public Domain Mark 1.0" (2024
  releases), the rest "Creative Commons - Public Domain Dedication CC0 1.0
  Universal".
- Of the 27 eligible bags, ordered by cruise id, every second one is kept
  (indices 0, 2, ..., 26). That gives 14 bags from SKQ202402T (Feb 2024) to
  SKQ2603T (Mar-Apr 2026), 264 daily logs (4,040,780,089 bytes of text) and
  967,258,914 tar.gz bytes. Taking all 27 bags would be 493 logs and 1.80 GB
  gz. Half of them already gives about 80 MB of int32 output, close to the
  downstream ~100 MB per-family subsample.
- `sources.tsv` pins each bag: cruise, fileset, service URL, resolved Globus
  URL, Content-Length and license. `files.tsv` pins each payload member, with
  size and md5 from the bag's own `file-info.txt`, cross-checked against
  `manifest-md5.txt`. `discover.sh` together with `scripts/discover.py`
  regenerates both lists from the API, a 64 KB head of every bag and HEAD
  requests.
- Realized build (2026-12-24, after the status-word repair): 245 of the 264
  logs kept, 19,971,942 values, 79,887,768 bytes, median 86,400 values per
  sample. Zero malformed lines and zero checksum failures. 19 logs dropped:
  - `SKQ202508S 20250324T2346Z`: only 784 records.
  - 18 for non-operating status (more than 1% of records):
    `SKQ202510S 20250505T0000Z` (19,419/86,399),
    `SKQ202519S 20251024T2324Z` (44/2,102),
    `SKQ2603T 20260328T0000Z` to `20260407T0000Z` (11 logs; 9 of them are
    100% non-operating, and the two edge days are about 53%), and
    `SKQ2603T 20260418T0000Z` to `20260422T0000Z` (5 logs, 53-100%).
  - In all, 1,277,273 non-operating records are in dropped logs. Another 187
    sporadic ones were skipped individually in kept logs:
    `SKQ202411T 20240731T0000Z` (160) and `SKQ202519S 20251023T0000Z` (27).

  The range is -4,558,089..2,220,078, and 67.9% of all values lie outside
  int16. However, 31 of the 245 logs (quiet in-port days) stay entirely
  inside the int16 range. They are kept on purpose, because in-port and
  underway days are both part of the instrument's population.

## Scripts

- `download.sh`: for each pinned bag, it first range-GETs 64 KB and checks
  `bag-info.txt`. The license must be PDM 1.0 or CC0 and equal to the pinned
  one. The model must be DgS AT1M, the format 100558, the process type raw,
  and the cruise and fileset must match. `file-info.txt` and
  `manifest-md5.txt` must equal the pinned rows. Only then does it fetch the
  bag with resumable curl (`-C -`, a stall-based speed limit, no max-time)
  and check the exact size. Finally it streams every bag (`tarfile` `r|gz`)
  and checks the tag-manifest md5s, the exact payload member set with sizes
  and md5s, and the `$AT1M_` head on the first data line of every member.
- `build.sh` (`scripts/at1m_build.py`): streams each bag without extracting
  anything. It re-checks the md5 of every member and asserts the
  `Model: AT1-M`, `Serial Number: 33` and exact parameter headers. It parses
  each data line (19 tokens, numeric token shapes, checksum) and emits
  `samples/<id>/at1m_dgravity_counts_i32/<cruise>_<stamp>.i32`. An unknown
  firmware version in the `$AT1M_<version>_` head aborts the build. A whole
  file is dropped, never clipped, when it has more than 1% malformed lines,
  more than 1% non-operating status records, fewer than 1,000 valid operating
  records, constant values, or is a byte-identical duplicate. Per-file
  decisions (malformed, checksum and non-operating counts, a status-code
  histogram, backward time steps, cruise header, firmware, min and max) go to
  `filtered/<id>/file_decisions.tsv` and `dropped_files.tsv`. The totals,
  including the global range and the fraction of values outside int16, go to
  `build_stats.json`.
- `verify.sh` (`scripts/at1m_verify.py`): re-reads the bags and re-parses
  them with an independent byte-level parser that uses no regex. It
  re-applies the same line and file policy, then checks that the sample
  bytes, the index fields (sha256, min/max from the stored dtype) and the
  manifest totals all match. It also checks the floors and the 1 GB cap, and
  rejects constant, counter-like or duplicate samples. It re-derives the
  status-word rule from token 12 on its own, so a value from a non-operating
  record would show up as a byte mismatch. As a degeneracy guard it fails on
  any sample with fewer than 500 distinct values or a population stdev below
  50 counts (the frozen days had 74-141 distinct values and sd 10-32; the
  smallest kept samples have more than 1,000 distinct values and sd above
  180). It also fails if no value leaves the int16 range.

All scripts honour `DATA_DIR` (default `.data`, relative to the repo root or
absolute) and log to `$DATA_DIR/logs/<id>/`.

## Notes and risks

- In-port and underway days are two sea-state regimes of one sensor stream
  from one instrument. They are kept as published, not mixed sources.
- Firmware 3.64 was seen in the probed bags (SKQ202402T, SKQ2603T). If a
  pinned bag carries another version, the build fails loudly rather than
  guessing the field order.
- Self-tests: the build, verify and download-check scripts were run on a
  test bag holding the real first log of SKQ202402T (md5 matches
  `files.tsv`). Build and verify agreed byte for byte. On synthetic text, the
  build dropped corrupted-checksum lines and rejected wrong token counts
  above 1%. Unknown firmware, a wrong serial number and a counter-like
  series each aborted the build.
- Citation: one DOI per fileset (`doi:10.7284/<fileset_id>`), Rolling Deck to
  Repository (R2R) Program.
