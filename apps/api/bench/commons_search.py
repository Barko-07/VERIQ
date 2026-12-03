"""List Wikimedia Commons file titles for a search query (helper for building the specimen set)."""
import json, sys, urllib.parse, urllib.request
sys.stdout.reconfigure(encoding="utf-8")
for q in sys.argv[1:]:
    url = "https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "query", "list": "search", "srnamespace": 6, "srlimit": 40, "format": "json", "srsearch": q})
    d = json.load(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "veriq-benchmark/0.1"})))
    for r in d["query"]["search"]:
        t = r["title"]
        if t.lower().endswith((".jpg", ".jpeg", ".png")):
            print(t)
