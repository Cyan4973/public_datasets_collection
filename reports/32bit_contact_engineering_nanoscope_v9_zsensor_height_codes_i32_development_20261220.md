# Bruker Dimension Icon AFM closed-loop Z-sensor int32 development

## Outcome

Accepted `contact_engineering_nanoscope_v9_zsensor_height_codes_i32`. It contains the first image of every distinct published Bruker Nanoscope v9.3-v10 AFM file on contact.engineering (TopoBank) whose API channel list starts with `ZSensor`. That image is the closed-loop capacitive Z-position sensor channel, `@2:Image Data: S [ZSensor] "Height Sensor"`, 4 bytes/pixel. It is stored here as the instrument's native little-endian int32 codes.

The family is distinct from the two accepted TopoBank recipes:
- `contact_engineering_nanoscope_afm_height_codes_i16` takes v5-v7 files whose first image is the 2-byte piezo `Height` channel. Its README explicitly excludes these 4-byte ZSensor files.
- `contact_engineering_bjp_in625_wyko_opd_height_f32` takes Wyko white-light-interferometer files.

No topography, datafile, surface or publication id is shared. This is the first AFM material at 32 bits, so the novelty is new content in a known modality (surface topography height maps).

## Source and rights

- Source: the contact.engineering public REST API. The surface listing (388 published surfaces on 2026-12-20) and per-surface records issue anonymous, signed, short-lived S3 links to the original uploaded instrument files.
- 21 publications, each the sole publisher of one surface:
  - CC BY 4.0: 115-119 (Pradhan et al.), 136-137 (Nečas et al.), 328, 329, 414, 415 (Kumar et al.), 384, 385 (Meng et al.), 416 (Schaefer et al.)
  - CC0 1.0: 155-157 (Schäfer et al.), 174-177 (Scherrer et al.)
- Each publication record carries a findable DataCite DOI `10.57703/ce-*`. Its `rightsList` gives the SPDX identifier and Creative Commons legalcode URI.
- `download.sh` re-fetches every publication record, then aborts unless the license, DOI and surface link equal the pinned values.
- License and DOI are recorded per sample in `samples.jsonl`.

## Shape and conversion

- **Natural record:** one AFM scan file, i.e. one topography. The sample is that file's first image, a `Number of lines × Samps/line` int32 raster in file row order.
- **Fetch:** only the byte prefix `[0, 80960 + first-image Data length)` of each file is range-fetched: 238,395,968 bytes of 623,767,168 in the full objects. Each response must be a 206 with the pinned Content-Range total and S3 ETag. The SHA-256 of the first 96 KiB is pinned.
- **Header checks:** the header is parsed strictly. The first image must be the ZSensor channel with Bytes/pixel 4, `Data offset` equal to the File list `Data length`, and `Data length = lines × samps × 4`.
- **Payload:** the image bytes are copied unchanged. No Z scaling, detrending or flipping is applied. The hard and soft Z scale and the ZsensSens sensitivity are recorded per sample but not applied. Later channels (Peak Force Error, Amplitude Error, Phase and so on) are not fetched.
- **Series:** two, split by header markers:
  - `zsensor_capture_height_codes_i32`: `Offline Planefit: None`, `Plane fit: 0 0 0 5`, fixed full-range soft Z 24.576 V (5.72205e-9 V/LSB × 2^32). Codes are the absolute sensor position, with sample tilt and drift.
  - `zsensor_offline_planefit_height_codes_i32`: `Offline Planefit: Full`, `Plane fit: a b c 2`, reduced soft Z (0.0218-11.34 V). NanoScope re-quantized the plane-fitted image so that its extreme pixel sits at or next to ±(2^31−1).
- **Exclusion:** topography 28933, a byte-identical re-upload of 28929 (same ETag, size and header).
- **Saturation rule:** a map is dropped when more than 1% of its codes sit at its own minimum or maximum. No map was dropped; in every map each extreme occurs exactly once.

## Accepted output

| series | maps | publications | shapes | values | bytes |
|---|---|---|---|---|---|
| `zsensor_capture_height_codes_i32` | 67 | 12 | 38×512², 16×1024², 10×1200², 3×256² | 41,335,296 | 165,341,184 |
| `zsensor_offline_planefit_height_codes_i32` | 54 | 13 | 47×512², 3×1024², 3×256², 1×148×1024 | 15,814,656 | 63,258,624 |
| total | 121 | 21 | | 57,149,952 | 228,599,808 |

