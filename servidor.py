#"""API de solo lectura para monitorear OpenSSH y Apache en Debian."""

import argparse
import json
import logging
import shutil
import subprocess
from datetime import datetime, timezone
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread

from captura import PUERTOS_SERVICIOS, SERVICIOS


TIEMPO_LIMITE = 2
UNIDADES = {"ssh": "ssh.service", "apache": "apache2.service"}


@lru_cache(maxsize=32)
def registrar_error_estado(unidad, detalle):
    logging.warning("No se pudo consultar %s en systemd: %s", unidad, detalle)


def estado_unidad(servicio):
    unidad = UNIDADES[servicio]
    try:
        resultado = subprocess.run(
            [
                "/usr/bin/systemctl", "--system", "--no-pager", "show",
                "--property=LoadState", "--property=ActiveState", unidad,
            ],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=TIEMPO_LIMITE,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        registrar_error_estado(unidad, str(error))
        return "desconocido"
    if resultado.returncode:
        registrar_error_estado(unidad, resultado.stderr.strip() or f"código {resultado.returncode}")
        return "desconocido"
    propiedades = dict(linea.split("=", 1) for linea in resultado.stdout.splitlines() if "=" in linea)
    if propiedades.get("LoadState") == "not-found":
        return "no instalado"
    estado = propiedades.get("ActiveState")
    if not estado:
        registrar_error_estado(unidad, "systemctl no devolvió la propiedad ActiveState")
        return "desconocido"
    return estado


def generar_captura(puerto_ssh, puerto_apache):
    disco = shutil.disk_usage("/")
    return {
        "version": 2,
        "capturada_en": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "disco": {
            "total_bytes": disco.total,
            "disponible_bytes": disco.free,
            "ocupado_pct": round(disco.used * 100 / disco.total, 1),
        },
        "servicios": {
            "ssh": {
                "estado": estado_unidad("ssh"),
                "puerto": puerto_ssh,
            },
            "apache": {
                "estado": estado_unidad("apache"),
                "puerto": puerto_apache,
            },
        },
    }


class API(ThreadingHTTPServer):
    def __init__(self, direccion, puerto_ssh, puerto_apache, intervalo):
        super().__init__(direccion, Peticiones)
        self.captura = None
        self.detener = Event()
        self.colector = Thread(
            target=self.recolectar,
            args=(puerto_ssh, puerto_apache, intervalo),
            daemon=True,
        )

    def recolectar(self, puerto_ssh, puerto_apache, intervalo):
        while not self.detener.is_set():
            try:
                self.captura = generar_captura(puerto_ssh, puerto_apache)
            except OSError:
                self.captura = None
                logging.exception("No se pudo generar la captura")
            self.detener.wait(intervalo)


class Peticiones(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(5)
        super().setup()

    def do_GET(self):
        ruta = self.path.partition("?")[0]
        # El instalador original comprueba los estados en /api/v1/captura.
        if ruta.startswith("/api/v1/"):
            ruta = "/api/v2/" + ruta.removeprefix("/api/v1/")
        rutas = {"/api/v2/captura": None}
        rutas.update({f"/api/v2/servicios/{nombre}": nombre for nombre in SERVICIOS})
        if ruta not in rutas:
            self.enviar_json(404, {"error": "No existe el recurso solicitado."})
            return
        captura = self.server.captura
        if captura is None:
            self.enviar_json(503, {"error": "La captura aún no está disponible."})
            return
        nombre = rutas[ruta]
        if nombre is not None:
            captura = {**captura, "servicios": {nombre: captura["servicios"][nombre]}}
        self.enviar_json(200, captura)

    def enviar_json(self, codigo, datos):
        contenido = json.dumps(datos, ensure_ascii=False).encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(contenido)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(contenido)


def main():
    opciones = argparse.ArgumentParser(description=__doc__)
    opciones.add_argument("--host", required=True, help="Dirección de la VM donde escucha la API.")
    opciones.add_argument("--puerto", type=int, default=8765)
    opciones.add_argument("--puerto-ssh", type=int, default=PUERTOS_SERVICIOS["ssh"])
    opciones.add_argument("--puerto-apache", type=int, default=PUERTOS_SERVICIOS["apache"])
    opciones.add_argument("--intervalo", type=int, default=5)
    args = opciones.parse_args()
    if args.intervalo < 1:
        opciones.error("El intervalo mínimo es un segundo.")
    if any(not 1 <= puerto <= 65535 for puerto in (args.puerto, args.puerto_ssh, args.puerto_apache)):
        opciones.error("Los puertos deben estar entre 1 y 65535.")
    with API((args.host, args.puerto), args.puerto_ssh, args.puerto_apache, args.intervalo) as api:
        api.colector.start()
        try:
            api.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            api.detener.set()


if __name__ == "__main__":
    main()
