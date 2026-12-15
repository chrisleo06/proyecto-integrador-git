#"""Cliente de escritorio para Windows y Debian."""

import json
import socket
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter
from tkinter import filedialog, messagebox
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import urlopen

import ttkbootstrap as ttk

from captura import PUERTOS_SERVICIOS, SERVICIOS, leer_captura


TIEMPO_LIMITE_SONDA = 2


def medir_ssh(host, puerto):
    inicio = perf_counter()
    try:
        with socket.create_connection((host, puerto), timeout=TIEMPO_LIMITE_SONDA) as conexion:
            latencia_tcp = round((perf_counter() - inicio) * 1000, 1)
            with conexion.makefile("rb") as lector:
                if lector.readline(256).startswith(b"SSH-"):
                    return latencia_tcp
    except OSError:
        pass
    return None


def medir_apache(host, puerto):
    conexion = HTTPConnection(host, puerto, timeout=TIEMPO_LIMITE_SONDA)
    try:
        inicio = perf_counter()
        conexion.connect()
        latencia_tcp = round((perf_counter() - inicio) * 1000, 1)
        conexion.request("HEAD", "/")
        with conexion.getresponse() as respuesta:
            return respuesta.status, latencia_tcp
    except (HTTPException, OSError):
        return None, None
    finally:
        conexion.close()


def completar_captura(captura, host, latencia_api):
    ssh = captura["servicios"]["ssh"]
    apache = captura["servicios"]["apache"]
    puertos = PUERTOS_SERVICIOS if captura["version"] == 1 else {
        nombre: captura["servicios"][nombre]["puerto"] for nombre in SERVICIOS
    }
    puerto_ssh, puerto_apache = puertos["ssh"], puertos["apache"]
    latencia_ssh = medir_ssh(host, puerto_ssh)
    codigo_apache, latencia_apache = medir_apache(host, puerto_apache)
    return {
        "version": 2,
        "capturada_en": captura["capturada_en"],
        "disco": captura["disco"],
        "medicion_red": {
            "origen": "cliente",
            "destino": host,
            "medida_en": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "latencia_api_ms": latencia_api,
        },
        "servicios": {
            "ssh": {
                "estado": ssh["estado"],
                "puerto": puerto_ssh,
                "responde": latencia_ssh is not None,
                "latencia_ms": latencia_ssh,
            },
            "apache": {
                "estado": apache["estado"],
                "puerto": puerto_apache,
                "responde": latencia_apache is not None,
                "latencia_ms": latencia_apache,
                "codigo_http": codigo_apache,
            },
        },
    }


def consultar_captura(direccion):
    direccion = direccion.strip()
    if "://" not in direccion:
        direccion = "http://" + direccion
    url = urlsplit(direccion)
    if (
        url.scheme not in ("http", "https")
        or not url.hostname
        or url.username is not None
        or url.path not in ("", "/")
        or url.query
        or url.fragment
    ):
        raise ValueError("Escribe el nombre o la IP del servidor y, si aplica, su puerto.")
    destino = f"{url.scheme}://{url.netloc}"
    if url.port is None:
        destino += ":8765"
    inicio = perf_counter()
    try:
        # Esta ruta se conserva en la API corregida y en la versión ya instalada.
        with urlopen(f"{destino}/api/v1/captura", timeout=4) as respuesta:
            captura = leer_captura(respuesta, solo_estado=True)
    except HTTPError as error:
        error.close()
        raise ValueError(f"El servidor respondió con HTTP {error.code}.") from error
    latencia_api = round((perf_counter() - inicio) * 1000, 1)
    return completar_captura(captura, url.hostname, latencia_api)


def evaluar_avisos(captura, nombre):
    avisos = []
    servicio = captura["servicios"][nombre]
    ocupado = captura["disco"]["ocupado_pct"]
    if ocupado >= 85:
        avisos.append(f"Cuidado, espacio llegando al límite ({ocupado:g} % ocupado).")
    if servicio["estado"] not in ("active", "reloading"):
        avisos.append(f"Estado de {nombre.upper()} en Debian ({servicio['estado']}).")
    if not servicio["responde"]:
        avisos.append(f"{nombre.upper()} no respondió durante esta medición.")
    elif nombre == "apache" and servicio["codigo_http"] >= 400:
        avisos.append(f"Apache respondió con HTTP {servicio['codigo_http']}.")
    return avisos


