# Sentinel-3 OLCI L2 WFR WQSF flag word, native uint64

`mpc_sentinel3_olci_wfr_wqsf_flag_word_u64` collects the `WQSF` raster from
six complete Sentinel-3A/3B OLCI Level-2 water, full-resolution (OL_2_WFR)
frames. Each frame comes from a different water regime and becomes one
sample. The data comes from the Microsoft Planetary Computer mirror of the
EUMETSAT products.

## Material

- **Quantity:** `WQSF`, "Classification flags, quality and science flags for
  Marine and Inland Waters pixels". This is the per-pixel packed flag word of
  the OLCI marine product. It is published as its own product member,
  `wqsf.nc`, as a CF flag variable.
- **Encoding (producer-native):** HDF5 little-endian `uint64` with 57
  `flag_masks`, one per bit 0..56. The file lists them out of bit order
  (TURBID_ATM, CLOUD_AMBIGUOUS and CLOUD_MARGIN follow CLOUD). Bit table
  (bit 0 = LSB):

  | bits | flags |
  |---|---|
  | 0–7 | INVALID, WATER, LAND, CLOUD, SNOW_ICE, INLAND_WATER, COASTLINE, TIDAL |
  | 8–15 | COSMETIC, SUSPECT, HISOLZEN, SATURATED, MEGLINT, HIGHGLINT, WHITECAPS, ADJAC |
  | 16–24 | WV_FAIL, PAR_FAIL, AC_FAIL, CHLOR_A_FAIL, OCNN_FAIL, KD_FAIL, TURBID_ATM, CLOUD_AMBIGUOUS, CLOUD_MARGIN |
  | 25–31 | BPAC_ON, WHITE_SCATT, LOWRW, HIGHRW, IOP_LSD_FAIL, BRDF_OOR, CLOUD_SHADOW |
  | 32–40 | ANNOT_ALPHA, HIGH_ABS_WATER, CHLOR_A_TURBID, UNCORR_GLINT, OWC_LOW_PROB, ANNOT_ABSOA, ANNOT_MIXR1, TURBID_WATER, ANNOT_HIGH_AOT |
  | 41–56 | RWNEG_O1 … O12, O16, O17, O18, O21 (negative water reflectance per band) |

  Bits 57..63 are unused, and build and verify assert they are zero. There
  is no `_FillValue`. Each word is kept whole, with no bit splitting,
  masking or remapping.
