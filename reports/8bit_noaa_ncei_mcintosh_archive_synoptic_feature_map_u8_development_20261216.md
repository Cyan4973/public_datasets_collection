# McIntosh Archive solar synoptic feature-map uint8 development

## Outcome

Accepted `noaa_ncei_mcintosh_archive_synoptic_feature_map_u8`. It holds per-pixel feature codes from the digitized McIntosh Archive Level-3 hand-drawn Carrington-rotation solar synoptic maps distributed by NOAA NCEI (doi:10.7289/V5765CCQ).

- This is the corpus's first solar feature-cartography material: positive/negative magnetic polarity regions, coronal holes and their boundaries, polarity-inversion lines, filaments, sunspots and plage centres on a Carrington longitude x latitude grid.
- Categorical class rasters are already in the corpus (ChromHMM states, MRMS precipitation flags, Cloudnet target classes, ESA WorldCover downstream). Novelty is therefore recorded as `new_source`, not `new_modality`.
- Strict v2 breadth verdict: OK. The nearest family is `encode_roadmap_chromhmm18_state_bins_u8` at fdist 0.3229, d_bf 0.73, c_top3 0.75; best_bf 59.2, gap_pct 43.5.

## Source and rights

- Source: `https://www.ngdc.noaa.gov/stp/space-weather/solar-data/solar-imagery/composites/synoptic-maps/mc-intosh/ARCHIVE/LEVEL3FITS/`. The listing holds 859 maps: 600 classic suffix-less maps CR1487-CR2086, 132 Kodaikanal `k` maps and 127 `DO` maps.
- Kept: classic maps only, CR1487 + 12k for k = 0..49 (CR1487..CR2075, 1964-10..2008-09).
- Download: 50 `.fits.gz`, 18,444,048 bytes. Exact sizes and shapes are pinned in `sources.tsv`, and per-file SHA-256 is recorded by `download.sh` and enforced by `build.sh` and `verify.sh`.
- Legend: `documentation/software/patmapcolortable.pro`, choice 0, sha256 `94a562ae...08fc` pinned.
- License: CC0 1.0, from the data.gov catalog record "Synoptic Maps Composites Observed from McIntosh" (publisher DOC/NOAA/NESDIS/NGDC). `download.sh` requires the CC0 URL on that page.
  - The NCEI ISO record distributes the `mc-intosh/` directory. Its only constraint texts are a liability disclaimer and a citation request.
  - The originator is NOAA SEL (US Government).
  - Caveats: the HAO/NCAR digitization has no separate rights statement, and data.gov's accessLevel reads `non-public`, contradicting the anonymous distribution. The same evidence pattern was accepted for `ncei_itrdb_tree_ring_width_um_u16`.

## Shape and conversion

- Natural record: one Level-3 FITS file per Carrington rotation.
- Conversion: the gzip stream is inflated with its CRC checked. The primary header must be SIMPLE=T, BITPIX=8, NAXIS=2, CTYPE Longitude/Latitude, with no BZERO, BSCALE or BLANK.
- The NAXIS1*NAXIS2 data bytes are written unchanged, longitude fastest, first row at latitude -90.
- The FULL/LONG/LAT/POL extensions are ignored.
- Each map keeps its own shape, 3947-4044 x 1992-2044.
- Any code outside {0,2..13}, a shape or CAR_ROT mismatch, or a SHA-256 mismatch is fatal. No file is skipped.

Era composition:

| era | maps | code shares |
|---|---:|---|
| mag_field_only | 13 | 4: 0.476, 7: 0.461 (CH codes only from CR1679/1691) |
| mag_ch | 37 | 3: 0.122, 4: 0.381, 6: 0.122, 7: 0.326, 8: 0.019 |

Code 12 is the archive's own map-border frame, about 1% of every map.

## Accepted output

- Primary samples: 50
- Primary values / bytes: 402,894,461
- Minimum sample: 7,950,057 values
- Median sample: 8,062,084 values
- Maximum sample: 8,070,143 values
- Realized code set: {2,3,...,13}
- Per-map mode share: 0.29-0.59, with 7-12 distinct codes per map

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: re-run by me, `verify ok`. The independent zlib decoder and card parser match every sample byte for byte.
- `build.sh`: confirmed to read only local files (no curl or urllib). No credentials appear anywhere in the recipe.
- Bytes, inspected with stdlib Python:
  - Row run-length scans and coarse renderings show polar coronal-hole caps of opposite sign (north positive in CR1883, 1994, consistent with the A>0 epoch and the -90 first-row orientation).
  - Interiors are polarity bands separated by neutral-line runs.
  - Code 12 is exactly 10 full rows at each polar edge and never appears in interior rows.
  - Neighbouring selected maps agree on only 30-71% of coarse-grid pixels, so there are no near-duplicates.
- Headers: the full headers of CR1619 and CR1631 ("missing map", MAPPER "No original") show reconstructions by archive staff (RHM/IMH, 2019) from Mt Wilson/KPNO data with the same code table. They are kept as the same product; their provenance is in the index.
- Legend: indices 4/7/9/11/12/13 confirmed against the pinned `patmapcolortable.pro`.
- Rights: confirmed from the stored data.gov page (`"license": "https://creativecommons.org/publicdomain/zero/1.0/"`) and the stored ISO record (constraint texts and distribution link to `mc-intosh/`).
- Novelty:
  - `novelty.py --terms` finds no McIntosh or NGDC solar-map material locally or downstream.
  - `--type/--instrument/--archive` returns 0/0/0.
  - `--url` crashed on an unrelated malformed recipe URL (a tool bug), so I grepped manifests by hand: the only NGDC STP recipes are ionosonde and RSTN radio recipes.
