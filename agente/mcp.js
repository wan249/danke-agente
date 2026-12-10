// 06/12: servidor MCP mínimo (stdio) con las 5 herramientas del Agente WhatsApp. Cada llamada la ejecuta el panel (op=agente_mac, accion=herramienta).
// Lo lanza Claude Code desde worker.js. Variables: AG_TAREA, AG_URL, AG_TOKEN, AG_TOOLS (archivo JSON con las herramientas).
const fs = require('fs'), readline = require('readline');
const TOOLS = JSON.parse(fs.readFileSync(process.env.AG_TOOLS, 'utf8'));
const out = o => process.stdout.write(JSON.stringify(o) + '\n');
async function panel(nombre, input) {
  const r = await fetch(process.env.AG_URL, { method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: AbortSignal.timeout(50e3),
    body: JSON.stringify({ op: 'agente_mac', mac_token: process.env.AG_TOKEN, accion: 'herramienta', id: process.env.AG_TAREA, nombre, input }) });
  const j = await r.json().catch(() => ({})); if (!j.ok) throw new Error(j.error || ('HTTP ' + r.status)); return j.salida; }
readline.createInterface({ input: process.stdin }).on('line', async l => { let m; try { m = JSON.parse(l); } catch (e) { return; }
  if (m.id === undefined) return;   // notificaciones
  if (m.method === 'initialize') return out({ jsonrpc: '2.0', id: m.id, result: { protocolVersion: (m.params && m.params.protocolVersion) || '2025-06-18', capabilities: { tools: {} }, serverInfo: { name: 'danke', version: '1.0' } } });
  if (m.method === 'tools/list') return out({ jsonrpc: '2.0', id: m.id, result: { tools: TOOLS.map(t => ({ name: t.name, description: t.description, inputSchema: t.input_schema })) } });
  if (m.method === 'tools/call') { try { const s = await panel(m.params.name, m.params.arguments || {});
      return out({ jsonrpc: '2.0', id: m.id, result: { content: [{ type: 'text', text: JSON.stringify(s) }], isError: !!(s && s.error) } }); }
    catch (e) { return out({ jsonrpc: '2.0', id: m.id, result: { content: [{ type: 'text', text: 'Error: ' + e.message }], isError: true } }); } }
  out({ jsonrpc: '2.0', id: m.id, error: { code: -32601, message: 'Método no disponible' } }); });
