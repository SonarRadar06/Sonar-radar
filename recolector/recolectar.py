
"""SONAR Radar, fase 2: descubrir, filtrar, agrupar, verificar y cifrar.

Los logs solo muestran recuentos, nombres de fuentes configuradas y códigos
de error. Los candidatos solo existen en memoria hasta salir cifrados.
"""
import calendar, hashlib, html, json, os, re, shutil, subprocess, sys, time
import unicodedata, warnings
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import feedparser
import requests

warnings.filterwarnings("ignore")

AGENTE = "SonarRadarBot/0.2 (+https://github.com/sonarradar06/Sonar-radar)"
API = "https://musicbrainz.org/ws/2/release-group/"
VENTANA_DIAS = 30
INICIO_CATALOGO = f"{datetime.now(timezone.utc).year}-01-01"
PAUSA_MB = 1.1
MAX_SEGUNDOS_MB = 900
MAX_BYTES = 10_000_000

FEEDS_ADICIONALES = {
    "IDIOTEQ": "https://idioteq.com/feed/",
    "Distorted Sound": "https://distortedsoundmag.com/feed/",
    "No Ripcord": "https://www.noripcord.com/rss/",
    "Post-Punk.com": "https://post-punk.com/feed/",
}

# Se aplican solo al título del artículo.
NO_LANZAMIENTO = re.compile(
    r"\b(interview|live review|gig review|concert review|live album|live at|"
    r"tour|festival|line-?up|best (albums|eps|of)|albums of the (year|month|week)|"
    r"year in review|bubbling under|compilation|box set|reissue|remaster(ed)?|"
    r"anniversary|best of|greatest hits|obituary|rip|playlist|premieres? (new )?video|"
    r"music video|video premiere|(first|new|debut) single|single review|film review|"
    r"book review)\b", re.I)
ANUNCIO = re.compile(
    r"\b(announc\w*|details? (new|upcoming|debut)|reveals?|teases?|upcoming|"
    r"forthcoming|coming soon|pre-?order|sets? release date|due (out|in|on)|"
    r"out (next|in|on) \w+)\b", re.I)
PUBLICADO = re.compile(
    r"\b(review(ed)?|out now|available now|releases? (their |a )?(new |debut )?"
    r"(album|ep|lp)|album stream|full stream|streaming in full)\b", re.I)
PISTAS = re.compile(r"\b(albums?|ep|lp|full-length|debut|record)\b", re.I)


# ---------- utilidades ----------

def normalizar(texto):
    t = unicodedata.normalize("NFKD", texto or "")
    t = "".join(c for c in t if not unicodedata.combining(c)).casefold()
    return " ".join(re.findall(r"[^\W_]+", t.replace("&", " and ")))


def limpiar_url(url):
    p = urlsplit(url.strip())
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
         if not k.lower().startswith("utm_") and k.lower() not in ("fbclid", "gclid")]
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip("/") or "/",
                       urlencode(sorted(q)), ""))


def fecha_entrada(entrada):
    f = entrada.get("published_parsed") or entrada.get("updated_parsed")
    return datetime.fromtimestamp(calendar.timegm(f), timezone.utc) if f else None


# ---------- descubrimiento ----------

def permitido(sesion, url, cache):
    p = urlsplit(url)
    base = f"{p.scheme}://{p.netloc}"
    if base not in cache:
        try:
            r = sesion.get(base + "/robots.txt", timeout=20)
            if r.status_code == 404:
                cache[base] = True
            elif r.status_code == 200:
                reglas = RobotFileParser()
                reglas.parse(r.text.splitlines())
                cache[base] = reglas
            else:
                cache[base] = False
        except requests.RequestException:
            cache[base] = False
    reglas = cache[base]
    return reglas if isinstance(reglas, bool) else reglas.can_fetch(AGENTE, url)


