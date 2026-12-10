// sheet.js — Lee Hoja2 y escribe en "Log de tracking"
// Usa Application Default Credentials (en Cloud Run, la cuenta de servicio del bot)
const { google } = require('googleapis');
const config = require('../config');

// 2026-12: el bot corre en GitHub Actions y usa el Apps Script de la hoja
// ("Pedidos flypack", doPost) como puente, con PUENTE_URL y PUENTE_TOKEN.
// Imita la parte de la API de Sheets que usa este archivo (values.get y
// values.append). Sin PUENTE_URL usa la cuenta de servicio de Google (Cloud Run).
async function puente(cuerpo) {
  let ultimo;
  for (let intento = 1; intento <= 3; intento++) {
    try {
      const r = await fetch(process.env.PUENTE_URL, {
        method: 'POST', redirect: 'follow',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(Object.assign({ token: process.env.PUENTE_TOKEN }, cuerpo))
      });
      const t = await r.text();
      let d; try { d = JSON.parse(t); } catch (e) { throw new Error('puente HTTP ' + r.status + ' respuesta no JSON'); }
      if (!d.ok) throw new Error('puente: ' + d.error);
      return d;
    } catch (e) { ultimo = e; console.log('[SHEET] puente intento ' + intento + ' fallo: ' + e.message); await new Promise(z => setTimeout(z, 3000 * intento)); }
  }
  throw ultimo;
}

function clientePuente() {
  return { spreadsheets: { values: {
    get: async (o) => ({ data: { values: (await puente({ op: 'get', range: o.range, formatted: o.valueRenderOption === 'FORMATTED_VALUE' })).values } }),
    append: async (o) => {
      const hoja = String(o.range).split('!')[0].replace(/^'|'$/g, '');
      const d = await puente({ op: 'append', sheet: hoja, rows: o.requestBody.values });
      return { data: { updates: { updatedRows: d.n } } };
    }
  } } };
}

async function getSheetsClient() {
  if (process.env.PUENTE_URL) return clientePuente();
  const auth = new google.auth.GoogleAuth({
    scopes: ['https://www.googleapis.com/auth/spreadsheets']
  });
  const authClient = await auth.getClient();
  return google.sheets({ version: 'v4', auth: authClient });
}

// Convierte serial de Sheets (o string ISO) a "YYYY-MM-DD"
// Necesario porque leemos con SERIAL_NUMBER y los seriales deben volver a ISO
// antes de escribirse al log, para que Sheets los muestre como fechas formateadas
function serialOrStringToIso(v) {
  if (v === '' || v === undefined || v === null) return '';
  var n = Number(v);
  if (!isNaN(n) && n > 1000 && n < 200000) {
    // Serial de Sheets: dias desde 30/12/1899
    var d = new Date(Date.UTC(1899, 11, 30) + n * 86400000);
    return d.toISOString().slice(0, 10);
  }
  return String(v).trim();
}

