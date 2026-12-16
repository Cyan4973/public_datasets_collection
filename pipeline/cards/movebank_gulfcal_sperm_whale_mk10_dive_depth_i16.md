# Movebank Data Repository (CC0, Irvine et al. 2019): Sperm Whales Gulf of California 2007-2008, Wildlife Computers MK10 Archival-Tag 1-Hz Barometric Dive Depth per Deployment (27 tags), Integer Metres as Int16

- Candidate id: `movebank_gulfcal_sperm_whale_mk10_dive_depth_i16`
- Width: int16
- Quantity: Animal-borne pressure-sensor dive depth (barometric depth, integer metres, negative below surface), 1 s cadence, recorded by implanted Wildlife Computers MK10 PAT tags on sperm whales (Physeter macrocephalus)
- Source: https://datarepository.movebank.org/handle/10255/move.940
- Resources: https://datarepository.movebank.org/server/api/core/bitstreams/a5dc3831-4e4e-44b3-b02b-a7caa129af9e/content, https://datarepository.movebank.org/server/api/core/bitstreams/c1081457-feb3-4caf-8c21-6ca0d9efd8bd/content, https://datarepository.movebank.org/server/api/core/bitstreams/d9aab70e-a3cf-4c9a-9ce4-71dc148ce94a/content, https://datarepository.movebank.org/server/api/core/items/4c7988df-b55e-48f9-b227-46fbc0004fc8
- License: CC0-1.0
- License evidence: https://datarepository.movebank.org/server/api/core/bitstreams/d9aab70e-a3cf-4c9a-9ce4-71dc148ce94a/content
- License quote: Terms of Use: This data file is licensed by the Creative Commons Zero (CC0 1.0) license.
- Natural record: One tag deployment (one individual-local-identifier / tag-local-identifier) = its complete 1-Hz depth series in timestamp order
- Estimated samples: 27
- Estimated primary values: 5,700,000
- Estimated download bytes: 46,329,250
- Estimated primary bytes: 11,400,000
- Decode path: curl the 46.3 MB zip (single deflate member 'Sperm whales Gulf of California 2007-2008-accessory.csv', uncompressed 1,094,356,440 bytes, no zip64). Python zipfile (stdlib) streams the CSV. Columns: event-id, visible, timestamp, bar:barometric-depth, sensor-type, ..., tag-local-identifier, individual-local-identifier. Group by tag, sort by timestamp, parse depth floats that are all integral ('-64.0') -> int16 metres (range roughly -2000..+few m). Policy needed for empty depth / visible=false rows (drop and count, or fail).
- Novelty kind: new_quantity
- Measurement type: animal_dive_depth
- Instrument line: wildlife_computers_mk10_pat_archival_pressure_depth
- Archive collection: movebank_data_repository
- Novelty evidence: novelty.py --type animal_dive_depth: 0 members; the term is absent from --vocabulary. The URL match is only the shared movebank bitstream path pattern used by the 4 existing Movebank recipes (GLS light u8, e-obs ACC u16, Intigeo wet count u8, Lotek activity u8), which are different sensors and quantities; this study/file is not used. No sperm whale or dive-depth entries in attempts/dataset_status.tsv. Regime: integer slow walk clamped near 0 at the surface, with repeated deep foraging dives to hundreds of metres, |delta| mostly a few m/s and long near-constant runs. Unlike dense PCM/biopotential or smooth noisy images.
- Homogeneity: Single study, single species, single tag model (reference-data: 27/27 'Wildlife Computers, MK10 PAT'), single sensor column (bar:barometric-depth), integer-metre lattice, 1-s cadence seen in probe rows. One series, one component, no sibling axes.
- Risks: (1) Deployments range from ~2.5 h to ~5 weeks, so some samples are small (min ~9k values); median should be well over 1,000. (2) Sampling interval is unconfirmed for every tag (only the first tag inspected). The builder must check the per-tag dt and drop or flag any non-1-s tags. (3) Possible gaps or visible=false outliers need a documented policy. (4) The slow-walk series is highly compressible; Strict v2 distance to slowly varying 16-bit families (e.g. ctu_uhb_ctg_fhr_u16, snodas, isd) is untested. (5) Modest primary size (~11 MB) behind a 46 MB download, an acceptable ratio.
- Probe evidence: Range GET 0-131071 on the accessory zip -> 206. Local header method 8. Raw-inflating the prefix gave 18,188 CSV lines: header 'event-id,visible,timestamp,bar:barometric-depth,...', rows '2007-04-02 20:23:00.000,-64.0', then 20:23:01 -64.0, 20:23:02 -66.0 (1 Hz, integer m). Tail range GET -4096: central directory compressed 46,328,212 / uncompressed 1,094,356,440 bytes. Reference CSV: 27 deployments, all Wildlife Computers MK10 PAT, 2007-03 to 2008-07. Item metadata dc.rights.uri = http://creativecommons.org/publicdomain/zero/1.0/. README confirms CC0 and 'This file contains time-depth recordings.'

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_16bit/scout.20261216_020928_413323.jsonl`).
