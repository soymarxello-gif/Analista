# AGENTS.md — Guía operativa para agentes y colaboradores

Este archivo describe cómo trabajar en **Analista** sin romper sus invariantes.
Léelo antes de modificar código, configuración o workflows.

## 1. Qué es Analista

Scanner de **setups long-only de swing trading** (acciones y ETF listados en EE. UU.),
horizonte 4–21 sesiones, **revisión y ejecución manual**, sin construcción automática
de cartera y sin ejecución de órdenes.

- **Ruta productiva única**: `run_scanner.py` → `institutional/*`.
- **Fuente primaria de datos**: publicación **Market Data Engine (MDE)**
  (`ANALISTA_READ_ONLY_V1`), con refresco **Alpaca SIP** solo de los candidatos
  que pasan discovery (flujo híbrido).
- **Cliente de revisión**: Android (`android/`) contra la API FastAPI.
- El motor Yahoo/legacy **fue retirado** del repositorio. No reintroducirlo.

## 2. Mapa del repositorio

```text
run_scanner.py                 # entrypoint productivo (CLI)
app.py                         # entrada alternativa (llama a run_scanner.main)
config.yaml / config_loader.py # configuración del motor
institutional/                 # motor institucional (única ruta productiva)
  store.py                     # store SQLite point-in-time (tablas + as_of)
  models.py                    # dataclasses validadas (SecurityRecord, PriceBar, SignalEvent…)
  universe.py                  # UniversePolicy + UniverseBuilder (filtros)
  features.py                  # DiscoveryEngine: RSI6/14, EMA20/50/200, RVOL20 (mediana, cap 3), weekly trend, RS20 y RS63
  setups.py                    # SetupEngine: BREAKOUT/PULLBACK/MOMENTUM_RECLAIM/NO_VALID_SETUP + VCP + extensión
  regime.py                    # MarketRegimeEngine (informativo): SPY/QQQ/IWM EMA50/200 + VIX
  sector_rotation.py           # SectorRotationEngine (informativo): ret5/ret21 mediana + breadth
  reporting.py                 # assess_report: PASS/WARN/FAIL operativo
  decision.py                  # DecisionEngine (estados de decisión)
  selection.py                 # SelectionPolicy + select_signals (ranking técnico y tope de visibilidad)
  runtime.py                   # orquestador: universo → discovery → setup → señal → shadow
  ingestion.py                 # Nasdaq Trader/Alpaca, refresh_bars, contexto (FRED/SEC/options)
  market_data_engine.py        # adaptador MDE: load_publication(), sector_benchmarks()
  context_advisory.py          # adjunta contexto consultivo (nunca filtra ni penaliza)
  outcomes.py / walkforward.py # evaluación de outcomes y walk-forward
  providers.py / source_adapters.py # contratos de fuentes y parsers
  baseline.py / shadow.py      # baseline reproducible / shadow lock
  api.py                       # FastAPI (ingesta, runs, lecturas autenticadas)
engine/market_clock.py         # ÚNICO archivo de engine/ que se conserva (XNYS/gate 08:00 ET, session_open)
tools/
  mde_stage.py                 # descarga y valida la publicación MDE desde Drive
  cloud_market_input.py        # Drive + stage_history (verificación SHA, quick_check, max(date))
  scheduled_scan.py            # gate 08:00 ET + deadline de apertura + llama a run_scanner
  render_report.py             # JSON del scan → HTML autocontenido (estado, régimen, rotación)
  email_report.py              # correo HTML+texto del scan (SMTP)
  validate_project.py / validate_repository_hygiene.py
  validate_market_clock.py / validate_institutional_engine.py
  quick_check.py / export_institutional_baseline.py
tests/                         # suite pytest (ver §6)
docs/                          # INSTITUTIONAL_ARCHITECTURE, IMPLEMENTATION_STATUS, VALIDATION_1.81.0
.github/workflows/             # ci.yml, scheduled_scan.yml, android-ci.yml, cleanup-runs.yml
android/                       # cliente Android (Kotlin)
```

## 3. Comandos

