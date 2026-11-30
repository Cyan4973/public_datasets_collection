# EastGRIP (EGRIP) Greenland Ice Core Visual-Stratigraphy Line-Scanner: Dark-Field Scattered-Light Images of 1.65 m Core Sections (8-bit grayscale BMP, PANGAEA 925014) UInt8

- Candidate id: `pangaea_egrip_visual_stratigraphy_linescan_u8`
- Width: uint8
- Quantity: Native 8-bit grey level of light scattered in dark-field illumination by impurities, bubbles, clathrates, cloudy bands and grain boundaries in polar ice. The camera's line-scan intensity runs across the core width (about 2040 px) and down the core depth (about 32,000 lines per 1.65 m section).
- Source: https://doi.pangaea.de/10.1594/PANGAEA.925014
- Resources: https://doi.pangaea.de/10.1594/PANGAEA.925014?format=textfile, https://doi.pangaea.de/10.1594/PANGAEA.925014?format=metainfo_xml, https://download.pangaea.de/dataset/925014/files/2711__1.bmp, https://download.pangaea.de/dataset/925014/files/1460__1.bmp, https://download.pangaea.de/dataset/925014/files/26.bmp
- License: CC-BY-4.0
- License evidence: https://doi.pangaea.de/10.1594/PANGAEA.925014?format=metainfo_xml
- License quote: <md:license id="license21"><md:name>Creative Commons Attribution 4.0 International</md:name><md:URI>https://creativecommons.org/licenses/by/4.0/</md:URI>
- Natural record: One BMP line-scan image of one 1.65 m core section (three 55 cm bags): about 2040-2048 x 31,600-32,300 uint8 px, about 65 MB.
- Estimated samples: 14
- Estimated primary values: 915,000,000
- Estimated download bytes: 920,000,000
- Estimated primary bytes: 915,000,000
- Decode path: curl each BMP (uncompressed, BI_RGB, 8 bpp, 1078-byte header with a 256-entry palette). Pure stdlib: parse BITMAPINFOHEADER with struct, assert bpp=8, compression=0 and an identity grey palette (entry i = (i,i,i), verified on 26.bmp), then copy rows (4-byte padded, bottom-up so flip to top-down). Write raw uint8 width x height per section. Pin per-file sizes and SHA-256 after the first fetch.
- Novelty kind: new_modality
- Measurement type: ice_core_linescan_image
- Instrument line: AWI/NBI Visual Stratigraphy Line Scanner (dark-field illumination, EGRIP field processing 2017-2019)
- Archive collection: PANGAEA (AWI/MARUM) dataset 925014
- Novelty evidence: novelty.py --url https://download.pangaea.de/dataset/925014/files/ --terms 'visual stratigraphy' linescan 'ice core': no matches anywhere, including downstream. --type ice_core_linescan_image --archive pangaea: 0 and 0. No recipe manifest references PANGAEA at all, so the archive is new too. The vocabulary has no ice-core or glaciological optical imaging type; the nearest classes are photographic_plate_scan and sem_bse_image. Feature probe (4 x 256 KB spread windows per image, percentile distance against the 322-family 8-bit library): 1491 m glacial ice (2711__1.bmp) nearest chestxray14 at 0.062, then video luma 0.068. 802 m bubbly/clathrate ice (1460__1.bmp) nearest IUE SWP raw DN at 0.085, then HC18 ultrasound 0.091. 14.6 m firn (26.bmp) is near-black (DN 3-9) and sits only 0.036 from ASOS wind speed, so the firn zone must be excluded.
- Homogeneity: Keep one acquisition setting. The file table has 'Integration' (blank = dark/default, 1 = bright, 2-4) and 'Mod focus level' (blank = 40 mm default; *_24mm/*_32mm variants) columns. Take only rows with both blank, which are the default-exposure images (for example 2711__1.bmp, 1460__1.bmp). Sample sections evenly by depth below about 100 m (bubbly Holocene ice through the glacial cloudy-band zone to about 2100 m) and exclude the near-black firn. Whole images, no cropping.
- Risks: (1) PANGAEA serves these from tape: the first GET returns HTTP 503 with a 'loading from tape' page, then 206/200 after about 1-5 minutes. download.sh needs a retry loop on 503 (for example --retry 30 --retry-delay 30, or an explicit poll) and must reject HTML bodies by checking the 'BM' magic and the exact size. (2) The 1 GB cap allows only about 14 of the roughly 1,800 default images, which is under the ~20 guidance. The records are large, so take whole images and do not tile. (3) Statistics change with depth (firn is near-black; deep glacial ice has about 12% saturated 255 in cloudy bands). The family median distance should be about 0.06-0.085, so compression-equivalence against chest-radiograph or video-luma families is the main breadth risk. (4) Image widths vary slightly (2040 vs 2048). (5) Download equals primary size, about 0.92 GB, because the BMPs are uncompressed.
- Probe evidence: The metainfo XML gives CC BY 4.0, authors Weikusat/Westhoff/Kipfstuhl/Jansen (2020), and depth 14.575-2119.975 m. The ?format=textfile table lists 3,687 binary rows (1,841 with blank Integration). Range GETs after staging: 26.bmp is 64,597,678 B, 2040x31665, 8 bpp, uncompressed, identity grey palette. 2711__1.bmp is 66,012,214 B, 2048x32232, 8 bpp. 1460__1.bmp is 65,656,438 B, 2040x32184, 8 bpp. Value histograms: 2711 has 252 distinct values, 12% at 255, mode 23-28. 1460 has 212 distinct values, mode 0-3. 26 has 45 distinct values, mode 4-8. All windows came from mid-file ranges, about 1 MB per image.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261130_031648_448206.jsonl`).
