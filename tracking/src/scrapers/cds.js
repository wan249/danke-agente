// cds.js — Scraper Cruz del Sur (CDS) via API REST institucional
// API base: https://api.cruzdelsurcargo.com.pe/
// Auth: Basic token hardcodeado en CruzDelSurApi.js (no requiere CAPTCHA ni sesión de portal)
//
// Flujo:
//   1. Login: POST /cargoweb/institucional/login  → valida credenciales
//   2. Consulta masiva: GET /cargoweb/institucional/consulta/...
//      Parámetros reales descubiertos desde el portal: tipoBusqueda=CA, output=CA, filtros=EMPTY
//   3. Match: DOCUMENTOS_CLIENTE contiene la guía FlyPack (col B) en formato "G T001-0086916"
//   4. Extrae estado, fechas, destinatario, etc. directamente del resultado
//
// Guía FlyPack en col B: "T001-86916" → aparece en DOCUMENTOS_CLIENTE como "G T001-0086916"
// Se normaliza el número para matchear (strip leading zeros).

const https = require('https');

const BUILD_TS = '2026-07-03';
console.log('[CDS] >>> BUILD ' + BUILD_TS + ' <<<');

const API_HOST  = 'api.cruzdelsurcargo.com.pe';
const API_AUTH  = process.env.CDS_AUTH || '';
const RUC       = '20611663154';   // RUC FlyPack (DANKE SERVICE S.A.C.)
const USUARIO   = process.env.CDS_USUARIO || '';
const PASSWORD  = process.env.CDS_PASSWORD || '';
const UA        = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36';

// ── HTTP helper ────────────────────────────────────────────────────────────
const REQUEST_TIMEOUT_MS = 20000;

// Sin timeout, un request que el servidor deja colgado (conexion aceptada
// pero nunca responde) bloquea esta promesa para siempre — y con ella todo
// el loop secuencial de runOnce() en index.js, sin posibilidad de reintento
// ni de seguir con las demas guias. req.setTimeout() + destroy() garantiza
// que siempre se resuelva o rechace en como maximo REQUEST_TIMEOUT_MS.
function httpRequest({ path, method = 'GET', headers = {}, body = null }) {
  const finalHeaders = {
    'User-Agent': UA,
    'Accept': 'application/json',
    'Authorization': API_AUTH,
    ...headers
  };
  return new Promise((resolve, reject) => {
    const req = https.request(
      { hostname: API_HOST, path, method, headers: finalHeaders, rejectUnauthorized: false },
      (res) => {
        const chunks = [];
        res.on('data', (c) => chunks.push(c));
        res.on('end', () => resolve({
          statusCode: res.statusCode,
          body: Buffer.concat(chunks).toString('utf8')
        }));
      }
    );
    req.setTimeout(REQUEST_TIMEOUT_MS, () => {
      req.destroy(new Error('Timeout tras ' + REQUEST_TIMEOUT_MS + 'ms sin respuesta (' + method + ' ' + path + ')'));
    });
    req.on('error', reject);
    if (body) req.write(body);
    req.end();
  });
}

function safeJson(text) {
  try { return JSON.parse(text); } catch { return null; }
}

// ── Normalizar fecha DD/MM/YYYY o DD/MM/YYYY HH:MM:SS → YYYY-MM-DD HH:MM:SS ──
function normDate(s) {
  if (!s) return '';
  s = String(s).trim();
  if (/^\d{4}-\d{2}-\d{2}/.test(s)) return s.replace('T', ' ').slice(0, 19);
  const m = s.match(/^(\d{2})\/(\d{2})\/(\d{4})(?:\s+(\d{2}:\d{2}(?::\d{2})?))?/);
  if (m) return m[3] + '-' + m[2] + '-' + m[1] + (m[4] ? ' ' + m[4] : '');
  return s;
}

