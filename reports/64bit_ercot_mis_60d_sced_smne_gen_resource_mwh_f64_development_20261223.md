# ERCOT 60-Day SCED SMNE generation-resource energy float64 development

## Outcome

Accepted `ercot_mis_60d_sced_smne_gen_resource_mwh_f64`. Each sample is one ERCOT operating day: the Settlement Metered Net Energy (SMNE, MWh per 15-minute settlement interval) of every generation resource. It is decoded from the `60d_SCED_SMNE_GEN_RES` member of that day's 60-Day SCED Disclosure zip.

No other accepted recipe uses an ERCOT MIS source. The only other ERCOT-tagged recipe, `arpae_perform_ercot_dayahead_wind_quantile_forecasts_f64`, holds NREL wind-power forecast model output from AWS. It contains no ERCOT settlement data.

## Source and rights

- Source: ERCOT Market Information System, 60-Day SCED Disclosure Reports (NP3-965-ER, report type 13052).
  - Listing: `IceDocListJsonWS?reportTypeId=13052`.
  - Files: `mirDownload?doclookupId=<DocID>`, anonymous HTTPS.
- Selection: listing of 2026-12-23, 1,004 regular daily docs (FriendlyName `60_Day_SCED_Disclosure`).
  - Kept indices `round(i*1003/63)`, i = 0..63, a rule that never looks at file size.
  - Corrections and multi-day SUPPLEMENTAL zips are excluded.
- Pinning: `days.tsv` pins DocID, ContentSize and ConstructedName for each day.
  - SHA-256 is pinned in advance for 2 zips. The other 62 are recorded on first fetch in `SHA256SUMS`, because the listing exposes no checksum.
- Downloaded bytes: 1,639,819,765 (64 zips).
- License: ERCOT website Terms of Use, item 5 (custom grant, `LicenseRef-ERCOT-Website-Terms`):
  > raw data provided in public portions of this website may be used, reproduced, and redistributed in compilations, charts, and analyses without maintaining such notices.
  - Item 6 forbids use that degrades site performance, so downloads are sequential with a pause.
  - The documents are SecurityStatus P. No credentials are used.

## Shape and conversion

- Natural record: one operating day's SMNE CSV member, with columns Interval Time, Interval Number, Resource Code, Interval Value.
- Conversion: `float()` on the decimal 'Interval Value' text, packed `<d` in published row order.
  - The order is interval-major, then Resource Code in ascending code-point order.
  - Nothing is re-sorted, and no other column or member is emitted.
- Validation (fatal per day, no substitution):
  - header, 4 fields per row, a single operating date, publish lag 55-65 days;
  - a contiguous DST-aware interval lattice (92/96/100);
  - no duplicate resource within an interval;
  - plain finite decimals only;
  - zero fraction below 0.80 and at least 1,000 distinct values.
- Width: values carry 6 decimals plus publisher rounding artifacts with up to 10 fractional digits (e.g. `9.2404019999`). Under 0.05% of nonzero values are float32-exact, so float64 is the native width.
- Resource list change at RTC+B (2025-12-05):
  - Before it (43 samples), about 300 battery generation-side resources appear, roughly 16% of rows, mostly zero or tiny values.
  - After it (21 samples), they are in the separate ESR member.
  - Unit, lattice, range, header and meaning are unchanged. The change is documented, and `operating_date` in the index allows a split.

## Accepted output

- Primary samples: 64 (43 before RTC+B, 21 after).
- Primary values: 10,197,888 (6,966,336 before, 3,231,552 after).
- Primary bytes: 81,583,104.
- Sample size: 146,688 values minimum, 155,424 median, 180,096 maximum.
- Shape: resources per day 1,528-1,876, every day rectangular with 96 intervals. No DST days were selected.
- Zero fraction: 0.526-0.675 per day, 0.587 overall. No negatives.
- Daily maxima: 288.5-330.1 MWh.
- Aggregate decoded SHA-256 (samples in index order): `6ab3dcb417460b53305b73e4027f57b264b074b1c7ca169f6512bbd722544410`.
- Strict v2: OK.
  - best_bf 3.719, top op `zl.tokenize_numeric_sorted`, gap_pct 18.16.
  - Nearest family `cdaweb_twins2_ena_imager_l1_flux_image_f64`: fdist 0.222, d_bf 0.114, c_top3 0.189.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** the judge re-ran `verify.sh` (verify_ok, 64/10,197,888/81,583,104). It runs the second csv-free parser with an exact byte match and checks the zips against `days.tsv` and `SHA256SUMS`.
- **Bytes:** decoded 7 samples across both periods with `struct`.
  - Checked quantiles, fractional-digit histograms, float32 round-trip fraction (0.01-0.04%), integer fraction (0) and bit patterns.
  - Per-resource streams: none hold a constant nonzero value; 343-830 per day are all zero.
- **Resource list change:** diffed the 2025-11-23 and 2025-12-10 raw members.
  - 306 codes are gone (275 with storage-like names) and 5 are new.
  - Measured the dropped group's share and distribution.
- **No network in build:** `build.sh` and `smne.py` have no network calls, and no script contains credentials.
- **License:** fetched `https://www.ercot.com/help/terms` and confirmed the item 5 wording and the item 1 definition of "this website", which includes reports and data.
- **Novelty:** `novelty.py --url` crashes on another recipe's URL (Invalid IPv6 URL).
  - Instead ran `--terms` and `--type/--instrument/--archive` (0 hits), and grepped `datasets/*/manifest.toml`, `attempts/dataset_status.tsv` and `pipeline/candidates.tsv` for ERCOT.
  - Checked the downstream `transformer/source_data/le-u64` list: it has only the PERFORM wind forecast mirror.
- **Known weakness:** MIS retention is rolling, so pinned DocIDs will expire. `download.sh` detects the 105-byte 'NO Results' body and fails with instructions to re-resolve via `discover.sh`.
