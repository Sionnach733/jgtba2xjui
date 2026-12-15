"""Sensor rules shared by API validation and the database schema."""

SENSOR_ID_MAX_LEN = 64
SENSOR_NAME_MAX_LEN = 100

# Opaque, URL-safe identifier: safe in paths, logs and headers without escaping.
SENSOR_ID_PATTERN = rf"^[A-Za-z0-9_-]{{1,{SENSOR_ID_MAX_LEN}}}$"

# Any printable text, including Unicode; no ASCII control characters. NUL in particular is
# rejected by PostgreSQL text columns, and newlines would let a name forge log lines.
SENSOR_NAME_PATTERN = r"^[^\x00-\x1f\x7f]+$"

LATITUDE_MIN, LATITUDE_MAX = -90.0, 90.0
LONGITUDE_MIN, LONGITUDE_MAX = -180.0, 180.0
