# FAIR-MAST RBG visible-bremsstrahlung camera uint16 development

## Outcome

Accepted `fairmast_rgb_bremsstrahlung_camera_u16`, the corpus's first fusion-device material. Each sample is one complete MAST tokamak discharge movie from the RBG 2-D multi-colour visible-bremsstrahlung camera (`rgb`, Imperx IPX-VGA210LCFN), as published in the UKAEA FAIR-MAST level-1 Zarr archive. The values are native 12-bit camera counts stored as little-endian uint16.

Novelty kind: `new_source`. No tokamak, fusion-plasma or FAIR-MAST material exists in `datasets/`, `staging/`, the registry, the ledger or downstream. Sixteen-bit camera frames are a known modality, though (raw Bayer, terrestrial, thermal, diffraction), so this is not a new modality. Measured breadth (zlsim) is OK. The nearest family is `empiar_10318_microed_diffraction_frames_u16`, at distance 0.0869 with loss 0.0635.

## Source and rights

- Source: the public anonymous S3-compatible bucket `https://s3.echo.stfc.ac.uk/mast/level1/shots/<shot>.zarr/rgb/`, documented at https://ukaea.github.io/fair-mast/.
- Pinned objects: 990. Each shot contributes `rgb/.zattrs`, `rgb/data/.zarray` and 64 Blosc/LZ4 chunks, for 465,111,504 bytes in total. Size and MD5 (the S3 ETag) are pinned per object in `sources.tsv`.
- License: CC BY-SA 4.0. The site's License section reads: "Except where otherwise noted, the data hosted in the archive, the contents of the metadata database, and the content of this site is licensed under a Creative Commons Attribution-ShareAlike 4.0 International License." No exception is noted for level-1 shots, and the `rgb/.zattrs` carry no license field. Redistributions must keep share-alike terms and attribute UKAEA / FAIR-MAST (Jackson et al., SoftwareX 27, 2024; IEEE TPS 2025).

## Shape and conversion

- Natural record: one shot's full `rgb/data` array, 99 frames x 480 x 640. It is stored as `<u2`, C order, in chunks of [25,120,160], compressed with Blosc1 v2 LZ4 and byte shuffle.
- Decoding:
  - Each chunk is decoded as Blosc1 LZ4. Full 262,144-byte blocks hold two byte-plane streams, and the short final block holds one stream.
  - A stream whose csize equals its raw size is stored raw.
  - The byte shuffle is undone per block.
- Placement: chunk (t,y,x) goes to frames t*25.., rows y*120.., columns x*160... The Zarr padding frame of the last time chunk is dropped.
- Values are written unchanged as raw little-endian uint16. The original MAST IPX-1 files used a JP2 codec, so the values are the FAIR-MAST level-1 pixels as published.
- Selection (`discover.sh`):
  - Of the 4,547 shots listed in [24000, 29500), 3,456 have an `rgb` group and 2,267 match the pinned settings.
  - Pinned settings: depth 12, exposure 9090 us, gain [6,0], offset [202,208], filter SW/B/B, view Sector9U, no binning.
  - The 2,267 eligible shots are split into 15 windows of equal rank. Each window takes the first shot with a complete chunk set and a lit centre chunk.
  - The realized shots fall in three campaign epochs: five in 2010, seven in late 2011 to January 2012, and three in mid-2013.
- Lens aperture string (f/0.8, f/0.85, f/1.4) and `pre_exp` vary by epoch. They are recorded in `selected_shots.tsv` and change brightness only, not the DN lattice.

## Accepted output

- Primary series: `rgb_camera_frames_u16` (native_numeric, uint16 LE)
- Samples: 15 (shots 24021, 24195, 24476, 24726, 24896, 27251, 27421, 27598, 27765, 27934, 28110, 28282, 28901, 29061, 29285)
- Values per sample: 30,412,800 (60,825,600 bytes)
- Primary values: 456,192,000
- Primary bytes: 912,384,000
- Per-movie statistics:
  - min 0, max 4,047-4,051
  - distinct values 2,555-3,995
  - zero fraction 5.8-21.7%
  - lit frames (mean >= 25 DN) 19-77 per movie, 728 of 1,485 frames in total
- Aggregate decoded SHA-256: `159359b3734cf8046c4bd1c524c1faa384ea9b364591b810175e700e18546095`

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Reproducibility:** I ran `verify.sh` myself (exit 0). The decoder self-test ran 9 decode cases on both LZ4 paths and 7 rejection cases. All 15 samples were re-derived with the pure-Python LZ4 path and independent placement code, then byte-compared, and the index and manifest totals were re-checked. `build.sh` reads only `.data/downloads`. The download log shows 990 objects, MD5-verified, with `validate-downloads ok`.
- **Bytes:** I inspected samples with stdlib `array`:
  - median 8-20 DN; high byte 0 for 91-99% of values
  - the low 3 bits are fully used
  - genuine saturation (about 0.2% at >= 4040) in the 24021 disruption flash, frame 25
- **Seam test:** differences between adjacent pixels across the y/x/t chunk boundaries equal the interior differences (for 28901, row seam 185.96 vs interior 185.93), which confirms the placement.
- **Visual check:** rendered frames from 24021, 27765 and 28901 show coherent fisheye views of the MAST vessel interior with plasma emission.
- **Finding, not in the recipe docs:** the frames are a raw 2x2 colour-filter mosaic, although upstream sets `is_color 0`.
  - The diagonal sites are equal and site (0,1) is 3-30x brighter in lit frames, e.g. 28901 frame 30 gives [88, 562, 75, 89].
  - This fits the Bayer output of the colour ("LC") IPX-VGA210 CCD; the bright red sites likely catch D-alpha light.
  - The mosaic phase and dark level (5-8 DN) are the same in all 15 shots across the three epochs, so homogeneity holds.
  - A future touch of the manifest's `semantic_meaning` and the README should mention the mosaic.
- **Dark frames:** about 51% of frames are dark pre- or post-plasma read-noise frames. They are kept as part of the natural camera record, and the README discloses them.
- **Rights:** I opened the FAIR-MAST License section myself. CC-BY-SA has precedent among accepted manifests. The credential-pattern hits are only the S3 continuation-token pagination and the LZ4 token byte. The data contains no personal content.
- **Novelty:** `novelty.py --url s3.echo.stfc.ac.uk/mast` gives no matches. The tokamak, bremsstrahlung, fairmast and ukaea terms match only this candidate. The type, instrument and archive keys have 0 members.
- **Volume:** one natural record is 60.8 MB, so the 1 GB cap allows at most 16 whole movies. Fifteen, spread over three epochs, is effectively the ceiling without sharding.
