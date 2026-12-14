import socket
socket.setdefaulttimeout(300)

import pulp
from openpyxl import load_workbook, Workbook
from openpyxl.styles import Font, PatternFill, Border, Side
import os
import platform
import time
from collections import defaultdict
from datetime import datetime
import re
import glob


# ─────────────────────────────────────────────────────────────────────────────
# CONFIGURACIÓN DE RUTAS
# ─────────────────────────────────────────────────────────────────────────────

def resolver_ruta(ruta_windows, nombre_archivo):
    """
    Devuelve la ruta correcta según el SO.
    Primero intenta la ruta Windows; si no existe, busca alternativas.
    """
    if os.path.exists(ruta_windows):
        return ruta_windows

    print(f"⚠️  Ruta Windows no encontrada, buscando '{nombre_archivo}'...")
    alternativas = [
        os.path.join(os.getcwd(), nombre_archivo),
        os.path.join(os.path.dirname(os.path.abspath(__file__)), nombre_archivo),
        os.path.join("/Volumes/GoogleDrive/Mi unidad/AIMO/On demand/Estimacion drivers", nombre_archivo),
        os.path.expanduser(f"~/Google Drive/Mi unidad/AIMO/On demand/Estimacion drivers/{nombre_archivo}"),
        os.path.expanduser(f"~/GoogleDrive/Mi unidad/AIMO/On demand/Estimacion drivers/{nombre_archivo}"),
        os.path.expanduser(f"~/Desktop/{nombre_archivo}"),
        os.path.expanduser(f"~/Documents/{nombre_archivo}"),
    ]
    for ruta in alternativas:
        if os.path.exists(ruta):
            print(f"✅ Encontrado: {ruta}")
            return ruta

    print(f"\n❌ No se encontró '{nombre_archivo}'. Ubicaciones buscadas:")
    for r in alternativas:
        print(f"   • {r}")
    return None



def extraer_datetime_nombre(ruta):
    """
    Extrae la fecha y hora embebida en el nombre del archivo.
    Patrón: Consolidado_*_YYYYMMDD_HHMM.xlsx
    Fallback: fecha de modificación del archivo.
    """
    nombre = os.path.basename(ruta)
    match = re.search(r'_(\d{8})_(\d{4})', nombre)
    if match:
        try:
            return datetime.strptime(match.group(1) + match.group(2), "%Y%m%d%H%M")
        except ValueError:
            pass
    return datetime.fromtimestamp(os.path.getmtime(ruta))


def buscar_forecast_automatico():
    """
    Busca automáticamente el archivo Consolidado_*_YYYYMMDD_HHMM.xlsx
    más reciente según la fecha y hora embebida en el nombre.
    """
    import glob

    carpetas = [
        os.getcwd(),
        os.path.dirname(os.path.abspath(__file__)),
        r"G:\Mi unidad\AIMO\On demand\Estimacion drivers",
        "/Volumes/GoogleDrive/Mi unidad/AIMO/On demand/Estimacion drivers",
        os.path.expanduser("~/Google Drive/Mi unidad/AIMO/On demand/Estimacion drivers"),
        os.path.expanduser("~/GoogleDrive/Mi unidad/AIMO/On demand/Estimacion drivers"),
        os.path.expanduser("~/Desktop"),
        os.path.expanduser("~/Documents"),
    ]

    candidatos = []
    for carpeta in carpetas:
        patron = os.path.join(carpeta, "Consolidado_*.xlsx")
        candidatos.extend(glob.glob(patron))

    if not candidatos:
        return None

    # Ordenar por fecha/hora extraída del nombre
    candidatos.sort(key=extraer_datetime_nombre, reverse=True)

    print(f"  Archivos forecast encontrados: {len(candidatos)}")
    for c in candidatos[:3]:
        dt = extraer_datetime_nombre(c)
        marca = "→" if c == candidatos[0] else " "
        print(f"    {marca} {os.path.basename(c)}  [{dt.strftime('%d/%m/%Y %H:%M')}]")

    return candidatos[0]


# ─────────────────────────────────────────────────────────────────────────────
# CLASE PRINCIPAL
# ─────────────────────────────────────────────────────────────────────────────