```bash
# Instalación
python -m venv .venv
pip install -r requirements.txt
pip install -r requirements-dev.txt

# Validación (lo mismo que corre la CI)
python tools/validate_project.py
python tools/validate_repository_hygiene.py
python tools/validate_market_clock.py
python tools/validate_institutional_engine.py
pytest -q
ruff check .
bandit -r . -ll --exclude ./android
python tools/quick_check.py          # project + compileall + pytest

# Ejecución híbrida (MDE + refresco Alpaca SIP de candidatos)
APCA_API_KEY_ID=... APCA_API_SECRET_KEY=... APCA_DATA_FEED=sip \
python run_scanner.py --source auto --mde-db .mde/us_market_5y.db \
  --mde-latest-bar-date YYYY-MM-DD --refresh-candidates --ingest-live \
  --json-out reports/latest_scan.json

# Fallback solo Alpaca (sin MDE)
python run_scanner.py --ingest-live --json-out reports/latest_scan.json

# Reporte HTML del JSON
python tools/render_report.py --input reports/latest_scan.json --output reports/latest_scan.html

# API (Android)
ANALISTA_API_TOKEN=... uvicorn institutional.api:app --host 0.0.0.0 --port 8000

# Staging MDE (Drive)
python tools/mde_stage.py --workdir .mde
```

Flags vigentes de `run_scanner.py`: `--config`, `--db`, `--as-of`, `--ingest-live`,
`--source {alpaca,auto,mde}`, `--mde-db`, `--mde-latest-bar-date`,
`--refresh-candidates`, `--import-bundle`, `--symbols`, `--json-out`.
**No existen** `--engine`, `--max-candidates`, `--csv-out`, `--verbose`, `--no-intraday`.

## 4. Reglas de tiempo (obligatorias)

- **Toda fecha/sesión y disponibilidad se interpreta en `America/New_York`.**
- `institutional.models` exige datetimes tz-aware; el store persiste en UTC.
- Sesión MDE: medianoche NY (`_session`); disponibilidad: **17:00 ET** (`_available_at`).
- El gate del scan usa `engine/market_clock.py`: objetivo 08:00 ET en sesión XNYS
  (crons UTC `0 12 * * 1-5` para EDT y `0 13 * * 1-5` para EST).
- Gate: objetivo 08:00 ET con tolerancia `max_delay_minutes=30` (`outside_window`);
  `--force` (workflow_dispatch) lo ignora.
- Deadline: si el run (sin `--force`) termina con la sesión XNYS ya abierta (≥ 09:30 ET),
  `scheduled_scan.py` devuelve 1 ("Report missed the opening deadline").
- `--as-of` debe ser ISO-8601 con zona horaria.

## 5. Invariantes que NO se deben romper

1. **Point-in-time**: solo se lee lo que cumple `available_at <= decision_time`.
2. **Universo completo** antes del discovery; nada de top-N por capitalización/ADV/sector.
3. **MDE es la fuente primaria**; Alpaca SIP solo refresca los candidatos que pasan
   discovery (`--refresh-candidates`). Si MDE falla con `--source auto` y `--ingest-live`,
   se cae a Alpaca y el payload conserva `ingestion.mde.status = "MDE_UNAVAILABLE"`.
4. **El feed MDE no es execution-grade**: sin refresco SIP los candidatos quedan
   `DATA_BLOCKED`; con refresco pueden pasar a `READY_FOR_NEXT_SESSION`.
5. **Contexto = consultivo**: macro, fundamentales y opciones nunca filtran, penalizan,
   reordenan ni bloquean un setup técnico. Ausencia = advertencia (`Sin datos ...`).
6. **Filtros duros** (universo): exchanges `NASDAQ, NYSE, AMEX, ARCA, NYSEARCA, BATS`;
   solo `COMMON_STOCK`/`ETF`; USD; activo; precio ≥ 10; ADV20 ≥ 20M; historia ≥ 220 sesiones;
   última barra ≤ 10 días. Market cap ≥ 1.5B **solo acciones** (desconocido → advertencia;
   conocido y bajo → exclusión).
7. **Discovery**: RSI14 ∈ [25, 65] y RSI6 > RSI14 (contexto de tendencia semanal DOWN
   se informa como razón, no bloquea). Requiere ≥ 220 barras.
8. **Fallback Alpaca no pisa metadata de MDE**: `_merge_security_metadata` conserva
   `sector`, `industry`, `market_cap`, `asset_type` y fechas del registro previo.
