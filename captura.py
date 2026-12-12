"""Formato JSON compartido por el servidor y el cliente."""

import json
import math
from datetime import datetime


SERVICIOS = ("ssh", "apache")
MAX_BYTES = 64 * 1024


def _entero(valor, minimo=0, maximo=None):
    return type(valor) is int and valor >= minimo and (maximo is None or valor <= maximo)


def _numero(valor, maximo=86400000):
    return (
        type(valor) in (float, int)
        and 0 <= valor <= maximo
        and math.isfinite(valor)
    )


def leer_captura(origen, servicios=SERVICIOS):
    """Lee una captura UTF-8 y comprueba los campos requeridos."""
    contenido = origen.read(MAX_BYTES + 1)
    if len(contenido) > MAX_BYTES:
        raise ValueError("El archivo o la respuesta supera los 64 KiB.")
    try:
        datos = json.loads(contenido.decode("utf-8"))
        if type(datos["version"]) is not int or datos["version"] != 1:
            raise ValueError("Versión de captura incompatible.")
        fecha = datetime.fromisoformat(datos["capturada_en"])
        if fecha.utcoffset() is None:
            raise ValueError("La fecha debe incluir la zona horaria.")
        disco = datos["disco"]
        if (
            not all(_entero(disco[campo]) for campo in ("total_bytes", "disponible_bytes"))
            or disco["disponible_bytes"] > disco["total_bytes"]
            or not _numero(disco["ocupado_pct"], 100)
        ):
            raise ValueError("Las métricas de disco son inválidas.")
        for nombre in servicios:
            servicio = datos["servicios"][nombre]
            if (
                not isinstance(servicio["estado"], str)
                or not 1 <= len(servicio["estado"]) <= 32
                or type(servicio["responde"]) is not bool
            ):
                raise ValueError("El estado de un servicio es inválido.")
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
