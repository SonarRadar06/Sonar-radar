"""SONAR Radar — Novedades: recopilador de novedades RSS.

Genera releases.json a partir de varias fuentes RSS. Cada fuente se
procesa de forma aislada: si una falla, se registra el motivo y se
continúa con las demás.
"""
import html
import json
import os
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import feedparser
import requests

AGENTE = "SonarRadarBot/1.0 (+https://sonarradar06.github.io/Sonar-Music/)"
SALIDA = Path(__file__).resolve().parent.parent / "releases.json"
MAX_RESUMEN = 420
TIMEOUT = 25

# Fuentes de cobertura especializada (metal, hardcore, punk, post-punk...):
# se aceptan todos sus artículos, solo se descarta por tipo de contenido.
FUENTES_ESPECIALIZADAS = {
    "HeavyMusicGuide": "https://heavyguide.no/feed/releases.xml",
    "HeavyMusicGuide (próximos)": "https://heavyguide.no/feed/upcoming.xml",
    "Press Noise (metal)": "https://www.pressnoise.com/?feed=pn-feed&group=metal",
    "IDIOTEQ": "https://idioteq.com/feed/",
    "Distorted Sound": "https://distortedsoundmag.com/feed/",
    "Post-Punk.com": "https://post-punk.com/feed/",
}
# Fuentes de cobertura amplia (rock/indie en general): además del tipo de
# contenido, se exige que el texto mencione alguno de los estilos de interés.
FUENTES_AMPLIAS = {
    "Press Noise (rock)": "https://www.pressnoise.com/?feed=pn-feed&group=rock",
    "No Ripcord": "https://www.noripcord.com/feed",
}

ESTILOS = re.compile(
    r"\b(metal|hardcore|metalcore|punk|post-?punk|emo|screamo|post-?hardcore|"
    r"mathcore|post-?metal|shoegaze|grunge|sludge|doom|stoner|deathcore|"
    r"grindcore|crust|powerviolence|math\s?rock|noise\s?rock|black\s?metal|"
    r"death\s?metal|thrash|crossover|industrial\s?metal|alternative\s?rock)\b",
    re.I)

NO_LANZAMIENTO = re.compile(
    r"\b(interview|live review|gig review|concert review|live at|tour dates?|"
    r"line-?up|festival (line-?up|announce)|best (albums?|eps?|of)|"
    r"albums? of the (year|month|week)|year in review|obituary|r\.?i\.?p\.?|"
    r"playlist|premieres? (new )?(video|single)|music video|video premiere|"
    r"(new|debut) single|single review|book review|film review|"
    r"shares? new single|drops? new single|releases? new single)\b", re.I)


def normalizar_url(url):
    p = urlsplit(url.strip())
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
         if not k.lower().startswith("utm_") and k.lower() not in ("fbclid", "gclid", "ref")]
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/") or "/",
                       urlencode(sorted(q)), ""))


def normalizar_texto(t):
    t = unicodedata.normalize("NFKD", t or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).casefold()
    return " ".join(re.findall(r"[^\W_]+", t))


def limpiar_html(texto):
    texto = re.sub(r"<[^>]+>", " ", texto or "")
    texto = html.unescape(texto)
    return re.sub(r"\s+", " ", texto).strip()


def recortar(texto, limite=MAX_RESUMEN):
    if len(texto) <= limite:
        return texto
    return texto[:limite].rsplit(" ", 1)[0] + "…"


def extraer_imagen(entrada):
    for campo in ("media_content", "media_thumbnail"):
        for m in entrada.get(campo, []) or []:
            url = m.get("url")
            tipo = (m.get("medium") or m.get("type") or "")
            if url and (not tipo or "image" in tipo or tipo == "image"):
                return url
    for enc in entrada.get("links", []) or []:
        if enc.get("rel") == "enclosure" and str(enc.get("type", "")).startswith("image"):
            return enc.get("href")
    bruto = entrada.get("summary", "") or (entrada.get("content") or [{}])[0].get("value", "")
    m = re.search(r'<img[^>]+src=["\']([^"\']+)["\']', bruto)
    return m.group(1) if m else None


def fecha_entrada(entrada):
    import calendar
    f = entrada.get("published_parsed") or entrada.get("updated_parsed")
    if not f:
        return None
    return datetime.fromtimestamp(calendar.timegm(f), timezone.utc)


def recolectar_fuente(sesion, nombre, url, exige_estilo):
    items, error = [], None
    try:
        r = sesion.get(url, timeout=TIMEOUT)
        if r.status_code != 200:
            return [], f"http_{r.status_code}"
        feed = feedparser.parse(r.content)
        if not feed.entries:
            return [], "sin_entradas" if not feed.bozo else "error_formato"
        for e in feed.entries:
            titulo = limpiar_html(e.get("title", ""))
            enlace = (e.get("link") or "").strip()
            fecha = fecha_entrada(e)
            if not titulo or not enlace.startswith("http") or not fecha:
                continue
            resumen = limpiar_html(e.get("summary", ""))
            categorias = " ".join(t.get("term") or "" for t in e.get("tags", []))
            contexto = f"{titulo} {categorias} {resumen}"
            if NO_LANZAMIENTO.search(f"{titulo} {categorias}"):
                continue
            if exige_estilo and not ESTILOS.search(contexto):
                continue
            items.append({
                "title": titulo,
                "date": fecha.isoformat(),
                "source": nombre,
                "url": normalizar_url(enlace),
                "image": extraer_imagen(e),
                "summary": recortar(resumen),
            })
        return items, ("con_avisos" if feed.bozo else "ok")
    except requests.RequestException as ex:
        return [], f"error_red_{type(ex).__name__}"
    except Exception as ex:  # cualquier fuente puede fallar sin tumbar el resto
        return [], f"error_{type(ex).__name__}"


def deduplicar(items):
    vistos_url, vistos_titulo, resultado = set(), {}, []
    for it in sorted(items, key=lambda x: x["date"], reverse=True):
        if it["url"] in vistos_url:
            continue
        clave_titulo = (normalizar_texto(it["title"]), it["date"][:10])
        if clave_titulo in vistos_titulo:
            continue
        vistos_url.add(it["url"])
        vistos_titulo[clave_titulo] = True
        resultado.append(it)
    return resultado


def main():
    sesion = requests.Session()
    sesion.headers.update({"User-Agent": AGENTE})
    todos, estado_fuentes = [], {}
    for nombre, url in FUENTES_ESPECIALIZADAS.items():
        items, estado = recolectar_fuente(sesion, nombre, url, exige_estilo=False)
        estado_fuentes[nombre] = estado
        todos += items
    for nombre, url in FUENTES_AMPLIAS.items():
        items, estado = recolectar_fuente(sesion, nombre, url, exige_estilo=True)
        estado_fuentes[nombre] = estado
        todos += items

    items = deduplicar(todos)
    items.sort(key=lambda x: x["date"], reverse=True)

    salida = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "count": len(items),
        "sources_status": estado_fuentes,
        "items": items,
    }
    SALIDA.write_text(json.dumps(salida, ensure_ascii=False, indent=2), encoding="utf-8")

    for nombre, estado in estado_fuentes.items():
        print(f"Fuente {nombre}: {estado}")
    print(f"Total de novedades: {len(items)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