// ── Normalizar número de guía para comparación ─────────────────────────────
// "T001-86916" → "T001-86916" (sin ceros a la izquierda en número)
// "T001-0086916" → "T001-86916"
// "T003-26212" → "T003-26212"
function normalizeGuia(raw) {
  if (!raw) return '';
  raw = String(raw).trim().toUpperCase();
  // Quitar prefijo "G " si viene del DOCUMENTOS_CLIENTE
  raw = raw.replace(/^G\s+/, '');
  // Formato LETRA(S)-SERIE-NUMERO: quitar ceros a la izquierda del número final
  const m = raw.match(/^([A-Z]+\d*)[-](\d+)$/);
  if (m) {
    const num = parseInt(m[2], 10);
    return m[1] + '-' + num;
  }
  // Fallback: devolver tal cual limpio
  return raw.replace(/^0+/, '') || raw;
}

// ── Parsear DOCUMENTOS_CLIENTE → lista de guías normalizadas ──────────────
// Ejemplo: "G EG07-0000774, G T001-0086916"
// Retorna: ["EG07-774", "T001-86916"]
function parseDocumentosCliente(str) {
  if (!str) return [];
  return str.split(',')
    .map(s => normalizeGuia(s.trim()))
    .filter(Boolean);
}

// ── Login institucional ────────────────────────────────────────────────────
async function login() {
  console.log('[CDS] Login institucional');
  const body = `RUC=${RUC}&USUARIO=${USUARIO}&PASSWORD=${PASSWORD}`;
  const r = await httpRequest({
    path: '/cargoweb/institucional/login',
    method: 'POST',
    headers: {
      'Content-Type': 'application/x-www-form-urlencoded',
      'Content-Length': Buffer.byteLength(body)
    },
    body
  });
  console.log('[CDS] Login -> HTTP ' + r.statusCode);
  if (r.statusCode !== 200) throw new Error('CDS login HTTP ' + r.statusCode + ': ' + r.body.slice(0, 200));
  const data = safeJson(r.body);
  if (!data || !data.respuesta || !data.respuesta.ok) {
    throw new Error('CDS login rechazado: ' + r.body.slice(0, 200));
  }
  console.log('[CDS] Login OK');
  return true;
}

// ── Consulta institucional masiva ──────────────────────────────────────────
// Devuelve todos los envíos en el rango de fechas.
// Parámetros descubiertos del portal real:
//   tipoBusqueda=CA, estadoDocumentos=0, output=CA, filtros=EMPTY
async function consultaInstitucional(fechaInicio, fechaFin) {
  const path = `/cargoweb/institucional/consulta/${USUARIO}/${RUC}/${fechaInicio}/${fechaFin}/CA/0/CA/EMPTY/EMPTY/EMPTY/EMPTY/EMPTY/EMPTY/EMPTY`;
  console.log('[CDS] consultaInstitucional ' + fechaInicio + ' → ' + fechaFin);
  const r = await httpRequest({ path });
  console.log('[CDS] consulta -> HTTP ' + r.statusCode + ' (' + r.body.length + 'b)');
  if (r.statusCode !== 200) {
    console.log('[CDS] consulta error body: ' + r.body.slice(0, 300));
    return [];
  }
  const d = safeJson(r.body);
  if (!d || !d.respuesta || !d.respuesta.ok) {
    console.log('[CDS] consulta respuesta no ok: ' + r.body.slice(0, 200));
    return [];
  }
  const list = Array.isArray(d.data) ? d.data : [];
  console.log('[CDS] consulta -> ' + list.length + ' envío(s)');
  return list;
}

// ── Fecha YYYYMMDD ─────────────────────────────────────────────────────────
function toYYYYMMDD(d) {
  return d.toISOString().slice(0, 10).replace(/-/g, '');
}

