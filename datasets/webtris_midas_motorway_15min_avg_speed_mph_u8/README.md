# National Highways WebTRIS: MIDAS Motorway 15-Minute Mean Speed (uint8)

Each sample is one English motorway MIDAS loop-detector site over calendar
year 2024. It holds the integer `Avg mph` of each 15-minute interval, in time
order, stored as uint8. That is the mean speed of all vehicles crossing the
site's dual inductive loops (all lanes of one carriageway) in the interval,
as aggregated by National Highways TRIS/WebTRIS.

- Source: National Highways WebTRIS API v1, <https://webtris.nationalhighways.co.uk/>
  (Swagger UI at `/api/swagger/ui/index`). Anonymous HTTPS, no key.
- Licence: UK Open Government Licence v3.0. Evidence: the data.gov.uk catalogue
  entry "Highways England - Network Journey Time and Traffic Flow Data"
  (publisher National Highways,
  <https://www.data.gov.uk/dataset/9562c512-4a0b-45ee-b6ad-afc0f99b841f/highways-england-network-journey-time-and-traffic-flow-data>)
  shows "Licence: UK Open Government Licence (OGL)". It says WebTRIS is the
  delivery service: "This new service will be referred to as 'WebTRIS'." The
  WebTRIS site itself carries no licence text. Attribution: "Contains National
  Highways information licensed under the Open Government Licence v3.0."

## Site selection (pinned in `sites.tsv`)

The `/api/v1/sites` snapshot of 2026-12-16 has 20,076 sites. sha256 values for
the gzip and decompressed forms are in `manifest.toml`.
`scripts/select_sites.py` applies these rules:

1. `Status == "Active"` and `"MIDAS site"` in `Description`. This excludes
   TAME/TMU counters and other detector technologies.
2. `Name` matches `^M<n>/<4-digit chainage><A|B>$`. That keeps motorway
   main-carriageway loops only (5,587 sites). Slip-road loops (suffix J/K/L/M),
   sub-lane variants (`A1`, `B2`, ...) and `A1M`-style names are excluded.
3. Sites are taken greedily by integer `Id`. A site is skipped if an
   already-kept site on the same motorway is within 5.0 km of chainage on the
   same carriageway, or within 1.0 km on the opposite carriageway. MIDAS loops
   sit about every 500 m, so neighbouring sites would be near-duplicate series.

Result: 511 sites on 34 motorways. M1 has 90, M6 61, M25 53, M4 52, M5 39,
M62 32, and so on down to single sites on M45, M55, M180, M275 and M606.
Each site id is its own record. A and B carriageways at the same location
count as separate sites, because traffic in the two directions differs
(opposite peak hours).

## Download

There is one call per pinned site:

```
GET /api/v1/reports/Daily?sites=<id>&start_date=01012024&end_date=31122024&page=1&page_size=40000
Accept-Encoding: gzip
```

curl runs without `--compressed`, so the gzip body is stored as served:
about 1.2-1.4 MB for a site with data and about 0.45 MB for an all-blank
site. The requests are sequential, with a 1 s pause, curl `--retry` and 3
validation attempts per site. `scripts/webtris.py check-one` rejects a
payload in any of these cases:

- empty body, gzip magic missing, or not JSON
- `Header.row_count != 35040`, wrong `start_date`/`end_date`, or pagination
  `links` present
- `len(Rows) != 35040`
- any row whose `Site Name` differs from the pinned name
- any deviation from the exact `(Report Date, Time Interval)` template

A rejected payload is deleted, so a re-run fetches it again. A final
`check-all` pass revalidates every file and writes
`downloads/<id>/download_status.tsv` (status, bytes and sha256 per site). It
fails if fewer than 95% of the pinned sites have a valid payload. The
expected transfer is about 450-650 MB. The realized transfer was 527.7 MB.

### 2024 layout returned by the API (probed on 8 sites, 2026-12-16)

- `Header.row_count` is **35040** for every site, including all-blank ones.
  It is not 35136 (366 × 96): 2024-02-25 is absent for every probed site.
- 2024-03-31 (start of BST) has 92 rows: Time Interval 4..7 are absent.
- 2024-10-27 (end of BST) has 100 rows: intervals 4..7 each appear twice,
  back to back, for the repeated local hour. In the probes the second copy
  was blank.
- 363 × 96 + 92 + 100 = 35040. The rows come in this template order.
  Download, build and verify all require it exactly.

## Build

`build.sh` runs `scripts/webtris.py build`, which reads local files only:

- Decode each payload with `gzip` and `json`, and take `Rows[*]['Avg mph']`
  in API order.
- **Missing policy.** A row is dropped if `Avg mph == ''` (no data), or if
  `Total Volume == '0'`. In the zero-volume case WebTRIS writes 0 mph, but
  the mean speed of zero vehicles is undefined. In every probe, Avg mph 0
  appeared only together with zero volume. Per-sample counts are recorded in
  the index as `blank_dropped` and `zero_volume_dropped`. Nothing is filled
  or interpolated.
- A site-year is skipped whole if any kept value is not a decimal integer, or
  is greater than 255. It is also skipped with fewer than 95% of the 35040
  rows kept (33,288 values), or fewer than 10 distinct values.
- Output: `samples/<id>/avg_speed_mph_u8/site_<site_id>.u8`, raw uint8.
  `index/<id>/samples.jsonl` holds the standard fields plus site name,
  motorway, carriageway, direction, drop counts, min/max, sample sha256 and
  payload sha256. Each site's decision is in
  `filtered/<id>/build_stats.json`.

### Realized scope (build of 2026-12-16)

- Download: 504 of 511 pinned sites returned a valid full-year payload
  (527.7 MB of gzip). For the other 7, the API returned a `Header.row_count`
  below 35040: 21024, 15456 or 5952. These are sites with only part of 2024
  covered: M40/9238A, M621/1080A, M621/1091B, M6/7084A, M6/7125B, M6/7138A
  and M6/7178B. After 3 attempts each they were rejected as `absent`, and
  build records them as `skip_no_payload`.
- Build: **197 samples kept**. 307 site-years were skipped for coverage
  below 95%, including 95 with under 5% valid, which are essentially blank.
  Another 44 sat in the 90-95% band and were also skipped.
  6,792,575 uint8 values in total (6.79 MB). The median sample has 34,617
  values and the mean is 34,480. Across samples, 124 distinct values; the
  most common value has a 9.1% share.
- Spread: 27 motorways. M1 39, M25 25, M6 21, M4 20, M62 15, M40 11, M5 9,
  M60 8, then smaller counts down to single sites.
- Zero-volume intervals dropped: 19,026 in total, at most 863 for one site.

## Verify

`scripts/verify_webtris.py` is a separate implementation. It rebuilds the
template from date ordinals, decodes JSON with an ordered pairs hook, and
applies its own missing filter. It then checks:

- the keep/skip decision for every pinned site
- byte identity of every sample
- every index field (drop counts, min/max, hashes); the accounting
  blank + zero-volume + kept = 35040; no stray files
- floors (at least 10,000 values, median at least 1,000), at least 20
  samples, at least 40 distinct values overall, and a top-value share of at
  most 0.5
- that manifest `sample_count`/`total_size_bytes` equal the realized output

## Notes and caveats

- Values are as published. Probes contain rare outliers (136 and 147 mph,
  each with Total Volume 1). These are genuine single-vehicle interval means
  and are kept.
- Dropping blank intervals shortens the 15-minute lattice where data is
  missing. Coverage is at least 95%, and the drop counts are recorded.
- Only `Avg mph` is kept. `Total Volume`, the four length bins and the
  fourteen speed bins are other quantities (and the speed bins are blank for
  most MIDAS sites), so they are not bundled.
- The API serves live data, so payload sha256 values are recorded at download
  time rather than pinned in advance. Two fetches of site 3 on 2026-12-16
  gave the same bytes.
