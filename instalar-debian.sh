#!/usr/bin/env bash
set -euo pipefail

if [[ ${EUID} -ne 0 || $# -lt 1 || $# -gt 2 || ( $# -eq 2 && ${2:-} != --solo-monitor ) ]]; then
    echo "Uso: sudo bash instalar-debian.sh IP_DE_LA_VM [--solo-monitor]" >&2
    exit 1
fi

directorio="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ip_vm="$1"
direcciones="$(ip -4 -o addr show scope global | awk '{ split($4, ip, "/"); print ip[1] }')"
if [[ -z "$ip_vm" ]] || ! grep -Fxq -- "$ip_vm" <<< "$direcciones"; then
    echo "La dirección indicada debe estar asignada a esta VM." >&2
    exit 1
fi

if [[ ${2:-} != --solo-monitor ]]; then
    apt-get update
    apt-get install -y apache2 dbus python3
    systemctl enable --now ssh apache2
fi

usuario_monitor=prograred-monitor
if ! getent -s files passwd "$usuario_monitor" >/dev/null; then
    useradd --system --user-group --no-create-home --home-dir /nonexistent \
        --shell /usr/sbin/nologin "$usuario_monitor"
fi

if ! runuser -u "$usuario_monitor" -- /usr/bin/systemctl --system --no-pager show \
    --property=LoadState --property=ActiveState ssh.service apache2.service; then
    echo "La cuenta del monitor no pudo consultar systemd. Revisa el error anterior." >&2
    exit 1
fi

install -d -m 0755 /opt/monitor-servicios
install -m 0644 "$directorio/servidor.py" "$directorio/captura.py" /opt/monitor-servicios/
install -m 0644 "$directorio/monitor-servicios.service" /etc/systemd/system/
printf 'MONITOR_HOST=%s\n' "$ip_vm" > /etc/default/monitor-servicios
systemctl daemon-reload
systemctl enable monitor-servicios
systemctl restart monitor-servicios

python3 - "$ip_vm" <<'PY'
import json
import sys
from time import sleep
from urllib.error import URLError
from urllib.request import urlopen

url = f"http://{sys.argv[1]}:8765/api/v1/captura"
captura = None
for _ in range(15):
    try:
        with urlopen(url, timeout=2) as respuesta:
            captura = json.load(respuesta)
    except (URLError, TimeoutError):
        sleep(1)
        continue
    pendientes = [
        nombre for nombre, servicio in captura["servicios"].items()
        if servicio["estado"] == "desconocido"
    ]
    if not pendientes:
        print(json.dumps(captura, ensure_ascii=False, indent=2))
        break
    sleep(1)
else:
    if captura is None:
        raise SystemExit("La API no respondió. Revisa journalctl -u monitor-servicios -n 40.")
    print(json.dumps(captura, ensure_ascii=False, indent=2))
    raise SystemExit(
        "systemd no informó el estado de " + ", ".join(pendientes)
        + ". Revisa 'sudo journalctl -u monitor-servicios -n 40 --no-pager'."
    )
PY
