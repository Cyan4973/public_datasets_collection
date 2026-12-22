# ATLAS simulated low-level channel readout: per-event idx, uint32 (development)

## Outcome

Accepted `cern_opendata_atlas_zee_lowlevel_channel_idx_u32` after two documentation-only repair cycles.

The family is the publisher's per-event 1-D channel-ordering index (`idx`) of every fired readout channel in Geant4-simulated ATLAS collision events. It is new to the corpus as a quantity: the accepted CERN/ATLAS recipes come from other records and hold calorimeter voxel energies, HepMC status codes, vertex positions and LHE parton kinematics.

Sorted sparse u32 address lists already exist in the corpus (EMPIAR EER electron event index, ISIS SANS2D pixel id, AIA spike pixel index). This one is distinct on the bytes: Strict v2 rates it OK, with production gap -5.35%.

## Source and rights

- Record: CERN Open Data Portal record 15009, "Simulated low-level channel readout for Z->ee+jets decays in the ATLAS detector".
  - DOI 10.7483/OPENDATA.ATLAS.53PM.J6PS, note ATL-PHYS-PUB-2021-002.
  - 119,545 events.
- Files:
  - `z2e2j_zz4e_csv_data.tgz`: 9,574,309,832 B, adler32:012176e0.
  - `read_example.py`: 1,106 B, adler32:140444ad. Used for schema validation only.
- Bounded subset: bytes 0..749,999,999 of the tgz, fetched by HTTP Range.
  - Whole-prefix sha256: `69067cca1d89c00b29b8e383a4fc57c993c6ba6ba24760d1688114d105db630c`.
  - download.sh pins the sha256 of the first 32 MB and requires an ETag carrying 012176e0.
- License: CC0-1.0. The portal terms of use state "All metadata and datasets in the CERN Open Data Portal are made available under the terms of the CC0 waiver." The record has no license field of its own (`license: None`), which is the same basis as the accepted `cern_opendata_atlas_fastcalo_photon_voxel_energy_f32`.
- The data are Monte Carlo simulation, with no personal data.

## Shape and conversion

Each natural record is one event CSV: tab-separated and header-less. Tracker rows have 17 fields and calorimeter rows have 14. A sample is the complete column 2 (`idx`) of one event, in stored order, parsed from decimal text and written as little-endian uint32. There is no sort, remap, delta or concatenation.

The build does the following:
- stream-inflates the prefix;
- parses ustar/pax headers by hand, with checksums verified;
- keeps every member that lies entirely inside the prefix and drops the one truncated tail member;
- treats any field-count, subdetector-pairing, range or ascending-order violation as fatal.

verify.sh re-derives everything with `tarfile` and `csv` and compares bytes, index rows and stats.

Semantics, as documented in the manifest and confirmed by the judge:
- LAr and Tile `idx` are stable cell indices.
- Pixel and SCT `idx` are event-dependent positions whose relative order is canonical across events. They are not stable channel IDs.
- In the tracker, steps do not encode spatial adjacency.

## Accepted output

- Complete events kept: 9,409, all under `zej/`. The tail member dropped is `zej/acddf31b-5b1f-498d-9b1e-4a5bb579800b_nevts1_evtid00000035_graphcnn_4l_0j.csv`.
- Inflated bytes scanned: 3,609,400,772.
- Primary samples: 9,409.
- Primary values: 26,242,340.
- Primary bytes: 104,969,360.
- Values per sample: min 473, median 1,728, max 22,841. 1,359 samples are under 1,000 values.
- idx range: 1,774 to 115,241,187 (27 bits).
- Per-subdetector idx ranges and row counts:

  | subdetector | idx min | idx max | rows |
  |---|---:|---:|---:|
  | Pixel | 1,774 | 115,053,464 | 7,839,699 |
  | SCT | 21,804,850 | 115,053,535 | 15,407,672 |
  | LAr | 115,053,536 | 115,232,411 | 2,595,600 |
  | Tile | 115,236,004 | 115,241,187 | 399,369 |

- Duplicate payloads: 0.
- Aggregate SHA-256: `589ccabb3d696e930667065638bc2f7fc3827d0c3aace3abc23c44f52ee0eb03`.
- Strict v2: OK.
  - best_bf 2.86 (`zl.delta_int`), gap -5.35%.
  - Nearest family `tr_ood:zenodo_marine_dom_mz_f32` at fdist 0.2716, d_bf 0.25, c_top3 0.25.
  - No redundant series, sibling clones, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I ran it myself (rc 0) and got `verify_ok samples=9409 values=26242340 bytes=104969360 median=1728 idx_max=115241187`.
- **Prefix hash:** the local prefix sha256 equals the manifest value.
- **Local-only build:** confirmed by reading `atlas_zee_idx.py`. No credentials in any script.
- **Bytes:** decoded with `struct` on 15 samples (fixed and random). All are strictly ascending, and sha256 and min/max match the index.
  - Top-byte histogram over 400 random samples: 0–5 each 43–65k, 6: 803k.
  - Bit length reaches 27.
  - Log2-step histogram: 0 is 388k, peaks at 7 and 9, tail to 2^22.
- **Semantics:** re-measured on the raw CSVs of the first 300 events of the prefix.
  - LAr/Tile hwid and idx agree in both directions in 38,573/38,573 repeat observations.
  - Pixel/SCT: the same hwid gives the same idx in 22/80,937 cases, and the same idx value gives the same hwid in 54/80,937 cases.
  - A recurring tracker idx stays in the same layer only 19% of the time.
  - Cross-event pairwise order concordance is 99.949% (100k random shared-hwid pairs).
  - Every figure added in repair 2 reproduces exactly:
    - the step lattice;
    - the delta-1 rate versus distance: Pixel 27.7% vs 23.5%, SCT 36.0% vs 34.1%;
    - the `2347909/2347910/2347911` example at about 100 mm separation;
    - the recurring offsets -191,299 (0.011%) and -241,569 (0.006%).
  - Grep: no remaining claim that tracker steps encode adjacency.
- **Rights:** I fetched the portal terms page myself and confirmed the CC0 sentence. `record.json` has `license: None` and type Dataset/Simulated.
- **Novelty:**
  - `novelty.py --terms` matches only this candidate.
  - `--type/--instrument/--archive` returns 0/0/0.
  - `--url` crashes in the tool, so I grepped by hand for record 15009 / ATL-PHYS-PUB-2021-002 / z2e2j / 53PM.J6PS: no other use.

### Errata (non-blocking, recorded for a future maintenance pass)

- The manifest's `semantic_meaning` and the README say the tracker idx differences between events are "event-dependent offsets of order 1e5-1e6". The judge measured much larger offsets: median |offset| 5.84M (p10 0.68M, p90 28.5M), only 11.5% in [1e5, 1e6), and 86.7% ≥ 1e6. The qualitative claims (not stable, no dominant value, canonical order) are correct.
- The README's SCT step row lists 1, 144 and 143 but omits step 2 (1.4%), which is more frequent than 143 (0.9%). Each listed percentage is correct.