class OptimizadorFlypack:

    # ── Configuración de asignación de drivers ────────────────────────────
    # True  → la preferencia de zona (P1 > P2 > P3) gana sobre el score.
    #         Dentro del mismo nivel de preferencia, desempata el score.
    # False → el score gana sobre la preferencia de zona.
    #         Se asigna al driver con mayor score entre todos los candidatos
    #         válidos, sin importar si tiene la zona en P1, P2 o P3.
    PRIORIZAR_PREFERENCIA_SOBRE_SCORE = True

    def __init__(self, archivo_forecast, archivo_parametros,
                 ratio_cobertura_especial=1.0, margen_objetivo_pct=20):
        """
        archivo_forecast        : Excel generado por forecast_demanda.py
        archivo_parametros      : Parametros_optimizacion.xlsx (solo lectura)
        ratio_cobertura_especial: cobertura mínima para tiendas con cobertura_100=Si (0-1)
        margen_objetivo_pct     : margen mínimo % sobre costos para el análisis inverso
        """
        self.archivo_forecast            = archivo_forecast
        self.archivo_parametros          = archivo_parametros
        self.ratio_cobertura_especial    = ratio_cobertura_especial
        self.margen_objetivo_pct         = margen_objetivo_pct
        self.resultados_detallados       = []

        print(f"\n{'='*65}")
        print(f"🚀 OPTIMIZADOR FLYPACK")
        print(f"{'='*65}")
        print(f"  Forecast   : {os.path.basename(archivo_forecast)}")
        print(f"  Parámetros : {os.path.basename(archivo_parametros)}")

        self._cargar_parametros()
        self._cargar_demanda()

    # ── Carga de parámetros ───────────────────────────────────────────────

    def _cargar_parametros(self):
        """Lee Parametros_optimizacion.xlsx (hojas Costos, Turnos, Productividad)."""
        print(f"\n📂 Leyendo parámetros...")
        wb = load_workbook(self.archivo_parametros, data_only=True)

        # ── Costos ────────────────────────────────────────────────────────
        ws = wb["Costos"]

        # wb_raw se abre solo si algún valor llega como None (caché de fórmula vacío).
        # Esto ocurre cuando el archivo fue editado fuera de Excel (Google Sheets, etc.)
        # y openpyxl no puede leer el resultado calculado con data_only=True.
        _wb_raw = None
        def _wb_raw_ws():
            nonlocal _wb_raw
            if _wb_raw is None:
                _wb_raw = load_workbook(self.archivo_parametros, data_only=False)
            return _wb_raw["Costos"]

        def val(row):
            v = ws.cell(row=row, column=2).value
            if v is not None:
                return v
            # Caché vacío: leer la fórmula y evaluarla
            formula = _wb_raw_ws().cell(row=row, column=2).value
            if formula is None:
                return 0
            formula_str = str(formula).lstrip("=").strip()
            try:
                result = eval(formula_str, {"__builtins__": {}})
                print(f"  ⚠️  Fila {row}: caché vacío → fórmula '{formula}' evaluada como {result}")
                return result
            except Exception:
                raise ValueError(
                    f"\n❌ La celda B{row} de la hoja 'Costos' contiene la fórmula '{formula}' "
                    f"cuyo resultado no está en caché y no puede evaluarse automáticamente.\n"
                    f"   Solución: abre Parametros_optimizacion.xlsx en Excel (no Google Sheets), "
                    f"presiona Ctrl+Shift+F9 para recalcular y guarda el archivo."
                )

        # ── Índice de la hoja Costos por NOMBRE de parámetro ───────────────
        # Se busca por etiqueta (col A) y NO por número de fila: agregar o mover
        # filas en la hoja (p. ej. los costos propios de Tottus) ya no desalinea
        # la lectura. Si una etiqueta no aparece, se cae a su fila histórica.
        import re as _re_costos
        import unicodedata as _ud_costos

        def _norm_etq(txt):
            s = str(txt or "").strip().lower()
            s = "".join(c for c in _ud_costos.normalize("NFD", s)
                        if _ud_costos.category(c) != "Mn")
            for _basura in ("(s/.)", "(s/)", "(%)", "(si/no)"):
                s = s.replace(_basura, " ")
            return " ".join(s.split())

        etiquetas_costos = []   # [(fila, etiqueta_normalizada, etiqueta_original)]
        filas_por_etq    = {}   # etiqueta_normalizada → fila
        for _r in range(1, ws.max_row + 1):
            _etq = ws.cell(row=_r, column=1).value
            if _etq is None or str(_etq).strip() == "":
                continue
            _n = _norm_etq(_etq)
            etiquetas_costos.append((_r, _n, str(_etq).strip()))
            filas_por_etq.setdefault(_n, _r)

        def val_etq(nombre, fila_legacy):
            """Valor de un parámetro buscado por nombre; si no está, por fila."""
            _fila = filas_por_etq.get(_norm_etq(nombre))
            if _fila is None:
                print(f"  ⚠️  '{nombre}' no se encontró por nombre en la hoja Costos "
                      f"→ se lee la fila {fila_legacy}")
                _fila = fila_legacy
            return val(_fila)

        # ── Costos de driver por duración ──────────────────────────────────
        # Genérico  : "Costo driver turno Nh (S/)"   → aplica a todas las unidades
        # Por marca : "Costo driver <Marca> Nh (S/)" → aplica SOLO a esa marca
        # Los valores son costo por HORA (el modelo los multiplica por la duración).
        self.costos_turno       = {}   # {duracion: costo_hora}
        self.costos_turno_marca = {}   # {marca_lower: {duracion: costo_hora}}

        for _fila_c, _etq_n, _etq_o in etiquetas_costos:
            _m = _re_costos.match(r"^costo driver\s+(.*?)\s*(\d+)\s*h$", _etq_n)
            if not _m:
                continue
            _quien = _m.group(1).strip()
            _dur   = int(_m.group(2))
            try:
                _costo = abs(float(val(_fila_c)))
            except (TypeError, ValueError):
                print(f"  ⚠️  Costos!B{_fila_c} ('{_etq_o}'): valor no numérico → se omite")
                continue
            if _quien in ("turno", "", "general", "generico"):
                self.costos_turno[_dur] = _costo
            else:
                self.costos_turno_marca.setdefault(_quien, {})[_dur] = _costo

        if not self.costos_turno:
            print("  ⚠️  No se reconoció ninguna fila 'Costo driver turno Nh' "
                  "→ se usan las filas 5-8 de la hoja Costos")
            self.costos_turno = {3: abs(float(val(5))), 4: abs(float(val(6))),
                                 8: abs(float(val(7))), 12: abs(float(val(8)))}

        # Atributos históricos (compatibilidad con el resto del código)
        _dur_min = min(self.costos_turno)
        self.costo_3h  = self.costos_turno.get(3,  self.costos_turno[_dur_min])
        self.costo_4h  = self.costos_turno.get(4,  self.costo_3h)
        self.costo_8h  = self.costos_turno.get(8,  self.costo_4h)
        self.costo_12h = self.costos_turno.get(12, self.costo_8h)

        self.ingreso_por_pedido      = abs(float(val_etq("Ingreso por pedido", 4)))

        aplicar_cob                  = str(val_etq("Aplicar ratio cobertura", 9)).strip().upper()
        self.aplicar_ratio_cobertura = (aplicar_cob == "SI")

        ratio_raw                    = val_etq("Ratio cobertura minima", 10)
        # Acepta tanto 0.90 como 90
        ratio = float(ratio_raw) if ratio_raw else 0.90
        self.ratio_cobertura_minima = ratio if ratio <= 1 else ratio / 100

        micro_raw = val_etq("Pedidos asignados a micromovilidad", 11)
        micro = float(micro_raw) if micro_raw else 1.0
        self.ratio_micro_max = micro if micro <= 1 else micro / 100

        # Optimizar cobertura: buscar el ratio óptimo por unidad (Si/No)
        opt_cob_raw = str(val_etq("Optimizar cobertura", 12)).strip().upper()
        self.optimizar_cobertura = (opt_cob_raw == "SI")

        # Cobertura especial para tiendas con cobertura_100="Si"
        # Viene del bloque de configuración en main()
        self.ratio_cobertura_tiendas_especiales = self.ratio_cobertura_especial

        print(f"  Ingreso/pedido : S/{self.ingreso_por_pedido}")
        _fmt_costos = " | ".join(f"{d}h=S/{c}" for d, c in sorted(self.costos_turno.items()))
        print(f"  Costos driver  : {_fmt_costos}")
        for _marca_c, _tabla_c in sorted(self.costos_turno_marca.items()):
            _fmt_m = " | ".join(f"{d}h=S/{c}" for d, c in sorted(_tabla_c.items()))
            print(f"  Costos {_marca_c.title():<9}: {_fmt_m}   (solo esta marca)")
        print(f"  Cobertura      : {'SÍ — ' + f'{self.ratio_cobertura_minima:.0%}' if self.aplicar_ratio_cobertura else 'NO'}")
        print(f"  Opt. cobertura : {'SÍ — busca ratio óptimo por unidad' if self.optimizar_cobertura else 'NO — ratio fijo'}")
        print(f"  Cob. especial  : {self.ratio_cobertura_tiendas_especiales:.0%} (tiendas con cobertura_100=Si)")
        print(f"  Micro máx      : {self.ratio_micro_max:.0%} de pedidos totales")

        # ── Turnos ─────────────────────────────────────────────────────────
        # La columna A (Polígono) define el ÁMBITO del turno:
        #   "Todos"                  → disponible para todas las unidades
        #   "<Marca>" / "<Polígono>" → exclusivo de esa marca o polígono
        # Una unidad con ámbito propio usa los globales MÁS los suyos.
        ws = wb["Turnos"]
        self.turnos_globales   = []   # turnos "Todos" (compartidos)
        self.turnos_por_ambito = {}   # {ambito_lower: [turnos]} exclusivos
        self.turnos_catalogo   = {}   # {nombre_turno: turno} para buscar por nombre

        for row in range(4, ws.max_row + 1):
            if not ws.cell(row=row, column=2).value:   # sin nombre de turno → fin
                continue

            ambito   = str(ws.cell(row=row, column=1).value or "todos").strip().lower()
            turno    = str(ws.cell(row=row, column=2).value).strip()
            h_ini    = int(ws.cell(row=row, column=3).value or 0)
            h_fin    = int(ws.cell(row=row, column=4).value or 0)
            duracion = int(ws.cell(row=row, column=5).value or 0)

            cobertura_24 = []
            for hora in range(24):
                v = ws.cell(row=row, column=6 + hora).value
                cobertura_24.append(1 if (v and float(v) > 0) else 0)

            if sum(cobertura_24) == 0:    # turno vacío → ignorar
                continue

            # Turno nocturno: h_fin definido y menor que h_ini
            # Ejemplo: ini=20, fin=4 → cubre 20-23 del día N y 0-3 del día N+1
            es_nocturno = (h_fin > 0 and h_fin < h_ini)

            # ── Hora inicio/fin del turno: SIEMPRE desde la cobertura H0…H23 ──
            # Las columnas C/D de la hoja Turnos solo sirven para detectar un
            # turno nocturno (fin < inicio). Para los demás, la hora real del
            # turno es la primera y la última hora marcada en H0…H23: es lo que
            # usa el LP, lo que se filtra contra la ventana operativa de la
            # tienda (Data cleansing marcas T/U o el default 11-23) y, por lo
            # tanto, lo que debe salir en Ingreso/Salida y usarse para buscar
            # drivers disponibles. Si C/D están vacíos o no coinciden, manda la
            # cobertura y se avisa.
            if not es_nocturno:
                horas_cob = [h for h in range(24) if cobertura_24[h] == 1]
                ini_cob, fin_cob = horas_cob[0], horas_cob[-1]   # fin inclusivo
                if (h_ini, h_fin) != (ini_cob, fin_cob):
                    if h_ini or h_fin:
                        print(f"  ⚠️  Turno '{turno}': columnas C/D dicen {h_ini}h-{h_fin}h "
                              f"pero la cobertura H0…H23 es {ini_cob}h-{fin_cob}h "
                              f"→ se usa la cobertura")
                    else:
                        print(f"  ℹ️  Turno '{turno}': sin hora inicio/fin en C/D "
                              f"→ derivadas de la cobertura: {ini_cob}h-{fin_cob}h")
                    h_ini, h_fin = ini_cob, fin_cob

            if es_nocturno:
                cobertura_30 = [0] * 30
                for h in range(h_ini, 24):
                    cobertura_30[h] = 1
                for h in range(0, h_fin):
                    cobertura_30[24 + h] = 1   # slot 24 = hora 0 de mañana
                cobertura = cobertura_30
            else:
                cobertura = cobertura_24 + [0] * 6   # padding a 30 slots

            _t = {
                "turno"    : turno,
                "hora_ini" : h_ini,
                "hora_fin" : h_fin,
                "duracion" : duracion if duracion > 0 else sum(cobertura[:24]),
                "cobertura": cobertura,   # siempre 30 slots
                "nocturno" : es_nocturno,
                "ambito"   : ambito,
            }

            if ambito in ("", "todos", "todas", "general"):
                self.turnos_globales.append(_t)
            else:
                self.turnos_por_ambito.setdefault(ambito, []).append(_t)

            if turno in self.turnos_catalogo:
                print(f"  ⚠️  Turno '{turno}' está repetido en la hoja Turnos "
                      f"→ se conserva la primera definición")
            else:
                self.turnos_catalogo[turno] = _t

        n_nocturnos = sum(1 for t in self.turnos_globales if t.get("nocturno"))
        print(f"  Turnos globales definidos: {len(self.turnos_globales)} ({n_nocturnos} nocturnos cruzando medianoche)")
        for _amb, _lst in sorted(self.turnos_por_ambito.items()):
            _durs = ", ".join(f"{d}h" for d in sorted({t["duracion"] for t in _lst}))
            print(f"  Turnos exclusivos de '{_amb}': {len(_lst)} ({_durs}) "
                  f"— se suman a los globales solo para esa marca/polígono")
        for t in self.turnos_globales + [x for _l in self.turnos_por_ambito.values() for x in _l]:
            horas_activas = [h for h in range(24) if t["cobertura"][h] == 1]
            slots_sig     = [h-24 for h in range(24,30) if t["cobertura"][h] == 1]
            tag_noc = f" 🌙→{slots_sig}" if slots_sig else ""
            tag_amb = "" if t["ambito"] in ("", "todos", "todas", "general") else f"  [{t['ambito']}]"
            print(f"    · {t['turno']:20s} {t['hora_ini']:02d}h-{t['hora_fin']:02d}h  dur={t['duracion']}h  horas_activas(día)={horas_activas}{tag_noc}{tag_amb}")

        # ── Productividad (dos filas: global para moto/todos, micro para turnos 3h) ───
        ws = wb["Productividad"]
        self.productividad_ciudad = {}           # {ciudad_lower: [24 floats]}
        self.productividad_micro  = [0.0] * 24

        # Detectar fila de headers buscando "H0" en cualquier celda, y la columna base
        fila_header = None
        col_base    = None   # columna donde está H0
        col_label   = None   # columna donde está la etiqueta (Polígono/Todos/etc.)

        for r in range(1, ws.max_row + 1):
            for c in range(1, ws.max_column + 1):
                v = ws.cell(row=r, column=c).value
                if v is not None and str(v).strip().upper() == "H0":
                    fila_header = r
                    col_base    = c        # columna de H0
                    col_label   = c - 1 if c > 1 else 1  # columna inmediatamente anterior
                    break
            if fila_header:
                break

        if fila_header is None:
            print(f"  ⚠️  No se encontró header 'H0' en hoja Productividad — productividad=0")
        else:
            print(f"  [Productividad] header en fila {fila_header}, H0 en col {col_base}, etiqueta en col {col_label}")
            for r in range(fila_header + 1, ws.max_row + 1):
                label = ws.cell(row=r, column=col_label).value
                if not label:
                    continue
                label_str = str(label).strip().lower()
                vals = []
                for h in range(24):
                    raw = ws.cell(row=r, column=col_base + h).value
                    try:
                        vals.append(float(raw) if raw is not None else 0.0)
                    except (ValueError, TypeError):
                        vals.append(0.0)
                pico = max(vals)
                if label_str == "micromovilidad":
                    self.productividad_micro = vals
                    print(f"    → micromovilidad  pico={pico:.2f}")
                elif len(label_str) <= 40 and not label_str.startswith("⚠") and not label_str.startswith("importante"):
                    # Ciudad (lima, arequipa, cusco, o cualquier nueva que se agregue)
                    self.productividad_ciudad[label_str] = vals
                    print(f"    → ciudad='{label_str}'  pico={pico:.2f}  primeras_horas={[round(v,2) for v in vals[:6]]}")
                else:
                    print(f"    ⚠ fila ignorada (etiqueta no reconocida): '{label_str[:40]}'")
                    continue

        if not self.productividad_ciudad:
            print("  ⚠ No se cargó ninguna fila de ciudad en Productividad — modelo usará productividad=0")
        for ciu, vals in self.productividad_ciudad.items():
            print(f"  Productividad '{ciu}' cargada : pico={max(vals):.1f} pedidos/driver/hora")
        print(f"  Productividad micro (3h)      : pico={max(self.productividad_micro):.1f} pedidos/driver/hora")

        # ── Ingresos por marca ─────────────────────────────────────────────
        self.ingresos_marca = {}
        if "Ingresos" in wb.sheetnames:
            ws_ing = wb["Ingresos"]
            for row in ws_ing.iter_rows(min_row=2, values_only=True):
                marca_ing   = row[0]
                ingreso_ing = row[2]
                if not marca_ing or ingreso_ing is None:
                    continue
                self.ingresos_marca[str(marca_ing).strip()] = abs(float(ingreso_ing))
            print(f"  Ingresos por marca cargados  : {len(self.ingresos_marca)} marcas")
        else:
            print(f"  ⚠️  Hoja 'Ingresos' no encontrada — usando ingreso global para todas las marcas")

        wb.close()

    # ── Carga de demanda ──────────────────────────────────────────────────

    def _acumular_tiendas(self, ws, idx):
        """
        Lee una hoja con estructura idéntica a predicciones_hora y acumula pedidos
        por (marca, tienda, fecha, hora). Retorna:
          - demanda_est  : {(clave, fecha_str): [24 floats]}  — estimados
          - demanda_hist : {(clave, fecha_str): [24 floats]}  — históricos
          - tiendas_map  : {clave: (marca, tienda)}
        """
        i_marca = idx.get("Marca",            0)
        i_tda   = idx.get("Tienda",           1)
        i_fecha = idx.get("Fecha",            idx.get("fecha_promesa",    3))
        i_hora  = idx.get("Hora",             idx.get("hora_dia",         4))
        i_pred  = idx.get("Pedidos_Estimados",
                    idx.get("Pedidos_Baseline",
                        idx.get("pedidos_predichos", 5)))
        i_tipo  = idx.get("Tipo",             None)

        acum      = defaultdict(lambda: defaultdict(float))
        acum_hist = defaultdict(lambda: defaultdict(float))
        tmap      = {}

        for row in ws.iter_rows(min_row=2, values_only=True):
            marca   = row[i_marca]
            tienda  = row[i_tda]
            fecha   = row[i_fecha]
            hora    = row[i_hora]
            pedidos = row[i_pred]
            tipo    = row[i_tipo] if i_tipo is not None else None

            if not marca or not tienda or fecha is None or hora is None:
                continue

            es_hist = tipo and str(tipo).strip().lower() == "historico"

            m = str(marca).strip()
            t = str(tienda).strip()
            clave = f"{m} {t}"
            tmap[clave] = (m, t)

            if hasattr(fecha, "date"):
                fecha_str = str(fecha.date())
            elif hasattr(fecha, "year"):
                fecha_str = str(fecha)[:10]
            else:
                try:
                    from datetime import datetime as _dt
                    _dt.strptime(str(fecha)[:10], "%Y-%m-%d")
                    fecha_str = str(fecha)[:10]
                except Exception:
                    continue

            hora_int = int(hora)
            ped      = float(pedidos) if pedidos else 0.0

            if es_hist:
                acum_hist[(clave, fecha_str)][hora_int] += ped
            else:
                acum[(clave, fecha_str)][hora_int] += ped

        demanda_est  = {k: [v.get(h, 0.0) for h in range(24)] for k, v in acum.items()}
        demanda_hist = {k: [v.get(h, 0.0) for h in range(24)] for k, v in acum_hist.items()}
        return demanda_est, demanda_hist, tmap

    def _cargar_demanda(self):
        """
        Lee hoja 'predicciones_hora' del forecast.

        Granularidad:
          - Poligono != "Tienda" → clave = valor de Poligono  (estimación a nivel polígono)
          - Poligono == "Tienda" → clave = "Marca Tienda"     (estimación a nivel tienda)

        También carga desde la hoja Resumen:
          - self.cobertura_100     : set de claves que requieren ≥1 driver en horas activas
        """
        print(f"\n📂 Leyendo demanda del forecast...")
        wb = load_workbook(self.archivo_forecast, data_only=True, read_only=True)

        # ── Leer hoja Resumen para cobertura_100 ─────────────────────────────
        # Cols: A=Tipo, B=Poligono, C=Marca, D=Tienda, I=cobertura_100
        # Los horarios operativos se leen desde Google Sheets en _cargar_horarios_operativos
        self.cobertura_100 = set()   # claves "Marca Tienda" con restricción ≥1 driver

        ws_res = wb["Resumen"]
        headers_res = [str(c.value).strip() if c.value else ""
                       for c in next(ws_res.iter_rows(min_row=1, max_row=1))]
        idx = {h: i for i, h in enumerate(headers_res)}

        i_poli  = idx.get("Poligono", 1)
        i_marca = idx.get("Marca",    2)
        i_tda   = idx.get("Tienda",   3)

        # ── Leer cobertura_100 desde predicciones_hora col I ────────────────
        ws_ph = wb["predicciones_hora"]
        headers_ph = [str(c.value).strip() if c.value else ""
                      for c in next(ws_ph.iter_rows(min_row=1, max_row=1))]
        idx_ph = {h: i for i, h in enumerate(headers_ph)}

        i_ph_marca  = idx_ph.get("Marca",         0)
        i_ph_tda    = idx_ph.get("Tienda",         1)
        i_ph_poli   = idx_ph.get("Poligono",       2)
        i_ph_cob    = idx_ph.get("cobertura_100", None)
        i_ph_p100   = idx_ph.get("Pedidos al 100%", None)
        i_ph_pl     = idx_ph.get("PL",            None)
        i_ph_super  = idx_ph.get("Supervisor", idx_ph.get("Super", None))

        # cobertura_100 se carga exclusivamente desde Google Sheets (_cargar_horarios_operativos)

        # ── "Pedidos al 100%" se carga desde Google Sheets en _cargar_horarios_operativos ──
        self.pedidos_al_100 = set()   # claves que usan ratio_cobertura_tiendas_especiales

        # ── Leer PL y Super por polígono ────────────────────────────────────
        self.pl_super_map = {}   # poligono/clave → (PL, Super)
        if i_ph_pl is not None or i_ph_super is not None:
            for row in ws_ph.iter_rows(min_row=2, values_only=True):
                poli  = row[i_ph_poli]
                marca = row[i_ph_marca]
                tda   = row[i_ph_tda]
                if not poli: continue
                poli_str = str(poli).strip()
                pl_val    = str(row[i_ph_pl]).strip()    if i_ph_pl    is not None and row[i_ph_pl]    is not None else ""
                super_val = str(row[i_ph_super]).strip() if i_ph_super is not None and row[i_ph_super] is not None else ""

                if poli_str == "Tienda" and marca and tda:
                    # Clave = "Marca Tienda" (y también sin sufijo POS para lookup fácil)
                    clave = f"{str(marca).strip()} {str(tda).strip()}"
                    if clave not in self.pl_super_map:
                        self.pl_super_map[clave] = (pl_val, super_val)
                    # Si termina en " POS", guardar también la versión base
                    if clave.endswith(" POS"):
                        clave_base = clave[:-4].strip()
                        if clave_base not in self.pl_super_map:
                            self.pl_super_map[clave_base] = (pl_val, super_val)
                else:
                    if poli_str not in self.pl_super_map:
                        self.pl_super_map[poli_str] = (pl_val, super_val)

        print(f"  Tiendas con cobertura_100=si : {len(self.cobertura_100)}")
        print(f"  Tiendas con Pedidos al 100%  : {len(self.pedidos_al_100)}")

        # ── Leer demanda por hora ────────────────────────────────────────────
        ws = wb["predicciones_hora"]
        # Índices ya detectados arriba (i_ph_marca, i_ph_tda, i_ph_poli)
        i_ph_fecha  = idx_ph.get("Fecha",              idx_ph.get("fecha_promesa",     3))
        i_ph_hora   = idx_ph.get("Hora",               idx_ph.get("hora_dia",          4))
        i_ph_pred   = idx_ph.get("Pedidos_Estimados",  idx_ph.get("pedidos_predichos", 5))
        i_ph_tipo   = idx_ph.get("Tipo",               None)

        # acumuladores separados para Estimado e Historico
        acum              = defaultdict(lambda: defaultdict(float))
        acum_hist         = defaultdict(lambda: defaultdict(float))
        demanda_por_marca = defaultdict(lambda: defaultdict(float))  # (clave, fecha) → {marca: pedidos}
        claves_tienda     = set()    # claves que vienen de Poligono=="Tienda"
        poligono_tiendas  = defaultdict(set)  # poligono → {(marca, tienda)}

        for row in ws.iter_rows(min_row=2, values_only=True):
            marca    = row[i_ph_marca]
            tienda_n = row[i_ph_tda]
            poligono = row[i_ph_poli]
            fecha    = row[i_ph_fecha]
            hora     = row[i_ph_hora]
            pedidos  = row[i_ph_pred]
            tipo_row = row[i_ph_tipo] if i_ph_tipo is not None else None

            if poligono is None or fecha is None or hora is None:
                continue

            es_historico = tipo_row and str(tipo_row).strip().lower() == "historico"

            # Determinar clave de agrupación para demanda de optimización
            poli_str = str(poligono).strip()
            if poli_str == "Tienda" and marca and tienda_n:
                m = str(marca).strip()
                t = str(tienda_n).strip()
                clave = f"{m} {t}"
                claves_tienda.add(clave)
            else:
                clave = poli_str
                # Acumular tiendas que pertenecen a este polígono
                if marca and tienda_n:
                    poligono_tiendas[poli_str].add((str(marca).strip(), str(tienda_n).strip()))

            # Normalizar fecha a string YYYY-MM-DD
            if hasattr(fecha, "date"):
                fecha_str = str(fecha.date())
            elif hasattr(fecha, "year"):
                fecha_str = str(fecha)[:10]
            else:
                try:
                    from datetime import datetime as _dt
                    _dt.strptime(str(fecha)[:10], "%Y-%m-%d")
                    fecha_str = str(fecha)[:10]
                except Exception:
                    continue

            hora_int = int(hora)
            pedidos  = float(pedidos) if pedidos else 0.0

            if es_historico:
                acum_hist[(clave, fecha_str)][hora_int] += pedidos
            else:
                acum[(clave, fecha_str)][hora_int] += pedidos
                if marca:
                    demanda_por_marca[(clave, fecha_str)][str(marca).strip()] += pedidos

            # Demanda estimada — una entrada por fecha específica
        self.demanda = {}
        for (clave, fecha_str), horas_dict in acum.items():
            self.demanda[(clave, fecha_str)] = [horas_dict.get(h, 0.0) for h in range(24)]

        # Demanda por marca por (clave, fecha) — para calcular ingreso ponderado en polígonos
        self.demanda_por_marca = {k: dict(v) for k, v in demanda_por_marca.items()}

        # Demanda histórica — misma estructura, solo para hoja Pedidos por hora
        self.demanda_historica = {}
        for (clave, fecha_str), horas_dict in acum_hist.items():
            self.demanda_historica[(clave, fecha_str)] = [horas_dict.get(h, 0.0) for h in range(24)]

        # Separar claves de polígono vs tienda (para optimización)
        todas_claves   = {k[0] for k in self.demanda}
        self.poligonos = sorted(todas_claves - claves_tienda)
        self.fechas    = sorted({k[1] for k in self.demanda})

        # Mapa polígono → conjunto de (marca, tienda) que lo componen
        self.poligono_tiendas_map = {k: v for k, v in poligono_tiendas.items()}

        # Demanda por tienda desde predicciones_hora — todas las combinaciones Marca+Tienda
        ws_pred = wb["predicciones_hora"]
        self.demanda_tienda, self.demanda_tienda_hist, tiendas_map =             self._acumular_tiendas(ws_pred, idx_ph)
        self.tiendas     = sorted(tiendas_map.keys())
        self.tiendas_map = tiendas_map

        # Demanda por tienda desde baseline_sin_mult (misma estructura)
        if "baseline_sin_mult" in wb.sheetnames:
            ws_base = wb["baseline_sin_mult"]
            headers_base = [str(c.value).strip() if c.value else ""
                            for c in next(ws_base.iter_rows(min_row=1, max_row=1))]
            idx_base = {h: i for i, h in enumerate(headers_base)}
            self.demanda_baseline, self.demanda_baseline_hist, baseline_map =                 self._acumular_tiendas(ws_base, idx_base)
            self.tiendas_baseline     = sorted(baseline_map.keys())
            self.tiendas_baseline_map = baseline_map
            print(f"  Tiendas en baseline   : {len(self.tiendas_baseline)}")
        else:
            self.demanda_baseline      = {}
            self.demanda_baseline_hist = {}
            self.tiendas_baseline      = []
            self.tiendas_baseline_map  = {}
            print(f"  ⚠️  Hoja 'baseline_sin_mult' no encontrada — hoja omitida")

        print(f"  Polígonos a optimizar : {len(self.poligonos)}")
        print(f"  Tiendas en forecast   : {len(self.tiendas)}")
        print(f"  Fechas estimadas      : {len(self.fechas)} ({self.fechas[0] if self.fechas else 'N/A'} → {self.fechas[-1] if self.fechas else 'N/A'})")
        print(f"  Fechas históricas     : {len({k[1] for k in self.demanda_historica})}")

        if self.demanda:
            ejemplo_key = list(self.demanda.keys())[0]
            ejemplo_val = self.demanda[ejemplo_key]
            print(f"  Muestra — {ejemplo_key[0]} / {ejemplo_key[1]}: total={sum(ejemplo_val):.1f} pedidos")
        else:
            print("  ⚠️  DEMANDA VACÍA — verifica la hoja 'predicciones_hora' del forecast")
        wb.close()

        # Verificar marcas faltantes en hoja Ingresos y completar si es necesario
        self._verificar_y_completar_ingresos()

        # Cargar horarios operativos y depurar demanda fuera de horario
        self._cargar_horarios_operativos()
        self._construir_ventanas_activas()
        self._construir_origen_map()
        self._cargar_festivos()
        self._cargar_disponibilidad_drivers()
        self._cargar_scores_drivers()
        self._depurar_demanda()

    # ── Utilidades ────────────────────────────────────────────────────────

    def _cargar_disponibilidad_drivers(self):
        """
        Lee la hoja 'Disponibilidad' del Google Sheets de Base Driver y construye
        self.drivers_disponibilidad: lista de dicts con DNI, nombre, horario por día
        (isoweekday 1=Lun..7=Dom) y lista de números de zona preferida [1,2,3].

        También inicializa self.asignaciones_dia: {dni: {fecha_str: n_turnos}}
        para controlar el límite de turnos por driver por día.
        """
        import urllib.request
        import csv
        import io
        import ssl

        SHEET_ID = __import__('os').environ['PLAN_HOJA_A']
        GID      = "2062320844"
        url      = (f"https://docs.google.com/spreadsheets/d/{SHEET_ID}"
                    f"/export?format=csv&gid={GID}")

        print(f"\n📂 Leyendo disponibilidad de drivers desde Google Sheets...")
        self.drivers_disponibilidad = []
        self.asignaciones_dia        = defaultdict(lambda: defaultdict(int))
        self._alertas_zona_sin_mapear = set()  # turnos sin zona mapeada en Data cleansing

        # Índices fijos (0-based):
        # A=0 Timestamp, B=1 DNI, C=2 Nombre
        # D=3 Lun_ini, E=4 Lun_fin, F=5 Mar_ini, G=6 Mar_fin
        # H=7 Mie_ini, I=8 Mie_fin, J=9 Jue_ini, K=10 Jue_fin
        # L=11 Vie_ini, M=12 Vie_fin, N=13 Sab_ini, O=14 Sab_fin
        # P=15 Dom_ini, Q=16 Dom_fin
        # R=17 Preferencia1, S=18 Preferencia2, T=19 Preferencia3
        DIA_COLS = {
            1: (3,  4),   # Lunes
            2: (5,  6),   # Martes
            3: (7,  8),   # Miércoles
            4: (9,  10),  # Jueves
            5: (11, 12),  # Viernes
            6: (13, 14),  # Sábado
            7: (15, 16),  # Domingo
        }
        PREF_COLS = [17, 18, 19]

        def _parse_hora_disp(val):
            """Convierte 'HH:MM' o número a hora entera. Devuelve None si vacío."""
            s = str(val).strip() if val else ""
            if not s:
                return None
            if ":" in s:
                try:
                    return int(s.split(":")[0])
                except ValueError:
                    return None
            try:
                return int(float(s))
            except ValueError:
                return None

        def _zona_num(texto):
            """Extrae el número de zona de cualquier formato 'Zona N ...'."""
            m = re.search(r'Zona\s+(\d+)', str(texto), re.IGNORECASE)
            return int(m.group(1)) if m else None

        try:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode    = ssl.CERT_NONE

            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
                contenido = resp.read().decode("utf-8")

            filas = list(csv.reader(io.StringIO(contenido)))
            print(f"  Filas leídas (incluye header): {len(filas)}")

            # Primera pasada: acumular todas las filas por DNI para quedarse
            # solo con la más reciente (mayor Timestamp, col A=0)
            from datetime import datetime as _dt2
            filas_por_dni = {}  # {dni: (timestamp, row)}

            for row in filas[1:]:
                if len(row) < 3:
                    continue
                dni    = str(row[1]).strip()
                nombre = str(row[2]).strip()
                if not dni or not nombre:
                    continue

                # Parsear timestamp (col A) para comparar recencia
                ts_raw = str(row[0]).strip() if row[0] else ""
                ts = None
                for fmt in ("%d/%m/%Y %H:%M", "%m/%d/%Y %H:%M",
                            "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
                    try:
                        ts = _dt2.strptime(ts_raw, fmt)
                        break
                    except ValueError:
                        continue

                # Si no se pudo parsear el timestamp, usar epoch como fallback
                if ts is None:
                    from datetime import datetime as _dt3
                    ts = _dt3(1970, 1, 1)

                # Conservar solo el registro más reciente por DNI
                if dni not in filas_por_dni or ts > filas_por_dni[dni][0]:
                    filas_por_dni[dni] = (ts, row)

            # Segunda pasada: construir drivers_disponibilidad con el registro más reciente
            for dni, (_, row) in filas_por_dni.items():
                nombre = str(row[2]).strip()

                # Horario por día de semana
                horario_dia = {}
                for iso_day, (ci, cf) in DIA_COLS.items():
                    if ci < len(row) and cf < len(row):
                        h_ini = _parse_hora_disp(row[ci])
                        h_fin = _parse_hora_disp(row[cf])
                        if h_ini is not None and h_fin is not None:
                            horario_dia[iso_day] = (h_ini, h_fin)

                # Zonas preferidas (solo las que tienen valor)
                zonas = []
                for ci in PREF_COLS:
                    if ci < len(row):
                        z = _zona_num(row[ci])
                        if z is not None:
                            zonas.append(z)

                if not horario_dia and not zonas:
                    continue  # fila sin datos útiles

                self.drivers_disponibilidad.append({
                    "dni":         dni,
                    "nombre":      nombre,
                    "horario_dia": horario_dia,  # {iso_day: (h_ini, h_fin)}
                    "zonas":       zonas,        # [1, 2, 3] en orden de preferencia
                })

            n_raw  = len(filas) - 1
            n_uniq = len(self.drivers_disponibilidad)
            print(f"  ✅ {n_uniq} drivers cargados (de {n_raw} registros — {n_raw - n_uniq} duplicados descartados)")

        except Exception as e:
            print(f"  ⚠️  No se pudo cargar disponibilidad de drivers: {e}")
            import traceback
            traceback.print_exc()

    def _cargar_scores_drivers(self):
        """
        Lee la hoja 'Extract 1' del Google Sheets de Score Driver y construye
        self.scores_drivers: {dni: score_ponderado}

        Fórmula:
          - Solo registros de los últimos 45 días
          - Peso por recencia: e^(-0.03 * días_atrás)
          - score_ponderado = sum(score_i * peso_i) / sum(peso_i)
          - Drivers sin registros o nuevos: score por defecto = 70

        Columnas fijas (0-based):
          A=0 fecha_creacion, F=5 numero_documento (DNI), I=8 score
        """
        import urllib.request
        import csv
        import io
        import ssl
        import math
        from datetime import datetime as _dt, date as _date

        SHEET_ID = __import__('os').environ['PLAN_HOJA_B']
        GID      = "1234666623"
        url      = (f"https://docs.google.com/spreadsheets/d/{SHEET_ID}"
                    f"/export?format=csv&gid={GID}")

        SCORE_DEFAULT  = 70
        DIAS_LIMITE    = 45
        LAMBDA_DECAY   = 0.03

        print(f"\n📂 Leyendo scores de drivers desde Google Sheets...")
        self.scores_drivers = {}  # {dni: score_ponderado}

        try:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode    = ssl.CERT_NONE

            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
                contenido = resp.read().decode("utf-8")

            filas = list(csv.reader(io.StringIO(contenido)))
            print(f"  Filas leídas (incluye header): {len(filas)}")

            hoy = _date.today()

            # Acumular registros por DNI: {dni: [(peso, score), ...]}
            registros = {}

            for row in filas[1:]:
                if len(row) < 9:
                    continue
                fecha_raw = row[0].strip()
                dni       = row[5].strip()
                score_raw = row[8].strip()

                if not fecha_raw or not dni or not score_raw:
                    continue

                # Parsear fecha
                fecha_dt = None
                for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%d/%m/%Y"):
                    try:
                        fecha_dt = _dt.strptime(fecha_raw, fmt).date()
                        break
                    except ValueError:
                        continue
                if fecha_dt is None:
                    continue

                dias_atras = (hoy - fecha_dt).days
                if dias_atras < 0 or dias_atras > DIAS_LIMITE:
                    continue

                try:
                    score_val = float(score_raw)
                except ValueError:
                    continue

                peso = math.exp(-LAMBDA_DECAY * dias_atras)
                registros.setdefault(dni, []).append((peso, score_val))

            # Calcular score ponderado por DNI
            for dni, pesos_scores in registros.items():
                suma_pesos  = sum(p for p, _ in pesos_scores)
                suma_pond   = sum(p * s for p, s in pesos_scores)
                self.scores_drivers[dni] = suma_pond / suma_pesos if suma_pesos > 0 else SCORE_DEFAULT

            print(f"  ✅ {len(self.scores_drivers)} drivers con score calculado")
            if self.scores_drivers:
                scores = list(self.scores_drivers.values())
                print(f"     Score promedio global: {sum(scores)/len(scores):.1f} | "
                      f"Mín: {min(scores):.1f} | Máx: {max(scores):.1f}")

        except Exception as e:
            print(f"  ⚠️  No se pudo cargar scores: {e}")
            import traceback
            traceback.print_exc()

    def _asignar_driver(self, pl_val, tienda_col, fecha_date, hora_ini, hora_fin_excl):
        """
        Busca y asigna un driver disponible para el turno dado.

        Parámetros:
          pl_val       : nombre del polígono Paul (col G de Resumen de turnos)
          tienda_col   : valor de col H de Resumen de turnos ("-" si es polígono puro)
          fecha_date   : objeto date del turno
          hora_ini     : hora de inicio del turno (inclusiva)
          hora_fin_excl: hora de fin del turno (exclusiva, = hora_fin_slot + 1)

        Retorna: (nombre, dni) del driver asignado, o ("", "") si no hay match.

        Lógica de zona (flujo diferenciado):
          - tienda_col != "-" → clave = tienda_col (ya es "marca local") → zona_por_tienda
          - tienda_col == "-" → es polígono puro → clave = pl_val → zona_por_poligono

        Lógica de match:
          1. El driver tiene disponibilidad ese día de semana
          2. driver_ini <= hora_ini  Y  driver_fin >= hora_fin_excl
          3. La zona del turno está en las preferencias del driver
             (si zona_turno es None: no filtra, asigna igual)
          4. El driver no excede max_turnos_dia ese día calendario

        Extensibilidad: max_turnos_dia=1 por ahora. Cuando exista un campo por
        driver que permita más turnos, reemplazar la constante por una consulta.
        """
        MAX_TURNOS_DIA = 1

        # Zona del turno — flujo diferenciado por tipo de turno
        es_poligono = (not tienda_col or tienda_col.strip() == "-")
        if es_poligono:
            zona_turno = self.zona_por_poligono.get(pl_val) if pl_val else None
        else:
            zona_turno = self.zona_por_tienda.get(tienda_col.strip())

        iso_day   = fecha_date.isoweekday()   # 1=Lun ... 7=Dom
        fecha_str = fecha_date.strftime("%Y-%m-%d")

        # ── Zona no mapeada → no asignar, registrar alerta ──
        if zona_turno is None:
            clave_turno = f"{pl_val or tienda_col} | {fecha_str} | {hora_ini}:00-{hora_fin_excl}:00"
            self._alertas_zona_sin_mapear.add(clave_turno)
            return "", "", "", []

        # ── Construir lista de candidatos válidos con su índice de preferencia ──
        # Un driver es candidato si:
        #   1. No excede MAX_TURNOS_DIA ese día
        #   2. Su ventana horaria cubre el turno completo
        #   3. Tiene la zona del turno en sus preferencias (obligatorio, nunca omitir)
        # El índice de preferencia (0=P1, 1=P2, 2=P3) determina la prioridad.
        candidatos = []

        for driver in self.drivers_disponibilidad:
            dni = driver["dni"]

            # ── Límite de turnos por día ──
            if self.asignaciones_dia[dni][fecha_str] >= MAX_TURNOS_DIA:
                continue

            # ── Disponibilidad horaria ese día ──
            rango = driver["horario_dia"].get(iso_day)
            if rango is None:
                continue
            d_ini, d_fin = rango
            if d_ini > hora_ini or d_fin < hora_fin_excl:
                continue

            # ── Zona preferida (obligatorio — sin preferencias o zona no declarada: descartar) ──
            if not driver["zonas"]:
                continue
            if zona_turno not in driver["zonas"]:
                continue
            idx_pref = driver["zonas"].index(zona_turno)

            candidatos.append((idx_pref, driver))

        if not candidatos:
            return "", "", "", []

        # Ordenar candidatos según el switch PRIORIZAR_PREFERENCIA_SOBRE_SCORE:
        #   True  → (preferencia ASC, score DESC): P1 gana sobre P2/P3, desempata score
        #   False → (score DESC): gana el mayor score sin importar nivel de preferencia
        SCORE_DEFAULT = 70
        if self.PRIORIZAR_PREFERENCIA_SOBRE_SCORE:
            candidatos.sort(key=lambda x: (
                x[0],                                                          # preferencia ASC
                -self.scores_drivers.get(x[1]["dni"], SCORE_DEFAULT)          # score DESC
            ))
        else:
            candidatos.sort(key=lambda x: (
                -self.scores_drivers.get(x[1]["dni"], SCORE_DEFAULT),         # score DESC
                x[0]                                                           # preferencia ASC (desempate)
            ))
        mejor       = candidatos[0][1]
        score_usado = self.scores_drivers.get(mejor["dni"], SCORE_DEFAULT)
        self.asignaciones_dia[mejor["dni"]][fecha_str] += 1
        return mejor["nombre"], mejor["dni"], round(score_usado, 2), candidatos

    def _construir_origen_map(self):
        """
        Construye self.origen_map: {clave_optimizacion: ciudad}
        - Tiendas directas: lookup directo en self.ciudad_gs
        - Polígonos: ciudad de cualquier tienda que lo componga
          (un polígono siempre pertenece a una sola ciudad)
        Fallback: string vacío.
        """
        self.origen_map = {}

        # Tiendas directas (Poligono=="Tienda" en predicciones_hora)
        for clave, (marca, tienda) in self.tiendas_map.items():
            ciudad = self.ciudad_gs.get((marca, tienda), "")
            if not ciudad and tienda.endswith(" POS"):
                ciudad = self.ciudad_gs.get((marca, tienda[:-4].strip()), "")
            self.origen_map[clave] = ciudad

        # Polígonos: tomar la ciudad de la primera tienda disponible
        for poligono, tiendas_set in self.poligono_tiendas_map.items():
            for (marca, tienda) in tiendas_set:
                ciudad = self.ciudad_gs.get((marca, tienda), "")
                if not ciudad and tienda.endswith(" POS"):
                    ciudad = self.ciudad_gs.get((marca, tienda[:-4].strip()), "")
                if ciudad:
                    self.origen_map[poligono] = ciudad
                    break

        n_con_origen = sum(1 for v in self.origen_map.values() if v)
        print(f"  Origen (ciudad) mapeado      : {n_con_origen}/{len(self.origen_map)} unidades")
        for k, v in list(self.origen_map.items())[:5]:
            print(f"  ORIGEN_MAP clave='{k}' → ciudad='{v}'")

        # ── Construir self.sin_micro ───────────────────────────────────────
        # Conjunto de claves de optimización donde NO se permiten turnos ≤3h.
        # Lookup: buscar (marca, tienda_sin_POS) en micro_gs.
        # Tiendas directas: aplica si Micromovilidad=No.
        # Polígonos: aplica SOLO si el 100% de sus tiendas tienen Micromovilidad=No.

        def _permite_micro(marca, tienda):
            """True = sí permite micro. Busca sin sufijo POS si no encuentra directamente."""
            resultado = self.micro_gs.get((marca, tienda))
            if resultado is None and tienda.endswith(" POS"):
                resultado = self.micro_gs.get((marca, tienda[:-4].strip()))
            return resultado if resultado is not None else True   # default: sí permite

        self.sin_micro = set()

        # Tiendas directas
        for clave, (marca, tienda) in self.tiendas_map.items():
            if not _permite_micro(marca, tienda):
                self.sin_micro.add(clave)

        # Polígonos: solo si el 100% de sus tiendas prohíben micro
        for poligono, tiendas_set in self.poligono_tiendas_map.items():
            if not tiendas_set:
                continue
            if all(not _permite_micro(m, t) for (m, t) in tiendas_set):
                self.sin_micro.add(poligono)

        n_sin_micro = len(self.sin_micro)
        print(f"  Sin micromovilidad (≤3h)     : {n_sin_micro} unidades")

    def _cargar_festivos(self):
        """
        Descarga la hoja 'Parametros por dia' (GID=0) del mismo Google Sheet
        y construye tres sets de fechas a excluir del promedio de capacidad:
          - self.festivos_nacionales : aplican a todos los polígonos
          - self.festivos_aqp        : aplican solo a polígonos con ciudad=Arequipa
          - self.festivos_cusco      : aplican solo a polígonos con ciudad=Cusco

        Columnas esperadas (0-based):
          B (índice 1) = fecha_creacion_orden  (formato D/M/YYYY)
          D (índice 3) = festivo_nacional       (0 = no festivo; cualquier otro valor = festivo)
          E (índice 4) = festivo_aqp
          F (índice 5) = festivo_cusco
        """
        import urllib.request
        import csv
        import io
        import ssl
        from datetime import datetime as _dt

        self.festivos_nacionales = set()
        self.festivos_aqp        = set()
        self.festivos_cusco      = set()

        GID      = "0"
        SHEET_ID = __import__('os').environ['PLAN_HOJA_C']
        url      = (f"https://docs.google.com/spreadsheets/d/{SHEET_ID}"
                    f"/export?format=csv&gid={GID}")

        print(f"\n📂 Leyendo festivos desde Google Sheets (GID=0)...")
        try:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode    = ssl.CERT_NONE

            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
                contenido = resp.read().decode("utf-8")

            filas = list(csv.reader(io.StringIO(contenido)))
            print(f"  Filas leídas (incluye header): {len(filas)}")

            for row in filas[1:]:
                if len(row) < 6:
                    continue
                fecha_raw = row[1].strip()   # col B
                fest_nac  = row[3].strip()   # col D
                fest_aqp  = row[4].strip()   # col E
                fest_cus  = row[5].strip()   # col F

                if not fecha_raw:
                    continue

                # Intentar parsear la fecha en los formatos más comunes
                fecha_dt = None
                for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%m/%d/%Y"):
                    try:
                        fecha_dt = _dt.strptime(fecha_raw, fmt)
                        break
                    except ValueError:
                        continue
                if fecha_dt is None:
                    continue

                fecha_str = fecha_dt.strftime("%Y-%m-%d")

                if fest_nac and fest_nac != "0":
                    self.festivos_nacionales.add(fecha_str)
                if fest_aqp and fest_aqp != "0":
                    self.festivos_aqp.add(fecha_str)
                if fest_cus and fest_cus != "0":
                    self.festivos_cusco.add(fecha_str)

            print(f"  ✅ Festivos cargados: "
                  f"{len(self.festivos_nacionales)} nacionales | "
                  f"{len(self.festivos_aqp)} Arequipa | "
                  f"{len(self.festivos_cusco)} Cusco")

        except Exception as e:
            print(f"  ⚠️  No se pudieron cargar festivos: {e}")
            print(f"     Todas las fechas se incluirán en los promedios")

    def _ambito_de_unidad(self, unidad, catalogo):
        """
        Clave de `catalogo` (claves en minúsculas) que aplica a esta unidad, o None.

          - Unidad tipo tienda: la clave del forecast es "Marca Tienda" → se busca
            por prefijo, de modo que "Tottus Angamos" cae en la marca "tottus".
          - Coincidencia exacta con el nombre de la unidad o del polígono.
          - Polígono cuyas tiendas son TODAS de la misma marca.

        Si nada coincide devuelve None y el llamador usa el valor genérico.
        """
        if not unidad or not catalogo:
            return None

        u = str(unidad).strip().lower()
        if u in catalogo:
            return u

        mejor = None
        for clave in catalogo:
            if u.startswith(str(clave).strip().lower() + " "):
                if mejor is None or len(clave) > len(mejor):
                    mejor = clave
        if mejor:
            return mejor

        if u.endswith(" pos"):
            return self._ambito_de_unidad(u[:-4].strip(), catalogo)

        tiendas = getattr(self, "poligono_tiendas_map", {}).get(str(unidad).strip())
        if tiendas:
            marcas_pol = {str(m).strip().lower() for m, _t in tiendas}
            if len(marcas_pol) == 1:
                m_unica = next(iter(marcas_pol))
                if m_unica in catalogo:
                    return m_unica
        return None

    def _marca_costo_especial(self, unidad=None):
        """Marca con tabla de costos propia que aplica a esta unidad, o None."""
        return self._ambito_de_unidad(unidad, getattr(self, "costos_turno_marca", None))

    def _turnos_de_unidad(self, unidad=None):
        """
        Turnos disponibles para una unidad: los globales (columna Polígono =
        "Todos" en la hoja Turnos) MÁS los definidos con el nombre de su marca
        o de su polígono. Las unidades sin ámbito propio solo ven los globales.
        """
        turnos = list(getattr(self, "turnos_globales", []))
        por_ambito = getattr(self, "turnos_por_ambito", None)
        if not por_ambito:
            return turnos
        ambito = self._ambito_de_unidad(unidad, por_ambito)
        if ambito:
            turnos = turnos + list(por_ambito[ambito])
        return turnos

    def _costo_por_duracion(self, duracion, unidad=None):
        """
        Costo por HORA de un driver según la duración del turno.

        Si la unidad pertenece a una marca con costos propios en la hoja Costos
        (p. ej. Tottus), usa esa tabla; todas las demás mantienen la genérica.
        Se aplica el primer escalón que cubre la duración (<=3h, <=4h, <=8h, ...).
        """
        marca = self._marca_costo_especial(unidad)
        tabla = self.costos_turno_marca[marca] if marca else self.costos_turno
        if not tabla:
            return 0.0
        for dur in sorted(tabla):
            if duracion <= dur:
                return tabla[dur]
        return tabla[max(tabla)]

    def _productividad_de_unidad(self, unidad=None):
        """
        Curva de productividad (24 valores) que aplica a la unidad:
        la fila de la hoja Productividad con el nombre de su marca si existe
        (p. ej. "Tottus"); si no, la de su ciudad, como siempre.
        """
        tabla = getattr(self, "productividad_ciudad", {}) or {}
        clave = self._ambito_de_unidad(unidad, tabla)
        if clave is None:
            clave = str(getattr(self, "origen_map", {}).get(unidad, "") or "").strip().lower()
        return tabla.get(clave) or next(iter(tabla.values()), [0.0] * 24)

    def _ingreso_de_marca(self, marca):
        """Busca el ingreso de una marca (insensible a mayúsculas). Fallback: global B4."""
        marca_norm = str(marca).strip().lower()
        for k, v in self.ingresos_marca.items():
            if k.lower() == marca_norm:
                return v
        return self.ingreso_por_pedido

    def _get_ingreso(self, poligono, fecha):
        """
        Retorna el ingreso por pedido efectivo para (poligono, fecha).
        - Tienda (clave en tiendas_map): ingreso de la marca directamente.
        - Polígono: promedio ponderado por pedidos estimados de las marcas que lo componen.
        Fallback siempre: self.ingreso_por_pedido (global de Costos B4).
        """
        # Caso tienda: la marca ya está en tiendas_map
        if poligono in self.tiendas_map:
            marca = self.tiendas_map[poligono][0]
            return self._ingreso_de_marca(marca)

        # Caso polígono: promedio ponderado por demanda de cada marca
        marcas_dem = self.demanda_por_marca.get((poligono, fecha), {})
        total = sum(marcas_dem.values())
        if total == 0:
            return self.ingreso_por_pedido

        return sum(ped * self._ingreso_de_marca(marca)
                   for marca, ped in marcas_dem.items()) / total

    def _verificar_y_completar_ingresos(self):
        """
        Detecta marcas presentes en el forecast pero ausentes en la hoja 'Ingresos'
        del archivo de parámetros. Las escribe al final de esa hoja en naranja
        con el valor global (B4 de Costos) y notifica en consola.
        """
        # Recopilar todas las marcas del forecast
        marcas_forecast = set()
        for marcas_dict in self.demanda_por_marca.values():
            marcas_forecast.update(marcas_dict.keys())

        # Detectar faltantes (insensible a mayúsculas)
        marcas_ing_norm = {k.lower() for k in self.ingresos_marca}
        marcas_faltantes = sorted(
            m for m in marcas_forecast if m.lower() not in marcas_ing_norm
        )

        if not marcas_faltantes:
            print(f"  ✅ Todas las marcas tienen ingreso definido en hoja 'Ingresos'")
            return

        print(f"\n  ⚠️  {len(marcas_faltantes)} marca(s) sin ingreso definido — "
              f"se agregan a hoja 'Ingresos' con valor global S/{self.ingreso_por_pedido}:")
        for m in marcas_faltantes:
            print(f"     · {m} → S/{self.ingreso_por_pedido} (valor global — actualizar contrato)")
            self.ingresos_marca[m] = self.ingreso_por_pedido   # usar fallback en el modelo

        # Escribir al final de la hoja Ingresos en el archivo de parámetros
        try:
            wb = load_workbook(self.archivo_parametros)
            if "Ingresos" not in wb.sheetnames:
                wb.close()
                return
            ws   = wb["Ingresos"]
            bord = Border(left=Side(style="thin"), right=Side(style="thin"),
                          top=Side(style="thin"),  bottom=Side(style="thin"))
            fill_nar = PatternFill("solid", start_color="FCE4D6")
            font_nar = Font(name="Arial", size=10, bold=True, color="843C0C")

            primera_vacia = ws.max_row + 1
            for marca_falt in marcas_faltantes:
                for col, val in enumerate([marca_falt, "—", self.ingreso_por_pedido], 1):
                    c = ws.cell(row=primera_vacia, column=col, value=val)
                    c.font   = font_nar
                    c.fill   = fill_nar
                    c.border = bord
                primera_vacia += 1

            wb.save(self.archivo_parametros)
            print(f"  📝 Marcas escritas en hoja 'Ingresos' de "
                  f"{os.path.basename(self.archivo_parametros)} — actualiza los valores antes de volver a correr")
        except Exception as e:
            print(f"  ❌ No se pudo escribir en parámetros: {e}")

    def _cargar_horarios_operativos(self):
        """
        Lee la hoja 'Data cleansing marcas' del Google Sheets público y construye
        self.horarios_gs: {(marca, tienda): (h_ini, h_fin)}
        Columnas fijas: K=10, L=11, T=19, U=20 (0-based)
        """
        import urllib.request
        import csv
        import io

        GID      = "1654768385"
        SHEET_ID = __import__('os').environ['PLAN_HOJA_C']
        url      = (f"https://docs.google.com/spreadsheets/d/{SHEET_ID}"
                    f"/export?format=csv&gid={GID}")

        print(f"\n📂 Leyendo horarios operativos desde Google Sheets...")
        self.horarios_gs      = {}
        self.ciudad_gs        = {}   # {(marca, tienda): ciudad}
        self.micro_gs         = {}   # {(marca, tienda): bool}  True = permite micro
        self.zona_por_poligono = {}  # {nombre_poligono_paul: numero_zona_int}
        self.zona_por_tienda   = {}  # {"marca local": numero_zona_int}

        try:
            import ssl
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode    = ssl.CERT_NONE

            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30, context=ctx) as resp:
                contenido = resp.read().decode("utf-8")

            print(f"  CSV descargado: {len(contenido)} bytes")

            todas_filas = list(csv.reader(io.StringIO(contenido)))
            print(f"  Total filas en CSV (incluye header): {len(todas_filas)}")

            if not todas_filas:
                print(f"  ❌ CSV vacío")
                return

            # Mostrar header y primera fila de datos para diagnóstico
            header = todas_filas[0]
            print(f"  Columnas totales en header: {len(header)}")
            print(f"  Header cols K,L,T,U (índices 10,11,19,20):")
            for idx in [10, 11, 19, 20]:
                val = header[idx] if idx < len(header) else "FUERA DE RANGO"
                print(f"    [{idx}] = '{val}'")

            if len(todas_filas) > 1:
                primera = todas_filas[1]
                print(f"  Primera fila de datos (cols K,L,T,U):")
                for idx in [10, 11, 19, 20]:
                    val = primera[idx] if idx < len(primera) else "FUERA DE RANGO"
                    print(f"    [{idx}] = '{val}'")

            # Índices fijos: K=10, L=11, M=12, N=13, O=14, P=15, S=18, T=19, U=20, V=21, W=22 (0-based)
            i_marca, i_tda, i_ciudad, i_ini, i_fin, i_micro = 10, 11, 12, 19, 20, 21
            i_cob_gs  = 15   # columna P = Cobertura al 100%
            i_p100_gs = 18   # columna S = Pedidos al 100%
            i_poli_num  = 13  # columna N = Polígono (número)
            i_poli_paul = 14  # columna O = Polígono Paul (nombre)
            i_zona_gs   = 22  # columna W = Zona

            def _parse_hora(val):
                if val is None or str(val).strip() == "":
                    return None
                val_str = str(val).strip()
                if ":" in val_str:
                    return int(val_str.split(":")[0])
                try:
                    return int(float(val_str))
                except ValueError:
                    return None

            cargados = 0
            skip_corto = 0
            skip_sin_hora = 0
            skip_sin_nombre = 0

            for row in todas_filas[1:]:  # saltar header
                # Leer marca y tienda primero — necesarias para cualquier lookup
                marca  = row[i_marca].strip() if i_marca < len(row) else ""
                tienda = row[i_tda].strip()   if i_tda   < len(row) else ""
                if not marca or not tienda:
                    skip_sin_nombre += 1
                    continue

                # ── Capturar flags independientemente de si la fila tiene horas ──
                # CSV de GS trunca columnas vacías al final, por lo que una fila puede
                # tener cobertura_100=Si (col P=15) pero no llegar a las horas (cols T,U=19,20).
                # Por eso estos campos se leen ANTES del skip_corto.
                ciudad = row[i_ciudad].strip() if i_ciudad < len(row) else ""
                if ciudad:
                    self.ciudad_gs[(marca, tienda)] = ciudad

                # Capturar zona (col W) indexada por nombre de polígono Paul (col O)
                if i_zona_gs < len(row) and i_poli_paul < len(row):
                    zona_raw  = row[i_zona_gs].strip()
                    poli_paul = row[i_poli_paul].strip()
                    if zona_raw and poli_paul and poli_paul.lower() != "ex tienda":
                        m_zona = re.search(r'Zona\s+(\d+)', zona_raw, re.IGNORECASE)
                        if m_zona and poli_paul not in self.zona_por_poligono:
                            self.zona_por_poligono[poli_paul] = int(m_zona.group(1))
                # Capturar zona por tienda (marca + local, cols K+L) para turnos con tienda fija
                if i_zona_gs < len(row) and marca and tienda and tienda.lower() != 'ex tienda':
                    zona_raw_t = row[i_zona_gs].strip() if i_zona_gs < len(row) else ''
                    if zona_raw_t:
                        m_zona_t = re.search(r'Zona\s+(\d+)', zona_raw_t, re.IGNORECASE)
                        if m_zona_t:
                            clave_tda = f'{marca} {tienda}'.strip()
                            if clave_tda not in self.zona_por_tienda:
                                self.zona_por_tienda[clave_tda] = int(m_zona_t.group(1))
                            # También sin sufijo POS para consistencia
                            if tienda.endswith(' POS'):
                                clave_base = f'{marca} {tienda[:-4].strip()}'
                                if clave_base not in self.zona_por_tienda:
                                    self.zona_por_tienda[clave_base] = int(m_zona_t.group(1))
                if i_micro < len(row):
                    micro_val = str(row[i_micro]).strip().lower()
                    self.micro_gs[(marca, tienda)] = (micro_val != "no")
                if i_cob_gs < len(row):
                    cob_gs_val = str(row[i_cob_gs]).strip().lower()
                    if cob_gs_val == "si":
                        self.cobertura_100.add(f"{marca} {tienda}")
                        if tienda.endswith(" POS"):
                            self.cobertura_100.add(f"{marca} {tienda[:-4].strip()}")
                if i_p100_gs < len(row):
                    p100_gs_val = str(row[i_p100_gs]).strip().lower()
                    if p100_gs_val == "si":
                        self.pedidos_al_100.add(f"{marca} {tienda}")
                        if tienda.endswith(" POS"):
                            self.pedidos_al_100.add(f"{marca} {tienda[:-4].strip()}")

                # ── Horarios: requieren columnas T y U — saltar si fila corta ──
                if len(row) <= i_fin:
                    skip_corto += 1
                    continue
                h_ini  = _parse_hora(row[i_ini])
                h_fin  = _parse_hora(row[i_fin])
                if h_ini is None or h_fin is None:
                    skip_sin_hora += 1
                    continue
                self.horarios_gs[(marca, tienda)] = (h_ini, h_fin)
                cargados += 1

            print(f"  ✅ {cargados} horarios cargados")
            print(f"  Filas omitidas — fila corta: {skip_corto} | sin hora: {skip_sin_hora} | sin nombre: {skip_sin_nombre}")
            if cargados > 0:
                for (m, t), (hi, hf) in list(self.horarios_gs.items())[:3]:
                    print(f"    · '{m}' / '{t}' → {hi}:00-{hf}:00")

        except Exception as e:
            print(f"  ❌ Error al leer Google Sheets: {e}")
            import traceback
            traceback.print_exc()
            print(f"  Se usará horario por defecto (11:00-23:00) para todas las tiendas")

    def _construir_ventanas_activas(self):
        """
        Construye self.ventanas_activas: {clave: set_de_horas_activas (0-23)}
        - Tienda directa: lookup en horarios_gs, default 11-23 si no está
        - Polígono: unión de horas activas de todas sus tiendas
        También acumula self.tiendas_sin_horario: [(marca, tienda)] para la hoja alerta.
        Hora fin es exclusiva: (8, 23) → horas activas = {8,9,...,22}
        """
        HORA_DEFAULT_INI = 11
        HORA_DEFAULT_FIN = 23  # inclusivo → última activa = 23:00-23:59

        self.tiendas_sin_horario = []
        self.ventanas_activas    = {}

        def _horas(h_ini, h_fin):
            """Genera set de horas activas. h_fin INCLUSIVO (22 → cubre 22:00-22:59)."""
            if h_fin >= h_ini:
                return set(range(h_ini, h_fin + 1))
            # turno nocturno: ej. 20-2 → {20,21,22,23,0,1,2}
            return set(range(h_ini, 24)) | set(range(0, h_fin + 1))

        def _ventana_tienda(marca, tienda):
            # Intentar lookup directo primero
            horario = self.horarios_gs.get((marca, tienda))
            if horario:
                return _horas(*horario), False
            # Si termina en " POS", buscar sin el sufijo
            if tienda.endswith(" POS"):
                tienda_base = tienda[:-4].strip()
                horario = self.horarios_gs.get((marca, tienda_base))
                if horario:
                    return _horas(*horario), False
            return _horas(HORA_DEFAULT_INI, HORA_DEFAULT_FIN), True

        # ── Tiendas directas (Poligono=="Tienda") ──────────────────────
        for clave, (marca, tienda) in self.tiendas_map.items():
            horas, es_default = _ventana_tienda(marca, tienda)
            self.ventanas_activas[clave] = horas
            if es_default:
                self.tiendas_sin_horario.append((marca, tienda))

        # ── Polígonos: unión de horas de todas sus tiendas ─────────────
        for poligono, tiendas_set in self.poligono_tiendas_map.items():
            union_horas = set()
            for (marca, tienda) in tiendas_set:
                horas, es_default = _ventana_tienda(marca, tienda)
                union_horas |= horas
                if es_default and (marca, tienda) not in self.tiendas_sin_horario:
                    self.tiendas_sin_horario.append((marca, tienda))
            if not union_horas:
                # Polígono sin ninguna tienda mapeada → default completo
                union_horas = _horas(HORA_DEFAULT_INI, HORA_DEFAULT_FIN)
            self.ventanas_activas[poligono] = union_horas

        # Deduplicar lista de sin horario
        self.tiendas_sin_horario = sorted(set(self.tiendas_sin_horario))

        # Herencia cobertura_100 a polígonos:
        # Para cada polígono, calcular la UNIÓN de horas operativas de sus tiendas
        # que tienen cobertura_100=Si. La restricción ≥1 driver aplica solo en
        # esas horas — no en todo el horario del polígono.
        # Resultado: self.cobertura_100_horas = {poligono: set_horas}
        self.cobertura_100_horas = {}
        for poligono_p, tiendas_set in self.poligono_tiendas_map.items():
            horas_union = set()
            for (m, t) in tiendas_set:
                clave_tda = f"{m} {t}"
                clave_pos = f"{m} {t} POS"
                if clave_tda in self.cobertura_100 or clave_pos in self.cobertura_100:
                    horas_tda = self.ventanas_activas.get(
                        clave_tda, self.ventanas_activas.get(clave_pos, set())
                    )
                    horas_union |= horas_tda
            if horas_union:
                self.cobertura_100_horas[poligono_p] = horas_union
                self.cobertura_100.add(poligono_p)

        # Herencia cobertura_100 a claves tienda con sufijo POS:
        # Google Sheets guarda la clave sin POS ("Marca Tienda"), pero la clave
        # interna del LP puede ser "Marca Tienda POS". Sin este bloque, la
        # restricción ≥1 driver se saltaría silenciosamente para esas tiendas.
        for clave, (marca, tienda) in self.tiendas_map.items():
            if clave in self.cobertura_100:
                # Ya está registrada — asegurar que cobertura_100_horas también exista
                if clave not in self.cobertura_100_horas:
                    self.cobertura_100_horas[clave] = self.ventanas_activas.get(clave, set())
            elif clave.endswith(" POS"):
                base = clave[:-4].strip()
                if base in self.cobertura_100:
                    self.cobertura_100_horas[clave] = self.ventanas_activas.get(clave, set())
                    self.cobertura_100.add(clave)

        print(f"\n📋 Ventanas operativas construidas:")
        print(f"  Unidades con horario definido  : "
              f"{len(self.ventanas_activas) - len(self.tiendas_sin_horario)}")
        print(f"  Tiendas sin horario (default)  : {len(self.tiendas_sin_horario)}")
        if self.tiendas_sin_horario:
            for m, t in self.tiendas_sin_horario[:5]:
                print(f"    · {m} / {t} → default {HORA_DEFAULT_INI}:00-{HORA_DEFAULT_FIN}:00")
            if len(self.tiendas_sin_horario) > 5:
                print(f"    ... y {len(self.tiendas_sin_horario)-5} más")

    def _depurar_demanda(self):
        """
        Pone a cero los pedidos estimados en horas fuera de la ventana operativa
        de cada unidad (tienda o polígono). Opera sobre self.demanda in-place.
        Los datos históricos NO se depuran (son hechos reales, no estimaciones).
        """
        pedidos_eliminados = 0
        claves_afectadas   = 0

        for (clave, fecha_str), dem_24h in self.demanda.items():
            ventana = self.ventanas_activas.get(clave)
            if ventana is None:
                continue  # sin ventana definida → no tocar

            afectada = False
            for h in range(24):
                if h not in ventana and dem_24h[h] > 0:
                    pedidos_eliminados += dem_24h[h]
                    dem_24h[h] = 0.0
                    afectada = True
            if afectada:
                claves_afectadas += 1

        print(f"\n🧹 Depuración de demanda fuera de horario:")
        print(f"  Pedidos eliminados por ruido : {pedidos_eliminados:.1f}")
        print(f"  Unidades/fecha afectadas     : {claves_afectadas}")

    def _escribir_alerta_horarios(self, wb):
        """
        Escribe una hoja 'Alerta Horarios' en el forecast con las tiendas
        que no tenían horario definido en Google Sheets y usaron el default.
        """
        from openpyxl.styles import Alignment

        NOMBRE = "Alerta Horarios"
        if NOMBRE in wb.sheetnames:
            del wb[NOMBRE]

        if not self.tiendas_sin_horario:
            return   # nada que reportar

        ws   = wb.create_sheet(NOMBRE)
        hf   = Font(bold=True, color="FFFFFF", name="Arial", size=10)
        hfil = PatternFill("solid", start_color="843C0C")
        bord = Border(left=Side(style="thin"), right=Side(style="thin"),
                      top=Side(style="thin"),  bottom=Side(style="thin"))
        al_c = Alignment(horizontal="center", vertical="center")
        al_l = Alignment(horizontal="left",   vertical="center")
        fill_nar = PatternFill("solid", start_color="FCE4D6")
        font_nar = Font(name="Arial", size=10, color="843C0C")

        headers = ["Marca", "Tienda",
                   "Horario Usado (Default)", "Acción Requerida"]
        anchos  = [25, 30, 25, 55]

        for col, h in enumerate(headers, 1):
            c = ws.cell(row=1, column=col, value=h)
            c.font = hf; c.fill = hfil; c.border = bord; c.alignment = al_c
        ws.row_dimensions[1].height = 20

        for i, ancho in enumerate(anchos, 1):
            ws.column_dimensions[self._numero_a_letra(i)].width = ancho

        for fila, (marca, tienda) in enumerate(self.tiendas_sin_horario, 2):
            vals = [marca, tienda, "11:00 – 22:59",
                    "Verificar y actualizar horario en hoja 'Data cleansing marcas'"]
            for col, v in enumerate(vals, 1):
                c = ws.cell(row=fila, column=col, value=v)
                c.font = font_nar; c.fill = fill_nar; c.border = bord
                c.alignment = al_l if col in (1, 2, 4) else al_c
            ws.row_dimensions[fila].height = 18

        print(f"  ⚠️  Hoja 'Alerta Horarios' escrita: "
              f"{len(self.tiendas_sin_horario)} tiendas sin horario definido")

    def _numero_a_letra(self, n):
        res = ""
        while n > 0:
            n -= 1
            res = chr(n % 26 + ord("A")) + res
            n //= 26
        return res

    # ── Optimización por polígono + fecha ────────────────────────────────────

    def _optimizar(self, poligono, fecha, overnight_committed=None,
                   ratio_override=None, _registrar=True, demanda_override=None):
        """
        Resuelve el LP para un polígono y fecha específica (YYYY-MM-DD).

        overnight_committed : dict {hora_0_5: pedidos_ya_cubiertos_por_drivers_del_dia_anterior}
        ratio_override      : float 0-1, si se pasa reemplaza el ratio de cobertura normal
        _registrar          : si False, no agrega a self.resultados_detallados (para búsqueda)
        demanda_override    : lista de 24 floats que reemplaza self.demanda[(poligono, fecha)]
                              (usado por el análisis inverso para re-optimizar con más pedidos)

        El LP trabaja con 30 slots de hora:
          Slots  0-23  → horas del día actual (fecha)
          Slots 24-29  → horas 0-5 del día siguiente (solo si hay turnos nocturnos)

        Retorna (exito, mensaje, asignaciones)
        """
        from datetime import datetime as _dt2, timedelta as _td2
        DIAS_ES = ["lunes","martes","miércoles","jueves","viernes","sábado","domingo"]

        demanda_dia = demanda_override if demanda_override is not None else self.demanda.get((poligono, fecha))
        if demanda_dia is None:
            return False, "Sin demanda en forecast", [], None

        total_pedidos = sum(demanda_dia)
        if total_pedidos == 0:
            return True, "Sin demanda (0 pedidos)", [], None

        # Ingreso efectivo por pedido para este polígono/fecha
        ingreso_efectivo = self._get_ingreso(poligono, fecha)

        turnos = self._turnos_de_unidad(poligono)
        if not turnos:
            return False, "Sin turnos definidos en parámetros", [], None

        # ── Filtrar turnos que se extienden fuera de la ventana operativa ─
        # Premisa: ningún driver puede trabajar fuera del horario de apertura.
        # Un turno es válido solo si TODAS sus horas activas (slots 0-23)
        # están dentro de la ventana operativa del polígono/tienda.
        ventana = self.ventanas_activas.get(poligono, set(range(24)))
        turnos = [
            t for t in turnos
            if all(
                t["cobertura"][h] == 0 or h in ventana
                for h in range(24)
            )
        ]
        if not turnos:
            return False, "Sin turnos válidos dentro del horario operativo", [], None

        # ── Verificar si existe algún turno nocturno ──────────────────────
        hay_nocturnos = any(t.get("nocturno") for t in turnos)

        # ── Demanda extendida a 30 slots ──────────────────────────────────
        # Slots 0-23: día actual (ajustando la demanda ya cubierta por nocturnos previos)
        demanda_30 = list(demanda_dia)   # copia de 24 floats

        if overnight_committed:
            for h, cubiertos in overnight_committed.items():
                if 0 <= h < 24:
                    demanda_30[h] = max(0.0, demanda_30[h] - cubiertos)

        # Slots 24-29: primeras horas del día siguiente (solo si hay nocturnos)
        if hay_nocturnos:
            fecha_sig = (_dt2.strptime(fecha, "%Y-%m-%d") + _td2(days=1)).strftime("%Y-%m-%d")
            dem_sig   = self.demanda.get((poligono, fecha_sig), [0.0] * 24)
            demanda_30 += dem_sig[:6]     # slots 24-29
        else:
            demanda_30 += [0.0] * 6      # slots 24-29 siempre en demanda_30

        # Productividad: para slots nocturnos (24-29) usar índice hora % 24.
        # La curva sale de la marca (si tiene fila propia) o de la ciudad.
        _prod_unidad = self._productividad_de_unidad(poligono)

        def _prod_turno(t_idx, slot):
            h = slot % 24
            if turnos[t_idx]["duracion"] <= 3:
                return self.productividad_micro[h]
            return _prod_unidad[h]

        # Derivar nombre del día de semana
        try:
            dia = DIAS_ES[_dt2.strptime(fecha, "%Y-%m-%d").weekday()]
        except Exception:
            dia = fecha

        costos = [self._costo_por_duracion(t["duracion"], poligono) for t in turnos]

        # ── Modelo PuLP ───────────────────────────────────────────────────
        safe_id  = poligono.replace(" ", "_")[:20]
        safe_fec = fecha.replace("-", "")
        prob     = pulp.LpProblem(f"Opt_{safe_id}_{safe_fec}", pulp.LpMaximize)

        n_turnos = len(turnos)
        bloquear_micro = poligono in self.sin_micro   # True → turnos ≤3h no disponibles

        drivers  = [
            pulp.LpVariable(f"d_{safe_id}_{safe_fec}_{i}",
                            lowBound=0,
                            upBound=0 if (bloquear_micro and turnos[i]["duracion"] <= 3) else None,
                            cat="Integer")
            for i in range(n_turnos)
        ]

        margen_terms = []
        pedidos_vars = []   # 30 variables (slots 0-29)

        n_slots = 30 if hay_nocturnos else 24

        for slot in range(n_slots):
            pv = pulp.LpVariable(f"p_{safe_id}_{safe_fec}_{slot}", lowBound=0, cat="Continuous")
            pedidos_vars.append(pv)

            prob += pv <= demanda_30[slot], f"dem_{slot}"

            cap_posible = any(
                turnos[t]["cobertura"][slot] == 1 and _prod_turno(t, slot) > 0
                for t in range(n_turnos)
            )
            if cap_posible:
                capacidad_slot = pulp.lpSum(
                    drivers[t] * turnos[t]["cobertura"][slot] * _prod_turno(t, slot)
                    for t in range(n_turnos)
                )
                prob += pv <= capacidad_slot, f"cap_{slot}"
            else:
                prob += pv == 0, f"noprod_{slot}"

            # Costo: solo se carga al día actual (slots 0-23); slots nocturnos (24-29)
            # ya fueron pagados al asignar el turno, así que no se duplica el costo.
            if slot < 24:
                ingreso = pv * ingreso_efectivo
                costo_slot = pulp.lpSum(
                    drivers[t] * turnos[t]["cobertura"][slot] * costos[t]
                    for t in range(n_turnos)
                )
                margen_terms.append(ingreso - costo_slot)
            else:
                # Slots nocturnos: solo ingreso incremental (sin costo adicional,
                # el costo ya está en slots 20-23 del mismo turno)
                margen_terms.append(pv * ingreso_efectivo)

        prob += pulp.lpSum(margen_terms), "Margen"

        # Ratio de cobertura mínima → solo sobre pedidos del día actual (slots 0-23)
        # Tiendas con "Pedidos al 100%"="Si" usan ratio_cobertura_tiendas_especiales
        # ratio_override permite forzar un ratio específico (para búsqueda de óptimo)
        if self.aplicar_ratio_cobertura or ratio_override is not None:
            if ratio_override is not None:
                ratio_efectivo = ratio_override
            elif poligono in self.pedidos_al_100:
                ratio_efectivo = self.ratio_cobertura_tiendas_especiales
            else:
                ratio_efectivo = self.ratio_cobertura_minima
            if ratio_efectivo > 0:
                min_ped = ratio_efectivo * total_pedidos
                prob   += pulp.lpSum(pedidos_vars[:24]) >= min_ped, "Cobertura"

        # Restricción micromovilidad → solo slots 0-23
        if self.ratio_micro_max < 1.0:
            pedidos_micro = [
                pulp.LpVariable(f"pm_{safe_id}_{safe_fec}_{h}", lowBound=0, cat="Continuous")
                for h in range(24)
            ]
            for h in range(24):
                drivers_micro_h = pulp.lpSum(
                    drivers[t] * turnos[t]["cobertura"][h]
                    for t in range(n_turnos)
                    if turnos[t]["duracion"] <= 3
                )
                prod_micro_h = max(self.productividad_micro[h], 0)
                prob += pedidos_micro[h] <= pedidos_vars[h],          f"pm_dem_{h}"
                prob += pedidos_micro[h] <= drivers_micro_h * prod_micro_h if prod_micro_h > 0 \
                                         else pedidos_micro[h] == 0,         f"pm_cap_{h}"
            prob += pulp.lpSum(pedidos_micro) <= self.ratio_micro_max * total_pedidos, "MicroMax"

        # Restricción cobertura_100: ≥1 driver en cada hora donde la tienda
        # con cobertura_100=Si está abierta (unión de sus horas reales).
        if poligono in self.cobertura_100:
            horas_activas_cob = self.cobertura_100_horas.get(
                poligono, self.ventanas_activas.get(poligono, set())
            )
            for h in sorted(horas_activas_cob):
                # Para turnos nocturnos, la hora puede estar en slot 24+ si es hora 0-5
                slots_h = []
                if h < 24:
                    slots_h.append(h)
                if hay_nocturnos and h < 6:
                    slots_h.append(24 + h)   # slot nocturno equivalente
                for slot in slots_h:
                    if slot >= n_slots:
                        continue
                    drivers_slot = pulp.lpSum(
                        drivers[t] * turnos[t]["cobertura"][slot] for t in range(n_turnos)
                    )
                    prob += drivers_slot >= 1, f"cob100_s{slot}"

        # Restricción: si solo hay 1 driver en una hora, no puede ser de micromovilidad (≤3h)
        # Formulación: micro_h <= total_h - y_h
        #   y_h = 1 si total_h >= 1  →  micro_h <= total_h - 1  (al menos 1 no-micro)
        #   y_h = 0 si total_h  = 0  →  micro_h <= 0            (nadie, OK)
        hay_micro_turnos = any(t["duracion"] <= 3 for t in turnos)
        if hay_micro_turnos:
            N_max = max(10, int(total_pedidos * 2) + 10)  # big-M proporcional a la demanda real del día
            for h in range(24):
                micro_en_h = [t for t in range(n_turnos)
                               if turnos[t]["duracion"] <= 3 and turnos[t]["cobertura"][h] == 1]
                if not micro_en_h:
                    continue   # no hay turnos micro activos esta hora → restricción innecesaria

                total_h = pulp.lpSum(
                    drivers[t] * turnos[t]["cobertura"][h] for t in range(n_turnos)
                )
                micro_h = pulp.lpSum(drivers[t] for t in micro_en_h)

                y_h = pulp.LpVariable(f"solo_{safe_id}_{safe_fec}_{h}", cat="Binary")
                prob += total_h <= N_max * y_h,   f"solo_ub_{h}"   # y=0 → total=0
                prob += total_h >= y_h,            f"solo_lb_{h}"   # y=1 → total>=1
                prob += micro_h <= total_h - y_h,  f"solo_nomicro_{h}"  # y=1 → micro<=total-1

        prob.solve(pulp.PULP_CBC_CMD(msg=0))

        if prob.status != 1:
            if self.aplicar_ratio_cobertura:
                # Calcular capacidad máxima teórica (1 driver por turno) para diagnóstico
                cap_max_por_hora = []
                for slot in range(24):
                    cap_h = sum(
                        1 * turnos[t]["cobertura"][slot] * _prod_turno(t, slot)
                        for t in range(n_turnos)
                    )
                    cap_max_por_hora.append(cap_h)
                cap_max_total = sum(cap_max_por_hora)
                pct_cap = cap_max_total / total_pedidos * 100 if total_pedidos > 0 else 0
                horas_con_cap = sum(1 for c in cap_max_por_hora if c > 0)
                sufijo = (f" (cob {self.ratio_cobertura_minima:.0%} inalcanzable — "
                          f"cap_max_1drv={cap_max_total:.0f} ped vs demanda={total_pedidos:.0f} "
                          f"[{pct_cap:.0f}%], {horas_con_cap} horas con cobertura)")
            else:
                sufijo = ""
            return False, f"❌ Sin solución{sufijo}", [], None

        # ── Resultados ────────────────────────────────────────────────────
        margen_opt      = pulp.value(prob.objective)
        total_atendidos = sum((pedidos_vars[h].varValue or 0) for h in range(24))
        nivel_servicio  = (total_atendidos / total_pedidos * 100) if total_pedidos > 0 else 0

        asignaciones  = []
        total_drivers = 0

        for i, t in enumerate(turnos):
            cant = int(drivers[i].varValue or 0)
            if cant > 0:
                total_drivers += cant
                # Capacidad de entrega del turno (todos los drivers) — solo slots 0-23
                capacidad_turno = sum(
                    cant * t["cobertura"][slot] * _prod_turno(i, slot)
                    for slot in range(24)
                )
                asignaciones.append({
                    "poligono"      : poligono,
                    "fecha"         : fecha,
                    "dia"           : dia,
                    "turno"         : t["turno"],
                    "hora_ini"      : t["hora_ini"],
                    "hora_fin"      : t["hora_fin"],
                    "duracion"      : t["duracion"],
                    "drivers"       : cant,
                    "costo_unitario": costos[i] * t["duracion"],
                    "costo_total"   : cant * costos[i] * t["duracion"],
                    "nocturno"      : t.get("nocturno", False),
                    "capacidad"     : capacidad_turno,
                })

        # ── Prorratear pedidos entregados, ingresos y margen por turno ────
        total_capacidad = sum(a["capacidad"] for a in asignaciones)
        for a in asignaciones:
            share = a["capacidad"] / total_capacidad if total_capacidad > 0 else 0
            a["pedidos_entregados"] = total_atendidos * share
            a["ingresos"]          = a["pedidos_entregados"] * ingreso_efectivo
            a["margen"]            = a["ingresos"] - a["costo_total"]

        # ── Capacidad overnight que se hereda al día siguiente ────────────
        # Para cada slot 24-29 activo, calcular cuántos pedidos cubren
        # (será descontado de la demanda del día N+1 al optimizar)
        overnight_capacity = {}
        if hay_nocturnos:
            for i, t in enumerate(turnos):
                if not t.get("nocturno"): continue
                cant = int(drivers[i].varValue or 0)
                if cant == 0: continue
                for slot in range(24, n_slots):
                    if t["cobertura"][slot] == 1:
                        hora_sig = slot - 24    # hora real del día siguiente (0-5)
                        prod = _prod_turno(i, slot)
                        pedidos_cubiertos = min(
                            cant * prod,
                            demanda_30[slot]    # no más que la demanda real
                        )
                        overnight_capacity[hora_sig] = \
                            overnight_capacity.get(hora_sig, 0) + pedidos_cubiertos

        # Determinar ratio_efectivo usado (para logging)
        if ratio_override is not None:
            _ratio_usado = ratio_override
        elif self.aplicar_ratio_cobertura:
            if poligono in self.pedidos_al_100:
                _ratio_usado = self.ratio_cobertura_tiendas_especiales
            else:
                _ratio_usado = self.ratio_cobertura_minima
        else:
            _ratio_usado = None

        resultado_dict = {
            "poligono"           : poligono,
            "fecha"              : fecha,
            "dia"                : dia,
            "total_pedidos"      : total_pedidos,
            "total_atendidos"    : total_atendidos,
            "nivel_servicio"     : nivel_servicio,
            "margen_optimo"      : margen_opt,
            "total_drivers"      : total_drivers,
            "asignaciones"       : asignaciones,
            "overnight_capacity" : overnight_capacity,
            "ratio_cobertura"    : _ratio_usado,
        }

        if _registrar:
            self.resultados_detallados.append(resultado_dict)

        if _ratio_usado is not None:
            cob_tag = f" [Cob:{_ratio_usado:.0%}]"
        else:
            cob_tag = ""
        noc_tag   = f" [🌙→{sum(overnight_capacity.values()):.0f} ped]" if overnight_capacity else ""
        msg       = (f"✅ Margen: S/{margen_opt:,.0f} | "
                     f"Drivers: {total_drivers} | "
                     f"Servicio: {nivel_servicio:.0f}%{cob_tag}{noc_tag}")
        return True, msg, asignaciones, resultado_dict

    # ── Búsqueda de ratio de cobertura óptimo ────────────────────────────

    def _optimizar_cobertura_optima(self, poligono, fecha, overnight_committed=None):
        """
        Wrapper de _optimizar que, cuando self.optimizar_cobertura=True,
        itera distintos ratios de cobertura para encontrar el que maximiza
        el margen, unidad por unidad.

        Tiendas con "Pedidos al 100%"="Si" mantienen 100% siempre.

        Estrategia en 2 fases:
          Fase 1: grid grueso 0%, 10%, 20%, ..., 100% (11 LPs)
          Fase 2: refinamiento ±10% alrededor del mejor en pasos de 2% (~10 LPs)

        Retorna (exito, mensaje, asignaciones) — misma interfaz que _optimizar.
        """
        # Si no se optimiza cobertura o la unidad tiene ratio fijo al 100%
        if not self.optimizar_cobertura or poligono in self.pedidos_al_100:
            exito, msg, asig, _ = self._optimizar(
                poligono, fecha, overnight_committed=overnight_committed
            )
            return exito, msg, asig

        # ── Fase 1: grid grueso ───────────────────────────────────────────
        mejor_margen  = None
        mejor_ratio   = self.ratio_cobertura_minima   # fallback
        mejor_result  = None

        for pct in range(0, 101, 10):
            ratio = pct / 100.0
            exito, msg, asig, res = self._optimizar(
                poligono, fecha,
                overnight_committed=overnight_committed,
                ratio_override=ratio,
                _registrar=False,
            )
            if not exito or res is None:
                continue
            margen = res["margen_optimo"]
            if mejor_margen is None or margen > mejor_margen:
                mejor_margen = margen
                mejor_ratio  = ratio
                mejor_result = res

        # ── Fase 2: refinamiento fino ─────────────────────────────────────
        r_min = max(0.0,  mejor_ratio - 0.10)
        r_max = min(1.0,  mejor_ratio + 0.10)
        paso  = 0.02

        r = r_min
        while r <= r_max + 1e-9:
            # Evitar re-evaluar puntos ya probados en fase 1
            if abs(r * 100 - round(r * 100 / 10) * 10) > 0.5:
                exito, msg, asig, res = self._optimizar(
                    poligono, fecha,
                    overnight_committed=overnight_committed,
                    ratio_override=round(r, 4),
                    _registrar=False,
                )
                if exito and res is not None:
                    margen = res["margen_optimo"]
                    if margen > mejor_margen:
                        mejor_margen = margen
                        mejor_ratio  = round(r, 4)
                        mejor_result = res
            r += paso

        # ── Registrar el ganador ──────────────────────────────────────────
        if mejor_result is not None:
            self.resultados_detallados.append(mejor_result)
            noc_tag = ""
            oc = mejor_result.get("overnight_capacity", {})
            if oc:
                noc_tag = f" [🌙→{sum(oc.values()):.0f} ped]"
            msg = (f"✅ Margen: S/{mejor_margen:,.0f} | "
                   f"Drivers: {mejor_result['total_drivers']} | "
                   f"Servicio: {mejor_result['nivel_servicio']:.0f}% "
                   f"[CobÓpt:{mejor_ratio:.0%}]{noc_tag}")
            return True, msg, mejor_result["asignaciones"]
        else:
            # Ningún ratio produjo solución factible
            return False, "❌ Sin solución (ningún ratio de cobertura factible)", []

    # ── Escritura de resultados ───────────────────────────────────────────

    def _escribir_resumen_turnos(self):
        """
        Escribe una fila por driver por fecha específica en 'Resumen de turnos'.
        Columnas (A en adelante):
          Super | Semana | Origen | Día Sem | Día Mes | Fecha |
          Polígono | Tienda | Ingreso | Salida | Tipo |
          Turno | Duración (h) | Drivers | Costo Unitario | Ingresos |
          Costo Total | Margen | Nivel Servicio | Capacidad | Pedidos Entregados
        """
        from datetime import date as _date, datetime as _dt, timedelta as _td
        from openpyxl.styles import Alignment as _Al

        print(f"\n💾 Escribiendo 'Resumen de turnos' en {os.path.basename(self.archivo_forecast)}...")

        # Diagnóstico de disponibilidad de drivers
        n_drivers = len(getattr(self, 'drivers_disponibilidad', []))
        if n_drivers == 0:
            print('  ⚠️  Sin drivers disponibles — columnas V y W quedarán vacías.')
            print('     Verifica que la hoja Disponibilidad del Google Sheets de Base Driver')
            print('     sea accesible y tenga datos.')
        else:
            print(f'  👥 {n_drivers} drivers cargados para asignación')
            print(f'  🗺️  {len(getattr(self, "zona_por_poligono", {}))} polígonos con zona mapeada')

        # Reset de estado para garantizar limpieza en cada escritura
        self.asignaciones_dia        = defaultdict(lambda: defaultdict(int))
        self._alertas_zona_sin_mapear = set()

        wb = load_workbook(self.archivo_forecast)

        if "Resumen de turnos" in wb.sheetnames:
            idx = wb.sheetnames.index("Resumen de turnos")
            del wb["Resumen de turnos"]
            ws = wb.create_sheet("Resumen de turnos", idx)
        else:
            ws = wb.create_sheet("Resumen de turnos")

        hf   = Font(bold=True, color="FFFFFF", name="Arial", size=10)
        hfil = PatternFill("solid", start_color="1F4E79")
        bord = Border(
            left=Side(style="thin"), right=Side(style="thin"),
            top=Side(style="thin"),  bottom=Side(style="thin")
        )

        headers = [
            "Super", "Semana", "Origen", "Día Sem", "Día Mes", "Fecha",
            "Polígono", "Tienda", "Ingreso", "Salida", "Tipo",
            "Turno", "Duración (h)", "Drivers",
            "Costo Unitario (S/)", "Ingresos (S/)", "Costo Total (S/)", "Margen (S/)",
            "Nivel Servicio (%)", "Capacidad Entrega", "Pedidos Entregados",
            "Nombre Driver", "DNI Driver", "Score Driver"
        ]

        for col, h in enumerate(headers, 1):
            c = ws.cell(row=1, column=col, value=h)
            c.font, c.fill, c.border = hf, hfil, bord
            c.alignment = _Al(horizontal="center", vertical="center")
        ws.row_dimensions[1].height = 20

        filas_data      = []
        _zonas_auditadas = set()  # zonas ya logueadas — una muestra por zona

        for resultado in self.resultados_detallados:
            nivel      = round(resultado["nivel_servicio"], 1)
            fecha_date = _dt.strptime(resultado["fecha"], "%Y-%m-%d").date()
            fecha_ini_str = fecha_date.strftime("%d/%m/%Y")

            # Campos derivados de la fecha
            semana  = fecha_date.isocalendar()[1]   # número de semana ISO del año
            dia_sem = fecha_date.isoweekday()        # 1=Lunes … 7=Domingo
            dia_mes = fecha_date.day

            for asig in resultado["asignaciones"]:
                n  = asig["drivers"]
                cp = asig["costo_total"] / n if n > 0 else 0
                ingresos_drv = asig.get("ingresos", 0) / n if n > 0 else 0
                margen_drv   = asig.get("margen", 0)   / n if n > 0 else 0
                cap_drv      = asig.get("capacidad", 0) / n if n > 0 else 0
                ped_ent_drv  = asig.get("pedidos_entregados", 0) / n if n > 0 else 0

                pl_val, super_val = self.pl_super_map.get(asig["poligono"], ("", ""))
                if not pl_val and not super_val and asig["poligono"].endswith(" POS"):
                    base = asig["poligono"][:-4].strip()
                    pl_val, super_val = self.pl_super_map.get(base, ("", ""))

                # Origen: ciudad desde ciudad_gs vía origen_map
                origen = self.origen_map.get(asig["poligono"], "")
                if not origen and asig["poligono"].endswith(" POS"):
                    origen = self.origen_map.get(asig["poligono"][:-4].strip(), "")

                # Tienda: lógica sobre el valor actual del campo Polígono (clave optimización)
                poli_str = asig["poligono"]
                try:
                    float(poli_str)          # es numérico → guion
                    tienda_col = "-"
                except (ValueError, TypeError):
                    if poli_str.endswith(" POS"):
                        tienda_col = poli_str[:-4].strip()   # quitar sufijo POS
                    else:
                        tienda_col = poli_str                 # valor tal cual

                # Tipo: Fijo si el polígono termina en " POS" o si PL=="Tienda"
                tipo_col = "Fijo" if (poli_str.endswith(" POS") or pl_val == "Tienda") else "ODM"

                hora_ini_str = f"{asig['hora_ini']}:00"
                hora_fin_val = asig['hora_fin'] + 1
                hora_fin_str = f"{'00' if hora_fin_val == 24 else hora_fin_val}:00"

                es_nocturno = asig.get("nocturno", False)

                for _ in range(n):
                    # Asignar driver disponible para este turno
                    nombre_drv, dni_drv, score_drv, _candidatos = self._asignar_driver(
                        pl_val,
                        tienda_col,
                        fecha_date,
                        asig["hora_ini"],
                        hora_fin_val,   # exclusivo: hora_fin slot + 1
                    )
                    # Log de auditoría: primer turno por zona (zonas 1-4)
                    zona_audit = self.zona_por_tienda.get(tienda_col.strip()) if tienda_col and tienda_col.strip() != "-" else self.zona_por_poligono.get(pl_val)
                    if zona_audit is not None and zona_audit not in _zonas_auditadas and _candidatos:
                        _zonas_auditadas.add(zona_audit)
                        turno_label = f"{fecha_date.strftime('%d/%m/%Y')} | {pl_val or tienda_col} | {asig['hora_ini']}:00-{hora_fin_val}:00"
                        print(f"\n  🔍 Auditoría Zona {zona_audit} — {turno_label}")
                        pref_actual = None
                        SCORE_DEFAULT_AUD = 70
                        for idx_p, drv in _candidatos:
                            sc = round(self.scores_drivers.get(drv["dni"], SCORE_DEFAULT_AUD), 2)
                            if idx_p != pref_actual:
                                pref_actual = idx_p
                                print(f"     [P{idx_p + 1}]")
                            marca = " ✅ asignado" if drv["dni"] == dni_drv else ""
                            print(f"       · {drv['nombre']} (DNI {drv['dni']}) → score {sc}{marca}")
                    filas_data.append((
                        fecha_date,           # [0] sort key
                        asig["poligono"],     # [1] sort key
                        es_nocturno,          # [2] flag de estilo (no se escribe)
                        super_val,            # col A
                        semana,               # col B
                        origen,               # col C
                        dia_sem,              # col D
                        dia_mes,              # col E
                        fecha_ini_str,        # col F — Fecha
                        pl_val,               # col G — Polígono
                        tienda_col,           # col H — Tienda
                        hora_ini_str,         # col I — Ingreso
                        hora_fin_str,         # col J — Salida
                        tipo_col,             # col K — Tipo
                        asig["turno"],        # col L
                        asig["duracion"],     # col M
                        1,                    # col N — Drivers
                        asig["costo_unitario"],       # col O
                        round(ingresos_drv, 2),       # col P
                        round(cp, 2),                 # col Q — Costo Total
                        round(margen_drv, 2),         # col R
                        nivel,                        # col S
                        round(cap_drv, 1),            # col T
                        round(ped_ent_drv, 1),        # col U
                        nombre_drv,                   # col V — Nombre Driver
                        dni_drv,                      # col W — DNI Driver
                        score_drv,                    # col X — Score Driver
                    ))

        filas_data.sort(key=lambda x: (x[0], x[1]))

        fill_noc   = PatternFill("solid", start_color="EAD1DC")
        fill_vacio = PatternFill()

        fila = 2
        for row_data in filas_data:
            es_nocturno = row_data[2]
            vals = list(row_data[3:])   # índices 3 en adelante son los valores a escribir
            for col, v in enumerate(vals, 1):
                c = ws.cell(row=fila, column=col, value=v)
                c.border    = bord
                c.font      = Font(name="Arial", size=10,
                                   bold=es_nocturno,
                                   color="6E1B37" if es_nocturno else "000000")
                c.fill      = fill_noc if es_nocturno else fill_vacio
                c.alignment = _Al(horizontal="center", vertical="center")
            fila += 1

        total_filas = len(filas_data)

        # Anchos de columna (24 columnas)
        anchos = [12, 9, 12, 9, 9, 14,   # Super Semana Origen DíaSem DíaMes Fecha
                  14, 20, 9, 9, 8,        # Polígono Tienda Ingreso Salida Tipo
                  14, 12, 9,              # Turno Duración Drivers
                  18, 14, 16, 14,         # CostoUnit Ingresos CostoTotal Margen
                  16, 16, 18,             # NivelServ Capacidad PedEntregados
                  28, 14, 12]             # NombreDriver DNIDriver ScoreDriver
        for i, ancho in enumerate(anchos, 1):
            ws.column_dimensions[self._numero_a_letra(i)].width = ancho

        # Inmovilizar encabezados (fila 1) y activar filtro en fila 1
        ws.freeze_panes = "A2"
        last_col_r = self._numero_a_letra(len(anchos))
        ws.auto_filter.ref = f"A1:{last_col_r}1"

        wb.save(self.archivo_forecast)
        print(f"✅ {total_filas} filas escritas en 'Resumen de turnos'")

        # Resumen de asignación de drivers
        if n_drivers > 0:
            asignados   = sum(1 for r in filas_data if r[-2])  # nombre_drv no vacío
            sin_asignar = total_filas - asignados
            print(f'  👥 Drivers asignados: {asignados}/{total_filas} turnos')
            if sin_asignar > 0:
                print(f'  ⚠️  {sin_asignar} turno(s) sin driver — revisa disponibilidad de horario y zona')
                # Mostrar los primeros 5 casos sin asignar para diagnóstico
                from datetime import datetime as _dtd
                sin_asig_casos = [(r[3+5], r[3+6], r[3+8], r[3+9]) for r in filas_data if not r[-2]][:5]
                for fecha_s, pol_s, ini_s, sal_s in sin_asig_casos:
                    print(f'     · {fecha_s} | {pol_s} | {ini_s}-{sal_s}')

            # Alertas de turnos sin zona mapeada en Data cleansing marcas
            if self._alertas_zona_sin_mapear:
                print(f'  ⚠️  {len(self._alertas_zona_sin_mapear)} turno(s) sin zona mapeada en Data cleansing marcas:')
                for alerta in sorted(self._alertas_zona_sin_mapear)[:10]:
                    print(f'     · {alerta}')
                if len(self._alertas_zona_sin_mapear) > 10:
                    print(f'     ... y {len(self._alertas_zona_sin_mapear) - 10} más')

    # ── Ejecución completa ────────────────────────────────────────────────

    def _preparar_datos_por_hora(self):
        """
        Prepara lookups compartidos para las 3 hojas matriciales:
          - drivers_lookup  : (poligono, dia, hora) → drivers
          - pedidos_lookup  : (poligono, dia, hora) → pedidos estimados
          - fechas          : lista de fechas futuras del forecast
          - DIAS_ES         : mapeo weekday → nombre en español
        """
        from datetime import date as _date
        DIAS_ES = ["lunes","martes","miércoles","jueves","viernes","sábado","domingo"]

        def _a_date(f):
            if hasattr(f, "date"):  return f.date()
            if hasattr(f, "year"):  return f
            from datetime import datetime as _dt
            return _dt.strptime(str(f)[:10], "%Y-%m-%d").date()

        # Fechas de predicciones_hora + baseline_sin_mult (unión)
        wb_fc = load_workbook(self.archivo_forecast, data_only=True, read_only=True)
        fechas_set = set()

        # Detectar índice de fecha en predicciones_hora por header (no hardcoded)
        ws_ph2 = wb_fc["predicciones_hora"]
        hdrs_ph2 = [str(c.value).strip() if c.value else ""
                    for c in next(ws_ph2.iter_rows(min_row=1, max_row=1))]
        idx_ph2  = {h: i for i, h in enumerate(hdrs_ph2)}
        i_f_ph2  = idx_ph2.get("Fecha", idx_ph2.get("fecha_promesa", 3))

        for row in ws_ph2.iter_rows(min_row=2, values_only=True):
            v = row[i_f_ph2]
            if v: fechas_set.add(v)

        if "baseline_sin_mult" in wb_fc.sheetnames:
            # detectar col fecha por header
            ws_bl = wb_fc["baseline_sin_mult"]
            hdrs_bl = [str(c.value).strip() if c.value else ""
                       for c in next(ws_bl.iter_rows(min_row=1, max_row=1))]
            idx_bl = {h: i for i, h in enumerate(hdrs_bl)}
            i_f_bl = idx_bl.get("Fecha", idx_bl.get("fecha_promesa", 3))
            for row in ws_bl.iter_rows(min_row=2, values_only=True):
                if row[i_f_bl]: fechas_set.add(row[i_f_bl])
        wb_fc.close()

        # Filtrar valores que no sean fechas válidas (descarta strings como nombres de tienda)
        fechas_set_validas = set()
        for f in fechas_set:
            try:
                _a_date(f)
                fechas_set_validas.add(f)
            except Exception:
                pass
        fechas_set = fechas_set_validas

        hoy = _date.today()
        fechas = sorted(f for f in fechas_set if _a_date(f) >= hoy)

        # Fechas históricas: todas anteriores a hoy (de ambas hojas)
        fechas_hist = sorted(f for f in fechas_set if _a_date(f) < hoy)
        print(f"  Fechas forecast: {len(fechas)} futuras + {len(fechas_hist)} históricas")

        # Drivers por (poligono, fecha, hora)
        from datetime import datetime as _dt_prep, timedelta as _td_prep

        drivers_lookup = defaultdict(int)
        for resultado in self.resultados_detallados:
            poligono = resultado["poligono"]
            fecha_r  = resultado["fecha"]
            for asig in resultado["asignaciones"]:
                turno_info = self.turnos_catalogo.get(asig["turno"])
                if not turno_info: continue
                for slot in range(30):   # 0-23 = día actual, 24-29 = día siguiente
                    if turno_info["cobertura"][slot] == 1:
                        if slot < 24:
                            drivers_lookup[(poligono, fecha_r, slot)] += asig["drivers"]
                        else:
                            # Slot nocturno → atribuir a la hora del día siguiente
                            hora_sig  = slot - 24   # 0..5
                            fecha_sig = (_dt_prep.strptime(fecha_r, "%Y-%m-%d")
                                         + _td_prep(days=1)).strftime("%Y-%m-%d")
                            drivers_lookup[(poligono, fecha_sig, hora_sig)] += asig["drivers"]

        # Pedidos estimados por (poligono, fecha, hora)
        pedidos_lookup = {}
        for (poligono, fecha_r), dem_24h in self.demanda.items():
            for hora, ped in enumerate(dem_24h):
                pedidos_lookup[(poligono, fecha_r, hora)] = ped

        # Pedidos históricos por (poligono, fecha, hora)
        hist_pedidos_lookup = {}
        for (poligono, fecha_r), dem_24h in self.demanda_historica.items():
            for hora, ped in enumerate(dem_24h):
                hist_pedidos_lookup[(poligono, fecha_r, hora)] = ped

        # Pedidos estimados por tienda — todas las combinaciones Marca+Tienda
        tienda_pedidos_lookup = {}
        for (clave, fecha_r), dem_24h in self.demanda_tienda.items():
            for hora, ped in enumerate(dem_24h):
                tienda_pedidos_lookup[(clave, fecha_r, hora)] = ped

        # Pedidos históricos por tienda
        tienda_hist_lookup = {}
        for (clave, fecha_r), dem_24h in self.demanda_tienda_hist.items():
            for hora, ped in enumerate(dem_24h):
                tienda_hist_lookup[(clave, fecha_r, hora)] = ped

        # Pedidos estimados desde baseline_sin_mult
        baseline_pedidos_lookup = {}
        for (clave, fecha_r), dem_24h in self.demanda_baseline.items():
            for hora, ped in enumerate(dem_24h):
                baseline_pedidos_lookup[(clave, fecha_r, hora)] = ped

        # Pedidos históricos desde baseline_sin_mult
        baseline_hist_lookup = {}
        for (clave, fecha_r), dem_24h in self.demanda_baseline_hist.items():
            for hora, ped in enumerate(dem_24h):
                baseline_hist_lookup[(clave, fecha_r, hora)] = ped

        return (fechas, drivers_lookup, pedidos_lookup, DIAS_ES, _a_date,
                fechas_hist, hist_pedidos_lookup,
                tienda_pedidos_lookup, tienda_hist_lookup,
                baseline_pedidos_lookup, baseline_hist_lookup)

    def _escribir_hoja_matricial(self, wb, nombre_hoja, fechas, lookup,
                                  DIAS_ES, _a_date, color_positivo="E2EFDA",
                                  fmt_val=None, fechas_hist=None,
                                  lookup_hist=None, color_hist="D6E4F0",
                                  unidades=None, dos_cols_fijas=False, con_pl=False):
        """
        Escribe una hoja con estructura: filas=(unidad,hora) × columnas=fechas.
        lookup         : dict (unidad, fecha_str, hora) → valor principal (estimado)
        fechas_hist    : lista opcional de fechas históricas (se agregan a la izquierda)
        lookup_hist    : dict (unidad, fecha_str, hora) → valor histórico
        color_hist     : color de fondo para celdas históricas con valor > 0
        fmt_val        : función opcional para formatear el valor antes de escribirlo
        unidades       : lista de claves a mostrar (default: self.poligonos)
        dos_cols_fijas : si True, col A=Marca, col B=Tienda, col C=Hora (para hoja tiendas)
        """
        from openpyxl.styles import Alignment

        if nombre_hoja in wb.sheetnames:
            del wb[nombre_hoja]
        ws = wb.create_sheet(nombre_hoja)

        hf        = Font(bold=True, color="FFFFFF", name="Arial", size=9)
        hfil      = PatternFill("solid", start_color="1F4E79")
        hfil_f    = PatternFill("solid", start_color="2E75B6")
        hfil_h    = PatternFill("solid", start_color="5B6E8C")   # header fechas históricas
        bord      = Border(left=Side(style="thin"), right=Side(style="thin"),
                           top=Side(style="thin"),  bottom=Side(style="thin"))
        al_c = Alignment(horizontal="center", vertical="center")
        al_l = Alignment(horizontal="left",   vertical="center")
        GRIS = "F2F2F2"

        # Lista completa de fechas: históricas (izquierda) + estimadas (derecha)
        fechas_hist = fechas_hist or []
        todas_fechas = list(fechas_hist) + list(fechas)
        hist_keys = set()
        for f in fechas_hist:
            if hasattr(f, "date"):   hist_keys.add(str(f.date()))
            elif hasattr(f, "year"): hist_keys.add(str(f)[:10])
            else:                    hist_keys.add(str(f)[:10])

        DIAS_NOMBRE = ["Lunes","Martes","Miércoles","Jueves","Viernes","Sábado","Domingo"]
        from datetime import datetime as _dth

        # Número de columnas fijas (antes de las fechas)
        # dos_cols_fijas: Marca+Tienda+Hora (3)
        # con_pl:         Polígono+PL+Hora  (3)
        # default:        Polígono+Hora     (2)
        n_fijas = 3 if (dos_cols_fijas or con_pl) else 2
        col_hora = n_fijas                      # índice 1-based de la col Hora

        # Fila 1 — día de semana
        for col in range(1, n_fijas + 1):
            c = ws.cell(row=1, column=col, value="")
            c.font = hf; c.fill = hfil; c.border = bord; c.alignment = al_c
        if dos_cols_fijas:
            ws.column_dimensions["A"].width = 20
            ws.column_dimensions["B"].width = 20
            ws.column_dimensions["C"].width = 8
        elif con_pl:
            ws.column_dimensions["A"].width = 16
            ws.column_dimensions["B"].width = 12
            ws.column_dimensions["C"].width = 8
        else:
            ws.column_dimensions["A"].width = 12
            ws.column_dimensions["B"].width = 8

        for j, fecha in enumerate(todas_fechas):
            col = j + n_fijas + 1
            if hasattr(fecha, "date"):   fecha_key = str(fecha.date())
            elif hasattr(fecha, "year"): fecha_key = str(fecha)[:10]
            else:                        fecha_key = str(fecha)[:10]
            es_hist = fecha_key in hist_keys
            try:
                nombre_dia = DIAS_NOMBRE[_dth.strptime(fecha_key, "%Y-%m-%d").weekday()]
            except Exception:
                nombre_dia = ""
            c = ws.cell(row=1, column=col, value=nombre_dia)
            c.font = hf
            c.fill = hfil_h if es_hist else hfil_f
            c.border = bord; c.alignment = al_c
            ws.column_dimensions[self._numero_a_letra(col)].width = 11
        ws.row_dimensions[1].height = 16

        # Fila 2 — subtotales (suma filas visibles al filtrar)
        for col in range(1, n_fijas + 1):
            c = ws.cell(row=2, column=col, value="")
            c.fill = hfil; c.border = bord

        for j in range(len(todas_fechas)):
            col       = j + n_fijas + 1
            col_letra = self._numero_a_letra(col)
            c = ws.cell(row=2, column=col,
                        value=f"=SUBTOTAL(9,{col_letra}4:{col_letra}9999)")
            c.font      = Font(bold=True, name="Arial", size=9, color="1F4E79")
            c.fill      = PatternFill("solid", start_color="D9D9D9")
            c.border    = bord
            c.alignment = al_c
        ws.row_dimensions[2].height = 16

        # Fila 3 — encabezados de columnas fijas + fecha dd/mm/yyyy
        if dos_cols_fijas:
            hdrs_fijos = ["Marca", "Tienda", "Hora"]
        elif con_pl:
            hdrs_fijos = ["Polígono", "PL", "Hora"]
        else:
            hdrs_fijos = ["Polígono", "Hora"]
        for col, h in enumerate(hdrs_fijos, 1):
            c = ws.cell(row=3, column=col, value=h)
            c.font = hf; c.fill = hfil; c.border = bord; c.alignment = al_c

        for j, fecha in enumerate(todas_fechas):
            col = j + n_fijas + 1
            if hasattr(fecha, "date"):   fecha_key = str(fecha.date())
            elif hasattr(fecha, "year"): fecha_key = str(fecha)[:10]
            else:                        fecha_key = str(fecha)[:10]
            label = fecha_key[8:10] + "/" + fecha_key[5:7] + "/" + fecha_key[:4]
            es_hist = fecha_key in hist_keys
            c = ws.cell(row=3, column=col, value=label)
            c.font = hf
            c.fill = hfil_h if es_hist else hfil_f
            c.border = bord; c.alignment = al_c
        ws.row_dimensions[3].height = 20

        # Datos
        _unidades = unidades if unidades is not None else self.poligonos
        fila = 4
        for poligono in _unidades:
            for hora in range(24):
                bg = "FFFFFF" if hora % 2 == 0 else GRIS
                if dos_cols_fijas:
                    tmap = self.tiendas_baseline_map if poligono in self.tiendas_baseline_map else self.tiendas_map
                    marca_val, tienda_val = tmap.get(poligono, (poligono, ""))
                    c = ws.cell(row=fila, column=1, value=marca_val)
                    c.font  = Font(name="Arial", size=9, bold=(hora==0))
                    c.fill  = PatternFill("solid", start_color=bg)
                    c.border = bord; c.alignment = al_l
                    c = ws.cell(row=fila, column=2, value=tienda_val)
                    c.font  = Font(name="Arial", size=9, bold=(hora==0))
                    c.fill  = PatternFill("solid", start_color=bg)
                    c.border = bord; c.alignment = al_l
                elif con_pl:
                    pl_val = self.pl_super_map.get(poligono, ("", ""))[0]
                    c = ws.cell(row=fila, column=1, value=poligono)
                    c.font  = Font(name="Arial", size=9, bold=(hora==0))
                    c.fill  = PatternFill("solid", start_color=bg)
                    c.border = bord; c.alignment = al_l
                    c = ws.cell(row=fila, column=2, value=pl_val)
                    c.font  = Font(name="Arial", size=9, bold=(hora==0))
                    c.fill  = PatternFill("solid", start_color=bg)
                    c.border = bord; c.alignment = al_l
                else:
                    c = ws.cell(row=fila, column=1, value=poligono)
                    c.font  = Font(name="Arial", size=9, bold=(hora==0))
                    c.fill  = PatternFill("solid", start_color=bg)
                    c.border = bord; c.alignment = al_l

                c = ws.cell(row=fila, column=col_hora, value=f"{hora}:00")
                c.font  = Font(name="Arial", size=9)
                c.fill  = PatternFill("solid", start_color=bg)
                c.border = bord; c.alignment = al_c

                for j, fecha in enumerate(todas_fechas):
                    col = j + n_fijas + 1
                    if hasattr(fecha, "date"):   fecha_key = str(fecha.date())
                    elif hasattr(fecha, "year"): fecha_key = str(fecha)[:10]
                    else:                        fecha_key = str(fecha)[:10]

                    es_hist = fecha_key in hist_keys

                    if es_hist and lookup_hist is not None:
                        raw = lookup_hist.get((poligono, fecha_key, hora), 0)
                        color_activo = color_hist
                        font_color   = "1A3A5C"
                    else:
                        raw = lookup.get((poligono, fecha_key, hora), 0)
                        color_activo = color_positivo
                        font_color   = "1F4E79"

                    val = fmt_val(raw) if fmt_val else raw
                    positivo = val > 0 if isinstance(val, (int, float)) else bool(val)

                    c = ws.cell(row=fila, column=col, value=val)
                    c.font  = Font(name="Arial", size=9,
                                   bold=positivo,
                                   color=font_color if positivo else "BFBFBF")
                    c.fill  = PatternFill("solid",
                                          start_color=color_activo if positivo else bg)
                    c.border = bord; c.alignment = al_c

                fila += 1

        # Inmovilizar encabezados (filas 1-3) y activar filtro en fila 3
        ws.freeze_panes = "A4"
        last_col = self._numero_a_letra(n_fijas + len(todas_fechas))
        ws.auto_filter.ref = f"A3:{last_col}3"

        return fila - 4   # total filas escritas

    def _escribir_drivers_por_hora(self, crear_baseline=True):
        """Escribe las 3 hojas matriciales: Drivers, Pedidos y Productividad por hora."""
        print(f"\n📊 Escribiendo hojas matriciales...")

        (fechas, drivers_lkp, pedidos_lkp, DIAS_ES, _a_date,
         fechas_hist, hist_pedidos_lkp,
         tienda_pedidos_lkp, tienda_hist_lkp,
         baseline_pedidos_lkp, baseline_hist_lkp) = self._preparar_datos_por_hora()

        # Todas las unidades con demanda (polígonos + tiendas con Poligono=="Tienda")
        # para que las hojas matriciales incluyan todo lo que aparece en Resumen de turnos
        todas_unidades_demanda = sorted({k[0] for k in self.demanda})

        # Productividad: pedidos / drivers (por hora, evitando /0)
        prod_lookup = {}
        for key, ped in pedidos_lkp.items():
            drv = drivers_lkp.get(key, 0)
            prod_lookup[key] = round(ped / drv, 2) if drv > 0 else 0

        wb = load_workbook(self.archivo_forecast)

        n1 = self._escribir_hoja_matricial(
            wb, "Drivers por hora", fechas, drivers_lkp, DIAS_ES, _a_date,
            color_positivo="E2EFDA",
            unidades=todas_unidades_demanda,
            con_pl=True,
        )
        print(f"  ✅ 'Drivers por hora'      : {n1} filas × {len(fechas)} fechas")

        n2 = self._escribir_hoja_matricial(
            wb, "Pedidos por hora", fechas, pedidos_lkp, DIAS_ES, _a_date,
            color_positivo="FFF2CC",
            fmt_val=lambda v: round(v, 1) if v else 0,
            fechas_hist=fechas_hist,
            lookup_hist=hist_pedidos_lkp,
            color_hist="D6E4F0",
            unidades=todas_unidades_demanda,
            con_pl=True,
        )
        total_fechas_ped = len(fechas_hist) + len(fechas)
        print(f"  ✅ 'Pedidos por hora'       : {n2} filas × {total_fechas_ped} fechas ({len(fechas_hist)} hist + {len(fechas)} est)")

        n2t = self._escribir_hoja_matricial(
            wb, "Pedidos por hora por tienda", fechas, tienda_pedidos_lkp, DIAS_ES, _a_date,
            color_positivo="FFF2CC",
            fmt_val=lambda v: round(v, 1) if v else 0,
            fechas_hist=fechas_hist,
            lookup_hist=tienda_hist_lkp,
            color_hist="D6E4F0",
            unidades=self.tiendas,
            dos_cols_fijas=True,
        )
        print(f"  ✅ 'Pedidos por hora por tienda': {n2t} filas × {total_fechas_ped} fechas ({len(self.tiendas)} tiendas)")

        if crear_baseline and self.tiendas_baseline:
            # baseline_sin_mult solo tiene estimados.
            # Fechas futuras → baseline_pedidos_lkp
            # Fechas históricas → tienda_hist_lkp + variante POS de cada tienda
            # Para cada (clave, fecha, hora) sumar también (clave + " POS", fecha, hora)
            baseline_hist_con_pos = {}
            todas_claves_hist = set(k[0] for k in tienda_hist_lkp) |                                 set(k[0] for k in tienda_hist_lkp
                                    if k[0].endswith(" POS"))
            # Construir conjunto de claves base que aparecen en baseline
            for clave_base in self.tiendas_baseline:
                clave_pos = clave_base + " POS"
                # Recopilar todas las (fecha, hora) de ambas variantes
                fechas_horas = set()
                for (c, f, h) in tienda_hist_lkp:
                    if c in (clave_base, clave_pos):
                        fechas_horas.add((f, h))
                for (f, h) in fechas_horas:
                    val = (tienda_hist_lkp.get((clave_base, f, h), 0) +
                           tienda_hist_lkp.get((clave_pos,  f, h), 0))
                    if val:
                        baseline_hist_con_pos[(clave_base, f, h)] = val

            n_bl = self._escribir_hoja_matricial(
                wb, "Pedidos por hora baseline", fechas, baseline_pedidos_lkp, DIAS_ES, _a_date,
                color_positivo="FFF2CC",
                fmt_val=lambda v: round(v, 1) if v else 0,
                fechas_hist=fechas_hist,
                lookup_hist=baseline_hist_con_pos,
                color_hist="D6E4F0",
                unidades=self.tiendas_baseline,
                dos_cols_fijas=True,
            )
            print(f"  ✅ 'Pedidos por hora baseline'   : {n_bl} filas × {total_fechas_ped} fechas ({len(self.tiendas_baseline)} tiendas)")

        n3 = self._escribir_hoja_matricial(
            wb, "Productividad por hora", fechas, prod_lookup, DIAS_ES, _a_date,
            color_positivo="FCE4D6",
            fmt_val=lambda v: round(v, 2) if v else 0,
            unidades=todas_unidades_demanda,
            con_pl=True,
        )
        print(f"  ✅ 'Productividad por hora' : {n3} filas × {len(fechas)} fechas")

        wb.save(self.archivo_forecast)


    # ── Análisis inverso ──────────────────────────────────────────────────

    def _analisis_inverso(self):
        """
        Para cada (polígono, fecha) optimizado con drivers > 0:
        1. Calcula cuántos pedidos adicionales se necesitan para alcanzar margen_objetivo_pct.
        2. Distribuye esos pedidos en horas con capacidad libre; el sobrante (Caso B)
           se reparte proporcionalmente al patrón de demanda actual.
        3. Re-optimiza con la nueva demanda.
        4. Escribe 'Oportunidades Comerciales' y 'Comparativa Inverso'.
        """
        from datetime import datetime as _dth
        import math

        print(f"\n🔍 ANÁLISIS INVERSO (margen objetivo: {self.margen_objetivo_pct}%)...")

        registros = []

        for resultado in self.resultados_detallados:
            if resultado['total_drivers'] == 0:
                continue

            poligono        = resultado['poligono']
            fecha           = resultado['fecha']
            dia             = resultado['dia']
            pl_val, sup_val = self.pl_super_map.get(poligono, ("", ""))
            ciudad_val      = self.origen_map.get(poligono, "")

            # Ingreso efectivo por pedido para este polígono/fecha
            ingreso_efectivo = self._get_ingreso(poligono, fecha)

            # ── Números base ──────────────────────────────────────────────
            costo_fijo        = sum(a['costo_total'] for a in resultado['asignaciones'])
            pedidos_actuales  = resultado['total_atendidos']
            ingresos_actuales = round(pedidos_actuales * ingreso_efectivo, 2)
            margen_actual_s   = round(ingresos_actuales - costo_fijo, 2)
            margen_actual_pct = round(margen_actual_s / costo_fijo * 100, 1) if costo_fijo > 0 else 0.0

            # ── Target ────────────────────────────────────────────────────
            ingresos_nec        = costo_fijo * (1 + self.margen_objetivo_pct / 100)
            pedidos_nec         = ingresos_nec / ingreso_efectivo if ingreso_efectivo > 0 else 0.0
            pedidos_adicionales = max(0.0, pedidos_nec - pedidos_actuales)

            # ── Capacidad por hora de los drivers actuales ────────────────
            cap_hora = [0.0] * 24
            for asig in resultado['asignaciones']:
                t_info = self.turnos_catalogo.get(asig['turno'])
                if not t_info:
                    continue
                for h in range(24):
                    if t_info['cobertura'][h] == 1:
                        prod_vals  = self._productividad_de_unidad(poligono)
                        prod = (self.productividad_micro[h] if t_info['duracion'] <= 3
                                else prod_vals[h])
                        cap_hora[h] += asig['drivers'] * prod

            demanda_actual      = self.demanda.get((poligono, fecha), [0.0] * 24)
            cap_libre_hora      = [max(0.0, cap_hora[h] - demanda_actual[h]) for h in range(24)]
            capacidad_maxima    = round(sum(cap_hora), 1)
            capacidad_libre_tot = sum(cap_libre_hora)

            # ── Clasificar caso ───────────────────────────────────────────
            if margen_actual_pct >= self.margen_objetivo_pct:
                caso = '0-Rentable'
            elif pedidos_adicionales <= capacidad_libre_tot + 0.01:
                caso = 'A-Solo demanda'
            else:
                caso = 'B-Demanda+Capacidad'

            # ── Horas con capacidad libre (para equipo comercial) ─────────
            horas_libres_str = ", ".join(
                f"{h}:00" for h in range(24) if cap_libre_hora[h] >= 0.5
            ) or "—"

            # ── Distribuir pedidos adicionales en nueva demanda ───────────
            nueva_demanda      = list(demanda_actual)
            pedidos_absorbidos = 0.0

            if pedidos_adicionales > 0 and caso != '0-Rentable':
                # Fase 1: llenar horas ordenadas de mayor a menor capacidad libre
                horas_ord = sorted(range(24), key=lambda h: cap_libre_hora[h], reverse=True)
                restante  = pedidos_adicionales

                for h in horas_ord:
                    if restante <= 0:
                        break
                    agregar = min(cap_libre_hora[h], restante)
                    nueva_demanda[h] += agregar
                    pedidos_absorbidos += agregar
                    restante -= agregar

                # Fase 2 (solo Caso B): sobrante proporcional a demanda actual
                if restante > 0:
                    total_actual = sum(demanda_actual)
                    for h in range(24):
                        prop = demanda_actual[h] / total_actual if total_actual > 0 else 1 / 24
                        nueva_demanda[h] += restante * prop

            # ── Re-optimizar con nueva demanda ────────────────────────────
            if caso != '0-Rentable':
                exito_new, _, _, res_new = self._optimizar(
                    poligono, fecha,
                    demanda_override=nueva_demanda,
                    _registrar=False,
                )
            else:
                exito_new = True
                res_new   = resultado

            # ── Números nuevos ────────────────────────────────────────────
            if exito_new and res_new:
                costo_nuevo      = round(sum(a['costo_total'] for a in res_new['asignaciones']), 2)
                pedidos_nuevos   = round(res_new['total_atendidos'], 1)
                ingresos_nuevo   = round(pedidos_nuevos * ingreso_efectivo, 2)
                margen_nuevo_s   = round(ingresos_nuevo - costo_nuevo, 2)
                margen_nuevo_pct = round(margen_nuevo_s / costo_nuevo * 100, 1) if costo_nuevo > 0 else 0.0
                drivers_nuevos   = res_new['total_drivers']
                turnos_str       = " | ".join(
                    f"{a['drivers']}×{a['turno']} ({a['hora_ini']}:00-{'00' if (a['hora_fin'] + 1) == 24 else (a['hora_fin'] + 1)}:00)"
                    for a in res_new['asignaciones']
                ) or "—"
            else:
                costo_nuevo = pedidos_nuevos = ingresos_nuevo = 0.0
                margen_nuevo_s = margen_nuevo_pct = 0.0
                drivers_nuevos = 0
                turnos_str     = "Sin solución"

            # ── Pedidos adicionales redondeados hacia arriba (no se pueden fraccionar) ──
            pedidos_adicionales_ceil = math.ceil(pedidos_adicionales) if pedidos_adicionales > 0 else 0

            # ── Texto de acción comercial ─────────────────────────────────
            if caso == '0-Rentable':
                accion = f"Ya rentable ({margen_actual_pct:.1f}% > {self.margen_objetivo_pct}%)"
            elif caso == 'A-Solo demanda':
                accion = (f"Conseguir {pedidos_adicionales_ceil} pedidos más "
                          f"en horas: {horas_libres_str}")
            else:
                accion = (f"Conseguir {pedidos_adicionales_ceil} pedidos más — "
                          f"{math.ceil(pedidos_absorbidos)} caben en cap. actual; "
                          f"el resto requiere drivers adicionales")

            # ── Datos por hora para hoja de desglose ─────────────────────
            # pedidos_adicionales_hora: cuántos pedidos adicionales se asignaron a cada hora
            pedidos_adicionales_hora = [round(nueva_demanda[h] - demanda_actual[h], 2)
                                        for h in range(24)]

            registros.append({
                'poligono'                : poligono,
                'fecha'                   : fecha,
                'dia'                     : dia,
                'pl'                      : pl_val,
                'super'                   : sup_val,
                'caso'                    : caso,
                'pedidos_actuales'        : round(pedidos_actuales, 1),
                'drivers_actuales'        : resultado['total_drivers'],
                'capacidad_maxima'        : capacidad_maxima,
                'costo_fijo'              : costo_fijo,
                'ingresos_actuales'       : ingresos_actuales,
                'margen_actual_s'         : margen_actual_s,
                'margen_actual_pct'       : margen_actual_pct,
                'pedidos_adicionales'     : pedidos_adicionales_ceil,
                'pedidos_absorbidos'      : math.ceil(pedidos_absorbidos),
                'horas_libres_str'        : horas_libres_str,
                'turnos_str'              : turnos_str,
                'drivers_nuevos'          : drivers_nuevos,
                'costo_nuevo'             : costo_nuevo,
                'ingresos_nuevo'          : ingresos_nuevo,
                'margen_nuevo_s'          : margen_nuevo_s,
                'margen_nuevo_pct'        : margen_nuevo_pct,
                'pedidos_nuevos'          : pedidos_nuevos,
                'accion'                  : accion,
                # datos horarios para hoja de desglose
                'demanda_actual_hora'     : demanda_actual,
                'cap_hora'                : cap_hora,
                'cap_libre_hora'          : cap_libre_hora,
                'pedidos_adicionales_hora': pedidos_adicionales_hora,
                'ciudad'                  : ciudad_val,
            })

        # Ordenar: B primero (más urgentes), luego A, luego 0; dentro de cada caso por fecha y polígono
        orden_caso = {'B-Demanda+Capacidad': 0, 'A-Solo demanda': 1, '0-Rentable': 2}
        registros.sort(key=lambda r: (orden_caso.get(r['caso'], 9), r['fecha'], r['poligono']))

        # Escribir las tres hojas en una sola apertura del workbook
        wb = load_workbook(self.archivo_forecast)
        self._escribir_resumen_diario(wb)
        self._escribir_oportunidades(wb, registros)
        self._escribir_comparativa(wb, registros)
        self._escribir_desglose_horas(wb, registros)
        self._escribir_mapa_capacidad(wb, registros)
        wb.save(self.archivo_forecast)

        n_b = sum(1 for r in registros if r['caso'] == 'B-Demanda+Capacidad')
        n_a = sum(1 for r in registros if r['caso'] == 'A-Solo demanda')
        n_0 = sum(1 for r in registros if r['caso'] == '0-Rentable')
        print(f"  ✅ {len(registros)} polígonos analizados: "
              f"{n_0} rentables | {n_a} solo demanda | {n_b} demanda+capacidad")
        print(f"  📄 Hojas: 'Oportunidades Comerciales' y 'Comparativa Inverso'")


    def _escribir_resumen_diario(self, wb):
        """
        Escribe dos hojas matriciales de resumen financiero diario:
        - "Resumen diario polígono" : una fila por (polígono × métrica)
        - "Resumen diario tienda"   : una fila por (tienda × métrica)

        Columnas fijas: [Polígono/Marca, PL/Tienda, Métrica]
        Columnas de datos: una por fecha estimada
        6 métricas por unidad:
            1. Pedidos demanda      — total_pedidos del resultado
            2. Pedidos atendidos    — total_atendidos del resultado
            3. Capacidad instalada  — suma capacidad de todas las asignaciones
            4. Ingresos S/          — suma ingresos de todas las asignaciones
            5. Costo drivers S/     — suma costo_total de todas las asignaciones
            6. Margen S/            — ingresos - costos
        """
        from openpyxl.styles import Alignment
        from datetime import datetime as _dth

        METRICAS = [
            ("Pedidos demanda",      "E2EFDA"),
            ("Pedidos atendidos",    "E2EFDA"),
            ("Capacidad instalada",  "EBF3FB"),
            ("Ingresos S/",          "FFF2CC"),
            ("Costo drivers S/",     "FCE4D6"),
            ("Margen S/",            "F4CCFF"),
        ]
        N_MET = len(METRICAS)

        # ── Construir lookup (unidad, fecha_str) → {métrica: valor} ───────
        def _build_lookup(filtro_fn):
            """filtro_fn(poligono) → True si la unidad pertenece a este nivel"""
            lkp = {}
            for res in self.resultados_detallados:
                poli  = res["poligono"]
                if not filtro_fn(poli):
                    continue
                fecha_str = str(res["fecha"])[:10]
                cap   = sum(a["capacidad"]   for a in res["asignaciones"])
                ing   = sum(a["ingresos"]    for a in res["asignaciones"])
                cost  = sum(a["costo_total"] for a in res["asignaciones"])
                lkp[(poli, fecha_str)] = {
                    "Pedidos demanda"     : res["total_pedidos"],
                    "Pedidos atendidos"   : res["total_atendidos"],
                    "Capacidad instalada" : cap,
                    "Ingresos S/"         : round(ing,  2),
                    "Costo drivers S/"    : round(cost, 2),
                    "Margen S/"           : round(ing - cost, 2),
                }
            return lkp

        # Polígonos: excluir los que son clave de tienda (están en tiendas_map)
        claves_tienda = set(self.tiendas_map.keys())
        lkp_pol   = _build_lookup(lambda p: p not in claves_tienda)
        lkp_tienda = _build_lookup(lambda p: p in claves_tienda)

        # Fechas estimadas en orden (de resultados_detallados)
        fechas_set = sorted({str(r["fecha"])[:10] for r in self.resultados_detallados})

        # ── Estilos comunes ────────────────────────────────────────────────
        hf     = Font(bold=True, color="FFFFFF", name="Arial", size=9)
        hfil   = PatternFill("solid", start_color="1F4E79")
        hfil_f = PatternFill("solid", start_color="2E75B6")
        bord   = Border(left=Side(style="thin"), right=Side(style="thin"),
                        top=Side(style="thin"),  bottom=Side(style="thin"))
        al_c = Alignment(horizontal="center", vertical="center")
        al_l = Alignment(horizontal="left",   vertical="center")
        GRIS = "F2F2F2"
        DIAS_NOMBRE = ["Lunes","Martes","Miércoles","Jueves","Viernes","Sábado","Domingo"]

        def _escribir_hoja_resumen(nombre, unidades, lkp, col_a_hdr, col_b_fn):
            """
            nombre     : nombre de la hoja
            unidades   : lista ordenada de claves
            lkp        : dict (clave, fecha_str) → {métrica: valor}
            col_a_hdr  : header col A (ej "Polígono" o "Marca")
            col_b_fn   : función(clave) → (col_a_val, col_b_val, pl_val)
            """
            if nombre in wb.sheetnames:
                del wb[nombre]
            ws = wb.create_sheet(nombre)

            n_fijas = 3   # ColA + ColB + Métrica
            n_cols  = n_fijas + len(fechas_set)

            # Fila 1 — día de semana
            for col in range(1, n_fijas + 1):
                c = ws.cell(row=1, column=col, value="")
                c.font = hf; c.fill = hfil; c.border = bord; c.alignment = al_c
            for j, fk in enumerate(fechas_set):
                col = j + n_fijas + 1
                try:
                    nombre_dia = DIAS_NOMBRE[_dth.strptime(fk, "%Y-%m-%d").weekday()]
                except Exception:
                    nombre_dia = ""
                c = ws.cell(row=1, column=col, value=nombre_dia)
                c.font = hf; c.fill = hfil_f; c.border = bord; c.alignment = al_c
                ws.column_dimensions[self._numero_a_letra(col)].width = 11
            ws.row_dimensions[1].height = 16

            # Fila 2 — subtotales
            for col in range(1, n_fijas + 1):
                c = ws.cell(row=2, column=col, value="")
                c.fill = hfil; c.border = bord
            for j in range(len(fechas_set)):
                col = j + n_fijas + 1
                col_letra = self._numero_a_letra(col)
                c = ws.cell(row=2, column=col,
                            value=f"=SUBTOTAL(9,{col_letra}4:{col_letra}9999)")
                c.font      = Font(bold=True, name="Arial", size=9, color="1F4E79")
                c.fill      = PatternFill("solid", start_color="D9D9D9")
                c.border    = bord; c.alignment = al_c
            ws.row_dimensions[2].height = 16

            # Fila 3 — encabezados
            for col, hdr in enumerate([col_a_hdr, "PL" if col_a_hdr == "Polígono" else "Tienda", "Métrica"], 1):
                c = ws.cell(row=3, column=col, value=hdr)
                c.font = hf; c.fill = hfil; c.border = bord; c.alignment = al_c
            for j, fk in enumerate(fechas_set):
                col = j + n_fijas + 1
                label = fk[8:10] + "/" + fk[5:7] + "/" + fk[:4]
                c = ws.cell(row=3, column=col, value=label)
                c.font = hf; c.fill = hfil_f; c.border = bord; c.alignment = al_c
            ws.row_dimensions[3].height = 20

            # Anchos fijos
            ws.column_dimensions["A"].width = 20
            ws.column_dimensions["B"].width = 14
            ws.column_dimensions["C"].width = 20

            # Datos
            fila = 4
            for unidad in unidades:
                col_a_val, col_b_val = col_b_fn(unidad)
                for idx_met, (met_nombre, color_met) in enumerate(METRICAS):
                    bg = color_met if idx_met % 2 == 0 else GRIS
                    # Col A
                    c = ws.cell(row=fila, column=1, value=col_a_val)
                    c.font  = Font(name="Arial", size=9, bold=(idx_met == 0))
                    c.fill  = PatternFill("solid", start_color=bg)
                    c.border = bord; c.alignment = al_l
                    # Col B
                    c = ws.cell(row=fila, column=2, value=col_b_val)
                    c.font  = Font(name="Arial", size=9, bold=(idx_met == 0))
                    c.fill  = PatternFill("solid", start_color=bg)
                    c.border = bord; c.alignment = al_l
                    # Col C — métrica
                    c = ws.cell(row=fila, column=3, value=met_nombre)
                    c.font  = Font(name="Arial", size=9)
                    c.fill  = PatternFill("solid", start_color=bg)
                    c.border = bord; c.alignment = al_l
                    # Datos por fecha
                    for j, fk in enumerate(fechas_set):
                        col = j + n_fijas + 1
                        val = lkp.get((unidad, fk), {}).get(met_nombre, 0)
                        val_fmt = round(val, 1) if val else 0
                        c = ws.cell(row=fila, column=col, value=val_fmt)
                        c.font   = Font(name="Arial", size=9)
                        c.fill   = PatternFill("solid", start_color=bg)
                        c.border = bord; c.alignment = al_c
                        if met_nombre in ("Ingresos S/", "Costo drivers S/", "Margen S/"):
                            c.number_format = "#,##0.00"
                    fila += 1

            # Freeze + autofilter en fila 3
            ws.freeze_panes = "A4"
            ws.auto_filter.ref = f"A3:{self._numero_a_letra(n_cols)}3"

        # ── Hoja 1: polígonos ──────────────────────────────────────────────
        unidades_pol = [p for p in self.poligonos if p not in claves_tienda]
        # col_b_fn para polígono → (poligono, PL)
        def col_b_pol(p):
            pl = self.pl_super_map.get(p, ("", ""))[0]
            return p, pl

        _escribir_hoja_resumen(
            "Resumen diario polígono",
            unidades_pol, lkp_pol,
            "Polígono", col_b_pol,
        )

        # ── Hoja 2: tiendas ────────────────────────────────────────────────
        unidades_tda = [t for t in self.tiendas if t in claves_tienda and t in {k[0] for k in lkp_tienda}]
        # col_b_fn para tienda → (Marca, Tienda)
        def col_b_tda(t):
            marca, tienda = self.tiendas_map.get(t, (t, ""))
            return marca, tienda

        _escribir_hoja_resumen(
            "Resumen diario tienda",
            unidades_tda, lkp_tienda,
            "Marca", col_b_tda,
        )

        print(f"  ✅ 'Resumen diario polígono': {len(unidades_pol)} unidades × {len(fechas_set)} fechas")
        print(f"  ✅ 'Resumen diario tienda'  : {len(unidades_tda)} unidades × {len(fechas_set)} fechas")


    def _escribir_oportunidades(self, wb, registros):
        """Hoja 1 del análisis inverso: sugerencias y nuevos turnos por polígono/fecha."""
        from openpyxl.styles import Alignment
        from datetime import datetime as _dth

        NOMBRE = "Oportunidades Comerciales"
        if NOMBRE in wb.sheetnames:
            del wb[NOMBRE]
        ws = wb.create_sheet(NOMBRE)

        hf   = Font(bold=True, color="FFFFFF", name="Arial", size=9)
        hfil = PatternFill("solid", start_color="1F4E79")
        bord = Border(left=Side(style="thin"), right=Side(style="thin"),
                      top=Side(style="thin"),  bottom=Side(style="thin"))
        al_c = Alignment(horizontal="center", vertical="center", wrap_text=True)
        al_l = Alignment(horizontal="left",   vertical="center", wrap_text=True)

        COLOR_CASO = {
            '0-Rentable'          : 'E2EFDA',
            'A-Solo demanda'      : 'FFF2CC',
            'B-Demanda+Capacidad' : 'FCE4D6',
        }
        FONT_CASO = {
            '0-Rentable'          : '375623',
            'A-Solo demanda'      : '7D6608',
            'B-Demanda+Capacidad' : '843C0C',
        }

        headers = [
            "Polígono", "Fecha", "Día", "PL", "Super", "Caso",
            "Pedidos\nActuales", "Capacidad\nMáx.",
            "Costo Fijo\nS/", "Ingresos\nActuales S/",
            "Margen\nActual S/", "Margen\nActual %",
            "Pedidos\nAdicionales\nNecesarios",
            "Absorbe\nCap. Actual",
            "Horas con\nCap. Libre",
            "Nuevos Turnos\nPropuestos",
            "Total Drivers\n(nuevo escenario)", "Drivers\nAdicionales\na Contratar",
            "Nuevo\nCosto S/", "Nuevos\nIngresos S/",
            "Nuevo\nMargen S/", "Nuevo\nMargen %",
            "Acción Comercial",
        ]
        anchos = [16, 12, 10, 10, 10, 22, 12, 12, 12, 16,
                  14, 12, 16, 14, 32, 48, 14, 14, 12, 16, 14, 12, 48]

        for col, h in enumerate(headers, 1):
            c = ws.cell(row=1, column=col, value=h)
            c.font = hf; c.fill = hfil; c.border = bord; c.alignment = al_c
        ws.row_dimensions[1].height = 42

        for i, ancho in enumerate(anchos, 1):
            ws.column_dimensions[self._numero_a_letra(i)].width = ancho

        for fila, r in enumerate(registros, 2):
            color = COLOR_CASO.get(r['caso'], 'FFFFFF')
            fcol  = FONT_CASO.get(r['caso'], '000000')
            bg    = PatternFill("solid", start_color=color)
            ft    = Font(name="Arial", size=9, color=fcol)
            ft_b  = Font(name="Arial", size=9, color=fcol, bold=True)

            try:
                fecha_fmt = _dth.strptime(r['fecha'], "%Y-%m-%d").strftime("%d/%m/%Y")
            except Exception:
                fecha_fmt = r['fecha']

            vals = [
                r['poligono'], fecha_fmt, r['dia'], r['pl'], r['super'], r['caso'],
                r['pedidos_actuales'], r['capacidad_maxima'],
                r['costo_fijo'], r['ingresos_actuales'],
                r['margen_actual_s'], f"{r['margen_actual_pct']:.1f}%",
                r['pedidos_adicionales'], r['pedidos_absorbidos'],
                r['horas_libres_str'],
                r['turnos_str'],
                r['drivers_nuevos'],
                max(0, r['drivers_nuevos'] - r['drivers_actuales']),
                r['costo_nuevo'], r['ingresos_nuevo'],
                r['margen_nuevo_s'], f"{r['margen_nuevo_pct']:.1f}%",
                r['accion'],
            ]

            # Columnas con alineación izquierda
            cols_izq = {1, 6, 15, 16, 23}
            for col, v in enumerate(vals, 1):
                c = ws.cell(row=fila, column=col, value=v)
                c.fill      = bg
                c.border    = bord
                c.font      = ft_b if col == 6 else ft   # Caso en negrita
                c.alignment = al_l if col in cols_izq else al_c
            ws.row_dimensions[fila].height = 32

    def _escribir_comparativa(self, wb, registros):
        """Hoja 2 del análisis inverso: tabla original vs nuevo con deltas."""
        from openpyxl.styles import Alignment
        from datetime import datetime as _dth

        NOMBRE = "Comparativa Inverso"
        if NOMBRE in wb.sheetnames:
            del wb[NOMBRE]
        ws = wb.create_sheet(NOMBRE)

        hf      = Font(bold=True, color="FFFFFF", name="Arial", size=9)
        hfil    = PatternFill("solid", start_color="1F4E79")
        hfil_or = PatternFill("solid", start_color="2E75B6")   # Original — azul medio
        hfil_nw = PatternFill("solid", start_color="375623")   # Nuevo    — verde oscuro
        hfil_dt = PatternFill("solid", start_color="843C0C")   # Delta    — naranja oscuro
        bord    = Border(left=Side(style="thin"), right=Side(style="thin"),
                         top=Side(style="thin"),  bottom=Side(style="thin"))
        al_c    = Alignment(horizontal="center", vertical="center", wrap_text=True)
        al_l    = Alignment(horizontal="left",   vertical="center")

        COLOR_CASO = {
            '0-Rentable'          : 'E2EFDA',
            'A-Solo demanda'      : 'FFF2CC',
            'B-Demanda+Capacidad' : 'FCE4D6',
        }

        # Fila 1: grupos fusionados (Identificación | ORIGINAL | NUEVO | DELTA)
        # Identificación: cols 1-4, Original: 5-10, Nuevo: 11-16, Delta: 17-21
        grupos = [
            (1,  4,  "Identificación",   hfil),
            (5,  10, "─── ORIGINAL ───", hfil_or),
            (11, 16, "──── NUEVO ────",  hfil_nw),
            (17, 21, "──── DELTA ────",  hfil_dt),
        ]
        for col_ini, col_fin, texto, fill in grupos:
            ws.merge_cells(start_row=1, start_column=col_ini,
                           end_row=1,   end_column=col_fin)
            c = ws.cell(row=1, column=col_ini, value=texto)
            c.font = hf; c.fill = fill; c.border = bord; c.alignment = al_c
        ws.row_dimensions[1].height = 20

        # Fila 2: headers de columna individuales
        headers2 = [
            "Polígono", "Fecha", "Día", "Caso",
            # Original (6 cols)
            "Pedidos", "Drivers", "Costo S/", "Ingresos S/", "Margen S/", "Margen %",
            # Nuevo (6 cols)
            "Pedidos", "Drivers", "Costo S/", "Ingresos S/", "Margen S/", "Margen %",
            # Delta (5 cols)
            "Pedidos Δ", "Costo Δ S/", "Ingresos Δ S/", "Margen Δ S/", "Margen Δ pp",
        ]
        fills_h2 = [hfil]*4 + [hfil_or]*6 + [hfil_nw]*6 + [hfil_dt]*5
        for col, (h, fill) in enumerate(zip(headers2, fills_h2), 1):
            c = ws.cell(row=2, column=col, value=h)
            c.font = hf; c.fill = fill; c.border = bord; c.alignment = al_c
        ws.row_dimensions[2].height = 28

        anchos = [16, 12, 10, 22, 10, 8, 12, 14, 12, 10,
                                   10, 8, 12, 14, 12, 10,
                                   10, 12, 14, 12, 12]
        for i, ancho in enumerate(anchos, 1):
            ws.column_dimensions[self._numero_a_letra(i)].width = ancho

        # Colores de delta: positivo/negativo según la métrica
        def _color_delta(val, positivo_es_bueno=True):
            """Retorna (color_fondo, color_fuente) según el signo del delta."""
            if abs(val) < 0.01:
                return 'F2F2F2', '7F7F7F'   # neutro
            if (val > 0) == positivo_es_bueno:
                return 'E2EFDA', '375623'   # verde
            return 'FCE4D6', '843C0C'       # rojo

        for fila, r in enumerate(registros, 3):
            color_caso = COLOR_CASO.get(r['caso'], 'FFFFFF')
            bg_caso    = PatternFill("solid", start_color=color_caso)
            ft         = Font(name="Arial", size=9)

            try:
                fecha_fmt = _dth.strptime(r['fecha'], "%Y-%m-%d").strftime("%d/%m/%Y")
            except Exception:
                fecha_fmt = r['fecha']

            # Deltas
            delta_ped  = round(r['pedidos_nuevos']   - r['pedidos_actuales'],  1)
            delta_cost = round(r['costo_nuevo']       - r['costo_fijo'],        2)
            delta_ing  = round(r['ingresos_nuevo']    - r['ingresos_actuales'], 2)
            delta_mar  = round(r['margen_nuevo_s']    - r['margen_actual_s'],   2)
            delta_pct  = round(r['margen_nuevo_pct']  - r['margen_actual_pct'], 1)

            # Columnas de identificación y datos
            vals_id = [r['poligono'], fecha_fmt, r['dia'], r['caso']]
            vals_or = [r['pedidos_actuales'], r['drivers_actuales'],
                       r['costo_fijo'], r['ingresos_actuales'],
                       r['margen_actual_s'], f"{r['margen_actual_pct']:.1f}%"]
            vals_nw = [r['pedidos_nuevos'], r['drivers_nuevos'],
                       r['costo_nuevo'], r['ingresos_nuevo'],
                       r['margen_nuevo_s'], f"{r['margen_nuevo_pct']:.1f}%"]
            vals_dt = [delta_ped, delta_cost, delta_ing, delta_mar, f"{delta_pct:+.1f}pp"]

            # Escribir identificación (fondo según caso)
            for col, v in enumerate(vals_id, 1):
                c = ws.cell(row=fila, column=col, value=v)
                c.font = ft; c.fill = bg_caso; c.border = bord
                c.alignment = al_l if col == 1 else al_c

            # Escribir original (fondo gris claro fijo)
            bg_or = PatternFill("solid", start_color="EBF3FB")
            for col, v in enumerate(vals_or, 5):
                c = ws.cell(row=fila, column=col, value=v)
                c.font = ft; c.fill = bg_or; c.border = bord; c.alignment = al_c

            # Escribir nuevo (fondo verde muy claro fijo)
            bg_nw = PatternFill("solid", start_color="EBF5E8")
            for col, v in enumerate(vals_nw, 11):
                c = ws.cell(row=fila, column=col, value=v)
                c.font = ft; c.fill = bg_nw; c.border = bord; c.alignment = al_c

            # Escribir delta con colores por signo
            # Pedidos Δ → positivo bueno
            # Costo Δ   → positivo malo (sube el costo)
            # Ingresos Δ→ positivo bueno
            # Margen Δ  → positivo bueno
            # Margen pp → positivo bueno
            bueno = [True, False, True, True, True]
            raw_deltas = [delta_ped, delta_cost, delta_ing, delta_mar, delta_pct]
            for col, (v_str, v_raw, es_bueno) in enumerate(zip(vals_dt, raw_deltas, bueno), 17):
                bg_col, fc_col = _color_delta(v_raw, positivo_es_bueno=es_bueno)
                c = ws.cell(row=fila, column=col, value=v_str)
                c.font   = Font(name="Arial", size=9, bold=True, color=fc_col)
                c.fill   = PatternFill("solid", start_color=bg_col)
                c.border = bord; c.alignment = al_c

            ws.row_dimensions[fila].height = 20

    def _escribir_desglose_horas(self, wb, registros):
        """
        Hoja plana con una fila por (polígono, fecha, hora).
        Ideal para tablas dinámicas y gráficas en Excel.
        Solo incluye horas donde hay demanda actual, capacidad o pedidos adicionales.
        Excluye polígonos con caso '0-Rentable' (no necesitan acción comercial).
        """
        from openpyxl.styles import Alignment
        from datetime import datetime as _dth

        NOMBRE = "Desglose por Hora"
        if NOMBRE in wb.sheetnames:
            del wb[NOMBRE]
        ws = wb.create_sheet(NOMBRE)

        hf   = Font(bold=True, color="FFFFFF", name="Arial", size=9)
        hfil = PatternFill("solid", start_color="1F4E79")
        bord = Border(left=Side(style="thin"), right=Side(style="thin"),
                      top=Side(style="thin"),  bottom=Side(style="thin"))
        al_c = Alignment(horizontal="center", vertical="center")
        al_l = Alignment(horizontal="left",   vertical="center")

        COLOR_CASO = {
            'A-Solo demanda'      : 'FFF2CC',
            'B-Demanda+Capacidad' : 'FCE4D6',
        }

        headers = [
            "Polígono", "Fecha", "Día", "PL", "Super", "Caso",
            "Hora",
            "Demanda\nActual", "Capacidad\nTotal", "Capacidad\nLibre",
            "Pedidos\nAdicionales\nSugeridos",
        ]
        anchos = [16, 12, 10, 10, 10, 22, 8, 14, 14, 14, 14]

        for col, h in enumerate(headers, 1):
            c = ws.cell(row=1, column=col, value=h)
            c.font = hf; c.fill = hfil; c.border = bord
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.row_dimensions[1].height = 42

        for i, ancho in enumerate(anchos, 1):
            ws.column_dimensions[self._numero_a_letra(i)].width = ancho

        fila = 2
        GRIS = "F2F2F2"

        for r in registros:
            if r['caso'] == '0-Rentable':
                continue

            try:
                fecha_fmt = _dth.strptime(r['fecha'], "%Y-%m-%d").strftime("%d/%m/%Y")
            except Exception:
                fecha_fmt = r['fecha']

            color    = COLOR_CASO.get(r['caso'], 'FFFFFF')
            dem_hora = r['demanda_actual_hora']
            cap_hora = r['cap_hora']
            cap_lib  = r['cap_libre_hora']
            ped_adic = r['pedidos_adicionales_hora']

            for h in range(24):
                # Solo escribir horas relevantes
                if dem_hora[h] == 0 and cap_hora[h] == 0 and ped_adic[h] == 0:
                    continue

                bg = color if ped_adic[h] > 0 else GRIS

                vals = [
                    r['poligono'], fecha_fmt, r['dia'], r['pl'], r['super'], r['caso'],
                    f"{h}:00",
                    round(dem_hora[h], 2),
                    round(cap_hora[h], 2),
                    round(cap_lib[h], 2),
                    round(ped_adic[h], 2) if ped_adic[h] > 0 else 0,
                ]

                cols_izq = {1, 6}
                for col, v in enumerate(vals, 1):
                    c = ws.cell(row=fila, column=col, value=v)
                    c.font      = Font(name="Arial", size=9,
                                       bold=(ped_adic[h] > 0),
                                       color="843C0C" if (r['caso'] == 'B-Demanda+Capacidad'
                                                          and ped_adic[h] > 0)
                                             else "7D6608" if ped_adic[h] > 0
                                             else "595959")
                    c.fill      = PatternFill("solid", start_color=bg)
                    c.border    = bord
                    c.alignment = al_l if col in cols_izq else al_c
                fila += 1

        total_filas = fila - 2
        print(f"  ✅ 'Desglose por Hora'      : {total_filas} filas")

    def _escribir_mapa_capacidad(self, wb, registros):
        """
        Hoja 'Mapa de Capacidad' — heatmap dinámico de capacidad libre promedio
        por hora del día y día de la semana, filtrable por PL vía dropdown.

        Estructura:
          Área visible  (cols A–H): heatmap 24h × 7 días con formato condicional.
          Área oculta   (cols K–S): tabla de promedios pre-computados (PL × hora × día).
          Las celdas del heatmap usan SUMPRODUCT para leer del área oculta según el PL
          seleccionado en B2, por lo que se actualizan al cambiar el dropdown.

        Festivos excluidos del promedio según ciudad del polígono:
          - festivo_nacional → excluye para todos
          - festivo_aqp      → excluye solo si ciudad = Arequipa
          - festivo_cusco    → excluye solo si ciudad = Cusco
        """
        from collections import defaultdict
        from datetime import datetime as _dt
        from openpyxl.styles import Alignment
        from openpyxl.worksheet.datavalidation import DataValidation
        from openpyxl.formatting.rule import ColorScaleRule
        from openpyxl.chart import LineChart, Reference

        NOMBRE = "Mapa de Capacidad"
        if NOMBRE in wb.sheetnames:
            del wb[NOMBRE]
        ws = wb.create_sheet(NOMBRE)

        DIAS = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]

        # ── 1. Pre-computar promedios por (PL, día_semana, hora) ─────────────
        sums   = defaultdict(lambda: defaultdict(lambda: defaultdict(float)))
        counts = defaultdict(lambda: defaultdict(lambda: defaultdict(int)))

        for r in registros:
            ciudad  = r.get('ciudad', '')
            fecha   = r['fecha']
            pl_raw  = r['pl']
            pl      = str(pl_raw).strip() if pl_raw else "Sin PL"
            cap_lib = r.get('cap_libre_hora', [0.0] * 24)

            # Excluir festivos según ciudad del polígono
            ciudad_l = ciudad.lower().strip()
            es_festivo = (
                fecha in self.festivos_nacionales
                or (ciudad_l in ("arequipa", "aqp") and fecha in self.festivos_aqp)
                or (ciudad_l == "cusco" and fecha in self.festivos_cusco)
            )
            if es_festivo:
                continue

            try:
                dow = _dt.strptime(fecha, "%Y-%m-%d").weekday()  # 0=Lun … 6=Dom
            except ValueError:
                continue

            for h in range(24):
                v = float(cap_lib[h]) if cap_lib[h] else 0.0
                sums[pl][dow][h]        += v
                counts[pl][dow][h]      += 1
                sums["TODOS"][dow][h]   += v
                counts["TODOS"][dow][h] += 1

        # Construir lista de PLs ordenada, con TODOS primero
        todos_pl  = sorted({str(r['pl']).strip() for r in registros if r['pl']})
        pl_lista  = ["TODOS"] + todos_pl

        # Calcular promedios
        avgs = {}
        for pl in pl_lista:
            avgs[pl] = {}
            for dow in range(7):
                avgs[pl][dow] = {}
                for h in range(24):
                    c = counts[pl][dow][h]
                    avgs[pl][dow][h] = round(sums[pl][dow][h] / c, 2) if c > 0 else 0.0

        # ── 2. Estilos ────────────────────────────────────────────────────────
        hf   = Font(bold=True, color="FFFFFF", name="Arial", size=9)
        hfil = PatternFill("solid", start_color="1F4E79")
        bord = Border(left=Side(style="thin"), right=Side(style="thin"),
                      top=Side(style="thin"),  bottom=Side(style="thin"))
        al_c = Alignment(horizontal="center", vertical="center")
        al_l = Alignment(horizontal="left",   vertical="center")

        # ── 3. Título — Fila 1 ────────────────────────────────────────────────
        ws.merge_cells("A1:H1")
        c = ws.cell(row=1, column=1,
                    value="📊  MAPA DE CAPACIDAD LIBRE — COMPORTAMIENTO SEMANAL PROMEDIO")
        c.font      = Font(bold=True, name="Arial", size=11, color="1F4E79")
        c.alignment = al_c
        ws.row_dimensions[1].height = 24

        # ── 4. Fila 2: dropdown PL + nota ─────────────────────────────────────
        c = ws.cell(row=2, column=1, value="PL:")
        c.font = Font(bold=True, name="Arial", size=10)
        c.alignment = Alignment(horizontal="left", vertical="center")

        c_drop = ws.cell(row=2, column=2, value="TODOS")
        c_drop.font      = Font(bold=True, name="Arial", size=10, color="1F4E79")
        c_drop.fill      = PatternFill("solid", start_color="D9E1F2")
        c_drop.border    = bord
        c_drop.alignment = al_c

        ws.merge_cells("C2:H2")
        c_nota = ws.cell(row=2, column=3,
                         value="⚠  Festivos nacionales y regionales (AQP / Cusco) excluidos del promedio")
        c_nota.font      = Font(italic=True, name="Arial", size=8, color="595959")
        c_nota.alignment = al_l

        # Data validation (dropdown en B2)
        pl_formula = '"' + ','.join(pl_lista) + '"'
        dv = DataValidation(type="list", formula1=pl_formula,
                            allow_blank=False, showDropDown=False)
        dv.sqref = "B2"
        ws.add_data_validation(dv)

        ws.row_dimensions[2].height = 18

        # ── 5. Fila 3: separador ──────────────────────────────────────────────
        ws.row_dimensions[3].height = 6

        # ── 6. Fila 4: headers del heatmap ────────────────────────────────────
        for col, hdr in enumerate(["Hora"] + DIAS, 1):
            c = ws.cell(row=4, column=col, value=hdr)
            c.font = hf; c.fill = hfil; c.border = bord; c.alignment = al_c
        ws.row_dimensions[4].height = 18

        # Anchos
        ws.column_dimensions["A"].width = 7
        for col_idx in range(2, 9):  # B-H
            ws.column_dimensions[self._numero_a_letra(col_idx)].width = 9

        # ── 7. Área oculta: cols K–S ──────────────────────────────────────────
        # K(11) = PL  |  L(12) = Hora  |  M(13)..S(19) = Lun..Dom
        COL_H_PL   = 11   # K
        COL_H_HORA = 12   # L
        COL_H_DIA0 = 13   # M = Lun

        # Header de área oculta en fila 4
        ws.cell(row=4, column=COL_H_PL,   value="_PL")
        ws.cell(row=4, column=COL_H_HORA, value="_Hora")
        for d, dia in enumerate(DIAS):
            ws.cell(row=4, column=COL_H_DIA0 + d, value=dia)

        # Datos ocultos: 5 → 5 + len(pl_lista)*24 - 1
        hidden_start = 5
        hidden_row   = hidden_start
        for pl in pl_lista:
            for h in range(24):
                ws.cell(row=hidden_row, column=COL_H_PL,   value=pl)
                ws.cell(row=hidden_row, column=COL_H_HORA, value=h)
                for d in range(7):
                    ws.cell(row=hidden_row, column=COL_H_DIA0 + d,
                            value=avgs[pl][d][h])
                hidden_row += 1

        hidden_end = hidden_row - 1

        # Ocultar cols K–S
        for col_idx in range(COL_H_PL, COL_H_DIA0 + 7):
            ws.column_dimensions[self._numero_a_letra(col_idx)].hidden = True

        # ── 8. Filas 5–28: heatmap con fórmulas SUMPRODUCT ────────────────────
        col_pl_ltr   = self._numero_a_letra(COL_H_PL)
        col_hora_ltr = self._numero_a_letra(COL_H_HORA)

        for h in range(24):
            row = 5 + h
            # Col A: etiqueta de hora
            c = ws.cell(row=row, column=1, value=f"{h}:00")
            c.font      = Font(name="Arial", size=9, bold=True)
            c.fill      = PatternFill("solid", start_color="D9E1F2")
            c.border    = bord
            c.alignment = al_c

            # Cols B–H: SUMPRODUCT → busca en área oculta (PL=$B$2, hora=h)
            for d in range(7):
                col      = 2 + d
                dia_col  = self._numero_a_letra(COL_H_DIA0 + d)
                formula  = (
                    f"=SUMPRODUCT("
                    f"({col_pl_ltr}${hidden_start}:{col_pl_ltr}${hidden_end}=$B$2)*"
                    f"({col_hora_ltr}${hidden_start}:{col_hora_ltr}${hidden_end}={h})*"
                    f"{dia_col}${hidden_start}:{dia_col}${hidden_end})"
                )
                c = ws.cell(row=row, column=col, value=formula)
                c.font          = Font(name="Arial", size=9)
                c.border        = bord
                c.alignment     = al_c
                c.number_format = "0.0"

            ws.row_dimensions[row].height = 14

        # ── 9. Fila 29: total por día ─────────────────────────────────────────
        ROW_TOTAL = 29
        c = ws.cell(row=ROW_TOTAL, column=1, value="TOTAL")
        c.font      = hf
        c.fill      = hfil
        c.border    = bord
        c.alignment = al_c
        ws.row_dimensions[ROW_TOTAL].height = 16

        for d in range(7):
            col     = 2 + d
            col_ltr = self._numero_a_letra(col)
            c = ws.cell(row=ROW_TOTAL, column=col,
                        value=f"=SUM({col_ltr}5:{col_ltr}28)")
            c.font          = hf
            c.fill          = hfil
            c.border        = bord
            c.alignment     = al_c
            c.number_format = "0.0"

        # ── 10. Formato condicional: escala de color blanco→azul en B5:H28 ────
        rule = ColorScaleRule(
            start_type='num',        start_value=0,   start_color='FFFFFF',
            mid_type='percentile',   mid_value=50,    mid_color='BDD7EE',
            end_type='max',                           end_color='1F4E79',
        )
        ws.conditional_formatting.add("B5:H28", rule)

        # ── 11. Gráfico de líneas apiladas (debajo del heatmap) ──────────────
        from openpyxl.chart import LineChart
        chart = LineChart()
        chart.grouping     = "stacked"
        chart.title        = "Capacidad Libre Acumulativa por Hora del Día"
        chart.y_axis.title = "Pedidos (capacidad libre acumulada)"
        chart.x_axis.title = "Hora"
        chart.style        = 10
        chart.width        = 16   # más estrecho para que no se desborde
        chart.height       = 10

        # Datos: cols B–H (Lun–Dom), filas 4–28 (incluye header de días como leyenda)
        data = Reference(ws, min_col=2, max_col=8, min_row=4, max_row=28)
        chart.add_data(data, titles_from_data=True)

        # Categorías: col A filas 5–28 (etiquetas de hora "0:00"…"23:00")
        cats = Reference(ws, min_col=1, min_row=5, max_row=28)
        chart.set_categories(cats)

        # Forzar eje X como eje de categorías de texto para que muestre las etiquetas
        chart.x_axis.lblOffset = 100

        ws.add_chart(chart, "A31")

        # ── 12. Freeze panes ──────────────────────────────────────────────────
        ws.freeze_panes = "B5"

        print(f"  ✅ 'Mapa de Capacidad'       : {len(pl_lista)} PLs × 24 horas "
              f"({'×'.join(str(len(avgs[p][0])) for p in ['TODOS'])} días)")

    def ejecutar(self, crear_baseline=True):
        from datetime import timedelta as _td_ej, datetime as _dt_ej

        t0 = time.time()

        print(f"\n{'='*65}")
        print(f"🔁 INICIO DE OPTIMIZACIÓN")
        total_opts = len(self.demanda)
        print(f"   {len(self.poligonos)} polígonos + {len(self.tiendas)} tiendas × {len(self.fechas)} fechas = {total_opts} optimizaciones")
        print(f"{'='*65}")

        ok = err = sin_dem = sin_conf = 0

        # Acumular capacidad overnight por polígono y fecha
        # {poligono: {fecha_str: {hora_0_5: pedidos_cubiertos}}}
        overnight_by_poly = defaultdict(dict)

        todas_unidades = list(self.poligonos) + list(self.tiendas)
        for poligono in todas_unidades:
            print(f"\n📍 {poligono}")
            fechas_poli = sorted(f for (p, f) in self.demanda if p == poligono)
            for fecha in fechas_poli:
                # Recuperar la capacidad overnight comprometida desde el día anterior
                fecha_prev = (_dt_ej.strptime(fecha, "%Y-%m-%d") - _td_ej(days=1)).strftime("%Y-%m-%d")
                oc = overnight_by_poly[poligono].get(fecha_prev, {})

                t_ini = time.time()
                exito, msg, _ = self._optimizar_cobertura_optima(poligono, fecha, overnight_committed=oc)
                seg = time.time() - t_ini

                if   "Sin demanda"   in msg: sin_dem  += 1
                elif "Sin turnos"    in msg or "Sin configuración" in msg: sin_conf += 1
                elif exito:                  ok       += 1
                else:                        err      += 1

                # Propagar overnight_capacity al día siguiente
                if exito:
                    for res in reversed(self.resultados_detallados):
                        if res["poligono"] == poligono and res["fecha"] == fecha:
                            oc_sig = res.get("overnight_capacity", {})
                            if oc_sig:
                                overnight_by_poly[poligono][fecha] = oc_sig
                                msg += f" → hereda {sum(oc_sig.values()):.0f} ped a {(_dt_ej.strptime(fecha, '%Y-%m-%d') + _td_ej(days=1)).strftime('%d/%m')}"
                            break

                print(f"  {fecha} → {msg}  ⏱ {seg:.1f}s")

        # Diagnóstico antes de escribir
        total_resultados = len(self.resultados_detallados)
        total_asig = sum(len(r["asignaciones"]) for r in self.resultados_detallados)
        total_drivers = sum(r["total_drivers"] for r in self.resultados_detallados)
        print(f"\n🔍 DIAGNÓSTICO:")
        print(f"  Resultados registrados : {total_resultados}")
        print(f"  Asignaciones totales   : {total_asig} turnos")
        print(f"  Drivers totales        : {total_drivers}")
        if total_resultados > 0 and total_asig == 0:
            print(f"  ⚠️  El optimizador resolvió pero asignó 0 drivers en todos los casos.")
            print(f"     Causas posibles:")
            print(f"     1. Margen negativo (costo/hora > ingreso/pedido × productividad)")
            print(f"     2. Restricción de cobertura infactible")
            r0 = self.resultados_detallados[0]
            print(f"     Ejemplo — {r0['poligono']} / {r0['fecha']} ({r0['dia']}):")
            print(f"       Pedidos: {r0['total_pedidos']:.0f} | Atendidos: {r0['total_atendidos']:.0f} | Margen: S/{r0['margen_optimo']:.0f}")

        self._escribir_resumen_turnos()
        self._escribir_drivers_por_hora(crear_baseline=crear_baseline)
        self._analisis_inverso()

        # Escribir alerta de tiendas sin horario definido (si las hay)
        if self.tiendas_sin_horario:
            wb = load_workbook(self.archivo_forecast)
            self._escribir_alerta_horarios(wb)
            wb.save(self.archivo_forecast)

        elapsed = time.time() - t0
        print(f"\n{'='*65}")
        print(f"📊 RESUMEN FINAL")
        print(f"{'='*65}")
        print(f"  ✅ Optimizados    : {ok}")
        print(f"  ⏭️  Sin demanda    : {sin_dem}")
        print(f"  ⚙️  Sin parámetros : {sin_conf}")
        print(f"  ❌ Con errores    : {err}")
        print(f"  ⏱️  Tiempo total   : {elapsed:.1f}s")
        print(f"\n🎯 Resultados en: {os.path.basename(self.archivo_forecast)} → hoja 'Resumen de turnos'")


