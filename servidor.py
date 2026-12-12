"""API de solo lectura para monitorear OpenSSH y Apache en Debian."""

import argparse
import http.client
import json
import logging
import shutil
import socket
import subprocess
from datetime import datetime, timezone
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread
from time import perf_counter

from captura import SERVICIOS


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


def medir_ssh(puerto):
    inicio = perf_counter()
    try:
        with socket.create_connection(("127.0.0.1", puerto), timeout=TIEMPO_LIMITE) as conexion:
            with conexion.makefile("rb") as lector:
                saludo = lector.readline(256)
        if saludo.startswith(b"SSH-"):
            return round((perf_counter() - inicio) * 1000, 1)
    except OSError:
        pass
    return None


def medir_apache(puerto):
    inicio = perf_counter()
    conexion = http.client.HTTPConnection("127.0.0.1", puerto, timeout=TIEMPO_LIMITE)
    try:
        conexion.request("HEAD", "/")
        with conexion.getresponse() as respuesta:
            return respuesta.status, round((perf_counter() - inicio) * 1000, 1)
    except (http.client.HTTPException, OSError):
        return None, None
    finally:
        conexion.close()


def generar_captura(puerto_ssh, puerto_apache):
    disco = shutil.disk_usage("/")
    latencia_ssh = medir_ssh(puerto_ssh)
    codigo_apache, latencia_apache = medir_apache(puerto_apache)
    return {
        "version": 1,
        "capturada_en": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "disco": {
            "total_bytes": disco.total,
            "disponible_bytes": disco.free,
            "ocupado_pct": round(disco.used * 100 / disco.total, 1),
        },
        "servicios": {
            "ssh": {
                "estado": estado_unidad("ssh"),
                "responde": latencia_ssh is not None,
                "latencia_ms": latencia_ssh,
            },
            "apache": {
                "estado": estado_unidad("apache"),
                "responde": latencia_apache is not None,
                "latencia_ms": latencia_apache,
                "codigo_http": codigo_apache,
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
        rutas = {"/api/v1/captura": None}
        rutas.update({f"/api/v1/servicios/{nombre}": nombre for nombre in SERVICIOS})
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
    opciones.add_argument("--host", default="127.0.0.1")
    opciones.add_argument("--puerto", type=int, default=8765)
    opciones.add_argument("--puerto-ssh", type=int, default=22)
    opciones.add_argument("--puerto-apache", type=int, default=80)
    opciones.add_argument("--intervalo", type=int, default=5)
    args = opciones.parse_args()
    if args.intervalo < 1:
        opciones.error("El intervalo mínimo es un segundo.")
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
