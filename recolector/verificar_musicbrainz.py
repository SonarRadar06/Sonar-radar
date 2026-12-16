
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
    """Separa artista y título del lanzamiento."""
    partes = re.split(r"\s+[—–-]\s+", texto, maxsplit=1)

    if len(partes) != 2:
        return None, None

    artista = partes[0].strip()
    titulo = re.sub(
        r"\s+(EP|LP)$",
        "",
        partes[1].strip(),
        flags=re.I,
    )

    return artista, titulo


def obtener_candidatos():
    """Lee los lanzamientos EP del feed de HeavyMusicGuide."""
    respuesta = SESION.get(FEED, timeout=30)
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
    """Consulta MusicBrainz con hasta tres intentos."""
    parametros = {
        "query": f'artist:"{artista}" AND releasegroup:"{titulo}"',
        "fmt": "json",
        "limit": 5,
    }

    for intento in range(3):
        try:
            respuesta = SESION.get(
                API,
                params=parametros,
                timeout=30,
            )
            respuesta.raise_for_status()

            return respuesta.json().get("release-groups", [])

        except requests.RequestException as error:
            if intento == 2:
                raise

            espera = 5 * (2 ** intento)

            print(
                f"  Error temporal: {error}. "
                f"Reintento {intento + 1}/2 en {espera} segundos."
            )

            time.sleep(espera)


def verificar():
    """Verifica todos los candidatos y muestra los resultados."""
    print("SONAR RADAR — VERIFICACIÓN MUSICBRAINZ")
    print("=" * 60)

    candidatos = obtener_candidatos()

    print(f"Candidatos encontrados en el feed: {len(candidatos)}")
    print()

    coincidencias = 0
    sin_resultados = 0
    errores = 0

    for artista, titulo in candidatos:
        print(f"ARTISTA: {artista}")
        print(f"LANZAMIENTO: {titulo}")

        try:
            resultados = buscar_musicbrainz(artista, titulo)

            if not resultados:
                print("  Sin coincidencias en MusicBrainz.")
                sin_resultados += 1

            else:
                coincidencias += 1

                for resultado in resultados:
                    nombre = resultado.get("title", "Sin título")
                    fecha = resultado.get(
                        "first-release-date",
                        "Sin fecha",
                    )
                    tipo = resultado.get(
                        "primary-type",
                        "Tipo desconocido",
                    )
                    puntuacion = resultado.get("score", "?")

                    secundarios = resultado.get(
                        "secondary-types",
                        [],
                    )

                    if secundarios:
                        tipo += " / " + ", ".join(secundarios)

                    print(
                        f"  - {nombre} | {fecha} | {tipo} "
                        f"| Coincidencia: {puntuacion}%"
                    )

        except requests.RequestException as error:
            print(f"  Error definitivo de consulta: {error}")
            errores += 1

        print("-" * 60)

        # MusicBrainz recomienda no superar una petición por segundo.
        # Dejamos tres segundos entre candidatos.
        time.sleep(3)

    print()
    print("=" * 60)
    print("RESUMEN")
    print(f"Candidatos analizados: {len(candidatos)}")
    print(f"Con coincidencias: {coincidencias}")
    print(f"Sin coincidencias: {sin_resultados}")
    print(f"Con errores: {errores}")
    print("=" * 60)


if __name__ == "__main__":
    try:
        verificar()
    except Exception as error:
        print(f"ERROR GENERAL: {error}")
        raise
