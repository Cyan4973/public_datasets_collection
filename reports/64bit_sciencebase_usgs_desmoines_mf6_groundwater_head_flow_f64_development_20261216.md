# USGS Des Moines River alluvial aquifer MODFLOW 6 heads and flows float64 development

## Outcome

Accepted `sciencebase_usgs_desmoines_mf6_groundwater_head_flow_f64`. It is the first groundwater-model family in the corpus. It holds the native double-precision MODFLOW 6 outputs of the calibrated 1980–2022 transient groundwater-flow model of the Des Moines River alluvial aquifer near Des Moines, Iowa (Davis & Bristow 2024, doi:10.5066/P13ZDDVY; companion report USGS SIR 2024-5059).

There are two single-component series with different units:

- `groundwater_head_f64`: simulated hydraulic head (m NAVD 88) of every active cell, one sample per saved model time.
- `flow_ja_face_f64`: the native FLOW-JA-FACE intercell flow array (m3/d, signed, exactly antisymmetric) in the model's compressed-sparse-row connection order.

No groundwater, aquifer or subsurface-flow measurement type existed locally, in the registry or downstream. This is a new physical quantity within the existing simulated-field modality.

## Source and rights

- Source: USGS ScienceBase item `6601d849d34e64ff1548e2ad`, published 2024-07-12.
- `output.zip`: 798,572,839 B, MD5 `488217cfb61e7724b59d23d52e187b34`. It holds `output.tr_mf6_sim/output__dmww_tr6.hds` (4,027,193,640 B uncompressed) and `output__dmww_tr6.cbb` (37,572,648 B).
- `model.zip`: 23,583,184 B, MD5 `aff82fe6009c83f29f53cd2a44be45bd`. Only `tr_mf6_sim/dmww_tr6.dis.grb` is read, for NLAY/NROW/NCOL, IA/JA and IDOMAIN.
- License: the item `rights` field reads "This work is marked with Creative Commons Zero v1.0 Universal". The FGDC metadata has `<accconst>None. ...` and `<useconst>None. ...`. `download.sh` re-checks the title, the CC0 statement and the published size and MD5 of every object.
- ScienceBase ignores HTTP Range, so both archives are fetched whole. Downloads are anonymous.
- The release readme spells the members `output_dmww_tr6.*`; the archive uses `output__dmww_tr6.*`. The recipe pins the actual names.

## Shape and conversion

- Grid: 6 layers × 427 rows × 383 columns of 60 m cells (981,246 cells).
  - 207,847 cells have IDOMAIN = 1.
  - 163,581 cells have IDOMAIN = -1 (vertical pass-through).
  - 609,818 cells have IDOMAIN = 0.
  - NJA = 1,318,547.
- Heads: every saved time is 6 consecutive layer records (52-byte `<2i2d16s3i` header plus nrow×ncol float64).
  - All IDOMAIN<=0 cells must equal HNOFLO = 1e30 exactly at every time; any mismatch is fatal. They are dropped, leaving the IDOMAIN>0 runs in full-grid order. This is MODFLOW 6's reduced-node order, the same order as its budget arrays.
  - The float64 bits are copied unchanged.
  - HDRY = -1e30 would be kept; none occur.
- Flows: the cbb records are parsed (imeth 1 and 6). FLOW-JA-FACE must be imeth 1 with length NJA. The array is emitted unmodified, including the CSR diagonal positions, all of which MODFLOW 6 stores as 0.0.
- Selection: an even-spacing rule within a 900 MB primary budget. All 513 saved head times fit. The output control saved the budget only at kper 1 kstp 1 (steady state), so the flow series has exactly one sample.

## Accepted output

| series | samples | values | bytes |
|---|---|---|---|
| `groundwater_head_f64` | 513 (kper 1..513, kstp 1; totim 1..15,585 d) | 106,625,511 (207,847 per sample) | 853,004,088 |
| `flow_ja_face_f64` | 1 (kper 1, steady state) | 1,318,547 | 10,548,376 |
| **total primary** | **514** | **107,944,058** | **863,552,464** |

- Median sample: 207,847 values.
- Heads range from 209.79 to 307.82 m; there are no sentinels and no non-finite values.
- Flows range from -654.90 to +654.90 m3/d; 33.8% are exactly zero (207,847 diagonals plus 237,186 no-flow horizontal faces).
- Strict v2: **STRONG**.
  - Heads: nearest family is `climsim_e3sm_mmf_state_t_f64` at fdist 0.124, with d_bf 13.3% and c_top3 13.3%, so not a clone. best_bf 1.479, gap -0.51%.
  - Flows: nearest is `desi_dr1_redrock_template_coeff_f64` at fdist 0.346. best_bf 1.828, gap -14.6%.
  - No redundant series, no sibling clones, no fill warnings.

## Judge checks

1. **Gate:** `python3 tools/autocollect/gate.py staging/<id>` passes with no warnings: 514 samples, 863,552,464 bytes, median 207,847 values, width 64.
2. **Verify:** `bash staging/<id>/verify.sh` finished ok in 73 s.
   - It re-streams both members through Info-ZIP `unzip -p` with a separate parser and byte-compares all 514 samples.
   - It re-checks sha256, min/max, the selection rule, the time inventory, HNOFLO and HDRY, exact antisymmetry, the 80% fill limit and the manifest counts.
   - 0 of 1,099,359 sampled heads are float32-exact.
3. **Build is local only:** `build.sh` reads only `.data/downloads`, with no network or credentials. The download log shows MD5-validated cache hits and item validation ok.
4. **Head bytes** (stdlib `array`/`struct` on samples 0, 1, 2, 12, 100, 256, 400, 511, 512):
   - Every sample uses all 256 low-byte values, has 165k–208k distinct values, and none of its sampled values is float32-exact.
   - No value repeats between consecutive months; the median monthly change is 0.08–0.14 m. kper 2 to kper 513 has a median change of 1.05 m and a maximum of 48 m. These are real dynamic states, not near-duplicates.
   - Duplicate values inside a sample always lie in one vertical column (same row and column, different layers). About 29% of cells have head below the cell bottom. Both are MF6 Newton dry-cell behaviour, not sentinels or artifacts.
5. **Flow bytes:**
   - Rows have 2–7 entries (mostly 6 or 7), each starting with a zero diagonal. This explains the advisory lag-6 interleave warning: it is the native CSR layout of a single quantity, not a multi-component interleave, so it is a false positive and no repair is needed.
   - On all 873,514 nonzero connections, the sign of the flow matches the steady-state head gradient (581,894 horizontal and 291,620 vertical, all agreeing). The flow and head series come from the same run.
6. **Rights:** item.json `rights` and the FGDC accconst and useconst read as above. CC0 applies to the whole item, including output.zip.
7. **Novelty:**
   - `novelty.py --terms modflow groundwater 'hydraulic head' aquifer sciencebase 'des moines' flow-ja-face` finds only unrelated ScienceBase recipes (BBS bird counts u8, NSHM hazard curves f64) and nothing downstream.
   - `--type/--instrument/--archive` returns 0/0/0.
   - The vocabulary has no groundwater type.
   - The `--url` path crashes on a malformed URL somewhere in the corpus, so I grepped datasets/, the registry and the ledger for sciencebase, modflow and the DOI instead. There is no overlap.
8. **Single-sample flow series:** accepted as a secondary series. The source saved only one budget time, the sample is 10.5 MB (large enough to shard), and accepted recipes such as `zenodo_gia_stress_fields_f64` and `nasa_pds_gravity_harmonics_f64` set the precedent. It accounts for 1.2% of the bytes.