class Cliente:
    def __init__(self, ventana):
        self.ventana = ventana
        ventana.title("Monitor de servicios")
        ventana.geometry("680x480")
        ventana.minsize(610, 440)

        self.ejecutor = ThreadPoolExecutor(max_workers=1)
        self.pendiente = None
        self.captura = None
        self.en_vivo = False
        self.destino = ""
        self.servicio = ttk.StringVar(value="ssh")
        self.direccion = ttk.StringVar(value="192.168.31.150:8765")
        self.estado = ttk.StringVar(value="Consulta un servidor o abre una captura JSON.")

        panel = ttk.Frame(ventana, padding=20)
        panel.pack(fill="both", expand=True)
        ttk.Label(panel, text="Monitor de servicios", font=("TkDefaultFont", 18, "bold")).pack(anchor="w")
        ttk.Label(panel, text="Servidor (IP o nombre y puerto)").pack(anchor="w", pady=(14, 4))
        conexion = ttk.Frame(panel)
        conexion.pack(fill="x")
        ttk.Entry(conexion, textvariable=self.direccion).pack(side="left", fill="x", expand=True)
        self.boton_consultar = ttk.Button(conexion, text="Consultar en vivo", command=self.consultar)
        self.boton_consultar.pack(side="left", padx=(8, 0))

        acciones = ttk.Frame(panel)
        acciones.pack(fill="x", pady=12)
        for nombre in SERVICIOS:
            ttk.Radiobutton(
                acciones, text="SSH" if nombre == "ssh" else "Apache",
                value=nombre, variable=self.servicio, command=self.mostrar,
            ).pack(side="left", padx=(0, 12))
        self.boton_guardar = ttk.Button(acciones, text="Guardar JSON", command=self.guardar, state="disabled")
        self.boton_guardar.pack(side="right")
        self.boton_importar = ttk.Button(acciones, text="Importar JSON", command=self.importar)
        self.boton_importar.pack(side="right", padx=8)

        self.metricas = ttk.Label(panel, justify="left", anchor="nw")
        self.metricas.pack(fill="x")
        self.avisos = ttk.Label(panel, bootstyle="warning", justify="left", wraplength=555)
        self.avisos.pack(fill="x", pady=8)
        ttk.Label(panel, textvariable=self.estado, wraplength=555).pack(side="bottom", anchor="w")
        ventana.after(10000, self.actualizar)
        ventana.protocol("WM_DELETE_WINDOW", self.cerrar)

    def consultar(self):
        if self.pendiente is not None:
            return
        self.en_vivo = True
        self.destino = self.direccion.get().strip()
        self.captura = None
        self.mostrar()
        self.pedir_captura()

    def pedir_captura(self):
        self.estado.set(f"Consultando {self.destino}…")
        self.boton_importar.configure(state="disabled")
        self.boton_consultar.configure(state="disabled")
        self.pendiente = self.ejecutor.submit(consultar_captura, self.destino)
        self.ventana.after(75, self.recibir)

    def recibir(self):
        if not self.pendiente.done():
            self.ventana.after(75, self.recibir)
            return
        try:
            self.captura = self.pendiente.result()
        except (HTTPException, OSError, ValueError) as error:
            self.estado.set(f"Error al consultar {self.destino}. {error}")
        else:
            self.estado.set(f"En vivo desde {self.destino}")
        finally:
            self.pendiente = None
            self.boton_importar.configure(state="normal")
            self.boton_consultar.configure(state="normal")
            self.mostrar()

    def actualizar(self):
        if self.en_vivo and self.pendiente is None:
            self.pedir_captura()
        self.ventana.after(10000, self.actualizar)

    def mostrar(self):
        if self.captura is None:
            self.metricas.configure(text="")
            self.avisos.configure(text="")
            self.boton_guardar.configure(state="disabled")
            return
        nombre = self.servicio.get()
        valores = self.captura["servicios"][nombre]
        disco = self.captura["disco"]
        latencia = valores["latencia_ms"]
        libre = disco["disponible_bytes"] / (1024 ** 3)
        medicion = self.captura.get("medicion_red")
        lineas = [
            f"Lectura de Debian — {self.captura['capturada_en']}",
            f"Estado en Debian — {valores['estado']}",
        ]
        if medicion:
            host = medicion["destino"]
            direccion = f"[{host}]" if ":" in host else host
            lineas.append(f"Sonda desde el cliente → {direccion}:{valores['puerto']}")
            etiqueta_latencia = "Latencia de conexión TCP"
        else:
            lineas.append("Sonda local en Debian (captura anterior)")
            etiqueta_latencia = "Latencia de la sonda local"
        lineas.append(f"Respuesta del servicio — {'Sí' if valores['responde'] else 'No'}")
        lineas.append(f"{etiqueta_latencia} — {f'{latencia:g} ms' if latencia is not None else 'Sin medición'}")
        if medicion:
            lineas.append(f"Consulta a la API desde el cliente — {medicion['latencia_api_ms']:g} ms")
        if nombre == "apache":
            lineas.append(f"Código HTTP — {valores['codigo_http'] or 'Sin respuesta'}")
        lineas.append(f"Disco del servidor — {disco['ocupado_pct']:g} % ocupado · {libre:.1f} GiB disponibles")
        self.metricas.configure(text="\n".join(lineas))
        self.avisos.configure(text="\n".join(evaluar_avisos(self.captura, nombre)))
        self.boton_guardar.configure(state="normal")

    def importar(self):
        estaba_en_vivo = self.en_vivo
        self.en_vivo = False
        ruta = filedialog.askopenfilename(filetypes=[("Captura JSON", "*.json")])
        if not ruta:
            self.en_vivo = estaba_en_vivo
            return
        try:
            with Path(ruta).open("rb") as archivo:
                captura = leer_captura(archivo)
        except (OSError, ValueError) as error:
            self.en_vivo = estaba_en_vivo
            messagebox.showerror("Error al importar", str(error), parent=self.ventana)
            return
        self.captura = captura
        self.estado.set(f"Archivo importado · {Path(ruta).name}")
        self.mostrar()

    def guardar(self):
        captura = self.captura
        ruta = filedialog.asksaveasfilename(defaultextension=".json", filetypes=[("Captura JSON", "*.json")])
        if not ruta:
            return
        temporal = None
        try:
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=Path(ruta).parent, delete=False,
            ) as archivo:
                temporal = Path(archivo.name)
                json.dump(captura, archivo, ensure_ascii=False, indent=2, allow_nan=False)
            temporal.replace(ruta)
        except (OSError, ValueError) as error:
            messagebox.showerror("Error al guardar", str(error), parent=self.ventana)
        finally:
            if temporal is not None:
                temporal.unlink(missing_ok=True)

    def cerrar(self):
        self.ejecutor.shutdown(wait=False, cancel_futures=True)
        self.ventana.destroy()


if __name__ == "__main__":
    ventana = ttk.Window(themename="flatly")
    Cliente(ventana)
    ventana.mainloop()
