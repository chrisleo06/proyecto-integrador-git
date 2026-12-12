# Monitor de SSH y Apache

El servidor Debian 13 observa OpenSSH, Apache y el espacio del disco raíz. Publica cada lectura en JSON por HTTP. La aplicación de escritorio consulta las métricas, avisa cuando el disco llega al 85 % y puede guardar o importar una captura completa.

Proyecto integrador de Programación en Red de la Facultad de Estadística e Informática de la Universidad Veracruzana. El código inicial se preparó con asistencia de Codex.

## Instalar en la VM

En Debian 13, habilita el servidor SSH y usa una cuenta con acceso a `sudo`. En PowerShell, abre la carpeta del repositorio y sustituye `usuario@IP_DE_LA_VM` por los datos de tu servidor.

En la primera conexión, compara la huella Ed25519 que muestra SSH con la que obtuviste en la consola de Debian mediante `sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub -E sha256`.

```powershell
$vm = 'usuario@IP_DE_LA_VM'
ssh -o HostKeyAlgorithms=ssh-ed25519 $vm 'mkdir -p ~/proyecto-integrador'
scp -o HostKeyAlgorithms=ssh-ed25519 .\instalar-debian.sh .\monitor-servicios.service .\servidor.py .\captura.py "${vm}:~/proyecto-integrador/"
ssh -o HostKeyAlgorithms=ssh-ed25519 $vm
```

En Debian, sustituye `IP_DE_LA_VM` por la dirección IPv4 asignada a la interfaz privada.

```bash
cd ~/proyecto-integrador
sudo bash instalar-debian.sh IP_DE_LA_VM
systemctl is-active ssh apache2 monitor-servicios
```

La instalación usa la IP explícita de la interfaz privada para el puerto 8765. Si la IP de la VM cambia, vuelve a ejecutar el instalador con la nueva dirección. Los compañeros necesitan una ruta a esa interfaz para las pruebas en vivo. VMware VMnet8 solo garantiza acceso desde el anfitrión, mientras que las capturas JSON se pueden abrir desde cualquier equipo que tenga el cliente.

Para actualizar una VM donde Apache y SSH ya están activos, copia los archivos nuevos y ejecuta `sudo bash instalar-debian.sh IP_DE_LA_VM --solo-monitor` desde la carpeta actualizada en Debian. El instalador verifica que la cuenta de sistema del monitor pueda consultar ambos servicios y reinicia la API. Si el estado de una unidad sigue apareciendo como `desconocido`, revisa `sudo journalctl -u monitor-servicios -n 40 --no-pager`.

## Ejecutar la aplicación

Desde la carpeta del proyecto en Windows:

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe cliente.py
```

En Debian:

```bash
sudo apt install python3-venv python3-tk
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python cliente.py
```

Escribe la IP de Debian seguida de `:8765`. Usa **Consultar en vivo** y elige **SSH** o **Apache**. La aplicación consulta cada diez segundos. **Guardar JSON** conserva la lectura mostrada. **Importar JSON** la abre en modo de archivo y muestra la fecha original. **Consultar en vivo** vuelve a activar las consultas.

## Recursos HTTP

| Método | Ruta | Respuesta |
| --- | --- | --- |
| GET | `/api/v1/captura` | Disco, SSH, Apache y fecha de la lectura |
| GET | `/api/v1/servicios/ssh` | Disco, SSH y fecha de la lectura |
| GET | `/api/v1/servicios/apache` | Disco, Apache y fecha de la lectura |

Todos los clientes reciben la misma lectura más reciente. El servidor toma una lectura aproximadamente cada cinco segundos. Si todavía no se ha generado una captura, responde con HTTP 503. Las mediciones de latencia corresponden a sondas desde la misma VM hacia SSH y Apache.

## Comprobación para la entrega

1. Abre tres clientes y consulta la API en paralelo. Verifica que cada cliente pueda seleccionar ambos servicios.
2. Guarda una captura desde un cliente e impórtala en otro. Comprueba que las métricas y la fecha coinciden. Para probar el aviso, usa una copia de la captura y establece `disco.ocupado_pct` en 90.
3. Desde la consola de la VM, detén Apache con `sudo systemctl stop apache2`. Al actualizarse la lectura, el cliente avisará de la caída y seguirá mostrando las métricas de SSH. Restaura Apache con `sudo systemctl start apache2`.
4. Interrumpe el acceso a la API para comprobar que el cliente informa del error y mantiene visible la fecha de la última lectura disponible.
