# Corrección de certificado de Tableau — parche para 5.1.1

El preflight ya pasa. El error recibido es `CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate` al conectar a Tableau. El registro muestra Waitress iniciado y un pool Oracle creado; no indica que se haya cerrado el servidor de la aplicación.

## Aplicar sobre la instalación actual

1. Cierra la ventana de la aplicación/Waitress.
2. Extrae este parche y copia la carpeta `migrador` y el archivo `iniciar_sin_validar_certificado.bat` junto a `flow_app.py`, reemplazando los archivos del backend.
3. Conserva tu `.env`, `data`, `.venv`, `frontend`, `static` y los archivos de arranque actuales. El parche no contiene ni sustituye credenciales. No necesitas reinstalar dependencias.
4. Ejecuta primero `iniciar.bat` normalmente. El parche incorpora a la confianza de Python los certificados de servidor instalados en los almacenes ROOT/CA de Windows. No instala certificados ni cambia el almacén del equipo. Si la CA corporativa ya está instalada allí, esto puede resolver el fallo manteniendo la validación.
5. Si todavía aparece el error y necesitas la omisión temporal solicitada, cierra la aplicación y ejecuta `iniciar_sin_validar_certificado.bat`. Este arranque omite la validación **solo para las conexiones Tableau de ese proceso**. No cambia `.env`, Oracle, Graph ni la configuración de Windows. La omisión deja de aplicarse al cerrar y volver a iniciar normalmente.

## Corrección permanente mediante CA corporativa

Solicitar a TI el archivo PEM de la cadena de autoridades que firma los certificados de ambos Tableau. No se necesita ninguna clave privada. Guardarlo en el equipo corporativo y configurar, por ejemplo:

```env
TABLEAU_CA_BUNDLE=C:/Certificados/CA-Tableau-corporativa.pem
```

Iniciar después con `iniciar.bat`. La ruta es un ejemplo: debe existir en ese equipo. No se obtuvo ni se confió automáticamente en el certificado que entregaba un servidor no verificado.

Si usas la omisión, HTTPS continúa cifrando el transporte, pero no se comprueba la identidad del servidor y existe riesgo de interceptación de las credenciales Tableau. Es una excepción temporal, no una configuración recomendada para producción.

## Validación del parche

Probado localmente con pruebas de regresión y con un servidor HTTPS local: rechazo de un certificado no confiable, conexión validada con CA explícita y conexión por omisión explícita. El almacén Windows se prueba con dobles en macOS; no se pudo comprobar la CA real de la empresa ni la conexión interna.

El error TLS se presenta como TLS_ERROR con una indicación útil. Los errores TLS no se reintentan automáticamente. El número `/api/2.4/auth/signin` del mensaje corresponde a la solicitud inicial de TSC; no es la causa del fallo de certificado.

Fuentes: [Python 3.12, ssl y almacenes Windows](https://docs.python.org/3.12/library/ssl.html), [Tableau Server Client](https://tableau.github.io/server-client-python/docs/sign-in-out).
