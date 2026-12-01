# BAM low-frequency ultrasonic pulse-echo shear-wave A-scans, concrete step specimens (int16)

Native signed 16-bit DAQ codes of low-frequency ultrasonic **pulse-echo
A-scans** on three BAM concrete step specimens. The recordings were made with
an ACS M2502 dual-aperture shear-wave DPC transducer array (horizontally
polarised shear waves, probe orientation Rot00) and an in-house BAM pulser. A
National Instruments 16-bit DAQ sampled at 2 MS/s (4000 samples = 2 ms per
point), with a declared range of +/-2000 mV for shear-wave data. An automated
scanner covers a 187 x 71 grid at 10 mm spacing.

| series | specimen | DOI | DAQ (as stated) | content |
|---|---|---|---|---|
| `pk401_shear_rot00_ascan_codes_i16` | Pk401 | 10.7910/DVN/0HHJFF | NI USB-6361 | 4 steps (574/453/333/210 mm), 60 mm polystyrene cuboid per step |
| `pk266_shear_rot00_ascan_codes_i16` | Pk266 | 10.7910/DVN/NUU0WZ | NI USB-6316 | 4 steps (570/448/330/210 mm), tendon duct per step |
| `pk050_shear_rot00_ascan_codes_i16` | Pk050 | 10.7910/DVN/9EID5D | NI USB-6316 | same geometry and concrete as Pk266, no tendons |

License: CC0 1.0 on all three datasets (Dataverse v1.1 JSON `license.name =
"CC0 1.0"`, no terms of use or access, all pinned files unrestricted;
`download.sh` checks this).

## Source and decode

- Each deposit has a NumPy cube `*_Shear(_Wave)_Rot00.npy`: NPY v1, `'<f8'`,
  C order, shape `(201, 81, 4000)`, 128-byte header, 520,992,128 bytes.
  `data[ix, iy, :]` is the A-scan at X = 10·ix mm, Y = 10·iy mm. The deposits
  describe a 187 x 71 measured grid starting at X = 70 mm, Y = 50 mm, padded
  with zero vectors to the full 2000 x 800 mm surface. So the measured points
  are `ix` 7..193 and `iy` 5..75. Probe range reads confirmed the boundaries
  (x = 6 and 194, y = 4 and 76 are all zero; x = 7 and 193, y = 5 and 75 are
  not) on all three files.
- The deposits state "the stored data are 16-bit (signed) integers". Probes
  found every value integer-valued, using all low-bit patterns (gcd 1). The
  full build confirmed this for all 159,324,000 values. Realized ranges are
  -11,813..11,959 (Pk401), -22,719..22,806 (Pk266) and -22,628..22,751
  (Pk050), with zero hits on ±32767/-32768, so the coupling/transmit pulse
  does not saturate.
- `build.sh` (`scripts/us_npy.py`):
  - checks the X/Y/Z coordinate vectors and that every padding vector is all
    zero bytes;
  - converts each measured A-scan with `int()`, then checks the exact round
    trip (no rounding, no clipping; NaN, non-integers and values outside
    int16 are fatal);
  - writes one sample per measured Y line: the 187 A-scans of that line in
    ascending X, each 4000 codes, A-scan-major, little-endian int16
    (748,000 values, 1,496,000 bytes).
  This is the depositor's own line unit: the CSV copies are one file per Y
  line (`*_X000-X200_Y0nn_Rot00.csv`).
- The dead-A-scan rule (same in build and verify): fewer than 64 distinct
  codes, or one code on more than half the samples, is fatal.
- `build.sh` also writes `filtered/<id>/build_report.json` with per-series
  range, rail hits, distinct codes, order-0 and delta entropy, and |delta|
  percentiles (breadth evidence against audio-like ADC families).
- `verify.sh` (`scripts/verify_samples.py`, independent code) re-reads every
  measured A-scan by seek + `struct.unpack`, compares each code with its
  source double, re-checks all padding and the dead rule, and checks the
  index fields and the manifest totals.

## Scope

3 series x 71 samples = 213 samples, 159,324,000 int16 values, 318,648,000
bytes. That is the whole Rot00 shear-wave measured field of every specimen.

Download: three full NPY cubes plus small coordinate files and JSON, about
1.563 GB. Whole files are fetched, not byte ranges, for two reasons. The
Dataverse MD5 then pins the exact bytes. And the padding check needs the
whole cube. Range-fetching only X slabs 7..193 would save just 7 %, and
per-range checksums cannot be pinned without a full pull. The float64 → int16
ratio (4:1) is inherent to the source format.

## Exclusions and homogeneity

- Longitudinal-wave M2503 cubes: different transducer and wave type; Pk401
  uses ±1000 mV for them.
- Rot90 cubes: the other polarisation.
- The polyamide specimen Pk218: a different material, natively `>i2`, and a
  different grid.
- All kept data use the same scanner, M2502 array, Rot00 orientation, 2 MS/s,
  4000 samples, declared ±2000 mV and concrete with 16 mm max aggregate.
- The deposits name different DAQ models (USB-6361 for Pk401, USB-6316 for
  Pk266/Pk050). Typical amplitudes differ about 4x (Pk401 is quieter), so
  each specimen is its own series. The code-to-mV factor is not published;
  the recipe does not rescale.

## Run

```
bash staging/dataverse_bam_ultrasonic_concrete_shear_ascan_i16/download.sh
bash staging/dataverse_bam_ultrasonic_concrete_shear_ascan_i16/build.sh
bash staging/dataverse_bam_ultrasonic_concrete_shear_ascan_i16/verify.sh
```

`DATA_DIR` (default `.data`) is honoured. Logs go to
`$DATA_DIR/logs/dataverse_bam_ultrasonic_concrete_shear_ascan_i16/`.

## Realized build statistics

| series | distinct codes | H0 (bits) | H(delta) | p50 / p90 / p99 abs delta | deltas in int8 | zstd -19 / xz -9 (one Y=400 mm sample) |
|---|---|---|---|---|---|---|
| pk401 (USB-6361) | 16,049 | 10.51 | 7.14 | 15 / 60 / 263 | 96.4 % | 0.655 / 0.557 |
| pk266 (USB-6316) | 38,618 | 12.08 | 8.73 | 42 / 193 / 898 | 83.7 % | 0.781 / 0.655 |
| pk050 (USB-6316) | 37,900 | 12.02 | 8.61 | 39 / 175 / 801 | 85.2 % | 0.763 / 0.639 |

There are 213 samples, 159,324,000 values and 318,648,000 bytes in total. Each
series drops 3,004 padding vectors (201·81 − 13,277); every one was verified
to be all zero.
