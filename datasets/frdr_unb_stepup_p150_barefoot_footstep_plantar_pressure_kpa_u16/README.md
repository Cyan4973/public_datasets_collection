# UNB StepUP-P150: barefoot preferred-speed footstep pressure volumes (uint16 kPa)

Raw plantar-pressure footsteps from **StepUP-P150** (University of New Brunswick,
FRDR doi:[10.20383/103.01285](https://doi.org/10.20383/103.01285), descriptor
[Sci Data 12, 1415 (2025)](https://doi.org/10.1038/s41597-025-05792-1)).
150 people walked back and forth over a 3.6 m x 1.2 m Stepscan
piezoresistive runway (2 x 6 tiles, 720 x 240 sensors, 0.5 cm pitch,
4 sensors/cm2, 100 Hz, 10 kPa threshold sensitivity, 1,510 kPa range). Each
90 s walking trial is published as `trial.npz`, a native `uint16` kPa tensor
of shape (~9000, 720, 240), plus a `metadata.csv` that segments the trial into
footsteps with manually verified 3-D bounding boxes and labels.

This recipe emits **one sample per footstep**: the source's own inclusive
bounding box `StartFrame..EndFrame x Ymin..Ymax x Xmin..Xmax` cut verbatim
from `trial.npz` `arr_0`, serialized frame-major and then row-major as
little-endian `uint16`.

## Scope

| item | value |
| --- | --- |
| participants | 30 fixed: 001, 006, 011, ..., 146 (every 5th) |
| condition | footwear `BF` (barefoot or sock), task `W1` (preferred-speed walking) |
| footsteps | 3,020 metadata rows; 260 with `Exclude == 1` dropped (Incomplete/Outlier/Standing); 4 with `EndFrame == T` dropped; **2,756 kept** |
| sample size | 43,520-190,008 values (median 82,947), shape about 60-100 frames x 45-65 x 17-30 |
| primary output | 234,958,864 values = **469,917,728 B** |
| download | 61 files, 189,789,451 B (30 trial.npz files of 5.0-8.0 MB, 30 metadata.csv files, README) |

Left and right footsteps are the same quantity and stay mixed in native order.
Shod conditions (ST/P1/P2), other walking speeds (W2-W4) and balance trials
(S1-S3) are left out because they are different loading regimes. The
published `pipeline_1/2.npz` files (rotated and time-resampled float64) and
`preprocessed.npz` are derived and are not used.

## Conversion

- `download.sh` fetches the pinned files with resumable curl (`-C -`, stall
  detection, no `--max-time`). Every `trial.npz` is fully inflated after
  download and its ZIP64 layout, member CRC-32, inflated size and NPY header
  (`'<u2'`, `fortran_order: False`, shape `(T, 720, 240)`) must match the pins
  in `scripts/stepup_pins.tsv`.
- `build.sh` parses the ZIP local header by hand. Sizes in the local header
  are `0xFFFFFFFF` and come from the ZIP64 extra; general-purpose bit 3 is
  required clear, and the data starts at `30 + name_len + extra_len`. It then
  raw-inflates (`wbits=-15`, bounded output) one 345,600-byte frame at a time
  and appends each active footstep's rows to that footstep's sample file. No
  trial is held in memory. The source bytes are already `'<u2'` and are copied
  unchanged.
- `verify.sh` re-derives **every** sample with an independent decoder: the
  `zipfile` streaming reader with its own CRC check, a regex NPY header parser
  and `array('H')` slicing. It byte-compares every sample and checks the index
  fields, per-sample SHA-256, stored min/max, zero fraction, degeneracy rules,
  floors, the aggregate hash and the manifest totals.
- Both scripts first run a synthetic self-test with 18 negative cases.

### Bounding-box convention

The boxes are treated as **inclusive on all three axes**. Authoring probe on
pids 001 and 036 (215 footsteps):

- non-zero pressure spans exactly `Ymin+1..Ymax-1` and `Xmin+1..Xmax-1`, so
  the box has a symmetric one-sensor zero margin;
- `StartFrame` is the first loaded frame in 206 of 215 footsteps;
- the last loaded frame is mostly `EndFrame` or a few frames later (sub-10 kPa
  tails). The `EndFrame` frame itself is blank in about 20% of footsteps.

Footstep 0 of participant 001 is `212..288 x 76..131 x 167..189`, which gives
77 x 56 x 23 = 99,176 values. `EndFrame == T`, which points one frame past
the tensor, occurs only for footsteps cut off by the end of the recording.
Most of those carry `Exclude == 1`. The four that do not (036/131, 061/111,
066/117, 071/109) are dropped and counted. `EndFrame > T` is fatal.

## Value profile (realized build, all 2,756 samples)

- Zeros: 79.5% of all stored values (per footstep 69.0-89.2%, median 79.5%).
  These are native unloaded-sensor readings (the margin, the arch, and parts
  of the sole not yet or no longer in contact). **This is right at the gate's
  80% one-value fill advisory.** The zeros are kept as published: no trimming,
  padding or removal.
- Stored values 0..1,490 kPa overall (per-footstep peak 155-1,490, median
  479); mean 11.81; 1,225 distinct values overall, 143-766 per footstep
  (median 358). Nothing exceeds the documented 1,510 kPa range, and there is
  no sentinel: verify rejects any value >= 65000.
- Footsteps: 1,385 Left, 1,371 Right.
- The card's probe of 3 footsteps found zlib -9 ratios of 7.2-8.1x.

## Integrity pins: what is and is not pinned

FRDR publishes no per-file checksums.

- `README.txt` and all 30 `metadata.csv` files are pinned by size and SHA-256.
  They were fetched in full during authoring.
- For each `trial.npz`, `scripts/stepup_pins.tsv` pins the archive size, the
  member CRC-32, the inflated size, the deflate size and the frame count. These
  came from range reads of each file's ZIP central directory and NPY header.
- The archive SHA-256 is pinned for all 30 trials. 001 and 036 were pinned
  during authoring (downloaded in full then to validate the decoder and the box
  convention). The other 28 were pinned in the build phase from the driver's
  first download (2026-12-23). That download passed the full-inflate CRC-32,
  size and NPY-header checks against the range-read pins, and the hashes were
  recomputed independently and matched the record that download.sh wrote.
- `download.sh` still checks the CRC-32 over the full 3.1 GB inflated member
  of every trial. The `trial_sha256.observed.tsv` fallback in download.sh and
  verify now only matters if a pin is reset to `-`.

## License and attribution

CC BY 4.0. Quote from `submitted_data/README.txt`: "These data are available
under a CC BY 4.0 license <https://creativecommons.org/licenses/by/4.0/>".
Cite both:

- Larracy, R. et al. (2025). *StepUP-P150: A Dataset of High-Resolution
  Plantar Pressure Measurements with Varying Footwear Types and Walking Speeds
  for Gait Analysis and Recognition.* FRDR. doi:10.20383/103.01285
- Larracy, R. et al. (2025). *A dataset of high-resolution plantar pressures
  for gait analysis across varying footwear and walking speeds.* Scientific
  Data 12, 1415. doi:10.1038/s41597-025-05792-1

## Safety

This is human gait (biometric) material that the authors released for
footstep-recognition research. Participants are identified only by numeric
IDs. `participant_metadata.csv` (demographics and anthropometrics) is neither
downloaded nor emitted. The samples hold only sensor pressures.

## Files

- `download.sh`, `build.sh`, `verify.sh`: the script contract. Logs go to
  `$DATA_DIR/logs/<id>/`.
- `scripts/stepup.py`: the pure-stdlib decoder, selection, build, verify and
  self-test.
- `scripts/stepup_pins.tsv`: per-participant pins.
