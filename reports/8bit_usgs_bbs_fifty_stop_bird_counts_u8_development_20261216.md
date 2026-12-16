# USGS Breeding Bird Survey 50-stop counts uint8 development

## Outcome

Accepted `usgs_bbs_fifty_stop_bird_counts_u8` from the immutable 2026 release of
the USGS North American Breeding Bird Survey dataset (1966-2025).

There is one primary series, `bbs_stop_count_u8`. It holds the native integer
counts of individuals of one species detected by a trained observer in a
3-minute point count at each of the 50 stops of a ~24.5 mi roadside route.
This is the first field-survey wildlife abundance family in the corpus.
Nothing comparable exists locally, in the registry, in the ledger or
downstream. Strict v2 measured it OK against every wired 8-bit family.

## Source and rights

- Source: USGS ScienceBase item `6a0b0b0ab66b0188da36aedd`, "2026 Release -
  North American Breeding Bird Survey Dataset (1966 - 2025)", DOI
  10.5066/P144YU3S, published 2026-05-28
- Resource: `50-StopData.zip`, 68,998,320 bytes
- Provider MD5: `af3a5533a78a386760540f70d80cb240`
- SHA-256: `eed5fc264a1af6074783685de96b433b1d5ce4a1f8e09528449dbd4f9ba03204`
- Members: `50-StopData/Fifty1.csv` .. `Fifty10.csv`, 1,752,366,475
  uncompressed bytes, 57-column header
  `RouteDataID,CountryNum,StateNum,Route,RPID,Year,AOU,Stop1..Stop50`
- License: CC0-1.0. The item `rights` field reads "This work is marked with
  the Creative Commons Zero v1.0 Universal (CC0-1.0) public domain dedication".
  This item-level grant covers every file of the release, including
  `50-StopData.zip`. Citation is requested, not required.

`download.sh` checks the item id, the title, the CC0 rights text, the file
size and the MD5. It then fetches the ZIP in one GET (ScienceBase ignores
Range) with a stall guard and up to 5 fresh attempts. It checks size, MD5 and
the pinned SHA-256, validates the exact member list and headers, and fully
decodes every member so the CRC is checked.

## Shape and conversion

- Natural record: one BBS route (`CountryNum`, `StateNum`, `Route`), the
  survey's persistent monitoring unit. A sample holds every kept standard-run
  species record of that route in source order: year-major, species (AOU)
  sorted within each run. It is written row-major as a `[records × 50 stops]`
  matrix.
- Conversion: `int(StopN)` is written unchanged as one uint8 byte. There is no
  remap and no clipping. No zero rows are fabricated: a species row exists
  only if the species was detected at some stop on that run.
- Generation process: only RPID 101 (standard protocol runs) is kept. 24,637
  of 4,551,591 source rows (0.54%) are excluded: RPID 102, 103, 104, 203, 501
  and 502.
- Over-range policy: any species-run record with a stop count above 255 is
  dropped whole and logged in `ingest_stats.json`. That is 1,090 of 4,526,954
  standard records and 1,334 values. They are mostly flocking or colonial
  species (Cliff Swallow, Canada Goose, European Starling, gulls) with maxima
  of 257 to 6,170.
- IDs, species codes, year and route numbers are recorded only in
  `samples.jsonl`, never as series.

## Accepted output

- Source rows: 4,551,591. Standard records: 4,526,954. Kept records:
  4,525,864
- Primary samples: 5,108 routes in 62 states/provinces (3,955 US, 1,153
  Canada)
- Primary values: 226,293,200
- Primary bytes: 226,293,200
- Minimum sample: 250 values. Median: 43,250. Maximum: 134,700. 12 routes
  have under 1,000 values.
- Kept years: 1967-2025. Stop-level data are dense from 1997, and pre-1997
  runs are 289 of 86,035. There are no 2020 runs. The one 1966 run had two
  records, both over 255, so both were dropped.
- Value distribution: 0 86.28%, 1 8.66%, 2 3.01%, 3 0.92%. 248 distinct
  codes. Observer heaping at 10, 15, 20, 25, 50, 100, 150, 200 and 250.
- Strict v2: OK. Nearest family is `tr_ood:chemin_eda_coka_photon_count_map_u8`
  (fdist 0.194, d_bf 0.31, c_top3 0.36). best_bf 10.97 with top op
  `zl.sparse_num`, gap_pct -1.31.

The fill warning (86.3% zeros) is a genuine property of point-count data.
Every zero is a recorded non-detection at a stop for a species seen elsewhere
on the run.

## Judge checks

- `python3 tools/autocollect/gate.py staging/usgs_bbs_fifty_stop_bird_counts_u8`:
  PASS, no warnings.
- `bash staging/usgs_bbs_fifty_stop_bird_counts_u8/verify.sh`: succeeded on my
  own run, with independent re-parse, all 5,108 SHA-256s matching, and drop
  counts 1,090 / 1,334 re-derived.
- build.sh reads only the local ZIP; there are no network calls in build or
  verify, and no credentials anywhere.
- Bytes: I rebuilt `route_c124_s04_r001` with my own parser and it is
  byte-identical (13,650 bytes). Across the whole output there are 0 all-zero
  50-stop records and 0 duplicate sample hashes. Ten random samples range
  from zero share 0.81 to 0.88, route max 9 to 204, zlib ratio 0.10 to 0.23.
  The source order is monotonic (country, state, route, year), with AOU
  sorted inside each run.
- Rights: I read the downloaded item JSON. The CC0-1.0 rights field and the
  file list including `50-StopData.zip` are as described.
- Novelty: the URL, term and breadth-key searches (novelty.py and grep of
  `datasets/` and `attempts/dataset_status.tsv`) found no BBS or wildlife
  survey family. The only same-host recipe is
  `usgs_nshm2023r2_conus_hazard_curve_afe_f64`, a different item.
  `novelty.py --url` crashed inside the tool on the ScienceBase host, so I
  checked that host manually.
- Novelty label: `new_source`, not `new_modality`. The quantity and source
  are new, but sparse zero-inflated u8 count arrays (photon counts, EM
  counting frames, biologger wet counts) already exist at this width.
