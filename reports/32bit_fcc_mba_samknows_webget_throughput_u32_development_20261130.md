# FCC MBA SamKnows web-browsing throughput uint32 development

## Outcome

Accepted `fcc_mba_samknows_webget_throughput_u32` from the pinned FCC
Measuring Broadband America (MBA) raw release for January 2023.

This is the corpus's first family measured on end-user access lines. It holds
application-level download throughput in bytes/second from the SamKnows
Whitebox web-browsing test on US residential fixed-broadband lines (DSL,
cable, fiber, satellite). The nearest local network material is very
different: Starlink RTT (`zenodo_starlink_irtt_rtt_i32`) and CESNET aggregate
traffic volume. One documentation-only repair cycle was used. It corrected an
overstated value range and an incorrect "nine sites" target count, and it
documented the low-value mode.

## Source and rights

- Source: `https://data.fcc.gov/download/measuring-broadband-america/2023/data-raw-2023-jan.tar.gz`
- Compressed bytes: 2,106,228,474; Last-Modified `Wed, 10 May 2023 12:54:02 GMT`;
  ETag `7d8a7efa-5fb565dbd4e80`
- SHA-256 (recorded at first validated fetch; FCC publishes none):
  `ead5eac83acfac92cd190cc02a3914a65d31c8d72cbb85674aec91455350cafd`
- Data dictionary: `data-dictionary-sept2022.xlsx` (14,731 bytes, sha256 pinned)
- License: US Government work, FCC open data program (public domain)

FCC-24-136 Appendix C (Thirteenth MBA Fixed Broadband Report) states: "As
part of an open data program, all methodologies used in the program are fully
documented, and all collected data is published for public use without any
restrictions." The same appendix says raw data is published "for the
reference month and the rest of the year", which covers the 2023 monthly raw
tarballs. Works of US federal agencies are not subject to copyright (17 U.S.C.
105). Panel units are identified only by a numeric `unit_id`. The `address`
column is the remote web-server IP and is not used.

## Shape and conversion

The archive has 20 members. Only `202301/curr_webget.csv` (1,896,040,772
bytes uncompressed) is read, by streaming; nothing is extracted to disk. Its
`bytes_sec` column is documented as "Average speed of downloading HTML
content and then concurrently downloading all resources (Units: bytes/sec)".
The SamKnows client computes it as `bytes_total*1e6/fetch_time(µs)` and
prints it as an unsigned decimal integer. It is stored unchanged as
little-endian uint32. A decimal or a value above 2^32-1 on a kept row aborts
the build.

Each natural record is one whitebox unit's month of web-browsing test
results. A sample is that unit's successful fetches (`successes>0`,
`failures==0`, dtime in 2023-01, non-empty `bytes_sec`) in dtime order, with
ties kept in source order. Units with fewer than 1,000 kept fetches are
dropped, not merged. Kept rows cover 8 target pages. Five appear in every
cycle (www.google.com/policies/, m.imdb.com/help/, www.bing.com/,
www.apple.com/, www.bbc.com/; about 1.33M rows each) and three in fewer
cycles (www.ebay.com/, edition.cnn.com/, www.msn.com/; 0.97-0.98M rows each).
`target`, `unit_id` and `dtime` are not emitted as series.
`bytes_sec_interval` and all other test files are excluded.

## Accepted output

- webget rows: 10,668,402; kept: 9,572,114; failed fetches dropped:
  1,096,287; malformed success fields: 1
- Units with kept rows: 4,390; skipped below 1,000 fetches: 330; degenerate: 0
- Primary samples: 4,060
- Primary values: 9,412,071
- Primary bytes: 37,648,284
- Minimum sample: 1,010 values
- Median sample: 2,485 values
- Maximum sample: 4,750 values
- Value range: 5 to 4,795,570 bytes/s (at most 23 bits; 85.2% above 65,535)
- Aggregate decoded SHA-256 (samples concatenated in index order):
  `9874a6bbe365b271ede8363ffeddbf194781ff301830d543a04ac2b5d211814f`

The local build and independent byte-for-byte verification both completed
successfully against the pinned archive.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh` run by the judge: rc=0. It re-derived all 10,668,402 rows
  through a separate code path and byte-compared all 4,060 samples, plus
  index sha256/min/max and manifest totals.
- `build.sh`: reads only the local archive (size check and validation
  marker); no network code in build or verify; no credentials anywhere.
- Bytes: decoded every sample with `struct`. No duplicate samples. The
  largest single-value share in any series is 11.7% (median 0.11%). Bit
  lengths go up to 23. The series show the natural periodic multi-target
  fetch cycle.
- Raw rows: in a streamed prefix of `curr_webget.csv`, `bytes_sec` equalled
  `bytes_total*1e6/fetch_time` on 187,378/187,378 kept rows. Failed fetches
  carry `bytes_sec=0` and are correctly dropped. A full pass found that
  4,230 of the 4,247 kept rows at 130-270 B/s are google.com/policies fetches
  of the 1,349-byte redirect taking 5-10 s. These are genuine slow fetches,
  not sentinels, which confirms the README explanation.
- Rights: I fetched FCC-24-136A6.txt and confirmed the "without any
  restrictions" passage and the raw-data coverage sentence.
- Novelty: `novelty.py` URL and term checks return only the candidate
  itself. `--type/--instrument/--archive` returns 0/0/0. The throughput and
  bandwidth terms also hit the sibling staging candidate
  `tor_sbws_relay_measured_bandwidth_u32`, a different source that is not
  accepted. zlsim verdict OK; the nearest family is
  `downstream:scryfall_card_metrics_u32` at distance 0.0706.
- Leaner source: the FCC 2023 listing publishes raw data only as monthly
  tarballs (plus a validated Sept-Oct 2022 tarball). The ~56:1
  download-to-primary ratio is therefore tolerable for 37.6 MB of per-event
  measurements.