- **Sample:** one frame is the full `[rows][4865]` raster (rows = 4090 or
  4091, as stored), C order, little-endian, about 159 MB per sample. It is
  never tiled or cropped (collect, don't prepare).
- **Homogeneity:**
  - one variable (`WQSF`) and one fixed 57-entry flag table, checked on
    every file
  - one processor, `IPF-OL-2 08.01`, and one processing baseline,
    `OL__L2M.004.01.00`, from one centre (`MAR`, EUMETSAT)
  - one timeliness (NT) and one FR geometry
  - S3A and S3B run the same processor and are mixed.
  - Excluded:
    - `IPF-OL-2 08.00` / `OL__L2M.004.00.00` (seen 2026-06). It has a
      different, 56-entry table with no HIGH_ABS_WATER bit, so every later
      bit sits one position lower.
    - `OL__L2M.004.02.00` (seen from 2026-11-25).
    - the older `07.06` / `003.05.01` processing (seen 2026-01, used by
      the accepted CHL recipe).

## Width honesty (why uint64 is not hollow)

The card's central risk was an upper 32-bit word that is nearly empty.
Decoding full probe frames gave these shares of words with any bit in 32..56
set:

| probe frame | water / land / cloud (decoded) | upper-word share | distinct words | modal word |
|---|---|---|---|---|
| open Atlantic, 2026-11-12 (not pinned) | 0.89 / 0.05 / 0.03 | **0.870** | 109,206 | 0x4 at 0.041 |
| Mediterranean slot, rank 1 | 0.61 / 0.31 / 0.08 | **0.581** | 121,730 | 0x4 at 0.202 |
| Yellow/East China Sea slot, rank 1 | 0.63 / 0.32 / 0.05 | **0.487** | 128,951 | 0x4 at 0.211 |
| tidal coast, 2026-09-27 (not pinned) | — | 0.256 | 110,196 | 0x4 at 0.344 |
| inland lakes, 2026-10-19 (not pinned) | — | 0.160 | 77,582 | 0x4 at 0.685 |

The upper word is populated by:

- RWNEG_O12..O21: 15–61 % of pixels each in water frames
- OWC_LOW_PROB, ANNOT_ABSOA and ANNOT_MIXR1: a few % to 17 %
- TURBID_WATER, CHLOR_A_TURBID and HIGH_ABS_WATER: about 2 % in the turbid
  Yellow Sea

Maximum words reach `0x1ffffd2...` (bit 56). Bits 57..63 were zero in every
probe. Cross-check: the decoded WATER/LAND/CLOUD shares of the Mediterranean
frame (0.609 / 0.312 / 0.082) match its STAC `s3:saline_water` /
`s3:land` / `eo:cloud_cover` (61 / 31 / 8).

Inland-lake and land-heavy coastal frames have a hollow upper word, because
the land word `0x4` dominates them. The selection and content rule therefore
favour water-dominated frames:

- STAC `s3:saline_water >= 50`
- build-time rule: upper-word share ≥ 0.35
- build-time rule: modal-word share ≤ 0.40
- build-time rule: ≥ 10,000 distinct words

Each sample's upper-word share, per-bit counts and statistics are recorded in
the index, and the overall share is recorded in `build_summary.json`.

## Selection (discover.sh, 2026-12-24)

There are six slots. Each has a region box and a date window inside the
08.01 / 004.01.00 period. The archive is patchy in July and August 2026 and
dense from September to November.

| slot | region bbox [W,S,E,N] | window | regime |
|---|---|---|---|
| north_pacific_gyre | [-160,10,-130,30] | 07-10 .. 09-10 | oligotrophic open ocean, sun glint |
| mediterranean | [-6,30,36,46] | 09-10 .. 09-24 | oligotrophic basin with coasts and islands |
| yellow_east_china_sea | [118,25,128,40] | 09-10 .. 11-16 | sediment-laden turbid shelf |
| amazon_plume | [-52,-3,-42,7] | 09-24 .. 10-08 | river plume, CDOM/sediment |
| arabian_sea_gulfs | [48,12,62,28] | 10-08 .. 10-20 | desert-dust aerosol over water |
| patagonian_shelf | [-70,-56,-52,-36] | 10-20 .. 11-16 | austral-spring shelf blooms, Rio de la Plata |

For each slot, the STAC search uses:

- the slot bbox and window
- descending (daytime) passes
- `s3:saline_water >= 50`
- `eo:cloud_cover <= 40`

Client-side filters:

- The footprint centre (vertex mean of the item geometry) must lie inside the
  slot box. The item bbox is not used because it is inflated to the pole for
  high-latitude frames. Plain bbox intersection let frames that only clip the
  region win on low cloud.
- NT timeliness.
- An href ending `_MAR_O_NT_004.SEN3/wqsf.nc`.
- `s3:shape [4090|4091, 4865]`. Partial dumps exist, for example
  `[1354, 4865]`.

Eligible items are ranked by (`eo:cloud_cover` asc, `s3:saline_water` desc,
id). Walking the ranking, discovery:

1. HEADs the blob. Content-Length and Content-MD5 must equal the STAC
   `file:size` and `file:checksum`.
2. Reads the first 64 KiB. The header must say `OL__L2M.004.01.00` and
   `IPF-OL-2 08.01`.
3. Pins the first three items that pass. Between 4 and 13 items per slot
   were eligible.

The regions are disjoint seas, so no two samples can be adjacent frames of
one orbit. Dates run from July to November, and S3A and S3B are both used.
The pinned 18 files total 342,298,480 bytes.

A Southern Ocean ice-edge slot and an inland-lake slot were tried and
dropped:

- Only one Southern Ocean frame was centred south of 55° S with
  `s3:saline_water >= 50`, because of persistent cloud.
- Inland-lake frames are land frames (upper-word share 0.16).

Sizing: 6 × (4090|4091) × 4865 × 8 bytes ≤ 955,330,320 < 1 GB. A 7th frame
would exceed the cap. If every rank-1 frame passes, as the probes suggest,
the shapes give 955,252,480 bytes (four 4091-row and two 4090-row rasters).
The manifest totals are updated to the realized build.

## Scripts

- `discover.sh` plus `scripts/select_granules.py`: metadata-only selection
  (STAC search, blob HEAD, 64 KiB header range) that produced the pins.
- `download.sh`:
  1. Gets an anonymous Planetary Computer SAS (refreshed on retry, never
     logged).
  2. Runs resumable `curl -C -` with stall-based limits (no `--max-time`)
     for each pinned `wqsf.nc`.
  3. Checks exact size and MD5.
  4. Runs `scripts/wqsf.py validate`, which checks product_name, title,
     baseline, processor, institution, uint64 type, shape, chunking,
     shuffle+deflate, chunk count, the exact 57-entry `flag_masks` /
     `flag_meanings` table, and the absence of fill/packing attributes.
- `build.sh`:
  1. Runs a synthetic self-test: a two-level v1 chunk B-tree with reversed
     leaves, shuffle(8)+deflate chunks and edge chunks on both axes, checked
     byte-exact. It also covers lane order, filter-mask skip, missing-chunk
     and wrong-shuffle-size failures, and the content-rule boundaries.
  2. Decodes each slot's ranks in order.
  3. Writes `samples/<id>/olci_wfr_wqsf_flag_word_u64/<item_id>.bin` for the
     first passing rank.
  4. Writes `index/<id>/samples.jsonl` with shape, slot, STAC class shares,
     modal word and share, distinct count, upper-word share, the 57 per-bit
     counts, min/max word (from the stored uint64), baseline and sha256.
- `verify.sh`: `scripts/verify_wqsf.py` is an independent path that does not
  import `wqsf.py`:
  1. Looks up WQSF through the creation-order link index.
  2. Re-checks baseline and flag table.
  3. Inflates every chunk with a streaming decompressor and compares each
     sample row byte-lane by byte-lane (8 lanes) with the *shuffled* planes.
  4. Recomputes the statistics through `memoryview.cast('Q')`.
  5. Re-decodes rejected candidates to confirm they fail the rule.
  6. Checks the index, the build summary and the manifest totals.

Pre-download validation was done on scratch copies of probe files:

- the self-test
- `validate` on four real files (4090 and 4091 rows; 49 chunks of 585×695)
- a scratch build+verify with a fake slot whose rank 1 (inland frame) was
  correctly rejected in favour of its rank 2
- a one-bit corruption of a sample, caught by verify at the exact chunk,
  row and byte lane

## Novelty

- No WQSF recipe exists in `datasets/`, `staging/` or
  `attempts/dataset_status.tsv`.
- No 64-bit flag-word or bitfield family exists locally.
  `novelty.py --type surface_reflectance_qa_bitfield_raster` lists only:
  - MOD09A1 state (u16)
  - OLCI LFR LQSF (u32)
  - GOES-18 AICE PQI (u32)
- Nearest relatives:
  - `mpc_sentinel3_olci_lfr_lqsf_flag_word_u32` is the land product's flag
    word. It comes from a different product, file and processor (ESA land
    IPF 06.21), has a 25-bit table, and is 32-bit.
  - `mpc_sentinel3_olci_wfr_chl_oc4me_u8` is the same WFR product type but a
    different member (log-chlorophyll codes) and an earlier baseline.
- The novelty kind is new_quantity in a known archive. Strict v2
  (`strict_v2.py gate`, 2026-12-24) returns verdict OK, with no redundant
  series, fill warnings or interleave warnings:
  - best depth-3 bruteforce ratio: 9.85 (top op `tokenize_numeric_sorted`)
  - production gap: −0.82 % (at parity)
  - nearest feature neighbour: `appliances_energy_uci:appl_visibility`
    (fdist 0.297, above the 0.15 threshold; it has no 64-bit compression
    match)
  - nearest 64-bit compression neighbours:
    - `earthcraft_world_surface_heightmap_packed_u64` (fdist 0.47,
      d_bf 1.39)
    - TR `ndbc_wvht` (fdist 0.55)
    - neither is a clone

## Realized build (2026-12-24)

All six rank-1 frames passed the content rule, so no backups were used.
The build has 6 samples, 119,406,560 uint64 values and 955,252,480 bytes.
The overall upper-word share is 0.699.

| slot | item | rows | upper-word share | modal word | distinct words |
|---|---|---|---|---|---|
| north_pacific_gyre | S3B 2026-07-10 | 4091 | 0.744 | 0x8 at 0.172 | 119,631 |
| mediterranean | S3B 2026-09-17 | 4090 | 0.581 | 0x4 at 0.202 | 121,730 |
| yellow_east_china_sea | S3B 2026-10-07 | 4090 | 0.487 | 0x4 at 0.211 | 128,951 |
| amazon_plume | S3B 2026-09-24 | 4091 | 0.840 | 0x8 at 0.092 | 143,384 |
| arabian_sea_gulfs | S3A 2026-10-11 | 4091 | 0.864 | 0x8 at 0.054 | 76,081 |
| patagonian_shelf | S3B 2026-11-09 | 4091 | 0.676 | 0x4 at 0.242 | 69,908 |

Bits 57..63 are zero in every sample. The largest word is
0x1ffffd27b5c80c2 (bit 56 set).

## License

Copernicus Sentinel data legal notice (free, full and open; reproduction,
distribution and adaptation granted). Attribution: "Contains modified
Copernicus Sentinel data 2026".
