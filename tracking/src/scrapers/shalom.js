// shalom.js — Scraper SHALOM via API HTTP directa
// Ultima actualizacion: 2026-05-05 22:45 UTC
// Flujo: GET /login (extrae _token) -> POST /login -> POST /search-os-empresarial -> POST /consult-history
// Busca primero con col D (numero numerico puro), fallback a col B
const https = require('https');
const { URLSearchParams } = require('url');

const BUILD_TS = '2026-05-05 22:45 UTC';
console.log('[SHALOM] >>> BUILD ' + BUILD_TS + ' <<<');

const HOST = 'cliente.shalom.pe';
const EMAIL = process.env.SHALOM_USUARIO || '';
const PASSWORD = process.env.SHALOM_PASSWORD || '';
const UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36';

const REQUEST_TIMEOUT_MS = 20000;

// Sin timeout, un request que el servidor deja colgado (conexion aceptada
// pero nunca responde) bloquea esta promesa para siempre — y con ella todo
// el loop secuencial de runOnce() en index.js, sin posibilidad de reintento
// ni de seguir con las demas guias. req.setTimeout() + destroy() garantiza
// que siempre se resuelva o rechace en como maximo REQUEST_TIMEOUT_MS.
function httpRequest({ path, method = 'GET', headers = {}, body = null, cookies = {} }) {
  const cookieHeader = Object.entries(cookies).map(([k, v]) => k + '=' + v).join('; ');
  const finalHeaders = {
    'User-Agent': UA,
    'Accept-Language': 'es-PE,es;q=0.9,en;q=0.8',
    ...headers
  };
  if (cookieHeader) finalHeaders['Cookie'] = cookieHeader;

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

function mergeCookies(jar, setCookieArr) {
  if (!setCookieArr) return jar;
  const arr = Array.isArray(setCookieArr) ? setCookieArr : [setCookieArr];
  for (const raw of arr) {
    const first = raw.split(';')[0];
    const eq = first.indexOf('=');
    if (eq > 0) jar[first.slice(0, eq).trim()] = first.slice(eq + 1).trim();
  }
  return jar;
}

function decodeCookie(v) { try { return decodeURIComponent(v); } catch { return v; } }

async function login() {
  console.log('[SHALOM] Login: GET /login');
  const r1 = await httpRequest({ path: '/login', method: 'GET', headers: { 'Accept': 'text/html,application/xhtml+xml' } });
  console.log('[SHALOM] GET /login -> ' + r1.statusCode);
  if (r1.statusCode !== 200) throw new Error('GET /login HTTP ' + r1.statusCode);

  const tokenMatch = r1.body.match(/name="_token"\s+value="([^"]+)"/);
  if (!tokenMatch) throw new Error('No se encontro _token en /login');
  const csrf = tokenMatch[1];
  console.log('[SHALOM] _token=' + csrf.slice(0, 12) + '...');

  let jar = mergeCookies({}, r1.headers['set-cookie']);
  console.log('[SHALOM] Cookies tras GET: ' + Object.keys(jar).join(', '));

  const form = new URLSearchParams({ _token: csrf, email: EMAIL, password: PASSWORD }).toString();
  const r2 = await httpRequest({
    path: '/login', method: 'POST',
    headers: {
      'Content-Type': 'application/x-www-form-urlencoded',
      'Content-Length': Buffer.byteLength(form),
      'Accept': 'text/html,application/xhtml+xml',
      'Origin': 'https://' + HOST,
      'Referer': 'https://' + HOST + '/login',
      'X-CSRF-TOKEN': csrf
    },
    body: form,
    cookies: jar
  });
  console.log('[SHALOM] POST /login -> ' + r2.statusCode);
  jar = mergeCookies(jar, r2.headers['set-cookie']);
  console.log('[SHALOM] Cookies tras POST: ' + Object.keys(jar).join(', '));

  if (r2.statusCode !== 302 && r2.statusCode !== 200) {
    console.log('[SHALOM] Body preview login: ' + r2.body.slice(0, 200));
    throw new Error('POST /login HTTP ' + r2.statusCode);
  }

  const xsrf = jar['XSRF-TOKEN'] ? decodeCookie(jar['XSRF-TOKEN']) : null;
  return { jar, csrf, xsrf };
}

