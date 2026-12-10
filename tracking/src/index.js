// index.js — Orquestador + servidor HTTP en puerto 8080 (requerido por Cloud Run)
// Cloud Scheduler hace POST cada 2 horas para disparar la corrida
//
// FLUJO (modo bulk, por fuente — no por guia):
//   1. Se descarga TODO lo visible en cada courier (1 consulta masiva por
//      fuente por corrida; ya no se busca guia por guia).
//   2. Guias cuyo ultimo estado logueado ya es terminal (entregado /
//      finalizado) se saltan sin costo — su historial no cambia.
//   3. Si el estado actual es identico al ultimo logueado, no se escribe
//      fila (dedupe) — el log solo crece cuando algo cambio.
//   4. Guias nuevas (sin ningun registro previo) entran con tope
//      config.BACKFILL_BATCH_SIZE por corrida.
//   Los "NO ENCONTRADO" desaparecen: lo que el courier ya no muestra
//   simplemente no genera filas.
const http = require('http');
const config = require('../config');
const { readHoja2Rows, buildHoja2Index, getLogIndex, esEstadoTerminal, normEstado, appendLogRows } = require('./sheet');
const oltursa = require('./scrapers/oltursa');
const shalom = require('./scrapers/shalom');
const cds = require('./scrapers/cds');
const logc = require('./scrapers/log');   // LOG (QD=4 en Hoja2), desde 2026-12-04

const PORT = process.env.PORT || 8080;

function nowIsoLima() {
  // Timestamp ISO en hora de Lima (UTC-5)
  return new Date(Date.now() - 5 * 60 * 60 * 1000).toISOString().replace('T', ' ').slice(0, 19);
}

// 17 columnas en orden:
// 1 TIMESTAMP, 2 GUIA FLYPACK, 3 TRANSPORTISTA, 4 DESTINATARIO, 5 ORIGEN, 6 DESTINO,
// 7 ESTADO, 8 ULTIMO MOVIMIENTO, 9 FECHA ULTIMO MOVIMIENTO, 10 FECHA ENVIO,
// 11 FECHA ENTREGA, 12 RECEPTOR, 13 DOMICILIO ENTREGA, 14 TIPO ENTREGA,
// 15 GUIA TRANSPORTISTA, 16 CDOCUMENTO, 17 RESULTADO BUSQUEDA
// `hoja2` (fila de Hoja2 para esa guia) puede ser undefined: envios que el
// courier muestra pero que no estan registrados en Hoja2 se loguean igual,
// completando con los datos del propio courier.
function buildLogRow(guia, summary, hoja2, transportistaNombre) {
  hoja2 = hoja2 || {};
  return [
    nowIsoLima(),
    guia,
    transportistaNombre,
    hoja2.destinatario || summary.destinatario || summary.receptor || '',
    hoja2.remitente || summary.origen || '',
    hoja2.provincia || summary.destino || '',
    summary.estado || '',
    summary.ultimoMovimiento || '',
    summary.fechaUltimoMovimiento || '',
    summary.fechaEnvio || hoja2.fechaDespacho || '',
    summary.fechaEntrega || hoja2.fechaEntrega || '',
    summary.receptor || '',
    summary.domicilioEntrega || '',
    summary.tipoEntrega || '',
    summary.guiaTransportista || '',
    summary.cdocumento || '',
    'OK'
  ];
}

