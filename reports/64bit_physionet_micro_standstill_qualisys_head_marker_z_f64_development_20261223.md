# PhysioNet MICRO standstill Qualisys head-marker Z float64 development

## Outcome

Accepted `physionet_micro_standstill_qualisys_head_marker_z_f64`. The data come from the University of Oslo fourMs/RITMO "MICRO" standstill experiments, published on PhysioNet as music-motion-2012 1.0 and music-motion-2015 1.0.

The family is the vertical (Z) position of the reflective marker on each participant's head. It was recorded at 100 Hz by a Qualisys optical motion-capture system while groups of people stood as still as possible for 6 minutes. Each trace is a near-constant head height of about 1.46-2.01 m, with sub-millimetre to few-centimetre micromotion on top: sway, breathing, slow sinking, and possibly music-induced motion.

This is the first optical-mocap family at 64 bits. The existing mocap marker families are walking-gait marker matrices at 32 bits (`figshare_fukuchi_marker_trajectories_f32`) and Xsens landmarks at 16 bits.

## Source and rights

- Sources:
  - `https://physionet.org/files/music-motion-2012/1.0/mocap_data/nmA..nmH.tsv`: 8 files, 78,414,664 B.
  - `https://physionet.org/files/music-motion-2015/1.0/movement_data/NM0001..NM0012.tsv`: 12 files, 143,910,074 B.
- Pinning: each TSV is pinned by size and by the SHA-256 in its release's `SHA256SUMS.txt`. Those two files are pinned too:
  - 2012: `983c8f2f…`, 3,458 B.
  - 2015: `74f00f88…`, 1,855 B.
- License: CC BY 4.0 for both projects.
  - Each landing page states: "Access Policy: Anyone can access the files, as long as they conform to the terms of the specified license. License: Creative Commons Attribution 4.0 International Public License".
  - Each release ships the same `LICENSE.txt`, the CC BY 4.0 legal code (14,842 B, SHA-256 `9a78e7f2…`). It is pinned and also listed in each release's SHA256SUMS.
- Access and privacy: no credentials and no DUA. The payload is anonymous head-marker coordinates (NSD approval 2457). Demographics, questionnaires, audio and code are never fetched.

## Shape and conversion

The natural record is one participant's head marker in one group session: the `<marker> Z` column of one QTM 3D TSV export over the whole recording (35,601-36,001 frames).

The parser enforces the following:
- the 10 QTM header keys appear in order;
- `MARKER_NAMES` equals the pin;
- the column-name row equals `MARKER_NAMES × {X,Y,Z}`;
- the data have exactly `NO_OF_FRAMES` rows;
- every token matches `-?digits.ddd`.

Columns are located by name. Each Z token is converted with `float()` and stored as little-endian IEEE-754 float64 in frame order. There is no offset removal, rescaling, filtering or resampling.

Exclusions:
- **Reference markers**: the 2012 `static` tripod marker and the 2015 `Corner1..4` room markers. Any unknown marker name is fatal.
- **X and Y**: the horizontal room-placement axes are not emitted, which leaves one scalar component.
- **Gaps**: QTM writes a lost marker as `0.000` on all three axes. A marker-session with any Z == 0 frame is dropped whole and never filled. This happened exactly once: 2012 nmG s2, whose frames 29,750-35,900 are a single 6,151-frame gap.

## Accepted output

| | |
|---|---|
| TSV files parsed | 20 (8 from 2012, 12 from 2015) |
| Participant marker-sessions | 185 (77 / 108) |
| Primary samples | 184 (76 / 108) |
| Primary values | 6,613,376 |
| Primary bytes | 52,907,008 |
| Sample size | 35,601-36,001 values (median 36,000, ≈288 KB) |
| Global Z range | 1459.942-2013.767 mm |
| Per-sample Z range | 1.44-69.09 mm (median 6.5) |
| Largest frame-to-frame step | 2.054 mm |
| Distinct values per sample | 1,420-24,124 |

Strict v2 verdict: **OK**.
- Nearest neighbour: `tr_train:power_voltage`, with fdist 0.327, d_bf 0.41 and c_top3 0.50.
- best_bf is 9.82 and gap_pct is -3.99.
- No redundant series, sibling clones, fill warnings (mode share 0.0011) or interleave warnings.

## Judge checks

- **Gate**: `gate.py` passes with no warnings.
- **Verify**: I re-ran `verify.sh`. It passes and re-derives every sample byte-exactly with an independent parser.
- **Byte inspection** of all 184 samples (struct, in `/tmp/autocollect/<id>/`):
  - 0 of 68,341 sampled values fall off the 0.001 lattice.
  - Only 0.9% are float32-exact, so float64 holds the nearest double of each decimal token. This follows the decimal-text f64 precedents (gaitpdb vGRF, GazeBase, RTSTRUCT).
  - The longest flat run is at most 6 frames and the longest constant-slope run at most 7, so there are no QTM hold or interpolation artifacts.
  - Head heights are physiologically plausible. The lowest sample, nmD s11, sits around 1,460 mm and sinks slowly.
- **Raw cross-check**: tokens of `NM0008.tsv` `S6 Z` at frames 0, 1, 2, 17999 and 35999 equal the stored doubles.
- **Near-duplicates**: for every pair of markers within a session, at most 3.3% of first differences are equal and |r| ≤ 0.25. There are no ghost or duplicate markers.
- **Rights**: I opened both saved landing pages and `LICENSE.txt` myself. The CC BY 4.0 access policy applies to the project files, and the two LICENSE.txt copies are byte-identical. A grep of all scripts found no credentials.
- **Novelty**:
  - `novelty.py --terms music-motion qualisys standstill micromotion fourMs`: no downstream hits. The local hits are incidental words in unrelated recipes.
  - `--type mocap_marker_positions --instrument qualisys_optical_mocap --archive physionet.org`: same type only at 16 and 32 bits, and no same instrument line.
  - `novelty.py --url` crashes on an unrelated malformed corpus URL (a tool bug), so I also grepped `datasets/`, `attempts/` and `pipeline/candidates.tsv` for the PhysioNet music-motion paths: none.
- **Sister draft**: `physionet_body_sway_music_vr_bertec_cop_ap_f64` (Bertec force-plate CoP) is only downloaded. It is a different instrument, quantity and lattice, and it should get its own Strict v2 comparison against this family if it reaches the judge.
