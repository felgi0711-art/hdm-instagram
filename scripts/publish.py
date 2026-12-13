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


def jpeg_size(path):
    """Breite und Höhe aus dem JPEG-Header lesen (ohne Zusatzbibliothek)."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:2] != b"\xff\xd8":
        raise SystemExit(f"{path}: keine JPEG-Datei")
    i = 2
    while i < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        length = int.from_bytes(data[i + 2:i + 4], "big")
        if marker in (0xC0, 0xC1, 0xC2):
            h = int.from_bytes(data[i + 5:i + 7], "big")
            w = int.from_bytes(data[i + 7:i + 9], "big")
            return w, h
        i += 2 + length
    raise SystemExit(f"{path}: Bildgröße nicht lesbar")


def check_images(folder, names):
    """Qualitäts-Check vor dem Posten: mind. 1080 px breit, Format 4:5."""
    for name in names:
        w, h = jpeg_size(os.path.join(folder, name))
        if w < 1080 or abs(w / h - 0.8) > 0.01:
            raise SystemExit(f"{folder}/{name}: {w}x{h} px. Nötig: mind. 1080 px breit im Format 4:5 (z. B. 1080x1350)")


def wait_ready(container, label):
    for _ in range(30):
        status = call("GET", container, fields="status_code").get("status_code")
        if status == "FINISHED":
            return
        if status == "ERROR":
            raise SystemExit(f"{label}: Instagram konnte das Bild nicht verarbeiten")
        time.sleep(5)
    raise SystemExit(f"{label}: Instagram hat das Bild nicht rechtzeitig verarbeitet")


def already_on_instagram(caption):
    """Schutz vor Doppelposts: Gibt es unter den letzten Posts schon einen mit derselben Caption?"""
    recent = call("GET", f"{IG_USER_ID}/media", fields="caption,permalink,timestamp", limit="15")
    for m in recent.get("data", []):
        if (m.get("caption") or "").strip() == caption:
            return m
    return None


def save_result(folder, result):
    with open(os.path.join(folder, "published.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)


def publish(folder):
    if os.path.exists(os.path.join(folder, "published.json")):
        print(f"{folder}: schon veröffentlicht, übersprungen")
        return None
    with open(os.path.join(folder, "caption.txt"), encoding="utf-8") as f:
        caption = f.read().strip()
    if not os.path.exists(os.path.join(folder, "dryrun")):
        existing = already_on_instagram(caption)
        if existing:
            save_result(folder, {"media_id": existing.get("id"), "permalink": existing.get("permalink"),
                                 "timestamp": existing.get("timestamp"), "note": "bereits online, nicht erneut gepostet"})
            print(f"{folder}: steht schon auf Instagram ({existing.get('permalink')}), NICHT erneut gepostet")
            return None
    base = f"https://raw.githubusercontent.com/{REPO}/{SHA}/{folder}"
    slides = sorted(f for f in os.listdir(folder)
                    if f.lower().endswith(".jpg") and f[:2].isdigit())
    if os.path.exists(os.path.join(folder, "image.jpg")) or not slides:
        check_images(folder, ["image.jpg"])
        container = call("POST", f"{IG_USER_ID}/media",
                         image_url=f"{base}/image.jpg", caption=caption)["id"]
    else:
        if not 2 <= len(slides) <= 10:
            raise SystemExit(f"{folder}: Karussell braucht 2 bis 10 Bilder, gefunden {len(slides)}")
        check_images(folder, slides)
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
    # Sofort festhalten, damit ein späterer Fehler nie zu einem zweiten Post führt
    save_result(folder, {"media_id": media_id})
    try:
        info = call("GET", media_id, fields="permalink,timestamp")
    except SystemExit:
        info = {}
    result = {"media_id": media_id, **info}
    save_result(folder, result)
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
    # Höchstens ein Post pro Lauf, damit nie zwei Posts gleichzeitig online gehen
    for folder in folders[:1]:
        publish(folder)
    if len(folders) > 1:
        print("Weitere fällige Posts warten auf den nächsten Lauf:", ", ".join(folders[1:]))
