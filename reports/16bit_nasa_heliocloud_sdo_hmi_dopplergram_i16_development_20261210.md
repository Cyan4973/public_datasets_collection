# SDO/HMI line-of-sight Dopplergram int16 development

## Outcome

Accepted `nasa_heliocloud_sdo_hmi_dopplergram_i16`. It holds whole full-disk SDO/HMI Dopplergrams (`hmi.V_720s`) from the NASA GSFC HelioCloud SDAC holdings, emitted as the archive's native ZBITPIX=16 stored codes.

This is the first solar velocity-image family in the corpus. The existing solar material is a different quantity:
- `nasa_heliocloud_trace_171_euv_frames_i16`, `nasa_heliocloud_iris_l1_fuv_frames_i16` and `nasa_sdo_aia_synoptic_i32` are EUV/FUV intensity images.
- `nasa_heliocloud_hinode_sotsp_stokes_iquv_i16` holds Stokes spectra.
- The rejected `jsoc_hmi_synoptic_mr_carrington_f32` was a radial-field synoptic map.

The existing velocity rasters (FMI VRAD u8, ITS_LIVE glacier velocity i16) are terrestrial. Novelty kind: `new_quantity`. The measured zlsim breadth is OK: the nearest family is `nsynth_test_notes_i16`, at distance 0.0939 with loss 0.0085.

## Source and rights

- Source: anonymous bucket `gov-nasa-hdrl-data1`, prefix `sdac/sdo/hmi/<YYYYMMDD>/V/`. It is not requester-pays.
- Objects: 25 pinned keys in `sources.tsv`. For each key the file records the size, the S3 ETag (plain MD5 for 2014+; 8 MiB-part `-2` for 2010-2013), Last-Modified, and 14 header facts including DATASUM and CHECKSUM. The per-file SHA-256 is recorded in `download_plan.tsv`.
- Downloaded bytes: 399,934,080.
- License: CC0-1.0. Every header carries `LICENSE = 'CC0-1.0' / http://jsoc.stanford.edu/JSOC_Data_Policy.html`, `SOURCE = 'hmi.V_720s[...]'` and `ORIGIN = 'SDO/JSOC-SDP'`. The JSOC CC0 notice (saved at download, 1,409 bytes) waives all copyright and related rights for the JSOC data series `sdo.X`, `hmi.X` and `aia.X` and for the SDP data products. Attribution is requested but not required. The NASA SDO rules page ("not copyrighted unless explicitly noted") is supporting evidence.

## Shape and conversion

- Natural record: one HelioCloud FITS file, which is one 4096 x 4096 Dopplergram (16,777,216 values), emitted whole, one sample per file.
- Selection: 1 January and 1 July, 2010-07-01..2022-07-01, giving 25 dates over 13 calendar years (solar cycle 24 and early cycle 25). For each date the recipe takes the first V key of the day with QUALITY == 0. That is 00:00:00 TAI on 23 dates and 00:12:00 on the leap-second days 2012-07-01 and 2017-01-01.
- Decode: a pure-stdlib FITS walk, then 4096 `1PB` descriptors, then a RICE_1 decode of each 4096-pixel row tile (BLOCKSIZE 32, BYTEPIX 2, CFITSIO `fits_rdecomp_short` semantics). The stored int16 codes are written little-endian in row-major FITS order. BSCALE 0.5 is not applied. Nothing is widened, cropped or tiled.
- Missing values: the native BLANK -32768 off-disk mask is kept, at 28.8-33.4% per frame and 31.2% overall. Build and verify require the non-blank count to equal header DATAVALS exactly and MISSVALS to equal TOTVALS - DATAVALS. Verify also requires every valid pixel to lie within RSUN/0.5 + 2 px of the centre and no more than 2% blanks inside RSUN - 4 px; the observed count is 0 on all 25 frames.
- Homogeneity: one product, unit, lattice and geometry. All headers come from one HelioCloud processing campaign (DATE 2022-10-23..2023-01-02) with an identical keyword set. The HMI_SIDE1 (12 frames) to HMI_COMBINED (13 frames) camera switch on 2016-04-13 keeps the same observable and lattice. These are HelioCloud's bicubic re-grids, not the JSOC originals. The frames include SDO's radial velocity (the disk median tracks OBS_VR), and the README discloses this.

## Accepted output

- Primary samples: 25
- Primary values: 419,430,400
- Primary bytes: 838,860,800
- Sample size: 16,777,216 values (33,554,432 bytes) each
- Valid code range: -5,491..12,043 (-2.75..+6.02 km/s)
- Disk-median code per frame: 3,665..5,031 (1.83..2.52 km/s)
- Distinct valid codes per frame: 11,869..12,685
- Blank share: 28.81%..33.43% per frame, 31.22% overall
- Build about 54 s; verify about 41 s

## Judge checks

- `python3 tools/autocollect/gate.py staging/nasa_heliocloud_sdo_hmi_dopplergram_i16` passed with no warnings.
- I ran `bash staging/.../verify.sh` myself: `verify ok samples=25 bytes=838860800 blank_share=0.3122`. verify.py is independent of hmi_fits.py; it has its own header walker, DATASUM, ETag and byte-wise Rice decoder, and it byte-compares every sample. I confirmed build.sh reads only local files; discover.py's curl is authoring-only.
- Bytes, read with struct/array on 6 frames:
  - East-to-west disk centre-row means differ by about 2.3 km/s, which is solar rotation.
  - |v - median| rises linearly with radius from ~340 to ~2200 codes, and there are no valid pixels beyond 1 R_sun.
  - The odd-code fraction is 0.500, so the lattice has no gaps or widening.
  - The top valid code holds 0.02% of disk pixels.
  - There are no duplicate rows, and all 25 sample hashes are unique.
  - Decoded min/max match DATAMIN/DATAMAX to half a code, and the non-blank count equals DATAVALS on every frame.
- Rights: I read the saved JSOC CC0 notice and a full header (`LICENSE`, `SOURCE`, `ORIGIN`). The CC0 covers `hmi.X` and JSOC SDP products, which includes this level_2HC product.
- Novelty:
  - `novelty.py --url/--terms` found only HelioCloud-host siblings of other instruments.
  - `--type solar_dopplergram`, `--instrument` and `--archive` each returned 0 matches.
  - A vocabulary grep found no solar velocity images.
  - The downstream `numeric_datasets` and `transformer/source_data` trees have no SDO/HMI material.
- Volume: each record is 33.5 MB, so the 1 GB cap allows at most 29 frames; 25 frames over 13 years is a reasonable pull within that cap. The driver raised no fill warning, and the 31% BLANK is the proven off-disk mask.