// Carga la lista de terminales y devuelve un mapa { id -> nombre }
async function loadTerminales(session) {
  const headers = {
    'Accept': 'application/json, text/javascript, */*; q=0.01',
    'X-Requested-With': 'XMLHttpRequest',
    'X-CSRF-TOKEN': session.csrf,
    'Referer': 'https://' + HOST + '/empresarial'
  };
  if (session.xsrf) headers['X-XSRF-TOKEN'] = session.xsrf;
  try {
    const r = await httpRequest({ path: '/load-terminales', method: 'GET', headers, cookies: session.jar });
    if (r.statusCode !== 200) return {};
    const list = JSON.parse(r.body);
    const map = {};
    for (const t of list) map[t.ter_id] = t.ter_nombre;
    console.log('[SHALOM] Terminales cargados: ' + list.length);
    return map;
  } catch (e) {
    console.log('[SHALOM] Error cargando terminales: ' + e.message);
    return {};
  }
}

function fmtDate(d) { return d.toISOString().slice(0, 10); }

async function search(session, nroGuide, pageStart, pageLength) {
  const today = new Date();
  const start = new Date(); start.setMonth(today.getMonth() - 6);

  const payload = {
    nro_bag: '',
    nro_guide: String(nroGuide),
    type_guide: 'Electrónica',
    status_payment: '',
    status_service: '',
    delivery: '',
    collection_management: '',
    dateStart: fmtDate(start),
    dateEnd: fmtDate(today),
    start: pageStart != null ? pageStart : 0,
    length: pageLength != null ? pageLength : 10
  };
  const body = JSON.stringify(payload);

  console.log('[SHALOM] Search nro_guide="' + nroGuide + '" rango=' + payload.dateStart + '..' + payload.dateEnd + ' start=' + payload.start + ' length=' + payload.length);

  const headers = {
    'Content-Type': 'application/json',
    'Content-Length': Buffer.byteLength(body),
    'Accept': 'application/json, text/javascript, */*; q=0.01',
    'X-Requested-With': 'XMLHttpRequest',
    'X-CSRF-TOKEN': session.csrf,
    'Origin': 'https://' + HOST,
    'Referer': 'https://' + HOST + '/empresarial'
  };
  if (session.xsrf) headers['X-XSRF-TOKEN'] = session.xsrf;

  const r = await httpRequest({ path: '/search-os-empresarial', method: 'POST', headers, body, cookies: session.jar });
  console.log('[SHALOM] Search "' + nroGuide + '" -> HTTP ' + r.statusCode + ' (' + r.body.length + 'b)');

  if (r.statusCode !== 200) {
    console.log('[SHALOM] Body preview: ' + r.body.slice(0, 300));
    return null;
  }
  try { return JSON.parse(r.body); }
  catch (e) {
    console.log('[SHALOM] Search no es JSON: ' + r.body.slice(0, 300));
    return null;
  }
}

async function getHistory(session, idose) {
  const form = new URLSearchParams({ idose: String(idose) }).toString();
  const headers = {
    'Content-Type': 'application/x-www-form-urlencoded',
    'Content-Length': Buffer.byteLength(form),
    'Accept': 'application/json, text/javascript, */*; q=0.01',
    'X-Requested-With': 'XMLHttpRequest',
    'X-CSRF-TOKEN': session.csrf,
    'Origin': 'https://' + HOST,
    'Referer': 'https://' + HOST + '/empresarial'
  };
  if (session.xsrf) headers['X-XSRF-TOKEN'] = session.xsrf;

  const r = await httpRequest({ path: '/consult-history', method: 'POST', headers, body: form, cookies: session.jar });
  console.log('[SHALOM] History idose=' + idose + ' -> HTTP ' + r.statusCode);
  if (r.statusCode !== 200) return null;
  try { return JSON.parse(r.body); } catch { return null; }
}

// Parsea el HTML del historial de SHALOM
// Formato real: "ESTADO:<br><i...></i><span class="f-10">RECEPTOR</span><br><span class="f-10">FECHA</span>..."
// Puede haber multiples bloques de movimientos separados por el mismo patron
function parseHistorialHtml(html) {
  if (!html) return [];
  const movs = [];

  // Cada bloque empieza con "TEXTO EN MAYUSCULAS:" (el estado)
  // Dividimos el HTML en bloques por ese patron
  const blocks = html.split(/(?=(?:^|<br\s*\/?>)\s*[A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ\s]+:)/i).filter(s => s.trim());

  for (const block of blocks) {
    // Extraer estado: texto al inicio antes del primer ":"
    const statusMatch = block.match(/^\s*(?:<br\s*\/?>)?\s*([A-ZÁÉÍÓÚÑ][A-ZÁÉÍÓÚÑ\s]+):/i);
    if (!statusMatch) continue;
    const estado = statusMatch[1].trim();

    // Extraer todos los <span class="f-10">...</span>
    const spanRe = /<span[^>]*f-10[^>]*>([\s\S]*?)<\/span>/gi;
    const spans = [];
    let sm;
    while ((sm = spanRe.exec(block)) !== null) {
      const txt = sm[1].replace(/<[^>]+>/g, '').replace(/&nbsp;/g, ' ').replace(/\s+/g, ' ').trim();
      if (txt) spans.push(txt);
    }

    // El span que matchea fecha ISO/peruana es la fecha, el otro es el receptor
    const dateRe = /\d{4}-\d{2}-\d{2}|\d{2}\/\d{2}\/\d{4}/;
    const fecha    = spans.find(s => dateRe.test(s)) || '';
    const receptor = spans.find(s => !dateRe.test(s)) || '';

    movs.push({ estado, fecha, receptor, descripcion: estado });
  }

  return movs;
}

