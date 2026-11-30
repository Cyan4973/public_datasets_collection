# NOAA Ship Rainier RICHARD2023L4 Kongsberg EM304 Raw .kmall Multibeam Bottom-Detection Soundings (#MRZ): Depth, Across-Track Distance, Two-Way Travel Time and Reflectivity, Native Float32

- Candidate id: `noaa_dcdb_rainier_em304_kmall_mrz_soundings_f32`
- Width: float32
- Quantity: Per-beam multibeam echosounder bottom detections from #MRZ datagrams: z_reRefPoint_m (depth below the reference point, m), y_reRefPoint_m (across-track distance, m), twoWayTravelTime_sec (s) and reflectivity1_dB (dB). Each is native float32 in the 120-byte sounding struct, with 800 soundings per ping (dual swath).
- Source: https://registry.opendata.aws/noaa-dcdb-bathymetry-pds/
- Resources: https://noaa-dcdb-bathymetry-pds.s3.amazonaws.com/?list-type=2&prefix=mb/ships/rainier/RICHARD2023L4/multibeam/data/version1/MB/em304/, https://noaa-dcdb-bathymetry-pds.s3.amazonaws.com/mb/ships/rainier/RICHARD2023L4/multibeam/data/version1/MB/em304/0002_20230430_173719_S221_EM304_120.kmall
- License: NOAA Open Data Dissemination (NODD) open data terms; U.S. Government data, free use, attribution requested
- License evidence: https://github.com/awslabs/open-data-registry/blob/main/datasets/noaa-dcdb-bathymetry-pds.yaml
- License quote: NOAA data disseminated through NODD are open to the public and can be used as desired. ... NOAA requests attribution for the use or dissemination of unaltered NOAA data. However, it is not permissible to state or imply endorsement by or affiliation with NOAA.
- Natural record: One raw .kmall survey-line file. Each field is its own series, one sample per file: all MRZ soundings in ping order, including the extra detections.
- Estimated samples: 17
- Estimated primary values: 54,000,000
- Estimated download bytes: 2,170,000,000
- Estimated primary bytes: 218,000,000
- Decode path: Pure-stdlib struct parse of Kongsberg KMALL (public spec). Datagram header: numBytes u32, type '#MRZ', version u8 (3 here). Skip the partition (4 B) and cmnPart (12 B). pingInfo (152 B): numTxSectors and numBytesPerTxSector at +92. Skip the tx sectors. rxInfo (32 B): numSoundingsMaxMain, numBytesPerSounding=120, numExtraDetections at +26, numExtraDetectionClasses, numBytesPerClass. Skip extraDetClassInfo, then read the sounding structs. Offsets in the sounding struct: reflectivity1 +48, twoWayTravelTime +80, z +96, y +100. Probe parse of a 4 MB head (28 pings x 800 soundings) gave z 452..2682 m, TWTT 0.70..4.20 s, y -2166..1418 m, refl -102..5 dB.
- Novelty kind: new_quantity
- Measurement type: multibeam_bathymetry_sounding
- Instrument line: kongsberg_em304_kmall
- Archive collection: noaa-dcdb-bathymetry-pds/mb
- Novelty evidence: No bathymetric sounding family exists locally or downstream. Existing multibeam material: noaa_dcdb_rainier_em2040_seabed_image_i16 (seabed-image backscatter snippets from launch 2802's EM2040 .all files, a different sonar, file format and quantity) and noaa_wcsd_em302_water_column_i8 (water column). These EM304 .kmall files belong to the ship S221 hull system and are not part of the accepted recipe's 36 .all files. novelty.py URL/terms show no kmall or sounding-field matches. No 'multibeam_bathymetry_sounding' type is in the vocabulary.
- Homogeneity: One sonar (hull-mounted EM304 on S221), one survey, one datagram version, one struct layout. Each series is one physical field with fixed units. Exclude the EM2040 .kmall files in the sibling folder (a different sonar and regime). Do not mix fields within a series.
- Risks: Same survey ID and bucket as the accepted i16 seabed-image recipe, which a reviewer may perceive as 'same source'. Mitigation: different files, system, format and quantity. Download-to-output ratio is about 10:1 (4 of about 30 fields of the 120-byte struct). Taking the 17 smallest files means about 2.17 GB of download; all 22 files are 3.85 GB. Depth and across-track are smooth per ping and could fingerprint near DEM- or LAS-like families. TWTT and reflectivity add byte diversity, and the gate only rejects if every series is redundant. Some files may contain #MWC water-column datagrams, which the parser must skip.
- Probe evidence: S3 ListObjectsV2 of em304/ gives 22 .kmall files totalling 3,845,381,924 bytes (12 MB..489 MB). A 4 MB head of 0002_..._EM304_120.kmall shows datagram mix #MRZ 2.9 MB, #SKM 1.0 MB, #SVT, #SPO, #CPO, #SCL, #IIP, #IOP, #SVP. 28 MRZ v3 pings parsed: ntx 8, nrx-info 32 B, nmax 800, nvalid 797-798, 120 B/sounding, 0 extra detections. All field values are physically plausible and about 99% distinct.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_084644_996848.jsonl`).
