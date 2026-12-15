"""
parse_bandy_matches.py
======================
Fetches all matches for tournament 439465 from the NBF API and saves
them to matches.json in the same directory.

API endpoint:
  https://api.app04.nbf.clh.no/api/v1/ta/TournamentMatches/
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
    f"https://api.app04.nbf.clh.no/api/v1/ta/TournamentMatches/"
    f"?tournamentId={TOURNAMENT_ID}&ttl={TTL}"
)

OUTPUT_FILE = Path(__file__).parent / "data" / "matches.json"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; BandyMatchScraper/1.0)",
    "Accept":     "application/json",
    "Referer":    "https://bandyforbundet.no/",
    "Origin":     "https://bandyforbundet.no",
}


# ── Fetch ─────────────────────────────────────────────────────────────────────
def fetch_matches() -> list:
    print(f"Fetching: {API_URL}")
    r = requests.get(API_URL, headers=HEADERS, timeout=20)
    r.raise_for_status()
    data = r.json()

    if isinstance(data, list):
        return data
    for key in ("matches", "data", "items", "results", "Matches", "Data"):
        if key in data and isinstance(data[key], list):
            return data[key]
    if isinstance(data, dict):
        return [data]
    raise ValueError(f"Unexpected response shape: {type(data)}")


# ── Normalise ─────────────────────────────────────────────────────────────────
def pick(d, *keys):
    for k in keys:
        v = d.get(k)
        if v is not None:
            return v
    return None


def normalise(raw):
    home = pick(raw, "hometeamOverriddenName", "hometeamOrgName")
    away = pick(raw, "awayteamOverriddenName", "awayteamOrgName")

    if isinstance(home, dict):
        home = str(home)
    if isinstance(away, dict):
        away = str(away)

    result = pick(raw, "result", "matchEndResult", "score", "Score")
    if isinstance(result, dict):
        hs  = result.get("homeGoals", result.get("home", result.get("HomeScore", "")))
        as_ = result.get("awayScore", result.get("away", result.get("AwayScore", "")))
        result = f"{hs} - {as_}" if (hs != "" and as_ != "") else None

    raw_dt = pick(raw, "matchDate", "MatchDate", "date", "Date",
                  "matchStartTime", "StartTime", "kickOff", "KickOff",
                  "scheduledTime", "ScheduledTime")
    match_date = match_time = None
    if isinstance(raw_dt, str) and raw_dt:
        try:
            dt = datetime.fromisoformat(raw_dt.replace("Z", "+00:00"))
            match_date = dt.strftime("%Y-%m-%d")
            match_time = dt.strftime("%H:%M")
        except ValueError:
            match_date = raw_dt

    venue = pick(raw, "venue", "Venue", "arena", "Arena",
                 "location", "Location", "facility", "Facility")
    if isinstance(venue, dict):
        venue = venue.get("name") or venue.get("Name") or str(venue)

    matchResult = pick(raw, "matchResult", "MatchResult", "result", "Result")
    if isinstance(matchResult, dict):
        matchResult = matchResult.get("matchEndResult", matchResult.get("MatchEndResult", None))

    homeScore = pick(raw, "matchResult", "MatchResult", "result", "Result")
    if isinstance(homeScore, dict):       
        homeScore = homeScore.get("homeGoals", homeScore.get("homeGoals", None))

    awayScore = pick(raw, "matchResult", "MatchResult", "result", "Result")
    if isinstance(awayScore, dict):    
        awayScore = awayScore.get("awayGoals", awayScore.get("awayGoals", None))

    return {
        "id":            pick(raw, "id", "Id", "matchId", "MatchId", "gameId"),
        "round":         pick(raw, "round", "roundId", "matchRound", "MatchRound", "week"),
        "date":          pick(raw, "matchDate", "MatchDate", "date", "Date"),
        "time":          pick(raw, "matchStartTime", "MatchTime", "time", "Time"),
        "home_team":     home,
        "away_team":     away,
        "result":        matchResult,
        "home_score":    homeScore,
        "away_score":    awayScore,
        "spectators":    pick(raw, "spectators"),
        "tournament_id": TOURNAMENT_ID,
        "tournament_name": pick(raw, "tournamentName", "TournamentName", "tournament", "Tournament"),
    }


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    print("\nBandy Match Scraper")
 

    parser = argparse.ArgumentParser(description="Fetch and display recent match incidents.")
    parser.add_argument("--tournament_id", type=int, required=True, help="Tournament ID to fetch matches for")
    parser.add_argument( "--json_output", default="Seriekamper.json", help="Filnavn for JSON-utdata (standard: Lagstatistikk.json)")

    args = parser.parse_args()

    global TOURNAMENT_ID, API_URL
    TOURNAMENT_ID = args.tournament_id

    API_URL       = (
        f"https://api.app04.nbf.clh.no/api/v1/ta/TournamentMatches/"
        f"?tournamentId={TOURNAMENT_ID}&ttl={TTL}")

    OUTPUT_FILE = args.json_output if args.json_output else Path(__file__).parent / "data" / "Seriekamper.json"    
    print(f"Output : {OUTPUT_FILE}\n")

    try:
        raw_matches = fetch_matches()
    except requests.HTTPError as e:
        print(f"HTTP error: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"Error: {e}")
        sys.exit(1)

    matches = [normalise(m) for m in raw_matches]

    output = {
        "scraped_at":    datetime.now().isoformat(),
        "api_url":       API_URL,
        "tournament_id": TOURNAMENT_ID,
        "match_count":   len(matches),
        "matches":       matches,
    }

    with open(args.json_output, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)

#    OUTPUT_FILE.write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"✓ Saved {len(matches)} matches → {args.json_output}")


if __name__ == "__main__":
    main()
