# UMich NCLT (ODbL 1.0 / DbCL 1.0): Segway-Mounted Hokuyo UTM-30LX Planar Laser Range Scans (1,081 Beams per Scan, 40 Hz) from hokuyo_30m.bin, Native Scaled Range Codes (0.005 m, -100 m Offset), Bounded Leading Window of Each of 27 Campus Sessions (2012-2013), UInt16

- Candidate id: `umich_nclt_hokuyo_utm30lx_range_scans_u16`
- Width: uint16
- Quantity: Per-beam planar laser range code from the native NCLT binary log: range_m = code*0.005 - 100. Code 20000 means no return or zero range. 1,081 beams per scan (270 degrees, 0.25 degree steps), scans in time order.
- Source: http://robots.engin.umich.edu/nclt/index.html
- Resources: https://s3.us-east-2.amazonaws.com/nclt.perl.engin.umich.edu/hokuyo_data/2012-01-08_hokuyo.tar.gz, https://s3.us-east-2.amazonaws.com/nclt.perl.engin.umich.edu/hokuyo_data/2012-03-17_hokuyo.tar.gz, https://s3.us-east-2.amazonaws.com/nclt.perl.engin.umich.edu/hokuyo_data/2012-10-28_hokuyo.tar.gz, http://robots.engin.umich.edu/nclt/index.html
- License: Open Database License 1.0 (database) + Database Contents License 1.0 (contents). This is the same grant already accepted for umich_nclt_velodyne_hdl32e_xyz_u16.
- License evidence: http://robots.engin.umich.edu/nclt/index.html#license
- License quote: The NCLT Dataset is made available under the Open Database License (available here). Any rights in individual contents of the database are licensed under the Database Contents License (available here).
- Natural record: One NCLT session's hokuyo_30m.bin log: per scan, a u64 utime followed by 1,081 u16 range codes. Full logs are about 486 MB, so each sample is the bounded leading window of complete scans of one session's log. The log is the first tar member and is read from a gzip prefix range-GET, as in the accepted BAM-prefix pattern. Example: a 6 MB compressed prefix gives about 20 MB, about 9.2k scans, about 3.8 minutes.
- Estimated samples: 27
- Estimated primary values: 270,000,000
- Estimated download bytes: 170,000,000
- Estimated primary bytes: 540,000,000
- Decode path: curl -r 0-<N> on each session tar.gz, then zlib.decompressobj(31) on the prefix. Parse the 512-byte tar header (name '<date>/hokuyo_30m.bin', size). Read records of 8+1081*2 bytes (struct '<Q1081H'); drop the trailing partial scan; check that utime increments are about 25,025 us. Write the codes as u16 LE, with utime optionally as an auxiliary series. The prefix size is pinned per session.
- Novelty kind: new_content_same_modality
- Measurement type: laser_range
- Instrument line: hokuyo_utm30lx_planar_lidar_nclt_segway
- Archive collection: s3.us-east-2.amazonaws.com/nclt.perl.engin.umich.edu
- Novelty evidence: novelty.py on the hokuyo tarball URL matches the same host only, via umich_nclt_velodyne_hdl32e_xyz_u16 (different sensor and different files: Velodyne HDL-32E xyz). The only Hokuyo planar ranges in the corpus are cartographer_backpack2d_hokuyo_ranges_f32 (32-bit float, Deutsches Museum backpack). There is no 16-bit planar range-scan family; at 16 bits, laser_range holds airborne intensity, Kinect depth and Velodyne xyz. Honest classification: same modality (laser_range), new source and lattice at this width.
- Homogeneity: One sensor (the UTM-30LX on the NCLT Segway), one log format, one fixed scale and offset, 40 Hz, 1,081 beams, one campus over 27 sessions in 2012-2013. Use only hokuyo_30m.bin; the URG-04LX hokuyo_4m.bin in the same tarball is a different sensor and is excluded.
- Risks: (1) Same source as an accepted 16-bit NCLT recipe and same sensor model as the accepted 32-bit Cartographer Hokuyo family. The screener may call it new_content_same_modality. (2) Leading windows start at session start, where the robot may be stationary: the probe window was 49% code 20000, and windows in open areas could approach the 80% fill warning, so the builder should check per-sample fill. (3) Values near 20000+ resemble the offset-coded NCLT velodyne xyz codes (same 0.005 m / -100 m encoding). Strict v2 against umich_nclt_velodyne is the key gate risk. (4) The bounded-prefix design must keep the tar member order (verified first for 2012-01-08 only).
- Probe evidence: HEAD on 3 session tarballs: 200, 143,158,479 / 123,464,234 / 144,669,334 bytes; 27 session links on the NCLT page. A 256 KB range-GET of 2012-01-08 decompressed to 1.19 MB. First tar member: '2012-01-08/hokuyo_30m.bin', 486,062,640 bytes. Parsed 547 scans: utime step 25,025 us, codes 20000-25457, 1,130 distinct, 49% code 20000, 70.6% zero first differences, zlib 4.55x. ODbL quote found on the index page.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_16bit/scout.20261216_104920_190536.jsonl`).
