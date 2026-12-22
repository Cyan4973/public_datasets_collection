# NOAA@NSIDC G10022 ESSA AVCS film mosaics uint8: development report

## Outcome

`nsidc_g10022_poes_film_vis_brightness_counts_u8` is accepted. It is the first collected digitization of analog weather-satellite film: the daily Northern-Hemisphere visible mosaics of the first-generation U.S. operational polar satellites ESSA-3, -5, -7 and -9 (Advanced Vidicon Camera System). ESSA photographed these mosaics to 35 mm film; NOAA NCEI archived the film and NSIDC scanned it in 2018. Each sample is the complete native uint8 `vis_brightness_raw` ("Digitized raw brightness count") variable of one NetCDF4 file, written unchanged.

The novelty label is `new_source`. Scanned photographic emulsion already exists in the corpus at 16 bits (HDAP Walz lunar glass plates, both locally and downstream), so this is not a new modality. Nothing comparable exists at 8 bits, and Strict v2 finds no clone.

## Source and rights

- Source: Campbell, G. 2019, *NOAA POES Global Visible and Infrared Band Data from ESSA (1966-1972) and NOAA (1972-1978) Satellites*, Version 1 (G10022), NOAA@NSIDC, doi:10.7265/N5PN93TV.
- Files: anonymous HTTPS at `https://noaadata.apps.nsidc.org/NOAA/G10022/<YYYY_MM>/poes.ESSA-N.film.north.VIS.YYYY.MM.DD.nc`.
- Pins: `selection.tsv` pins all 59 files by month, filename, byte size, raster dimensions and sha256.
- Download size: 684,469,085 bytes.
- Rights: the imagery is ESSA/NOAA operational film from the NOAA NCEI archive, a U.S. Government work. The pieces of evidence are:
  - The NSIDC landing page states only "As a condition of using these data, you must cite the use of this data set."
  - Every file carries `license = "No constraints on data access or use."` and `publisher_name = "NOAA National Centers for Environmental Information"`. Build and verify assert the license string on every file.
  - This is the same basis as the accepted `nsidc_g02172_nic_weekly_ice_chart_total_concentration_u8` and `noaa_ims_snow_ice_cover_u8`. The citation is kept in the manifest.

## Shape and conversion

- **Natural record:** one daily hemispheric mosaic file is one sample. There is no tiling and no concatenation.
- **Selection:**
  - Platforms and medium: ESSA-3/5/7/9 AVCS, film or glossy print, Northern Hemisphere, VIS.
  - Resolution: only high-resolution scans, with min(ny, nx) ≥ 2400. The ~1340 px and ~580 px low-resolution scans are a different digitizing regime and are excluded.
  - Months: one file per calendar month, the one closest to the 15th.
  - Missing months: 12 months have no ESSA file in the archive (the ITOS-1/NOAA-1 era), and 1968-04 has only low-resolution scans.
  - Left out: IR bands, the southern hemisphere, the ITOS/NOAA scanning radiometers and the 1974-78 halftone prints.
- **Decode:** a pure-stdlib HDF5 reader (superblock 0, v2 object headers, dense links, version-1 chunk B-tree).
  - Each chunk is filtered by shuffle(1), which is the identity for 1-byte elements, and deflate. It is inflated with adler32 and exact-length checks.
  - The edge band is trimmed, and the image is written row-major (raw_y, raw_x).
- **Not applied or not emitted:** the 256-entry `count_normalization` table is not applied. `vis_norm_remapped`, `flag_*` and the int16 `lat`/`lon` arrays are not emitted.
- **Independent check:** verify resolves the variable through the creation-order link index and assembles the image with a second, band-wise assembler, then byte-compares every sample.

## Accepted output

- Samples: 59 (ESSA-3: 13, ESSA-5: 7, ESSA-7: 6, ESSA-9: 33), 1966-12-15 .. 1972-11-10
- Primary values = bytes: 511,289,930
- Values per sample: min 5,808,100, median 8,122,500, max 12,600,000
- Raster dimensions: ny 2410–3561, nx 2410–4200
- Code usage: 36 images use 235–256 distinct codes, 20 use 170–183 and 3 use 196–222
- Largest single-code share per image: median 0.075. It is at most 0.26 except in four 1970 ESSA-9 large-print scans, where the blank print area (code 255) covers 0.49–0.54.
- Strict v2: OK, with no redundant, sibling, fill or interleave flags.
  - Nearest family: `tr_ood:mola_aedr_first_channel_energy_u8`, fdist 0.245, d_bf 0.146, c_top3 0.104.
  - This series: best_bf 2.175 (top op `zl.range_pack`), gap_pct -4.69.

## Judge checks

- `python3 tools/autocollect/gate.py staging/nsidc_g10022_poes_film_vis_brightness_counts_u8`: PASS, with no warnings.
- `bash staging/.../verify.sh`, run by me: exit 0.
  - The self-test and 59 independent re-decodes ran, each byte-identical to the stored sample.
  - Index fields, the duplicate-content check, floors, cap and manifest totals all match.
- `build.sh` uses only local files. `g10022.py` and `h5lite.py` import no network modules. `discover.py` runs curl but is documentation-only and never called. No credentials appear in any script.
- **Bytes:**
  - I rendered thumbnails of 6 samples spread over 1966–1972, plus 1:1 centre crops.
  - All show genuine polar mosaics with swath seams, grid, coastlines, step wedge and film border.
  - Annotation reads upright, so the orientation is correct, and no chunk bands are misplaced.
- **Gapped histograms:** I checked whether the gaps come from a local remap. All 183-code images share an identical gap structure (148/21/5/4 steps of 1/2/3/4), which points to an upstream scanner tone curve in the published files.
- **Rights:**
  - I fetched the NSIDC landing page myself; it sets only a citation condition.
  - I read the global attributes of two files with the recipe's reader: license, publisher NCEI, film_source ESSA, media `film_or_glossy_print`, instrument AVCS.
- **Novelty:**
  - `novelty.py --url` crashes on an unrelated recipe URL containing brackets (a tooling bug). I re-ran it from /tmp with a guarded URL parser.
  - There is no G10022 or ESSA-film material in datasets, staging, the registry, the ledger or downstream. Same-host hits are other NSIDC products (IMS, G02172, SNODAS).
  - The type, instrument and archive queries return 0 matches.
- **Homogeneity:**
  - One quantity, one digitizing project, one platform family and medium, one band and one hemisphere.
  - The tone-curve and pixel-scale differences are properties of the delivered product, not mixed regimes.
