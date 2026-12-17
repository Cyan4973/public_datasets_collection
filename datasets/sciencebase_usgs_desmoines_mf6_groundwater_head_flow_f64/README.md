# USGS Des Moines River alluvial aquifer MODFLOW 6 heads and flows (float64)

Native double-precision outputs of the calibrated MODFLOW 6 groundwater-flow
model of the Des Moines River alluvial aquifer near Des Moines, Iowa
(Davis & Bristow 2024, doi:10.5066/P13ZDDVY; USGS SIR 2024-5059). The model
has 6 layers of 427 x 383 cells (60 m), 207,847 active cells (IDOMAIN = 1;
the grid also has 163,581 IDOMAIN = -1 vertical pass-through cells and
609,818 IDOMAIN = 0 cells), NJA = 1,318,547 CSR connections, one
steady-state stress period, and 512 monthly transient stress periods from
January 1980 (totim 1 .. 15,585 d).

## License

USGS data release. The ScienceBase item `rights` field reads "This work is
marked with Creative Commons Zero v1.0 Universal". The FGDC metadata has
`<accconst>None. ...` and `<useconst>None. ...`. `download.sh` re-checks
both statements.

## Series

| series | content | sample |
|---|---|---|
| `groundwater_head_f64` | HEAD of every active cell (IDOMAIN > 0), MODFLOW 6 reduced-node order (layer, row, col), m NAVD 88 | one saved model time, all 6 layers: 207,847 float64 |
| `flow_ja_face_f64` | native FLOW-JA-FACE budget array (CSR connections, m3/d, signed, antisymmetric) | one saved model time: 1,318,547 float64 |

These are two separate physical quantities with different units and
generation regimes: smooth heads versus signed sparse-pattern face flows.

## Sentinel policy (build.sh and verify.sh)

- Inactive and pass-through cells (IDOMAIN <= 0) are exactly HNOFLO = 1e30 in every saved head time. They
  are dropped by the IDOMAIN > 0 projection from `dmww_tr6.dis.grb`. If an
  inactive cell holds any other value, or an active cell holds 1e30, the
  run fails.
- Dry cells keep the MODFLOW 6 HDRY value -1e30 as stored. The index reports
  `sentinel_count` and gives min/max twice: over all stored values, and
  over the non-HDRY values (`valid_min`/`valid_max`).
- FLOW-JA-FACE has no sentinels and is emitted unmodified, including the
  CSR diagonal positions. MODFLOW 6 stores every diagonal as 0.0 (207,847
  positions, checked); overall 33.8% of the array is exactly 0.0.
- Realized: no dry cells (HDRY count 0) in any of the 513 head times.

## Scope and selection

`build.sh` first lists every saved head time and every saved FLOW-JA-FACE
time. The output-control file may save every period or only some, so the
recipe does not assume one record per month. It keeps up to 24 evenly spaced flow
snapshots. It then keeps as many evenly spaced head times as fit in a
900 MB primary budget, with the first and last saved times always included.

Realized: the head file holds 513 saved times (kper 1..513, kstp 1 each),
all kept: 513 x 1,662,776 B = 853,004,088 B. The budget file holds only one
saved time (kper 1 kstp 1, the steady-state period), so `flow_ja_face_f64`
has a single sample of 10,548,376 B. Total primary output: 863,552,464 B.
The pick rule is `round_half_up(i*(N-1)/(K-1))`. `verify.sh` re-derives the
same selection.

## Mechanics

- `download.sh`: item JSON (identity, CC0, pinned sizes/MD5s), FGDC XML,
  readme, `model.zip` (23.6 MB) and `output.zip` (798.6 MB). ScienceBase
  ignores Range, so each archive is fetched whole into a `.part` file and
  restarted from zero on failure. Each archive is then checked for size,
  MD5 and `unzip -tqq` integrity, and for the expected members.
  `ancillary.zip`, `source.zip` and `bin.zip` are not fetched.
- `build.sh` (`scripts/mf6_build.py`, stdlib only): streams the
  `output.tr_mf6_sim/output__dmww_tr6.hds` (4.03 GB uncompressed) and
  `.cbb` members out of the zip (the release readme spells them with a
  single underscore) without extracting them. It uses Python
  zipfile for stored/deflate members and `unzip -p` for Deflate64. A nested
  zip, if present, is materialized under `extracted/`.
- `verify.sh` (`scripts/mf6_verify.py`): re-reads the members through
  `unzip -p` with its own parser. It re-derives and byte-compares every
  sample, and checks the HNOFLO/HDRY policy, exact FLOW-JA-FACE
  antisymmetry over the grb IA/JA, nonconstancy, the 80% single-value fill
  limit, the index min/max/sha256, and the manifest counts.

The parsers were self-tested on synthetic MODFLOW 6 grb/hds/cbb files: a
3x4x5 grid with inactive and pinched cells, a dry cell, imeth 1 and imeth 6
budget records, and both direct and nested zip layouts. Corrupted samples
and a wrong active count were correctly rejected.

Run from the repository root:

```bash
bash staging/sciencebase_usgs_desmoines_mf6_groundwater_head_flow_f64/download.sh
bash staging/sciencebase_usgs_desmoines_mf6_groundwater_head_flow_f64/build.sh
bash staging/sciencebase_usgs_desmoines_mf6_groundwater_head_flow_f64/verify.sh
```

Disk use: about 822 MB of downloads (no nested zip, nothing extracted) and
864 MB of samples. Build takes about 30 s, verify about 80 s.
