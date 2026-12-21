# studyforrest (OpenNeuro ds000113) in-scanner EyeLink pupil area uint16 development

## Outcome

Accepted `openneuro_ds000113_studyforrest_eyelink_pupil_area_u16`. The recipe collects the uncalibrated pupil area that an SR Research EyeLink 1000 reported every millisecond while participants watched the 2-hour movie "Forrest Gump" inside a 3T MRI scanner (the studyforrest extension; Hanke et al. 2016, *Sci Data* 3:160092).

There are two related local families:
- `gazebase_eyelink1000_gaze_position_f64`: the same tracker model, but it stores gaze angle in degrees as float64, from a different archive.
- `dandi_000678_mouse_pupil_diameter_f64`: pupil long-axis length fitted from mouse eye-camera video, in pixels, at about 29.5 Hz.

This recipe is human infrared-tracker pupil *area* at 1 kHz as native integers. It is the first eye-tracking or pupil family at 16 bits. That is new content in a modality the corpus already has, not a new modality.

## Source and rights

- Source: OpenNeuro ds000113, snapshot 1.3.0 (CHANGES head `1.3.0 2018-09-23`), from the anonymous public bucket `s3.amazonaws.com/openneuro.org`.
- Files: `sub-XX/ses-movie/func/sub-XX_ses-movie_task-movie_run-N_recording-eyegaze_physio.tsv.gz`.
  - 15 participants (sub-01..06, 09, 10, 14..20) × 8 runs = 120 objects, 543,933,794 bytes.
  - Each object is pinned by key, size and S3 ETag (single-part upload, so ETag = MD5) in `runs.tsv`.
  - download.sh re-checks every object against a paginated ListObjectsV2 listing (4,406 keys, 5 pages).
- Format: the BIDS sidecar `recording-eyegaze_physio.json` gives `Columns [x, y, pupil_dil, movieframe_idx]` and `SamplingFrequency 1000.0`.
- License: ODC PDDL 1.0.
  - studyforrest.org/access.html: "All data are released to the public under the ODC Public Domain Dedication and Licence (PDDL)."
  - Data paper, Usage Notes: "All data are made available under the terms of the Public Domain Dedication and License (PDDL)".
  - OpenNeuro's own metadata has an empty License field.
- Safety: participants are pseudonymized. The paper states that header lines identifying participants were removed during the EDF→ASCII conversion.

## Shape and conversion

- Natural record: one movie-segment fMRI run's eye-gaze recording (about 11–18 min at 1 kHz).
- Each sample is column 3 (`pupil_dil`) of one run, in row order, as little-endian `uint16`.
- The source prints integers as `NNNN.0`. Build and verify both require exact integers in 0..65535. Blank, NaN, fractional, negative or out-of-range values are fatal, and nothing is rounded, filtered, interpolated or blink-repaired.
- 0 is the tracker's loss/blink code. It is kept in place and counted per sample (`zero_count`, `zero_fraction` in the index). In every one of the 114 runs, the rows with pupil 0 are exactly the rows with blank gaze x/y.
- Runs where 80% or more of the values are zeros are excluded as tracking failures. That removes six runs, all from sub-05: runs 1, 2, 3, 5, 6 and 7, at 0.872, 0.865, 0.817, 0.852, 0.903 and 0.942 zeros.
- sub-05 runs 4 and 8 stay in, at 0.781 and 0.799 zeros.
- Not emitted: gaze x/y, the movie-frame index, and the in-lab `sub-*/beh/` recordings, which come from a different desktop-mount EyeLink with a different scale and are never fetched.

## Accepted output

- Runs pinned and decoded: 120
- Runs excluded (zero fraction ≥ 0.80): 6, all sub-05
- Primary samples: 114, from 15 subjects
- Primary values: 102,411,041
- Primary bytes: 204,822,082
- Sample size: minimum 673,463 values, median 892,051, maximum 1,085,179
- Value range: zeros (loss/blink) plus nonzero values from 109 to 3,715
- Total zeros: 11,514,933, an overall zero fraction of 0.112438
- Aggregate SHA-256 of all samples in index order: `0952328839d25b57a53b3b28d98d921fecfbffd3f4d40bfcd63dedd0745ad5b5`
- Strict v2 (driver): **STRONG**.
  - best_bf 4.82 (top op `zl.sparse_num`), production gap −6.7%.
  - Nearest family: `noaa_hrrr_conus_sfc_cape_grib_codes_u16`, at fdist 0.41, d_bf 0.10, c_top3 0.17.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

Documentation errors, none of which affects acceptance:
- The manifest's `representation_notes` quote the *probed* range "0 to ~2,100"; the real maximum is 3,715.
- The README says samples are "roughly 0.9-1.1 M values"; run-8 samples are about 673k.
- The builder summary's "109 to 2,568" understates the maximum.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS with no warnings, and its totals match the numbers above.
- `bash staging/<id>/verify.sh`, run myself: exit 0 in 66 s, `verify ok: kept=114 excluded=6 values=102411041 bytes=204822082`. Verify re-parses every pinned source independently (streaming zlib plus `float()`) and byte-compares every sample.
- Build: `build.sh` reads only `download_inventory.json` and the local `runs/`, re-checking size, MD5 and SHA-256. All network access is curl in `download.sh` against public anonymous S3. No credentials appear in any script.
- Bytes, decoded with `struct` from sub-01 r1, sub-15 r7, sub-20 r1, sub-05 r8 and sub-17 r1:
  - The traces are smooth (e.g. 1246, 1250, 1251, 1253 …), with symmetric deltas dominated by 0 and ±1..4 and a 50/50 even/odd split, so there are no widened or quantized codes.
  - Zero runs have medians of 210–1,130 ms, consistent with blinks.
  - zlib-9 ratios range from 1.9 to 8.6, the high end being the high-loss runs.
  - All 114 sample hashes and all 114 source hashes are unique. Run lengths match across subjects for each movie segment.
- Rights: I read the fetched access.html and the data paper (PMC5079121). Both apply PDDL to all data. The paper also confirms that the quantity is pupil area ("the pupil area measurement was not calibrated"), from the left eye at 1000 Hz.
- Novelty:
  - Term search finds only the f64 GazeBase gaze and DANDI mouse pupil recipes.
  - `novelty.py --url` crashes on a malformed corpus URL ("Invalid IPv6 URL"), so I matched URLs with grep. No ds000113 or studyforrest entry exists in `datasets/`, the registry, the ledger or downstream.
  - `--type eye_tracker_pupil_area` and `--instrument EyeLink` return 0.
  - The card's `new_modality` label is downgraded to `new_content_same_modality`.
- Fill: the driver's 0.30 `mode_share` is the maximum over 6 spaced centred windows (I read strict_v2.py). It is the 0 loss code in a high-loss run, below the 0.80 threshold.
