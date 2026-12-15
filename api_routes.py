"""Compatibility aggregator: importing this module registers all public API routes."""
from api_common import api_response, api_route
import match_api  # noqa: F401
import scoreboard_api  # noqa: F401
import spx_api  # noqa: F401
import config_api  # noqa: F401
import fetch_api  # noqa: F401
