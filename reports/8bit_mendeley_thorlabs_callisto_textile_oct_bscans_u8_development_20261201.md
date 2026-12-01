# Thorlabs Callisto textile SD-OCT B-scan uint8 development

## Outcome

Accepted `mendeley_thorlabs_callisto_textile_oct_bscans_u8`. The recipe collects every optical coherence tomography B-scan in Mendeley Data `kddwp4k7ff` version 1 (Sabuncu & Ozdemir, "Optical coherence tomography image dataset of textile fabrics"). It emits each scan as one native 512 x 512 uint8 raster.

This is the first optical coherence tomography family in the corpus at any width. The earlier OCT attempt, `figshare_macular_hole_sdoct_bscans_u8`, came from a different source. It was rejected for measured redundancy against `cov_hillshade` (0.0457) and for LGPL-3.0 image rights. This deposit measures OK in zlsim (nearest family at 0.0705) and is CC BY 4.0.

## Source and rights

- Source: Mendeley Data `kddwp4k7ff` v1, file `FabricOCTData.zip`, fetched by pinned file id `e1f045f7-3b4c-40ab-9ed2-12ccf27ff039`.
- Compressed bytes: 347,783,181
- SHA-256: `59a1ebe8cde80af3b92dd2334ab5e687b43355a3d4824761490ba5197aff3cb0`
- Zip layout: 1,504 entries: 1,476 PNGs, plus 13 directories, 4 `.DS_Store` and 11 `__MACOSX` entries, which are ignored.
- Licence: CC BY 4.0. The Mendeley public-API dataset record gives `data_licence.short_name = "CC BY 4.0"` and the url `http://creativecommons.org/licenses/by/4.0`. That dataset-level licence covers the single deposited file. The data article (Data in Brief 2022, PMC9679701) is also CC BY.
- `download.sh` refetches the record and listing and fails unless the id, version, DOI, licence, file id, size, sha256 and status all still match.
- Instrument: Thorlabs CAL110C1 Callisto spectral-domain OCT with a 930 nm source and a fixed 2 mm scan length x 1.7 mm depth. There was one session: every filename ends `_07172020`. The article says: "raw OCT-B files saved via the ThorImage software program ... do not do any additional image processing or filtering".

## Shape and conversion

Each natural record is one B-scan PNG: a cross-section of the fabric surface at a random location. The PNGs are 512 x 512, 8-bit RGB (colour type 2), non-interlaced, and store the gray value in R = G = B.

Decoder A (build) does the following:
- checks every chunk CRC and allows only the IHDR, IDAT and IEND critical chunks;
- inflates the IDAT stream to the exact expected length;
- undoes filters 0-4 with bpp 3;
- proves R == G == B on every pixel and keeps R.

Decoder B (verify) works independently:
- it uses its own zip central-directory reader and raw inflate, and its own chunk walker;
- it proves the filtered channels are identical, then unfilters one channel with bpp 1;
- every sample must be byte-identical to its output.

Rows are written in depth order from the top (air), each row in lateral scan order. No rescaling, cropping or tiling is applied. The values are ThorImage's log-compressed display gray. Zero is the clipped sub-noise-floor intensity and is kept as data.

## Accepted output

- Primary samples: 1,476: Cotton1 195, Cotton2 140, Cotton3 160, Polyester1 160, Polyester2 168, Polyester3 120, Wool1 173, Wool2 180, Wool3 180.
- Values per sample: 262,144 (512 x 512)
- Primary values: 386,924,544
- Primary bytes: 386,924,544
- Scanline filters observed: 755,712 rows, all filter 0 (none).
- Zero fraction per frame: minimum 0.273941, median 0.420673, maximum 0.582943. Zero is the modal value in all 1,476 frames.
- Frame mean: 17.10 to 54.99. Fewest distinct values in a frame: 249. Every frame reaches 255.
- Aggregate decoded SHA-256: `de2e64a7a68c71c712409e91f5615c14f21cf0f6b6fe49b57f2a40e2da4facb9`
- zlsim: verdict OK. Nearest family: local `nasa_pds_mgs_mola_aedr_shot_energy_u8`, distance 0.0705, loss 0.1433. Mode share 0.4902. No fill warnings.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I re-ran it myself: exit 0. The selftest passed (7 round trips, 15 rejections, 2 zip round trips). All 1,476 samples matched decoder B byte for byte, and the aggregate sha256 matched.
- **Local-only build:** `build.sh`, `verify.sh` and `scripts/*.py` contain no curl or http. The build reads only the local zip, after checking its size and sha256. A grep for credentials found nothing.
- **Bytes** (stdlib inspection of 39 frames across all fabrics):
  - **Histogram:** a zero spike followed by a monotone decreasing tail, with all codes used.
  - **Row profile:** 6-13 all-zero air rows, then a bright surface band, then attenuation with depth.
  - **No overlays:** no constant columns and no non-zero constant rows, so no scale bar or text is burned in.
  - **Not interpolated:** lag-1 correlation is 0.65-0.76, and no adjacent rows or columns are identical.
  - **Not near-duplicates:** consecutive scans share only about 0.55% of nonzero pixels.
  - **Zeros:** fully-zero air rows hold only about 4% of each frame's zeros. The rest lie in fibre gaps and the deep attenuated region, which justifies the zero share as real clipped intensity rather than fill.
- **Rights:** I read the downloaded `dataset_v1.json` (CC BY 4.0, DOI 10.17632/kddwp4k7ff.1) and `files_root_v1.json` (a single zip; size and sha256 match the pins). The PMC article licence is CC BY.
- **Novelty:**
  - `novelty.py --url/--terms`: only same-host Mendeley recipes and this staging draft match.
  - `--type oct_bscan_image` and `--instrument Thorlabs Callisto`: no matches.
  - `--vocabulary`: no OCT type at any width; the nearest types are ultrasound_image and imaging_sonar_frame.
  - Downstream: no OCT family.
  - The figshare macular-hole rejection was based on its own measured redundancy and rights, not a ban on 8-bit OCT exports.
- **Homogeneity:** one instrument, one session, one export and one geometry. Per-fabric statistics overlap closely.
- **Volume:** the whole population (1,476 of 1,476 scans), with all of the downloaded image data kept.
