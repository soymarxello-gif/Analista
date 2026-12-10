# Premercado de Analista en GitHub Actions

El flujo **Analista Cloud Premarket** valida el cierre anterior de XNYS contra el
manifiesto de Market Data Engine, verifica el SHA-256 de cada fragmento y de
SQLite, calcula la rotación sectorial con el histórico y ejecuta el scanner
auditado del repositorio. El scanner conserva sus fuentes y cálculos actuales.
El correo entrega el estado, la fecha del cierre, hasta doce candidatos para
revisión manual, los sectores destacados y un enlace a la ejecución. Las
cotizaciones con problemas conservan su etiqueta. Un fallo del scanner o del
histórico produce un aviso sin candidatos.

## Configuración del repositorio privado

El repositorio de código es público. Usar un repositorio privado de operaciones
con el mismo código y desactivar allí el workflow de backtesting de las 09:20 ET
si se conserva activo en el repositorio de origen. El flujo nuevo verifica la
visibilidad antes de instalar dependencias, consultar datos o generar artefactos.

En **Settings → Secrets and variables → Actions**, configurar:

| Nombre | Tipo | Valor |
| --- | --- | --- |
| `ANALISTA_MARKET_FOLDER_ID` | Variable | ID de la carpeta de Market Data Engine que contiene `master` y `manifests` |
| `ANALISTA_REPORTS_FOLDER_ID` | Variable | Carpeta de informes en una unidad compartida con escritura para la identidad de publicación |
| `ANALISTA_DRIVE_SERVICE_ACCOUNT` | Secret | JSON de una cuenta de servicio con lectura en la carpeta de mercado |
| `ANALISTA_REPORTS_SERVICE_ACCOUNT` | Secret | JSON de la cuenta de servicio para publicar. Si se omite, se reutiliza la identidad anterior |
| `ANALISTA_REPORT_EMAIL` | Secret | Dirección destinataria |
| `ANALISTA_SMTP_USER` | Secret | Dirección remitente autenticada |
| `ANALISTA_SMTP_PASSWORD` | Secret | Credencial SMTP. Gmail admite contraseñas de aplicación en cuentas elegibles |
| `ANALISTA_SMTP_HOST`, `ANALISTA_SMTP_PORT` | Variables opcionales | SMTP con TLS implícito. Valor inicial `smtp.gmail.com:465` |
| `ANALISTA_CLOUD_PREMARKET` | Variable | `enabled` activa las ejecuciones programadas |
| `ANALISTA_PREMARKET_EMAIL` | Variable | `enabled` activa el correo en las ejecuciones programadas |

Primero ejecutar manualmente con ambas opciones desactivadas. Revisar el
artefacto, el cierre esperado, el estado de las fuentes y la paridad con una
ejecución local del mismo código y datos. Después probar el correo manualmente
activando sólo `email`. Con `publish` habilitado también se aplica la ventana de
premercado, así se evita reservar el informe oficial de una sesión fuera de hora.
Activar la programación tras confirmar acceso a Drive y entrega al buzón.

Los sondeos cubren ambos cambios de horario de Nueva York y los días de sesión.
El primer sondeo corresponde aproximadamente a las 08:02 ET. El archivo por
sesión evita repetir la publicación tras un intento satisfactorio. Los informes
fallidos quedan en Actions. Una vez publicado un informe, si falla SMTP, usar
**Re-run failed jobs** en esa ejecución para reenviar desde el artefacto.
Revisar la recepción antes de repetir un envío ante un resultado SMTP ambiguo.

Durante el piloto comprobar cinco sesiones con el PC apagado y medir la hora
real de publicación y recepción. La integración de los snapshots CSV de mercado
y la verificación programada en ChatGPT Work se validan por separado.
