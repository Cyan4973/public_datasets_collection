# fcc_mba_samknows_webget_throughput_u32

FCC Measuring Broadband America (MBA) fixed-broadband panel, raw release for
January 2023: SamKnows Whitebox **web-browsing test** (`curr_webget.csv`),
column `bytes_sec`. That is the average download rate (bytes/s) for fetching a
popular web page and all its resources, measured on US residential DSL,
cable, fiber and satellite lines. Kept rows of the January 2023 file cover 8
target pages (all `http://`): `www.google.com/policies/`, `m.imdb.com/help/`,
`www.bing.com/`, `www.apple.com/` and `www.bbc.com/` in every cycle (about
1.33M kept rows each), plus `www.ebay.com/`, `edition.cnn.com/` and
`www.msn.com/` (0.97-0.98M kept rows each). The FCC report's "nine
popular websites" describes the program in general, not this raw month.

## Source and license

- Listing: <https://data.fcc.gov/download/measuring-broadband-america/2023/>
- Archive: `data-raw-2023-jan.tar.gz`, 2,106,228,474 bytes, Last-Modified
  `Wed, 10 May 2023 12:54:02 GMT`, ETag `7d8a7efa-5fb565dbd4e80`, sha256
  `ead5eac83acfac92cd190cc02a3914a65d31c8d72cbb85674aec91455350cafd`. The FCC
  publishes no checksum; this sha256 was recorded from the first validated
  fetch (2026-11-30). download.sh hashes the archive against it whenever it
  validates; on a later run with a matching validation marker it trusts the
  marker's recorded sha256 instead of re-hashing (`FORCE_VALIDATE=1` forces
  a re-hash).
- Dictionary: `data-dictionary-sept2022.xlsx` (sha256 pinned). It documents
  `bytes_sec` as "Average speed of downloading HTML content and then
  concurrently downloading all resources (Units: bytes/sec)".
- License: US Government work. FCC-24-136 Appendix C states: "all collected data is
  published for public use without any restrictions"
  (<https://docs.fcc.gov/public/attachments/FCC-24-136A6.txt>).
- The FCC's own SQL cleanup scripts (`sql-cleanup-scripts-sept2022.tar`)
  read a `raw_webget` table, and they apply `successes > 0` plus fetch-time
  bounds.

## Recipe

- `download.sh` fetches the dictionary and the tarball. The tarball fetch is
  resumable with `curl -C -`, bounded by stall detection, and has no
  `--max-time`. The script checks size and Last-Modified, then streams the
  whole archive through `scripts/validate_archive.py`. That script checks
  gzip integrity, writes the full member list to
  `downloads/<id>/archive_members.tsv`, requires `202301/curr_webget.csv`
  with the expected header, and requires every kept `bytes_sec` to be a
  uint32 integer. Nothing is extracted to disk.
- `build.sh` (`scripts/build_webget.py`) streams the archive again with
  pigz → tarfile `r|` and reads only the webget member. It keeps
  `successes>0 && failures==0` rows with dtime in 2023-01 and a non-empty
  `bytes_sec`. Each unit_id gives one sample, sorted by dtime (ties keep
  source order). Units with fewer than 1000 fetches, or more than 50% one
  value, are skipped. Values are written as little-endian uint32.
- `verify.sh` (`scripts/verify_webget.py`) re-derives every sample through a
  separate code path (in-process gzip, DictReader, strptime/timegm keys) and
  byte-compares each one. It also checks index fields and sha256,
  constant/degenerate series, floors, the 1 GB cap, and the manifest totals.

## Realized output (2026-11-30 build)

- Archive has 20 members (logged in `downloads/<id>/archive_members.tsv`).
  `202301/curr_webget.csv` is 1,896,040,772 bytes uncompressed.
- webget rows: 10,668,402. Kept (successes>0, failures==0): 9,572,114.
  Failed: 1,096,287. Malformed success fields: 1. No non-integer
  `bytes_sec` on any kept row.
- 4,390 units have kept rows. 330 are below 1000 fetches and are skipped;
  none are degenerate.
- **4,060 samples, 9,412,071 uint32 values, 37,648,284 bytes.** Series
  length: min 1,010, median 2,485, max 4,750. Values range from 5 to
  4,795,570 bytes/s. Page-fetch rate is bounded by latency and object
  count, so it sits far below line rate even on gigabit tiers. Within a
  series, the most common single value is at most 12% (median 0.1%).
- Values use at most 23 bits (the most significant byte is always zero);
  about 85% (85.2%) exceed 65,535.
- Low-value mode: `www.google.com/policies/` returns a 1,349-byte redirect,
  so its fetches (13.9% of kept rows) sit at low rates, mostly near
  8-60 kB/s (13.0% of all emitted values fall in 8,000-60,000), and slow
  fetches of that redirect give values of 130-270 B/s. Those are only 0.04%
  of all values but reach 22.8% of one series (unit 28652), more than 5% in 6
  series and more than 1% in 22. These are genuine raw measurements; the FCC
  validated-data fetch_time bounds are intentionally not applied.
- Per-target kept-row counts are written to
  `filtered/<id>/ingest_stats.json` (`kept_rows_by_target`), for
  bookkeeping only; target is never emitted as a series.

## Notes

- One family: one test, one unit (bytes/s), one generation process. Units
  differ by ISP service tier; that is the natural population, not a regime
  mix. `bytes_sec_interval`, `curr_httpgetmt` and the other test files are
  excluded.
- The `dtime` in the raw file is the delivered timestamp; the FCC SQL treats
  the raw value as UTC. The month filter applies to that value.
- unit_id, dtime and target are not emitted as series. The index rows carry
  `unit_id`, `first_dtime`, `last_dtime`, `min`, `max` and `sha256` for
  bookkeeping.
- `sample_count` / `total_size_bytes` in the manifest are filled in from the
  realized build.
- If `curr_webget.csv` were missing from the archive, the screener's fallback
  is `curr_httpgetmt.csv` `bytes_sec`, under a renamed id and never mixed with
  webget.
