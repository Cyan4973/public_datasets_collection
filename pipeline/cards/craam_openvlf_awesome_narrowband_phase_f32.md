# CRAAM Open VLF (AWS Open Data, 'no restrictions'): Stanford AWESOME VLF Receiver Narrowband Transmitter Phase (MSK-demodulated, 1 Hz, degrees wrapped to +/-180) from the CRAAM Brazil B1 Station, One Transmitter-Channel-Day MAT File per Sample, Native Float32

- Candidate id: `craam_openvlf_awesome_narrowband_phase_f32`
- Width: float32
- Quantity: Received carrier phase, in degrees, of navy VLF transmitters (NAA 24.0 kHz, NAU, NLK, NPM, NWC, NLM, HWV) as tracked by an AWESOME narrowband receiver at 1 sample/s. Full-precision float32 wrapped to [-180, 180]. It holds slow diurnal ionospheric (D-region) drift, solar-flare excursions and wrap discontinuities.
- Source: https://registry.opendata.aws/craam-open-vlf/
- Resources: https://craam-files-bucket.s3.sa-east-1.amazonaws.com/?list-type=2&prefix=2012/03/01/narrowband/B1/, https://craam-files-bucket.s3.sa-east-1.amazonaws.com/2012/03/01/narrowband/B1/B1120301000500NAA_006B.mat, https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/craam-open-vlf.yaml, https://open-vlf.web.app
- License: No restrictions (public, unrestricted use per AWS Open Data registry entry; LicenseRef-CRAAM-OpenVLF-NoRestrictions)
- License evidence: https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/craam-open-vlf.yaml
- License quote: License: "There are no restrictions on the use of this data." (Description: '...to provide public and free access for researchers, students, and the interested public to VLF (Very Low Frequency) data from CRAAM's antenna systems.')
- Natural record: One narrowband phase file <ST><YYMMDDhhmmss><CALL>_<chan>B.mat: MATLAB Level-4 MAT with the 'data' variable of 85,800 float32 values (about 23.8 h at 1 Hz from 00:05 UT), is_amp=0. The paired ...A.mat file is amplitude and is excluded.
- Estimated samples: 400
- Estimated primary values: 34,320,000
- Estimated download bytes: 141,000,000
- Estimated primary bytes: 137,280,000
- Decode path: Pure-stdlib MAT v4 walk: repeat a 20-byte '<5i' header (type, mrows, ncols, imagf, namlen), then the name, then the data. For data, P=(type%100)//10 gives the element type (P=1 is float32 '<f'). Keep the variable named 'data' (type 10, ncols 1). Require is_amp==0, is_msk/Fs==1 and mrows==85800 (or filter on file size 352,232-352,236 B to keep full days). Emit raw little-endian float32 bytes unchanged. Validated on the probe file: 'Fs' int32 1, 'Fc' int32 24000, 'call_sign' 'NAA', 'is_amp' 0, data 85,799-85,800 values.
- Novelty kind: new_modality
- Measurement type: vlf_narrowband_transmitter_phase
- Instrument line: Stanford AWESOME VLF receiver, narrowband MSK phase tracking at 1 Hz (CRAAM station B1, Brazil)
- Archive collection: aws_open_data_craam_open_vlf
- Novelty evidence: `novelty.py --terms VLF narrowband AWESOME SAVNET`: no recipe, registry, ledger, downstream or downstream_registry match. The only hit is 'narrowband' in umbra SAR SLC, which is unrelated. `--type vlf_narrowband_phase --archive aws_open_data_craam_open_vlf`: 0 and 0. The vocabulary has hf_doppler (HamSCI Grape), rf_iq_baseband and rf_signal_strength, but no VLF transmitter phase/amplitude tracking. The craam-files-bucket is used by no recipe.
- Homogeneity: One receiver line (AWESOME narrowband, 1 Hz), one quantity (phase in degrees, wrapped) and one dtype. Restrict to station B1 (Brazil) and full-day files. The Ferraz Antarctic station FE has a similar file count and could be a separate family or left out. Transmitters differ in path, but the unit, scale and process are the same. Exclude the A (amplitude) files, which are a different quantity in uncalibrated dB-like units.
- Risks: Strict v2: 1 Hz phase is a noisy float32 random walk with wraps. It may land near existing noisy f32 families, as the Cloudnet RPG spectra did. The wrap sawtooth and uniform-phase noise during transmitter-off periods are its best hope of distinctness. The license is a plain 'no restrictions' statement in the AWS registry, not a named license; the project site open-vlf.web.app is a JS app and could not be text-checked. Short or partial files exist (e.g., NPM 114 KB, 35 KB, and 0-byte 2022 files) and should be filtered by size. The SAVNET FITS files in the same bucket are 0.01-lattice values, which makes them i16-codable, so they are not proposed.
- Probe evidence: 2026-12-20: anonymous ListObjectsV2 on craam-files-bucket (sa-east-1) shows year prefixes 2006-2015, 2022, plus odd 2020xx prefixes. Example day 2012/03/01 has broadband/CAS FITS and narrowband/B1 *A.mat/*B.mat at 352,232-352,236 B. In the first 1000 keys of each June (2007, 2009, 2011, 2013, 2015) there are 182-380 full-size phase files (B1 77-209, FE 72-175), so thousands exist overall. Downloaded two 352 KB probe files (NAA_006A/B): MAT v4, VERSION 2005.1116, station 'Brazil 1...', adc 'NI PCI-6...', Fs=1, Fc=24000, is_msk=1. B file: is_amp=0, 85,799 values from -179.9987 to 179.99997, 85,535 distinct, f16 round-trip fraction 8e-5, so these are genuine full-mantissa float32. A file: amplitude 6.24-83.5.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_32bit/scout.20261220_051013_596853.jsonl`).
