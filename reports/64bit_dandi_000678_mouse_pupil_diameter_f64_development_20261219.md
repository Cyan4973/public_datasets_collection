# DANDI:000678 mouse online pupil diameter float64 development

## Outcome

Accepted `dandi_000678_mouse_pupil_diameter_f64` from the published,
immutable DANDI:000678 version `0.261020.0029` ("Pupil and movement
measurements during mouse auditory and visual discrimination", Hulsey,
Zumwalt, Mazzucato, McCormick, Jaramillo).

This is the corpus's first pupillometry family. Each value is the long-axis
pixel length of the pupil ellipse fitted online on one eye-camera frame while
a head-fixed mouse performs a two-alternative visual or auditory
discrimination task. The family belongs to the DANDI behavioral video-tracking
modality, like `dandi_000013_whisker_base_angle_f64`, but measures a different
quantity with a different byte regime: 6-decimal doubles, non-negative, slow
arousal dynamics, and exact-zero dropouts. The novelty is therefore a new
quantity, not a new modality.

## Source and rights

- Source: DANDI Archive dandiset 000678, version 0.261020.0029,
  DOI 10.48324/dandi.000678/0.261020.0029
- Upstream: 391 session NWB files (HDF5, superblock v0), 8,108,311,416 bytes,
  13 subjects (12 to 84 sessions each), 2021-08 to 2022-08
- License: CC-BY-4.0. The version metadata states
  `"license": ["spdx:CC-BY-4.0"]` and access `dandi:OpenAccess`. Every asset
  is OpenAccess, and `download.sh` re-checks both on every run.
- Citation: copied verbatim from the version metadata
- Laboratory mouse data; no personal data

## Shape and conversion

The natural record is one behavioral session. Each sample is the complete
stored `/acquisition/pupil_diameter/data` vector of one session.

A stdlib HDF5 reader walks the file metadata over 4 KiB range reads and pins
the dataset's layout: contiguous, unfiltered `H5T_IEEE_F64LE`, unit `pixels`,
conversion 1.0, and the exact NWB description. `download.sh` then fetches
exactly `[addr, addr + 8N)` of the S3 blob, plus the timestamps span for
validation. Every response must carry the pinned Content-Range and ETag.

The bytes are written unchanged, with no rescaling, resampling or gap
filling. Failed-fit `0.0` frames and the single quiet NaN stay in place, so
each sample stays frame-aligned with its timestamps.

The following series are excluded:

- `post_hoc_pupil_diameter`, a sibling estimate of the same quantity
- `pupil_area`, integer pixel counts stored as f64
- face and whisker energy, running speed, licks and rewards

Two sessions are pinned exclusions because their online fit failed for the
whole session:

- `sub-BW046_ses-20211118T084349`: 218,156 of 218,161 values are 0.0
- `sub-BW071_ses-20220717T143625`: all 149,849 values are 0.0

Any other value-policy failure stops the run.

## Accepted output

- Sessions downloaded and validated: 391
- Primary samples: 389 (13 subjects)
- Primary values: 59,793,253
- Primary bytes: 478,346,024
- Minimum sample: 39,448 values
- Median sample: 148,920 values
- Maximum sample: 429,391 values
- Value range: 0.0 to 220.575066 px
- Per-session median of positive values: 20.36 to 89.31 px
- Failed-fit zeros: 70,104, at most 7.08% of a session
- NaN: 1 quiet NaN, kept
- Inf: none
- Values on the 6-decimal grid: 59,793,252, i.e. all finite values
- float32-exact values: 72,991 (0.12%), almost all of them zeros
- Download: 978,641,915 bytes of byte ranges (14.2 MB of metadata blocks,
  481 MB of data spans, 481 MB of timestamp spans)
- Aggregate SHA-256:
  `b30af14ebcd7cb02f8277712398c31c2558a87d059ee6c7e2dea35475c0a66b8`
- Strict v2: OK. The nearest family is `tr_ood:pubchem_monoisotopic_mass_da_f64`
  (fdist 0.3402, d_bf 0.058, c_top3 0.109). best_bf is 3.099 and gap_pct is
  -9.2%. There are no redundant-series, sibling, fill or interleave warnings.

### Known source artifacts (kept as recorded)

- **Frozen runs.** Six sessions contain runs of 30 or more frames where the
  online fit froze on one large nonzero value. Together they are 0.17% of all
  values.
  - `sub-BW051_ses-20220125T094413`: 152.525041 in one run of 58,616 frames,
    13.7% of the session
  - `sub-BW071_ses-20220706T124412`: 139.605905 in one run of 18,449 frames,
    13.5% of the session
  - `sub-BW053_ses-20211227T141854`: 154.696324, 24,341 frames (14.5%), with
    a longest run of 5,338 frames
  - Smaller runs at 220.575066, 199.629458 and 187.336951
- **Unstable fit.** `sub-BW051_ses-20211228T140451` shows a fit that jumps
  between two contours (about 28 and 40 px) and has the highest zero share.
- **Pixel scale.** The scale differs between rigs and days because of camera
  magnification, and no calibration is published.

## Judge checks

- `gate.py` PASS with no warnings. The judge's own `verify.sh` run passed and
  reproduced the aggregate hash.
- `build.sh` and the verify path make no network calls. The last download run
  (16:17:41) started after every script change. `nwb_hdf5.py` is
  code-identical to the accepted `dandi_000013` copy.
- Data address cross-checked against the public LINDI index for asset
  `4a81e0b6`:
  - `acquisition/pupil_diameter/data` is at offset 10,269,512 (1,708,960
    bytes) and its timestamps at 11,978,472, exactly as pinned in
    `sessions.tsv`
  - `post_hoc_pupil_diameter` is at 13,689,480, so the recipe reads the
    online series
- Live S3 head and tail 64-byte ranges equal the sample bytes for orders 2,
  200 and 380.
- Byte inspection of 7 samples with `struct`, plus a full scan of all 389
  samples for frozen runs:
  - values are 6-decimal doubles, which float32 cannot represent losslessly
  - no Inf, no negatives, no duplicate samples
  - exponents 2^4 to 2^7
- License confirmed live: CC-BY-4.0, OpenAccess, 391 files. No credentials in
  any script.
- Novelty:
  - `novelty.py --terms` finds no pupil, 000678 or pupillometry match locally,
    in the registry, or downstream
  - `--type`, `--instrument` and `--archive` return 0 matches
  - the downstream `le-u64` listing has no pupil, eye or gaze family
  - `novelty.py --url` crashes on a malformed URL in an unrelated existing
    recipe, so URLs were checked by grep; the only hits were incidental
