# IMAP MAG L1B burst-mago sensor-X field float64 development

## Outcome

Accepted `imap_mag_l1b_burst_mago_sensor_x_field_nt_f64`.

- **What it is:** the sensor-X magnetic-field component measured by the outboard fluxgate sensor (MAGo) of the dual magnetometer on NASA's Interstellar Mapping and Acceleration Probe (IMAP, Sun-Earth L1).
- **Source product:** the Level-1B burst-mode product `imap_mag_l1b_burst-mago` (CDF_DOUBLE).
- **Shape:** one sample per complete daily (25 h) file.
- **Novelty:** this is the first IMAP MAG material in the corpus at any width, and the first interplanetary-field family at 64 bits. Spacecraft fluxgate magnetometers already exist at 64 bits:
  - `gfz_gracefo_fgm_acal_bnec_f64`: smooth ~1e4 nT field, full mantissas, 1 Hz;
  - `pds_ppi_juno_fgm_perijove_1s_planetocentric_bx_f64`: 0.01 nT decimal lattice, 1 s.

  The novelty is therefore new content in a known modality: a few-nT field, spin-modulated (~15 s), at 64 Hz, on an exact non-dyadic ADC lattice.

## Source and rights

- **Source:** the IMAP Science Data Center anonymous query/download API (`https://api.imap-mission.com/query?instrument=mag&data_level=l1b&descriptor=burst-mago`). `/download/<file_path>` answers with a 302 to a server-generated presigned S3 URL.
- **Pinned files:** 18 files, the highest version per day as of 2026-12-24, v001.0001..v001.0005.
  - Selection: every 16th of the 273 released days 2026-02-01..2026-10-31, the single-cadence 64 vectors/s period.
  - Total 2,853,759,509 bytes. Size and S3 ETag (MD5) are pinned in `sources.tsv`, which is itself SHA-256 pinned.
- **License:** CC0-1.0.
  - NASA Science Data license: "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero."
  - IMAP is a NASA Solar Terrestrial Probes mission; the in-file Project is `STP>Solar Terrestrial Probes`.
  - The SPASE record of IMAP MAG L2 burst data lists the data rights as SPDX `CC0-1.0`.
  - The in-file `Rules_of_use` is pinned and not restrictive.
  - This is the same basis as the accepted IMAP CoDICE, GLOWS, HIT, IDEX and SWE recipes.

## Shape and conversion

- **Decoding:** a pure-stdlib CDF v3 reader walks CDR -> GDR -> zVDR -> VXR tree -> GZIP CVVRs. The reader is copied from the accepted IMAP CoDICE recipe, which took it from the MAVEN recipe.
- **What is emitted:** `vectors` is CDF_DOUBLE `[N, 4]` (x, y, z, range code). Column 0 of every record is written bit for bit as little-endian float64, in stored epoch order.
- **Why X only:**
  - X is a pure lattice: k x 0.00471199662 nT, range 2.
  - Y and Z are axis-mixed by the orthogonalisation and lie off the lattice (lattice share 2e-6, almost all values distinct).
  - The inboard sensor MAGi is a sibling stream and is not used.
- **File-level policy** (identical in build and verify; whole files only, never individual records): monotonic epochs, day window, at least 90% of 24 h x 64/s records, at least 99% of steps at 1/64 s, range code 2 in every record, no fill, on-lattice, at least 200 distinct values. No file was dropped.
- **Width:** CDF_DOUBLE is the publisher's own storage type for L1B. The values are not whole numbers, and only 0.049% are float32-exact (mostly zeros). Against k*STEP evaluated in double, 3% match exactly, 76% are 1 ulp away and 21% are 2 ulp away: the residue of the SDC calibration arithmetic. This matches accepted non-dyadic f64 lattice precedent (IBL wheel encoder, DANDI sniff voltage, KAIST microphone). It does not match the widened-code rejections (WMAP, NAMSS, GDP). Integer counts do exist in the separate L1A product, which could only ever be a separate 16-bit recipe.

## Accepted output

- **Totals:** 1 primary series, `sensor_x_field_nt_f64`, with 18 samples, 103,578,880 values and 828,631,040 bytes.
- **Per-sample values:** 5,760,000 (12 samples), 5,760,256 (5 samples) and 5,657,600 (2026-09-13, which ends early). Median 5,760,000.
- **Range:** most days run from about -7 to +6 nT; 2026-09-29 is the narrowest (-4.93..3.24 nT). The disturbed days are wider:
  - 2026-03-21: -31.37..29.93 nT (k -6658..6352);
  - 2026-05-08: -19.96..18.32 nT;
  - 2026-08-28: -15.04..13.62 nT.
- **Distinct values per sample:** 1,733..12,898.
- **float32-exact:** 50,361 values (0.0486%); per sample 0.009%..0.112%.
- **Lattice fit:** k-integer share 100%, worst deviation 1.8e-12 counts.
- **Strict v2:** OK.
  - Nearest family: `local:noaa_coops_air_temperature:air_temperature_f64` at fdist 0.369 (d_bf 0.31, c_top3 0.32, not a clone).
  - best_bf 17.68, top op `zl.tokenize_numeric_sorted`, gap_pct -0.44.
  - No redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I ran it myself; exit 0 in 2:05. The self-test ran first, then all 18 samples were re-derived byte-exact by the independent walker, and the statistics and manifest totals matched.
- **Bytes:** I inspected 5 samples with stdlib `array`/`struct`.
  - Autocorrelation is -0.99 at lag 480 and +0.99 at lag 960: the spin period (~15 s) at 64 Hz, so this is genuine spin-modulated IMF.
  - Longest constant run is 10 samples, top-value share at most 0.08%, H(k) 11.1-13.4 bits.
  - Each k has exactly one double representation.
  - Only about 0.2% of values have their low 16 mantissa bits all zero, so the width is not hollow.
- **Source check:** I decoded `imap_mag_l1b_burst-mago_20260929_v001.0002.cdf` myself.
  - Range codes: 2 in all 5,760,000 records.
  - Lattice share on the first 500k values: X 1.0, Y and Z 2e-6.
  - The Parents include the pinned calibration file.
- **Index:** every file is continuous: the largest step is 15.68-15.91 ms, with at least 5,657,587 steps at cadence.
- **Rights:** I read both fetched license documents, the NASA CC0 sentence and the SPASE CC0-1.0 data rights. No credentials appear in any script, and build/verify make no network calls.
- **Novelty:**
  - `novelty.py --terms` found no IMAP MAG material anywhere.
  - `--url` crashes on an existing recipe URL (a known tool bug), so I grepped instead: `api.imap-mission.com` appears only in the IMAP CoDICE/GLOWS/HIT/IDEX/SWE recipes.
  - `--type interplanetary_magnetic_field` lists only STEREO IMPACT MAG f32.
- **Minor, non-blocking:**
  - The in-file `UNITS` attribute of `vectors` is blank. nT is supported by the field magnitude (~5 nT at L1; range-2 full scale ~±154 nT) and by the SPASE record for MAG.
  - The manifest provenance says ground software 1.0.32..1.0.38, but 2026-09-29 reports `0.0.0`. That file has the same calibration parent, lattice and ulp pattern, and the version is recorded per sample in the index.
  - The README calls 2026-09-13 a telemetry gap. In fact that file ends early (last epoch +86,599 s) and has no internal gap.
