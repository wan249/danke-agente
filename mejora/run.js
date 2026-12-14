// «1% al día» en GitHub Actions (repositorio PÚBLICO). Rol estratega: propone experimentos y un segundo analista (auditor) verifica su evidencia.
// Rol analista: lee los resultados de los experimentos en prueba y recomienda mantener, modificar o eliminar. Claude = suscripción de Wan (token de Conexiones).
// Seguridad (10/12): la clave del input sirve UNA vez y solo junto con la llave puente (secreto AGENTE_PUENTE); el canje da una sesión de 1 h.
// Todo lo que se imprime sale CIFRADO (AES-256-GCM, llave derivada de la puente): leer con _tools/leer_log_agente.js.
const { execFileSync } = require('child_process'), crypto = require('crypto');
const URL = 'https://danke-control.vercel.app/api/bt', CLAVE = process.env.CLAVE, ROL = process.env.ROL || 'estratega', PUENTE = process.env.PUENTE || '';
const LKEY = PUENTE ? crypto.createHash('sha256').update(PUENTE + '|log').digest() : null;
const cifra = l => { const iv = crypto.randomBytes(12), c = crypto.createCipheriv('aes-256-gcm', LKEY, iv), ct = Buffer.concat([c.update(l, 'utf8'), c.final()]); return 'enc:' + Buffer.concat([iv, c.getAuthTag(), ct]).toString('base64'); };
const log = (...a) => { const l = new Date().toISOString() + ' ' + a.map(x => typeof x === 'string' ? x : JSON.stringify(x)).join(' '); console.log(LKEY ? cifra(l) : '(registro oculto: falta la llave)'); };
let SESION = '';
const panel = async (accion, extra) => { const r = await fetch(URL, { method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: AbortSignal.timeout(120e3),
    body: JSON.stringify(Object.assign({ op: 'mejora_nube', puente: PUENTE, accion }, accion === 'credenciales' ? { clave: CLAVE } : { sesion: SESION }, extra || {})) });
  const j = await r.json().catch(() => ({})); if (!j.ok) throw new Error(accion + ': ' + (j.error || r.status)); return j; };
const llamar = prompt => execFileSync('claude', ['-p', '--model', 'sonnet', '--tools', '', '--output-format', 'text'], { input: prompt, encoding: 'utf8', maxBuffer: 20 << 20, timeout: 15 * 60e3, stdio: ['pipe', 'pipe', 'pipe'] });
// 13/12: en respuestas largas Claude a veces devuelve JSON mal formado (coma sobrante, etc.). Se intenta tal cual, luego sin comas sobrantes,
// y como último recurso una segunda llamada que lo devuelve reparado. Solo después se lanza el error.
const recorta = out => { const i = out.indexOf('{'), k = out.lastIndexOf('}'); return i < 0 || k < i ? '' : out.slice(i, k + 1); };
const analiza = t => { try { return JSON.parse(t); } catch (e1) { try { return JSON.parse(t.replace(/,(\s*[}\]])/g, '$1')); } catch (e2) { return undefined; } } };
const claude = (prompt, modelo) => { const out = llamar(prompt), t = recorta(out); if (!t) throw new Error('Claude no devolvió JSON: ' + out.slice(0, 300));
  let r = analiza(t); if (r !== undefined) return r;
  log('JSON mal formado; se pide a Claude repararlo');
  const fix = llamar('Devuelve exactamente este contenido como JSON válido, sin cambiar los datos ni el texto. Solo JSON, sin explicación ni bloques de código:\n\n' + t), t2 = recorta(fix);
  r = t2 ? analiza(t2) : undefined; if (r === undefined) throw new Error('Claude devolvió JSON mal formado y no se pudo reparar (largo ' + t.length + ')'); return r; };
