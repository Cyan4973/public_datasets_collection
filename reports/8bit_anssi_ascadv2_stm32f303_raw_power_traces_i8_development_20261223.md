# ASCADv2 STM32F303 raw power-consumption side-channel traces int8 development

## Outcome

Accepted `anssi_ascadv2_stm32f303_raw_power_traces_i8`: 200 complete raw power-consumption side-channel oscilloscope acquisitions from ANSSI's ASCADv2 campaign.
- Device: an STM32F303RCT7 (ARM Cortex-M4).
- Firmware: SecAESSTM32, AES-128 protected by affine masking and shuffling.
- Values: native signed int8 digitizer codes.

This is the corpus's second cryptographic side-channel family. The first is `ascad_atmega8515_raw_power_traces_i8` (ASCAD v1), which differs in:
- dataset record
- device (8-bit AVR)
- channel (EM probe)
- trace length (100k points)
- code range (about −71..58)

The novelty is new content in a known modality (8-bit oscilloscope traces), not a new modality.

## Source and rights

- Source: data.gouv.fr dataset `ascadv2` (id `5f86e69087bfce2a36bef1c4`), organization Agence Nationale de la Sécurité des Systèmes d'Information (ANSSI).
- Objects: `https://anssi.s3.sbg.io.cloud.ovh.net/ascadv2/ascadv2-stm32-conso-raw-traces{1..8}.h5`.
  - Each is 100,008,602,048 B and supports `Accept-Ranges: bytes`.
  - S3 ETags are pinned (multipart-style `…-9538`).
- License: Licence Ouverte / Open Licence (`fr-lo`).
  - Flags: `okd_compliant`, `domain_data`, `domain_content`.
  - SKOS exact match: CC BY 4.0.
  - Attribution is required.
  - The API record declares the license and lists all eight raw objects as resources, so it covers these exact objects.
  - `download.sh` re-checks slug, title, publisher, license, the eight URLs and the description on every run.
- Citation: Masure & Strullu, IACR ePrint 2021/592. The implementation is at github.com/ANSSI-FR/SecAESSTM32.

## Shape and conversion

- Natural record: one row of HDF5 `/traces` (100,000 × 1,000,000, signed 1-byte LE fixed point, v3 contiguous, unfiltered). Each row is one 1,000,000-point acquisition of one AES execution.
- Acquisition, all through byte ranges (the full source is 800 GB):
  1. A one-byte liveness GET per file.
  2. A 2,048 B header per file, sha256-pinned.
  3. Rows 40000..40024 per file as 5 MB sub-ranges. Each must return HTTP 206 with the exact Content-Range and the pinned ETag, and `--max-filesize` refuses a full-body 200.
  4. The block sha256 values are pinned in `BLOCK_SHA256`.
- Decode, in pure stdlib:
  - superblock v0 (EOF = Content-Length)
  - root B-tree, local heap and SNOD, giving links `info`, `metadata` and `traces`
  - the `/traces` v1 object header: dims, signed int8 datatype, no filter message, v3 contiguous layout at 8,602,048 with size 1e11 (address + 1e11 = Content-Length)
- Each sample is a verbatim copy of object bytes `[address + r·1e6, address + (r+1)·1e6)`.
- Not emitted: `/metadata` (plaintext, key, masks) and `/info` (empty).
- Row 99999 is documented as zeroed by ANSSI and is never fetched.
- The scope model and sample rate are not published.

## Accepted output

