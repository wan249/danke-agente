# Tracking Bot Flypack

Descarga el estado de los envíos de OLTURSA, SHALOM, CDS y LOG (tracking.log.com.pe, QD=4 desde 2026-11-23) y agrega las novedades en la pestaña
«Log de tracking» de la hoja «Despachos a provincia» (`1pxcQldwR-mZMtRhnMhS7w-zmfzo3Lx7HpxlIr_sUoGg`).
El portal de clientes (Apps Script «Pedidos flypack», «Flypack — Seguimiento de Despachos») lee ese log.

## Dónde corre (desde el 2026-12-10)

- **GitHub Actions del repositorio público `wan249/danke-agente`** (minutos gratis), workflow `.github/workflows/tracking.yml`:
  cada 2 horas de 06:00 a 22:00 (Lima) y a mano con «Run workflow» (`backfill`: `40` normal, `todo` para ponerse al día; `prueba`: `si` = no escribe).
- El registro de la corrida es público, por eso todo lo que imprimen el bot y los scrapers sale **cifrado** (AES-256-GCM, llave derivada del
  secreto `AGENTE_PUENTE`); en claro solo quedan los conteos. Se lee con `_tools/leer_log_agente.js` (copia local del registro).
- Del 2026-12-02 al 2026-12-10 corrió en el repo privado `wan249/danke-planificacion` (se quedó sin minutos). Antes, Google Cloud Run (sin facturación desde 2026-09-08).

## Acceso a la hoja: puente en Apps Script

La organización no permite llaves de cuentas de servicio, así que el bot lee y escribe la hoja a través del
`doPost` del Apps Script «Pedidos flypack» (misma URL del portal), con una clave:

- `get {range, formatted}` → valores del rango.
- `append {sheet, rows}` → agrega filas al final (como texto, igual que RAW).

El Apps Script guarda solo la huella SHA-256 de la clave (`PUENTE_HASH`).

## Secretos del repo (Settings → Secrets and variables → Actions)

`PUENTE_URL`, `PUENTE_TOKEN`, `OLTURSA_USUARIO`, `OLTURSA_PASSWORD`, `SHALOM_USUARIO`, `SHALOM_PASSWORD`,
`CDS_USUARIO`, `CDS_PASSWORD`, `CDS_AUTH`, `LOG_RUC`, `LOG_PASSWORD` (sin estos dos, LOG se salta) y `AGENTE_PUENTE` (ya existe: cifra el registro).

## Hoja2 (fuente de guías)

Encabezados en la fila 2. El bot busca las columnas por nombre:

| Dato | Encabezado aceptado |
| --- | --- |
| Guía | contiene «GUIA» y «REMISION» |
| Doc. de seguimiento (SHALOM) | «DOC SEGUIMIENTO» |
| Destinatario / Provincia / Status | «DESTINATARIO», «PROVINCIA», «STATUS» |
| Fecha de despacho | «FECHA DE DESPACHO» o «FECHA DE EMISION» |
| Transportista | «CONTADOR» o «QD» (1 OLTURSA, 2 SHALOM, 3 CDS, 4 LOG; también el nombre) |

Si falta una columna clave, la corrida lo dice con `ALERTA` en el registro.

## Probar sin escribir

```bash
cd tracking && npm ci && DRY_RUN=1 PUENTE_URL=... PUENTE_TOKEN=... (credenciales...) node run.js
```

## Modo de extracción

Una descarga masiva por courier por corrida. Guías ya entregadas/finalizadas no se vuelven a consultar;
si el estado no cambió no se escribe fila; guías nuevas con tope `BACKFILL` (40) por corrida.
SHALOM además busca por número las guías de Hoja2 aún no terminales (≈6 meses de ventana).
