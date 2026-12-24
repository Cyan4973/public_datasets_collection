# PROBA2/LYRA Level-2 Herzberg and Zirconium irradiance float64 development

## Outcome

Accepted `proba2_lyra_lev2_herzberg_zirconium_irradiance_f64` from the ROB
PROBA2 Science Center LYRA archive (`proba2.sidc.be/lyra/data/bsd`).

This is the first PROBA2/LYRA material in the corpus. The only other
solar-irradiance radiometer family is `sdo_eve_esp_l1_ch30_heii_irradiance_f32`:
a different mission, a different band (He II 30.4 nm) and a different width.
The only other SIDC recipe, `silso_sunspot_activity_indices_f32`, is an
unrelated sunspot-index product. Novelty kind: new source.

## Source and rights

- Source: 28 Level-2 standard daily FITS files
  `lyra_YYYYMMDD-000000_lev2_std.fits`. The rule takes the 15th of every 7th
  month from 2011-01 to 2026-10, so every calendar month is visited. One
  fallback was needed: 2025-01-15 has an outage (1,321,741 rows), so
  2025-01-16 is used.
- Download: 2,161,756,800 bytes. Byte sizes, NAXIS2, ALGOR_V, FITS DATE and
  SHA-256 of every file are pinned in `files.tsv`. Download, build and verify
  all enforce them.
- Calibration: every file carries ALGOR_V `'EDG=2.1  BSDG=1.0'`. Files up to
  2020-07 come from the July 2020 reprocessing; later files are the
  operational output of the same software version.