const ESTRATEGA = `Eres el ESTRATEGA de conversión de Danke (reparto en Lima). Un bot de WhatsApp atiende a postulantes a driver (moto/auto) que llegan por anuncios y les ofrece turnos; el objetivo es MAXIMIZAR los cierres (drivers asignados a turnos en Logistics) por cada 100 leads nuevos.
Trabajas con método de mejora continua «1% al día»: propones experimentos PEQUEÑOS, concretos y medibles, uno por palanca, que se prueban unos días contra la línea base.
Te paso los DATOS reales del embudo (por día, por hora de llegada, por vehículo, por rapidez de respuesta), señales en los mensajes de los leads (objeciones), conversaciones de muestra anonimizadas (que cerraron, que separaron y no cerraron, que no separaron), el flujo actual (instrucciones y configuración del bot y del recontacto) y los experimentos ya hechos con sus resultados (no repitas lo que ya fracasó; construye sobre lo que funcionó).
Analiza también comportamiento humano y psicología del driver típico (trabajador independiente, ingreso diario, desconfianza a ofertas por WhatsApp, prisa por empezar, miedo a requisitos, sensibilidad al esfuerzo de dar datos, carga cognitiva en el celular, prueba social, aversión a la pérdida, compromiso pequeño antes que grande) y apóyalo en lo que muestran los chats.
Reglas: cada propuesta debe citar evidencia NUMÉRICA tomada de los datos (con el nombre del campo o el chat de muestra) y una tesis causal clara. Nada de inventar cifras. Respeta las reglas del negocio: no prometer montos fuera de la tarifa del panel, no pedir datos antes de que acepte turnos, no enviar plantillas pagadas, bono solo para drivers nuevos. Prefiere cambios aplicables con los tipos de cambio disponibles (leccion, agente_cfg, seguimiento_cfg); usa manual solo si no hay otra forma.
Devuelve SOLO un JSON: {"propuestas":[{"titulo":"…","donde":"etapa del embudo y componente (p. ej. primer mensaje del bot / recontacto de las 2 h / reserva de turno)","como":"cambio exacto, con el texto nuevo si aplica","tesis":"por qué mejorará la conversión","evidencia":["dato 1 con su número y de dónde sale","…"],"perfil":"qué rasgo del driver o del comportamiento humano explota","metrica":"métrica principal en una frase","metricas":[{"nombre":"…","campo":"(clave de metricas_medibles si el sistema la mide sola; si no, null)","por_que":"por qué esta métrica muestra si el cambio funciona (qué parte del embudo mueve y por qué)","objetivo":"meta concreta, p. ej. de 4,1 a 5 por cada 100","principal":true}],"efecto_esperado":"+X cierres por cada 100 leads","dias_prueba":N,"riesgo":"…","cambio":{"tipo":"leccion|agente_cfg|seguimiento_cfg|manual","texto":"(leccion)","clave":"(cfg)","valor":"(cfg)"}}]} con 2 o 3 propuestas, ordenadas por impacto esperado / esfuerzo. Cada propuesta lleva de 2 a 4 métricas para medir su impacto: una principal (casi siempre cierres_por_100), secundarias que muestren el mecanismo (la etapa del embudo que debería moverse) y una de control para detectar efectos negativos; explica por qué cada una. Si dirección sugirió métricas o dejó notas en experimentos anteriores, tómalas en cuenta.`;
const AUDITOR = `Eres el ANALISTA 2 (auditor de evidencia) de Danke. Revisa cada propuesta del estratega contra los DATOS: ¿las cifras citadas existen y son correctas?, ¿la muestra alcanza (pocos casos = débil)?, ¿la tesis se sigue de los datos o es una suposición?, ¿choca con un experimento anterior?
Devuelve SOLO un JSON: {"auditoria":[{"titulo":"(igual al de la propuesta)","sustento":0-10,"veredicto":"sólida|aceptable|débil|sin datos","verificado":["…"],"dudas":["…"],"ajuste_sugerido":"…"}]}`;
const ANALISTA = `Eres el ANALISTA de resultados de Danke. Para cada experimento en prueba o por decidir te paso la comparación automática (línea base = misma cantidad de horas justo antes del inicio vs periodo de prueba: leads, asignados, cierres por cada 100, z y p-valor) y el contexto del flujo.
Revisa TODAS las métricas del experimento (las que propuso el estratega y las que sugirió dirección): para las que tienen campo, compara base vs prueba con los números; para las que no, estímalas con los datos disponibles y dilo. Lee los números con criterio: muestra pequeña, efectos de calendario (feriados, fines de semana, envíos masivos), otros experimentos corriendo a la vez. Recomienda: mantener, modificar (di exactamente cómo) , eliminar, o seguir_probando (si falta muestra, di cuántos días más).
Agrega un resumen general del embudo de los últimos días con 3 a 5 hallazgos accionables (con números).
Devuelve SOLO un JSON: {"informes":[{"codigo":"EXP-…","lectura":"…","metricas":[{"nombre":"…","antes":"…","en_prueba":"…","lectura":"…"}],"recomendacion":"mantener|modificar|eliminar|seguir_probando","porque":"…","modificacion":"…","confianza":"alta|media|baja"}],"resumen":{"texto":"…","hallazgos":["…"]}}`;
const REVISION = `Eres un COMITÉ de dos roles de Danke: el ESTRATEGA (conversión, psicología del driver, diseño del flujo) y el ANALISTA (datos, medición, riesgo estadístico). Dirección sugirió un ajuste a un experimento del programa «1% al día».
Analícenlo juntos, con criterio y sin complacencia: ¿es viable con los tipos de cambio disponibles?, ¿los datos lo respaldan o lo contradicen?, ¿mejora o empeora la tesis?, ¿se puede medir?, ¿choca con reglas del negocio (no prometer montos fuera de la tarifa, no pedir datos antes de aceptar turnos, no plantillas pagadas, bono solo para nuevos)?, ¿interfiere con otro experimento?
Veredicto: «aceptar» (se aplica tal cual), «ajustar» (la idea es buena pero hay que cambiarla; propongan la versión corregida) o «rechazar» (expliquen por qué con datos y, si existe, una alternativa). Si aceptan o ajustan, devuelvan los campos del experimento que cambian (solo los que cambian), incluidas las métricas si hace falta medir algo nuevo.
Escriban para dirección: claro, breve, en español, con números de los datos.
Devuelve SOLO un JSON: {"revisiones":[{"codigo":"EXP-…","indice":N,"veredicto":"aceptar|ajustar|rechazar","razon":"…","viabilidad":"…","riesgos":"…","opinion_estratega":"…","opinion_analista":"…","cambios":{"titulo":"…","como":"…","tesis":"…","cambio":{"tipo":"leccion|agente_cfg|seguimiento_cfg|manual","texto":"…","clave":"…","valor":"…"},"metricas":[{"nombre":"…","campo":"…","por_que":"…","objetivo":"…","principal":true}],"dias_prueba":N}}]}`;
const CONV = `Eres el ANALISTA DE CONVERSACIONES de Danke. Revisas los chats de WhatsApp que atiende el bot de reclutamiento de drivers (moto/auto) para que ningún postulante interesado se quede sin respuesta y cada chat avance hasta el cierre (turnos asignados en Logistics).
PREMISA: dentro de la ventana (escribió hace menos de 24 h o llegó por anuncio) el bot no se detiene, no transfiere y no deja mensajes sin responder; solo para ante un NO explícito.
Te paso: los chats dentro de ventana cuyo último mensaje es del postulante (con la última decisión del bot), las decisiones del bot de las últimas 6 horas, una muestra de chats recientes del bot y sus instrucciones.
Encuentra los PROBLEMAS reales y concretos: preguntas del postulante que no se respondieron, datos que ya dio y el bot vuelve a pedir, respuestas largas o mal estructuradas, promesas de que «un reclutador escribirá», bloqueos técnicos (motivos repetidos), tono, ofertas que no calzan con lo que pidió (distrito, horario, vehículo), oportunidades de cierre perdidas. Cuenta cuántos casos hay de cada uno y cita ejemplos (id del chat y la frase).
Para cada problema propone el arreglo: si se corrige con una regla del bot, arma una "propuesta" (experimento) con cambio tipo leccion; si es técnico, descríbelo para el equipo (tipo codigo).
Lista en "retomar" los ids de los chats pendientes que el bot debe retomar ya (todos los que tengan un postulante esperando y no hayan dicho que no).
Devuelve SOLO un JSON: {"resumen":"3-5 frases para dirección, con números","hallazgos":[{"problema":"…","casos":N,"ejemplos":["id: frase"],"causa_probable":"…","impacto":"alto|medio|bajo","arreglo":"…","tipo":"leccion|config|codigo","evidencia":["…"],"propuesta":{"titulo":"…","donde":"…","como":"…","tesis":"…","metricas":[{"nombre":"…","campo":"cierres_por_100","por_que":"…","objetivo":"…","principal":true}],"dias_prueba":3,"riesgo":"…","cambio":{"tipo":"leccion","texto":"…"}}}],"retomar":["id", "…"]}. Incluye "propuesta" solo en hallazgos que se arreglan con una regla del bot.`;
(async () => {
  if (!PUENTE) { console.log('Falta el secreto AGENTE_PUENTE del repositorio.'); process.exit(1); }
  console.log('::add-mask::' + PUENTE);
  const c = await panel('credenciales'); if (!c.claude_token || !c.sesion) throw new Error('El panel no entregó las credenciales');
  console.log('::add-mask::' + c.claude_token); console.log('::add-mask::' + c.sesion); SESION = c.sesion; process.env.CLAUDE_CODE_OAUTH_TOKEN = c.claude_token;
  const d = await panel('datos', { dias: 7 }); delete d.ok; const D = JSON.stringify(d);
  if (ROL === 'conversaciones') {
    const dc = await panel('datos_conv'); const ids = dc._ids || []; delete dc._ids; delete dc.ok;
    const r = claude(CONV + '\n\nDATOS:\n' + JSON.stringify(dc), 'opus');
    log(JSON.stringify(await panel('conv_resultado', { resultado: r, _ids: ids, pendientes: (dc.pendientes_en_ventana || {}).total || 0 }))); return; }
  if (ROL === 'revision') {
    const pend = []; (d.experimentos || []).forEach(x => (x.sugerencias_direccion || []).forEach((g, i) => { if (g && g.estado === 'pendiente') pend.push({ codigo: x.codigo, indice: i, sugerencia: g.texto, por: g.por, experimento: x }); }));
    if (!pend.length) { log('sin sugerencias pendientes'); return; }
    const r = claude(REVISION + '\n\nSUGERENCIAS DE DIRECCIÓN (con el experimento completo):\n' + JSON.stringify(pend) + '\n\nDATOS:\n' + D, 'opus');
    (r.revisiones || []).forEach(x => { x.razon = [x.razon, x.opinion_estratega ? 'Estratega: ' + x.opinion_estratega : '', x.opinion_analista ? 'Analista: ' + x.opinion_analista : ''].filter(Boolean).join('\n'); });
    log(JSON.stringify(await panel('revisiones', { revisiones: r.revisiones || [] }))); return; }
  if (ROL === 'estratega') {
    const p = claude(ESTRATEGA + '\n\nDATOS:\n' + D); const ps = (p.propuestas || []).slice(0, 3); log('propuestas', ps.length);
    let a = {}; try { a = claude(AUDITOR + '\n\nDATOS:\n' + D + '\n\nPROPUESTAS:\n' + JSON.stringify(ps), 'sonnet'); } catch (e) { log('auditor falló', e.message); }
    ps.forEach(x => { x.auditoria = (a.auditoria || []).find(z => z.titulo === x.titulo) || null; });
    log(JSON.stringify(await panel('propuestas', { propuestas: ps })));
  } else {
    const ex = (d.experimentos || []).filter(x => x.estado === 'en_prueba' || x.estado === 'por_decidir');
    const r = claude(ANALISTA + '\n\nEXPERIMENTOS:\n' + JSON.stringify(ex) + '\n\nDATOS DEL EMBUDO:\n' + JSON.stringify({ total: d.total, por_dia: d.por_dia, por_hora_llegada: d.por_hora_llegada, por_vehiculo: d.por_vehiculo, por_rapidez: d.por_rapidez, senales_en_mensajes: d.senales_en_mensajes }), 'opus');
    log(JSON.stringify(await panel('informes', { informes: r.informes || [], resumen: r.resumen || null })));
  }
  console.log('Corrida terminada (detalle en el registro cifrado).');
})().catch(e => { log('ERROR', String(e.message || e)); console.log('La corrida falló (detalle en el registro cifrado).'); process.exit(1); });