// Lee y parsea TODAS las filas de Hoja2 con transportista valido (encabezados
// en fila 2, datos desde fila 3). No filtra por la columna STATUS de Hoja2:
// esa columna es de mantenimiento manual/de otro proceso y no siempre
// refleja el estado real del envio. La decision de que guias volver a
// consultar se toma en dividirPendientes(), en base al ULTIMO ESTADO
// realmente scrapeado de cada courier (ver "Log de tracking"), no en base a
// este campo.
async function readHoja2Rows() {
  const sheets = await getSheetsClient();

  // 1. Leer encabezados de fila 2
  const hdrRes = await sheets.spreadsheets.values.get({
    spreadsheetId: config.SHEET_ID,
    range: 'Hoja2!A2:Z2',
    valueRenderOption: 'FORMATTED_VALUE'
  });
  const hdrs = ((hdrRes.data.values || [[]])[0]).map(h => String(h || '').trim().toUpperCase());

  // Encuentra el índice del primer header que contiene TODAS las keywords dadas
  function colOf(...keywords) {
    return hdrs.findIndex(h => keywords.every(k => h.includes(k)));
  }

  const C = {
    remitente:    (() => { const c = colOf('REMITENTE'); return c >= 0 ? c : colOf('CLIENTE'); })(),
    guiaB:        colOf('GUIA', 'REMISION'),
    factura:      colOf('FACTURA'),
    docSeg:       colOf('DOC', 'SEGUIMIENTO'),
    destinatario: colOf('DESTINATARIO'),
    provincia:    colOf('PROVINCIA'),
    status:       colOf('STATUS'),
    // 2026-12: Hoja2 renombro "FECHA DE DESPACHO" -> "FECHA DE EMISION"
    // y "CONTADOR" -> "QD" (1=OLTURSA, 2=SHALOM, 3=CDS). Se aceptan ambos.
    fDespacho:    (() => { const c = colOf('FECHA', 'DESPACHO'); return c >= 0 ? c : colOf('FECHA', 'EMISION'); })(),
    fEntrega:     colOf('FECHA', 'ENTREGA'),
    contador:     (() => { const c = colOf('CONTADOR'); return c >= 0 ? c : hdrs.indexOf('QD'); })(),
  };
  // Si falta una columna clave, avisar fuerte en el log de Cloud Run:
  // sin CONTADOR/QD no se lee ninguna fila de Hoja2 (SHALOM no se re-mapea).
  ['guiaB', 'contador', 'docSeg', 'destinatario'].forEach(k => {
    if (C[k] < 0) console.log('[SHEET] ALERTA: no se encontro la columna "' + k + '" en Hoja2. Encabezados: ' + JSON.stringify(hdrs));
  });
  console.log('[SHEET] Columnas detectadas: ' + JSON.stringify(C));

  // 2. Leer datos desde fila 3 hasta col Z
  const dataRes = await sheets.spreadsheets.values.get({
    spreadsheetId: config.SHEET_ID,
    range: 'Hoja2!A3:Z',
    valueRenderOption: 'UNFORMATTED_VALUE',
    dateTimeRenderOption: 'SERIAL_NUMBER'
  });
  const rows = dataRes.data.values || [];
  console.log('[SHEET] Filas leidas de Hoja2: ' + rows.length);

  const get = (row, c) => (c >= 0 && row[c] != null) ? row[c] : '';

  const parsed = [];
  rows.forEach((row, i) => {
    const sheetRowNumber = i + 3;

    const contadorRaw = String(get(row, C.contador)).trim().toUpperCase();
    const POR_NOMBRE = { OLTURSA: 1, SHALOM: 2, CDS: 3, 'CRUZ DEL SUR': 3, LOG: 4 };
    const transportistaCodigo = contadorRaw === '' ? null
      : (POR_NOMBRE[contadorRaw] || Number(contadorRaw));
    if (transportistaCodigo === null || isNaN(transportistaCodigo)) return;

    const guiaB = String(get(row, C.guiaB)).trim().toUpperCase();
    if (!guiaB) return;

    // Normalizado a mayusculas: el sheet a veces tiene la misma guia logueada
    // con distinto casing ("T003-25653" vs "t003-25653"), lo que hacia que el
    // portal de tracking las mostrara como pedidos distintos. Al normalizar
    // aqui, todo lo que este bot escribe en "Log de tracking" de ahora en
    // adelante queda siempre en mayusculas.
    parsed.push({
      sheetRowNumber,
      remitente:          String(get(row, C.remitente)).trim(),
      guiaB,
      factura:            String(get(row, C.factura)).trim(),
      docSeguimiento:     String(get(row, C.docSeg)).trim().toUpperCase(),
      destinatario:       String(get(row, C.destinatario)).trim(),
      provincia:          String(get(row, C.provincia)).trim(),
      status:             String(get(row, C.status)).trim().toUpperCase(),
      fechaDespacho:      serialOrStringToIso(get(row, C.fDespacho)),
      fechaEntrega:       serialOrStringToIso(get(row, C.fEntrega)),
      transportistaCodigo
    });
  });

  return parsed;
}

// Clasifica un ESTADO scrapeado (el que devuelve cada courier, texto libre)
// en terminal o no. MISMO criterio que clasificarEstado() en HTML
// Tracking.html (portal del cliente) — si cambia uno, cambiar el otro, para
// que "lo que el portal muestra como Entregado" sea siempre lo mismo que
// "lo que el bot deja de consultar". Cualquier ESTADO desconocido, vacio,
// NO ENCONTRADO o de error se trata como NO terminal (mejor seguir
// revisando de mas que dejar de mirar una guia que en realidad sigue activa).
function esEstadoTerminal(estado) {
  const s = String(estado || '').trim().toUpperCase();
  return s.includes('ENTREGADO') || s.includes('FINALIZADO');
}

