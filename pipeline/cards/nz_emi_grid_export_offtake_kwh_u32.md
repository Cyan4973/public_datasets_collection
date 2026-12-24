# NZ Electricity Authority EMI Wholesale Datasets (CC BY 4.0), Metered_data/Grid_export: Half-Hourly Metered Active Energy Taken from the Transmission Grid at Every Grid Exit Point (GXP POC x network x trader rows, Unit_Measure=kWh, Flow_Direction=X, TP1..TP50 integer kWh), Published Row Order then Trading Period, One Monthly File per Sample (every 3rd month 1996-10 to 2026-11), UInt32

- Candidate id: `nz_emi_grid_export_offtake_kwh_u32`
- Width: uint32
- Quantity: Revenue-metered active energy delivered from the national grid into a distribution network or direct-connect load at one grid exit point, per 30-minute trading period, in whole kWh. Values run from 0 to about 290,000 kWh; the largest bulk-supply points (Auckland, Tiwai feeds) sit above the 16-bit range.
- Source: https://www.emi.ea.govt.nz/Wholesale/Datasets/Metered_data/Grid_export
- Resources: https://emidatasets.blob.core.windows.net/publicdata?restype=container&comp=list&prefix=Datasets/Wholesale/Metered_data/Grid_export/, https://emidatasets.blob.core.windows.net/publicdata/Datasets/Wholesale/Metered_data/Grid_export/199610_Grid_export.csv, https://emidatasets.blob.core.windows.net/publicdata/Datasets/Wholesale/Metered_data/Grid_export/202611_Grid_export.csv
- License: CC BY 4.0 (Electricity Authority site-wide copyright licence, as for the accepted nz_emi_metered_reactive_power_net_kvarh_i32)
- License evidence: https://www.ea.govt.nz/copyright-disclaimer-transparency/
- License quote: Unless indicated otherwise for specific items or collections of content ..., this copyright material is licensed for re-use under the Creative Commons Attribution (CC-BY) 4.0 international licence.
- Natural record: One monthly CSV (YYYYMM_Grid_export.csv). Each row is POC x NWK_Code x GENERATION_TYPE x TRADER x trading date, with TP1..TP50 cells. The sample is every non-blank TP cell in stored row order, then TP order. Take every third month (about 121 files) to bound size; the full archive is 362 files and 793 MB.
- Estimated samples: 121
- Estimated primary values: 32,000,000
- Estimated download bytes: 265,000,000
- Estimated primary bytes: 128,000,000
- Decode path: curl the pinned monthly blobs. Python csv.reader skips the header. Keep rows with UNIT_MEASURE=kWh and FLOW_DIRECTION=X. Take columns 8..57 (TP1..TP50), skip blanks, int(float(v)) (reject non-integral or negative values), and pack '<I'. Older files (1996) use bare integers and dd/mm/yyyy dates; newer files use .0000 decimals and ISO dates.
- Novelty kind: new_source
- Measurement type: energy_load_series
- Instrument line: NZ grid exit point (GXP) revenue/reconciliation meters, half-hourly kWh offtake
- Archive collection: emidatasets.blob.core.windows.net/publicdata/Datasets/Wholesale/Metered_data
- Novelty evidence: No recipe, registry or pipeline match for Grid_export (novelty.py --terms Grid_export: none). Reactive_power, the folder the accepted EMI metered recipe uses, is a different file set with a different quantity (signed net kVArh), and it is not near this stream (see probe). At 32 bits energy_load_series has electricity_load_diagrams_uci and energinet_eds_private_consumption_heating_hourly_wh_u32, and neither is among the nearest families.
- Homogeneity: One quantity (offtake active energy, kWh), one flow direction (X), one 30-minute cadence and one metering regime across 1996-2026. GENERATION_TYPE (GN/GG/GD) only labels whether embedded generation sits behind the GXP; every cell is still grid offtake in kWh, and the probed files contained no negatives. Each sample has one scalar series.
- Risks: Upper-byte use is modest: median 2,274-3,161 kWh, only 0.9-1.2% of cells above 65,535 (max 275k-292k), and 21-26% zeros. The judge may call it weakly 32-bit, but u16 cannot hold the honest range. It is a sibling archive folder to the accepted reactive-power recipe and to the unit-generation candidate above, though feature distances to both are large. Daily load curves are smooth. Download is about 265 MB for the every-third-month subset.
- Probe evidence: Container listing: 362 blobs, about 793 MB, 199610..202611. Full 201501 file (1.95 MB): 7,626 rows, 366,048 values, all integral and non-negative, min 0, max 291,767, median 3,161, 20.8% zeros, 0.86% above 65,535, 41,227 distinct values. Full 202506 file (3.48 MB): 342,720 values, max 275,278, median 2,274, 25.5% zeros, 1.18% above 65,535. Range GET of 199610 shows the same TP1..TP50 layout with bare integers. Local Strict v2 fdist pre-screen against 1,559 32-bit families: nearest 0.390 (local tcia_eclipse_rtdose_u32), then 0.419 (nrel_oedi_eagle_hpc_job_wallclock_runtime_s_u32), 0.497, 0.592; mutual fdist to the unit-generation probe 0.615. Only fdist was checked.

Proposed by the autocollect scout on 2026-12-23 (transcript `.data/pipeline/logs/scout_32bit/scout.20261223_194422_733894.jsonl`).