async function runOnce() {
  console.log('========== INICIO CORRIDA ' + nowIsoLima() + ' ==========');

  const logIndex = await getLogIndex();
  const parsedHoja2 = await readHoja2Rows();
  const hoja2Index = buildHoja2Index(parsedHoja2);

  // Indice doc de seguimiento (numero SHALOM) -> guia FlyPack de Hoja2.
  // El listado masivo de SHALOM identifica los envios por su numero interno
  // (ej. "91274160"); con esto se re-mapean a la guia FlyPack (T003-.....)
  // para que el log y el portal usen siempre la misma identidad.
  const docSegIndex = new Map();
  parsedHoja2.forEach(r => {
    if (r.docSeguimiento) docSegIndex.set(r.docSeguimiento, r.guiaB);
  });

  // Tope de guias NUEVAS (sin ningun registro previo) por corrida, global
  // entre las 3 fuentes. Las guias ya vistas y no terminales no tienen tope.
  const limiteNuevas = (config.BACKFILL_BATCH_SIZE === undefined || config.BACKFILL_BATCH_SIZE === null)
    ? 40
    : config.BACKFILL_BATCH_SIZE;
  let nuevasProcesadas = 0;

  // Se escribe a "Log de tracking" en lotes durante el recorrido (no solo al
  // final): si la corrida es larga y Cloud Run la corta a mitad de camino,
  // ya quedo grabado lo procesado hasta ese punto en vez de perderse todo.
  const FLUSH_EVERY = 20;
  let buffer = [];
  let totalProcesado = 0;
  const stats = {};

  async function flush() {
    if (!buffer.length) return;
    await appendLogRows(buffer);
    totalProcesado += buffer.length;
    buffer = [];
  }

  // Procesa un resumen normalizado de cualquier fuente. detailFn (opcional)
  // enriquece con la llamada de detalle — solo se invoca cuando ya se sabe
  // que hay algo nuevo que loguear (guia nueva o cambio de estado); es la
  // unica llamada por-guia que queda en todo el flujo.
  async function procesar(summary, transportistaNombre, detailFn) {
    const st = stats[transportistaNombre];
    const guia = String(summary.guia || '').trim().toUpperCase();
    if (!guia) { st.sinGuia++; return; }

    const previo = logIndex.get(guia);
    if (previo && previo.terminal) { st.terminales++; return; }

    // Dedupe con el estado del RESUMEN (pre-detalle): si es identico al
    // ultimo logueado, no hay novedad y se corta aqui sin llamada de detalle.
    const estadoResumen = normEstado(summary.estado);
    if (previo && estadoResumen && previo.ultimoEstado === estadoResumen) { st.sinCambio++; return; }

    if (!previo) {
      if (nuevasProcesadas >= limiteNuevas) { st.nuevasPospuestas++; return; }
      nuevasProcesadas++;
    }

    if (detailFn) {
      try { await detailFn(summary); }
      catch (e) { console.log('[RUN] Detalle fallo para ' + guia + ' (' + transportistaNombre + '): ' + e.message + ' — se loguea con datos del resumen.'); }
    }

    // Re-chequear dedupe con el estado refinado por el detalle: el resumen
    // puede diferir del ultimo logueado solo porque lo logueado vino del
    // detalle (mas granular). Si tras el detalle coinciden, no hay novedad.
    const estadoFinal = normEstado(summary.estado);
    if (previo && estadoFinal && previo.ultimoEstado === estadoFinal) { st.sinCambio++; return; }

    buffer.push(buildLogRow(guia, summary, hoja2Index.get(guia), transportistaNombre));
    st.logueadas++;

    // Actualizar el indice en memoria: si la misma guia vuelve a aparecer en
    // esta corrida (duplicados en el bulk), ya no re-loguea lo mismo.
    logIndex.set(guia, { ultimoEstado: estadoFinal, terminal: esEstadoTerminal(summary.estado) });

    if (buffer.length >= FLUSH_EVERY) {
      await flush();
      console.log('[RUN] Progreso: ' + totalProcesado + ' filas logueadas hasta ahora.');
    }
  }

  function statsVacias() {
    return { total: 0, terminales: 0, sinCambio: 0, nuevasPospuestas: 0, sinGuia: 0, logueadas: 0 };
  }

  // ── CDS ── (sin llamada de detalle: la consulta masiva trae todo)
  stats['CDS'] = statsVacias();
  try {
    const bulk = await cds.bulkList();
    stats['CDS'].total = bulk.list.length;
    for (const envio of bulk.list) {
      await procesar(cds.itemToSummary(envio), 'CDS', null);
    }
  } catch (e) {
    console.log('[RUN] CDS bulk fallo: ' + e.message + ' — se salta la fuente esta corrida.');
  }

  // ── LOG ── (tracking.log.com.pe; consulta masiva, sin detalle)
  stats['LOG'] = statsVacias();
  if (process.env.LOG_RUC && process.env.LOG_PASSWORD) {
    try {
      const bulk = await logc.bulkList();
      stats['LOG'].total = bulk.list.length;
      for (const envio of bulk.list) {
        for (const summary of logc.itemToSummaries(envio)) await procesar(summary, 'LOG', null);
      }
    } catch (e) {
      console.log('[RUN] LOG bulk fallo: ' + e.message + ' — se salta la fuente esta corrida.');
    }
  } else {
    console.log('[RUN] LOG: faltan LOG_RUC / LOG_PASSWORD — se salta la fuente.');
  }

  // ── OLTURSA ──
  stats['OLTURSA'] = statsVacias();
  try {
    const bulk = await oltursa.bulkList();
    stats['OLTURSA'].total = bulk.list.length;
    if (!bulk.list.length) console.log('[RUN] OLTURSA bulk devolvio 0 envios — revisar si la busqueda vacia dejo de funcionar.');
    for (const item of bulk.list) {
      await procesar(oltursa.itemToSummary(item), 'OLTURSA', s => oltursa.detailFields(bulk.token, s));
    }
  } catch (e) {
    console.log('[RUN] OLTURSA bulk fallo: ' + e.message + ' — se salta la fuente esta corrida.');
  }

  // ── SHALOM (hibrido) ──
  // El listado masivo de SHALOM SOLO muestra envios creados desde el portal
  // web; los entregados en agencia (la gran mayoria) no aparecen ahi pero SI
  // se encuentran buscandolos por numero. Por eso: (a) listado masivo para
  // los del portal, (b) busqueda por guia SOLO para las guias SHALOM de
  // Hoja2 que aun no son terminales — un conjunto chico y decreciente.
  stats['SHALOM'] = statsVacias();
  stats['SHALOM'].busquedasGuia = 0;
  stats['SHALOM'].noEncontradas = 0;
  try {
    const bulk = await shalom.bulkList();
    stats['SHALOM'].total = bulk.list.length;
    for (const item of bulk.list) {
      const summary = shalom.itemToSummary(item, bulk.terminales);
      // Re-mapear numero SHALOM -> guia FlyPack cuando Hoja2 la conoce
      const flyGuia = docSegIndex.get(summary.guia) || docSegIndex.get(summary.guiaTransportista);
      if (flyGuia) summary.guia = flyGuia;
      await procesar(summary, 'SHALOM', s => shalom.detailFields(bulk.session, s));
    }

    // (b) Guias SHALOM de Hoja2 no terminales — busqueda individual con la
    // misma sesion. Filtros para no quemar busquedas inutiles (comprobado
    // 2026-08-17: 200/200 busquedas fallidas eran guias de mayo-junio que
    // SHALOM ya purgo de su buscador, mas duplicados de Hoja2):
    //   - despacho dentro de la ventana de busqueda del endpoint (~6 meses)
    //   - el STATUS de Hoja2 no diga ya ENTREGADO/ANULADO (solo se usa como
    //     filtro de BUSQUEDA para ahorrar llamadas; el log y el portal se
    //     siguen alimentando unicamente de estados realmente scrapeados)
    //   - sin repetir la misma guia dos veces en una corrida
    const VENTANA_MS = 190 * 24 * 60 * 60 * 1000;
    const yaBuscadas = new Set();
    for (const row of parsedHoja2) {
      if (row.transportistaCodigo !== 2) continue;
      if (yaBuscadas.has(row.guiaB)) continue;
      const st = logIndex.get(row.guiaB);
      if (st && st.terminal) { continue; } // ya cerrada, nunca mas
      if (row.status.includes('ENTREGADO') || row.status.includes('ANULADO')) continue;
      const fd = Date.parse(row.fechaDespacho);
      if (!isNaN(fd) && (Date.now() - fd) > VENTANA_MS) continue; // fuera de ventana de busqueda

      yaBuscadas.add(row.guiaB);
      stats['SHALOM'].busquedasGuia++;
      let summary = null;
      try { summary = await shalom.searchGuia(bulk.session, bulk.terminales, row.guiaB, row.docSeguimiento); }
      catch (e) { console.log('[RUN] SHALOM searchGuia fallo para ' + row.guiaB + ': ' + e.message); }
      if (!summary) { stats['SHALOM'].noEncontradas++; continue; } // sin fila: no mas basura NO ENCONTRADO
      summary.guia = row.guiaB; // loguear bajo la guia FlyPack de Hoja2
      await procesar(summary, 'SHALOM', null); // detalle ya aplicado en searchGuia
    }
  } catch (e) {
    console.log('[RUN] SHALOM bulk fallo: ' + e.message + ' — se salta la fuente esta corrida.');
  }

  await flush();

  Object.keys(stats).forEach(k => {
    const s = stats[k];
    console.log('[RUN] ' + k + ': total=' + s.total + ' logueadas=' + s.logueadas
      + ' terminales(skip)=' + s.terminales + ' sinCambio(skip)=' + s.sinCambio
      + ' nuevasPospuestas=' + s.nuevasPospuestas + ' sinGuia=' + s.sinGuia
      + (s.busquedasGuia !== undefined ? ' busquedasGuia=' + s.busquedasGuia + ' noEncontradas=' + s.noEncontradas : ''));
  });
  console.log('[RUN] Total filas nuevas en log: ' + totalProcesado);
  console.log('========== FIN CORRIDA ' + nowIsoLima() + ' ==========');
  return { processed: totalProcesado, stats };
}

const server = http.createServer(async (req, res) => {
  if (req.method === 'GET' && req.url === '/healthz') {
    res.writeHead(200, { 'Content-Type': 'text/plain' });
    res.end('ok');
    return;
  }
  if (req.method === 'POST') {
    try {
      const result = await runOnce();
      res.writeHead(200, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ status: 'ok', ...result }));
    } catch (err) {
      console.log('[SERVER] Error en runOnce: ' + err.message);
      console.log(err.stack);
      res.writeHead(500, { 'Content-Type': 'application/json' });
      res.end(JSON.stringify({ status: 'error', message: err.message }));
    }
    return;
  }
  res.writeHead(200, { 'Content-Type': 'text/plain' });
  res.end('Tracking bot listening. POST para ejecutar.');
});

module.exports = { runOnce };

if (!process.env.RUN_ONCE) server.listen(PORT, () => {
  console.log('[SERVER] Tracking bot escuchando en puerto ' + PORT);
});
