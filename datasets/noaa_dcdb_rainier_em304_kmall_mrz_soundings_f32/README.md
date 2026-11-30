# NOAA Ship Rainier RICHARD2023L4 EM304 .kmall #MRZ soundings (float32)

Native float32 per-beam bottom detections from the `#MRZ` datagrams of the
raw Kongsberg EM304 `.kmall` files that NOAA Ship Rainier's hull-mounted
multibeam (system S221) logged on 2023-04-30 and 2023-05-01, during project
RICHARD2023L4 in the central Pacific (about 2.8 S 171.7 W, about 30-2150 m deep).

Four primary series. Each has one sample per raw survey-line file, and all
four take the same soundings in the same order:

| series | KMALL field | unit | struct offset |
|---|---|---|---|
| `em304_mrz_z_rerefpoint_m_f32` | `z_reRefPoint_m` | m (depth below the reference point, positive down) | +96 |
| `em304_mrz_y_rerefpoint_m_f32` | `y_reRefPoint_m` | m (across-track, positive starboard) | +100 |
| `em304_mrz_two_way_travel_time_s_f32` | `twoWayTravelTime_sec` | s | +80 |
| `em304_mrz_reflectivity1_db_f32` | `reflectivity1_dB` | dB | +48 |

Auxiliary series: `em304_mrz_valid_soundings_per_swath_u16` holds the
number of kept soundings per `#MRZ` datagram, i.e. the boundaries of the
ragged primary vectors. It does not count toward acceptance.

## Source and scope

- Bucket: `s3://noaa-dcdb-bathymetry-pds` (NOAA NODD, anonymous HTTPS),
  folder `mb/ships/rainier/RICHARD2023L4/multibeam/data/version1/MB/em304/`.
- All 22 raw `.kmall` files: 15 lines on day 120 and 7 on day 121, 12-489 MB
  each, 3,845,381,924 bytes in total. This is the whole population, with no
  size threshold. Realized output: 25,186,260 kept soundings out of 26,563,200
  main-swath soundings (5.18 % dropped), in 33,204 `#MRZ` swaths. That is
  100,745,040 bytes per primary series and 402,980,160 bytes of primary output
  (88 samples of 273 KB to 13.6 MB). Per-file figures are in `ingest_stats.json`.
- Excluded:
  - `generated/` (MB-System derivatives);
  - the `em2040/` sibling folder, which holds a different sonar. Its EM2040
    `.all` files from launch 2802 are already collected as
    `noaa_dcdb_rainier_em2040_seabed_image_i16`, a different file format and
    a different quantity (int16 snippet backscatter). It also holds S221
    EM2040 `.kmall` files.
- Pinning: name, size and S3 ETag for each object (5 MiB multipart MD5,
  recomputed locally). The table is in `scripts/em304_kmall.py` (`FILES`) and
  in the manifest resource notes, which `verify_em304.py` parses
  independently.

## License

NOAA Open Data Dissemination terms, from the AWS Open Data registry entry for
the bucket: "NOAA data disseminated through NODD are open to the public and
can be used as desired. ... NOAA requests attribution ... it is not
permissible to state or imply endorsement by or affiliation with NOAA."
U.S. Government survey data. Keep the attribution, and do not present the
extracted fields as unaltered NOAA files.

## Decode

The parser is pure standard-library Python, following the public Kongsberg
KMALL format specification. Every size is read from the datagram itself;
none is hard-coded:

1. Datagram walk. `numBytesDgm` (u32) at the start must equal the trailing
   u32, and `dgmType` must look like `#XYZ`. Unknown types (`#SKM`, `#SVT`,
   `#MWC`, ...) are skipped by length. Every datagram must have
   `echoSounderID` 304, and every `#MRZ` must be `dgmVersion` 3.
2. Partition. If `numOfDgms` > 1, consecutive `#MRZ` parts with the same
   timestamp are re-joined (body after header + partition, before the trailing
   length). No partitioned MRZ was seen in the probes; the self-test covers
   the logic.
3. MRZ body:
   - cmnPart (`numBytesCmnPart`);
   - pingInfo (`numBytesInfoData`; `numTxSectors` and `numBytesPerTxSector`
     at +92) and the tx sectors;
   - rxInfo (`numBytesRxInfo`, `numSoundingsMaxMain`, `numSoundingsValidMain`,
     `numBytesPerSounding`; `numExtraDetections`, `numExtraDetectionClasses`
     and `numBytesPerClass` at +26) and extraDetClassInfo;
   - the `(numSoundingsMaxMain + numExtraDetections)` soundings;
   - `sum(SInumSamples)` int16 seabed-image samples.

   The parts must fill the datagram to within 3 pad bytes (0 in the probes).
