import requests
import json
import os
import argparse

URL = "https://api.app04.nbf.clh.no/api/v1/ta/TournamentStandings/"
HEADERS = {"Accept": "application/json", "User-Agent": "Mozilla/5.0"}


def fetch_standings(tournament_id: int, ttl: int = 180) -> list:
    params = {"tournamentId": tournament_id, "ttl": ttl}
    resp = requests.get(URL, params=params, headers=HEADERS, timeout=10)
    resp.raise_for_status()
    data = resp.json()
    if isinstance(data, list):
        return data
    for key in ("standings", "data", "results"):
        if key in data:
            return data[key]
    raise ValueError(f"Unexpected response structure: {list(data.keys())}")


def save_standings_json(tournament_id: int, output_file: str = "standings.json"):

    print(f"Fetching standings for tournament {tournament_id}...")
    teams = fetch_standings(tournament_id)
    teams_sorted = sorted(teams, key=lambda x: x.get("position") or 999)

    payload = {
        "tournamentId": tournament_id,
        "teamCount": len(teams),
        "standings": [
            {
                "position":     t.get("position", ""),
                "orgName":      t.get("orgName", ""),
                "matches":      t.get("matches", 0),
                "victories":    t.get("victories", 0),
                "draws":        t.get("draws", 0),
                "losses":       t.get("losses", 0),
                "goalsScored":  t.get("goalsScored", 0),
                "goalsConceeded": t.get("goalsConceeded", 0),
                "totalPoints":  t.get("totalPoints", 0),
            }
            for t in teams_sorted
        ],
    }

    with open(output_file, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print(f"Standings saved to '{output_file}' ({len(teams)} teams).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Fetch NBF tournament standings → JSON")
    parser.add_argument("--tournament_id", type=int, default=439465,
                        help="Tournament ID (default: 439465)")
    parser.add_argument("--json_output", type=str, default="standings.json",
                        help="Output JSON filename (default: standings.json)")
    args = parser.parse_args()

    save_standings_json(args.tournament_id, args.json_output)
