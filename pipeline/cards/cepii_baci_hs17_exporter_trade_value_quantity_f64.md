# CEPII BACI International Trade Database V202601 (HS17 Nomenclature, Etalab 2.0): Reconciled Bilateral Product-Level Trade Flow Value (thousand USD, 3 decimals) and Quantity (metric tons, 3 decimals), One Exporter-Year per Sample (2019 and 2023), Float64

- Candidate id: `cepii_baci_hs17_exporter_trade_value_quantity_f64`
- Width: float64
- Quantity: v = annual FOB trade value of one exporter-importer-HS6-product flow in thousand USD (3-decimal lattice, 1e-3 to ~4e7), and q = the same flow's quantity in metric tons (3 decimals; 'NA' rows skipped in the q series). Two primary series.
- Source: https://www.cepii.fr/CEPII/en/bdd_modele/bdd_modele_item.asp?id=37
- Resources: https://www.cepii.fr/DATA_DOWNLOAD/baci/data/BACI_HS17_V202601.zip
- License: Licence Ouverte / Etalab Open Licence 2.0 (permissive, attribution, commercial use allowed)
- License evidence: https://www.cepii.fr/CEPII/en/bdd_modele/bdd_modele_item.asp?id=37
- License quote: "Person in charge & contact: Pierre Cotterlaz, baci cepii.fr Licence: Etalab 2.0 Download - Last update: January 30, 2026. ... This is the 202601 version. HS92 (1995-2024) ... HS17 (2017-2024)"
- Natural record: One exporter-year: all HS6 flows of one exporter i in one year t (CSV rows are sorted by i, then j, then k), in file order. Exporters with <1,000 flows in the year are dropped, not merged.
- Estimated samples: 360
- Estimated primary values: 42,000,000
- Estimated download bytes: 205,000,000
- Estimated primary bytes: 336,000,000
- Decode path: Zip central directory via range GET of the last 64 KB (EOCD at 794,582,731; 11 members). Per chosen year, curl range-fetch the member's local header plus its deflate stream (BACI_HS17_Y2019_V202601.csv: 100,037,104 bytes compressed / 365,060,090 uncompressed at offset 186,308,595; Y2023: 104,272,449 / 382,952,885 at offset 591,055,788), inflate with zlib.decompressobj(-15) in streaming mode, then parse CSV lines 't,i,j,k,v,q' (k is zero-padded text and stays unused), float(v) and float(q) to little-endian f64, splitting samples on changes of i. Pure stdlib; verified on the first 1.5 MB of the 2017 member.
- Novelty kind: new_source
- Measurement type: international_trade_flow
- Instrument line: CEPII BACI reconciled UN Comtrade declarations, HS 6-digit
- Archive collection: cepii_baci_v202601
- Novelty evidence: novelty.py --terms baci cepii: no matches in recipes, registry, ledger, downstream or downstream_registry. novelty.py --type international_trade_flow --archive cepii_baci: 0/0. Nearest existing family by topic is wiod2016_world_input_output_tables_f64 (io_table: computed full-mantissa million-USD sector-by-sector IO cells), whereas BACI holds 3-decimal-rounded product-level bilateral flows spanning 10 orders of magnitude.
- Homogeneity: Single HS nomenclature (HS17) and a single release (V202601). v is always thousand USD and q always metric tons; each is its own series. Exporter-year samples share one generation process (BACI reconciliation of UN Comtrade mirror declarations). Only two years are taken, to stay well under the cap without arbitrary row truncation.
- Risks: (1) Strict v2 vs the decimal-rounded f64 families (HMDA closing costs, the NYC taxi fares in the pipeline, the EQR candidate above) and vs WIOD is unmeasured. The probe gives v xz 3.18x/zlib 2.40x and q xz 4.09x, with 70,338 distinct v in 174,273 rows: structured rather than the noisy cluster, but untested by the gate. (2) The quantity series has about 5% NA rows (skipped, so it is not row-aligned with v; documented). (3) The whole-release zip may be replaced by a new version (V2027xx) under a new filename; pin filename, size 794,583,540 and ETag "c77a9b19d68bdc1:0". (4) BACI values are reconciled estimates derived from Comtrade (a pinned published dataset, not a local numericization).
- Probe evidence: HTTP/2 200 HEAD: content-length 794,583,540, accept-ranges bytes, last-modified 2026-01-22. A 1-byte range GET returned 206. The central directory lists Y2017-Y2024 CSV members (324-383 MB uncompressed each, deflate), plus product_codes, country_codes and Readme. The Readme states 'Values in thousand USD and quantities in metric tons'. First 174,273 rows of Y2017 decoded: header 't,i,j,k,v,q', e.g. '2017,4,12,130120,5.946,1.4'; v min 0.001, max 41,760,574.555; q NA 8,623 of 174,273.

Proposed by the autocollect scout on 2026-12-19 (transcript `.data/pipeline/logs/scout_64bit/scout.20261219_231715_496868.jsonl`).
