#"""Formato JSON compartido por el servidor y el cliente."""

import json
import math
from datetime import datetime


PUERTOS_SERVICIOS = {"ssh": 22, "apache": 80}
SERVICIOS = tuple(PUERTOS_SERVICIOS)
MAX_BYTES = 64 * 1024


def _entero(valor, minimo=0, maximo=None):
    return type(valor) is int and valor >= minimo and (maximo is None or valor <= maximo)


def _numero(valor, maximo=86400000):
    return (
        type(valor) in (float, int)
        and 0 <= valor <= maximo
        and math.isfinite(valor)
    )


def _validar_fecha(valor):
    if datetime.fromisoformat(valor).utcoffset() is None:
        raise ValueError("La fecha debe incluir la zona horaria.")


def leer_captura(origen, servicios=SERVICIOS, *, solo_estado=False):
    """Valida una captura completa o solo los datos suministrados por Debian."""
    contenido = origen.read(MAX_BYTES + 1)
    if len(contenido) > MAX_BYTES:
        raise ValueError("El archivo o la respuesta supera los 64 KiB.")
    try:
        datos = json.loads(contenido.decode("utf-8"))
        version = datos["version"]
        if type(version) is not int or version not in (1, 2):
            raise ValueError("Versión de captura incompatible.")
        _validar_fecha(datos["capturada_en"])
        disco = datos["disco"]
        if (
            not all(_entero(disco[campo]) for campo in ("total_bytes", "disponible_bytes"))
            or disco["disponible_bytes"] > disco["total_bytes"]
            or not _numero(disco["ocupado_pct"], 100)
        ):
            raise ValueError("Las métricas de disco son inválidas.")
        if version == 2 and not solo_estado:
            medicion = datos.get("medicion_red")
            if not isinstance(medicion, dict):
                raise ValueError("Guarda el JSON desde el cliente para incluir las mediciones de red.")
            destino = medicion["destino"]
            if (
                medicion["origen"] != "cliente"
                or not isinstance(destino, str)
                or not 1 <= len(destino) <= 255
                or not destino.isprintable()
                or not _numero(medicion["latencia_api_ms"])
            ):
                raise ValueError("El origen o la latencia de la medición de red son inválidos.")
            _validar_fecha(medicion["medida_en"])
        for nombre in servicios:
            servicio = datos["servicios"][nombre]
            if (
                not isinstance(servicio["estado"], str)
                or not 1 <= len(servicio["estado"]) <= 32
            ):
                raise ValueError("El estado de un servicio es inválido.")
            if version == 2 and not _entero(servicio["puerto"], 1, 65535):
                raise ValueError("El puerto del servicio es inválido.")
            if solo_estado:
                continue
            if type(servicio["responde"]) is not bool:
                raise ValueError("La respuesta del servicio debe ser verdadera o falsa.")
            latencia = servicio["latencia_ms"]
            if servicio["responde"] and not _numero(latencia):
                raise ValueError("La latencia de un servicio es inválida.")
            if not servicio["responde"] and latencia is not None:
                raise ValueError("Un servicio sin respuesta tiene latencia registrada.")
            if nombre == "apache":
                codigo = servicio["codigo_http"]
                if servicio["responde"] and not _entero(codigo, 100, 599):
                    raise ValueError("El código de Apache es inválido.")
                if not servicio["responde"] and codigo is not None:
                    raise ValueError("Apache tiene un código HTTP sin respuesta.")
    except json.JSONDecodeError as error:
        raise ValueError("El contenido no es un archivo JSON válido.") from error
    except (KeyError, TypeError, UnicodeError, RecursionError) as error:
        raise ValueError("La captura no tiene el formato esperado.") from error
    return datos
