# PhysioNet SGAMP: Squid (Loligo pealei) Giant-Axon Intracellular Membrane-Potential Recordings Under Stochastic and Pulse Current Stimulation, DATAQ Capture at 125 kHz, Native WFDB Int16 Codes (raw/)

- Candidate id: `physionet_sgamp_squid_axon_vm_i16`
- Width: int16
- Quantity: Intracellular membrane potential of an isolated squid giant axon under current clamp (action potentials and subthreshold responses)
- Source: https://physionet.org/content/sgamp/1.0.0/
- Resources: https://physionet.org/files/sgamp/1.0.0/RECORDS, https://physionet.org/files/sgamp/1.0.0/raw/a1t01.hea, https://physionet.org/files/sgamp/1.0.0/raw/a1t01.dat, https://physionet.org/files/sgamp/1.0.0/SHA256SUMS.txt
- License: ODC-By-1.0
- License evidence: https://physionet.org/content/sgamp/1.0.0/
- License quote: License (for files): Open Data Commons Attribution License v1.0
- Natural record: The Vmembrane channel of one trial aXtY: 1-D int16 series of ~1.4 M samples at 125 kHz. Istim is excluded.
- Estimated samples: 85
- Estimated primary values: 118,000,000
- Estimated download bytes: 473,000,000
- Estimated primary bytes: 236,000,000
- Decode path: Parse the raw/ WFDB .hea (2 signals, 125000 Hz, format 16), read the interleaved int16 with array('h'), and take [0::2]. Pure stdlib.
- Novelty kind: new_source
- Measurement type: intracellular_ephys
- Instrument line: dataq_squid_giant_axon_current_clamp_125khz
- Archive collection: physionet.org
- Novelty evidence: No sgamp match in any layer. intracellular_ephys exists only at 32 bits (dandi patch-seq f32). The yiqibu i16 family records voltage-clamp current, not potential.
- Homogeneity: All 170 trials (8 axons) share 2 signals at 125 kHz and the same DATAQ capture. Per-record gains vary 54-fold (42k to 2.28M codes per V), so spiking and subthreshold trials sit on different lattices. A pinned subset (e.g. stochastic-PSC trials only, per Recording-Info.ods) is advised.
- Risks: (1) Per-trial rescaling, with possible flat trials at very large gains. (2) Mixed stimulus regimes. (3) Noise-dominated deltas, so there is a risk of compression-equivalence with audio or ephys i16 families. This is the weakest of the four.
- Probe evidence: Content page: ODC-By 1.0, 901.7 MB. The description says raw/ holds the original DATAQ-captured values. All 170 headers were fetched: every one is '2 125000 N', total 236.3 M samples per channel. A 40 KB range GET decoded Vm with 2,349 distinct values per 10k samples and dominant deltas of ±107, 68, 78.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_160837_102470.jsonl`).
