# BCB SICOR rural-credit operation value (VL_PARC_CREDITO) int64 centavos development

## Outcome

Accepted `bcb_sicor_rural_credit_operation_parcel_value_centavos_i64`. Banco Central do Brasil publishes SICOR (Sistema de Operações do Crédito Rural e do Proagro) raw microdata. This recipe takes VL_PARC_CREDITO from every row of those files: the credit principal contracted for one rural-credit operation item (custeio, investimento, comercialização, industrialização; Pronaf, Pronamp and free resources). Values are stored as exact signed little-endian int64 centavos, with one sample per emission month.

BCB is a new publisher for the corpus, and agricultural credit is a new measurement type. The modality, cent-quantized monetary amounts at 64 bits, already exists (SECOP, FEC, USAspending-USDA, CVM, SEC Form D), so the novelty label is `new_content_same_modality`. Strict v2 measured it as OK, not a clone of any of those families.

## Source and rights

- Source: `https://www.bcb.gov.br/htms/sicor/DadosBrutos/SICOR_OPERACAO_BASICA_ESTADO_{2013..2026}.gz`, listed on the BCB page "Tabelas e Microdados do Crédito Rural e do Proagro", section "2. Sicor - Microdados do Crédito Rural e do Proagro (desde 01/01/2013)", "Operações contratadas (Recursos Públicos e Privados)".
- Download: 14 files, 788,299,205 bytes of gzip (about 5.41 GB decompressed, streamed and never extracted), the 2026-12-23 regeneration. `resources.tsv` pins each file by:
  - Content-Length, Last-Modified and ETag
  - the published `.hash` (sha256 of the decompressed payload)
  - the gzip trailer CRC-32/ISIZE

  The .gz sha256 is recorded in provenance at download time.
- BCB regenerates the files twice a week. `download.sh` fails loudly on drift, and `discover.sh` is the documented re-pin path.
- Licence evidence:
  1. CKAN `package_show?id=matrizdadoscreditorural` (organization BCB/Derop): `license_id odc-odbl`, with notes naming SICOR as the source database.
  2. The Plano de Dados Abertos do BC 2025-2027 inventory lists "Sistema de Operações do Crédito Rural e do Proagro (SICOR)" with "Disponível em dados.gov.br? Sim". The plan defines dados abertos as released "sob licença aberta que permita sua livre utilização".
  3. The bcb.gov.br site terms (`/acessoinformacao/politicaprivacidade`, "Reprodução do Conteúdo") say: "É permitida a reprodução total ou parcial do conteúdo do site e dos serviços digitais do BC, preservada a integridade das informações e citada a fonte". This covers the DadosBrutos files hosted on www.bcb.gov.br and closes the gap the builder left open.
- Obligations: attribute Banco Central do Brasil / SICOR, preserve the integrity of the information (the conversion is exact), and apply ODbL share-alike to any publicly used derived database.
- No personal data. Only VL_PARC_CREDITO is emitted. The source rows identify the lending institution, never the borrower.

## Shape and conversion

- Each yearly file is latin-1 text separated by `;`. The header must equal the pinned 47-column `#REF_BACEN;...;PC_BONUS_CAR` line, and every row must have 47 fields.
- DT_EMISSAO (dd/mm/yyyy) assigns the month.
- VL_PARC_CREDITO must match `^-?\d{1,17}(\.\d{1,2})?$` and is converted as `int(reais)*100 + int(frac.ljust(2,'0'))`, with the sign applied and no floats.
- Rows are bucketed by month in file order, and years are processed in ascending order. The cross-year routing exists but never triggered (0 rows sat in another year's file).
- NU_ORDEM items of one REF_BACEN contract stay as separate values. Each item carries its own amount, not a replicated contract total.
- Missing-value policy:
  - An empty value drops the row, and is fatal above 1% of a file. Realized: 0.
  - Zeros and negatives are kept. Realized: 111 zeros, 0 negatives.
  - Rows in the open month 2026-12 or outside the window are excluded. Realized: 0.
  - Any other malformed field is fatal.
- int64 is the narrowest exact width: 2,815 values reach 2^32 centavos (max 5.5e10, R$550M). FEC i64 is the precedent for a rare but real tail.

## Accepted output

- Samples: 167 (every month from 2013-01 to 2026-11)
- Primary values: 30,363,773 (every row of the 14 files; 0 exclusions)
- Primary bytes: 242,910,184
- Minimum sample: 21,237 values (2016-04)
- Median sample: 177,545 values
- Maximum sample: 323,159 values (2014-08)
- Value range: 0 to 55,000,000,000 centavos. 111 zeros, 0 negatives, 2,815 values ≥ 2^32.
- Largest single-value share in any month: 28.9%. The dominant Pronaf ticket shifts by year: R$2,500 in 2013, R$5,000 in 2019, R$6,000 in 2023 H1, R$3,000 and R$10,000 in 2025-26.
- Known source gap: 2016-03..06 hold only 21-45k items with high minima, against 79k-323k in other months. The small-ticket operations appear to be missing from the published 2016 file. Kept as published and documented.
- Aggregate decoded SHA-256 (samples concatenated in index order): `cc0366ccef1a03c668084ccca8972e8acc10253d67ae4df5a45040e803d4616e`
- Strict v2: OK. best_bf 4.168 (`zl.range_pack`), gap -4.51%, mode share 0.22. Nearest is `sec_formd_offering_amount_sold_usd_i64:formd_total_offering_amount_usd_i64` (fdist 0.250, d_bf 0.106, c_top3 0.121, not a clone). No redundant, sibling, fill or interleave warnings.

## Judge checks

- `gate.py`: PASS with no warnings (30,363,773 values, 242,910,184 bytes, 167 samples, median 177,545).
- Ran `verify.sh` myself: exit 0 in 1m50s. It uses its own inflate and parser and re-derived all 167 samples byte for byte. All 14 decompressed sha256 values matched the upstream `.hash` pins, and manifest totals match. `build.sh` reads only local .gz files, which are checked against the provenance sha256.
- Bytes read with `struct` for 9 months (2013-01, 2014-08, 2016-03, 2016-04, 2016-07, 2019-06, 2023-03, 2025-11, 2026-11):
  - quantiles, log10 histograms, whole-real and R$1,000-multiple shares, top values and adjacent-equal share are all consistent with BRL loan principal
  - the index profile shows an August Plano Safra peak every year
- Raw-file check on 600k rows of 2023 and of 2014: no exact duplicate lines and no repeated NU_ORDEM; multi-item contracts carry distinct per-item amounts.
- Rights opened myself: the CKAN package_show JSON, the PDA 2025-2027 PDF (text extracted with stdlib; SICOR inventory row "Disponível em dados.gov.br? Sim"), and the bcb.gov.br terms-of-use JSON (reproduction permitted with source cited). No credentials in the scripts.
- Novelty:
  - `novelty.py --terms` found no hits outside this candidate. `--type/--instrument/--archive` gave 0/0/0.
  - `--url` crashes on an unrelated malformed URL elsewhere in the corpus, so I grepped manifests for `bcb.gov.br` manually: none.
  - The vocabulary has no agricultural-credit type. The 64-bit money families are distinct under Strict v2.