# ─────────────────────────────────────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────────────────────────────────────

def main():
    print(f"\n{'🚀 '*12}")
    print(f"OPTIMIZADOR FLYPACK — v2.0")
    print(f"Sistema: {platform.system()}")
    print(f"{'🚀 '*12}")

    # ══════════════════════════════════════════════════════════════════════
    # ⚙️  CONFIGURACIÓN — ajustar antes de ejecutar
    # ══════════════════════════════════════════════════════════════════════

    # Cobertura mínima para tiendas marcadas como cobertura_100=Si
    # (0.0 = sin restricción, 1.0 = cubrir el 100% de su demanda)
    RATIO_COBERTURA_ESPECIAL   = 1.00

    # Margen mínimo % sobre costos que define "rentable" en el análisis inverso
    # Ejemplo: 20 → los ingresos deben superar los costos en al menos 20%
    MARGEN_OBJETIVO_PCT        = 20

    # Crear hoja "Pedidos por hora baseline" en el Excel de resultados
    # True = sí crear | False = omitir (útil si la hoja no se usa o ralentiza la ejecución)
    CREAR_BASELINE             = True

    # ══════════════════════════════════════════════════════════════════════

    # ── Rutas de los archivos ─────────────────────────────────────────────
    # Actualizar estas rutas según el entorno

    # ── Forecast: busca automáticamente Consolidado_*.xlsx ──────────────
    RUTA_FORECAST = buscar_forecast_automatico()

    if RUTA_FORECAST:
        print(f"✅ Forecast detectado: {os.path.basename(RUTA_FORECAST)}")
    else:
        print("\n❌ No se encontró ningún archivo Consolidado_*.xlsx.")
        print("   Asegúrate de que forecast_demanda.py se ejecutó primero")
        print("   y que el archivo está en la misma carpeta que este script.")
        return

    # ── Parámetros: busca Parametros_optimizacion.xlsx ───────────────────
    RUTA_PARAMETROS = resolver_ruta(
        r"G:\Mi unidad\AIMO\On demand\Estimacion drivers\Parametros_optimizacion.xlsx",
        "Parametros_optimizacion.xlsx"
    )

    if not RUTA_PARAMETROS:
        print("\n❌ No se encontró Parametros_optimizacion.xlsx.")
        return

    try:
        opt = OptimizadorFlypack(
            RUTA_FORECAST, RUTA_PARAMETROS,
            ratio_cobertura_especial=RATIO_COBERTURA_ESPECIAL,
            margen_objetivo_pct=MARGEN_OBJETIVO_PCT,
        )
        opt.ejecutar(crear_baseline=CREAR_BASELINE)
        print("\n✨ ¡Proceso completado exitosamente!")
    except Exception as e:
        print(f"\n❌ Error: {e}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    main()
