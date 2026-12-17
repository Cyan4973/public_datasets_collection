# Rijden de Treinen per-stop departure delay uint8 development

## Outcome

Accepted `rijdendetreinen_nl_train_departure_delay_minutes_u8` from the Rijden de Treinen train archive (Treinarchief).

This is the first realized transport-delay family in the corpus. The nearest rail recipe, `digitraffic_rata_train_gps_speed_u8`, holds onboard-GPS speed profiles. The only transit vocabulary entry, `hsl_gtfs_static_schedule_numeric`, holds static timetable fields. This recipe instead holds realized minus scheduled departure time at every station stop of every Dutch passenger rail service, as archived from the NS real-time feed.

## Source and rights

- Source: `https://opendata.rijdendetreinen.nl/public/services/services-YYYY-MM.csv.gz`
  - all 47 monthly files, 2023-01..2026-11
  - 1,531,978,839 compressed bytes
  - each file pinned by size, nginx ETag, Last-Modified and sha256 in `scripts/pinned_files.tsv`
- Annual roll-ups (`services-2019.csv.gz` .. `services-2025.csv.gz`) duplicate the monthly files and are not fetched.
- License: CC BY 4.0.
  - The train-archive page says: "This dataset is released under the Creative Commons Attribution 4.0 license. This means that you can use the data for any purpose, as long as you mention Rijden de Treinen as the source."
  - All 55 schema.org JSON-LD distributions on the page, including every `services-*.csv.gz`, carry `https://creativecommons.org/licenses/by/4.0/`.
  - Attribution: Rijden de Treinen.
- No personal data: the rows describe train services and stations.

## Shape and conversion

- Natural record: one publisher monthly archive file.
  - Every row is one stop of one service on one date, grouped by service with stops in route order.
  - A single service (2-30 stops) is a row group inside the published table, not a separately issued record.
- Primary series: `departure_delay_minutes_u8`, the native integer `Stop:Departure delay` column ("Departure delay in minutes"), stored unchanged as one uint8 per kept stop in file order.
- Rows dropped deterministically and counted per month:
  - replacement services (`bus` / `ipv trein` in `Service:Type`, dots ignored)
  - completely cancelled services
  - cancelled departures (filler 0)
  - terminal stops (empty field)
  - delays outside 0..255
  - (company, type) groups with ≥1,000 rows and ≥99.9% zeros (no real-time coverage). This is exactly DB/Deutsche B Stoptrein in 2023-01..2026-02; from 2026-03 that service has real-time data and is kept.
  - scheduled-departure hours with ≥300 rows and ≥95% zeros (feed outages: 2024-04-02/03, 2024-07-08..11, 2025-09-22/23, 2025-12-17)
- Arrival delay and `Service:Maximum delay` are not emitted: the first nearly duplicates departure delay, and the second is derived from it.

## Accepted output

- Source rows: 86,088,712
- Dropped:
  - replacement: 3,255,729
  - service cancelled: 1,650,420
  - departure cancelled: 2,657,481
  - no departure: 8,209,641
  - out of range: 1,750
  - no-real-time groups: 1,173,462
  - feed outages: 205,092
- Primary samples: 47
- Primary values: 68,935,137 (bytes: 68,935,137)
- Sample size:
  - minimum 1,242,466 (2023-02)
  - median 1,477,290
  - maximum 1,610,286 (2026-03)
- Zero share 0.532–0.735 per month, 0.676 overall
- Lag-1 autocorrelation 0.737–0.818
- 110–209 distinct values per month; max 255 in several months
- Aggregate SHA-256 of the samples concatenated in index order: `586c4b65f5397ed74c4dba7f66ff0c30cc620dcdad9c0c0f6379f78b7f45b260`
- Strict v2: STRONG
  - best_bf 5.30, top op `zl.sparse_num`, gap_pct −1.74
  - nearest family `mpc_modis_mod21a2_tes_emissivity_u8`: fdist 0.551, not a clone
  - no redundant, sibling, fill or interleave flags

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I ran it myself: exit 0, all 47 months re-derived byte for byte with an independent zlib/line-splitter decode. Counters, dropped group and hour lists, and manifest totals all match.
- **Local build:** `build.sh` reads only local files; there is no network code in build, verify or the scripts.
- **Bytes** (inspected with `struct` on 9 samples):
  - quantiles p50 = 0, p90 = 2–4, p99 = 11–19, p99.9 = 31–62
  - H0 1.47–2.14 bits
  - visible service-level runs, e.g. a delay of 27 decaying to 11 along a route
  - the first 40 bytes of 2026-06 equal the first 40 kept source rows
- **Source audit, per (company, type) group** (2023-05, 2024-07, 2026-02, 2026-06):
  - kept groups have zero shares of 0.24–0.91, so no placeholder groups survive
  - the source has no negative delays
  - DB train 20236's day-wrap rows (≥1440) are dropped, and its 52 pre-midnight values are genuine
  - DB Stoptrein from 2026-03 has a normal geometric delay histogram
- **Rights:** I read the CC BY 4.0 statement and the JSON-LD license entries myself in the downloaded page.
- **Novelty:** `novelty.py --url` crashed on another recipe's malformed URL. With a crash-tolerant wrapper in `/tmp`, the only match is the candidate itself. `--type/--instrument/--archive` return 0 families, and there are no downstream matches.
- **Known residue (accepted):**
  - a few thousand placeholder zeros remain in outage-edge hours just below the 0.95 cut (2024-07-08T20, 2024-07-11T09) and in the isolated hour 2023-09-12T12
  - lowering the cut would start removing genuine quiet hours (0.90–0.946 occur in normal operation)
