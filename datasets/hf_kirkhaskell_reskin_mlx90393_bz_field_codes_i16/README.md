# Magnetic tactile skin presses: MLX90393 Bz as native int16 codes

One primary series, `run_mlx90393_bz_codes_i16`. It holds the normal-axis (Z)
magnetic field of the five Melexis MLX90393 magnetometers of a ReSkin-style
board (sites `ctr`, `rgt`, `lft`, `far`, `near`). The board sits under
3D-printed TPU tactile skins with five embedded 2 x 1 mm N52 magnets, and a
converted Ender-3 V3 SE printer indents the skin through sheets of printed
indenters. Each value is the chip's exact signed 16-bit Z register code
(2.42 uT/LSB). There is one sample per indentation run, sensor-major
(`5 x rows`), little-endian int16.

## Source and licence

- Hugging Face dataset `KirkHaskell/magnetic-skin-presses`, pinned to commit
  `4eb9025bee6499a2250af8541038adb2b74da5c4` (2026-12-11). 75 runs, 27,323
  presses, 20+ physical skins, 12 indenter sheets; 60 runs ship
  `collect/<run>/samples.csv` (every raw sensor read of the run).
- Paper: Kirk Haskell (2026), *Calibrate, Don't Fabricate: Few-Shot
  Calibration of Cheap Hand-Built Magnetic Tactile Skins with a Physics
  Simulator of Manufacturing Variation*. Code, paper and models:
  <https://github.com/KirkEHaskell/magnetic-skin-calibration>.
- Licence: the dataset card (`README.md`, 2601 bytes, sha256 pinned) has YAML
  front matter `license: cc-by-4.0` and the section *"## License — CC BY 4.0.
  Please cite the paper / repository if you use the data."* The HF API
  reports `gated: false`, `private: false`. `download.sh` re-checks the
  pinned card and both strings. Cite the paper and the repository.

## Scope: which runs

`scripts/runs.tsv` lists all 60 runs with `samples.csv`. Each row gives the
skin, sheet, size and hash of `samples.csv` and `session.json`, and a status.
49 runs are `included`:

| skins | runs | note |
|---|---|---|
| unnamed (skin A per `skins.json`) | 5 | first skin; `lft` magnet flipped, so Z_lft rests at about +2740 codes |
| B 3, C 7, F 2, G 4 | 16 | 95A TPU, designs v1 / soft lattices |
| I 8, I_loose 1, J 4, K 4 | 17 | 95A tiles design; J new magnets, K recycled magnets |
| I75a 2, b 1, c 1, d 2, e 1, f 1, g 3 | 11 | 75A copies of I; I75a, I75b and I75e have some flipped magnets (positive rest Bz) |

Excluded by policy (11 runs, never downloaded):

- 8 runs on the single-magnet probe skins `P_C`, `P_R`, `P_L`, `P_F` and
  `P_N`, and 2 on the single-magnet depth probes `CD04` and `CD12`. Four of
  the five chips have no magnet above them and read near 0 codes (for
  example about -51..55 in `20261204_225647`), a different value regime from
  the five-magnet skins (|code| about 1,550–4,480).
- `20261128_164532` (skin C). Its `session.json` has `field_scale: 0.1` with
  the note that the chips had been reset to their default gain while the
  firmware still converted with `GAIN_5X/RES_17`, so the values are 10x too
  big and on a different physical scale.

Every included run uses the same chip, axis, gain/resolution, rig and logger.
Skin design, TPU hardness, magnet polarity and indenter sheet vary, as content
variation within one generation process. The rest level and the sign of each
sensor depend on its magnet, and the native sign is kept (never flipped).

## Why the codes are exact

The logger writes `code * 2.42 uT` as mT with 4 decimals. For GAIN_SEL 0
(5x) and RES 1, the MLX90393 datasheet gives a Z sensitivity of 2.42 uT/LSB
(X/Y 1.502 uT/LSB), and a session note confirms the firmware setting
`GAIN_5X/RES_17`. Because `code*24.2` (in 1e-4 mT) always has a fractional
part that is a multiple of 0.2, the text rounding error is at most 4e-5 mT,
far below the 1.21e-3 mT half-step. The build enforces
`|v - round(v/0.00242)*0.00242| <= 6e-5` on **every** Z value. Probes:
`20261129_223932` (7,711 rows) and `20261119_005837` (2,313 rows) had a max
error of exactly 4e-5 on all five sensors, and consecutive Z differences are
0.0024/0.0025 mT. X and Y lie on the 1.502 uT lattice. They are excluded:
they are shear components with different statistics.

