# PQMEA household mains RMS voltage uint16 development

## Outcome

Accepted `dataverse_jacome_pqmea_household_mains_rms_voltage_decivolt_u16`. It collects RMS mains voltage measured at household outlets by the plug-in voltage/frequency loggers of the "Power Quality and Modern Energy for All" study (Veronica Jacome, UC Berkeley). The values are stored as exact 0.1 V integer codes in uint16, one sensor deployment per sample.

Household mains voltage is not a new quantity:
- locally, `household_power_uci` carries the UCI `power_voltage` column at f64 (1-minute averages, France);
- downstream, there is a 16-bit `power_voltage` family.

This recipe is new content in that modality: a weak 50 Hz distribution grid, sampled every 1 to 6.5 s, with deep sags and outages. Strict v2 measures it as not a clone of any wired family (verdict OK).

## Source and rights

- Source: Harvard Dataverse doi:10.7910/DVN/MPT2OJ, "Voltage Data for Households", version 2.0 RELEASED 2019-05-31.
- File: id 3436718, `householdvoltage.csv`, text/csv, 265,990,142 bytes.
  - Dataverse MD5 `62325ed21f015342eca79138ca80de38`
  - SHA-256 `2c25c616e709310d0080c2567fc1338dd48be3c7d1ba1838adee495902a481c1`
- License: CC0 1.0. In the native API, `latestVersion.license` is `{name: "CC0 1.0", rightsIdentifier: "CC0-1.0"}`, termsOfUse and termsOfAccess are null, and the file has `restricted=false`. `download.sh` and `build.sh` re-check version, license and file pins on every run.
- Privacy: households appear only as opaque sensor ids. Device MACs are used internally to separate deployments and are never written. The dataset page names no location.

## Shape and conversion

The file is a headerless six-column CSV: id, datetime, frequency, voltage, timestamp, MAC. It has 3,489,711 lines. The full-file scan by the build handles each finding as follows:

- **Malformed rows.** 1,901 transmission-corrupted 26_A lines are dropped, together with all 19,271 well-formed 26_A rows inside a pinned quarantine window (2016-12-10 22:47 to 2016-12-12 01:14 UTC), because corruption there also produces plausible-looking wrong values such as 994.0 V. Any malformed row outside the window is fatal.
- **Datetime check.** The datetime column must equal the timestamp in US Pacific time (PST/PDT).
- **Odd ids.** `65A0_FC39` (116,738 rows) and `0CA8_F839` (38,196 rows) are excluded rather than re-attributed.
- **Placeholder.** 6,006 rows of 70.35 V / 0.000 Hz are dropped. The two values occur only together, so this is a firmware no-reading placeholder.
- **Duplicates.** 222,073 exact duplicate (timestamp, voltage) rows from verbatim repeated blocks are dropped.
- **Outages.** Genuine 0 V readings (reported with 50 Hz) are kept: 27 in total.
- **Conversion.** mV is parsed exactly from the text, then dv = (mV+50)//100, with no float math. This is exact for every reading of 0 V or of 100 V and above. 552 sub-100 V readings with hundredths are rounded to 0.1 V and counted.
- **Samples.** One sample is one (id, MAC) deployment, stable-sorted by its epoch-ms timestamp. Deployments with fewer than 10,000 values (installation and test fragments) are dropped: 22 of 37.

Only the voltage column is emitted. Frequency is omitted because grid frequency is already covered at 16 bits (`neso_gb_system_frequency_1s_mhz_u16`).

## Accepted output

| Item | Value |
|---|---|
| Primary series | `pqmea_household_mains_rms_voltage_decivolt_u16` (uint16 LE, decivolts) |
| Samples | 15 deployments from 14 household ids (24_A has two devices) |
| Values | 3,066,826 |
| Bytes | 6,133,652 |
| Values per sample | min 91,841, median 192,064, max 325,962 |
| Value range | 0 to 2,589 dV; per-sample medians 163.6 to 223.6 V |
| Time covered | 2016-12-09 to 2017-02-23; spans of 14 to 76 days per sample, with 3.8 to 17.9 days of active logging after removing gaps over 1 h |
| Strict v2 | OK. best_bf 3.40 (top op `zl.delta_int`), gap_pct -0.14. Nearest family `tr_train:srtm_skadi_elevation`: fdist 0.218, d_bf 0.214, c_top3 0.257. No redundant series, sibling clones, fill warnings or interleave warnings. |

This is the whole published dataset.

## Judge checks

- **Gate.** `gate.py` PASS with no warnings.
- **Verify.** I ran `verify.sh` myself: verify ok in 51 s. It is an independent re-derivation of every byte, the index, the deployment table, the manifest counts, and the absence of MACs in outputs.
- **Third derivation.** My own scratch parse of the CSV for 34_B_d1 (drop the placeholder, sort by timestamp, dedup on (timestamp, voltage), Decimal ×10) matched all 149,867 stored values.
- **Bytes.**
  - Every non-zero value is above 255, so the uint16 width is honest.
  - Each sample has 431 to 1,321 distinct values; its most common value is at most 1.1% of the sample.
  - Delta-0 share is 27 to 34%; zlib compresses 1.95 to 2.57x and xz 2.67 to 3.48x.
  - No non-trivial 64-value window repeats within or between samples, so duplicate removal is complete and no sample copies another.
- **Device moves.** MACs that appear under two ids never overlap in time (0 h of coverage overlap).
- **Rights.** Live Dataverse API fetch confirmed CC0 1.0, an unrestricted file, and the pinned size and MD5. No credentials appear in any script.
- **Novelty.**
  - `novelty.py --terms` found no match outside this candidate.
  - `novelty.py --url` crashes on a known Invalid-IPv6 tool bug, so I grepped `datasets/`, `staging/`, `attempts/` and `pipeline/candidates.tsv` for MPT2OJ, 3436718 and householdvoltage: no other recipe uses this source.
  - `--type/--instrument/--archive` returned 0/0/0.
  - The vocabulary shows household voltage only inside the UCI household-power family.

### Recorded caveats (kept as published, not recipe artifacts)

1. **Logger hold runs.**
   - 13.58% of kept values lie in runs of 20 or more rows where voltage (0.1 V) and frequency (0.01 Hz) are both unchanged. The share is 16.8% for runs of 10 or more, 5.19% for 50 or more, and 1.01% for 100 or more.
   - Run lengths fall off geometrically up to about 15 rows, then spike at exactly 104 (197 runs) and 105 (67 runs), and never exceed 107.
   - Readings inside these runs are spaced 4.4 s apart (median), versus 2.2 s for isolated readings.
   - This fits a last-value hold in the logger. It is source telemetry behaviour and cannot be cut out without an arbitrary threshold. Strict v2 parity (gap -0.14%) was measured on these bytes.
2. **Non-physical readings.** 237 rows (0.008%) read 31 to 42 V at a frequency below 45 Hz, mostly 223 rows of 23_B below 3 Hz. These are device states rather than grid sags, and they are kept. The other sub-100 V readings carry about 50 Hz and are plausible deep sags.
3. **Date range in the name.** The manifest name says "Dec 2016 - Mar 2017". The kept samples end 2017-02-23; the March 2017 data exists only in excluded short fragments.
4. **Household labels.** Device `…BE:01` appears under both 24_A and 22_B at a similar level (about 204 to 206 V), while 24_A's other device reads about 224 V. Household labels are therefore source-limited. Samples are device deployments, so the material itself is unaffected.
5. **Duplicate count in the README.** The README file-format section says 222,080 duplicate rows in one place; the build and verify count is 222,073.
