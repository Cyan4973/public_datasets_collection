# Viking Lander facsimile camera broadband high-resolution uint8 development

## Outcome

`nasa_pds_viking_lander_camera_broadband_highres_u8` is accepted. It holds raw images from the four Viking Lander facsimile cameras, taken with the broadband diodes BB1-BB4 at the 0.04 deg high-resolution sampling, from both landers between 1976 and 1982. Each sample is one image event: 512 mirror-elevation lines x N azimuth steps.

This is the first Viking Lander camera material in the local or downstream corpus. The only related family is the accepted `nasa_pds_viking2_seis_event_envelope_u8`, which is a different instrument from a different PDS volume. A facsimile camera, a scanning mirror with a single photodiode, has not been collected before. Its native 6-bit code, stored x4 by the archive, sits on a stride-4 lattice that no other 8-bit image family has.

## Source and rights

- Source: PDS Geosciences Node, PDS4 bundle `urn:nasa:pds:vl_image_raw` v1.0 (labels dated 2024-05-17; images migrated unchanged from the 1997 PDS3 volumes VL1/VL2-M-LCS-2-EDR-V1.0).
- DOI: 10.17189/bj7x-1n17 (Guinness 2024).
- Pinning:
  - All 1,323 selected `.img` and `.xml` files are pinned by IIS listing size and by the bundle MD5 manifest (`urn-nasa-pds-vl_image_raw.md5`, 1,952,814 bytes, MD5 `31a6f9e7a13af77f82a403733196ab02`).
  - Catalogs, inventory and readme are pinned the same way.
- Rights:
  - NASA PDS public archive under the NASA SMD science information policy ("information produced from SMD-funded scientific research activities be made publicly available"; "Mission data are released as soon as possible").
  - The images are NASA/JPL mission data.
  - The bundle readme imposes no restriction.
  - This is the same basis as `nasa_pds_viking2_seis_event_envelope_u8` and `nasa_pds_voyager_iss_saturn_raw_u8`.

## Shape and conversion

Each `.img` holds three objects: an attached PDS3 label, a 256-row SignedMSB4 histogram, and the 512 x N UnsignedByte `Array_2D_Image`.

The recipe takes the offset, Line = 512 and Sample = N only from the PDS4 label. It slices `[offset, offset + 512N)`, which must end exactly at EOF, and writes those bytes unchanged in stored row-major order. There is no division by 4, transpose or tiling. The embedded histogram is checked against the decoded bytes, and every product matches.

Selection is made from `vl1/vl2_catalog.csv`:

- Kept: diode bb1-bb4, `high_resolution_singlet`, target Mars, sampling 0.04. This gives 1,360 rows.
- Removed: 26 rescan-dominated products, mainly fixed-azimuth "variable features" time series.
- Removed: 11 products with missing scans above 50%.
- Result: 1,323 pinned products.

At build, 32 images where one value covers more than 80% of pixels are dropped. Some are blank missing-data frames; the rest are saturated or uniform scenes.

## Accepted output

| Measure | Value |
| --- | --- |
| Pinned products | 1,323 |
| Download | 533,016,091 bytes |
| Primary samples | 1,291 (VL1 bb1-4: 142/167/155/162; VL2: 125/208/148/184) |
| Primary values and bytes | 508,094,976 (uint8) |
| Median sample | 225,792 values (512 x 441) |
| Smallest sample | 32,768 values (512 x 64) |
| Largest sample | 4,096,512 values (512 x 8,001) |
| Off-lattice values | 37,992 (0.0075%), in the trailing 2, 68 and 6 columns of 11b167_bb3, 21f051_bb4 and 22h191_bb4 |
| Zero fraction | median 0.0001; aggregate 0.024; 78 images above 10% |
| Embedded-histogram mismatches | 0 |
| Duplicate payloads | 0 |

The off-lattice values are constant within each column: archived telemetry fill, kept as stored. Zero-filled missing-scan columns are also kept as stored.

Strict v2 (driver) gives **STRONG**:

- Nearest family: `openf1_brake` at fdist 1.02.
- Nearest image-like family: `esa_worldcover` at fdist 1.58.
- best_bf 3.40 (`zl.sparse_num`) against a production geomean of 2.96, a gap of -11.4%.
- No redundant series, no sibling clones, no fill warnings, no interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **Verify:** I ran `bash verify.sh` myself and got `verify_ok samples=1291 excluded=32 total_bytes=508094976`. verify.py is independent of the shared module: it parses catalogs with the csv module and labels with regexes, byte-compares every sample, and checks the exact file set and the manifest totals.
- **Local only:** build and verify have no network calls (grep for curl, urllib, socket and requests finds nothing) and no credentials. `__pycache__` is ignored by `.gitignore`.
- **Bytes, index:** over all index rows I checked widths, dominance, zero fraction, gain and offset settings, years and sols. All 1,291 sha256 values are unique.
- **Bytes, values:** a 1/40 subsample is 100% on the stride-4 lattice. Its mode is 248 (sky saturation, 5%), with broad occupancy of 20-60.
- **Off-lattice values:** I located them by column. They are confined to trailing constant fill columns in 3 products.
- **Visual check:** I rendered 7 samples (4 random, a dark one, a VL2 panorama and 12a003_bb2). All are coherent, correctly oriented Mars scenes with no shear, which confirms the offset and row-major layout. The missing-scan columns and the dark frame are real.
- **Width honesty:** the 6-bit code x4 is the archive's own UnsignedByte representation and is not widened locally. The precedents are the Viking seismometer 7-bit codes and Voyager PWS 4-bit codes.
- **Rights:** I fetched the NASA SMD policy page and read the pinned bundle readme.
- **Novelty:**
  - Term search: only the seismometer recipe and its downstream counterpart hit; no downstream camera family.
  - `--type raw_space_frame`: 14 families, none with the same instrument line or archive.
  - URL mode: `novelty.py --url` crashes on a malformed URL in another recipe (a tool bug, not this candidate). A manual grep finds only the seismometer recipe on this host.
- **Documentation nit (no repair needed):** `products_truncated_vs_catalog = 225` in ingest_stats counts mismatches in both directions. 222 images are 1-3 columns *wider* than the catalog formula and only 3 are narrower (e.g. 22i130_bb4: 4,000 stored vs 6,939 expected). The builder summary's "225 narrower" overstates the truncation. The width is not enforced, so the bytes are unaffected.
