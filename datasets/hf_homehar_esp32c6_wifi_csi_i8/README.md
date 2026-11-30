# Home HAR ESP32-C6 Wi-Fi CSI, raw per-packet I/Q, int8

Raw Wi-Fi channel state information (CSI) from the Hugging Face dataset
[gadgadgad/HomeHAR](https://huggingface.co/datasets/gadgadgad/HomeHAR), pinned
to revision `a3de82d9ba251c7113c8c48d308c043d399ecaf6`. Two ESP32-C6 boards
(TX in AP mode, RX in STA mode) about 3 m apart, line of sight, in one room of
a home. 802.11n, 20 MHz, channel 6. The RX board prints one CSV line per
received packet through the ESP-IDF CSI callback. The `data` column holds the
hardware's 64-subcarrier LLTF channel estimate as 128 signed 8-bit integers
`[I0,Q0,...,I63,Q63]`.

## Scope

All 28 recordings in the repository, one sample each:

| Session | Period | Files |
|---|---|---|
| `data1/` | Oct 2025 | drink, eat, empty, sleep, smoke, watch, work (`*.csv`) |
| `data2/` | Oct 2025 | same activities (`*2.csv`) |
| `data3/` | Feb 2026 | two per activity (`*_1.csv`, `*_2.csv`) |

Each recording is one continuous session of about 16 minutes (about 100–200
packets/s). File names are irregular, so they come from the tree listing and
are pinned in `sources.tsv` with the Git LFS size and SHA-256. Do not
construct them from a pattern. Note that `dataset_metadata.json` names
`data2/sleep_1.csv`, but the tree holds `data2/sleep2.csv`.

Download: 2,528,046,870 bytes of CSV text. Realized primary output:
5,424,172 packets × 128 B = **694,294,016 bytes** in 28 samples (173,335 to
210,060 packets per recording, median about 24.5 M values). The card's figure
of "2.7 million packets" does not match the raw row count, which is about
twice that. Perhaps the card counts after resampling or filtering.

## Series

`homehar_esp32c6_csi_iq_i8` (primary, int8): one file per recording under
`samples/hf_homehar_esp32c6_wifi_csi_i8/homehar_esp32c6_csi_iq_i8/<session>__<stem>.bin`.
It is packet-major `(packet_count, 128)`, valid packets in file order.

- Values are stored exactly as the device reports them: no scaling, no
  reduction to the 52 data subcarriers, no resampling. The README's
  "recommended preprocessing" is downstream modelling and is not applied.
- Null and guard positions (buffer indices 0–7, 64–65, 122–127) are structural
  zeros and are kept, so about 12.5% of bytes are those zeros. verify.sh
  checks that they really are zero and that data subcarriers are not.
- Per-recording ranges run from [-26,27] (data3/eat_2) to the full [-128,127].
  Full-scale values are rare transients: 0 to about 140 bytes per recording at
  ±128/127, in fewer than 100 packets. They are kept because they are real
  device output. Distinct values per recording range from 54 to 251, and the
  most common value (0) is 13–15% of bytes.
- rssi, agc_gain, fft_gain, noise_floor and timestamps are not emitted. The
  index carries session, activity label, split, packet count, rejected-line
  count, min/max (from stored bytes) and SHA-256 per sample.

## Row validity / missing values

The serial link (UART, 115200 baud) sometimes drops bytes, which splices two
packets into one line or truncates a line. Lines are parsed one at a time
(data1 files use LF, data2/data3 use CRLF). A row is kept only if it has
exactly 15 CSV fields, `type == CSI_DATA`, `len == 128`, `seq ==
local_timestamp` (this check catches splices that still end in a well-formed
data list), a well-formed MAC, integer metadata, and a `data` list of exactly
128 decimal integers in [-128, 127]. Rejected lines are dropped whole and
counted per reason in `filtered/hf_homehar_esp32c6_wifi_csi_i8/ingest_stats.json`.

Realized rejection rates (full build): 6,177 rejected lines out of
5,430,349 (0.11%). Per file the rate ranged from 0.004% (data1/empty) to
1.07% (data3/work_2). Five data3 files are above 0.2%: work_2 1.07%,
empty_2 0.76%, sleep_2 0.52%, sleep_1 0.32%, work_1 0.24%. data2/sleep2 is
0.09%, and every other file is at or below 0.033%. The reasons:

- `csv_error`, about 20–32 per file, in every file: the ESP-IDF task watchdog
  message `E (...) task_wdt: Task watchdog got triggered...` was printed into
  the middle of a CSI line, about every 30 s of recording. This splice leaves
  an unterminated quote.
- `field_count`: dropped-byte splices of two packets. This is most of the
  rejections in the five worse data3 files.
- a few `len`, `seq_timestamp_mismatch` and `data_syntax` lines.

The build fails a recording only above **5%** rejected lines. That is looser
than the screener's suggested 0.5%, which data3/work_2, empty_2 and sleep_2
exceed (1.07%, 0.76%, 0.52%). They pass because the rejections are explained
UART corruption, and the remaining packet stream is still continuous in file
order. Dropping those three recordings would also be defensible.

## Scripts

- `download.sh`: one-byte liveness check. Fetches the pinned card and metadata
  (SHA-256, CC BY 4.0 strings re-checked), then the 28 CSVs with
  `curl -fL -C - --retry 10 --speed-limit 1024 --speed-time 120` into `.part`
  files. Checks exact size and SHA-256 against `sources.tsv`, plus the exact
  CSV header and a `CSI_DATA` first row.
- `build.sh` → `scripts/build_csi.py`: csv-module parser, multiprocessing over
  recordings. Writes samples, `samples.jsonl` and ingest stats, and fails
  above 1 GB.
- `verify.sh` → `scripts/verify_csi.py`: independent whole-line byte-regex
  re-derivation that requires byte equality with the stored samples. Also
  checks index, stats and manifest totals, at least 10,000 packets per
  recording, at least 32 distinct values, no single value above 50% of
  bytes, guard zeros, data non-zero, and no duplicate samples.

Self-tested on 28 synthetic CSVs assembled from real range slices plus
injected corrupt lines (out-of-range values, seq mismatch, 127 tokens, `+1`
tokens, a lone CR, a missing quote, non-ASCII bytes) and an extreme valid
row (-128/127). Build and verify agreed byte-for-byte. A one-byte tamper
failed verify, and a recording made all-invalid failed the build.

## Novelty

Wi-Fi CSI is new to the local corpus. The only earlier CSI candidate
(`zenodo_wallhack18k_esp32_wifi_csi_i8`) was blocked on conflicting license
text, not on the material. The scout's feature probe put the nearest local
family at 0.081 (google_alphaearth_satellite_embeddings_i8), with ASCAD power
traces at 0.087. The values are small and roughly bell-shaped, so zlsim could
put this near noise-like 8-bit families such as `csiro_parkes_uwl_search_mode_u8`.
What should keep it distinct is the fixed 128-value per-packet layout:
structural zero positions, I/Q interleave, and strong correlation between
adjacent subcarriers and between packets. If the gate returns WEAK, it is
because of this similarity, and this note is the explanation. In the build
phase, `gate.py` returned PASS with no similarity warning.

## License

CC BY 4.0. The dataset card has the YAML `license: cc-by-4.0` and the section
"This dataset is released under the CC BY 4.0 license." Cite Gad et al.,
"WiFi Sensing-Based Human Activity Recognition For Smart Home Applications
Using Commodity Access Points", IEEE 2026.
