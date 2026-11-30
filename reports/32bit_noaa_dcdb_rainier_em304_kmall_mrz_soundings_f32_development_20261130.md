# NOAA Rainier EM304 KMALL #MRZ soundings float32 development

## Outcome

Accepted `noaa_dcdb_rainier_em304_kmall_mrz_soundings_f32`. The recipe holds native float32 per-beam multibeam bottom detections from the `#MRZ` datagrams of every raw Kongsberg EM304 `.kmall` file that NOAA Ship Rainier's hull-mounted system (S221) logged during project RICHARD2023L4, on 2023-04-30 and 05-01 in the central Pacific.

It is distinct from the accepted `noaa_dcdb_rainier_em2040_seabed_image_i16`. That recipe uses the same survey but a different sonar (the EM2040 on launch 2802), a different vendor format (`.all`) and a different quantity (int16 seabed-image snippet backscatter). This recipe is the first bathymetric sounding material in the local or downstream corpus at any width. The multibeam modality was already present through seabed-image and water-column families, so the novelty is a new quantity.

## Source and rights

- Source: `s3://noaa-dcdb-bathymetry-pds/mb/ships/rainier/RICHARD2023L4/multibeam/data/version1/MB/em304/`, read over anonymous HTTPS. NOAA NODD, not requester-pays.
- Files: all 22 raw `.kmall` (15 lines on day 120, 7 on day 121), 12–489 MB each, 3,845,381,924 bytes in total.
- Pinning: each object by name, size and S3 ETag (5 MiB multipart MD5, recomputed locally). The listing must be complete and match all 22 pins before any fetch.
- Excluded: `generated/` (MB-System derivatives) and the `em2040/` sibling folder.
- License: NOAA Open Data Dissemination terms, from the AWS Open Data registry entry for the bucket. The data "are open to the public and can be used as desired"; attribution is requested, and endorsement and claims of unaltered data are not permitted. The statement is bucket-wide, and the survey is U.S. Government (NOAA ship) data. The same basis supports the accepted EM2040 sibling recipe.

## Shape and conversion

- Natural record: one raw survey-line `.kmall` file. Each primary series has one sample per file, giving 22 samples per series.
- Decode: a pure-stdlib KMALL datagram walk. `numBytesDgm` must match at both ends. Every layout size (cmnPart, pingInfo, tx sectors, rxInfo, extra-detection classes, sounding size, seabed-image samples) is read from the datagram, and the MRZ length must close to within 3 pad bytes.
- Observed layout: pingInfo 152 B; 4 or 8 tx sectors of 48 B (automatic depth mode); rxInfo 32 B; 800 soundings of 120 B; 0 extra detections; 2 swaths per ping. There were 0 partitioned datagrams and 0 unframed bytes. Every datagram has dgmVersion 3 and echoSounderID 304.
- Primary fields, each copied bit-for-bit from the sounding struct:
  - `z_reRefPoint_m` at +96
  - `y_reRefPoint_m` at +100
  - `twoWayTravelTime_sec` at +80
  - `reflectivity1_dB` at +48
- Missing-value policy: keep main-swath soundings with detectionType 0 and detectionMethod 1 (amplitude) or 2 (phase). Drop rejected detections (type 2, method 0), which carry predicted geometry and the -100 dB sentinel.
- Cross-check against `numSoundingsValidMain`: 0 swaths with an excess. In line 0014, 49 swaths fall 798 soundings short (0.024 %), where the sonar counts some type-2 beams as valid.
- Auxiliary: a u16 count of kept soundings per swath, which does not count toward acceptance.

## Accepted output

- Source files: 22. MRZ swaths: 33,204.
- Main-swath soundings: 26,563,200. Kept: 25,186,260. Dropped: 1,376,940 (5.18 %; 0.6 % to 8.8 % per file).
- Sounding categories: type0/method1 4,437,160; type0/method2 20,749,100; type2/method0 1,376,940.
- Primary series: 4, each with 22 samples, 25,186,260 values and 100,745,040 bytes.
- Primary total: 88 samples, 100,745,040 values, 402,980,160 bytes.
- Sample size: minimum 68,381 values (273,524 B, line 0002 on day 120); median 1,094,680.5 values; maximum 3,392,490 values (13,569,960 B, line 0014).
- Realized ranges:
  - z: 27.0–2146.6 m
  - y: -2496.7 to +3250.6 m
  - TWTT: 0.071–4.95 s
  - reflectivity1: -85.6 to +76.3 dB. 177 values above +40 dB, all on edge beam 799 of line 0015 and flagged normal by the sonar; kept unchanged.
- Auxiliary: 22 samples, 66,408 bytes.
- Measured breadth (zlsim, by the driver): OK. Nearest per series:
  - z 0.067 (MBARI hydrophone PSD)
  - y 0.054 (AhmedML surface pressure)
  - TWTT 0.045 (downstream ERA5 temperature)
  - reflectivity 0.055 (downstream WMAP weight)

## Judge checks

- `gate.py staging/<id>`: PASS with no warnings (values 100,745,040, bytes 402,980,160, median 1,094,680.5, widths [32]).
- `verify.sh`, run by the judge: exit 0 in 83 s. The independent verifier (no import of the build module; memoryview walk and strided `array('f')`) matched every sample byte-for-byte and matched the index stats, categories and manifest totals.
- Third-party decode: my own struct parse of `0002_20230430_173719_S221_EM304_120.kmall` reproduced the emitted z sample exactly (68,381 values).
- Physical validation of offsets: 2·√(x²+y²+z²)/TWTT has p1/p50/p99 of 1495/1502/1505 m/s, the sound speed in seawater. Within a swath, y runs port to starboard and depth follows sloping terrain.
- Bit-level checks on 16 samples from 4 files:
  - The low byte lane carries about 7–8 bits of entropy.
  - Mean trailing-zero mantissa bits are about 1.0 for z/y/TWTT and 1.4–1.8 for reflectivity, so there is no hidden lattice and no widening.
  - The most common value occurs at most 8 times in 3.4 M; zero counts are 0.
- The dropped soundings carry refl ≈ -100 dB; kept refl never goes below -85.6, so no sentinel leaks into the output.
- No time overlap between the 22 files.
- Rights: I read the AWS registry YAML NODD statement and the bucket readme myself, and found no credentials in any script. `build.sh` reads only `.data/downloads`, and its imports are stdlib only.
- Novelty:
  - `novelty.py --url noaa-dcdb-bathymetry-pds`: no matches.
  - Term search: only the EM2040 seabed-image, EM302 water-column and CSB lon/lat families.
  - `--type multibeam_bathymetry_sounding --instrument kongsberg_em304_kmall --archive noaa-dcdb-bathymetry-pds/mb`: 0 hits.
  - Vocabulary: no bathymetric sounding type at any width, locally or downstream.
