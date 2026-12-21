# ESA Permafrost_cci v5.0 NH permafrost area fraction uint8 development

## Outcome

Accepted `esacci_permafrost_v5_nh_pfr_ensemble_fraction_u8`: four complete annual Northern-Hemisphere PFR grids from the ESA Climate Change Initiative Permafrost_cci v5.0 permafrost-extent product (DOI 10.5285/d235665772ec4b558e9a89ac85595e71).

PFR is the per-cell permafrost area fraction in integer percent. It comes from the CryoGrid equilibrium ground-thermal model, forced by Terra/Aqua MODIS land surface temperature and run as a small sub-grid ensemble. This is the first permafrost family in the local corpus and, as far as `novelty.py` can see, downstream too.

## Source and rights

- **Source:** the CEDA archive `neodc/esacci/permafrost/data/permafrost_extent/L4/area4/pp/v05.0/northern_hemisphere/`, served by anonymous HTTPS.
- **Files:** the 2003, 2010, 2016 and 2023 `ESACCI-PERMAFROST-L4-PFR-MODISLST_CRYOGRID-AREA4_PP-<year>-fv05.0.nc`. Each is pinned by size and CEDA MD5, for 49,227,458 bytes in total.
- **Licence:** ESA CCI Permafrost terms and conditions. The PDF is 411,777 bytes, pinned by SHA-256 64c0b7de…a9fe, and download.sh fetches it again on every run. It says: "may be used by any user for any purpose", with acknowledgement of ESA CCI and Permafrost_cci and a DOI citation required.
- **Supporting evidence:** the CEDA catalogue says "Public data: access to these data is available to both registered and non-registered users". The dataset's 00README (SHA-256 pinned) points at the same PDF.
- **Excluded:**
  - the 1997-2002 `ERA5_MODISLST_BIASCORRECTED` years, which use a different forcing;
  - the other 17 MODIS-era years, because of the 1 GB cap;
  - `PFR_uncertainty`, the coordinate variables and the Antarctic and mountain products.

## Shape and conversion

- **Natural record:** one annual NetCDF4 file holds one PFR grid of shape (1, 6000, 36000), uint8, `_FillValue` 255, valid range 0..100, units percent.
- **One sample:** the complete stored grid, row-major. Row 0 is 25.005 N because the lat axis ascends; the contradicting GeoTransform attribute is ignored. Column 0 is 179.995 W.
- **Decode:** a pure-stdlib HDF5 reader (h5lite.py, identical to the accepted sea-ice CDR copy except for its header comment). It walks the two-level version-1 chunk B-tree, inflates each of the 216 chunks of 1000x1000 to exactly 1,000,000 bytes, and treats shuffle with element size 1 as the identity.
- **No changes to values:** no remap, crop, tiling or masking. Fill 255 stays in place as the static domain mask (ocean, ice sheet, land outside the model domain).

## Accepted output

- Samples: 4 (2003, 2010, 2016, 2023)
- Primary values and bytes: 864,000,000 (216,000,000 per sample)
- Non-fill cells: 43,130,794 per sample, 172,523,176 in total
- Fill fraction: 0.80032 in every sample, with the mask bit-identical across years
- Lattice share of non-fill cells: 0.999446-0.99945 on {0,14,29,43,57,71,86,100}
- Distinct values: 102 per sample; non-fill values are always within 0..100
- Non-fill cells that differ between years: 16.9% (2010/2016) to 30.1% (2003/2023)
- Aggregate SHA-256: `7a699b87687f1d3fede05e558c1fbe234d6d4dd8f232adf19e3452b61cdc64d9`
- Strict v2: STRONG
  - Compression oracle: best ratio 22.31, top operation zl.delta_int.
  - Production model: gap +0.67%.
  - Nearest family: ncei_asos lowest cloud base u8 at fdist 0.5505. The sea-ice concentration u8 families are at about 0.58.

## Judge checks

- **Gate:** I ran `gate.py` myself. It passed with no warnings.
- **Verify:** I ran `verify.sh` myself and it passed in 61 s. It decodes again by a separate route, byte-compares every block and checks the index, stats and manifest. Its aggregate SHA-256 matches the driver's build.
- **Values at known places**, with stdlib scripts in /tmp:
  - Yakutsk, Prudhoe Bay, Svalbard and the Alps read 100, and Tibet (Amdo) reads 86.
  - Fairbanks degrades from 71 (2003) to 14 (2023).
  - Oslo, Moscow, Madrid, the Pacific, the Greenland summit and the North Pole ocean are fill.
  - Row orientation and placement are therefore correct.
- **No seams at chunk edges:** mean differences between neighbouring cells match those inside chunks, both for rows at r%1000 = 999 and for columns at c%1000 = 999. A native pairing of columns, where even-to-odd neighbours differ by a mean of 1.03 against 4.16 for odd-to-even, comes from the published grid.
- **Histograms:** every year has the same fill count (172,869,206). Codes 101..254 never appear. About 24k off-lattice cells per year are native and negligible. Every lattice level holds at least 1.6M cells.
- **Fill warning (mode share 0.808):** justified. 255 is the documented `_FillValue` and the mask is static and contiguous (about 180 fill/non-fill changes per 36,000-cell row). Dropping or cropping it would be a remap or preparation. This is the accepted ACSPO dt_analysis i8 precedent (fill kept at 0.79-0.87). It is unlike the GHSL BUILT-S rejection, where about 5% of cells were positive in scattered blocks; here 43M non-fill cells per grid fill large land regions over 8 well-populated levels.
- **Duplicates:** the four sample SHA-256 values are distinct, and 17-30% of non-fill cells change between years.
- **Licence:** I read the terms PDF and the 00README myself and fetched the CEDA catalogue page. All three confirm public, any-purpose use of this exact v5.0 NH product. No credentials appear in any script.
- **Novelty:** `novelty.py` (through a wrapper in /tmp that skips one malformed recipe URL) found no permafrost or CryoGrid family. The type, instrument and archive queries each return 0.
- **Sample count:** 4 is limited by the 1 GB cap, since one more 216 MB grid would make 1.08 GB. The years span 2003-2023, and accepted recipes with 3-4 large grids exist (esacci_biomass_v6, sentinel1_grd, nasa_pds_mola_megdr).
