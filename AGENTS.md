# Migrador de Flujos — instrucciones para el agente

Fuente de verdad: `SPEC_V6.md`. Léelo completo, junto con `README.md`, antes de escribir código.

## Entorno (sin red en el sandbox: NO instales paquetes)
- Python: usa SIEMPRE `.venv/bin/python` (3.12, macOS). Instalado: todo `requirements.lock` + pywebview 6.2, pyinstaller, truststore, keyring.
- Frontend: `frontend/node_modules` ya instalado (vue, @lucide/vue, vite, @vitejs/plugin-vue, @playwright/test). Si necesitas vitest NO está: usa `node --test` como hoy.
- No hay Oracle, Tableau ni Microsoft Graph reales: todo lo que los toca debe poder simularse en tests.

## Comandos de verificación (deben pasar todos al terminar)
- `.venv/bin/python -m unittest discover -s tests`
- `cd frontend && npm run build && npm test`
- `.venv/bin/python -m migrador --smoke-test`  (lo creas tú, ver SPEC_V6 §5)

## Reglas
- **Nunca** leas, crees ni modifiques `.env` real, `data/` ni `logs/`. No existen en esta copia y así debe seguir. Usa `.env.example` y fixtures en tests.
- Nunca escribas PATs, contraseñas Oracle ni secretos en disco (salvo el almacén seguro del sistema vía keyring), logs, respuestas de la API ni mensajes de error. En tests usa un almacén de secretos en memoria: nunca toques el llavero real.
- Excepción autorizada el 30-11-2026 para el instalador especial del usuario. Puede incluir `credenciales-iniciales.env` en texto plano. En el primer arranque la app importa los secretos al almacén seguro y borra el archivo. Si el almacén falla, conserva el archivo y usa las claves pendientes solo en memoria. El archivo nunca va al repositorio ni a una Release.
- Código en inglés o español según el archivo existente (mantén el estilo del módulo); TODO texto visible al usuario en español.
- Debe funcionar en Windows 11 y macOS: `pathlib`/`os.path`, nada de rutas o comandos de un solo sistema fuera de los scripts de empaquetado.
- No abras ventanas reales de pywebview ni ejecutes PyInstaller: simula `webview` en tests.
- No cambies el comportamiento funcional de la migración (simulación obligatoria, respaldos antes de reemplazar, permisos, roles) salvo donde SPEC_V6 lo pide.
- La base del proyecto es el repositorio privado `EmmanuelValenzuelaG/Migrador_Flujos` (rama `main`). Nunca lo hagas público ni subas `.env`, `data/`, `logs/`, `dist/` ni credenciales. No uses `git push --force`.
- Para publicar un instalador usa `python3 scripts/build_windows_portable.py --publicar` (ver README, «Repositorio y versiones»); no crees Releases a mano.
- Trabajo en conjunto con Claude Code: roles, formato de encargo y de reporte en `docs/COLABORACION.md`. Codex implementa y verifica; Claude coordina, diagnostica el entorno real, revisa e integra (commit, push, Releases). Si te piden algo directamente y `git status` muestra cambios sin commitear, detente y avisa.
