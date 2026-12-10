// oltursa.js — Scraper OLTURSA via API HTTP directa
// Login: POST /connect-ws/auth/token -> JWT
// Tracking: POST /connect-ws/api/v1/company/tracking
// Detail:   GET  /connect-ws/api/v1/company/transaction/detail?cdocumento=...
// Busca primero con col B (guia de remision), fallback a col D
const https = require('https');

// Normaliza cualquier formato de fecha a ISO "YYYY-MM-DD HH:MM:SS"
// OLTURSA devuelve DD/MM/YYYY o DD/MM/YYYY HH:MM:SS (formato peruano)
function normDate(s) {
  if (!s) return '';
  s = String(s).trim();
  // Ya es ISO: "2026-06-04" o "2026-06-04T10:30:00" o "2026-06-04 10:30:00"
  if (/^\d{4}-\d{2}-\d{2}/.test(s)) return s.replace('T', ' ').slice(0, 19);
  // DD/MM/YYYY o DD/MM/YYYY HH:MM:SS  (formato peruano — OLTURSA)
  var m = s.match(/^(\d{2})\/(\d{2})\/(\d{4})(?:\s+(\d{2}:\d{2}(?::\d{2})?))?/);
  if (m) return m[3] + '-' + m[2] + '-' + m[1] + (m[4] ? ' ' + m[4] : '');
  return s;
}

const HOST = 'connect.oltursa.pe';
const USERNAME = process.env.OLTURSA_USUARIO || '';
const PASSWORD = process.env.OLTURSA_PASSWORD || '';
const CJURIDICA = 191943;
const UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36';

const REQUEST_TIMEOUT_MS = Number(process.env.OLTURSA_TIMEOUT_MS) || 90000;   // 2026-12: la descarga masiva tardaba >20 s

// Sin timeout, un request que el servidor deja colgado (conexion aceptada
// pero nunca responde) bloquea esta promesa para siempre — y con ella todo
// el loop secuencial de runOnce() en index.js, sin posibilidad de reintento
// ni de seguir con las demas guias. req.setTimeout() + destroy() garantiza
// que siempre se resuelva o rechace en como maximo REQUEST_TIMEOUT_MS.
function httpRequest({ path, method = 'GET', headers = {}, body = null }) {
  const finalHeaders = { 'User-Agent': UA, 'Accept': 'application/json', ...headers };
  return new Promise((resolve, reject) => {
    const req = https.request({
      hostname: HOST, path, method,
      headers: finalHeaders,
      rejectUnauthorized: false
    }, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => {
        resolve({
          statusCode: res.statusCode,
          headers: res.headers,
          body: Buffer.concat(chunks).toString('utf8')
        });
      });
    });
    req.setTimeout(REQUEST_TIMEOUT_MS, () => {
      req.destroy(new Error('Timeout tras ' + REQUEST_TIMEOUT_MS + 'ms sin respuesta (' + method + ' ' + path + ')'));
    });
    req.on('error', reject);
    if (body) req.write(body);
    req.end();
  });
}

async function login() {
  console.log('[OLTURSA] Login -> POST /connect-ws/auth/token');
  const body = JSON.stringify({ username: USERNAME, password: PASSWORD });
  const r = await httpRequest({
    path: '/connect-ws/auth/token',
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'Content-Length': Buffer.byteLength(body)
    },
    body
  });
  console.log('[OLTURSA] Login -> HTTP ' + r.statusCode);
  if (r.statusCode !== 200) throw new Error('Login HTTP ' + r.statusCode + ': ' + r.body.slice(0, 200));
  const data = JSON.parse(r.body);
  if (!data.token) throw new Error('Login sin token: ' + r.body.slice(0, 200));
  return data.token;
}

function fmtDateOltursa(d) {
  // Formato esperado por Oltursa — generalmente YYYY-MM-DD funciona
  return d.toISOString().slice(0, 10);
}

