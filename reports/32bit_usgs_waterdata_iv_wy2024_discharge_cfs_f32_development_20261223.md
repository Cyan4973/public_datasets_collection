# USGS Water Data instantaneous 15-minute discharge (WY2024) float32 development

## Outcome

Accepted `usgs_waterdata_iv_wy2024_discharge_cfs_f32`. Each sample is one USGS stream gage's complete Approved water-year-2024 record of instantaneous discharge, sampled every 15 minutes. The quantity is parameter `00060`, statistic `00011`, computation Instantaneous, period Points, Primary series. Values are stored as little-endian IEEE-754 float32 in ft^3/s.

The family is distinct from these accepted hydrology families:
- `usgs_nwis_streamflow_daily` and `usgs_daily_values_large`: daily means, float64;
- `hubeau_hydrometrie_qmnj_daily_mean_discharge_ls_u32`: French daily means;
- `usgs_nwis_annual_peak_streamflow_cfs_f32`: one peak per site-year;
- `usgs_waterdata_iv_gage_height_centift_i16`: 15-minute stage (parameter `00065`), WY2023, int16.

Discharge is computed from stage through each gage's rating curve, so it is related to the gage-height family at the source. The two families share no time series objects or water year.

River discharge station series are already in the corpus, so the novelty is new content in a known modality: the 15-minute instantaneous cadence. The 15-minute data is piecewise-constant and run-heavy and sits on a lattice that scales with magnitude. Daily means are smooth.

## Source and rights

- API: `https://api.waterdata.usgs.gov/ogcapi/v1/collections/continuous/items`. The data is fetched keyless and anonymously as gzip CSV, one request per pinned site and series, with at least 5 s between requests and backoff on HTTP 429/5xx.
- Discovery was a one-time run on 2026-12-23 (`discover.sh`) over the `time-series-metadata` and `monitoring-locations` collections. It found 8,618 eligible `ST` stream sites with a single Primary 00060 Instantaneous/Points ft^3/s series covering WY2024. 1,400 evenly spaced sites in station-number order are pinned in `sites.tsv` with their `time_series_id`.
- License: U.S. Government public domain. `download.sh` checks the USGS Copyrights and Credits page for the sentence "USGS-authored or produced data and information are considered to be in the U.S. Public Domain."

## Shape and conversion

- Natural record: one site-water-year, UTC window 2023-10-01T00:00Z to 2024-09-30T23:59:59Z, at most 35,136 values. Values are in time order and gaps are not filled.
- Kept rows: `approval_status == Approved` with a non-empty value. Provisional rows are dropped. Values carrying qualifiers are kept, and the qualifiers are only logged.
- A site is rejected for any of these: 50,000 rows or more than 35,136 rows (5-minute series), fewer than 1,000 Approved values, a cadence that is not uniform 15-minute, any negative value, a float32 round-trip failure, fewer than 20 distinct values, one value at 80% or more of points, or a semidiurnal tidal signature.
- Conversion: decimal text goes through `struct '<f'`. Integers below 2^24 must be stored exactly. Other values must come back as the same decimal when rounded to their 6 or fewer significant digits.

## Accepted output

| decision | sites |
|---|---|
| accepted | 1,057 |
| finer_than_15min | 196 |
| not_uniform_15min | 71 |
| too_few_approved | 28 |
| negative_value | 21 |
| dominant_fill_value | 16 |
| degenerate | 7 |
| no_data_empty | 4 |
| tidal_signature / f32_roundtrip_failure | 0 / 0 |

- 1,057 samples, 34,406,114 float32 values, 137,624,456 bytes.
- Downloaded: 149,968,101 bytes of gzip CSV, 1,396 valid responses, 13,416 s.
- Values per sample: minimum 2,702, median 34,553, maximum 35,136.
- Value range 0 to 327,000 ft^3/s.
- Qualifiers on kept values (logged only): 33,608,724 unqualified, 335,180 ESTIMATED, 287,495 REVISED, 26,920 ICE, 35,075 REGULATED (one site), 35,096 DISCONTINUED,ESTIMATED (one site).
- Strict v2: OK. Nearest is `nd:appl_visibility` at fdist 0.390 (d_bf 0.23, c_top3 0.24). best_bf 14.38, top operation `zl.range_pack`, gap_pct 11.52. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py` reports PASS with no warnings.
- I ran `verify.sh` myself and it passed in 85 s. It re-derives every sample with an independent parser and requires byte-identical samples and matching decision counts.
- `build.sh` reads only the local inventory and the gzip CSVs, after a sha256 check.
- Bytes, all 1,057 samples decoded with `struct`:
  - 51.2% of values are integers, 1.8% are zero, 0.12% exceed 65,535. Float32 exponents run from 2^-7 to 2^18, so the 32-bit container is honest: binary16 cannot hold the range or the precision.
  - No two samples share a sha256.
  - Distinct values per sample: median 1,102, minimum 23.
  - Top-value share: median 1.9%, maximum 74% (an intermittent California stream).
- Six random raw CSVs, parsed with the `csv` module, match their samples value for value. The source text has 0 to 2 decimals and at most 3 significant digits.
- Edge samples I inspected all look like natural gage records: the Missouri mainstem, a Texas trickle (0 to 0.24 cfs), the shortest storm hydrograph, one REGULATED site and one fully estimated site.
- Rights: I read the stored copyright page and it contains the public-domain sentence. There are no credentials in any script and no personal data.
- Novelty: `novelty.py`, run through a scratch wrapper around an unrelated URL-parse bug, plus a manual check of downstream families. All downstream USGS discharge families are daily (`usgs_streamflow_f64`, `usgs_streamflow_cfs_f64`). The only other 15-minute discharge material is the legacy, unregistered one-site 30-day f64 draft `staging/usgs_water_current`.
- Small inconsistency, not a blocker: the manifest's `measurement_type = "streamflow_discharge"` differs from the vocabulary term `streamflow_stage` that the related families use.
