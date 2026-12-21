#!/usr/bin/env python3
"""SONAR Radar: construye data/catalogo.json (álbumes y EP ya publicados, 2026+).

Descubre en MusicBrainz por etiquetas de género, cruza con feeds de medios y
admite un disco si: está en MusicBrainz, sus géneros encajan y además
(a) el artista tiene trayectoria o (b) aparece en al menos un medio.
"""
import json, re, time, unicodedata
from datetime import date, timedelta, datetime, timezone
from pathlib import Path

import feedparser
import requests

RAIZ = Path(__file__).resolve().parent.parent
SALIDA = RAIZ / "data" / "catalogo.json"
CACHE = RAIZ / "data" / "cache_artistas.json"
INICIO_T = time.time()
UA = "SonarRadarBot/0.2 (+https://github.com/SonarRadar06/Sonar-radar)"
MB = "https://musicbrainz.org/ws/2/release-group"
VENTANA_DIAS = 90  # ampliada para rellenar; puede bajarse a 45 cuando el catálogo esté lleno
INICIO = "2026-01-01"
MAX_COMPROBACIONES = 0     # 0 = sin consultas extra por artista (rápido)
MIN_VOTOS = 1              # votos de una etiqueta en MusicBrainz para admitir sin medio
PRESUPUESTO_S = 14 * 60     # tiempo máximo total; lo pendiente se retoma mañana
MIN_PREVIOS = 4  # lanzamientos totales del artista (álbum/EP) para considerarlo con trayectoria

ETIQUETAS = [
    "black metal", "death metal", "thrash metal", "heavy metal", "metalcore",
    "deathcore", "progressive metal", "doom metal", "sludge metal", "grindcore",
    "post-metal", "hardcore", "hardcore punk", "punk", "post-punk", "emo",
    "screamo", "post-hardcore", "shoegaze", "noise rock", "grunge",
    "alternative rock", "progressive rock", "math rock",
    # hardcore estilo NYHC / beatdown / old school
    "new york hardcore", "beatdown hardcore", "metallic hardcore",
    "melodic hardcore", "youth crew", "straight edge",
    # más black metal
    "atmospheric black metal", "symphonic black metal", "melodic black metal",
    "raw black metal", "depressive black metal", "blackened death metal", "blackgaze",
]

# Estilos que NO se muestran como género (el disco solo se descarta si no le queda otro)
IGNORAR = {
    "artrock", "breakbeathardcore", "cowpunk", "cybermetal", "dancepunk",
    "digitalhardcore", "emoviolence", "experimentalelectronic", "gothenrock",
    "hardcoretechno",
}

# Si el disco lleva alguna de estas etiquetas, se descarta (hardcore electrónico)
EXCLUIR = (
    "breakbeat hardcore", "digital hardcore", "experimental electronic",
    "gabber", "techno", "happy hardcore", "happycore", "speedcore", "hardstyle",
    "breakcore", "jungle", "drum and bass", "rave", "hardcore dance",
    "terrorcore", "frenchcore", "uptempo", "uk hardcore", "hip hop", "hip-hop",
)

# Etiquetas que se muestran como género (subcadenas)
GENEROS_OK = (
    "metal", "core", "punk", "emo", "screamo", "shoegaze", "noise", "grunge",
    "doom", "sludge", "grind", "prog", "rock", "hardcore", "experimental", "jazz",
)

FEEDS = {
    "Heavy Music Guide": "https://heavyguide.no/feed/releases.xml",
    "Metal Injection": "https://metalinjection.net/feed",
    "Angry Metal Guy": "https://www.angrymetalguy.com/feed/",
    "Metalitalia": "https://www.metalitalia.com/feed/",
}

S = requests.Session()
S.headers.update({"User-Agent": UA, "Accept": "application/json"})


def norm(t):
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()


def mb_get(params):
    for intento in range(4):
        time.sleep(1.1)  # límite de MusicBrainz: 1 petición/s
        try:
            r = S.get(MB, params={**params, "fmt": "json"}, timeout=30)
            if r.status_code in (429, 503):
                time.sleep(5 * (intento + 1))
                continue
            r.raise_for_status()
            return r.json()
        except requests.RequestException as e:
            print(f"  aviso MB: {e}")
    return None


