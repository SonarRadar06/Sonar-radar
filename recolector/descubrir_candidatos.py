"""Fase 2: descubre posibles lanzamientos desde los feeds RSS."""

import json
import re
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
from urllib.robotparser import RobotFileParser

import feedparser
import requests


AGENTE = (
    "SonarRadarBot/0.1 "
    "(+https://github.com/sonarradar06/Sonar-radar)"
)

VENTANA_DIAS = 30

PISTAS = re.compile(
    r"\b(album|albums|ep|lp|debut|new record|new album|"
    r"full-length|studio album|tracklist)\b",
    re.I
)

DESCARTAR = re.compile(
    r"\b(interview|interviews|live review|live album|"
    r"concert review|best albums|albums of the year|"
    r"bubbling under|compilation|box set|anniversary collection|"
    r"live-in-studio|first single|vinyl box|"
    r"debut single|albums we missed|promotional videos|"
    r"2027|coming soon|coming february|coming january|"
    r"out january 2027|out february 2027)\b",
    re.I
)

SESION = requests.Session()
SESION.headers.update({"User-Agent": AGENTE})
CACHE_ROBOTS = {}


FEEDS_ADICIONALES = {
    "IDIOTEQ": "https://idioteq.com/feed/",
    "Distorted Sound": "https://distortedsoundmag.com/feed/",
    "No Ripcord": "https://www.noripcord.com/rss/",
    "Post-Punk.com": "https://post-punk.com/feed/",
}


def permitido(url):
    partes = urlsplit(url)
    base = f"{partes.scheme}://{partes.netloc}"

    if base not in CACHE_ROBOTS:
        try:
            respuesta = SESION.get(
                f"{base}/robots.txt",
                timeout=20
            )

            if respuesta.status_code == 404:
                CACHE_ROBOTS[base] = True
            elif respuesta.status_code == 200:
                reglas = RobotFileParser()
                reglas.parse(respuesta.text.splitlines())
                CACHE_ROBOTS[base] = reglas
            else:
                CACHE_ROBOTS[base] = False

        except requests.RequestException:
            CACHE_ROBOTS[base] = False

    reglas = CACHE_ROBOTS[base]

    if reglas is True:
        return True
    if reglas is False:
        return False

    return reglas.can_fetch(AGENTE, url)


def fecha_entrada(entrada):
    fecha = (
        entrada.get("published_parsed")
        or entrada.get("updated_parsed")
    )

    if fecha:
        return datetime.fromtimestamp(
            time.mktime(fecha),
            timezone.utc
        )

    texto = (
        entrada.get("published")
        or entrada.get("updated")
    )

    if texto:
        try:
            fecha = parsedate_to_datetime(texto)
            if fecha.tzinfo is None:
                fecha = fecha.replace(tzinfo=timezone.utc)
            return fecha.astimezone(timezone.utc)
        except (TypeError, ValueError):
            return None

    return None


def obtener_feeds():
    ruta = Path(__file__).parent / "fuentes.json"
    fuentes = json.loads(ruta.read_text(encoding="utf-8"))

    feeds = []

    for fuente in fuentes:
        if fuente.get("feed"):
            feeds.append((
                fuente["nombre"],
                fuente["feed"]
            ))
        elif fuente["nombre"] in FEEDS_ADICIONALES:
            feeds.append((
                fuente["nombre"],
                FEEDS_ADICIONALES[fuente["nombre"]]
            ))

    return feeds


def descubrir():
    limite = datetime.now(timezone.utc) - timedelta(
        days=VENTANA_DIAS
    )

    candidatos = {}
    incidencias = []

    for nombre, url in obtener_feeds():
        print(f"Consultando: {nombre}")

        if not permitido(url):
            incidencias.append(
                f"{nombre}: acceso no permitido o robots.txt no verificable"
            )
            continue

        try:
            respuesta = SESION.get(url, timeout=25)
            respuesta.raise_for_status()
            feed = feedparser.parse(respuesta.content)

            if feed.bozo:
                incidencias.append(
                    f"{nombre}: feed con errores de lectura"
                )
                continue

            for entrada in feed.entries:
                fecha = fecha_entrada(entrada)

                if not fecha or fecha < limite:
                    continue

                titulo = entrada.get("title", "").strip()
                enlace = entrada.get("link", "").strip()
                resumen = entrada.get("summary", "")

                if not titulo or not enlace:
                    continue

                texto = f"{titulo} {resumen}"

                texto = f"{titulo} {resumen}"

                if DESCARTAR.search(f"{titulo} {enlace}"):
                    continue

                if not PISTAS.search(texto):
                    continue

                partes = urlsplit(enlace)

                parametros = [
                    (k, v) for k, v in parse_qsl(
                        partes.query,
                        keep_blank_values=True
                    )
                    if not k.lower().startswith("utm_")
                    and k.lower() not in ("fbclid", "gclid")
                ]

                clave = urlunsplit((
                    partes.scheme.lower(),
                    partes.netloc.lower(),
                    partes.path.rstrip("/") or "/",
                    urlencode(sorted(parametros), doseq=True),
                    ""
                ))

                if clave not in candidatos:
                    candidatos[clave] = {
                        "titulo": titulo,
                        "enlace": enlace,
                        "fecha": fecha.strftime("%Y-%m-%d"),
                        "fuentes": [nombre]
                    }
                if clave not in candidatos:
                    candidatos[clave] = {
                        "titulo": titulo,
                        "enlace": enlace,
                        "fecha": fecha.strftime("%Y-%m-%d"),
                        "fuentes": [nombre]
                    }
                elif nombre not in candidatos[clave]["fuentes"]:
                    candidatos[clave]["fuentes"].append(nombre)

        except requests.RequestException as error:
            incidencias.append(
                f"{nombre}: {type(error).__name__}"
            )

    return candidatos, incidencias


def main():
    candidatos, incidencias = descubrir()

    print("\n# Descubrimiento de candidatos")
    print(f"\nVentana: últimos {VENTANA_DIAS} días")
    print(f"Posibles artículos encontrados: {len(candidatos)}")

    for candidato in sorted(
        candidatos.values(),
        key=lambda item: item["fecha"],
        reverse=True
    ):
        print(
            f"\n- {candidato['fecha']} | {candidato['titulo']}"
        )
        print(f"  Fuente: {', '.join(candidato['fuentes'])}")
        print(f"  Enlace: {candidato['enlace']}")

    print("\n## Incidencias")

    if incidencias:
        for incidencia in incidencias:
            print(f"- {incidencia}")
    else:
        print("- Ninguna")


if __name__ == "__main__":
    main()
