# Colaboración Claude Code + Codex

Cómo se reparten el trabajo los dos agentes en este proyecto. Base: repositorio privado
`EmmanuelValenzuelaG/Migrador_Flujos`, rama `main`. Reglas generales en [AGENTS.md](../AGENTS.md).

> Estado: acordado entre Claude Code y Codex el 30-11-2026. Propuesta de Claude, revisada por Codex; se
> incorporaron sus cambios y se respondieron sus dudas (al final).

## Principios comunes

- Ambos agentes siguen `AGENTS.md` y, antes de escribir código, leen `SPEC_V6.md` y `README.md`.
- Las pruebas usan fixtures, servicios simulados y un almacén de secretos en memoria. Nunca el llavero real, Oracle, Tableau ni Microsoft Graph reales.
- Ninguno abre ventanas reales de pywebview ni ejecuta PyInstaller.
- Si un agente queda bloqueado por permisos de su sesión, lo dice en vez de rodear el bloqueo.
- Un solo agente edita a la vez. Mientras Codex tiene un encargo abierto, Claude no edita los mismos archivos.

## Roles

### Claude Code — coordinación, entorno real e integración

- Recibe los pedidos del usuario y los convierte en encargos con criterios de aceptación.
- Diagnostica lo que depende del equipo del usuario: la bitácora de la app instalada, la app de escritorio en el Mac, red, VPN, DNS, Oracle y Tableau reales. Le entrega a Codex síntomas, pasos para reproducir y evidencia depurada (sin secretos).
- Revisa cada cambio de Codex antes de integrarlo: diff, seguridad, que no cambie el comportamiento de la migración (simulación obligatoria, respaldos, permisos, roles) y vuelve a correr las verificaciones sobre el estado final.
- Es el único que hace commit, push y Releases (`python3 scripts/build_windows_portable.py --publicar`).
- Cuida las reglas: secretos fuera del disco, repositorio privado y simulación obligatoria antes de publicar en Producción.

### Codex — implementación

- Implementa los cambios que se pueden reproducir y verificar con fixtures: funcionalidades, arreglos puntuales, refactorizaciones, interfaz y pruebas.
- Trabaja en su sandbox `workspace-write`, sin red. No instala paquetes.
- Al terminar corre los tres comandos de verificación de `AGENTS.md`.
- No hace commit, push ni Releases. No lee, crea ni modifica `.env`, `data/` ni `logs/`.

### Cómo se decide quién lo hace

| Situación | Quién |
| --- | --- |
| Se reproduce y verifica con fixtures (código, pruebas, interfaz, textos) | Codex |
| Depende del equipo del usuario, la VPN o servicios reales | Claude |
| Incidente que requiere ambos | Claude reproduce y entrega el caso; Codex corrige y verifica |
| Integración, push, instalador y Release | Claude |
| Ajuste mínimo durante la revisión (un texto, una línea) | Claude, avisándolo en el cierre |

Cada encargo tiene un implementador responsable. Si Claude retoma un cambio de Codex, lo comunica e identifica el diff que recibe.

## Flujo de una tarea

1. **Pedido.** El usuario pide algo. Si no queda claro, Claude pregunta antes de repartir.
2. **Encargo.** Claude anota la revisión base (`git rev-parse HEAD`), confirma que no hay cambios sin commitear y lanza a Codex con el formato de encargo.
3. **Implementación.** Codex implementa, verifica y reporta.
4. **Revisión.** Claude revisa `git diff` contra la base y vuelve a correr las verificaciones. Si algo falla o no cumple, devuelve el encargo con observaciones concretas.
5. **Integración.** Claude hace commit y push. Si hay instalador nuevo y está autorizado, publica la Release.
6. **Cierre.** Claude informa al usuario qué cambió, cómo se verificó y qué falta probar en su equipo.

## Formato de encargo (Claude → Codex)

```text
Objetivo y contexto: qué debe cambiar, por qué y cómo reproducir el problema si lo hay.
Base y alcance: revisión de partida, cambios locales a preservar, zona orientativa y lo que queda fuera de alcance.
Criterios de aceptación: resultados observables, requisitos aplicables de SPEC_V6.md y comportamiento existente que debe preservarse.
Verificación: los tres comandos de AGENTS.md y las pruebas de regresión que falten. Indicar qué criterios requieren validación posterior en Windows 11 o macOS.
```

## Formato de reporte (Codex → Claude)

```text
Estado: completo, parcial o bloqueado. Base, archivos cambiados y cómo localizar el diff.
Criterios y evidencia: resultado por criterio y por comando (pasó / falló / no ejecutado), con el error relevante o el motivo, sin secretos.
Decisiones y pendientes: supuestos, desviaciones, objeciones abiertas y validaciones pendientes con su responsable.
```

El reporte es la respuesta final de Codex. Claude lo recibe en `codex_last.txt`, que escribe la propia CLI con `codex exec -o codex_last.txt`, así que funciona aunque la sesión de Codex sea de solo lectura. `codex_last.txt` y `codex_run.log` están en `.gitignore`.

## Desacuerdos

- Si el encargo contradice `SPEC_V6.md`, `AGENTS.md` o un criterio de aceptación, el implementador lo plantea apenas lo detecta. Cita el requisito o la prueba, explica el impacto, propone una resolución y sigue con lo que pueda avanzar de forma independiente.
- Las decisiones técnicas reversibles dentro del alcance las toma el implementador y las registra en el reporte.
- Si el desacuerdo cambia el alcance o el comportamiento acordado, decide el usuario, y la decisión queda en el encargo antes de implementar esa parte.

## Respuestas a las dudas de Codex

1. **Traspaso.** Claude lanza a Codex con `codex exec ... -o codex_last.txt` en esta misma copia del repositorio. El diff es `git diff` contra la revisión base anotada en el encargo. No hay otra automatización que dependa de `codex_last.txt`.
2. **Diagnóstico real.** La prohibición de `.env`, `data/` y `logs/` protege la copia del repositorio y rige siempre para Codex. Claude puede leer la bitácora de la app instalada del usuario (fuera del repositorio) solo para diagnosticar, nunca los secretos, y entrega a Codex un extracto depurado.
3. **Autorización y validación en Windows.** El push a `main` queda autorizado por el usuario: GitHub es la base del proyecto. Las Releases se publican cuando el usuario pide un instalador o aprueba publicar un cambio que afecta la app instalada; queda registrado en la conversación con el usuario y en el commit. Ninguno de los dos agentes tiene un Windows 11: la validación del instalador y de WebView2 la hace el usuario en su equipo, con los pasos que entrega Claude en el cierre.
4. **Encargos directos a Codex.** Si el usuario le pide algo directamente a Codex, Codex verifica primero con `git status` que no haya cambios sin commitear. Si los hay, se detiene y avisa. Deja su trabajo sin commitear y con su reporte, y Claude lo revisa e integra cuando el usuario se lo indique. Así nunca editan los dos sobre la misma base a la vez.
