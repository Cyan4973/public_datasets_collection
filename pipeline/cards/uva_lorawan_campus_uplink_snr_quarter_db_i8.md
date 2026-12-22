# Long-Term LoRaWAN Communication Metadata from an Urban Deployment (UVA Dataverse doi:10.18130/V3/RFTICK, CC BY 4.0; 10 Linovision S500 sensors, 3 Cisco IXM-LPWA-900 SX1301-class gateways, Feb 2024 to Jun 2025): Per-Uplink Gateway-Reported LoRa Packet SNR as Native Semtech Quarter-dB Codes (SNR x 4, observed -60..60, i.e. -15.0..+15.0 dB in 0.25 dB steps), Reception Order, One Sensor-Gateway Link Record (>=1000 uplinks) per Sample, Int8

- Candidate id: `uva_lorawan_campus_uplink_snr_quarter_db_i8`
- Width: int8
- Quantity: Signal-to-noise ratio of each received LoRaWAN uplink packet, as reported by the gateway concentrator. Semtech SX130x packet status holds it as a signed 8-bit value in 0.25 dB units; the source publishes it as float dB on the exact 0.25 dB lattice. The code is SNR*4.
- Source: https://dataverse.lib.virginia.edu/dataset.xhtml?persistentId=doi:10.18130/V3/RFTICK
- Resources: https://dataverse.lib.virginia.edu/api/datasets/:persistentId/?persistentId=doi:10.18130/V3/RFTICK, https://dataverse.lib.virginia.edu/api/access/datafile/102378, https://dataverse.lib.virginia.edu/api/access/datafile/102381, https://dataverse.lib.virginia.edu/api/access/datafile/102383, https://dataverse.lib.virginia.edu/api/access/datafile/102390
- License: CC BY 4.0
- License evidence: https://dataverse.lib.virginia.edu/api/datasets/:persistentId/?persistentId=doi:10.18130/V3/RFTICK
- License quote: latestVersion.license = {'name': 'CC BY 4.0', 'uri': 'http://creativecommons.org/licenses/by/4.0'} (dataset-level license covering all 35 files)
- Natural record: One sensor-gateway link: every uplink from one sensor received by one gateway over the 16-month deployment, in timestamp order (one sensorXX_gatewayY.parquet). Keep the 24 links with >=1000 SNR values. The other 6 links have 24-991 uplinks each.
- Estimated samples: 24
- Estimated primary values: 1,964,004
- Estimated download bytes: 62,000,000
- Estimated primary bytes: 1,964,004
- Decode path: curl the per-pair parquet files (or only the 21.9 MB combined file split by Sensor/Gateway Alias). The parquet is parquet-cpp-arrow 11.0.0: codec 1 SNAPPY, RLE_DICTIONARY encoding, 'SNR (dB)' is an optional DOUBLE leaf, flat schema. Reuse datasets/hf_jat_babyai_bosslevel_symbolic_object_grid_u8/scripts/minipq.py (snappy, thrift footer, RLE-hybrid; read_footer/describe already run on sensor08_gatewayC.parquet). Add a PLAIN-DOUBLE dictionary page decode via struct '<d'. Drop null SNR rows. Assert every value*4 is an exact integer in [-128,127], then emit int8 in Timestamp order.
- Novelty kind: new_quantity
- Measurement type: radio_link_snr
- Instrument line: Semtech SX1301-class LoRaWAN gateway concentrator (Cisco IXM-LPWA-900-16-K9) receiving Linovision S500 LoRaWAN sensors
- Archive collection: uva_libra_dataverse
- Novelty evidence: novelty.py on the Dataverse host gives no URL matches. --terms lorawan/snr match only unrelated recipes (Jammertest GSV C/N0 u8 is GNSS carrier-to-noise density, a different instrument and lattice). --type radio_link_snr returns 0 and --archive uva_libra_dataverse returns 0. The vocabulary has rf_signal_strength (CML RSL i8, LoRa 2.4 GHz RSSI i8) but no packet-SNR family at any width.
- Homogeneity: One quantity (gateway packet SNR), one 0.25 dB lattice, one deployment with the same sensor models, gateway family and network server over the same 16 months. Links differ only in geometry: some saturate at the +15 dB report cap, weak links sit at -15..+3 dB. That is the natural spread of one process. Ship one series; do not bundle RSSI, SF or frequency.
- Risks: Strict v2 might still call it a clone of the CML RSL or LoRa-RSSI i8 families, though the +15 cap and the negative-SNR weak-link regime should differ. Only 24 samples from one deployment, with uneven sizes (4k-150k, median ~100k). The builder must confirm that all non-null SNR values are on the 0.25 lattice; summary mins of -10.75 and -9.75 support it. Do not add RSSI; it would likely clone rf_signal_strength.
- Probe evidence: Dataverse API: license CC BY 4.0, 35 files (combined 21,895,656 B; per-pair up to 3,365,067 B). One-byte range GETs on datafiles 102378 and 102381 returned HTTP 206 via an S3 redirect. The README documents the RSSI/SNR/SF/Frequency/Airtime/Counter columns. lorawan_summary_by_pair.tab: 30 pairs, SNR count 1,965,916; 24 pairs >=1000 hold 1,964,004. Per-pair SNR range -15.0..15.0 with fractional mins (-10.75, -10.25, -9.75). sensor08_gatewayC.parquet (9,985 B) schema: SNR DOUBLE optional, codec SNAPPY, encodings [8,0,3].

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_8bit/scout.20261221_191022_256604.jsonl`).
