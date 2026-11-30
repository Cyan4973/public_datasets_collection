# FAIR-MAST (UKAEA MAST Tokamak) Photron Bullet Camera A (rba) Fast Visible-Camera Shot Movies, Native 8-bit, UInt8

- Candidate id: `fairmast_rba_photron_fast_camera_u8`
- Width: uint8
- Quantity: Plasma visible-light emission intensity in native 8-bit Photron high-speed camera pixel counts (FAIR-MAST level-1 pixels, depth=8). Edge-plasma, filament and ELM dynamics are viewed by a fast camera on the MAST spherical tokamak.
- Source: https://ukaea.github.io/fair-mast/
- Resources: https://s3.echo.stfc.ac.uk/mast/level1/shots/27000.zarr/.zmetadata, https://s3.echo.stfc.ac.uk/mast/level1/shots/27000.zarr/rba/.zattrs, https://s3.echo.stfc.ac.uk/mast/level1/shots/27000.zarr/rba/data/3.1.1
- License: CC-BY-SA-4.0
- License evidence: https://ukaea.github.io/fair-mast/
- License quote: Except where otherwise noted, the data hosted in the archive, the contents of the metadata database, and the content of this site is licensed under a Creative Commons Attribution-ShareAlike 4.0 International License (as quoted in the accepted fairmast_rgb_bremsstrahlung_camera_u16 manifest).
- Natural record: One MAST discharge (shot): the full rba/data movie (time x height x width, uint8), reassembled from its Zarr v2 Blosc1/LZ4 chunks. Shot 27000: 115 x 1024 x 1024 (~120 MB). Shot 29000: 28 x 256 x 512. Shot 26500: 141 x 784 x 640.
- Estimated samples: 40
- Estimated primary values: 400,000,000
- Estimated download bytes: 420,000,000
- Estimated primary bytes: 400,000,000
- Decode path: Anonymous HTTPS GET of the Zarr objects (.zattrs, data/.zarray, chunks). Blosc1 header (16 bytes plus block starts). With typesize 1 the byte-shuffle is a no-op. Per-block LZ4 raw-block decode in pure Python (~25 lines; validated here on three real chunks, each decoded to exactly its declared nbytes: 983040 and 642816). Reassemble chunks in C order. The same decode family as the accepted fairmast_rgb u16 recipe, minus the 2-byte unshuffle.
- Novelty kind: new_content_same_modality
- Measurement type: tokamak_camera_frame
- Instrument line: mast_photron_bullet_camera_a_rba
- Archive collection: fair_mast_level1
- Novelty evidence: tokamak_camera_frame exists only at 16 bits (fairmast_rgb_bremsstrahlung_camera_u16: a different camera, the 12-bit RBG bremsstrahlung imager). No 8-bit tokamak or plasma-camera family exists, locally or downstream (novelty.py --list-width 8). The same shot stores also back staging:fairmast_xsx_tcam_soft_xray_f32 (a 32-bit photodiode, a different group). rba is a separate camera, file and group (Photron bullet A, IPX rba0NNNNN.ipx), not a column slice of the accepted recipe's objects. No registry or ledger row for rba/rbb.
- Homogeneity: Camera settings vary by shot: shape [115,1024,1024] exp 1000 us (27000), [141,784,640] exp 400 us (26500), [28,256,512] exp 1000 us (29000); all depth 8, gain [4,0]. Like the u16 recipe, the builder must pin one exact rba/.zattrs configuration (shape, exposure, gain, offset, filter, window) found by scanning rba/.zattrs over the shot range, and take all or evenly spread shots of that configuration only. Do not mix rba with rbb (Photron B, 4 us exposure, dimmer: H0 4.7) or rco (colour Phantom).
- Risks: (1) The largest risk is 8-bit image byte breadth: noisy grayscale rasters have repeatedly come out zlsim WEAK at this width (SD-OCT, MMS intensity, Ingenuity navcam, APT). Mitigating evidence from three decoded chunks: H0 6.3-6.7 bits, delta entropy about 4.4 bits, and a strong even-value lattice preference (8, 10, 12, 14... dominate in dim regions), a camera-gain signature unlike the other 8-bit rasters. Still possibly WEAK against THEMIS, Voyager or cov_hillshade. (2) rba is present in only some shots (2 of 7 probed), and configs vary, so a pinned config might yield fewer than 20 shots. The fallback is the most common config, accepting fewer but larger samples. (3) Pixels come from IPX-1 files using a JP2 codec, possibly lossy; the accepted u16 sibling had the same provenance. (4) The ShareAlike licence is fine for collection but must be recorded.
- Probe evidence: GET .../27000.zarr/.zmetadata (1.5 MB): three |u1 arrays, rba/data [115,1024,1024] chunks [15,256,256], rbb/data [372,432,256], rco/data [508,364,512,3], all blosc lz4 clevel 5 shuffle 1. rba .zattrs: depth 8, 'Photron bullet camera A', exposure 1000, IPX-1, codex JP2, date 2011-10-05. Decoded chunk rba/data/3.1.1 (972,615 B -> 983,040 B): min 0, max 195, mean 60.6, H0 6.68. Chunk 4.2.2: min 12, max 149, H0 6.30, Hdelta 4.41. rbb chunk 1.2.1: H0 4.75, max 71. rba/.zattrs checked for shots 24500, 25500, 26500, 27500, 28500, 29000, 29900: present in 26500 and 29000 only.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261130_050326_817756.jsonl`).
