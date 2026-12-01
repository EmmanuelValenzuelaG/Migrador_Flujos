# Migrador de Flujos Tableau 6.1.5

Aplicación local para inspeccionar y migrar flujos de Tableau Prep, fuentes publicadas y libros entre Test/PreProd y Producción. Incluye administración de roles Oracle, copia de permisos Tableau y endpoints para Microsoft Graph y Scheduler. La interfaz Vue compilada se distribuye con la aplicación.

## Instalar y ejecutar

Usa Python 3.12 o posterior. Windows 11 usa Microsoft Edge WebView2 y macOS usa WebKit. Los comandos siguientes se ejecutan desde la raíz del proyecto.

**Windows 11, PowerShell**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m migrador
```

**macOS**

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m migrador
```

En una instalación nueva, crea la configuración a partir de `.env.example` en el directorio de usuario y completa Oracle para habilitar el primer ingreso. Los administradores pueden editar la configuración de los servicios en la aplicación. `SOURCE_*` corresponde a Test/PreProd y `DEST_*` a Producción. El sitio puede quedar vacío para el sitio predeterminado. Oracle admite Easy Connect o un alias TNS y las claves heredadas `ORACLE_USER`, `ORACLE_PASSWORD` y `ORACLE_DSN`.

Para configurar una instalación nueva sin depender de Oracle, ingresa con el usuario local `adm`: solo da acceso a la pantalla de Configuración. Después cierra sesión e ingresa con tu cuenta corporativa.

La aplicación escucha en `127.0.0.1`. En escritorio selecciona un puerto libre. `--port` y `FLOW_PORT` permiten especificarlo, con prioridad para `--port`. Si ese puerto está ocupado, prueba los 9 siguientes y luego uno libre del sistema, y lo anota en la bitácora. Un segundo arranque avisa que ya hay una instancia activa para el mismo directorio. La ventana de escritorio permite seleccionar la carpeta de TNS, guardar reportes y abrir respaldos locales.

## Datos, bitácora y credenciales

