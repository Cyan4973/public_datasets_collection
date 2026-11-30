# PANGAEA 972062: Autonomous Phase-Sensitive Radio-Echo Sounder (ApRES) on 79°N Glacier, NE Greenland, Site ApRES3 2018-2020: Raw Deramped 200-400 MHz FMCW Chirp Bursts (20 x 40000 samples), Native UInt16 ADC Codes

- Candidate id: `pangaea_79ng_apres3_fmcw_chirp_u16`
- Width: uint16
- Quantity: Deramped (beat-frequency) FMCW ice-penetrating radar signal: 16-bit offset-binary ADC samples of the 1 s, 200-400 MHz chirp mixed with its echo from the firn, englacial layers and the ice-shelf base (volts = code/2^16*2.5-1.25).
- Source: https://doi.pangaea.de/10.1594/PANGAEA.972062
- Resources: https://download.pangaea.de/dataset/972062/files/79NG_ApRES3_2018_2020.zip, https://doi.pangaea.de/10.1594/PANGAEA.972062?format=textfile
- License: CC-BY-4.0
- License evidence: https://doi.pangaea.de/10.1594/PANGAEA.972062?format=textfile
- License quote: License: Creative Commons Attribution 4.0 International (CC-BY-4.0) (URI: https://creativecommons.org/licenses/by/4.0/) ... The dataset consists of raw data from autonomous phase-sensitive radar (ApRES) measurements.
- Natural record: One instrument burst file DATAyyyy-mm-dd-hhmm.DAT: ASCII '*** Burst Header ***' block, then NSubBursts=20 chirps x N_ADC_SAMPLES=40000 uint16 (800,000 values, 1.6 MB), one burst every 6 h.
- Estimated samples: 281
- Estimated primary values: 224,800,000
- Estimated download bytes: 420,000,000
- Estimated primary bytes: 449,600,000
- Decode path: Range-read the zip central directory (EOCD at the tail; 2812 entries, deflate). Pick a pinned evenly spaced subset (for example every 10th burst by timestamp, about 281 files) and curl -r each member's local-header range (about 1.5 MB compressed each), then inflate with zlib (wbits=-15). Parse header lines up to '*** End Header ***' and check Average=0, NSubBursts=20 and N_ADC_SAMPLES=40000. Read 20*40000 little-endian uint16 with array('H') and drop the 2 trailing bytes. Emit one uint16 LE sample per burst.
- Novelty kind: new_modality
- Measurement type: ice_radar_fmcw_deramped_chirp
- Instrument line: bas_ucl_apres
- Archive collection: pangaea.de/awi_79ng_apres
- Novelty evidence: novelty.py --url matches the PANGAEA host only (staging pangaea_egrip_visual_stratigraphy_linescan_u8). The terms ApRES and phase-sensitive have no relevant hits; 'glacier' hits the MALA GPR family. The vocabulary has radargram (MALA impulse GPR int16, SHARAD f32), radar_sounder_raw_echo (SHARAD int8) and fmcw_radar_adc (TI 60 GHz mm-wave IF samples of human motion), but no ground-based ice FMCW deramped chirps. These are 1 s, 200 MHz-bandwidth sweeps sampled at 40 kHz, unsigned offset-binary, with large smooth beat-signal envelopes (codes about 2.5k-46k).
- Homogeneity: One site (ApRES3), one instrument and firmware (SW 102.7), and one config (Triples identical, Attenuator1=16, AFGain=-14, Average=0, 20 chirps x 40000) across the 2018-2020 zip. Validate that the header config is constant per burst and skip any burst that deviates. Do not mix in ApRES3 2017-2018 (2 h interval, possibly other settings), the 100-chirp 2018 campaign, or ApRES4.
- Risks: PANGAEA serves this zip from tape: requests return 503 'loading from tape' with retry-after until staged (it took about 10 min here, then HTTP 206 with Content-Range bytes 0-0/3954445615). download.sh needs a patient retry loop on 503 and may have to re-trigger staging. The full zip is 3.95 GB, so member range-fetching is required to stay bounded. zlsim might find it close to the accepted M3D FMCW int16 ADC family, but the offset-binary uint16, 40 kHz smooth beat signals and very different bandwidth make that unlikely. Iridium/housekeeping header fields vary per burst; they are metadata only.
- Probe evidence: PANGAEA textfile metadata: CC-BY-4.0 and 5 binary zips (2.1-5.8 GB). After tape staging, a 1-byte Range GET returned 206, Content-Range bytes 0-0/3954445615. Tail read: EOCD with 2812 entries, cd offset 3954099754, members DATA2018-09-28-1246.DAT deflate 1,512,338 -> 1,601,030 B. Range-fetched and inflated one member: header Time stamp=2018-09-28 12:46:03, NSubBursts=20, Average=0, N_ADC_SAMPLES=40000, StartFreq=200 MHz, StopFreq=400 MHz. Body 1,600,002 B = 800,001 uint16, range 2573..45905, 25,802 distinct values. xapres loader scales burst_data/2**16*2.5-1.25, confirming the uint16 encoding.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_044817_292795.jsonl`).
