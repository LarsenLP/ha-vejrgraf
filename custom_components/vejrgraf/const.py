"""Constants for the Vejrgraf integration."""
from __future__ import annotations

from datetime import timedelta

DOMAIN = "vejrgraf"

CONF_TOWN = "town"
CONF_PLACE = "place"
CONF_GEONAMES_ID = "geonames_id"
CONF_COUNTRY_CODE = "country_code"
CONF_ADMIN1 = "admin1"

CONF_HOURS = "hours"
CONF_WIDTH = "width"
CONF_HEIGHT = "height"
CONF_SCALE = "scale"

DEFAULT_HOURS = 48
DEFAULT_WIDTH = 767
DEFAULT_HEIGHT = 432
DEFAULT_SCALE = 2.0

MIN_HOURS, MAX_HOURS = 12, 60
MIN_WIDTH, MAX_WIDTH = 300, 2000
MIN_HEIGHT, MAX_HEIGHT = 300, 1500
MIN_SCALE, MAX_SCALE = 1.0, 4.0

UPDATE_INTERVAL = timedelta(hours=1)  # check hourly, but only fetch when a new model run is due:
MODEL_RUN_INTERVAL = timedelta(hours=3)  # HARMONIE DINI runs every 3 h (times[0] = run time)
PUBLISH_DELAY = timedelta(hours=2, minutes=45)  # observed 2026-12-06: runs appear ~2 h 45 min after run time
RATE_LIMIT_RETRY = 15 * 60       # seconds: DMI blocks bursts with HTTP 429 for ~10 min
ERROR_RETRY = 10 * 60            # seconds, after other errors

ATTRIBUTION = "Data: DMI, CC BY 4.0 (bearbejdet) – https://creativecommons.org/licenses/by/4.0/"