def descubrir_mb():
    hoy = date.today()
    desde = max(date.fromisoformat(INICIO), hoy - timedelta(days=VENTANA_DIAS))
    cand = {}
    for tag in ETIQUETAS:
        for offset in (0, 100, 200):
            q = (f'tag:"{tag}" AND (primarytype:album OR primarytype:ep) '
                 f'AND firstreleasedate:[{desde} TO {hoy}]')
            d = mb_get({"query": q, "limit": 100, "offset": offset})
            if not d:
                break
            grupos = d.get("release-groups", [])
            for g in grupos:
                if g.get("secondary-types"):
                    continue  # live, compilation, remix, etc.
                f = g.get("first-release-date", "")
                if len(f) != 10 or not (INICIO <= f <= str(hoy)):
                    continue
                ac = (g.get("artist-credit") or [{}])[0]
                art = ac.get("artist", {})
                nombre = art.get("name") or ac.get("name")
                if not nombre or nombre.lower() == "various artists":
                    continue
                cand[g["id"]] = {
                    "id": g["id"],
                    "artist": nombre,
                    "artist_id": art.get("id"),
                    "title": g.get("title"),
                    "type": g.get("primary-type", "").lower(),
                    "date": f,
                    "tags": sorted(g.get("tags", []), key=lambda x: -x.get("count", 0)),
                }
            if len(grupos) < 100:
                break
        print(f"MB '{tag}': {len(cand)} candidatos acumulados")
    return cand


def cargar_feeds():
    out = {}
    for nombre, url in FEEDS.items():
        try:
            r = S.get(url, timeout=30, headers={"Accept": "application/rss+xml, */*"})
            r.raise_for_status()
            f = feedparser.parse(r.content)
            out[nombre] = [(norm(e.get("title", "") + " " + e.get("summary", "")[:400]),
                            e.get("link", "")) for e in f.entries]
            print(f"Feed {nombre}: {len(out[nombre])} entradas")
        except Exception as e:
            print(f"Feed {nombre} falló: {e}")
    return out


def menciones(c, feeds):
    a, t = norm(c["artist"]), norm(c["title"])
    if len(t) < 3:
        return []
    res = []
    for nombre, entradas in feeds.items():
        for texto, link in entradas:
            if a in texto and t in texto:
                res.append((nombre, link))
                break
    return res


def tiene_trayectoria(c, cache):
    aid = c.get("artist_id")
    if not aid:
        return False
    if aid not in cache:
        d = mb_get({"artist": aid, "type": "album|ep", "limit": 1})
        if d is None:
            return False
        cache[aid] = d.get("release-group-count", 0)
    return cache[aid] >= MIN_PREVIOS


# Géneros generales que ve el usuario. Cada etiqueta fina de MusicBrainz se agrupa aquí.
# Un disco puede pertenecer a varias familias (p. ej. "blackened death metal").
FAMILIAS = [
    ("Black Metal", r"black metal|blackgaze|blackened"),
    ("Death Metal", r"death metal|melodeath|deathrash"),
    ("Thrash Metal", r"thrash"),
    ("Heavy Metal", r"heavy metal|power metal|speed metal|traditional metal|epic metal|nwobhm"),
    ("Doom / Sludge / Post-Metal", r"doom|sludge|stoner|post-metal|post metal"),
    ("Metal Progresivo", r"progressive metal|prog metal|djent|avant-garde metal"),
    ("Grindcore", r"grind|powerviolence"),
    ("Metalcore / Deathcore", r"metalcore|deathcore"),
    ("Hardcore", r"(?<!post-)(?<!post )hardcore|beatdown|youth crew|straight edge"),
    ("Post-Hardcore / Emo", r"post-hardcore|post hardcore|\bemo\b|emocore|screamo"),
    ("Punk", r"(?<!post-)(?<!post )\bpunk\b"),
    ("Post-Punk", r"post-punk|post punk"),
    ("Shoegaze / Noise Rock", r"shoegaze|noise rock"),
    ("Grunge / Rock Alternativo", r"grunge|alternative rock"),
    ("Rock Progresivo / Experimental",
     r"progressive rock|experimental rock|experimental metal|math rock|jazz fusion"),
]
NOMBRES_FAMILIA = [n for n, _ in FAMILIAS]
FAM_RE = [(n, re.compile(r)) for n, r in FAMILIAS]