def clasificar(titulo, enlace, resumen, categorias, fuente):
    """Devuelve (estado, motivo). Ante la duda, 'dudoso'."""
    ruta = urlsplit(enlace).path.replace("-", " ")
    contexto = f"{titulo} {ruta} {categorias}"
    if NO_LANZAMIENTO.search(f"{titulo} {categorias}"):
        return "descartado", "entrevista, directo, noticia, single, lista o reedición"
    publicado = bool(PUBLICADO.search(contexto))
    if ANUNCIO.search(titulo) and not publicado:
        return "descartado", "anuncio"
    if publicado and PISTAS.search(f"{contexto} {resumen}"):
        return "publicado", "reseña o señal de publicación"
    if fuente == "HeavyMusicGuide":
        return "publicado", "feed de lanzamientos"
    if PISTAS.search(f"{contexto} {resumen}"):
        return "dudoso", "menciona álbum o EP sin confirmar publicación"
    if publicado:
        return "dudoso", "reseña sin formato identificado"
    return "descartado", "sin indicios de álbum o EP"


def separar(titulo):
    """Extrae (artista, disco) solo si el patrón es claro."""
    t = html.unescape(titulo).strip()
    t = re.sub(r"^(album|ep|lp)?\s*reviews?\s*[:|–—-]\s*", "", t, flags=re.I)
    t = re.sub(r"\s*[\[(][^\])]*(review|album|ep|lp)[^\])]*[\])]\s*$", "", t, flags=re.I)
    t = re.sub(r"\s*[|–—-]\s*(album |ep )?review\s*$", "", t, flags=re.I)
    m = (re.match(r"(.+?)\s+[—–-]\s+(.+)$", t)
         or re.match(r"(.+?)\s*[:,]?\s+[‘“'\"](.+?)[’”'\"]$", t))
    if not m:
        return None, None
    artista, disco = m.group(1).strip(), m.group(2).strip().strip("‘’“”'\"")
    artista = re.sub(r"\s+(releases?|shares?|unleash(es)?)\b.*$", "", artista, flags=re.I)
    disco = re.sub(r"\s+(EP|LP)$", "", disco, flags=re.I)
    if not normalizar(artista) or not normalizar(disco) or len(artista) > 100:
        return None, None
    return artista, disco


def descubrir(sesion):
    fuentes = json.loads((Path(__file__).parent / "fuentes.json").read_text("utf-8"))
    limite = datetime.now(timezone.utc) - timedelta(days=VENTANA_DIAS)
    robots, grupos, estado_fuentes = {}, {}, {}
    for fuente in fuentes:
        nombre = fuente["nombre"]
        url = fuente.get("feed") or FEEDS_ADICIONALES.get(nombre)
        try:
            if not url:
                estado_fuentes[nombre] = "sin_feed"
                continue
            if not permitido(sesion, url, robots):
                estado_fuentes[nombre] = "robots"
                continue
            r = sesion.get(url, timeout=25)
            if r.status_code != 200:
                estado_fuentes[nombre] = f"http_{r.status_code}"
                continue
            if len(r.content) > MAX_BYTES:
                estado_fuentes[nombre] = "demasiado_grande"
                continue
            feed = feedparser.parse(r.content)
            if not feed.entries:
                estado_fuentes[nombre] = "sin_entradas"
                continue
            estado_fuentes[nombre] = "con_avisos" if feed.bozo else "ok"
            for e in feed.entries:
                agregar(grupos, e, nombre, limite)
        except Exception as error:  # nunca mostrar el mensaje
            estado_fuentes[nombre] = f"error_{type(error).__name__}"
    return list(grupos.values()), estado_fuentes


