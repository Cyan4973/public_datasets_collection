# NREL National Solar Radiation Database (NSRDB, Open Energy Data Initiative) Vietnam 2016: Satellite-Derived (PSM) Hourly Global Horizontal Irradiance per 4-km Grid Site, Full-Year Site Series from Spatially Spread Chunk Columns, Native Int16 W/m²

- Candidate id: `nrel_nsrdb_vietnam_2016_hourly_ghi_i16`
- Width: int16
- Quantity: Global horizontal irradiance (GHI), integer W/m², hourly over 2016 (8784 h). The NSRDB 'ghi' dataset is stored natively as int16 with physical night zeros (about 48% of values).
- Source: https://registry.opendata.aws/nrel-pds-nsrdb/
- Resources: https://nrel-pds-nsrdb.s3.amazonaws.com/vietnam/vietnam_2016.h5, https://nrel-pds-nsrdb.s3.amazonaws.com/?list-type=2&prefix=vietnam/
- License: Creative Commons Attribution 3.0 United States (CC BY 3.0 US)
- License evidence: https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/nrel-pds-nsrdb.yaml
- License quote: License: Creative Commons Attribution 3.0 United States License (AWS Open Data Registry entry 'NREL National Solar Radiation Database', released to the public as part of the Department of Energy's Open Energy Data Initiative)
- Natural record: One NSRDB grid site's complete 2016 hourly GHI series, the column ghi[:, gid] of shape 8784 (one site-year).
- Estimated samples: 4,464
- Estimated primary values: 39,211,776
- Estimated download bytes: 336,000,000
- Estimated primary bytes: 78,423,552
- Decode path: vietnam_2016.h5 (6,428,546,554 B, public S3, Range supported) is HDF5 superblock v0. Root symbol table: ghi at object header 2186594; dataspace (8784, 75361); int16 LE signed; chunked layout v3 with chunk (1344 time x 744 sites), no filter pipeline (uncompressed, 1,999,872 B per chunk); v1 chunk B-tree rooted at 0xd4f26692 (level 1, 13 entries -> level-0 nodes of ~57 entries). Recipe: download.sh curls the superblock and B-tree nodes by range, a stdlib Python helper computes chunk byte ranges for about 24 evenly spaced site-columns x 7 time-chunks, and curl fetches those ranges (pinned size/ETag). build.sh reshapes each chunk row-major [t][site], keeps every 4th site, concatenates the 7 time-chunks per site (truncating the last chunk to 720 rows), and emits int16 LE per site. meta/coordinates (compound) can provide auxiliary gid/lat/lon.
- Novelty kind: new_quantity
- Measurement type: solar_irradiance_resource
- Instrument line: nrel_nsrdb_psm_satellite_irradiance_model
- Archive collection: nrel-pds-nsrdb
- Novelty evidence: novelty.py --url .../vietnam/vietnam_2016.h5 --terms nsrdb ghi: no URL match. The only NSRDB-related family is oedi_inspire_agrivoltaic_ground_irradiance_f64 (64-bit, a different OEDI zarr product of SAM-simulated under-array ground irradiance, not raw NSRDB GHI). --type solar_irradiance_resource --archive nrel-pds-nsrdb shows 0 same-type and 0 same-archive entries. No solar-irradiance family exists at 16 bits (--list-width 16).
- Homogeneity: One model product (NSRDB PSM, Vietnam domain, 2016), one variable (ghi), one unit and lattice (integer W/m²), one cadence (hourly). Sibling variables in the same file (dni, dhi, wind_speed, air_temperature) are excluded, and GHI is the single representative. Sites are thinned (every 4th) and spread across ~24 chunk-columns over the gid range to avoid near-duplicate neighbouring 4-km pixels. Probe of one full chunk (1344 h x 744 sites, time 4032-5375): 0-1045 W/m², 48.2% zeros, value entropy 6.07 bits, delta entropy 4.59 bits, zlib 2.86x. A single site: 642/1344 zeros, zlib 2.41x, with clean zero night runs and cloud-modulated day arcs.
- Risks: (1) Modelled (satellite-retrieval) product rather than a direct sensor; it is accepted as an open model output with native int16 storage. (2) Builder complexity: ranged HDF5 v1 B-tree traversal is needed (the in-repo h5lite reader takes whole-file bytes); chunk offsets must be resolved from the B-tree, not guessed. (3) Strict v2: about 48% zeros plus diurnal arcs is distinctive, but could approach other zero-heavy diurnal u16/i16 families; fill stays well under 80%. (4) The last site-column chunk is partial (75361 = 101x744 + 217); restrict to full columns or handle edges. (5) Size/ETag must be pinned; the 6.4 GB object is never fully downloaded.
- Probe evidence: S3 listing shows vietnam/vietnam_2016.h5 at 6,428,546,554 B. Range reads of the superblock, root heap and symbol node gave the names air_temperature, coordinates, dhi, dni, ghi, meta, time_index, wind_speed and the ghi layout above. The B-tree was walked to chunk (4032, 36456) at offset 4284631122, size 1999872, which was fetched (2 MB) and decoded as int16 (stats in homogeneity_notes; first site values 29,40,112,362,...,0,0,0). The AWS registry YAML licence line was read.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_16bit/scout.20261216_024828_950525.jsonl`).
