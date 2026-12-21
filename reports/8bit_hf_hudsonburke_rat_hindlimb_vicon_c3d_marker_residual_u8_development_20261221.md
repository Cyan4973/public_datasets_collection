# Rat hindlimb Vicon C3D marker-residual uint8 development

## Outcome

Accepted `hf_hudsonburke_rat_hindlimb_vicon_c3d_marker_residual_u8`. It is the first corpus family of optical motion-capture **reconstruction residuals**: for each 3D point and frame, the mean distance between the reconstructed point and the camera rays that produced it. The values come from the native C3D residual byte of Vicon Nexus exports of overground rat walking trials.

It is distinct from the accepted mocap families:
- `figshare_fukuchi_marker_trajectories_f32` holds human marker XYZ coordinates (a different source and quantity);
- `zenodo_xsens_cymbal_landmarks_i16` holds IMU-derived landmarks;
- `figshare_fukuchi_forceplate_c3d_f32` holds force-plate analog channels.

None of them emits the C3D 4th-word residual.

## Source and rights

- Source: Hugging Face dataset `hudsonburke/rat-hindlimb-mocap`, revision `48478107212aaa6f608ca19ec4d944cfed7e139a` (lastModified 2026-10-22).
- Files: 1,998 `sourcedata/<subject>/<session>/WalkNN.c3d`, 1,821,733,984 bytes. The size and SHA-256 (HF LFS oid) of each file are pinned in `sources.tsv`.
- Licence: MIT. The pinned dataset card (12,311 bytes, SHA-256 `f593642a…41bf`) declares `license: mit` in its front matter, and the HF API cardData and the `license:mit` tag agree. The repository is public and not gated, and the C3D files are hosted in the same licensed dataset repository.
- Subjects are laboratory rats; no personal data.

## Shape and conversion

Each natural record is one Vicon Walk trial C3D file (Intel, float format, `POINT:SCALE = -0.01`, 200 Hz). The emitted sample is the `[frames, POINT:USED]` uint8 matrix, frame-major in stored slot order:

- `int(w) & 0xFF` for a valid point (`w >= 0`), where `w` is the 4th point word: the residual in 0.01 mm steps.
- `255` for an invalid or occluded point (`w < 0`; always -1.0 here). This equals the low byte of the integer-format C3D invalid code.
- The camera-mask high byte is asserted 0 and never emitted. Coordinates and the 120-240 analog force-plate words per frame are skipped.

The frame stride is derived per file from `POINT:USED`, `ANALOG:USED` and `ANALOG:RATE/POINT:RATE`, and cross-checked against the header. Any header/parameter disagreement, truncation, non-integral or NaN `w`, non-zero mask, labelled trial, wrong scale or wrong rate is fatal.

Selection is deterministic and documented in `discover.sh` and `scripts/c3d.py select`:
1. Plain Walk trials: 8,415.
2. Unlabelled `*N` reconstructions: 5,860.
3. One exporter, Nexus `2.12.0.131369h` with marker set `Rat_Model_Bilateral`: 5,654. Other versions were mostly zero-residual re-exports.
4. Up to 3 trials per session ranked by `sha256(path)`: 1,998 trials over 705 sessions and 153 subjects.

Build drops two kinds of trial, and verify re-derives the drop set independently:
- 22 `zero_residual_reexport`: no valid residual above 0.
- 77 `mostly_invalid`: at least 80% invalid points.

## Accepted output

- Primary series: `marker_residual_u8` (uint8, native_numeric)
- Samples: 1,899 trials from 153 subjects and 691 sessions
- Primary values / bytes: 18,178,498
- Sample size: min 712, median 7,644, max 246,024 values
- Point slots per trial: 1-19 (13 in 1,364 trials, 14 in 376)
- Frames per trial: 119-13,668, median 584
- Distinct byte values: all 256 overall; 155-223 per sample (10th-90th percentile)
- Invalid code 255: 50.37% of all values; per sample 0-79.98%
- Genuine 2.55 mm residuals colliding with the sentinel: 286 values in 221 samples (recorded in `valid_255_count`)
- Strict v2 verdict STRONG:
  - nearest family `tr_ood:gcc_raw_stick_x_i8` at fdist 0.5073, d_bf 0.176, c_top3 0.375;
  - best_bf 1.86, top op `zl.field_lz`;
  - transformer gap -12.06%;
  - no redundant, sibling, fill or interleave flags.

## Caveats

- About half the bytes are the invalid code. In 80 random samples, 30.9% of values sit in frames where every slot is invalid (rat outside the capture volume at the trial edges), 16.8% are scattered occlusions and 52.3% are valid residuals. This is the native trial record and was not cropped.
- Extraction ratio is about 1% (1.82 GB of C3D for 18.2 MB), because analog words dominate each frame. The only leaner source is MoveDB-derived Parquet, which needs a non-stdlib decoder.
- Slot identity is Nexus unlabelled reconstruction order, so it is not anatomically fixed across trials.
- The manifest description says "across 705 sessions"; that is the selection scope, and the realized output covers 691 sessions.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS, no warnings.
- `bash staging/<id>/verify.sh`, run by me: exit 0. The self-test round-trip and all six rejection cases passed. Verify re-derived all 1,899 samples byte for byte, the drop counts 22/77 and the manifest totals.
- Independent decode: I wrote a separate struct-based C3D reader in `/tmp/autocollect/<id>/`. It matched 8 targeted trials (including the 1-slot and the 13,668-frame trials) and 80 random trials byte for byte. In every point the mask byte was 0 and `w` was integral, and mid-trial x/y/z were plausible mm marker coordinates, which confirms the stride. Valid residuals have a median of about 0.39 mm, with slot-wise frame-to-frame persistence.
- Index: no duplicate sample or source SHA-256. All 1,998 `sources.tsv` rows are exporter `2.12.0.131369h`, with at most 3 per session.
- Rights: I read the downloaded card. Its SHA matches the pin, and it carries `license: mit` with no other terms. An HF API probe at the pinned SHA confirms MIT, not gated, not private, and no conflicting LICENSE file at the repo root.
- Novelty:
  - `novelty.py --terms` found no match in recipes, registry, ledger or downstream.
  - The URL query crashes on a malformed URL somewhere in the corpus; a patched scratch copy reports only this staging recipe.
  - `--type/--instrument/--archive` returns 0/0/0.
  - The vocabulary has no mocap residual type.
