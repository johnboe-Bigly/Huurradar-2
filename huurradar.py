"""Huurradar (GitHub-versie)

Controleert een paar huurwoningsites op nieuwe woningen binnen je filters
en stuurt elke nieuwe woning als pushmelding naar je telefoon via ntfy.

Privacy: filters, plaatsen en de kanaalnaam van ntfy staan als geheimen in de
instellingen van de repository. Het geheugenbestand bevat alleen
onleesbare vingerafdrukken, en het logboek alleen aantallen per site.
"""

import hashlib
import hmac
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

HERE = Path(__file__).parent
STATE_FILE = HERE / "state.json"
UA = "Huurradar/1.0 (persoonlijke woningmelder; controleert elke 15 min)"
TOPIC = os.environ.get("NTFY_TOPIC", "").strip()


def read_config():
    """Filters komen uit het geheim HUURRADAR_FILTERS, zodat ze in het logboek als *** verschijnen.
    Formaat: maxhuur;min_m2;min_slaapkamers;plaats1,plaats2,..."""
    raw = os.environ.get("HUURRADAR_FILTERS", "").strip()
    if not raw:
        return None, ["het geheim HUURRADAR_FILTERS"]
    parts = [p.strip() for p in raw.split(";")]
    if len(parts) != 4:
        return None, ["HUURRADAR_FILTERS heeft niet het formaat maxhuur;min_m2;min_slaapkamers;plaatsen"]
    try:
        cfg = {
            "maxPrice": int(parts[0]),
            "minM2": int(parts[1]),
            "minBed": int(parts[2]),
            "places": [p.strip().lower().replace(" ", "-") for p in parts[3].split(",") if p.strip()],
        }
    except ValueError:
        return None, ["de eerste drie waarden in HUURRADAR_FILTERS moeten hele getallen zijn"]
    if not cfg["places"]:
        return None, ["er staan geen plaatsen in HUURRADAR_FILTERS"]
    return cfg, []


CONFIG, MISSING = read_config()
PLACES = CONFIG["places"] if CONFIG else []


def fp(value):
    """Onleesbare vingerafdruk, met de geheime kanaalnaam als sleutel."""
    return hmac.new(TOPIC.encode(), value.encode(), hashlib.sha256).hexdigest()[:32]


def place_name(slug):
    name = slug.replace("-", " ").title()
    return "IJ" + name[2:] if name.lower().startswith("ij") else name


def exact(m):
    return urllib.parse.unquote(m.group(1)).lower().replace("+", "-")


def prefix(m):
    s = urllib.parse.unquote(m.group(m.lastindex)).lower()
    return next((p for p in PLACES if s.startswith(p + "-")), "")


def sources():
    out = []
    for slug in PLACES:
        out.append(dict(
            key="123:" + slug, site="123Wonen", name="123Wonen",
            base="https://www.123wonen.nl",
            url=f"https://www.123wonen.nl/huurwoningen/in/{slug}/sort/newest",
            match=re.compile(r"^https://www\.123wonen\.nl/huur/([^/]+)/[^/]+/[^/]+/?$"),
            city_of=exact))
        out.append(dict(
            key="vgn:" + slug, site="Vastgoed Nederland", name="Vastgoed Nederland",
            base="https://www.vastgoednederland.nl",
            url=f"https://www.vastgoednederland.nl/huurwoningen/{slug}",
            match=re.compile(r"^https://www\.vastgoednederland\.nl/huurwoningen/([^/]+)/woning-\d+-[^/]+/?$"),
            city_of=exact))
    for n in (1, 2):
        out.append(dict(
            key="ikh", site="Ikwilhuren.nu (MVGM)", name=f"Ikwilhuren.nu (MVGM) · pagina {n}",
            base="https://ikwilhuren.nu",
            url=f"https://ikwilhuren.nu/aanbod/?sort=aanbodDESC&page={n}",
            match=re.compile(r"^https://ikwilhuren\.nu/object/([^/]+)/?$"),
            city_of=prefix))
    for n in (1, 2, 3):
        out.append(dict(
            key="vbt", site="VBT Verhuurmakelaars", name=f"VBT Verhuurmakelaars · pagina {n}",
            base="https://vbtverhuurmakelaars.nl",
            url="https://vbtverhuurmakelaars.nl/woningen" if n == 1 else f"https://vbtverhuurmakelaars.nl/woningen/{n}",
            match=re.compile(r"^https://(?:www\.)?vbtverhuurmakelaars\.nl/woning/([^/]+)/?$"),
            city_of=prefix))
    return out


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "nl-NL,nl;q=0.9"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read().decode(r.headers.get_content_charset() or "utf-8", errors="replace")


def clean(s):
    return " ".join((s or "").split())


