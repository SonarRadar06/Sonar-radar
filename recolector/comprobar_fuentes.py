
"""Fase 1: comprueba las fuentes sin guardar candidatos ni modificar el repositorio."""

import json
import os
import re
import time
import xml.etree.ElementTree as ET

from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit, parse_qsl, urlencode
from urllib.robotparser import RobotFileParser

import feedparser
import requests
from bs4 import BeautifulSoup


AGENTE = (
    "SonarRadarBot/0.1 "
    "(+https://github.com/sonarradar06/Sonar-radar)"
)

PISTAS = re.compile(
    r"\b(album|albums|ep|lp|review|reviews|release|releases|debut)\b",
    re.I
)

SESION = requests.Session()
SESION.headers.update({"User-Agent": AGENTE})

CACHE_ROBOTS = {}


def pedir(url):
    return SESION.get(url, timeout=25)


def permitido(url):
    """No rastrea si no puede comprobar las reglas de robots.txt."""

    partes = urlsplit(url)
    base = f"{partes.scheme}://{partes.netloc}"

    if base not in CACHE_ROBOTS:
        robots_url = f"{base}/robots.txt"

        try:
            respuesta = pedir(robots_url)

            if respuesta.status_code == 404:
                CACHE_ROBOTS[base] = True
            elif respuesta.status_code == 200:
                reglas = RobotFileParser()
                reglas.set_url(robots_url)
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


def normalizar_url(url):
    """Normaliza enlaces conservando parámetros que identifican feeds."""

    partes = urlsplit(url)

    host = (partes.hostname or "").lower()

    if host.startswith("www."):
        host = host[4:]

    puerto = partes.port
    if puerto and puerto not in (80, 443):
        host = f"{host}:{puerto}"

    ruta = partes.path.rstrip("/") or "/"

    # Conservamos los parámetros: Press Noise los utiliza
    # para diferenciar sus categorías musicales.
    parametros = sorted(parse_qsl(
        partes.query,
        keep_blank_values=True
    ))

    consulta = urlencode(parametros, doseq=True)

    return urlunsplit((
        partes.scheme.lower(),
        host,
        ruta,
        consulta,
        ""
    ))

def informe(nombre, url, **datos):
    base = {
        "nombre": nombre,
        "url": url,
        "http": "-",
        "xml": "-",
        "entradas": 0,
        "reciente": "-",
        "indicios": "-",
        "estado": "FALLA",
        "motivo": "",
        "titulos": [],
        "enlaces": set()
    }
    return {**base, **datos}


def descubrir(portada):
    if not permitido(portada):
        raise ValueError(
            "No se puede comprobar robots.txt o el acceso está prohibido"
        )

    respuesta = pedir(portada)

    if respuesta.status_code != 200:
        return respuesta.status_code, []

    feeds = []
    soup = BeautifulSoup(respuesta.content, "html.parser")

    for elemento in soup.find_all("link", href=True):
        tipo = (elemento.get("type") or "").lower()
        relacion = elemento.get("rel") or []
        texto = (
            elemento["href"] + " " +
            (elemento.get("title") or "")
        ).lower()

        if (
            "alternate" in relacion
            and tipo in (
                "application/rss+xml",
                "application/atom+xml"
            )
            and "comment" not in texto
        ):
            url = urljoin(portada, elemento["href"])

            if url not in feeds:
                feeds.append(url)

    return respuesta.status_code, feeds


def analizar(nombre, url):
    inf = informe(nombre, url)

    try:
        if not permitido(url):
            inf["motivo"] = (
                "robots.txt no permite el acceso "
                "o no se ha podido comprobar"
            )
            return inf

        respuesta = pedir(url)
        inf["http"] = respuesta.status_code

        if respuesta.status_code != 200:
            inf["motivo"] = f"HTTP {respuesta.status_code}"
            return inf

        try:
            ET.fromstring(respuesta.content.strip())
            inf["xml"] = "sí"
        except ET.ParseError as error:
            inf["xml"] = "no"
            inf["estado"] = "REVISAR"
            inf["motivo"] = f"XML no válido: {error}"
            return inf

        feed = feedparser.parse(respuesta.content)

        if feed.bozo:
            inf["estado"] = "REVISAR"
            inf["motivo"] = "El feed presenta errores de lectura"
            return inf

        entradas = feed.entries
        inf["entradas"] = len(entradas)

        if not entradas:
            inf["motivo"] = "Sin entradas"
            return inf

        fechas = [
            entrada.get("published_parsed")
            or entrada.get("updated_parsed")
            for entrada in entradas
            if (
                entrada.get("published_parsed")
                or entrada.get("updated_parsed")
            )
        ]

        if fechas:
            inf["reciente"] = time.strftime(
                "%Y-%m-%d", max(fechas)
            )

        con_pista = 0

        for entrada in entradas:
            categorias = " ".join(
                etiqueta.get("term") or ""
                for etiqueta in entrada.get("tags", [])
            )

            texto = (
                f"{entrada.get('title', '')} "
                f"{categorias} "
                f"{entrada.get('link', '')}"
            )

            con_pista += bool(PISTAS.search(texto))

        inf["indicios"] = (
            f"{round(100 * con_pista / len(entradas))} %"
        )

        inf["titulos"] = [
            entrada.get("title", "(sin título)")[:100]
            for entrada in entradas[:5]
        ]

        inf["enlaces"] = {
            normalizar_url(entrada["link"])
            for entrada in entradas
            if entrada.get("link")
        }

        inf["estado"] = "FUNCIONA"

    except requests.RequestException as error:
        inf["motivo"] = (
            f"{type(error).__name__}: {error}"
        )[:200]

    except Exception as error:
        inf["motivo"] = (
            f"Error inesperado: {type(error).__name__}: {error}"
        )[:200]

    return inf


