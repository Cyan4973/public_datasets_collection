# FAOSTAT Production: Crops and Livestock Products (FAO, CC BY 4.0), dataset QCL: national live-animal inventory, Element 5111 'Stocks' in head ('An': cattle, buffalo, sheep, goats, swine/pigs, horses, asses, mules and hinnies, camels, other camelids), one value per country x species, in published row order. One reference year (1961-2024) per sample, UInt32

- Candidate id: `faostat_qcl_country_livestock_stocks_head_u32`
- Width: uint32
- Quantity: National live-animal stock (head count) of one livestock species in a reference year: integer animals, from about 10 to about 4.5e8, so the upper bytes of u32 are used.
- Source: https://www.fao.org/faostat/en/#data/QCL
- Resources: https://bulks-faostat.fao.org/production/Production_Crops_Livestock_E_All_Data_(Normalized).zip, https://bulks-faostat.fao.org/production/datasets_E.json
- License: CC BY 4.0 (FAO corporate statistical databases), plus FAO additional database terms of use
- License evidence: https://www.fao.org/contact-us/terms/db-terms-of-use/en/
- License quote: Unless specified otherwise in their metadata or webpage, all datasets disseminated through FAO corporate statistical databases (see examples in Annex 1) are licensed under the Creative Commons Attribution-4.0 International licence (CC BY 4.0)
- Natural record: One FAOSTAT reference year: every country x livestock-species Stocks cell reported in head ('An') that year. This is the same per-year cross-section shape as accepted national/admin production tables.
- Estimated samples: 64
- Estimated primary values: 90,000
- Estimated download bytes: 33,921,825
- Estimated primary bytes: 360,000
- Decode path: curl the pinned bulk zip (33.9 MB, Last-Modified 2025-12-31). Python stdlib zipfile + csv.reader stream 'Production_Crops_Livestock_E_All_Data_(Normalized).csv' (545 MB, latin-1). Columns: Area Code, Area Code (M49), Area, Item Code, Item Code (CPC), Item, Element Code, Element, Year Code, Year, Unit, Value, Flag, Note. Keep Element == 'Stocks' (5111) and Unit == 'An', with Area Code < 5000. Exclude the aggregate items 'Cattle and Buffaloes' and 'Sheep and Goats'. Exclude '1000 An' poultry, 'No' beehives, and empty values. Assert integer, group by Year, write little-endian uint32 in file row order.
- Novelty kind: new_quantity
- Measurement type: livestock_inventory_head_count
- Instrument line: FAO Statistics Division livestock statistics (national questionnaires + FAO estimates/imputation)
- Archive collection: faostat_bulk
- Novelty evidence: No recipe, registry, ledger or downstream match for faostat terms. --type/--archive give 0 matches for faostat_bulk. The closest vocabulary entry is gridded_livestock_density (dataverse_fao_glw4_2015_livestock_heads_f32), a modelled sub-national f32 raster, unlike these reported national integer inventories. No accepted recipe uses bulks-faostat.fao.org.
- Homogeneity: One unit (head of live animals), one element (Stocks), one statistical generation process. Poultry and rabbits reported in thousands ('1000 An') and beehives ('No') are excluded so the lattice is homogeneous whole animals. Aggregate items are excluded to avoid duplicated sums. Species differ in scale, but all are the same quantity and unit in one table, like the multi-crop tonnes in the Magyp family.
- Risks: (1) Strict v2 clone risk against existing heavy-tailed national/admin u32 tables (magyp crop production, msha coal) and against the sibling forestry candidate if that is accepted first. Unmeasured. (2) Thin: about 1,400 values per year (about 7 species x about 200 countries); early years may be close to the 1,000-value median floor, with about 0.36 MB primary in total. (3) The FAO additional terms sit on top of CC BY 4.0. (4) Empty Value strings exist and must be skipped. (5) Republished periodically, so pin size and checksum.
- Probe evidence: HEAD: content-length 33921825, last-modified Wed 31 Dec 2025 11:33:28 GMT. The tail-range central directory lists 'Production_Crops_Livestock_E_All_Data_(Normalized).csv' (csize 33,913,450, usize 545,005,770) plus code tables. The Elements table includes 5111/5112/5114 Stocks. Decoding the first 600 KB found Stocks/An 2,880 rows and Stocks/1000 An 998 rows. Items seen with An: Asses, Cattle, Goats, Horses, Sheep, Swine/pigs, Mules and hinnies, Camels, Buffalo, plus the aggregates 'Cattle and Buffaloes' and 'Sheep and Goats' (to exclude). Chickens, Ducks, Geese, Turkeys and Rabbits are in 1000 An (excluded). Some empty Value fields are present. FAO terms page fetched with the CC BY 4.0 statement.

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_32bit/scout.20261221_184649_157409.jsonl`).
