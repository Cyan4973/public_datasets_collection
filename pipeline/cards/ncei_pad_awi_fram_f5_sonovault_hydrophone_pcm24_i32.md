# AWI FRAM Observatory Mooring F5-17 (Fram Strait, 2016-2017) Develogic Sonovault SV1088 Passive-Acoustic Recorder via the NOAA NCEI Passive Acoustic Archive (CC BY 4.0, PANGAEA.956286): Raw 24-bit 48 kHz Underwater Acoustic Pressure Counts, One Continuous 10-Minute FLAC per Sample, Sign-Extended Int32

- Candidate id: `ncei_pad_awi_fram_f5_sonovault_hydrophone_pcm24_i32`
- Width: int32
- Quantity: Raw underwater sound-pressure ADC counts (genuine 24-bit two's-complement PCM, mono, 48 kHz) from a moored hydrophone in Arctic Fram Strait. The recordings carry marine-mammal vocalisations, sea-ice noise and ambient ocean noise. Each 10-minute file has 28,800,000 samples.
- Source: https://doi.org/10.1594/PANGAEA.956286
- Resources: https://storage.googleapis.com/storage/v1/b/noaa-passive-bioacoustic/o?prefix=fram/audio/fram_f5-17_sv1088/audio/&maxResults=1000, https://storage.googleapis.com/noaa-passive-bioacoustic/fram/audio/fram_f5-17_sv1088/audio/FRAM_F5-17_SV1088_20160724-180938.flac, https://storage.googleapis.com/noaa-passive-bioacoustic/fram/audio/fram_f5-17_sv1088/metadata/ARKF05-17_SV1088_1_1.xml, https://storage.googleapis.com/noaa-passive-bioacoustic/fram/audio/fram_f5-17_sv1088/metadata/FRAM_F5-17_SV1088.json, https://doi.pangaea.de/10.1594/PANGAEA.956286?format=metadata_jsonld
- License: CC-BY-4.0
- License evidence: https://doi.pangaea.de/10.1594/PANGAEA.956286?format=metadata_jsonld
- License quote: PANGAEA JSON-LD for 'Passive acoustic monitoring data recorded by recorder SV1088 at mooring F5-17 in Fram Strait in 2016/2017': "license": "https://creativecommons.org/licenses/by/4.0/". The bucket's deployment metadata XML (ARKF05-17_SV1088_1_1.xml) says: <license dtype="str" field_info="license for data usage">CC-BY 4.0</license>.
- Natural record: One continuous 10-minute recorder FLAC file (48000 Hz, mono, 24 bps, 28,800,000 samples). One file = one sample.
- Estimated samples: 8
- Estimated primary values: 230,400,000
- Estimated download bytes: 414,000,000
- Estimated primary bytes: 921,600,000
- Decode path: download.sh fetches the bucket listing through the GCS JSON API (paged, 51,569 objects) and pins about 8 full-length files spread over Jul 2016 - Jul 2017 (avoid the deployment and recovery days). Fetch with curl -fL -C -, then check the fLaC magic and STREAMINFO. Decode with ffmpeg to s24le, as the accepted ia_open_goldberg recipe does. Python stdlib sign-extends to int32 LE and checks the frame count against STREAMINFO.
- Novelty kind: new_source
- Measurement type: underwater_acoustic_pressure
- Instrument line: Develogic Sonovault SV1088 autonomous 24-bit passive-acoustic recorder (AWI FRAM mooring F5-17, 48 kHz)
- Archive collection: noaa_passive_bioacoustic
- Novelty evidence: No match for 'noaa-passive-bioacoustic/fram', 'fram_f5' or 'PANGAEA.956286' in datasets/, attempts/dataset_status.tsv or pipeline/candidates.tsv. novelty.py --terms sonovault returns nothing. underwater_acoustic_pressure has only the 16-bit noaa_nefsc MARU member. The earlier 32-bit OOI HYDBB hydrophone was screened out as hollow, while this source is measured genuine 24-bit. novelty.py --url crashes on a malformed existing recipe URL, so a manual grep was used.
- Homogeneity: Single recorder, hydrophone, mooring, sample rate, bit depth and calibration across one 12-month deployment. Do not mix in other NCEI deployments: ADEON is x64 (18-bit effective), the JASCO 250 kHz channel is x256, and NPS Glacier Bay has a constant low byte.
- Risks: Cap-bound to about 8 samples of 115 MB each. Possible Strict v2 proximity to the accepted 24-bit piano PCM, BioSemi EEG or infrasound i32 families. The top byte is mostly sign extension (about 18.2 bits used), as in the Goldberg precedent. Metadata warns of possible gain drops or electronic noise in parts of the record. The bucket copy is an NCEI mirror of the PANGAEA CC BY dataset.
- Probe evidence: Listing: 51,569 FLACs, 2.66 TB, 47.8-62.7 MB each. STREAMINFO: 48000/1/24/28,800,000. ffmpeg decode of the first 2 MB (1,134,592 samples): min -146093, max 119874, sd 28837, gcd 1, all 256 low-byte values, 145,867 distinct, 45.3% outside int16. PANGAEA JSON-LD returned the CC BY 4.0 URL.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_32bit/scout.20261216_092809_644598.jsonl`).
