# Validación de Analista 1.81.0

## Cambio de comportamiento

- Selección y ranking basados exclusivamente en elegibilidad confirmada y setup técnico.
- La selección visible limita a 20 señales y 4 por sector (`institutional/selection.py`); el store conserva todas las señales persistidas para outcomes y walk-forward (la selección es solo de presentación).
- Macro, fundamentales, earnings, opciones y sentimiento quedan fuera del score de selección.
- Contexto ausente se informa con mensajes explícitos como `Sin datos de opciones`.
- Ningún dato contextual ausente o adverso cambia el score, la señal o la elegibilidad.
- Market cap ausente permite continuar con advertencia; un valor conocido bajo el mínimo conserva el veto.
- Fuente primaria de barras, universo y referencia: publicación Market Data Engine (MDE), con refresco Alpaca SIP de los candidatos que pasan discovery.

## Controles ejecutados (CI actual)

| Control | Resultado |
|---|---:|
| Pytest (`pytest -q`) | Suite en verde: institucional, MDE, híbrido/fallback, API y reporte HTML |
| Ruff (`ruff check .`) | Aprobado |
| Gitleaks | Aprobado (gate) |
| Bandit (`bandit -r . -ll --exclude ./android`) | Aprobado (gate) |
| `tools/validate_project.py` (YAML + `compileall`) | Aprobado |
| `tools/validate_repository_hygiene.py` | Aprobado |
| `tools/validate_market_clock.py` (XNYS / DST / gate 09:20 ET) | Aprobado |
| `tools/validate_institutional_engine.py` (store → discovery → decisión → señal → shadow) | Aprobado |
| Kotlin/Android (`android-ci.yml`) | Aprobado (unit tests, lint y assembleDebug) |

Los tests cubren además las invariantes de selección técnica, la carga point-in-time de MDE, el refresco de candidatos y el fallback Alpaca.
