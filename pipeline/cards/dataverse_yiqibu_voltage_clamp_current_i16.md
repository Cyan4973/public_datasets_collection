# Harvard Dataverse YIQIBU (AHA SDG, CC0): Whole-Cell Voltage-Clamp Membrane-Current Recordings, Gap-Free Axon ABF 1.8x at 10 kHz (GABA-A Pharmacology: con/bic/thip/cno/washout), Native Int16 ADC Codes

- Candidate id: `dataverse_yiqibu_voltage_clamp_current_i16`
- Width: int16
- Quantity: Whole-cell patch-clamp membrane current (Im_primary, pA) recorded in voltage clamp, gap-free 10 kHz, stored as native signed 16-bit Digidata ADC codes (scale via ABF header gain fields); tonic/phasic GABA-A currents and sIPSC events under drug application
- Source: https://dataverse.harvard.edu/dataset.xhtml?persistentId=doi:10.7910/DVN/YIQIBU
- Resources: https://dataverse.harvard.edu/api/datasets/:persistentId/?persistentId=doi:10.7910/DVN/YIQIBU, https://dataverse.harvard.edu/api/access/datafile/10055156, https://dataverse.harvard.edu/api/access/datafile/10055434
- License: CC0-1.0
- License evidence: https://dataverse.harvard.edu/api/datasets/:persistentId/?persistentId=doi:10.7910/DVN/YIQIBU
- License quote: latestVersion.license: {'name': 'CC0 1.0', 'uri': 'http://creativecommons.org/publicdomain/zero/1.0', 'rightsIdentifier': 'CC0-1.0'}
- Natural record: One ABF file = one gap-free whole-cell voltage-clamp recording (~120 s, single ADC channel Im_primary, ~1.2M int16 samples, ~2.4 MB). Natural boundary is the file; no tiling.
- Estimated samples: 250
- Estimated primary values: 300,000,000
- Estimated download bytes: 713,000,000
- Estimated primary bytes: 600,000,000
- Decode path: curl -L each /api/access/datafile/<id> (303 -> public S3 presigned; Range supported; per-file md5 in dataset JSON). Pure stdlib: ABF1 header (signature 'ABF ', fFileVersionNumber float @4 = 1.83/1.84), nOperationMode int16 @8 (=3 gap-free), lActualAcqLength int32 @10, lDataSectionPtr int32 @40 (x512 bytes), nDataFormat int16 @100 (=0 int16), nADCNumChannels int16 @120 (=1), fADCSampleInterval float @122 (=100.0 us), sADCChannelName @442 (10 bytes, 'Im_primary'), sADCUnits @602 (8 bytes, 'pA'). Data = struct.unpack('<%dh' % acqlen) at the data pointer. Filter files by header (ABF1, opmode 3, 1 ch, 100 us, units pA, name startswith Im_prim) and filename pattern '<date>-<cell>-<condition>.abf'; skip ABF2 auto-named '2015_xx_xx_000N.abf' files (different protocols).
- Novelty kind: new_quantity
- Measurement type: voltage_clamp_membrane_current
- Instrument line: axon_pclamp_abf1_whole_cell_voltage_clamp
- Archive collection: harvard_dataverse_yiqibu
- Novelty evidence: novelty.py --url: only same-host-root match (dataverse_lcls_mec_ti_shock_visar_streak_u16, unrelated); no registry/pipeline rows for YIQIBU or ABF. Only intracellular family in corpus is dandi_000020_patchseq_current_clamp_f32 (32-bit, current-clamp membrane VOLTAGE, episodic 50 kHz sweeps). This is voltage-clamp membrane CURRENT, gap-free, native int16, at 16-bit where no intracellular family exists. Read-only zlsim feature probe (zlsim.family_features + percentile_distance vs 423-entry 16-bit library) on one decoded file: nearest 0.0917 downstream:census_pums_person_weight_u16, 0.0935 em2040 seabed backscatter, 0.0975 chbmit EEG; well above the 0.05 redundancy distance.
- Homogeneity: Restrict to ABF1 gap-free single-channel Im_primary/pA/10 kHz files (in a random 48-file header survey: 17 match exactly; 4 others carry a 'mV' units label on Im_primary and must be excluded; 2 are 5 kHz Vm/Im_CRB variants to exclude; 24 are ABF2 auto-named files with other protocols to exclude). 296 named files are 2.3-2.5 MB (713 MB); expect ~240 to pass the header filter. Same rig/amplifier channel, same sampling and units; per-file gain telegraphs may differ but codes are the native ADC lattice. Do not mix ABF2 episodic files.
- Risks: Dataset description is minimal ('Data on Two manuscripts', subject 'Medicine, Health and Life Sciences'); species not stated. Condition names (CNO/DREADD, THIP, bicuculline, kynurenate, on-cell) imply rodent brain-slice electrophysiology, not human. Builder should confirm via any paper/README in the file list. Some files are mislabeled 'mV' on the Im channel; exclude rather than guess. Dataverse S3 presigned redirect must be followed with -L. Signal includes drug-induced holding-current shifts, which is genuine content.
- Probe evidence: Dataverse dataset API: 1378 files, 930 .abf totalling 9.29 GB, version 1 released 2024-04-19, CC0 1.0. Range GET on datafile 10055156 -> 206 via dvn-cloud-iqss.s3.amazonaws.com. Downloaded one 2.4 MB file (100115-1-bic.abf): ABF 1.84, opmode 3, acqlen 1,200,316, 1 channel, 100 us, dataformat 0, channel 'Im_primary' units 'pA'; int16 range -3014..690, 961 distinct codes; values like -554,-540,-576 (holding current with noise). Header range probes of 48 random files summarized under homogeneity_notes.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261129_233111_142845.jsonl`).
