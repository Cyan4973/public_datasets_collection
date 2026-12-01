# BAM low-frequency ultrasonic pulse-echo shear-wave A-scan int16 development

## Outcome

I accepted `dataverse_bam_ultrasonic_concrete_shear_ascan_i16`. It is native signed 16-bit DAQ codes of low-frequency ultrasonic pulse-echo A-scans, recorded by BAM on three concrete step specimens with an ACS M2502 dual-aperture shear-wave DPC transducer array (orientation Rot00) and a National Instruments 16-bit DAQ at 2 MS/s.

This is the first ultrasonic NDT material in the corpus. It is distinct from the accepted `dataverse_bam_impact_echo_concrete_waveforms_i8`, which comes from different BAM deposits and uses a different technique (mechanical impact, 1 MS/s, 8-bit DSO). It is also distinct from the medical ultrasound RF/IQ families (`hf_openhrf_nuevosono_porcine_ivus_rf_f32`, `hf_openhrf_ulmshare_mouse_brain_iq_i16`), which are MHz-range medical channel data. Novelty is labelled `new_content_same_modality`, because pulse-echo ultrasound RF already exists at 32 bits.

## Source and rights

- Harvard Dataverse, version 1.1, three deposits:
  - doi:10.7910/DVN/0HHJFF: Pk401, polystyrene cuboids, NI USB-6361
  - doi:10.7910/DVN/NUU0WZ: Pk266, tendon ducts, NI USB-6316
  - doi:10.7910/DVN/9EID5D: Pk050, same geometry as Pk266 without tendons, NI USB-6316
- Pinned files (sources.tsv):
  - shear Rot00 cubes 11212955, 6960105 and 6960556, 520,992,128 B each, with MD5s `73ec9ae8…`, `dc2655a1…` and `a11a34ef…`
  - X/Y/Z coordinate vectors, byte-identical across the deposits
- License: CC0 1.0 (`http://creativecommons.org/publicdomain/zero/1.0`) in the dataset JSON of all three DOIs, with no termsOfUse or termsOfAccess. 0 of 343 files are restricted in each deposit.
- `download.sh` enforces RELEASED v1.1, CC0, the description tokens, and the id, name, directory, size, MD5 and restricted=false of every pinned file.

## Shape and conversion

- **Source format:** NPY v1, `'<f8'`, C order, shape (201, 81, 4000), 128-byte header. `data[ix, iy, :]` is the A-scan at X = 10·ix mm, Y = 10·iy mm.
- **Padding:** the measured grid is ix 7..193 × iy 5..75 (187 × 71 = 13,277 points). The other 3,004 vectors per cube are documented zero padding; every one is checked to be zero bytes and then dropped.
- **Integer recovery:** the deposit states the stored data are 16-bit signed integers. Each value goes through `int()`, then an exact `array('d')` round trip. Nothing is rounded or clipped; NaN, non-integer and out-of-range values are fatal. All 159,324,000 values were exact integers.
- **Sample unit:** one sample per measured Y line, i.e. the 187 A-scans of that line in ascending X, little-endian int16, 748,000 values (1,496,000 B). This is the depositor's own unit: the CSV copies are one file per Y line.
- **Series:** one per specimen.
- **Excluded:** longitudinal-wave M2503 cubes (±1000 mV on Pk401), the Rot90 cubes and the polyamide Pk218 deposit.

## Accepted output

| series | DAQ | samples | values | bytes | min | max | distinct | H0 | H(Δ) | p50/p99 abs Δ |
|---|---|---|---|---|---|---|---|---|---|---|
| pk401_shear_rot00_ascan_codes_i16 | NI USB-6361 | 71 | 53,108,000 | 106,216,000 | -11,813 | 11,959 | 16,049 | 10.51 | 7.14 | 15 / 263 |
| pk266_shear_rot00_ascan_codes_i16 | NI USB-6316 | 71 | 53,108,000 | 106,216,000 | -22,719 | 22,806 | 38,618 | 12.08 | 8.73 | 42 / 898 |
| pk050_shear_rot00_ascan_codes_i16 | NI USB-6316 | 71 | 53,108,000 | 106,216,000 | -22,628 | 22,751 | 37,900 | 12.02 | 8.61 | 39 / 801 |

