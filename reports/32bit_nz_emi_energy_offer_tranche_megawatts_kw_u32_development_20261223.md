# NZ EMI energy-offer tranche quantities (kW) uint32 development

## Outcome

Accepted `nz_emi_energy_offer_tranche_megawatts_kw_u32`. It is the first family of generator energy-offer **tranche quantities**. Each value is the MW that one New Zealand generating unit offers in one price tranche (1-5), for one half-hour trading period, in one offer submission, stored exactly as integer kW.

It is distinct from the other recipes on the same source:
- `nz_emi_final_energy_nodal_price_cents_i32` holds cleared prices, not offer quantities.
- `nz_emi_metered_reactive_power_net_kvarh_i32` holds metered reactive energy.

It is also distinct from the nearest offer family, `aemo_nem_next_day_offer_sparse_maxavail_mw_u16`. That family is AEMO unit MAXAVAIL in whole MW at 16 bits, not per-tranche quantities.

## Source and rights

- Source: Electricity Authority EMI `Wholesale/Datasets/BidsAndOffers/Offers` daily CSVs, from the anonymous Azure container `emidatasets.blob.core.windows.net/publicdata`.
- Selection: `YYYYMM01_Offers.csv` for every month from 2013-01 to 2022-10, which is 118 files and 2,211,842,375 bytes.
  - 2013-01-01 is the first published day.
  - 2022-10 is the last month before real-time pricing began on 2022-11-01.
  - Each file is pinned by size, ETag and Last-Modified in `sources.tsv`, and its SHA-256 is recorded in `download_plan.tsv`.
- License: CC BY 4.0.
  - The EMI LegalInformation page licenses copyright material on emi.ea.govt.nz, owned by the Authority or its licensors, under CC BY 4.0.
  - The EA site-wide copyright statement says the same.
  - The exclusions are emblems and trade marks, EMI tools and models, third-party letters, reports and consultation submissions, s46 responses marked "Restricted Information", and MOSP agreements.
  - The Offers dataset page carries no restriction marking.
  - This is the same basis as the two accepted EMI recipes.
  - Attribution: Electricity Authority (Te Mana Hiko), EMI.

## Shape and conversion

- **Sample:** one natural record is one daily Offers CSV.
- **Kept rows:** `ProductType = Energy` and `ProductClass = Injection`, every tranche and every submission revision (`IsLatestYesNo` Y and N). Reserve FIR/SIR rows are excluded as a different product.
- **Value conversion:** `Megawatts` always has exactly 3 decimals and becomes kW exactly as `int(whole)*1000 + frac3`. A value that does not match `^[0-9]+\.[0-9]{3}$` is fatal.
- **Fatal checks:** the header, TradingDate, DST-aware period range (50 periods on 2018-04-01), tranche 1..5, the Y/N flag and key uniqueness.
- **Ordering:** rows are stably sorted by (TradingPeriod, ParticipantCode, PointOfConnection, Unit, Tranche, SubmissionOrder).
  - This reproduces the published order of 102 files exactly.
  - It changes 16 files:
    - 20140101 is period-major but stored as rotated chunks.
    - 20141101, 20200801 and 2021-11 through 2022-02 have 1-2 adjacent inversions each.
    - 20180401 (re-exported 2022-05-27) and 2022-03 through 2022-10 (the new export process) are entirely unit-major in the source.
  - The sort puts every sample in the publisher's dominant period-major layout and changes no values. Each sample's `file_order_inversions` count records the change.
- **Output:** little-endian uint32, one `.bin` file per day.

## Accepted output

- Samples: 118, in one primary series `energy_offer_tranche_megawatts_kw_u32`.
- Values: 7,619,075. Bytes: 30,476,300.
- Values per sample: minimum 49,018, median 60,969.5, maximum 99,887.
- Range: 0 to 794,000 kW. The maximum is in 20210601.
- Above 65,535 kW: 1,208,351 values (15.86%).
  - Per sample: 6.9% to 34.5%.
  - Per year: 2013 11.2%, 2014 9.9%, 2015 9.9%, 2016 9.4%, 2017 11.0%, 2018 12.9%, 2019 15.4%, 2020 22.1%, 2021 22.7%, 2022 28.5%.
- Zero values: 29.44%. Not whole MW: 34.48%.
- Distinct values per sample: 1,688 to 14,598. The mode is always 0, with a share of at most 0.385.
- Revisions: 2,354,870 rows are Y and 5,264,205 are N. Units per day: 80 to 105.
- Strict v2: STRONG.
  - Nearest family: `tr_train:appl_temp`, fdist 0.474.
  - This family: best_bf 7.87, top operation `zl.tokenize_numeric_sorted`, gap -3.1%.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` reports PASS with no warnings.
- **Verify:** I ran `bash verify.sh` myself and it passed, re-deriving all 118 samples byte for byte. It also cross-checks SHA-256 across the CSV, the index and the plan, and checks the manifest totals.
- **Bytes:** I decoded 5 samples with `struct`.
  - Values show step plateaus per unit, zero runs for unused tranches, and fine-grained kW values from intermittent units.
  - Every sample uses values above 65,535.
  - No two sample files are identical.
  - The index aggregates match the claims in the manifest and README.
- **Reordering:** I re-parsed 5 source CSVs and measured the longest in-order run and the block structure. The sort is the identity for period-major files. It canonicalizes the unit-major exports of 20180401 and 2022-03 through 2022-10, and the run structure barely changes (for example 49,283 vs 49,475 runs). The README calls these exports "partly" unit-major. They are fully unit-major. The manifest's description and the per-sample inversion counts are accurate.
- **Rights:** I fetched the EMI LegalInformation page (curl), the EA copyright statement and the Offers dataset page. None restricts this dataset. The scripts contain no credentials and the output contains no personal data.
- **Novelty:**
  - `novelty.py --terms` and `--type/--instrument/--archive` found no BidsAndOffers or tranche family locally or downstream. The only offer family is AEMO MAXAVAIL at 16 bits.
  - `--url` crashed on another recipe's bracketed URL (a tool bug), so I grepped the manifests instead. The only recipes on the emidatasets host are FinalEnergyPrices and Reactive_power.
- **Volume:** 30.5 MB kept from 2.2 GB, an extraction ratio of 1.4%. This is acceptable given the absolute signal and the lack of an anonymous column-projected source. The fixed first-of-month rule bounds a source of about 70 GB.