| Plataforma | Directorio de usuario | Almacén seguro |
| --- | --- | --- |
| Windows 11 | `%APPDATA%\Migrador de Flujos\` | Administrador de credenciales de Windows |
| macOS | `~/Library/Application Support/Migrador de Flujos/` | Llavero de macOS |

`FLOW_DATA_DIR` permite elegir otro directorio mediante una variable del entorno del proceso. Dentro se encuentran `.env`, `data/` con SQLite, la clave de firma local y los respaldos, y `logs/flow_app.log` con rotación. Cada simulación o publicación tiene un identificador de operación en la bitácora y en la cabecera `X-Operation-ID`.

Los valores de los PAT y la contraseña de conexión Oracle se trasladan al almacén seguro cuando está disponible. El editor muestra si cada credencial está configurada y permite reemplazarla. Si el almacén está inaccesible, al iniciar se registra un aviso y se leen las credenciales ya presentes en la configuración. Las sesiones de Graph se conservan en el almacén seguro o, si falta, durante la ejecución actual.

### Actualizar desde 5.1.1

1. Cierra 5.1.1 antes de iniciar 6.0.0. Conserva su configuración, datos y bitácoras junto al proyecto o al ejecutable anterior en la ubicación desde la que iniciarás la actualización.
2. Abre 6.0.0 con la cuenta del sistema que la usará. Copia una vez los archivos anteriores a su directorio de usuario y conserva los archivos que ya existan allí. Una vez guardadas las credenciales en el almacén seguro, vacía sus asignaciones en el archivo que importó.
3. Revisa la bitácora, inicia sesión y confirma los proyectos, preferencias y respaldos. Si usabas OneDrive, vuelve a autorizar la cuenta para que los tokens queden en el almacén seguro.

### TLS corporativo

Tableau y Microsoft Graph validan HTTPS con `truststore` y los certificados del sistema. Si falla la validación, pide al equipo de TI instalar la CA corporativa en el almacén de confianza de Windows o macOS y reinicia. Para Tableau también puedes indicar un PEM con `TABLEAU_CA_BUNDLE`.

### Roles y sesión

Los roles Oracle predeterminados son **224** para administración, **225** para flujos, **226** para fuentes y **227** para libros. `ORACLE_ADMIN_ROLE_IDS` agrega roles administrativos. Los cambios de rol se guardan en una transacción Oracle. La sesión local usa una cookie HttpOnly y SameSite Strict, con vigencia de hasta ocho horas y consulta periódica de roles.

## Migrar contenido

1. Selecciona el contenido y la carpeta destino. Espera el resultado de inspección y revisa conexiones, dependencias y permisos.
2. Para libros, migra primero las fuentes faltantes y selecciona sus equivalentes en Producción. Resuelve de forma explícita las coincidencias ambiguas.
3. Simula con los parámetros que publicarás. La simulación descarga y transforma el paquete, comprueba proyectos y revisa el contenido previo. La autorización de publicación dura diez minutos y se consume una vez.
4. Confirma la publicación. Si ya existe contenido en el mismo proyecto, la aplicación respalda el paquete y la descripción, los permisos explícitos y el SHA-256 en `data/backups/`. Si falla el respaldo, se interrumpe la publicación.

Los permisos existentes se restauran después de reemplazar el contenido. Los usuarios seleccionados reciben accesos directos adicionales. Para Excel y OneDrive, un campo de ruta vacío conserva la conexión existente. Las credenciales OAuth se aprovisionan en Tableau por separado.

Si aparece una advertencia tras publicar, revisa el resultado y el contenido en Tableau. Una desconexión durante una escritura puede dejar un resultado incierto. Comprueba el servidor antes de volver a simular y publicar. Los respaldos locales requieren una política de retención y espacio suficiente.

## Modo navegador y verificación

```sh
python -m migrador --browser --port 55480
python -m unittest discover -s tests
python -m migrador --smoke-test
```

El modo navegador abre la interfaz local. Usa `FLOW_OPEN_BROWSER=0` para acceder manualmente a la URL. El smoke test recorre ingreso, inventario, inspección y simulaciones de los tres tipos de contenido con Oracle y Tableau ficticios.

Para reconstruir la interfaz o preparar un paquete, instala Node.js con npm en el equipo de desarrollo:

```sh
cd frontend
npm ci
npm run build
npm test
```

## Empaquetar

Instala `requirements-dev.txt` en el entorno virtual y prepara las dependencias del frontend. Compila en la plataforma y arquitectura de destino.

- En Windows, ejecuta `powershell -File scripts/build_windows.ps1`. El resultado es `dist/Migrador de Flujos.exe`. ImageMagick permite generar el icono a partir del SVG.
- En macOS, ejecuta `bash scripts/build_mac.sh`. El resultado es `dist/Migrador de Flujos.app`. Con `rsvg-convert` e `iconutil` se genera el icono de la app.

El [registro de revisión](REVIEW.md) detalla las correcciones, la cobertura y las validaciones pendientes en equipos de destino.

## Instalador de Windows sin administrador (armado desde macOS)

```sh
python3 scripts/build_windows_portable.py
```

Genera `dist/MigradorDeFlujos-Setup-<versión>.exe` (~15 MB, instalador recomendado) y `dist/MigradorDeFlujos-<versión>-Windows.zip` (~20 MB, alternativa con `Instalar.cmd`) con Python 3.12 embebido para Windows x64 y todas las dependencias ya instaladas: no requiere internet ni permisos de administrador en el equipo destino. En Windows: descomprimir y ejecutar `Instalar.cmd`. Instala en `%LOCALAPPDATA%\Programs\Migrador de Flujos`, crea accesos directos en Inicio y escritorio y lo registra en *Aplicaciones instaladas* del usuario (HKCU). Ver `packaging/windows/LEEME.txt`. Ambos se ejecutan como el usuario (`asInvoker`) y nunca piden administrador. El Setup permite importar la configuración 5.1.1 durante la instalación. Requiere `uv`, `npm` y `makensis` (`brew install makensis`) en el equipo que arma el paquete.

## Repositorio y versiones

El código base vive en el repositorio **privado** [EmmanuelValenzuelaG/Migrador_Flujos](https://github.com/EmmanuelValenzuelaG/Migrador_Flujos), rama `main`. Debe seguir siendo privado: contiene nombres de servidores internos. Ninguna credencial va al repositorio (`.env`, `data/`, `logs/` y `dist/` están en `.gitignore`).

Flujo para cada versión:

1. Trabaja sobre `main` actualizado (`git pull`) y haz commit de los cambios.
2. Sube la versión en `migrador/core.py`, `frontend/package.json` y `docs/CAMBIOS.md` cuando corresponda.
3. Verifica: pruebas de Python, `npm run build && npm test` en `frontend` y `python -m migrador --smoke-test`.
4. `git push`.
5. Publica el instalador en la Release `v<versión>`:

```sh
python3 scripts/build_windows_portable.py --publicar
```

`--publicar` se niega a publicar si hay cambios sin commitear, si `main` local no coincide con GitHub o si el repositorio no es privado. Crea la Release si no existe o reemplaza sus archivos si ya existe. Requiere `gh` con sesión iniciada (`gh auth login`). La descarga para Windows queda en la página de Releases del repositorio.
