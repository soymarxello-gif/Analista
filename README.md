# Analista

> El motor institucional point-in-time y su estado de implementación están documentados en
> [`docs/INSTITUTIONAL_ARCHITECTURE.md`](docs/INSTITUTIONAL_ARCHITECTURE.md) y
> [`docs/IMPLEMENTATION_STATUS.md`](docs/IMPLEMENTATION_STATUS.md). La matriz de pruebas está en
> [`docs/VALIDATION_1.81.0.md`](docs/VALIDATION_1.81.0.md).

Scanner avanzado para detectar setups **long-only** de swing trading en acciones y ETF cotizados en Estados Unidos.

## Estado funcional

Versión `1.81.0`. El backend institucional es el único flujo productivo. Android funciona como cliente de revisión; el motor Yahoo local y su capa de validación legacy fueron retirados del repositorio.

## Reglas operativas

- Solo posiciones largas.
- Horizonte: 4 a 21 sesiones.
- Revisión y ejecución manual.
- Sin construcción automática de cartera.
- Fuente operativa: store institucional point-in-time; publicación Market Data Engine (MDE) como fuente primaria de barras, universo y referencia, con refresco Alpaca SIP de los candidatos que pasan discovery.
- Security master: MDE (assets); respaldo Nasdaq Trader/Alpaca.
- Fundamentales: SEC; macro: FRED/ALFRED; opciones: OPRA. CFTC, FINRA y Form 4 no están implementados y se muestran como advertencia.
- TradingView no se usa como proveedor de datos.

## Universo

Permitidos: acciones comunes, ETF, ADRs líquidos y emisores extranjeros líquidos cotizados en Estados Unidos.

Excluidos: ETN, closed-end funds, preferred shares, warrants, rights, units, mutual funds, SPACs pre-deal y ADRs ilíquidos.

Filtros duros:

```yaml
min_price: 10
min_market_cap_usd: 2500000000
```

El mínimo de capitalización se aplica a acciones, no a ETF. Una capitalización confirmada bajo el mínimo fuerza `VETO`; si el dato no está disponible, el símbolo continúa con la advertencia `stock_market_cap_unavailable`.

## Pipeline

```text
Publicación Market Data Engine validada (assets + daily_bars + reference_instruments)
→ carga point-in-time en el store institucional
→ refresco Alpaca SIP de los candidatos que pasan discovery (híbrido)
→ universo completo elegible, sin top-N
→ discovery RSI6/RSI14 y features técnicas
→ setup y geometría de riesgo
→ selección y ranking exclusivamente técnicos
→ macro, fundamentales y opciones como contexto posterior no eliminatorio
→ lifecycle de decisión
→ señal inmutable + shadow run + outcomes
→ API autenticada
→ Android para revisión manual
```
La selección visible limita a **20 señales** y **4 por sector** (`institutional/selection.py`); el `InstitutionalStore` conserva todas las señales persistidas para outcomes y walk-forward.

## Señales habilitadas

| Señal | Lectura | Operable |
|---|---|---:|
| `HARD_VETO` | Falla crítica o filtro duro confirmado | No |
| `DATA_BLOCKED` | Setup visible, pero falta un dato de grado operativo | No |
| `SETUP_DISCOVERED` | Filtro técnico superado; plan aún incompleto | No |
| `READY_FOR_NEXT_SESSION` | Setup y riesgo válidos con mercado cerrado | No |
| `LIVE_TRIGGER_PENDING` | Sesión abierta; trigger aún no confirmado | No |
| `TRIGGER_CONFIRMED` | Trigger confirmado, quote aceptable y R:R suficiente | Revisión manual |

El feed `MDE` no es execution-grade: los candidatos refrescados con Alpaca SIP pueden avanzar a `READY_FOR_NEXT_SESSION`; sin refresco quedan en `DATA_BLOCKED`.
El cierre del mercado no elimina un setup. La ausencia de macro, fundamentales u opciones se muestra como advertencia y no modifica el score, ranking, estado ni elegibilidad del candidato.

Reglas:

```text
READY_FOR_NEXT_SESSION => market_session_open == false
LIVE_TRIGGER_PENDING   => market_session_open == true && trigger_confirmed == false
TRIGGER_CONFIRMED  => trigger_confirmed == true
DATA_BLOCKED       => required_data_status in {UNAVAILABLE, STALE, ERROR}
```

## Instalación

```powershell
python -m venv .venv
.\.venv\Scripts\activate
pip install --upgrade pip
pip install -r requirements.txt
pip install -r requirements-dev.txt
```

## Ejecución

```powershell
# Híbrido (misma ruta que el workflow programado): MDE + refresco Alpaca SIP de candidatos
$env:APCA_API_KEY_ID="..."
$env:APCA_API_SECRET_KEY="..."
$env:APCA_DATA_FEED="sip"
python run_scanner.py --source auto --mde-db .mde/us_market_5y.db --mde-latest-bar-date 2026-12-22 --refresh-candidates --ingest-live --json-out reports/latest_scan.json

# Solo Alpaca (fallback, sin MDE)
python run_scanner.py --ingest-live --json-out reports/latest_scan.json
```

Servicio para Android:

```powershell
$env:ANALISTA_API_TOKEN="token-largo-y-aleatorio"
uvicorn institutional.api:app --host 0.0.0.0 --port 8000
```

El acceso desde un teléfono debe publicarse detrás de HTTPS.

## Validación

```powershell
python tools/validate_project.py
python -m compileall .
pytest
ruff check .
```

Los tests cubren el motor institucional (store point-in-time, universo, discovery, decisión, MDE, ingesta, API y reporte HTML). La CI ejecuta además los validadores de estructura, higiene del repositorio, reloj de mercado y del motor institucional.

El informe (HTML y correo) abre con el estado operativo **PASS/WARN/FAIL**,
seguido del **régimen de mercado** y la **rotación sectorial** (ambos informativos),
y la tabla de señales (setup, calidad, trigger/stop/target).

## Limitaciones

- SIP y OPRA requieren la suscripción correspondiente; IEX nunca confirma RVOL ni triggers.
- Nasdaq Screener se rotula como metadata de capitalización de investigación; puede sustituirse por `ANALISTA_MARKET_CAP_FILE`.
- Las métricas de opciones no se presentan como gamma real sin OPRA/modelo validado.
- La capa auditada no sustituye revisión manual.
- El ranking productivo no cambia hasta validar varias corridas.
- No ejecuta órdenes.
- **Los replays históricos no son un backtest**: reconstruyen sobre precios ajustados y el
  universo/sectores de la publicación actual (riesgo de look-ahead y sesgo de supervivencia).
  Los outcomes y el walk-forward sirven para seguimiento de calidad, no para validar estrategia.

## Advertencia

Herramienta analítica para revisión manual. No constituye asesoría financiera.
