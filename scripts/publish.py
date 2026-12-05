"""Veröffentlicht freigegebene Posts aus posts/<name>/ auf Instagram.

Jeder Post-Ordner enthält:
  image.jpg     Bild (JPEG, 4:5, max. 8 MB)  -> Einzelbild-Post
  oder 01.jpg, 02.jpg, ... (2 bis 10 Bilder)  -> Karussell, Reihenfolge nach Dateiname
  caption.txt   Text inkl. Hashtags
Nach dem Posten wird published.json in den Ordner geschrieben.
"""
import json
import os
import sys
import time
import urllib.parse
import urllib.request

API = "https://graph.facebook.com/v23.0"
TOKEN = os.environ["IG_ACCESS_TOKEN"]
IG_USER_ID = os.environ["IG_USER_ID"]
REPO = os.environ["GITHUB_REPOSITORY"]
SHA = os.environ["GITHUB_SHA"]


def call(method, path, **params):
    params["access_token"] = TOKEN
    data = urllib.parse.urlencode(params).encode()
    url = f"{API}/{path}"
    if method == "GET":
        req = urllib.request.Request(f"{url}?{data.decode()}")
    else:
        req = urllib.request.Request(url, data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace").replace(TOKEN, "***")
        raise SystemExit(f"API-Fehler {e.code} bei {path}: {body}")


def wait_ready(container, label):
    for _ in range(30):
        status = call("GET", container, fields="status_code").get("status_code")
        if status == "FINISHED":
            return
        if status == "ERROR":
            raise SystemExit(f"{label}: Instagram konnte das Bild nicht verarbeiten")
        time.sleep(5)
    raise SystemExit(f"{label}: Instagram hat das Bild nicht rechtzeitig verarbeitet")


def publish(folder):
    if os.path.exists(os.path.join(folder, "published.json")):
        print(f"{folder}: schon veröffentlicht, übersprungen")
        return None
    with open(os.path.join(folder, "caption.txt"), encoding="utf-8") as f:
        caption = f.read().strip()
    base = f"https://raw.githubusercontent.com/{REPO}/{SHA}/{folder}"
    slides = sorted(f for f in os.listdir(folder)
                    if f.lower().endswith(".jpg") and f[:2].isdigit())
    if os.path.exists(os.path.join(folder, "image.jpg")) or not slides:
        container = call("POST", f"{IG_USER_ID}/media",
                         image_url=f"{base}/image.jpg", caption=caption)["id"]
    else:
        if not 2 <= len(slides) <= 10:
            raise SystemExit(f"{folder}: Karussell braucht 2 bis 10 Bilder, gefunden {len(slides)}")
        children = []
        for name in slides:
            child = call("POST", f"{IG_USER_ID}/media",
                         image_url=f"{base}/{name}", is_carousel_item="true")["id"]
            wait_ready(child, f"{folder}/{name}")
            children.append(child)
        container = call("POST", f"{IG_USER_ID}/media", media_type="CAROUSEL",
                         children=",".join(children), caption=caption)["id"]
    wait_ready(container, folder)
    if os.path.exists(os.path.join(folder, "dryrun")):
        print(f"{folder}: Probelauf ok, Bild von Instagram angenommen (nicht veröffentlicht)")
        return None
    media_id = call("POST", f"{IG_USER_ID}/media_publish", creation_id=container)["id"]
    info = call("GET", media_id, fields="permalink,timestamp")
    result = {"media_id": media_id, **info}
    with open(os.path.join(folder, "published.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    print(f"{folder}: veröffentlicht -> {info.get('permalink')}")
    return result


def due_folders():
    """Alle noch nicht veröffentlichten Posts, deren Zeitpunkt erreicht ist."""
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    due = []
    for name in sorted(os.listdir("posts")):
        folder = f"posts/{name}"
        if not os.path.exists(f"{folder}/caption.txt"):
            continue
        if os.path.exists(f"{folder}/published.json") or os.path.exists(f"{folder}/dryrun"):
            continue
        at_file = f"{folder}/publish_at.txt"
        if os.path.exists(at_file):
            with open(at_file) as f:
                at = datetime.fromisoformat(f.read().strip())
            if at > now:
                print(f"{folder}: geplant für {at.isoformat()}, noch nicht fällig")
                continue
        due.append(folder)
    return due


if __name__ == "__main__":
    folders = [a.rstrip("/") for a in sys.argv[1:]] or due_folders()
    if not folders:
        print("Keine neuen Posts gefunden.")
    for folder in folders:
        publish(folder)