async function searchTracking(token, nroGuia) {
  const today = new Date();
  const start = new Date(); start.setMonth(today.getMonth() - 6);

  const payload = {
    cjuridica: CJURIDICA,
    fechaOrigen: fmtDateOltursa(start),
    fechaDestino: fmtDateOltursa(today),
    iataOrigen: 0,
    iataDestino: 0,
    nombres: String(nroGuia),
    pagina: 1,
    secuencia: '',
    serie: ''
  };
  const body = JSON.stringify(payload);

  console.log('[OLTURSA] Search nombres="' + nroGuia + '" rango=' + payload.fechaOrigen + '..' + payload.fechaDestino);
  const r = await httpRequest({
    path: '/connect-ws/api/v1/company/tracking',
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'Content-Length': Buffer.byteLength(body),
      'Authorization': 'Bearer ' + token
    },
    body
  });
  console.log('[OLTURSA] Search "' + nroGuia + '" -> HTTP ' + r.statusCode + ' (' + r.body.length + 'b)');
  if (r.statusCode !== 200) {
    console.log('[OLTURSA] Body preview: ' + r.body.slice(0, 300));
    return [];
  }
  let data;
  try { data = JSON.parse(r.body); }
  catch { return []; }
  // La respuesta puede ser array directo o {data: [...]}
  const list = Array.isArray(data) ? data
            : Array.isArray(data.data) ? data.data
            : Array.isArray(data.results) ? data.results
            : [];
  return list;
}

async function getDetail(token, cdocumento) {
  console.log('[OLTURSA] Detail cdocumento=' + cdocumento);
  const r = await httpRequest({
    path: '/connect-ws/api/v1/company/transaction/detail?cdocumento=' + encodeURIComponent(cdocumento),
    method: 'GET',
    headers: { 'Authorization': 'Bearer ' + token }
  });
  console.log('[OLTURSA] Detail -> HTTP ' + r.statusCode);
  if (r.statusCode !== 200) return null;
  try { return JSON.parse(r.body); } catch { return null; }
}

function pick(obj, ...keys) {
  for (const k of keys) if (obj && obj[k] != null && obj[k] !== '') return obj[k];
  return '';
}

// Quita todos los espacios antes de comparar — confirmado en el portal real
// que el campo "anexos" puede venir como "T001 -86755" (con espacio entre la
// serie y el numero), mientras que la guia FlyPack se busca como "T001-86755"
// (sin espacio). Sin esta normalizacion, ".includes()" nunca hace match aunque
// la guia si exista en el resultado.
function normSinEspacios(s) {
  return String(s || '').toLowerCase().replace(/\s+/g, '');
}

function findByAnexo(list, guia) {
  if (!list || !list.length) return null;
  const target = normSinEspacios(guia);
  for (const item of list) {
    const anexos = item.anexos || item.anexo || '';
    if (normSinEspacios(anexos).includes(target)) return item;
    // Fallback por otros campos comunes
    for (const k of ['serie', 'numero', 'guia', 'documento']) {
      if (item[k] && normSinEspacios(item[k]).includes(target)) return item;
    }
  }
  // Antes se hacia "return list[0]" como ultimo recurso: eso hacia que, cuando
  // la busqueda por "nombres" en OLTURSA devolvia resultados que no contenian
  // realmente la guia buscada, se aceptara CUALQUIER envio de la lista como si
  // fuera el correcto — mezclando receptor/domicilio/cdocumento de un envio
  // totalmente distinto bajo la guia FlyPack equivocada (esto es lo que causaba
  // que guias como T001-85867 mostraran destinatarios y direcciones de otros
  // clientes con el tiempo). Si ningun campo coincide de verdad, es mas seguro
  // reportar "no encontrado" que devolver un match falso.
  return null;
}

