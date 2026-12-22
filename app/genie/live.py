"""Read Twiggy SSE in a terminal without printing credentials."""
import argparse
import json

import httpx


def events(http, method, url, **kwargs):
    with http.stream(method, url, **kwargs) as response:
        if response.is_error:
            response.read()
            print("Request failed:", response.status_code, response.json().get("detail"))
            return
        name = None
        for line in response.iter_lines():
            if line.startswith("event: "):
                name = line[7:]
            elif line.startswith("data: "):
                yield name, json.loads(line[6:])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--budget", type=int, default=500)
    args = parser.parse_args()
    with httpx.Client(base_url="http://127.0.0.1:8000", trust_env=False, timeout=120) as http:
        prefs = dict(city="Pune", diet="veg", allergens=["peanut"], budget=args.budget)
        token = http.post("/api/eval/token", json=prefs).raise_for_status().json()["token"]
        http.headers["Authorization"] = "Bearer " + token
        turn = order_id = None
        print("Pune | vegetarian | peanut excluded | simulated orders | watch or exit")
        while True:
            text = input("You > ").strip()
            if not text:
                continue
            if text.casefold() == "exit":
                return
            if text.casefold() == "watch":
                if not order_id:
                    print("No order placed yet.")
                    continue
                for name, data in events(http, "GET", f"/api/genie/orders/{order_id}/stream"):
                    if name == "order":
                        print("Delivery:", data["status"], flush=True)
                    elif name == "error":
                        print(data["message"])
                continue
            payload = {"text": text, "reply_to": turn}
            turn = None
            for name, data in events(http, "POST", "/api/genie/chat/stream", json=payload):
                if name == "tool_start":
                    print("Running", data["tool"], flush=True)
                elif name == "tool_end":
                    print("OK" if data["ok"] else "Failed", data["elapsed_ms"], "ms")
                elif name == "cart":
                    print(f"Cart: ₹{data['total']}", flush=True)
                elif name == "cart_cleared":
                    print("Cart cleared")
                elif name in {"start", "error"}:
                    print(data["message"], flush=True)
                elif name == "text":
                    print("Genie:", data["text"], flush=True)
                elif name == "done":
                    turn = data["turn_id"]
                    if data["status"] == "placed":
                        order_id = data["order"]["order_id"]
                        print("Type watch for live delivery updates.")
                    for item in data.get("options", []):
                        print(item["name"], item["restaurant_name"], item["price"])


if __name__ == "__main__":
    main()
