# FAIR-MAST (UKAEA MAST Tokamak) RBG 2D Multi-Colour Visible-Bremsstrahlung Fast-Camera Shot Movies (Sector 9U, SW/B/B filter, 12-bit), Native UInt16

- Candidate id: `fairmast_rgb_bremsstrahlung_camera_u16`
- Width: uint16
- Quantity: Visible-bremsstrahlung plasma emission intensity, 12-bit camera DN (depth=12), from the MAST rgb camera during tokamak discharges; array rgb/data (time x 480 x 640, <u2)
- Source: https://ukaea.github.io/fair-mast/
- Resources: https://s3.echo.stfc.ac.uk/mast/?list-type=2&delimiter=/&prefix=level1/shots/, https://s3.echo.stfc.ac.uk/mast/level1/shots/28000.zarr/rgb/.zattrs, https://s3.echo.stfc.ac.uk/mast/level1/shots/28000.zarr/rgb/data/.zarray
- License: CC BY-SA 4.0
- License evidence: https://ukaea.github.io/fair-mast/
- License quote: Except where otherwise noted, the data hosted in the archive, the contents of the metadata database, and the content of this site is licensed under a Creative Commons Attribution-ShareAlike 4.0 International License.
- Natural record: One MAST shot's complete rgb movie: level1/shots/<shot>.zarr/rgb/data, 99 x 480 x 640 uint16 (exposure 9090 us, gain 6, filter SW/B/B, view Sector9U), 60.8 MB raw per shot
- Estimated samples: 12
- Estimated primary values: 364,953,600
- Estimated download bytes: 372,000,000
- Estimated primary bytes: 729,907,200
- Decode path: curl the 67 zarr chunks per shot (25x120x160, ~31 MB per shot) from the public S3-compatible endpoint. Decode Blosc1 (lz4, byte shuffle, typesize 2) with a pure-Python LZ4 block decoder plus unshuffle. Full blocks are split into typesize streams, the leftover block is not, and a stream whose csize equals its raw size is stored raw. Reassemble the C-order (t,y,x) array. Verified on two real chunks: exact nbytes, about 0.03 s each. Pin shots via rgb/.zattrs: shape [99,480,640], depth 12, exposure 9090, gain [6,0], filter SW/B/B.
- Novelty kind: new_modality
- Measurement type: tokamak_camera_frame
- Instrument line: MAST RBG 2-D multi-colour visible bremsstrahlung camera (IPX-VGA210LCFN)
- Archive collection: fair_mast_level1
- Novelty evidence: novelty.py --url s3.echo.stfc.ac.uk/mast/level1/shots/ gives no URL matches. 'mast' terms only hit the unrelated STScI MAST archive (JWST, IUE, Mastcam-Z). No tokamak, fusion or plasma-camera material in datasets, staging, registry, ledger or downstream. The type tokamak_camera_frame and archive fair_mast have 0 members.
- Homogeneity: One camera, view, filter, depth, gain and exposure. Settings were identical in shots 24000, 27000, 27500, 28100, 29000 and 29500. Exclude shots with other settings (26000 had 4545 us and 186 frames). Do not mix in rgc, rba/rbb (Photron) or rco (colour).
- Risks: rgb is absent in some shots (25000, 28500, 30000), so probe .zattrs per shot. The source IPX files used a JP2 codec; values are FAIR-MAST level-1 pixels. Some frames are dark (3% zeros, mean 176, max 4049 in one chunk). The LZ4/blosc decoder must be self-tested. Share-alike license. 8-12 shots are enough.
- Probe evidence: Shots 11695-30473 listed. rgb .zarray: <u2 [99,480,640], chunks [25,120,160], blosc lz4 shuffle. Shot 28000 rgb chunks total 30.9 MB. One decoded chunk: 480,000 values, 0..4049, 1594 distinct. The non-camera level-1 signals are float32 (a 32-bit lead).

Proposed by the autocollect scout on 2026-11-29 (transcript `.data/pipeline/logs/scout_16bit/scout.20261129_212806_172130.jsonl`).
