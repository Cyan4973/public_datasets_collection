# Home HAR (gadgadgad, Hugging Face): ESP32-C6 802.11n Wi-Fi Channel State Information, Raw Per-Packet Int8 Subcarrier I/Q (64 subcarriers x I/Q, ~100-200 packets/s), Residential Activity Recordings, Int8

- Candidate id: `hf_homehar_esp32c6_wifi_csi_i8`
- Width: int8
- Quantity: Raw ESP32-C6 CSI: per-packet complex channel frequency response, 64 LLTF subcarriers as 128 signed 8-bit I/Q integers as emitted by the ESP-IDF CSI callback (null/guard subcarriers are structural zeros)
- Source: https://huggingface.co/datasets/gadgadgad/HomeHAR
- Resources: https://huggingface.co/api/datasets/gadgadgad/HomeHAR/tree/main?recursive=1, https://huggingface.co/datasets/gadgadgad/HomeHAR/resolve/main/README.md, https://huggingface.co/datasets/gadgadgad/HomeHAR/resolve/main/data1/eat.csv, https://huggingface.co/datasets/gadgadgad/HomeHAR/resolve/main/data3/work_1.csv, https://github.com/gadm21/WifiSensingESP32HAR
- License: CC BY 4.0
- License evidence: https://huggingface.co/datasets/gadgadgad/HomeHAR/resolve/main/README.md
- License quote: YAML header 'license: cc-by-4.0' and README section '## License: This dataset is released under the [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) license.' (no conflicting non-commercial text, unlike the blocked Wallhack1.8k record)
- Natural record: One CSV recording = one continuous activity session (~16 min, ~100k packets) from one RX ESP32-C6; sample = the concatenated per-packet 128-int8 CSI vectors of that recording in packet order (one recording file). 28 recordings: 7 activities x sessions data1 (Oct 2025), data2 (Oct 2025), data3 (Feb 2026, 2 per activity).
- Estimated samples: 28
- Estimated primary values: 345,600,000
- Estimated download bytes: 2,530,000,000
- Estimated primary bytes: 345,600,000
- Decode path: curl the 28 pinned LFS CSVs (resumable, sizes pinned from the HF tree API). Python csv module: header type,seq,mac,rssi,rate,noise_floor,fft_gain,agc_gain,channel,local_timestamp,sig_len,rx_state,len,first_word,data; keep rows with type==CSI_DATA, len==128 and a data list of exactly 128 ints in [-128,127]; pack with struct '128b'. Optional auxiliary rssi/agc_gain/fft_gain i8 series. Validated parse on 3 MB range slices of two files (99.9% rows valid; the rest were range-cut lines).
- Novelty kind: new_modality
- Measurement type: wifi_csi
- Instrument line: espressif_esp32c6_csi
- Archive collection: huggingface.co/datasets/gadgadgad
- Novelty evidence: Wi-Fi CSI absent from vocabulary and local/downstream corpora; the only prior CSI attempt (zenodo_wallhack18k_esp32_wifi_csi_i8) was blocked solely on conflicting license terms, not on material; this is a different source with a clean CC BY 4.0. novelty.py --url: HF host only (unrelated recipes); terms esp32/csi/wifi match only the blocked Wallhack and Parkes (false 'csi' substring). Feature probe on two ~830 KB int8 slices: nearest local:google_alphaearth_satellite_embeddings_i8 0.081, ascad raw power traces 0.087, others >=0.10 (an independent ESP32 CSI set also probed at >=0.10 from everything).
- Homogeneity: One hardware pair (ESP32-C6 AP TX / STA RX), one room, 20 MHz HT, channel 6, fixed 3 m LoS geometry, same firmware/CSV schema across all 28 files; activity label varies but the measurement process is identical. Do not merge the sibling OfficeLocalization set (different environment) into this family.
- Risks: Download is ~2.53 GB of CSV text for ~346 MB int8 (14% extraction); if over the per-candidate byte cap, take sessions data1+data2 (14 files, ~1.28 GB, ~173 MB primary) as a coherent subset. Small new uploader on HF (no DOI); dataset accompanies an IEEE 2026 paper. Values use only about +/-35 (6-7 bits). About 15-20% structural zeros from null subcarriers. Transmitter MAC is anonymised (1a:00:00:00:00:00); no personal data beyond activity labels.
- Probe evidence: HF API tree lists 28 LFS CSVs 74.8-92.2 MB each (total ~2.53 GB) under data1/ data2/ data3/. Range GETs (3 MB each) of data1/eat.csv and data3/work_1.csv returned well-formed CSI_DATA rows: rssi -56..-62, agc_gain 43-48, len 128, data lists of 128 ints with values -34..32 and -28..27; 6425 and 6526 rows parsed.

Proposed by the autocollect scout on 2026-11-29 (transcript `.data/pipeline/logs/scout_8bit/scout.20261129_232220_928205.jsonl`).