- Minimum sample: 65,536 values (256²). Median: 262,144. Maximum: 1,440,000 (1200²).
- Capture codes range from -552,254,835 to 530,816,562. No capture map touches an int32 rail.
- Offline: 43 of 54 maps hold their single re-quantization extreme at ±2147483647 or ±2147483646. These are kept as genuine values.
- Strict v2 (driver, full build): **STRONG**.

| series | best_bf | top op | gap | nearest family (fdist, d_bf, c_top3) |
|---|---|---|---|---|
| capture | 1.720 | `zl.range_pack` | -12.21% | MBARI MARS hydrophone PSD f32 (0.0915, 0.084, 0.099) |
| offline | 1.623 | `zl.delta_int` | -21.61% | ARNI room impulse response f32 (0.189, 0.280, 0.281) |

The ratios are modest because the low bits are sensor noise.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py` gave PASS with no warnings.
- **Verify:** I ran `verify.sh` myself (2026-12-20 03:16:42, 11.5 s). It passed, re-deriving all 121 samples from the prefixes with an independent byte-regex header scan and `struct` decoding.
- **Local-only build:** build.sh and the verifier contain no network calls.
- **Credentials:** a grep found no tokens, keys or authorization headers in any recipe file.
- **Byte statistics (all 121 maps, stdlib `struct`):**
  - Capture spans 20.8-29.9 bits at absolute offsets with drifting row means. Offline spans 31.1-32.0 bits.
  - Low-byte entropy is 8.00 bits everywhere, and the mode fraction is about 1/N, so the width is honest.
- **Quantization lattice:** the 38 v10 (0x10000102) capture maps are dense, with minimum code gap 1. The 29 v9.3/v9.4 capture maps sit on a non-integer lattice whose step depends on the file: 41/48/53/70 codes for publications 136-137, 9/20/52 for 155-157 and 416, 82 for 384. That gives an effective 17.8-26.7 bits. The hard scale is the same, so I treat this as resolution variation within one quantity, not a scale or regime change. Offline minimum gaps are 1-8.
- **Near-duplicates:**
  - Raw same-publication correlations reach 0.99 because of a shared tilt/drift ramp, even between 200 nm and 2 µm scans.
  - After per-row line removal, the maximum |r| over 75 same-shape, same-scan-size pairs is 0.685, with none above 0.8.
  - Offline `*cm01` vs capture `*sa01_4` pairs in publications 156, 157 and 416 have along-line difference correlation of about 0, so they are independent scans, not reprocessed copies.
- **Headers and bytes:** I parsed the headers of 27788 (capture, v9.4), 32268 (offline, v9.7) and 28165 (offline, 148×1024) myself. The channel, bytes/pixel, offsets and regime markers are as claimed, and the sample bytes equal `file[offset:offset+length]` exactly.
- **Rights:** I read all 21 local publication JSONs (license and DOI match the pins; DataCite rightsList gives SPDX CC-BY-4.0 / CC0-1.0; doi_state is findable). A live probe of publication 416 matched.
- **Population:** a live listing of all 388 surfaces shows 122 ZSensor-first `di` topographies, which are the 121 pinned files plus the documented duplicate 28933.
  - **Known gap, non-blocking:** topography 6781 (publication 32, CC BY 4.0, `uncd_3um_le5jyN4.spm`) has empty API `channel_names`. A header range-read shows it is a v10 file whose first image is the 4-byte ZSensor channel, in the offline regime, 512×512. The channel-name selection rule missed it.
  - This also explains the i16 README's count of 123 v9/v10 files. This README's statement that the files collected here are "exactly" those 123 is off by one.
  - A later revision may add it (+1 offline map).
- **Novelty:** `novelty.py --terms` returned no matches outside this candidate. The `--url` mode crashed on a bracketed URL inside another recipe (a tooling issue), so I grepped the source host by hand. Only the two accepted TopoBank recipes match, and they share no ids with this one. `--type/--instrument/--archive` returns those two recipes plus a pavement laser family as the only same-type families, and no same instrument line.
