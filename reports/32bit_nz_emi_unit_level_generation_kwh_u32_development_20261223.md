# NZ EMI half-hourly unit-level generation energy (kWh) uint32 development

## Outcome

`nz_emi_unit_level_generation_kwh_u32` is accepted. It comes from the New Zealand Electricity Authority's EMI wholesale dataset `Metered_data/Unit_level_generation_IR`. The material is the active energy, in whole kWh, injected into the grid by each large generating unit in each 30-minute trading period, as measured by revenue (reconciliation) meters at unit level. The fleet is hydro, thermal and geothermal: Manapouri, Huntly, Benmore, Clyde, Ohau A/B/C, Tokaanu, Stratford, Otahuhu, Wairakei (2000 era) and others.

This is the **fifth** accepted EMI family, not the fourth as the recipe README says: `nz_emi_grid_export_offtake_kwh_u32` was accepted at 20:40 on the same day. Each family carries a different quantity:

- `nz_emi_metered_reactive_power_net_kvarh_i32`: signed net reactive energy at grid points.
- `nz_emi_final_energy_nodal_price_cents_i32`: nodal prices.
- `nz_emi_energy_offer_tranche_megawatts_kw_u32`: offered capacity per tranche (bids, not metered output).
- `nz_emi_grid_export_offtake_kwh_u32`: active energy *withdrawn* at grid exit points (load), from the sibling `Metered_data/Grid_export` folder.

No source file is shared with any of them. Unit- or plant-level generation already exists in the corpus: ONS Brazil plant generation (i32), EPA CAMPD unit gross load (u16) and ERCOT SMNE (f64). This family is therefore `new_content_same_modality`, not the scout's `new_source`.

## Source and rights

- **Source:** anonymous Azure blob container `emidatasets.blob.core.windows.net/publicdata/Datasets/Wholesale/Metered_data/Unit_level_generation_IR/`, behind https://www.emi.ea.govt.nz/Wholesale/Datasets/Metered_data/Unit_level_generation_IR.
- **Listing (2026-12-23):** 323 monthly files 200001..202611, 174,094,943 bytes.
- **Kept files:** 319 files, 171,464,848 bytes.
  - Content-Length and ETag are pinned for all of them.
  - 232 files also carry a listing Content-MD5, which is verified.
  - The other 87 files have their SHA-256 recorded in `download_plan.tsv` and in the index `source_sha256`.
- **Excluded files:**
  - 201609 and 201711: Genesis units are published as two-decimal kWh, which uint32 cannot store losslessly. The whole months are excluded and not downloaded.
  - 202610 and 202611: the fleet is re-coded to whole-station `STN` and wind-farm codes. Build and verify fail on any `STN` unit.
