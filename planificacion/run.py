#!/usr/bin/env python3
"""Planificación Danke — corre forecast_demanda.py y optimizador_flypack.py en GitHub Actions (Linux, sin pantalla).

1. Pide al panel los parámetros (Planificación → Parámetros): Parametros_optimizacion.xlsx y «Parametros por dia».
2. Rearma esos archivos en una carpeta de trabajo y corre los dos scripts SIN cambiarlos (solo se cambia, en una copia,
   la dirección de «Parametros por dia» para que lea el archivo del panel en vez de Google Sheets).
3. Lee el Consolidado resultante y sube al panel los pedidos estimados y los turnos planificados (mismas tablas que usa
   Planificación). El Consolidado completo queda como artefacto descargable de la corrida.

Variables: PANEL_URL, PLAN_TOKEN (secreto), CORRIDA, TIPO (todo | forecast | optimizador).
"""
import csv, datetime as D, glob, json, os, re, shutil, subprocess, sys, time, traceback, urllib.error, urllib.request

PANEL = os.environ.get('PANEL_URL', 'https://danke-control.vercel.app/api/bt')
TOKEN = os.environ.get('PLAN_TOKEN', '')
CORRIDA = os.environ.get('CORRIDA') or ('PLN-' + (D.datetime.utcnow() - D.timedelta(hours=5)).strftime('%Y%m%d%H%M'))
TIPO = os.environ.get('TIPO', 'todo')
AQUI = os.path.dirname(os.path.abspath(__file__))
TRABAJO = os.path.join(AQUI, 'trabajo')
DIAS = ['lunes', 'martes', 'miercoles', 'jueves', 'viernes', 'sabado', 'domingo']


def panel(accion, **kw):
    cuerpo = dict(op='plan_runner', plan_token=TOKEN, accion=accion, corrida=CORRIDA, tipo=TIPO)
    cuerpo.update(kw)   # 26/11: el «tipo» del resultado (prediccion) no debe pisarse con el tipo de corrida
    req = urllib.request.Request(PANEL, data=json.dumps(cuerpo, default=str).encode(), headers={'Content-Type': 'application/json'})
    for i in range(3):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read().decode())
        except urllib.error.HTTPError as e:
            txt = e.read().decode('utf-8', 'replace')[:300]
            if i == 2 or e.code < 500:
                raise RuntimeError('El panel respondió %s en «%s»: %s' % (e.code, accion, txt))
            print('panel reintento', accion, e.code, txt); time.sleep(5 * (i + 1))
        except Exception as e:
            if i == 2:
                raise
            print('panel reintento', accion, e); time.sleep(5 * (i + 1))


def armar_parametros(libros):
    import openpyxl
    L = {x['k']: x['datos'] for x in libros}
    if 'optimizacion' not in L:
        raise RuntimeError('El panel no tiene los parámetros del optimizador.')
    wb = openpyxl.Workbook(); wb.remove(wb.active)
    d = L['optimizacion']
    for n in d.get('orden') or list(d['hojas']):
        ws = wb.create_sheet(n)
        for fila in d['hojas'][n]:
            ws.append(fila)   # las fórmulas («=45/4») quedan como fórmulas, como en el Excel original
    wb.save(os.path.join(TRABAJO, 'Parametros_optimizacion.xlsx'))
    ruta_dias = ''
    if 'dias' in L:
        h = L['dias']['hojas']; filas = h[(L['dias'].get('orden') or list(h))[0]]
        ruta_dias = os.path.join(TRABAJO, 'parametros_por_dia.csv')
        with open(ruta_dias, 'w', newline='', encoding='utf-8') as f:
            csv.writer(f).writerows([['' if c is None else c for c in r] for r in filas])
    return ruta_dias


