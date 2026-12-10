// Arranque del Agente WhatsApp de Danke en GitHub Actions (repositorio público).
// Canjea la clave de un solo uso (input del workflow) + la llave puente (secreto cifrado del repo) por los tokens, y corre worker.js.
// No imprime nada legible: los tokens se ocultan con add-mask y el registro de worker.js sale cifrado.
const URL = 'https://danke-control.vercel.app/api/bt';
(async () => {
  if (!process.env.PUENTE) { console.log('Falta el secreto AGENTE_PUENTE del repositorio.'); process.exit(1); }
  console.log('::add-mask::' + process.env.PUENTE);
  const r = await fetch(URL, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ op: 'agente_nube', clave: process.env.CLAVE, puente: process.env.PUENTE }) });
  const j = await r.json().catch(() => ({}));
  if (!j.ok || !j.mac_token || !j.claude_token) { console.log('El panel no entregó los tokens (HTTP ' + r.status + ').'); process.exit(1); }
  console.log('::add-mask::' + j.mac_token); console.log('::add-mask::' + j.claude_token);
  process.env.AGENTE_TOKEN = j.mac_token; process.env.CLAUDE_CODE_OAUTH_TOKEN = j.claude_token;
  require('./worker.js');
})();
