# TRI / Attia 2020 closed-loop fast-charging: Arbin cell current, float32

Measured cell current (A) from the Arbin LBT cycler logs of the four
closed-loop-optimization (CLO) rounds of Attia et al., "Closed-loop
optimization of fast-charging protocols for batteries with machine learning",
Nature 578, 397-402 (2020), doi:10.1038/s41586-020-1994-5. Each sample is one
cell-channel CSV: one A123 APR18650M1A (1.1 Ah LFP/graphite) cell cycled about
100 times in a 30 degC chamber under one multi-step 10-minute fast-charge
protocol. The `Current` column is emitted in logging order as little-endian
IEEE-754 float32.

- Source: BSEBench raw mirror of data.matr.io,
  `huggingface.co/datasets/bsebench-org/tri-attia-fast-charge-2020-raw`,
  pinned at git revision `d708eaba2379fdb87839e05e080073de012f5815`. The mirror
  re-hosts the official `data.matr.io/1/api/v1/file/<id>/download` files
  unchanged, organized as `source_files/<kind>/<batch>/`.
- License: CC BY 4.0. Evidence comes from the mirror card (`license: cc-by-4.0`,
  "The source page and API configuration identify the dataset license as
  Creative Commons Attribution 4.0 International (CC BY 4.0)") and from
  `BSEBENCH_SOURCE.json` (spdx `CC-BY-4.0`, `source_catalog_license_verified:
  true`). The upstream platform's own license configuration,
  `https://data.matr.io/1/api/v1/edp/configuration`, returns
  `"license": {"label": "CC BY 4", "url": "https://creativecommons.org/licenses/by/4.0/"}`.
  `download.sh` fetches the mirror's capture of it,
  `verification/tri_edp_configuration.json` (499 bytes, byte-identical to the
  live endpoint on 2026-12-20), and greps it for that label. All three
  evidence files are pinned by SHA-256. See the manifest `[license].notes`.

## Scope

| Round | Files in mirror | Kept | Notes |
|---|---:|---:|---|
| Batch_oed_0 | 48 | 46 | CH17 and CH27 excluded (aborted, never completed a cycle; `excluded.tsv`) |
| Batch_oed_1 | 46 | 46 | no CH4/CH5 upstream |
| Batch_oed_2 | 48 | 48 | |
| Batch_oed_3 | 48 | 48 | |

That gives 188 samples from 2,597,377,802 CSV bytes. Realized output:
17,090,152 values, 68,360,608 bytes (85,093 to 144,844 values per sample,
the largest being oed_3_CH07; median 89,279.5; oed_2 samples 86,573 to
128,954). No empty Current cells were encountered. The 46 Batch9 long-life validation CSVs (8.68 GB, up to 4 GB each) are
left out. They are a different campaign stage, about 1000 cycles to end of
life, and too large for the download bound. The MATLAB struct and JSON-ZIP
files hold the same data in larger containers and are never fetched.

## What the series looks like

The current is positive for charge and negative for discharge. In each cycle:

- CC1..CC4 fast-charge steps of about 3.6C to 8C (up to about 8.8 A), from 0 to
  80% SOC in 10 minutes;
- a 1C CC-CV top-up to 3.6 V, with a smooth CV taper;
- rests logged as exactly `0.0`;
- a 4C discharge near -4.4 A, then a CV hold at 2.0 V.

Each test starts with an initial rest, a 1C discharge and slow diagnostic
cycles. CC segments carry instrument noise around their set-points
(e.g. -4.4000921 / -4.3999829). Logging is about every 5 s, with extra
event-triggered records, so the time step is irregular.

## Batch_oed_2 prior-round prefix (dropped)

45 of the 48 Batch_oed_2 CSV exports begin with a verbatim copy of the final
~22 h (cycles ~80-111) of the oed_1 cell previously on the same channel. The
copy is identical in DateTime and Current; Data_Point is renumbered from 0.
Cycle_Index then resets to 0 and the new cell's own test begins. For example,
oed_2_CH20 opens with the last rows of oed_1_CH20 (Cycle_Index 82..111). Each
copy is 17,208 to 23,103 rows, 1,007,877 rows in total. It is dropped so that
each sample is one cell's own test and no row is duplicated across samples.
The three oed_2 files without a reset (CH1, CH4, CH5; oed_1 has no CH4/CH5)
start at Cycle_Index 0 and are kept whole.

The trim is all-or-fatal, in build and verify alike:

- only oed_2 files may contain a Cycle_Index decrease;
- such a file must contain exactly one, and the row there must have
  Cycle_Index 0;
- the N rows before it must equal, row by row, the last N rows of the same
  channel's oed_1 file in `selection.tsv`, comparing the DateTime and Current
  strings. A missing oed_1 file or any differing row stops the run.

The dropped count is the index field `dropped_prior_round_rows` (0 when
nothing is dropped); per-sample counts and the total are also in
`filtered/<id>/ingest_stats.json`. `verify.sh` additionally checks that no
kept row's DateTime occurs in the kept rows of any other sample on the same
channel.

## Conversion

1. `download.sh` fetches the 188 CSVs with resumable, stall-bounded curl. Each
   file must match its pinned size and SHA-256 (`selection.tsv`), and the same
   hash must appear in the mirror's `SHA256SUMS.txt`. A preflight then parses
   the header and the first 5,000 rows of every file.
2. `build.sh` (`scripts/attia_current.py`) finds `Current`, `Cycle_Index` and
   `DateTime` by header name, checks each row against the header field count,
   and drops the proven oed_1-copy prefix of oed_2 files (above). Each non-empty cell goes
   through `float()` and is rounded to float32. The string must be a
   <=8-significant-digit rendering of that float32; ties are accepted
   half-even or half-up, because the export prints the float32 6.16015625 as
   `6.1601563`. A string with more digits would be a float64 print. That is
   fatal: the build stops rather than narrowing. All probed values passed this
   check.
3. Missing values: empty `Current` cells are skipped and counted in the index
   (`skipped_empty_current`); none occur. Non-numeric, non-finite and |I| > 12 A values,
   ragged rows, files under 1,000 values, and files without a completed cycle
   are all fatal.
4. `verify.sh` (`scripts/verify_current.py`) re-derives every sample with an
   independent parser: line splitting plus a Decimal-based float32 print
   check, and its own implementation of the oed_2 prefix trim. It then:
   - compares bytes and every index field;
   - checks that kept DateTimes are disjoint between samples on a channel;
   - recomputes min/max from the stored float32;
   - rejects constant samples, samples with fewer than 100 distinct values,
     samples without both charge and discharge current, and duplicate samples;
   - checks the manifest totals and the acceptance floors.

Samples go to `samples/<id>/cell_current_f32/oed_<round>_CH<nn>.bin`, ordered
by round, then channel. The index (`index/<id>/samples.jsonl`) also records
the source file, source SHA-256, source row count, dropped prior-round rows,
max Cycle_Index, zero count, distinct count and min/max (all on kept rows
except the source row count).

## Not emitted (by design)

- Voltage: a float32 battery voltage family already exists
  (rwth_isea_home_storage_battery_voltage_f32).
- Charge/Discharge capacity and energy: cumulative curves.
- Test_Time, Step_Index, Cycle_Index, dV/dt, Temperature: auxiliary metadata,
  or a different quantity with float64-printed values.

## Novelty

There is no existing recipe for battery-cycler current at 32 bits. The nearest
neighbors:

- borealis_mcmaster_a123_hev_wltp_aging_ah_current_f64: Digatron, float64,
  HEV drive cycles;
- kollmeyer_panasonic18650pf_drive_cycle_voltage_f64: same mirror
  organization, different dataset, terminal voltage, f64.

Strict v2 (`zlsim.py gate`) on the full trimmed output (188 samples) returns
`OK`, with no clone, no redundant series, and no sibling, fill or interleave
warning. The nearest families are mendeley_sns_hvcm `mod_i_f32` (fdist 0.199,
d_bf 0.23; candidate best_bf 2.35 vs 2.97), the Transformer OOD `mod_i_f32`
(fdist 0.213) and Transformer train `dv_dt_f32` (fdist 0.215). Production gap
is +0.23%, so the existing models already handle this kind of series well. The
value is the new physical regime, not a model failure case.

## Re-resolving the selection

`discover.sh` fetches the HF tree listing and `SHA256SUMS.txt` for the pinned
revision into a scratch directory, regenerates `selection.tsv` and
`excluded.tsv` with `scripts/discover.py`, and diffs them against the committed
copies. It is documentation only and not part of the acceptance path.
