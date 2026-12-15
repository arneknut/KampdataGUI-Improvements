"""
parse_bandy_tournament_teams.py
===============================
Fetches all teams for a tournament from the NBF API and saves
them to tournament_teams.json in the same directory.

API endpoint:
  https://api.app04.nbf.clh.no/api/v1/ta/TournamentTeams/
  ?tournamentId=439465&ttl=180

Requirements
------------
pip install requests
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import requests

# ── Config ────────────────────────────────────────────────────────────────────
TOURNAMENT_ID = 439465
TTL           = 180
API_URL       = (
    f"https://api.app04.nbf.clh.no/api/v1/ta/TournamentTeams/"
    f"?tournamentId={TOURNAMENT_ID}&ttl={TTL}"
)

OUTPUT_FILE = Path(__file__).parent / "data" / "tournament_teams.json"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; BandyTeamScraper/1.0)",
    "Accept":     "application/json",
    "Referer":    "https://bandyforbundet.no/",
    "Origin":     "https://bandyforbundet.no",
}


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    print("\nBandy Tournament Teams Scraper")
 

    parser = argparse.ArgumentParser(description="Fetch and display recent match incidents.")
    parser.add_argument("--tournament_id", type=int, required=True, help="Tournament ID to fetch teams for")
    parser.add_argument( "--json_output", default="TournamentTeams.json", help="Filnavn for JSON-utdata (standard: TournamentTeams.json)")

    args = parser.parse_args()

    global TOURNAMENT_ID, API_URL
    TOURNAMENT_ID = args.tournament_id

    API_URL       = (
        f"https://api.app04.nbf.clh.no/api/v1/ta/TournamentTeams/"
        f"?tournamentId={TOURNAMENT_ID}&ttl={TTL}")

    OUTPUT_FILE = args.json_output if args.json_output else Path(__file__).parent / "data" / "TournamentTeams.json"    
    print(f"Output : {OUTPUT_FILE}\n")

    try:
#        raw_teams = fetch_teams()

        print(f"Fetching: {API_URL}")
        r = requests.get(API_URL, headers=HEADERS, timeout=20)
        r.raise_for_status()
        data = r.json()


    except requests.HTTPError as e:
        print(f"HTTP error: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"Error: {e}")
        sys.exit(1)

    output = {
        "scraped_at":    datetime.now().isoformat(),
        "api_url":       API_URL,
        "raw_data":      data,
    }

    with open(args.json_output, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

#    OUTPUT_FILE.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"✓ Saved {len(data.get('teams', [])) if isinstance(data, dict) and 'teams' in data else len(data) if isinstance(data, list) else 1} teams → {args.json_output}")


if __name__ == "__main__":
    main()
