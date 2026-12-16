# USGS North American Breeding Bird Survey 2026 Release (1966-2025, CC0): Per-Stop Bird Counts (Stop1..Stop50 of the 3-Minute Roadside Point-Count Routes) per Species-Route-Year Record, One Sample per State/Province, UInt8

- Candidate id: `usgs_bbs_fifty_stop_bird_counts_u8`
- Width: uint8
- Quantity: Number of individuals of one bird species counted by a trained observer during a 3-minute point count at each of the 50 stops (0.5 mi apart) along a ~24.5 mile BBS route. Each record (species x route x year) gives 50 integer counts in stop order. Zero-inflated, overdispersed small counts with observer round-number heaping (10, 20, ...) and occasional flock spikes.
- Source: https://www.sciencebase.gov/catalog/item/6a0b0b0ab66b0188da36aedd
- Resources: https://www.sciencebase.gov/catalog/file/get/6a0b0b0ab66b0188da36aedd?f=__disk__5b%2F8f%2F57%2F5b8f5740e0f92c49ed2679cef4605399c7ca0b87, https://www.sciencebase.gov/catalog/item/6a0b0b0ab66b0188da36aedd?format=json, https://doi.org/10.5066/P144YU3S
- License: CC0-1.0
- License evidence: https://www.sciencebase.gov/catalog/item/6a0b0b0ab66b0188da36aedd?format=json
- License quote: This work is marked with the Creative Commons Zero v1.0 Universal (CC0-1.0) public domain dedication; https://creativecommons.org/publicdomain/zero/1.0/.
- Natural record: One species-route-year record = 50 stop counts in route order. Sample = all records of one State/Province (CountryNum+StateNum), kept in file row order and emitted row-major (50 stops per record).
- Estimated samples: 62
- Estimated primary values: 225,000,000
- Estimated download bytes: 69,000,000
- Estimated primary bytes: 225,000,000
- Decode path: curl the single 50-StopData.zip (68,998,320 bytes, 2026 release). Python stdlib zipfile + csv over Fifty1.csv..Fifty10.csv (header RouteDataID,CountryNum,StateNum,Route,RPID,Year,AOU,Stop1..Stop50). Group rows by (CountryNum,StateNum) and write the int(Stop1..Stop50) values as uint8 row-major. Counts >255 are very rare: 130 of 19.8M values in Fifty1 of the 2025 release. Drop and count those whole records (preferred, keeps values native) or document saturation. Pin the zip size + sha256.
- Novelty kind: new_modality
- Measurement type: wildlife_point_count_abundance
- Instrument line: usgs_bbs_human_observer_3min_roadside_point_count
- Archive collection: usgs_sciencebase_bbs
- Novelty evidence: novelty.py --url on the ScienceBase item: only a same-host match (usgs_nshm2023r2 hazard curves, a different item). --terms breeding bird survey: no BBS recipe, registry or ledger entry. --type wildlife_point_count_abundance: 0 members. No human-observer wildlife abundance counts exist in the vocabulary. The nearest ecology types are biologger sensor codes (GLS light, wet count, collar activity) and radar bio profiles.
- Homogeneity: One quantity (individuals per species per 3-min stop) with one standardized protocol and one integer count lattice. Samples differ only by geography. Builder may restrict to RPID 101 (standard runs) for a single generation process.
- Risks: Heavy zero fill: Fifty1 has 86.2% zeros, above the >=80% one-value fill warning (a warning, not a gate). Strict v2 could match against sparse Poisson-like u8 families (e.g. empiar K2 counting frames). The flock tail, round-number heaping and 50-stop record structure should separate it, but this is not measured. Rare >255 counts need a documented policy. ScienceBase ignores Range headers, so resume will not work (a single 69 MB GET is fine).
- Probe evidence: ScienceBase JSON for item 6a0b0b0ab66b0188da36aedd lists 50-StopData.zip at 68,998,320 bytes with the CC0 rights field (published 2026-05-28, DOI 10.5066/P144YU3S). A probe of the 2025-release zip (item 691cfb53...) was meant to be a range GET, but the server ignored Range and returned the full 64.6 MB file. That copy shows Fifty1..Fifty10.csv, 138-204 MB uncompressed each, ~25x compression. Stats on Fifty1.csv: 396,173 records, 19,808,650 counts. Value distribution: 0: 86.2%, 1: 8.7%, 2: 3.2%, 3: 0.94%, 4: 0.40%, 5: 0.16%, then heaping at 10 and 20. 130 counts >255.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_8bit/scout.20261216_063926_628002.jsonl`).
