# WASS Sea-Surface Stereo Image Data Set (Guimarães et al. 2020, Sci. Data 7:145; Ifremer Sextant doi:10.12770/af599f42-2770-4d6d-8209-13f40e2c292f, CC BY): Raw 8-bit Grayscale Left-Camera Frames of the Katsiveli (Black Sea) Oceanographic-Platform Stereo Wave Rig, 2,456x2,058 Uncompressed TIFF, BS_2011 (4 records) and BS_2013 (3 records). One complete frame per sample, about 16 evenly spaced frames per record (about 112 frames). UInt8

- Candidate id: `ifremer_wass_black_sea_stereo_wave_frames_u8`
- Width: uint8
- Quantity: Raw 8-bit machine-vision camera intensity (DN) of the wind-wave sea surface seen obliquely from the platform: sky and reflected-sky radiance modulated by wave slope, sun glint and whitecaps. These are the input frames for WASS 3-D wave-field reconstruction.
- Source: https://sextant.ifremer.fr/record/af599f42-2770-4d6d-8209-13f40e2c292f/
- Resources: https://data-dataref.ifremer.fr/stereo/BS_2011/, https://data-dataref.ifremer.fr/stereo/BS_2013/, https://data-dataref.ifremer.fr/stereo/BS_2013/2013-09-22_13-00-01_10Hz/input/000001_01.tif, https://pmc.ncbi.nlm.nih.gov/articles/PMC7228941/
- License: CC BY 4.0
- License evidence: https://sextant.ifremer.fr/geonetwork/srv/api/records/af599f42-2770-4d6d-8209-13f40e2c292f/formatters/xml
- License quote: <a href="https://creativecommons.org/licenses/by/4.0/">CC-BY (Creative Commons - Attribution)</a>. The data paper also says: 'The raw uncompressed images (8 bit gray scale Tagged Image File TIF ...) for the synchronized left and right stereo cameras' are publicly available in the 'input' folder.
- Natural record: One left-camera frame NNNNNN_01.tif: single-strip-set uncompressed TIFF, 2456x2058, BitsPerSample 8, Compression 1, Photometric 1 (MinIsBlack), 103 strips of 20 rows. 5,054,448 uint8 values, row-major.
- Estimated samples: 112
- Estimated primary values: 566,098,176
- Estimated download bytes: 566,200,000
- Estimated primary bytes: 566,098,176
- Decode path: Plain HTTPS GET of each selected NNNNNN_01.tif (5,055,496 bytes) from data-dataref.ifremer.fr; ranges also work (206 verified). Parse the little-endian TIFF IFD with struct: the IFD sits at the file tail (offset 5,054,456 in both the BS_2011 and BS_2013 files). Check 256=2456, 257=2058, 258=8, 259=1, 262=1, 277=1. Concatenate the StripOffsets/StripByteCounts strips. Pure stdlib.
- Novelty kind: new_modality
- Measurement type: sea_surface_stereo_camera_image
- Instrument line: wass_jai_bm500ge_stereo_wave_rig_katsiveli
- Archive collection: ifremer_data_dataref_stereo
- Novelty evidence: novelty.py --terms stereo wass 'sea surface' ifremer: no URL or archive match. The Ifremer data-dataref server and the Sextant catalogue are unused (--archive ifremer_data_dataref returns 0), and the vocabulary has no sea-surface optical imaging type. The nearest wave-related families are numeric spectra, buoy displacement and model wave height, none of them imagery. Optical stereo wave imaging (WASS) is not in the local or downstream corpus. No registry history.
- Homogeneity: Pinned to one rig: the Black Sea Katsiveli platform BM-500GE JAI cameras, left camera only (the right camera is a symmetric sibling). All 7 BS records share the same file size (4.8M in the listings) and the same TIFF layout (IFD offset 5,054,456 confirmed in both the BS_2011 and BS_2013 files). The AA (Acqua Alta), YS (Yellow Sea) and LJ (9.6 MB frames) records are excluded because they use different cameras, resolutions or layouts.
- Risks: (a) Main risk: Strict v2 or the judge may class this as a 'generic 8-bit grayscale photo'. The probed sea rows are low-contrast (about 36-60, sd about 2-3), with a saturated 255 block in the first rows (about 4 rows in the 16 KB probe). It could clone another narrow-range camera family; gate 2-3 frames first. (b) Frames within a record are highly correlated at 10-15 Hz, so pick widely spaced frames (e.g. index = k*floor(N/16)). (c) The sea state varies only across 7 records from 2 campaigns, a modest scope. (d) The directory listings are large (about 36k entries per record); pin the frame names in download.sh rather than re-listing.
- Probe evidence: 2026-12-23. The Sextant ISO XML lists the CC-BY 4.0 link and the distribution URL https://data-dataref.ifremer.fr/stereo/. The root lists AA_2014, AA_2015, BS_2011, BS_2013, LJ_2018, YS_2017. BS records and their left-frame counts: 2011-10-01 (10,829), 2011-10-04 11:38 (14,376), 13:07 (21,575), 15:30 (21,576), 2013-09-22 (17,982 pairs), 2013-09-25 (21,578), 2013-09-30 (21,578). Each listed frame is 4.8M. A 1-byte range GET of BS_2013 000001_01.tif returned 206, Content-Range .../5055496. Parsed IFD tags: 256=2456, 257=2058, 258=8, 259=1, 262=1, 273=103 strips, 278=20. The BS_2011 2011-10-04_13-07 000000_01.tif header 'II*\0' has its IFD at 0x4D1FF8 (the same 5,054,456).

Proposed by the autocollect scout on 2026-12-23 (transcript `.data/pipeline/logs/scout_8bit/scout.20261223_182812_972457.jsonl`).
