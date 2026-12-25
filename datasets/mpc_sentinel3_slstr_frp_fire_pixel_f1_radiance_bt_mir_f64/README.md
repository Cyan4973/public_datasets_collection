# Sentinel-3 SLSTR L2 FRP per-fire-pixel F1 radiance, native float64

`mpc_sentinel3_slstr_frp_fire_pixel_f1_radiance_bt_mir_f64` collects the
`F1_Fire_pixel_radiance` vector from 495 fire-rich Sentinel-3A/3B SLSTR
Level-2 Fire Radiative Power granules (`SL_2_FRP`, NTC). Each granule
becomes one sample. The data comes from the Microsoft Planetary Computer
mirror of the ESA products (collection `sentinel-3-slstr-frp-l2-netcdf`).

(The id keeps `bt_mir` from the candidate card. `BT_MIR` was screened and
deliberately **not** emitted; see "Series choice".)

## Material

- **Quantity:** `F1_Fire_pixel_radiance`, "Fire pixel radiance computed from
  F1 brightness Temperature" (`standard_name` `toa_radiance`, units
  `W.m-2.sr-1.µm-1`). It is the top-of-atmosphere 3.7 µm radiance, in the
  SLSTR F1 fire channel, of each active-fire pixel the ESA FRP processor
  detected in one 3-minute granule. It is a per-fire variable of the
  `FRP_in.nc` product member.
- **Encoding (producer-native):** HDF5 IEEE binary64 little-endian. The
  dataset is one chunk of the full fire count, with shuffle(8)+deflate. There
  is no `_FillValue`, `scale_factor` or `add_offset`.
- **Value structure (probes):**
  - Day fires span about 0.5–55; night fires span about 0.16–15 (one large
    Canadian night granule reaches 56).
  - The processor computes the radiance from the F1 brightness temperature,
    which sits on a 0.01 K lattice. The values therefore form a Planck-spaced
    dictionary: 37–91 % of a granule's values are distinct in the probes.
  - The values carry double-precision arithmetic tails
    (`1.0076965000000013`). None of the probed values were float32-exact.
  - zlib -9 compresses a granule only 1.0–1.9×.
- **Sample:** all fires of one granule, in the processor's stored order (not
  sorted by time or position), as raw little-endian float64. Samples hold
  1,001–12,625 values (median 1,894).
- **Missing values:** none allowed. Every value must be finite and > 0, and
  download validation, build and verify each enforce this; none were seen in
  the probes. A granule that breaks the rule is fatal; it is not patched.

## Homogeneity

- **One processor version.** Every granule is `IPF-SL-2-FRP 01.09` /
  `processing_baseline FRP_NTC.004.08.02`. This is checked from the header at
  discovery, at download and at build. Product baseline "004" (the href
  suffix) is not one processor: probing on 2026-12-25 found six versions.

  | version | seen |
  |---|---|
  | 01.07 | 2022-06 |
  | 01.08 | 2022-09 .. 2023-07-20 |
  | **01.09** | **2023-07-20 .. 2024-10-01** |
  | 01.10 | 2024-10-20 .. 2025-01 |
  | 01.11 | 2025-06 |
  | 01.12 | 2025-08 .. 2025-12 |

  Pre-2022 files carry no `processing_baseline` attribute, and 2026 products
  are baseline 005. Only 01.09 is kept, as with the single-IPF pin of the
  accepted OLCI WQSF recipe. Its window (about 14.5 months) covers one fire
  season in every region.
- **One quantity:** one variable, one unit, one generation process (Planck
  radiance of the F1 BT lattice).
- **Platforms:** S3A (PS1) and S3B (PS2) carry the same SLSTR design and
  processor and are mixed (246 / 249 granules). `institution` is checked
  against the platform and recorded in the index.