- **License:** CC BY 4.0.
  - The Electricity Authority statement (https://www.ea.govt.nz/copyright-disclaimer-transparency/) licenses Authority copyright material under CC BY 4.0. Its exclusions are logos, design and imagery, third-party works, consultation submissions, s46 responses and MOSP agreements; none covers market data.
  - The EMI LegalInformation page extends the same licence to emi.ea.govt.nz and its API platform. The reactive-power and nodal-price judges read it directly.
  - Attribution: Electricity Authority (Te Mana Hiko), EMI.
- **Safety:** rows identify grid connection points, unit codes and participant companies, not people.

## Shape and conversion

- **Natural record:** one monthly CSV.
  - Header: `POC, Unit_Code, Participant_Code, Gen_Measure, Flow_Direction, Gen_Type, Trading_date, TP1..TP50`, matched case-insensitively (`Trading_Date` from 2020).
  - Each row is one POC × unit × participant × trading date.
- **Row and cell policy:**
  - Gen_Measure must be `kWh`.
  - Flow_Direction `I` is kept. The 214 `X` rows are dropped and counted; all are zeros, from Stratford SFD2201 G1 in 2000-2001.
  - Gen_Type `F` is kept. The 3,662 `I` rows are dropped and counted: 2 in 200609, plus every Genesis row from 200706 to 200803. Those ten months therefore cover 43 units.
  - TP cells must be whole and non-negative: plain integers before 2020, `NNN.0000` from 2020.
  - The period count follows DST: 46, 48 or 50 periods. Build uses the statutory rule table; verify uses zoneinfo.
  - The 4,320 interior blank cells are skipped, never zero-filled. All are in the Stratford months, at most 0.63% of a month; verify caps them at 1%.
  - Any other anomaly is fatal.
- **Output:** values in published row order (POC block, then date, then unit), then TP order, as little-endian uint32. A single scalar series; codes and dates are not emitted.

## Accepted output

- Samples: 319 (every month 200001..202609 except 201609 and 201711)
- Primary values: 26,516,980
- Primary bytes: 106,067,920
- Values per sample: 55,632..117,662 (median 80,352)
- Units per sample: 40..79
- Kept rows: 552,523 F rows. Period counts: 549,499 rows of 48 periods, 1,463 of 46 and 1,561 of 50.
- Global range: 0..209,386 kWh
- Values above 65535: 1,600,608 (6.04%); per sample 0.27%..14.35% (median 5.84%); no month fits in uint16
- Zero share per sample: 27.5%..50.8%
- Strict v2:
  - Verdict OK.
  - Nearest family: `tr_train:eclipse_physical_dose_grid_u32`, fdist 0.282.
  - Best depth-3 ratio 5.91 (top op `zl.divide_by_gcd`), production gap +1.82%, mode share 0.457.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Known characteristics (not in the recipe README)

- **Meter resolution drift:** the published resolution changes unit by unit from 10 kWh to 1 kWh.

  | year | units at 10 kWh resolution |
  |---|---|
  | 2003 | all 65 |
  | 2009 | 34 of 49 |
  | 2011 | 8 of 52 |
  | 2015 | 7 of 50 (Clyde, Stratford, Huntly e3p) |
  | 2023, 2026 | none |

  57 of 319 months have a value GCD of 10. The resolution is in the source text itself (plain integers such as `24840`). The quantity, unit and magnitude stay the same, and the change happens inside single months, so I treat it as instrument evolution within one family, not a bundle of regimes.
- Zero share per month runs 27.5-50.8%; the README's "33-48%" is slightly narrow.

## Judge checks

- **Gate:** I re-ran `gate.py`. Result: PASS, no warnings.
- **Verify:** I re-ran `verify.sh`. Result: `verify ok`, with DST from zoneinfo Pacific/Auckland. It re-derives every sample with a line-split parser independent of the build code and matches byte for byte. It also checks source SHA-256 and MD5, index fields, month coverage, manifest totals, unique sample hashes, non-degeneracy and the hollow-width floor.
- **Bytes:** I decoded 7 samples (200001, 200305, 200707, 201207, 201610, 202111, 202609) with `struct '<I'`.
  - They show capacity plateaus (about 25,000 kWh per half-hour for ~50 MW hydro units), ramps, start/stop transients and long zero runs.
  - The maximum of about 209 MWh per half-hour matches the ~400 MW Huntly UN5 and Otahuhu B units.
  - Byte 3 is never used; byte 2 is used by 6% of values. This is honest uint32.
- **Raw CSV:** I compared the unit populations of 200001 and 202301. The extra 2000-era units are real machines that later leave this dataset (Wairakei ×9, Roxburgh ×8, Ohaaki, Whirinaki, New Plymouth, Otahuhu A), not station aggregates. Row order is row-level by unit-day, not value interleaving.
- **Rights:** I read the EA copyright statement directly. The EMI LegalInformation page timed out from this host with both curl and WebFetch, so for that page I rely on the sibling judges' direct reading.
- **Scripts:** no credentials, and build and verify make no network calls.
- **Novelty:**
  - `novelty.py --terms` finds no Unit_level_generation family locally, in the registry, in the ledger or downstream.
  - `--type/--instrument/--archive` returns one same-type family (ONS Brazil, fdist 0.949) and one same-archive family (Grid_export).
  - `--url` crashes on an unrelated bracketed URL elsewhere in the corpus (known tool bug).
- **Breadth against the newest sibling:** the Grid_export Strict v2 library entry (20:29) predates this candidate's measurement (20:49), so it was in the pool. I recomputed the standardized distance: fdist 0.549, best_bf 3.78 vs 5.91, d_bf about 0.45. Clearly distinct.
- **Novelty label:** downgraded from `new_source` to `new_content_same_modality`.
