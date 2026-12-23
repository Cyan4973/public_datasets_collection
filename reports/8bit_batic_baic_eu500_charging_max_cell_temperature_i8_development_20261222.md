# BatICM BAIC EU500 charging-record maximum cell temperature int8 development

## Outcome

Accepted `batic_baic_eu500_charging_max_cell_temperature_i8`. The series is the battery-management-system (BMS) pack maximum cell temperature: the hottest of the 32 NTC sensors in the CATL NCM 145 Ah traction pack. It is logged in integer degC at every 8-10 s charging record of 20 BAIC EU500 battery-electric vehicles, from 2019-07 to 2021-11. The recipe emits one native int8 sample per vehicle pack, in stored row order.

This is the first battery-temperature family in the corpus at any width. The existing battery families are terminal and cell voltage, cycler current, charge throughput and EIS.

## Source and rights

- Source: the authors' GitHub repository `BatICM/battery-charging-data-of-on-road-electric-vehicles`, pinned at commit `36fef4bd99f626561e2d138a40ccff3d1f3ddfc2`.
- Archives: 20 RAR5 files, `#1.rar` .. `#20.rar`, 230,024,681 bytes in total. Each is pinned by size, git blob SHA-1, SHA-256, and RAR5 member name, unpacked size and CRC32 (`scripts/members.tsv`).
- License: MIT ("Copyright (c) 2023 Michael Teng"). It is the root `LICENSE` of the same repository that holds the data archives as committed files.
- The README describes the repository as the "Data set for paper ..." and states that the charging data "are contributed to be publicly available". It has no license carve-out.
- `download.sh` re-checks the MIT grant and copyright line, and the README citation text.
- Citation, as the README requires: Deng Z, Xu L, Liu H, Hu X, Duan Z, Xu Y. *Prognostics of battery capacity based on charging data and data-driven methods for on-road vehicles.* Applied Energy 339 (2023) 120954.
- Rights precedent: this follows the accepted in-repository MIT data cases (`fsdd_spoken_digits`, `github_fluentui_emoji_3d_render_rgba_u8`). It differs from the blocked lnresearch, CAMELS and Kubric cases, where the data was hosted separately from the licensed repository.
- Caveat: the MIT text is software-worded.

## Shape and conversion

- Natural record: one vehicle's complete released charging log. That is the single `#k.csv` inside `#k.rar`: UTF-8 with BOM, CRLF line endings, 11 columns, and an index column running 0..N-1.
- Decoding:
  1. Extract the archive with system `bsdtar -xf` (libarchive 3.5.3) into a fresh directory. `-xOf` is never used.
  2. Check the CSV against the RAR5 header CRC32 and unpacked size.
  3. Require the exact header.
  4. Read `max_temperature (℃)` by name.
  5. Parse each cell as a strict integer and store it as int8, in stored row order.
- There is no sorting, resampling, dedup or session cutting.
- Missing values and placeholders:
  - No empty or NaN cells occur.
  - Rows where max and min temperature are both 0 are BMS dropouts: current and cell voltages are zeroed too, while the neighbouring rows read about 38 °C. These rows are dropped and counted: 62 in total, 0-12 per pack. More than 0.1% in a pack is fatal.
- `min_temperature` is excluded as a sibling clone: it runs 0-5 °C below the maximum, mostly 1-2 °C.
- SOC, voltage, current and energy columns are not 8-bit quantities.

## Accepted output

- Source rows: 16,100,728
- Dropped rows: 62 placeholder dropouts, 0 missing
- Primary samples: 20 (packs #1..#20)
- Primary values: 16,100,666
- Primary bytes: 16,100,666
- Minimum sample: 704,956 values (#15)
- Median sample: 809,117.5 values
- Maximum sample: 856,190 values (#18)
- Value range: 9..49 °C, 33-39 distinct values per pack, no negative values
- Value changes per pack: 9,492-14,646
- Aggregate decoded SHA-256 (samples concatenated in sorted order): `d284c4c0cb5a6f982b8f075baae79a0044d41497cdf727a3dfd25e8c5b367f57`
- Strict v2 (driver measurement): OK.
  - Nearest family: `pgc_arcticdem_v41_mosaic_dem_count_u8`, fdist 0.1404, d_bf 0.69, c_top3 1.12. It is not a clone.
  - best_bf 64.9 via `zl.delta_int`, gap_pct +1.81.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` returned PASS with no warnings.
- **Verify:** I ran `bash verify.sh` myself. It took 27.7 s and exited 0. It re-extracted all 20 archives, matched the RAR5 CRC32s, re-parsed independently with line splitting and regex, and found byte-identical samples. The index and manifest totals also matched.
- **Local build:** `build.sh` and `build.py` read only `.data/downloads`.
- **Bytes:** I decoded all 20 samples with `struct 'b'`.
  - Step changes are dominated by +1 (charging heat), with -1 and multi-degree drops at session boundaries.
  - Median run length is 19-54 rows. zlib -9 compresses 43-51x.
  - All 20 SHA-1s are distinct.
- **Source CSV:** I extracted `#20.rar` to scratch. Its CRC was `3b400182`, matching the pin. The header was as claimed, the 0/0 rows were confirmed as dropouts, max<min never occurs, and max-min is 0-5 °C.
- **Cadence:** packs #3 and #15 log at 8 s until about mid-2020, then mostly at 10 s. Each has about 3,400-4,200 gap-delimited sessions (median about 130 rows). This is the same logger and unit, and the manifest documents it as "8-10 s".
- **Rights:** I read the downloaded LICENSE and README myself. The archives are in the same git repository, and no credentials appear in any script. Vehicles are anonymised and only the temperature column is emitted.
- **Novelty:** I ran `novelty.py` through a /tmp wrapper, because the repo tool crashes on an unrelated malformed URL.
  - `--url` and `--terms` matched only this candidate.
  - `--type`, `--instrument` and `--archive` gave 0/0/0.
  - The vocabulary has no battery temperature family at any width.
- **Volume:** the recipe takes the full population (all 20 vehicles, all rows), and the 8-bit scope of the source is exhausted.
- **Minor notes, not blocking:**
  - The `build.py` docstring still says "observed 2x per pack" for the dropout rows; the manifest and README carry the correct counts.
  - The resource `sha256` field is descriptive; the per-file hashes live in `members.tsv`.
