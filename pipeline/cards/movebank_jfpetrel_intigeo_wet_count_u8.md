# Movebank Data Repository (CC0): Juan Fernández Petrel Migrate Technology Intigeo C65-SUPER Geolocator Saltwater-Immersion Wet Counts (number of wet 6-s conductivity tests per 5-min interval, native 0-50 lattice), One Two-Year Deployment per Sample, UInt8

- Candidate id: `movebank_jfpetrel_intigeo_wet_count_u8`
- Width: uint8
- Quantity: Saltwater-immersion wet count: the number of 6-second conductivity tests in each 5-minute interval in which the leg-mounted logger was wet with seawater (integer 0..50). This is the seabird at-sea activity record: 50 means sitting on the water, 0 means flying or in the burrow, and intermediate values mean foraging bouts.
- Source: https://doi.org/10.5441/001/1.733
- Resources: https://datarepository.movebank.org/server/api/core/bitstreams/f8c00c30-a756-473f-ac3c-20d41976576d/content, https://datarepository.movebank.org/server/api/core/bitstreams/5210e913-cc79-4c79-b132-748217403529/content, https://datarepository.movebank.org/server/api/core/bitstreams/4ff76557-0d2d-4efa-b53c-f0df78ab5d02/content, https://datarepository.movebank.org/server/api/core/items/ddc6ed49-ebe4-4770-953f-e0a4bd560460
- License: CC0-1.0
- License evidence: https://datarepository.movebank.org/server/api/core/bitstreams/4ff76557-0d2d-4efa-b53c-f0df78ab5d02/content
- License quote: As of the time of publication, this data package is licensed by the Creative Commons Zero (CC0 1.0) license: http://creativecommons.org/publicdomain/zero/1.0 (item metadata dc.rights = 'CC0 1.0 Universal')
- Natural record: One geolocator deployment (tag-local-identifier / individual-local-identifier): the complete 5-minute wet-count series of one bird from deployment (Jan-Feb 2020) to retrieval (Jan 2022). There are 7 deployments, all on the same Intigeo C65-SUPER model with the same duty cycle.
- Estimated samples: 7
- Estimated primary values: 1,497,000
- Estimated download bytes: 258,589,640
- Estimated primary bytes: 1,497,000
- Decode path: Download the single CC0 accessory CSV with curl. Parse it with csv.DictReader. Keep rows with sensor-type == accessory-measurements and a non-empty wet-count, grouped by tag-local-identifier and ordered by timestamp. Check that each value is an integer in 0..50 and write it as uint8. The reference-data CSV confirms the tag model and the duty cycle ('saltwater sample each 6 s, store wet count each 5 min').
- Novelty kind: new_quantity
- Measurement type: biologger_saltwater_immersion_count
- Instrument line: migrate_technology_intigeo_c65_geolocator_conductivity
- Archive collection: movebank_data_repository
- Novelty evidence: novelty.py --terms immersion wet-count saltwater geolocator finds no recipe, registry or downstream family for immersion or wet counts. The only geolocator family is movebank_bas_gls_light_level_u8 (accepted): a different quantity (light level), a different file type (light-levels.csv vs accessory.csv), a different tag maker (BAS/Biotrack vs Migrate Technology) and different studies (shrikes, red knots, Antarctic petrels, not this Juan Fernández petrel study). The vocabulary has no immersion or activity-duty-cycle type. --type seabird_saltwater_immersion_count gives 0 same-type matches.
- Homogeneity: One tag model (Intigeo C65-SUPER), one firmware duty cycle (6-s tests, 5-min bins, max 50), one species and colony, one study. All 7 deployments share the identical 0..50 lattice. Other Movebank GLS studies with wet counts use different lattices (Long-tailed Jaeger: 0..480 per 4 h) and are deliberately excluded.
- Risks: Thin volume: about 1.5M values (about 1.5 MB) behind a 259 MB verbose CSV (about 180 bytes per row), and only 7 natural samples, close to the soft minimum of about 5. There is no leaner source, and no other CC0 study on the same lattice was found (Dryad needs a token, Zenodo is blocked here). The kept signal is the complete native record, not an aggregate. The high fill at 50 and 0 (each about 35-47% in probes) stays under the 80% single-value warning. If accepted, the DWD sunshine candidate has a similar U-shaped bounded distribution, so the two could clone each other.
- Probe evidence: One-byte range GET on the accessory bitstream returned 206. The header is event-id,visible,timestamp,wet-count,sensor-type,... A 4 MB mid-file range probe gave 22,270 values: 51 distinct, H0 2.46 bits, top values 50 (10,532), 0 (7,651) and 49, zlib 3.80x, lzma 3.94x. Long runs of 50 (rafting) alternate with runs of 0 and bursty intermediate values. Event IDs run from 46155031538 to 46156528631, about 1.497M rows. The reference data shows 7 deployments, Migrate Technology Ltd. Intigeo C65-SUPER, retrieved Jan 2022.

Proposed by the autocollect scout on 2026-12-15 (transcript `.data/pipeline/logs/scout_8bit/scout.20261215_221951_354986.jsonl`).