function pick(obj, ...keys) {
  for (const k of keys) if (obj && obj[k] != null && obj[k] !== '') return obj[k];
  return '';
}

// Normaliza un numero de guia para comparar (sin espacios/guiones, mayusculas)
function normGuia(raw) {
  return String(raw || '').trim().toUpperCase().replace(/[\s-]/g, '');
}

// Verifica que un item del resultado de busqueda corresponda de verdad al
// numero buscado (nro_cp / nroguiacliente son los campos que SHALOM usa como
// identificador de guia — son los mismos que se usan mas abajo para
// result.guiaTransportista). Si ninguno coincide, NO se acepta el item aunque
// la busqueda haya devuelto resultados — evita repetir con SHALOM el mismo bug
// que tenia OLTURSA (aceptar list[0] sin verificar y mezclar el receptor,
// direccion y estado de un envio ajeno bajo la guia equivocada).
function matchesGuia(item, num) {
  const target = normGuia(num);
  if (!target) return false;
  const campos = [item.nro_cp, item.nroguiacliente].map(normGuia).filter(Boolean);
  return campos.some(function(c) { return c === target || c.includes(target) || target.includes(c); });
}

// Funcion principal — invocar con (colB, colD) desde el orquestador
async function track(colB, colD) {
  const result = {
    estado: '', ultimoMovimiento: '', fechaUltimoMovimiento: '',
    fechaEnvio: '', fechaEntrega: '', receptor: '',
    domicilioEntrega: '', tipoEntrega: '',
    guiaTransportista: '', cdocumento: '', resultadoBusqueda: ''
  };

  // Col D: numero de seguimiento directo (puede ser vacio)
  const primary = String(colD || '').trim();

  // Col B: puede traer una o varias guias en cualquier formato:
  //   "T001-84943"  |  "T001-84943 / T001-85022"
  //   "T001-85212 /T001-85213 / T001-85214"  |  "T00185201 T00185204"
  // Extraemos todos los tokens que coincidan con el patron de guia FlyPack:
  //   [letra][3-4 digitos][guion opcional][4-6 digitos]  →  T001-85201, T003-25327, etc.
  const rawB    = String(colB || '').trim();
  const bGuides = rawB.match(/[A-Z]\d{3,4}[-\s]?\d{4,6}/gi) || [];

  // Candidatos sin duplicados: col D primero, luego cada guia de col B
  var seen = {};
  var candidates = [primary].concat(bGuides).filter(function(n) {
    n = (n || '').trim();
    if (!n || seen[n]) return false;
    seen[n] = true;
    return true;
  });

  console.log('[SHALOM] track(colB="' + rawB + '", colD="' + primary + '") — candidatos: ' + candidates.join(', '));

  let session;
  try { session = await login(); }
  catch (e) {
    console.log('[SHALOM] Login error: ' + e.message);
    result.resultadoBusqueda = 'LOGIN ERROR: ' + e.message;
    return result;
  }

  const terminales = await loadTerminales(session);

  let hit = null;
  let usedNumber = '';

  for (const num of candidates) {
    const res = await search(session, num);
    if (!res) continue;
    const list = Array.isArray(res) ? res
              : Array.isArray(res.data) ? res.data
              : Array.isArray(res.aaData) ? res.aaData
              : Array.isArray(res.results) ? res.results
              : null;
    if (list && list.length > 0) {
      const verificado = list.find(function(item) { return matchesGuia(item, num); });
      if (verificado) {
        hit = verificado;
        usedNumber = num;
        console.log('[SHALOM] Match verificado con "' + num + '" — ' + list.length + ' resultado(s) en la busqueda, 1 coincide de verdad');
        console.log('[SHALOM] Hit keys: ' + Object.keys(hit).join(', '));
        console.log('[SHALOM] Hit JSON: ' + JSON.stringify(hit).slice(0, 600));
        break;
      } else {
        console.log('[SHALOM] "' + num + '" devolvio ' + list.length + ' resultado(s) pero ninguno coincide (nro_cp/nroguiacliente) — se descarta para no mezclar envios de otro cliente.');
      }
    } else {
      console.log('[SHALOM] Sin resultados para "' + num + '". Top-level keys: ' + Object.keys(res).join(', '));
      console.log('[SHALOM] Raw body (500b): ' + JSON.stringify(res).slice(0, 500));
    }
  }

  if (!hit) {
    result.resultadoBusqueda = 'NO ENCONTRADO (D="' + primary + '", B="' + rawB + '")';
    return result;
  }

  // Campos confirmados con JSON real de /search-os-empresarial (2026-05-05)
  result.guiaTransportista = hit.nro_cp || hit.nroguiacliente || usedNumber;
  result.cdocumento        = String(hit.ose_id || '');           // ID interno, necesario para historial
  // Campo resumen del envio ("Entregado", "En tránsito", etc.) — igual que en
  // OLTURSA, puede quedarse atrasado respecto al historial de movimientos
  // real. Se guarda como respaldo, no como fuente principal de ESTADO.
  const estadoResumen      = hit.entrega || '';
  result.estado            = estadoResumen;
  result.fechaEnvio        = hit.envio || hit.fhcrea || '';      // "2026-04-27 13:31:00"
  result.fechaEntrega      = hit.fechaentrega || '';             // "2026-04-29 10:56:49"
  result.receptor          = hit.personaentrega || '';           // nombre de quien recibió
  result.tipoEntrega       = hit.tipo || '';                     // "OFICINA" / "DOMICILIO"
  // Resolver IDs de terminal a nombres reales via /load-terminales
  result.domicilioEntrega  = terminales[hit.destino] || String(hit.destino || '');

  if (result.cdocumento) {
    const hist = await getHistory(session, result.cdocumento);
    if (hist && hist.historial) {
      const movs = parseHistorialHtml(hist.historial);
      if (movs.length > 0) {
        const last = movs[movs.length - 1];
        result.ultimoMovimiento     = last.descripcion || last.estado;
        result.fechaUltimoMovimiento = last.fecha;
        // ESTADO se toma del ultimo movimiento (mas granular y actualizado
        // que el campo resumen) cuando esta disponible.
        result.estado = result.ultimoMovimiento || estadoResumen;
        if (!result.receptor) result.receptor = last.receptor; // nombre real de quien recibió
        // Fallback: si fechaEntrega no vino en el search, buscarla en historial
        if (!result.fechaEntrega) {
          const movEntrega = movs.find(m => (m.estado || '').toUpperCase().includes('ENTREGADO'));
          if (movEntrega) result.fechaEntrega = movEntrega.fecha;
        }
      }
    }
  }

  result.resultadoBusqueda = 'OK';
  return result;
}

