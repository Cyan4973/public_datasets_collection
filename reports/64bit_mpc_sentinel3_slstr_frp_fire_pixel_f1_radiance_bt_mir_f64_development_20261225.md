# Sentinel-3 SLSTR FRP per-fire-pixel F1 radiance float64 development

## Outcome

Accepted `mpc_sentinel3_slstr_frp_fire_pixel_f1_radiance_bt_mir_f64`. It collects the native float64 `F1_Fire_pixel_radiance` vector from 495 fire-rich Sentinel-3A/3B SLSTR Level-2 Fire Radiative Power granules (`SL_2_FRP`, NTC), one sample per 3-minute granule.

This is the corpus's first active-fire per-pixel radiance family. It is distinct from:

- `nasa_firms_modis_c61_country_fire_radiative_power_f32`: MODIS FRP in MW on a 0.1 MW decimal, a different instrument and quantity.
- `modis_active_fire_mask_u8`: a class raster.
- The other `mpc_sentinel3_*` recipes: OLCI, SRAL and SLSTR LST products, all different files.

The dataset id keeps `bt_mir` from the candidate card. `BT_MIR` is not emitted: it is a 0.01 K decimal Planck sibling of the primary, and the README documents why.

## Source and rights

- **Source:** Microsoft Planetary Computer collection `sentinel-3-slstr-frp-l2-netcdf`, asset `FRP_in.nc`, container `sentinel3euwest/sentinel-3`.
- **Access:** anonymous short-lived SAS, refreshed every 40 minutes and never logged.
- **Pin:** 495 STAC items, product baseline `_NT_004`, processor `IPF-SL-2-FRP 01.09` / `processing_baseline FRP_NTC.004.08.02`, sensing 2023-07-22 to 2024-10-04.
- **Plan file:** `granules.tsv` records href, `file:size`, STAC MD5, fire count and processor per granule. download.sh checks its sha256 (`911a42f2…50eae`), its 495 rows and the summed source size of 493,779,695 bytes.
- **License:** Copernicus Sentinel Data legal notice (Regulation (EU) No 377/2014, Delegated Regulation (EU) No 1159/2013). It grants free, full and open access for reproduction, distribution, communication to the public and adaptation. Required notice: "Contains modified Copernicus Sentinel data 2023-2024". This is the same evidence chain as the seven accepted `mpc_sentinel3_*` recipes. The STAC `proprietary` field is not relied on.

## Shape and conversion

- **Natural record:** the complete fire list (`fires` dimension) of one granule's `FRP_in.nc`.
- **Source representation:** `F1_Fire_pixel_radiance` is HDF5 IEEE binary64 little-endian, stored as one chunk of the full fire count with shuffle(8)+deflate. It has no fill value, scale or offset.
- **Download projection:** download.sh fetches only two byte ranges per granule: the first 64 KiB (superblock, heaps, object headers, chunk B-tree leaves) and the span holding the `Day_night` and F1 chunks. That is about 42 MB against 494 MB of whole files.
- **Conversion:** assemble the parts at their offsets in a zero-filled image of the exact file size, walk the metadata with the shared pure-stdlib `h5lite.py`, inflate, undo the 8-byte shuffle, and write the doubles verbatim in stored fire order. No sorting, rounding, unit change or fire filtering.
- **Selection:**
  - discover.sh: per region-season slot, STAC search plus a 32 KiB header probe of the 150 largest files.
  - Kept: processor 01.09 granules with ≥ 1,000 fires, chosen greedily by fire count, at most 60 per slot.
  - Removed: same-day overlapping passes (start within 24 h and footprint centre within 500 km of a chosen granule).
  - Result: 1,890 probed, 594 eligible, 82 near-duplicates skipped, 495 chosen.
- **Homogeneity:** one variable, unit, lattice and processor version. Every ascending granule is night-only and every descending granule is day-only, so each sample is one illumination regime.

## Accepted output

| Item | Value |
|---|---|
| Primary samples | 495 (S3A 246, S3B 249; 348 ascending/night, 147 descending/day) |
| Primary values | 1,340,221 (15.86 % day fires) |
| Primary bytes | 10,721,768 |
| Sample size | min 1,001, median 1,894, max 12,625 values |
| Value range | 0.12965 to 74.140 W m-2 sr-1 um-1, all finite and > 0 |
| float32-exact values | 0 |
| Per slot | southern_africa_2024 60, amazon_cerrado_2024 60, mainland_southeast_asia 53, southern_africa_2023 50, northern_australia 42, mexico_central_america 42, chaco_pantanal_2024 41, canada_boreal_2023 41, amazon_cerrado_2023 33, sahel_sudanian_savanna 30, siberia_far_east_2024 22, south_asia_spring 19, madagascar 2 |
| Fetched download | 42,155,895 bytes (parts dir 42,142,317) |
| Aggregate decoded SHA-256 (index order) | `67995bd65a41717ae39ccc1b3d9e31e975416e34902cd3e76716ae2237f7c308` |
| Strict v2 | OK. best_bf 2.264 (top op `zl.tokenize_numeric_sorted`), gap_pct +0.79, mode_share 0.0068. Nearest: `cfpb_hmda2023_lar_closing_costs_f64` discount points, fdist 0.099, d_bf 0.248, c_top3 0.468 (not a clone) |

## Judge checks

- **gate.py:** run on the staging recipe: PASS with no warnings; totals equal the manifest.
- **verify.sh:** run myself: 495 samples verified. verify_frp.py does not import frp.py. It does its own part assembly, creation-order link lookup, layout, filter and TREE parse and streaming inflate, and compares byte lanes against the shuffle planes. It also recomputes every index field and the manifest and summary totals.
- **build.sh:** local only (parts under `.data/downloads/<id>/parts/`), with a synthetic decoder self-test first.
- **h5lite.py:** matches the accepted `mpc_sentinel3_olci_wfr_wqsf_flag_word_u64` copy except for the docstring note.
- **Bytes** (stdlib `struct`, scratch under `/tmp/autocollect/<id>/`):
  - Inverting Planck at 3.742 um gives minimum brightness-temperature gaps of 0.0098 K, with 85–94 % of gaps within 0.1 of a whole 0.01 K step, on both day and night granules. This confirms the claimed Planck image of a 0.01 K lattice.
  - About 90 % of distinct values need 16–17 repr digits, and the low mantissa byte takes all 256 values. These are genuine double-precision arithmetic tails; nothing was widened by the recipe.
  - Distinct share per sample is 0.32–0.93; zlib -9 ratio is 1.09–1.91.
  - No 16-value window is shared between any two samples: no duplicate, overlapping or concatenated records.
- **Rights:** I opened the Copernicus legal notice PDF and confirmed the reproduction, distribution and adaptation grants and the attribution wording. The download logs contain 0 occurrences of `sig=`, and no credentials appear in any script.
- **Novelty:** novelty.py `--url` crashes on a bracketed URL elsewhere in the corpus (a tool bug), so I used `--terms` and grepped the manifests and registry by hand.
  - SL_2_FRP, slstr-frp and fire_pixel appear in no accepted manifest or registry row.
  - Downstream `le-u64` has no fire or radiance family.
  - `--type active_fire_pixel_radiance` and `--instrument SLSTR` have 0 members.
  - Labelled `new_quantity`, not `new_modality`: satellite radiometry and FRP exist at other widths.
- **Documentation flaws (not blocking):**
  - The id contains `bt_mir` although BT_MIR is not emitted.
  - The README and manifest describe night fires as spanning "about 0.16–15 in the probes". In fact 170 of the 348 night granules exceed 15, and the night maximum is 74.1.
