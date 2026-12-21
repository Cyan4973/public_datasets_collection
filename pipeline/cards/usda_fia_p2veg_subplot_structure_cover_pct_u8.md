# USDA Forest Service FIA DataMart P2VEG_SUBP_STRUCTURE (Phase-2 Understory Vegetation Structure, US public data): Field-Crew Ocular Canopy-Cover Percent (COVER_PCT, integer 0-100) per Subplot x Growth Habit (TT/ST/SH/FB/GR/NT) x Height Layer (1-4 plus 5 = aerial total), Published Row Order, One State Table per Sample (all 50 states), UInt8

- Candidate id: `usda_fia_p2veg_subplot_structure_cover_pct_u8`
- Width: uint8
- Quantity: Percent canopy cover of each understory growth habit in each height layer of a FIA subplot. It is an ocular estimate by the field crew, recorded as an integer percent (0-100) and heaped at 0/1/5/10/... Rows come in fixed 5-layer blocks per growth habit, so the series has a natural period of 5 and about 25-30, with layer 5 (aerial view) bounding the per-layer values.
- Source: https://apps.fs.usda.gov/fia/datamart/CSV/
- Resources: https://apps.fs.usda.gov/fia/datamart/CSV/CA_P2VEG_SUBP_STRUCTURE.csv, https://apps.fs.usda.gov/fia/datamart/CSV/OR_P2VEG_SUBP_STRUCTURE.csv, https://apps.fs.usda.gov/fia/datamart/CSV/RI_P2VEG_SUBP_STRUCTURE.csv, https://apps.fs.usda.gov/fia/datamart/CSV/{ST}_P2VEG_SUBP_STRUCTURE.csv
- License: U.S. Government public data (USDA Forest Service FIA), LicenseRef-US-Public-Domain
- License evidence: https://www.fs.usda.gov/research/products/dataandtools/tools/fia-datamart
- License quote: Same terms as the accepted local recipe usda_fia_ca_tree_measurements_f32, whose manifest has [license] name = "U.S. Government public data", spdx = "LicenseRef-US-Public-Domain", url = the FIA DataMart page, and citation "USDA Forest Service, Forest Inventory and Analysis Program. FIA DataMart." The DataMart page renders with JavaScript, so this probe could not pull a verbatim public-domain sentence from it.
- Natural record: One published state table file {ST}_P2VEG_SUBP_STRUCTURE.csv, i.e. all of that state's P2 understory structure rows, all inventory years, in the published row order. One value (COVER_PCT) per row.
- Estimated samples: 50
- Estimated primary values: 7,000,000
- Estimated download bytes: 1,038,448,787
- Estimated primary bytes: 7,000,000
- Decode path: curl each state CSV (HEAD-sized: 50 files, 110 KB for RI up to 173 MB for OR, 1,038,448,787 bytes in total). Python csv.reader picks the header column COVER_PCT, does int(float(x)), checks 0..100 and skips blanks (count them), and writes bytes in row order. Pure stdlib.
- Novelty kind: new_quantity
- Measurement type: understory_vegetation_cover_percent
- Instrument line: USDA FS FIA Phase-2 field crew ocular vegetation-structure estimate
- Archive collection: USDA FS FIA DataMart CSV (P2VEG_SUBP_STRUCTURE)
- Novelty evidence: novelty.py --terms 'understory cover' / 'P2VEG' found no recipe, registry, ledger or downstream matches. The only FIA recipe, usda_fia_ca_tree_measurements_f32, reads the CA TREE table: DIA, HT, ACTUALHT, CR, CULL, STOCKING, TPA_UNADJ, BALIVE, GSSTK, DRYBIO*/CARBON*/VOL*. That is a different table and a different quantity, and no other FIA vegetation-cover table appears anywhere. There is no vegetation-cover measurement type in the vocabulary, and forest_inventory_measurements has only that f32 recipe.
- Homogeneity: One quantity (ocular percent cover), one protocol (FIA P2 vegetation structure, national field guide), one integer lattice 0-100, one table schema across all states. There is no unit or scale mixing. Siblings P2VEG_SUBPLOT_SPP.COVER_PCT and INVASIVE_SUBPLOT_SPP.COVER_PCT are deliberately excluded (one representative series).
- Risks: (1) Extraction ratio is about 150:1 (about 7 MB of u8 from about 1.04 GB of CSV). The absolute kept signal is moderate, and no leaner source exists because the DataMart serves per-table state CSVs. Dropping OR (173 MB) would trim the download if the driver cap requires it. (2) The verbatim license sentence was not retrieved (JS page); this relies on the accepted FIA recipe precedent. (3) The smallest states are tiny (RI 1,230 values, DE about 3.2k, ND about 3.1k), still above the 1,000-value floor. (4) Natural record is a state table of independent plot rows. It is the published file unit, as with the BBS/DATRAS-style table recipes, but a judge applying the lichess rule strictly could object.
- Probe evidence: Liveness: HEAD 200 with Content-Length for all 50 state files (sizes recorded above). Header: CN,PLT_CN,STATECD,UNITCD,COUNTYCD,PLOT,INVYR,SUBP,CONDID,GROWTH_HABIT_CD,LAYER,COVER_PCT,... From a 3 MB ME prefix (33,214 values): 100 distinct values, 51% zeros, H0 3.72 bits, zlib-9 2.27x, xz 2.40x. Local read-only Strict v2 probe (strict_v2 functions, caches redirected to /tmp) on 9 state samples (RI, CT, DE, NE, ND full; OR, GA, MN, ME prefixes): best_bf 2.55, top_op zl.sparse_num, gap -7.84%, mode_share 0.61. Nearest family dwd_cdc_hourly_present_weather_ww_code_u8 at fdist 0.436 (d_bf 0.137); next goldencheetah cadence 0.49 and fitbit steps 0.58. No clone among the 15 nearest and no uncached neighbours under 0.15. This is STRONG territory (nearest fdist >= 0.40).

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_8bit/scout.20261221_112734_325389.jsonl`).
