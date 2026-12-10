// log.js — Scraper LOG (tracking.log.com.pe), transportista QD=4 en Hoja2 (desde 2026-11-23)
// Portal Laravel: login con RUC + clave (formulario con _token y cookies), luego
// la tabla «Zona de clientes» se llena con POST /tracking/data (DataTables, serverSide).
// Una sola descarga masiva por corrida (ventana de fechas de recojo). Sin llamada de detalle.
// Credenciales: LOG_RUC y LOG_PASSWORD (secretos de GitHub Actions).

const BASE = 'https://tracking.log.com.pe';
const RUC = process.env.LOG_RUC || '';
const PASSWORD = process.env.LOG_PASSWORD || '';
const DIAS = Number(process.env.LOG_DIAS) || 120;   // ventana de fechas de recojo
const TIMEOUT_MS = 60000;

console.log('[LOG] >>> BUILD 2026-12-04 <<<');

// Cookie jar mínimo (la sesión de Laravel viaja en cookies)
function nuevaSesion() {
  const jar = {};
  async function pedir(ruta, opts = {}) {
    const headers = Object.assign({
      'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36',
      'Accept': opts.json ? 'application/json, text/javascript, */*; q=0.01' : 'text/html,application/xhtml+xml',
      'Cookie': Object.entries(jar).map(([k, v]) => k + '=' + v).join('; ')
    }, opts.headers || {});
    const ctrl = new AbortController();
    const t = setTimeout(() => ctrl.abort(), TIMEOUT_MS);
    let r;
    try { r = await fetch(BASE + ruta, { method: opts.method || 'GET', headers, body: opts.body, redirect: 'manual', signal: ctrl.signal }); }
    finally { clearTimeout(t); }
    const sc = typeof r.headers.getSetCookie === 'function' ? r.headers.getSetCookie() : [];
    sc.forEach(c => { const p = c.split(';')[0]; const i = p.indexOf('='); if (i > 0) jar[p.slice(0, i).trim()] = p.slice(i + 1).trim(); });
    return r;
  }
  return { pedir, jar };
}

function tokenDe(html) {
  return (html.match(/name="_token"\s+value="([^"]+)"/) || html.match(/_token\s*=\s*'([^']+)'/) || html.match(/name="csrf-token"\s+content="([^"]+)"/) || [])[1] || '';
}

async function login() {
  if (!RUC || !PASSWORD) throw new Error('Faltan LOG_RUC / LOG_PASSWORD');
  const s = nuevaSesion();
  const r1 = await s.pedir('/login');
  const t1 = tokenDe(await r1.text());
  if (!t1) throw new Error('No se encontró el _token del login (GET /login ' + r1.status + ')');
  const r2 = await s.pedir('/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded', 'Origin': BASE, 'Referer': BASE + '/login' },
    body: new URLSearchParams({ _token: t1, ruc: RUC, password: PASSWORD }).toString()
  });
  const loc = r2.headers.get('location') || '';
  console.log('[LOG] POST /login -> ' + r2.status + (loc ? ' -> ' + loc.replace(BASE, '') : ''));
  if (r2.status !== 302 || /\/login/.test(loc)) throw new Error('Login rechazado (revisar LOG_RUC / LOG_PASSWORD)');
  const r3 = await s.pedir('/tracking');
  const h3 = await r3.text();
  const t3 = tokenDe(h3);
  if (r3.status !== 200 || !t3) throw new Error('No se pudo abrir /tracking tras el login (' + r3.status + ')');
  return { s, token: t3 };
}

function ymd(d) { return d.toISOString().slice(0, 10); }

// Descarga todos los envíos con fecha de recojo en la ventana
async function bulkList() {
  const { s, token } = await login();
  const hoy = new Date(Date.now() - 5 * 3600 * 1000);
  const desde = new Date(hoy.getTime() - DIAS * 86400000);
  const list = [];
  const LARGO = 500;
  for (let start = 0, vuelta = 0; vuelta < 40; vuelta++) {
    const body = new URLSearchParams({
      _token: token, draw: String(vuelta + 1), start: String(start), length: String(LARGO),
      fecha_inicio: ymd(desde), fecha_fin: ymd(hoy), gret: '', grr: '', nropedido: '', destinatario: '',
      'order[0][column]': '1', 'order[0][dir]': 'desc', 'columns[1][data]': 'fecharecojo'
    }).toString();
    const r = await s.pedir('/tracking/data', {
      method: 'POST', json: true, body,
      headers: { 'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8', 'X-Requested-With': 'XMLHttpRequest', 'X-CSRF-TOKEN': token, 'Referer': BASE + '/tracking' }
    });
    if (r.status !== 200) throw new Error('POST /tracking/data -> ' + r.status);
    const j = await r.json();
    const filas = j.data || [];
    list.push(...filas);
    start += filas.length;
    if (!filas.length || start >= Number(j.recordsFiltered || 0)) break;
  }
  console.log('[LOG] Envíos descargados: ' + list.length + ' (recojo ' + ymd(desde) + '..' + ymd(hoy) + ')');
  return { list };
}

const limpio = v => String(v == null ? '' : v).replace(/\s+/g, ' ').trim();
const fecha = v => { v = limpio(v); return v ? v.replace(/\.\d+$/, '').replace(/ 00:00:00$/, '') : ''; };

// Estado con las palabras que usa el portal de clientes (clasificarEstado):
// ENTREGADO → entregado · TRANSITO → en tránsito · EMITIDO → emitido.
function estadoDe(it) {
  const st = limpio(it.status).toUpperCase();
  const conEntrega = !!limpio(it.fechaentrega);
  if (st === 'ENTREGADO') return 'ENTREGADO';
  if (st.includes('RETOR')) return conEntrega ? 'ENTREGADO - CON RETORNO DOC' : 'EN TRANSITO - RETORNO DOC';
  if (st === 'EN RUTA') return 'EN TRANSITO - EN RUTA';
  if (st === 'PLANIFICADO' || st === 'ASIGNADO') return 'EMITIDO - ' + st;
  return st || '';
}

// Un envío de LOG → resumen normalizado (uno por guía si la GRR trae varias)
function itemToSummaries(it) {
  const guias = limpio(it.grr).toUpperCase().split(/\s*[\/,;]\s*/).filter(Boolean);
  const base = {
    estado: estadoDe(it),
    ultimoMovimiento: limpio(it.status).toUpperCase() + (limpio(it.observacionentrega) ? ' - ' + limpio(it.observacionentrega) : ''),
    fechaUltimoMovimiento: fecha(it.fechaentrega) || fecha(it.fechadespacho) || fecha(it.fecharecojo),
    fechaEnvio: fecha(it.fechadespacho) || fecha(it.fecharecojo),
    fechaEntrega: fecha(it.fechaentrega),
    destinatario: limpio(it.destinatario),
    receptor: '',
    origen: limpio(it.origen),
    destino: limpio(it.prov_destino) || limpio(it.destino),
    domicilioEntrega: [limpio(it.destino), limpio(it.dep_destino)].filter(Boolean).join(', '),
    tipoEntrega: '',
    guiaTransportista: limpio(it.gret),
    cdocumento: limpio(it.nropedido)
  };
  return guias.map(g => Object.assign({ guia: g.replace(/\s+/g, '') }, base));
}

module.exports = { bulkList, itemToSummaries, estadoDe };
