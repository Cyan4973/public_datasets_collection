# SNS HVCM pulse waveforms, CCL subsystem (float32)

Per-pulse waveforms of the High-Voltage Converter Modulators (HVCM) of the
Spallation Neutron Source at Oak Ridge National Laboratory. These IGBT
H-bridge boost modulators drive the coupled-cavity linac (CCL) klystrons with
pulses of about 1.3 ms at up to about 137 kV. Source: Mendeley Data
[kbbrw99vh8 v5](https://data.mendeley.com/datasets/kbbrw99vh8/5), "Real
Electronic Signal Data from Particle Accelerator Power Systems for Machine
Learning Anomaly Detection" (Radaideh, Pappas, Cousineau, 2022; data article
Data in Brief 43, 108473).

## License

CC BY 4.0. The Mendeley public API record
(`https://data.mendeley.com/public-api/datasets/kbbrw99vh8`) has
`data_licence.short_name = "CC BY 4.0"`, `full_name = "Creative Commons
Attribution 4.0 International"` and `url = http://creativecommons.org/licenses/by/4.0`.
`download.sh` re-checks this field, along with version 5 and DOI
`10.17632/kbbrw99vh8.5`, on every run.

## What is collected

One file, `CCL.npy` (518,364,128 bytes, sha256 `80a14204…579d` as published
by the API). It is NPY v1.0 with a header length of 118 (data offset 128),
`descr '<f4'`, `fortran_order False` and shape `(2057, 4500, 14)`: 2,057
pulses, each with 4,500 time samples at 400 ns (1.8 ms) and 14 channels. The
channel labels come from the publisher's `load_dataset.py`, which
`download.sh` fetches and checks but never executes.

Each channel becomes one series, and each pulse of each channel becomes one
sample of 4,500 float32 values (18,000 bytes). The realized output has 2,026
samples per series (1,993 for A+IGBT-I), 28,331 files and 509,958,000 bytes
(127,489,500 values). Series by channel index:

| idx | label | series |
|---|---|---|
| 0-5 | A+/A+*/B+/B+*/C+/C+* IGBT-I | `{a,b,c}_plus[_star]_igbt_i_f32` |
| 6-8 | A/B/C-FLUX | `{a,b,c}_flux_f32` |
| 9 | MOD-V | `mod_v_f32` |
| 10 | MOD-I | `mod_i_f32` |
| 11 | CB-I | `cb_i_f32` |
| 12 | CB-V | `cb_v_f32` |
| 13 | DV/DT | `dv_dt_f32` |

The manifest lists the IGBT currents, MOD-V, MOD-I and DV/DT first. Per the
scout's zlsim pre-screen, these channels are farthest from existing 32-bit
families. The flux and CB-V channels sat near the 0.05 line on one pulse.

Not collected:
- the RFQ, DTL and SCL tensors, which come from other modulator subsystems
  with other set-points and are a separate regime;
- the `*_labels.npy` files, which are pickled object arrays and are never
  unpickled (labels are out of scope);
- `sample_data.xlsx`.

Normal and pre-fault pulses stay together because they come from the same
operating process. Units never mix inside a series. About 5% of the firing
pulses are reduced-voltage pulses, apparently ramp-ups after trips: their
CB-V median is between about 68 and 1.9e3 instead of about 2.05e3-2.18e3, and
their MOD-V peaks are proportionally lower, down to about 5.6e3. They are
genuine firing pulses of the same modulator and are kept.

## Conversion

There is none. Each pulse is a contiguous C-order 4500×14 block of
little-endian float32 values. Channel `c` is the stride-14 slice starting at
element `c`, and it is written out with its bytes unchanged.

The published values are digitizer-quantized and appear rounded to about 5
significant decimal digits before they were stored as float32. Examples: IGBT
currents step by about 1.22, MOD-V by about 24.4, CB-V by 0.1, with about
400-1,700 distinct values per pulse-channel. This is the publisher's native
float32 form. The recipe does not widen, rescale or interpolate anything.

