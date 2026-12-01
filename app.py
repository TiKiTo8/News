#!/usr/bin/env python3
"""ActuMonde : agrégateur RSS (Monde / France). Python 3.9+, aucune dépendance."""
import argparse
import gzip
import hashlib
import html
import io
import json
import os
import re
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:  # facultatif : vérifie les certificats avec le magasin du système (utile sous Windows)
    import truststore
    truststore.inject_into_ssl()
except ImportError:
    pass

BASE = Path(__file__).resolve().parent
CACHE = Path(os.environ.get("ACTUMONDE_DATA", BASE)) / "cache.json"
MAX_BYTES = 5 * 1024 * 1024
KEEP_DAYS = 30

# Mots-clés (sans accents). "*" final = début de mot, sinon mot entier.
# En cas d'égalité, la première catégorie de la liste gagne.
CATEGORIES = {
    "Conflits": "guerre* militaire* armee* frappe* missile* drone* otan offensive* cessez attentat* terroris* bombard* otage*",
    "Politique": "president* ministre* gouvernement* elect* assemblee senat* depute* parlement* diplomat* sommet* reforme* presidentielle",
    "Économie": "econom* inflation bourse* entreprise* emploi* chomage budget* dette* impot* taxe* commerce* banque* salaire* industri*",
    "Environnement": "climat* environnement* pollution inondation* secheresse* canicule* tempete* seisme* biodiversite carbone incendie*",
    "Sciences & Tech": "scien* spatial* nasa technolog* numerique* intelligence cyber* chercheur* decouverte* robot* satellite*",
    "Santé": "sante hopital* medecin* virus epidemie* vaccin* maladie* cancer",
    "Société": "police justice tribunal proces ecole* education greve* manifest* logement* immigration retraite* accident*",
    "Sport": "football rugby tennis olympique* ligue match* championnat* mondial cyclisme basket*",
    "Culture": "cinema film* musique festival* livre* roman exposition* musee* theatre serie*",
}


def plain(text):
    """Minuscules sans accents."""
    text = unicodedata.normalize("NFKD", text.lower())
    return "".join(c for c in text if not unicodedata.combining(c))


RULES = [
    (name, re.compile(r"\b(?:%s)" % "|".join(
        re.escape(w[:-1]) + r"\w*" if w.endswith("*") else re.escape(w) + r"\b"
        for w in words.split())))
    for name, words in CATEGORIES.items()
]


def classify(title, summary, tags):
    title, rest = plain(title), plain(summary + " " + tags)
    best, score = "Autre", 0
    for name, rx in RULES:
        s = 2 * len(rx.findall(title)) + len(rx.findall(rest))
        if s > score:
            best, score = name, s
    return best


def clean(text, limit=0):
    text = html.unescape(re.sub(r"<[^>]*>", " ", html.unescape(text or "")))
    text = " ".join(text.split())
    if limit and len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0] + "…"
    return text


def local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def parse_date(value):
    if not value:
        return None
    value = value.strip()
    try:
        d = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        try:
            d = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return int(d.timestamp())


def is_web(url):
    return bool(url) and url.startswith(("http://", "https://"))


TRACKING = re.compile(r"^(utm_|xtor$|xtref$|at_|fbclid$|gclid$)", re.I)


def canonical(url):
    """URL sans ancre ni paramètres de suivi, pour reconnaître un même article."""
    p = urllib.parse.urlsplit(url)
    query = "&".join(q for q in p.query.split("&") if q and not TRACKING.match(q.split("=")[0]))
    return urllib.parse.urlunsplit((p.scheme, p.netloc.lower(), p.path, query, ""))


def article_id(url):
    return hashlib.sha1(canonical(url).encode()).hexdigest()[:16]


