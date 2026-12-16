
"""SONAR Radar: descifrar, acumular y revisar candidatos en el PC.

  py revisar.py clave            crea la clave (una sola vez)
  py revisar.py ARCHIVO.zip      importa una descarga y revisa
  py revisar.py                  continúa la revisión
Nada se guarda sin cifrar y nada entra en el catálogo.
"""
import json, os, shutil, subprocess, sys, zipfile
from pathlib import Path

CARPETA = Path(os.environ.get("SONAR_DIR", Path.home() / "SonarRadar"))
CLAVE = CARPETA / "clave-privada.txt"
ESTADO = CARPETA / "acumulado.age"


def ejecutar(args, entrada=None):
    if not shutil.which(args[0]):
        sys.exit(f"No encuentro '{args[0]}'. Instala age y abre otra ventana.")
    r = subprocess.run(args, input=entrada, capture_output=True)
    if r.returncode != 0:
        sys.exit(f"{args[0]} ha fallado. ¿Es la clave correcta y el archivo completo?")
    return r.stdout


def publica():
    if not CLAVE.exists():
        sys.exit("No hay clave. Ejecuta primero: py revisar.py clave")
    return ejecutar(["age-keygen", "-y", str(CLAVE)]).decode().strip()


def crear_clave():
    CARPETA.mkdir(parents=True, exist_ok=True)
    if CLAVE.exists():
        print("La clave ya existe; no la sobrescribo.")
    else:
        ejecutar(["age-keygen", "-o", str(CLAVE)])
    print("Clave PÚBLICA (copia solo esta línea en GitHub):")
    print(publica())


def descifrar(datos):
    publica()
    return json.loads(ejecutar(["age", "-d", "-i", str(CLAVE)], datos))


def guardar(estado):
    temporal = ESTADO.with_suffix(".nuevo")
    ejecutar(["age", "-r", publica(), "-o", str(temporal)],
             json.dumps(estado, ensure_ascii=False).encode())
    os.replace(temporal, ESTADO)


def cargar():
    return descifrar(ESTADO.read_bytes()) if ESTADO.exists() else {}


def fusionar(estado, nuevos):
    altas = 0
    for n in nuevos:
        v = estado.get(n["id"])
        if not v:
            n["decision"] = "pendiente"
            estado[n["id"]] = n
            altas += 1
            continue
        enlaces = {a["enlace"] for a in v["articulos"]}
        v["articulos"] += [a for a in n["articulos"] if a["enlace"] not in enlaces]
        # Un fallo temporal no sustituye a un resultado anterior.
        if n["musicbrainz"] != "error_temporal":
            for k in ("musicbrainz", "opciones", "filtro", "motivo_filtro"):
                v[k] = n[k]
    return altas


def importar(ruta, estado):
    ruta = Path(ruta)
    if ruta.suffix.lower() == ".zip":
        with zipfile.ZipFile(ruta) as z:
            datos = z.read("candidatos.age")
    else:
        datos = ruta.read_bytes()
    paquete = descifrar(datos)
    altas = fusionar(estado, paquete["candidatos"])
    guardar(estado)
    print(f"Importados: {len(paquete['candidatos'])} (nuevos: {altas})")
    print("Fuentes:", ", ".join(f"{k}: {v}" for k, v in paquete["fuentes"].items()))


def limpio(x):
    """Evita que un texto externo manipule la terminal."""
    return "".join(c if c.isprintable() else " " for c in str(x))


def revisar(estado):
    descartes = input("\n¿Incluir los descartados por el filtro? (s/N): ").lower() == "s"
    orden = {"publicado": 0, "dudoso": 1, "descartado": 2}
    cola = sorted((c for c in estado.values() if c["decision"] == "pendiente"
                   and (descartes or c["filtro"] != "descartado")),
                  key=lambda c: orden[c["filtro"]])
    for i, c in enumerate(cola, 1):
        print(f"\n[{i}/{len(cola)}] {limpio(c['titulo'])}")
        print(f"  Filtro: {c['filtro']} ({c['motivo_filtro']})")
        print(f"  MusicBrainz: {c['musicbrainz']}")
        for o in c["opciones"]:
            print(limpio(f"    · {o['artista']} - {o['disco']} | {o['fecha'] or 'sin fecha'}"
                         f" | {o['tipo']} | {', '.join(filter(None, o['etiquetas']))}"))
        for a in c["articulos"]:
            print(limpio(f"  {a['fuente']} ({a['fecha_articulo']}): {a['enlace']}"))
        r = input("  [a]probar  [r]echazar  [Intro] dejar pendiente  [s]alir: ").lower()
        if r == "s":
            break
        if r in ("a", "r"):
            c["decision"] = "aprobado" if r == "a" else "rechazado"
            guardar(estado)
    for d in ("aprobado", "rechazado", "pendiente"):
        print(f"{d}: {sum(c['decision'] == d for c in estado.values())}")


def main():
    if sys.argv[1:] == ["clave"]:
        return crear_clave()
    publica()
    estado = cargar()
    if sys.argv[1:]:
        importar(sys.argv[1], estado)
    revisar(estado)


if __name__ == "__main__":
    main()