def celda(valor):
    return (
        str(valor)
        .replace("|", "/")
        .replace("\n", " ")
        .replace("<", "‹")
    )


def main():
    ruta = Path(__file__).parent / "fuentes.json"

    fuentes = json.loads(
        ruta.read_text(encoding="utf-8")
    )

    informes = []
    avisos = []

    for fuente in fuentes:
        if fuente.get("feed"):
            informes.append(
                analizar(fuente["nombre"], fuente["feed"])
            )
            continue

        try:
            http, feeds = descubrir(fuente["portada"])
            motivo = (
                "La portada no anuncia ningún feed"
                if http == 200 else f"HTTP {http}"
            )

        except (requests.RequestException, ValueError) as error:
            http = "-"
            feeds = []
            motivo = f"{type(error).__name__}: {error}"[:200]

        if not feeds:
            estado = "SIN FEED" if http == 200 else "FALLA"
            informes.append(
                informe(
                    fuente["nombre"],
                    fuente["portada"],
                    http=http,
                    estado=estado,
                    motivo=motivo
                )
            )

        for url in feeds[:3]:
            informes.append(
                analizar(fuente["nombre"], url)
            )

    vistas = set()

    for i, actual in enumerate(informes):
        clave = normalizar_url(actual["url"])

        if clave in vistas:
            avisos.append(
                f"Dirección repetida: {actual['url']}"
            )

        vistas.add(clave)

        for otra in informes[i + 1:]:
            comunes = actual["enlaces"] & otra["enlaces"]

            if comunes:
                denominador = min(
                    len(actual["enlaces"]),
                    len(otra["enlaces"])
                )

                if denominador:
                    porcentaje = round(
                        100 * len(comunes) / denominador
                    )
                    avisos.append(
                        f"{actual['nombre']} y {otra['nombre']}: "
                        f"{len(comunes)} entradas comunes "
                        f"({porcentaje} %)"
                    )

    claves = (
        "nombre", "estado", "http", "xml",
        "entradas", "reciente", "indicios", "motivo"
    )

    lineas = [
        "# Comprobación de fuentes",
        "",
        "| Fuente | Estado | HTTP | XML válido | Entradas | Más reciente | Indicios* | Motivo |",
        "|---|---|---|---|---|---|---|---|"
    ]

    lineas += [
        "| " + " | ".join(
            celda(actual[clave]) for clave in claves
        ) + " |"
        for actual in informes
    ]

    lineas += [
        "",
        "*Porcentaje de entradas que mencionan álbum, EP, reseña o lanzamiento. Es orientativo.",
        "",
        "## Direcciones comprobadas"
    ]

    lineas += [
        f"- {actual['nombre']}: `{actual['url']}`"
        for actual in informes
    ]

    lineas += ["", "## Duplicados"]
    lineas += (
        [f"- {aviso}" for aviso in avisos]
        if avisos else ["- No se han detectado"]
    )

    lineas += [
        "",
        "## Muestra de títulos (para revisar el contenido)"
    ]

    for actual in informes:
        if actual["titulos"]:
            lineas.append(f"### {actual['nombre']}")
            lineas += [
                f"- {celda(titulo)}"
                for titulo in actual["titulos"]
            ]

    texto = "\n".join(lineas)
    print(texto)

    resumen = os.environ.get("GITHUB_STEP_SUMMARY")

    if resumen:
        with open(resumen, "a", encoding="utf-8") as salida:
            salida.write(texto + "\n")


if __name__ == "__main__":
    main()