def parse(html, src):
    soup = BeautifulSoup(html, "html.parser")

    def norm(h):
        try:
            u = urllib.parse.urlsplit(urllib.parse.urljoin(src["base"] + "/", h))
            return urllib.parse.urlunsplit((u.scheme, u.netloc, u.path, "", ""))
        except ValueError:
            return ""

    items = {}
    for a in soup.find_all("a", href=True):
        url = norm(a["href"])
        m = src["match"].match(url)
        if not m or url in items:
            continue
        if src.get("skip") and src["skip"].search(url):
            continue
        city = src["city_of"](m)
        if city not in PLACES:
            continue
        card = a
        while card.parent is not None and card.parent.name not in ("body", "html", "[document]"):
            p = card.parent
            hrefs = {norm(x["href"]) for x in p.find_all("a", href=True)}
            if len({h for h in hrefs if src["match"].match(h)}) > 1 or p.find("select") or len(clean(p.get_text(" "))) > 1200:
                break
            card = p
        text = clean(card.get_text(" "))
        pm = re.search(r"€\s?([\d.]{3,7})", text)
        mm = re.search(r"(\d{1,4})\s?m(?:²|2)(?!\d)", text)
        bm = re.search(r"(\d+)\s?slaapkamers?", text, re.I) or re.search(r"slaapkamers?\s?(\d+)", text, re.I)
        km = re.search(r"(\d+)\s?kamers?\b", text, re.I)
        h = card.find(["h2", "h3", "h4"])
        title = clean(h.get_text(" ")) if h else ""
        if len(title) < 6:
            texts = sorted((clean(x.get_text(" ")) for x in card.find_all("a", href=True)), key=len, reverse=True)
            title = texts[0] if texts else ""
        if len(title) < 12 or re.match(r"^(details|bekijk|meer info)", title, re.I):
            title = text[:90]
        title = re.sub(r"^((beschikbaar|nieuw|te huur|exclusief|details|bekijk)\b\s*)+", "", title.split("€")[0], flags=re.I).strip()[:120]
        if len(title) < 6:
            title = urllib.parse.unquote(url.rstrip("/").split("/")[-1]).replace("-", " ").replace("+", " ").capitalize()
        items[url] = dict(
            url=url, title=title or url,
            price=int(pm.group(1).replace(".", "")) if pm else None,
            m2=int(mm.group(1)) if mm else None,
            bed=int(bm.group(1)) if bm else (max(0, int(km.group(1)) - 1) if km else None),
            taken=bool(re.search(r"verhuurd|onder voorbehoud|onder optie|woningruil", text, re.I)),
            room=bool(re.match(r"^(kamer|studio)\b", title, re.I)),
            place=place_name(city), site=src["site"],
        )
    return list(items.values())


def fits(x):
    if x["taken"] or x["room"]:
        return False
    if x["price"] is not None and x["price"] > CONFIG["maxPrice"]:
        return False
    if x["m2"] is not None and x["m2"] < CONFIG["minM2"]:
        return False
    if x["bed"] is not None and x["bed"] < CONFIG["minBed"]:
        return False
    return True


def push(title, message, click=None):
    if not TOPIC:
        print("  ! Geen NTFY_TOPIC ingesteld, melding niet verstuurd:", title)
        return
    body = {"topic": TOPIC, "title": title, "message": message, "tags": ["house"], "priority": 4}
    if click and click.startswith("https://"):
        body["click"] = click
    req = urllib.request.Request(
        "https://ntfy.sh/", data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "User-Agent": UA}, method="POST")
    urllib.request.urlopen(req, timeout=20).read()


def load_state():
    try:
        s = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        s = {}
    s.setdefault("seen", {})
    s.setdefault("base", {})
    s.setdefault("filters", None)
    s.setdefault("health", {})
    s.setdefault("last_full", 0)
    return s


def should_run(state):
    """Werkdagen (ma 05:00 t/m vr 23:59, Nederlandse tijd): elke run.
    Weekend en maandagnacht: hooguit een keer per uur."""
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        return True, "handmatig gestart"
    now = datetime.now(ZoneInfo("Europe/Amsterdam"))
    wd = now.weekday()  # maandag = 0
    if (wd == 0 and now.hour >= 5) or 1 <= wd <= 4:
        return True, "werkdag, elke 15 minuten"
    if time.time() - state.get("last_full", 0) >= 55 * 60:
        return True, "weekend, uurlijkse controle"
    return False, "weekend: overgeslagen, minder dan een uur na de vorige controle"


