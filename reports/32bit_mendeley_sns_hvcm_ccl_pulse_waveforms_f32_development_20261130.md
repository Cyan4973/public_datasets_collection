# SNS HVCM CCL pulse waveforms float32 development

## Outcome

Accepted `mendeley_sns_hvcm_ccl_pulse_waveforms_f32`. This is the first local material from pulsed-power klystron modulators. It contains per-pulse waveforms of the High-Voltage Converter Modulators (HVCM) that drive the coupled-cavity linac (CCL) klystrons of the ORNL Spallation Neutron Source, 2020-2022.

The broad modality, digitized power-electronics voltage and current waveforms, already exists at other widths: `figshare_oscgrid_comtrade_raw_adc_i16` (grid oscillograms) and `princeton_magnet_ferrite_single_cycle_vi_f64` (ferrite excitation). This recipe is therefore labelled `new_source`, not `new_modality`. The measured zlsim verdict is OK.

## Source and rights

- Source: Mendeley Data `kbbrw99vh8` version 5, DOI `10.17632/kbbrw99vh8.5`, "Real Electronic Signal Data from Particle Accelerator Power Systems for Machine Learning Anomaly Detection" (Radaideh, Pappas, Cousineau; published 2022-07-19; data article Data in Brief 43, 108473).
- File used: `CCL.npy`, 518,364,128 bytes, sha256 `80a142040755d88fe4bc35a4be0e9b6ac74c5694544af6fa4ae333a9455c579d` (as published in the API record), md5 `2d3802b6cc3213b285a8dbc32c66b82a`.
- Also fetched: `load_dataset.py`, 3,480 bytes, pinned sha256. It is used only to confirm the 14 channel labels and the 400 ns sampling, and is never executed.
- Not fetched: the RFQ, DTL and SCL tensors (other subsystems; SCL alone is 1.16 GB), the `*_labels.npy` pickles and `sample_data.xlsx`.
- License: CC BY 4.0, dataset-wide. It is shown on the landing page and in the public API record's `data_licence`. `download.sh` re-validates the license, version, DOI and file id, size and sha256 on every run. Access is anonymous (public-files endpoint, 302 to S3).

## Shape and conversion

`CCL.npy` is NPY v1.0 with header length 118 (data offset 128), `'<f4'`, C order, shape `(2057, 4500, 14)`. Each pulse is a contiguous 4,500 × 14 block. Channel `c` is the stride-14 slice starting at element `c`, and it is written unchanged as 4,500 little-endian float32 values (18,000 bytes). One sample is one pulse of one channel.

The values are the publisher's native float32 engineering units. They are digitizer-quantized and decimal-rounded to about 5 significant digits. Nothing is widened, rescaled or interpolated locally.

Missing-value and degeneracy policy, implemented in both build.py and verify.py:
- Whole-pulse byte duplicates are dropped. None were found.
- Pulses whose MOD-V peak is below 1,000 are dropped as idle: the modulator did not fire. This removes 31 pulses (indices 1767-2054, peaks of 358 or less, against 5,582 or more for every firing pulse).
- Pulse-channel records with NaN/Inf, a constant value, or fewer than 16 distinct values are excluded for that series only. This removes 33 A+IGBT-I dead-sensor traces with about 10 levels near -11.5, while the minimum among live records is 42. The threshold was chosen after looking at the data, and the README says so.
- More than 2% exclusions in any series fails the run.

## Accepted output

| series | samples | bytes | realized range |
|---|---|---|---|
| a_plus_igbt_i_f32 | 1,993 | 35,874,000 | -2500.6..1646.3 |
| a_plus_star_igbt_i_f32 | 2,026 | 36,468,000 | -2467.1..1815.3 |
| b_plus_igbt_i_f32 | 2,026 | 36,468,000 | -2916.8..1938.3 |
| b_plus_star_igbt_i_f32 | 2,026 | 36,468,000 | -2987.4..1430.7 |
| c_plus_igbt_i_f32 | 2,026 | 36,468,000 | -2579.6..1969.1 |
| c_plus_star_igbt_i_f32 | 2,026 | 36,468,000 | -2476.1..1808.0 |
| a_flux_f32 | 2,026 | 36,468,000 | -27.524..25.908 |
| b_flux_f32 | 2,026 | 36,468,000 | -31.127..27.541 |
| c_flux_f32 | 2,026 | 36,468,000 | -44.738..55.338 |
| mod_v_f32 | 2,026 | 36,468,000 | -1205..145050 |
| mod_i_f32 | 2,026 | 36,468,000 | -63.323..146.3 |
| cb_i_f32 | 2,026 | 36,468,000 | -33.8..45.243 |
| cb_v_f32 | 2,026 | 36,468,000 | 65.137..2281.9 |
| dv_dt_f32 | 2,026 | 36,468,000 | -1666.5..1038.6 |