- Primary series: `ascadv2_stm32f303_raw_trace_i8`
- Samples: 200 (`traces{1..8}_row{40000..40024}.bin`) of 800,000 upstream
- Values / bytes: 200,000,000 / 200,000,000; every sample is 1,000,000 values
- Value range: −128 … 127 (computed from the stored int8)
- Distinct values per trace: 231 / 236 / 237 / 239 (quartile picks)
- Per-trace mean: 27.42 … 36.84
- Per-trace std: 25.02 … 25.79
- Order-0 entropy: about 6.56 bits
- Rail fraction (−128/127): at most 2.2e-5
- Adjacent-trace mean |diff| (stride 8): 1.77 / 6.48 / 12.81 LSB (min / median / max); 0 identical traces
- Aggregate SHA-256: `b17e515cc65c241b4b8789882ba35aef47426862a864b6556cca24eba9a617a8`
- Download: 200,042,499 B on disk (8 × 25,000,000 B of row blocks, 8 × 2,048 B of headers, plus the API JSON)
- Breadth (Strict v2): **OK**
  - own best_bf 1.385 (top op `zl.delta_int`)
  - production gap −5.94%
  - nearest `megascenes_colmap_sift_descriptors_u8` at fdist 0.383 / d_bf 0.116 / c_top3 0.183
  - no redundant series, sibling clones, fill or interleave warnings

## Judge checks

- **Gate**: `gate.py staging/anssi_ascadv2_stm32f303_raw_power_traces_i8` PASS, no warnings.
- **Verify**: I re-ran `bash verify.sh`.
  - Result: selftest ok, `verify=ok samples=200 total_bytes=200000000`, and the aggregate sha256 above.
  - Verify re-hashes all 8 blocks against the pins and byte-compares every sample with its source block.
- **Local-only build**: build.sh and verify.sh call only `scripts/ascadv2_traces.py`. That script imports no network modules, and a grep for curl, urllib, socket, requests, token and password found none in the build/verify path.
- **HDF5 layout, decoded independently**: I scanned all 8 headers myself.
  - The v3 contiguous layout message is at offset 1832, with address 8,602,048 and size 1e11.
  - address + 1e11 equals the superblock EOF, 100,008,602,048.
  - A signed LE 1-byte precision-8 datatype message is present.
  - So the samples contain no HDF5 or metadata bytes.
- **Bytes**: I decoded several traces, including files 1, 4 and 8, with stdlib memoryview.
  - The histogram is a smooth envelope peaking near 56, with even/odd DNL ripple (odd fraction 0.44): native ADC codes, not widened.
  - Only 8 values out of 1e6 sit at −128.
  - Segment std is 23.7–26.7 throughout, so there is no idle or fill region.
  - Autocorrelation shows a 7-sample clock periodicity (0.71 at lag 1, 0.65 at lag 7), from a single channel.
- **Near-duplicate test**: inter-trace Pearson r is 0.88–0.98, which is intrinsic to synchronized side-channel captures. However:
  - xz conditional gain of trace B given trace A is only 2.2–2.6%, for a neighbouring row, a distant row in the same file and cross-file pairs. For comparison, ASCAD v1 showed 8.7–11.5%.
  - Each trace compresses alone at xz ratio about 1.42.
  - These are distinct acquisitions, not duplicated content.
- **Rights**: I fetched the data.gouv.fr API record and the license list myself.
  - The record shows `license: fr-lo`, publisher ANSSI, and all eight raw `.h5` resources.
  - The license list defines `fr-lo` as Licence Ouverte (OKD-compliant, CC BY 4.0 equivalent).
- **Novelty**:
  - `novelty.py --terms ascadv2 stm32f303 SecAESSTM32 side-channel` matched only ASCAD v1, locally and downstream.
  - A manual grep for `anssi.s3`, `ascadv2` and the dataset id across datasets/, staging/, attempts/ and the ledger found only this recipe. `novelty.py --url` crashed inside urlparse, so I checked by hand.
  - The type/instrument/archive query found 2 `oscilloscope_trace` families (ASCAD v1 at 8 bits, LeCroy at 16 bits), no instrument-line match and no archive match.
- **Homogeneity**: one device, firmware, campaign, scope setting, length and scale. The card estimated 40 rows per file; the recipe consistently claims and realizes 25 per file (200 traces, 200 MB). That is still well above the downstream ~100 MB per-family target and the 50+ sample guidance.
