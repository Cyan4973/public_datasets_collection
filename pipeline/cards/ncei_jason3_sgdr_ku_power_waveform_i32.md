# Jason-3 Poseidon-3B Radar Altimeter S-GDR (GDR-G) 20 Hz Ku-Band Power Waveforms (104 gates per echo), Native Int32 NetCDF4

- Candidate id: `ncei_jason3_sgdr_ku_power_waveform_i32`
- Width: int32
- Quantity: Ku-band (13.575 GHz) radar-altimeter echo power waveform samples: 104 range gates per 20 Hz echo, in counts x1000. The stored int has scale_factor 0.001, units 'count' and _FillValue 2147483647. Variable /data_20/ku/power_waveform, shape (n_20hz, 104).
- Source: https://www.ncei.noaa.gov/data/oceans/jason3/gdr_g/s_gdr/
- Resources: https://www.ncei.noaa.gov/data/oceans/jason3/gdr_g/s_gdr/cycle708/JA3_GPS_2PgP708_001_20260913_012749_20260913_022345.nc, https://www.ncei.noaa.gov/metadata/geoportal/rest/metadata/item/gov.noaa.nodc:Jason3-xGDR/xml
- License: U.S. Government public domain (NOAA NESDIS/NCEI; ISO record carries only a 'Cite as' request and liability disclaimers, no use or access restriction)
- License evidence: https://www.ncei.noaa.gov/metadata/geoportal/rest/metadata/item/gov.noaa.nodc:Jason3-xGDR/xml
- License quote: accessLevel: public ... otherRestrictions Cite as: NOAA/NESDIS Office of Satellite and Product Operations; NOAA/NESDIS Office of Satellite Data Processing and Distribution (2020). Jason-3 Level-2 Operational, Interim and Final Geophysical Data Records (X-GDR) ... Distribution liability: NOAA and NCEI make no warranty ... Use liability: ... Users assume responsibility to determine the usability of these data.
- Natural record: One S-GDR half-orbit pass file: its full Ku power_waveform matrix (about 66,638 echoes x 104 gates, about 6.93 M int32, about 27.7 MB), emitted in source row-major order.
- Estimated samples: 20
- Estimated primary values: 138,600,000
- Estimated download bytes: 650,000,000
- Estimated primary bytes: 554,000,000
- Decode path: Use the stdlib HDF5 reader already in the repo, datasets/cloudnet_lindenberg_chm15k_beta_raw_f32/scripts/h5lite.py: superblock v0, v1 chunk B-tree, deflate-only filter (1, level 6), chunks (22213, 35) with 4-byte elements. Walk root -> data_20 -> ku -> power_waveform, then zlib-decompress each chunk and reassemble the gate-tiled chunks into rows. Probe: in a 4 MB head of a cycle-708 file (zero-padded to the declared EOF), h5lite listed every dataset and attribute. The first chunk at offset 1341050 (396,929 bytes compressed) inflated to exactly 22213x35 int32.
- Novelty kind: new_modality
- Measurement type: radar_altimeter_waveform
- Instrument line: jason3_poseidon3b_ku
- Archive collection: www.ncei.noaa.gov/data/oceans/jason3
- Novelty evidence: No radar-altimeter waveform family exists locally or downstream. novelty.py --terms jason3 jason-3 power_waveform returns nothing. 'altimet' only matches laser altimeters (LOLA, MOLA, OLA) and tide grids. Jason-3 shares only the host www.ncei.noaa.gov with 31 recipes and no path. No 'radar_altimeter_waveform' measurement type is in the vocabulary.
- Homogeneity: One instrument (Poseidon-3B), one band (Ku), one product baseline (GDR-G S-GDR), one variable with fixed 104 gates and a fixed scale. Pick one pass file per cycle at evenly spaced cycles across cycle500..cycle710 (58 cycle dirs, about 254 passes each). Keep the C-band power_waveform out of this series, or make it a separate series (different band and gain regime).
- Risks: Jason-3 is joint NOAA/CNES/EUMETSAT/NASA, but NCEI's record names NOAA NESDIS OSPO as originator and carries no restrictions. Values are an onboard-quantized lattice: in the first chunk 2,391 distinct values in 777k, max 865,101, 12% above 16 bits. Upper bytes are used, but the top byte rarely. Leading gates are zero before the leading edge (about 16% zeros in gates 0-34); this is real echo structure, not fill. Each file is about 32 MB and the waveform is most of it. 20 passes give about 555 MB of output; the builder may take fewer passes if a smaller output is preferred.
- Probe evidence: HTTP listing of gdr_g/s_gdr/ shows cycle500..cycle710 (58 dirs). cycle708 has 254 .nc files. HEAD of pass 001: Content-Length 32488612, Accept-Ranges bytes. A 4 MB range GET plus h5lite walk gives /data_20/ku/power_waveform shape (66638,104), datatype class-0 fixed-point 4-byte signed, attrs scale_factor 0.001, units count, _FillValue 2147483647, long_name 'Ku band waveform samples'. The first chunk inflates to 777,455 int32. Sample row: 0 x27, then 1023, 1022, 1022, 3063, 10218, 39792, 82633, 103045 (leading edge).

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_084644_996848.jsonl`).