- **Totals:** 213 samples, 159,324,000 values, 318,648,000 bytes. Every sample has 748,000 values.
- **Clipping and duplicates:** no hits on +32767 or -32768. All 213 SHA-256 values are unique.
- **Download:** about 1.563 GB (three whole cubes, plus 100,536 B of coordinate vectors and about 0.8 MB of JSON).
- **Breadth (zlsim, driver-measured):** verdict OK.
  - Pk266: nearest `physionet_circor_pcg_i16`, distance 0.0597, loss 0.23. Novel.
  - Pk050: nearest `zenodo_open_ephys_continuous_i16`, distance 0.0623, loss 0.29. Novel.
  - Pk401: individually redundant with `tuhh_openmpidata_3d_phantom_rx_signal_i16` (distance 0.0469, loss 0.021).

## Judge checks

- **Gate:** `gate.py` PASS with no warnings (213 samples, median 748,000 values, width 16).
- **Verify:** I re-ran `verify.sh`: OK in 24 s. It does not import the build code; it re-reads every measured A-scan by seek+struct and compares each code with its source double, and it re-checks the padding, the dead rule, the SHA-256 values and the manifest totals. `build.sh` uses local files only.
- **Bytes** (my own scripts under /tmp/autocollect, samples y=50/400/750 of each series):
  - gcd 1, flat parity and low-4-bit histograms, sample means near 0.
  - A-scan structure: about 25 pre-trigger samples, a coupling pulse rising at sample 26–29 and peaking near sample 65–75, then a decaying coda (RMS falls about 10× from the first 200 samples to the last 1,000).
  - Adjacent A-scans correlate at 0.9–0.99 (coherent B-scan) but only 0.05–0.3 % of their values are exactly equal. Pk266 and Pk050 at the same (x,y) are distinct (coda correlation -0.07..0.64).
  - 18 random (ix,iy) A-scans matched the source NPY exactly, and the sampled padding vectors are zero bytes.
- **Homogeneity:**
  - The pre-trigger noise floor is 16.3 / 19.3 / 17.2 codes RMS (median) and the trigger onset is at sample 29 / 26 / 26 across the USB-6361 and USB-6316 deposits. So the code lattice and scale are shared, and Pk401's roughly 3× lower peaks are physical.
  - The setup is the same throughout: one instrument line, orientation, rate, record length and declared range.
  - Specimens are kept as separate series anyway.
- **Rights:** I queried the Dataverse API for all three DOIs today: v1.1 RELEASED, CC0 1.0, no terms. No credentials in any script; no personal data.
- **Novelty:**
  - `novelty.py --url` (cube URLs and DOIs) and `--terms` found only the generic Dataverse access path and the impact-echo i8 sibling, which comes from different deposits.
  - `--type ultrasonic_ndt_ascan` and `--instrument`: 0 matches. Same archive: 3 unrelated families.
  - In `--vocabulary`, the nearest entry is `ultrasound_rf_channel_data` (medical, f32 and i16 IQ). The card's `new_modality` claim was relabelled.
- **Partial redundancy:** Pk401's redundancy is allowed. It is the same coherent material as the two novel series, and keeping one redundant series alongside novel ones has precedent (`grail_lgrs_kbr1c_ka_band_ranging_f64`, `mpc_modis_mod21a2_tes_emissivity_u8` band 29, the ESO VLTI T3PHI series).
- **Volume:** the entire Rot00 shear field of three specimens (71 lines each), above the ~100 MB downstream target and under the 1 GB cap. Rot90 is excluded by choice, not necessity.
- **Cosmetic, not blocking:**
  - The README says typical amplitudes differ "about 4×" while the builder summary says about 2×. Measured: 2× in range and about 3× in median peak.
  - The DAQ model "USB-6316" is quoted verbatim from the deposit.
