# Colle Gnifetti KCC Ice Core LASM Thin-Section Microstructure Images (uint8)

Native 8-bit grey reflected-light images from the AWI **Large Area Scan Macroscope
(LASM)**. They show sublimation-etched vertical thin sections of the Alpine ice core
**KCC** (Colle Gnifetti, Monte Rosa, 4484 m, drilled August 2013). Etching turns grain
and subgrain boundaries into grooves, which image dark, as do air bubbles. Flat crystal
interiors form a bright, near-uniform plateau. One sample is one complete thin-section
image.

## Source and license

- Dataset: PANGAEA doi:10.1594/PANGAEA.864227, with files on `https://hs.pangaea.de/Projects/Colle_Gnifetti/LASM/`.
- License: **CC BY 3.0**. The PANGAEA table header reads
  `License: Creative Commons Attribution 3.0 Unported (CC-BY-3.0) (URI: https://creativecommons.org/licenses/by/3.0/)`.
  `download.sh` refuses a table that lacks this line.
- Required citation:

  > Kerch, Johanna; Weikusat, Ilka; Kipfstuhl, Sepp; Jansen, Daniela; Eisen, Olaf (2016):
  > Large area scan macroscope images of ice core samples (vertical thin sections) collected
  > from the Alpine ice core KCC (2013) [dataset]. Institut für Umweltphysik, Universität
  > Heidelberg and Alfred Wegener Institute, Helmholtz Centre for Polar and Marine Research,
  > Bremerhaven, PANGAEA, https://doi.org/10.1594/PANGAEA.864227.
  > In supplement to: Kerch, J. et al. (2020): Short-scale variations in high-resolution
  > crystal-preferred orientation data in an alpine ice core. ESSOAr,
  > https://doi.org/10.1002/essoar.10503278.1

## Population and selection

The table lists 92 BMPs, one per thin section, 25.610-71.800 m depth, 39-176 MB each,
11.1 GB in total. To keep one acquisition and brightness regime:

- **Excluded: bags 26 and 32** (12 firn sections, 25.6-31.9 m). Their headers match the
  rest, but 300 probed mid-image rows per file show a plateau median of 100-102 DN, with
  roughly 10% of pixels below 8 DN (open pores). From bag 40 down (38.6 m and deeper) the
  median is 132-135 DN. That is a different brightness/porosity regime, the kind of mix the
  EGRIP linescan judge sent back for repair.
- **Excluded: bags 80 and 81** (7 sections at 60.1-60.8 m, "added on 2018-03-26"). All
  seven are exactly 175,689 kB, which suggests a fixed frame from a later scanning session.
  Their headers could not be probed because the files were on tape.
- The remaining **73 images**, kept in table order (strictly increasing depth), form the
  population. The recipe takes **every 11th, starting at index 0**: 40_02, 48_21, 58_01,
  75a_01, 76_41, 94_11, 100_21, over 38.577-71.160 m, about 829 MB. Stride 10 (975 MB)
  and stride 9 (998 MB) would sit at the 1 GB cap. Images are never tiled or cropped.

`scripts/selection.tsv` pins the selection, with labels, depths, kB sizes and URLs.
`download.sh` re-derives it from a fresh copy of the table and fails if the two differ.

Header probes (range GET of the first 1200 bytes) of the 16 files that were online on
2026-12-23 were all identical in format: `BM`, BITMAPV4HEADER (108 B), 8 bpp, BI_RGB,
bfOffBits 1146, 50000 px/m in both axes, 256-entry identity grey palette, bottom-up rows,
width 6304-6624 (some odd, e.g. 6371 and 6325), height 6304-22080.
Pixel size: PANGAEA states 2000 px/cm (5 µm). The header's 50000 px/m is a constant
nominal value.

## Tape staging

Most files sit on tape: `hs.pangaea.de` answers `HTTP 503 ... is loading from tape` until
the file is staged. In probes, staging took about 3 minutes for some files and more than
10 minutes for others. `download.sh`:

1. fetches the table, retrying because that endpoint also returns intermittent 503s;
2. probes each pending file with a 1200-byte range GET, which also queues the tape recall;
3. for each file that answers 206, checks the header (format, palette) and computes the
   exact size, `1146 + ceil(w/4)*4*h`. That size must equal the server's Content-Range
   total and round to the table's kB. The file is then fetched with
   `curl -fL -C - --retry 10 --speed-limit 1024 --speed-time 120` into a `.part` file,
   re-validated and renamed;
4. sleeps 60 s between rounds while files remain pending, with an overall deadline of
   5.5 h (`KCC_LASM_DEADLINE_S`). On timeout it exits non-zero and a re-run resumes;