def dedupe(articles, order):
    """Garde un article par URL, et un par titre au sein d'une même source.

    Si une URL est publiée par plusieurs flux, le premier de `order` l'emporte.
    Deux sources différentes avec le même titre sont conservées (utile aux dossiers).
    """
    rank = {name: i for i, name in enumerate(order)}
    kept, seen = {}, set()
    for a in sorted(articles, key=lambda a: (rank.get(a["source"], len(rank)), a["date"])):
        key = article_id(a["link"])
        title = (a["source"], " ".join(re.findall(r"\w+", plain(a["title"]))), a["date"] // 86400)
        if key in kept or title in seen:
            continue
        seen.add(title)
        kept[key] = {**a, "id": key}
    return kept


def parse_feed(data, source, now=None):
    """Transforme un flux RSS 2.0 ou Atom (octets) en liste d'articles."""
    if b"<!ENTITY" in data:
        raise ValueError("flux refusé (entités XML)")
    now = now or int(time.time())
    items = []
    for node in ET.fromstring(data.strip()).iter():
        if local(node.tag) not in ("item", "entry"):
            continue
        f, tags, link, image = {}, [], "", ""
        for child in node:
            name, a = local(child.tag), child.attrib
            media = "search.yahoo.com/mrss" in child.tag
            if name == "link":
                if a.get("rel", "alternate") == "alternate":
                    link = link or a.get("href") or (child.text or "").strip()
                elif a.get("rel") == "enclosure" and a.get("type", "").startswith("image"):
                    image = image or a.get("href", "")
            elif name == "category":
                tags.append(a.get("term") or child.text or "")
            elif name in ("enclosure", "thumbnail", "content", "group") and (media or name == "enclosure"):
                for m in [child, *child]:
                    url = m.attrib.get("url", "")
                    kind = m.attrib.get("type", "") + m.attrib.get("medium", "")
                    if url and ("image" in kind or local(m.tag) == "thumbnail"
                                or re.search(r"\.(jpe?g|png|webp)(\?|$)", url, re.I)):
                        image = image or url
            else:
                f.setdefault(name, "".join(child.itertext()))
        title = clean(f.get("title"))
        if not title or not is_web(link):
            continue
        body = f.get("description") or f.get("summary") or f.get("content") or f.get("encoded") or ""
        if not image:
            found = re.search(r'<img[^>]+src=["\']([^"\']+)', body + f.get("encoded", ""))
            image = html.unescape(found.group(1)) if found else ""
        summary = clean(body, 280)
        date = parse_date(f.get("pubDate") or f.get("published") or f.get("updated") or f.get("date"))
        items.append({
            "id": article_id(link),
            "title": title,
            "summary": summary,
            "link": link,
            "image": image if is_web(image) else "",
            "date": min(date or now, now),
            "source": source["name"],
            "zone": source["zone"],
            "category": classify(title, summary, " ".join(tags)),
        })
    return items


def download(url):
    req = urllib.request.Request(url, headers={
        "User-Agent": "ActuMonde/1.0 (lecteur RSS personnel)",
        "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml",
    })
    with urllib.request.urlopen(req, timeout=15) as r:
        data = r.read(MAX_BYTES + 1)
    if data[:2] == b"\x1f\x8b":
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as g:
            data = g.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("flux trop volumineux")
    return data


def fetch(src, deadline=20):
    """Télécharge et analyse une source, en abandonnant après `deadline` secondes."""
    result = {}

    def work():
        try:
            result["items"] = parse_feed(download(src["url"]), src)
        except Exception as e:  # une source en panne ne bloque pas les autres
            result["error"] = str(e)[:150]

    # Le timeout d'urllib ne couvre ni le DNS ni un serveur qui répond au compte-gouttes.
    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(deadline)
    items = result.get("items", [])
    if thread.is_alive():
        error = f"abandon après {deadline} s"
    else:
        error = result.get("error", "" if items else "flux vide")
    state = {"name": src["name"], "zone": src["zone"], "url": src["url"],
             "ok": bool(items), "count": len(items), "error": error}
    # Un seul write par ligne : les sources sont testées en parallèle.
    line = ("OK  " if items else "KO  ") + f'{src["name"]:28} {len(items):4}  {error}\n'
    print(line, end="", flush=True)
    return state, items


class Store:
    def __init__(self):
        self.lock = threading.Lock()
        self.busy = threading.Lock()
        self.articles, self.status, self.updated = {}, [], 0
        try:
            saved = json.loads(CACHE.read_text("utf-8"))
            self.articles = {a["id"]: a for a in saved["articles"]}
            self.status, self.updated = saved["status"], saved["updated"]
        except (OSError, ValueError, KeyError):
            pass

    def refresh(self):
        if not self.busy.acquire(blocking=False):
            return
        try:
            sources = json.loads((BASE / "sources.json").read_text("utf-8"))

            with ThreadPoolExecutor(8) as pool:
                results = list(pool.map(fetch, sources))
            limit = time.time() - KEEP_DAYS * 86400
            order = [s["name"] for s in sources]
            with self.lock:
                merged = list(self.articles.values())
                for _, items in results:
                    merged += items
                # La première date vue d'un article est conservée.
                first = {}
                for a in merged:
                    key = (article_id(a["link"]), a["source"])
                    first[key] = min(a["date"], first.get(key, a["date"]))
                latest = {(article_id(a["link"]), a["source"]): a for a in merged}
                fresh = [{**a, "date": first[k]} for k, a in latest.items()
                         if first[k] > limit and a["source"] in order]
                self.articles = dedupe(fresh, order)
                self.status = [state for state, _ in results]
                self.updated = int(time.time())
                payload = self.snapshot()
            CACHE.parent.mkdir(parents=True, exist_ok=True)
            tmp = CACHE.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False), "utf-8")
            os.replace(tmp, CACHE)
            ok = sum(s["ok"] for s in self.status)
            print(f"[{datetime.now():%H:%M}] {ok}/{len(self.status)} sources OK, {len(self.articles)} articles")
        finally:
            self.busy.release()

    def snapshot(self):
        return {
            "updated": self.updated,
            "status": self.status,
            "articles": sorted(self.articles.values(), key=lambda a: -a["date"]),
        }


def make_handler(store):
    class Handler(BaseHTTPRequestHandler):
        def send(self, code, kind, body):
            self.send_response(code)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            path = self.path.split("?")[0]
            if path in ("/", "/index.html"):
                self.send(200, "text/html", (BASE / "index.html").read_bytes())
            elif path == "/api/news":
                with store.lock:
                    data = store.snapshot()
                self.send(200, "application/json", json.dumps(data, ensure_ascii=False).encode())
            else:
                self.send(404, "text/plain", b"404")

        def log_message(self, *args):
            pass

    return Handler


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--host", default="127.0.0.1", help="0.0.0.0 pour ouvrir au réseau")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--interval", type=int, default=15, help="minutes entre deux mises à jour")
    p.add_argument("--check", action="store_true", help="teste les sources puis quitte")
    args = p.parse_args()
    if args.check:
        print("Test des sources (20 s maximum chacune)...", flush=True)
    store = Store()
    if args.check:
        store.refresh()
        return

    def loop():
        while True:
            try:
                store.refresh()
            except Exception as e:
                print("Erreur de mise à jour :", e)
            time.sleep(max(args.interval, 5) * 60)

    threading.Thread(target=loop, daemon=True).start()
    server = ThreadingHTTPServer((args.host, args.port), make_handler(store))
    print(f"ActuMonde : http://{'localhost' if args.host == '127.0.0.1' else args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
