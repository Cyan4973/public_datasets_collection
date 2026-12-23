# Mars 2020 MEDA PS RSP2M Barocap raw counts uint32 development

## Outcome

Accepted `nasa_pds_m2020_meda_ps_rsp2m_barocap_raw_counts_u32`. The recipe collects the raw readout counts of the Vaisala RSP2M-type Barocap pressure transducer in the MEDA pressure sensor on the Perseverance rover. It is the first MEDA / Mars 2020 environmental-sensor family in the corpus.

This family is different from the accepted `nasa_pds_insight_apss_pressure_10hz_f32`:

| | InSight APSS | This recipe |
|---|---|---|
| Mission | InSight | Mars 2020 |
| Values | calibrated pascals | raw capacitance-oscillator counter |
| Type | float32 | uint32 |
| Rate | 10 Hz | about 1 Hz |

Strict v2 measures this family as STRONG (nearest family `gdelt_events_nummentions_daily` at fdist 0.479), so the bytes do not resemble the InSight family either. Novelty is labelled `new_source`, not `new_modality`.

## Source and rights

- **Source:** NASA PDS Atmospheres Node, bundle `urn:nasa:pds:mars2020_meda`, collection `data_raw_env`. Files are `WE__<sol>___________ESD_PS__________________J<nn>.CSV` with PDS4 labels.
- **Pinned:** 310 files, 1,509,996,126 bytes, each pinned by label byte size, label MD5, record count and version in `files.tsv`. 295 files are version 1.0, 13 are 2.0 and 2 are 3.0.
- **License:** CC0-1.0. The NASA science data license page puts data from NASA-led missions under CC0 unless a file carries a restrictive notice. Mars 2020 is NASA/JPL-led.
- **Restrictive notices:** none. MEDA is a Spanish-contributed instrument (CAB, INTA-CSIC). A grep of all 1,861 ESD_PS labels, `bundle.xml` and `readme.txt` found no license, copyright or restriction text.
- **Precedent:** the accepted contributed-instrument recipes from the same mission (SuperCam, RIMFAX) and SOFIA FIFI-LS.

## Shape and conversion

### Natural record and kept field

- One natural record is one sol's ESD_PS raw EDR table.
- The kept field is `PS_P_CHANNEL_CH6`, an ASCII_Integer that the label describes unconditionally as "RSP2M type Barocap".
- Each value is stored as the exact integer in little-endian uint32, in stored SCLK row order. Nothing is scaled, reordered, interpolated or gap-filled.

### Excluded fields

- CH1 and CH8: their meaning changes with the transducer selection.
- CH2, CH3, CH7: reference capacitors.
- CH4, CH5: Thermocap.
- Timestamps, configuration flags and all other MEDA sensors.

### Selection and policy

- **Selection** is value-blind and done by `discover.sh` and `select_files.py`. A sol is eligible if its label has the standard 13-field schema, a 174-byte header, the CH6 description above, and at least 1,000 records (1,858 sols). Every 6th eligible sol is taken.
- **Skipped sols:** a sol with any row in another set configuration is skipped whole. The only other configuration seen is `ff/b0`, in sols 1, 169, 519, 633, 948, 1568, 1785 and 1885.
- **Unflagged rows:** rows with both PCONF flags empty are dropped and counted, never assumed to be ff/a3. That is 1,400 rows in kept files (1,401 overall, in 35 files).
- **Empty rows:** rows with every channel empty are dropped (1,155 in kept files).
- **Gaps:** session gaps are left as they are.

## Accepted output

| | |
|---|---|
| Source files pinned / kept | 310 / 302 |
| Sols covered | 19-1976, all 17 sol-range folders |
| Primary series | `meda_ps_ch6_rsp2m_barocap_counts_u32` (uint32 LE) |
| Primary values | 13,887,373 |
| Primary bytes | 55,549,492 |
| Sample size min / median / max | 7,704 / 48,096 / 88,775 values |
| Stored value range | 301,289-304,409 counts |
| Per-sample distinct values min / median / max | 107 / 483 / 1,094 |
| Non-monotonic SCLK steps | 0 |
| Download | 1,509,996,126 bytes (about 27:1 against kept) |

**Strict v2 metrics**

| Metric | Value |
|---|---|
| Verdict | STRONG |
| best_bf | 14.46 |
| Top operation | `zl.range_pack` |
| gap_pct | -3.57 |
| Nearest family | gdelt nummentions, fdist 0.479 |
| mode_share | 0.057 |

No redundant series, sibling clones, fill warnings or interleave warnings were reported.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I ran `verify.sh` myself. It passed: an independent csv-module re-parse of all 310 MD5-pinned CSVs rebuilt every sample byte for byte with `array('I')`, and the index fields, ingest stats and manifest totals matched. `build.sh` reads only local pinned files.
- **Bytes:** I decoded 8 samples across the mission with `struct`.
  - Per-sol range is 106-1,103 counts. About 98% of deltas have |d| ≤ 2.
  - Byte 3 is always 0 and byte 2 always 0x04. The values exceed the u16 range and the source field is an integer of up to 10 digits, so uint32 is the native container, not a widened one.
- **All 302 kept files, parsed directly:**
  - 99.96% of SCLK steps are 1 s.
  - All 1,224 jumps above 60 counts cross session gaps; none fall inside a session.
  - The only PCONF value in kept rows is ff/a3, apart from the dropped unflagged rows.
- **Unflagged rows:** I spot-checked sol 1108. Its 496 unflagged rows form whole sessions whose CH6 values continue smoothly from their neighbours, so dropping them is conservative, not distorting.
- **Label and rights:** I parsed the PDS4 label field descriptions, re-fetched the NASA license page, and grepped all labels and the bundle docs for restrictive notices (none found).
- **Novelty:** `novelty.py --terms`, `--type/--instrument/--archive` and `--vocabulary` found no prior MEDA or Mars 2020 environmental family. `novelty.py --url` crashed on an unrelated bracketed URL in another recipe (a tool bug), so I grepped the manifests for the host instead.
- **Erratum, not a blocker:** README line 49 and the manifest `deterministic_notes` say the PCONF-unflagged rows occur in "38 files". The realized ingest stats show 35 files (1,401 rows). All realized totals (samples, values, bytes, skips) are correct.
