# AWS Terrain Tiles (Mapzen/Tilezen Joerd) Terrarium Web-Mercator Elevation Tiles, Zoom 12 over Interior CONUS (USGS 3DEP 1/3 arc-second source): 24-bit RGB-Packed Fixed-Point Elevation in 1/256 m Units, Int32

- Candidate id: `mapzen_terrarium_3dep_z12_elevation_fixed_i32`
- Width: int32
- Quantity: Bare-earth terrain elevation as 24-bit fixed-point codes (R*65536 + G*256 + B - 8388608, units of 1/256 m), per 256x256 tile
- Source: https://registry.opendata.aws/terrain-tiles/
- Resources: https://s3.amazonaws.com/elevation-tiles-prod/terrarium/12/795/1552.png, https://s3.amazonaws.com/elevation-tiles-prod/?list-type=2&prefix=terrarium/12/795/, https://github.com/tilezen/joerd/blob/master/docs/data-sources.md
- License: Open data with source attribution; US tiles derive from USGS 3DEP (public domain), Mapzen requires attribution
- License evidence: https://github.com/tilezen/joerd/blob/master/docs/attribution.md
- License quote: United States 3DEP (formerly NED) and global GMTED2010 and SRTM terrain data courtesy of the U.S. Geological Survey. ... 3DEP (formerly NED) are several public domain datasets released by USGS
- Natural record: One 256x256 Terrarium tile (z/x/y), row-major
- Estimated samples: 600
- Estimated primary values: 39,321,600
- Estimated download bytes: 78,000,000
- Estimated primary bytes: 157,286,400
- Decode path: curl the pinned tile PNGs from the anonymous S3 bucket (one-byte range GET returns 206). Stdlib zlib inflates the IDAT chunks; scanline unfilter (filters 0-4, bpp=3) of 8-bit RGB (IHDR 256x256 depth 8 color type 2); value = (R<<16|G<<8|B) - 8388608 stored as little-endian int32. Validated on a real tile.
- Novelty kind: new_content_same_modality
- Measurement type: dem_elevation_raster
- Instrument line: usgs_3dep_terrarium_webmercator_tiles
- Archive collection: aws_elevation_tiles_prod_terrarium
- Novelty evidence: dem_elevation_raster exists only at 16 bit (skadi_srtm_hgt, integer-metre SRTM HGT from the same S3 bucket but a different product and source; nasa_pds_mola_megdr_i16). No raster DEM family at 32 bits locally; downstream 32-bit has geonames_dem_i32 (point gazetteer values, not rasters). Terrarium is a distinct graphics-style 24-bit fixed-point encoding of resampled 3DEP 10 m data with a fully used fractional byte, not integer metres.
- Homogeneity: Single zoom (12), single encoding, interior CONUS tiles away from coasts and borders so the land source is NED/3DEP 1/3 arc-second (per joerd data-sources table). Excluding ocean tiles avoids ETOPO1 bathymetry and SRTM water-zero fill.
- Risks: Rights rest on an attribution document plus public-domain 3DEP rather than a formal license file for the tile product. Same S3 bucket as skadi_srtm_hgt: a judge may weigh it as a width/representation variant of DEM, although files, source DEM and encoding differ. Smooth terrain fields could compress like other smooth int32 rasters under Strict v2. Tile seams/resampling make it a derived product. Sources can mix near state borders or where 1/9 arc-second data exists.
- Probe evidence: Bucket listing live (elevation-tiles-prod: terrarium/, geotiff/, normal/, skadi/). One-byte range GET on terrarium/12/655/1583.png returned 206. Full fetch of one 129,227-byte probe tile 12/795/1552 (Utah): IHDR (256,256,8,2); stdlib decode gave elevations 1688.49-2174.96 m, 44,233 distinct values in 65,536 px, low byte uniformly used (top counts ~295-299), first codes 515295, 514928...

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_32bit/scout.20261216_044725_783589.jsonl`).
