"""Pinned resource table shared by download validation, build and verify.

Day files cache-t-00 .. cache-t-13 of the Wikimedia Caching Dataset 2019
text cluster (two consecutive weeks). content-length and etag were read
with HEAD requests on 2026-12-16; the etag's first hex field is the
content-length, the second the Apache mtime (2019-11-26).
"""

BASE_URL = "https://analytics.wikimedia.org/published/datasets/caching/2019/text/"
DATASET_ID = "wikimedia_caching2019_text_cdn_ttfb_us_u32"
SERIES_ID = "time_firstbyte_us_u32"
HEADER = b"relative_unix\thashed_host_path_query\tresponse_size\ttime_firstbyte"
SECONDS_PER_DAY = 86400

DAYS = [
    ("00", 115199162, '"6ddccba-598385e0e40eb"'),
    ("01", 119409762, '"71e0c62-598385f9f0337"'),
    ("02", 128916577, '"7af1c61-59838615c9253"'),
    ("03", 128927795, '"7af4833-59838631658ad"'),
    ("04", 126476761, '"789e1d9-5983864b2177d"'),
    ("05", 124962871, '"772c837-59838665bc0d1"'),
    ("06", 120164302, '"7298fce-5983867fbf442"'),
    ("07", 135044835, '"80c9ee3-5983869b462dc"'),
    ("08", 120789139, '"7331893-598386b497a89"'),
    ("09", 126220945, '"785fa91-598386ce2e797"'),
    ("10", 153367423, '"924337f-598386ee937cc"'),
    ("11", 105869082, '"64f6f1a-5983870415603"'),
    ("12", 106991667, '"6609033-598387190d918"'),
    ("13", 102735211, '"61f9d6b-5983872d38ae8"'),
]


def file_name(day: str) -> str:
    return f"cache-t-{day}.gz"


if __name__ == "__main__":
    # Shell-friendly listing for download.sh: "<day> <size> <etag>" per line.
    for day, size, etag in DAYS:
        print(day, size, etag)