async function track(colB, colD) {
  const result = {
    estado: '', ultimoMovimiento: '', fechaUltimoMovimiento: '',
    fechaEnvio: '', fechaEntrega: '', receptor: '',
    domicilioEntrega: '', tipoEntrega: '',
    guiaTransportista: '', cdocumento: '', resultadoBusqueda: ''
  };

  const primary = String(colB || '').trim();   // OLTURSA usa col B primero
  const fallback = String(colD || '').trim();  // fallback a col D

  // Col B puede traer varias guias juntas en un mismo texto, igual que le
  // pasa a SHALOM ("T001-86138 / T001-86171"). Antes esto se mandaba tal cual
  // a searchTracking() y casi nunca matcheaba nada real en OLTURSA. Ahora se
  // extraen los tokens individuales con el mismo patron que usa shalom.js y
  // se prueba cada uno por separado.
  const bTokens = primary.match(/[A-Z]\d{3,4}[-\s]?\d{4,6}/gi) || [];

  var seenNum = {};
  var candidates = (bTokens.length ? bTokens : [primary]).concat([fallback]).filter(function(n) {
    n = (n || '').trim();
    if (!n || seenNum[n]) return false;
    seenNum[n] = true;
    return true;
  });

  console.log('[OLTURSA] track(colB="' + primary + '", colD="' + fallback + '") — candidatos: ' + candidates.join(', '));

  let token;
  try { token = await login(); }
  catch (e) {
    console.log('[OLTURSA] Login error: ' + e.message);
    result.resultadoBusqueda = 'LOGIN ERROR: ' + e.message;
    return result;
  }

  let hit = null;
  let usedNumber = '';
  for (const num of candidates) {
    const list = await searchTracking(token, num);
    if (list.length > 0) {
      const match = findByAnexo(list, num);
      if (match) {
        hit = match;
        usedNumber = num;
        console.log('[OLTURSA] Match con "' + num + '" — ' + list.length + ' resultado(s). Hit keys: ' + Object.keys(match).join(', '));
        console.log('[OLTURSA] Hit JSON (fechas): ' + JSON.stringify(hit).slice(0, 800));
        break;
      } else {
        console.log('[OLTURSA] "' + num + '" devolvio ' + list.length + ' resultado(s) pero ninguno coincide (anexos/serie/numero/documento) — se descarta.');
      }
    } else {
      console.log('[OLTURSA] Sin resultados para "' + num + '"');
    }
  }

  if (!hit) {
    result.resultadoBusqueda = 'NO ENCONTRADO (B="' + primary + '", D="' + fallback + '")';
    return result;
  }

  result.guiaTransportista = usedNumber;
  result.cdocumento = pick(hit, 'cdocumento', 'idDocumento', 'id');
  // Campo resumen del documento — puede quedarse atrasado respecto al
  // historial de movimientos real (visto en T003-25787: este campo se quedo
  // fijo en "RECEPCION EN OFICINA" por mas de 30 horas mientras el historial
  // de movimientos ya mostraba "ENTREGADO EN DOMICILIO" con fecha de entrega
  // incluida). Se guarda como respaldo, no como fuente principal de ESTADO.
  const estadoResumenDocumento = pick(hit, 'estado', 'estatus', 'situacion', 'desestado');
  result.estado = estadoResumenDocumento;
  result.fechaEnvio = normDate(pick(hit, 'emision', 'fechaEmision', 'fecha', 'fechaEnvio', 'fechaOrigen'));

  if (result.cdocumento) {
    const detail = await getDetail(token, result.cdocumento);
    if (detail) {
      const movs = detail.movements || detail.movimientos || [];
      if (movs.length > 0) {
        const last = movs[movs.length - 1];
        result.ultimoMovimiento = pick(last, 'descripcion', 'detalle', 'estado', 'movimiento');
        result.fechaUltimoMovimiento = normDate(pick(last, 'fecha', 'fechaMovimiento', 'fechaHora'));
        // ESTADO se toma del ultimo movimiento (mas granular y actualizado
        // que el campo resumen del documento) cuando esta disponible.
        result.estado = result.ultimoMovimiento || estadoResumenDocumento;
        // Buscar movimiento de entrega para poblar fechaEntrega
        const movEntrega = movs.find(m => {
          const desc = (pick(m, 'descripcion', 'detalle', 'estado', 'movimiento') || '').toUpperCase();
          return desc.includes('ENTREGADO');
        });
        if (movEntrega) {
          result.fechaEntrega = normDate(pick(movEntrega, 'fecha', 'fechaMovimiento', 'fechaHora'));
        }
      }
      const customers = detail.custormes || detail.customers || [];
      const consig = customers.find(c => (c.tipo || c.rol || '').toLowerCase().includes('consig')) || customers[0];
      if (consig) result.receptor = pick(consig, 'nombre', 'nombres', 'razonSocial', 'cliente');

      const doc = detail.document || detail.documento || {};
      result.domicilioEntrega = pick(doc, 'domicilio', 'direccion', 'direccionDestino');
      result.tipoEntrega = pick(doc, 'tipoEntrega', 'tipoServicio', 'modalidad');
      if (!result.fechaEntrega) result.fechaEntrega = normDate(pick(doc, 'fechaEntrega', 'fechaEntregado'));
    }
  }

  result.resultadoBusqueda = 'OK';
  return result;
}

