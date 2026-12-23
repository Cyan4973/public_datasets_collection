# USGS Water Data IV river turbidity uint16 development

## Outcome

Accepted `usgs_waterdata_iv_turbidity_decifnu_u16` on first review, with no repair cycle.

The recipe collects in-situ river turbidity (USGS parameter `63680`, Formazin Nephelometric Units, ISO 7027 near-infrared 90-degree optical sondes). Values are the Approved 15-minute instantaneous readings for water year 2023 from the modernized Water Data OGC API `continuous` collection. They are stored as uint16 counts of 0.1 FNU.

Turbidity is a quantity new to the corpus (`new_quantity`):
- It appears in no local recipe, registry row or downstream family.
- The nearest local USGS water-quality recipes are daily float64 means of dissolved oxygen, pH, specific conductance and water temperature.
- It is the third recipe on this endpoint, after gage height (`00065`, WY2023, int16) and discharge (`00060`, WY2024, float32). Those are different parameters, sensors and data objects.

## Source and rights

- API: `https://api.waterdata.usgs.gov/ogcapi/v1/collections/continuous/items`. Each request is one keyless CSV GET per pinned site and `time_series_id`:
  - `parameter_code=63680`, `time=2022-10-01T00:00:00Z/2023-09-30T23:59:59Z`;
  - `properties=time,value,approval_status,qualifier`, `skipGeometry=true`, `limit=50000`;
  - requests start at least 5 s apart, and HTTP 429/5xx is retried with backoff.
- Site discovery ran once on 2026-12-23 against `time-series-metadata` and `monitoring-locations`; the result is pinned in `sites.tsv`.
  - The query returned 1,858 Instantaneous Primary 63680 series at 1,539 locations.
  - Filters: statistic `00011`, `Points`, unit `_FNU`, no sublocation, record covering WY2023, exactly one qualifying series per site. That leaves 614 sites; 6 two-series sites were dropped.
  - Keeping site type `ST` leaves 540 sites, all pinned with no subsampling.
- Downloads: 513 non-empty gzip CSV responses plus 27 deterministic empty responses, 55,345,107 bytes stored. Every response's SHA-256 is in `download_inventory.json`.
- License: U.S. Government public domain. The USGS copyrights page states "USGS-authored or produced data and information are considered to be in the U.S. Public Domain." `download.sh` fetches the page and fails if that sentence is missing. No credentials are used.

## Shape and conversion

Each natural record is one stream site's Approved WY2023 15-minute turbidity series.

Rows are sorted by UTC time, and only Approved non-empty values are kept. Gaps are not filled. The value text becomes `Decimal(value) * 10`, which must be an exact integer, packed as little-endian uint16.

USGS publishes turbidity to 3 significant figures: 0.1 FNU below 100, 1 FNU from 100 to 999, and 10 FNU from 1,000. The build checks every value against this lattice. A site is dropped whole if any of these hold:
- 50,000 or more rows, or more than 35,040 rows;
- fewer than 1,000 Approved values;
- fewer than 95% of steps at exactly 900 s, or more than 1% of steps off the 900 s grid;
- any non-numeric or negative value;
- any value finer than 0.1 FNU, above 6,553.5 FNU, or off the lattice;
- fewer than 20 distinct values;
- one value at 80% or more of points;
- a semidiurnal tidal signature (exact-integer lag-50/lag-25 step test).

Qualifiers (LESSTHAN, GREATERTHAN, FORCEINTERPOLATION and others) are kept at their published values and logged per site. They are not emitted as series.

## Accepted output

- Pinned sites: 540. Decisions:
  - accepted: 386
  - not_uniform_15min: 73
  - finer_than_15min: 48
  - no_data_empty: 27
  - too_few_approved: 4
  - negative_value: 2
- Primary samples: 386, across 38 US states plus one USGS site listed under British Columbia.
- Primary values: 11,067,382 uint16.
- Primary bytes: 22,134,764.
- Sample size: minimum 2,642, median 31,883, maximum 35,013 values.
- Distinct codes per sample: minimum 58, median 920.
- Value range: 0 to 43,500 deci-FNU (0 to 4,350 FNU). 24 samples contain published `0.0`, and 93 samples reach 1,000 FNU or more.
- Steps: 20.9% zero, 22.8% ±1, 12.0% ±2. 84.5% of values are below 256.
- Kept qualifiers: 1.6% of values carry any tag, mostly LESSTHAN 65,317, REVISED 63,081 and URBAN 25,324.
- Strict v2: OK. Best ratio 3.621 via `zl.sparse_num`, gap -1.95%. Nearest family is `tr_ood:bbbc039_microscopy_u16` (fdist 0.3172, d_bf 0.357). No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Mechanics and reproducibility.** `gate.py` passes with no warnings. I ran `verify.sh` myself and it passed: an independent re-derivation reproduced all 386 samples byte for byte, with the same decision counts as the build. `build.sh` reads only local files, each checked against its pinned SHA-256.
- **Bytes.** I decoded every sample with `struct '<H'`. My own stdlib parse of the raw CSV matched the `.bin` exactly for three sites:
  - USGS-02203831 (Georgia, a few-FNU baseline with peaks to 1,070 FNU);
  - USGS-09180500 (Utah, median 130 FNU, values at or above 1,000 FNU on the 10 FNU lattice);
  - USGS-12147470 (Washington, clear water, 48% `0.0`).

  No sample SHA-256 is duplicated and no 200-value prefixes are identical. Codes reach 43,500, so 16 bits is the honest width.
- **Censoring (tolerated, documented).** Flat runs come from published censoring and stay below the 80% fill cut:
  - LESSTHAN floors: 62% at USGS-01478100 and 59% at USGS-10129900, both at code 3 (0.3 FNU).
  - GREATERTHAN ceiling runs at 4,000 FNU: 21% at USGS-09153270 and 16% at USGS-09095300.

  These are natural features of the published record.
- **Probes.**
  - USGS-05406469, one of the 27 empty-response sites, has no WY2023 rows even without the `time_series_id` pin; its data begins 2023-12-25 at 5-minute cadence. The empty responses are genuine.
  - USGS-09153270 has exactly 20,000 rows, a suspicious round number. The API returns nothing after its last row (2023-06-01 01:30), so the series is not truncated.
- **Rights.** I read the public-domain sentence in the downloaded USGS page. A credential grep over all scripts is clean.
- **Novelty.** `novelty.py --url` crashes on an existing recipe's URL ("Invalid IPv6 URL", the same tool bug noted in the gage-height review), so I ran it through a /tmp wrapper that skips unparsable URLs.
  - URL matches are limited to the gage-height and discharge recipes.
  - The terms `turbidity`, `63680`, `FNU` and `nephelometric` match nothing in recipes, the registry or downstream.
  - The `--type` and `--instrument` lookups return 0 matches.
- **README defect (tolerated).** "Realized output" says codes range from 1 to 43,500. The realized minimum is 0: 24 samples contain genuine Approved `0.0` values, which the build correctly keeps. The data and manifest are unaffected; the correct range is recorded above. I judged this not worth a repair cycle.
- **Caveats carried from the recipe.** Water years use UTC boundaries. 121 sites with 5-, 10- or 30-minute or clock-offset cadence are dropped rather than resampled. The 6 sites with two qualifying series are excluded.
