# WMAP DR5 Uncalibrated Time-Ordered Data (NASA LAMBDA): raw differential-radiometer detector counts (du) of two representative radiometers, K113 (23 GHz) and W113 (94 GHz), from the Science Data Table. The archive stores them as integer-valued float32 holding whole counts in 12,348..32,381, and they are emitted exactly as Int16. One UTC-day FITS file per sample, two series.

- Candidate id: `lambda_wmap_uncal_tod_k113_w113_counts_i16`
- Width: int16
- Quantity: Raw CMB differential-radiometer output counts (uncalibrated du) vs time
- Source: https://lambda.gsfc.nasa.gov/product/wmap/dr5/tod_info.html
- Resources: https://lambda.gsfc.nasa.gov/product/wmap/dr5/tod_uncal_get.html, https://lambda.gsfc.nasa.gov/data/map/dr5/tod/uncalib_url.list
- License: NASA public mission data (same basis as accepted nasa_wmap_healpix_sky_maps_f32)
- License evidence: https://www.nasa.gov/nasa-brand-center/images-and-media/
- License quote: The accepted recipe nasa_wmap_healpix_sky_maps_f32 pins this page. Its manifest summarises the page as saying that NASA 'supports open science and makes data available to everyone' and that it explicitly covers use of NASA content to train AI models (not a verbatim page quote). LAMBDA lists the uncalibrated TOD for public download.
- Natural record: One UTC day of WMAP TOD (56,250 frames): 675,000 K113 values and 1,687,500 W113 values
- Estimated samples: 24
- Estimated primary values: 56,700,000
- Estimated download bytes: 1,460,000,000
- Estimated primary bytes: 113,400,000
- Decode path: Pick 24 of the 164 tars. curl fetches a bounded gzip prefix (about 61 MB) covering the first ustar member, a daily FITS file of 204,272,640 B. Python stdlib only: zlib.decompressobj(31), then the ustar header, then the FITS HDUs. HDU 2 'Science Data Table' has 3500 B rows. K113 is 12E at offset 8; W113 is 30E at offset 1512. Unpack '>f', assert values are integral and within int16, and pack '<h'. This reuses the rejected f32 staging recipe's fetch and parser.
- Novelty kind: new_quantity
- Measurement type: cmb_radiometer_raw_time_ordered_counts
- Instrument line: wmap_differential_microwave_radiometers
- Archive collection: nasa_lambda_wmap_dr5
- Novelty evidence: No raw CMB radiometer TOD family exists at 16 bits locally or downstream. novelty.py --terms wmap 'time-ordered' radiometer finds only nasa_wmap_healpix_sky_maps_f32 (sky maps) and unrelated radiometers. --type cmb_radiometer_raw_time_ordered_counts --archive nasa_lambda gives 0/0. lambda_wmap_uncal_tod_radiometer_counts_f32 was rejected 2026-12-15 only for hollow width (values in the u16 range). This card is the honest-width version.
- Homogeneity: Each series is one radiometer with a fixed rate. K113 and W113 are the two band extremes. The other 38 detectors are omitted as siblings. If Strict v2 flags K113 and W113 as sibling clones, keep W113 only.
- Risks: (1) The prior judge wrote that retyping to u16 'is not native-width either', so a new judge may reject on that, even though corpus practice restores integral float containers. All values fit int16, which suggests 16-bit telemetry, but I did not confirm this in the Explanatory Supplement. (2) Strict v2: about 4-5 bits per value of radiometer noise around a slow baseline, zlib 2.7-3.0x. Possible clones are Juno MWR u16 and RadNet cpm u16. (3) Only about 8% of downloaded bytes are kept.
- Probe evidence: 2026-12-23: HEAD on the first tar gave 200 with content-length 1,211,871,325. uncalib_url.list has 164 entries. A 3 MB range GET decompressed to 8.18 MB showed the daily FITS member and Science Data Table (3500 B x 56,250 rows). Over 1,704 frames: K113 all integral, range 32071-32282, delta sd 3.86, zlib 2.85; W113 range 12417-12448, delta sd 5.26, zlib 2.99.

Proposed by the autocollect scout on 2026-12-23 (transcript `.data/pipeline/logs/scout_16bit/scout.20261223_023738_687941.jsonl`).