- License: PROBA2 SWAP/LYRA open data policy
  (<https://proba2.sidc.be/data/termsOfUse>). It reads: "The SWAP and LYRA
  instruments follow an open data policy which means that you can freely use
  the SWAP and LYRA data."
  - The policy also requests citation of the instrument papers (Hochedez et
    al. 2006; Dominique et al. 2013), the calibration software version, and a
    fixed acknowledgement sentence.
  - The manifest and README carry all three.
  - SPDX: `LicenseRef-PROBA2-Open-Data-Policy`.

## Shape and conversion

Each natural record is one UTC-day file. A file has an empty primary HDU and
one BINTABLE, `IRRAD LEVEL 2`, with 45-byte rows: `TIME 1D`,
`CHANNEL1..4 1D` in W/m**2, and `WARNING 5A`. A sample is the complete column
of one channel for one day, in time order.

- Two single-quantity series, never interleaved or concatenated:
  - `lyra_ch2_herzberg_irradiance_f64`: CHANNEL2, byte offset 16.
  - `lyra_ch4_zirconium_irradiance_f64`: CHANNEL4, byte offset 32.
- Not emitted: TIME, CHANNEL1, CHANNEL3 and WARNING.
- Header parsing: headers are located by scanning for END cards.
- Layout checks: the decoder requires the exact TTYPE/TFORM/TUNIT layout, no
  scaling keywords, the exact padded file length, 1.5M to 1.728M rows, and at
  least 90% of TIME steps at 50 ms.
- Cell conversion: each big-endian 8-byte cell is byte-reversed to
  little-endian with no float re-rounding.
- Missing values: all rows keep their native bits. NaN/Inf would be counted.
  A (day, channel) sample is dropped if more than 20% of its values are
  non-finite, it has fewer than 1,000 distinct values, or one value fills at
  least 80% of rows. Build and verify apply the same rule. None were dropped
  and none were non-finite.

## Accepted output

- Series: 2. Samples: 28 per series, 56 total.
- Values per series: 48,034,428. Total primary values: 96,068,856.
- Bytes per series: 384,275,424. Total primary bytes: 768,550,848.
- Sample size: 1,527,934 to 1,727,151 values; median 1,721,690.5.
- TIME steps of exactly 50 ms: 99.80-100% per day.
- CH2 range: 0.6877-0.7316 W/m**2. CH4 range: 1.50e-4 to 9.01e-3 W/m**2,
  including a flare on 2013-05-15.
- Non-finite values: 0. Largest single-value share: 2.8e-5.
- Strict v2: STRONG.
  - CH2: best_bf 3.18, top op `zl.delta_int`, production gap -14.9%. Nearest
    family `llnl_last_lassen_job_node_infiniband_traffic_u64:ib_rx_u64` at
    fdist 0.165.
  - CH4: best_bf 1.73, production gap -11.35%. Nearest family
    `tr_ood:mdpl2_dm_particle_x_f64` at fdist 0.147, but d_bf 0.60 and
    c_top3 0.77, so not a clone.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

### Material character (recorded for downstream users)

- **ADC-count lattice:** every consecutive difference in both channels is an
  exact integer multiple of a per-day quantum. The quantum is about
  1.99-2.10e-5 W/m**2 for CH2 and 4.19-4.43e-7 W/m**2 for CH4. Level-2 values
  are therefore ADC counts times a smoothly drifting calibration gain and
  offset: dark subtraction, degradation trend and 1 AU scaling.
- **Native, not hollow:** the drift fills the whole 52-bit mantissa. No value
  is float32-exact, and nearly every 64-bit pattern is distinct. The float64
  width is native and cannot be narrowed without loss; it is not a widened
  code.
- **Low information in CH2:** CH2 spans about 60-1,700 count levels per day.
  ROB's Level-2 page warns that unit-2 Lyman-alpha and Herzberg data "present
  a very low signal-to-noise ratio ... must be used with caution after
  mid-2010". CH2 is therefore quantization-dominated, near-constant
  calibrated irradiance. It is genuine but low-information material, and the
  production model under-serves it (gap -14.9%).
- **The 2020-05-15 WARNING anomaly:** on that day the auxiliary WARNING
  column is 99.9% code `10000`, not about 99.5% `30000`, and its `40000`
  markers come every ~1002 rows instead of every 200. ROB documents this
  column as "an index describing the quality of the calibration and time
  interpolation on the data". That day's values, count quantum and range
  match its neighbours, so it stays in.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` gave PASS with no
  warnings.
- **Verify:** `bash staging/<id>/verify.sh` exited 0. Selftest OK; VERIFY OK
  for all 56 samples; total_bytes=768550848. The script runs in about 66 s.
- **Build is local:** `build.sh` and `lyra.py build` read only
  `.data/downloads/<id>/daily/`. There are no credentials in any script, and
  `__pycache__` is gitignored.
- **Byte check against the source:** I compared samples to the raw FITS
  cells with my own struct code, using random cells from 2013-05-15 and
  2025-01-16 in both channels. Result: 0 mismatches out of 6,018.
- **Index review:** I read all 56 index rows: counts, distinct values, min/max,
  mode share, TIME lattice, WARNING code counts. History cards are empty.
- **Bit-level inspection:** on 2011-01-15, 2020-05-15 and 2024-06-15,
  exponents match the claimed ranges and 0% of values are float32-exact.
  Mantissa trailing-zero counts are geometric.
- **Lattice analysis:** on 2011-01-15, 2015-02-15, 2020-05-15 and 2026-10-15,
  100% of steps are integer multiples of the per-day quantum. Level counts
  are as quoted above.
- **License:** I fetched the terms page with curl and confirmed the quote. I
  also read ROB's Level-2 documentation page, which gives the WARNING
  definition and the unit-2 SNR caveat.
- **Novelty:**
  - `novelty.py --terms lyra proba2 herzberg zirconium`: no matches outside
    this candidate.
  - `--type solar_euv_irradiance`: only the SDO/EVE ESP f32 family.
  - `--url` crashed on an unrelated malformed corpus URL, so I grepped the
    `datasets/` manifests, `attempts/dataset_status.tsv` and
    `pipeline/candidates.tsv` for sidc.be instead.
