# LRO Mini-RF X-Band Baseline Hybrid-Polarity SAR Level-1 CDR Strips: Calibrated |H|², |V|², Re(HV*) and Im(HV*) Cross-Product Bands (Sample-Interleaved), Native Float32

- Candidate id: `nasa_pds_lro_minirf_xband_l1_polarimetric_f32`
- Width: float32
- Quantity: Calibrated ground-range-detected hybrid-polarity (circular transmit, linear H/V receive) lunar SAR cross-products: H-receive intensity, V-receive intensity, and real and imaginary cross-power, the Stokes-vector building blocks. X-band (7.14 GHz) baseline mode, 4 PC_REAL bands, sample-interleaved as stored.
- Source: https://pds-geosciences.wustl.edu/missions/lro/mrf.htm
- Resources: https://pds-geosciences.wustl.edu/lro/lro-l-mrflro-4-cdr-v1/, https://pds-geosciences.wustl.edu/lro/lro-l-mrflro-4-cdr-v1/lromrf_0005/data/sar/06700_06799/level1/lxb_06779_1cd_xiu_87n050_v1.img
- License: LicenseRef-NASA-SMD-Open-Data
- License evidence: https://science.nasa.gov/researchers/science-data/science-information-policy/
- License quote: NASA holds this information, including publications, data, and software, as a public trust ... information produced from SMD-funded scientific research activities be made publicly available. (Same basis as the accepted same-host nasa_pds_lola_rdr_spot_radius_range_i32, grail and mola recipes.)
- Natural record: One Mini-RF Level-1 CDR strip (one orbit pass .IMG with detached PDS3 .LBL): LINES x LINE_SAMPLES x 4 bands, PC_REAL 32-bit, kept in native sample-interleaved order.
- Estimated samples: 200
- Estimated primary values: 215,000,000
- Estimated download bytes: 870,000,000
- Estimated primary bytes: 860,000,000
- Decode path: Read LINES, LINE_SAMPLES, BANDS=4, SAMPLE_TYPE=PC_REAL and BAND_STORAGE_TYPE=SAMPLE_INTERLEAVED from the .lbl. The .IMG is a headerless raw little-endian float32 raster (file size = LINES*LINE_SAMPLES*16), so it is copied as typed values after a size and finiteness check. Builders may instead de-interleave into per-band series (|H|², |V|², Re, Im), all of which passed the pre-screen.
- Novelty kind: new_modality
- Measurement type: sar_hybrid_polarimetric_crosspower
- Instrument line: LRO Mini-RF hybrid-polarity SAR (X-band baseline)
- Archive collection: pds_geosciences_lro_minirf
- Novelty evidence: novelty.py --url on the lro-l-mrflro-4-cdr-v1 tree and --terms mini-rf mrflro hybrid-polarity: same host only (15 other PDS Geosciences recipes, none Mini-RF). No term, registry, ledger or downstream matches. --type/--archive: 0 and 0. Existing SAR families are Umbra SICD complex I/Q f32 and u8 sigma0 (Magellan, Cassini), not hybrid-pol cross-products. zlsim feature pre-screen on a full 3.43 MB X-band strip (lxb_06779): interleaved record nearest local desi_coadd_z_flux 0.0708. Per band: |H|² 0.0617 (aomic_cortical_thickness), |V|² 0.0697, Re(HV*) 0.0536, Im(HV*) 0.0692. An S-band baseline strip H band scored 0.0843.
- Homogeneity: Restrict to the 'lxb_' prefix (X-band, BASELINE_X mode, 1cd_xiu products): 953 strips. Exclude S-band baseline 'lsb_' (only 90 strips, a different frequency), S-band zoom 'lsz_'/xku (2.3 GB per strip, over cap) and the rare xgu/xhu/xju modes. The same instrument, calibration pipeline (FOCUS) and units hold across volumes lromrf_0001-0005. Select about 200 strips evenly spaced over orbit number, under a size budget.
- Risks: Modest novelty margin: 0.054-0.071 is OK but not STRONG, and the compression axis is untested. The cross-power bands are near-zero-centred and speckled. Zero padding share was 2% on X-band (29% in an S-band commissioning strip, which is excluded). Strip sizes vary from 2.9 to 22.8 MB (median ~4 MB). The PDS Geosciences listing is slow at times. The 'center frequency' label unit typo (<GHz> for MHz values) is harmless.
- Probe evidence: Directory listings were walked over 65 orbit directories in volumes 0001-0005. 8,147 Level-1 products were catalogued, including 1,043 xiu (953 lxb + 90 lsb). Labels were read: RECORD_BYTES = LINE_SAMPLES*16, 4 bands PC_REAL, BAND_NAME ("H RECEIVE INTENSITY","V RECEIVE INTENSITY","CROSS POWER INTENSITY (REAL)",...), INSTRUMENT_MODE_ID BASELINE_X at 7140 MHz. HEAD sizes of 11 sampled lxb strips ranged from 2,950,272 to 22,764,560 B. One full 3.43 MB strip and a 2.1 MB range of an S-band strip were fetched and decoded: H intensity 3.3e-4 to 1.50, cross-power real -0.127 to 0.549.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_115442_938264.jsonl`).