9. **No reintroducir legacy**: no `engine/scanner_engine.py`, `scoring/`, `contracts/`,
   `data/`, `indicators/`, `setups/`, `market/`, `universe/`, ni `--engine legacy`.
   `engine/market_clock.py` es la única excepción que se conserva.
10. **Sin top-N / sin ranking promocionado** sin evidencia OOS (ver
    `docs/IMPLEMENTATION_STATUS.md`, reglas de promoción).
11. **API**: todo `/v1/*` exige `Authorization: Bearer <ANALISTA_API_TOKEN>`.
    Importar `institutional.api` no debe abrir la DB (app perezosa vía `__getattr__`).
12. **Setups y calidad** (`institutional/setups.py` + `runtime._setup_quality`):
    - BREAKOUT: `close ≥ 0.995×máx(high 20 previas)` y `RVOL20 ≥ 1.0` (+12 si ≥1.3, +8 si 1.0–1.3).
    - PULLBACK: `close > EMA50`, `EMA20 > EMA50`, `|close − EMA20| ≤ 1.0×ATR14`.
    - MOMENTUM_RECLAIM: cruce real (`prev_close ≤ prev_EMA20` y `close > EMA20`) y `RVOL ≥ 1.0`.
    - VCP: `ATR5/ATR20 ≤ 0.75` → +6 (solo breakout/pullback).
    - Sobre-extensión: `(close − EMA20)/ATR14 > 2.5` → −8 y razón `extended_from_ema20`.
    - RS63: ≥+5% → +4; 0..+5% → +2; >40% → sin bono + `extended_rs63`.
    - Sector: bonus +4 si `score ≥ 0.70` (rotación 0.30·ret5 + 0.30·ret21 + 0.40·breadth, MIN_ASSETS=5).
    - Sin setup → `NO_VALID_SETUP` → `SETUP_DISCOVERED` (no `READY`).
13. **Régimen y rotación son informativos**: nunca filtran, penalizan ni bloquean.
    El informe abre con `payload["report"]` (PASS/WARN/FAIL, `failure_stage`, `warnings`).

## 6. Tests y CI

`pytest` (dir `tests/`) cubre:

- `test_config.py` — claves de `config.yaml` (incluye sumas de `scoring_weights`=100 y
  `options_flow.weights`=1; `discovery_filters` exacto; `feeds` exacto).
- `test_institutional_*` — store/universe, features/decision, ingestion, runtime,
  outcomes/walk-forward, providers/shadow, sources/baseline, API.
- `test_institutional_regime.py`, `test_institutional_setups.py`,
  `test_institutional_sector_rotation.py`, `test_institutional_reporting.py`.
- `test_email_report.py` (asunto/texto/HTML y escape).
- `test_market_data_engine.py` — `load_publication` y `sector_benchmarks` con mini-DB.
- `test_run_scanner.py` — híbrido MDE y fallback Alpaca.
- `test_render_report.py` — HTML y escape de valores.

CI (`.github/workflows/ci.yml`): Gitleaks, bandit, `validate_project`,
`validate_repository_hygiene`, `validate_market_clock`, `validate_institutional_engine`,
`pytest -q`, `ruff check .`. **Todo debe quedar verde** antes de mergear.

`pytest` usa `InstitutionalStore()` (SQLite `:memory:` por defecto) y `tmp_path`/`monkeypatch`.
No hacer llamadas de red en tests.

## 7. Convenciones de código

- `from __future__ import annotations` al inicio de cada módulo Python.
- Dataclasses `frozen=True` para modelos; validaciones en `__post_init__`.
- Ruff: `select = ["E", "F", "I"]`, `ignore = ["E501"]`, `line-length = 120`,
  `per-file-ignores` `tools/*.py = ["E402"]`. Ordenar imports (stdlib → terceros → locales).
- Evitar lógica de negocio en `tools/`; los tools orquestan/validan.
- Nada de `except Exception` silencioso en rutas de datos; registrar motivo.
- Reproducibilidad: `feature_hash`, `configuration_hash`, `universe_hash` se derivan
  de datos canónicos; no cambiarlos sin justificar.

## 8. Seguridad y secretos

