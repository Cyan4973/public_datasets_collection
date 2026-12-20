# USGS NWIS peak-flow file: annual peak streamflow (peak_va, cfs), float32

One primary series, `peak_va_cfs_f32`: every annual instantaneous peak
discharge (cubic feet per second) that the USGS publishes for every
streamgage in a state. Each of the 52 jurisdictions (50 states, DC and Puerto
Rico) is one natural record and one sample. Values stay in the published row
order (site_no, then peak_dt) and are stored as little-endian IEEE-754
float32.

## Source

- The USGS NWIS "Peak Streamflow for the Nation" service:
  `https://nwis.waterdata.usgs.gov/nwis/peak?state_cd=<st>&group_key=NONE&format=rdb`.
  `states.tsv` fixes the 52 `state_cd` values and their order.
- Each response is tab-separated RDB text with these parts:
  - a `#` comment block: provisional-data warning, `# Retrieved:` stamp, field
    and code legend, site list;
  - a header row: `agency_cd site_no peak_dt peak_tm peak_va peak_cd gage_ht
    gage_ht_cd year_last_pk ag_dt ag_tm ag_gage_ht ag_gage_ht_cd`;
  - the RDB width row (`5s 15s 10d ...`);
  - one row per annual peak.
- Probe, 2026-12-20: every request returned HTTP 200 `text/plain`. TX
  returned 1,882,351 B (38,959 rows), CO 1,576,567 B, PA 808,009 B,
  PR 223,438 B, DE 96,383 B, RI 89,000 B and DC 13,375 B (199 rows).
