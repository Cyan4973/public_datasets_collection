# Low Carbon London smart-meter half-hourly household energy, uint16 development

## Outcome

Accepted `london_lcl_smart_meter_halfhourly_wh_u16`. The source is UK Power Networks' Low Carbon London (LCL) smart-meter trial, published on the London Datastore. The recipe contains every usable household on the standard flat-rate tariff (Std). Each household becomes one sample: a little-endian uint16 series of half-hourly whole-house energy in integer watt-hours (Wh), in DateTime order.

Electricity load is a known modality, both locally and downstream. The local corpus has:
- `household_power_uci`: one house, minute kW;
- `ceda_ukdale_iam_appliance_power_u16`: 6-s appliance W;
- `electricity_load_diagrams_uci`: 15-min kW.

Downstream le-u16 has `power_global_active`.

This recipe adds a new source, at a different cadence and scale. It holds billing-interval (30-min) energy integrals of about 4.4k homes on the native 0.001 kWh register lattice. Strict v2 measured it OK. Its nearest family is `tr_ood:eobs_acc_raw_xyz_u16` (fdist 0.2605, d_bf 0.123, c_top3 0.126); best_bf is 2.13 and gap_pct is −1.71.

## Source and rights

- **Dataset:** "SmartMeter Energy Consumption Data in London Households", London Datastore, published by UK Power Networks.
- **File fetched:** `Partitioned LCL Data.zip`, the only data file fetched.
  - URL: <https://data.london.gov.uk/download/vqm0d/04feba67-f1a3-4563-98d0-f3071e3d56d1/Partitioned%20LCL%20Data.zip>
  - Size: 795,722,689 B.
  - ETag `"f3e020799f8feae94a2d9036dfae3331-152"`, Last-Modified 2025-10-21.
  - SHA-256 `149a6a9c43c622fd0a14b7d11be055665317d3018d9fb7e1043bd51420bfaea5`, pinned.
- **Members:** 168 DEFLATE CSV members, `Small LCL Data/LCL-June2015v2_<0..167>.csv`, with 8,542,826,421 B of text. Each member's CRC32, sizes and offset are pinned in `members.tsv`.
- **Not fetched:** the single-CSV `LCL-FullData.zip`, which holds the same rows, and `Tariffs.xlsx`.
- **Licence: CC BY 4.0.**
  - The dataset page's schema.org JSON-LD declares `license: https://creativecommons.org/licenses/by/4.0/` with creator UK Power Networks.
  - Its distribution list contains the exact partitioned ZIP.
  - The page's Licence panel reads "Creative Commons Attribution".
  - `download.sh` re-checks the JSON-LD on every run.
- **Privacy:** households appear only as pseudonymous `MACnnnnnn` ids. No addresses or demographics are present.

## Shape and conversion

- **Natural record:** one household's half-hourly consumption series.
  - Rows are sorted by LCLid, and a household's run may cross a member boundary.
  - Contiguity is enforced: an LCLid that reappears is fatal.
- **Values:** `KWH/hh (per half hour)` is parsed as text, never as float.
  - **Plain decimals (0–3 decimals):** `Wh = int*1000 + first three fraction digits`.
  - **Seven-decimal rows:** 1,015,466 rows (0.6 %, all ≥ 1 kWh, mixed with ordinary readings).
    - Each is exactly `'%.7f' % float32(k/1000)`, e.g. `1.0089999` = float32(1.009).
    - They are accepted only when the rendering matches, giving `Wh = k`. Recovery is exact because float32 spacing is below 4e-6.
    - Every such row matches, and 0 rows are rejected.
- **Nulls:** the only Nulls (5,560) are one off-grid marker row per household (e.g. `12:37:27`). They are skipped and counted. An off-grid row carrying a value would be fatal.
- **Duplicate timestamps:** 92,215 duplicate rows in Std households are dropped. They are monthly export-block boundary pairs at 00:00, and none carries a different value. There are 0 out-of-order rows, and gaps are not filled.
- **Selection:** only households whose rows are all `Std` are kept (4,443 Std, 1,123 ToU, 0 mixed). The dToU group was put on a dynamic tariff in 2013, a different behavioural regime. Also excluded:
  - 5 empty households;
  - 1 constant household;
  - 6 households where one value fills ≥ 80 % of readings (191,237 values).

## Accepted output

| Measure | Value |
|---|---|
| Series | `lcl_std_household_halfhourly_wh_u16` (primary, native_numeric, uint16 LE) |
| Samples | 4,431 |
| Values | 133,829,648 |
| Bytes | 267,659,296 |
| Values per sample | min 359, median 31,112, max 39,724 |
| Value range | 0 to 10,761 Wh |
| Per-sample mode share | median 0.014, p99 0.29, max 0.78 |
| Rows scanned | 167,932,474 (134,148,703 in Std households) |
| Rejected rows | 0 |

Decimals histogram over value rows:

| Decimals | Rows |
|---|---|
| 0 | 2,014,584 |
| 1 | 1,286,242 |
| 2 | 15,152,363 |
| 3 | 148,458,259 |
| 7 | 1,015,466 |

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** the judge ran `verify.sh` (exit 0). It is independent of the build code: raw-zlib inflation at pinned offsets, a csv-module parse and Decimal value checks, then a full byte comparison and tally checks.
- **Build:** `build.sh` reads only the local, size-checked ZIP.
- **Bytes:**
  - Eight random samples show base loads of 20–100 Wh/hh and peaks of 1–4 kWh/hh. Lag-48 autocorrelation is 0.14–0.58, the expected daily cycle.
  - There are no duplicate SHA-256s and no repeated 2,000-value prefixes.
  - On a 1/20 pooled subsample, the most common value (0 Wh) has a share of 0.82 %.
- **Independent re-derivation:** a judge-written Fraction parser on member 0 reproduced MAC000002 and MAC000003 byte for byte, including 1,486 float32-rendered rows. The raw duplicates were confirmed to be identical-value monthly 00:00 pairs. MAC000002's time deltas are near-regular (24,134×1, 4×2, 1×49 half-hours).
- **Rights:** the stored dataset page's JSON-LD was parsed. It shows the licence, the creator and the exact distribution URL. The download log shows the licence, probe (HTTP 206, `bytes 0-0/795722689`) and SHA checks all ok.
- **Novelty:**
  - `novelty.py --terms` found no matches outside this candidate.
  - `--type energy_load_series` lists four families, none with the same instrument line or archive.
  - `novelty.py --url` crashes in the tool (a bracketed URL in some recipe), so the host was checked with a grep over `datasets/`, `attempts/`, `pipeline/candidates.tsv` and `reports/accepted_recipe_audit.tsv`; it is absent.
  - Downstream le-u16 has `power_*` (UCI) only.
- **Card mismatches:**
  - The card says the server ignores byte ranges, but the real download got a ranged reply.
  - The card estimated 5,560 samples, but 4,431 were realized because only Std households are kept.
