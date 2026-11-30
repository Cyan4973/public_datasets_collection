# CIRAD Dataverse 5X2RPG: Raw Electrical Penetration Graph (EPG) Recordings of Sugarcane Aphid (Melanaphis sacchari) Stylet Feeding on Sugarcane, Giga-8 DC Amplifier + NI-DAQ 16-bit at 100 Hz, Native ADC Codes as Int16

- Candidate id: `cirad_epg_aphid_sugarcane_voltage_i16`
- Width: int16
- Quantity: EPG voltage across the aphid-plant circuit (Giga-8 DC-EPG, 100 Hz, 16-bit A/D). Waveform patterns encode stylet pathway, salivation and phloem/xylem ingestion. Stored as integer A/D codes on the exact 5/32768 V lattice of the published volt values.
- Source: https://dataverse.cirad.fr/dataset.xhtml?persistentId=doi:10.18167/DVN1/5X2RPG
- Resources: https://dataverse.cirad.fr/api/datasets/:persistentId/?persistentId=doi:10.18167/DVN1/5X2RPG, https://dataverse.cirad.fr/api/access/datafile/28738, https://dataverse.cirad.fr/api/access/datafile/28704
- License: CC BY 4.0
- License evidence: https://dataverse.cirad.fr/api/datasets/:persistentId/?persistentId=doi:10.18167/DVN1/5X2RPG
- License quote: Dataverse latestVersion license: {'name': 'CC BY 4.0', 'uri': 'http://creativecommons.org/licenses/by/4.0'}
- Natural record: One 8-hour continuous EPG recording of one individual aphid on one sugarcane plantlet (one *_CONV.txt file, ~2.9 M samples at 100 Hz).
- Estimated samples: 20
- Estimated primary values: 57,600,000
- Estimated download bytes: 1,010,000,000
- Estimated primary bytes: 115,200,000
- Decode path: Single-column plain-text volt values with mixed CR/CRLF line endings, so use str.splitlines(). Each value v is an exact binary fraction; code = v*32768/5 must be an integer, checked with exact Fraction/float arithmetic (gcd of v*32768 was 5 in the probe). Reject files off the lattice or with |code| >32767. Write little-endian int16. Pin per-file size and the Dataverse MD5 from the dataset JSON. Suggested subset: the first 20 of the 30 *_CONV.txt files by name. Skip the 3 *_BRUT.txt files and the unsuffixed MANIP1JUILLET_C1.txt for naming homogeneity, although the probe showed they sit on the same lattice.
- Novelty kind: new_modality
- Measurement type: insect_epg_waveform
- Instrument line: Wageningen Giga-8 DC-EPG amplifier + NI DAQPad-6016 (EPG-SOFT, CIRAD)
- Archive collection: cirad_dataverse
- Novelty evidence: novelty.py --url (CIRAD 5X2RPG) --terms aphid 'penetration graph' sugarcane: no URL, recipe, registry, ledger or downstream matches. --type insect_epg_waveform --archive cirad_dataverse: 0 / 0. No EPG or insect-plant electrophysiology appears anywhere in the vocabulary. This is an agricultural-entomology bioelectrical signal: a DC baseline with long quasi-stationary phases, step changes at stylet events and slow periodic waveforms, distinct from ECG/EEG/EMG and the plant-free biopotentials in the corpus.
- Homogeneity: Single lab, single rig (Giga-8 DC amplifier, NI DAQPad-6016, EPG-SOFT), same 100 Hz rate, same 8 h protocol, same insect species and plant genus. Both cultivars (R 365 resistant, MQ 76/53 susceptible) are the same measurement regime. All probed files (CONV, BRUT, unsuffixed) share the identical 5/32768 V code lattice. Per-file DC offsets differ (e.g. ~-0.01 V vs ~0.69 V), which is natural for DC-EPG.
- Risks: (1) The source publishes volts as text, not integers. Recovering int16 codes depends on the exact lattice. The judge may see this as a derived representation. Mitigation: the inverse is exact and lossless and matches the documented 16-bit ADC, and f16 cannot hold these values losslessly, so i16 is the honest 16-bit form. (2) The README says ±10 V/16-bit, but the observed lattice step is 5/32768 V (1.526e-4 V), i.e. ±5 V full scale or a /2 conversion. The builder must verify |code| ≤32767 in every file and document the step. (3) Download is about 50 MB of text per 5.8 MB of int16 output (~1 GB for 20 files). (4) Only 34 recordings exist (20-30 taken). (5) Delta statistics look noisy: mean |Δ| ~188 codes in a non-probing segment.
- Probe evidence: Dataset JSON 200: 34 recording files, 1.685 GB total, sizes 48.7-67.2 MB, plus readme.txt (4 KB, read in full; it gives 100 Hz, 16-bit, Giga-8, NI-DAQ Pad 6016A, 8 h per aphid). One-byte range GET on datafile 28738 returned 206. A 2 MB mid-file range of 28738 parsed to 105,853 values: 0 off-lattice, codes -750..260, 180 distinct, gcd 5 on the 1/32768 grid. Heads of BRUT 28723 and unsuffixed 28725 (values ~0.69 V → code 22660/5=4532) sit on the same lattice.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_021256_682690.jsonl`).