// ════════════════════════════════════════════════════════════════════════
//  MODO BULK — extraccion masiva (1 login + listado paginado por corrida)
//  /search-os-empresarial es un endpoint estilo DataTables (start/length):
//  con nro_guide vacio devuelve TODOS los envios de la cuenta en el rango,
//  paginados. El modo antiguo hacia login + busqueda por CADA guia.
// ════════════════════════════════════════════════════════════════════════

const BULK_PAGE = 500;
const BULK_MAX_PAGES = 40; // tope de seguridad: 20.000 envios

function extractList(res) {
  if (!res) return null;
  return Array.isArray(res) ? res
       : Array.isArray(res.data) ? res.data
       : Array.isArray(res.aaData) ? res.aaData
       : Array.isArray(res.results) ? res.results
       : null;
}

async function bulkList() {
  const session = await login();
  const terminales = await loadTerminales(session);

  const all = [];
  const seenIds = {};
  for (let page = 0; page < BULK_MAX_PAGES; page++) {
    const res = await search(session, '', page * BULK_PAGE, BULK_PAGE);
    const list = extractList(res);
    if (!list || !list.length) break;

    // Si el servidor ignora la paginacion y repite lo mismo, detectarlo por
    // ose_id repetido y cortar en vez de loopear.
    let nuevos = 0;
    for (const item of list) {
      const id = String(item.ose_id || JSON.stringify(item).slice(0, 80));
      if (seenIds[id]) continue;
      seenIds[id] = true;
      all.push(item);
      nuevos++;
    }
    if (nuevos === 0) break;
    if (list.length < BULK_PAGE) break;
  }

  console.log('[SHALOM] Bulk: ' + all.length + ' envios en el rango.');
  return { session, terminales, list: all };
}