5. writes `SHA256SUMS` for the 7 BMPs.

There is no substitution rule. The selection stays fixed, and files still on tape are
simply polled longer or picked up by a re-run, so the output stays reproducible.

## Output

- Series `kcc_lasm_reflected_intensity_u8` (primary, `native_numeric`): one
  `<label>.u8` file per image, `height*width` uint8 values, row-major, top row = ice top.
  The palette is not applied because it is the identity ramp. BMP row padding is dropped
  and bottom-up rows are flipped.
- `index/<id>/samples.jsonl` holds one row per image: the standard fields plus shape,
  depth, source file and size, sample sha256, min, max, mean, median, mode, distinct
  values, `zero_fraction` and `frac_255`.
- `filtered/<id>/ingest_stats.json` holds per-sample summary statistics.

Per-sample statistics (filled in at build time):

| label | depth top (m) | shape (h x w) | mean | median | zero frac | 255 frac |
|---|---|---|---|---|---|---|
| 40_02 | 38.577 | 16997 x 6371 | 122.02 | 135 | 0.000000 | 0.000309 |
| 48_21 | 43.573 | 19616 x 6336 | 125.28 | 133 | 0.000001 | 0.000026 |
| 58_01 | 48.902 | 19808 x 6464 | 131.07 | 136 | 0.000000 | 0.019511 |
| 75a_01 | 57.242 | 22112 x 6400 | 132.06 | 136 | 0.000000 | 0.012931 |
| 76_41 | 58.308 | 12190 x 6325 | 125.97 | 135 | 0.000003 | 0.004460 |
| 94_11 | 68.300 | 19712 x 6304 | 129.83 | 135 | 0.000001 | 0.000257 |
| 100_21 | 71.160 | 19776 x 6336 | 125.55 | 131 | 0.000000 | 0.000544 |

Realized: 7 samples, 828,797,509 bytes (sources 828,859,098 bytes). All 7 headers are
identical apart from width and height: bfOffBits 1146, BITMAPV4HEADER, 8 bpp, BI_RGB,
50000 px/m, 256 used/important palette entries. Every image has the same 51 unused codes
(4, 9, 14, ..., 254: every 5k+4), so 205 distinct levels, consistent with a fixed x1.25 gain
stretch in the instrument. That holds across all samples (one acquisition regime) and is
kept as delivered.

## Verification

`verify.sh` does not use the build decoder. It re-checks the source sha256 values,
re-parses each BMP header with its own struct reads, and re-reads every source row by
seek (sample row i = file row h-1-i). Each row is compared byte-for-byte with the sample.
It then recomputes the sample sha256 and the histogram statistics and checks them against
the index. It rejects degenerate images (fewer than 32 grey levels, one value above 50%
of pixels, more than 20% of pixels at 0 or at 255) and duplicate content, and checks
`sample_count` and `total_size_bytes` against the manifest.

`scripts/lasm_bmp.py selftest` round-trips synthetic BMPs with odd widths (7, 13, 6371),
both row orders and non-zero padding bytes, and checks that wrong magic, wrong bpp,
compressed data, a non-identity palette and truncated files are all rejected.

## Novelty and caveats

- No accepted or staged recipe, and no registry entry, covers ice-core thin-section or
  LASM imagery. The nearest local relatives are
  `zenodo_nakhlite_ebsd_band_contrast_slope_u8` (EBSD pattern-quality maps of meteorite
  thin sections: a different instrument and quantity) and the never-accepted
  `pangaea_egrip_visual_stratigraphy_linescan_u8` (dark-field linescan of whole core
  sections: a different instrument, with dark background and bright layers).
- Strict v2 (`tools/autocollect/zlsim.py gate`, run 2026-12-23 on the built recipe): verdict
  OK, not redundant, no sibling clones. Nearest feature distance 0.323 (clone threshold 0.15):
  noaa_gmgsi LW-IR mosaic counts (d_bf 0.30), then tr_ood vg2_issn_saturn_raw_dn_u8 (0.329,
  d_bf 0.13), video luma, JunoCam. The u8 brightfield/DIC microscopy families (remoscope,
  bbbc030) are not among the 10 nearest. Own depth-3 best ratio 2.41 against 2.18 for the
  production compressor (gap -9.4%), top op `zl.tokenize_numeric_sorted`.
- Seven samples sits under the ~20 soft guideline. Each image is about 118 Mpx (more than
  downstream's ~100 MB per-family subsample), so the 1 GB cap, not the population, limits
  the count.
- Depth 38.6-71.2 m still spans bubbly ice near pore close-off (40_02 has more dark
  pixels than the deeper sections). This is the natural progression within one core and
  one scan setting.
