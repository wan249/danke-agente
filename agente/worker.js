// 06/12 (Wan): trabajador del Agente WhatsApp en la Mac. Pide tareas al panel cada pocos segundos y las resuelve con Claude Code
// (suscripción de Wan, sin clave de API). Herramientas = solo las del agente (mcp.js); las de Claude Code van apagadas.
// Se instala como servicio de launchd (com.danke.agente-mac). Log: agente_mac/worker.log
const fs = require('fs'), path = require('path'), os = require('os'), { spawn } = require('child_process');
const DIR = __dirname, URL = 'https://danke-control.vercel.app/api/bt', VERSION = '1.2';
// 06/12: en la nube (GitHub Actions) el token llega por la variable AGENTE_TOKEN y Claude usa CLAUDE_CODE_OAUTH_TOKEN; se apaga tras AGENTE_SALIR_SEG sin tareas.
const NUBE = !!process.env.AGENTE_TOKEN, SALIR = Number(process.env.AGENTE_SALIR_SEG) || 0, MAXSEG = Number(process.env.AGENTE_MAX_SEG) || 0;
// Token: token.txt junto a este archivo (instalador) o, en la Mac de desarrollo, migracion_962/_privado/agente_mac_token.txt
const leerTok = () => { if (process.env.AGENTE_TOKEN) return process.env.AGENTE_TOKEN.trim(); for (const f of [path.join(DIR, 'token.txt'), path.join(DIR, '..', 'migracion_962', '_privado', 'agente_mac_token.txt')]) { try { const t = fs.readFileSync(f, 'utf8').trim(); if (t) return t; } catch (e) {} } throw new Error('Falta token.txt'); };
const TOKEN = leerTok();
const WIN = process.platform === 'win32';
function buscarClaude() { if (process.env.CLAUDE_BIN) return process.env.CLAUDE_BIN;
  const c = WIN ? [path.join(os.homedir(), '.local', 'bin', 'claude.exe'), path.join(process.env.APPDATA || '', 'npm', 'claude.cmd')] : [path.join(os.homedir(), '.local', 'bin', 'claude'), '/opt/homebrew/bin/claude', '/usr/local/bin/claude', '/usr/bin/claude'];
  for (const f of c) { try { fs.accessSync(f); return f; } catch (e) {} } return WIN ? 'claude.cmd' : 'claude'; }
const CLAUDE = buscarClaude();
const lanzar = (args, opc) => spawn(CLAUDE, args, Object.assign({ shell: WIN && /\.cmd$/i.test(CLAUDE) }, opc));
const RUN = path.join(os.homedir(), '.danke-agente'); fs.mkdirSync(RUN, { recursive: true });   // carpeta vacía: sin CLAUDE.md ni memoria del proyecto
// 10/12: en la nube (repositorio público) cada línea del registro sale CIFRADA (AES-256-GCM) con una llave derivada de la llave puente (secreto del repo).
// Solo quien tiene esa llave (el panel / Wan) puede leerlas: ver _tools/leer_log_agente.js.
const crypto = require('crypto'), LKEY = process.env.PUENTE ? crypto.createHash('sha256').update(process.env.PUENTE + '|log').digest() : null;
const cifra = l => { const iv = crypto.randomBytes(12), c = crypto.createCipheriv('aes-256-gcm', LKEY, iv), ct = Buffer.concat([c.update(l, 'utf8'), c.final()]); return 'enc:' + Buffer.concat([iv, c.getAuthTag(), ct]).toString('base64'); };
const log = (...a) => { const l = new Date().toISOString() + ' ' + a.join(' '); if (NUBE) console.log(LKEY ? cifra(l) : '(registro oculto: falta la llave)'); else fs.appendFileSync(path.join(DIR, 'worker.log'), l + '\n'); };
if (NUBE) { process.on('uncaughtException', e => { log('excepcion', e && e.message); process.exit(1); }); process.on('unhandledRejection', e => { log('rechazo', e && e.message); }); }
const sleep = ms => new Promise(r => setTimeout(r, ms));
async function panel(b) { const r = await fetch(URL, { method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: AbortSignal.timeout(60e3),
  body: JSON.stringify(Object.assign({ op: 'agente_mac', mac_token: TOKEN, equipo: process.env.AGENTE_EQUIPO || os.hostname(), version: VERSION }, b)) }); return r.json(); }

