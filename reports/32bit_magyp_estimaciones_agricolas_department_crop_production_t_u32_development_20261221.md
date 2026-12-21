# MAGyP Estimaciones Agrícolas department crop production uint32 development

## Outcome

Accepted `magyp_estimaciones_agricolas_department_crop_production_t_u32`. The recipe collects the official department-level harvested-production estimates of Argentina's Ministerio de Agricultura, Ganadería y Pesca (Dirección de Estimaciones Agrícolas), in whole metric tonnes, one crop campaign per sample.

This is the first crop-production family in the local corpus, and the downstream `le-u32` pool (163 families) has none either. The nearest agricultural families measure other quantities: USDA RMA crop-insurance liability (USD), USGS ePest pesticide use (hectograms) and USDA FGIS export-lot weight (lb). Novelty kind: `new_source`.

## Source and rights

- Source: `estimaciones-agricolas-2026-03.csv`, CKAN resource `95d066e6-8a0f-4a80-b59d-6f28f88eacd5` in package `9e1e77ba-267e-4eaa-a59f-3296e86b5f36` on datos.magyp.gob.ar, federated to datos.gob.ar as `agroindustria-agricultura---estimaciones-agricolas`
- Bytes: 15,471,639
- SHA-256: `7a47a6d356258a69ce0010031f9b2f45ea4c873901d8f812c7c394d9946f9395`
- HTTP Last-Modified: Thu, 05 Mar 2026 16:10:49 GMT
- License: CC BY 4.0

CKAN `package_show` (checked by the judge on 2026-12-21) gives the package `license_id` `CC-BY-4.0`, `isopen` true, with the Dirección de Estimaciones Agrícolas as publisher and maintainer. The pinned CSV resource itself also carries `license_id` `CC-BY-4.0`, and its listed size matches the pin. The separately licensed resources of the same package (the ODbL "Visualización Avanzada" link and the ODbL trigo pan time series) are not used. Attribution goes to MAGyP, Dirección de Estimaciones Agrícolas. The rows are department-level aggregates, so there is no personal data.

## Shape and conversion

The CSV has 160,499 rows over 41 `cultivo` values and 56 campaigns. It is sorted by crop, then campaign, then province and department. Each sample is one crop campaign (`campania`): the rows of that campaign in file order, i.e. a run of crop blocks, each listing departments. This partition of a single file follows the accepted MSHA calendar-year and USGS ePest / RMA SOBCOV annual-file precedents.

`produccion_tm` is a native non-negative integer. It is range-checked and written unchanged as little-endian uint32. Blank, decimal or negative cells are fatal in all three scripts. Zeros are genuine reported estimates and are kept.

The recipe drops 7,996 rows so that no tonne is counted twice:

- 6,492 `soja total` rows whose `soja 1ra`/`soja 2da` rows exist for the same campaign × department
- 251 `poroto total` rows whose alubia/negro/otros rows exist
- 1,245 `trigo candeal` rows (durum wheat), a subset of the kept `trigo total`; `trigo pan` is not published
- 8 unlocated `NULL` avena/centeno rows, all 0 t and duplicate keys

The recipe keeps `cebada total` and `cebada cervecera`/`cebada forrajera` (0 overlapping keys), `papa total` and `cebolla total` (no component rows), and the source's 592 province-level `sin definir` residual rows (588 have no department siblings, so they are not double counts). It does not emit yield (derived), harvested area (collinear) or planted area (a second quantity).

## Accepted output

- Source rows validated: 160,499
- Rows dropped: 7,996 (soja total 6,492; trigo candeal 1,245; poroto total 251; NULL location 8)
- Primary samples: 56 (campaigns 1969/1970 to 2024/2025)
- Primary values: 152,503
- Primary bytes: 610,012
- Minimum sample: 1,663 values (1999/2000)
- Median sample: 2,359.5 values
- Maximum sample: 4,191 values (1979/1980)
- Value range: 0 to 8,620,000 t; 13,379 zeros (8.8%); 14,673 values (9.6%) above 65,535; top byte always 0
- Aggregate decoded SHA-256 (samples concatenated in campaign order): `44a835af9cbe7078aa3b62a9238b721738b7bd6ce13c7cbe5632b530b51a59f9`
- Strict v2: OK. best_bf 2.2018 (top op `zl.tokenize_numeric_sorted`), gap −0.22%. The nearest family is `ices_datras_hl_catch_category_weight_g_u32`: fdist 0.252, d_bf 0.042, c_top3 0.076, not a clone.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: ran it myself; verify_ok. It re-parses the CSV with an anchored bytes regex (no csv module), re-derives every sample byte for byte, and re-checks the drop policy: 6,727 of 6,743 dropped totals equal their components within 1 t, and candeal ≤ total in 1,242 of 1,245.
- `build.sh`: reads only the SHA-256-checked local CSV under `.data/downloads`; no network calls.
- Bytes: decoded all 56 samples with `struct`.
  - Leading digits follow Benford (1: 42,045; 9: 6,361).
  - log10 deciles span 10^0 to 10^6.
  - 418 values are ≥ 2^20, so the series is genuinely 32-bit.
  - Estimates are naturally rounded (41% of nonzero values are multiples of 100). The most common nonzero value is only 0.8% of the series.
  - Only 3.7% of nonzero crop × department values repeat the previous campaign's value, so the samples are not near-duplicates.
  - The maximum is caña de azúcar in Tucumán/Burruyacú in 1994/95, a plausible sugarcane figure.
- Source checks on the CSV:
  - The only duplicate keys are the 8 dropped NULL rows.
  - `cebada total` and its components share no key.
  - The 16 dropped soja totals that disagree by more than 1 t are source inconsistencies (some by several hundred thousand tonnes), not the rounding the builder summary claims. The README states the counts accurately, and keeping the finer breakdown is a defensible rule for 16 of 6,743 keys.
- Rights: fetched CKAN `package_show` myself and confirmed CC-BY-4.0 on both the package and the exact pinned resource. The scripts contain no credentials.
- Novelty:
  - `novelty.py --terms` matched only this candidate.
  - `--type/--instrument/--archive` matched 0 families.
  - The vocabulary has no crop-production type.
  - The downstream `le-u32` listing has no crop family.
  - `novelty.py --url` crashed on an existing recipe URL (urlparse "Invalid IPv6 URL"), a tool bug, so I grepped for the host by hand instead: no MAGyP or datos.gob.ar host appears in `datasets/`, `attempts/dataset_status.tsv` or `pipeline/candidates.tsv`.
- Volume: this is the full population. It matches the accepted `msha_mines_quarterly_coal_production_tons_u32` (147,900 values, 591,600 bytes) in size and has more samples (56 against 26).
