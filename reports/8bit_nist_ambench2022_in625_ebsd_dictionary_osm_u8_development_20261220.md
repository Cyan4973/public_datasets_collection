# AM Bench 2022 IN625 EBSD orientation similarity map uint8 development

## Outcome

Accepted `nist_ambench2022_in625_ebsd_dictionary_osm_u8` from the NIST Public Data Repository record mds2-2765, version 1.1.1.

The family is the EMsoft 5.0 **orientation similarity map (OSM)**, a per-pixel reliability field from dictionary indexing. For each pixel it is the average number of its top-k matching dictionary entries that also appear in its neighbours' top-k lists, scaled to 0-255.

EMsoft writes it into the CHANNEL5 `.ctf` BC column, and the file banner declares `BC=OSM`. It differs in algorithm and quantity from the accepted Oxford Hough band-contrast family `zenodo_nakhlite_ebsd_band_contrast_slope_u8`.

It also differs from the accepted IN718 sibling `nist_ambench2022_in718_ebsd_euler_angles_f32`. That recipe uses a different record and specimen (mds2-2767, LEROY_0118) and emits only f32 Euler angles and the dot product.

## Source and rights

- Source: NIST RMM record `ark:/88434/mds2-2765` (DOI 10.18434/mds2-2765), version 1.1.1, "AM Bench 2022 IN625 3D Microstructure Reconstructions".
- Files: `Serial Sectioning/Section Data/EBSD_Indexed Sections/LEROY_0113_EBSD_1_Section_<N>_DI_REFINED_masked.ctf`, for N = 96, 106, ..., 596.
  - 51 of the 510 indexed sections.
  - 1,622,585,112 bytes in total.
  - Per-file size and sha256 are pinned in `sections.tsv` from the record's `components[].checksum`.
- Exclusions: the warped and registered `.ctf` copies, the raw pattern HDF5 files, the BSE/optical images and the DREAM.3D reconstructions are not used.
- License: the record lists `license = https://www.nist.gov/open/license` and `accessLevel = public`, and `download.sh` re-checks both on every run.
  - README_2765.txt: "These data are publicly available according to the NIST statements of copyright, fair use and licensing".
  - The NIST license page grants use, modification and derivative works, with acknowledgement of NIST.
  - This is the same grant as the accepted IN718 sibling.
- Access: anonymous HTTPS, which redirects to the nist-oar-cache S3 bucket. No credentials are needed.
- Personal data: none emitted. The author name in the `.ctf` header is not part of the output.

## Shape and conversion

- **Natural record:** one EMsoft `.ctf` map per serial section. Each is 750 x 750 at a 1.0 um step, 562,500 rows in row-major scan order.
- **Header checks:** `download.sh` pins the banner `EMsoft v. 5_0_20220217_; BANDS=pattern index, MAD=CI, BC=OSM, BS=IQ`. It also pins the grid, the single Ni Fm-3m phase, the column line and the corner rows.
- **Row checks in build.sh:**
  - exactly 562,500 rows of 11 tab fields;
  - EMsoft's off-by-one X/Y label sequence: row 0 is (0,0), row k >= 1 is ((k-1) mod 750 + 1, (k-1) div 750);
  - a canonical BC integer from 0 to 255.
- **Output:** each BC value is written unchanged as one byte per pixel. There is no rescaling, clipping or masking.
- **Masked pixels:** pixels with Error = -3 keep their published OSM value.
  - Sections 96-266 are 0.02-0.04% masked.
  - Sections 276, 286 and 296 are 2.7%, 8.1% and 19.1% masked.
  - Sections 306-596 are 24-28.5% masked, mostly a low-OSM band along the top and left edges.
  - The mean over the 51 sections is 16.27%.
- **BS/IQ:** the narrow IQ companion column is deliberately left out.

## Accepted output

- Series `ebsd_osm_u8` (primary, native_numeric, uint8)
- Samples: 51 (one per section)
- Values per sample: 562,500 (750 x 750)
- Primary values and bytes: 28,687,500
- Download: 1,622,585,112 bytes of `.ctf`, plus ~3.8 MB of RMM JSON
- Distinct codes: 112-131 per section, 185 overall
- Top-code share: 3.18%-8.19% per section (overall top code 226 at 3.35%)
- Aggregate decoded SHA-256: `c3f520267fe26d7b8fd83817071e543a9d8829f41c148f711bddb807e9dc6d9c`
- Strict v2: STRONG
  - best_bf 1.465 (top op `zl.sparse_num`), gap_pct -3.11
  - nearest family `statlog_landsat_satellite_u8:landsat_band_red_u8` at fdist 0.6525
  - no redundant, sibling-clone, fill or interleave flags

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself. It exits 0 with verify_status=ok, 51 sections, 28,687,500 bytes, and the aggregate sha256 above.
- **Independent re-parse:** I parsed sections 96 and 446 with my own parser. The BC column matches the sample bytes exactly.
  - The header reads `BC=OSM`.
  - BC equals BS on only 0.3% of rows.
  - MAD (CI) is a separate float field, 0.78-0.88.
- **Values:** I inspected seven sections across the stack.
  - Values sit on the 255·j/80 OSM lattice, plus the /60 and /40 lattices of edge pixels with fewer neighbours.
  - H0 is 5.2-6.0 bits, and the zlib ratio is 0.64-0.70.
- **Row order:** the neighbour difference is smallest at lag 750 (19.3) against lags 749 and 751 (22.5 and 25.0), which confirms the row-major 750-wide order. The Euler angles of adjacent rows are continuous, which confirms it again.
- **Image content:** thumbnails show grain plateaus with low boundaries. In late sections the masked low-OSM border region is real published data and is documented.
- **Near-duplicates:** sampled sections 18 um apart differ by mean |d| of 31-40, with only 4-5% of pixels equal.
- **Rights:** I opened the record's license fields, README_2765.txt and the NIST license page myself.
  - No credentials appear in any script.
  - build.sh and verify.sh use only local files.
- **Novelty:**
  - `novelty.py --terms` finds no use of mds2-2765, LEROY_0113 or OSM, locally or downstream.
  - `--type`, `--instrument` and `--archive` each return 0.
  - `novelty.py --url` crashes on an unrelated malformed recipe URL (a tool bug).
- **Minor documentation imprecision, not blocking:** the manifest and README say "about 110-125 distinct codes per section", but 112-131 are realized.
