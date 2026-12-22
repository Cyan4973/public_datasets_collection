# commaCarSegments Toyota RAV4 TSS2 front-left wheel-speed uint16 development

## Outcome

Accepted `hf_commaai_ccs_toyota_rav4_tss2_wheel_speed_fl_u16`. The recipe decodes the native 15-bit front-left ABS wheel-speed code of the Toyota RAV4 TSS2 (openpilot platform `TOYOTA_RAV4_TSS2`, 2019-21 RAV4 and RAV4 Hybrid) from the raw CAN rlogs of comma.ai's commaCarSegments fleet dataset.

This family differs from the accepted comma recipes in both release and quantity:
- comma2k19 single-car Civic steer/RPM i16, RAV4 gas pedal u8 and ECEF poses f64
- commaVQ tokens i16
- commaSteeringControl Audi lateral f64

It is the first ABS wheel-speed sensor stream in the corpus, drawn from about 300 different cars of one platform.

## Source and rights

- Source: Hugging Face `commaai/commaCarSegments`, revision `edb6480d0e0b5775fde7150c01bcdd5b78d0ad32`.
- `database.json`: 9,389,331 B, sha256 `aa7b9a16…52e2`. It lists 11,387 TOYOTA_RAV4_TSS2 segments from 298 devices and 6,457 routes.
- Downloaded: 2,385 `rlog.zst` files, 3,357,763,006 B, each pinned by size and LFS SHA-256 in `segments.tsv` (sha256 `d16e1c31…ea97`).
- Schema: openpilot `cereal/log.capnp` at `91a66769`.
- Signal layout: opendbc `eb618807` (`_toyota_2017.dbc` via `toyota_nodsu_pt.dbc`, the platform mapping in `values.py`).
- License: MIT. The pinned dataset card front matter says `license: mit`. The HF API cardData at the pinned revision reports `mit`, and the dataset is not gated. The openpilot and opendbc files are MIT, © Comma.ai.
- Privacy:
  - Only the wheel-speed code is emitted: no GPS, video or VIN.
  - The pseudonymous device and route IDs already appear in the public dataset paths. Here they appear only in file names and index provenance.

## Shape and conversion

- **Natural record:** one openpilot one-minute segment, i.e. one rlog.
- **Decode:** each rlog is zstd-decompressed and its Cap'n Proto Event stream is walked schema-exactly:
  - `Event.can` is discriminant 4 at data byte 8, in pointer slot 0.
  - The CanData list is composite: `address` is in data bytes 0-3, `src` at byte 6, and `dat` at pointer 0.
- **Kept frames:** address 0xAA (WHEEL_SPEEDS) on src 0 with an 8-byte payload. The src-130 forwarded copy is identical and excluded; src-128 and src-2 frames are excluded too.
- **Value:** `WHEEL_SPEED_FL : 22|15@0+ (0.01,-67.67) km/h`, computed as `((dat[2]&0x7F)<<8)|dat[3]`. It is emitted unchanged as little-endian uint16, in log order, with no resampling.
- **Frame rate:** the ECU transmit period differs by vehicle, 13 ms (~77 Hz) or 10 ms (100 Hz). Unit, lattice and scale are identical.
- **Selection:** deterministic and salted-hash based. Each route contributes one segment and each device at most 10 routes.
- **Drop rule:** identical in build and verify. A segment is dropped when:
  - it has no platform carParams;
  - more than 1% of its frames are bad;
  - fewer than 1,000 values remain;
  - 6767 makes up at least 80% of its values (a standstill minute);
  - or it is constant.

## Accepted output

| | |
|---|---|
| Planned segments | 2,385 |
| Kept segments | 2,347 |
| Dropped as standstill (6767 in at least 80% of values) | 37 |
| Dropped with fewer than 1,000 values | 1 (`5d1810b71a682032/00000054--024677785c/8`, no 0xAA on any bus) |
| Devices | 297 of 298 |
| Primary values | 12,265,376 |
| Primary bytes | 24,530,752 |
| Values per sample (min / median / max) | 3,425 / 4,665 / 6,227 |
| Samples by rate | 1,330 at ~4,600 values (77 Hz), 1,017 at ~6,000 values (100 Hz) |
| Code range | 6767–21404 (0–146.4 km/h) |
| Distinct values | 14,593 |
| Aggregate exact-6767 share | 6.38% |
| Highest per-sample 6767 share | 0.779 |
| FL fault frames | 0 |
| FL vs SPEED 0xB4 per-sample mean difference | median 0.23 km/h, p95 0.57 km/h |
| Aggregate sample SHA-256 (index order) | `50b3c2c4967c93791e42fafdfc4f476510d677b52a1d082709bd2a4cce02b217` |
| Strict v2 | STRONG: best_bf 3.20 (top op `zl.delta_int`), gap -2.18%, nearest `alphafold_plddt_centi_u16` at fdist 0.607; no redundant, sibling, fill or interleave flags |

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I ran `verify.sh` myself and it passed (2 min 16 s). It re-hashes every rlog, re-walks Cap'n Proto with an independent walker, byte-compares all 2,347 samples, and reconciles stats and manifest totals.
- **Local build:** `build.sh` touches only local files; there is no network code in build or verify.
- **Full byte scan:** I read every sample with `struct`:
  - sizes, min and max match the index;
  - ranges and the delta distribution are plausible;
  - genuine ±10–15-code highway jitter;
  - the 115 shared 1000-value heads are all standstill 6767 runs;
  - the 90%-zero-delta sample is a 0–4 km/h stop-and-crawl minute.
- **Third decoder:** my own minimal Cap'n Proto decoder (outside the recipe) reproduced two samples byte-exactly (4,608 and 6,000 values). It also confirmed:
  - src 130 is identical to src 0;
  - FR/RL/RR are near-identical siblings, which justifies FL-only;
  - the 77 Hz rate is the native 13 ms frame period, with at most one 0xAA per 10 ms can event, not frame loss.
- **Rights:** I read the pinned card front matter (`license: mit`) and probed the HF API at the pinned revision (license mit, not gated, not private). No credentials appear in any script.
- **Novelty:**
  - `novelty.py --terms` finds commaCarSegments only in this staging recipe.
  - `--type`/`--instrument`/`--archive` return 0 matches.
  - `novelty.py --url` crashes on another recipe's malformed URL, so I grepped `datasets/`, the staging manifests, the registry and the ledger by hand: nothing references `huggingface.co/datasets/commaai/commaCarSegments`.
  - Labelled `new_source`: a new upstream release inside the known CAN-telemetry modality.
- **Volume:** about 21% of the platform population, bounded by the 3.36 GB download. The full set would be about 16 GB for about 120 MB kept. The extraction ratio is about 0.7%, but the kept signal is the full-rate raw sensor stream, not an aggregate, and no leaner source exists.
