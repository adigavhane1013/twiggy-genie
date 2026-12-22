"""Interactive local demo, using a fresh isolated account on each launch."""
import argparse
import json

import httpx


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--budget", type=int, default=500)
    args = parser.parse_args()
    with httpx.Client(base_url="http://127.0.0.1:8000", trust_env=False, timeout=120) as http:
        prefs = dict(city="Pune", diet="veg", allergens=["peanut"], budget=args.budget)
        account = http.post("/api/eval/token", json=prefs).raise_for_status().json()
        http.headers["Authorization"] = "Bearer " + account["token"]
        turn = None
        print("Pune / vegetarian / peanut excluded. Simulated orders. Type exit to quit.")
        while True:
            text = input("You > ").strip()
            if text.casefold() == "exit":
                return
            if not text:
                continue
            response = http.post("/api/genie/chat", json={"text": text, "reply_to": turn})
            data = response.json()
            turn = data.pop("turn_id", None)
            print(json.dumps(data, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
