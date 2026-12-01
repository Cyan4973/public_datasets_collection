# CANOE Ouster OS1-128 lidar ambient NIR uint16 development

## Outcome

Accepted `canoe_ouster_os1_128_ambient_nir_u16`. It holds native 16-bit passive near-infrared images from the 128-beam Ouster OS1 lidar on the UTIAS ASRL CANOE survey canoe (a lake and a reservoir in Ontario, August 2025). One sample is the `ambient` field of every point in one 10 Hz revolution: 128 beams x 1024 measurement columns.

This family is distinct from the accepted `canoe_oculus_m3000d_imaging_sonar_polar_u8`. That recipe comes from the same bucket but a different instrument: it keeps 8-bit sonar echo codes. This recipe keeps the lidar's passive SPAD photon counts, measured while the 865 nm laser is not firing. The only earlier attempt at this quantity, `hf_durlar_ouster_os1_128_ambient_nir_u16`, was blocked for conflicting licence terms, not for quality. No local or downstream family holds lidar ambient NIR. zlsim verdict: OK, nearest family `nasa_pds_lro_diviner_edr_detector_counts_u16` at 0.0615.

## Source and rights

- Source: anonymous AWS Open Data bucket `s3://canoe-data` (us-west-2), managed by UTIAS ASRL
- Objects: 427 pinned `<sequence>/lidar/<timestamp_us>.bin` keys, each exactly 4,980,736 bytes, 2,126,774,272 bytes in total. Each key is pinned by its single-part MD5 ETag (S3 LastModified 2026-02-14).
- Licence: CC BY 4.0. pycanoe `DATA_LICENSE.md` (290 bytes, SHA-256 `8b05060e93a889bfa0ba6c4ef70553ba03866ffba636db331bd87362ece96043`) says: "The CANOE dataset is licensed under a Creative Commons Attribution 4.0 International Public License". The AWS registry entry `datasets/canoe.yaml` (ManagedBy ASRL, Resource `arn:aws:s3:::canoe-data`) agrees. Attribution goes to UTIAS ASRL.
- Format reference: pycanoe `DATA_REFERENCE.md` (SHA-256 `51d36525227977def692b47d46049da61d833c563f407a050c190b7df3cdd943`). Its `load_lidar()` dtype is x, y, z float64; intensity uint16; timestamp uint64; reflectivity uint16; ambient uint16.

## Shape and conversion

Each natural record is one lidar scan file: 131,072 packed `'<dddHQHH'` records of 38 bytes. The uint16 `ambient` field sits at byte offset 36. The card's offset 34 was the reflectivity field; the builder corrected it.
- **Sample:** bytes 36–37 of every record, copied in file order into one raw little-endian uint16 image of shape [128, 1024].
- **Stored order:** beam-major and staggered, not destaggered. Build and verify both check this on every scan from the record timestamps:
  - row 0 has 1,024 strictly increasing column timestamps spanning 95–105 ms;
  - every row repeats them;
  - record 511 carries the file-name timestamp.
- **Kept:** pixels without a laser return (xyz = 0) are kept, because their ambient value is still valid.
- **Dropped:** intensity (at most about 700) and reflectivity (86–98% zero) would be hollow at 16 bits and are not emitted.
- **Selection:** for each sequence, n = min(60, floor(span / 10 s)) scans at the centres of equal time bins, pinned in `scripts/pins.tsv`.
- **Degenerate rule (shared by build and verify):** fewer than 512 distinct values or a modal value above 50% means skip. No scan was skipped.

## Accepted output

- Pinned scans: 427. Emitted: 427. Skipped as degenerate: 0.
- Scans per sequence: 60 each for 2025-08-20-16-07, -08-20-18-07, -08-21-11-31, -08-21-14-08, -08-28-14-13, -08-28-14-50 and -08-28-16-15; 7 for -08-21-19-16.
- Spacing between kept scans: 10.2–236 s.
- Primary values: 55,967,744
- Primary bytes: 111,935,488 (427 x 262,144)
- Values per sample: 131,072
- Global range: 0–65,535
- Per-scan mean: 1,166–7,543. Per-sequence mean: 1,389–6,114.
- Distinct values per scan: minimum 2,943, median 8,365, maximum 20,241
- Modal fraction: median 0.07%, maximum 1.75%
- Scans containing 65535 (saturation, mostly sun glint in 2025-08-21-11-31): 75
- Scans containing zeros: 10, at most 0.0015% of a scan
- Mean no-return fraction per sequence: 0.72–0.95
- Aggregate SHA-256: `87cc349c3695cf0dd7d27b506e42030c7776c6e77d84e482284b00f078184474`
- Download-to-output ratio: about 5.3%, because each point interleaves seven fields and the bucket offers no field projection.

## Judge checks

- `python3 tools/autocollect/gate.py staging/canoe_ouster_os1_128_ambient_nir_u16` passed with no warnings: 427 samples, median 131,072 values, width 16.
- `bash verify.sh` passed in 48.7 s:
  - the selftest passed: synthetic round-trip through both decoders, and 5 malformed layouts rejected;
  - all 427 samples were re-derived from full struct records and byte-compared;
  - the index fields and source SHA-256 were recomputed;
  - all 8 sequences are present and the manifest counts match.
- `build.sh` reads only `.data/downloads`. `download.sh` is curl-only, resumable and stall-bounded, and contains no credentials.
- I decoded 6 random source scans myself with `struct.iter_unpack('<dddHQHH')`. They equal the stored samples exactly.
- The data is a genuine image:
  - mean neighbour difference is 87–447 along a row and 141–724 between rows, against 809–4,407 for shuffled values;
  - each scan uses 15–242 distinct high bytes, so both bytes of the 16-bit width carry information.
- Consecutive kept scans are not near-duplicates: relative MAD 0.09–0.58, and at most 1.2% of values identical.
- The task listed no fill warnings. Saturation and zeros are native values and recorded per sample.
- Rights:
  - I fetched `DATA_LICENSE.md` live; its SHA-256 matches the pin and it contains the CC BY 4.0 grant sentence;
  - I fetched the AWS registry `canoe.yaml`, which lists CC BY 4.0 for the bucket ARN;
  - HEAD probes of 3 pinned keys returned ETags and sizes identical to `pins.tsv`.
- Novelty:
  - `novelty.py --url canoe-data` found no URL match;
  - a term search for ouster/ambient/canoe/OS1/durlar found only the CANOE sonar recipe (a different instrument) and the blocked DurLAR attempt;
  - `--type lidar_ambient_nir_image --instrument ouster --archive canoe` found 0 matches;
  - the downstream corpus has no matches.