// Normaliza un ESTADO para comparar (dedupe): mayusculas y espacios
// colapsados. "Entregado  en domicilio" === "ENTREGADO EN DOMICILIO".
function normEstado(estado) {
  return String(estado || '').trim().toUpperCase().replace(/\s+/g, ' ');
}

// Lee de "Log de tracking" solo B=GUIA FLYPACK y G=ESTADO (rango B2:G,
// liviano) y construye el indice que gobierna toda la corrida:
//   Map guia -> { ultimoEstado, terminal }
//     ultimoEstado -> ESTADO de la ULTIMA fila logueada de esa guia (las
//                     filas se appendean en orden, asi que la ultima
//                     aparicion gana). Se usa para el dedupe: si el estado
//                     actual del courier es identico, no se escribe fila.
//     terminal     -> true si ALGUNA fila de esa guia ya registro un estado
//                     terminal (entregado/finalizado). Esa guia no se vuelve
//                     a procesar nunca mas: su historial ya no cambia.
async function getLogIndex() {
  const sheets = await getSheetsClient();
  const res = await sheets.spreadsheets.values.get({
    spreadsheetId: config.SHEET_ID,
    range: "'Log de tracking'!B2:G",
    valueRenderOption: 'UNFORMATTED_VALUE'
  });
  const values = res.data.values || [];

  const index = new Map();
  values.forEach(row => {
    const guia = String(row[0] || '').trim().toUpperCase(); // col B
    if (!guia) return;
    const estado = row[5]; // col G (B..G -> indices 0..5)
    const prev = index.get(guia);
    index.set(guia, {
      ultimoEstado: normEstado(estado),
      terminal: (prev ? prev.terminal : false) || esEstadoTerminal(estado)
    });
  });

  console.log('[SHEET] Log index: ' + index.size + ' guias conocidas, '
    + Array.from(index.values()).filter(v => v.terminal).length + ' ya terminales.');
  return index;
}

// Indice de enriquecimiento desde Hoja2: Map guia -> datos del negocio
// (destinatario, provincia, remitente, fechas) para completar las filas del
// log cuando el courier no trae esos campos. La celda de guia en Hoja2 puede
// traer VARIAS guias juntas ("T001-86138 / T001-86171"): se indexa cada
// token individual apuntando a la misma fila.
function buildHoja2Index(parsed) {
  const index = new Map();
  parsed.forEach(r => {
    const tokens = r.guiaB.match(/[A-Z]\d{3,4}[-\s]?\d{4,6}/gi) || [r.guiaB];
    tokens.concat([r.guiaB]).forEach(t => {
      const key = String(t || '').trim().toUpperCase().replace(/\s+/g, '');
      if (key && !index.has(key)) index.set(key, r);
    });
  });
  console.log('[SHEET] Hoja2 index: ' + index.size + ' guias indexadas.');
  return index;
}

// Escribe una fila en "Log de tracking" (append al final)
async function appendLogRow(rowValues) {
  const sheets = await getSheetsClient();
  await sheets.spreadsheets.values.append({
    spreadsheetId: config.SHEET_ID,
    range: "'Log de tracking'!A:Q", // 17 columnas
    valueInputOption: 'USER_ENTERED',
    insertDataOption: 'INSERT_ROWS',
    requestBody: { values: [rowValues] }
  });
}

// Escribe varias filas de una sola vez (mas eficiente)
async function appendLogRows(rowsValues) {
  if (!rowsValues.length) return;
  if (process.env.DRY_RUN) { console.log('[SHEET] DRY_RUN: se escribirian ' + rowsValues.length + ' fila(s). Ej: ' + JSON.stringify(rowsValues[0]).slice(0, 300)); return; }
  const sheets = await getSheetsClient();
  await sheets.spreadsheets.values.append({
    spreadsheetId: config.SHEET_ID,
    range: "'Log de tracking'!A:Q",
    valueInputOption: 'RAW',
    insertDataOption: 'INSERT_ROWS',
    requestBody: { values: rowsValues }
  });
  console.log('[SHEET] Append ' + rowsValues.length + ' fila(s) en Log de tracking');
}

module.exports = { readHoja2Rows, buildHoja2Index, getLogIndex, esEstadoTerminal, normEstado, appendLogRow, appendLogRows };
