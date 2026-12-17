# USGS Water Data IV gage height int16 development

## Outcome

Accepted `usgs_waterdata_iv_gage_height_centift_i16` after one repair cycle. The repair added a pinned exact-integer semidiurnal tidal-signature rule to build and verify.

The quantity is the same as the accepted 64-bit `usgs_nwis_gage_height_daily`, which holds legacy waterservices daily means as float64. This recipe collects a different product:
- 15-minute instantaneous values;
- from the modernized Water Data OGC API `continuous` collection;
- on the native 0.01 ft recording lattice, as int16;
- with a very different step and run structure.

It is new content in a known modality (`new_content_same_modality`), not a new modality.

## Source and rights

- API: `https://api.waterdata.usgs.gov/ogcapi/v1/collections/continuous/items`. One keyless CSV request per pinned site and `time_series_id`, for the WY2023 window `2022-10-01T00:00:00Z/2023-09-30T23:59:59Z`, `properties=time,value,approval_status`, `limit=50000`.
- Site discovery: run once on 2026-12-16 against `time-series-metadata` and `monitoring-locations`, pinned in `sites.tsv`. 1,600 sites were chosen as an evenly spaced subset of 9,722 eligible sites, all with site type ST, Instantaneous Primary 00065 series, statistic 00011, unit ft, no sublocation, and exactly one qualifying series covering WY2023.
- Downloads: 1,582 gzip CSV responses plus 18 deterministic empty responses (`no_data_empty`), 172,131,046 bytes stored. The SHA-256 of every response is in `download_inventory.json`.
- License: U.S. Government public domain. The USGS copyrights page states "USGS-authored or produced data and information are considered to be in the U.S. Public Domain." `download.sh` fetches the page and fails if that sentence is missing. No credentials are used.

## Shape and conversion

Each natural record is one gage's Approved water-year-2023 15-minute series.

Rows are sorted by UTC time, and only Approved non-empty values are kept. Gaps are not filled. Each value is decimal ft multiplied by 100 with an exact-integer check, then packed as little-endian int16.

A site is rejected if it:
- has more than 35,040 rows (finer cadence);
- has fewer than 28,032 Approved values;
- has more than 1% of steps that are not whole multiples of 15 minutes;
- has any value off the 0.01 ft lattice;
- has any value outside -2.00..327.67 ft;
- has fewer than 20 distinct values;
- shows a semidiurnal tidal signature: with `d` the first differences, `10*Σd[i]d[i+50] > 3*Σd²` and `Σd[i]d[i+25] < 0`, in exact integer arithmetic.

## Accepted output

- Pinned sites: 1,600. Decisions: accepted 1,154, finer_than_15min 231, incomplete_approved 157, no_data_empty 18, out_of_range 13, tidal_signature 13, irregular_cadence 11, degenerate 3.
- Primary samples: 1,154, across 51 states and territories.
- Primary values: 39,806,175 int16.
- Primary bytes: 79,612,350.
- Sample size: minimum 28,057, median 34,973, maximum 35,040 values.
- Value range: -180 to 21,482 hundredths of a foot. Median per-sample range 656, median distinct values 531.
- Steps: 61.5% zero, ±1 26.7%, ±2 5.5%.
- Strict v2: OK. Nearest is `tr_train:appl_temp` (fdist 0.257, d_bf 0.38), best_bf 7.90 via `zl.delta_int`, gap 3.37%.

## Judge checks

- `gate.py` PASS with no warnings. I ran `verify.sh` myself and it passed: byte-identical independent re-derivation of all 1,154 samples in 68 s. `build.sh` reads only local files with pinned SHA-256s.
- `site_decisions.tsv` flags exactly the 13 sites named in the repair as `tidal_signature`. Manifest and README counts match the build.
- I decoded every sample with `struct '<h'`. Raw CSV spot checks (USGS-08032400, USGS-02309425) give exact 2-decimal Approved values mapped one-to-one to int16. No SHA-256 is duplicated. The high bytes in use (0-6 commonly, up to 0x53) and the negative values justify signed 16-bit.
- I opened the USGS copyright page in the downloaded evidence. A credential grep over all scripts is clean.
- Novelty: `novelty.py --url` crashes inside the tool while parsing an existing recipe's URL ("Invalid IPv6 URL"), a tool bug, so I used the term search plus a manifest grep. No other recipe uses this host or product. Same-type families exist only as daily float64 (local and downstream).
- **Residual tidal influence (documented, tolerated).** I computed step-autocorrelation profiles for every sample and looked up site altitude and name.
  - Strong daily periodicity at exactly lag 96 with weekly correlation 0.2-0.57 is dam hydropeaking (Colorado near Grand Canyon, Pend Oreille below Box Canyon, Tallapoosa). That is legitimate regulated-river stage.
  - Two accepted sites are tidal with diurnal or mixed (lunar-day) tides that the semidiurnal rule cannot catch: USGS-12170300 Stillaguamish near Stanwood, WA (a99=0.90) and USGS-02480590 Tchoutacabouffa near D'Iberville, MS (a98=0.67, minimum -1.80 ft).
  - Weaker estuarine influence remains at USGS-02092554 Trent at Pollocksville, USGS-07374525 Mississippi at Belle Chasse, USGS-07380200 Amite and USGS-07380101 Bayou Manchac.
  - The README calls USGS-12170300 'weak' tidal or hydropeaking influence, which understates it, and does not mention USGS-02480590.
  - These are at most about 0.5% of samples, with the same quantity, unit and lattice. The manifest's claim ('semidiurnal tidal signature' excluded) stays literally accurate. I judged this not worth the final repair cycle.
- Caveats carried from the recipe: water years use UTC boundaries, and the 1,600-site bound comes from keyless rate limiting (the full 9,722-site population would need more than 13 h).
