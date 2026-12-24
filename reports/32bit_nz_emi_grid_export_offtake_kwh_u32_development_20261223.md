# NZ EMI grid exit point offtake energy (kWh) uint32 development

## Outcome

`nz_emi_grid_export_offtake_kwh_u32` is accepted. It comes from the New Zealand Electricity Authority's EMI wholesale dataset `Metered_data/Grid_export`. The material is half-hourly active energy, in whole kWh, leaving the national transmission grid at every grid exit point (GXP), as measured by revenue (reconciliation) meters. In other words, it is regional and bulk-supply electricity demand.

This is the fourth accepted EMI family. The other three carry different quantities:

- `nz_emi_metered_reactive_power_net_kvarh_i32`: signed net reactive energy, sibling folder `Reactive_power`.
- `nz_emi_final_energy_nodal_price_cents_i32`: nodal prices.
- `nz_emi_energy_offer_tranche_megawatts_kw_u32`: offer tranches.

No source file is shared with any of them. At 32 bits, electricity load already exists (`electricity_load_diagrams_uci`, `energinet_eds_private_consumption_heating_hourly_wh_u32`). This family is therefore new content in a known modality (`new_content_same_modality`), not a new source.

## Source and rights

- **Source:** anonymous Azure blob container `emidatasets.blob.core.windows.net/publicdata/Datasets/Wholesale/Metered_data/Grid_export/`, which sits behind https://www.emi.ea.govt.nz/Wholesale/Datasets/Metered_data/Grid_export.
- **Listing (2026-12-23):** 362 monthly files 199610..202611, 793,969,049 bytes.
- **Kept files:** 72 files, 183,429,434 bytes. Each is pinned by Content-Length and ETag. The 42 files from 200901 to 201807 also carry a listing Content-MD5, which is verified; the other 30 have their SHA-256 recorded in `download_plan.tsv` and the index.
- **License:** CC BY 4.0.
  - The Electricity Authority statement (https://www.ea.govt.nz/copyright-disclaimer-transparency/) licenses Authority copyright material under CC BY 4.0. Its exclusions are logos, design and imagery, third-party works, consultation submissions, s46 responses and MOSP agreements. None of them covers market data.
  - The EMI LegalInformation page extends the same licence to emi.ea.govt.nz and its API platform. It was read by the judges of the accepted siblings.
  - Attribution: Electricity Authority (Te Mana Hiko), EMI.
- **Safety:** rows identify GXPs, network codes and trader companies, not people.

## Shape and conversion

- **Natural record:** one monthly CSV.
  - Header: `POC, Nwk_Code, Generation_Type, Trader, Unit_Measure, Flow_Direction, Status, Trading_Date, TP1..TP50`.
  - Each row is one POC × network × generation type × trader × trading date.
- **Month lattice:** Jan/Apr/Jul/Oct, from 200901 to 202610.
  - Pre-2009 files carry negative net-injection cells at GLN0332/NZST/GN (Glenbrook steel mill), down to -26,769 kWh.
  - uint32 cannot hold them, so the recipe takes the single contiguous non-negative era.
  - Download, build and verify all fail on any negative cell rather than dropping it.
- **Row and cell policy:**
  - Headers are matched case-insensitively.
  - Unit must be kWh, compared case-insensitively (31 rows in 200907 are spelled `KWH`).
  - Flow_Direction must be X.
  - Only Status F rows are kept. The 123 dropped rows are all W, and every one re-publishes an F key. A duplicate F key is fatal.
  - TP cells must be whole and non-negative: plain integers before 2020, `NNN.0000` from 2020.
  - The period count follows DST: 48 normally, 50 on the April DST-end day, 46 on the September DST-start day (not on the lattice). Only the structural trailing blank cells are skipped.
- **Output:** values in published row order, then TP order, as little-endian uint32. All generation types are kept (GN 368,407 rows, GG 100,099, GD 61,211, EN 461). They label separately metered quantities of the same unit; the same POC changes label over time.

## Accepted output

- Samples: 72 (one per lattice month, 200901..202610)
- Primary values: 25,457,158
- Primary bytes: 101,828,632
- Values per sample: 338,870..370,896 (median 352,656)
- Source rows: 530,301. Kept F rows: 530,178. Dropped W rows: 123, all with an F twin.
- Period counts: 525,871 rows of 48 periods and 4,307 rows of 50
- Global range: 0..317,313 kWh (201201)
- Values above 65535: 262,434 (1.031%); per sample 0.655%..1.361% (median 1.082%); no month fits in uint16
- Zero share per sample: 16.7%..26.9%
- Strict v2:
  - Verdict OK.
  - Nearest family: `tcia_eclipse_rtdose_u32`, fdist 0.37.
  - Best depth-3 ratio 3.78 (top op `zl.tokenize_numeric_sorted`), production gap +1.25%, mode share 0.24.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** I re-ran `gate.py`. Result: PASS, no warnings.
- **Verify:** I re-ran `verify.sh`. Result: `verify ok`. It re-derives every sample without the csv module or the build parser, gets period counts from zoneinfo Pacific/Auckland, and matches byte for byte. It also checks source SHA-256 and MD5, the lattice, the manifest totals, unique sample hashes and the non-degeneracy thresholds.
- **Pins:** HEAD requests for 200901 and 202610 return exactly the pinned size, ETag and MD5.
- **Bytes:** I decoded 5 samples (2009, 2013, 2018, 2020, 2026) with `struct '<I'`.
  - They show smooth diurnal load curves and genuine zero blocks at generator and embedded-generation GXPs.
  - Byte 3 is never used. Byte 2 is used by about 1% of values, at the largest bulk-supply points (Tiwai, Penrose, Islington, Hamilton). This is thin but honest 32-bit, consistent with the accepted reactive-power sibling (0.63% beyond ±32767).
  - Constant non-zero rows are 0.18% of values.
  - One upstream duplication, SFD0331/GD vs SFD2201/GG on about 20 days of 200901, is negligible and left as published.
- **Raw CSV:** I checked rows by generation type and trader. It is one quantity, unit, cadence and flow direction, and a single scalar series.
- **Rights:** I read the EA copyright statement directly. The EMI LegalInformation page timed out from this host, so for that page I rely on the sibling judges' direct reading.
- **Scripts:** no credentials, and build and verify make no network calls.
- **Novelty:**
  - `novelty.py --terms` and the type/instrument/archive query show no Grid_export recipe elsewhere, and a manifest grep confirms `Metered_data/Grid_export` is unique to this recipe.
  - `novelty.py --url` crashes on an unrelated malformed URL elsewhere in the corpus.
  - The scout's `new_source` label is downgraded to `new_content_same_modality`.
