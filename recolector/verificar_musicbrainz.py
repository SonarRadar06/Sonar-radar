
"""Fase 2: verifica metadatos de candidatos mediante MusicBrainz."""

import re
import time
import requests
import feedparser

FEED = "https://heavyguide.no/feed/releases.xml"
API = "https://musicbrainz.org/ws/2/release-group/"

AGENTE = (
    "SonarRadarBot/0.1 "
    "(+https://github.com/sonarradar06/Sonar-radar)"
)

SESION = requests.Session()
SESION.headers.update({
    "User-Agent": AGENTE,
    "Accept": "application/json",
})


def separar_artista_titulo(texto):
    """Separa los títulos con formato Artista — Álbum EP."""
    partes = re.split(r"\s+[—–-]\s+", texto, maxsplit=1)

    if len(partes) != 2:
        return None, None

    artista = partes[0].strip()
    titulo = re.sub(r"\s+(EP|LP)$", "", partes[1].strip(), flags=re.I)

    return artista, titulo


def obtener_candidatos():
    respuesta = SESION.get(FEED, timeout=20)
    respuesta.raise_for_status()

    feed = feedparser.parse(respuesta.content)
    candidatos = []

    for entrada in feed.entries:
        nombre = entrada.get("title", "").strip()

        if not re.search(r"\b(EP|LP)\s*$", nombre, re.I):
            continue

        artista, titulo = separar_artista_titulo(nombre)

        if artista and titulo:
            candidatos.append((artista, titulo))

    return candidatos


def buscar_musicbrainz(artista, titulo):
    parametros = {
        "query": f'artist:"{artista}" AND releasegroup:"{titulo}"',
        "fmt": "json",
        "limit": 5,
    }

    respuesta = SESION.get(
        API,
        params=parametros,
        timeout=20,
    )
    respuesta.raise_for_status()

    return respuesta.json().get("release-groups", [])


def verificar():
    print("SONAR RADAR — VERIFICACIÓN MUSICBRAINZ")
    print("=" * 55)

    candidatos = obtener_candidatos()
    print(f"Candidatos encontrados en el feed: {len(candidatos)}")
    print()

    for artista, titulo in candidatos:
        print(f"ARTISTA: {artista}")
        print(f"LANZAMIENTO: {titulo}")

        try:
            resultados = buscar_musicbrainz(artista, titulo)

            if not resultados:
                print("  Sin coincidencias en MusicBrainz.")
            else:
                for resultado in resultados:
                    nombre = resultado.get("title", "Sin título")
                    fecha = resultado.get("first-release-date", "Sin fecha")
                    tipo = resultado.get("primary-type", "Tipo desconocido")
                    puntuacion = resultado.get("score", "?")

                    secundarios = resultado.get("secondary-types", [])
                    if secundarios:
                        tipo += " / " + ", ".join(secundarios)

                    print(
                        f"  - {nombre} | {fecha} | {tipo} "
                        f"| Coincidencia: {puntuacion}%"
                    )

        except requests.RequestException as error:
            print(f"  Error de consulta: {error}")

        print("-" * 55)
        time.sleep(1.1)


if __name__ == "__main__":
    try:
        verificar()
    except Exception as error:
        print(f"ERROR GENERAL: {error}")
        raise

