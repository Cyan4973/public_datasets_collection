# UVA campus LoRaWAN uplink packet SNR int8 development

## Outcome

Accepted `uva_lorawan_campus_uplink_snr_quarter_db_i8`. Each sample is the gateway-reported LoRa packet signal-to-noise ratio for every received uplink on one sensor-gateway link of the University of Virginia campus LoRaWAN deployment. Values are stored as the signed quarter-dB code SNR×4 (int8), in reception order.

This is the first packet-SNR family in the corpus, locally or downstream. The nearest families measure different quantities:
- `zenodo_lora24_indoor_rssi_i8` and `tudelft_4tu_nl_cml_nokia_received_power_i8` record received power in dBm.
- `hf_simulamet_jammertest25_gsv_cn0_u8` records GNSS carrier-to-noise density in dB-Hz.

SNR is a demodulator quality metric relative to in-band noise. It goes negative on links below the noise floor and saturates at +15 dB on strong links.

## Source and rights

- Source: *A LoRaWAN Communication Metadata Dataset from an Urban Deployment*, University of Virginia Dataverse, doi:10.18130/V3/RFTICK, version 1.0 (released 2025-07-31).
- Deployment: 10 Linovision S500 sensors and 3 Cisco IXM-LPWA-900-16-K9 gateways (SX1301-class), 2024-02-09 to 2025-06-11.
- Files used: 24 per-pair `sensorXX_gatewayY.parquet` files (49,361,537 B), each pinned by datafile id, size, md5, row count and non-null SNR count. `lorawan_combined_dataset.parquet` (21,895,656 B, md5 `2489bbacccbb2b23aaba15e6f377f796`) is used only for verify cross-checks.
- License: CC BY 4.0 at dataset level. The Dataverse API shows `latestVersion.license = {name: 'CC BY 4.0', uri: http://creativecommons.org/licenses/by/4.0}`, all 35 files are unrestricted, and the pinned README (md5 `98291d86a683b3d704e0b29557c67d63`) states the CC BY 4.0 license. download.sh re-checks both.
- Attribution: Nikseresht, Leal Sobral, Goodall, Campbell (2025), https://doi.org/10.18130/V3/RFTICK.

## Shape and conversion

The natural record is one sensor-gateway link, as published by the creators: one parquet file per pair. Steps:
1. Decode the `Timestamp` (INT64 µs UTC) and `SNR (dB)` (optional DOUBLE) columns with a pure-stdlib parquet reader (`scripts/minipq.py`, attributed copy with synthetic self-tests).
2. Drop rows whose SNR is null.
3. Stable-sort by timestamp; the files are already strictly increasing.
4. Assert that every value×4 is an exact integer in -128..127, then write it as a signed byte.

RSSI, spreading factor, frequency, airtime, counters and weather are not emitted.

The 6 links with 24-991 values each (1,912 values in total) are excluded by the 1,000-value rule.

Two documented source properties:
- **Mostly whole dB.** 98.4% of all codes are divisible by 4. Per link the whole-dB share is 80.4% (sensor05_gatewayB) to 99.99% (sensor03_gatewayC), and it is stable over time. The manifest's "~95-100% per link" understates the spread on the weak gateway-B links; the exact per-link `non_integer_db_share` is in the index.
- **Null SNR, no code 0.** 125,595 null-SNR rows are dropped. Per link, the null count closely tracks count(-1 dB)+count(+1 dB): for example 17,351 vs 17,297, and 12,271 vs 11,956. This supports the README's reading that the nulls are 0 dB readings blanked by the upstream export, apparently from a truncate-toward-zero bin. Dropping them rather than imputing is the conservative policy.

## Accepted output

- Series: `gateway_packet_snr_quarter_db_i8`, int8, little-endian (single byte)
- Primary samples: 24 (one per link; 22 cover 2024-02 to 2025-05/06, while the two sensor10 links cover 2025-05-23/26 to 2025-06-11)
- Primary values: 1,964,004
- Primary bytes: 1,964,004
- Minimum sample: 1,253 values (sensor05_gatewayB)
- Median sample: 101,732 values
- Maximum sample: 150,699 values (sensor02_gatewayC)
- Code range: -60..+60 (-15.0..+15.0 dB), 100 distinct codes; the top code is 60 (+15 dB), 23.9% of all values
- Largest per-link mode share: 0.782 (sensor03_gatewayC, code 60); no link reaches 0.8
- Timestamp inversions and ties: 0 and 0 on all links
- Strict v2: OK. Nearest is local `ascad_atmega8515_raw_trace_i8` (fdist 0.2701, d_bf 0.158, c_top3 0.253), not a clone; best_bf 2.04, gap_pct -3.86. Redundant, sibling, fill and interleave lists are empty.

## Judge checks

- `gate.py staging/uva_lorawan_campus_uplink_snr_quarter_db_i8`: PASS, no warnings.
- `verify.sh`, run by me:
  - self-tests ok
  - 25 local files match their pinned md5
  - 24 links re-derived byte-for-byte
  - 30-pair combined-file cross-check ok
  - distinct_codes=100, top_share=0.2389
- Independent decode check: I fetched the creators' `lorawan_summary_by_pair.tab` (datafile 102390, 67 KB; it is not used by the recipe) into /tmp. For all 24 links, the count, min, max, mean and sample std computed from the emitted .bin bytes match it exactly (largest difference 8.9e-16).
- Byte inspection with `struct`:
  - full code histogram checked: -9 dB floor consistent with SF7 sensitivity, +15 dB cap, rare tail to -15 dB in sensor09_gatewayB
  - longest identical run is 40
  - quarter-dB share checked by month on sensor01_gatewayA and sensor08_gatewayB: no change in lattice over time
- Homogeneity: BW is 125 kHz on all pairs. SF is 7 everywhere except sensor09, which has about 3 SF8/9 packets on gateway A and about 1-4% on gateway B, per the upstream summary. That is an ADR parameter, not a change in quantity. Note that the manifest's "always SF7 in the probed files" holds only for the probed files.
- Rights: the license JSON and README were read directly; there are no credential patterns in download.sh, and the scripts make no network calls.
- Novelty:
  - `novelty.py --url/--terms`: no URL match; term hits are unrelated except the LoRa RSSI and LoRa IQ families
  - `--type radio_link_snr`, `--instrument`, `--archive uva_libra_dataverse`: all 0
  - the vocabulary has no SNR or link-quality family
