# PANGAEA 904266 monthly global Forel-Ule index uint8 development

## Outcome

Accepted `pangaea_pitarch2019_occci_monthly_forel_ule_index_u8`. It holds the published per-pixel Forel-Ule (FU) water-colour index from Pitarch, van der Woerd, Brewin and Zielinski (2019). The index is derived from ESA Ocean Colour CCI v4.0 merged multi-sensor reflectances.

FU is an ordinal water-colour scale. It runs from 0, the extended class for the bluest water, through 1-3 (indigo/blue open ocean) up to 21 (brown, turbid coastal water). The corpus had no ocean-colour index family at any width, locally or downstream. The nearest ocean-colour family is the continuous log-chlorophyll code of `mpc_sentinel3_olci_wfr_chl_oc4me_u8`. Strict v2 rated this recipe STRONG: the nearest family is at fdist 0.288 and the production gap is -12.2%.

## Source and rights

- Source: PANGAEA doi:10.1594/PANGAEA.904266, which lists 256 monthly NetCDF-4 files from 1997-09 to 2018-12. They are served anonymously from `hs.pangaea.de/Maps/PitarchJ-etal_2019/`, staged from tape (the server answers HTTP 503 until a file is ready).
- License: CC BY 4.0, from the record metadata line "License: Creative Commons Attribution 4.0 International (CC-BY-4.0)". This is the dataset-level license of the record that lists every file used. `download.sh` re-checks this line, the 256-file listing and each pinned file on every run.
- Method reference: Pitarch et al. (2021), ESSD 13:481-490.

## Shape and conversion

- **Natural record:** one monthly file's `FU` variable, which is one complete 1 x 4320 x 8640 global field at 1/24 degree. Rows run north to south; longitudes run from -180 to 180.
- **Acquisition by byte ranges:** the recipe fetches 8 KiB of superblock and root header, 8 KiB of FU object header and B-tree, then exactly the single deflate chunk of FU. That is about 55 MB in total instead of about 1.2 GB of whole files.
  - Every response must be HTTP 206 with the exact Content-Range and the pinned ETag.
  - File sizes, ETags, positions and all 20 chunk SHA-256 values are pinned in `months.tsv`.
- **HDF5 reader:** `scripts/fu_h5.py` is a pure-stdlib walker. It handles superblock v2, v2 object headers (lookup3 checksums verified), compact links, the datatype, dataspace, fill, filter and layout-v3 messages, and the v1 B-tree. Its self-test runs on synthetic files.
- **Conversion:** the float32 pattern of each k.0 maps to uint8 k for k = 0..21, and NaN maps to 255. Anything else stops the build and the verify. This is lossless, and the narrowing goes down to the information's natural width.
- **Excluded:** the continuous `alfa` (hue angle) and `z_SD` (Secchi depth) variables, and the downsampled zips.
- **Month selection:** every 13th month from 1997-09, so all calendar months and all sensor eras are covered.

## Accepted output

- Samples: 20 (199709, 199810, ..., 201703, 201804)
- Values per sample: 37,324,800 (37,324,800 bytes)
- Primary values and bytes: 746,496,000
- Download: 55,203,338 range bytes, of which 54,875,658 are chunk bytes
- Missing (255) fraction:
  - per month from 0.4645 (2004-03) to 0.6446 (1997-09)
  - 0.5327 overall
- Classes per month: 19-22; the union is 0..21
- Valid-pixel distribution: FU 1-3 hold about 75-80%, FU 0 holds 3.7-8.3%, and FU >= 8 holds under about 1.5%.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I re-ran `verify.sh` and it passed. It re-derives every byte from the pinned chunks independently of the build's walker.
- **Raw chunks:** I decoded the 199709 and 201211 chunks myself. The only bit patterns are 0.0..21.0 and NaN 0xffc00000; there are no -0.0, infinities or fractional values.
- **FU=0:** the FU `long_name` attribute, which I extracted from the header ranges, reads "Extended Forel-Ule index ... (0 to 21)". So class 0 is part of the published scale, not an artifact.
- **Geographic sanity (5x5 modes):**
  - S. Pacific gyre = 0, N. Atlantic gyre = 1, Mediterranean = 1-3, Baltic = 6-9
  - Bohai = 8-9, Río de la Plata = 12-16, Amazon plume = 17
  - Sahara and Antarctica = 255
  - The southernmost 200 and northernmost 100 rows are entirely fill.
  - This confirms north-up orientation from lon -180, and correct class semantics.
- **Near-duplicates:** between consecutive samples, 58-66% of pixels valid in both are identical, the mean |difference| is about 0.4 class, and the mask differs on 4-16% of pixels.
- **Rights:** I confirmed the CC BY 4.0 line in the driver-fetched metadata and with my own live probe. The scripts contain no credentials, and `build.sh` uses no network.
- **Novelty:** `novelty.py --terms`, `--vocabulary` and `--type/--instrument/--archive` found no Forel-Ule or OC-CCI family. `--url` crashes on an existing malformed recipe URL ("Invalid IPv6 URL"), so I checked the source host by grep instead.
- **Strict v2:** not redundant; there are no sibling, fill or interleave warnings.
- **Minor text issue:** the manifest's `missing_value_policy` says missing is "about 0.6, more in ... boreal-winter months". The realized values are 0.53 overall, and June/July (about 0.56) are slightly higher than December-February (0.48-0.56). The README gives the correct realized range. The sentence is descriptive only and affects no bytes or checks.
