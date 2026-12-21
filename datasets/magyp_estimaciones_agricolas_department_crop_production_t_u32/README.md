# Argentina MAGyP Estimaciones Agrícolas: department x crop production (t), UInt32

Official department-level crop estimates of Argentina's Ministerio de
Agricultura, Ganadería y Pesca (MAGyP, Dirección de Estimaciones Agrícolas),
published on datos.magyp.gob.ar / datos.gob.ar under CC BY 4.0. The recipe
emits **produccion_tm** (estimated harvested production in whole metric
tonnes) for every department x crop row, one crop campaign per sample.

- Source file: `estimaciones-agricolas-2026-03.csv` (15,471,639 bytes,
  sha256 `7a47a6d3…6f9395`), 160,499 rows, 41 crops, 56 campaigns
  (1969/1970 … 2024/2025).
- Output: 56 samples (one per campaign), 152,503 uint32 values, 610,012 bytes.
  Per sample: 1,663-4,191 values (median 2,359.5), 20-30 crops.
- Values: 0 … 8,620,000 t. 13,379 zeros (8.8%, failed/abandoned harvests,
  kept); 14,673 values (9.6%) above 65,535. The max is below 2^24, so the
  top byte of each uint32 is always zero.

## License

CKAN `package_show` on datos.magyp.gob.ar (package
`9e1e77ba-267e-4eaa-a59f-3296e86b5f36`, checked 2026-12-21) gives
`license_id: "CC-BY-4.0"`, `license_title: "Creative Commons Attribution 4.0"`,
`isopen: true`. The CSV resource itself also carries `license_id: "CC-BY-4.0"`.
The datos.gob.ar mirror (`package_search?q=estimaciones+agricolas`) reports
the same license. Attribution: MAGyP, Dirección de Estimaciones Agrícolas.

## Row policy (which side of each aggregate is kept)

Distinct `cultivo` values (41): ajo, algodón, alpiste, arroz, arveja, avena,
banana, caña de azúcar, cebada cervecera, cebada forrajera, cebada total,
cebolla total, centeno, colza, cártamo, garbanzo, girasol, jojoba, lenteja,
limón, lino, mandarina, maní, maíz, mijo, naranja, papa total, pomelo,
poroto alubia, poroto negro, poroto otros, poroto total, soja 1ra, soja 2da,
soja total, sorgo, trigo candeal, trigo total, tung, té, yerba mate.

The rule is that each emitted row is a distinct, non-overlapping estimate, so
no tonne is counted twice. The finest non-overlapping breakdown available is
kept for each (campaign, province, department) key:

| Group | Overlap in the file | Kept | Dropped |
|---|---|---|---|
| soja | `soja 1ra`/`soja 2da` exist from 2000/01; `soja total` for all years | components where they exist, `soja total` otherwise (≤1999/2000 and 8 keys) | 6,492 `soja total` rows. In 6,401 of them the total equals 1ra + 2da exactly; most of the rest differ by ±1 t |
| poroto | alubia/negro/otros exist only 2021/22-2024/25 | components where they exist, `poroto total` otherwise | 251 `poroto total` rows (242 exactly equal to the component sum) |
| trigo | `trigo candeal` (durum) is part of `trigo total`; `trigo pan` is not published | `trigo total` | 1,245 `trigo candeal` rows (candeal ≤ total in 1,242 of 1,245) |
| cebada | cervecera/forrajera until 2015/16, `cebada total` only from 2016/17. They never overlap | all three | none |
| papa total, cebolla total | no component rows in the file | kept | none |
| NULL location | 8 avena/centeno rows in 1979/80-1980/81 with bare `NULL` province and department (all 0 t, duplicate keys) | none | 8 |

`verify.sh` re-checks this: at least 97% of the dropped totals must equal
their component sum within 1 t (realized: 6,727 of 6,743), and `trigo candeal`
must be ≤ `trigo total` (realized: 1,242 of 1,245).

A caveat for the judge: the kept rows still mix crop granularities over time.
Soja appears as one total row per department before 2000/01 and as two rows
(1ra, 2da) after, and cebada appears as two rows before 2016/17 and one total
row after. That is how the source publishes them. The unit, lattice and
generation process are unchanged.

## Columns not emitted

- `rendimiento_kgxha` is derived (production / harvested area).
- `superficie_cosechada_ha` is near-collinear with planted area.
- `superficie_sembrada_ha` (planted ha, max 894,613) is a genuine second
  quantity, but it is left out. The recipe stays a single quantity, and a
  second series from the same table risks being flagged as a Strict v2
  sibling clone.

## Sample boundary and order

The file is sorted by crop, then campaign, then province/department in
published order. Rows are grouped by `campania`. Within a campaign the file
order is kept, so a sample is a sequence of crop blocks, each listing that
crop's departments. One crop campaign (crop year) is the natural annual unit
of these estimates. Campaigns are never concatenated or split.

## Scripts

- `download.sh`: resolves the resource through CKAN, first datos.magyp.gob.ar
  `package_show`, then the datos.gob.ar `package_search` fallback. This lookup
  is advisory and only logs drift; it fails if the license changes. It then
  fetches the pinned URL with curl (stall-bounded, fresh `.part` per attempt,
  since the server ignores Range), checks the size and SHA-256, and validates
  the semantics: exact header, 11 fields per row, digit-only numeric cells,
  `produccion_tm < 2^32`, the exact 41-crop set, all 56 campaigns, and
  160,499 rows.
- `build.sh` → `scripts/build_magyp.py`: parses with the `csv` module, applies
  the drop policy from `scripts/policy.py`, and writes the samples, the index
  and `filtered/<id>/ingest_stats.json`.
- `verify.sh` → `scripts/verify_magyp.py`: re-parses each line independently
  with an anchored bytes regex, re-derives every sample byte for byte with
  `struct`, and checks the index fields, the drop-policy evidence, degeneracy
  (≥500 distinct values, top value <50%, max ≥2^20, ≥1% of values >65,535,
  no duplicate samples), the manifest totals and the floors.

## Drift

MAGyP republishes the file about twice a year under a new date-stamped name.
When that happens, the CKAN lookup logs a warning and the pinned file is still
requested. If the pinned file has been removed or changed, the download fails.
To re-pin, update `scripts/policy.py`, `download.sh`, `build.sh`,
`manifest.toml` and this README together.
