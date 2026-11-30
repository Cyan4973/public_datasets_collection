# mendeley_milling_toolwear_dynamometer_force_f32

Three-component table-dynamometer process forces (Fx, Fy, Fz, newtons, 25 kHz)
from **Mendeley Data zpxs87bjt8 v3**, *Multivariate time series data of milling
processes with varying tool wear and machine tools* (T. Stiehl, Leibniz
Universität Hannover; data article doi:10.1016/j.dib.2023.109574). Nine solid
carbide TiN-TiAlN end mills of the same model were worn from new to end of
life (flank wear VB ≈ 150 µm) in 3-axis shoulder milling of cast iron
600-3/S. Three tools ran on each of three 5-axis machining centers. The
deposit says workpieces, setups and process parameters were identical on all
machines. Each run file `M<m>T<t>R<r>C<c>VB<vb>.h5` holds `/signals_sensor/`
`force_sensor_{x,y,z}` and `time_sensor` (25 kHz), the 500 Hz
`/signals_machine/*` controller signals, and `/labels/*`.

## License

CC BY 4.0. Evidence: the public API record
`https://data.mendeley.com/public-api/datasets/zpxs87bjt8` (version 3, DOI
10.17632/zpxs87bjt8.3) has `data_licence.short_name = "CC BY 4.0"` and
`url = http://creativecommons.org/licenses/by/4.0`. `download.sh` re-checks
this on every run.

## Scope and selection

The full deposit has 6,418 runs (10.6 GB). The recipe takes a deterministic,
stratified subset of **297 runs** (`runs.tsv`, 492,084,664 download bytes),
built by `scripts/select_runs.py` from `filelist.csv`. For each tool T1–T9
(T1–3 on M1, T4–6 on M2, T7–9 on M3), the runs are sorted by run number and 33
are kept, at rank positions `round(i*(n-1)/32)` for i = 0..32. Run number
increases with contact time and wear, so each tool contributes its first
(sharp) run, its last (worn) run, and evenly spaced runs in between: 99 runs
per machine, VB 3–160 µm (T8 starts at VB 34 upstream). `discover.sh`
regenerates `runs.tsv`. `download.sh` re-derives it and requires an exact
match.

## Output

Three primary series, one sample per run and axis (3 × 297 = 891 samples):

| series | source field | notes |
|---|---|---|
| `force_sensor_x_f32` | `/signals_sensor/force_sensor_x` | large positive DC (≈150–400 N mean), growing with wear |
| `force_sensor_y_f32` | `/signals_sensor/force_sensor_y` | near zero mean for sharp tools |
| `force_sensor_z_f32` | `/signals_sensor/force_sensor_z` | axial, small offset |

Each sample is the run's full `(1, n)` float32 array, written unchanged as
raw little-endian float32. Realized run lengths differ by machine: 110,250
values for all 99 M1 runs, 112,850 for all 99 M2 runs, and 111,150 for 98 of
the M3 runs. The exception is M3T8R1 at 111,000. Each run is about 4.4–4.5 s.
The exact `n` per run is `value_count` in `index/<id>/samples.jsonl`, and the
build writes the length histogram to `index/<id>/build_summary.json`.
Realized primary size: 397,087,200 bytes (132,362,400 per axis, 99,271,800
values). `time_sensor` (a pure time axis) and
the 500 Hz `/signals_machine` group (different quantity and rate) are not
emitted.

Index rows also carry `source_file`, `machine`, `tool`, `run`,
`contact_time_s`, `wear_vb_um`, `unit = "N"`, `sample_rate_hz = 25000`, the
stored-dtype `min`/`max`/`mean`, `unique_values` and the sample `sha256`.

## Decoding

`scripts/mill_h5.py` is a pure-stdlib HDF5 reader, derived from the
repository's `h5lite.py` and `cnc_h5.py`. The run files use superblock v0 and
version-1 object headers that carry new-style group messages: Link messages
padded to 8 bytes, plus a Link Info message. In the probed files,
`/signals_sensor` and `/labels` are compact, while `/signals_machine` uses
dense link storage (fractal heap plus a v2 B-tree name index, both
lookup3-checked). The reader supports compact, dense and symbol-table groups,
so a dense `/signals_sensor` would also decode. Force datasets are chunked
(one chunk of shape (1, n)), deflate-filtered, IEEE float32 LE, indexed by a
v1 chunk B-tree. Labels are int32 scalars and are cross-checked against
`runs.tsv`.

`scripts/selftest_mill_h5.py` builds synthetic HDF5 files byte by byte and
checks that they decode bit-exactly. The files cover compact and dense link
groups, a two-level chunk B-tree, deflate and shuffle+deflate, and partial
edge chunks. The self-test also checks lookup3 reference vectors and that
corruption and truncation are rejected. `build.sh` and `verify.sh` run it
first. During authoring the reader decoded four real files (M1T1R100, M2T5R1,
M2T5R928, M3T8R560), including their dense `/signals_machine` groups.
In all 297 downloaded files, `/signals_sensor` and `/labels` are compact and
`/signals_machine` is dense. The census was taken at build time.

## Scripts

- `download.sh` fetches the API record (validated, not hash-pinned because
  its `download_expiry_time` changes per call) and `filelist.csv` (sha256
  pinned). It re-derives `runs.tsv` and fetches the 297 run files with curl
  into `.part` files. Each file must match its pinned size and sha256, and
  verified files are skipped on re-runs. It then checks HDF5 metadata and
  labels (`scripts/validate_download.py`).
- `build.sh` runs the self-test, decodes the force axes and writes samples,
  the index and `build_summary.json`. NaN/Inf, constant series and label
  mismatches are fatal.
- `verify.sh` re-hashes downloads, re-decodes every run, requires byte
  equality with each sample, and checks that the time axis is 25 kHz with the
  same length. It recomputes stats from the stored float32 and rejects
  duplicates, constant samples, samples under 10% unique values, stuck stretches of
  250+ identical consecutive values, and samples
  with less than 10 N range. It also checks floors, the 1 GB cap and the
  manifest totals.

Logs: `$DATA_DIR/logs/mendeley_milling_toolwear_dynamometer_force_f32/`.

## Caveats

- Three machine tools. The deposit says process parameters and setups are
  identical, but force amplitude and DC level differ somewhat between
  machines and grow with wear. Same quantity, unit, sensor and rate
  throughout.
- The x axis carries a large DC offset while y and z are nearer zero mean.
  Each axis is therefore its own series.
- Value diversity varies between runs. Most samples have more than 99% unique
  float32 values. A few M1 runs, such as M1T2R400 x (22% unique) and M1T2R39 x
  (46% unique), have values clustered on a coarser grid, but they still carry
  full force dynamics over a 600–1,300 N range. The longest stretch of
  identical consecutive values in any sample is 9. verify.sh therefore uses a
  10% unique floor plus a stuck-signal check, rather than a 50% floor.
