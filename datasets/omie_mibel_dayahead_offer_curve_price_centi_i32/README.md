# OMIE MIBEL day-ahead offer curves: offered bid prices (euro-cents, int32)

Bid prices of every offered buy and sell block in the Iberian (Spain +
Portugal) day-ahead electricity auction run by OMIE, which is coupled to the
European SDAC/EUPHEMIA auction. The source is the per-unit aggregate curve
files `curva_pbc_uof` ("Curvas agregadas de oferta y demanda del mercado
diario incluyendo unidades de oferta"), monthly zips 202401 .. 202509.

- **Sample** = one auction day (zip member `curva_pbc_uof_YYYYMMDD.<rev>`,
  highest revision). 639 days are expected (366 + 273).
- **Values** = `Precio Compra/Venta` of all rows flagged `O` (offered), buy
  (`C`) and sell (`V`) together, in native file order. Per hourly period
  the file gives the buy ladder (descending price), then the sell ladder
  (ascending price), then the matched rows (`Casada`, skipped).
- **Encoding**: exact integer euro-cents per MWh, int32 little-endian.
  The source always has 2 decimals in Spanish format (`-1.999,99` gives
  -199999, `3.000,00` gives 300000). Original-format files write zero as a
  bare `0`. Bound: -50000 .. 400000, the -500 / +4000 EUR/MWh SDAC
  harmonised minimum and maximum clearing prices. In practice almost every
  bid sits at or below 3000.00, the usual ceiling bidders use. Only 57
  values exceed it: 8 buy bids at 3999.00 on 2024-02-27 (the first version
  of the recipe wrongly rejected them as out of range), and bids at exactly
  4000.00 on 2024-07-01 (1), 2024-12-11 (24) and 2024-12-14 (24).
- Realized scope (build of 2026-12-20): 639 samples, 37,743,411 values,
  150,973,644 bytes. Per day there are 48,490 .. 70,471 values (median
  58,282) and 1,266 .. 2,852 distinct values (median 2,298). DST days are
  2024-03-31 and 2025-03-30 (23 periods) and 2024-10-27 (25 periods).

## Source and licence

- Listing: https://www.omie.es/es/file-access-list?...&realdir=curva_pbc_uof
  (105 monthly zips, 201801 .. 202609, with exact byte sizes).
- Files: `https://www.omie.es/es/file-download?parents=curva_pbc_uof&filename=curva_pbc_uof_YYYYMM.zip`.
  `sources.tsv` pins the size of each zip and its listing epoch (`-` = sha256 not yet pinned). The sha256
  of 202504 and 202509 come from the probe; 202401 and 202402 come from
  the first download run. `download.sh` records the
  other sha256 in `downloads/<id>/SHA256SUMS`, and build and verify check
  them.
- Licence: `LicenseRef-OMIE-Aviso-Legal`, https://www.omie.es/es/aviso-legal:
  > la Información de carácter público y gratuito puede ser utilizada
  > libremente, siempre que se respete íntegramente su contenido original
  > [...] En caso de que se utilice la información de la página Web de OMIE
  > en su formato original, se debe citar la fuente.

  The files are public and free of charge. The prices are kept unchanged,
  as an exact integer re-encoding. Citation: *Fuente: OMIE (OMI-Polo
  Español, S.A.), Mercado Diario, curva_pbc_uof monthly files 202401 ..
  202509, www.omie.es.* This is not a standard open licence: the condition
  "respete íntegramente su contenido original" is the questionable part.

## Why this window

- **202510 onward**: the market switched to a 15-minute MTU (periods
  1..96, monthly zips of about 91 MB). That is a different record
  structure, so it is excluded.
- **202401 .. 202509**: hourly MTU (23/24/25 periods on DST days). The
  probed months (202401, 202504, 202509) span exactly -50000 .. 300000
  cents. 202402, 202407 and 202412 go above 300000 (see above). `download.sh` rejects any price outside
  [-50000, 400000], any month whose maximum stays below 300000 (that would
  mean an older limit regime), and any month with a different period
  count.
- **Earlier years**: not collected. The scout reports a 0 / 180.30 EUR/MWh
  limit regime in early years, and the years in between were not
  validated.

## Format facts found while probing (2026-12-20)

- Two header variants exist. Both are handled; columns 0..7 mean the same
  in both.
  - V8: `Hora;Fecha;Pais;Unidad;Tipo Oferta;Energía Compra/Venta;Precio Compra/Venta;Ofertada (O)/Casada (C);`
    (seen in 202401, per the scout).
  - V9: `Periodo;Fecha;Pais;Unidad;Tipo Oferta;Potencia Compra/Venta;Precio Compra/Venta;Ofertada (O)/Casada (C);Tipología de Oferta;`
    (seen in 202504 and 202509). The 9th column is the offer typology:
    `S` for simple, `C01`/`C02`/`C04` for complex conditions. It is not
    emitted, and all typologies are kept.
- Encoding: 202509 is latin-1. 202503 .. 202506 were republished on
  2026-12-16 and are UTF-8. Decoding tries UTF-8 first, then latin-1. Only
  the header words have accents.
- The server ignores HTTP Range and sends no Content-Length on HEAD.
  `download.sh` therefore fetches each zip whole into a fresh `.part`
  (never `curl -C -`), checks the exact pinned size, and then runs
  `omie.py validate`.
- In the 60 probed days, the buy ladders never rise and the sell ladders
  never fall within a period. Violations are counted in the index but are
  not fatal.

## Width and homogeneity

- One market, one unit (EUR/MWh), one 0.01 lattice, one bid-generation
  process. Buy and sell ladders stay in one series in file order, as the
  screener asked. They interleave per period by construction.
- Realized: 7.12 % of values lie outside int16 (per day 5.5 .. 10.2 %) and
  43.2 % outside uint16 (negative prices). A signed 16-bit type cannot hold the range.
  `verify.sh` fails if fewer than 1 % of values lie outside int16.
- The most frequent value in a day is 0 on 609 days, -10.00 on 17, -0.01
  on 11 and -20.00 on 2. It fills 4.7 .. 28.0 % of a day (median 6.9 %). The build and
  verify scripts fail any sample where one value fills 80 % or more.
- Energy (MW/MWh), unit codes, country and typology are not emitted.

## Scripts

- `download.sh`: checks the legal-notice clauses, checks the listing sizes
  against `sources.tsv`, fetches the 21 zips whole with retries and a
  stall-based abort, validates each payload semantically
  (`scripts/omie.py validate`), and writes `SHA256SUMS` and
  `validation.jsonl`. About 425 MB.
- `build.sh` (`scripts/omie.py build`): writes
  `samples/<id>/offer_price_centi_i32/YYYYMMDD.bin`,
  `index/<id>/samples.jsonl` (with per-day min/max from the stored int32,
  distinct count, top value and its fraction, share outside int16, buy and
  sell row counts, periods, source member, sha256) and
  `filtered/<id>/build_summary.json`.
- `verify.sh` (`scripts/verify_omie.py`): an independent re-derivation.
  It uses csv.reader, its own digit arithmetic, and the zoneinfo
  Europe/Madrid hour count. It byte-compares every sample and checks the
  index and the manifest totals.

`total_size_bytes` in the manifest is the realized total from the build of 2026-12-20.