def familias_de(nombre):
    n = nombre.lower()
    f = {fam for fam, rx in FAM_RE if rx.search(n)}
    if "Hardcore" in f:
        f.discard("Punk")  # "hardcore punk" cuenta solo como Hardcore
    return f


def a_familias(lista):
    """Convierte etiquetas finas (o familias ya guardadas) en familias, en orden fijo."""
    f = set()
    for g in lista:
        if g in NOMBRES_FAMILIA:
            f.add(g)
        elif compacta(g) not in IGNORAR:
            f |= familias_de(g)
    return [n for n in NOMBRES_FAMILIA if n in f]


def compacta(n):
    return re.sub(r"[^a-z0-9]", "", n.lower())


def limpiar(i):
    """Aplica exclusiones y agrupa en familias un disco ya guardado."""
    if any(x in g for g in i["genres"] for x in EXCLUIR):
        return None
    gs = a_familias(i["genres"])
    if not gs:
        return None
    i["genres"] = gs
    return i


def generos(c):
    return a_familias([t["name"] for t in c["tags"]])


def main():
    previo = {}
    if SALIDA.exists():
        previo = {i["id"]: i for i in json.loads(SALIDA.read_text("utf-8")).get("items", [])}
        previo = {k: v for k, v in ((k, limpiar(v)) for k, v in previo.items()) if v}

    cand = descubrir_mb()
    feeds = cargar_feeds()
    cache = {}
    if CACHE.exists():
        cache = json.loads(CACHE.read_text("utf-8"))

    def item_de(c, m, g):
        return {
            "id": c["id"], "artist": c["artist"], "title": c["title"],
            "type": c["type"], "date": c["date"], "genres": g,
            "cover": f"https://coverartarchive.org/release-group/{c['id']}/front-500",
            "sources": ["MusicBrainz"] + sorted({n for n, _ in m}),
            "links": [{"name": "MusicBrainz",
                       "url": f"https://musicbrainz.org/release-group/{c['id']}"}]
                     + [{"name": n, "url": l} for n, l in m if l],
        }

    nuevos = 0
    dudosos = []
    for c in cand.values():
        g = generos(c)
        if not g:
            continue
        nombres = [t["name"].lower() for t in c["tags"]]
        if any(x in n for n in nombres for x in EXCLUIR):
            continue
        m = menciones(c, feeds)
        votos = max((t.get("count", 0) for t in c["tags"]), default=0)
        if c["id"] in previo or m or votos >= MIN_VOTOS:
            if c["id"] not in previo:
                nuevos += 1
            previo[c["id"]] = item_de(c, m, g)
        else:
            dudosos.append((c, g))

    # Sin mención en medios: se comprueba la trayectoria del artista, con tope
    dudosos.sort(key=lambda x: x[0]["date"], reverse=True)
    hechas = 0
    for c, g in dudosos:
        conocido = c.get("artist_id") in cache
        if not conocido:
            if hechas >= MAX_COMPROBACIONES or time.time() - INICIO_T > PRESUPUESTO_S:
                continue
            hechas += 1
        if tiene_trayectoria(c, cache):
            previo[c["id"]] = item_de(c, [], g)
            nuevos += 1
    print(f"Candidatos MB: {len(cand)}, descartados por votos/género: {len(dudosos)}")
    print(f"Comprobaciones de trayectoria: {hechas} (dudosos: {len(dudosos)})")
    CACHE.parent.mkdir(exist_ok=True)
    CACHE.write_text(json.dumps(cache), "utf-8")

    items = sorted(previo.values(), key=lambda i: (i["date"], i["artist"]), reverse=True)
    SALIDA.parent.mkdir(exist_ok=True)
    SALIDA.write_text(json.dumps({
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "count": len(items), "items": items,
    }, ensure_ascii=False, indent=1), "utf-8")
    print(f"Catálogo: {len(items)} discos ({nuevos} nuevos)")


if __name__ == "__main__":
    main()
