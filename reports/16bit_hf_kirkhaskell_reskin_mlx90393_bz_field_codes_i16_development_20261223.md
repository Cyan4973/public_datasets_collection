# Magnetic tactile skin MLX90393 Bz int16 development

## Outcome

Accepted `hf_kirkhaskell_reskin_mlx90393_bz_field_codes_i16`. The source is Hugging Face dataset `KirkHaskell/magnetic-skin-presses`, pinned to commit `4eb9025bee6499a2250af8541038adb2b74da5c4`.

The recipe collects the normal-axis (Bz) field of the five Melexis MLX90393 Hall magnetometers on a ReSkin-style board. The board sits under 3D-printed TPU tactile skins with five embedded N52 magnets, while a converted Ender-3 printer indents the skin. Each value is the chip's native signed 16-bit Z register code. Nothing comparable exists in the corpus: the 16-bit magnetometer families are a spacecraft fluxgate (MESSENGER) and MEG SQUIDs, and the only tactile family is a 32-bit resistive glove. Strict v2 places the series nearest an AFM height-code family (fdist 0.19), so it is a distinct compression regime. Novelty kind: new source within magnetometer code streams.

## Source and rights

- Source: the dataset card `README.md`, `runs.csv`, `skins.json` and per-run `collect/<run>/samples.csv` + `session.json`, all at the pinned revision.
- Download: 1,489,675,713 bytes of `samples.csv` (49 files) plus 12.2 MB of `session.json`. Each file is pinned by size and hash: 18 by LFS sha256 and 31 by git blob sha1, as reported by the paged tree API.
- Licence: CC BY 4.0. The card has front matter `license: cc-by-4.0` and the section "CC BY 4.0. Please cite the paper / repository if you use the data." The HF API reports gated=false and private=false. Citation: Kirk Haskell (2026), *Calibrate, Don't Fabricate*, https://github.com/KirkEHaskell/magnetic-skin-calibration.

## Shape and conversion

- **Natural record.** One indentation run. Each sample is the five Bz streams of that run, sensor-major (`ctr, rgt, lft, far, near`, shape `[5, rows]`), written as little-endian int16. The sensor boundaries are recorded in the index.
- **Code recovery.** The logger wrote `code × 2.42 uT` as mT with 4 decimals. `code = round(v / 0.00242)` holds for every value with an error of at most 4e-5 mT, against a half-step of 1.21e-3. This is the MLX90393 Z sensitivity at GAIN_SEL 0 / RES 1 (Adafruit GAIN_5X/RES_17). At RES 1 the chip outputs signed two's complement, so the stored values are the raw register codes.
- **Not emitted.** X/Y, which sit on the 1.502 uT lattice, and the force, position, label and timestamp columns.
- **Excluded by policy.**
  - 8 runs on single-magnet probe skins `P_*` and 2 on depth probes `CD04`/`CD12`. Four of the five chips read near 0 codes there, a different value regime.
  - Run `20261128_164532`, whose chips were at default gain (`field_scale 0.1`, so codes are 10x).
- **Kept as native.** Sign is set by magnet polarity and never flipped. `sat` is never 1.

## Accepted output

- Runs in source with `samples.csv`: 60. Included by policy: 49. Rejected by build: 0.
- Primary samples: 49
- Sensor reads: 7,208,169
- Primary values: 36,040,845
- Primary bytes: 72,081,690
- Smallest sample: 11,565 values. Median: 204,070. Largest: 7,316,935 (overnight I75b run).
- Global code range: -4,478..4,392. Rest |code| is about 1,580–2,750 in every run.
- Split by skin hardness: 95A skins 19,353,305 values (53.7%); 75A skins 16,687,540 values (46.3%).
- Strict v2: OK. best_bf 5.198 (top op `zl.delta_int`), gap -3.24%, mode share 4.2%. Nearest family: `contact_engineering_nanoscope_afm_height_codes_i16` (fdist 0.19, d_bf 19%, c_top3 19%). No redundant series, sibling-clone, fill or interleave warnings.

## Judge checks

- **Gate.** `gate.py` passes with no warnings.
- **Verify.** I ran `verify.sh` myself: VERIFY OK, every one of the 49 samples equal byte for byte under the independent integer-arithmetic decoder. `build.sh` reads local files only. The driver's download log shows licence, tree, size and hash validation for all 49 runs.
- **Bytes.** Inspected with `struct` on 9+ runs spread across skins:
  - Deltas are dominated by 0/±1 LSB noise, with press excursions of 70–143 codes.
  - In the CSVs, no row repeats all 15 magnetometer fields of the previous row, so there are no duplicated or interpolated reads.
  - Read cadence has a 22 ms median gap. The mean rate is 14.5–33 Hz including printer pauses.
- **Gain.** The lattice check cannot detect a gain change, because the firmware conversion always multiplies by 2.42 µT. I therefore checked per-run, per-sensor rest medians. They all sit near 2,000–2,750 |code|, so no included run hides a gain change.
- **Signs.** Every positive-sign sensor matches the magnet flip recorded in `skins.json`: A `lft`; I75a `ctr/rgt/lft/near`; I75b `ctr/lft/far`; I75e `rgt`.
- **Gain evidence.** The "GAIN_5X/RES_17" session note lives in the excluded run and was not downloaded. The lattice claim rests on the datasheet/Adafruit LSB table (Z 2.420, XY 1.502 at 5x/RES_17) plus the per-value lattice check, and the two agree.
- **Rights.** I read the pinned card text and probed the HF API at the revision: license `cc-by-4.0`, `gated=false`. The scripts contain no credentials, and there is no personal data.
- **Novelty.** `novelty.py --url` crashes inside the tool (Invalid IPv6 URL on a corpus entry). Terms-only search and a manual grep found no prior use of this source. Type, instrument and archive keys returned 0 matches.
- **Minor wording.** The README's "about 17–35 Hz" is slightly high for the K overnight run (14.5 Hz). This is harmless and needs no repair.