- **Nunca** commitear credenciales ni `.json` de cuentas de servicio.
- Variables/secretos usados (nombres exactos):
  `APCA_API_KEY_ID`, `APCA_API_SECRET_KEY`, `APCA_DATA_FEED` (sip),
  `APCA_OPTIONS_FEED` (opra), `ANALISTA_MARKET_FOLDER_ID`,
  `ANALISTA_DRIVE_SERVICE_ACCOUNT`, `ANALISTA_INSTITUTIONAL_DB`,
  `ANALISTA_API_TOKEN`, `ANALISTA_MARKET_CAP_FILE`, `FRED_API_KEY`,
  `SEC_CONTACT_EMAIL`.
- Gitleaks y bandit son **gates** de CI (sin `continue-on-error`).
- No devolver claves de proveedores en respuestas de API.

## 9. Archivos generados / no versionar

No commitear: `reports/`, `cache/`, `logs/`, `.mde/`, `cloud-output/`, `audit-output/`,
`*.db`, `*temp/`,artefactos de scan. CI los sube como **artifacts** (retención 7 días).
`tools/validate_repository_hygiene.py` falla si se rastrea un archivo prohibido.

## 10. Flujo de trabajo recomendado

1. Rama `agent/<tema>` (o edición directa en `main` si es mínimo y el CI queda verde).
2. Cambios pequeños y verificables; actualizar tests y docs en el mismo cambio.
3. Correr localmente: `pytest -q`, `ruff check .`, `python tools/validate_project.py`.
4. PR → CI verde → merge.
5. No dejar commits intermedios con CI rojo si es evitable; si un borrado rompe un
   import, borrar también el test/validador que lo usa en el mismo commit.

## 11. Tareas frecuentes

- **Añadir un filtro al universo** → `institutional/universe.py` (`UniversePolicy` /
  `_security_reasons`) + test en `tests/test_institutional_store_universe.py`
  + actualizar README si cambia la regla.
- **Añadir/modificar indicador** → `institutional/features.py` (mantener ≥220 barras y
  `feature_hash` canónico) + test en `test_institutional_features_decision.py`.
- **Añadir campo MDE** → `load_publication()` y `models.py` (validaciones) + test en
  `test_market_data_engine.py`.
- **Cambiar config** → editar `config.yaml` y revisar `tests/test_config.py`
  (hay claves que la CI fija por igualdad exacta).
- **Nuevo validador** → `tools/validate_*.py` + step en `ci.yml`; solo si valida la ruta
  productiva (no revivir validadores legacy).

## 12. Trampas conocidas

- `Path.as_uri()` exige ruta **absoluta**: usar `.resolve()` (ya aplicado en
  `cloud_market_input.stage_history` y `market_data_engine.load_publication`).
- Al pegar diffs en YAML, **no dejar los `+`** del diff: rompe el parseo
  (`data_sources` quedó `None` una vez).
- `sector_benchmarks` **no** está en `config.yaml`: se inyecta desde
  `reference_instruments` (`SECTOR_ETF`) de MDE en `run_scanner`/API. Si el ETF de sector
  no tiene barras en el store, `sector_rs20_pct` queda `None`.
- `available_at` de MDE es 17:00 ET: una corrida antes de esa hora no ve la barra del día.
- `--csv-out` ya no existe: la salida es JSON (`--json-out`) + HTML (`render_report.py`).
- `run_scanner` conserva `ingestion.mde` cuando el fallback Alpaca reemplaza al MDE.
- `tests/test_config.py` fija `universe.allowed_exchanges`/`mode`, `discovery_filters`,
  `feeds`; no cambiarlos sin actualizar el test y la documentación.
- `engine/market_clock.py` sigue siendo dependencia de `scheduled_scan.py`,
  `mde_stage.py` y `validate_market_clock.py`: no borrarlo.
- `institutional/reporting.py` debe vivir en `institutional/` (no en una carpeta anidada).
- El gate objetivo cambió a 08:00 ET (crons `0 12 * * 1-5` EDT y `0 13 * * 1-5` EST).

## 13. Checklist antes de commitear

- [ ] `pytest -q` verde
- [ ] `ruff check .` sin errores
- [ ] `python tools/validate_project.py` OK
- [ ] (si toca) `validate_institutional_engine.py` y `validate_market_clock.py` OK
- [ ] Sin secretos ni archivos generados
- [ ] Docs actualizados (README / `docs/INSTITUTIONAL_ARCHITECTURE.md` / `VALIDATION_1.81.0.md`)
- [ ] Invariantes de §5 respetadas