// Extrae la guia FlyPack de un item del bulk. nroguiacliente ("guia") es el
// numero que el cliente (FlyPack) le dio al envio; fallback nro_cp (numero
// del courier).
function itemGuia(item) {
  const candidatos = [item.guia, item.nroguiacliente, item.guiaremitente];
  for (const c of candidatos) {
    const s = String(c || '');
    const m = s.match(/[A-Z]\d{3,4}\s*-?\s*\d{4,6}/i);
    if (m) return m[0].toUpperCase().replace(/\s+/g, '');
  }
  for (const c of candidatos) {
    const s = String(c || '').trim();
    if (s) return s.toUpperCase().replace(/\s+/g, '');
  }
  return String(item.nro_cp || '').trim().toUpperCase();
}

// Convierte un item del bulk al resumen normalizado que consume index.js
// (mismos campos que ya usaba track(), confirmados con JSON real 2026-05-05).
function itemToSummary(item, terminales) {
  terminales = terminales || {};
  return {
    guia: itemGuia(item),
    estado: String(item.entrega || '').trim(),
    fechaEnvio: String(item.envio || item.fhcrea || '').trim(),
    fechaEntrega: String(item.fechaentrega || '').trim(),
    receptor: String(item.personaentrega || '').trim(),
    destinatario: String(item.destinatarionombre || item.ose_destinapersona || '').trim(),
    tipoEntrega: String(item.tipo || '').trim(),
    domicilioEntrega: terminales[item.destino] || String(item.destino || ''),
    origen: '',
    destino: terminales[item.destino] || String(item.destino || ''),
    guiaTransportista: String(item.nro_cp || item.nroguiacliente || '').trim(),
    cdocumento: String(item.ose_id || ''),
    ultimoMovimiento: '',
    fechaUltimoMovimiento: ''
  };
}

// Enriquecimiento con el historial de movimientos. Solo se llama para guias
// nuevas o con cambio de estado. Muta y devuelve summary.
async function detailFields(session, summary) {
  if (!summary.cdocumento) return summary;
  const hist = await getHistory(session, summary.cdocumento);
  if (hist && hist.historial) {
    const movs = parseHistorialHtml(hist.historial);
    if (movs.length > 0) {
      const last = movs[movs.length - 1];
      summary.ultimoMovimiento = last.descripcion || last.estado;
      summary.fechaUltimoMovimiento = last.fecha;
      summary.estado = summary.ultimoMovimiento || summary.estado;
      if (!summary.receptor) summary.receptor = last.receptor;
      if (!summary.fechaEntrega) {
        const movEntrega = movs.find(m => (m.estado || '').toUpperCase().includes('ENTREGADO'));
        if (movEntrega) summary.fechaEntrega = movEntrega.fecha;
      }
    }
  }
  return summary;
}

// Busqueda por guia REUTILIZANDO una sesion ya abierta (la del bulk).
// Necesaria porque el listado masivo de SHALOM solo muestra los envios
// creados desde el portal web; los envios entregados en agencia (la gran
// mayoria de FlyPack) NO aparecen en el listado pero SI se encuentran
// buscando por numero con type_guide "Electrónica" (confirmado en el portal
// real el 2026-08-17: nro 90721785 -> count=1 con Electrónica, count=0 con
// Remitente, e ignorado sin type_guide). Devuelve un summary normalizado
// (con historial aplicado) o null si ninguna candidata matchea.
async function searchGuia(session, terminales, colB, colD) {
  const primary = String(colD || '').trim();
  const rawB = String(colB || '').trim();
  const bGuides = rawB.match(/[A-Z]\d{3,4}[-\s]?\d{4,6}/gi) || [];

  const seen = {};
  const candidates = [primary].concat(bGuides).filter(function (n) {
    n = (n || '').trim();
    if (!n || seen[n]) return false;
    seen[n] = true;
    return true;
  });

  for (const num of candidates) {
    const res = await search(session, num); // type_guide Electrónica, length 10
    const list = extractList(res);
    if (!list || !list.length) continue;
    const hit = list.find(function (item) { return matchesGuia(item, num); });
    if (!hit) continue;
    const summary = itemToSummary(hit, terminales);
    await detailFields(session, summary);
    return summary;
  }
  return null;
}

module.exports = { track, search: track, trackShalom: track, bulkList, itemToSummary, detailFields, searchGuia };
