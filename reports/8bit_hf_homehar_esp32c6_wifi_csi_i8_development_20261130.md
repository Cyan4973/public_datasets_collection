# Home HAR ESP32-C6 Wi-Fi CSI int8 development

## Outcome

Accepted `hf_homehar_esp32c6_wifi_csi_i8`: raw ESP32-C6 802.11n Wi-Fi channel
state information (CSI) from the Hugging Face dataset `gadgadgad/HomeHAR`, one
int8 sample per continuous residential activity recording.

This is the first Wi-Fi CSI family in the local corpus, and the downstream
corpus has none either. The only earlier CSI candidate,
`zenodo_wallhack18k_esp32_wifi_csi_i8`, was blocked on conflicting license
text. It is a different source and a different device (ESP32-S3).

## Source and rights

- Source: `https://huggingface.co/datasets/gadgadgad/HomeHAR`, pinned to git
  revision `a3de82d9ba251c7113c8c48d308c043d399ecaf6`
- Files: 28 Git LFS CSVs (`data1/` 7, `data2/` 7, `data3/` 14), 2,528,046,870
  bytes. Each is checked against its pinned LFS size and SHA-256 in
  `sources.tsv`.
- License: CC BY 4.0. The pinned dataset card (sha256 `c519f18b…`) carries
  YAML `license: cc-by-4.0` and the section "This dataset is released under the
  CC BY 4.0 license." download.sh re-checks both strings.
- Companion paper: Gad et al., "WiFi Sensing-Based Human Activity Recognition
  For Smart Home Applications Using Commodity Access Points", IEEE 2026.
  Attribution required.

## Shape and conversion

Two ESP32-C6 boards (TX in AP mode, RX in STA mode) stand 3 m apart with line
of sight in one room, on channel 6 at 20 MHz. The RX board prints one CSV line
per received packet. The `data` column is the ESP-IDF CSI buffer: 64 LLTF
subcarriers as 128 signed 8-bit integers.

- Natural record: one CSV recording, a continuous session of about 16 minutes
  at about 190-200 packets/s. Sample = that recording's valid packets in file
  order, packet-major `(packets, 128)`.
- Values are stored unchanged as int8. There is no scaling, no reduction to
  the 52 data subcarriers, and no resampling. Null and guard positions 0-7,
  64-65 and 122-127 are structural zeros and are kept. They are zero in every
  packet.
- Row rules: exactly 15 CSV fields, `type == CSI_DATA`, `len == 128`, and
  `seq == local_timestamp`. The data list must hold exactly 128 integers in
  [-128, 127]. Lines that fail are dropped whole: 6,177 of 5,430,349 (0.11%),
  per file 0.004%-1.07%. They are UART byte-drop splices and ESP-IDF
  task-watchdog messages spliced into lines. A recording with more than 5%
  rejected lines would fail the build.
- rssi, gains, noise floor and timestamps are not emitted. Session, activity
  label and split are recorded in the index only.

## Accepted output

- Primary series: `homehar_esp32c6_csi_iq_i8` (int8, little-endian, native
  numeric)
- Samples: 28, the whole population of the source
- Packets: 5,424,172 (train sessions 2,715,849; test session 2,708,323; this
  matches the project page's "2.7M" per split)
- Primary values = bytes: 694,294,016
- Packets per sample: 173,335 to 210,060; median sample 24,487,296 values
- Value range per sample: [-26,27] (data3/eat_2) up to the full [-128,127]
- Distinct values per sample: 54-255; most common value (0) is 13-15% of bytes
- Order-0 entropy per sample: 4.66-6.68 bits/byte
- zlsim: OK. Nearest family is `ascad_atmega8515_raw_power_traces_i8` at
  distance 0.0774, with 43.5% compression loss.

The README guesses that the card's "2.7 million packets" counts packets after
resampling. In fact it is the per-split count, and the realized total matches
the full documented 465 minutes. Also, ESP-IDF documents each subcarrier as
imaginary-then-real, while the manifest follows the uploader's `[I,Q]`
labeling. Neither point affects the bytes.

## Judge checks

- `tools/autocollect/gate.py`: PASS with no warnings (re-run by the judge).
- `verify.sh`: re-run by the judge, exit 0. It re-derives all 28 samples
  byte-exactly with an independent whole-line regex parser, separate from the
  csv-module builder. It also checks the index, stats and manifest totals,
  guard zeros, and non-degeneracy.
- build.sh reads only local pinned files. No credentials appear in any script.
- Bytes (struct, judge's own scripts):
  - Each row is a smooth complex channel response across subcarriers, with a
    random per-packet common phase and near-constant magnitude. That gives the
    arcsine-like ±|H| value peaks.
  - No consecutive duplicate packets in any file. No cross-file identical
    packets among 55,934 strided probes.
  - Full-scale values (at most 312 bytes per file) cluster at buffer positions
    60-71, next to the DC null. That is a real saturation transient.
- Rejected lines: in data3/work_2 the judge looked at real rejected lines.
  Each is a mid-line UART splice (e.g. `...,13913530,4SI_DATA,13977279,...`),
  and the build rejects it correctly.
- Rights:
  - The pinned card text was read locally.
  - The live HF API reports the same revision, `gated=False` and
    `cardData.license=cc-by-4.0`.
  - The GitHub repo and the project page carry no license or restriction text
    that would conflict.
- Novelty:
  - `novelty.py --url/--terms` and `--type/--instrument/--archive` found no
    CSI material locally or downstream.
  - The nearest vocabulary entries, `rf_iq_baseband` (16/32-bit time-domain
    waveforms) and `rf_signal_strength` (RSSI), are different quantities.