// sin variables de la app de escritorio de Claude (si quedan, Claude Code intenta usar su sesión y falla)
const limpio = () => Object.fromEntries(Object.entries(process.env).filter(([k]) => k === 'CLAUDE_CODE_OAUTH_TOKEN' || !/^(ANTHROPIC_|CLAUDE)/.test(k)));
function correr(t) { return new Promise(res => {
  const tools = path.join(RUN, 'tools.json'), cfgF = path.join(RUN, 'mcp.json');
  fs.writeFileSync(tools, JSON.stringify(t.herramientas));
  fs.writeFileSync(cfgF, JSON.stringify({ mcpServers: { danke: { command: process.execPath, args: [path.join(DIR, 'mcp.js')], env: { AG_TAREA: String(t.id), AG_URL: URL, AG_TOKEN: TOKEN, AG_TOOLS: tools } } } }));
  const permitidas = t.herramientas.map(h => 'mcp__danke__' + h.name).join(',');
  const args = ['-p', t.prompt, '--system-prompt', t.sistema, '--model', t.modelo, '--tools', '', '--mcp-config', cfgF, '--strict-mcp-config',
    '--allowedTools', permitidas, '--output-format', 'json', '--max-turns', '12', '--no-session-persistence'];
  const t0 = Date.now(), p = lanzar(args, { cwd: RUN, env: limpio() });
  let so = '', se = ''; p.stdout.on('data', d => { so += d; }); p.stderr.on('data', d => { se += d; });
  const k = setTimeout(() => { p.kill('SIGTERM'); }, 150e3);
  p.on('close', code => { clearTimeout(k); let j = null; try { j = JSON.parse(so); } catch (e) {}
    if (!j || j.is_error) return res({ error: ((j && (j.result || j.subtype)) || se || so || ('salió con código ' + code)).toString().slice(0, 300), ms: Date.now() - t0 });
    const u = j.usage || {}; res({ respuesta: String(j.result || '').trim(), costo: j.total_cost_usd || 0, tin: u.input_tokens || 0, tout: u.output_tokens || 0, tcache: u.cache_read_input_tokens || 0, ms: Date.now() - t0 }); }); }); }

// Antes de pedir tareas se comprueba que Claude Code tenga sesión (si no, la Mac no da señal y el panel usa el respaldo o no responde).
let SANA = 0;
function salud() { return new Promise(res => { const p = lanzar(['-p', 'Responde solo: ok', '--model', 'haiku', '--tools', '', '--output-format', 'json', '--max-turns', '1', '--no-session-persistence'], { cwd: RUN, env: limpio() });
  let so = ''; p.stdout.on('data', d => { so += d; }); const k = setTimeout(() => p.kill('SIGTERM'), 60e3);
  p.on('close', () => { clearTimeout(k); let j = null; try { j = JSON.parse(so); } catch (e) {} res(j && !j.is_error ? '' : String((j && j.result) || so || 'sin respuesta').slice(0, 200)); }); }); }
(async function bucle() { log('inicio', VERSION, CLAUDE, NUBE ? 'nube' : ''); const T0 = Date.now(); let ULT = Date.now();
  for (;;) { if (SALIR && Date.now() - ULT > SALIR * 1e3) { log('sin tareas ' + SALIR + ' s: se apaga'); process.exit(0); } if (MAXSEG && Date.now() - T0 > MAXSEG * 1e3) { log('tiempo máximo: se apaga'); process.exit(0); }
    try {
      if (Date.now() - SANA > 30 * 60e3) { const m = await salud(); if (m) { log('Claude Code sin sesión: ' + m + (NUBE ? ' — revisa el token de Claude en Conexiones' : ' — abre la Terminal, escribe claude y usa /login')); if (NUBE) process.exit(1); await sleep(120e3); continue; } SANA = Date.now(); log('Claude Code OK'); }
      const r = await panel({ accion: 'tomar' });
      if (r && r.tarea) { ULT = Date.now(); const t = r.tarea; log('tarea', t.id, t.modelo); const x = await correr(t);
        if (x.error && /authenticat|login|OAuth/i.test(x.error)) SANA = 0;
        const f = await panel(x.error ? { accion: 'error', id: t.id, error: x.error, ms: x.ms } : Object.assign({ accion: 'fin', id: t.id }, x));
        log('fin', t.id, x.error ? 'error: ' + x.error : 'ok ' + Math.round(x.ms / 1000) + 's', f && f.error ? '· ' + f.error : (f && f.bloqueado ? '· bloqueado: ' + f.bloqueado : '')); continue; }
      if (r && r.ok === false) log('panel', JSON.stringify(r).slice(0, 200));
    } catch (e) { log('fallo', e.message); await sleep(15e3); }
    await sleep(4000); } })();
