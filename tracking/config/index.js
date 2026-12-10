// config/index.js — Configuracion central
module.exports = {
  // Google Sheet
  SHEET_ID: '1pxcQldwR-mZMtRhnMhS7w-zmfzo3Lx7HpxlIr_sUoGg',

  // Cloud Run / GCP
  PROJECT_ID: 'tracking-bot-495219',
  REGION: 'southamerica-east1',
  SERVICE_NAME: 'tracking-bot',

  // Tope de guias NUEVAS (sin ningun registro en "Log de tracking") a
  // procesar por corrida, global entre las 3 fuentes (ver procesar() en
  // src/index.js). No aplica a guias ya vistas y aun no terminales — esas se
  // re-chequean siempre (es barato: el chequeo es contra la descarga masiva,
  // solo la llamada de detalle cuesta y solo ocurre si el estado cambio).
  // Sirve para repartir el costo de un catch-up en varias corridas.
  // (El catch-up inicial se completo el 2026-08-17 con Infinity; en regimen
  // normal 40 es mas que suficiente: son solo guias nunca antes vistas.)
  // BACKFILL=todo (o un numero) desde la variable de entorno para ponerse al dia.
  BACKFILL_BATCH_SIZE: process.env.BACKFILL === 'todo' ? Infinity : (Number(process.env.BACKFILL) || 40),

  // Credenciales de OLTURSA, SHALOM y CDS: variables de entorno (secretos de GitHub Actions)

  // CDS — pendiente
};
