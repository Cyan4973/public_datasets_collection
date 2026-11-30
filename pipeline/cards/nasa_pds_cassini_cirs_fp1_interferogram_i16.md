# Cassini CIRS (Composite Infrared Spectrometer) Focal-Plane-1 Far-Infrared Raw Fourier-Transform Interferograms (TSDR UNCALIBR IFGM, ~2780-3000 points), Native Int16

- Candidate id: `nasa_pds_cassini_cirs_fp1_interferogram_i16`
- Width: int16
- Quantity: Raw far-infrared (10-600 cm-1) Michelson Fourier-transform interferogram samples from the Cassini CIRS FP1 thermopile detector, in signed 16-bit ADC units. Each interferogram is symmetric around a sharp centerburst (observed range about -8740..+2830 on Saturn) with low-amplitude wings.
- Source: https://atmos.nmsu.edu/PDS/data/cocirs_1311/DATA/TSDR/UNCALIBR/
- Resources: https://atmos.nmsu.edu/PDS/data/, https://atmos.nmsu.edu/PDS/data/cocirs_1311/DATA/TSDR/UNCALIBR/IFGM.FMT, https://atmos.nmsu.edu/PDS/data/cocirs_1311/DATA/TSDR/UNCALIBR/IFGM13110112.DAT, https://atmos.nmsu.edu/PDS/data/cocirs_1311/DATA/TSDR/UNCALIBR/IFGM13110112.VAR, https://atmos.nmsu.edu/PDS/data/cocirs_1311/DATA/TSDR/TSDRINFO.TXT, https://pds-rings.seti.org/cassini/cirs/TUTORIAL.TXT
- License: NASA PDS public archive (NASA SMD open science-information policy); no use restriction on the volume
- License evidence: https://science.nasa.gov/researchers/science-data/science-information-policy/
- License quote: It is Science Mission Directorate (SMD) policy, consistent with NASA and Federal policies, that information produced from SMD-funded scientific research activities be made publicly available.
- Natural record: One CIRS IFGM PDS table product (a 4-hour Vanilla .DAT/.VAR pair, data set CO-S-CIRS-2/3/4-TSDR-V4.0). Keep only the FP1 rows (DET = 0); each row is one interferogram of NPTS int16 points (2773-2999 at full resolution, with a few short low-resolution scans). Recommended sample: one product's FP1 interferograms, emitted as a ragged per-product series with an auxiliary NPTS/SCET index. A per-interferogram sample (~2.8k values, above the 1,000-value median floor) is the fallback if the judge prefers it. The builder may restrict to NPTS >= 2000 so the spectral-resolution regime stays uniform.
- Estimated samples: 150
- Estimated primary values: 75,000,000
- Estimated download bytes: 160,000,000
- Estimated primary bytes: 150,000,000
- Decode path: Fetch the IFGM*.DAT index (fixed 11-byte LE rows: SCET u32, DET i8, NPTS i16, byte pointer u32 into the .VAR file). Each VAR record is a VAX variable-length record: a 2-byte LE length word (= 2*NPTS), then NPTS LE int16 values, then a trailing length word. Data starts at pointer+2. Checked on IFGM13110112: DET 0 NPTS 2779, pointer 0, length word 5558, values -8740..2819. The next pointer, 5562, confirms the record stride of 4+2*NPTS. atmos.nmsu.edu (Apache) returns 206 multipart/byteranges, so download.sh can range-fetch only FP1 records with one multi-range curl per VAR file. FP1 is only ~11% of VAR bytes; whole-VAR download (~1 GB for the same output) is the alternative. Pure stdlib struct.
- Novelty kind: new_modality
- Measurement type: ftir_interferogram
- Instrument line: cassini_cirs_fp1_thermopile
- Archive collection: nasa_pds_atmospheres_cocirs
- Novelty evidence: novelty.py --url on the UNCALIBR path: no CIRS recipe anywhere. The only URL hit is the host-level InSight APSS f32 recipe, a different instrument and directory. Term 'interferogram' matches only the LiCSAR InSAR phase raster (f32), and 'FTIR' only the AfSIS absorbance spectra (f32, already Fourier-transformed). No raw Fourier-transform-spectrometer interferogram exists in local, staging, ledger or downstream at any width. --type ftir_interferogram returns 0 members, as does archive nasa_pds_atmospheres. The registry has no CIRS entries.
- Homogeneity: One instrument (Cassini CIRS), one detector (FP1 far-IR thermopile, DET=0), one data set version (TSDR V4.0), and one ADC unit (raw int16 counts, no calibration). FP3 (DET 1-10) and FP4 (DET 31-40) HgCdTe arrays have different amplitude regimes (about +/-900 and +/-480) and are excluded. Optionally filter to the full-resolution NPTS cluster (~2770-3000).
- Risks: Mission phase or target changes the centerburst amplitude (Saturn vs Titan vs deep space), but the generating process is the same. The ragged per-product layout needs an auxiliary NPTS index. Tens of multi-range requests per VAR file must be parsed (multipart boundaries); the fallback is whole-VAR download at ~8x the bytes. The 8 Hz clock-tick interference spikes are part of the raw signal. Zenodo-style 403 throttling was NOT observed on atmos.nmsu.edu.
- Probe evidence: Directory listing of the atmos.nmsu.edu PDS data root shows cocirs_0010 ... cocirs_1501 (about 130 monthly volumes). cocirs_1311 UNCALIBR lists IFGM .DAT/.LBL/.VAR files (VAR 16 KB-12 MB). Fetched IFGM.FMT (VAR_ITEM_BYTES = 2, LSB_INTEGER, VAX_VARIABLE_LENGTH) and IFGM13110108.LBL. Fetched IFGM13110112.DAT (2365 rows: DET 0 = 215 rows, NPTS ~2783) and a 64 KB range of its VAR, decoding FP1 = -8740..2819 and FP3 = -796..944. cocirs_0607 IFGM06070108.DAT: 156 of 1716 rows are FP1, NPTS 2778/2999. HEAD with -r 0-1,5000-5001 returned 206 multipart/byteranges.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_084321_404694.jsonl`).