## Missing-value and degeneracy policy

build.py and verify.py implement this policy independently:
- A pulse whose complete block is byte-identical to an earlier pulse is
  dropped from every series.
- A pulse whose MOD-V (channel 9) peak is below 1,000 did not fire. It is
  dropped from every series. In CCL.npy these idle pulses peak at 358 or
  less, while every firing pulse peaks at 5,582 or more. All their channels
  are baseline noise (7-40 distinct levels on most channels, up to about 220 on CB-V and DV/DT). 31 pulses fall
  here, all in the last part of the tensor (indices 1767-2054).
- A pulse-channel record that contains NaN/Inf, whose 4,500 values are all
  equal, or that has fewer than 16 distinct values (a dead sensor trace) is
  excluded for that series only. In CCL.npy this applies only to 33
  A+IGBT-I records. Those records are flat noise with about 10 levels around
  -11.5, recurring in runs (pulses 315-338, 899-922, 1483-1506 and a few
  later ones), while the other 13 channels of the same pulses are normal.
  Every live record in any channel has at least 42 distinct values. Excluded
  records and idle pulses are listed in `filtered/<id>/build_stats.json`.
- If more than 2% of any series' firing pulses are excluded, the run fails.
  A+IGBT-I is at 33/2026 = 1.6%.

No NaN/Inf, no constant records and no duplicate pulse blocks or channel
records exist in the file.

The 16-distinct-value threshold was added in the build phase, after verify's
low-diversity check flagged these records on the first full build.

`verify.sh` re-derives every sample through a separate struct-based path and
requires byte equality, matching sha256, and min/max equal to the stored
float32 values. It also checks for stray files, rejects degenerate or
low-diversity series, and confirms the floors, the cap and the manifest
totals.

## Scripts

- `download.sh`: API record validation, then `load_dataset.py` (pinned
  sha256, labels checked), then `CCL.npy` with resumable curl `-C -`, size and
  sha256 checks, the md5 logged, and NPY header validation
  (`scripts/hvcm_npy.py check`).
- `build.sh`: synthetic NPY self-test (`scripts/selftest_hvcm_npy.py`), then
  `scripts/build.py`.
- `verify.sh`: self-test, then `scripts/verify.py`.

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/mendeley_sns_hvcm_ccl_pulse_waveforms_f32/`.

## Novelty

This is a new modality locally: pulsed-power klystron-modulator waveforms.
The nearest accepted families are `figshare_oscgrid_comtrade_raw_adc_i16`
(50 Hz grid oscillograms, i16) and `mendeley_milling_toolwear_dynamometer_force_f32`
(same host, machining forces). No HVCM, klystron or SNS material appears in
the recipes, the registry or the downstream corpus (scout `novelty.py` check).

zlsim gate (build phase, 2026-11-30): verdict `OK`, no primary series
redundant. Nearest families by distance (loss = compression loss relative to
the candidate's own compressor):
- IGBT currents and DV/DT: PTB-XL ECG f32, distance about 0.079-0.085.
- MOD-I: mouselight axon z, distance 0.071.
- CB-I: NHTSA barrier load-cell force, distance 0.065. This one is
  compression-equivalent (loss -0.002) but not statistically close.
- MOD-V: DANDI patch-seq membrane potential, distance 0.0531. It is
  compression-equivalent (loss 0.005) and only just above the 0.05 line.
- CB-V: downstream air pressure, distance 0.051 (loss 0.106).
- A/B/C-FLUX: downstream mouselight axon z, distance about 0.034-0.037, which
  is under 0.05. They are not compression-equivalent (loss about 0.26-0.29).
  The local mouselight family is at distance 0.051-0.054 with loss
  0.008-0.046, which is borderline.

The IGBT, MOD-I, DV/DT and CB-I channels carry most of the novelty. The flux,
MOD-V and CB-V channels are kept because they are distinct physical channels
of the same pulse, but they are the weakest on breadth.
