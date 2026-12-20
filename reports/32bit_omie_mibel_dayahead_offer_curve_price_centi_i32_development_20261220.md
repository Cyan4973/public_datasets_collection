# OMIE MIBEL day-ahead offer-curve bid price int32 development

## Outcome

Accepted `omie_mibel_dayahead_offer_curve_price_centi_i32`. It has one primary series, `offer_price_centi_i32`. The series holds the bid price of every offered buy and sell block that MIBEL bid units submitted to the Iberian day-ahead auction run by OMIE, which is coupled to SDAC/EUPHEMIA. There is one sample per auction day.

This is the first OMIE/MIBEL source in the corpus. The only nearby electricity families hold different quantities: AEMO regional clearing price (RRP, f64), FERC EQR transaction prices (f64) and AEMO dispatch MW (f32). None of them is a per-unit auction bid ladder.

## Source and rights

- Source: OMIE file access, Mercado Diario / 1. Precios / "Curvas agregadas de oferta y demanda del mercado diario incluyendo unidades de oferta" (`curva_pbc_uof`).
- Files: 21 monthly zips, `curva_pbc_uof_202401.zip` .. `curva_pbc_uof_202509.zip`, 424,840,556 bytes in total.
- Pinning: the exact byte size of every zip is pinned in `sources.tsv`, and `download.sh` re-checks the sizes against the live listing. The sha256 is pinned for 202401, 202402, 202504 and 202509. The other 17 are recorded in `downloads/<id>/SHA256SUMS` at download time, and build and verify check them against that file.
- Republication: 202503..202506 are OMIE's UTF-8 republications of 2026-12-16.
- Licence: `LicenseRef-OMIE-Aviso-Legal` (https://www.omie.es/es/aviso-legal). The notice says: "la Información de carácter público y gratuito puede ser utilizada libremente, siempre que se respete íntegramente su contenido original ... En caso de que se utilice la información ... en su formato original, se debe citar la fuente."
  - The notice contains no clause against reproduction or commercial use.
  - The recipe re-encodes the values exactly and carries the citation.
  - Precedent: AEMO, Binance and Elexon website terms are already accepted.
- Safety: unit codes are not emitted, and there is no personal data.

## Shape and conversion

- **Natural record:** one daily zip member `curva_pbc_uof_YYYYMMDD.<rev>`, highest revision. Every month had revision 1 only.
- **Rows kept:** the rows flagged `O` (offered), both `C` (buy) and `V` (sell), in native file order. For each hourly period the file gives the buy ladder (descending price), then the sell ladder (ascending price), then the matched rows. Matched rows (`C`) are skipped.
- **Value:** `Precio Compra/Venta`, a Spanish-format 2-decimal EUR/MWh string, converted exactly to signed integer euro-cents and stored as int32 LE.
  - No rounding, offset or clipping.
  - A price that is not exactly 2-decimal, or that falls outside [-50000, 400000], is fatal.
- **Not emitted:** energy/power, unit code, country and typology.
- **Header formats:** V8 (latin-1, `Hora`/`Energía`) on 443 days and V9 (UTF-8 or latin-1, `Periodo`/`Potencia` plus a typology column) on 196 days. The switch happens in mid-March 2025. Columns 0..7 mean the same in both.
- **DST days** keep their periods: 2024-03-31 and 2025-03-30 have 23, 2024-10-27 has 25.
- **Excluded:**
  - 2025-10 onward: the 15-minute MTU, a different record structure.
  - 2018-2023: not validated, and an older 0/180.30 limit regime applies in the early years.

## Accepted output

- Samples: 639 (every day 2024-01-01 .. 2025-09-30)
- Primary values: 37,743,411; primary bytes: 150,973,644
- Values per sample: min 48,490, median 58,282, max 70,471
- Distinct values per sample: 1,266 .. 2,852 (median 2,298); 47,766 distinct values globally
- Range: -50000 .. 400000 cents
  - 57 values lie above 300000: 3999.00 on 2024-02-27 (8 values), and 4000.00 on 2024-07-01 (1), 2024-12-11 (24) and 2024-12-14 (24).
- Width use: 7.12 % of values lie outside int16 (5.5 .. 10.2 % per day) and 43.2 % outside uint16.
- Fill: the top value fills 4.7 .. 28.0 % of a sample (median 6.9 %). Global top values are 0, -2000, -1000, 25000, -500 and 30000 cents.
- Ladder-order violations: 0
- Strict v2: STRONG.
  - best_bf 21.56, top operation `zl.tokenize_numeric_sorted`, transformer gap +7.32 %.
  - Nearest family: `tudelft_3dbag_v20250903_cityjson_vertex_mm_i32` at fdist 0.745 (d_bf 1.53, c_top3 1.66).
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `python3 tools/autocollect/gate.py staging/omie_mibel_dayahead_offer_curve_price_centi_i32`: PASS, no warnings.
- `bash staging/.../verify.sh` run by the judge: VERIFY OK, exit 0.
  - 639 samples byte-compared against an independent csv.reader and digit-arithmetic re-derivation, with the hours per day taken from zoneinfo Europe/Madrid.
  - Index fields and manifest totals match.
- `build.sh` and `verify.sh` read only local zips, with no network calls. No credentials appear in any script.
- Bytes:
  - Seven days across both header formats and the DST and 4000-cap days were inspected with `struct`. Ladders, ranges and top values are consistent with EUR/MWh bid prices.
  - Raw members 202401/20240101.1 and 202504/20250415.1 were read directly: rows are ordered buy/O, sell/O, then C rows, and the price strings are as claimed.
  - The judge's own parser on 20241211.1 and 20250620.1 reproduced the stored arrays exactly.
  - Neighbouring days share only 2 .. 13 % positional equality, so they are not near-duplicates.
- Rights: the free-use, integrity and citation clauses were read in the downloaded `aviso_legal.html`. No clause restricts reproduction.
- Novelty:
  - `novelty.py --terms omie mibel curva_pbc_uof iberian ...` found only the candidate itself and a spurious `iberian` hit in pgc_arcticdem.
  - `novelty.py --url` crashes on a bracketed URL that belongs to another recipe, so the URL check was done by grepping `datasets/`, `attempts/` and `pipeline/`: no `omie.es` source.
  - `--type/--instrument/--archive` returned 0/0/0.
- Minor, not blocking: 17 of the 21 zip sha256 are recorded at download time rather than pinned in `sources.tsv`. Exact sizes and the listing check cover them, the same pattern judges accepted before.