def agregar(grupos, e, fuente, limite):
    fecha = fecha_entrada(e)
    titulo = html.unescape(e.get("title", "")).strip()
    enlace = e.get("link", "").strip()
    if not fecha or fecha < limite or not titulo or not enlace.startswith("http"):
        return
    enlace = limpiar_url(enlace)
    categorias = " ".join(t.get("term") or "" for t in e.get("tags", []))
    resumen = re.sub(r"<[^>]+>", " ", e.get("summary", ""))
    estado, motivo = clasificar(titulo, enlace, resumen, categorias, fuente)
    artista, disco = separar(titulo) if estado != "descartado" else (None, None)
    base = f"{normalizar(artista)}|{normalizar(disco)}" if artista else enlace
    clave = hashlib.sha256(base.encode()).hexdigest()[:16]
    g = grupos.setdefault(clave, {
        "id": clave, "titulo": titulo, "artista": artista, "disco": disco,
        "filtro": estado, "motivo_filtro": motivo, "articulos": []})
    orden = ("descartado", "dudoso", "publicado")
    if orden.index(estado) > orden.index(g["filtro"]):
        g["filtro"], g["motivo_filtro"] = estado, motivo
    if all(a["enlace"] != enlace for a in g["articulos"]):
        g["articulos"].append({
            "fuente": fuente, "titulo": titulo, "enlace": enlace,
            "fecha_articulo": fecha.strftime("%Y-%m-%d")})


# ---------- MusicBrainz ----------

class MusicBrainz:
    def __init__(self, sesion):
        self.sesion = sesion
        self.ultima = 0.0
        self.inicio = time.monotonic()
        self.fallos_seguidos = 0

    def buscar(self, artista, disco):
        """Devuelve (lista, None) o (None, estado_de_error)."""
        def q(x):
            return x.replace("\\", "\\\\").replace('"', '\\"')
        params = {"query": f'artist:"{q(artista)}" AND releasegroup:"{q(disco)}"',
                  "fmt": "json", "limit": 10}
        if self.fallos_seguidos >= 5 or time.monotonic() - self.inicio > MAX_SEGUNDOS_MB:
            return None, "error_temporal"
        for intento in range(3):
            time.sleep(max(0, PAUSA_MB - (time.monotonic() - self.ultima)))
            espera = 5 * 2 ** intento
            try:
                r = self.sesion.get(API, params=params, timeout=30)
                self.ultima = time.monotonic()
                if r.status_code == 200:
                    datos = r.json()["release-groups"]
                    self.fallos_seguidos = 0
                    return datos, None
                if r.status_code not in (429, 500, 502, 503, 504):
                    return None, "error_consulta"
                ra = r.headers.get("Retry-After", "")
                if ra.isdigit():
                    espera = max(espera, min(int(ra), 60))
            except (requests.RequestException, ValueError, KeyError):
                self.ultima = time.monotonic()
            if intento < 2:
                time.sleep(espera)
        self.fallos_seguidos += 1
        return None, "error_temporal"


def credito(rg):
    return "".join(c.get("name", "") + c.get("joinphrase", "")
                   for c in rg.get("artist-credit", []))


def evaluar(artista, disco, resultados):
    """'coincidencia' solo si artista y disco son iguales y es álbum o EP."""
    a, d = normalizar(artista), normalizar(disco)
    exactos = [r for r in resultados
               if normalizar(r.get("title")) == d and normalizar(credito(r)) == a]
    validos = [r for r in exactos
               if r.get("primary-type") in ("Album", "EP") and not r.get("secondary-types")]
    parecidos = exactos or [r for r in resultados
                            if normalizar(r.get("title")) == d
                            or normalizar(credito(r)) == a
                            or int(r.get("score", 0)) >= 90]
    if len(exactos) == 1 and len(validos) == 1:
        estado = "coincidencia"
    elif parecidos:
        estado = "ambiguo"
    else:
        estado = "sin_resultados"
    opciones = [{
        "id": r.get("id"), "disco": r.get("title"), "artista": credito(r),
        "fecha": r.get("first-release-date") or "",
        "tipo": " / ".join([r.get("primary-type") or "?"] + r.get("secondary-types", [])),
        "etiquetas": [t.get("name") for t in r.get("tags", [])]}
        for r in (validos if estado == "coincidencia" else parecidos[:5])]
    return estado, opciones


