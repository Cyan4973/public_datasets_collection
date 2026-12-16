# TII weigh-in-motion axle load and spacing uint16 development

## Outcome

Accepted `tii_wim2014_hgv_axle_load_spacing_u16`. It comes from Transport Infrastructure Ireland's one-off 2014/2015 per-vehicle weigh-in-motion (WIM) study, published on data.gov.ie. The recipe uses the publisher's "Gross Vehicle Weight over 3,500 kg" product.

This is the first weigh-in-motion or road axle-load material in the local corpus or downstream. It emits two separate native integer series:
- per-axle loads in kg;
- inter-axle spacings in mm.

Strict v2 measures both series STRONG.

Repair cycle 1 added a spacing-calibration fault rule. It drops 22 station-days whose axle spacings were scaled by about ×0.73 because of a sensor fault.

## Source and rights

- Portal: <https://data.gov.ie/dataset/wim-data-2014>, CKAN package `wim-data-2014`, organisation `transport-infrastructure-ireland`.
- Archive: `https://data.tii.ie/Datasets/WimSensors/wim-2014-gvw-over-3500.zip`
  - 89,256,952 bytes
  - MD5 `b00bd6d7a19beaa6e91b964d497a1680` (the S3 ETag)
  - SHA-256 `d4f418a4148ba4fa0a850cb22b54cd64f1da4ea6569a31cd63ba133e4de8b50c`
  - four deflated Redshift UNLOAD members, each with pinned sizes and CRC32
- Site list: `wim-traffic-counters.dat`, 1,248 bytes, MD5 `3d9dc200eb03532e5ce67efb50ac5756`. It is used only to validate site numbers. One alias is accepted: rows say 20723, the list says 200723 (N07 Kilteel).
- License: CC BY 4.0. The CKAN `license_id` is `CC-BY-4.0`, and the package resources list this exact zip. I confirmed this live on 2026-12-16, and `download.sh` re-checks it on every run.
- Personal data: none. Rows carry no plates, images or vehicle identifiers.

## Shape and conversion

Each source row is one weighed vehicle with 50 tab-separated fields: MATLAB UTC datenum, GVW, length, axle count *n*, lane, wheelbase, then 20 (load, spacing-to-next) pairs, class and site.

For each valid row:
- the first *n* load fields go to the load series;
- the first *n*−1 spacing fields go to the spacing series;
- values are written unchanged as little-endian uint16.

Row rules, identical in build and verify:
- 50 fields;
- datenum inside the study window;
- 2 ≤ *n* ≤ 20;
- the spacing after the last axle and all unused pairs are 0;
- no zero values;
- every value ≤ 65535;
- the sum of loads equals GVW.

All 4,090,630 rows pass.

A sample is one station-day: all vehicles of one site during one UTC day, sorted by (datenum, archive position), with axles front to rear. A single vehicle has only 2–9 values. Day-cut event logs have accepted precedent: `awsbc_eth_tx_eip1559_fee_bids_wei_i64`, `azure_functions_blob2020_blob_bytes_u32`, and the seismometer UTC-day recipes.

Station-days are dropped in three cases:
- fewer than 1,000 spacings (partial or outage days);
- one value above 50% of a series, or fewer than 20 distinct values (no day hit this);
- the spacing-calibration fault rule: for any (site, lane, day) with at least 20 five-axle vehicles, the median steer-to-drive spacing lies outside 3,420–4,180 mm.

## Accepted output

- Vehicle rows parsed: 4,090,630; malformed: 0
- Station-days seen: 1,883
  - dropped under 1,000 spacings: 437
  - dropped by the spacing-calibration fault rule: 22 (site 1015 2014-07-07..10 and 07-12..25; site 1037 2014-01-02/03/06/07)
  - kept: 1,424 from 6 sites, UTC dates 2014-01-01..2014-12-30

| series | samples | values | bytes | sample bytes min / median / max |
|---|---|---|---|---|
| `tii_wim_hgv_axle_load_kg_u16` | 1,424 | 15,421,992 | 30,843,984 | 2,768 / 23,879 / 67,130 |
| `tii_wim_hgv_axle_spacing_mm_u16` | 1,424 | 11,471,391 | 22,942,782 | 2,020 / 17,851 / 50,150 |

- Total primary output: 53,786,766 bytes in 2,848 samples.
- Strict v2:
  - loads: best_bf 2.186, top op `tokenize_numeric_sorted`, nearest `tr_train:air_pm10` at fdist 0.4807;
  - spacings: best_bf 2.906, top op `divide_by_gcd`, nearest `tr_train:sao_IS_sharded` at fdist 0.4525;
  - no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I re-ran it myself. Exit 0. Its separate bytes-level parser re-derives all 2,848 samples byte for byte and reports `station_days_dropped_spacing_calibration_fault=22`.
- **Bytes:** I unpacked all samples with `struct '<H'`.
  - Every load is a multiple of 10 kg; every spacing is a multiple of 50 mm.
  - Loads are 20..25,500 kg; spacings are 400..12,000 mm. Both use the high byte, so u16 is the honest width.
  - Distinct values per sample: at least 139 for loads, at least 102 for spacings.
  - Most frequent value per sample: at most 3.6% for loads, at most 32.6% for spacings (the real 1,300 mm tandem peak).
  - All 2,848 sha256 values are distinct.
- **Residual spacing faults:** none. My own archive parse:
  - every kept lane-day with at least 20 five-axle vehicles has a steer-to-drive median of 3,650–3,950 mm (2,706 lane-days);
  - the faulty 900–1,000 mm tandem band is at most 2% of any kept spacing sample;
  - the only out-of-band lane-days are two 5-vehicle days on 1037's barely used lane 1.
- **Residual load drift (known, not blocking):** compared with their ±7-day neighbours, the daily 5-axle steer-load medians are:
  - 0.85–1.12 on 1,420 of 1,424 days (1st–99th percentile 0.93–1.08);
  - higher on four site-1015 days: 03-18 at 1.15, 03-19 at 1.22, 07-26 at 1.27 and 07-27 at 1.29. The last two follow the spacing-fault window directly.

  These stay in kg on the 10 kg grid and inside the usual accuracy limits of WIM axle loads. No clean gap separates them from normal drift. The README's "monthly ±10–20%" statement holds at monthly granularity.
- **Rights:** CKAN `package_show` fetched live; license_id CC-BY-4.0, publisher TII, the exact zip listed as a resource.
- **Novelty:** `novelty.py` shows no URL match; the term hits are only substrings. The type, instrument and archive queries return 0/0/0.
- **Cosmetic, not blocking:**
  - The manifest summary says "about 4.4M" rows; the actual count is 4,090,630.
  - The wheelbase note says "+1 mm"; the actual offset is +1, +2 or +3 mm. Wheelbase is not emitted.
  - The `tii_wim.py` docstring lists a `verify` subcommand that does not exist.
