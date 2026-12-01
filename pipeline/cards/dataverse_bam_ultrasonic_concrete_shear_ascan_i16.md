# BAM Low-Frequency Ultrasonic Pulse-Echo NDT of Concrete Step Specimens Pk401, Pk266, Pk050 (Harvard Dataverse, CC0): ACS M2502 Dual-Aperture Shear-Wave DPC Array A-Scans, NI USB-6361/6316 16-bit at 2 MS/s (4000 samples, +/-2000 mV), Native Int16 Codes

- Candidate id: `dataverse_bam_ultrasonic_concrete_shear_ascan_i16`
- Width: int16
- Quantity: Raw ultrasonic pulse-echo A-scan amplitude (16-bit signed DAQ codes, +/-2000 mV full scale) of horizontally polarised shear waves through concrete, 4000 samples at 2 MS/s per grid point on a 10 mm scanner grid
- Source: https://dataverse.harvard.edu/dataset.xhtml?persistentId=doi:10.7910/DVN/0HHJFF
- Resources: https://dataverse.harvard.edu/api/access/datafile/11212955, https://dataverse.harvard.edu/api/access/datafile/6960105, https://dataverse.harvard.edu/api/access/datafile/6960556, https://dataverse.harvard.edu/dataset.xhtml?persistentId=doi:10.7910/DVN/NUU0WZ, https://dataverse.harvard.edu/dataset.xhtml?persistentId=doi:10.7910/DVN/9EID5D
- License: CC0 1.0
- License evidence: https://dataverse.harvard.edu/api/datasets/:persistentId/?persistentId=doi:10.7910/DVN/0HHJFF
- License quote: 'license': {'name': 'CC0 1.0', 'uri': 'http://creativecommons.org/publicdomain/zero/1.0'} (same CC0 1.0 on NUU0WZ and 9EID5D)
- Natural record: One scanner X-line of real measuring points: the 71 non-padded A-scans (4000 samples each) at fixed X, i.e. one contiguous x-slab of the C-order (201,81,4000) volume with the zero-filled padding vectors removed (284,000 values). 187 real X-lines per specimen. A single A-scan (4000 values) is an acceptable alternative if the builder prefers.
- Estimated samples: 561
- Estimated primary values: 159,324,000
- Estimated download bytes: 1,562,976,384
- Estimated primary bytes: 318,648,000
- Decode path: Pure stdlib NPY v1 parser: read the header dict, require descr '<f8', shape (201,81,4000), C order. Each float64 must be integer-valued and within int16 range (assert, no rounding); cast to int16 LE. Drop the documented zero-filled vectors: grid is 187x71 real points starting at 7 cm X and 5 cm Y, padded to 201x81; verify the padding vectors are all zero and the real ones are not. Files: Pk401 Shear_Wave_Rot00 (datafile 11212955), Pk266 Shear_Rot00 (6960105), Pk050 Shear_Rot00 (6960556), 520,992,128 bytes each; x-slabs are contiguous, so byte ranges can skip padded X slabs. Pin sizes and checksums (Dataverse MD5).
- Novelty kind: new_modality
- Measurement type: ultrasonic_ndt_ascan
- Instrument line: BAM automated scanner + ACS M2502 dual-aperture shear-wave DPC transducer array + BAM pulser + NI USB-6361/6316 16-bit DAQ (2 MS/s)
- Archive collection: harvard_dataverse
- Novelty evidence: No ultrasonic NDT material in the corpus. The only ultrasound families are medical (ULMshare plane-wave IQ i16, B-mode u8, fUS f32), and registry/ledger term search shows no pulse-echo or concrete ultrasonic family. The BAM sibling deposits used so far are impact-echo (dataverse_bam_impact_echo_concrete_waveforms_i8: a different technique (mechanical impact, 1 MS/s, 8-bit DSO), different instrument and width). --type ultrasonic_ndt_ascan: 0 matches. Source files are new (UNOH2U/EH4E9G were the impact-echo deposits).
- Homogeneity: Single regime: same BAM scanner, same ACS M2502 shear-wave DPC array, same 16-bit NI DAQ, 2 MS/s, 4000 samples, same +/-2000 mV range (stated for shear on all three deposits), same probe orientation (Rot00), same material class (concrete step specimens with D=16 mm aggregate). Longitudinal-wave data (M2503; Pk401 uses +/-1000 mV) and the polyamide Pk218 deposit are deliberately excluded.
- Risks: 16-bit ADC waveforms have repeatedly failed zlsim as audio-like (vmp250 shear, EPG, squid axon). Here the signal is ~25-100 kHz sampled at 2 MS/s, so heavily oversampled and smooth (sample-to-sample steps ~10-40 codes against amplitudes in the thousands), with a strong early pulse and an exponentially decaying coda, which should help. Published as float64, so the int16 is an exact recovery that must be asserted (probe: 100% integer-valued). Full npy pulls are 1.56 GB (can drop to 2 specimens). The DAQ model is given as USB-6361 on Pk401 vs USB-6316 on Pk266/Pk050 (same family, 16-bit), so note it in the manifest.
- Probe evidence: Dataverse API: 0HHJFF (Pk401, 343 files, 3.62 GB), NUU0WZ (Pk266, 3.70 GB), 9EID5D (Pk050, 3.68 GB), all CC0 1.0. NPY header of 11212743: {'descr': '<f8', 'fortran_order': False, 'shape': (201, 81, 4000)}. Range reads of 131,072 bytes at offset 260,000,128: Pk266 Long_Rot00 (6960133) 16,384 values 100% integer, range -10248..7178, 3,569 distinct, smooth (283, 296, 311, 347, 382, ...); Pk401 Shear_Rot00 (11212955) 100% integer, -4716..4950, 2,300 distinct. One-byte range GET -L on 6960105 returned 206. The descriptions state 'The stored data are 16-bit (signed) integers'. The polyamide Pk218 npy is natively '>i2' (101,61,4000), confirming the native representation.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_173858_603922.jsonl`).
