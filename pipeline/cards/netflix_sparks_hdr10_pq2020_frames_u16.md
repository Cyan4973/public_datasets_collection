# Netflix Open Content 'Sparks' (CC BY 4.0): HDR10 1000-nit PQ (SMPTE ST 2084) Rec.2020 4K Mastered Frames, Uncompressed Planar 16-bit RGB TIFF, Native UInt16

- Candidate id: `netflix_sparks_hdr10_pq2020_frames_u16`
- Width: uint16
- Quantity: Display-referred HDR video code values: Perceptual-Quantizer (ST 2084) encoded R, G, B in Rec.2020 primaries, graded to 1000 nits, full 16-bit precision (low bits populated: ~94-98% of sampled values have non-zero low 4 bits). This is a high-dynamic-range video master, not scene-linear EXR and not 8-bit SDR.
- Source: https://opencontent.netflix.com/
- Resources: http://download.opencontent.netflix.com.s3.amazonaws.com/?list-type=2&prefix=sparks/HDR10_1000nit_PQ_2020_image_sequence/, http://download.opencontent.netflix.com.s3.amazonaws.com/sparks/HDR10_1000nit_PQ_2020_image_sequence/SPARKS_HDR10_4K_2020_PQ_1000nits_06000.tif, http://download.opencontent.netflix.com.s3.amazonaws.com/sparks/creative-commons-attribution-4-intl-public-license.txt
- License: CC BY 4.0
- License evidence: http://download.opencontent.netflix.com.s3.amazonaws.com/sparks/creative-commons-attribution-4-intl-public-license.txt
- License quote: "Our open source content is available under the Creative Commons Attribution 4.0 International Public License. The license is included in its entirety in this file." (file sits in the sparks/ prefix next to the image sequence)
- Natural record: One frame TIFF: 4096x2160, 3 planes (PlanarConfiguration=2), 16-bit, uncompressed = 26,542,080 values (53,084,160 bytes).
- Estimated samples: 12
- Estimated primary values: 318,504,960
- Estimated download bytes: 637,010,000
- Estimated primary bytes: 637,009,920
- Decode path: curl each pinned frame (anonymous public S3, Range supported). Parse the classic TIFF (II, IFD at the file end, offset 53,084,168): ImageWidth 4096, Length 2160, BitsPerSample 16x3, Compression 1, Photometric 2 (RGB), SamplesPerPixel 3, PlanarConfig 2, 3 strips (one per plane). Read StripOffsets/StripByteCounts and copy each plane as LE uint16 (struct). Store as planar RGB or interleave; record the choice. Pure stdlib.
- Novelty kind: new_modality
- Measurement type: hdr_video_frame
- Instrument line: netflix_sparks_hdr10_1000nit_pq_rec2020_master
- Archive collection: netflix_open_content_s3
- Novelty evidence: There are no PQ/HDR10 display-referred video frames at any width. video_frames exists only as 8-bit YUV420 (blender_open_movies_yuv420_u8). hdr_radiance_image covers scene-linear half-float EXR (aswf_openexr_scanlines_f16, polyhaven f32), a different encoding and distribution. The 16-bit camera images in the corpus are raw sensor or grayscale (tumvi 12-bit MSB-aligned, hdrplus Bayer, FLIR thermal). novelty.py --url on the Netflix bucket and --terms sparks/netflix found no matches; the archive collection is new.
- Homogeneity: A single grade of one production: HDR10, 1000 nits, PQ, Rec.2020, 4K, 59.94 fps image sequence (13,778 frames). Use only this folder and do not mix the 4000-nit P3 EXR, ACES or SDR versions. Pick ~12 frames spaced evenly across the film and reject black or fade frames (check the plane max).
- Risks: Each frame is 53 MB, so the 1 GB cap limits the family to ~12-18 frames, below the ~20-sample guideline; per collect-not-prepare, frames must not be tiled. Some frames may be near-black titles or fades; filter by a non-trivial value range and pin the frame list. zlsim could find it close to another 16-bit image family, but PQ-coded colour planes with fully populated low bits are unlike the existing raw and sensor u16 images. A sibling title (Chimera) had an all-black frame 100, so frames must be screened.
- Probe evidence: S3 listing (anonymous ListObjectsV2): sparks/HDR10_1000nit_PQ_2020_image_sequence/ has 13,778 objects, 731,342,979,734 bytes, each frame 53,084,342 bytes. Range-read the IFD of frame 06000: 4096x2160, BPS 16, Compression 1, RGB, 3 samples, PlanarConfig 2, 3 strips. 64 KB samples from frame 00300: values 638..2432 and 13550..16868, 1.5k-3.1k distinct values per 32k samples, low-4-bit non-zero fraction 0.936-0.938. License txt fetched (Range).

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_055947_281440.jsonl`).