def correr(script, entorno=None):
    t0 = time.time()
    p = subprocess.run([sys.executable, '-u', script], cwd=TRABAJO, env=dict(os.environ, **(entorno or {})),
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    salida = p.stdout or ''
    with open(os.path.join(TRABAJO, os.path.basename(script) + '.log'), 'w') as f:
        f.write(salida)
    print(salida[-6000:])
    return p.returncode, round((time.time() - t0) / 60, 1), salida


def forecast(ruta_dias):
    src = open(os.path.join(AQUI, 'scripts', 'forecast_demanda.py'), encoding='utf-8').read()
    if ruta_dias:
        nuevo, n = re.subn(r'(\n\s*SHEET_URL_PARAMETROS\s*=\s*)"[^"]*"', lambda m: m.group(1) + json.dumps(ruta_dias), src, count=1)
        if not n:
            raise RuntimeError('No encontré SHEET_URL_PARAMETROS en forecast_demanda.py')
        src = nuevo
    dst = os.path.join(TRABAJO, 'forecast_demanda.py')
    open(dst, 'w', encoding='utf-8').write(src)
    return correr(dst)


def optimizador():
    dst = os.path.join(TRABAJO, 'optimizador_flypack.py')
    shutil.copy(os.path.join(AQUI, 'scripts', 'optimizador_flypack.py'), dst)
    return correr(dst)


def consolidado():
    L = sorted(glob.glob(os.path.join(TRABAJO, 'Consolidado_*.xlsx')), key=os.path.getmtime)
    return L[-1] if L else None


# ── Consolidado → filas de Planificación (misma lógica que estimacion_repo/repo.py) ─────────────
def fecha(v):
    if v is None: return ''
    if isinstance(v, (D.date, D.datetime)): return v.strftime('%Y-%m-%d')
    s = str(v).strip(); m = re.match(r'(\d{4})-(\d{2})-(\d{2})', s)
    if m: return s[:10]
    m = re.match(r'(\d{1,2})/(\d{1,2})/(\d{4})', s)
    return '%s-%02d-%02d' % (m.group(3), int(m.group(2)), int(m.group(1))) if m else ''


def hora(v):
    if v is None: return ''
    if isinstance(v, (D.time, D.datetime)): return v.strftime('%H:%M')
    s = str(v).strip()
    if re.match(r'^\d+(\.0)?$', s): return '%02d:00' % int(float(s))
    m = re.match(r'^(\d{1,2}):(\d{2})', s)
    return '%02d:%s' % (int(m.group(1)), m.group(2)) if m else s


def num(v):
    try: return float(v)
    except Exception: return None


def cabecera(it):
    for _ in range(10):
        h = [str(x).strip() if x is not None else '' for x in next(it)]
        h = [{'fecha_promesa': 'Fecha', 'hora_dia': 'Hora', 'pedidos_predichos': 'Pedidos_Estimados'}.get(x, x) for x in h]
        if 'Fecha' in h: return {k: i for i, k in enumerate(h)}
    return None


def extraer(ruta):
    import openpyxl
    wb = openpyxl.load_workbook(ruta, read_only=True, data_only=True)
    arch = os.path.basename(ruta)
    hoy = (D.datetime.utcnow() - D.timedelta(hours=5)).date().isoformat()
    P, T, pl = [], [], {}
    it = wb['predicciones_hora'].iter_rows(values_only=True); ix = cabecera(it)
    g = lambda r, k: r[ix[k]] if k in ix and ix[k] < len(r) else None
    crudos = []
    for r in it:
        if not r: continue
        fd = fecha(g(r, 'Fecha'))
        if not fd: continue
        pol = str(g(r, 'Poligono') or '').strip(); plv = str(g(r, 'PL') or '').strip()
        if plv and pol and pol != 'Tienda': pl[pol] = plv
        if (g(r, 'Tipo') or ('Estimado' if fd >= hoy else 'Historico')) != 'Estimado': continue
        p = num(g(r, 'Pedidos_Estimados')) or 0
        if p > 0: crudos.append((fd, hora(g(r, 'Hora')), str(g(r, 'Marca') or ''), str(g(r, 'Tienda') or ''), pol, plv, p))
    for fd, hh, marca, tienda, pol, plv, p in crudos:
        lugar = ('%s %s' % (marca, tienda)) if pol in ('Tienda', '') else (plv or pl.get(pol) or 'Pol %s' % pol)
        P.append([fd, hh, marca, tienda, lugar, pol if pol != 'Tienda' else '', round(p, 3), arch])
    if 'Resumen de turnos' in wb.sheetnames:
        it = wb['Resumen de turnos'].iter_rows(values_only=True); ix = cabecera(it)
        if ix:
            for r in it:
                if not r: continue
                fd = fecha(g(r, 'Fecha'))
                if not fd: continue
                p = str(g(r, 'Polígono') or '').strip()
                lugar = str(g(r, 'Tienda') or '') if p == 'Tienda' else (pl.get(p) or 'Pol %s' % p) if p.isdigit() else re.sub(r'\s+POS$', '', p)
                esPol = p.isdigit() or p.startswith('Pol ')
                tienda = str(g(r, 'Tienda') or '')
                T.append([fd, lugar, lugar if esPol else '', tienda if tienda not in ('-', '') else ('' if esPol else lugar), g(r, 'Tipo') or '',
                          g(r, 'Turno') or '', hora(g(r, 'Ingreso') or g(r, 'Hora Inicio')), hora(g(r, 'Salida') or g(r, 'Hora Fin')),
                          num(g(r, 'Duración (h)')), num(g(r, 'Drivers')), g(r, 'Nombre Driver') or '', arch])
    resumen = []
    if 'Resumen' in wb.sheetnames:
        it = wb['Resumen'].iter_rows(values_only=True)
        try:
            h = [str(x or '') for x in next(it)]
            for r in it:
                if r and r[0]: resumen.append({h[i]: (r[i] if isinstance(r[i], (int, float)) else str(r[i] or '')) for i in range(min(len(h), len(r))) if h[i] in ('Tipo', 'Marca', 'Tienda', 'Poligono', 'Mejor_Modelo', 'MAPE_Dia_Eval_%', 'Prom_Pedidos_Dia')})
        except StopIteration:
            pass
    wb.close()
    return P, T, resumen


def factor(aj, lugar, fecha):
    a = (aj or {}).get(lugar)
    if not a: return 1.0
    d = (a.get('dias') or {}).get(fecha)
    p = d if d not in (None, '') else a.get('todo', 0)
    try: return max(0.0, 1 + float(p) / 100)
    except Exception: return 1.0


def ajustar(ruta, apro):
    """Aplica al Consolidado los ajustes con que se aprobó la estimación, antes de optimizar (misma regla que el panel)."""
    import openpyxl
    aj = ((apro or {}).get('detalle') or {}).get('ajustes') or {}
    base = ((apro or {}).get('detalle') or {}).get('archivo')
    if base and os.path.basename(ruta) != base:
        raise RuntimeError('La última estimación guardada (%s) no es la aprobada (%s): vuelve a calcular la estimación.' % (os.path.basename(ruta), base))
    if not aj: return 0
    wb = openpyxl.load_workbook(ruta); ws = wb['predicciones_hora']; it = ws.iter_rows()
    for _ in range(10):
        h = [str(c.value).strip() if c.value is not None else '' for c in next(it)]
        h = [{'fecha_promesa': 'Fecha', 'hora_dia': 'Hora', 'pedidos_predichos': 'Pedidos_Estimados'}.get(x, x) for x in h]
        if 'Fecha' in h: break
    ix = {k: i for i, k in enumerate(h)}; pl = {}; n = 0
    filas = list(it)
    for r in filas:
        pol = str(r[ix['Poligono']].value or '').strip() if 'Poligono' in ix else ''
        plv = str(r[ix['PL']].value or '').strip() if 'PL' in ix else ''
        if plv and pol and pol != 'Tienda': pl[pol] = plv
    for r in filas:
        fd = fecha(r[ix['Fecha']].value)
        if not fd or ('Tipo' in ix and r[ix['Tipo']].value not in (None, 'Estimado')): continue
        pol = str(r[ix['Poligono']].value or '').strip() if 'Poligono' in ix else ''
        plv = str(r[ix['PL']].value or '').strip() if 'PL' in ix else ''
        lugar = ('%s %s' % (r[ix['Marca']].value or '', r[ix['Tienda']].value or '')) if pol in ('Tienda', '') else (plv or pl.get(pol) or 'Pol %s' % pol)
        f = factor(aj, lugar, fd)
        if f != 1.0 and isinstance(r[ix['Pedidos_Estimados']].value, (int, float)):
            r[ix['Pedidos_Estimados']].value = r[ix['Pedidos_Estimados']].value * f; n += 1
    wb.save(ruta); return n


def semanas(d0, d1):
    d = D.date.fromisoformat(d0); h = D.date.fromisoformat(d1)
    while d <= h:
        f = min(d + D.timedelta(6), h); yield d.isoformat(), f.isoformat(); d = f + D.timedelta(1)


def subir(P, T):
    tot = {}
    for tabla, filas in (('est_ped', P), ('est_turno', T)):
        if not filas: continue
        fechas = sorted({f[0] for f in filas})
        for d0, d1 in semanas(fechas[0], fechas[-1]):
            parte = [f for f in filas if d0 <= f[0] <= d1]
            if not parte and tabla == 'est_turno': continue
            r = panel('flota', tabla=tabla, desde=d0, hasta=d1, filas=parte)
            if not r.get('ok'): raise RuntimeError('El panel rechazó %s %s: %s' % (tabla, d0, r.get('error')))
            tot[tabla] = tot.get(tabla, 0) + len(parte)
    return tot


def main():
    if not TOKEN: print('Falta PLAN_TOKEN'); return 1
    os.makedirs(TRABAJO, exist_ok=True)
    det = {'tipo': TIPO}
    try:
        panel('inicio')
        for k, v in (panel('hojas').get('hojas') or {}).items(): os.environ['PLAN_HOJA_' + k] = v   # 14/12: las hojas de Google ya no van en el código (repo público)
        ins = panel('insumos')
        ruta_dias = armar_parametros(ins.get('libros') or [])
        if TIPO in ('todo', 'forecast'):
            rc, mins, sal = forecast(ruta_dias); det['forecast_min'] = mins
            if rc != 0 or not consolidado(): raise RuntimeError('La estimación falló (código %s): %s' % (rc, sal[-800:]))
            os.makedirs(os.path.join(TRABAJO, 'base'), exist_ok=True); shutil.copy(consolidado(), os.path.join(TRABAJO, 'base'))   # para correr el optimizador solo
        if TIPO in ('todo', 'optimizador'):
            if not consolidado(): raise RuntimeError('No hay Consolidado: corre primero la estimación.')
            rc, mins, sal = optimizador(); det['optimizador_min'] = mins
            if rc != 0 or 'Error:' in sal[-3000:]: raise RuntimeError('El optimizador falló (código %s): %s' % (rc, sal[-800:]))
        if TIPO == 'optimizador':
            ajustar(consolidado(), ins.get('aprobada') or {})
        cons = consolidado(); det['archivo'] = os.path.basename(cons)
        P, T, resumen = extraer(cons)
        det.update({'pedidos_filas': len(P), 'turnos_filas': len(T), 'desde': min((f[0] for f in P), default=''), 'hasta': max((f[0] for f in P), default=''),
                    'lugares': len({f[4] for f in P}), 'drivers_plan': int(sum((f[9] or 0) for f in T)), 'modelos': resumen[:200]})
        if TIPO == 'forecast':   # 26/11 (Wan): la estimación queda para revisar en el panel; recién al aprobarla pasa a Planificación
            filas = [{'fecha': f[0], 'lugar': f[4], 'hora': int(f[1][:2]), 'valor': f[6], 'datos': {'marca': f[2], 'tienda': f[3], 'poligono': f[5]}} for f in P]
            for i in range(0, len(filas), 4000):
                r = panel('resultado', tipo='prediccion', filas=filas[i:i + 4000], primero=(i == 0))
                if not r.get('ok'): raise RuntimeError('El panel rechazó la estimación: %s' % r.get('error'))
            det['subido'] = {'prediccion': len(filas)}
        else:
            det['base'] = (ins.get('aprobada') or {}).get('id')
            det['subido'] = subir([], T)
        panel('fin', ok=True, detalle=det)
        print('LISTO', json.dumps({k: v for k, v in det.items() if k != 'modelos'}))
        return 0
    except Exception as e:
        traceback.print_exc()
        try: panel('fin', ok=False, error=str(e)[:1800], detalle=det)
        except Exception: pass
        return 1


if __name__ == '__main__':
    sys.exit(main())
