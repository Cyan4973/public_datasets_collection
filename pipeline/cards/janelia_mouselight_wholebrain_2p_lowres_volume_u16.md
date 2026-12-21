# Janelia MouseLight Imagery (AWS Open Data, CC BY 4.0): Whole Mouse-Brain Serial Two-Photon Tomography Volumes of Sparsely Labelled Neurons, Low-Resolution Octree Rendering (default.0.tif, channel 0, e.g. 528x400x~218 voxels), Native UInt16 Fluorescence Intensity, One Brain per Sample

- Candidate id: `janelia_mouselight_wholebrain_2p_lowres_volume_u16`
- Width: uint16
- Quantity: Two-photon fluorescence intensity (PMT-digitized, 16-bit) of a cleared whole mouse brain with sparse viral labelling, rendered into the Horta 2D viewer's low-resolution octree level as a multi-page uncompressed TIFF stack. Each voxel is one intensity value: an ~12k PMT baseline with narrow noise, zero padding outside the imaged volume, and sparse bright axons/somata up to ~65k.
- Source: https://registry.opendata.aws/janelia-mouselight/
- Resources: https://janelia-mouselight-imagery.s3.amazonaws.com/?list-type=2&delimiter=/&prefix=images/, https://janelia-mouselight-imagery.s3.amazonaws.com/images/2018-08-01/default.0.tif, https://janelia-mouselight-imagery.s3.amazonaws.com/README.md
- License: CC-BY-4.0
- License evidence: https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/janelia-mouselight.yaml
- License quote: License: "[Creative Commons Attribution 4.0 International](https://creativecommons.org/licenses/by/4.0/)" (Resources: ARN arn:aws:s3:::janelia-mouselight-imagery)
- Natural record: One brain's images/<date>/default.0.tif: a complete low-resolution whole-brain volume (channel 0), one uncompressed 16-bit page per z-slice. For 2018-08-01: 528x400 pages, about 218 slices, about 46M voxels.
- Estimated samples: 12
- Estimated primary values: 330,000,000
- Estimated download bytes: 660,000,000
- Estimated primary bytes: 660,000,000
- Decode path: curl the whole default.0.tif per selected brain from the anonymous S3 HTTPS endpoint (byte ranges supported). Pure-Python TIFF IFD walk (struct): verify BitsPerSample=16, SamplesPerPixel=1, Compression=1, Predictor=1, PlanarConfig=1; for each page read StripOffsets/StripByteCounts and concatenate the strips in page order into a little-endian uint16 volume. Missing value: 0 is the native padding value outside the rendered volume; keep it as-is and document it.
- Novelty kind: new_modality
- Measurement type: serial_two_photon_tomography_volume
- Instrument line: Janelia MouseLight serial two-photon tomography (Horta octree low-res rendering)
- Archive collection: janelia-mouselight-imagery.s3.amazonaws.com (AWS Open Data)
- Novelty evidence: No serial two-photon / light-sheet whole-brain fluorescence volume is in the vocabulary at any width: fluorescence_microscopy_image is widefield 2-D BBBC tiles, twophoton_movie is a raw 2P time series. novelty.py --type serial_two_photon_tomography_volume --archive janelia-mouselight-imagery returns 0 matches. The same bucket backs janelia_mouselight_neuron_trees_32bit, but that recipe ingests only SWC tracings; the imagery TIFFs are different files and material.
- Homogeneity: One project pipeline (MouseLight serial 2P tomography plus the Horta octree renderer), one channel (channel 0 only; default.1.tif is the second fluorophore and is excluded, not mixed), one product level (default.0.tif). Volume dimensions vary per brain, which is fine at the natural record. The builder should restrict to one acquisition era (e.g. 2017-2019 brains) if the baseline or offset level differs across microscope generations, and check per-brain baseline consistency.
- Risks: (1) This is a downsampled pyramid level, not raw tiles: values are averaged u16 intensities, a stable machine-facing artifact (derived_operational) rather than a raw ADC read. (2) The file size cap allows only about 10-14 of the 60 brains (18-144 MB each), so selection must be evenly spaced and pinned. (3) Strict v2: an offset-plus-noise background with sparse bright structures could sit near other u16 microscopy or CT families. The probe slice showed H 8.24 bits, zlib 1.91, 22.5% zeros, 3778 distinct values, which looks distinct but is untested. (4) Some image dates have no default.0.tif (2016-04-04, 2016-07-18, 2016-10-25, 2016-10-31, 2017-09-25, 2022-05-31). Use only listed files.
- Probe evidence: I listed images/ (66 prefixes): 60 brains have default.0.tif, 18.1-144.2 MB, 4.45 GB in total. TIFF IFD of 2018-08-01/default.0.tif (range 0-4095): 528x400, 16 bits, 1 sample, uncompressed, single strip of 422,400 bytes, next IFD at 422,570, so about 218 pages in 87.9 MB. A one-slice range read (422 KB) gave min 0, p1 0, p50 12143, p99 13784, max 64846, 22.5% zeros, H 8.24 bits, zlib ratio 1.91. The KTX tiles in the same bucket are 8-bit GL_RG8 (glType 0x1401, internal 0x822b), so they are not used. The registry YAML license was fetched.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_16bit/scout.20261220_195546_697720.jsonl`).
