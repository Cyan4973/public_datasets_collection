# NOAA NEXRAD Level-II KHGX ZDR 16-bit codes, Hurricane Beryl (2024-07-08)

Native 16-bit dual-polarization **differential reflectivity (ZDR)** moment
codes from the WSR-88D at League City, TX (KHGX), decoded from Archive-II
Message 31 `DZDR` data blocks. Each sample is one complete VCP 212 volume
scan, collected while Hurricane Beryl made landfall (~09:00 UTC) and its core
crossed the Houston area.

## Source and license

- Bucket: `https://unidata-nexrad-level2.s3.amazonaws.com/` (Unidata-managed
  NOAA NODD Level-II archive on the AWS Open Data Registry; anonymous
  ListObjectsV2 and GET).
- License evidence: `https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/noaa-nexrad.yaml`:
  "NOAA data disseminated through NODD are open to the public and can be used
  as desired. ... NOAA requests attribution ... it is not permissible to state
  or imply endorsement by or affiliation with NOAA."
- Citation: NOAA NWS Radar Operations Center (1991), NEXRAD Level 2 Base Data,
  doi:10.7289/V5W9574V.

## Selection (`volumes.tsv`, resolved by `discover.sh`)

- Prefix `2024/07/08/KHGX/`: 255 keys (V06 volumes plus `_MDM` metadata
  files). The radar ran VCP 112 until 08:40 UTC, did a 19-cut partial volume
  at 08:42, then ran VCP 212 (23 cuts) uninterrupted. A range probe of each
  volume's first LDM record confirmed RDA message 5 = VCP 212 throughout
  08:47:42..17:57.
- Window 08:47:42..16:01:39 UTC (65 V06 volumes, 19.3-21.7 MB each); take
  every second one, so **33 volumes**, about 14 min apart and 682,018,869
  download bytes in total.
- Each key is pinned with size and S3 multipart ETag. `download.sh` recomputes
  the ETag from 8 MiB part MD5s, which is a full content check, and also checks
  the `AR2V0006`/`KHGX` header and VCP 212 in the metadata record.

## Decode (`scripts/build_zdr.py`, pure stdlib)

1. Skip the 24-byte volume header. Each LDM record is a big-endian int32
   length (sign ignored) followed by one bzip2 stream.
2. Walk messages: Message 31 advances by its halfword size + 12, others by the
   fixed 2432-byte frame.
3. In Message 31, follow the data block pointers and take only `DZDR`. Require
   word size 16, SCALE 32.0 and OFFSET 418.0. Read the gate count at block
   offset 8 and the big-endian uint16 gates from offset 28.
4. Append the gates of every ZDR-bearing radial in file order at native gate
   count. Radials without ZDR (the Doppler halves of the split low cuts carry
   only REF/VEL/SW) are skipped. Nothing is padded, reordered or rescaled.
5. Write little-endian uint16, one file per volume.

Physical value: `ZDR_dB = (code - 418) / 32` for codes >= 2. Code 0 means
below SNR threshold and code 1 means range folded; both are kept as native
codes.

Reference volume `KHGX20240708_090125_V06` (decoded during authoring):
12,600 radials, 8,280 with ZDR in 17 cuts, gate counts per cut
1192/1176/1000/832/688/540/460/376/304/244 at 250 m spacing from 2.125 km,
8,030,880 gates (16,061,760 bytes). Code 0: 45.2%, code 1: 0.39%,
valid: 54.4%. Codes 2..1058, 952 distinct.

## Outputs

- `samples/<id>/khgx_l2_zdr_codes_u16/KHGX20240708_HHMMSS_V06.zdr_u16le.bin`
- `index/<id>/samples.jsonl`: the standard fields plus `sha256`,
  `source_key`, `vcp`, radial and cut counts, code-0/1 counts, valid fraction
  and code range
- `filtered/<id>/ingest_stats.json`: per-volume cut layout (elevation
  number, ZDR radials, gate counts, first gate, spacing) and the overall
  code-0/1 share

## Checks

- Build aborts on a VCP other than 212, a ZDR word size other than 16, a
  scale/offset change, bad LDM/bzip2 framing, Message 31 overruns, or a
  degenerate volume (valid share < 0.20 or < 200 distinct codes).
- `verify.sh` runs `scripts/verify_zdr.py`, a separately written decoder. It
  chains bzip2 streams by end-of-stream, cross-checks them against the LDM
  control words, and requires each record to be consumed exactly. It re-derives
  every sample, compares the bytes, sha256, counts and code range with the
  index, applies the same degeneracy policy, and checks the manifest
  `sample_count` and `total_size_bytes`.
- Parsers were self-tested on a synthetic Archive-II file: metadata record,
  mixed ZDR and non-ZDR radials, 8-bit REF blocks, negative final control word,
  and a word-size-8 negative case.

## Realized output (build 2026-11-29)

- 33 samples, 530,038,080 bytes, 265,019,040 uint16 values. Every volume has
  the same layout: 12,600 radials, of which 8,280 carry ZDR, in 17 cuts, for
  8,030,880 gates (16,061,760 bytes).
- Overall code 0 (below threshold) is 43.83% and code 1 (range folded) is
  0.79%. Per-volume valid share runs from 0.450 (16:01, core leaving) to 0.583
  (13:18). Codes span 2..1058 in every volume.
- `verify.sh` re-derived all 33 samples byte-exactly with the independent
  decoder, and `gate.py` passes.

## Caveats

- Gates at code 0 (no echo beyond the rain shield and at high elevations) make
  up about 45% of a hurricane-core volume. This is the radar's native coding,
  not padding.
- Samples are ragged: radial lengths differ by cut. The per-volume layout is
  in `ingest_stats.json`.
- Nearest local families: Level-III N0Q (u8), SEVIR VIL (u8),
  `dwd_radolan_rw_precip_i16` (a gridded rain-rate composite). None of them
  is a polarimetric moment. The 8-bit RHOHV attempt from the same archive was
  rejected as byte-equivalent to SEVIR VIL; this 16-bit ZDR has a different
  code lattice (99.9% of valid codes > 255).
- `zlsim.py gate` (2026-11-29) says OK, not redundant. The family's own
  compressor ratio is 4.37. The nearest feature neighbor is
  `openalex_source_h_index_u16` (distance 0.082, loss 0.053). TCIA CT u16,
  Gamma Plan RT dose u16 and Sentinel-2 L2A u16 lie at distance 0.100-0.124,
  but their compressors handle this data with loss of only about 0.005: it is
  compression-equivalent to them, just not feature-close. No radar family is
  among the 10 nearest. Mode share (code 0) is 0.52 in the zlsim fingerprint.
- All 33 samples have identical geometry, so the scope is 33 volumes of one
  radar on one event day. It is homogeneous on purpose and not diverse
  across sites.
