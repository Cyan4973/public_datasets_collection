# NIST AMMT Overhang X16 commanded galvo X/Y int32 development

## Outcome

`nist_ammt_overhang_x16_xypt_galvo_command_xy_i32` is accepted. It holds the per-layer build command streams ("XYPT files") of the NIST Additive Manufacturing Metrology Testbed laser powder-bed-fusion build "Overhang Part X16":
- the commanded laser-spot X and Y positions sent to the galvanometer scanner every 10 µs;
- stored exactly as int32 nanometres, in two separate series, with one sample per layer per axis.

The accepted `nist_ammt_overhang_x16_meltpool_camera_u8` uses the same NIST record but a different file set (MPM camera TIFFs) and a different quantity (8-bit melt-pool images). Neither the local nor the downstream corpus has a commanded scanner or tool-path trajectory at any width.

## Source and rights

- Source: NIST Public Data Repository record mds2-2309, version 1.1.1 (DOI 10.18434/mds2-2309).
- Files: the ten `XYPT_L001-025.zip` .. `XYPT_L226-250.zip` archives (1,619,189,595 bytes in total). They hold 250 raw-deflate members `XYPT_L####.csv`.
- Pinning: the per-zip size and sha256 come from the RMM record and the published `.sha256` sidecars. Every member's offset, sizes and CRC-32 are pinned in `members.tsv`.
- User notes: `OverhangX16_In-situData_UserNotes.pdf` (sha256-pinned), section 4.3, defines the XYPT files as "the commanded laser scan pattern for each layer". Section 6 describes them as "build command data", one row per 10 µs.
- License: NIST open license (https://www.nist.gov/open/license), declared at record level with `accessLevel = public`. Works of NIST employees are not subject to US copyright (17 USC 105). NIST grants a worldwide, non-exclusive, irrevocable right to print, publish, prepare derivative works and distribute, with attribution. This is not Standard Reference Data.

## Shape and conversion

- **Natural record:** one build layer, i.e. one XYPT CSV member of 1.1–1.95 M rows `X, Y, P, T`.
- **Values:** each X/Y token is mm with exactly 6 decimals and becomes integer nm as sign × (I·10⁶ + F). No floats are used, and `-0.000000` becomes 0.
- **Validation:** every line must match the 4-token CRLF format. A malformed line, an int32 overflow, or a CRC-32 or size mismatch stops the build.
- **Excluded:** P (laser power 0/100/195 W) and T (camera trigger 0/2) are low-cardinality control codes. The DAQ galvo feedback is not used.
- **Selection:** the five CRC-32 duplicate layers (20, 22, 24, 25, 26) are dropped. Then 50 evenly spaced layers of the 245 unique ones are taken (layers 1, 6, 11, …, 245, 250): 25 odd and 25 even. Every row of each selected layer is kept.
- **Download:** byte ranges only, about 324 MB (323,208,917 compressed member bytes plus the 64 KiB zip tails).

## Accepted output

| series | samples | values | bytes | values per sample (min / max) | distinct per layer | range (nm) |
|---|---|---|---|---|---|---|
| galvo_command_x_nm_i32 | 50 | 77,349,498 | 309,397,992 | 1,145,683 / 1,952,695 | 204,068–387,250 | −49,310,000..48,310,000 |
| galvo_command_y_nm_i32 | 50 | 77,349,498 | 309,397,992 | 1,145,683 / 1,952,695 | 48,002–74,842 | −16,810,000..16,810,000 |

- Totals: 100 samples, 154,698,996 values and 618,795,984 bytes. The median sample is 1,607,043 values.
- Repeat fraction: X 0.74–0.78 on odd layers (hold axis) and 0.06–0.10 on even layers (hatch axis); Y 0.13–0.15 on odd layers and 0.74–0.83 on even layers.
- Strict v2 verdict is STRONG:

| series | best_bf | production gap | nearest family | fdist |
|---|---|---|---|---|
| X | 530.9 | −90.6% | worldclim_tavg_10m | 0.806 |
| Y | 533.2 | −85.3% | gwa_v4_wind_speed_100m | 0.964 |

- Top operation is `zl.delta_int` for both. There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself and it exited 0. It runs the selftest, checks all 10 central-directory tails against `members.tsv`, and performs an independent byte-exact re-derivation of all 100 samples, the index fields and the manifest totals. `build.sh` reads only local files.
- **Exactness:** I parsed 20,003 random rows from each of L23 and L175 with `Decimal` against the inflated member text: 0 mismatches against the stored int32.
- **Width:** X and Y exceed the int24 range and use the high bytes. float32 mm would lose precision (ulp ≈ 3.8 nm at 49 mm), so int32 nm is the honest exact width.
- **Deltas:** dominated by 0, ±8000 and ±2000 nm, with max |d| about 9–10 µm per 10 µs, so the command path is continuous.
- **Redundancy between layers:** conditional LZMA ratios C(B|A)/C(B) are 0.30–0.75 across 8 layer pairs. Layers share a fixed preamble of 28,292 values and a shared tail of 16–26k values (about 3% of each layer), but are not near-duplicates. All sha256 values are unique.
- **Rights:** I read the downloaded RMM record (license, accessLevel public, NIST contact) and confirmed the license text on nist.gov. No credentials appear in any script.
- **Novelty:** `novelty.py --url/--terms/--type/--instrument/--archive` and `--vocabulary` show no commanded-trajectory family anywhere. The only same-record recipe is the 8-bit melt-pool camera recipe.
- **Homogeneity:** one machine, one build, one unit, a 1 nm lattice and a 10 µs base. The parity alternation of the hatch axis comes from one scan-path generator with fixed parameters.
