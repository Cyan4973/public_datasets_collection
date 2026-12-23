# Cloudnet Warsaw HALO Doppler lidar stare velocity and intensity float64 development

## Outcome

Accepted `cloudnet_warsaw_halo_stare_doppler_velocity_intensity_f64`. It is the first coherent Doppler lidar family in the corpus. Nothing comparable exists locally or downstream at any width. The six accepted Cloudnet recipes are ceilometers or backscatter lidars (CHM15k, LD40, CL51, MiniMPL), a visibility sensor (FD12P) and a classification product. The only Doppler radial-velocity families in the corpus come from weather radar (`fmi_radar_ppi_vrad_u8`, NCI u16), which is a different instrument class and width.

## Source and rights

- Source: ACTRIS Cloudnet raw-files API (cloudnet.fmi.fi). Instrument "UW HALO", HALO Photonics StreamLine, serial 0821-213, system ID 213, University of Warsaw RS-Lab (52.21 N, 20.98 E, 112 m). PID https://hdl.handle.net/21.12132/3.c8231fca052b4baa.
- Selection: the 12 UTC `Stare_213_YYYYMMDD_HH.hpl` file on the 1st and 15th of each month of 2024, 24 files. Two slots use the next day: 2024-05-01 (all files still `uploaded`) and 2024-09-15 (partial day only).
- Pinning: each file by uuid, size (48,433,867 to 50,075,403 bytes) and MD5 in `sources.tsv`, which is itself pinned by SHA-256. Per-file API records are re-checked for status, site, instrument uuid, PID and serial.
- Download: 1,176,516,682 bytes, whole files (the endpoint ignores Range).
- License: CC BY 4.0. docs.cloudnet.fmi.fi says "Cloudnet data is licensed under a Creative Commons Attribution 4.0 international licence." The statement is portal-wide with no raw-file exception, the same basis as the accepted LD40, CHM15k, MiniMPL, CL51 and FD12P raw-file recipes. Attribution to ACTRIS Cloudnet and the University of Warsaw is retained.

## Shape and conversion

- Natural record: one hourly stare file, about 3,400 vertical rays (about 1.06 s, 10,000 pulses each) x 333 range gates of 30 m. Each file yields two samples in native ray-major order:
  - `halo_stare_doppler_velocity_f64`: gate-line field 2, `Doppler (m/s)`, f6.4.
  - `halo_stare_intensity_snr_plus_1_f64`: gate-line field 3, `Intensity (SNR + 1)`, f8.6.
- Conversion: each token goes through `float()` and is stored as IEEE-754 float64, little-endian, values unchanged.
- Not emitted: beta (near full entropy), spectral width, and the ray-line time and angle fields.
- Header pins enforced on every file: system 213, 333 gates, 30.0 m, 10 points per gate, 10000 pulses per ray, Stare, resolution 0.0382 m/s, filename and start hour.
- Layout: files from January to mid-July declare the 4-field gate format but write 5 fields. The layout is taken from the data and recorded as (4,5) or (5,5). Velocity and intensity are fields 2 and 3 in both layouts. Apart from this, the headers differ only cosmetically.
- Velocity is physically a spectral-bin index times 0.0382 m/s, but only the decimal is published, and no codes are invented. Decimal-text-to-double follows accepted precedent (fastText vectors f64, the NRW mm-lattice easting f64).
- Content caveat (disclosed): about 8.4% of gates carry aerosol or cloud signal (intensity > 1.02, median |v| 0.15-1.2 m/s). The rest are noise-only gates whose velocity is close to uniform over the ±19.6 m/s lattice. This is the instrument's raw unmasked output.

## Accepted output

- Files: 24. Rays: 81,581 (3,366 to 3,451 per file). Gates per series: 27,166,473.
- Samples: 48 (24 per series).
- Primary values: 54,332,946. Primary bytes: 434,663,568 (217,331,784 per series).
- Median sample: 1,131,201 values (about 9.06 MB).
- Velocity: 1,024 distinct values in every file, range -19.5689..19.5306 m/s, mode share 0.0019-0.0135.
- Intensity: range 0.462-6.524, 46,124-162,710 distinct values per file, mode share about 1.3e-4.
- Strict v2 (driver): verdict OK.
  - Velocity: best_bf 6.49 (top op `zl.tokenize_numeric_sorted`), gap 0.0%. Nearest is `fasttext_cc_crawl_word_vectors_f64` (fdist 0.266).
  - Intensity: best_bf 4.10, gap 2.06%. Nearest is `mast_kepler_fgs_guide_star_centroid_f64` (fdist 0.1497, d_bf 0.32, c_top3 0.82), not a clone.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py`: PASS with no warnings. Values, bytes, sample count and median match the manifest.
- `verify.sh`: I ran it myself; exit 0 in 48 s. The regex decoder reproduces all 48 samples byte for byte from the MD5-checked sources. build.sh and verify.sh use only local files.
- Bytes (`struct`), checked on the Jan 1, Jul 1 and Dec 15 samples:
  - All 200k checked values per sample round-trip through their 4-decimal or 6-decimal form.
  - Only about 0.3-0.5% of velocities and under 0.01% of intensities are float32-exact. These are genuine decimal parses, not float32 widened to double (unlike the GDP drifter and IMAP rejections).
  - Exponent histograms match the claimed ranges.
  - No duplicate rays, and no duplicate samples.
  - The per-file ingest stats cover all 24 files with consistent pins.
- Rights: I read the docs.cloudnet.fmi.fi license section myself. It matches the five accepted Cloudnet raw-file precedents. No credentials appear in the scripts.
- Novelty: `novelty.py --url` crashes under Python 3.14 on an existing malformed recipe URL, so I grepped datasets/, staging/, the registry, pipeline/candidates.tsv, the downstream registry, numeric_datasets and transformer/source_data by hand. None contains a Doppler lidar or HALO family. `--type/--instrument/--archive` reports 0 same type, 0 same instrument and 6 same archive, none of them Doppler. Labelled `new_source`: a new instrument within remote-sensing Doppler velocity, not a new modality.
- Volume: 24 samples per series is acceptable under the soft guidance (about 20), and 217 MB per series already exceeds the roughly 100 MB downstream sub-sample. The source would allow more hours if wanted later.
