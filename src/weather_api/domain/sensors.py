"""Sensor rules shared by API validation and the database schema."""

SENSOR_ID_MAX_LEN = 64
SENSOR_NAME_MAX_LEN = 100

# Opaque, URL-safe identifier: safe in paths, logs and headers without escaping.
SENSOR_ID_PATTERN = rf"^[A-Za-z0-9_-]{{1,{SENSOR_ID_MAX_LEN}}}$"

# Printable text, including Unicode letters and punctuation. Excluded:
# - C0 controls and DEL (\x00-\x1f, \x7f): NUL is rejected by PostgreSQL text columns (a 500)
#   and newlines would let a name forge log lines;
# - C1 controls (\x80-\x9f): NEL breaks lines, CSI drives terminal escape sequences;
# - U+2028/U+2029 line/paragraph separators: line breaks to many log tools;
# - bidi controls (U+200E/F marks, U+202A-E embeddings/overrides, U+2066-9 isolates): can
#   visually reorder text ("Trojan Source"-style spoofing in logs and UIs).
SENSOR_NAME_PATTERN = "^[^\x00-\x1f\x7f-\x9f\u200e\u200f\u2028-\u202e\u2066-\u2069]+$"

LATITUDE_MIN, LATITUDE_MAX = -90.0, 90.0
LONGITUDE_MIN, LONGITUDE_MAX = -180.0, 180.0