## Download (about 1.50 GB)

`download.sh` (curl only):

1. Liveness: a one-byte range GET.
2. `README.md`, `runs.csv` and `skins.json`, each pinned by size and sha256,
   plus the licence-string checks.
3. The tree listing of `collect/` at the pinned commit (cursor-paged through
   `Link: rel="next"`), checked by `reskin.py check-tree` against all 60 rows
   of `runs.tsv`. For `samples.csv` it compares size and either the LFS
   sha256 (18 included files) or the git blob sha1 (31 included files, plain
   git objects). For `session.json` it compares size and git blob sha1.
4. For each of the 49 included runs, `session.json` and then `samples.csv`.
   They go to `.part` files with `curl -C - --retry 10 --speed-limit 1024
   --speed-time 120`, are resumable, and have no `--max-time`. Each is then
   checked for size and hash; a file that fails is kept as `.invalid` and the
   script exits non-zero. Semantic checks follow. `session.json` must name the
   same skin and sheet and carry no `field_scale` override. `samples.csv` must
   end with a newline, have the five `Z_*_mT` columns plus `sat`, and its
   first 200 rows must be numeric and on the lattice.

`samples.csv` files are 442 KB to 301 MB (1,489,675,713 bytes in all);
`session.json` files add 12.2 MB.

## Build

`build.sh` runs `scripts/reskin.py build` and uses local files only. For
each included run, in `runs.tsv` (chronological) order:

- re-check the session identity and the gain override;
- `csv.DictReader` over `samples.csv`. For each row and each of
  `Z_ctr_mT, Z_rgt_mT, Z_lft_mT, Z_far_mT, Z_near_mT`, the cell must match
  `-?\d+(\.\d{1,4})?`, then `code = round(v/0.00242)`, the lattice check
  above, and `code` in int16. `sat` must be `0` or `1`;
- the whole run is **rejected**, never patched, on any failure: empty or
  non-numeric cell, off-lattice value, missing or extra fields, blank line,
  truncated final row, under 1,000 rows, a sensor with median |code| < 1,000
  (no magnet over it), or a constant sensor stream;
- `sat=1` rows are kept as native codes and counted (`sat_rows`);
- write `samples/<id>/run_mlx90393_bz_codes_i16/<run_id>.bin`: the five code
  streams concatenated as ctr, rgt, lft, far, near, little-endian int16.

The index row records `rows`, `shape [5, rows]`, `sensor_order`,
`sensor_value_offsets` (the sensor boundaries `[0, n, 2n, 3n, 4n, 5n]`),
per-sensor and global min/max (taken from the stored int16 values),
`sat_rows`, skin, sheet, source hash and the sha256 of the payload.
`filtered/<id>/ingest_stats.json` lists rejected and excluded runs and the
totals. The build fails if fewer than 40 runs survive.

## Verify

`verify.sh` runs `scripts/verify_reskin.py`, a separate decoder. It splits
each CSV at the byte level and parses each Z token as an integer count of
1e-4 mT. The code is `floor((10u+121)/242)`, and the decoder requires
`|10u - 242*code| <= 6`, which is exact integer arithmetic. It applies the
same rejection policy and requires the same accept/reject decision as the
build for every included run. It also requires byte equality of every sample,
correct index sizes, boundaries, min/max, `sat_rows` and sha256, no duplicate
payloads, a sample directory that matches the index, and manifest
`sample_count` / `total_size_bytes` equal to the realized output, and it
checks the acceptance floors.

## Realized output

49 samples (no run rejected), 7,208,169 sensor reads, 36,040,845 int16
values, 72,081,690 bytes. Samples range from 11,565 values (2,313-row run)
to 7,316,935 values (overnight I75b run); median 204,070. No row has
`sat=1`. The global code range is -4,478..4,392. The 95A skins (A–K) stay
within |code| of about 1,550–3,070. The softer 75A skins (I75a–g) deflect
more, and their sensors span about 1,780–4,480 in magnitude. Every
per-sensor stream keeps one sign within a run.

## Caveats

- The read rate varies by run (about 17–35 Hz) and is not uniform within a
  run (the logger pauses during printer moves). Sensor reads are emitted in
  file order; timestamps (`t_s`) are not emitted.
- A single-author 2026 hobby-lab release; the revision is pinned.
- The five sensors share one series (sensor-major, like the accepted Horst
  Fz1–Fz4 channel-major series) because they measure the same quantity on the
  same lattice at five sites. If a reviewer prefers it, the fallback is
  `Z_ctr` only (about 15 MB).
