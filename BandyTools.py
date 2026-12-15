"""BandyTools application entry point. Run with: python BandyTools.py"""
import bandy_app

# Re-export public names for integrations that historically imported BandyTools.
from bandy_app import *  # noqa: F401,F403,E402

if __name__ in {"__main__", "__mp_main__"}:
    bandy_app.run_app()
