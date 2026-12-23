# KCC Colle Gnifetti LASM ice thin-section microstructure uint8 development

## Outcome

Accepted `pangaea_kcc_colle_gnifetti_lasm_ice_microstructure_u8`. Each sample is one complete native 8-bit grey image from the AWI Large Area Scan Macroscope (LASM): a reflected-light scan of a sublimation-etched vertical thin section of the Alpine ice core KCC (Colle Gnifetti, Monte Rosa, drilled 2013). The etching turns grain and subgrain boundaries into grooves, which image dark, as do air bubbles. Flat crystal interiors form a bright plateau at about 130–136 DN.

No local, registry or downstream family covers ice-core microstructure or LASM imagery. Other 8-bit grayscale microscopy families do exist (DIC, brightfield, SEM, EBSD maps), so this is a new source and instrument rather than a new modality.

## Source and rights

- Dataset: PANGAEA doi:10.1594/PANGAEA.864227 (Kerch, Weikusat, Kipfstuhl, Jansen, Eisen 2016).
- Files are hosted at `https://hs.pangaea.de/Projects/Colle_Gnifetti/LASM/`. They are tape-backed, and `download.sh` polls until each file is staged.
- License: CC BY 3.0. The dataset's own textfile header reads `License: Creative Commons Attribution 3.0 Unported (CC-BY-3.0)`, and `download.sh` refuses a table without that line. The citation is carried in the manifest and README.
- Access is anonymous HTTPS with no credentials. The data contains no personal information.

## Shape and conversion

The PANGAEA table lists 92 thin-section BMPs (25.61–71.80 m, 11.1 GB in total). Two groups are excluded by a fixed rule that is re-derived from the table on every download and build:

- bags 26 and 32: 12 firn sections with open porosity, a different brightness regime;
- bags 80 and 81: 7 sections added on 2018-03-26 as a separate batch.

That leaves 73 ice-section images. The recipe takes every 11th in depth order (population indices 0, 11, …, 66) and pins them in `scripts/selection.tsv`.

Every source is a 'BM' file with these properties:

- BITMAPV4HEADER, 8 bpp, BI_RGB;
- bfOffBits 1146, 50000 px/m;
- a 256-entry identity grey palette;
- bottom-up rows;
- an exact header-implied size, which must also match the server's Content-Range total and the table's kB value.

Because the palette is the identity ramp, the pixel indices are the grey levels. They are written unchanged. Only the BMP row padding is dropped, and rows are put top-down, so image top = ice top as PANGAEA states. Nothing is cropped, tiled, resampled or remapped.

Every image is missing the same 51 codes (5k+4). This is a fixed ×1.25 gain stretch already present in the delivered BMPs, and it is kept as delivered.

## Accepted output

- Series: `kcc_lasm_reflected_intensity_u8` (primary, native_numeric, uint8)
- Samples: 7 (40_02, 48_21, 58_01, 75a_01, 76_41, 94_11, 100_21; 38.577–71.160 m)
- Primary values and bytes: 828,797,509
- Source bytes: 828,859,098
- Shapes (rows × columns): 12,190–22,112 × 6,304–6,464
- Median sample: 124,286,976 values
- Per-sample means: 122.02–132.06; medians: 131–136
- Fraction of zero pixels: at most 3e-6
- Fraction of 255 pixels: 2.6e-5 to 0.0195
- Distinct values: 204–205
- Sample set digest: `2361ce2684478d0b113713a971b7aa97cc69f8e264fa455a028c9a02a6fe95b2`
- Strict v2: OK. Nearest family is local `noaa_gmgsi_legacy_lw_ir_mosaic_brightness_counts_u8` (fdist 0.323, d_bf 0.30, c_top3 0.35). Best depth-3 ratio 2.41, production gap −9.36%, top op `zl.tokenize_numeric_sorted`.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I re-ran it (21.5 s) and it reported all 7 samples ok. Per its source, it does not import the build decoder: it re-hashes the sources against SHA256SUMS, re-parses the headers with its own code, compares every source row byte-for-byte, and recomputes the statistics and manifest totals.
- **build.sh:** confirmed to read only local files (selftest, table re-derivation, `sha256sum -c`, decode). It makes no network calls.
- **Independent decode:** with my own stdlib struct reader I compared 40 random rows per image against the BMPs. All matched, all padding bytes were zero, and the headers were identical apart from w/h, with CSType 0.
- **Value distributions:**
  - 51 codes (5k+4) are absent in every sample. Code 0 is also absent in 58_01 and 75a_01. The README's "205 levels each" is therefore slightly imprecise; the index is correct.
  - Mode share is 5–6%, and mean |dx| is 2.0–3.0.
  - Frame borders at the edges are natural.
- **Visual check:** I rendered 1/16 thumbnails and 800×800 full-resolution crops. They show genuine etched grain and subgrain boundary networks and bubbles. 40_02 is visibly bubblier, which is natural depth variation, not a regime change.
- **Rights:** I read the downloaded table header and confirmed the CC-BY-3.0 line for this dataset.
- **Novelty:**
  - `novelty.py --terms` found nothing relevant. Every 'lasm' hit is a 'plasma' false positive.
  - Type and instrument queries return 0 members.
  - `novelty.py --url` crashes on an unrelated manifest URL (ValueError 'Invalid IPv6 URL', a tool bug). A direct grep of manifests, the registry and the ledger found no use of this source.
- **Volume:** 7 samples, because the 1 GB cap binds at about 118 MB per image and tiling is forbidden. Accepted 7-sample precedents exist (gwosc_o3b_h1_bulk_strain_f64, ctrees_ca2020_naip_tree_height_u8, openorganelle_cosem_er_cnn_prediction_volume_s4_u8).