4. Both dual-swath datagrams of a ping (rxFanIndex 0/1) go into the same
   series in file order. Inside a datagram, soundings are in soundingIndex
   order.

Observed layout (probes of 3 files): pingInfo 152 B, 4 or 8 tx sectors of
48 B, rxInfo 32 B, 800 soundings of 120 B, 0 extra detections, 2 swaths per
ping. All datagrams are unpartitioned. Mix: `#MRZ` 73-95 % of the bytes, plus
`#SKM`, `#SVT`, `#SPO`, `#CPO`, `#SCL`, `#IIP`, `#IOP` and `#SVP`.

## Missing-value policy (identical in build and verify)

A sounding is kept when its index is below `numSoundingsMaxMain`,
`detectionType == 0` (normal) and `detectionMethod` is 1 (amplitude) or 2
(phase). Dropped:

- rejected detections (`detectionType 2`, `detectionMethod 0`), which carry
  predicted z/y/TWTT values and `reflectivity1 = -100` dB as a sentinel;
- beams with no detection;
- extra detections (water-column targets).

The kept count is cross-checked against the sonar's own
`numSoundingsValidMain`. In most swaths they are equal. In line 0014, 49 of
4,528 swaths keep fewer soundings than `numSoundingsValidMain` (798 soundings
in total, 0.024 % of that file's valid count). In those swaths the sonar counts
a sounding as valid but also flags it rejected (detectionType 2, method 0). The
policy still drops those soundings. The build and the verifier both fail if
more than 0.1 % of a file's swaths keep *more* soundings than
`numSoundingsValidMain` (never observed). They also fail if the total
shortfall exceeds 1 % of the file's summed `numSoundingsValidMain`. The
per-file shortfall counts are recorded in `ingest_stats.json`. The
realized dropped fraction is 0.6 % (line 0002, day 120) to 8.8 % (line 0011)
per file, 5.18 % overall (1,376,940 type-2/method-0 soundings; every main
sounding is either type 0 with method 1 or 2, or type 2 with method 0).
Line 0014 is the only file with a `numSoundingsValidMain` shortfall. The realized
per-file and global fractions and the full `(detectionType, detectionMethod)`
breakdown are in `filtered/<id>/ingest_stats.json`. Kept values are copied
bit-for-bit, and a non-finite kept value is fatal.

## Scripts

- `download.sh`: runs the parser self-test, then checks the S3 listing (all
  22 objects with the pinned size and ETag). It then makes resumable curl
  transfers (`-C -`, stall limits, no `--max-time`) into `.part` files. Each
  file must pass the ETag check and a full datagram validation
  (`em304_kmall.py check`) before it is renamed.
- `build.sh`: runs the self-test and the build. It writes
  `samples/<id>/<series>/<file stem>.bin`, `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh`: `scripts/verify_em304.py` re-decodes every file independently,
  without importing the build module (memoryview datagram walk, strided
  `array('f')` extraction). It then checks:
  - sample bytes, hashes and index fields;
  - stored-float32 min/max/distinct/zero counts;
  - category counts and unframed-byte accounting;
  - manifest totals;
  - physical ranges (z -100..12000 m, |y| < 20000 m, TWTT 0..20 s,
    reflectivity -99.99..80 dB);
  - degeneracy (< 100 distinct values or zero range).

## Notes for reviewers

- Depth and across-track distance are smooth inside each swath. TWTT and
  reflectivity add different byte statistics. The four fields are kept as
  separate series and never interleaved.
- Kept depth varies from 27 m (line 0014) to 2147 m (line 0001), and each
  line covers a different depth band (line 0015: 68-449 m, line 0002:
  885-1966 m), but there is one sonar, one datagram version, one struct layout and one unit
  per series.
- The download-to-output ratio is about 10:1, because 4 of about 30 fields of
  the 120-byte struct are kept and position, attitude and seabed-image samples
  are skipped. The `generated/*.fbt` MB-System files are smaller, but they are
  derived re-encodings, not the native sonar fields.
- Realized ranges of kept values: z 27.0..2146.6 m, y -2496.7..+3250.6 m,
  TWTT 0.071..4.95 s, reflectivity1 -85.6..+76.3 dB. Reflectivity has a thin
  high tail that the sonar labels as normal detections: 21,294 kept soundings
  (0.085 %) are above +10 dB, 518 above +20 dB and 177 above +40 dB, the last
  all in line 0015. They are kept unchanged, because the policy filters only on
  the sonar's own detection flags.
