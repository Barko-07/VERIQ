"""Real government specimen documents from Wikimedia Commons.

    python -m bench.specimens download      # into bench/.data/specimens (+ manifest with licence/source)
    python -m bench.specimens run           # MRZ read + document face detection

Specimens have no ground-truth file; a read whose check digits ALL pass is very
unlikely to be wrong except in the name fields (names carry no check digit).
"""
import io, json, re, sys, urllib.parse, urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
DATA = Path(__file__).resolve().parent / ".data" / "specimens"
UA = {"User-Agent": "veriq-benchmark/0.1 (identity document OCR evaluation)"}

FILES = [
    # passports (data pages)
    "Norwegian Passport Specimen.jpg", "Dutch passport specimen issued 9 March 2014.jpg",
    "Chinese passport (2012 version).jpg", "Chinese passport 2018-09-29.png", "Passport of Serbia ID, 2009 version.jpg",
    "BHR Data page 2023.png", "Polish passport info page.jpg", "Finnish passport 2007.jpg", "Norwegian passport (2026).png",
    "LR Pases 3. lapa.jpg", "GhanaianBio-pp.jpg", "Russian diplomatic passport 2004 specimen.jpg",
    # ID cards (MRZ side)
    "Norwegian ID card with travel rights (2024, back).png", "2024 Iceland ID card (Nafnskírteini) - back.png",
    "Argentina-identity-card-citizens-foreigners rev-2-reverse.png", "CIE (retro).jpg", "Muster des Personalausweises RS.jpg",
    "Mustermann PA 2007 RS.jpg", "Nederlandse identiteitskaart 2021-II (Rug).jpg", "New Romanian ID (Backside) (2021).png",
    "Luxembourg Identity Card 2021 verso.jpg", "Italian electronic ID card (back).png", "Guatemalan CID Card (back).png",
    "French Identity card 1988 - 1994.jpg", "Croatian ID card specimen.jpg", "SK Biometric ID card specimen.jpg",
    "Austrian ID card.jpg", "Neuer deutscher Personalausweis ab 1. November 2010, Vorder- und Rückseite (Muster).jpg",
    # ID card fronts (face detection only)
    "Dutch identity card front specimen issued 9 March 2014.jpg", "Luxembourg Identity Card 2021.jpg",
    "Italian electronic ID card.png", "New Romanian ID Card (2021).png", "2024 Iceland ID card (Nafnskírteini) - front.png",
]


def _get(url: str) -> bytes:
    import time, urllib.error
    for attempt in range(5):
        time.sleep(2 + attempt * 5)
        try:
            return urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60).read()
        except urllib.error.HTTPError as e:
            if e.code != 429:
                raise
    raise RuntimeError(f"rate limited: {url}")


def download() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    manifest = []
    for title in FILES:
        q = urllib.parse.urlencode({"action": "query", "titles": f"File:{title}", "prop": "imageinfo", "format": "json",
                                    "iiprop": "url|extmetadata|mime"})
        d = json.load(urllib.request.urlopen(urllib.request.Request(f"https://commons.wikimedia.org/w/api.php?{q}", headers=UA)))
        page = next(iter(d["query"]["pages"].values()))
        if "imageinfo" not in page:
            print("missing:", title); continue
        ii = page["imageinfo"][0]
        url = ii["url"]  # originals: thumbnail generation is rate-limited
        name = re.sub(r"[^A-Za-z0-9._-]+", "_", title)
        if (DATA / name).exists():
            raw = (DATA / name).read_bytes()
        else:
            raw = _get(url)
        (DATA / name).write_bytes(raw)
        meta = ii.get("extmetadata", {})
        manifest.append({"file": name, "title": title, "source": ii.get("descriptionurl"),
                         "license": meta.get("LicenseShortName", {}).get("value")})
        print("ok", name, len(raw), manifest[-1]["license"])
    (DATA / "manifest.json").write_text(json.dumps(manifest, indent=1, ensure_ascii=False), encoding="utf-8")


def run() -> None:
    from veriq.config import API_ROOT
    from veriq.services.document import analyze_document
    from veriq.services.face import FaceEngine, _shrink
    from veriq.services.images import sanitize_image, to_bgr

    eng = FaceEngine(API_ROOT / "models")
    out = []
    for m in json.loads((DATA / "manifest.json").read_text(encoding="utf-8")):
        jpeg = sanitize_image((DATA / m["file"]).read_bytes(), max_bytes=50 * 1024 * 1024)  # same path as uploads
        img = to_bgr(jpeg)
        mrz = analyze_document([img]).mrz
        faces = len(eng.detect(_shrink(img)))
        r = {"title": m["title"], "found": mrz is not None, "valid": bool(mrz and mrz.valid), "faces": faces}
        if mrz:
            r.update(fmt=mrz.format, country=mrz.issuing_country, number=mrz.document_number,
                     name=f"{mrz.surname} / {mrz.given_names}", checks=mrz.checks, raw=mrz.raw)
        out.append(r)
        print(("VALID " if r["valid"] else "found " if r["found"] else "none  ") + f"faces={faces} " + m["title"]
              + (f"  -> {r['fmt']} {r['country']} {r['number']} {r['name']}" if mrz else ""), flush=True)
    res = Path(__file__).resolve().parent / "results"
    res.mkdir(exist_ok=True)
    (res / "specimens.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    {"download": download, "run": run}[sys.argv[1]]()
