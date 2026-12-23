# NOAA AFSC RACE/GAP Bottom-Trawl Groundfish Surveys via FOSS (Fisheries One Stop Shop; EBS, NBS, GOA, AI, BSS, 1982-2025; public domain): Per-Catch-Record Biomass Catch per Unit Effort cpue_kgkm2 (kg per km2 swept, 6-decimal Oracle NUMBER, heavy-tailed over about 8 decades), Published Record Order, One Survey x Year per Sample, Float64

- Candidate id: `noaa_afsc_foss_groundfish_survey_catch_cpue_kgkm2_f64`
- Width: float64
- Quantity: Catch per unit effort by weight (cpue_kgkm2, kg/km2) for every positive species catch in every standard survey haul. It is computed by NOAA as catch weight divided by the haul's area swept and published with 6 decimals. Values run from 0.03 to more than 1.6e6 kg/km2. That gives a broad exponent distribution, not the bell-shaped one typical of generic floats. Use only this one series; cpue_nokm2 (numbers per km2) is a sibling and should not be added.
- Source: https://www.fisheries.noaa.gov/foss
- Resources: https://apps-st.fisheries.noaa.gov/ods/foss/afsc_groundfish_survey_catch/?offset=0&limit=10000, https://apps-st.fisheries.noaa.gov/ods/foss/afsc_groundfish_survey_haul/?offset=0&limit=10000, https://apps-st.fisheries.noaa.gov/ods/foss/metadata-catalog/afsc_groundfish_survey_catch/
- License: US Government public domain (NOAA Fisheries)
- License evidence: https://github.com/afsc-gap-products/gap_products
- License quote: There are no legal restrictions on access to these data; they reside in the public domain and can be freely distributed.
- Natural record: One survey (srvy: EBS, NBS, GOA, AI, BSS) x survey year: every catch record whose hauljoin belongs to that survey-year's hauls, in published API order. Survey-year cruises are the natural reporting unit of the RACE/GAP surveys.
- Estimated samples: 95
- Estimated primary values: 800,000
- Estimated download bytes: 260,000,000
- Estimated primary bytes: 6,400,000
- Decode path: Use curl to page the ORDS REST endpoint with offset/limit=10000 until hasMore=false (the table holds 500k-1M rows; offset 500000 returned a row and offset 1000000 returned none). Fetch the haul table the same way to map hauljoin to (srvy, year). Python json reads cpue_kgkm2 as decimal text; use float(), group rows by the (srvy, year) of their hauljoin, keep published order, and write little-endian float64. Rows with null cpue are dropped and the count is recorded.
- Novelty kind: new_modality
- Measurement type: fishery_independent_survey_catch_density
- Instrument line: NOAA AFSC RACE/GAP standardized bottom trawl (83-112 Eastern otter trawl / poly-Nor'eastern), swept-area survey hauls
- Archive collection: apps-st.fisheries.noaa.gov/ods/foss
- Novelty evidence: Running novelty.py on 'groundfish', 'foss' and 'cpue' finds no AFSC or FOSS source. The nearby fisheries families are ices_datras_hl_catch_category_weight_g_u32 (raw catch weights in grams), fiskeridir_ers_dca_haul_catch_round_weight_kg_u32 and fiskeridir_landing_notes_product_weight_10g_u32 (commercial weights), and noaa_nefsc_bottom_trawl_svlen_fish_length_cm_u8. All of these are integer weights or lengths. None is a swept-area-standardised density at 64 bits. The novelty.py --url mode crashed with ValueError 'Invalid IPv6 URL', so I could not run the URL check.
- Homogeneity: Single quantity and unit (kg/km2), single generation process (NOAA GAP standard CPUE computation, 6-decimal rounding) and single survey programme. All species and regions are the same density measurement. One series, no siblings.
- Risks: 1) Strict v2: on a 10,000-row page the f64 payload compresses only 1.17x with zlib and 1.24x with xz. 97% of values are distinct and 0.01% are float32-exact. That is close to the saturated noisy-f64 cluster; the only distinguishing traits are the 6-decimal lattice and an exponent spread over about 8 decades. The accepted usda_fia_tree_grm_component_annual_net_cuft_growth_f64 (a 1e-6 decimal lattice) shows this regime can pass, but a collision is possible. 2) The kept signal is thin (about 6.4 MB) next to about 260 MB of JSON pages, and ORDS AutoREST cannot project columns. 3) Deep offset paging on ORDS is slow, so download.sh must checkpoint and resume pages. 4) Samples are small (about 8k values median), well above the 1,000 floor.
- Probe evidence: GET ?limit=2 returned items with hauljoin, species_code, cpue_kgkm2 (e.g. 112.499603), cpue_nokm2, count, weight_kg, taxon_confidence and hasMore=true. One 10,000-row page was 2,679,426 bytes covering 501 hauls: cpue min 0.033894, max 1,656,215.099706, 9,666 distinct, decimals mostly 6 digits, f32-exact 0.0001, zlib 1.17x, xz 1.24x. Offset 500000 returned a row and offset 1000000 returned none. The haul endpoint returns year, srvy, survey and hauljoin. The metadata catalog lists cpue_kgkm2 as NUMBER. The GAP products README states the data are public domain.

Proposed by the autocollect scout on 2026-12-23 (transcript `.data/pipeline/logs/scout_64bit/scout.20261223_091202_334086.jsonl`).