- Primary samples: 28,331
- Primary values: 127,489,500
- Primary bytes: 509,958,000 (98% of the 518 MB download)
- Every sample is 4,500 values (minimum, median and maximum are all 4,500)
- Pulses: 2,057 in the source, 2,026 firing kept, 31 idle dropped, 0 duplicates
- zlsim (driver): OK. IGBT currents and DV/DT are nearest downstream PTB-XL ECG (0.079-0.085). MOD-I is 0.071 from mouselight axon z. CB-I is 0.065 from NHTSA barrier force (compression-equivalent, but not close in features). MOD-V is 0.0531 from DANDI patch-seq (compression-equivalent, just above the line). CB-V is 0.051 from downstream air pressure. A/B/C-FLUX are 0.034-0.037 from downstream mouselight axon z but not compression-equivalent (loss 0.26-0.29).

## Judge checks

- `gate.py staging/mendeley_sns_hvcm_ccl_pulse_waveforms_f32`: PASS, no warnings.
- `verify.sh`: re-run by the judge, ok (29 s). It runs the selftest, re-checks the source sha256 and header, re-derives all 28,331 samples through an independent struct path with byte equality, checks sha256 and stored-float32 min/max, re-applies the policy, and checks for stray files and that manifest totals match. `build.sh` reads only local files.
- Bytes (stdlib `struct` scripts under /tmp, 6 samples per series plus a full scan):
  - Ranges match the channel semantics. Values are IEEE float32 with 12-14 exponents per record and full mantissa use.
  - They sit on digitizer lattices: IGBT 1.22/1.3/1.32, MOD-V 22.2/22.3/24.4/24.5/25.4, CB-V 0.1, flux 0.0122, MOD-I about 0.025, CB-I 0.061.
  - Second differences are zero for only 1-7% of points, so there is no linear upsampling. This is the difference from the screened-out Movebank magnetometer, which was CSV-printed and interpolated.
  - Each record has 42 to 4,041 distinct values. The most common value takes at most 26% of a record (CB-I baseline). There are no fill warnings, no NaN/Inf, and no byte-duplicate records in any series.
- Structure finding, documented rather than repaired:
  - Pulses 0-1751 form three 584-pulse blocks. Pulse p+584 is a recording of the same event about 31-32 samples later (p+1168 about 63-64 samples later), with cross-correlation 0.999 or more at the best lag. Only 8-18% of values coincide at that lag, and the MOD-I and CB-V levels differ.
  - The A+IGBT-I dead-sensor runs repeat at the same block offsets (315-338, 899-922, 1483-1506).
  - Consecutive pulses inside a segment are similarly near-identical (r about 1.0000, 12% equal values).
  - These are distinct natural digitizations of a repetitive pulsed machine, not copies. Effective event diversity is therefore about 890 events rather than 2,026 pulses. Downstream sub-sampling makes this harmless.
- Homogeneity: the API description says the data come from more than 15 HVCM systems in four subsystems. CCL therefore pools several modulators with digitizer scale factors that differ by 15% or less at the same magnitude, which is acceptable within one channel and unit.
- Documentation corrections:
  - DV/DT: the manifest's "about -140..+140 on a typical pulse" understates the channel. Per-pulse peak |DV/DT| percentiles are 21 / 109 / 175 / 486 / 804 / 1400 / 1666 (min / p10 / p25 / median / p75 / p90 / max), with 70% of pulses above 250. The pulses with the larger swing belong to the modulator group whose DV/DT steps are exactly 2.4.
  - Quantization steps: the manifest's single steps ("about 1.22", "about 24.4") are the most common values; the actual steps vary by modulator, as listed above.
- Rights: the landing page shows CC BY 4.0 (v5, 19 Jul 2022). The API record validated by today's download run shows `data_licence` CC BY 4.0. A live re-probe by the judge got a transient 502. No credentials are in any script, and there is no personal data.
- Novelty: `novelty.py --url ... --terms HVCM klystron "converter modulator" "Spallation Neutron" IGBT kbbrw99vh8` matches only this recipe. The type/instrument/archive check finds 0 of the same type and instrument; the only same-archive recipe is the Mendeley milling forces. Nothing turns up downstream or in the registry.
