# Utah FORGE 16B(78)-32 at-bit drilling mechanics (Sanvean + NOV BlackBox HF) float64 development

## Outcome

Accepted `gdr_forge_16b_sanvean_blackbox_downhole_drilling_mechanics_f64` after one repair cycle.

This family is downhole drilling-dynamics telemetry from the Utah FORGE EGS production well 16B(78)-32, drilled through hot crystalline granite in May 2023:
- weight on bit and torque on bit (raw strain bridges)
- bit-box gyro RPM
- bore and annulus pressure
- tool temperature
- lateral and axial acceleration, 1 s mean and standard deviation

The data was recorded by the NOV BlackBox HF tool at the bit box / motor top sub. Sanvean Technologies merged it with its bit sensors and the rig EDR.

The local corpus has no drilling or downhole family. The nearest vocabulary entries are machine_condition_telemetry (UCI hydraulic, MetroPT) and inertial_vibration (raw waveforms). Novelty kind: new source with new quantities.

The first judge pass found that each sample interleaved two generation processes:
- the tool's native 1 Hz records;
- Sanvean/EDR merge rows whose BBHF cells are linear interpolations of the neighbouring native records. These were 34% of values overall, from 9% to 65% per run.

The repair keeps only the native records, using a pinned per-run millisecond phase. Verify now proves that the dropped rows carry no information.

## Source and rights

- Source: DOE Geothermal Data Repository submission 1561, "Utah FORGE: Sanvean Technologies Drilling Data from Well 16B(78)-32", Clifton Barker (Sanvean Technologies), published 2023-10-26, DOI 10.15121/2205632.
- Resource: `Sanvean Data with Black Box OUTPUT DATA.zip`
  - 179,545,537 bytes
  - SHA-256 `99d2909157042a30678a1bd03ea4b70090cecb4fd4daa59762d7ab20b5fb592b`
  - central-directory SHA-256 `5a96e5fc…6716831`
  - 7 deflate CSV members, each with CRC32, sizes and offset pinned
- The password-protected `GC Filesets` sibling zip is never fetched, and preflight rejects encrypted members.
- License: CC BY 4.0.
  - The submission page's Dataset JSON-LD declares `"license": "https://creativecommons.org/licenses/by/4.0/"`, and download.sh re-checks that line on every run.
  - The page footer states that content is under CC Attribution 4.0 unless otherwise noted.
  - The Sanvean ReadMe/CSV disclaimer limits warranty and liability only; it is not a use restriction.
  - Attribution: Sanvean Technologies, NOV, Utah FORGE / U.S. DOE GDR.

## Shape and conversion

- Natural record: one bit-run (BHA deployment) CSV member. BHA 11 to 17 cover 4,980-8,085 ft with tools SN5105, SN5104 and SN2232. BHA 16 is published as PART2 only.
- One sample is one run × one BBHF channel, selected by the column base name before the unit (exactly one match).
- Native-phase rule: keep rows whose DateTime ends in `.320` (BHA 11) or `.000` (BHA 12-17). In every member those rows form a strict 1.000 s lattice, except two pinned gaps:
  - BHA 14: 585 s after 2023/05/17 08:22:50.000
  - BHA 15: 35 s after 2023/05/18 02:53:19.000
- All other rows are dropped: 271,064 per channel. Verify checks every one of them against the time interpolation of its bracketing native records, within 1e-4; the realized maximum error is 9.93e-6.
- Missing values: on native rows, an empty cell or -999.25 is dropped from that channel. This removes 0/0/139/46/0/218/3,572 rows for BHA 11-17. The blocks sit at run edges.
- Row accounting: kept + missing + interpolated + off-phase-empty = member data rows, asserted by both parsers.
- Values are decimal CSV text (mostly 4 decimals; mostly 5 in BHA 14) parsed with `float()` to the nearest IEEE-754 double and written as raw little-endian float64. Nothing is rescaled.
- Not emitted: surface EDR channels, Sanvean bit-sensor columns, BBHF min/max and `*_corr` columns, battery voltage, timestamps, depths.

## Accepted output

- Primary series: 10, all `native_numeric`, float64 little-endian
- Samples: 70 (7 per series; 0 excluded by the ≥1,000 values / ≥200 distinct / ratio ≥0.01 / top share ≤0.5 policy)
- Values: 5,263,740 (526,374 per channel: 26,105 / 120,471 / 91,150 / 30,815 / 107,826 / 65,320 / 84,687 for BHA 11-17)
- Bytes: 42,109,920 (4,210,992 per series)
- Minimum / median / maximum sample: 26,105 / 84,687 / 120,471 values
- Distinct ratio per sample: 0.043 (axial mean, BHA 12) to 0.917 (DWOB, BHA 11); largest top-value share 0.138
- Aggregate decoded SHA-256 (index order by series, run): `c646c8c2d22763e2afb482190fdb786f21a455150a35b40b213ed4aed63e4f37`
- zlsim: OK. No series is redundant; nearest distances are 0.056 (axial mean vs binance kline close) to 0.102.

## Judge checks

- **Gate:** `tools/autocollect/gate.py` PASS with no warnings.
- **Verify:** I ran `verify.sh` myself: exit 0 in 15 s. Per-member native-lattice checks were OK, both pinned gaps were observed, and max interpolation error was 5e-6 (9.93e-6 in BHA 14). All 70 samples, the index rows and the per_sample counts were byte-compared.
- **Independent re-derivation:** my own zipfile+csv parse of DWOB, Temp and Accel_Z_Mean for BHA 11, 14 and 17 is byte-identical to the stored samples.
- **Phase choice confirmed by print precision:**
  - BHA 11's kept `.320` rows print mostly 4 decimals, while the 26,129 dropped `.000` rows print mostly 5, as interpolations do.
  - BHA 17's native rows are 4 decimals and its `.396` rows are 5. This confirms the builder's correction of the earlier judge's precision note.
- **Bytes:** struct inspection of all 70 samples.
  - Ranges are physical: temperature 23-140 C; gyro -32 to 333 RPM. Per-run axial-accel means fall from about 1.1 g to 0.56-0.69 g as the well's inclination builds (gravity projection).
  - Sample-and-hold blocks of up to 42 and 83 rows are documented.
  - Missing native blocks are only at run edges, so no hidden interior joins.
- **Rights:** opened the downloaded GDR 1561 page (JSON-LD license plus footer) and the ReadMe; there is no restriction beyond the warranty disclaimer. No credentials appear in any script, and no personal data is emitted.
- **Novelty:** `novelty.py` URL, term, vocabulary and type/instrument/archive checks show no prior drilling family locally or downstream.
- **Population:** a GDR search for "Sanvean" returns only submission 1561 as Sanvean drilling data, so 7 runs per series is the complete population.
- **Known weaknesses:**
  - only 7 records per series (source-limited)
  - decimal-text origin
  - the 10 series are parallel channels sharing time structure
  - minor wording nit: missing_value_policy calls the edge blocks "leading/inside" when they are leading or trailing; the counts are correct