// ════════════════════════════════════════════════════════════════════════
//  MODO BULK — extraccion masiva (1 login + 1 busqueda por corrida)
//  La API de tracking de OLTURSA devuelve practicamente TODO el catalogo del
//  rango de fechas aunque se busque una guia especifica (confirmado en logs:
//  buscar "T001-83438" devolvio 1080 resultados / 280KB). El modo antiguo
//  repetia esa descarga completa UNA VEZ POR GUIA. En modo bulk se descarga
//  una sola vez con busqueda vacia y se matchea todo client-side.
// ════════════════════════════════════════════════════════════════════════

async function bulkList() {
  const token = await login();
  const list = await searchTracking(token, '');
  console.log('[OLTURSA] Bulk: ' + list.length + ' envios en el rango.');
  return { token, list };
}

// Extrae la guia FlyPack de un item del bulk (campo "anexos", que puede venir
// con espacios raros tipo "T001 -86755"). Fallback: el numero de documento
// del propio courier.
function itemGuia(item) {
  const anexos = String(item.anexos || item.anexo || '');
  const m = anexos.match(/[A-Z]\d{3,4}\s*-?\s*\d{4,6}/i);
  if (m) return m[0].toUpperCase().replace(/\s+/g, '');
  const doc = String(item.documento || '').trim();
  return doc ? doc.replace(/\s+/g, '') : '';
}

// Convierte un item del bulk al resumen normalizado que consume index.js
function itemToSummary(item) {
  return {
    guia: itemGuia(item),
    estado: String(item.estado || item.estatus || item.situacion || item.desestado || '').trim(),
    fechaEnvio: normDate(pick(item, 'emision', 'fechaEmision', 'fecha', 'fechaEnvio', 'fechaOrigen')),
    fechaEntrega: '',
    receptor: '',
    destinatario: '',            // "consignado" viene como FLYPACK, no sirve
    tipoEntrega: '',
    domicilioEntrega: '',
    origen: String(item.origen || '').trim(),
    destino: String(item.destino || '').trim(),
    guiaTransportista: itemGuia(item),
    cdocumento: String(pick(item, 'cdocumento', 'idDocumento', 'id') || ''),
    ultimoMovimiento: '',
    fechaUltimoMovimiento: ''
  };
}

// Enriquecimiento con el detalle (historial de movimientos, receptor,
// domicilio). Solo se llama para guias nuevas o con cambio de estado — es la
// unica llamada por-guia que queda en el modo bulk. Muta y devuelve summary.
async function detailFields(token, summary) {
  if (!summary.cdocumento) return summary;
  const detail = await getDetail(token, summary.cdocumento);
  if (!detail) return summary;

  const movs = detail.movements || detail.movimientos || [];
  if (movs.length > 0) {
    const last = movs[movs.length - 1];
    summary.ultimoMovimiento = pick(last, 'descripcion', 'detalle', 'estado', 'movimiento');
    summary.fechaUltimoMovimiento = normDate(pick(last, 'fecha', 'fechaMovimiento', 'fechaHora'));
    // ESTADO: el ultimo movimiento es mas granular/actualizado que el campo
    // resumen del documento (mismo criterio que track()).
    summary.estado = summary.ultimoMovimiento || summary.estado;
    const movEntrega = movs.find(m => {
      const desc = (pick(m, 'descripcion', 'detalle', 'estado', 'movimiento') || '').toUpperCase();
      return desc.includes('ENTREGADO');
    });
    if (movEntrega) summary.fechaEntrega = normDate(pick(movEntrega, 'fecha', 'fechaMovimiento', 'fechaHora'));
  }

  const customers = detail.custormes || detail.customers || [];
  const consig = customers.find(c => (c.tipo || c.rol || '').toLowerCase().includes('consig')) || customers[0];
  if (consig) summary.receptor = pick(consig, 'nombre', 'nombres', 'razonSocial', 'cliente');

  const doc = detail.document || detail.documento || {};
  summary.domicilioEntrega = pick(doc, 'domicilio', 'direccion', 'direccionDestino');
  summary.tipoEntrega = pick(doc, 'tipoEntrega', 'tipoServicio', 'modalidad');
  if (!summary.fechaEntrega) summary.fechaEntrega = normDate(pick(doc, 'fechaEntrega', 'fechaEntregado'));

  return summary;
}

module.exports = { track, search: track, trackOltursa: track, bulkList, itemToSummary, detailFields };
