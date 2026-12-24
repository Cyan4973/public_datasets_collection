# Middlebury 2014 ground-truth disparity float32 development

## Outcome

Accepted `middlebury_stereo_2014_gt_disparity_pfm_f32`. It holds every publicly released Middlebury 2014 ground-truth disparity map of the left view (`<Scene>-perfect/disp0.pfm`), 23 scenes, as native little-endian IEEE float32 subpixel disparity rasters.

Stereo disparity already exists locally at other widths:
- `middlebury_stereo_2005_2006_fullsize_gt_disparity_u8`: integer-pixel PNG maps from different scenes, years and files, made with an older ground-truth pipeline.
- `dsec_lidar_gt_event_disparity_u16`: KITTI-convention ×256 codes.

The novelty is therefore new content in a known modality: the first float32 subpixel disparity family, from a distinct dataset release. It is not a new modality, and it is not the same source file at another width.

## Source and rights

- **Source:** Middlebury College stereo vision page, https://vision.middlebury.edu/stereo/data/scenes2014/, files `datasets/<Scene>-perfect/disp0.pfm`.
- **Files:** 23 PFMs, 512,067,985 B. Each file's width, height, size and sha256 (equal to the server's `sha256-` ETag) are pinned in `scripts/resources.tsv`.
- **Scope:** the scenes2014 page links exactly 23 scenes with ground truth. The 10 evaluation test scenes (Australia, Bicycle2, Classroom2, Crusade, Djembe, Hoops, Livingroom, Newkuba, Plants, Staircase) are marked "GT hidden" and are not fetched. The 2014 total of 33 datasets = 23 + 10.
- **Rights:** an explicit rightsholder grant on the main data page: "We grant permission to use and publish all images and disparity maps on this website. However, if you use our datasets, we request that you cite the appropriate paper(s): ... [5] for the 2014 and 2021 datasets."
  - It is recorded as `LicenseRef-Middlebury-Stereo-Permission`.
  - No non-commercial or no-derivatives clause is stated.
  - It is the same grant as the accepted 2005/2006 recipe.
  - `download.sh` re-checks that the sentence and the 2014 → [5] mapping are still published.
- **Citation [5]:** D. Scharstein, H. Hirschmüller, Y. Kitajima, G. Krathwohl, N. Nesic, X. Wang, P. Westling. *High-resolution stereo datasets with subpixel-accurate ground truth.* GCPR 2014.

## Shape and conversion

Each natural record is one complete left-view ground-truth disparity map of one scene.

**Parsing and payload copy**
- The PFM header (`Pf\n<W> <H>\n-0.003922\n`, 23 bytes) is parsed as three newline-terminated lines.
- The parser requires single-channel `Pf`, a negative scale (little-endian) and `header + W·H·4 == size`.
- The float32 payload is then copied byte for byte.
- No row flip: the samples keep the PFM's bottom-to-top row order, and `sample_axes` and the index `row_order` say so.
- The PFM scale magnitude (1/255) is a writer convention and is not applied.

**Missing values**
- IEEE `+inf` is the source's unknown-disparity code and is kept in place.
- Each index row records `missing_value_code="+inf"`, `inf_count` and `inf_fraction`.
- Index min/max cover finite values only, computed from the stored float32.
- NaN or -inf is fatal.

**Exclusions**, each kept out to preserve one regime with no sibling clones:
- `disp1.pfm`: the right-view sibling
- `disp0-sd.pfm`: an uncertainty map, a different quantity
- `disp0-n.pgm`: a mask
- every `-imperfect` copy: a near-duplicate of the same scene
- the 2021 mobile-rig scenes: a different acquisition at 1920×1080

## Accepted output

- **Primary series:** `middlebury2014_gt_disparity_f32` (float32 ieee754, little-endian, `native_numeric`)
- **Samples:** 23 (one per scene)
- **Values / bytes:** 128,016,864 / 512,067,456
- **Sample size:** minimum 4,581,600, median 5,695,040, maximum 5,999,904 values
- **Raster size:** W 2300–3000, H 1848–2020
- **+inf (unknown):** 5,138,532 values (4.014%); per map 0.598% (Adirondack) to 17.03% (Shopvac)
- **Finite range:** 5.081 px (Sword1 minimum) to 1074.466 px (Shopvac maximum; calib ndisp=1110). Every other scene stays at or below 637 px.
- **Distinctness:** 80–97% distinct in a stride-7 subsample; 0.04–0.44% exact integers
- **Aggregate SHA-256** of the samples in index order: `67739188bb37fd308c43e86f9db62ed17b4070dad5fb584ae8be26ae055648a6`
- **Strict v2:** STRONG
  - nearest family `local:ourworldindata_energy_mix:owid_energy_mix_renewables_f32`, fdist 0.2034 (d_bf 0.547, c_top3 0.579, not a clone)
  - depth-3 best_bf 2.456, top op `zl.delta_int`
  - production gap −10.68%
  - no redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

**Gate and verify**
- `python3 tools/autocollect/gate.py staging/middlebury_stereo_2014_gt_disparity_pfm_f32`: PASS, no warnings.
- `bash staging/.../verify.sh`, run by the judge: PASS (`verify_ok samples=23 values=128016864 bytes=512067456 overall_inf_fraction=0.04014`).
  - The verifier is independent: a regex header parser and chunked `struct '<f'`.
  - It byte-compares every sample with its source payload and recomputes inf counts and finite min/max against the index.
- `build.sh` reads only local `.data/downloads`, with no network calls.
- The download log shows `selftest_ok`, `license_ok` and `files_ok=23`, with sha256 checked per file.

**Bytes**, inspected by the judge with stdlib `struct` on Adirondack, Shopvac, Sword1, Jadeplant, Piano, Storage, Recycle and Shelves:
- About 0.05% of values have zero low 16 bits.
- A per-exponent trailing-zero breakdown shows a per-scene absolute grid of 2^-17 to 2^-14 px, so the full mantissa is used: honest float32, not a widened code.
- Each scene's minimum occurs once, so nothing is clamped.
- The most frequent values have 10–651 occurrences out of about 5M, so nothing fills the samples.
- Horizontal neighbour |dx| has p50 0.014–0.067 px, a smooth genuine disparity field.
- +inf occurs in occlusion runs (median 1–7 px).

**Rights**
- The judge read the grant sentence and the [5] → GCPR 2014 mapping in the locally fetched license page.
- The judge confirmed on the live scenes2014 page that the 23 linked '-perfect' scenes are the complete GT population and that the test scenes are marked GT hidden.
- No credentials or personal data.

**Novelty**
- `novelty.py --terms middlebury scenes2014 disparity pfm` matches only the accepted u8 Middlebury and u16 DSEC families, with no downstream match.
- `novelty.py --url` crashed on an unrelated bracketed recipe URL (a tool bug), so the host was grepped across `datasets/` and `staging/` instead: only the 2005/2006 recipe uses vision.middlebury.edu, and its resources contain no `scenes2014` or `.pfm` files.
- `--type stereo_disparity_map` lists only the u8 and u16 families.