// ── Sesion compartida (login + consulta masiva UNA SOLA VEZ por corrida) ──
// La consulta masiva trae TODOS los envios del cliente en el rango (hasta
// ~600KB), no algo especifico de una guia. Pedirla de nuevo por cada guia
// (como hacia track() antes) significa volver a hacer login + descargar y
// parsear esos mismos cientos de envios una y otra vez — inutil y lento
// cuando se procesan muchas guias CDS en una misma corrida (ej. el backfill
// de ENTREGADOS). crearSesion() la resuelve una vez y se reusa para todas.
async function crearSesion() {
  await login();

  const today = new Date();
  const fechaFin = toYYYYMMDD(today);
  const fechaInicio = toYYYYMMDD(new Date(today - 120 * 24 * 60 * 60 * 1000));

  let envios = await consultaInstitucional(fechaInicio, fechaFin);

  if (!envios.length) {
    console.log('[CDS] Sin envíos en rango, intentando 180 días');
    const fechaInicio2 = toYYYYMMDD(new Date(today - 180 * 24 * 60 * 60 * 1000));
    envios = await consultaInstitucional(fechaInicio2, fechaFin);
  }

  return { envios };
}

// ── Función principal ──────────────────────────────────────────────────────
// `sesion` es opcional: si se pasa (ver crearSesion()), se reusa su lista de
// envios ya descargada en vez de volver a hacer login + consulta masiva.
// Si se omite, track() se comporta como antes (util para uso suelto, ej.
// tools/ o pruebas manuales).
async function track(colB, colD, sesion) {
  const result = {
    estado: '', ultimoMovimiento: '', fechaUltimoMovimiento: '',
    fechaEnvio: '', fechaEntrega: '', receptor: '',
    domicilioEntrega: '', tipoEntrega: '',
    guiaTransportista: '', cdocumento: '', resultadoBusqueda: ''
  };

  const rawB = String(colB || '').trim().toUpperCase();
  const rawD = String(colD || '').trim().toUpperCase();
  const guiaFlypack = rawB || rawD;

  console.log('[CDS] track(colB="' + rawB + '", colD="' + rawD + '")');
  if (!guiaFlypack) {
    result.resultadoBusqueda = 'SIN NUMERO DE GUIA';
    return result;
  }

  const guiaNorm = normalizeGuia(guiaFlypack);
  console.log('[CDS] Guía normalizada: "' + guiaNorm + '"');

  let envios;
  if (sesion) {
    envios = sesion.envios;
  } else {
    try {
      const propia = await crearSesion();
      envios = propia.envios;
    } catch (e) {
      console.log('[CDS] Login error: ' + e.message);
      result.resultadoBusqueda = 'LOGIN ERROR: ' + e.message;
      return result;
    }
  }

  if (!envios.length) {
    result.resultadoBusqueda = 'SIN ENVIOS EN SISTEMA';
    return result;
  }

  // Match: buscar el envío cuyo DOCUMENTOS_CLIENTE contiene la guía FlyPack
  let hit = null;
  for (const envio of envios) {
    const docs = parseDocumentosCliente(envio.DOCUMENTOS_CLIENTE);
    if (docs.includes(guiaNorm)) {
      hit = envio;
      console.log('[CDS] Match! CDS doc: ' + envio.TIPO_DOCUMENTO + '-' + envio.PREFIJO_DOCUMENTO + '-' + envio.NUMERO_DOCUMENTO);
      console.log('[CDS] DOCUMENTOS_CLIENTE: ' + envio.DOCUMENTOS_CLIENTE);
      break;
    }
  }

  if (!hit) {
    // Fallback: buscar parcialmente por número (sin prefijo de tipo)
    const numSolo = guiaNorm.replace(/^[A-Z]+\d*[-]/, '');
    console.log('[CDS] Sin match exacto, intentando match parcial por numero "' + numSolo + '"');
    for (const envio of envios) {
      const raw = String(envio.DOCUMENTOS_CLIENTE || '');
      if (raw.includes(numSolo)) {
        hit = envio;
        console.log('[CDS] Match parcial! DOCUMENTOS_CLIENTE: ' + raw);
        break;
      }
    }
  }

  if (!hit) {
    result.resultadoBusqueda = 'NO ENCONTRADO (guia="' + guiaFlypack + '", normalizada="' + guiaNorm + '")';
    return result;
  }

  // ── Mapear campos ──────────────────────────────────────────────────────
  // Guía CDS: TIPO_DOCUMENTO-PREFIJO_DOCUMENTO-NUMERO_DOCUMENTO
  result.guiaTransportista = hit.TIPO_DOCUMENTO + '-' + hit.PREFIJO_DOCUMENTO + '-' + hit.NUMERO_DOCUMENTO;
  result.cdocumento        = result.guiaTransportista;

  result.estado            = hit.DESCRIPCION_ESTADO || '';
  result.ultimoMovimiento  = hit.DESCRIPCION_ESTADO || '';
  result.fechaUltimoMovimiento = '';  // No viene en la consulta masiva

  result.fechaEnvio        = normDate(hit.FECHA_EMISION_DOCUMENTO);
  result.fechaEntrega      = normDate(hit.ENTREGA_FECHA);

  // NOMBRE_ENTREGA puede ser una URL (imagen de firma) — usar NOMBRE_DESTINATARIO como fallback
  const nombreEntrega = String(hit.NOMBRE_ENTREGA || '');
  result.receptor = (!nombreEntrega || nombreEntrega.startsWith('http'))
    ? (hit.NOMBRE_DESTINATARIO || '')
    : nombreEntrega;

  result.domicilioEntrega  = hit.AGENCIA_UBICACION || hit.DIRECCION_DESTINATARIO || '';
  result.tipoEntrega       = hit.TIPO_ENTREGA || '';

  result.resultadoBusqueda = 'OK';
  return result;
}

