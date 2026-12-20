# ONS Brazil Dados Abertos (Operador Nacional do Sistema Eletrico, CC BY) Geracao por Usina em Base Horaria (geracao_usina_2_ho): Hourly Average Generation per Power Plant / Plant Group (Hydro, Thermal, Wind, Solar, Nuclear, MMGD) in MWmed to Exactly 0.001, Stored as Integer kW, One Monthly File per Sample (2022-2025), Int32

- Candidate id: `ons_brazil_geracao_usina_hourly_generation_kw_i32`
- Width: int32
- Quantity: Hourly average electrical generation (val_geracao, MWmed, published as decimal text on a 0.001 lattice) of one SIN power plant or plant group, stored as exact integer kW
- Source: https://dados.ons.org.br/dataset/geracao-usina-2
- Resources: https://ons-aws-prod-opendata.s3.amazonaws.com/?list-type=2&prefix=dataset/geracao_usina_2_ho/, https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/geracao_usina_2_ho/GERACAO_USINA-2_2024_06.parquet, https://ons-aws-prod-opendata.s3.amazonaws.com/dataset/geracao_usina_2_ho/DicionarioDados_GeracaoPorUsina.json, https://dados.ons.org.br/api/3/action/package_search?q=geracao%20usina&rows=3
- License: CC BY (Creative Commons Attribution, per ONS CKAN package license_id cc-by)
- License evidence: https://dados.ons.org.br/api/3/action/package_search?q=geracao%20usina&rows=3
- License quote: geracao-usina-2 | license_id: cc-by | license_title: Creative Commons Atribuicao | license_url: http://www.opendefinition.org/licenses/cc-by
- Natural record: One ONS monthly publication file GERACAO_USINA-2_YYYY_MM (2022_01..2025_12), all rows in file order (din_instante-major, then subsystem/state/plant), val_geracao column only
- Estimated samples: 48
- Estimated primary values: 24,300,000
- Estimated download bytes: 215,000,000
- Estimated primary bytes: 97,200,000
- Decode path: curl the monthly .parquet files (pyarrow 5.0 writer; val_geracao is stored as a unicode BYTE_ARRAY string column). Use the repo's pure-stdlib snappy plus Parquet BYTE_ARRAY reader pattern (datasets/*/scripts/minipq.py) and parse decimal strings such as '185.99600000' and '0E-8' exactly with string handling into integer kW, asserting the digits past the 3rd decimal are 0. Fallback is the semicolon CSV of the same month, which is about 10x larger. Store int32 LE via array('i').
- Novelty kind: new_source
- Measurement type: power_plant_hourly_generation
- Instrument line: ONS (Brazil SIN) per-plant hourly generation from operator SCADA/metering
- Archive collection: ons_dados_abertos_s3
- Novelty evidence: novelty.py --terms ONS ons-aws-prod-opendata 'Operador Nacional': only spurious substring hits ('ons' inside other words); no Brazilian ONS recipe, registry or downstream family. The nearest types are generator_dispatch_target (AEMO DISPATCHLOAD MW targets, f32) and power_plant_unit_hourly_gross_load (CAMPD, u16). This candidate is metered realised hourly generation as exact integer kW from a different grid (Brazil SIN, with hydro dominant and Itaipu-scale units).
- Homogeneity: One quantity (hourly average generation, MWmed on a 0.001 lattice, converted to kW), one operator process (ONS SCADA/settlement hourly), one unit. The plant mix (hydro, thermal, wind, solar, nuclear, MMGD distributed-solar aggregates) is the same population in every file, like AEMO per-DUID dispatch. Monthly files share the same schema.
- Risks: About 29% zeros (night solar, MMGD aggregates published as '0E-8', offline units) and only 28% above 65535 kW. The values are a heavy-tailed mix, not hollow, but the judge should see the fraction above u16. Check whether negatives occur; if none do, uint32 would be more honest than int32. The decimal(,8) text could carry off-lattice digits in some months, so assert and reject. Strict v2 could rate it close to AEMO TOTALCLEARED f32 or to the Energinet Wh candidate if both are built. Pre-2022 yearly files are a different natural record, so exclude them.
- Probe evidence: 2026-12-20: S3 ListObjectsV2 on the public bucket ons-aws-prod-opendata, prefix dataset/geracao_usina_2_ho/ -> 249 keys, 82 parquet (yearly 2000-2021, monthly 2022_01-2026_12) totalling 743 MB; a monthly parquet is about 4.5 MB (HEAD of 2024_06 parquet: Content-Length 4,599,837). The parquet footer shows the pyarrow 5.0.0 writer, with val_geracao as pandas 'unicode'. A 3 MB range of the 2024_06 CSV parsed 22,903 rows at 694 rows per hour; plant types were hydro 6,844, thermal 6,668, wind 5,816, solar 3,575 and nuclear 66. 0 values off the 0.001 lattice, 0 negatives, 6,567 zeros, max 6,057.355 MW, and 28% above 65535 kW. The CKAN API shows license cc-by.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_32bit/scout.20261220_103452_319528.jsonl`).
