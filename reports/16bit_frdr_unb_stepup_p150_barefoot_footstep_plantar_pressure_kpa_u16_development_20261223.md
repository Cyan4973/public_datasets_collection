# StepUP-P150 barefoot footstep plantar pressure uint16 development

## Outcome

Accepted `frdr_unb_stepup_p150_barefoot_footstep_plantar_pressure_kpa_u16` from the official StepUP-P150 release. The release is FRDR publication 1280, doi:10.20383/103.01285, with data descriptor Sci Data 12, 1415 (2025).

This is the first high-resolution dynamic footstep pressure imaging family in the corpus. The nearest local relative is `physionet_pmd_vista_fsa_pressure_map_u16`, a static in-bed 32x64 mat sampled at 1 Hz that stores 12-bit counts. This family differs in sensor, resolution, cadence (100 Hz heel-to-toe roll-off), unit (kPa) and sparsity. The plantar-force and force-plate families (`physionet_gaitndd_fsr_foot_force_i16`, `mendeley_horst_gait_kistler_forceplate_fz_adc_i16`, `physionet_gaitpdb_ultraflex_insole_vgrf_f64`) are 1-D force channels, not spatial pressure maps. Strict v2 measured STRONG: nearest family fdist 0.4308 (`noaa_ghcn_daily_snwd_by_station:ghcn_value_i16`), best_bf 10.15, top op `zl.sparse_num`, gap_pct -0.74.

## Source and rights

- Source: FRDR publication 1280, public Globus HTTPS collection `https://g-772fa5.cd4fe.0ec8.data.globus.org/1/published/publication_1280/submitted_data/`. The landing page is `https://www.frdr-dfdr.ca/repo/dataset/5aebad39-7977-475d-8f1b-41f22599b5a4`.
- Download: 61 files, 189,789,451 B:
  - `README.txt` (8,918 B, SHA-256 `d9b228a0f5c3a3ecab89626c4e047f86ca2c79e7ef32868fa4b3288498780ce4`)
  - 30 `py/<pid>/BF/W1/metadata.csv`
  - 30 `py/<pid>/BF/W1/trial.npz` (4,992,415–7,978,057 B each)
  - All files are pinned by size and SHA-256 in `scripts/stepup_pins.tsv`. Each trial is also pinned by member CRC-32, inflated size, deflate size and frame count.
- License: CC BY 4.0. The pinned README states: "These data are available under a CC BY 4.0 license <https://creativecommons.org/licenses/by/4.0/>". The FRDR landing page shows the same license.
- Attribution: the FRDR DOI and the Scientific Data descriptor (doi:10.1038/s41597-025-05792-1).
- Safety: de-identified (numeric participant IDs), consented human gait data, flagged `contains_sensitive_data = true`. `participant_metadata.csv` (demographics) is neither downloaded nor emitted.

## Shape and conversion

Each natural record is one footstep as segmented by the dataset itself. A `metadata.csv` row gives an inclusive 3-D box `StartFrame..EndFrame x Ymin..Ymax x Xmin..Xmax`. The sample is `arr_0[a:b+1, y0:y1+1, x0:x1+1]` from the raw `trial.npz` tensor (NPY v1.0 `'<u2'`, C order, shape (8,940–9,240, 720, 240), kPa at 100 Hz). It is serialized frame, then row, then column, as little-endian uint16, with source bytes copied unchanged. There is no scaling, rotation, resampling, padding or trimming. The derived `pipeline_1/2.npz` (float64) and `preprocessed.npz` files are never read.

The inclusive convention matches the authors' own `example_code/python/normalize_footsteps.ipynb`, which extracts `data[start_frame:end_frame+1, y_min:y_max+1, x_min:x_max+1]`.

`build` parses the ZIP64 local header by hand and raw-inflates one 345,600 B frame at a time, so no trial is held in memory. `verify` re-derives every sample with an independent decoder: `zipfile` streaming with its own CRC check, a regex NPY header parser and `array('H')` slicing.

Scope: 30 fixed participants (001, 006, …, 146), footwear BF (barefoot or sock), task W1 (preferred-speed walking). Of 3,020 metadata rows, 260 with `Exclude == 1` (Standing, Incomplete or Outlier) are dropped. So are 4 footsteps whose `EndFrame` equals the recording length (036/131, 061/111, 066/117, 071/109). Left and right footsteps are one quantity and stay mixed in native order.

## Accepted output

- Series: `stepscan_bf_w1_footstep_pressure_kpa_u16` (primary, native_numeric, uint16 LE)
- Primary samples: 2,756 (1,385 Left, 1,371 Right; 70–124 per participant)
- Primary values: 234,958,864
- Primary bytes: 469,917,728
- Minimum sample: 43,520 values
- Median sample: 82,947 values
- Maximum sample: 190,008 values
- Shape ranges: 47–102 frames x 34–70 rows x 16–42 columns
- Values: 0–1,490 kPa, mean 11.81, 1,225 distinct values. Per-footstep peaks are 155–1,490 (median 479). No values exceed 1,510 kPa.
- Zero fraction: 0.795 overall, 0.690–0.892 per footstep. These are native unloaded-sensor readings, kept as published.
- Aggregate SHA-256 over the sample hashes: `26492a414ce4dbcb2ac83c10620e1b46648c98e12b82da50b1ec22c2bbe88955`

## Judge checks

- **Mechanics:** `gate.py` PASS, no warnings. Manifest totals match the realized output.
- **Reproducibility:** I re-ran `verify.sh` (exit 0). The selftest passed, all 2,756 samples were re-derived byte-identically, and it reported `verify_ok … zero_fraction=0.7952 max=1490`.
  - `build.sh`, `verify.sh` and `stepup.py` contain no network code.
  - `download.latest.log` shows 61 cache hits against the pinned SHA-256. All 30 trials passed the full-inflate CRC check on first download.
- **Independent decode:** my own `zipfile` + `struct` script matched `001_000..003` and `146_001..003` byte for byte. For those samples:
  - the ring of sensors just outside each box sums to 0;
  - the frame before `StartFrame` sums to 0;
  - the frame after `EndFrame` sums to 0–85 (sub-threshold tail).
- **Bytes:** I decoded 6 samples across pids 001–146. Frame-sum profiles rise from heel strike to a peak and fall to near 0 at toe-off. The high byte is 0–2, so the full 16-bit width is used where peaks exceed 255, and uint16 is the native dtype. The index has no duplicate hashes and no 3-D box overlaps within a participant, so no voxel is emitted twice.
- **Fill warning (mode_share 0.83):** justified. Zero is a real sensor reading inside the source's own footprint box (margin, arch, heel-only and toe-only phases), not a no-data code.
- **Novelty:** `novelty.py --terms` matched only this recipe. `--url` crashed on an unrelated malformed corpus URL, so I grepped the repository for the FRDR publication, host and DOI; there is no prior use (the only other FRDR hit is publication 103.01550, ultrasound IQ). `--type`, `--instrument` and `--archive` found only the PMD bed mat. Downstream has no plantar or footstep family.
- **Rights:** I read the pinned README license statement and the FRDR landing page (CC BY 4.0). The 60 accepted manifests flagged sensitive provide precedent for de-identified human physiological data.
- **Volume:** 470 MB primary from a 190 MB download. The full BF/W1 population (about 2.3 GB) exceeds the 1 GB cap, so a fixed every-5th-participant subset is a coherent bounded scope.
- **Residual caveat:** footsteps within one participant come from a single 90 s trial and are correlated. That is natural for the source and is not a defect.