def verificar(sesion, grupos):
    mb = MusicBrainz(sesion)
    hoy = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    for g in sorted(grupos, key=lambda x: x["filtro"] != "publicado"):
        g["musicbrainz"], g["opciones"] = "no_consultado", []
        if g["filtro"] == "descartado":
            continue
        if not g["artista"]:
            g["musicbrainz"] = "no_consultable"
            continue
        resultados, error = mb.buscar(g["artista"], g["disco"])
        if error:
            g["musicbrainz"] = error
            continue
        g["musicbrainz"], g["opciones"] = evaluar(g["artista"], g["disco"], resultados)
        if g["musicbrainz"] == "coincidencia":
            fecha = g["opciones"][0]["fecha"]
            if fecha and fecha[:4] < INICIO_CATALOGO[:4]:
                g["filtro"], g["motivo_filtro"] = "descartado", f"disco anterior a {INICIO_CATALOGO[:4]}"
            elif len(fecha) == 10 and fecha > hoy:
                g["filtro"], g["motivo_filtro"] = "dudoso", "fecha de lanzamiento futura"


# ---------- salida cifrada ----------

def cifrar(datos, clave_publica, destino):
    """El texto en claro pasa a age por tubería: no toca el disco."""
    r = subprocess.run(["age", "-r", clave_publica, "-o", str(destino)],
                       input=json.dumps(datos, ensure_ascii=False).encode(),
                       capture_output=True)
    if r.returncode != 0:
        destino.unlink(missing_ok=True)
        raise RuntimeError("cifrado")


def ficticios():
    g = {"id": "prueba0000000001", "titulo": "Artista Ficticio - Disco de Prueba",
         "artista": "Artista Ficticio", "disco": "Disco de Prueba",
         "filtro": "publicado", "motivo_filtro": "dato ficticio",
         "musicbrainz": "no_consultado", "opciones": [],
         "articulos": [{"fuente": "Prueba", "titulo": "Dato ficticio",
                        "enlace": "https://example.org/prueba",
                        "fecha_articulo": "2026-12-01"}]}
    return [g], {"Prueba": "ok"}


def main():
    clave = os.environ.get("AGE_PUBLIC_KEY", "").strip()
    if not re.fullmatch(r"age1[0-9a-z]{58}", clave) or not shutil.which("age"):
        print("ERROR: falta age o el secreto AGE_PUBLIC_KEY no es válido.")
        return 1
    destino = Path(os.environ.get("SALIDA", "candidatos.age"))
    sesion = requests.Session()
    sesion.headers.update({"User-Agent": AGENTE})
    if os.environ.get("MODO_PRUEBA") == "true":
        grupos, fuentes = ficticios()
    else:
        grupos, fuentes = descubrir(sesion)
        if not any(v in ("ok", "con_avisos") for v in fuentes.values()):
            for nombre, v in fuentes.items():
                print(f"Fuente {nombre}: {v}")
            print("ERROR: ninguna fuente disponible.")
            return 1
        verificar(sesion, grupos)
    cifrar({"version": 1, "generado": datetime.now(timezone.utc).isoformat(),
            "fuentes": fuentes, "candidatos": grupos}, clave, destino)
    for nombre, v in fuentes.items():
        print(f"Fuente {nombre}: {v}")
    print("Filtro:", dict(Counter(g["filtro"] for g in grupos)))
    print("MusicBrainz:", dict(Counter(g["musicbrainz"] for g in grupos)))
    print("Archivo cifrado creado.")
    return 0


if __name__ == "__main__":
    try:
        codigo = main()
    except Exception as error:  # sin traza: podría contener nombres
        print(f"ERROR: {type(error).__name__}")
        codigo = 1
    sys.exit(codigo)