// ════════════════════════════════════════════════════════════════════════
//  MODO BULK — la consulta institucional YA es masiva (crearSesion trae
//  todos los envios del rango). Aqui solo se agrega el mapper al resumen
//  normalizado que consume index.js. CDS no tiene llamada de detalle: todo
//  viene en la consulta masiva.
// ════════════════════════════════════════════════════════════════════════

async function bulkList() {
  const sesion = await crearSesion();
  console.log('[CDS] Bulk: ' + sesion.envios.length + ' envios en el rango.');
  return { list: sesion.envios };
}

// Extrae la guia FlyPack de DOCUMENTOS_CLIENTE ("G EG07-0000774, G T001-0086916").
// Prefiere el token con formato FlyPack (T...); fallback al primero, y si no
// hay ninguno, al documento del propio courier.
function itemGuia(envio) {
  const docs = parseDocumentosCliente(envio.DOCUMENTOS_CLIENTE);
  const fly = docs.find(d => /^T\d{3,4}-\d+$/i.test(d));
  if (fly) return fly.toUpperCase();
  if (docs.length) return String(docs[0]).toUpperCase();
  return (envio.TIPO_DOCUMENTO + '-' + envio.PREFIJO_DOCUMENTO + '-' + envio.NUMERO_DOCUMENTO);
}

function itemToSummary(envio) {
  const guiaCds = envio.TIPO_DOCUMENTO + '-' + envio.PREFIJO_DOCUMENTO + '-' + envio.NUMERO_DOCUMENTO;
  // NOMBRE_ENTREGA puede ser una URL (imagen de firma) — fallback a NOMBRE_DESTINATARIO
  const nombreEntrega = String(envio.NOMBRE_ENTREGA || '');
  const receptor = (!nombreEntrega || nombreEntrega.startsWith('http'))
    ? (envio.NOMBRE_DESTINATARIO || '')
    : nombreEntrega;
  return {
    guia: itemGuia(envio),
    estado: String(envio.DESCRIPCION_ESTADO || '').trim(),
    fechaEnvio: normDate(envio.FECHA_EMISION_DOCUMENTO),
    fechaEntrega: normDate(envio.ENTREGA_FECHA),
    receptor: receptor,
    destinatario: String(envio.NOMBRE_DESTINATARIO || '').trim(),
    tipoEntrega: String(envio.TIPO_ENTREGA || '').trim(),
    domicilioEntrega: envio.AGENCIA_UBICACION || envio.DIRECCION_DESTINATARIO || '',
    origen: '',
    destino: envio.AGENCIA_UBICACION || '',
    guiaTransportista: guiaCds,
    cdocumento: guiaCds,
    ultimoMovimiento: String(envio.DESCRIPCION_ESTADO || '').trim(),
    fechaUltimoMovimiento: ''
  };
}

module.exports = { track, trackCds: track, crearSesion, bulkList, itemToSummary };
