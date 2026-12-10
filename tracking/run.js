// run.js — una corrida y termina (GitHub Actions cada 2 horas, repositorio PÚBLICO). Reemplaza al servidor de Cloud Run.
// 10/12: en GitHub todo lo que imprimen el bot y los scrapers (guías, destinatarios, respuestas de los couriers) sale CIFRADO
// (AES-256-GCM, llave derivada del secreto AGENTE_PUENTE): leer con _tools/leer_log_agente.js. En claro solo van conteos.
// DRY_RUN=1: corre todo pero no escribe en "Log de tracking" (solo muestra cuantas filas escribiria).
process.env.RUN_ONCE = '1';
const crypto = require('crypto'), util = require('util');
const claro = console.log.bind(console), GH = process.env.GITHUB_ACTIONS === 'true', PUENTE = process.env.PUENTE || '';
if (PUENTE) claro('::add-mask::' + PUENTE);
const LKEY = PUENTE ? crypto.createHash('sha256').update(PUENTE + '|log').digest() : null;
const cifra = l => { const iv = crypto.randomBytes(12), c = crypto.createCipheriv('aes-256-gcm', LKEY, iv), ct = Buffer.concat([c.update(l, 'utf8'), c.final()]); return 'enc:' + Buffer.concat([iv, c.getAuthTag(), ct]).toString('base64'); };
let ocultas = 0;
const log = (...a) => { const l = new Date().toISOString() + ' ' + a.map(x => typeof x === 'string' ? x : util.inspect(x, { depth: 4 })).join(' ');
  if (LKEY) claro(cifra(l)); else if (GH) ocultas++; else claro(l); };
if (GH || LKEY) console.log = console.info = console.warn = console.error = console.debug = log;
process.on('uncaughtException', e => { log('excepcion ' + (e && e.stack)); claro('ERROR (detalle en el registro cifrado)'); process.exit(1); });
process.on('unhandledRejection', e => { log('rechazo ' + (e && e.stack)); });
const faltan = ['PUENTE_URL', 'PUENTE_TOKEN', 'OLTURSA_USUARIO', 'OLTURSA_PASSWORD', 'SHALOM_USUARIO', 'SHALOM_PASSWORD', 'CDS_USUARIO', 'CDS_PASSWORD', 'CDS_AUTH'].filter(k => !process.env[k]);
if (faltan.length) { claro('Faltan secretos del repositorio: ' + faltan.join(', ')); process.exit(1); }
if (GH && !LKEY) claro('Aviso: falta el secreto AGENTE_PUENTE; el detalle de la corrida no se mostrará.');
require('./src/index').runOnce()
  .then(r => { claro('OK ' + JSON.stringify({ filas: r.processed, prueba: !!process.env.DRY_RUN }) + (ocultas ? ' (' + ocultas + ' líneas ocultas)' : '')); process.exit(0); })
  .catch(e => { log('ERROR ' + e.message + '\n' + e.stack); claro('ERROR (detalle en el registro cifrado)'); process.exit(1); });