- USGS is retiring the legacy NWIS pages in favor of `api.waterdata.usgs.gov`.
  `download.sh` refuses redirects, non-`text/plain` responses and HTML pages
  (for an invalid request, the service answers HTTP 200 with an HTML "USGS
  User Input Message"). When that happens it stops with an explicit message.
  It does not switch to another API shape.

## License

- U.S. public domain. The USGS copyright page
  (https://www.usgs.gov/information-policies-and-instructions/copyrights-and-credits)
  says: *"USGS-authored or produced data and information are considered to be
  in the U.S. Public Domain."*
- `download.sh` saves that page and checks for the sentence. usgs.gov
  sometimes answers bots with 403, so a fetch failure only logs a warning. The
  URL stays as the cited evidence. The page answered 200 and the sentence was
  present on 2026-12-20.
- Only rows with `agency_cd = USGS` are emitted. Rows from cooperating
  agencies stored in NWIS (e.g. 206 `USARS` rows in Texas) are skipped and
  counted, so every value is covered by the USGS statement above.

## Why one state retrieval is the natural record

- A single gage carries only about 30 annual peaks (one per water year, plus a
  few historic peaks). That is a genuine record, but it is far below the
  1,000-value median floor, and it is not how USGS distributes the peak-flow
  file.
- The published unit of the peak-flow file is the state retrieval
  (`state_cd=XX`). The national peak-flow page is organised by state. One
  request returns, in one file, every annual peak at every gage in the state,
  ordered by site_no and then peak_dt. Downloading it requires no grouping,
  merging or re-sorting on our side.
- This follows the per-state published-unit precedent of the accepted
  `fhwa_hpms2023_road_section_aadt_u32`, where each state's HPMS submission
  (a file of many road sections) is one sample. Here each state's peak-flow
  file (a file of many gage-years) is one sample.
- The recipe does not concatenate states, merge them, or de-duplicate across
  them. A gage near a border can appear in two state files. Both copies are
  kept, as published.

## Download (`download.sh`)

1. Run the parser self-test on a synthetic RDB. It checks good rows, the
   blank/non-USGS skip policy, and rejection of HTML, a missing `peak_va`, a
   bad width row, a non-numeric value and a missing Retrieved stamp.
2. Fetch the USGS rights page. Failure is non-fatal.
3. For each state, one GET with no `-L`. curl retries timeouts and 5xx, with
   stall-based limits (`--speed-limit 512 --speed-time 300`). The response is
   kept only if all of these hold:
   - HTTP 200 and `text/plain`;
   - not HTML;
   - a comment block that says "annual peak streamflow data";
   - a `# Retrieved:` stamp;
   - a header containing `agency_cd`, `site_no`, `peak_dt`, `peak_va` and
     `peak_cd`;
   - a valid width row;
   - every data row as wide as the header, with a numeric `site_no`;
   - every non-blank `peak_va` an unsigned decimal of at most 1e7;
   - at least 50 usable USGS values.

   A redirect, a 4xx, or an invalid 200 payload is fatal. Re-runs skip states
   whose stored file still validates.
4. Write `download_inventory.json` with one entry per state: URL, size, raw
   SHA-256, SHA-256 of the non-comment lines, Retrieved stamp, data rows, kept
   values, blank skips, non-USGS skips and gages. This pins the retrieval: the
   values are provisional and can be revised. The raw hash changes from one
   request to the next because of the Retrieved stamp; the data-line hash
   does not.

Realized download: 42,193,968 bytes (52 RDB files plus the rights page), 1,275 s.

## Build (`build.sh`)

- Reads only the local RDB files, and refuses any file whose SHA-256 differs
  from the inventory.
- For each state:
  - skip `#` lines, the header and the width row, and strip whitespace and CR
    from every field;
  - locate `peak_va` by header name;
  - keep `agency_cd = USGS` rows;
  - skip blank `peak_va` (gage-height-only peaks, mostly `peak_cd` 7) and
    count the skips;
  - apply `float()`, then `struct.pack('<f')`;
  - write `samples/<id>/peak_va_cfs_f32/<st>.bin`.
- Keeps all qualification codes: 1/2/3/4/5/6/7/8/9, A/B/C, R, Bd, Bm, and so
  on. Estimated, regulated, urbanized, less-than and greater-than peaks are the
  same physical quantity. Zero peaks (ephemeral streams) are real values.
- Never emits `gage_ht` or the `ag_*` gage-height fields.
- Writes `index/<id>/samples.jsonl` with the required fields plus state_cd,
  source hashes, Retrieved stamp, skip counts, gage count and stored-float32
  min/max. Also writes `filtered/<id>/state_counts.tsv`.

## Verify (`verify.sh`)

- Re-derives each sample with an independent parser (`csv` module and
  `Decimal`) under the same missing-value policy, then compares it with the
  sample byte for byte.
- Checks the index fields, the skip and gage counts, and min/max against the
  stored float32 values.
- Rejects any of the following:
  - a non-finite or negative value;
  - a sample with fewer than 20 distinct values or a single gage;
  - unexpected files;
  - totals that differ from `manifest.toml`;
  - primary output below the floors (10,000 values / 100 KB, median 1,000
    values) or above 1 GB.

## Homogeneity and width

- One quantity, one unit (cfs), one agency, one reporting convention: about
  three significant figures. Small peaks therefore carry decimals (0.13,
  41.3), and large peaks are rounded integers (12300, 1160000).
- Values span 0 to 2.47 million cfs (Arkansas River max in the 2026-12-20
  retrieval), so u16 and binary16 cannot hold
  them, and the decimals rule out u32. float32 stores the published value to
  within float32 rounding of the decimal text.
- Each sample is a sequence of per-gage blocks, each holding about 30
  heavy-tailed annual extremes that span several decades of magnitude across
  gages.

## Scope and realized counts (retrieval 2026-12-20)

- 52 samples, 828,032 float32 values from 28,588 gages, 3,312,128 bytes of primary output, from
  42.2 MB of RDB (52 files plus the rights page).
- Per-state kept values: median 14,825.5; largest CA 58,009 (2,126 gages),
  TX 37,191, CO 32,032; smallest DC 199 (6 gages), RI 1,808, DE 1,878,
  PR 4,180. DC is the only jurisdiction below 1,000 values.
- Missing-value skips: 41,135 blank `peak_va` rows in total (LA alone 17,605,
  where most published peaks are gage-height-only), and 268 non-USGS rows
  (TX 206 USARS, CA 56, AZ 6).
- Each sample has at least 20 distinct values (DC has the fewest gages; every
  other state has hundreds to thousands of distinct values).
- This is the whole published population, not a sized-to-floor subset.
- The realized per-state counts are in `filtered/<id>/state_counts.tsv`,
  `samples.jsonl` and the build log.

## Novelty

- No local recipe, registry entry or ledger entry uses `nwis/peak` or
  `peak_va`.
- The existing USGS streamflow recipes (`usgs_nwis_streamflow_daily`,
  `usgs_daily_values_large`) hold daily-mean discharge at 64 bits, from
  waterservices/dv. `usgs_waterdata_iv_gage_height_centift_i16` holds
  15-minute stage at 16 bits.
- This recipe is a different statistical process (one annual maximum per
  gage-year, extreme-value distributed, with historic peaks) at a width where
  the corpus has no observed-discharge family.
- The scout's Strict v2 feature pre-screen on CO/TX/PA found the nearest
  32-bit family at fdist 0.235. The clone threshold is 0.15.
