# NZ EMI grid-metered net reactive energy int32 development

## Outcome

Accepted `nz_emi_metered_reactive_power_net_kvarh_i32`. It is the first family from the New Zealand Electricity Authority's EMI wholesale datasets. It is also the first reactive-energy (kVArh) family at 32 bits. The existing 32-bit grid and energy families (`eia930_ba_hourly_balance_mw_i32`, `electricity_load_diagrams_uci`, `energinet_eds_private_consumption_heating_hourly_wh_u32`) all measure active power or energy. Reactive power appears elsewhere only as UCI household kW (`household_power_uci`, f64/u8) and in simulated ACOPF solutions (`deepmind_opfdata_case500_acopf_solutions_f64`). Novelty is therefore a new source in a known modality (grid metering time series), carrying a quantity not yet present at this width.

## Source and rights

- **Source:** Electricity Authority EMI `Metered_data/Reactive_power`, served from the anonymous Azure container `emidatasets.blob.core.windows.net/publicdata`.
- **Files:** 170 monthly CSVs `YYYYMM_Reactive_power.csv`, 201210..202611, 389,458,951 bytes.
- **Pinning:** Content-Length and ETag are pinned for all 170 files. 81 files also carry the listing's Content-MD5. For the other 89, download.sh records SHA-256, and build/verify cross-check it.
- **License:** CC BY 4.0. EMI's own legal page (https://www.emi.ea.govt.nz/LegalInformation) states that copyright material on "this site (emi.ea.govt.nz and the associated API platform at emi.developer.azure-api.net)" is licensed under CC BY 4.0. Its required attribution is "www.emi.ea.govt.nz provided by the Electricity Authority (New Zealand)".
  - The listed restricted material is trademarks, design, EMI tools and models, third-party works, s46 information-request responses and MOSP agreements. None of these covers the market datasets.
  - The Authority-wide statement cited in the recipe (https://www.ea.govt.nz/copyright-disclaimer-transparency/) grants the same licence, so the recipe's "no dataset-specific page" caveat understates the evidence.
- **Safety:** No credentials and no personal data. Rows identify grid connection points (GXP/GIP), network companies and traders.

## Shape and conversion

- **Sample:** one sample is one published monthly CSV. Rows appear in file order, which groups them by connection point and then trading date. Within each row, TP1..TPn follow in order, so each connection point's month is a contiguous half-hourly series.
- **Value conversion:** cells are whole kVArh. Pre-2020 files use plain integers; the 2020+ re-publication uses `NNN.0000`, and any non-zero fraction is fatal. Values are cast losslessly to little-endian int32.
- **Row checks:** every row must have `Unit_Measure = kVArh`, `Flow_Direction = N` and Status F or I.
- **Era boundary:** the 'X' flow-convention era before 201210 is excluded. Full scans place the cutover between 201209 (all 'X') and 201210 (all 'N').
- **DST handling:** each trading day has 46, 48 or 50 periods according to NZ daylight saving. Build uses the statutory rule; verify derives the count independently from zoneinfo Pacific/Auckland. TP1..TPn must be non-blank and the remaining cells blank, else the build fails.
- **Excluded columns:** POC, network, trader, generation type, status and date are used only for validation and ordering. None is emitted.
- **Width:** 0.634% of values exceed ±32,767, and every month has some (0.495%..1.251% per month). They come from the largest connection points: TWI2201 (NZAS Tiwai smelter, 46k..114k) in every month, plus ISL0661 and LTN2201 in recent years.
  - The global range is -58,916..125,697, and about 29–65% of values are negative. int32 is the smallest standard lossless width.
  - This matches the accepted eia930 precedent (6.17% beyond int16, carried by large BAs) and the energinet precedent (0.4–0.9% at or above 2^24).

## Accepted output

| Item | Value |
|---|---|
| Source files | 170 (201210..202611, contiguous) |
| Source rows | 1,002,375 (1,002,357 F, 18 I) |
| Rows by period count | 996,955 × 48, 2,714 × 46, 2,706 × 50 |
| Primary samples | 170 |
| Primary values | 48,113,984 |
| Primary bytes | 192,455,936 |
| Sample size (min / median / max) | 255,792 / 284,208 / 300,576 values |
| Global range | -58,916..125,697 |
| Values beyond int16 | 304,902 (0.634%) |
| Months entirely inside int16 | none |
| Aggregate decoded SHA-256 (samples concatenated in month order) | `12017ee739f7dd37eeb111f235fee65efb6db2cec90a2d5a6921af3422db3483` |

## Judge checks

- **Gate:** `gate.py` passes. I answered its hollow-width warning (a prefix spot check) from the full-scan figures above.
- **verify.sh:** I re-ran it and it passed (`verify ok`). It confirms independent byte-for-byte re-derivation of all 170 samples, source hashes, index fields, manifest totals and non-degeneracy. build.sh reads only local files.
- **Bytes, 5 months (struct):** I decoded 201210, 201606, 202001, 202404 and 202611.
  - The values are smooth half-hourly profiles with entropy of about 12.7–13.0 bits, 22–27k distinct values per month and a mode share of about 2%.
  - Byte 2 takes only 00/01/FF and byte 3 only 00/FF, which is sign extension plus a genuine tail above 16 bits.
  - Duplicate 48-value rows are idle or zero meters.
- **Tail attribution (raw CSVs):** the values beyond int16 come from TWI2201 in every month, joined by ISL0661 and LTN2201 in later years.
- **Re-publication boundary:** 201912 and 202001 have the same 194 shared keys. TWI2201 medians are 76,400 and 76,548, tail and head values join continuously, and there is no sign-convention step.
- **License:** I read the EMI LegalInformation page, the EMI dataset page footer and the ea.govt.nz statement myself.
- **Novelty:** I ran `novelty.py` (URL and terms, vocabulary, type/instrument/archive) through a scratch wrapper, because the tool crashes on an unrelated bracketed URL elsewhere in the corpus. It found no EMI, kVArh or archive matches.
- **Breadth:** Strict v2 rates it STRONG (nearest `stockfish_nnue_halfkav2hm_psqt_weights_i32` at fdist 0.409, best_bf 3.47, gap 0.0%), with no redundant, sibling, fill or interleave flags.
