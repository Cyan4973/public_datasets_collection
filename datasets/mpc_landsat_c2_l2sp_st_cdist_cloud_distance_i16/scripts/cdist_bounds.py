"""Shared constants and degeneracy / decode-correctness bounds (policy only, no computation).

build_cdist.py and verify.sh compute every statistic with separate code and
both enforce these bounds per sample.
"""

DATASET_ID = "mpc_landsat_c2_l2sp_st_cdist_cloud_distance_i16"
SERIES_ID = "landsat89_c2_l2sp_st_cdist_i16"
EXPECTED_SCENES = 8
EXPECTED_DOWNLOAD_BYTES = 149265025
FILL = -9999
NATURAL_RECORD_KIND = "landsat_c2_l2sp_st_cdist_scene_raster"
SOURCE_FORMAT = "planetary_computer_cloud_optimized_geotiff_landsat_c2_l2sp_st_cdist"
SOURCE_FIELD = "ST_CDIST cloud distance (STAC asset cdist), int16, scale 0.01 km, nodata -9999"

FILL_FRACTION_RANGE = (0.10, 0.50)   # off-footprint corners of the north-up bounding box
MIN_VALID = 10_000_000
ZERO_OF_VALID_RANGE = (0.005, 0.60)  # 0 = cloud pixel; scenes were chosen at 3-30 % cloud
MIN_DISTINCT_VALID = 200
MIN_VALID_MAX = 300                  # some pixels must be > 3 km from cloud (uses the high byte)
MAX_SINGLE_VALUE_FRACTION = 0.80     # any one value (fill included) per sample
MAX_LIPSCHITZ_VIOLATION = 1e-4       # valid 4-neighbour pairs with |diff| > 3 (0.03 km per 30 m step) / valid pixels
LIPSCHITZ_STEP = 3
MAX_OVERVIEW_FILL_DELTA = 0.02       # |full-res fill fraction - pinned 1/8-overview fill fraction|
MIN_DATASET_GT255_FRACTION = 0.15    # all samples together: values > 255 / all values
