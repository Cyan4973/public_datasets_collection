"""Shared constants for the MAGyP Estimaciones Agricolas recipe.

Only constants live here (pins, expected header, crop vocabulary, row-drop
rules). The parsing code in build_magyp.py (csv module) and verify_magyp.py
(own bytes regex) is written independently.
"""

DATASET_ID = "magyp_estimaciones_agricolas_department_crop_production_t_u32"
SERIES_ID = DATASET_ID
CSV_NAME = "estimaciones-agricolas-2026-03.csv"
CSV_SIZE = 15471639
CSV_SHA256 = "7a47a6d356258a69ce0010031f9b2f45ea4c873901d8f812c7c394d9946f9395"
CSV_ROWS = 160499

HEADER = [
    "cultivo", "anio", "campania", "provincia", "provincia_id", "departamento",
    "departamento_id", "superficie_sembrada_ha", "superficie_cosechada_ha",
    "produccion_tm", "rendimiento_kgxha",
]
NUMERIC_COLUMNS = [
    "superficie_sembrada_ha", "superficie_cosechada_ha", "produccion_tm", "rendimiento_kgxha",
]

# The 41 distinct 'cultivo' values of the 2026-03 release (checked exhaustively).
CROPS = {
    "ajo", "algodón", "alpiste", "arroz", "arveja", "avena", "banana", "caña de azúcar",
    "cebada cervecera", "cebada forrajera", "cebada total", "cebolla total", "centeno",
    "colza", "cártamo", "garbanzo", "girasol", "jojoba", "lenteja", "limón", "lino",
    "mandarina", "maní", "maíz", "mijo", "naranja", "papa total", "pomelo",
    "poroto alubia", "poroto negro", "poroto otros", "poroto total", "soja 1ra",
    "soja 2da", "soja total", "sorgo", "trigo candeal", "trigo total", "tung", "té",
    "yerba mate",
}

# Row-drop rules (every emitted row is a distinct, non-overlapping estimate):
#  1. 'X total' rows are dropped for a (campania, provincia_id, departamento_id)
#     key whenever at least one of their component rows exists for that key
#     (the total is the sum of the components, up to +-1 t rounding).
TOTAL_COMPONENTS = {
    "soja total": ("soja 1ra", "soja 2da"),
    "poroto total": ("poroto alubia", "poroto negro", "poroto otros"),
}
#  2. Sub-component rows whose parent total is kept are dropped: 'trigo candeal'
#     (durum) is included in 'trigo total', and the complementary 'trigo pan'
#     is not published, so the total is kept and the subset dropped.
SUBSET_CROPS = {"trigo candeal"}
#  3. Rows with provincia_id or departamento_id 'NULL' (8 unlocated avena /
#     centeno rows in 1979/80 and 1980/81, all produccion_tm 0) are dropped.
NULL_TOKEN = "NULL"
MAX_NULL_LOCATION_ROWS = 8

FIRST_CAMPAIGN = 1969
LAST_CAMPAIGN = 2024  # campaign 2024/2025
N_CAMPAIGNS = LAST_CAMPAIGN - FIRST_CAMPAIGN + 1
U32_MAX = 0xFFFFFFFF


def campaign_label(start: int) -> str:
    return f"{start}/{start + 1}"


def sample_name(campania: str) -> str:
    a, b = campania.split("/")
    return f"campania_{a}_{b}.u32le.bin"