def check_health(state, report):
    """Waarschuw na 3 mislukte runs achter elkaar per site, en als hij het weer doet."""
    for site, r in report.items():
        h = state["health"].setdefault(site, {"bad": 0, "warned": False, "had": False})
        if r["ok"] and r["found"] > 0:
            h["had"] = True
        broken = (not r["ok"]) or (h["had"] and r["found"] == 0)
        if broken:
            h["bad"] += 1
            reason = r["err"] if not r["ok"] else "geeft geen woningen meer"
            if h["bad"] >= 3 and not h["warned"]:
                try:
                    push(f"Let op: {site} werkt niet", f"Al {h['bad']} controles achter elkaar: {reason}. Let voor deze site even op de eigen zoekmelding.")
                    h["warned"] = True
                except Exception as e:  # noqa: BLE001
                    print("  ! Waarschuwing niet verstuurd:", e)
        else:
            if h["warned"]:
                try:
                    push(f"{site} werkt weer", "Huurradar controleert deze site weer zoals normaal.")
                except Exception as e:  # noqa: BLE001
                    print("  ! Melding niet verstuurd:", e)
            h["bad"], h["warned"] = 0, False


def main():
    if not TOPIC:
        print("Het geheim NTFY_TOPIC ontbreekt. Voeg het toe onder Settings > Secrets and variables > Actions.")
        return
    if os.environ.get("HUURRADAR_TEST") == "true":
        push("Testmelding Huurradar (GitHub)", "Het werkt. Je krijgt hier een melding zodra er een nieuwe woning is.")
        print("Testmelding verstuurd.")
        return

    if not CONFIG:
        print("Instellingen ontbreken:", ", ".join(MISSING))
        print("Voeg het toe onder Settings > Secrets and variables > Actions > Secrets.")
        return
    state = load_state()
    run, why = should_run(state)
    print("Schema:", why)
    if not run:
        return
    state["last_full"] = int(time.time())
    filters = fp(json.dumps(CONFIG, sort_keys=True))
    if state["filters"] != filters:
        print("Filters zijn nieuw of aangepast: nieuw startpunt voor alle bronnen.")
        state.update(seen={}, base={}, filters=filters)

    fresh, base_now, baselined, report = [], set(), 0, {}
    for src in sources():
        r = report.setdefault(src["site"], {"ok": 0, "fail": 0, "found": 0, "fit": 0, "err": ""})
        try:
            found = parse(fetch(src["url"]), src)
            ok = [x for x in found if fits(x)]
            r["ok"] += 1
            r["found"] += len(found)
            r["fit"] += len(ok)
            key = fp(src["key"])
            is_base = key not in state["base"] or key in base_now
            if is_base:
                base_now.add(key)
            for x in ok:
                h = fp(x["url"])
                if h not in state["seen"]:
                    state["seen"][h] = int(time.time())
                    if is_base:
                        baselined += 1
                    else:
                        fresh.append(x)
        except Exception as e:  # noqa: BLE001 - one failing site must not stop the rest
            r["fail"] += 1
            msg = str(e)
            if re.search(r"403|429", msg):
                r["err"] = "geblokkeerd door de site"
            elif re.search(r"HTTP Error \d+", msg):
                r["err"] = re.search(r"HTTP Error \d+", msg).group(0)
            else:
                r["err"] = type(e).__name__
        time.sleep(1)

    for k in base_now:
        state["base"][k] = 1
    state["seen"] = dict(sorted(state["seen"].items(), key=lambda kv: -kv[1])[:3000])

    print("Bronnen:")
    for site, r in report.items():
        if r["ok"]:
            extra = f", {r['fail']} pagina('s) mislukt" if r["fail"] else ""
            print(f"  {site}: {r['found']} gevonden, {r['fit']} passend{extra}")
        else:
            print(f"  {site}: MISLUKT ({r['err']})")
    if baselined:
        print(f"Startpunt opgeslagen voor nieuwe bronnen: {baselined} huidige woningen (geen melding).")

    for x in fresh[:8]:
        head = " · ".join(v for v in (
            f"€{x['price']:,}".replace(",", ".") if x["price"] is not None else None,
            f"{x['m2']} m²" if x["m2"] is not None else None,
            x["place"]) if v)
        try:
            push("Nieuwe woning: " + head, f"{x['title']} (via {x['site']})", x["url"])
        except Exception as e:  # noqa: BLE001
            print("  ! Melding mislukt:", e)
    if len(fresh) > 8:
        try:
            push(f"En nog {len(fresh) - 8} nieuwe woningen", "Bekijk ze op de sites van MVGM, VBT, 123Wonen en Vastgoed Nederland.")
        except Exception:  # noqa: BLE001
            pass
    check_health(state, report)
    if fresh:
        print(f"{min(len(fresh), 8)} nieuwe woning(en) gemeld via ntfy.")
    if not fresh and not baselined:
        print("Geen nieuwe woningen.")

    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=0), encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
