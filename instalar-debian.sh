#!/usr/bin/env bash
set -euo pipefail

if [[ ${EUID} -ne 0 || $# -ne 1 ]]; then
    echo "Uso: sudo bash instalar-debian.sh IP_DE_LA_VM" >&2
    exit 1
fi

directorio="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ip_vm="$1"
direcciones="$(ip -4 -o addr show scope global | awk '{ split($4, ip, "/"); print ip[1] }')"
if [[ -z "$ip_vm" ]] || ! grep -Fxq -- "$ip_vm" <<< "$direcciones"; then
    echo "La dirección indicada debe estar asignada a esta VM." >&2
    exit 1
fi

apt-get update
apt-get install -y apache2 dbus python3
systemctl enable --now ssh apache2

install -d -m 0755 /opt/monitor-servicios
install -m 0644 "$directorio/servidor.py" "$directorio/captura.py" /opt/monitor-servicios/
install -m 0644 "$directorio/monitor-servicios.service" /etc/systemd/system/
printf 'MONITOR_HOST=%s\n' "$ip_vm" > /etc/default/monitor-servicios
systemctl daemon-reload
systemctl enable monitor-servicios
systemctl restart monitor-servicios

python3 - "$ip_vm" <<'PY'
import sys
from time import sleep
from urllib.error import URLError
from urllib.request import urlopen

url = f"http://{sys.argv[1]}:8765/api/v1/captura"
for _ in range(15):
    try:
        with urlopen(url, timeout=2) as respuesta:
            print(respuesta.read().decode("utf-8"))
        break
    except (URLError, TimeoutError):
        sleep(1)
else:
    raise SystemExit("La API no respondió. Revisa journalctl -u monitor-servicios -n 40.")
PY
