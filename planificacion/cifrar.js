// Cifra cada línea de la salida del cálculo (AES-256-GCM, llave derivada de la puente) para que el registro público no muestre datos del negocio.
// Leer con _tools/leer_log_agente.js. Sin la llave, no imprime nada.
const crypto = require('crypto'), PUENTE = process.env.PUENTE || '';
const K = PUENTE ? crypto.createHash('sha256').update(PUENTE + '|log').digest() : null;
const cifra = l => { const iv = crypto.randomBytes(12), c = crypto.createCipheriv('aes-256-gcm', K, iv), ct = Buffer.concat([c.update(l, 'utf8'), c.final()]); return 'enc:' + Buffer.concat([iv, c.getAuthTag(), ct]).toString('base64'); };
let n = 0; require('readline').createInterface({ input: process.stdin }).on('line', l => { n++; if (K && l.trim()) console.log(cifra(new Date().toISOString() + ' ' + l)); }).on('close', () => console.log('líneas: ' + n));