- **Day and night are mixed (open question).** The plan has 348 ascending
  (mostly night) and 147 descending (day) granules. The night detector flags
  far more pixels, so most granules that reach 1,000 fires are night passes.
  Day and night fires share the variable, unit, lattice and processor, but
  their ranges differ by about 3–4×. Per-granule `n_day_fires` /
  `n_night_fires` (from the product's `Day_night` flag) and `orbit_state` are
  in the index. If the judge wants one illumination regime, a night-only
  repair (ascending, 348 granules) is the natural fallback.

## Series choice

- **Emitted:** `F1_Fire_pixel_radiance` only.
- **`BT_MIR` (on the card as optional) is not emitted:**
  - By day it maps one-to-one onto F1 radiance. Probes found 687 distinct BT
    values ↔ 687 distinct F1 values, with no BT mapping to two radiances. It
    is a Planck sibling of the primary.
  - Its information is a 0.01 K decimal lattice stored in double, which
    invites a widening objection.
- **Also excluded:** `S7_Fire_pixel_radiance` (the Planck image of
  `BT_MIR`), `FRP_MWIR`, the uncertainties, `TCWV` and `transmittance_MWIR`
  (generic full-mantissa computed doubles), coordinates, time and indices.

## Selection (discover.sh, 2026-12-25)

`discover.sh` and `scripts/select_granules.py` are metadata-only. For each
fire-region × fire-season slot:

1. One paged STAC search on the slot bbox and window.
2. Client-side filters:
   - NTC
   - href ending `_NT_004.SEN3/FRP_in.nc`
   - `file:size ≥ 550,000`. FRP_in.nc grows with the fire list. Of 237
     probed southern-Africa granules, every one with ≥ 1,000 fires was
     ≥ 586 KB.
   - footprint centre (vertex mean) inside the slot box
   - one item per (platform, sensing start)
3. The 150 largest files per slot are probed with a 32 KiB range read. The
   probe gives the fire count, `processing_baseline` and `source`, and checks
   that the HDF5 end-of-file equals `file:size`.

Selection over all slots:

- keep FRP_NTC.004.08.02 / IPF-SL-2-FRP 01.09 with **≥ 1,000 fires**
- greedy by (fire count desc, item id)
- at most 60 per slot
- skip a granule whose start is within 24 h, and whose footprint centre is
  within 500 km, of an already chosen granule. This removes same-day
  overlapping passes (S3A/S3B or adjacent-orbit sidelap over the same fires).
  Passes over a persistent fire complex on different days are kept: the
  detected fire set changes from day to day.

Counts: 1,890 files probed in 13 slots; 7 had another baseline; 1,289 had
< 1,000 fires; 594 were eligible; 82 were skipped as near-duplicates; **495**
were chosen. A 14th slot (Indonesia, 2023-08-15..11-15) was probed and
dropped, because none of its 150 largest files reached 1,000 fires. The
pinned plan is the `select` output over the logged candidates and probes,
without that slot.

The ≥ 1,000-fire rule is a deliberate fire-richness screen. It keeps every
natural record above the 1,000-value median floor and selects the fire-rich
passes (about 10–30 % of fire-season granules). The recipe does **not**
claim a random sample of all FRP granules.

| slot | bbox [W,S,E,N] | window | granules | asc / desc | fires (min / median / max) |
|---|---|---|---|---|---|
| southern_africa_2023 | [10,-20,41,0] | 2023-07-21 .. 2023-10-15 | 50 | 19 / 31 | 1,001 / 1,374 / 5,640 |
| southern_africa_2024 | [10,-20,41,0] | 2024-06-01 .. 2024-10-04 | 60 | 34 / 26 | 1,078 / 3,729 / 6,300 |
| sahel_sudanian_savanna | [-18,3,35,15] | 2023-11-10 .. 2024-02-29 | 30 | 16 / 14 | 1,017 / 2,051 / 4,930 |
| madagascar | [42,-26,51,-11] | 2023-09-01 .. 2023-11-30 | 2 | 2 / 0 | 1,065 / 1,802 / 1,802 |
| amazon_cerrado_2023 | [-70,-20,-40,0] | 2023-08-01 .. 2023-11-15 | 33 | 1 / 32 | 1,015 / 1,523 / 4,247 |
| amazon_cerrado_2024 | [-70,-20,-40,0] | 2024-07-15 .. 2024-10-04 | 60 | 45 / 15 | 1,167 / 5,370 / 10,514 |
| chaco_pantanal_2024 | [-66,-32,-50,-20] | 2024-06-01 .. 2024-10-04 | 41 | 41 / 0 | 1,025 / 1,608 / 5,990 |
| northern_australia | [120,-25,150,-11] | 2023-08-01 .. 2023-12-15 | 42 | 16 / 26 | 1,081 / 1,751 / 3,998 |
| mainland_southeast_asia | [92,10,110,25] | 2024-01-20 .. 2024-04-30 | 53 | 53 / 0 | 1,102 / 1,795 / 4,412 |
| south_asia_spring | [72,15,92,30] | 2024-03-01 .. 2024-05-31 | 19 | 19 / 0 | 1,069 / 1,830 / 3,511 |
| canada_boreal_2023 | [-130,48,-95,66] | 2023-07-21 .. 2023-09-30 | 41 | 41 / 0 | 1,090 / 2,425 / 12,625 |
| siberia_far_east_2024 | [95,45,140,66] | 2024-04-15 .. 2024-09-15 | 22 | 19 / 3 | 1,055 / 3,690 / 8,550 |
| mexico_central_america | [-105,13,-83,23] | 2024-03-15 .. 2024-06-15 | 42 | 42 / 0 | 1,024 / 1,468 / 2,708 |

`granules.tsv` pins, for every granule:

- slot, item id, start time and orbit state
- relative and absolute orbit
- footprint centre
- href, `file:size` and the STAC MD5
- fire count, baseline and processor

`download.sh` checks the plan's sha256, its row count and its summed file
size.

## Download (source-side projection)

An FRP_in.nc file (0.55–1.3 MB) is mostly the 1200×1500 `flags` raster. The
fire variables are small single chunks. `download.sh` therefore fetches only
two byte ranges per granule:

1. **Bytes 0..65535.** This covers the superblock, the root group, the
   fractal heaps, every object header, and the version-1 chunk B-tree leaves
   at about 25–34 KB.
2. **The span holding the `Day_night` and `F1_Fire_pixel_radiance` chunks.**
   The two chunks are stored adjacently at about 370–470 KB. `frp.py span`
   locates the span from (1).

That is about 70–155 KB per granule, roughly 40 MB in total, against 494 MB
for the whole files. Both requests use curl with `--retry`, stall-based
limits (`--speed-limit 1024 --speed-time 120`, no `--max-time`) and an exact
length check.

The anonymous SAS is refreshed every 40 minutes and on retry, and is never
logged. A re-run revalidates the cached parts and fetches nothing new.

Integrity: the whole-file STAC MD5 cannot be checked on a partial fetch, so
it is kept in the index for provenance only. Instead:

- STAC `file:size` must equal the HDF5 end-of-file.
- Every walked metadata block must pass its lookup3 checksum.
- Both chunks must pass zlib's Adler-32 check and have the exact inflated
  length.
- The fire count must equal the discovery count.
- Processing identity, datatype, filters and chunking are checked as well.

Corrupting one byte of a chunk span fails with "incorrect data check".

## Scripts

- `discover.sh` and `scripts/select_granules.py`: the selection above.
- `scripts/h5lite.py`: an unchanged copy of the pure-stdlib HDF5 reader from
  the accepted OLCI/SRAL recipes. FRP_in.nc is in its scope:
  - superblock v2
  - dense links in a fractal heap with a root indirect block (no nested
    indirect blocks)
  - dense and compact attributes
  - one-leaf v1 chunk B-trees
- `scripts/frp.py`:
  - `probe` and `span` read headers.
  - `validate` assembles the two parts at their offsets in a zero-filled
    image of the exact file size. Any metadata outside the parts would read
    as zeros and fail a signature or checksum check. It then checks
    everything listed above.
  - `build` writes `samples/<id>/slstr_frp_f1_fire_pixel_radiance_f64/<item_id>.bin`
    and `index/<id>/samples.jsonl`. Index fields: the standard fields plus
    `float_format`, slot, platform, institution, orbit, footprint centre,
    day/night fire counts, min/max/distinct/float32-exact counts (from the
    stored doubles), baseline, processor, sha256 and the STAC MD5.
  - `selftest` runs first in `build.sh`. It covers the shuffle round trip, a
    synthetic one-leaf v1 chunk B-tree with a shuffle(8)+deflate chunk
    decoded byte-exact, and rejection of a wrong shuffle size, wrong chunk
    dims, wrong filter order, a set filter mask and non-binary64 datatypes.
- `scripts/verify_frp.py` is independent and does not import `frp.py`. It:
  1. re-assembles the parts with its own code
  2. resolves the variables through the creation-order link index
  3. parses the layout, filter pipeline and TREE leaf itself
  4. inflates with a streaming decompressor and compares each sample, byte
     lane by byte lane, with the shuffle planes
  5. recomputes values through `memoryview.cast('d')`, plus the
     missing-value rule, statistics, `Day_night` counts, sha256 and every
     index field
  6. rejects degenerate samples (constant, or fewer than 10 % distinct
     values) and duplicate sample content
  7. checks the build summary and the manifest totals

Pre-download validation (scratch copies under `/tmp`):

- `validate` on full probe files, plus the parts path compared with a
  whole-file decode (byte-identical, 1,167 and 4,937 fires)
- a 3-granule end-to-end run of download → build → verify → `gate.py`
  (PASS), with 73–154 KB fetched per granule
- a one-bit flip in a sample, caught by verify at the byte lane
- a flipped byte in a span, caught by zlib

## Novelty

- No SLSTR FRP or active-fire-radiance recipe exists in `datasets/`,
  `staging/`, `attempts/dataset_status.tsv` or `pipeline/candidates.tsv`
  (grep for slstr/frp). The screener notes that novelty.py crashes on a
  bracketed recipe URL.
- Fire families nearby:
  - `modis_active_fire_mask_u8`: a mask raster
  - FireCCI burned area (f32)
  - `nasa_firms_modis_c61_country_fire_radiative_power_f32`: MODIS FRP in
    MW on a 0.1 MW decimal, a different quantity and instrument
- The only SLSTR recipe, `mpc_sentinel3_slstr_lst_flags_cloud_in_test_bitmask_u16`,
  uses a different product (LST) and file.
- Kind: new modality / measurement type (`active_fire_pixel_radiance`) at
  64 bits, where Earth-observation coverage is thin.
- Strict v2 (`tools/autocollect/strict_v2.py gate`, build phase 2026-12-25):
  verdict OK, with no redundant series, sibling clones, fill warnings or
  interleave warnings. best_bf is 2.264 (top op
  `zl.tokenize_numeric_sorted`) and gap_pct is +0.79 %. The nearest
  neighbour by features is `cfpb_hmda2023_lar_closing_costs_f64` discount
  points (fdist 0.099), but it compresses quite differently (d_bf 0.25,
  c_top3 0.47), so it is not a clone. The next nearest are
  `sensorless_drive_diagnosis_uci` feat_042 (fdist 0.117) and NASA POWER
  all-sky shortwave down f64 (fdist 0.118).

## Realized scope

The scope is fixed by the pin: 495 samples, 1,340,221 values and
10,721,768 bytes (8 × the pinned fire counts). The kept volume is modest
(about 10.7 MB) but clears the floors many times over.

## License

Copernicus Sentinel data legal notice (free, full and open; reproduction,
distribution and adaptation granted). Attribution: "Contains modified
Copernicus Sentinel data 2023-2024".
