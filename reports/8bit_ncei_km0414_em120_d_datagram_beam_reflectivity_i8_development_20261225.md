# EM120 'D' datagram per-beam seabed reflectivity int8 development

## Outcome

Accepted `ncei_km0414_em120_d_datagram_beam_reflectivity_i8` from the raw Kongsberg/Simrad EM120 12 kHz multibeam files of R/V Kilo Moana cruise KM0414 (Honolulu to Honolulu, 2004-06-20 to 2004-07-10) in the NOAA NCEI multibeam archive.

The single primary series is the beam-averaged seabed backscatter strength (BS) that the sonar logs in the old-format depth datagram 'D' (0x44). It is a signed int8 code in 0.5 dB units, one value per valid beam, with pings in stored order and beams in stored order inside each ping.

How it differs from related families:
- **Rejected `ncei_km0405_em120_seabed_image_amplitude_i8`:** that recipe used the 'S' within-beam snippet time series of another cruise, and it cloned RSTN SRS band A. This recipe uses a different datagram and field: one sonar-computed value per beam, tracing a per-ping angular response with a nadir specular peak.
- **Accepted `ncei_tn188_em300_d_datagram_depth_soundings_u16`:** it reads the same datagram type, but from another ship, sonar and cruise, and it emits depth, across-track distance and range, not reflectivity.
- **Accepted `noaa_dcdb_rainier_em304_kmall_mrz_soundings_f32`:** it carries the same physical quantity as float32 `reflectivity1_dB` from a modern EM304. This recipe is therefore new content in a known modality (multibeam sonar), not a new quantity and not a new modality.

## Source and rights

- **Raw files:** `https://data.ngdc.noaa.gov/platforms/ocean/ships/kilo_moana/KM0414/multibeam/data/version1/MB/`, an anonymous Apache listing.
  - 437 `em120-*.mb56.gz` files (MB-System format 56, unmodified Simrad datagram streams, big-endian) plus 12 `em1002-*` files, which are not used.
  - No upstream checksums are published. Each file is pinned by exact byte count (HTTP HEAD, 2026-12-25) and validated by its gzip CRC32/ISIZE and a full datagram scan. The build records each local SHA-256 in the index.
- **MB-System `.inf` companions:** 437 files from `s3://noaa-dcdb-bathymetry-pds/.../KM0414/.../generated/`, MD5-pinned (S3 ETag). They drive the selection rule and the per-file ping and beam cross-check. Nothing from them is emitted.
- **Rights:** the NCEI ISO collection record `gov.noaa.ngdc.mgg.multibeam:KM0414_Multibeam` (81,832 bytes, fetched by the judge 2026-12-25) states only these constraints:
  - not to be used for navigation;
  - raw/preliminary data, to be used with caution;
  - distribution and use liability disclaimers;
  - "Cite as: Rolling Deck to Repository (R2R) (2004): Multibeam collection for KM0414 ... NOAA National Centers for Environmental Information."

  No reuse or redistribution restriction is stated. The NODD terms for the DCDB bucket ("open to the public and can be used as desired", attribution requested, no implied endorsement) cover the `.inf` files. This is the same basis as the accepted TN188 EM300 and Healy EM122 recipes.

## Shape and conversion

Each natural record is one raw EM120 survey-line file, about one hour of logging. Conversion steps:

1. Gzip-stream each file; the decompressed stream is never written to disk.
2. Detect the byte order from the first datagram (big-endian throughout).
3. Walk every datagram (u32 length, STX, type, model, body, ETX, u16 byte-sum checksum), with bounded resynchronisation after framing breaks.
4. Parse a 'D' datagram only if its checksum is valid, its length is 32 + 16·Nv, and its beam numbers are strictly increasing within 1..max beams.
5. Emit beam-entry byte 14 (signed reflectivity) unchanged.

Rules applied:
- A valid-checksum datagram with any model other than 120 is fatal, so EM1002 data cannot enter.
- Exact byte-identical re-logs of an already-seen 'D' datagram are dropped. There were 2, one each in `em120-175-040817-0056` and `em120-181-050737-0069`.
- Empty pings (Nv = 0, 5 in total) contribute nothing.
- The selection rule keeps files whose `.inf` reports at least 50 pings. It excludes two restart fragments, `0087` (2 pings) and `0088` (12 pings across seven modes).
- All depth/range modes are kept, because the 0.5 dB unit does not depend on zres, xyres or the sample rate.
- Rejected beams are absent from the source, and the field has no fill code.
- Depth, distances, angles, range, quality factor, detection window, beam number and all other datagram types are not emitted.

## Accepted output

- Selected source files: 435 of 437 em120 files (1,756,663,368 gzip bytes; 2,960,361,736 decompressed bytes)
- Primary samples: 435; no selected file was skipped
- Kept pings: 111,032 (58 to 1,391 per file, median 247); beams per ping 8 to 191
- Primary values and bytes: 19,856,397 (int8)
- Minimum sample: 10,284 values
- Median sample: 44,450 values
- Maximum sample: 244,561 values
- Value range: -122 to +50 codes (-61 to +25 dB); 168 distinct values
- Most common value: -69, 3.70 % overall (at most 6.1 % in any sample)
- -128 count: 0
- 0 count: 15,943 (0.08 %, a real 0 dB value near the specular peak)
- Strict v2 (driver, full output): verdict OK
  - nearest family `tr_ood:alphaearth_embedding_axis_i8`: fdist 0.157, d_bf 0.354, c_top3 0.085
  - best_bf 2.247 (`zl.delta_int`), production gap -0.52 %
  - no redundant, sibling, fill or interleave flags
- Caveats:
  - The extraction ratio is about 1.1 %, because 'P', 'C', 'A' and 'S' datagrams dominate the raw files and no leaner native source exists.
  - Four files keep 1-2 more valid 'D' pings than the `.inf` record count, in truncated or resync spans: +1/+2/+1/+1 pings, +843 beams. This is within tolerance and documented in the README.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` passes with no warnings.
- **verify.sh:** `bash staging/<id>/verify.sh` (run by the judge) exits 0 in 41 s with VERIFY OK. It matches all 435 samples byte for byte, plus the index fields and manifest totals, using an independent zlib + `struct.iter_unpack` decoder.
- **Independent decode:** the judge's own walker reproduced `em120-172-210814-0001`, `-179-030733-0019`, `-183-155932-0130`, `-188-045939-0239` and `-192-161404-0347` byte for byte.
  - `em120-181-050737-0069` differs by exactly 165 values. That ping, (20040629, 21876968, 53409), appears twice about 30 KB apart with identical bytes, as does the one in 0056.
  - The neighbouring beam fields confirm the offsets: depth 75 m to 4.97 km, symmetric depression angles about nadir, azimuth 90/270, QF 128 and up, increasing beam numbers.
  - The pings show the expected angular response with a nadir specular peak.
- **Distribution:** the aggregate histogram is smooth and unimodal with a specular right tail. There is no clipping, fill or degenerate sample, and no two samples share a sha256.
- **Rights:** the judge fetched the NCEI ISO record and confirmed that only liability, navigation and citation constraints apply.
- **Scripts:** no credentials, and `build.sh` uses local files only.
- **Novelty:** `novelty.py` was run through a /tmp wrapper, because the tool crashes on a bracketed URL in another recipe; the repository tool was not modified. Results:
  - KM0414 appears only in this draft, and there are no parallel drafts.
  - The only prior multibeam backscatter at 8 bits is the rejected KM0405 snippet recipe.
  - The same quantity exists at f32 (EM304 kmall `reflectivity1_dB`), so the novelty is labelled new content in a known modality.
