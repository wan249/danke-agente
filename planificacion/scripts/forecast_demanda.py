"""
FORECASTING V13.4: Días Similares + Fallback Jerárquico + POLÍGONOS + PREDICCIONES FUTURAS + CYBER + BLACK WEEK
- Modo PRUEBA: Una tienda específica O un polígono específico
- Modo PRODUCCIÓN: Todas las tiendas/polígonos con pedidos en últimos 30 días
- 4 niveles fallback: Tienda → Polígono → Marca+Ciudad → Producto+Ciudad
- NUEVO: Estimación por polígonos con fallback inteligente
- NUEVO: Predicciones 30 días futuros a nivel HORA
- NUEVO V13.4 (19/11/2026): BLACK WEEK alineada al Black Friday (FECHAS_BLACK_FRIDAY). Cada día de la
  semana del Black Friday se estima con el factor del día equivalente del año anterior (misma distancia
  al Black Friday) y con su perfil horario; el resto de los Cyber se mide aparte.
- NUEVO V13.3: variable CYBER (columna 'Cyber' si/no en 'Pedidos tottus' y en
  'Parametros por dia'): los días Cyber se excluyen de todos los niveles base y
  reciben su propio multiplicador (tienda → marca) y su propio perfil horario.
- Output: 2 hojas (Resumen + Predicciones Hora)
"""

import pandas as pd
import numpy as np
import warnings
import os
import time
import platform
import ssl
import certifi
from datetime import datetime, timedelta
from pathlib import Path
from sklearn.linear_model import Ridge
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import r2_score, mean_absolute_error
import lightgbm as lgb

warnings.filterwarnings('ignore')

# ============================================================
# CONFIGURACIÓN SSL PARA MAC
# ============================================================
# Detectar sistema operativo
SISTEMA_OPERATIVO = platform.system()
PYTHON_VERSION = platform.python_version()

print(f"\n{'='*60}")
print(f"🖥️  Sistema Operativo: {SISTEMA_OPERATIVO}")
print(f"🐍 Python Version: {PYTHON_VERSION}")

# Configurar SSL para Mac
if SISTEMA_OPERATIVO == "Darwin":  # Mac
    try:
        # Método 1: Usar certifi (recomendado)
        ssl._create_default_https_context = ssl._create_unverified_context
        print(f"🔒 Certificados SSL configurados para Mac")
    except Exception as e:
        print(f"⚠️ Advertencia SSL: {e}")

print(f"{'='*60}\n")

try:
    from statsmodels.tsa.seasonal import STL
    import statsmodels.api as sm
    STATSMODELS_DISPONIBLE = True
except ImportError:
    STATSMODELS_DISPONIBLE = False

try:
    from catboost import CatBoostRegressor
    CATBOOST_DISPONIBLE = True
except ImportError:
    CATBOOST_DISPONIBLE = False


# ============================================================
# FUNCIÓN AUXILIAR PARA LECTURA DE CSV CON MANEJO SSL
# ============================================================
def leer_csv_con_ssl_fallback(url, max_intentos=3):
    """
    Lee CSV desde URL con manejo robusto de errores SSL.
    Intenta con verificación SSL, luego sin verificación si falla.
    """
    import urllib.request
    
    for intento in range(max_intentos):
        try:
            # Intento normal
            df = pd.read_csv(url)
            return df
            
        except urllib.error.URLError as e:
            if 'CERTIFICATE_VERIFY_FAILED' in str(e):
                print(f"⚠️ Error SSL detectado (intento {intento + 1}/{max_intentos})")
                
                # Crear contexto SSL sin verificación (solo para Mac)
                if SISTEMA_OPERATIVO == "Darwin":
                    try:
                        import ssl
                        contexto_ssl = ssl._create_unverified_context()
                        
                        # Leer con urllib y luego con pandas
                        with urllib.request.urlopen(url, context=contexto_ssl) as response:
                            df = pd.read_csv(response)
                            print(f"✅ Datos cargados con contexto SSL alternativo")
                            return df
                    except Exception as e2:
                        print(f"⚠️ Fallback SSL falló: {e2}")
                        if intento < max_intentos - 1:
                            time.sleep(1)
                            continue
                        else:
                            raise
                else:
                    # En Windows, re-lanzar el error original
                    raise
            else:
                # Otro tipo de error URL
                raise
                
        except Exception as e:
            print(f"⚠️ Error en intento {intento + 1}: {e}")
            if intento < max_intentos - 1:
                time.sleep(1)
                continue
            else:
                raise
    
    raise Exception(f"No se pudo cargar datos después de {max_intentos} intentos")


def obtener_directorio_script():
    """
    Obtiene el directorio del script con soporte multiplataforma Windows/Mac.
    Intenta Windows primero (hardcoded), luego fallback a Mac/Unix.
    """
    import platform
    
    # Método 1: Windows (prioritario - hardcoded)
    try:
        if '__file__' in globals():
            # Intento Windows - ruta absoluta desde __file__
            directorio = str(Path(__file__).parent.absolute())
            
            # Validar que el directorio existe y es accesible
            if os.path.exists(directorio) and os.access(directorio, os.W_OK):
                print(f"✅ Directorio detectado (Windows): {directorio}")
                return directorio
            else:
                print(f"⚠️ Directorio Windows no accesible: {directorio}")
        
    except Exception as e:
        print(f"⚠️ Método Windows falló: {e}")
    
    # Método 2: Fallback Mac/Unix - Current Working Directory
    try:
        directorio = str(Path.cwd().absolute())
        
        # Validar acceso de escritura
        if os.path.exists(directorio) and os.access(directorio, os.W_OK):
            sistema = platform.system()
            print(f"✅ Directorio detectado (Fallback {sistema}): {directorio}")
            return directorio
        else:
            print(f"⚠️ Directorio {directorio} sin permisos de escritura")
    
    except Exception as e:
        print(f"⚠️ Fallback Mac/Unix falló: {e}")
    
    # Método 3: Último recurso - usar directorio home del usuario
    try:
        home_dir = str(Path.home() / "forecast_output")
        os.makedirs(home_dir, exist_ok=True)
        
        if os.access(home_dir, os.W_OK):
            print(f"✅ Directorio creado en HOME: {home_dir}")
            return home_dir
    
    except Exception as e:
        print(f"❌ Todos los métodos fallaron: {e}")
        # Último fallback - directorio temporal del sistema
        import tempfile
        temp_dir = tempfile.gettempdir()
        print(f"⚠️ Usando directorio temporal: {temp_dir}")
        return temp_dir


# ============================================================
# CONFIGURACIÓN GLOBAL
# ============================================================

class ConfiguracionSistema:
    """Configuración del sistema"""
    
    # MODO DE EJECUCIÓN
    MODO_PRUEBA = False
    MODO_PRUEBA_POLIGONO = False
    
    # CONFIGURACIÓN MODO PRUEBA
    TEST_MARCA = "MARIA ALMENARA"
    TEST_TIENDA = "ANDRES REYES"
    TEST_POLIGONO = 1

    # CONFIGURACIÓN MODO PRODUCCIÓN
    DIAS_ACTIVIDAD_RECIENTE = 5
    MIN_PEDIDOS_HISTORICOS = 5
    MIN_DIAS_HISTORICOS = 5

    # ESTIMACIÓN POR POLÍGONOS
    ESTIMAR_POR_POLIGONO = False
    MIN_PEDIDOS_TIENDA_INDIVIDUAL = 10
    MIN_DIAS_TIENDA_INDIVIDUAL = 10

    # PREDICCIONES FUTURAS
    DIAS_FUTUROS = 30
    GENERAR_PREDICCIONES_FUTURAS = True

    # GOOGLE SHEET
    SHEET_URL = 'https://docs.google.com/spreadsheets/d/' + __import__('os').environ['PLAN_HOJA_C'] + '/edit?gid=1378454415#gid=1378454415'
    SHEET_URL_PARAMETROS = 'https://docs.google.com/spreadsheets/d/' + __import__('os').environ['PLAN_HOJA_C'] + '/edit?gid=0#gid=0'
    COLUMNA_POLIGONO = 'POLIGONO'

    # ============================================================
    # FUENTES MANUALES (hojas del MISMO libro que se llenan a mano)
    # ============================================================
    # 'Pedidos tottus' NO se actualiza sola: se llena manualmente cada semana
    # con el reporte que envía el cliente. Por eso la ausencia de filas en los
    # últimos días NO significa "cero pedidos", significa "todavía no cargado".
    #
    # Tratamiento de estas fuentes:
    #   - Nunca se rellenan los días faltantes con ceros.
    #   - La actividad reciente se mide contra la última fecha CARGADA en esa
    #     hoja, no contra hoy (si no, la tienda se caería del consolidado).
    #   - El horizonte de 30 días se ancla a la fecha global, para que estas
    #     tiendas predigan el mismo rango que las demás.
    INCLUIR_FUENTES_MANUALES = True
    HOJAS_MANUALES = ['Pedidos tottus']

    # Atraso máximo tolerado en una hoja manual antes de dar sus tiendas por
    # inactivas (días entre hoy y la última fecha cargada en la hoja).
    DIAS_MAX_ATRASO_FUENTE_MANUAL = 21

    # Anclar el horizonte futuro de las fuentes manuales a la fecha de la
    # fuente automática.
    ANCLAR_FUTURO_FUENTES_MANUALES = True

    # ============================================================
    # HISTORIA MÍNIMA POR TIENDA (cambios de horario de atención)
    # ============================================================
    # Si una tienda cambió su horario, su historia anterior ya no describe
    # cómo vende hoy (p. ej. tenía pedidos de 18 a 21 h y ahora cierra a las
    # 18). Las filas con fecha_promesa ANTERIOR a la fecha indicada se
    # descartan al cargar los datos, así el modelo (días similares, fallback,
    # ML, MAPE) solo mira el período con el horario vigente.
    #
    #   (MARCA, TIENDA) en MAYÚSCULAS, sin tildes → 'YYYY-MM-DD' (inclusive)
    #   La tienda empata aunque venga como 'Tottus Lima Centro' o 'LIMA CENTRO'.
    #
    # Tottus Lima Centro: desde el 2026-09-14 cierra a las 18 h (Wan, 2026-10-20).
    HISTORIA_DESDE_POR_TIENDA = {
        ('TOTTUS', 'LIMA CENTRO'): '2026-09-14',
    }

    # ✅ MEJORA 3: Flag global para prints de diagnóstico
    # En producción mantener en False. Activar solo para debugging puntual.
    MODO_DEBUG = False

    # ML EN PARALELO
    # Si True: el ML sigue corriendo y sus predicciones se registran en la hoja
    # 'predicciones_ml' del Excel — útil para comparar ambos métodos.
    # Si False: el ML no corre y esa hoja no se genera.
    USAR_ML_PARALELO = True

    # HOJA BASELINE SIN MULTIPLICADORES
    # Si True: genera la hoja 'baseline_sin_mult' con el nivel_reciente puro
    # antes de aplicar multiplicadores — útil para diagnóstico.
    # Si False: esa hoja no se genera.
    MOSTRAR_BASELINE = True

    # ============================================================
    # TIENDAS REFERENCIA PARA FACTOR ESTACIONAL
    # ============================================================
    # Tiendas maduras con historia completa 2025, usadas para calcular
    # el factor estacional por ciudad como promedio de factores individuales.
    # Esto evita el sesgo de ramp-up y el sesgo de composición de portafolio.
    #
    # Reglas:
    #   - Solo tiendas con historia ininterrumpida y demanda estable en 2025
    #   - Se calcula un factor individual por tienda y se promedian con peso igual
    #   - Cusco no tiene referencia propia → usa factor de Arequipa
    #
    # Para agregar o quitar tiendas: editar las listas directamente aquí.
    # ============================================================
    TIENDAS_REFERENCIA_ESTACIONAL = {
        'lima': [
            ('Don Tito',          'La Molina'),
            ('Don Tito',          'Miraflores'),
            ('Don Tito',          'San Borja'),
            ('Don Tito',          'San Miguel'),
            ('Don Tito',          'Surco'),
            ('Primos Chicken Bar','La Molina'),
            ('Primos Chicken Bar','Miraflores'),
            ('Primos Chicken Bar','San Isidro'),
            ('Tori',              'Magdalena'),
            ('Tori',              'Miraflores'),
            ('Tori',              'San Borja'),
        ],
        'arequipa': [
            ('El Tablón', 'Cayma'),
            ('El Tablón', 'Comandante Espinar'),
        ],
    }


class SistemaMetricas:
    
        @staticmethod
        def calcular_mape(y_true, y_pred):
            y_true = np.array(y_true)
            y_pred = np.array(y_pred)
            
            if len(y_true) != len(y_pred):
                min_len = min(len(y_true), len(y_pred))
                y_true = y_true[:min_len]
                y_pred = y_pred[:min_len]
            
            mask = ~(np.isnan(y_true) | np.isnan(y_pred) | np.isinf(y_true) | np.isinf(y_pred))
            y_true = y_true[mask]
            y_pred = y_pred[mask]
            
            if len(y_true) == 0:
                return 999.0
            
            mask_con_pedidos = y_true > 0
            if mask_con_pedidos.sum() == 0:
                return 999.0
            
            y_true = y_true[mask_con_pedidos]
            y_pred = y_pred[mask_con_pedidos]
            
            mape = np.mean(np.abs((y_true - y_pred) / y_true)) * 100
            return min(mape, 999.0)
        
        @staticmethod
        def calcular_mape_por_dia(df_resultado):
            if 'fecha_promesa' not in df_resultado.columns:
                return 999.0
            
            real_por_dia = df_resultado.groupby('fecha_promesa')['orden'].sum().reset_index()
            pred_por_dia = df_resultado.groupby('fecha_promesa')['pedidos_predichos'].sum().reset_index()
            
            merged = real_por_dia.merge(pred_por_dia, on='fecha_promesa', how='left')
            merged['pedidos_predichos'] = merged['pedidos_predichos'].fillna(0)
            merged = merged[merged['orden'] > 0]
            
            if len(merged) == 0:
                return 999.0
            
            merged['mape'] = np.abs((merged['orden'] - merged['pedidos_predichos']) / merged['orden']) * 100
            return min(merged['mape'].mean(), 999.0)
        
        @staticmethod
        def calcular_mape_por_ventana(df_resultado):
            if 'ventana_id' not in df_resultado.columns:
                return 999.0
            
            real_por_ventana = df_resultado.groupby(['fecha_promesa', 'ventana_id'])['orden'].sum().reset_index()
            pred_por_ventana = df_resultado.groupby(['fecha_promesa', 'ventana_id'])['pedidos_predichos'].sum().reset_index()
            
            merged = real_por_ventana.merge(pred_por_ventana, on=['fecha_promesa', 'ventana_id'], how='left')
            merged['pedidos_predichos'] = merged['pedidos_predichos'].fillna(0)
            merged = merged[merged['orden'] > 0]
            
            if len(merged) == 0:
                return 999.0
            
            merged['mape'] = np.abs((merged['orden'] - merged['pedidos_predichos']) / merged['orden']) * 100
            return min(merged['mape'].mean(), 999.0)
        
        @staticmethod
        def calcular_mape_por_ventana_separado(df_comparacion):
            """Calcula MAPE separado para ventanas Rush vs Bottom"""
            try:
                if df_comparacion is None or len(df_comparacion) == 0:
                    return None, None, None
                
                if 'ventana_id' not in df_comparacion.columns:
                    print(f"         ⚠️ Sin ventana_id en comparación")
                    return None, None, None
                
                if 'orden' not in df_comparacion.columns or 'pedidos_predichos' not in df_comparacion.columns:
                    print(f"         ⚠️ Faltan columnas orden o pedidos_predichos")
                    return None, None, None
                
                ventanas_rush   = [4, 6]
                ventanas_bottom = [1, 2, 3, 5, 7]
                
                df_rush   = df_comparacion[df_comparacion['ventana_id'].isin(ventanas_rush)].copy()
                df_bottom = df_comparacion[df_comparacion['ventana_id'].isin(ventanas_bottom)].copy()
                
                if len(df_rush) > 0 and df_rush['orden'].sum() > 0:
                    mape_rush = SistemaMetricas.calcular_mape(df_rush['orden'], df_rush['pedidos_predichos'])
                else:
                    mape_rush = None
                    print(f"         ⚠️ Sin datos Rush válidos (registros={len(df_rush)})")
                
                if len(df_bottom) > 0 and df_bottom['orden'].sum() > 0:
                    mape_bottom = SistemaMetricas.calcular_mape(df_bottom['orden'], df_bottom['pedidos_predichos'])
                else:
                    mape_bottom = None
                    print(f"         ⚠️ Sin datos Bottom válidos (registros={len(df_bottom)})")
                
                stats_rush = {
                    'registros': len(df_rush),
                    'pedidos_reales': df_rush['orden'].sum() if len(df_rush) > 0 else 0,
                    'pedidos_predichos': df_rush['pedidos_predichos'].sum() if len(df_rush) > 0 else 0
                }
                stats_bottom = {
                    'registros': len(df_bottom),
                    'pedidos_reales': df_bottom['orden'].sum() if len(df_bottom) > 0 else 0,
                    'pedidos_predichos': df_bottom['pedidos_predichos'].sum() if len(df_bottom) > 0 else 0
                }
                
                return mape_rush, mape_bottom, {'rush': stats_rush, 'bottom': stats_bottom}
            
            except Exception as e:
                print(f"         ⚠️ Error calculando MAPE Rush/Bottom: {e}")
                import traceback
                traceback.print_exc()
                return None, None, None
        
        @staticmethod
        def calcular_mape_por_hora(df_resultado):
            """Calcula MAPE por hora"""
            try:
                if df_resultado is None or len(df_resultado) == 0:
                    return None
                
                df_con_pedidos = df_resultado[df_resultado['orden'] > 0].copy()
                
                if len(df_con_pedidos) == 0:
                    return None
                
                return SistemaMetricas.calcular_mape(df_con_pedidos['orden'], df_con_pedidos['pedidos_predichos'])
            
            except Exception as e:
                print(f"         ⚠️ Error calculando MAPE hora: {e}")
                return None

class SistemaJerarquicoV13:
    
    @staticmethod
    def _format_metric(value, decimals=2, suffix='%'):
        """
        Formatea métricas numéricas manejando None
        
        Args:
            value: Valor a formatear (puede ser None)
            decimals: Decimales a mostrar
            suffix: Sufijo (%, x, etc.)
        
        Returns:
            String formateado o 'N/A'
        """
        if value is None:
            return 'N/A'
        return f"{value:.{decimals}f}{suffix}"
    
    @staticmethod
    def _format_metric_with_limit(value, decimals=2, suffix='%', max_value=900, min_value=None):
        """
        Formatea métricas con límites superior e inferior
        
        Args:
            value: Valor a formatear
            decimals: Decimales a mostrar
            suffix: Sufijo (%, etc.)
            max_value: Valor máximo aceptable (900 = irreal, mostrar N/A)
            min_value: Valor mínimo aceptable (ej: -10 para R2)
        
        Returns:
            String formateado o 'N/A'
        """
        # Primero verificar None
        if value is None:
            return 'N/A'
        
        # Verificar límite superior
        if max_value is not None and value >= max_value:
            return 'N/A'
        
        # Verificar límite inferior
        if min_value is not None and value <= min_value:
            return 'N/A'
        
        # Formatear
        return f"{value:.{decimals}f}{suffix}"

    def _preparar_datos_futuros(self, df_futuro, top_features):
        """
        Prepara datos futuros con features necesarios para predicción
        """
        try:
            # Crear features temporales
            df_prep = self.crear_features_temporales_avanzadas(df_futuro.copy())
            
            # Verificar que tiene las columnas necesarias
            columnas_necesarias = ['fecha_promesa', 'orden']
            
            for col in columnas_necesarias:
                if col not in df_prep.columns:
                    print(f"   ⚠️ Columna necesaria faltante: {col}")
                    return None
            
            return df_prep
        
        except Exception as e:
            print(f"   ⚠️ Error preparando datos futuros: {e}")
            return None


    def _predecir_ventanas(self, modelo, df_futuro, top_features):
        """
        Predice usando modelo de ventanas
        """
        try:
            # Agrupar por ventana
            if 'ventana_id' not in df_futuro.columns and hasattr(self, 'hora_a_ventana'):
                df_futuro['ventana_id'] = df_futuro['hora_dia'].map(self.hora_a_ventana)
            
            df_vent = df_futuro.groupby(['fecha_promesa', 'ventana_id'])['orden'].sum().reset_index()
            
            # Preparar features
            X_pred, feats = self.preparar_features(df_vent, ['dia_semana', 'ventana_id'])
            
            # Filtrar solo features disponibles
            feats_disponibles = [f for f in top_features if f in X_pred.columns]
            
            if len(feats_disponibles) == 0:
                print(f"   ⚠️ Sin features disponibles para predicción")
                return None
            
            # Predecir
            y_pred = modelo.predict(X_pred[feats_disponibles])
            
            df_vent['pedidos_predichos'] = y_pred
            
            # Distribuir en horas
            df_pred_hora = self.distribuir_en_horas_similares(
                df_futuro,
                df_vent,
                top_features
            )
            
            return df_pred_hora
        
        except Exception as e:
            print(f"   ⚠️ Error prediciendo ventanas: {e}")
            return None


    def _predecir_dias(self, modelo, df_futuro, top_features):
        """
        Predice usando modelo directo por día
        """
        try:
            # Agrupar por día
            df_dia = df_futuro.groupby('fecha_promesa')['orden'].sum().reset_index()
            
            # Preparar features
            X_pred, feats = self.preparar_features(df_dia, ['dia_semana'])
            
            # Filtrar solo features disponibles
            feats_disponibles = [f for f in top_features if f in X_pred.columns]
            
            if len(feats_disponibles) == 0:
                return None
            
            # Predecir
            y_pred = modelo.predict(X_pred[feats_disponibles])
            
            df_dia['pedidos_predichos'] = y_pred
            
            # Mantener fecha_promesa como columna
            df_result = df_dia[['fecha_promesa', 'pedidos_predichos']].copy()
            
            return df_result
        
        except Exception as e:
            print(f"   ⚠️ Error prediciendo días: {e}")
            return None

    def identificar_features_disponibles_futuro(self):
        """
        Genera dinámicamente la lista de features disponibles para predicción futura.
        Combina features fijas + features de ciudad dinámicas + features de marca genéricas.
        """

        # Features base siempre disponibles para el futuro
        features_ok = [
            # Temporales básicos
            'mes', 'dia_del_mes', 'capacidad_mes',
            'dias_distancia_pago', 'dias_distancia_festivo_nacional',
            'post_pago_inmediato', 'pre_pago_inmediato', 'pre_pago_semana',
            'post_pago_cercano', 'post_pago_lejano', 'distancia_pago_abs',
            'es_festivo', 'pre_festivo', 'post_festivo',
            'es_inicio_mes', 'es_fin_mes',
            'finde_post_pago', 'finde_x_post_pago', 'lunes_x_post_pago',

            # Features de festivos específicos
            'festivo_nacional', 'festivo_aqp', 'festivo_cusco',

            # Lags largo plazo
            'lag_90', 'lag_180', 'lag_270', 'lag_365', 'lag_730',
            'lag_mismo_dia_52sem', 'lag_mismo_dia_104sem',

            # Rolling largo plazo
            'rolling_mean_90', 'rolling_mean_180', 'rolling_mean_365',
            'rolling_std_90', 'rolling_std_365',

            # Tendencias largo plazo
            'tendencia_90d', 'tendencia_180d',

            # CV largo plazo
            'cv_90d', 'cv_365d',

            # Momentum largo plazo
            'momentum_90d', 'momentum_180d',

            # Ratios anuales
            'ratio_vs_media_365d', 'ratio_vs_anio_pasado',
            'distancia_a_media_365d',

            # Diferencias anuales
            'diff_365', 'diff_pct_365',

            # Ventanas festivas
            'ventana_pre_festivo_nacional', 'ventana_post_festivo_nacional',
            'ventana_pre_festivoaqp', 'ventana_post_festivoaqp',
            'ventana_pre_festivocusco', 'ventana_post_festivocusco',

            # Features de marca genéricas (reemplaza one-hot hardcodeado)
            'marca_festivo', 'marca_pago', 'marca_festivo_regional',
        ]

        # Features de ciudad — dinámicas desde ciudades detectadas en la fuente
        ciudades_unicas = getattr(self, 'ciudades_unicas', [])
        columnas_festivo = getattr(self, 'columnas_festivo',
                                ['festivo_nacional', 'festivo_aqp', 'festivo_cusco'])

        for ciudad in ciudades_unicas:
            ciudad_col = ciudad.replace(' ', '_').replace('/', '_')
            # One-hot ciudad
            features_ok.append(f'ciudad_{ciudad_col}')
            # Interacciones ciudad × festivo
            for col_fest in columnas_festivo:
                features_ok.append(f'ciudad_{ciudad_col}_{col_fest}')
            # Interacción ciudad × pago
            features_ok.append(f'ciudad_{ciudad_col}_pago')

        return features_ok

    def __init__(self):
        self.directorio_trabajo = obtener_directorio_script()
        self.sistema_metricas = SistemaMetricas()
        
        self.ventanas = {
            1: list(range(0, 4)),    # 00–03 Madrugada
            2: list(range(4, 8)),    # 04–07 Madrugada tardía
            3: list(range(8, 12)),   # 08–11 Mañana
            4: list(range(12, 16)),  # 12–15 Almuerzo
            5: list(range(16, 18)),  # 16–17 Tarde
            6: list(range(18, 22)),  # 18–21 Cena
            7: list(range(22, 24))   # 22–23 Noche
        }
        
        self.hora_a_ventana = {}
        for ventana_id, horas in self.ventanas.items():
            for hora in horas:
                self.hora_a_ventana[hora] = ventana_id
        
        # Atributos para días similares
        self.df_completo = None
        self.marca_actual = None
        self.tienda_actual = None
        self.ciudad_actual = None
        self.producto_marca_actual = None
        self.poligono_actual = None
        
        # Almacenar modelos y features para predicciones futuras
        self.mejor_modelo_obj = None
        self.mejor_modelo_features = None
        self.df_hora_historico = None
        self.df_dia_historico = None

        # Info de festivos aplicados — para columnas de diagnóstico en Resumen
        self._info_festivos_aplicados = None
        
        print(f"Directorio: {self.directorio_trabajo}")
        print(f"V13.2: Días Similares + Fallback + POLÍGONOS + PREDICCIONES FUTURAS")

    def validar_schema_entrada(self, df, contexto="entrada"):
        """
        Valida que el DataFrame tenga las columnas mínimas necesarias.
        Avisa claramente qué falta antes de que el sistema falle profundo.
        Retorna True si es válido, False si hay errores críticos.
        """
        COLUMNAS_CRITICAS = ['fecha_promesa', 'orden', 'hora_dia']
        COLUMNAS_IMPORTANTES = [
            'dia_semana', 'mes', 'Marca', 'Tienda', 'Ciudad',
            'festivo_nacional', 'dia_pago', 'dias_distancia_pago'
        ]
        COLUMNAS_OPCIONALES = [
            'festivo_aqp', 'festivo_cusco', 'producto_marca',
            ConfiguracionSistema.COLUMNA_POLIGONO,
            'dias_distancia_festivoaqp', 'dias_distancia_festivocusco',
            COLUMNA_CYBER
        ]

        print(f"\n{'='*60}")
        print(f"VALIDANDO SCHEMA DE ENTRADA [{contexto}]")
        print(f"{'='*60}")
        print(f"   Registros: {len(df):,} | Columnas: {len(df.columns)}")

        errores = []
        advertencias = []
        info = []

        # Críticas — el sistema no puede correr sin estas
        for col in COLUMNAS_CRITICAS:
            if col not in df.columns:
                errores.append(f"FALTA columna crítica: '{col}'")
            else:
                n_nulos = df[col].isna().sum()
                if n_nulos > 0:
                    advertencias.append(f"'{col}' tiene {n_nulos:,} valores nulos ({n_nulos/len(df)*100:.1f}%)")

        # Importantes — degradan la calidad si faltan
        for col in COLUMNAS_IMPORTANTES:
            if col not in df.columns:
                advertencias.append(f"Columna importante ausente: '{col}' — features relacionadas serán omitidas")

        # Opcionales — solo informativas
        for col in COLUMNAS_OPCIONALES:
            if col not in df.columns:
                info.append(f"Columna opcional ausente: '{col}'")

        # Validar tipos básicos
        if 'fecha_promesa' in df.columns:
            if not pd.api.types.is_datetime64_any_dtype(df['fecha_promesa']):
                advertencias.append("'fecha_promesa' no es datetime — se intentará convertir")
        if 'orden' in df.columns:
            if not pd.api.types.is_numeric_dtype(df['orden']):
                errores.append("'orden' no es numérico — no se puede continuar")
        if 'hora_dia' in df.columns:
            if not pd.api.types.is_numeric_dtype(df['hora_dia']):
                advertencias.append("'hora_dia' no es numérico — puede causar errores en ventanas")

        # Reportar
        if errores:
            print(f"\n   ❌ ERRORES CRÍTICOS ({len(errores)}):")
            for e in errores:
                print(f"      • {e}")
        if advertencias:
            print(f"\n   ⚠️  ADVERTENCIAS ({len(advertencias)}):")
            for a in advertencias:
                print(f"      • {a}")
        if info and ConfiguracionSistema.MODO_DEBUG:
            print(f"\n   ℹ️  Columnas opcionales ausentes ({len(info)}):")
            for i in info:
                print(f"      • {i}")

        if errores:
            print(f"\n   ❌ Schema inválido — el sistema no puede continuar.")
            return False

        print(f"\n   ✅ Schema válido{' con advertencias' if advertencias else ''}.")
        return True

    def detectar_contexto_desde_datos(self, df):
        """
        Extrae dinámicamente desde la fuente todo el contexto necesario:
        - Ciudades únicas → para one-hot dinámico
        - Marcas únicas → referencia
        - Pesos reales por día de semana → desde histórico
        - Columnas festivo disponibles → para adaptar flujo
        """
        # Ciudades únicas normalizadas
        if 'Ciudad' in df.columns:
            self.ciudades_unicas = sorted([
                str(c).strip().lower()
                for c in df['Ciudad'].dropna().unique()
                if str(c).strip() != ''
            ])
        else:
            self.ciudades_unicas = []

        # Marcas únicas normalizadas
        if 'Marca' in df.columns:
            self.marcas_unicas = sorted([
                str(m).strip().lower()
                for m in df['Marca'].dropna().unique()
                if str(m).strip() != ''
            ])
        else:
            self.marcas_unicas = []

        # Pesos reales por día de semana desde histórico
        if 'dia_semana' in df.columns and 'orden' in df.columns:
            promedio_dia = df.groupby('dia_semana')['orden'].mean()
            total = promedio_dia.sum()
            if total > 0:
                self.pesos_dia_semana = (promedio_dia / total * 100).to_dict()
            else:
                self.pesos_dia_semana = {}
        else:
            self.pesos_dia_semana = {}

        # Columnas festivo detectadas dinámicamente
        self.columnas_festivo = [c for c in df.columns if c.startswith('festivo_')]
        self.columnas_distancia_festivo = [
            c for c in df.columns
            if c.startswith('dias_distancia_festivo') or
            c.startswith('dias_distancia_festivoaqp') or
            c.startswith('dias_distancia_festivocusco')
        ]

        # Columnas disponibles en la fuente
        self.columnas_disponibles = set(df.columns.tolist())

        print(f"   Contexto detectado desde fuente:")
        print(f"      Ciudades:          {self.ciudades_unicas}")
        print(f"      Marcas:            {self.marcas_unicas}")
        print(f"      Columnas festivo:  {self.columnas_festivo}")
        print(f"      Pesos días:        { {k: round(v,1) for k,v in self.pesos_dia_semana.items()} }")

    def cargar_datos(self, sheet_url, test_marca=None, test_tienda=None, test_poligono=None):
        """Carga datos desde Google Sheets con soporte para polígonos y manejo SSL"""
        
        print(f"\nCargando datos desde Google Sheets...")
        
        if '/edit' in sheet_url:
            import re
            match = re.search(r'/d/([a-zA-Z0-9-_]+)', sheet_url)
            sheet_id = match.group(1)
            gid_match = re.search(r'[#&]gid=([0-9]+)', sheet_url)
            gid = gid_match.group(1) if gid_match else '0'
            csv_url = f'https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=csv&gid={gid}'
        else:
            csv_url = sheet_url
        
        # Usar función wrapper con manejo SSL
        df = leer_csv_con_ssl_fallback(csv_url)
        print(f"   Datos cargados: {len(df):,} registros")
        
        
        
        df['fecha_promesa'] = pd.to_datetime(df['fecha_promesa'], dayfirst=True, errors='coerce')
        
        # ============================================================
        # CONVERTIR dias_distancia_pago (TEXTO CATEGÓRICO → NÚMERO)
        # ============================================================
        def convertir_distancia_pago_historico(valor):
            """Convierte '0 a 6', '-1 a -7', '7 o +' a valor numérico"""
            if pd.isna(valor):
                return 15
            
            valor_str = str(valor).strip().lower()
            
            # Si ya es número
            try:
                return int(float(valor))
            except:
                pass
            
            # Si es texto categórico
            if '0 a 6' in valor_str or '0a6' in valor_str:
                return 3
            elif '-1 a -7' in valor_str or '-1a-7' in valor_str:
                return -4
            elif '7 o +' in valor_str or '7o+' in valor_str or '7 o más' in valor_str:
                return 10
            else:
                return 15
        
        if 'dias_distancia_pago' in df.columns:
            df['dias_distancia_pago'] = df['dias_distancia_pago'].apply(convertir_distancia_pago_historico)
        
        # Otras columnas numéricas (estas sí son números)
        cols_num = ['hora_dia', 'orden', 'mes', 
                    'dias_distancia_festivo_nacional', 'dias_distancia_festivoaqp', 
                    'dias_distancia_festivocusco']
        
        for col in cols_num:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors='coerce').fillna(0)
        
        # ============================================================
        # LIMPIAR COLUMNAS DE FESTIVOS
        # ============================================================
        def limpiar_valor(valor):
            """
            Limpia valores de columnas, preservando festivos
            """
            if pd.isna(valor):
                return 'ninguno'
            
            valor_str = str(valor).strip().lower()
            
            # Valores que significan "no hay festivo/pago"
            if valor_str in ['0', 'ninguno', '', 'nan', 'none']:
                return 'ninguno'
            
            # ✅ PRESERVAR valores de festivos
            if valor_str == 'general':
                return 'general'
            if valor_str == 'regional':
                return 'regional'
            
            # Para otras columnas (días de pago, etc)
            if valor_str in ['quincena', 'fin de mes', 'gratificacion']:
                return valor_str.replace(' ', '_')
            
            # Por defecto, preservar el valor original si no es 0
            return valor_str if valor_str not in ['0', ''] else 'ninguno'
        
        for col in ['dia_pago', 'festivo_nacional', 'festivo_aqp', 'festivo_cusco']:
            if col in df.columns:
                df[col] = df[col].apply(limpiar_valor_festivo)
        
        if 'dia_semana' in df.columns:
            df['dia_semana'] = _normalizar_dia_semana_serie(df['dia_semana'])
        
        for col in ['Marca', 'Tienda', 'Ciudad', 'producto_marca']:
            if col in df.columns:
                df[col] = df[col].fillna('').astype(str).str.strip()

        # Variable Cyber (si la hoja la trae)
        df = _normalizar_cyber(df)

        # Procesar columna POLIGONO
        col_poligono = ConfiguracionSistema.COLUMNA_POLIGONO
        if col_poligono in df.columns:
            df[col_poligono] = df[col_poligono].fillna('Tienda').astype(str).str.strip()
            print(f"   Columna POLIGONO encontrada")
        else:
            df[col_poligono] = 'Tienda'
            print(f"   ⚠️ Columna POLIGONO no encontrada")
        
        print(f"\nAplicando filtros...")
        print(f"   Antes: {len(df):,} registros")
        
        if test_poligono is not None:
            df = df[df[col_poligono].astype(str) == str(test_poligono)].copy()
            print(f"   Post-Polígono ({test_poligono}): {len(df):,}")
            self.poligono_actual = test_poligono
        
        if test_marca and 'Marca' in df.columns:
            df = df[df['Marca'].str.upper() == test_marca.upper()].copy()
            print(f"   Post-Marca: {len(df):,}")
            self.marca_actual = test_marca
        
        if test_tienda and 'Tienda' in df.columns:
            df = df[df['Tienda'].str.upper().str.contains(test_tienda.upper(), na=False)].copy()
            print(f"   Post-Tienda: {len(df):,}")
            self.tienda_actual = test_tienda
        
        if len(df) > 0:
            if 'Ciudad' in df.columns:
                self.ciudad_actual = df['Ciudad'].iloc[0]
            if 'producto_marca' in df.columns:
                self.producto_marca_actual = df['producto_marca'].iloc[0]
            if col_poligono in df.columns and self.poligono_actual is None:
                self.poligono_actual = df[col_poligono].iloc[0]
        
        df = df.dropna(subset=['fecha_promesa', 'orden'])
        df['ventana_id'] = df['hora_dia'].map(self.hora_a_ventana)
        
        self.df_completo = df.copy()
        
        print(f"\nDatos finales: {len(df):,} registros")
        print(f"Periodo: {df['fecha_promesa'].min()} a {df['fecha_promesa'].max()}")
        
        return df
    
    def detectar_tipo_dia(self, row):
        festivo_nacional = str(row.get('festivo_nacional', 'ninguno')).lower()
        festivo_aqp = str(row.get('festivo_aqp', 'ninguno')).lower()
        festivo_cusco = str(row.get('festivo_cusco', 'ninguno')).lower()
        
        if ('festivo variable' in festivo_nacional or 
            'festivo variable' in festivo_aqp or 
            'festivo variable' in festivo_cusco):
            return 'festivo_variable'
        
        if (festivo_nacional not in ['ninguno', ''] or
            festivo_aqp not in ['ninguno', ''] or
            festivo_cusco not in ['ninguno', '']):
            return 'festivo_fijo'
        
        return 'normal'
    
    def buscar_dias_similares_con_fallback(self, dia_objetivo, df_hora_historico, variables_clave):
        """Busca días similares con fallback jerárquico CORREGIDO:
        Nivel 1: Tienda → Nivel 2: Marca+Ciudad → Nivel 3: Producto+Ciudad → Nivel 4: Polígono
        """
        
        tipo_dia = self.detectar_tipo_dia(dia_objetivo)
        criterios = self.preparar_criterios_busqueda(dia_objetivo, tipo_dia, variables_clave)
        
        # Fuente global para niveles 2, 3 y 4 (todas las tiendas, no solo la actual)
        df_fuente = self.df_completo_global if self.df_completo_global is not None else self.df_completo
        
        # NIVEL 1: Tienda específica
        df_nivel1 = df_hora_historico.copy()
        dias_nivel1 = self.filtrar_dias_similares(df_nivel1, criterios, tipo_dia)
        
        if len(dias_nivel1) >= 1:
            return dias_nivel1, 'Nivel 1: Tienda específica', len(dias_nivel1)
        
        # NIVEL 2: Marca + Ciudad
        if df_fuente is not None and self.marca_actual and self.ciudad_actual:
            df_nivel2 = df_fuente[
                (df_fuente['Marca'].str.upper() == self.marca_actual.upper()) &
                (df_fuente['Ciudad'].str.upper() == self.ciudad_actual.upper())
            ].copy()
            
            df_nivel2['fecha_promesa'] = pd.to_datetime(df_nivel2['fecha_promesa'], dayfirst=True, errors='coerce')
            dias_nivel2 = self.filtrar_dias_similares(df_nivel2, criterios, tipo_dia)
            
            if len(dias_nivel2) >= 1:
                return dias_nivel2, 'Nivel 2: Marca + Ciudad', len(dias_nivel2)
        
        # NIVEL 3: Producto + Ciudad
        if df_fuente is not None and self.producto_marca_actual and self.ciudad_actual:
            df_nivel3 = df_fuente[
                (df_fuente['producto_marca'].str.upper() == self.producto_marca_actual.upper()) &
                (df_fuente['Ciudad'].str.upper() == self.ciudad_actual.upper())
            ].copy()
            
            df_nivel3['fecha_promesa'] = pd.to_datetime(df_nivel3['fecha_promesa'], dayfirst=True, errors='coerce')
            dias_nivel3 = self.filtrar_dias_similares(df_nivel3, criterios, tipo_dia)
            
            if len(dias_nivel3) >= 1:
                return dias_nivel3, 'Nivel 3: Producto + Ciudad', len(dias_nivel3)
        
        # NIVEL 4: Polígono
        col_poligono = ConfiguracionSistema.COLUMNA_POLIGONO
        if (df_fuente is not None and 
            self.poligono_actual is not None and 
            str(self.poligono_actual).upper() != 'TIENDA' and
            col_poligono in df_fuente.columns):
            
            df_nivel4 = df_fuente[
                df_fuente[col_poligono].astype(str) == str(self.poligono_actual)
            ].copy()
            
            df_nivel4['fecha_promesa'] = pd.to_datetime(df_nivel4['fecha_promesa'], dayfirst=True, errors='coerce')
            dias_nivel4 = self.filtrar_dias_similares(df_nivel4, criterios, tipo_dia)
            
            if len(dias_nivel4) >= 1:
                return dias_nivel4, 'Nivel 4: Polígono', len(dias_nivel4)
        
        # NIVEL 5: Sin datos suficientes
        return None, 'Nivel 5: Sin datos suficientes', 0
    
    def preparar_criterios_busqueda(self, dia_objetivo, tipo_dia, variables_clave):
        criterios = {}
        
        if tipo_dia == 'festivo_fijo':
            criterios['dia'] = dia_objetivo.get('dia_del_mes', dia_objetivo.get('fecha_promesa').day if 'fecha_promesa' in dia_objetivo else 1)
            criterios['mes'] = dia_objetivo.get('mes', 1)
            criterios['ignorar_dia_semana'] = True
        elif tipo_dia == 'festivo_variable':
            criterios['mes'] = dia_objetivo.get('mes', 1)
            if 'dia_semana' in dia_objetivo:
                criterios['dia_semana'] = dia_objetivo['dia_semana']
            criterios['ignorar_dia'] = True
        else:
            criterios['mes'] = dia_objetivo.get('mes', 1)
            if 'dia_semana' in dia_objetivo:
                criterios['dia_semana'] = dia_objetivo['dia_semana']
            criterios['ignorar_dia'] = True
        # ============================================================
        # 🆕 AGREGAR: Incluir festivo_nacional en criterios
        # ============================================================
        if 'festivo_nacional' in dia_objetivo and dia_objetivo['festivo_nacional'] != 'ninguno':
            criterios['festivo_nacional'] = dia_objetivo['festivo_nacional']

        for var in variables_clave:
            if var in dia_objetivo:
                criterios[var] = dia_objetivo[var]
        
        return criterios
    
    def filtrar_dias_similares(self, df, criterios, tipo_dia):
        if df is None or len(df) == 0:
            return pd.DataFrame()
        
        mask = pd.Series([True] * len(df), index=df.index)
        
        if 'mes' in criterios and 'mes' in df.columns:
            mask &= (df['mes'] == criterios['mes'])
        
        if 'dia' in criterios and not criterios.get('ignorar_dia', False):
            if 'dia_del_mes' in df.columns:
                mask &= (df['dia_del_mes'] == criterios['dia'])
        
        if 'dia_semana' in criterios and not criterios.get('ignorar_dia_semana', False):
            if 'dia_semana' in df.columns:
                df_temp = df.copy()
                df_temp['dia_semana_clean'] = _normalizar_dia_semana_serie(df_temp['dia_semana'])
                mask &= (df_temp['dia_semana_clean'] == _normalizar_dia_semana(criterios['dia_semana']))
        
        for var in ['festivo_nacional', 'festivo_aqp', 'festivo_cusco', 'dia_pago']:
            if var in criterios and var in df.columns:
                df_temp = df.copy()
                df_temp[f'{var}_clean'] = df_temp[var].fillna('ninguno').astype(str).str.lower().str.strip()
                mask &= (df_temp[f'{var}_clean'] == str(criterios[var]).lower().strip())
        
        if 'post_pago_inmediato' in criterios and 'dias_distancia_pago' in df.columns:
            # ============================================================
            # 🆕 CONVERTIR A NUMÉRICO SI ES STRING
            # ============================================================
            df_temp = df.copy()
            if df_temp['dias_distancia_pago'].dtype == 'object':
                df_temp['dias_distancia_pago'] = pd.to_numeric(
                    df_temp['dias_distancia_pago'], 
                    errors='coerce'
                ).fillna(15)

            if criterios['post_pago_inmediato'] == 1:
                mask &= ((df_temp['dias_distancia_pago'] >= 0) & (df_temp['dias_distancia_pago'] <= 6))
            else:
                mask &= ((df_temp['dias_distancia_pago'] < 0) | (df_temp['dias_distancia_pago'] > 6))
        
        df_filtrado = df.loc[mask].copy()
        
        if len(df_filtrado) > 0 and 'fecha_promesa' in df_filtrado.columns:
            fechas_unicas = df_filtrado['fecha_promesa'].unique()
            return df_filtrado[df_filtrado['fecha_promesa'].isin(fechas_unicas)]
    
        return df_filtrado
    
    def calcular_ratios_ventanas_similares(self, dias_similares):
        if dias_similares is None or len(dias_similares) == 0:
            return None
        
        fechas_unicas = dias_similares['fecha_promesa'].unique()
        ratios_por_dia = []
        
        for fecha in fechas_unicas:
            df_dia = dias_similares[dias_similares['fecha_promesa'] == fecha]
            ventanas_dia = df_dia.groupby('ventana_id')['orden'].sum()
            total_dia = ventanas_dia.sum()
            
            if total_dia > 0:
                ratios_dia = (ventanas_dia / total_dia).to_dict()
                ratios_por_dia.append(ratios_dia)
        
        if len(ratios_por_dia) == 0:
            return None
        
        ratios_promedio = {}
        for vent_id in self.ventanas.keys():
            ratios_vent = [r.get(vent_id, 0) for r in ratios_por_dia]
            ratios_promedio[vent_id] = np.mean(ratios_vent) if ratios_vent else 0
        
        total_ratio = sum(ratios_promedio.values())
        if total_ratio > 0:
            ratios_promedio = {k: v/total_ratio for k, v in ratios_promedio.items()}
        else:
            n_ventanas = len(self.ventanas)
            ratios_promedio = {k: 1.0/n_ventanas for k in self.ventanas.keys()}
        
        return ratios_promedio
    
    def calcular_ratios_horas_similares(self, dias_similares, ventana_id):
        if dias_similares is None or len(dias_similares) == 0:
            return None
        
        df_ventana = dias_similares[dias_similares['ventana_id'] == ventana_id].copy()
        
        if len(df_ventana) == 0:
            return None
        
        horas_por_dia = df_ventana.groupby(['fecha_promesa', 'hora_dia'])['orden'].sum().reset_index()
        totales_ventana = df_ventana.groupby('fecha_promesa')['orden'].sum().reset_index()
        totales_ventana.columns = ['fecha_promesa', 'total_ventana']
        
        horas_por_dia = horas_por_dia.merge(totales_ventana, on='fecha_promesa')
        horas_por_dia['ratio'] = horas_por_dia['orden'] / (horas_por_dia['total_ventana'] + 0.1)
        
        ratios_promedio = horas_por_dia.groupby('hora_dia')['ratio'].mean().to_dict()
        
        total_ratio = sum(ratios_promedio.values())
        if total_ratio > 0:
            ratios_promedio = {k: v/total_ratio for k, v in ratios_promedio.items()}
        
        return ratios_promedio
    
    def detectar_horas_operativas(self, ventana_id=None):
        """
        Detecta horas operativas a nivel marca+ciudad (últimos 30 días).
        Una hora es operativa si tuvo al menos 1 pedido en cualquier tienda
        de la misma marca y ciudad en los últimos 30 días.

        Fallback sin data:
          - producto_marca == 'cafeteria' → horas 8–21
          - resto                         → horas 11–22
        """
        # Determinar horario de fallback según tipo de tienda
        es_cafeteria = (
            str(getattr(self, 'producto_marca_actual', '')).strip().lower() == 'cafeteria'
        )
        horas_fallback = list(range(8, 22)) if es_cafeteria else list(range(11, 23))

        if ventana_id is not None:
            horas_ventana = self.ventanas.get(ventana_id, [])
            fallback_ventana = [h for h in horas_ventana if h in horas_fallback] or horas_ventana
        else:
            fallback_ventana = horas_fallback

        # Fuente: datos globales filtrados por marca+ciudad
        _g = getattr(self, 'df_completo_global', None)
        _c = getattr(self, 'df_completo', None)
        df_global = _g if (_g is not None and not _g.empty) else _c
        if df_global is None or len(df_global) == 0:
            return fallback_ventana

        marca  = str(getattr(self, 'marca_actual', '')).strip().upper()
        ciudad = str(getattr(self, 'ciudad_actual', '')).strip().lower()

        df_pool = df_global.copy()
        if marca and 'Marca' in df_pool.columns:
            df_pool = df_pool[df_pool['Marca'].str.strip().str.upper() == marca]
        if ciudad and 'Ciudad' in df_pool.columns:
            df_pool = df_pool[df_pool['Ciudad'].str.strip().str.lower() == ciudad]

        if len(df_pool) == 0:
            return fallback_ventana

        # Últimos 30 días
        fecha_max   = df_pool['fecha_promesa'].max()
        fecha_corte = fecha_max - pd.Timedelta(days=30)
        df_pool = df_pool[df_pool['fecha_promesa'] >= fecha_corte]

        df_con_pedidos = df_pool[df_pool['orden'] > 0]
        if len(df_con_pedidos) == 0:
            return fallback_ventana

        horas_operativas = sorted(
            [int(h) for h in df_con_pedidos['hora_dia'].dropna().unique()]
        )

        if len(horas_operativas) == 0:
            return fallback_ventana

        # Si se pide filtrar por ventana, devolver solo las horas de esa ventana que son operativas
        if ventana_id is not None:
            horas_en_ventana = [h for h in horas_ventana if h in horas_operativas]
            return horas_en_ventana if horas_en_ventana else fallback_ventana

        return horas_operativas

    def detectar_ventanas_operativas(self):
        """
        Detecta ventanas operativas a nivel marca+ciudad.
        Una ventana es operativa si al menos 1 de sus horas es operativa
        según detectar_horas_operativas (sin filtro de ventana).
        Fallback: ventanas 4 y 6 (almuerzo y cena).
        """
        horas_operativas = self.detectar_horas_operativas()  # todas las horas, sin filtro ventana

        if not horas_operativas:
            return [4, 6]

        ventanas_operativas = [
            vent_id for vent_id, horas_ventana in self.ventanas.items()
            if any(h in horas_operativas for h in horas_ventana)
        ]

        if not ventanas_operativas:
            return [4, 6]

        print(f"   📍 Ventanas operativas: {sorted(ventanas_operativas)}")
        return sorted(ventanas_operativas)

    def clasificar_tipo_pago(self, s):
        """Clasifica el tipo de pago desde la columna Dia_pago"""
        s_lower = str(s).lower().strip()
        
        if 'grati' in s_lower:
            return 'gratificacion'
        elif 'cts' in s_lower:
            return 'cts'
        elif 'fin' in s_lower and 'mes' in s_lower:
            return 'fin_mes'
        elif 'quincena' in s_lower:
            return 'quincena'
        else:
            return 'ninguno'
    
    def crear_features_distancia_pago(self, df):
        df = df.copy()
        
        if 'dias_distancia_pago' not in df.columns:
            return df
        
        df['distancia_pago_abs'] = df['dias_distancia_pago'].abs()
        df['pre_pago_inmediato'] = ((df['dias_distancia_pago'] >= -3) & (df['dias_distancia_pago'] <= -1)).astype(int)
        df['pre_pago_semana'] = ((df['dias_distancia_pago'] >= -7) & (df['dias_distancia_pago'] <= -4)).astype(int)
        df['post_pago_inmediato'] = ((df['dias_distancia_pago'] >= 0) & (df['dias_distancia_pago'] <= 6)).astype(int)
        df['post_pago_cercano'] = ((df['dias_distancia_pago'] >= 7) & (df['dias_distancia_pago'] <= 14)).astype(int)
        df['post_pago_lejano'] = (df['dias_distancia_pago'] >= 15).astype(int)
        
        if 'dia_semana' in df.columns:
            df['finde_post_pago'] = ((df['dia_semana'].isin(['viernes', 'sabado', 'domingo'])) & 
                                      (df['post_pago_inmediato'] == 1)).astype(int)
        
        return df
      
    def crear_features_dias_especiales(self, df):
        df = df.copy()
        
        if 'dias_distancia_festivo_nacional' in df.columns:
            df['es_festivo'] = (df['dias_distancia_festivo_nacional'] == 0).astype(int)
            df['pre_festivo'] = (df['dias_distancia_festivo_nacional'] == -1).astype(int)
            df['post_festivo'] = ((df['dias_distancia_festivo_nacional'] >= 1) & 
                                   (df['dias_distancia_festivo_nacional'] <= 2)).astype(int)
        
        if 'fecha_promesa' in df.columns:
            df['es_inicio_mes'] = (df['fecha_promesa'].dt.day <= 5).astype(int)
            df['es_fin_mes'] = (df['fecha_promesa'].dt.day >= 25).astype(int)
            if 'dia_del_mes' not in df.columns:
                df['dia_del_mes'] = df['fecha_promesa'].dt.day
        
        return df
    
    def crear_features_interaccion(self, df):
        df = df.copy()
        
        if 'dia_semana' in df.columns and 'post_pago_inmediato' in df.columns:
            df['finde_x_post_pago'] = (df['dia_semana'].isin(['viernes', 'sabado', 'domingo']) & 
                                        (df['post_pago_inmediato'] == 1)).astype(int)
            df['lunes_x_post_pago'] = ((df['dia_semana'] == 'lunes') & 
                                        (df['post_pago_inmediato'] == 1)).astype(int)
        
        if 'mes' in df.columns and 'es_festivo' in df.columns:
            df['diciembre_x_festivo'] = ((df['mes'] == 12) & (df['es_festivo'] == 1)).astype(int)
        
        return df
    
    def _agregar_features_ciudad_marca(self, df):
        """
        Helper compartido: genera features de ciudad y marca dinámicamente.
        Llamado desde crear_features_temporales_avanzadas y _procesar_parametros_futuros
        para garantizar consistencia entre entrenamiento y predicción.
        """
        ciudad_actual_clean = str(getattr(self, 'ciudad_actual', '') or '').strip().lower()
        ciudades_unicas = getattr(self, 'ciudades_unicas', [])
        marca_actual = str(getattr(self, 'marca_actual', '') or '').strip().lower()

        # Si no se detectaron ciudades aún, derivar desde el df
        if not ciudades_unicas and 'Ciudad' in df.columns:
            ciudades_unicas = sorted([
                str(c).strip().lower()
                for c in df['Ciudad'].dropna().unique()
                if str(c).strip() != ''
            ])

        columnas_festivo = getattr(self, 'columnas_festivo',
                                    [c for c in df.columns if c.startswith('festivo_')])

        # ---- FEATURES DE CIUDAD ----
        for ciudad in ciudades_unicas:
            col_name = f"ciudad_{ciudad.replace(' ', '_').replace('/', '_')}"
            df[col_name] = 1 if ciudad == ciudad_actual_clean else 0

        # Interacciones ciudad × festivo
        for col_fest in columnas_festivo:
            if col_fest in df.columns:
                col_nombre = f"ciudad_{ciudad_actual_clean.replace(' ', '_')}_{col_fest}"
                df[col_nombre] = (df[col_fest] != 'ninguno').astype(int)

        # Interacción ciudad × pago
        if 'dias_distancia_pago' in df.columns:
            col_ciudad_pago = f"ciudad_{ciudad_actual_clean.replace(' ', '_')}_pago"
            df[col_ciudad_pago] = (df['dias_distancia_pago'] == 0).astype(int)

        # ---- FEATURES DE MARCA ----
        if marca_actual:
            if 'festivo_nacional' in df.columns:
                df['marca_festivo'] = (df['festivo_nacional'] != 'ninguno').astype(int)
            else:
                df['marca_festivo'] = 0

            if 'dias_distancia_pago' in df.columns:
                df['marca_pago'] = (df['dias_distancia_pago'] == 0).astype(int)
            else:
                df['marca_pago'] = 0

            df['marca_festivo_regional'] = 0
            for col_fest in columnas_festivo:
                if col_fest in df.columns:
                    df['marca_festivo_regional'] = (
                        df['marca_festivo_regional'] |
                        (df[col_fest] != 'ninguno').astype(int)
                    ).astype(int)
        else:
            df['marca_festivo'] = 0
            df['marca_pago'] = 0
            df['marca_festivo_regional'] = 0

        if ConfiguracionSistema.MODO_DEBUG:
            print(f"      Ciudad actual:  {ciudad_actual_clean or 'no detectada'}")
            print(f"      Marca actual:   {marca_actual or 'no detectada'}")
            print(f"      Ciudades único: {ciudades_unicas}")
            print(f"      Cols festivo:   {columnas_festivo}")

        return df

    def crear_features_temporales_avanzadas(self, df_dia):

        print(f"\n{'='*60}")
        print("CREANDO FEATURES TEMPORALES AVANZADAS")
        print(f"{'='*60}")

        df = df_dia.sort_values('fecha_promesa').copy()

        print("   Lags corto plazo (días)...")
        df['lag_1'] = df['orden'].shift(1)
        df['lag_2'] = df['orden'].shift(2)
        df['lag_3'] = df['orden'].shift(3)
        df['lag_7'] = df['orden'].shift(7)
        df['lag_14'] = df['orden'].shift(14)
        df['lag_21'] = df['orden'].shift(21)
        df['lag_28'] = df['orden'].shift(28)

        print("   Lags largo plazo (anuales)...")
        df['lag_365'] = df['orden'].shift(365)
        df['lag_730'] = df['orden'].shift(730)
        df['lag_90'] = df['orden'].shift(90)
        df['lag_180'] = df['orden'].shift(180)
        df['lag_270'] = df['orden'].shift(270)

        if 'dia_semana' in df.columns:
            print("   Lags por día de semana...")
            for dia in df['dia_semana'].unique():
                if isinstance(dia, str) and dia:
                    mask = df['dia_semana'] == dia
                    df.loc[mask, 'lag_mismo_dia_1sem'] = df.loc[mask, 'orden'].shift(1)
                    df.loc[mask, 'lag_mismo_dia_2sem'] = df.loc[mask, 'orden'].shift(2)
                    df.loc[mask, 'lag_mismo_dia_3sem'] = df.loc[mask, 'orden'].shift(3)
                    df.loc[mask, 'lag_mismo_dia_4sem'] = df.loc[mask, 'orden'].shift(4)
                    df.loc[mask, 'lag_mismo_dia_52sem'] = df.loc[mask, 'orden'].shift(52)
                    df.loc[mask, 'lag_mismo_dia_104sem'] = df.loc[mask, 'orden'].shift(104)

        print("   Rolling averages...")
        df['rolling_mean_3'] = df['orden'].rolling(3, min_periods=1).mean()
        df['rolling_mean_7'] = df['orden'].rolling(7, min_periods=1).mean()
        df['rolling_mean_14'] = df['orden'].rolling(14, min_periods=3).mean()
        df['rolling_mean_28'] = df['orden'].rolling(28, min_periods=7).mean()
        df['rolling_mean_90'] = df['orden'].rolling(90, min_periods=30).mean()
        df['rolling_mean_180'] = df['orden'].rolling(180, min_periods=60).mean()
        df['rolling_mean_365'] = df['orden'].rolling(365, min_periods=120).mean()

        df['rolling_std_7'] = df['orden'].rolling(7, min_periods=1).std().fillna(0)
        df['rolling_std_14'] = df['orden'].rolling(14, min_periods=3).std().fillna(0)
        df['rolling_std_28'] = df['orden'].rolling(28, min_periods=7).std().fillna(0)
        df['rolling_std_90'] = df['orden'].rolling(90, min_periods=30).std().fillna(0)
        df['rolling_std_365'] = df['orden'].rolling(365, min_periods=120).std().fillna(0)

        df['rolling_p10'] = df['orden'].rolling(14, min_periods=3).quantile(0.10)
        df['rolling_p25'] = df['orden'].rolling(14, min_periods=3).quantile(0.25)
        df['rolling_p50'] = df['orden'].rolling(14, min_periods=3).quantile(0.50)
        df['rolling_p75'] = df['orden'].rolling(14, min_periods=3).quantile(0.75)
        df['rolling_p90'] = df['orden'].rolling(14, min_periods=3).quantile(0.90)

        print("   Diferencias y cambios...")
        df['diff_1'] = df['orden'] - df['lag_1']
        df['diff_2'] = df['orden'] - df['lag_2']
        df['diff_7'] = df['orden'] - df['lag_7']
        df['diff_14'] = df['orden'] - df['lag_14']
        df['diff_365'] = df['orden'] - df['lag_365']
        df['diff_pct_365'] = ((df['orden'] - df['lag_365']) / (df['lag_365'] + 1)) * 100
        df['diff_pct_1'] = ((df['orden'] - df['lag_1']) / (df['lag_1'] + 1)) * 100
        df['diff_pct_7'] = ((df['orden'] - df['lag_7']) / (df['lag_7'] + 1)) * 100
        df['diff_pct_14'] = ((df['orden'] - df['lag_14']) / (df['lag_14'] + 1)) * 100
        df['aceleracion'] = df['diff_1'] - df['diff_1'].shift(1)

        print("   Tendencias...")
        def calcular_tendencia(serie):
            if len(serie) < 3:
                return 0
            # Evitar polyfit en series degeneradas (todos iguales)
            if len(np.unique(serie)) == 1:
                return 0
            x = np.arange(len(serie))
            try:
                slope = np.polyfit(x, serie, 1)[0]
                return slope
            except Exception as e:
                if ConfiguracionSistema.MODO_DEBUG:
                    print(f"         ⚠️ polyfit falló: {e}")
                return 0

        df['tendencia_3d'] = df['orden'].rolling(3, min_periods=2).apply(calcular_tendencia, raw=False).fillna(0)
        df['tendencia_7d'] = df['orden'].rolling(7, min_periods=3).apply(calcular_tendencia, raw=False).fillna(0)
        df['tendencia_14d'] = df['orden'].rolling(14, min_periods=5).apply(calcular_tendencia, raw=False).fillna(0)
        df['tendencia_28d'] = df['orden'].rolling(28, min_periods=10).apply(calcular_tendencia, raw=False).fillna(0)
        df['tendencia_90d'] = df['orden'].rolling(90, min_periods=30).apply(calcular_tendencia, raw=False).fillna(0)
        df['tendencia_180d'] = df['orden'].rolling(180, min_periods=60).apply(calcular_tendencia, raw=False).fillna(0)

        df['cv_7d'] = df['rolling_std_7'] / (df['rolling_mean_7'] + 1)
        df['cv_14d'] = df['rolling_std_14'] / (df['rolling_mean_14'] + 1)
        df['cv_28d'] = df['rolling_std_28'] / (df['rolling_mean_28'] + 1)
        df['cv_90d'] = df['rolling_std_90'] / (df['rolling_mean_90'] + 1)
        df['cv_365d'] = df['rolling_std_365'] / (df['rolling_mean_365'] + 1)

        df['momentum_3d'] = df['rolling_mean_3'] - df['rolling_mean_7']
        df['momentum_7d'] = df['rolling_mean_7'] - df['rolling_mean_14']
        df['momentum_14d'] = df['rolling_mean_14'] - df['rolling_mean_28']
        df['momentum_90d'] = df['rolling_mean_90'] - df['rolling_mean_180']
        df['momentum_180d'] = df['rolling_mean_180'] - df['rolling_mean_365']

        df['posicion_en_rango'] = ((df['orden'] - df['rolling_p25']) /
                                    (df['rolling_p75'] - df['rolling_p25'] + 1)).fillna(0.5)
        df['posicion_en_rango_completo'] = ((df['orden'] - df['rolling_p10']) /
                                            (df['rolling_p90'] - df['rolling_p10'] + 1)).fillna(0.5)

        df['distancia_a_media_7d'] = df['orden'] - df['rolling_mean_7']
        df['distancia_a_media_14d'] = df['orden'] - df['rolling_mean_14']
        df['distancia_a_media_365d'] = df['orden'] - df['rolling_mean_365']

        df['ratio_vs_media_7d'] = df['orden'] / (df['rolling_mean_7'] + 1)
        df['ratio_vs_media_14d'] = df['orden'] / (df['rolling_mean_14'] + 1)
        df['ratio_vs_media_365d'] = df['orden'] / (df['rolling_mean_365'] + 1)
        df['ratio_vs_anio_pasado'] = df['orden'] / (df['lag_365'] + 1)

        # ---- FEATURES CIUDAD Y MARCA (helper compartido) ----
        print("   Agregando features regionales y de marca...")
        df = self._agregar_features_ciudad_marca(df)

        print("   Limpiando NaNs...")
        try:
            df = df.bfill()
        except TypeError:
            df = df.fillna(method='bfill')

        for col in df.columns:
            if col.startswith(('lag_', 'rolling_', 'diff_', 'tendencia_', 'cv_', 'momentum_',
                            'posicion_', 'distancia_', 'ratio_', 'aceleracion')):
                if df[col].isna().any():
                    if col.startswith('lag_'):
                        df[col] = df[col].fillna(df['orden'].mean())
                    elif col.startswith('ratio_'):
                        df[col] = df[col].fillna(1.0)
                    else:
                        df[col] = df[col].fillna(0)

        n_temporales = len([c for c in df.columns if c.startswith(('lag_', 'rolling_', 'diff_',
                                                                    'tendencia_', 'cv_', 'momentum_',
                                                                    'posicion_', 'distancia_',
                                                                    'ratio_', 'aceleracion'))])
        n_ciudad = len([c for c in df.columns if c.startswith('ciudad_')])
        n_marca = len([c for c in df.columns if c.startswith('marca_')])

        print(f"✅ Features creadas:")
        print(f"   Temporales: {n_temporales}")
        print(f"   Ciudad:     {n_ciudad}")
        print(f"   Marca:      {n_marca}")
        print(f"   TOTAL:      {n_temporales + n_ciudad + n_marca}")

        return df


    def crear_features_ventanas(self, df):
        
        print(f"\n{'='*60}")
        print("CREANDO FEATURES BASE")
        print(f"{'='*60}")
        
        df = df.copy()
        
        for fest in ['festivo_nacional', 'festivoaqp', 'festivocusco']:
            col = f'dias_distancia_{fest}'
            if col in df.columns:
                df[f'ventana_pre_{fest}'] = ((df[col] >= -7) & (df[col] <= -1)).astype(int)
                df[f'ventana_post_{fest}'] = ((df[col] >= 0) & (df[col] <= 6)).astype(int)
        
        if 'dia_pago' in df.columns:
            df['tipo_pago_cat'] = df['dia_pago'].apply(self.clasificar_tipo_pago)
        else:
            df['tipo_pago_cat'] = 'ninguno'
        
        df = self.crear_features_distancia_pago(df)
        df = self.crear_features_dias_especiales(df)
        df = self.crear_features_interaccion(df)
        
        print(f"Features base creadas")
        return df
    
    def agregar_a_nivel_dia(self, df):
    
        print(f"\n{'='*60}")
        print("AGREGANDO A NIVEL DIA")
        print(f"{'='*60}")
        
        cols_agg = {'orden': 'sum', 'dia_semana': 'first', 'mes': 'first', 'fecha_promesa': 'first'}
        
        for col in ['Marca', 'Tienda', 'Ciudad', 'producto_marca', 'dia_del_mes',
                    'festivo_nacional', 'festivo_aqp', 'festivo_cusco', ConfiguracionSistema.COLUMNA_POLIGONO]:
            if col in df.columns:
                cols_agg[col] = 'first'

        # Cyber: el día es Cyber si cualquier registro del día lo marca
        if COLUMNA_ES_CYBER in df.columns:
            cols_agg[COLUMNA_ES_CYBER] = 'max'
        if COLUMNA_CYBER in df.columns:
            cols_agg[COLUMNA_CYBER] = 'first'

        for col in df.columns:
            if col not in cols_agg and col not in ['fecha_promesa', 'hora_dia', 'ventana_id']:
                if col.startswith(('ventana_', 'pre_', 'post_', 'es_', 'finde_', 'semana_',
                                'distancia_pago_abs', 'cerca_', 'quincena_', 'dia_del_mes',
                                'dias_a_', 'lunes_x_', 'diciembre_x_',
                                'ciudad_',   # ✅ features regionales dinámicas
                                'marca_')):  # ✅ features de marca genéricas
                    cols_agg[col] = 'first'
                elif col in ['tipo_pago_cat']:
                    cols_agg[col] = 'first'
                elif col in ['dias_distancia_pago', 'dias_distancia_festivo_nacional']:
                    cols_agg[col] = 'mean'
        
        df_dia = df.groupby('fecha_promesa').agg(cols_agg).reset_index(drop=True)

        if 'fecha_promesa' not in df_dia.columns:
            df_dia['fecha_promesa'] = df.groupby('fecha_promesa')['fecha_promesa'].first().values

        if COLUMNA_ES_CYBER in df_dia.columns:
            df_dia[COLUMNA_ES_CYBER] = pd.to_numeric(df_dia[COLUMNA_ES_CYBER], errors='coerce').fillna(0).astype(int)
            df_dia[COLUMNA_CYBER] = np.where(df_dia[COLUMNA_ES_CYBER] == 1, 'si', 'no')
            n_cyber_dias = int(df_dia[COLUMNA_ES_CYBER].sum())
            if n_cyber_dias > 0:
                print(f"   🛒 Días Cyber a nivel día: {n_cyber_dias}")

        print(f"{len(df_dia)} dias agregados")
        
        return df_dia

    def preparar_features(self, df, cols_cat=None):
        
        if cols_cat is None:
            cols_cat = ['dia_semana']
        
        cols_cat = [c for c in cols_cat if c in df.columns]
        
        df_work = df.copy()
        
        if cols_cat:
            df_work = pd.get_dummies(df_work, columns=cols_cat, drop_first=False)
        
        features = []
        
        if cols_cat:
            for cc in cols_cat:
                features.extend([c for c in df_work.columns if c.startswith(f'{cc}_')])
        
        for c in df_work.columns:
            if c.startswith(('ventana_', 'pre_', 'post_', 'lag_', 'rolling_', 'diff_', 
                            'tendencia_', 'cv_', 'momentum_', 'posicion_', 'distancia_', 
                            'es_', 'finde_', 'semana_', 'ratio_', 'aceleracion', 'cerca_',
                            'quincena_', 'lunes_x_', 'diciembre_x_')):
                if c not in features:
                    features.append(c)
        
        for c in ['mes', 'capacidad_mes', 'dia_del_mes', 'dias_a_navidad']:
            if c in df_work.columns and c not in features:
                features.append(c)
        
        for feat in features:
            if feat in df_work.columns:
                df_work[feat] = pd.to_numeric(df_work[feat], errors='coerce')
                df_work[feat] = df_work[feat].fillna(0)
                df_work[feat] = df_work[feat].astype('float64')
        
        features = [f for f in features if f in df_work.columns and df_work[f].dtype in ['float64', 'int64']]
        
        return df_work, features
    
    def calcular_capacidad_mes(self, df_dia):
        """
        Calcula capacidad mensual ponderada.
        Los pesos por día se calculan desde el histórico real (self.pesos_dia_semana).
        Si no están disponibles, usa peso neutro igual para todos.
        """
        caps = []

        pesos_historicos = getattr(self, 'pesos_dia_semana', {})

        mapeo_en = {
            'monday': 'lunes', 'tuesday': 'martes', 'wednesday': 'miercoles',
            'thursday': 'jueves', 'friday': 'viernes', 'saturday': 'sabado', 'sunday': 'domingo'
        }

        for _, row in df_dia.iterrows():
            fecha = row['fecha_promesa']
            mes = fecha.month
            anio = fecha.year

            dias_mes = pd.date_range(
                start=f'{anio}-{mes:02d}-01',
                end=f'{anio}-{mes:02d}-{pd.Period(fecha, freq="M").days_in_month}',
                freq='D'
            )

            conteo = {}
            for dia in dias_mes:
                d_nom = mapeo_en.get(dia.day_name().lower(), dia.day_name().lower())
                conteo[d_nom] = conteo.get(d_nom, 0) + 1

            # Usar pesos del histórico real; fallback = promedio de pesos disponibles o 1.0
            peso_fallback = np.mean(list(pesos_historicos.values())) if pesos_historicos else 1.0
            cap = sum(
                conteo.get(d, 0) * pesos_historicos.get(d, peso_fallback)
                for d in conteo
            )
            caps.append(cap)

        return caps
    
    # ============================================================
    # MODELOS DE ML
    # ============================================================
    
    def modelo_lgbm_optimizado(self, df_train, df_test, nombre="LightGBM-Optimizado"):
    
        print(f"\n{'='*60}")
        print(f"[MODELO] {nombre}")
        print(f"{'='*60}")
        
        try:
            df_tr = df_train.copy()
            df_te = df_test.copy()
            
            df_tr['capacidad_mes'] = self.calcular_capacidad_mes(df_tr)
            df_te['capacidad_mes'] = self.calcular_capacidad_mes(df_te)
            
            # ============================================================
            # PREPARAR FEATURES COMPLETOS (ANTES de filtrar)
            # ============================================================
            X_train_full, feats_full = self.preparar_features(
                df_tr, 
                ['dia_semana', 'mes', 'tipo_pago_cat', 'festivo_nacional']
            )
            X_test_full, _ = self.preparar_features(
                df_te, 
                ['dia_semana', 'mes', 'tipo_pago_cat', 'festivo_nacional']
            )
            
            # ============================================================
            # 🆕 FILTRAR SOLO FEATURES DISPONIBLES EN FUTURO
            # ============================================================
            features_disponibles = self.identificar_features_disponibles_futuro()

            # Agregar ventana_id dinámicamente si existen
            ventana_features = [f for f in feats_full if f.startswith('ventana_id_')]
            features_disponibles.extend(ventana_features)

            # Filtrar por disponibilidad
            feats_candidatos = [f for f in feats_full if f in features_disponibles]

            # Filtrar por existencia en AMBOS train y test
            feats = [f for f in feats_candidatos 
                    if f in X_train_full.columns and f in X_test_full.columns]

            # Seleccionar solo columnas filtradas
            X_train = X_train_full[feats].copy()
            X_test = X_test_full[feats].copy()

            # Ya no necesitas estos bloques (bórralos):
            # for col in X_train.columns:
            #     if col not in X_test.columns:
            #         X_test[col] = 0
            # 
            # for col in X_test.columns:
            #     if col not in X_train.columns:
            #         X_train[col] = 0
            # 
            # X_test = X_test[X_train.columns]
            # feats = list(X_train.columns)

            # Convertir a float64
            for feat in feats:
                X_train[feat] = X_train[feat].astype('float64')
                X_test[feat] = X_test[feat].astype('float64')
            
            print(f"   Features totales generados: {len(feats_full)}")
            print(f"   Features disponibles en futuro: {len(feats)}")
            print(f"   Features excluidos (requieren futuro): {len(feats_full) - len(feats)}")
            
            # ============================================================
            # ENTRENAR MODELO
            # ============================================================
            model = lgb.LGBMRegressor(
                num_leaves=63,
                max_depth=10,
                learning_rate=0.02,
                n_estimators=1000,
                min_child_samples=3,
                subsample=0.85,
                colsample_bytree=0.85,
                reg_alpha=0.1,
                reg_lambda=0.1,
                random_state=42,
                verbose=-1,
                force_col_wise=True
            )
            
            model.fit(X_train[feats], df_tr['orden'])
            
            y_pred_test = model.predict(X_test[feats])
            
            mape_test = self.sistema_metricas.calcular_mape(df_te['orden'], y_pred_test)
            r2 = r2_score(df_te['orden'], y_pred_test)
            mae = mean_absolute_error(df_te['orden'], y_pred_test)
            
            print(f"MAPE: {mape_test:.2f}% | R2: {r2:.3f} | MAE: {mae:.2f}")
            
            importances = model.feature_importances_
            importancias_dict = dict(zip(feats, importances))
            
            top_idx = np.argsort(importances)[-15:][::-1]
            print(f"\n   Top 15 features:")
            for idx in top_idx:
                print(f"      {feats[idx]}: {importances[idx]:.0f}")
            
            return {
                'nombre': nombre,
                'mape_test': mape_test,
                'r2_test': r2,
                'mae_test': mae,
                'y_pred_test': y_pred_test,
                'modelo': model,
                'features': feats,
                'importancias': importancias_dict
            }
        
        except Exception as e:
            print(f"   Error: {e}")
            import traceback
            traceback.print_exc()
            return None
    
    def modelo_random_forest_optimizado(self, df_train, df_test):

        print(f"\n{'='*60}")
        print("[MODELO] Random-Forest-Optimizado")
        print(f"{'='*60}")
        
        try:
            df_tr = df_train.copy()
            df_te = df_test.copy()
            
            df_tr['capacidad_mes'] = self.calcular_capacidad_mes(df_tr)
            df_te['capacidad_mes'] = self.calcular_capacidad_mes(df_te)
            
            # ============================================================
            # PREPARAR FEATURES COMPLETOS (ANTES de filtrar)
            # ============================================================
            X_train_full, feats_full = self.preparar_features(
                df_tr, 
                ['dia_semana', 'mes', 'tipo_pago_cat', 'festivo_nacional']
            )
            X_test_full, _ = self.preparar_features(
                df_te, 
                ['dia_semana', 'mes', 'tipo_pago_cat', 'festivo_nacional']
            )

            # ============================================================
            # 🆕 FILTRAR SOLO FEATURES DISPONIBLES EN FUTURO
            # ============================================================
            features_disponibles = self.identificar_features_disponibles_futuro()
            
            # Agregar ventana_id dinámicamente si existen
            ventana_features = [f for f in feats_full if f.startswith('ventana_id_')]
            features_disponibles.extend(ventana_features)
            
            # Filtrar por disponibilidad
            feats_candidatos = [f for f in feats_full if f in features_disponibles]
            
            # Filtrar por existencia en AMBOS train y test
            feats = [f for f in feats_candidatos 
                    if f in X_train_full.columns and f in X_test_full.columns]
            
            # Seleccionar solo columnas filtradas
            X_train = X_train_full[feats].copy()
            X_test = X_test_full[feats].copy()
            
            # Convertir a float64
            for feat in feats:
                X_train[feat] = X_train[feat].astype('float64')
                X_test[feat] = X_test[feat].astype('float64')
            
            print(f"   Features totales generados: {len(feats_full)}")
            print(f"   Features disponibles en futuro: {len(feats)}")
            print(f"   Features excluidos (requieren futuro): {len(feats_full) - len(feats)}")
            
            # ============================================================
            # ENTRENAR MODELO
            # ============================================================
            model = RandomForestRegressor(
                n_estimators=500,
                max_depth=15,
                min_samples_split=2,
                min_samples_leaf=1,
                max_features='sqrt',
                random_state=42,
                n_jobs=-1
            )
            model.fit(X_train[feats], df_tr['orden'])
            
            y_pred_test = model.predict(X_test[feats])
            
            mape_test = self.sistema_metricas.calcular_mape(df_te['orden'], y_pred_test)
            r2 = r2_score(df_te['orden'], y_pred_test)
            
            print(f"MAPE: {mape_test:.2f}% | R2: {r2:.3f}")
            
            return {
                'nombre': 'Random-Forest-Optimizado',
                'mape_test': mape_test,
                'r2_test': r2,
                'y_pred_test': y_pred_test,
                'modelo': model,
                'features': feats
            }
        
        except Exception as e:
            print(f"   Error: {e}")
            import traceback
            traceback.print_exc()
            return None
    
    def modelo_catboost_optimizado(self, df_dia_train, df_dia_test):
        """Modelo CatBoost con manejo de categóricos y filtrado de features"""
        
        print(f"\n{'='*60}")
        print("[MODELO] CatBoost")
        print(f"{'='*60}")
        
        try:
            from catboost import CatBoostRegressor
        except ImportError:
            print("[MODELO] CatBoost - OMITIDO (no instalado)")
            return None
        
        df_tr = df_dia_train.copy()
        df_te = df_dia_test.copy()
        
        # ============================================================
        # PREPARAR FEATURES CON FESTIVO_NACIONAL
        # ============================================================
        X_train_full, feats_full = self.preparar_features(
            df_tr, 
            ['dia_semana', 'mes', 'tipo_pago_cat', 'festivo_nacional']
        )
        X_test_full, _ = self.preparar_features(
            df_te, 
            ['dia_semana', 'mes', 'tipo_pago_cat', 'festivo_nacional']
        )
        
        # ============================================================
        # 🆕 FILTRAR SOLO FEATURES DISPONIBLES EN FUTURO
        # ============================================================
        features_disponibles = self.identificar_features_disponibles_futuro()
        feats = [f for f in feats_full if f in features_disponibles]
        
        X_train = X_train_full[feats]
        X_test = X_test_full[feats]
        
        print(f"   Features totales generados: {len(feats_full)}")
        print(f"   Features disponibles en futuro: {len(feats)}")
        print(f"   Features excluidos (requieren futuro): {len(feats_full) - len(feats)}")
        
        y_train = df_tr['orden'].values
        y_test = df_te['orden'].values
        
        # ============================================================
        # IDENTIFICAR FEATURES CATEGÓRICOS
        # ============================================================
        cat_feats = [c for c in ['dia_semana', 'tipo_pago_cat', 'festivo_nacional'] if c in df_tr.columns]
        cat_indices = []
        
        for col_cat in cat_feats:
            matching = [i for i, f in enumerate(feats) if f.startswith(f'{col_cat}_')]
            cat_indices.extend(matching)
        
        # ============================================================
        # ENTRENAR CATBOOST
        # ============================================================
        modelo = CatBoostRegressor(
            iterations=500,
            learning_rate=0.05,
            depth=6,
            loss_function='RMSE',
            eval_metric='MAPE',
            random_seed=42,
            verbose=False,
            early_stopping_rounds=50
        )
        
        modelo.fit(
            X_train, 
            y_train,
            eval_set=(X_test, y_test),
            cat_features=cat_indices if cat_indices else None,
            verbose=False
        )
        
        # ============================================================
        # EVALUAR
        # ============================================================
        y_pred_train = modelo.predict(X_train)
        y_pred_test = modelo.predict(X_test)
        
        mape_train = SistemaMetricas.calcular_mape(y_train, y_pred_train)  # ✅
        mape_test  = SistemaMetricas.calcular_mape(y_test,  y_pred_test)
        
        r2_train = r2_score(y_train, y_pred_train)
        r2_test = r2_score(y_test, y_pred_test)
        
        mae_train = mean_absolute_error(y_train, y_pred_train)
        mae_test = mean_absolute_error(y_test, y_pred_test)
        
        print(f"MAPE: {mape_test:.2f}% | R2: {r2_test:.3f}")
        
        # Importancias
        importancias_raw = modelo.get_feature_importance()
        importancias = dict(zip(feats, importancias_raw))
        
        # Top features
        importancias_sorted = sorted(importancias.items(), key=lambda x: x[1], reverse=True)
        print(f"\n   Top 15 features:")
        for feat, imp in importancias_sorted[:15]:
            print(f"      {feat}: {imp:.0f}")
        
        return {
            'nombre': 'CatBoost',
            'modelo': modelo,
            'mape_train': mape_train,
            'mape_test': mape_test,
            'r2_train': r2_train,
            'r2_test': r2_test,
            'mae_train': mae_train,
            'mae_test': mae_test,
            'y_pred_train': y_pred_train,
            'y_pred_test': y_pred_test,
            'features': feats,
            'importancias': importancias
        }
    
    def entrenar_con_validacion_cruzada(self, df_completo, n_splits=3):
        """
        Validación cruzada temporal para evitar overfitting
        """
        
        print(f"\n{'='*60}")
        print(f"VALIDACIÓN CRUZADA ({n_splits} folds)")
        print(f"{'='*60}")
        
        from sklearn.model_selection import TimeSeriesSplit
        
        tscv = TimeSeriesSplit(n_splits=n_splits)
        
        mapes = []
        r2s = []
        
        for fold, (train_idx, test_idx) in enumerate(tscv.split(df_completo), 1):
            print(f"\n   Fold {fold}/{n_splits}:")
            
            df_train_fold = df_completo.iloc[train_idx]
            df_test_fold = df_completo.iloc[test_idx]
            
            print(f"      Train: {len(df_train_fold)} días")
            print(f"      Test: {len(df_test_fold)} días")
            
            # Entrenar modelo (XGBoost por ejemplo)
            resultado = self.modelo_lgbm_optimizado(df_train_fold, df_test_fold)
            
            if resultado:
                mapes.append(resultado['mape_test'])
                r2s.append(resultado['r2_test'])
                print(f"      MAPE: {resultado['mape_test']:.2f}%, R²: {resultado['r2_test']:.3f}")
        
        mape_promedio = np.mean(mapes)
        mape_std = np.std(mapes)
        r2_promedio = np.mean(r2s)
        
        print(f"\n   Promedio: MAPE = {mape_promedio:.2f}% ± {mape_std:.2f}%, R² = {r2_promedio:.3f}")
        
        # Detectar overfitting
        if mape_std > 5:
            print(f"   ⚠️ Alta variabilidad (±{mape_std:.2f}%) → Posible overfitting")
        
        return {
            'mape_promedio': mape_promedio,
            'mape_std': mape_std,
            'r2_promedio': r2_promedio,
            'overfitting_detectado': mape_std > 5
        }

    def crear_ensemble_stacking(self, modelos, df_test):
    
        print(f"\n{'='*60}")
        print("[MODELO] ENSEMBLE STACKING")
        print(f"{'='*60}")
        
        try:
            modelos_validos = [m for m in modelos if m is not None and m['mape_test'] < 100]
            
            if len(modelos_validos) < 2:
                print("   Menos de 2 modelos validos")
                return None
            
            X_meta = np.column_stack([m['y_pred_test'] for m in modelos_validos])
            y_meta = df_test['orden'].values
            
            meta_model = Ridge(alpha=1.0)
            meta_model.fit(X_meta, y_meta)
            
            y_pred_ensemble = meta_model.predict(X_meta)
            y_pred_ensemble = np.maximum(y_pred_ensemble, 0)
            
            mape_ensemble = self.sistema_metricas.calcular_mape(y_meta, y_pred_ensemble)
            r2_ensemble = r2_score(y_meta, y_pred_ensemble)
            
            print(f"MAPE: {mape_ensemble:.2f}% | R2: {r2_ensemble:.3f}")
            print(f"\n   Pesos del meta-modelo:")
            for i, m in enumerate(modelos_validos):
                print(f"      {m['nombre']}: {meta_model.coef_[i]:.3f}")
            
            importancias = modelos_validos[0].get('importancias', {})
            
            # ============================================================
            # CORREGIDO: Guardar TODO lo necesario para predicciones futuras
            # ============================================================
            
            # Extraer modelos base que tienen objeto 'modelo'
            modelos_base_con_modelo = []
            for m in modelos_validos:
                if 'modelo' in m and m['modelo'] is not None:
                    modelos_base_con_modelo.append({
                        'nombre': m['nombre'],
                        'modelo': m['modelo'],
                        'features': m.get('features', [])
                    })
            
            # Usar los features del primer modelo base (todos usan los mismos)
            features_base = modelos_base_con_modelo[0]['features'] if modelos_base_con_modelo else []
            
            return {
                'nombre': 'Ensemble-Stacking',
                'modelo': meta_model,
                'mape_test': mape_ensemble,
                'r2_test': r2_ensemble,
                'y_pred_test': y_pred_ensemble,
                'importancias': importancias,
                'meta_model': meta_model,
                'modelos_base': modelos_validos,
                'modelos_base_con_modelo': modelos_base_con_modelo,
                'features': features_base,
                'es_ensemble': True
            }
        
        except Exception as e:
            print(f"   Error: {e}")
            return None
    
    def modelo_ventanas_directo(self, df_hora_train, df_hora_test, df_dia_train, df_dia_test):

        print(f"\n{'='*60}")
        print("[MODELO] PREDICCION DIRECTA VENTANAS")
        print(f"{'='*60}")
        
        try:
            df_dv_train = df_hora_train.groupby(['fecha_promesa', 'ventana_id', 'dia_semana'])['orden'].sum().reset_index()
            df_dv_test = df_hora_test.groupby(['fecha_promesa', 'ventana_id', 'dia_semana'])['orden'].sum().reset_index()
            
            cols_dia = ['fecha_promesa']
            for c in df_dia_train.columns:
                if c.startswith(('lag_', 'rolling_', 'diff_', 'tendencia_', 'cv_', 'momentum_', 
                                'posicion_', 'distancia_', 'ratio_', 'aceleracion', 'pre_', 'post_',
                                'es_', 'cerca_', 'quincena_', 'dias_a_')):
                    if c in df_dia_train.columns:
                        cols_dia.append(c)
            
            cols_dia = list(set(cols_dia))
            
            df_dv_train = df_dv_train.merge(df_dia_train[cols_dia], on='fecha_promesa', how='left')
            df_dv_test = df_dv_test.merge(df_dia_test[cols_dia], on='fecha_promesa', how='left')
            
            # ============================================================
            # PREPARAR FEATURES COMPLETOS (ANTES de filtrar)
            # ============================================================
            X_train_full, feats_full = self.preparar_features(
                df_dv_train, 
                ['dia_semana', 'ventana_id', 'festivo_nacional']
            )
            X_test_full, _ = self.preparar_features(
                df_dv_test, 
                ['dia_semana', 'ventana_id', 'festivo_nacional']
            )

            # ============================================================
            # FILTRAR SOLO FEATURES DISPONIBLES EN FUTURO
            # ============================================================
            features_disponibles = self.identificar_features_disponibles_futuro()
            
            # Agregar ventana_id dinámicamente si existen
            ventana_features = [f for f in feats_full if f.startswith('ventana_id_')]
            features_disponibles.extend(ventana_features)
            
            # Filtrar por disponibilidad
            feats_candidatos = [f for f in feats_full if f in features_disponibles]
            
            # Filtrar por existencia en AMBOS train y test
            feats = [f for f in feats_candidatos 
                    if f in X_train_full.columns and f in X_test_full.columns]
            
            # Seleccionar solo columnas filtradas
            X_train = X_train_full[feats].copy()
            X_test = X_test_full[feats].copy()
            
            # Convertir a float64
            for feat in feats:
                X_train[feat] = X_train[feat].astype('float64')
                X_test[feat] = X_test[feat].astype('float64')
            
            print(f"   Features totales generados: {len(feats_full)}")
            print(f"   Features disponibles en futuro: {len(feats)}")
            print(f"   Features excluidos (requieren futuro): {len(feats_full) - len(feats)}")
            
            # ============================================================
            # 🆕 MEJORA #4: PESOS PARA VENTANAS BOTTOM
            # ============================================================
            ventanas_rush_ids = []
            ventanas_bottom_ids = []

            if hasattr(self, 'ventanas') and self.ventanas:
                for vent_id, horas in self.ventanas.items():
                    if horas:
                        hora_promedio = sum(horas) / len(horas)
                        
                        # Rush: horas de almuerzo (12-15) o cena (18-21)
                        if (12 <= hora_promedio <= 15) or (18 <= hora_promedio <= 21):
                            ventanas_rush_ids.append(vent_id)
                        else:
                            ventanas_bottom_ids.append(vent_id)
                
                print(f"      Ventanas RUSH (almuerzo/cena): {ventanas_rush_ids}")
                print(f"      Ventanas BOTTOM (baja demanda): {ventanas_bottom_ids}")
            else:
                # Fallback
                ventanas_unicas = sorted(df_dv_train['ventana_id'].unique())
                ventanas_rush_ids = [4, 6]
                ventanas_bottom_ids = [v for v in ventanas_unicas if v not in ventanas_rush_ids]
                print(f"      Ventanas RUSH (fallback): {ventanas_rush_ids}")
                print(f"      Ventanas BOTTOM (fallback): {ventanas_bottom_ids}")

            # Aplicar pesos
            if ventanas_bottom_ids:
                sample_weights = df_dv_train['ventana_id'].apply(
                    lambda v: 1.5 if v in ventanas_bottom_ids else 1.0
                ).values
                
                n_bottom = (sample_weights == 1.5).sum()
                n_rush = (sample_weights == 1.0).sum()
                
                print(f"\n   📊 PESOS APLICADOS:")
                print(f"      Bottom (peso 1.5x): {n_bottom} registros ({n_bottom/len(sample_weights)*100:.1f}%)")
                print(f"      Rush (peso 1.0x):   {n_rush} registros ({n_rush/len(sample_weights)*100:.1f}%)")
            else:
                sample_weights = None
                print(f"\n   ⚠️ No se aplicaron pesos")

            # ============================================================
            # ENTRENAR MODELO
            # ============================================================
            model = lgb.LGBMRegressor(
                num_leaves=31,
                max_depth=8,
                learning_rate=0.03,
                n_estimators=500,
                min_child_samples=5,
                subsample=0.8,
                colsample_bytree=0.8,
                random_state=42,
                verbose=-1
            )

            if sample_weights is not None:
                model.fit(X_train[feats], df_dv_train['orden'], sample_weight=sample_weights)
            else:
                model.fit(X_train[feats], df_dv_train['orden'])
            
            y_pred_vent = model.predict(X_test[feats])
            
            mape_vent = self.sistema_metricas.calcular_mape(df_dv_test['orden'], y_pred_vent)
            
            df_dv_test['pred'] = y_pred_vent
            pred_por_dia = df_dv_test.groupby('fecha_promesa')['pred'].sum().values
            real_por_dia = df_dv_test.groupby('fecha_promesa')['orden'].sum().values
            
            mape_dia = self.sistema_metricas.calcular_mape(real_por_dia, pred_por_dia)
            r2_dia = r2_score(real_por_dia, pred_por_dia)
            
            print(f"MAPE Ventana (directo): {mape_vent:.2f}%")
            print(f"MAPE Dia (reagrupado):  {mape_dia:.2f}%")
            print(f"R2 Dia:                 {r2_dia:.3f}")
            
            # ============================================================
            # 🆕 MEJORA #3: DISTRIBUIR EN HORAS
            # ============================================================
            print(f"   Distribuyendo ventanas en horas...")
            
            # Preparar DataFrame con predicciones de ventana
            df_pred_vent_formato = df_dv_test[['fecha_promesa', 'ventana_id', 'pred']].copy()
            df_pred_vent_formato.rename(columns={'pred': 'pedidos_predichos_ventana'}, inplace=True)
            
            # Usar distribución de días similares
            top_features = feats[:15]  # Top 15 features del modelo
            df_pred_hora = self.distribuir_en_horas_similares(
                df_hora_test, 
                df_pred_vent_formato, 
                top_features
            )
            
            # Calcular MAPE por hora
            mape_rush = mape_bottom = mape_hora = None
            df_comp = None
            
            if len(df_pred_hora) > 0:
                df_real_hora = df_hora_test[['fecha_promesa', 'hora_dia', 'ventana_id', 'orden']].copy()
                df_real_hora['fecha_promesa'] = pd.to_datetime(df_real_hora['fecha_promesa']).dt.normalize()
                df_pred_hora['fecha_promesa'] = pd.to_datetime(df_pred_hora['fecha_promesa']).dt.normalize()
                
                df_comp = df_real_hora.merge(
                    df_pred_hora[['fecha_promesa', 'hora_dia', 'pedidos_predichos']], 
                    on=['fecha_promesa', 'hora_dia'], 
                    how='left'
                )
                df_comp['pedidos_predichos'] = df_comp['pedidos_predichos'].fillna(0)
                
                mape_rush, mape_bottom, _ = self.sistema_metricas.calcular_mape_por_ventana_separado(df_comp)
                mape_hora = self.sistema_metricas.calcular_mape_por_hora(df_comp)
                
                print(f"MAPE Rush:              {self._format_metric(mape_rush)}")
                print(f"MAPE Bottom:            {self._format_metric(mape_bottom)}")
                print(f"MAPE Hora:              {self._format_metric(mape_hora)}")
            
            return {
                'nombre': 'Ventanas-Directo',
                'mape_test': mape_dia,
                'mape_ventana': mape_vent,
                'mape_rush': mape_rush,
                'mape_bottom': mape_bottom,
                'mape_hora': mape_hora,
                'r2_test': r2_dia,
                'y_pred_test': pred_por_dia,
                'df_pred_ventanas': df_dv_test[['fecha_promesa', 'ventana_id', 'pred']],
                'df_comparacion': df_comp,
                'modelo': model,
                'features': feats
            }
        
        except Exception as e:
            print(f"   Error: {e}")
            import traceback
            traceback.print_exc()
            return None
        
    def crear_modelo_hibrido(self, df_hora_train, df_hora_test, df_dia_train, df_dia_test, 
                        modelo_ventanas_res, modelo_ensemble_res):
        """
        Modelo Híbrido V13.2 MEJORADO
        - Usa ENSEMBLE-STACKING para predecir TOTAL del día (mejor accuracy)
        - Usa DÍAS SIMILARES para distribuir en ventanas/horas (preserva patrones)
        """
        
        print(f"\n{'='*60}")
        print("[MODELO] HÍBRIDO V13.2 MEJORADO")
        print(f"{'='*60}")
        
        try:
            if modelo_ensemble_res is None:
                print("   ❌ Requiere Ensemble-Stacking")
                return None
            
            # ============================================================
            # CAMBIO CLAVE: Usar ENSEMBLE para predecir día (no Ventanas-Directo)
            # ============================================================
            print(f"   Usando Ensemble-Stacking para predicción diaria")
            
            # Obtener predicciones de día del Ensemble
            y_pred_dia = modelo_ensemble_res['y_pred_test']
            
            # Crear DataFrame con predicciones
            pred_por_dia = pd.DataFrame({
                'fecha_promesa': df_dia_test['fecha_promesa'].values,
                'pedidos_predichos_dia': y_pred_dia
            })
            
            # Verificar importancias
            if 'importancias' not in modelo_ensemble_res:
                print("   ⚠️ Sin importancias en Ensemble")
                return None
            
            importancias_sorted = sorted(modelo_ensemble_res['importancias'].items(), 
                                        key=lambda x: x[1], reverse=True)
            top_features = [feat for feat, _ in importancias_sorted[:20]]
            
            # Preparar DataFrame completo con contexto
            df_pred_dia_completo = df_dia_test[['fecha_promesa', 'dia_semana']].copy()
            
            for col in ['mes', 'dia_del_mes', 'festivo_nacional', 'festivo_aqp', 'festivo_cusco',
                        'dias_distancia_pago', 'post_pago_inmediato', 'dia_pago']:
                if col in df_dia_test.columns:
                    df_pred_dia_completo[col] = df_dia_test[col].values
            
            df_pred_dia_completo = df_pred_dia_completo.merge(pred_por_dia, on='fecha_promesa', how='left')
            df_pred_dia_completo['pedidos_predichos_dia'] = df_pred_dia_completo['pedidos_predichos_dia'].fillna(0)
            
            # Distribuir en ventanas usando días similares
            print(f"   Distribuyendo {len(df_pred_dia_completo)} días en ventanas...")
            df_pred_vent = self.distribuir_en_ventanas_similares(df_hora_test, df_pred_dia_completo, top_features)
            
            # Distribuir en horas usando días similares
            print(f"   Distribuyendo ventanas en horas...")
            df_pred_hora = self.distribuir_en_horas_similares(df_hora_test, df_pred_vent, top_features)
            
            # Calcular métricas
            if len(df_pred_hora) > 0:
                df_real_hora = df_hora_test[['fecha_promesa', 'hora_dia', 'ventana_id', 'orden']].copy()
                df_real_hora['fecha_promesa'] = pd.to_datetime(df_real_hora['fecha_promesa']).dt.normalize()
                df_pred_hora['fecha_promesa'] = pd.to_datetime(df_pred_hora['fecha_promesa']).dt.normalize()
                
                df_comp = df_real_hora.merge(df_pred_hora[['fecha_promesa', 'hora_dia', 'pedidos_predichos']], 
                                            on=['fecha_promesa', 'hora_dia'], how='left')
                df_comp['pedidos_predichos'] = df_comp['pedidos_predichos'].fillna(0)
                
                if len(df_comp) > 0:
                    mape_dia = self.sistema_metricas.calcular_mape_por_dia(df_comp)
                    mape_vent = self.sistema_metricas.calcular_mape_por_ventana(df_comp)
                    mape_rush, mape_bottom, _ = self.sistema_metricas.calcular_mape_por_ventana_separado(df_comp)
                    mape_hora = self.sistema_metricas.calcular_mape_por_hora(df_comp)
                    
                    real_por_dia = df_comp.groupby('fecha_promesa')['orden'].sum().values
                    pred_por_dia_final = df_comp.groupby('fecha_promesa')['pedidos_predichos'].sum().values
                    r2_dia = r2_score(real_por_dia, pred_por_dia_final)
                    
                    print(f"\n✅ HÍBRIDO MEJORADO (Ensemble + Días Similares)")
                    print(f"   MAPE Día:     {mape_dia:.2f}%")  # ✅ Siempre tiene valor
                    print(f"   MAPE Ventana: {mape_vent:.2f}%")  # ✅ Siempre tiene valor
                    print(f"   MAPE Rush:    {f'{mape_rush:.2f}%' if mape_rush is not None else 'N/A'}")
                    print(f"   MAPE Bottom:  {f'{mape_bottom:.2f}%' if mape_bottom is not None else 'N/A'}")
                    print(f"   MAPE Hora:    {f'{mape_hora:.2f}%' if mape_hora is not None else 'N/A'}")
                    print(f"   R2 Día:       {r2_dia:.3f}")  # ✅ Siempre tiene valor
                    
                    # ============================================================
                    # 🆕 CREAR RESULTADO CON MODELO INCLUIDO
                    # ============================================================
                    resultado = {
                        'nombre': 'Híbrido-V13.2-Mejorado',
                        'mape_test': mape_dia,
                        'mape_dia': mape_dia,
                        'mape_ventana': mape_vent,
                        'mape_rush': mape_rush,
                        'mape_bottom': mape_bottom,
                        'mape_hora': mape_hora,
                        'r2_test': r2_dia,
                        'y_pred_test': pred_por_dia_final,
                        'df_comparacion': df_comp,
                        'top_features': top_features
                    }
                    
                    # ============================================================
                    # 🆕 COPIAR ESTRUCTURA DEL ENSEMBLE (COMPATIBLE CON CORRECCIONES)
                    # ============================================================
                    if modelo_ensemble_res.get('es_ensemble', False):
                        # Es Ensemble-Stacking
                        print(f"   ✅ Heredando estructura Ensemble para predicciones futuras")
                        
                        resultado['modelo'] = modelo_ensemble_res.get('meta_model')  # 🆕 CLAVE PRINCIPAL
                        resultado['es_ensemble'] = True
                        resultado['meta_model'] = modelo_ensemble_res['meta_model']
                        resultado['modelos_base_con_modelo'] = modelo_ensemble_res.get('modelos_base_con_modelo', [])
                        resultado['features'] = modelo_ensemble_res.get('features', [])
                        resultado['importancias'] = modelo_ensemble_res.get('importancias', {})
                        
                    elif 'modelo' in modelo_ensemble_res:
                        # Es modelo simple
                        print(f"   ✅ Heredando modelo base para predicciones futuras")
                        
                        resultado['modelo'] = modelo_ensemble_res['modelo']  # 🆕 CLAVE PRINCIPAL
                        resultado['features'] = modelo_ensemble_res.get('features', [])
                        resultado['importancias'] = modelo_ensemble_res.get('importancias', {})
                        
                    else:
                        # Sin modelo válido
                        print(f"   ⚠️ Ensemble sin modelo válido, usando None")
                        resultado['modelo'] = None
                    
                    return resultado
            
            return None
            
        except Exception as e:
            print(f"   ❌ Error: {e}")
            import traceback
            traceback.print_exc()
            return None
    
    def modelo_normalizacion_multiplicativa(self, df_dia_train, df_dia_test, df_hora_train, df_hora_test):
        """
        NUEVO MÉTODO: Normalización Multiplicativa
        1. Calcula factores de impacto por variable (regresión log-lineal)
        2. Normaliza datos quitando efectos
        3. Estima base y aplica factores futuros
        """
        
        print(f"\n{'='*60}")
        print("[MODELO] NORMALIZACIÓN MULTIPLICATIVA")
        print(f"{'='*60}")
        
        try:
            # ============================================================
            # PASO 1: Calcular factores de impacto
            # ============================================================
            factores, r2_factores = self._calcular_factores_impacto(df_dia_train)
            
            if factores is None:
                print("   ❌ No se pudieron calcular factores")
                return None
            
            print(f"\n   Factores de impacto (R²={r2_factores:.3f}):")
            for var, factor in sorted(factores.items(), key=lambda x: abs(x[1]-1) if x[0] != '_base' else 0, reverse=True)[:10]:
                if var != '_base':
                    efecto = "aumenta" if factor > 1 else "disminuye"
                    print(f"      {var}: {factor:.3f} ({efecto} {abs(factor-1)*100:.1f}%)")
            
            # ============================================================
            # PASO 2: Normalizar datos de entrenamiento
            # ============================================================
            df_train_norm = self._normalizar_datos(df_dia_train, factores)
            base_promedio = df_train_norm['orden_normalizado'].mean()
            base_std = df_train_norm['orden_normalizado'].std()
            
            print(f"\n   Base promedio normalizada: {base_promedio:.2f} (±{base_std:.2f})")
            
            # ============================================================
            # PASO 3: Predecir en test
            # ============================================================
            y_pred_dia = self._aplicar_factores(df_dia_test, factores, base_promedio)
            y_real_dia = df_dia_test['orden'].values
            
            mape_dia = self.sistema_metricas.calcular_mape(y_real_dia, y_pred_dia)
            r2_dia = r2_score(y_real_dia, y_pred_dia)
            
            print(f"\n   MAPE Día: {mape_dia:.2f}%")
            print(f"   R² Día: {r2_dia:.3f}")
            
            # ============================================================
            # PASO 4: Distribuir en ventanas y horas
            # ============================================================
            df_pred_dia = df_dia_test[['fecha_promesa', 'dia_semana']].copy()
            for col in ['mes', 'dia_del_mes', 'festivo_nacional', 'festivo_aqp', 'festivo_cusco',
                        'dias_distancia_pago', 'post_pago_inmediato', 'dia_pago']:
                if col in df_dia_test.columns:
                    df_pred_dia[col] = df_dia_test[col].values
            df_pred_dia['pedidos_predichos_dia'] = y_pred_dia
            
            top_features = [k for k in factores.keys() if k != '_base'][:15]
            
            df_pred_vent = self.distribuir_en_ventanas_similares(df_hora_test, df_pred_dia, top_features)
            df_pred_hora = self.distribuir_en_horas_similares(df_hora_test, df_pred_vent, top_features)
            
            # ============================================================
            # PASO 5: Calcular métricas completas
            # ============================================================
            if len(df_pred_hora) > 0:
                df_real_hora = df_hora_test[['fecha_promesa', 'hora_dia', 'ventana_id', 'orden']].copy()
                df_real_hora['fecha_promesa'] = pd.to_datetime(df_real_hora['fecha_promesa']).dt.normalize()
                df_pred_hora['fecha_promesa'] = pd.to_datetime(df_pred_hora['fecha_promesa']).dt.normalize()
                
                df_comp = df_real_hora.merge(
                    df_pred_hora[['fecha_promesa', 'hora_dia', 'pedidos_predichos']], 
                    on=['fecha_promesa', 'hora_dia'], 
                    how='left'
                )
                df_comp['pedidos_predichos'] = df_comp['pedidos_predichos'].fillna(0)
                
                mape_vent = self.sistema_metricas.calcular_mape_por_ventana(df_comp)
                mape_rush, mape_bottom, _ = self.sistema_metricas.calcular_mape_por_ventana_separado(df_comp)
                mape_hora = self.sistema_metricas.calcular_mape_por_hora(df_comp)
            else:
                mape_vent = mape_rush = mape_bottom = mape_hora = 999
                df_comp = None
            
            print(f"   MAPE Ventana: {mape_vent:.2f}%")
            print(f"   MAPE Rush:   {f'{mape_rush:.2f}%' if mape_rush is not None else 'N/A'}")
            print(f"   MAPE Bottom: {f'{mape_bottom:.2f}%' if mape_bottom is not None else 'N/A'}")
            print(f"   MAPE Hora:   {f'{mape_hora:.2f}%' if mape_hora is not None else 'N/A'}")
            
            return {
                'nombre': 'Normalización-Multiplicativa',
                'mape_test': mape_dia,
                'mape_dia': mape_dia,
                'mape_ventana': mape_vent,
                'mape_rush': mape_rush,
                'mape_bottom': mape_bottom,
                'mape_hora': mape_hora,
                'r2_test': r2_dia,
                'y_pred_test': y_pred_dia,
                'factores': factores,
                'base_promedio': base_promedio,
                'top_features': top_features,
                'df_comparacion': df_comp,
                'es_normalizacion_multiplicativa': True
            }
        
        except Exception as e:
            print(f"   ❌ Error: {e}")
            import traceback
            traceback.print_exc()
            return None


    def _calcular_factores_impacto(self, df_dia):
        """
        Calcula factores multiplicativos usando regresión log-lineal.
        log(ventas) = log(base) + β1*X1 + β2*X2 + ...
        factor_i = exp(βi)
        """
        
        df = df_dia.copy()
        
        # Filtrar días con ventas > 0
        df = df[df['orden'] > 0].copy()
        
        if len(df) < 30:
            print("   ⚠️ Menos de 30 días con ventas")
            return None, 0
        
        # Variable dependiente: log de ventas
        df['log_orden'] = np.log(df['orden'] + 1)
        
        # Variables independientes
        variables_factor = []
        
        # Día de semana
        if 'dia_semana' in df.columns:
            dummies_dia = pd.get_dummies(df['dia_semana'], prefix='dia')
            if 'dia_lunes' in dummies_dia.columns:
                dummies_dia = dummies_dia.drop('dia_lunes', axis=1)
            df = pd.concat([df, dummies_dia], axis=1)
            variables_factor.extend(dummies_dia.columns.tolist())
        
        # Mes
        if 'mes' in df.columns:
            dummies_mes = pd.get_dummies(df['mes'], prefix='mes')
            mes_ref = df['mes'].mode().iloc[0] if len(df['mes'].mode()) > 0 else 1
            col_ref = f'mes_{mes_ref}'
            if col_ref in dummies_mes.columns:
                dummies_mes = dummies_mes.drop(col_ref, axis=1)
            df = pd.concat([df, dummies_mes], axis=1)
            variables_factor.extend(dummies_mes.columns.tolist())
        
        # Post pago inmediato
        if 'post_pago_inmediato' in df.columns:
            variables_factor.append('post_pago_inmediato')
        
        # Pre pago
        if 'pre_pago_inmediato' in df.columns:
            variables_factor.append('pre_pago_inmediato')
        
        # Festivo
        if 'es_festivo' in df.columns:
            variables_factor.append('es_festivo')
        elif 'festivo_nacional' in df.columns:
            df['es_festivo_num'] = (df['festivo_nacional'] != 'ninguno').astype(int)
            variables_factor.append('es_festivo_num')
        
        # Pre/post festivo
        if 'pre_festivo' in df.columns:
            variables_factor.append('pre_festivo')
        if 'post_festivo' in df.columns:
            variables_factor.append('post_festivo')
        
        # Inicio/fin de mes
        if 'es_inicio_mes' in df.columns:
            variables_factor.append('es_inicio_mes')
        if 'es_fin_mes' in df.columns:
            variables_factor.append('es_fin_mes')
        
        # Filtrar variables que existen y tienen varianza
        variables_factor = [v for v in variables_factor if v in df.columns and df[v].std() > 0]
        
        if len(variables_factor) == 0:
            print("   ⚠️ Sin variables con varianza")
            return None, 0
        
        # Preparar matriz X
        X = df[variables_factor].fillna(0).astype(float)
        y = df['log_orden'].values
        
        # Agregar constante
        X_with_const = sm.add_constant(X)
        
        # Regresión OLS
        try:
            modelo = sm.OLS(y, X_with_const).fit()
            r2 = modelo.rsquared
            
            # Convertir coeficientes a factores multiplicativos
            factores = {}
            factores['_base'] = np.exp(modelo.params['const'])
            
            for var in variables_factor:
                if var in modelo.params.index:
                    factores[var] = np.exp(modelo.params[var])
            
            return factores, r2
        
        except Exception as e:
            print(f"      Error en regresión: {e}")
            return None, 0


    def _normalizar_datos(self, df_dia, factores):
        df = df_dia.copy()
        df['factor_total'] = 1.0

        for var, factor in factores.items():
            if var == '_base':
                continue

            if var in df.columns:
                df['factor_total'] *= np.where(df[var] == 1, factor, 1.0)
            elif var.startswith('dia_'):
                dia = var.replace('dia_', '')
                if 'dia_semana' in df.columns:
                    df['factor_total'] *= np.where(df['dia_semana'] == dia, factor, 1.0)
            elif var.startswith('mes_'):
                try:
                    mes = int(var.replace('mes_', ''))
                    if 'mes' in df.columns:
                        df['factor_total'] *= np.where(df['mes'] == mes, factor, 1.0)
                except Exception as e:
                    if ConfiguracionSistema.MODO_DEBUG:
                        print(f"      ⚠️ _normalizar_datos: no pudo parsear variable '{var}': {e}")

        df['orden_normalizado'] = df['orden'] / df['factor_total']
        return df

    def _aplicar_factores(self, df_dia, factores, base_promedio):
        """
        Aplica factores a los datos para predecir.
        prediccion = base_promedio × factor1 × factor2 × ...
        """
        df = df_dia.copy()
        factor_total = np.ones(len(df))

        for var, factor in factores.items():
            if var == '_base':
                continue

            if var in df.columns:
                factor_total *= np.where(df[var] == 1, factor, 1.0)
            elif var.startswith('dia_'):
                dia = var.replace('dia_', '')
                if 'dia_semana' in df.columns:
                    factor_total *= np.where(df['dia_semana'] == dia, factor, 1.0)
            elif var.startswith('mes_'):
                try:
                    mes = int(var.replace('mes_', ''))
                    if 'mes' in df.columns:
                        factor_total *= np.where(df['mes'] == mes, factor, 1.0)
                except Exception as e:
                    if ConfiguracionSistema.MODO_DEBUG:
                        print(f"      ⚠️ _aplicar_factores: no pudo parsear variable '{var}': {e}")

        y_pred = base_promedio * factor_total
        return y_pred

    def crear_modelo_compuesto_optimo(self, modelos, resultados_evaluacion, df_hora_test, df_dia_test):
        """
        Crea modelo compuesto que usa:
        - Mejor predictor de DÍA para el total
        - Mejor distribuidor para VENTANAS/HORAS
        """
        
        print(f"\n{'='*60}")
        print("[MODELO] COMPUESTO ÓPTIMO")
        print(f"{'='*60}")
        
        try:
            mejor_dia = min(resultados_evaluacion, key=lambda x: x['mape_dia'])
            
            candidatos_ventana = [r for r in resultados_evaluacion if r['mape_ventana'] < 900]
            
            if not candidatos_ventana:
                print("   ⚠️ Sin candidatos válidos para ventanas")
                return None
            
            mejor_ventana = min(candidatos_ventana, key=lambda x: x['mape_ventana'])
            
            print(f"\n   Mejor predictor DÍA:     {mejor_dia['nombre']} (MAPE: {mejor_dia['mape_dia']:.2f}%)")
            print(f"   Mejor distribuidor VENT: {mejor_ventana['nombre']} (MAPE: {mejor_ventana['mape_ventana']:.2f}%)")
            
            # 🆕 BUSCAR OBJETO MODELO DEL MEJOR_DIA
            modelo_dia_obj = next((m for m in modelos if m['nombre'] == mejor_dia['nombre']), None)
            modelo_ventana_obj = next((m for m in modelos if m['nombre'] == mejor_ventana['nombre']), None)
            
            if mejor_dia['nombre'] == mejor_ventana['nombre']:
                print(f"\n   ✅ Mismo modelo es óptimo para ambos")
                return {
                    'nombre': f"Compuesto-{mejor_dia['nombre']}",
                    'modelo': modelo_dia_obj.get('modelo') if modelo_dia_obj else None,  # 🆕 AGREGAR
                    'modelo_dia': mejor_dia['nombre'],
                    'modelo_ventana': mejor_ventana['nombre'],
                    'mape_dia': mejor_dia['mape_dia'],
                    'mape_ventana': mejor_ventana['mape_ventana'],
                    'mape_rush': mejor_ventana['mape_rush'],
                    'mape_bottom': mejor_ventana['mape_bottom'],
                    'mape_hora': mejor_ventana['mape_hora'],
                    'r2_test': mejor_dia['r2_test'],
                    'df_comparacion': mejor_ventana.get('df_comparacion')
                }
            
            print(f"\n   🔀 Creando modelo compuesto híbrido...")
            
            if not modelo_dia_obj or 'y_pred_test' not in modelo_dia_obj:
                print("   ⚠️ Modelo día no tiene predicciones")
                return None
            
            if 'df_comparacion' not in mejor_ventana or mejor_ventana['df_comparacion'] is None:
                print("   ⚠️ Modelo ventana no tiene df_comparacion")
                return None
            
            df_comp_ventana = mejor_ventana['df_comparacion'].copy()
            pred_dia_original = modelo_dia_obj['y_pred_test']
            
            pred_ventana_por_dia = df_comp_ventana.groupby('fecha_promesa')['pedidos_predichos'].sum().reset_index()
            pred_ventana_por_dia.columns = ['fecha_promesa', 'pred_ventana_sum']
            
            fechas_test = df_dia_test['fecha_promesa'].values
            df_ajuste = pd.DataFrame({
                'fecha_promesa': fechas_test,
                'pred_dia_optimo': pred_dia_original
            })
            
            df_ajuste = df_ajuste.merge(pred_ventana_por_dia, on='fecha_promesa', how='left')
            df_ajuste['pred_ventana_sum'] = df_ajuste['pred_ventana_sum'].fillna(df_ajuste['pred_dia_optimo'])
            df_ajuste['factor_ajuste'] = df_ajuste['pred_dia_optimo'] / (df_ajuste['pred_ventana_sum'] + 0.0001)
            
            df_comp_ajustado = df_comp_ventana.merge(
                df_ajuste[['fecha_promesa', 'factor_ajuste']], 
                on='fecha_promesa', 
                how='left'
            )
            df_comp_ajustado['factor_ajuste'] = df_comp_ajustado['factor_ajuste'].fillna(1.0)
            df_comp_ajustado['pedidos_predichos'] = df_comp_ajustado['pedidos_predichos'] * df_comp_ajustado['factor_ajuste']
            
            mape_dia_comp = self.sistema_metricas.calcular_mape_por_dia(df_comp_ajustado)
            mape_vent_comp = self.sistema_metricas.calcular_mape_por_ventana(df_comp_ajustado)
            mape_rush_comp, mape_bottom_comp, _ = self.sistema_metricas.calcular_mape_por_ventana_separado(df_comp_ajustado)
            mape_hora_comp = self.sistema_metricas.calcular_mape_por_hora(df_comp_ajustado)
            
            real_por_dia = df_comp_ajustado.groupby('fecha_promesa')['orden'].sum().values
            pred_por_dia_comp = df_comp_ajustado.groupby('fecha_promesa')['pedidos_predichos'].sum().values
            r2_comp = r2_score(real_por_dia, pred_por_dia_comp)
            
            print(f"\n   Métricas del Compuesto:")
            print(f"      MAPE Día:     {mape_dia_comp:.2f}%")
            print(f"      MAPE Ventana: {mape_vent_comp:.2f}%")
            print(f"      MAPE Rush:    {f'{mape_rush_comp:.2f}%' if mape_rush_comp is not None else 'N/A'}")
            print(f"      MAPE Bottom:  {f'{mape_bottom_comp:.2f}%' if mape_bottom_comp is not None else 'N/A'}")
            print(f"      MAPE Hora:    {f'{mape_hora_comp:.2f}%' if mape_hora_comp is not None else 'N/A'}")
            print(f"      R2:           {r2_comp:.3f}")
            
            return {
                'nombre': f"Compuesto-{mejor_dia['nombre'][:10]}+{mejor_ventana['nombre'][:10]}",
                'modelo': modelo_dia_obj.get('modelo') if modelo_dia_obj else None,  # 🆕 AGREGAR
                'modelo_dia_obj': modelo_dia_obj,  # 🆕 GUARDAR OBJETO COMPLETO DIA
                'modelo_ventana_obj': modelo_ventana_obj,  # 🆕 GUARDAR OBJETO COMPLETO VENTANA
                'modelo_dia': mejor_dia['nombre'],
                'modelo_ventana': mejor_ventana['nombre'],
                'mape_dia': mape_dia_comp,
                'mape_ventana': mape_vent_comp,
                'mape_rush': mape_rush_comp,
                'mape_bottom': mape_bottom_comp,
                'mape_hora': mape_hora_comp,
                'r2_test': r2_comp,
                'df_comparacion': df_comp_ajustado
            }
            
        except Exception as e:
            print(f"   ❌ Error: {e}")
            import traceback
            traceback.print_exc()
            return None
    
    # ============================================================
    # DISTRIBUCIÓN EN VENTANAS Y HORAS
    # ============================================================
    
    def _calcular_ratios_ponderados_ventanas(self, df_hora, fechas_usar, pesos):
        """
        Helper: calcula ratios de ventana ponderados por recencia para un conjunto
        de fechas. pesos es un dict {fecha: peso}. Retorna {ventana_id: ratio} o None.
        """
        ratios_ponderados = {v: 0.0 for v in self.ventanas.keys()}
        peso_total = 0.0

        for fecha in fechas_usar:
            peso = pesos.get(fecha, 1.0)
            df_dia = df_hora[df_hora['fecha_promesa'] == fecha]
            total_dia = df_dia['orden'].sum()
            if total_dia <= 0:
                continue
            ventanas_dia = df_dia.groupby('ventana_id')['orden'].sum()
            for vent_id in self.ventanas.keys():
                ratio_dia = ventanas_dia.get(vent_id, 0) / total_dia
                ratios_ponderados[vent_id] += peso * ratio_dia
            peso_total += peso

        if peso_total == 0:
            return None

        ratios_norm = {v: ratios_ponderados[v] / peso_total
                    for v in self.ventanas.keys()}
        total_r = sum(ratios_norm.values())
        if total_r > 0:
            ratios_norm = {v: r / total_r for v, r in ratios_norm.items()}
        else:
            n = len(self.ventanas)
            ratios_norm = {v: 1.0 / n for v in self.ventanas.keys()}

        return ratios_norm


    def _calcular_ratios_ponderados_horas(self, df_hora, horas_ventana,
                                        ventana_id, fechas_usar, pesos):
        """
        Helper: calcula ratios de hora dentro de ventana ponderados por recencia.
        pesos es un dict {fecha: peso}. Retorna {hora: ratio} o None.
        """
        ratios_ponderados = {h: 0.0 for h in horas_ventana}
        peso_total = 0.0

        for fecha in fechas_usar:
            peso = pesos.get(fecha, 1.0)
            df_dia = df_hora[
                (df_hora['fecha_promesa'] == fecha) &
                (df_hora['ventana_id'] == ventana_id)
            ]
            total_vent = df_dia['orden'].sum()
            if total_vent <= 0:
                continue
            for hora in horas_ventana:
                ped = df_dia[df_dia['hora_dia'] == hora]['orden'].sum()
                ratios_ponderados[hora] += peso * (ped / total_vent)
            peso_total += peso

        if peso_total == 0:
            return None

        ratios_norm = {h: ratios_ponderados[h] / peso_total
                    for h in horas_ventana}
        total_r = sum(ratios_norm.values())
        if total_r > 0:
            ratios_norm = {h: r / total_r for h, r in ratios_norm.items()}
        else:
            n = len(horas_ventana)
            ratios_norm = {h: 1.0 / n for h in horas_ventana}

        return ratios_norm


    def _preparar_contexto_festivo(self, df_hora_ref):
        """
        Calcula fechas_contaminadas y festivos_por_tipo desde df_hora_ref.

        CONTAMINACIÓN selectiva por ciudad:
        - festivo_nacional: contamina siempre (aplica a todas las ciudades)
        - festivo_aqp: solo contamina si self.ciudad_actual contiene 'arequipa'
        - festivo_cusco: solo contamina si self.ciudad_actual contiene 'cusco'

        El efecto de los festivos regionales se preserva intacto para las
        tiendas de su ciudad. Para tiendas de otras ciudades, esos días se
        tratan como normales en el pool de días similares.

        FESTIVOS PARA DISTRIBUCIÓN: festivos_por_tipo registra todas las
        ocurrencias de todos los tipos de festivo, independiente de la ciudad.
        La aplicación correcta ya ocurre upstream (los multiplicadores de festivo
        solo se calculan si el festivo aparece en los parámetros del día futuro,
        que ya vienen filtrados por ciudad desde Google Sheets).
        """
        ciudad = str(getattr(self, 'ciudad_actual', '') or '').lower().strip()
        es_ciudad_aqp   = 'arequipa' in ciudad
        es_ciudad_cusco = 'cusco'    in ciudad

        # Columnas que contaminan según ciudad de la tienda actual
        cols_contaminantes = {'festivo_nacional'}
        if es_ciudad_aqp:
            cols_contaminantes.add('festivo_aqp')
        if es_ciudad_cusco:
            cols_contaminantes.add('festivo_cusco')

        fechas_contaminadas = set()
        festivos_por_tipo   = {}

        cols_festivo_val = [c for c in df_hora_ref.columns if c.startswith('festivo_')]
        df_fechas = df_hora_ref.groupby('fecha_promesa').first().reset_index()

        for _, frow in df_fechas.iterrows():
            fecha = frow['fecha_promesa']
            es_contaminada = False

            for col in cols_festivo_val:
                val = frow.get(col, 'ninguno')
                if pd.notna(val) and str(val).strip() not in ('ninguno', '0', '', 'nan'):
                    # Registrar en festivos_por_tipo (para todas las ciudades)
                    dia_mes = f"{fecha.day:02d}-{fecha.month:02d}"
                    key = (col, dia_mes)
                    festivos_por_tipo.setdefault(key, [])
                    festivos_por_tipo[key].append(fecha)

                    # Contaminar solo si aplica a esta ciudad
                    if col in cols_contaminantes:
                        es_contaminada = True

            # pre/post festivo via flags — solo si la columna base contamina
            if not es_contaminada:
                for flag in ('es_festivo', 'pre_festivo', 'post_festivo'):
                    if flag in frow.index and frow[flag] == 1:
                        # Estos flags derivan de festivo_nacional únicamente
                        # (ver crear_features_dias_especiales), así que siempre contaminan
                        es_contaminada = True
                        break

            if es_contaminada:
                fechas_contaminadas.add(fecha)

        for key in festivos_por_tipo:
            festivos_por_tipo[key] = sorted(festivos_por_tipo[key])

        # Días Cyber: contaminan el pool de días normales (su perfil horario es
        # distinto) y se guardan aparte para usarlos como referencia de un Cyber futuro.
        fechas_cyber = set()
        if COLUMNA_ES_CYBER in df_fechas.columns:
            _ec = pd.to_numeric(df_fechas[COLUMNA_ES_CYBER], errors='coerce').fillna(0).astype(int)
            fechas_cyber = set(df_fechas.loc[_ec == 1, 'fecha_promesa'])
        self._fechas_cyber_ref = sorted(fechas_cyber)
        # Black week histórica: perfil horario propio para la Black week futura
        self._fechas_black_ref = sorted(f for f in fechas_cyber if _offset_black(f, fechas_cyber) is not None)
        fechas_contaminadas |= fechas_cyber

        return fechas_contaminadas, festivos_por_tipo

    def _pesos_recencia(self, fechas_ordenadas, n_total, n_recent, peso_reciente):
        """
        Asigna pesos a una lista de fechas ordenadas cronológicamente.
        Las n_recent más recientes reciben peso_reciente; el resto recibe 1.0.
        Toma las últimas n_total fechas como pool.
        """
        pool = fechas_ordenadas[-n_total:]
        pesos = {}
        for j, fecha in enumerate(reversed(pool)):
            pesos[fecha] = peso_reciente if j < n_recent else 1.0
        return pesos


    def distribuir_en_ventanas_similares(self, df_hora, df_pred_dia, top_features):
        """
        Distribución en ventanas usando días similares ponderados por recencia.

        v13.5:
        - Ventanas operativas (marca+ciudad, últimos 30 días) calculadas al inicio.
        - Los ratios obtenidos de días similares se filtran: ventanas no operativas
          reciben 0 y sus pedidos se redistribuyen proporcionalmente entre las operativas.
        - Aplica tanto en el flujo principal como en todos los fallbacks.
        """
        N_TOTAL       = 8
        N_RECENT      = 4
        PESO_RECIENTE = 2.0
        MIN_POOL      = 3

        dias_es = {
            'Monday': 'lunes', 'Tuesday': 'martes', 'Wednesday': 'miercoles',
            'Thursday': 'jueves', 'Friday': 'viernes',
            'Saturday': 'sabado', 'Sunday': 'domingo'
        }

        # Calcular ventanas operativas UNA SOLA VEZ (marca+ciudad, últimos 30 días)
        ventanas_operativas = self.detectar_ventanas_operativas()

        def filtrar_y_renormalizar_ventanas(ratios):
            """Aplica máscara de ventanas operativas y renormaliza."""
            ratios_filtrados = {
                v: (r if v in ventanas_operativas else 0.0)
                for v, r in ratios.items()
            }
            total = sum(ratios_filtrados.values())
            if total > 0:
                return {v: r / total for v, r in ratios_filtrados.items()}
            # Caso extremo: ninguna ventana del ratio coincide con las operativas
            # → distribuir igualmente entre operativas
            return {v: (1.0 / len(ventanas_operativas) if v in ventanas_operativas else 0.0)
                    for v in ratios}

        # Fuente de referencia: siempre el histórico completo
        df_ref = (self.df_hora_historico
                  if hasattr(self, 'df_hora_historico') and self.df_hora_historico is not None
                  else df_hora)

        cols_req = {'dia_semana', 'ventana_id', 'hora_dia', 'orden', 'fecha_promesa'}
        if not cols_req.issubset(set(df_ref.columns)):
            preds_vent = []
            for _, row in df_pred_dia.iterrows():
                fecha       = row['fecha_promesa']
                pedidos_dia = row['pedidos_predichos_dia']
                contexto    = {c: row[c] for c in row.index
                               if c not in ('fecha_promesa', 'pedidos_predichos_dia')}
                for vent_id in self.ventanas.keys():
                    entrada = {
                        'fecha_promesa': fecha, 'ventana_id': vent_id,
                        'pedidos_predichos_ventana': (
                            pedidos_dia / len(ventanas_operativas)
                            if vent_id in ventanas_operativas else 0),
                        'nivel_fallback': 'Sin columnas', 'n_dias_similares': 0
                    }
                    entrada.update(contexto)
                    preds_vent.append(entrada)
            return pd.DataFrame(preds_vent)

        # Precalcular contexto festivo desde histórico completo
        fechas_contaminadas, festivos_por_tipo = self._preparar_contexto_festivo(df_ref)

        df_ref_c = df_ref.copy()
        df_ref_c['dia_semana_c'] = _normalizar_dia_semana_serie(df_ref_c['dia_semana'])

        cols_festivo_pred = [c for c in df_pred_dia.columns if c.startswith('festivo_')]
        cols_contexto     = [c for c in df_pred_dia.columns
                             if c not in ('fecha_promesa', 'pedidos_predichos_dia')]

        preds_vent = []
        fallback_counts = {
            'Cyber histórico': 0,
            'Festivo histórico': 0, 'Festivo→normal': 0,
            'Normal ponderado': 0, 'Normal sin filtro': 0, 'Ventanas operativas': 0
        }
        fechas_cyber_ref = getattr(self, '_fechas_cyber_ref', []) or []
        fechas_black_ref = getattr(self, '_fechas_black_ref', []) or []
        _cy_pred = set()
        if COLUMNA_ES_CYBER in df_pred_dia.columns:
            _cy_pred = {pd.Timestamp(f).normalize() for f in df_pred_dia.loc[
                pd.to_numeric(df_pred_dia[COLUMNA_ES_CYBER], errors='coerce').fillna(0).astype(int) == 1, 'fecha_promesa']}

        for _, row in df_pred_dia.iterrows():
            fecha       = row['fecha_promesa']
            pedidos_dia = row['pedidos_predichos_dia']
            contexto    = {c: row[c] for c in cols_contexto if c in row.index}

            # Resolver dia_semana
            dia_semana = None
            if 'dia_semana' in row.index and pd.notna(row['dia_semana']):
                dia_semana = _normalizar_dia_semana(row['dia_semana'])
            elif hasattr(fecha, 'strftime'):
                dia_semana = dias_es.get(fecha.strftime('%A'),
                                         fecha.strftime('%A').lower())

            # Detectar tipo festivo
            es_festivo_pred = False
            key_festivo     = None
            for col in cols_festivo_pred:
                val = row.get(col, 'ninguno')
                if pd.notna(val) and str(val).strip() not in ('ninguno', '0', '', 'nan'):
                    dia_mes     = f"{fecha.day:02d}-{fecha.month:02d}"
                    key_festivo = (col, dia_mes)
                    es_festivo_pred = True
                    break

            # --- CALCULAR RATIOS ---
            ratios   = None
            nivel    = 'Ventanas operativas'
            n_usados = 0

            # Día Cyber futuro → perfil de ventanas de los días Cyber históricos
            # (Black week → solo los días de la Black week histórica, si hay)
            _es_bw = _offset_black(fecha, _cy_pred) is not None
            _ref_c = fechas_black_ref if (_es_bw and len(fechas_black_ref) >= 1) else fechas_cyber_ref
            if (_es_fila_cyber(row) or _es_bw) and len(_ref_c) >= 1:
                pesos_c = self._pesos_recencia(_ref_c, N_TOTAL, N_RECENT, PESO_RECIENTE)
                ratios = self._calcular_ratios_ponderados_ventanas(
                    df_ref_c, list(pesos_c.keys()), pesos_c)
                if ratios:
                    nivel    = 'Cyber histórico'
                    n_usados = len(pesos_c)
                    fallback_counts['Cyber histórico'] += 1

            if ratios is None and es_festivo_pred and key_festivo in festivos_por_tipo:
                fechas_fest = festivos_por_tipo[key_festivo]
                pesos_fest  = {f: 1.0 for f in fechas_fest}
                ratios = self._calcular_ratios_ponderados_ventanas(
                    df_ref_c, fechas_fest, pesos_fest)
                if ratios:
                    nivel    = 'Festivo histórico'
                    n_usados = len(fechas_fest)
                    fallback_counts['Festivo histórico'] += 1

            if ratios is None and dia_semana:
                df_pool     = df_ref_c[
                    (~df_ref_c['fecha_promesa'].isin(fechas_contaminadas)) &
                    (df_ref_c['dia_semana_c'] == dia_semana)
                ]
                fechas_pool = sorted(df_pool['fecha_promesa'].unique())
                if len(fechas_pool) >= MIN_POOL:
                    pesos  = self._pesos_recencia(fechas_pool, N_TOTAL, N_RECENT, PESO_RECIENTE)
                    ratios = self._calcular_ratios_ponderados_ventanas(
                        df_ref_c, list(pesos.keys()), pesos)
                    if ratios:
                        nivel    = 'Festivo→normal' if es_festivo_pred else 'Normal ponderado'
                        n_usados = len(pesos)
                        fallback_counts[nivel] += 1

            if ratios is None and dia_semana:
                df_pool_all     = df_ref_c[df_ref_c['dia_semana_c'] == dia_semana]
                fechas_pool_all = sorted(df_pool_all['fecha_promesa'].unique())
                if len(fechas_pool_all) >= 1:
                    pesos  = self._pesos_recencia(
                        fechas_pool_all, N_TOTAL, N_RECENT, PESO_RECIENTE)
                    ratios = self._calcular_ratios_ponderados_ventanas(
                        df_ref_c, list(pesos.keys()), pesos)
                    if ratios:
                        nivel    = 'Normal sin filtro'
                        n_usados = len(pesos)
                        fallback_counts['Normal sin filtro'] += 1

            # Aplicar ratios + filtro de ventanas operativas
            if ratios:
                ratios = filtrar_y_renormalizar_ventanas(ratios)
                for vent_id in self.ventanas.keys():
                    entrada = {
                        'fecha_promesa': fecha, 'ventana_id': vent_id,
                        'pedidos_predichos_ventana': pedidos_dia * ratios.get(vent_id, 0),
                        'nivel_fallback': nivel,
                        'n_dias_similares': n_usados
                    }
                    entrada.update(contexto)
                    preds_vent.append(entrada)
            else:
                fallback_counts['Ventanas operativas'] += 1
                for vent_id in self.ventanas.keys():
                    entrada = {
                        'fecha_promesa': fecha, 'ventana_id': vent_id,
                        'pedidos_predichos_ventana': (
                            pedidos_dia / len(ventanas_operativas)
                            if vent_id in ventanas_operativas else 0),
                        'nivel_fallback': 'Ventanas operativas',
                        'n_dias_similares': 0
                    }
                    entrada.update(contexto)
                    preds_vent.append(entrada)

        print(f"\n   Estadísticas de Fallback (ventanas):")
        for nivel, count in fallback_counts.items():
            if count > 0:
                n_dias = len(df_pred_dia)
                print(f"      {nivel}: {count} días ({count/max(n_dias,1)*100:.1f}%)")

        return pd.DataFrame(preds_vent)


    def distribuir_en_horas_similares(self, df_hora, df_pred_vent, top_features):
        """
        Distribución en horas usando días similares ponderados por recencia.

        v13.5:
        - Horas operativas (marca+ciudad, últimos 30 días) calculadas al inicio por ventana.
        - Los ratios obtenidos de días similares se filtran: horas no operativas reciben 0
          y los ratios restantes se renormalizan para conservar el total de la ventana.
        - Aplica tanto en el flujo principal como en todos los fallbacks.
        - No puede haber pedidos huérfanos: distribuir_en_ventanas_similares ya garantizó
          que ventanas sin horas operativas tienen pedidos_predichos_ventana == 0.
        """
        N_TOTAL       = 8
        N_RECENT      = 4
        PESO_RECIENTE = 2.0
        MIN_POOL      = 3

        dias_es = {
            'Monday': 'lunes', 'Tuesday': 'martes', 'Wednesday': 'miercoles',
            'Thursday': 'jueves', 'Friday': 'viernes',
            'Saturday': 'sabado', 'Sunday': 'domingo'
        }

        # Calcular horas operativas por ventana UNA SOLA VEZ al inicio
        horas_operativas_por_ventana = {
            vent_id: self.detectar_horas_operativas(vent_id)
            for vent_id in self.ventanas.keys()
        }

        def filtrar_y_renormalizar_horas(ratios, vent_id):
            """Aplica máscara de horas operativas y renormaliza dentro de la ventana."""
            horas_op = horas_operativas_por_ventana.get(vent_id, [])
            ratios_filtrados = {h: (r if h in horas_op else 0.0) for h, r in ratios.items()}
            total = sum(ratios_filtrados.values())
            if total > 0:
                return {h: r / total for h, r in ratios_filtrados.items()}
            # Caso extremo: ninguna hora del ratio coincide con las operativas
            # → distribuir igualmente entre las horas operativas de la ventana
            horas_ventana = self.ventanas.get(vent_id, [])
            horas_activas = [h for h in horas_ventana if h in horas_op] or horas_ventana
            return {h: (1.0 / len(horas_activas) if h in horas_activas else 0.0)
                    for h in horas_ventana}

        # Fuente de referencia: siempre el histórico completo
        df_ref = (self.df_hora_historico
                  if hasattr(self, 'df_hora_historico') and self.df_hora_historico is not None
                  else df_hora)

        cols_req = {'dia_semana', 'ventana_id', 'hora_dia', 'orden', 'fecha_promesa'}
        if not cols_req.issubset(set(df_ref.columns)):
            preds_hora = []
            for _, row in df_pred_vent.iterrows():
                fecha         = row['fecha_promesa']
                vent_id       = row['ventana_id']
                pedidos_vent  = row['pedidos_predichos_ventana']
                horas_ventana = self.ventanas.get(vent_id, [])
                horas_op      = horas_operativas_por_ventana.get(vent_id, horas_ventana)
                horas_activas = [h for h in horas_ventana if h in horas_op] or horas_ventana
                for hora in horas_ventana:
                    preds_hora.append({
                        'fecha_promesa': fecha, 'hora_dia': hora,
                        'ventana_id': vent_id,
                        'pedidos_predichos': (pedidos_vent / len(horas_activas)
                                              if hora in horas_activas else 0)
                    })
            return pd.DataFrame(preds_hora)

        # Precalcular contexto festivo desde histórico completo
        fechas_contaminadas, festivos_por_tipo = self._preparar_contexto_festivo(df_ref)

        df_ref_c = df_ref.copy()
        df_ref_c['dia_semana_c'] = _normalizar_dia_semana_serie(df_ref_c['dia_semana'])

        cols_festivo_pred = [c for c in df_pred_vent.columns if c.startswith('festivo_')]
        fechas_cyber_ref  = getattr(self, '_fechas_cyber_ref', []) or []
        fechas_black_ref  = getattr(self, '_fechas_black_ref', []) or []
        _cy_pred = set()
        if COLUMNA_ES_CYBER in df_pred_vent.columns:
            _cy_pred = {pd.Timestamp(f).normalize() for f in df_pred_vent.loc[
                pd.to_numeric(df_pred_vent[COLUMNA_ES_CYBER], errors='coerce').fillna(0).astype(int) == 1, 'fecha_promesa']}

        preds_hora = []

        for _, row in df_pred_vent.iterrows():
            fecha         = row['fecha_promesa']
            vent_id       = row['ventana_id']
            pedidos_vent  = row['pedidos_predichos_ventana']
            horas_ventana = self.ventanas.get(vent_id, [])
            n_horas       = len(horas_ventana)

            if n_horas == 0:
                continue

            if pedidos_vent == 0:
                for hora in horas_ventana:
                    preds_hora.append({
                        'fecha_promesa': fecha, 'hora_dia': hora,
                        'ventana_id': vent_id, 'pedidos_predichos': 0
                    })
                continue

            dia_semana = None
            if 'dia_semana' in row.index and pd.notna(row['dia_semana']):
                dia_semana = _normalizar_dia_semana(row['dia_semana'])
            elif hasattr(fecha, 'strftime'):
                dia_semana = dias_es.get(fecha.strftime('%A'),
                                         fecha.strftime('%A').lower())

            es_festivo_pred = False
            key_festivo     = None
            for col in cols_festivo_pred:
                val = row.get(col, 'ninguno')
                if pd.notna(val) and str(val).strip() not in ('ninguno', '0', '', 'nan'):
                    dia_mes     = f"{fecha.day:02d}-{fecha.month:02d}"
                    key_festivo = (col, dia_mes)
                    es_festivo_pred = True
                    break

            ratios = None

            # Día Cyber futuro → perfil horario de los días Cyber históricos
            # (Black week → solo los días de la Black week histórica, si hay)
            _es_bw = _offset_black(fecha, _cy_pred) is not None
            _ref_c = fechas_black_ref if (_es_bw and len(fechas_black_ref) >= 1) else fechas_cyber_ref
            if (_es_fila_cyber(row) or _es_bw) and len(_ref_c) >= 1:
                pesos_c = self._pesos_recencia(_ref_c, N_TOTAL, N_RECENT, PESO_RECIENTE)
                ratios = self._calcular_ratios_ponderados_horas(
                    df_ref_c, horas_ventana, vent_id, list(pesos_c.keys()), pesos_c)

            if ratios is None and es_festivo_pred and key_festivo in festivos_por_tipo:
                fechas_fest = festivos_por_tipo[key_festivo]
                pesos_fest  = {f: 1.0 for f in fechas_fest}
                ratios = self._calcular_ratios_ponderados_horas(
                    df_ref_c, horas_ventana, vent_id, fechas_fest, pesos_fest)

            if ratios is None and dia_semana:
                df_pool     = df_ref_c[
                    (~df_ref_c['fecha_promesa'].isin(fechas_contaminadas)) &
                    (df_ref_c['dia_semana_c'] == dia_semana)
                ]
                fechas_pool = sorted(df_pool['fecha_promesa'].unique())
                if len(fechas_pool) >= MIN_POOL:
                    pesos  = self._pesos_recencia(fechas_pool, N_TOTAL, N_RECENT, PESO_RECIENTE)
                    ratios = self._calcular_ratios_ponderados_horas(
                        df_ref_c, horas_ventana, vent_id, list(pesos.keys()), pesos)

            if ratios is None and dia_semana:
                df_pool_all     = df_ref_c[df_ref_c['dia_semana_c'] == dia_semana]
                fechas_pool_all = sorted(df_pool_all['fecha_promesa'].unique())
                if len(fechas_pool_all) >= 1:
                    pesos  = self._pesos_recencia(
                        fechas_pool_all, N_TOTAL, N_RECENT, PESO_RECIENTE)
                    ratios = self._calcular_ratios_ponderados_horas(
                        df_ref_c, horas_ventana, vent_id, list(pesos.keys()), pesos)

            if ratios:
                # Filtrar por horas operativas y renormalizar
                ratios = filtrar_y_renormalizar_horas(ratios, vent_id)
                for hora in horas_ventana:
                    preds_hora.append({
                        'fecha_promesa': fecha, 'hora_dia': hora,
                        'ventana_id': vent_id,
                        'pedidos_predichos': pedidos_vent * ratios.get(hora, 0)
                    })
            else:
                horas_op      = horas_operativas_por_ventana.get(vent_id, horas_ventana)
                horas_activas = [h for h in horas_ventana if h in horas_op] or horas_ventana
                for hora in horas_ventana:
                    preds_hora.append({
                        'fecha_promesa': fecha, 'hora_dia': hora,
                        'ventana_id': vent_id,
                        'pedidos_predichos': (pedidos_vent / len(horas_activas)
                                              if hora in horas_activas else 0)
                    })

        return pd.DataFrame(preds_hora)

    def calcular_factor_ajuste_estacional(self, mes_objetivo, anio_objetivo, df_dia_historico):
        """
        Calcula factor de ajuste entre mes actual y mes anterior.
        
        Retorna:
            factor: float (ej: 0.65 significa mes_objetivo es 65% del mes_anterior)
            confianza: str ('datos_actuales' o 'historico')
            detalle: str (descripción del cálculo)
        """
        
        print(f"\n{'='*60}")
        print("CALCULANDO FACTOR AJUSTE ESTACIONAL")
        print(f"{'='*60}")
        
        # Determinar mes anterior
        if mes_objetivo == 1:
            mes_anterior = 12
            anio_anterior = anio_objetivo - 1
        else:
            mes_anterior = mes_objetivo - 1
            anio_anterior = anio_objetivo
        
        print(f"   Mes objetivo: {mes_objetivo}/{anio_objetivo}")
        print(f"   Mes anterior: {mes_anterior}/{anio_anterior}")
        
        # ============================================================
        # ESCENARIO 2: Tengo datos del mes actual (>7 días)
        # ============================================================
        datos_mes_actual = df_dia_historico[
            (df_dia_historico['fecha_promesa'].dt.month == mes_objetivo) &
            (df_dia_historico['fecha_promesa'].dt.year == anio_objetivo)
        ].copy()
        
        print(f"   Días disponibles del mes actual: {len(datos_mes_actual)}")
        
        if len(datos_mes_actual) >= 7:
            factor, detalle = self._calcular_ratio_periodos_equivalentes(
                datos_mes_actual, 
                mes_anterior, 
                anio_anterior, 
                df_dia_historico
            )
            print(f"   ✅ Factor calculado con datos actuales: {factor:.3f}")
            print(f"   {detalle}")
            return factor, 'datos_actuales', detalle
        
        # ============================================================
        # ESCENARIO 1: Sin datos del mes actual (usar histórico)
        # ============================================================
        factor, detalle = self._calcular_ratio_historico(
            mes_objetivo, 
            mes_anterior, 
            df_dia_historico
        )
        print(f"   ✅ Factor calculado con histórico: {factor:.3f}")
        print(f"   {detalle}")
        return factor, 'historico', detalle


    def _calcular_ratio_periodos_equivalentes(self, datos_mes_actual, mes_anterior, anio_anterior, df_dia_historico):
        """
        Compara períodos equivalentes normalizados.
        Ej: Primeros 19 días de Ene26 vs primeros 19 días equivalentes de Dic25
        """
        
        # Filtrar días normales del mes actual (sin feriados ni post-pago)
        datos_normales = datos_mes_actual[
            (datos_mes_actual['festivo_nacional'] == 'ninguno') &
            (datos_mes_actual['post_pago_inmediato'] == 0)
        ].copy()
        
        if len(datos_normales) < 3:
            # Si muy pocos días normales, usar todos
            datos_normales = datos_mes_actual.copy()
        
        # Datos del mes anterior
        datos_mes_anterior = df_dia_historico[
            (df_dia_historico['fecha_promesa'].dt.month == mes_anterior) &
            (df_dia_historico['fecha_promesa'].dt.year == anio_anterior)
        ].copy()
        
        if len(datos_mes_anterior) == 0:
            return 1.0, "Sin datos del mes anterior"
        
        # Filtrar días normales del mes anterior
        datos_ant_normales = datos_mes_anterior[
            (datos_mes_anterior['festivo_nacional'] == 'ninguno') &
            (datos_mes_anterior['post_pago_inmediato'] == 0)
        ].copy()
        
        if len(datos_ant_normales) < 3:
            datos_ant_normales = datos_mes_anterior.copy()
        
        # Calcular promedio por día de semana en cada mes
        promedio_actual = datos_normales.groupby('dia_semana')['orden'].mean()
        promedio_anterior = datos_ant_normales.groupby('dia_semana')['orden'].mean()
        
        # Contar composición del mes actual
        composicion_actual = datos_normales.groupby('dia_semana').size()
        
        # Calcular ratio ponderado
        ratios_por_dia = []
        pesos = []
        
        for dia_semana in composicion_actual.index:
            if dia_semana in promedio_anterior.index and promedio_anterior[dia_semana] > 0:
                ratio = promedio_actual[dia_semana] / promedio_anterior[dia_semana]
                peso = composicion_actual[dia_semana]
                ratios_por_dia.append(ratio)
                pesos.append(peso)
        
        if len(ratios_por_dia) == 0:
            return 1.0, "Sin días comparables"
        
        # Promedio ponderado
        factor = np.average(ratios_por_dia, weights=pesos)
        
        detalle = f"Basado en {len(datos_normales)} días normales vs {len(datos_ant_normales)} días mes anterior"
        
        return factor, detalle


    def _calcular_ratio_historico(self, mes_objetivo, mes_anterior, df_dia_historico):
        """
        Calcula ratio histórico entre meses consecutivos.
        Ej: Ene25/Dic24
        """
        
        ratios_historicos = []
        detalles_anios = []
        
        # Obtener años disponibles
        anios_disponibles = sorted(df_dia_historico['fecha_promesa'].dt.year.unique())
        
        for anio in anios_disponibles:
            if mes_objetivo == 1:
                anio_mes_objetivo = anio
                anio_mes_anterior = anio - 1
            else:
                anio_mes_objetivo = anio
                anio_mes_anterior = anio
            
            # Datos del mes objetivo (días normales)
            datos_objetivo = df_dia_historico[
                (df_dia_historico['fecha_promesa'].dt.month == mes_objetivo) &
                (df_dia_historico['fecha_promesa'].dt.year == anio_mes_objetivo) &
                (df_dia_historico['festivo_nacional'] == 'ninguno') &
                (df_dia_historico['post_pago_inmediato'] == 0)
            ]
            
            # Datos del mes anterior (días normales)
            datos_anterior = df_dia_historico[
                (df_dia_historico['fecha_promesa'].dt.month == mes_anterior) &
                (df_dia_historico['fecha_promesa'].dt.year == anio_mes_anterior) &
                (df_dia_historico['festivo_nacional'] == 'ninguno') &
                (df_dia_historico['post_pago_inmediato'] == 0)
            ]
            
            if len(datos_objetivo) >= 5 and len(datos_anterior) >= 5:
                promedio_objetivo = datos_objetivo['orden'].mean()
                promedio_anterior = datos_anterior['orden'].mean()
                
                if promedio_anterior > 0:
                    ratio = promedio_objetivo / promedio_anterior
                    ratios_historicos.append(ratio)
                    detalles_anios.append(f"{mes_objetivo}/{anio_mes_objetivo} vs {mes_anterior}/{anio_mes_anterior}: {ratio:.3f}")
        
        if len(ratios_historicos) == 0:
            return 1.0, "Sin histórico disponible para comparar meses"
        
        factor = np.mean(ratios_historicos)
        detalle = f"Basado en {len(ratios_historicos)} año(s): {'; '.join(detalles_anios)}"
        
        return factor, detalle

    def evaluar_modelo_completo_v2(self, modelo_res, df_hora_test, df_dia_test, top_features):
    
        print(f"\n{'='*60}")
        print(f"EVALUANDO: {modelo_res['nombre']}")
        print(f"{'='*60}")
        
        # Caso especial para Híbrido (ya evaluado)
        if modelo_res['nombre'] == 'Híbrido-V13.2':
            print(f"\n   Modelo Híbrido (ya evaluado)")
            print(f"   MAPE Dia:     {modelo_res['mape_dia']:.2f}%")
            print(f"   MAPE Ventana: {modelo_res['mape_ventana']:.2f}%")
            print(f"   MAPE Rush:    {modelo_res['mape_rush']:.2f}%")
            print(f"   MAPE Bottom:  {modelo_res['mape_bottom']:.2f}%")
            print(f"   MAPE Hora:    {modelo_res['mape_hora']:.2f}%")
            
            resultado = {
                'nombre': modelo_res['nombre'],
                'modelo': modelo_res.get('modelo'),
                'mape_dia': modelo_res['mape_dia'],
                'mape_ventana': modelo_res['mape_ventana'],
                'mape_rush': modelo_res['mape_rush'],
                'mape_bottom': modelo_res['mape_bottom'],
                'mape_hora': modelo_res['mape_hora'],
                'r2_test': modelo_res['r2_test'],
                'df_comparacion': modelo_res.get('df_comparacion')
            }
            
            # Propagar claves del Ensemble si existen
            if modelo_res.get('es_ensemble', False):
                resultado['es_ensemble'] = True
                resultado['meta_model'] = modelo_res.get('meta_model')
                resultado['modelos_base_con_modelo'] = modelo_res.get('modelos_base_con_modelo', [])
                resultado['features'] = modelo_res.get('features', [])
                resultado['importancias'] = modelo_res.get('importancias', {})
            
            return resultado
            
            # Propagar claves del Ensemble si es un Ensemble
            if modelo_res.get('es_ensemble', False):
                resultado['es_ensemble'] = True
                resultado['meta_model'] = modelo_res.get('meta_model')
                resultado['modelos_base_con_modelo'] = modelo_res.get('modelos_base_con_modelo', [])
                resultado['features'] = modelo_res.get('features', [])
                resultado['importancias'] = modelo_res.get('importancias', {})
                print(f"   ✅ Propagando estructura Ensemble: {len(resultado['modelos_base_con_modelo'])} modelos base")
            
            return resultado
        
        if 'df_pred_ventanas' in modelo_res:
            print(f"\n   Modelo con prediccion directa de ventanas")
            print(f"   MAPE Dia:     {modelo_res['mape_test']:.2f}%")
            print(f"   MAPE Ventana: {modelo_res.get('mape_ventana', 999):.2f}%")
            
            resultado = {
                'nombre': modelo_res['nombre'],
                'modelo': modelo_res.get('modelo'),
                'mape_dia': modelo_res['mape_test'],
                'mape_ventana': modelo_res.get('mape_ventana', 999),
                'mape_rush': 999,
                'mape_bottom': 999,
                'mape_hora': 999,
                'r2_test': modelo_res['r2_test']
            }
            
            # Propagar claves del Ensemble si existen
            if modelo_res.get('es_ensemble', False):
                resultado['es_ensemble'] = True
                resultado['meta_model'] = modelo_res.get('meta_model')
                resultado['modelos_base_con_modelo'] = modelo_res.get('modelos_base_con_modelo', [])
                resultado['features'] = modelo_res.get('features', [])
                resultado['importancias'] = modelo_res.get('importancias', {})
            
            return resultado
        
        y_pred_dia = modelo_res['y_pred_test']
        y_real_dia = df_dia_test['orden'].values
        
        mape_dia_directo = self.sistema_metricas.calcular_mape(y_real_dia, y_pred_dia)
        
        print(f"\n   MAPE Dia (directo): {mape_dia_directo:.2f}%")
        
        df_pred_dia = df_dia_test[['fecha_promesa', 'dia_semana']].copy()
        
        for col in ['mes', 'dia_del_mes', 'festivo_nacional', 'festivo_aqp', 'festivo_cusco',
                    'dias_distancia_pago', 'post_pago_inmediato', 'dia_pago']:
            if col in df_dia_test.columns:
                df_pred_dia[col] = df_dia_test[col].values
        
        df_pred_dia['pedidos_predichos_dia'] = y_pred_dia
        
        df_pred_vent = self.distribuir_en_ventanas_similares(df_hora_test, df_pred_dia, top_features)
        df_pred_hora = self.distribuir_en_horas_similares(df_hora_test, df_pred_vent, top_features)
        
        if len(df_pred_hora) > 0:
            df_real_hora = df_hora_test[['fecha_promesa', 'hora_dia', 'ventana_id', 'orden']].copy()
            df_real_hora['fecha_promesa'] = pd.to_datetime(df_real_hora['fecha_promesa']).dt.normalize()
            df_pred_hora['fecha_promesa'] = pd.to_datetime(df_pred_hora['fecha_promesa']).dt.normalize()
            
            df_comp = df_real_hora.merge(df_pred_hora[['fecha_promesa', 'hora_dia', 'pedidos_predichos']], 
                                        on=['fecha_promesa', 'hora_dia'], how='left')
            df_comp['pedidos_predichos'] = df_comp['pedidos_predichos'].fillna(0)
            
            if len(df_comp) > 0:
                mape_vent = self.sistema_metricas.calcular_mape_por_ventana(df_comp)
                # 🆕 DEBUG CRÍTICO
                print(f"\n🔍 DEBUG sistema_metricas:")
                print(f"   Tipo: {type(self.sistema_metricas)}")
                print(f"   Es instancia: {hasattr(self.sistema_metricas, '__dict__')}")
                print(f"   Tiene método: {hasattr(self.sistema_metricas, 'calcular_mape_por_ventana_separado')}")

                # Verificar si es clase o instancia
                if isinstance(self.sistema_metricas, type):
                    print(f"   ❌ ERROR: sistema_metricas es una CLASE, no una INSTANCIA")
                    print(f"   Reinicializando...")
                    self.sistema_metricas = SistemaMetricas()
                else:
                    print(f"   ✅ OK: sistema_metricas es una instancia")

                mape_rush, mape_bottom, _ = self.sistema_metricas.calcular_mape_por_ventana_separado(df_comp)
                mape_hora = self.sistema_metricas.calcular_mape_por_hora(df_comp)
            else:
                mape_vent = 999
                mape_rush = 999
                mape_bottom = 999
                mape_hora = 999
        else:
            mape_vent = 999
            mape_rush = 999
            mape_bottom = 999
            mape_hora = 999
            df_comp = None
        
        print(f"\n   MAPE Ventana General:      {self._format_metric(mape_vent)}")
        print(f"   MAPE Rush (V3+V5):         {self._format_metric(mape_rush)}")
        print(f"   MAPE Bottom (V1+V2+V4+V6): {self._format_metric(mape_bottom)}")
        print(f"   MAPE Hora:                 {self._format_metric(mape_hora)}")


        # ============================================================
        # 🆕 PROPAGAR CLAVES DEL ENSEMBLE SI EXISTEN
        # ============================================================
        resultado = {
            'nombre': modelo_res['nombre'],
            'modelo': modelo_res.get('modelo'),
            'mape_dia': mape_dia_directo,
            'mape_ventana': mape_vent,
            'mape_rush': mape_rush,
            'mape_bottom': mape_bottom,
            'mape_hora': mape_hora,
            'r2_test': modelo_res['r2_test'],
            'df_comparacion': df_comp
        }

        # Propagar claves del Ensemble si es un Ensemble
        if modelo_res.get('es_ensemble', False):
            resultado['es_ensemble'] = True
            resultado['meta_model'] = modelo_res.get('meta_model')
            resultado['modelos_base_con_modelo'] = modelo_res.get('modelos_base_con_modelo', [])
            resultado['features'] = modelo_res.get('features', [])
            resultado['importancias'] = modelo_res.get('importancias', {})
            print(f"   ✅ Propagando estructura Ensemble: {len(resultado['modelos_base_con_modelo'])} modelos base")

        return resultado
    # ============================================================
    # EJECUCIÓN DEL SISTEMA COMPLETO
    # ============================================================
    
    def ejecutar_sistema_completo(self, df):

        print(f"\n{'='*70}")
        print("EJECUTANDO SISTEMA COMPLETO V13.2")
        print(f"{'='*70}")
        
        df = self.crear_features_ventanas(df)
        df_dia = self.agregar_a_nivel_dia(df)
        df_dia = self.crear_features_temporales_avanzadas(df_dia)
        
        # Guardar para predicciones futuras
        self.df_hora_historico = df.copy()
        self.df_dia_historico = df_dia.copy()
        
        n_train = int(len(df_dia) * 0.8)
        df_dia_train = df_dia.iloc[:n_train].copy()
        df_dia_test = df_dia.iloc[n_train:].copy()
        
        fechas_train = df_dia_train['fecha_promesa'].unique()
        fechas_test = df_dia_test['fecha_promesa'].unique()
        df_hora_train = df[df['fecha_promesa'].isin(fechas_train)].copy()
        df_hora_test = df[df['fecha_promesa'].isin(fechas_test)].copy()
        
        print(f"\nSplit:")
        print(f"   Train: {len(df_dia_train)} dias ({df_dia_train['fecha_promesa'].min()} a {df_dia_train['fecha_promesa'].max()})")
        print(f"   Test:  {len(df_dia_test)} dias ({df_dia_test['fecha_promesa'].min()} a {df_dia_test['fecha_promesa'].max()})")
        
        # ============================================================
        # PASO 1: ENTRENAR TODOS LOS MODELOS
        # ============================================================
        modelos = []
        
        m1 = self.modelo_lgbm_optimizado(df_dia_train, df_dia_test, "LightGBM-V1")
        if m1: modelos.append(m1)
        
        m2 = self.modelo_lgbm_optimizado(df_dia_train, df_dia_test, "LightGBM-V2")
        if m2: modelos.append(m2)
        
        m3 = self.modelo_random_forest_optimizado(df_dia_train, df_dia_test)
        if m3: modelos.append(m3)
        
        m4 = self.modelo_catboost_optimizado(df_dia_train, df_dia_test)
        if m4: modelos.append(m4)
        
        m5 = self.crear_ensemble_stacking(modelos, df_dia_test)
        if m5: modelos.append(m5)
        
        m6 = self.modelo_ventanas_directo(df_hora_train, df_hora_test, df_dia_train, df_dia_test)
        if m6: modelos.append(m6)
        
        # Modelo Híbrido V13.2
        if m5 and m6:
            m7 = self.crear_modelo_hibrido(df_hora_train, df_hora_test, df_dia_train, df_dia_test, m6, m5)
            if m7: 
                modelos.append(m7)
                print(f"\n✅ Modelo Híbrido V13.2 creado exitosamente")
        
        # ============================================================
        # 🆕 MEJORA #7: DESACTIVAR NORMALIZACIÓN MULTIPLICATIVA
        # ============================================================
        # Razón: Produce R² negativos frecuentemente (6 de 79 casos)
        # Ver categorías con MAPE >40% y R² <0
        
        USAR_NORMALIZACION = False  # Cambiar a True solo si quieres probar
        
        if USAR_NORMALIZACION:
            m8 = self.modelo_normalizacion_multiplicativa(df_dia_train, df_dia_test, df_hora_train, df_hora_test)
            if m8: 
                modelos.append(m8)
                print(f"\n✅ Modelo Normalización Multiplicativa creado")
        else:
            print(f"\n⚠️ Normalización Multiplicativa DESACTIVADA (mejora #7)")
            print(f"   Razón: R² negativos frecuentes en datos reales")

        # Obtener top features del mejor modelo base
        mejor_modelo = m5 if m5 else (m1 if m1 else None)
        top_features = []
        if mejor_modelo and 'importancias' in mejor_modelo:
            importancias_sorted = sorted(mejor_modelo['importancias'].items(), key=lambda x: x[1], reverse=True)
            top_features = [feat for feat, _ in importancias_sorted[:20]]
        
        # ============================================================
        # PASO 2: EVALUAR TODOS LOS MODELOS
        # ============================================================
        print(f"\n{'='*70}")
        print("EVALUACION COMPLETA - 3 NIVELES + RUSH/BOTTOM")
        print(f"{'='*70}")
        
        resultados = []
        df_comparaciones = {}
        
        for modelo in modelos:
            res = self.evaluar_modelo_completo_v2(modelo, df_hora_test, df_dia_test, top_features)
            if res:
                resultados.append(res)
                if 'df_comparacion' in res and res['df_comparacion'] is not None:
                    df_comparaciones[res['nombre']] = res['df_comparacion']
        
        # ============================================================
        # PASO 3: CREAR MODELO COMPUESTO ÓPTIMO
        # ============================================================
        if len(resultados) > 0:
            modelo_compuesto = self.crear_modelo_compuesto_optimo(modelos, resultados, df_hora_test, df_dia_test)
            if modelo_compuesto:
                resultados.append(modelo_compuesto)
                if 'df_comparacion' in modelo_compuesto:
                    df_comparaciones[modelo_compuesto['nombre']] = modelo_compuesto['df_comparacion']
                print(f"\n✅ Modelo Compuesto creado: {modelo_compuesto['nombre']}")
        
        # ============================================================
        # PASO 4: GUARDAR MEJOR MODELO PARA PREDICCIONES FUTURAS
        # ============================================================
        if resultados:
            mejor = self._seleccionar_mejor_modelo(resultados)
            
            # Determinar qué modelo buscar
            nombre_modelo_dia = mejor.get('modelo_dia', mejor['nombre'])
            
            # Buscar el modelo
            modelo_encontrado = next((m for m in modelos if m['nombre'] == nombre_modelo_dia), None)
            
            if modelo_encontrado:
                # Verificar si es Ensemble-Stacking
                if modelo_encontrado.get('es_ensemble', False):
                    # Ensemble tiene estructura especial
                    if modelo_encontrado.get('modelos_base_con_modelo'):
                        print(f"\n   ✅ Usando Ensemble-Stacking para predicciones futuras")
                        print(f"      Modelos base: {[m['nombre'] for m in modelo_encontrado['modelos_base_con_modelo']]}")
                        self.mejor_modelo_obj = modelo_encontrado
                        self.mejor_modelo_features = modelo_encontrado.get('features', [])
                    else:
                        print(f"\n   ⚠️ Ensemble-Stacking sin modelos base válidos")
                        # Buscar alternativa
                        modelos_con_objeto = [m for m in modelos if 'modelo' in m and m['modelo'] is not None]
                        if modelos_con_objeto:
                            modelos_con_objeto.sort(key=lambda x: x.get('mape_test', 999))
                            self.mejor_modelo_obj = modelos_con_objeto[0]
                            self.mejor_modelo_features = self.mejor_modelo_obj.get('features', [])
                            print(f"   ✅ Usando '{self.mejor_modelo_obj['nombre']}' como alternativa")
                
                elif 'modelo' in modelo_encontrado:
                    # Modelo normal con objeto 'modelo'
                    self.mejor_modelo_obj = modelo_encontrado
                    self.mejor_modelo_features = modelo_encontrado.get('features', [])
                    print(f"\n   ✅ Modelo guardado: {self.mejor_modelo_obj['nombre']} con {len(self.mejor_modelo_features)} features")
                
                else:
                    # Buscar alternativa
                    print(f"\n   ⚠️ Modelo '{nombre_modelo_dia}' no tiene objeto 'modelo' guardado")
                    print(f"   Buscando modelo alternativo...")
                    modelos_con_objeto = [m for m in modelos if 'modelo' in m and m['modelo'] is not None]
                    if modelos_con_objeto:
                        modelos_con_objeto.sort(key=lambda x: x.get('mape_test', 999))
                        self.mejor_modelo_obj = modelos_con_objeto[0]
                        self.mejor_modelo_features = self.mejor_modelo_obj.get('features', [])
                        print(f"   ✅ Usando '{self.mejor_modelo_obj['nombre']}' para predicciones futuras")
            else:
                print(f"\n   ⚠️ No se encontró modelo '{nombre_modelo_dia}'")

        return resultados, modelos, top_features
    
    def _seleccionar_mejor_modelo(self, resultados):
        """
        🆕 MEJORA #8: Selección inteligente considerando múltiples métricas
        """
        
        print(f"\n{'='*60}")
        print("SELECCIÓN INTELIGENTE DE MEJOR MODELO")
        print(f"{'='*60}")
        
        if not resultados:
            return None
        
        modelos_validos = [r for r in resultados if r is not None]
        
        if not modelos_validos:
            return None
        
        # ============================================================
        # CRITERIO 1: Eliminar modelos con R² < 0 (peor que baseline)
        # ============================================================
        modelos_r2_positivo = [m for m in modelos_validos if m.get('r2_test', 0) >= 0]
        
        if not modelos_r2_positivo:
            print("   ⚠️ Todos los modelos con R² negativo - usando el menos malo")
            modelos_r2_positivo = modelos_validos
        else:
            n_eliminados = len(modelos_validos) - len(modelos_r2_positivo)
            if n_eliminados > 0:
                print(f"   ✅ Eliminados {n_eliminados} modelos con R² < 0")
            modelos_validos = modelos_r2_positivo
        
        # ============================================================
        # CRITERIO 2: Penalizar modelos sin distribución horaria
        # ============================================================
        for m in modelos_validos:
            if m.get('mape_hora') is None:
                m['penalizacion'] = 1.15  # +15% penalización
                print(f"   ⚠️ {m['nombre']}: Penalizado +15% (sin MAPE hora)")
            else:
                m['penalizacion'] = 1.0
        
        # ============================================================
        # CRITERIO 3: Calcular score compuesto
        # ============================================================
        for m in modelos_validos:
            mape_dia = m.get('mape_dia', m.get('mape_test', 999))
            mape_hora = m.get('mape_hora', mape_dia * 1.5)  # Si no hay, asumir peor
            r2 = m.get('r2_test', 0)
            
            # Score: combinar MAPE día (60%) + MAPE hora (40%)
            score_mape = (mape_dia * 0.6 + mape_hora * 0.4) * m['penalizacion']
            
            # Bonus por buen R² (si R² > 0.7)
            bonus_r2 = max(0, (r2 - 0.7) * 10)
            
            m['score_final'] = score_mape - bonus_r2
            
            # ✅ CORRECTO:
            mape_hora_str = f"{mape_hora:6.2f}" if mape_hora < 900 else "  N/A"
            print(f"   {m['nombre'][:30]:30s}: MAPE_día={mape_dia:5.2f}%, MAPE_hora={mape_hora_str}, R²={r2:5.3f}, Score={m['score_final']:6.2f}")
        
        # ============================================================
        # CRITERIO 4: Preferir modelos "Compuesto-" si están cerca
        # ============================================================
        mejor = min(modelos_validos, key=lambda x: x['score_final'])
        
        # Si hay un modelo Compuesto dentro de 5% del mejor, preferirlo
        modelos_compuestos = [m for m in modelos_validos if m['nombre'].startswith('Compuesto-')]
        
        if modelos_compuestos:
            mejor_compuesto = min(modelos_compuestos, key=lambda x: x['score_final'])
            
            # Si el compuesto está dentro de 5% del mejor
            if mejor_compuesto['score_final'] <= mejor['score_final'] * 1.05:
                print(f"\n   ✅ SELECCIONADO (Compuesto preferido): {mejor_compuesto['nombre']}")
                print(f"      Score: {mejor_compuesto['score_final']:.2f}")
                return mejor_compuesto
        
        print(f"\n   ✅ SELECCIONADO (Mejor score): {mejor['nombre']}")
        print(f"      Score: {mejor['score_final']:.2f}")
        
        return mejor
    
    # ============================================================
    # PREDICCIONES FUTURAS (30 DÍAS) - CON DATOS DE PARAMETROS
    # ============================================================
    
    def cargar_parametros_futuros(self, sheet_url, fecha_inicio, dias_futuros=30):
        """
        Carga parámetros de días futuros desde la hoja 'Parametros por dia'
        """
        
        print(f"\n{'='*60}")
        print("CARGANDO PARÁMETROS DE DÍAS FUTUROS")
        print(f"{'='*60}")
        
        try:
            if '/edit' in sheet_url:
                import re
                match = re.search(r'/d/([a-zA-Z0-9-_]+)', sheet_url)
                sheet_id = match.group(1)
                
                nombres_posibles = [
                    'Parametros%20por%20dia',
                    'Parametros por dia',
                    'Parámetros por día',
                    'Parametros_por_dia'
                ]
                
                df_params = None
                
                for nombre in nombres_posibles:
                    import time
                    timestamp = int(time.time())  # Anti-cache
                    csv_url = f'https://docs.google.com/spreadsheets/d/{sheet_id}/gviz/tq?tqx=out:csv&sheet={nombre}&t={timestamp}'
                    print(f"   Intentando cargar hoja: '{nombre}' (anti-cache: {timestamp})...")
                    
                    try:
                        df_params = pd.read_csv(
                            csv_url,
                            dtype={
                                'festivo_nacional': str,
                                'festivo_aqp': str,
                                'festivo_cusco': str,
                                'Dia_pago': str,
                                'dias_distancia_pago': str,
                                'dias_distancia_festivo_nacional': str,
                                'dias_distancia_festivoaqp': str,
                                'dias_distancia_festivocusco': str
                            },
                            na_values=[],  # ✅ Ya está así
                            keep_default_na=False
                        )
                        
                        # DESPUÉS de la línea: df_params = pd.read_csv(csv_url, ...)
                        # ANTES de: print(f"   ✅ ÉXITO! Registros cargados...")

                        print(f"\n   🔍 DEBUG CRÍTICO - VERIFICANDO LECTURA:")
                        print(f"      URL CSV: {csv_url}")
                        print(f"      Nombre intentado: '{nombre}'")
                        print(f"      Total filas leídas: {len(df_params)}")

                        # Buscar ESPECÍFICAMENTE el 14-Feb-2026
                        df_params['fecha_temp'] = pd.to_datetime(df_params['fecha_creacion_orden'], dayfirst=True, errors='coerce')
                        fila_14_feb = df_params[df_params['fecha_temp'].dt.strftime('%Y-%m-%d') == '2026-02-14']

                        if len(fila_14_feb) > 0:
                            print(f"\n      ✅ Fila 14-Feb-2026 ENCONTRADA:")
                            print(f"         Índice: {fila_14_feb.index[0]}")
                            print(f"         fecha_creacion_orden: {fila_14_feb.iloc[0]['fecha_creacion_orden']}")
                            print(f"         festivo_nacional RAW: '{fila_14_feb.iloc[0]['festivo_nacional']}'")
                            print(f"         Tipo: {type(fila_14_feb.iloc[0]['festivo_nacional'])}")
                            print(f"         Longitud: {len(str(fila_14_feb.iloc[0]['festivo_nacional']))}")
                            print(f"         Repr: {repr(fila_14_feb.iloc[0]['festivo_nacional'])}")
                            
                            # Mostrar TODA la fila
                            print(f"\n      📋 FILA COMPLETA del 14-Feb:")
                            for col in df_params.columns[:11]:  # Primeras 11 columnas
                                valor = fila_14_feb.iloc[0][col]
                                print(f"         {col}: '{valor}'")
                        else:
                            print(f"\n      ❌ Fila 14-Feb-2026 NO ENCONTRADA en los datos leídos")
                            print(f"      📅 Fechas disponibles (primeras 10):")
                            fechas_sample = df_params['fecha_creacion_orden'].head(10).tolist()
                            print(f"         {fechas_sample}")

                        df_params = df_params.drop(columns=['fecha_temp'])

                        print(f"   ✅ ÉXITO! Registros cargados: {len(df_params)}")
                        print(f"   Columnas encontradas: {list(df_params.columns)}")
                        break
                    except Exception as e:
                        print(f"   ❌ Falló: {str(e)[:100]}")
                        continue
                
                if df_params is None:
                    print(f"\n   ❌ No se pudo cargar la hoja 'Parametros por dia'")
                    return None
                    
            else:
                csv_url = sheet_url
                df_params = pd.read_csv(
                    csv_url,
                    dtype={
                        'festivo_nacional': str,
                        'festivo_aqp': str,
                        'festivo_cusco': str,
                        'Dia_pago': str,
                        'dias_distancia_pago': str,
                        'dias_distancia_festivo_nacional': str,
                        'dias_distancia_festivoaqp': str,
                        'dias_distancia_festivocusco': str
                    },
                    na_values=[],  # ✅ CORREGIDO: Lista vacía
                    keep_default_na=False
                )
            
            # Mostrar primeras filas para debug
            print(f"\n   🔍 DEBUG - Primeras 3 filas (festivo_nacional):")
            for idx in range(min(3, len(df_params))):
                fecha = df_params.iloc[idx]['fecha_creacion_orden']
                festivo = df_params.iloc[idx]['festivo_nacional']
                print(f"      {fecha}: festivo_nacional = '{festivo}' (tipo: {type(festivo).__name__})")
            
            # Renombrar columnas
            column_mapping = {
                'year': 'year',
                'fecha_creacion_orden': 'fecha_param',
                'dias_distancia_pago': 'dias_distancia_pago_cat',
                'festivo_nacional': 'festivo_nacional',
                'festivo_aqp': 'festivo_aqp',
                'festivo_cusco': 'festivo_cusco',
                'es_festivo_regional': 'es_festivo_regional',
                'dias_distancia_festivo_nacional': 'dias_distancia_festivo_nacional_cat',
                'dias_distancia_festivoaqp': 'dias_distancia_festivoaqp_cat',
                'dias_distancia_festivocusco': 'dias_distancia_festivocusco_cat',
                'Dia_pago': 'dia_pago'
            }
            
            df_params = df_params.rename(columns=column_mapping)
            
            # Convertir fecha
            df_params['fecha_promesa'] = pd.to_datetime(df_params['fecha_param'], dayfirst=True, errors='coerce')
            
            print(f"\n   Rango de fechas en parámetros: {df_params['fecha_promesa'].min()} a {df_params['fecha_promesa'].max()}")
            
            # Filtrar fechas futuras
            fecha_fin = fecha_inicio + timedelta(days=dias_futuros)
            print(f"   Buscando datos entre: {fecha_inicio} y {fecha_fin}")
            
            df_futuro = df_params[
                (df_params['fecha_promesa'] > fecha_inicio) & 
                (df_params['fecha_promesa'] <= fecha_fin)
            ].copy()
            
            print(f"   ✅ Fechas filtradas: {len(df_futuro)} días")
            
            if len(df_futuro) == 0:
                print(f"   ⚠️ No hay datos de parámetros para fechas futuras")
                return None
            
            # Debug de columna dia_pago
            print(f"\n   🔍 DEBUG - Verificando columna dia_pago:")
            print(f"      Columna 'dia_pago' existe: {'dia_pago' in df_futuro.columns}")
            
            if 'dia_pago' in df_futuro.columns:
                valores_unicos = df_futuro['dia_pago'].unique()
                print(f"      Valores únicos: {valores_unicos}")
            
            # Procesar y convertir campos
            df_futuro = self._procesar_parametros_futuros(df_futuro)
            
            print(f"   ✅ Parámetros procesados correctamente")
            print(f"   Fechas: {df_futuro['fecha_promesa'].min().strftime('%Y-%m-%d')} a {df_futuro['fecha_promesa'].max().strftime('%Y-%m-%d')}")
            
            return df_futuro
            
        except Exception as e:
            print(f"   ❌ Error cargando parámetros: {e}")
            import traceback
            traceback.print_exc()
            return None
    
    def _procesar_parametros_futuros(self, df):
        """
        Procesa y convierte los parámetros al formato que usa el modelo.
        Features regionales y de marca generadas dinámicamente desde la fuente.
        """

        df = df.copy()

        # ============================================================
        # MAPEO DE DÍAS DE SEMANA
        # ============================================================
        # Día de semana en forma canónica SIN tilde (igual que el histórico)
        df['dia_semana'] = df['fecha_promesa'].map(_dia_semana_de_fecha)
        df['mes'] = df['fecha_promesa'].dt.month
        df['dia_del_mes'] = df['fecha_promesa'].dt.day

        # ============================================================
        # DEBUG: Ver valores RAW de parámetros clave
        # ============================================================
        if ConfiguracionSistema.MODO_DEBUG:
            print(f"\n   🔍 DEBUG - Columnas disponibles: {list(df.columns)}")

            if 'dia_pago' in df.columns:
                print(f"\n   🔍 DEBUG - Muestra Dia_pago RAW:")
                dias_pago_muestra = df[df['dia_pago'].notna()].head(5)
                for _, row in dias_pago_muestra.iterrows():
                    print(f"      {row['fecha_promesa'].date()}: '{row['dia_pago']}'")

            if 'festivo_nacional' in df.columns:
                vals_unicos = df['festivo_nacional'].unique()[:10]
                print(f"\n   🔍 DEBUG PRE-LIMPIEZA - festivo_nacional valores únicos: {vals_unicos}")

        # ============================================================
        # FUNCIÓN PARA LIMPIAR VALORES
        # ============================================================
        def limpiar_valor(valor):
            if pd.isna(valor):
                return 'ninguno'
            valor_str = str(valor).strip().lower()
            if valor_str in ['0', '0.0', '', 'nan', 'none', 'null', 'ninguno']:
                return 'ninguno'
            return valor_str

        # ============================================================
        # CONVERTIR dias_distancia_pago
        # ============================================================
        def convertir_distancia_categorica(valor):
            if pd.isna(valor):
                return 15
            valor_str = str(valor).strip().lower()
            try:
                return int(float(valor))
            except:
                pass
            if '-1 a -7' in valor_str or '-1a-7' in valor_str:
                return -4
            elif '0 a 6' in valor_str or '0a6' in valor_str:
                return 3
            elif '7 o +' in valor_str or '7o+' in valor_str or '7 o más' in valor_str:
                return 10
            else:
                return 15

        for col_original in ['dias_distancia_pago', 'dias_distancia_festivo_nacional',
                            'dias_distancia_festivoaqp', 'dias_distancia_festivocusco']:
            col_cat = f'{col_original}_cat'
            if col_cat in df.columns:
                df[col_original] = df[col_cat].apply(convertir_distancia_categorica)
            elif col_original in df.columns:
                df[col_original] = df[col_original].apply(convertir_distancia_categorica)
            else:
                df[col_original] = 15

        # ============================================================
        # PROCESAR COLUMNAS DE FESTIVOS
        # ============================================================
        df['festivo_nacional'] = df['festivo_nacional'].apply(limpiar_valor)
        df['festivo_aqp'] = df['festivo_aqp'].apply(limpiar_valor) if 'festivo_aqp' in df.columns else 'ninguno'
        df['festivo_cusco'] = df['festivo_cusco'].apply(limpiar_valor) if 'festivo_cusco' in df.columns else 'ninguno'

        if 'es_festivo_regional' in df.columns:
            df['es_festivo_regional'] = df['es_festivo_regional'].apply(limpiar_valor)
        else:
            df['es_festivo_regional'] = 'ninguno'

        if ConfiguracionSistema.MODO_DEBUG:
            vals_limpios = df['festivo_nacional'].unique()
            n_festivos = (df['festivo_nacional'] != 'ninguno').sum()
            print(f"\n   🔍 DEBUG POST-LIMPIEZA - festivo_nacional: {vals_limpios}")
            print(f"      Filas con festivo: {n_festivos}")

        # ============================================================
        # PROCESAR Dia_pago
        # ============================================================
        df['dia_pago'] = df['dia_pago'].apply(limpiar_valor) if 'dia_pago' in df.columns else 'ninguno'
        df['tipo_pago_cat'] = df['dia_pago'].apply(self.clasificar_tipo_pago)

        # ============================================================
        # PROCESAR Cyber (columna 'Cyber' si/no en 'Parametros por dia')
        # ============================================================
        df = _normalizar_cyber(df)

        # ============================================================
        # CREAR FEATURES DERIVADOS
        # ============================================================
        df['post_pago_inmediato'] = ((df['dias_distancia_pago'] >= 0) & (df['dias_distancia_pago'] <= 6)).astype(int)
        df['pre_pago_inmediato'] = ((df['dias_distancia_pago'] >= -7) & (df['dias_distancia_pago'] <= -1)).astype(int)
        df['pre_pago_semana'] = ((df['dias_distancia_pago'] >= -7) & (df['dias_distancia_pago'] <= -4)).astype(int)
        df['post_pago_cercano'] = ((df['dias_distancia_pago'] >= 7) & (df['dias_distancia_pago'] <= 14)).astype(int)
        df['post_pago_lejano'] = (df['dias_distancia_pago'] >= 15).astype(int)
        df['distancia_pago_abs'] = df['dias_distancia_pago'].abs()

        df['es_festivo'] = (df['festivo_nacional'] != 'ninguno').astype(int)
        df['pre_festivo'] = ((df['dias_distancia_festivo_nacional'] >= -7) & (df['dias_distancia_festivo_nacional'] <= -1)).astype(int)
        df['post_festivo'] = ((df['dias_distancia_festivo_nacional'] >= 1) & (df['dias_distancia_festivo_nacional'] <= 6)).astype(int)

        for fest_col in ['festivo_nacional', 'festivoaqp', 'festivocusco']:
            dist_col = f'dias_distancia_{fest_col}'
            if dist_col in df.columns:
                df[f'ventana_pre_{fest_col}'] = ((df[dist_col] >= -7) & (df[dist_col] <= -1)).astype(int)
                df[f'ventana_post_{fest_col}'] = ((df[dist_col] >= 0) & (df[dist_col] <= 6)).astype(int)

        df['es_inicio_mes'] = (df['fecha_promesa'].dt.day <= 5).astype(int)
        df['es_fin_mes'] = (df['fecha_promesa'].dt.day >= 25).astype(int)

        df['finde_post_pago'] = ((df['dia_semana'].isin(['viernes', 'sabado', 'domingo'])) &
                                (df['post_pago_inmediato'] == 1)).astype(int)
        df['finde_x_post_pago'] = df['finde_post_pago']
        df['lunes_x_post_pago'] = ((df['dia_semana'] == 'lunes') & (df['post_pago_inmediato'] == 1)).astype(int)

        # ---- FEATURES CIUDAD Y MARCA (helper compartido) ----
        print(f"   Agregando features regionales y de marca...")
        df = self._agregar_features_ciudad_marca(df)

        # ============================================================
        # RESUMEN (siempre visible, no es debug)
        # ============================================================
        print(f"\n   {'='*50}")
        print(f"   RESUMEN DE PARÁMETROS PROCESADOS")
        print(f"   {'='*50}")
        print(f"\n   1. Días de semana: {sorted(df['dia_semana'].unique())}")
        print(f"\n   2. Meses:          {sorted(df['mes'].unique())}")

        n_festivos = df['es_festivo'].sum()
        print(f"\n   3. Festivos detectados: {n_festivos} de {len(df)} días")
        if n_festivos > 0:
            for _, row in df[df['es_festivo'] == 1][['fecha_promesa', 'festivo_nacional']].iterrows():
                print(f"         {row['fecha_promesa'].strftime('%Y-%m-%d')}: {row['festivo_nacional']}")

        dias_pago = df[df['dia_pago'] != 'ninguno'][['fecha_promesa', 'dia_pago', 'tipo_pago_cat']]
        print(f"\n   4. Días de pago: {len(dias_pago)}")
        if len(dias_pago) > 0:
            for _, row in dias_pago.iterrows():
                print(f"      {row['fecha_promesa'].strftime('%Y-%m-%d')}: {row['dia_pago']} → {row['tipo_pago_cat']}")

        print(f"\n   5. Días post-pago (0–6d): {df['post_pago_inmediato'].sum()}")

        dias_cyber = df[df[COLUMNA_ES_CYBER] == 1]['fecha_promesa']
        print(f"\n   6. Días Cyber: {len(dias_cyber)}")
        for f in dias_cyber:
            print(f"      {f.strftime('%Y-%m-%d')}")
        print(f"   {'='*50}\n")

        return df

    def generar_calendario_futuro(self, fecha_inicio, dias_futuros=30):
        """
        Genera calendario de fechas futuras con features temporales.
        NOTA: Esta función ahora es un fallback cuando no hay datos en 'Parametros por dia'
        """
        
        print(f"\n{'='*60}")
        print(f"GENERANDO CALENDARIO FUTURO (fallback - {dias_futuros} días)")
        print(f"{'='*60}")
        
        fechas = pd.date_range(start=fecha_inicio + timedelta(days=1), periods=dias_futuros, freq='D')
        
        mapeo_dias = {
            'Monday': 'lunes', 'Tuesday': 'martes', 'Wednesday': 'miercoles',
            'Thursday': 'jueves', 'Friday': 'viernes', 'Saturday': 'sabado', 'Sunday': 'domingo'
        }
        
        df_futuro = pd.DataFrame({
            'fecha_promesa': fechas,
            'dia_semana': [mapeo_dias.get(f.day_name(), f.day_name().lower()) for f in fechas],
            'mes': [f.month for f in fechas],
            'dia_del_mes': [f.day for f in fechas]
        })
        
           
        # Valores por defecto (FALLBACK)
        print("   ⚠️ Usando valores por defecto (sin datos de parámetros)")
        df_futuro['festivo_nacional'] = 'ninguno'
        df_futuro['festivo_aqp'] = 'ninguno'
        df_futuro['festivo_cusco'] = 'ninguno'
        df_futuro['dia_pago'] = 'ninguno'
        df_futuro['dias_distancia_pago'] = 15
        df_futuro['dias_distancia_festivo_nacional'] = 15
        df_futuro['tipo_pago_cat'] = 'ninguno'
        df_futuro['post_pago_inmediato'] = 0
        df_futuro['pre_pago_inmediato'] = 0
        df_futuro['es_festivo'] = 0
        df_futuro['pre_festivo'] = 0
        df_futuro['post_festivo'] = 0
        df_futuro[COLUMNA_CYBER] = 'no'
        df_futuro[COLUMNA_ES_CYBER] = 0

        print(f"   Fechas generadas: {fechas[0].strftime('%Y-%m-%d')} a {fechas[-1].strftime('%Y-%m-%d')}")
        
        return df_futuro
    
    def agregar_features_historicos_a_futuro(self, df_futuro, df_dia_historico):
        """
        Proyecta features temporales del histórico a días futuros.
        
        Estrategia:
        1. Combinar últimos 730 días del histórico + días futuros (necesario para rolling_mean_365)
        2. Usar promedio histórico temporal para calcular rolling stats
        3. Calcular lags, rolling means/std, y features derivados
        4. Fallback inteligente: Si lag_365 no existe, usar rolling_mean_365
        5. Retornar solo días futuros con features completos
        """
        
        print(f"\n{'='*60}")
        print("PROYECTANDO FEATURES HISTÓRICOS A FUTURO")
        print(f"{'='*60}")
        
        # ============================================================
        # Paso 1: Tomar TODO el histórico disponible
        # ============================================================
        df_historico_reciente = df_dia_historico.copy()
        
        # Paso 2: Preparar df_futuro con columna 'orden' temporal
        df_futuro_prep = df_futuro.copy()
        
        # Usar promedio de últimos 30 días como valor temporal
        # (esto solo se usa para calcular rolling stats, se eliminará después)
        promedio_historico = df_dia_historico['orden'].tail(30).mean()
        df_futuro_prep['orden'] = promedio_historico
        
        print(f"   Histórico disponible: {len(df_historico_reciente)} días")
        print(f"   Días futuros: {len(df_futuro_prep)} días")
        print(f"   Valor temporal para rolling: {promedio_historico:.1f}")
        
        if len(df_historico_reciente) < 365:
            print(f"   ⚠️ Solo {len(df_historico_reciente)} días → lag_365 usará fallback a rolling_mean_365")
        
        # Paso 3: Combinar histórico + futuro
        df_completo = pd.concat([df_historico_reciente, df_futuro_prep], ignore_index=True)
        df_completo = df_completo.sort_values('fecha_promesa').reset_index(drop=True)
        
        # ============================================================
        # LAGS (CORTO Y LARGO PLAZO)
        # ============================================================
        print(f"   Calculando lags...")
        
        # Lags corto plazo
        df_completo['lag_1'] = df_completo['orden'].shift(1)
        df_completo['lag_2'] = df_completo['orden'].shift(2)
        df_completo['lag_3'] = df_completo['orden'].shift(3)
        df_completo['lag_7'] = df_completo['orden'].shift(7)
        df_completo['lag_14'] = df_completo['orden'].shift(14)
        df_completo['lag_21'] = df_completo['orden'].shift(21)
        df_completo['lag_28'] = df_completo['orden'].shift(28)
        
        # Lags largo plazo (anuales)
        df_completo['lag_90'] = df_completo['orden'].shift(90)
        df_completo['lag_180'] = df_completo['orden'].shift(180)
        df_completo['lag_270'] = df_completo['orden'].shift(270)
        df_completo['lag_365'] = df_completo['orden'].shift(365)
        df_completo['lag_730'] = df_completo['orden'].shift(730)
        
        # Lags por día de semana (si existe)
        if 'dia_semana' in df_completo.columns:
            for dia in df_completo['dia_semana'].unique():
                if isinstance(dia, str) and dia:
                    mask = df_completo['dia_semana'] == dia
                    # Corto plazo
                    df_completo.loc[mask, 'lag_mismo_dia_1sem'] = df_completo.loc[mask, 'orden'].shift(1)
                    df_completo.loc[mask, 'lag_mismo_dia_2sem'] = df_completo.loc[mask, 'orden'].shift(2)
                    df_completo.loc[mask, 'lag_mismo_dia_3sem'] = df_completo.loc[mask, 'orden'].shift(3)
                    df_completo.loc[mask, 'lag_mismo_dia_4sem'] = df_completo.loc[mask, 'orden'].shift(4)
                    # Largo plazo (anual)
                    df_completo.loc[mask, 'lag_mismo_dia_52sem'] = df_completo.loc[mask, 'orden'].shift(52)
                    df_completo.loc[mask, 'lag_mismo_dia_104sem'] = df_completo.loc[mask, 'orden'].shift(104)
        
        # ============================================================
        # ROLLING MEANS (CORTO Y LARGO PLAZO)
        # ============================================================
        print(f"   Calculando rolling stats...")
        
        # Corto plazo
        df_completo['rolling_mean_3'] = df_completo['orden'].rolling(3, min_periods=1).mean()
        df_completo['rolling_mean_7'] = df_completo['orden'].rolling(7, min_periods=1).mean()
        df_completo['rolling_mean_14'] = df_completo['orden'].rolling(14, min_periods=3).mean()
        df_completo['rolling_mean_28'] = df_completo['orden'].rolling(28, min_periods=7).mean()
        
        # Largo plazo (anual)
        df_completo['rolling_mean_90'] = df_completo['orden'].rolling(90, min_periods=30).mean()
        df_completo['rolling_mean_180'] = df_completo['orden'].rolling(180, min_periods=60).mean()
        df_completo['rolling_mean_365'] = df_completo['orden'].rolling(365, min_periods=120).mean()
        
        # ============================================================
        # ROLLING STD (CORTO Y LARGO PLAZO)
        # ============================================================
        # Corto plazo
        df_completo['rolling_std_7'] = df_completo['orden'].rolling(7, min_periods=1).std().fillna(0)
        df_completo['rolling_std_14'] = df_completo['orden'].rolling(14, min_periods=3).std().fillna(0)
        df_completo['rolling_std_28'] = df_completo['orden'].rolling(28, min_periods=7).std().fillna(0)
        
        # Largo plazo (anual)
        df_completo['rolling_std_90'] = df_completo['orden'].rolling(90, min_periods=30).std().fillna(0)
        df_completo['rolling_std_180'] = df_completo['orden'].rolling(180, min_periods=60).std().fillna(0)
        df_completo['rolling_std_365'] = df_completo['orden'].rolling(365, min_periods=120).std().fillna(0)
        
        # ============================================================
        # PERCENTILES (CORTO PLAZO)
        # ============================================================
        df_completo['rolling_p10'] = df_completo['orden'].rolling(14, min_periods=3).quantile(0.10)
        df_completo['rolling_p25'] = df_completo['orden'].rolling(14, min_periods=3).quantile(0.25)
        df_completo['rolling_p50'] = df_completo['orden'].rolling(14, min_periods=3).quantile(0.50)
        df_completo['rolling_p75'] = df_completo['orden'].rolling(14, min_periods=3).quantile(0.75)
        df_completo['rolling_p90'] = df_completo['orden'].rolling(14, min_periods=3).quantile(0.90)
        
        # ============================================================
        # DIFERENCIAS (CORTO Y LARGO PLAZO)
        # ============================================================
        print(f"   Calculando diferencias y cambios...")
        
        # Corto plazo
        df_completo['diff_1'] = df_completo['orden'] - df_completo['lag_1']
        df_completo['diff_2'] = df_completo['orden'] - df_completo['lag_2']
        df_completo['diff_7'] = df_completo['orden'] - df_completo['lag_7']
        df_completo['diff_14'] = df_completo['orden'] - df_completo['lag_14']
        
        df_completo['diff_pct_1'] = ((df_completo['orden'] - df_completo['lag_1']) / (df_completo['lag_1'] + 1)) * 100
        df_completo['diff_pct_7'] = ((df_completo['orden'] - df_completo['lag_7']) / (df_completo['lag_7'] + 1)) * 100
        df_completo['diff_pct_14'] = ((df_completo['orden'] - df_completo['lag_14']) / (df_completo['lag_14'] + 1)) * 100
        
        # Largo plazo (anual)
        df_completo['diff_365'] = df_completo['orden'] - df_completo['lag_365']
        df_completo['diff_pct_365'] = ((df_completo['orden'] - df_completo['lag_365']) / (df_completo['lag_365'] + 1)) * 100
        
        df_completo['aceleracion'] = df_completo['diff_1'] - df_completo['diff_1'].shift(1)
        
        # ============================================================
        # TENDENCIAS (CORTO Y LARGO PLAZO)
        # ============================================================
        print(f"   Calculando tendencias...")
        
        def calcular_tendencia(serie):
            if len(serie) < 3:
                return 0
            x = np.arange(len(serie))
            try:
                slope = np.polyfit(x, serie, 1)[0]
                return slope
            except:
                return 0
        
        # Corto plazo
        df_completo['tendencia_3d'] = df_completo['orden'].rolling(3, min_periods=2).apply(calcular_tendencia, raw=False).fillna(0)
        df_completo['tendencia_7d'] = df_completo['orden'].rolling(7, min_periods=3).apply(calcular_tendencia, raw=False).fillna(0)
        df_completo['tendencia_14d'] = df_completo['orden'].rolling(14, min_periods=5).apply(calcular_tendencia, raw=False).fillna(0)
        df_completo['tendencia_28d'] = df_completo['orden'].rolling(28, min_periods=10).apply(calcular_tendencia, raw=False).fillna(0)
        
        # Largo plazo (anual)
        df_completo['tendencia_90d'] = df_completo['orden'].rolling(90, min_periods=30).apply(calcular_tendencia, raw=False).fillna(0)
        df_completo['tendencia_180d'] = df_completo['orden'].rolling(180, min_periods=60).apply(calcular_tendencia, raw=False).fillna(0)
        
        # ============================================================
        # CV (COEFICIENTE DE VARIACIÓN - CORTO Y LARGO PLAZO)
        # ============================================================
        # Corto plazo
        df_completo['cv_7d'] = df_completo['rolling_std_7'] / (df_completo['rolling_mean_7'] + 1)
        df_completo['cv_14d'] = df_completo['rolling_std_14'] / (df_completo['rolling_mean_14'] + 1)
        df_completo['cv_28d'] = df_completo['rolling_std_28'] / (df_completo['rolling_mean_28'] + 1)
        
        # Largo plazo (anual)
        df_completo['cv_90d'] = df_completo['rolling_std_90'] / (df_completo['rolling_mean_90'] + 1)
        df_completo['cv_180d'] = df_completo['rolling_std_180'] / (df_completo['rolling_mean_180'] + 1)
        df_completo['cv_365d'] = df_completo['rolling_std_365'] / (df_completo['rolling_mean_365'] + 1)
        
        # ============================================================
        # MOMENTUM (CORTO Y LARGO PLAZO)
        # ============================================================
        # Corto plazo
        df_completo['momentum_3d'] = df_completo['rolling_mean_3'] - df_completo['rolling_mean_7']
        df_completo['momentum_7d'] = df_completo['rolling_mean_7'] - df_completo['rolling_mean_14']
        df_completo['momentum_14d'] = df_completo['rolling_mean_14'] - df_completo['rolling_mean_28']
        
        # Largo plazo (anual)
        df_completo['momentum_90d'] = df_completo['rolling_mean_90'] - df_completo['rolling_mean_180']
        df_completo['momentum_180d'] = df_completo['rolling_mean_180'] - df_completo['rolling_mean_365']
        
        # ============================================================
        # POSICIÓN EN RANGO (CORTO PLAZO)
        # ============================================================
        df_completo['posicion_en_rango'] = ((df_completo['orden'] - df_completo['rolling_p25']) / 
                                            (df_completo['rolling_p75'] - df_completo['rolling_p25'] + 1)).fillna(0.5)
        
        df_completo['posicion_en_rango_completo'] = ((df_completo['orden'] - df_completo['rolling_p10']) / 
                                                    (df_completo['rolling_p90'] - df_completo['rolling_p10'] + 1)).fillna(0.5)
        
        # ============================================================
        # DISTANCIAS A MEDIA (CORTO Y LARGO PLAZO)
        # ============================================================
        # Corto plazo
        df_completo['distancia_a_media_7d'] = df_completo['orden'] - df_completo['rolling_mean_7']
        df_completo['distancia_a_media_14d'] = df_completo['orden'] - df_completo['rolling_mean_14']
        
        # Largo plazo (anual)
        df_completo['distancia_a_media_365d'] = df_completo['orden'] - df_completo['rolling_mean_365']
        
        # ============================================================
        # RATIOS VS MEDIA (CORTO Y LARGO PLAZO)
        # ============================================================
        # Corto plazo
        df_completo['ratio_vs_media_7d'] = df_completo['orden'] / (df_completo['rolling_mean_7'] + 1)
        df_completo['ratio_vs_media_14d'] = df_completo['orden'] / (df_completo['rolling_mean_14'] + 1)
        
        # Largo plazo (anual)
        df_completo['ratio_vs_media_365d'] = df_completo['orden'] / (df_completo['rolling_mean_365'] + 1)
        
        # ============================================================
        # 🆕 FALLBACK INTELIGENTE: ratio_vs_anio_pasado
        # ============================================================
        # Si lag_365 no existe (NaN), usar rolling_mean_365 como referencia
        df_completo['ratio_vs_anio_pasado'] = df_completo['orden'] / (
            df_completo['lag_365'].fillna(df_completo['rolling_mean_365']) + 1
        )
        
        # ============================================================
        # LIMPIEZA DE NaNs
        # ============================================================
        print(f"   Limpiando NaNs...")
        
        for col in df_completo.columns:
            if col.startswith(('lag_', 'rolling_', 'diff_', 'tendencia_', 'cv_', 'momentum_', 
                            'posicion_', 'distancia_', 'ratio_', 'aceleracion')):
                if df_completo[col].isna().any():
                    # Excluir ratio_vs_anio_pasado (ya tiene fallback)
                    if col == 'ratio_vs_anio_pasado':
                        # Si aún tiene NaN (cuando rolling_mean_365 también es NaN), usar 1.0
                        df_completo[col] = df_completo[col].fillna(1.0)
                    elif col.startswith('lag_'):
                        df_completo[col] = df_completo[col].fillna(promedio_historico)
                    elif col.startswith('ratio_'):
                        df_completo[col] = df_completo[col].fillna(1.0)
                    else:
                        df_completo[col] = df_completo[col].fillna(0)
        
        # ============================================================
        # FILTRAR SOLO DÍAS FUTUROS
        # ============================================================
        idx_inicio_futuro = len(df_historico_reciente)
        df_futuro_con_features = df_completo.iloc[idx_inicio_futuro:].copy()
        
        # Eliminar columna 'orden' temporal
        if 'orden' in df_futuro_con_features.columns:
            df_futuro_con_features = df_futuro_con_features.drop('orden', axis=1)
        
        n_features = len([c for c in df_futuro_con_features.columns if c.startswith(('lag_', 'rolling_', 'diff_', 
                                                                                    'tendencia_', 'cv_', 'momentum_', 
                                                                                    'posicion_', 'distancia_', 
                                                                                    'ratio_', 'aceleracion'))])
        print(f"   ✅ Features proyectados: {n_features}")
        
        return df_futuro_con_features
    
    def identificar_dias_pago_historicos_y_futuros(self, df_historico):
        """
        Identifica días de pago basándose en histórico
        Si no hay suficiente data, usa reglas de Perú
        """
        
        print(f"\n{'='*70}")
        print("IDENTIFICANDO DÍAS DE PAGO")
        print(f"{'='*70}")
        
        # ============================================================
        # PASO 1: Intentar detectar de histórico
        # ============================================================
        if 'tipo_pago_cat' in df_historico.columns:
            dias_pago_hist = df_historico[
                df_historico['tipo_pago_cat'].isin(['quincena', 'fin_mes', 'gratificacion'])
            ]
            
            if len(dias_pago_hist) >= 6:  # Mínimo 3 quincenas + 3 fin de mes
                print(f"\n   ✅ Días de pago detectados del histórico: {len(dias_pago_hist)}")
                
                # Mostrar patrón
                patron_quincena = dias_pago_hist[dias_pago_hist['tipo_pago_cat'] == 'quincena']['fecha_promesa'].dt.day.value_counts()
                patron_fin_mes = dias_pago_hist[dias_pago_hist['tipo_pago_cat'] == 'fin_mes']['fecha_promesa'].dt.day.value_counts()
                
                if len(patron_quincena) > 0:
                    print(f"      Patrón quincena (días del mes): {dict(patron_quincena.head(3))}")
                if len(patron_fin_mes) > 0:
                    print(f"      Patrón fin mes (días del mes): {dict(patron_fin_mes.head(3))}")
                
                return {
                    'fuente': 'historico',
                    'df_con_tipo_pago': df_historico.copy()
                }
        
        # ============================================================
        # PASO 2: Aplicar reglas de Perú
        # ============================================================
        print(f"\n   ⚠️ Insuficiente data histórica, aplicando reglas de pago Perú")
        
        df_completo = df_historico.copy()
        
        if 'tipo_pago_cat' not in df_completo.columns:
            df_completo['tipo_pago_cat'] = 'ninguno'
        
        df_completo['tipo_pago_cat_calculado'] = df_completo['tipo_pago_cat'].copy()
        
        # Ordenar por fecha
        df_completo = df_completo.sort_values('fecha_promesa').reset_index(drop=True)
        
        # Procesar cada mes en el histórico
        for año in df_completo['fecha_promesa'].dt.year.unique():
            for mes in range(1, 13):
                
                # ======================================
                # QUINCENA (día 15 o último viernes previo)
                # ======================================
                try:
                    dia_15 = pd.Timestamp(year=int(año), month=int(mes), day=15)
                except:
                    continue
                
                if dia_15.dayofweek <= 4:  # Lunes=0 a Viernes=4
                    dia_pago_quincena = dia_15
                else:
                    # Buscar último viernes previo al 15
                    dias_previos = pd.date_range(end=dia_15 - pd.Timedelta(days=1), periods=7, freq='D')
                    viernes_previos = [d for d in dias_previos if d.dayofweek == 4 and d.day < 15]
                    if viernes_previos:
                        dia_pago_quincena = max(viernes_previos)
                    else:
                        dia_pago_quincena = dia_15
                
                # Marcar en df
                mask_quincena = (df_completo['fecha_promesa'].dt.date == dia_pago_quincena.date())
                if mask_quincena.any():
                    df_completo.loc[mask_quincena, 'tipo_pago_cat_calculado'] = 'quincena'
                
                # ======================================
                # FIN DE MES (último viernes o día 28-31)
                # ======================================
                try:
                    ultimo_dia_mes = pd.Timestamp(year=int(año), month=int(mes), day=1) + pd.offsets.MonthEnd(0)
                except:
                    continue
                
                if ultimo_dia_mes.dayofweek <= 4:  # Lunes a viernes
                    dia_pago_fin_mes = ultimo_dia_mes
                else:
                    # Buscar último viernes del mes
                    dias_mes = pd.date_range(
                        start=pd.Timestamp(year=int(año), month=int(mes), day=1), 
                        end=ultimo_dia_mes, 
                        freq='D'
                    )
                    viernes_mes = [d for d in dias_mes if d.dayofweek == 4]
                    if viernes_mes:
                        dia_pago_fin_mes = max(viernes_mes)
                    else:
                        dia_pago_fin_mes = ultimo_dia_mes
                
                # Marcar (no sobrescribir quincenas)
                mask_fin_mes = (
                    (df_completo['fecha_promesa'].dt.date == dia_pago_fin_mes.date()) &
                    (df_completo['tipo_pago_cat_calculado'] == 'ninguno')
                )
                if mask_fin_mes.any():
                    df_completo.loc[mask_fin_mes, 'tipo_pago_cat_calculado'] = 'fin_mes'
                
                # ======================================
                # GRATIFICACIONES (15 julio y 15 diciembre)
                # ======================================
                if mes in [7, 12]:
                    try:
                        dia_15_grati = pd.Timestamp(year=int(año), month=int(mes), day=15)
                    except:
                        continue
                    
                    if dia_15_grati.dayofweek <= 4:  # Lunes a viernes
                        dia_pago_grati = dia_15_grati
                    else:
                        # Último viernes PREVIO al 15
                        dias_previos = pd.date_range(end=dia_15_grati - pd.Timedelta(days=1), periods=7, freq='D')
                        viernes_previos = [d for d in dias_previos if d.dayofweek == 4 and d.day < 15]
                        if viernes_previos:
                            dia_pago_grati = max(viernes_previos)
                        else:
                            dia_pago_grati = dia_15_grati
                    
                    # Marcar (sobrescribe quincena si coincide)
                    mask_grati = (df_completo['fecha_promesa'].dt.date == dia_pago_grati.date())
                    if mask_grati.any():
                        df_completo.loc[mask_grati, 'tipo_pago_cat_calculado'] = 'gratificacion'
        
        # Actualizar columna original donde está 'ninguno'
        mask_ninguno = df_completo['tipo_pago_cat'] == 'ninguno'
        df_completo.loc[mask_ninguno, 'tipo_pago_cat'] = df_completo.loc[mask_ninguno, 'tipo_pago_cat_calculado']
        
        n_quincenas = (df_completo['tipo_pago_cat'] == 'quincena').sum()
        n_fin_mes = (df_completo['tipo_pago_cat'] == 'fin_mes').sum()
        n_grati = (df_completo['tipo_pago_cat'] == 'gratificacion').sum()
        
        print(f"\n   ✅ Días de pago calculados con reglas:")
        print(f"      Quincenas: {n_quincenas}")
        print(f"      Fin de mes: {n_fin_mes}")
        print(f"      Gratificaciones: {n_grati}")
        
        return {
            'fuente': 'reglas',
            'df_con_tipo_pago': df_completo
        }


    def aplicar_reglas_pago_a_futuro(self, df_futuro):
        """Aplica las mismas reglas de pago a días futuros"""
        
        if 'tipo_pago_cat' not in df_futuro.columns:
            df_futuro['tipo_pago_cat'] = 'ninguno'
        
        df_futuro['tipo_pago_cat_calculado'] = df_futuro['tipo_pago_cat'].copy()
        
        for año in df_futuro['fecha_promesa'].dt.year.unique():
            for mes in range(1, 13):
                
                # Quincena
                try:
                    dia_15 = pd.Timestamp(year=int(año), month=int(mes), day=15)
                except:
                    continue
                
                if dia_15.dayofweek <= 4:
                    dia_pago_quincena = dia_15
                else:
                    dias_previos = pd.date_range(end=dia_15 - pd.Timedelta(days=1), periods=7, freq='D')
                    viernes_previos = [d for d in dias_previos if d.dayofweek == 4 and d.day < 15]
                    dia_pago_quincena = max(viernes_previos) if viernes_previos else dia_15
                
                mask = (df_futuro['fecha_promesa'].dt.date == dia_pago_quincena.date())
                if mask.any():
                    df_futuro.loc[mask, 'tipo_pago_cat_calculado'] = 'quincena'
                
                # Fin de mes
                try:
                    ultimo_dia = pd.Timestamp(year=int(año), month=int(mes), day=1) + pd.offsets.MonthEnd(0)
                except:
                    continue
                
                if ultimo_dia.dayofweek <= 4:
                    dia_pago_fin_mes = ultimo_dia
                else:
                    dias_mes = pd.date_range(
                        start=pd.Timestamp(year=int(año), month=int(mes), day=1), 
                        end=ultimo_dia, 
                        freq='D'
                    )
                    viernes_mes = [d for d in dias_mes if d.dayofweek == 4]
                    dia_pago_fin_mes = max(viernes_mes) if viernes_mes else ultimo_dia
                
                mask = (
                    (df_futuro['fecha_promesa'].dt.date == dia_pago_fin_mes.date()) &
                    (df_futuro['tipo_pago_cat_calculado'] == 'ninguno')
                )
                if mask.any():
                    df_futuro.loc[mask, 'tipo_pago_cat_calculado'] = 'fin_mes'
                
                # Gratificaciones
                if mes in [7, 12]:
                    try:
                        dia_15_grati = pd.Timestamp(year=int(año), month=int(mes), day=15)
                    except:
                        continue
                    
                    if dia_15_grati.dayofweek <= 4:
                        dia_pago_grati = dia_15_grati
                    else:
                        dias_previos = pd.date_range(end=dia_15_grati - pd.Timedelta(days=1), periods=7, freq='D')
                        viernes_previos = [d for d in dias_previos if d.dayofweek == 4 and d.day < 15]
                        dia_pago_grati = max(viernes_previos) if viernes_previos else dia_15_grati
                    
                    mask = (df_futuro['fecha_promesa'].dt.date == dia_pago_grati.date())
                    if mask.any():
                        df_futuro.loc[mask, 'tipo_pago_cat_calculado'] = 'gratificacion'
        
        # Actualizar columna original
        mask_ninguno = df_futuro['tipo_pago_cat'] == 'ninguno'
        df_futuro.loc[mask_ninguno, 'tipo_pago_cat'] = df_futuro.loc[mask_ninguno, 'tipo_pago_cat_calculado']
        
        return df_futuro


    def preparar_datos_con_ventanas_pago(self, df_historico_dia):
        """
        1. Identifica días de pago (histórico o reglas)
        2. Marca ventanas pago en cada fila
        3. Detecta columnas de festivos automáticamente
        4. Retorna df preparado
        """
        
        # 1. Identificar días de pago
        info_pago = self.identificar_dias_pago_historicos_y_futuros(df_historico_dia)
        df = info_pago['df_con_tipo_pago'].copy()
        
        # Ordenar por fecha
        df = df.sort_values('fecha_promesa').reset_index(drop=True)
        
        # 2. Marcar ventanas pago
        df['ventana_pago'] = 'normal'
        
        for i in range(len(df)):
            if df.iloc[i]['tipo_pago_cat'] in ['quincena', 'fin_mes', 'gratificacion']:
                # Marcar PRE-pago (7 días antes)
                for j in range(max(0, i-7), i):
                    dias_antes = i - j
                    if dias_antes <= 2:
                        df.iloc[j, df.columns.get_loc('ventana_pago')] = 'pre_pago_inmediato'
                    elif df.iloc[j, df.columns.get_loc('ventana_pago')] == 'normal':
                        df.iloc[j, df.columns.get_loc('ventana_pago')] = 'pre_pago'
                
                # Día de pago
                df.iloc[i, df.columns.get_loc('ventana_pago')] = 'dia_pago'
                
                # POST-pago (6 días después)
                for j in range(i+1, min(i+7, len(df))):
                    if df.iloc[j, df.columns.get_loc('ventana_pago')] == 'normal':
                        df.iloc[j, df.columns.get_loc('ventana_pago')] = 'post_pago'
        
        # 3. Detectar columnas de festivos automáticamente
        columnas_festivos = [col for col in df.columns if col.startswith('festivo_')]
        
        print(f"\n   📅 Columnas de festivos detectadas: {columnas_festivos}")
        
        ventanas_conteo = df['ventana_pago'].value_counts()
        print(f"\n   📊 Distribución de ventanas:")
        for ventana, count in ventanas_conteo.items():
            print(f"      {ventana}: {count} días")
        
        return df, columnas_festivos


    @staticmethod
    def _get_festivo_movil_key(fecha, producto_marca=None):
        """
        Retorna una clave normalizada si la fecha corresponde a un festivo móvil peruano.
        Esto permite hacer matching aunque la fecha cambie cada año.

        Festivos cubiertos:
          - Jueves Santo   : Pascua - 3 días  → "ss_-3"
          - Viernes Santo  : Pascua - 2 días  → "ss_-2"
          - Día de la Madre: 2do domingo mayo → "dia_madre"
          - Día del Padre  : 3er domingo junio → "dia_padre"
          - Día del Pollo  : 3er domingo julio, solo si producto_marca == "Polleria" → "dia_pollo"

        Retorna None si la fecha no corresponde a ningún festivo móvil.
        """
        from dateutil.easter import easter
        from datetime import date, timedelta

        if isinstance(fecha, str):
            from pandas import Timestamp
            fecha = Timestamp(fecha).date()
        elif hasattr(fecha, 'date'):
            fecha = fecha.date()

        año = fecha.year

        # ── Semana Santa ──────────────────────────────────────────────────────
        pascua = easter(año)
        offset = (fecha - pascua).days
        if offset in (-3, -2):
            return f"ss_{offset}"

        # ── Día de la Madre: 2do domingo de mayo ─────────────────────────────
        if fecha.month == 5:
            d = date(año, 5, 1)
            primer_domingo = d + timedelta(days=(6 - d.weekday()) % 7)
            segundo_domingo = primer_domingo + timedelta(weeks=1)
            if fecha == segundo_domingo:
                return "dia_madre"

        # ── Día del Padre: 3er domingo de junio ──────────────────────────────
        if fecha.month == 6:
            d = date(año, 6, 1)
            primer_domingo = d + timedelta(days=(6 - d.weekday()) % 7)
            tercer_domingo = primer_domingo + timedelta(weeks=2)
            if fecha == tercer_domingo:
                return "dia_padre"

        # ── Día del Pollo: 3er domingo de julio — solo Pollerías ─────────────
        if fecha.month == 7:
            producto = str(producto_marca or '').strip()
            if producto == 'Polleria':
                d = date(año, 7, 1)
                primer_domingo = d + timedelta(days=(6 - d.weekday()) % 7)
                tercer_domingo = primer_domingo + timedelta(weeks=2)
                if fecha == tercer_domingo:
                    return "dia_pollo"

        return None


    def calcular_multiplicadores_por_festivo(self, df_historico_dia):
        """
        Calcula multiplicador para cada festivo basándose en:
        - Hasta 3 años de histórico REALES (300+ días atrás)
        - Por ventana pago específica
        - Baseline: últimos 4 días iguales (mismo día de semana) sin festivos
        - Con fallback jerárquico si no hay años previos
        """

        print(f"\n{'='*70}")
        print("CALCULANDO MULTIPLICADORES POR FESTIVO ESPECÍFICO (PONDERADO 3 AÑOS)")
        print(f"{'='*70}")

        df, columnas_festivos = self.preparar_datos_con_ventanas_pago(df_historico_dia)

        if len(columnas_festivos) == 0:
            print("   ⚠️ No se detectaron columnas de festivos")
            return None

        # ── Filtrar columnas de festivos por ciudad de la tienda ─────────────
        # festivo_aqp solo aplica a Arequipa, festivo_cusco solo a Cusco.
        # festivo_nacional siempre aplica.
        ciudad_lower = str(getattr(self, 'ciudad_actual', '') or '').strip().lower()
        columnas_festivos_activas = []
        for col in columnas_festivos:
            col_lower = col.lower()
            if col_lower == 'festivo_aqp' and 'arequipa' not in ciudad_lower:
                print(f"   ⏭️  {col}: omitido (ciudad={ciudad_lower or 'desconocida'}, no es Arequipa)")
                continue
            if col_lower == 'festivo_cusco' and 'cusco' not in ciudad_lower:
                print(f"   ⏭️  {col}: omitido (ciudad={ciudad_lower or 'desconocida'}, no es Cusco)")
                continue
            columnas_festivos_activas.append(col)

        if len(columnas_festivos_activas) == 0:
            print("   ⚠️ Sin columnas de festivos activas para esta ciudad")
            return None

        df = df.sort_values('fecha_promesa').reset_index(drop=True)

        fecha_actual = df['fecha_promesa'].max()
        print(f"\n   📅 Fecha actual (último día histórico): {fecha_actual.strftime('%Y-%m-%d')}")

        fecha_minima_valida = fecha_actual - pd.Timedelta(days=300)
        print(f"   📅 Solo considerar festivos ANTES de: {fecha_minima_valida.strftime('%Y-%m-%d')}")
        print(f"      (300 días de antigüedad mínima)")

        # Estructura: {tipo_festivo: {dia_mes: {ventana: multiplicador_ponderado}}}
        multiplicadores = {}

        for col_festivo in columnas_festivos_activas:

            df_festivos_tipo = df[
                (df[col_festivo].notna()) &
                (~df[col_festivo].isin(['ninguno', '0', '', 'nan'])) &
                _mask_sin_cyber(df)   # un festivo que cayó en Cyber no sirve para medir el festivo
            ]

            if len(df_festivos_tipo) == 0:
                continue

            # Solo festivos con 300+ días de antigüedad
            df_festivos_tipo = df_festivos_tipo[
                df_festivos_tipo['fecha_promesa'] < fecha_minima_valida
            ]

            if len(df_festivos_tipo) == 0:
                print(f"\n   ⚠️ {col_festivo}: No hay festivos con 300+ días de antigüedad")
                continue

            print(f"\n   📅 Procesando: {col_festivo}")
            print(f"      Festivos válidos (300+ días atrás): {len(df_festivos_tipo)}")

            multiplicadores[col_festivo] = {}

            festivos_por_dia_mes = {}
            for idx, row in df_festivos_tipo.iterrows():
                fecha = row['fecha_promesa']
                dia_mes = f"{fecha.day:02d}-{fecha.month:02d}"

                if dia_mes not in festivos_por_dia_mes:
                    festivos_por_dia_mes[dia_mes] = []

                festivos_por_dia_mes[dia_mes].append({
                    'fecha': fecha,
                    'año': fecha.year,
                    'pedidos': row['orden'],
                    'ventana': row['ventana_pago'],
                    'idx': idx
                })

            for dia_mes, ocurrencias in festivos_por_dia_mes.items():

                if len(ocurrencias) == 0:
                    continue

                print(f"\n      → Festivo {dia_mes}: {len(ocurrencias)} ocurrencias válidas")

                por_ventana = {}
                for occ in ocurrencias:
                    ventana = occ['ventana']
                    if ventana not in por_ventana:
                        por_ventana[ventana] = []
                    por_ventana[ventana].append(occ)

                multiplicadores[col_festivo][dia_mes] = {}

                for ventana, festivos_ventana in por_ventana.items():

                    festivos_ventana_sorted = sorted(festivos_ventana, key=lambda x: x['año'], reverse=True)
                    festivos_ventana_top3 = festivos_ventana_sorted[:3]

                    if len(festivos_ventana_top3) == 0:
                        continue

                    print(f"\n         Ventana: {ventana} ({len(festivos_ventana_top3)} años)")

                    multiplicadores_años = []

                    for i, festivo_info in enumerate(festivos_ventana_top3):
                        fecha_festivo = festivo_info['fecha']
                        año = festivo_info['año']
                        pedidos_festivo = festivo_info['pedidos']
                        dia_semana_festivo = fecha_festivo.day_name()

                        # ============================================
                        # BASELINE: últimos 4 días iguales sin festivos
                        # Buscamos hacia atrás desde el festivo histórico
                        # ============================================

                        # Construir máscara: antes del festivo, mismo día de semana, sin festivos
                        mask_candidatos = (
                            (df['fecha_promesa'] < fecha_festivo) &
                            (df['fecha_promesa'].dt.day_name() == dia_semana_festivo)
                        )

                        # Excluir días festivos del baseline
                        for col_fest in columnas_festivos:
                            if col_fest in df.columns:
                                mask_candidatos = mask_candidatos & (
                                    df[col_fest].isin(['ninguno', '0', '', 'nan']) |
                                    df[col_fest].isna()
                                )

                        # Excluir días Cyber del baseline
                        mask_candidatos = mask_candidatos & _mask_sin_cyber(df)

                        df_candidatos = df[mask_candidatos].sort_values('fecha_promesa', ascending=False)

                        # Tomar los 4 más recientes
                        df_baseline = df_candidatos.head(4)

                        estrategia = f"4 últimos {dia_semana_festivo} sin festivos"

                        if len(df_baseline) < 2:
                            # Fallback: usar todos los días sin festivos dentro de 60 días
                            fecha_inicio_fallback = fecha_festivo - pd.Timedelta(days=60)
                            mask_fallback = (
                                (df['fecha_promesa'] >= fecha_inicio_fallback) &
                                (df['fecha_promesa'] < fecha_festivo)
                            )
                            for col_fest in columnas_festivos:
                                if col_fest in df.columns:
                                    mask_fallback = mask_fallback & (
                                        df[col_fest].isin(['ninguno', '0', '', 'nan']) |
                                        df[col_fest].isna()
                                    )
                            mask_fallback = mask_fallback & _mask_sin_cyber(df)
                            df_baseline = df[mask_fallback]
                            estrategia = f"fallback 60d sin festivos ({len(df_baseline)} días)"

                        if len(df_baseline) == 0:
                            print(f"            {año}: Sin baseline disponible")
                            continue

                        baseline = df_baseline['orden'].mean()

                        if baseline < 0.1:
                            print(f"            {año}: Baseline muy bajo ({baseline:.2f}), rechazando")
                            continue

                        mult = pedidos_festivo / baseline if baseline > 0 else 1.0

                        if mult < 0.3 or mult > 10.0:
                            print(f"            {año}: Multiplicador fuera de rango ({mult:.2f}x), rechazando")
                            continue

                        if i == 0:
                            peso = 1.1
                            tag = "año anterior"
                        else:
                            peso = 1.0
                            tag = f"{i+1} años atrás"

                        multiplicadores_años.append({
                            'año': año,
                            'multiplicador': mult,
                            'peso': peso,
                            'pedidos': pedidos_festivo,
                            'baseline': baseline,
                            'n_dias': len(df_baseline),
                            'estrategia': estrategia
                        })

                        print(f"            {año} ({tag:15}): {pedidos_festivo:.1f} / {baseline:.1f} = {mult:.2f}x [peso: {peso}] ({estrategia})")

                    if len(multiplicadores_años) > 0:
                        suma_ponderada = sum([m['multiplicador'] * m['peso'] for m in multiplicadores_años])
                        suma_pesos = sum([m['peso'] for m in multiplicadores_años])
                        mult_ponderado = suma_ponderada / suma_pesos if suma_pesos > 0 else 1.0

                        multiplicadores[col_festivo][dia_mes][ventana] = {
                            'multiplicador': mult_ponderado,
                            'n_años': len(multiplicadores_años),
                            'detalle_años': multiplicadores_años
                        }

                        # Guardar también bajo clave de festivo móvil si aplica
                        producto_marc = getattr(self, 'producto_marca_actual', None)
                        clave_movil = self._get_festivo_movil_key(
                            list(festivos_por_dia_mes[dia_mes])[0]['fecha'],
                            producto_marc
                        )
                        if clave_movil:
                            if clave_movil not in multiplicadores[col_festivo]:
                                multiplicadores[col_festivo][clave_movil] = {}
                            multiplicadores[col_festivo][clave_movil][ventana] = {
                                'multiplicador': mult_ponderado,
                                'n_años': len(multiplicadores_años),
                                'detalle_años': multiplicadores_años
                            }

                        print(f"\n            ✅ Multiplicador ponderado: {mult_ponderado:.3f}x (basado en {len(multiplicadores_años)} años)")

        if len(multiplicadores) == 0:
            print(f"\n   ⚠️ No se calcularon multiplicadores en nivel 1 (sin festivos 300+ días)")
            print(f"      Intentando fallback jerárquico...")
            return self._calcular_multiplicadores_por_festivo_fallback()

        n_festivos_total = sum([len(mults) for mults in multiplicadores.values()])
        print(f"\n   ✅ Multiplicadores calculados para {len(multiplicadores)} tipos de festivos, {n_festivos_total} festivos específicos")

        return {
            'multiplicadores': multiplicadores,
            'nivel': 'tienda',
            'columnas_festivos': columnas_festivos_activas
        }

    def _calcular_multiplicadores_por_festivo_fallback(self):
        """
        Fallback jerárquico para multiplicadores de festivos.
        Niveles: Marca+Ciudad → Ciudad+Producto → Marca → Sin multiplicador

        Agregación: promedio ponderado por volumen de tienda para evitar que
        el número variable de tiendas activas distorsione el multiplicador.
        El peso de cada tienda es su promedio diario de pedidos en el histórico.
        """

        def _agregar_ponderado(df_nivel):
            """
            Para un subconjunto de df_global_dia (ya filtrado por marca/ciudad/etc),
            devuelve un df con una fila por fecha_promesa donde 'orden' es el
            promedio ponderado de pedidos entre tiendas — ponderado por el volumen
            promedio de cada tienda en el período completo.
            """
            # Peso por tienda = promedio diario histórico de esa tienda
            pesos_tienda = (
                df_nivel.groupby('Tienda')['orden']
                .mean()
                .rename('peso')
            )
            suma_pesos = pesos_tienda.sum()
            if suma_pesos <= 0:
                # Sin pesos válidos: media simple
                return df_nivel.groupby('fecha_promesa', as_index=False).agg({'orden': 'mean'})

            # Unir pesos al df
            df_con_peso = df_nivel.merge(
                pesos_tienda.reset_index(), on='Tienda', how='left'
            )
            df_con_peso['peso'] = df_con_peso['peso'].fillna(pesos_tienda.mean())

            # Promedio ponderado por fecha
            def _wpromedio(grp):
                w = grp['peso']
                return (grp['orden'] * w).sum() / w.sum() if w.sum() > 0 else grp['orden'].mean()

            resultado = (
                df_con_peso.groupby('fecha_promesa')
                .apply(_wpromedio)
                .reset_index()
            )
            resultado.columns = ['fecha_promesa', 'orden']
            return resultado

        def _construir_temp_sistema(df_nivel_dia, ciudad_ctx):
            """Crea el objeto temporal para llamar calcular_multiplicadores_por_festivo."""
            ts = type('obj', (object,), {
                'df_dia_historico': df_nivel_dia,
                'ciudad_actual': ciudad_ctx,
                'preparar_datos_con_ventanas_pago': self.preparar_datos_con_ventanas_pago,
                '_calcular_multiplicadores_por_festivo_fallback': lambda s: None,
                '_get_festivo_movil_key': staticmethod(self._get_festivo_movil_key),
                'producto_marca_actual': getattr(self, 'producto_marca_actual', None),
            })()
            return ts

        def _copiar_cols_contexto(df_nivel, df_nivel_dia):
            """Copia columnas de festivo y pago al df agregado por fecha."""
            for col in df_global_dia.columns:
                if col.startswith('festivo_') or col in ['tipo_pago_cat', 'dia_semana', COLUMNA_ES_CYBER, COLUMNA_CYBER]:
                    if col not in df_nivel_dia.columns:
                        col_data = df_nivel.groupby('fecha_promesa')[col].agg(_agg_contexto_col(col)).reset_index()
                        df_nivel_dia = df_nivel_dia.merge(col_data, on='fecha_promesa', how='left')
            return df_nivel_dia

        # ── Preparar data global a nivel día (tienda×fecha) ──────────────────
        df_global = getattr(self, 'df_completo_global', self.df_completo)

        if 'hora_dia' in df_global.columns:
            groupby_cols = ['fecha_promesa', 'Marca', 'Tienda', 'Ciudad']
            if 'Producto' in df_global.columns:
                groupby_cols.append('Producto')
            df_global_dia = df_global.groupby(groupby_cols, as_index=False).agg({'orden': 'sum'})
            for col in df_global.columns:
                if col.startswith('festivo_') or col in ['tipo_pago_cat', 'dia_semana', COLUMNA_ES_CYBER, COLUMNA_CYBER]:
                    if col not in df_global_dia.columns:
                        col_data = df_global.groupby('fecha_promesa')[col].agg(_agg_contexto_col(col)).reset_index()
                        df_global_dia = df_global_dia.merge(col_data, on='fecha_promesa', how='left')
        else:
            df_global_dia = df_global.copy()

        marca_actual   = getattr(self, 'marca_actual',   None)
        ciudad_actual  = getattr(self, 'ciudad_actual',  None)
        producto_actual = getattr(self, 'producto_actual', None)

        # ── NIVEL 2: MARCA + CIUDAD ───────────────────────────────────────────
        if marca_actual and ciudad_actual:
            print(f"\n🔄 Intentando NIVEL 2 - MARCA + CIUDAD ({marca_actual} en {ciudad_actual})...")
            df_nivel2 = df_global_dia[
                (df_global_dia['Marca'].str.upper() == marca_actual.upper()) &
                (df_global_dia['Ciudad'].str.upper() == ciudad_actual.upper())
            ]
            if len(df_nivel2) > 0:
                df_nivel2_dia = _agregar_ponderado(df_nivel2)
                df_nivel2_dia = _copiar_cols_contexto(df_nivel2, df_nivel2_dia)
                temp = _construir_temp_sistema(df_nivel2_dia, ciudad_actual)
                mult_n2 = self.calcular_multiplicadores_por_festivo.__func__(temp, df_nivel2_dia)
                if mult_n2 and 'multiplicadores' in mult_n2 and len(mult_n2['multiplicadores']) > 0:
                    mult_n2['nivel'] = 'marca_ciudad'
                    print(f"   ✅ NIVEL 2 exitoso")
                    return mult_n2

        # ── NIVEL 3: CIUDAD + PRODUCTO ────────────────────────────────────────
        if ciudad_actual and producto_actual and 'Producto' in df_global_dia.columns:
            print(f"\n🔄 Intentando NIVEL 3 - CIUDAD + PRODUCTO ({ciudad_actual} - {producto_actual})...")
            df_nivel3 = df_global_dia[
                (df_global_dia['Ciudad'].str.upper() == ciudad_actual.upper()) &
                (df_global_dia['Producto'].str.upper() == producto_actual.upper())
            ]
            if len(df_nivel3) > 0:
                df_nivel3_dia = _agregar_ponderado(df_nivel3)
                df_nivel3_dia = _copiar_cols_contexto(df_nivel3, df_nivel3_dia)
                temp = _construir_temp_sistema(df_nivel3_dia, ciudad_actual)
                mult_n3 = self.calcular_multiplicadores_por_festivo.__func__(temp, df_nivel3_dia)
                if mult_n3 and 'multiplicadores' in mult_n3 and len(mult_n3['multiplicadores']) > 0:
                    mult_n3['nivel'] = 'ciudad_producto'
                    print(f"   ✅ NIVEL 3 exitoso")
                    return mult_n3

        # ── NIVEL 4: MARCA ────────────────────────────────────────────────────
        if marca_actual:
            print(f"\n🔄 Intentando NIVEL 4 - MARCA ({marca_actual})...")
            df_nivel4 = df_global_dia[
                df_global_dia['Marca'].str.upper() == marca_actual.upper()
            ]
            if len(df_nivel4) > 0:
                df_nivel4_dia = _agregar_ponderado(df_nivel4)
                df_nivel4_dia = _copiar_cols_contexto(df_nivel4, df_nivel4_dia)
                # Nivel 4 es cross-ciudad → pasar ciudad_actual para que el filtro
                # de festivos regionales sea correcto en calcular_multiplicadores_por_festivo
                temp = _construir_temp_sistema(df_nivel4_dia, ciudad_actual)
                mult_n4 = self.calcular_multiplicadores_por_festivo.__func__(temp, df_nivel4_dia)
                if mult_n4 and 'multiplicadores' in mult_n4 and len(mult_n4['multiplicadores']) > 0:
                    mult_n4['nivel'] = 'marca'
                    print(f"   ✅ NIVEL 4 exitoso")
                    return mult_n4

        print(f"\n   ⚠️ No se pudieron calcular multiplicadores festivos en ningún nivel")
        return None

    def predecir_dias_futuros(self, dias_futuros=30, top_features=None, sheet_url=None):
        """Genera predicciones para los próximos N días a nivel HORA usando modelo ML"""
        
        print(f"\n{'='*70}")
        print(f"GENERANDO PREDICCIONES FUTURAS ({dias_futuros} días)")
        print(f"{'='*70}")
        
        if self.df_dia_historico is None or self.df_hora_historico is None:
            print("   ❌ No hay datos históricos. Ejecutar sistema completo primero.")
            return None
        
        if self.mejor_modelo_obj is None:
            print("   ❌ No hay modelo guardado. Ejecutar sistema completo primero.")
            return None
        
        # Verificar tipo de modelo
        es_ensemble = self.mejor_modelo_obj.get('es_ensemble', False)
        
        if es_ensemble:
            if not self.mejor_modelo_obj.get('modelos_base_con_modelo'):
                print("   ❌ Ensemble sin modelos base válidos.")
                return None
        else:
            if 'modelo' not in self.mejor_modelo_obj:
                print("   ❌ Modelo sin objeto 'modelo' guardado.")
                return None
        
        # ============================================================
        # PASO 0: CALCULAR MULTIPLICADORES CON FALLBACK JERÁRQUICO (SOLO 1 VEZ)
        # ============================================================
        
        if not hasattr(self, '_multiplicador_pago'):
            print(f"\n{'='*70}")
            print("CALCULANDO MULTIPLICADORES DE PAGO CON FALLBACK JERÁRQUICO")
            print(f"{'='*70}")
            
            # NIVEL 1: TIENDA ESPECÍFICA
            print(f"\n🔄 Intentando NIVEL 1 - TIENDA ESPECÍFICA...")
            
            mult_pago = self.calcular_multiplicadores_post_pago_dia_semana(self.df_dia_historico)
            
            if mult_pago and mult_pago.get('tipo') == 'post_pago_dia_semana':
                # ✅ Éxito con post_pago_dia_semana (captura ambos efectos)
                self._multiplicador_pago = mult_pago
                self._usar_dia_semana_base = False
                self._multiplicador_dia_semana = None
                
                print(f"\n   ✅ NIVEL 1 exitoso: POST_PAGO_DIA_SEMANA")
                print(f"      Captura día semana + ventana pago en un solo multiplicador")
            
            elif mult_pago and mult_pago.get('tipo') == 'ventana_pago':
                # ✅ Nivel 1 pero con ventana_pago (necesita día_semana)
                self._multiplicador_pago = mult_pago
                self._usar_dia_semana_base = True
                
                # Calcular día_semana del nivel 1 también
                self._multiplicador_dia_semana = self.calcular_multiplicadores_dia_semana(self.df_dia_historico)
                
                print(f"\n   ✅ NIVEL 1 exitoso: VENTANA_PAGO + DÍA_SEMANA")
                print(f"      Dos multiplicadores separados")
            
            else:
                # ❌ Nivel 1 falló, ir a NIVEL 2
                print(f"\n   ⚠️ NIVEL 1 falló, intentando fallback...")
                
                # Obtener df_completo_global
                df_global = getattr(self, 'df_completo_global', self.df_completo)
                
                if 'hora_dia' in df_global.columns:
                    # Agregar a nivel día
                    groupby_cols = ['fecha_promesa', 'Marca', 'Tienda', 'Ciudad']
                    if 'Producto' in df_global.columns:
                        groupby_cols.append('Producto')
                    
                    df_global_dia = df_global.groupby(groupby_cols, as_index=False).agg({
                        'orden': 'sum'
                    })
                    
                    # Copiar columnas necesarias
                    for col in ['tipo_pago_cat', 'dia_semana', 'festivo_nacional', COLUMNA_ES_CYBER, COLUMNA_CYBER]:
                        if col in df_global.columns:
                            col_data = df_global.groupby('fecha_promesa')[col].agg(_agg_contexto_col(col)).reset_index()
                            df_global_dia = df_global_dia.merge(col_data, on='fecha_promesa', how='left')
                else:
                    df_global_dia = df_global.copy()
                
                marca_actual = getattr(self, 'marca_actual', None)
                ciudad_actual = getattr(self, 'ciudad_actual', None)
                producto_actual = getattr(self, 'producto_actual', None)
                
                # NIVEL 2: MARCA + CIUDAD
                if marca_actual and ciudad_actual:
                    print(f"\n🔄 Intentando NIVEL 2 - MARCA + CIUDAD ({marca_actual} en {ciudad_actual})...")
                    
                    df_nivel2 = df_global_dia[
                        (df_global_dia['Marca'].str.upper() == marca_actual.upper()) &
                        (df_global_dia['Ciudad'].str.upper() == ciudad_actual.upper())
                    ]
                    
                    if len(df_nivel2) > 0:
                        # Agregar a nivel día (sumar todas las tiendas de marca+ciudad)
                        df_nivel2_dia = df_nivel2.groupby('fecha_promesa', as_index=False).agg({
                            'orden': 'sum'
                        })
                        
                        for col in ['tipo_pago_cat', 'dia_semana', 'festivo_nacional', COLUMNA_ES_CYBER, COLUMNA_CYBER]:
                            if col in df_nivel2.columns:
                                col_data = df_nivel2.groupby('fecha_promesa')[col].agg(_agg_contexto_col(col)).reset_index()
                                df_nivel2_dia = df_nivel2_dia.merge(col_data, on='fecha_promesa', how='left')
                        
                        # Crear instancia temporal para calcular
                        temp_sistema = type('obj', (object,), {
                            'df_dia_historico': df_nivel2_dia,
                            'preparar_datos_con_ventanas_pago': self.preparar_datos_con_ventanas_pago,
                            'calcular_multiplicadores_dia_semana': self.calcular_multiplicadores_dia_semana,
                            'calcular_multiplicadores_ventana_pago': self.calcular_multiplicadores_ventana_pago,
                            '_calcular_multiplicadores_post_pago_fallback': lambda *args: None,
                            '_calcular_multiplicadores_ventana_pago_fallback': lambda *args: None,
                            '_calcular_nivel_reciente': self._calcular_nivel_reciente,
                            '_calcular_factor_estacional_mensual': self._calcular_factor_estacional_mensual,
                            '_calcular_factor_estacional_con_fallback': self._calcular_factor_estacional_con_fallback,
                            'df_completo_global': getattr(self, 'df_completo_global', None),
                            'df_completo': getattr(self, 'df_completo', None),
                            'marca_actual': getattr(self, 'marca_actual', None),
                            'ciudad_actual': getattr(self, 'ciudad_actual', None),
                            'producto_marca_actual': getattr(self, 'producto_marca_actual', None),
                        })()
                        
                        mult_pago_n2 = self.calcular_multiplicadores_post_pago_dia_semana.__func__(temp_sistema, df_nivel2_dia)
                        
                        if mult_pago_n2 and mult_pago_n2.get('tipo') in ['post_pago_dia_semana', 'ventana_pago']:
                            self._multiplicador_pago = mult_pago_n2
                            self._multiplicador_pago['nivel'] = 'marca_ciudad'
                            
                            if mult_pago_n2.get('tipo') == 'ventana_pago':
                                self._usar_dia_semana_base = True
                                # Calcular día_semana del nivel 2
                                self._multiplicador_dia_semana = self.calcular_multiplicadores_dia_semana.__func__(temp_sistema, df_nivel2_dia)
                                if self._multiplicador_dia_semana:
                                    self._multiplicador_dia_semana['nivel'] = 'marca_ciudad'
                            else:
                                self._usar_dia_semana_base = False
                                self._multiplicador_dia_semana = None
                            
                            print(f"   ✅ NIVEL 2 exitoso: {mult_pago_n2['tipo'].upper()}")
                
                # NIVEL 3: PRODUCTO + CIUDAD
                if not hasattr(self, '_multiplicador_pago') and producto_actual and ciudad_actual and 'Producto' in df_global_dia.columns:
                    print(f"\n🔄 Intentando NIVEL 3 - PRODUCTO + CIUDAD ({producto_actual} en {ciudad_actual})...")
                    
                    df_nivel3 = df_global_dia[
                        (df_global_dia['Producto'].str.upper() == producto_actual.upper()) &
                        (df_global_dia['Ciudad'].str.upper() == ciudad_actual.upper())
                    ]
                    
                    if len(df_nivel3) > 0:
                        df_nivel3_dia = df_nivel3.groupby('fecha_promesa', as_index=False).agg({
                            'orden': 'sum'
                        })
                        
                        for col in ['tipo_pago_cat', 'dia_semana', 'festivo_nacional', COLUMNA_ES_CYBER, COLUMNA_CYBER]:
                            if col in df_nivel3.columns:
                                col_data = df_nivel3.groupby('fecha_promesa')[col].agg(_agg_contexto_col(col)).reset_index()
                                df_nivel3_dia = df_nivel3_dia.merge(col_data, on='fecha_promesa', how='left')
                        
                        temp_sistema = type('obj', (object,), {
                            'df_dia_historico': df_nivel3_dia,
                            'preparar_datos_con_ventanas_pago': self.preparar_datos_con_ventanas_pago,
                            'calcular_multiplicadores_dia_semana': self.calcular_multiplicadores_dia_semana,
                            'calcular_multiplicadores_ventana_pago': self.calcular_multiplicadores_ventana_pago,
                            '_calcular_multiplicadores_post_pago_fallback': lambda *args: None,
                            '_calcular_multiplicadores_ventana_pago_fallback': lambda *args: None,
                            '_calcular_nivel_reciente': self._calcular_nivel_reciente,
                            '_calcular_factor_estacional_mensual': self._calcular_factor_estacional_mensual,
                            '_calcular_factor_estacional_con_fallback': self._calcular_factor_estacional_con_fallback,
                            'df_completo_global': getattr(self, 'df_completo_global', None),
                            'df_completo': getattr(self, 'df_completo', None),
                            'marca_actual': getattr(self, 'marca_actual', None),
                            'ciudad_actual': getattr(self, 'ciudad_actual', None),
                            'producto_marca_actual': getattr(self, 'producto_marca_actual', None),
                        })()
                        
                        mult_pago_n3 = self.calcular_multiplicadores_post_pago_dia_semana.__func__(temp_sistema, df_nivel3_dia)
                        
                        if mult_pago_n3 and mult_pago_n3.get('tipo') in ['post_pago_dia_semana', 'ventana_pago']:
                            self._multiplicador_pago = mult_pago_n3
                            self._multiplicador_pago['nivel'] = 'producto_ciudad'
                            
                            if mult_pago_n3.get('tipo') == 'ventana_pago':
                                self._usar_dia_semana_base = True
                                self._multiplicador_dia_semana = self.calcular_multiplicadores_dia_semana.__func__(temp_sistema, df_nivel3_dia)
                                if self._multiplicador_dia_semana:
                                    self._multiplicador_dia_semana['nivel'] = 'producto_ciudad'
                            else:
                                self._usar_dia_semana_base = False
                                self._multiplicador_dia_semana = None
                            
                            print(f"   ✅ NIVEL 3 exitoso: {mult_pago_n3['tipo'].upper()}")
                
                # NIVEL 4: MARCA
                if not hasattr(self, '_multiplicador_pago') and marca_actual:
                    print(f"\n🔄 Intentando NIVEL 4 - MARCA ({marca_actual})...")
                    
                    df_nivel4 = df_global_dia[
                        df_global_dia['Marca'].str.upper() == marca_actual.upper()
                    ]
                    
                    if len(df_nivel4) > 0:
                        df_nivel4_dia = df_nivel4.groupby('fecha_promesa', as_index=False).agg({
                            'orden': 'sum'
                        })
                        
                        for col in ['tipo_pago_cat', 'dia_semana', 'festivo_nacional', COLUMNA_ES_CYBER, COLUMNA_CYBER]:
                            if col in df_nivel4.columns:
                                col_data = df_nivel4.groupby('fecha_promesa')[col].agg(_agg_contexto_col(col)).reset_index()
                                df_nivel4_dia = df_nivel4_dia.merge(col_data, on='fecha_promesa', how='left')
                        
                        temp_sistema = type('obj', (object,), {
                            'df_dia_historico': df_nivel4_dia,
                            'preparar_datos_con_ventanas_pago': self.preparar_datos_con_ventanas_pago,
                            'calcular_multiplicadores_dia_semana': self.calcular_multiplicadores_dia_semana,
                            'calcular_multiplicadores_ventana_pago': self.calcular_multiplicadores_ventana_pago,
                            '_calcular_multiplicadores_post_pago_fallback': lambda *args: None,
                            '_calcular_multiplicadores_ventana_pago_fallback': lambda *args: None,
                            '_calcular_nivel_reciente': self._calcular_nivel_reciente,
                            '_calcular_factor_estacional_mensual': self._calcular_factor_estacional_mensual,
                            '_calcular_factor_estacional_con_fallback': self._calcular_factor_estacional_con_fallback,
                            'df_completo_global': getattr(self, 'df_completo_global', None),
                            'df_completo': getattr(self, 'df_completo', None),
                            'marca_actual': getattr(self, 'marca_actual', None),
                            'ciudad_actual': getattr(self, 'ciudad_actual', None),
                            'producto_marca_actual': getattr(self, 'producto_marca_actual', None),
                        })()
                        
                        mult_pago_n4 = self.calcular_multiplicadores_post_pago_dia_semana.__func__(temp_sistema, df_nivel4_dia)
                        
                        if mult_pago_n4 and mult_pago_n4.get('tipo') in ['post_pago_dia_semana', 'ventana_pago']:
                            self._multiplicador_pago = mult_pago_n4
                            self._multiplicador_pago['nivel'] = 'marca'
                            
                            if mult_pago_n4.get('tipo') == 'ventana_pago':
                                self._usar_dia_semana_base = True
                                self._multiplicador_dia_semana = self.calcular_multiplicadores_dia_semana.__func__(temp_sistema, df_nivel4_dia)
                                if self._multiplicador_dia_semana:
                                    self._multiplicador_dia_semana['nivel'] = 'marca'
                            else:
                                self._usar_dia_semana_base = False
                                self._multiplicador_dia_semana = None
                            
                            print(f"   ✅ NIVEL 4 exitoso: {mult_pago_n4['tipo'].upper()}")
                
                # Sin éxito en ningún nivel
                if not hasattr(self, '_multiplicador_pago'):
                    print(f"\n   ⚠️ No se pudo calcular multiplicador de pago en ningún nivel")
                    print(f"      Solo se aplicarán multiplicadores de festivos")
                    self._multiplicador_pago = None
                    self._usar_dia_semana_base = False
                    self._multiplicador_dia_semana = None
        
        # 0b. Multiplicador por festivo específico ponderado (SIEMPRE se calcula)
        if not hasattr(self, '_multiplicadores_festivos'):
            self._multiplicadores_festivos = self.calcular_multiplicadores_por_festivo(self.df_dia_historico)

        # 0c. Multiplicador Cyber (tienda → marca). None si no hay historia Cyber.
        if not hasattr(self, '_multiplicador_cyber'):
            try:
                self._multiplicador_cyber = self.calcular_multiplicador_cyber(self.df_dia_historico)
            except Exception as e:
                print(f"   ⚠️ Error calculando multiplicador Cyber (se continúa sin él): {e}")
                self._multiplicador_cyber = None

        # 0d. Multiplicador Black week (alineado al Black Friday). None si no hay historia.
        if not hasattr(self, '_multiplicador_black'):
            try:
                self._multiplicador_black = self.calcular_multiplicador_black(self.df_dia_historico)
            except Exception as e:
                print(f"   ⚠️ Error calculando multiplicador Black week (se usa el Cyber general): {e}")
                self._multiplicador_black = None

        # Fecha de inicio del horizonte futuro.
        # Por defecto = último día del histórico de esta tienda.
        # Si la tienda viene de una fuente MANUAL atrasada (p. ej. 'Pedidos
        # tottus'), se ancla a la fecha global para que prediga el MISMO rango
        # que el resto. Los días sin cargar NO se cuentan como cero: el nivel
        # base se sigue calculando con el último dato realmente disponible.
        fecha_hist_max = self.df_dia_historico['fecha_promesa'].max()
        fecha_inicio = fecha_hist_max

        _ancla = getattr(self, 'fecha_ancla_futuro', None)
        if _ancla is not None and pd.notna(_ancla):
            _ancla = pd.Timestamp(_ancla)
            if _ancla > fecha_inicio:
                _dias_sin_carga = (_ancla - fecha_hist_max).days
                print(f"\n   📌 Fuente atrasada {_dias_sin_carga} día(s): último dato "
                      f"{fecha_hist_max.strftime('%Y-%m-%d')} → horizonte anclado a "
                      f"{_ancla.strftime('%Y-%m-%d')}")
                print(f"      (los días sin cargar NO se tratan como cero pedidos; "
                      f"se usa el último dato disponible como el más reciente)")
                fecha_inicio = _ancla

        print(f"\n   Última fecha histórica: {fecha_hist_max.strftime('%Y-%m-%d')}")
        print(f"   Inicio del horizonte futuro: {fecha_inicio.strftime('%Y-%m-%d')}")
        
        # ============================================================
        # PASO 1: CARGAR PARÁMETROS DE LA HOJA
        # ============================================================
        df_futuro = None
        
        if sheet_url:
            df_futuro = self.cargar_parametros_futuros(sheet_url, fecha_inicio, dias_futuros)
        
        if df_futuro is None or len(df_futuro) == 0:
            print("\n   ⚠️ No se encontraron parámetros, usando calendario generado")
            df_futuro = self.generar_calendario_futuro(fecha_inicio, dias_futuros)
        
        # ============================================================
        # PASO 1b: Aplicar reglas de pago a futuro
        # ============================================================
        df_futuro = self.aplicar_reglas_pago_a_futuro(df_futuro)
        
        # Marcar ventanas pago en futuro
        df_futuro = df_futuro.sort_values('fecha_promesa').reset_index(drop=True)
        df_futuro['ventana_pago'] = 'normal'
        
        for i in range(len(df_futuro)):
            if df_futuro.iloc[i]['tipo_pago_cat'] in ['quincena', 'fin_mes', 'gratificacion']:
                # PRE-pago (7 días antes)
                for j in range(max(0, i-7), i):
                    dias_antes = i - j
                    if dias_antes <= 2:
                        df_futuro.iloc[j, df_futuro.columns.get_loc('ventana_pago')] = 'pre_pago_inmediato'
                    elif df_futuro.iloc[j, df_futuro.columns.get_loc('ventana_pago')] == 'normal':
                        df_futuro.iloc[j, df_futuro.columns.get_loc('ventana_pago')] = 'pre_pago'
                
                # Día pago
                df_futuro.iloc[i, df_futuro.columns.get_loc('ventana_pago')] = 'dia_pago'
                
                # POST-pago (6 días después)
                for j in range(i+1, min(i+7, len(df_futuro))):
                    if df_futuro.iloc[j, df_futuro.columns.get_loc('ventana_pago')] == 'normal':
                        df_futuro.iloc[j, df_futuro.columns.get_loc('ventana_pago')] = 'post_pago'
        
        # ============================================================
        # PASO 2: AGREGAR FEATURES HISTÓRICOS PROYECTADOS
        # ============================================================
        df_futuro = self.agregar_features_historicos_a_futuro(df_futuro, self.df_dia_historico)
        
        # ============================================================
        # PASO 3: AGREGAR capacidad_mes
        # ============================================================
        df_futuro['capacidad_mes'] = self.calcular_capacidad_mes(df_futuro)
        
        # ============================================================
        # DIAGNÓSTICO DETALLADO ANTES DE PREDICCIÓN
        # ============================================================
        print(f"\n{'='*70}")
        print("🔍 DIAGNÓSTICO PRE-PREDICCIÓN")
        print(f"{'='*70}")
        
        print(f"\n1️⃣ Primeras 5 filas de df_futuro (columnas clave):")
        cols_ver = ['fecha_promesa', 'dia_semana', 'mes', 'tipo_pago_cat', 'ventana_pago']
        cols_disponibles = [c for c in cols_ver if c in df_futuro.columns]
        print(df_futuro[cols_disponibles].head(5).to_string(index=False))
        
        print(f"\n2️⃣ Distribución de ventanas pago:")
        if 'ventana_pago' in df_futuro.columns:
            ventanas_count = df_futuro['ventana_pago'].value_counts()
            for ventana, count in ventanas_count.items():
                print(f"   {ventana}: {count} días")
        
        print(f"\n3️⃣ Días de pago en el período:")
        if 'tipo_pago_cat' in df_futuro.columns:
            dias_pago = df_futuro[df_futuro['tipo_pago_cat'].isin(['quincena', 'fin_mes', 'gratificacion'])]
            if len(dias_pago) > 0:
                print(f"   Total: {len(dias_pago)} días")
                for _, row in dias_pago.iterrows():
                    print(f"      {row['fecha_promesa'].strftime('%Y-%m-%d')}: {row['tipo_pago_cat']}")
            else:
                print("   ⚠️ NO SE DETECTARON DÍAS DE PAGO")
        
        print(f"{'='*70}\n")

        # ============================================================
        # PASO 4: PREDICCIÓN BASE = nivel_reciente × multiplicadores
        # El ML corre en paralelo (si está disponible) para su propia hoja.
        # ============================================================
        print(f"\n{'='*60}")
        print(f"CALCULANDO NIVEL RECIENTE Y PREDICCIÓN ML PARALELA")
        print(f"{'='*60}")

        # -- Nivel reciente: ancla absoluta al nivel actual de la tienda --
        # mes_objetivo = mes del primer día del horizonte (para escalar nivel_norm)
        mes_objetivo = int(df_futuro['fecha_promesa'].min().month) if len(df_futuro) > 0 else None
        nivel_reciente = self._calcular_nivel_reciente(self.df_dia_historico, mes_objetivo=mes_objetivo)

        # Guardar factor estacional y nivel_norm para aplicar por día en el loop.
        # Esto permite que días de marzo usen factor(3) y días de abril factor(4),
        # en lugar de que todos usen el factor del primer día del horizonte.
        try:
            _factor_est, _ = self._calcular_factor_estacional_con_fallback(self.df_dia_historico)
        except Exception as e:
            print(f"   ⚠️ Factor estacional no disponible para ajuste por día: {e}")
            _factor_est = None

        if _factor_est and mes_objetivo:
            _factor_mes_obj = _factor_est.get(mes_objetivo, 1.0)
            _nivel_norm = nivel_reciente / _factor_mes_obj if _factor_mes_obj > 0 else nivel_reciente
        else:
            _factor_est = None
            _nivel_norm = nivel_reciente

        # Inicializar predicción base por día: nivel_norm × factor(mes_del_día)
        y_pred_dia = np.array([
            _nivel_norm * (_factor_est.get(int(row['fecha_promesa'].month), 1.0) if _factor_est else 1.0)
            for _, row in df_futuro.iterrows()
        ], dtype=float)

        print(f"   nivel_reciente (mes {mes_objetivo}): {nivel_reciente:.1f} ped/día")
        if _factor_est:
            print(f"   nivel_norm (base anual): {_nivel_norm:.1f} ped/día")
            meses_en_horizonte = df_futuro['fecha_promesa'].dt.month.unique()
            for mes in sorted(meses_en_horizonte):
                f = _factor_est.get(int(mes), 1.0)
                print(f"   → mes {mes:02d}: nivel_base = {_nivel_norm * f:.1f} (factor={f:.3f}x)")

        # -- ML paralelo: corre igual que antes, resultado va a hoja separada --
        y_pred_ml = self._predecir_con_mejor_modelo(df_futuro)
        if y_pred_ml is None:
            print(f"   ⚠️ ML no disponible para paralelo — hoja ML no se generará")
            y_pred_ml = np.zeros(len(df_futuro), dtype=float)
            ml_disponible = False
        else:
            ml_disponible = True
            print(f"   ML paralelo: promedio = {y_pred_ml.mean():.1f} ped/día")

        # Guardar ambos antes de aplicar multiplicadores (para hojas de diagnóstico)
        y_pred_dia_baseline = y_pred_dia.copy()   # nivel_reciente puro, sin multiplicadores
        y_pred_ml_pre_mult  = y_pred_ml.copy()    # ML puro, sin multiplicadores

        # ============================================================
        # PASO 4a: APLICAR MULTIPLICADORES
        # ============================================================

        print(f"\n{'='*60}")
        print("APLICANDO MULTIPLICADORES")
        print(f"{'='*60}")

        ajustes_aplicados = []
        mult_debug_por_dia = {}  # {date: {Baseline_Dia, Mult_Dia_Semana, Mult_Ventana_Pago, Mult_Festivo, Mult_Cyber, Mult_Total, Estrategia_Mult}}

        # Días Cyber del horizonte y su posición dentro del evento (día 1, 2, 3...)
        if COLUMNA_ES_CYBER in df_futuro.columns:
            _fechas_cyber_fut = df_futuro.loc[
                pd.to_numeric(df_futuro[COLUMNA_ES_CYBER], errors='coerce').fillna(0).astype(int) == 1,
                'fecha_promesa'
            ]
        else:
            _fechas_cyber_fut = pd.Series([], dtype='datetime64[ns]')
        # Black week del horizonte (alineada al Black Friday): se mide aparte del resto de Cyber
        _cy_fut_set = {pd.Timestamp(f).normalize() for f in _fechas_cyber_fut}
        _offset_black_fut = {}
        for _f in pd.to_datetime(df_futuro['fecha_promesa']).dt.normalize().unique():
            _o = _offset_black(_f, _cy_fut_set)
            if _o is not None:
                _offset_black_fut[pd.Timestamp(_f).normalize()] = _o
        if _offset_black_fut:
            print(f"\n   🖤 Black week en el horizonte: " + ", ".join(
                f"{f.strftime('%Y-%m-%d')} (BF {o:+d})" for f, o in sorted(_offset_black_fut.items())))
            if not getattr(self, '_multiplicador_black', None):
                print("      ⚠️ Sin historia de Black week: esos días usan el multiplicador Cyber general")
        _fechas_cyber_fut = pd.Series([f for f in _fechas_cyber_fut
                                       if pd.Timestamp(f).normalize() not in _offset_black_fut], dtype='datetime64[ns]')
        _posicion_cyber_fut = self._posicion_en_evento_cyber(_fechas_cyber_fut) if len(_fechas_cyber_fut) > 0 else {}
        if len(_posicion_cyber_fut) > 0:
            print(f"\n   🛒 Días Cyber en el horizonte: {len(_posicion_cyber_fut)} "
                  f"({', '.join(f.strftime('%Y-%m-%d') for f in sorted(_posicion_cyber_fut))})")
            if not self._multiplicador_cyber:
                print(f"      ⚠️ Sin multiplicador Cyber (sin historia Cyber en tienda ni marca): "
                      f"esos días se estiman como días normales")

        # ✅ FIX: Usar enumerate() para tener índice secuencial
        for i, (_, row) in enumerate(df_futuro.iterrows()):
            fecha = row['fecha_promesa']
            dia_semana = row['dia_semana']
            ventana = row.get('ventana_pago', 'normal')
            dia_mes = f"{fecha.day:02d}-{fecha.month:02d}"

            # Tracking de multiplicadores para diagnóstico en predicciones_hora
            _mult_dia  = 1.0
            _mult_vent = 1.0
            _mult_fest = 1.0
            _mult_cyber = 1.0
            _estrategia = 'sin_mult'
            
            # Verificar si es festivo
            es_festivo = False
            tipo_festivo = None
            
            if self._multiplicadores_festivos and 'columnas_festivos' in self._multiplicadores_festivos:
                for col_festivo in self._multiplicadores_festivos['columnas_festivos']:
                    if col_festivo in row.index:
                        valor = row[col_festivo]
                        if pd.notna(valor) and valor not in ['ninguno', '0', '', 'nan']:
                            es_festivo = True
                            tipo_festivo = col_festivo
                            break
            
            if es_festivo:
                # ========================================
                # FESTIVO: primero aplica día semana + ventana (igual que día normal),
                # luego aplica multiplicador festivo encima.
                # El mult festivo captura "cuánto más que un día normal de ese mismo
                # día de semana" — por eso necesita la base del día semana primero.
                # ========================================

                valor_original = y_pred_dia[i]
                mult_total_base = 1.0

                # PASO A: multiplicador día semana + ventana (mismo flujo que no-festivo)
                if self._multiplicador_pago and self._multiplicador_pago.get('tipo') == 'post_pago_dia_semana':
                    mults_pago = self._multiplicador_pago.get('multiplicadores', {})
                    if dia_semana in mults_pago and len(mults_pago[dia_semana]) > 0:
                        if ventana in mults_pago[dia_semana]:
                            mult_base = mults_pago[dia_semana][ventana]
                        elif 'normal' in mults_pago[dia_semana]:
                            mult_base = mults_pago[dia_semana]['normal']
                        else:
                            primera_ventana = list(mults_pago[dia_semana].keys())[0]
                            mult_base = mults_pago[dia_semana][primera_ventana]
                        y_pred_dia[i] *= mult_base
                        y_pred_ml[i]  *= mult_base
                        mult_total_base *= mult_base
                        _mult_dia   = mult_base  # dia+ventana combinados en un solo mult
                        _estrategia = 'post_pago_dia_semana (ventana incluida en Mult_Dia_Semana)'

                elif self._multiplicador_pago and self._multiplicador_pago.get('tipo') == 'ventana_pago':
                    if self._multiplicador_dia_semana and 'multiplicadores' in self._multiplicador_dia_semana:
                        mult_dia = self._multiplicador_dia_semana['multiplicadores'].get(dia_semana, 1.0)
                        y_pred_dia[i] *= mult_dia
                        y_pred_ml[i]  *= mult_dia
                        mult_total_base *= mult_dia
                        _mult_dia = mult_dia
                    mults_ventana = self._multiplicador_pago.get('multiplicadores', {})
                    if ventana in mults_ventana:
                        mult_ventana = mults_ventana[ventana]
                        y_pred_dia[i] *= mult_ventana
                        y_pred_ml[i]  *= mult_ventana
                        mult_total_base *= mult_ventana
                        _mult_vent = mult_ventana
                    _estrategia = 'dia+ventana'

                # PASO B: multiplicador festivo encima
                mult_fest = None
                n_años = 0
                ventana_label = ventana

                if self._multiplicadores_festivos and 'multiplicadores' in self._multiplicadores_festivos:
                    mults = self._multiplicadores_festivos['multiplicadores']
                    if tipo_festivo in mults:
                        # Buscar por dd-mm exacto primero, luego por clave móvil
                        producto_marc = getattr(self, 'producto_marca_actual', None)
                        clave_movil = self._get_festivo_movil_key(fecha, producto_marc)
                        if dia_mes in mults[tipo_festivo]:
                            mults_ventanas = mults[tipo_festivo][dia_mes]
                            if ventana in mults_ventanas:
                                mult_fest = mults_ventanas[ventana]['multiplicador']
                                n_años = mults_ventanas[ventana]['n_años']
                            else:
                                primera_ventana = list(mults_ventanas.keys())[0]
                                mult_fest = mults_ventanas[primera_ventana]['multiplicador']
                                n_años = mults_ventanas[primera_ventana]['n_años']
                                ventana_label = f"{ventana}→{primera_ventana}"
                        elif clave_movil and clave_movil in mults[tipo_festivo]:
                            # Fallback: festivo móvil — misma posición relativa año anterior
                            mults_ventanas = mults[tipo_festivo][clave_movil]
                            if ventana in mults_ventanas:
                                mult_fest = mults_ventanas[ventana]['multiplicador']
                                n_años = mults_ventanas[ventana]['n_años']
                            else:
                                primera_ventana = list(mults_ventanas.keys())[0]
                                mult_fest = mults_ventanas[primera_ventana]['multiplicador']
                                n_años = mults_ventanas[primera_ventana]['n_años']
                                ventana_label = f"{ventana}→{primera_ventana}"
                            ventana_label = f"{ventana_label} [móvil:{clave_movil}]"

                if mult_fest:
                    y_pred_dia[i] *= mult_fest
                    y_pred_ml[i]  *= mult_fest
                    _mult_fest = mult_fest
                    ajustes_aplicados.append({
                        'fecha': fecha.date(),
                        'tipo': f'FESTIVO {tipo_festivo.replace("festivo_", "")} {dia_mes}',
                        'ventana': ventana_label,
                        'antes': valor_original,
                        'despues': y_pred_dia[i],
                        'mult': mult_total_base * mult_fest,
                        'n_años': n_años
                    })
                elif mult_total_base != 1.0:
                    # Se aplicó mult día semana pero no había mult festivo — registrar igual
                    ajustes_aplicados.append({
                        'fecha': fecha.date(),
                        'tipo': f'FESTIVO SIN MULT {tipo_festivo.replace("festivo_", "")} {dia_mes} (solo día semana)',
                        'ventana': ventana_label,
                        'antes': valor_original,
                        'despues': y_pred_dia[i],
                        'mult': mult_total_base,
                        'n_años': 0
                    })
            
            else:
                # ========================================
                # NO FESTIVO: Depende de la estrategia
                # ========================================
                
                if self._multiplicador_pago and self._multiplicador_pago.get('tipo') == 'post_pago_dia_semana':
                    # ========================================
                    # ESTRATEGIA: post_pago_dia_semana
                    # Un solo multiplicador que captura día+ventana
                    # ========================================
                    mults_pago = self._multiplicador_pago.get('multiplicadores', {})
                    
                    if dia_semana in mults_pago and len(mults_pago[dia_semana]) > 0:
                        ventana_label = ventana
                        mult = None
                        
                        # Buscar multiplicador para esta ventana
                        if ventana in mults_pago[dia_semana]:
                            mult = mults_pago[dia_semana][ventana]
                        elif 'normal' in mults_pago[dia_semana]:
                            # Fallback a ventana normal
                            mult = mults_pago[dia_semana]['normal']
                            ventana_label = f"{ventana}→normal"
                        else:
                            # Fallback a primera ventana disponible
                            primera_ventana = list(mults_pago[dia_semana].keys())[0]
                            mult = mults_pago[dia_semana][primera_ventana]
                            ventana_label = f"{ventana}→{primera_ventana}"
                        
                        if mult:
                            valor_antes = y_pred_dia[i]  # ✅ Usar i
                            y_pred_dia[i] *= mult
                            y_pred_ml[i]  *= mult
                            valor_despues = y_pred_dia[i]
                            _mult_dia   = mult  # dia+ventana combinados en un solo mult
                            _estrategia = 'post_pago_dia_semana (ventana incluida en Mult_Dia_Semana)'
                            
                            nivel_str = self._multiplicador_pago.get('nivel', 'tienda')
                            
                            # Guardar algunos ejemplos
                            if len([a for a in ajustes_aplicados if a['tipo'].startswith('POST_PAGO_DÍA')]) < 10:
                                ajustes_aplicados.append({
                                    'fecha': fecha.date(),
                                    'tipo': f'POST_PAGO_DÍA ({dia_semana}) [{nivel_str}]',
                                    'ventana': ventana_label,
                                    'antes': valor_antes,
                                    'despues': valor_despues,
                                    'mult': mult
                                })
                
                elif self._multiplicador_pago and self._multiplicador_pago.get('tipo') == 'ventana_pago':
                    # ========================================
                    # ESTRATEGIA: ventana_pago + día_semana
                    # Dos multiplicadores separados
                    # ========================================
                    
                    valor_original = y_pred_dia[i]  # ✅ Usar i
                    mult_total = 1.0
                    
                    # Primero: día_semana
                    if self._multiplicador_dia_semana and 'multiplicadores' in self._multiplicador_dia_semana:
                        mults_dia = self._multiplicador_dia_semana['multiplicadores']
                        
                        if dia_semana in mults_dia:
                            mult_dia = mults_dia[dia_semana]
                            y_pred_dia[i] *= mult_dia
                            y_pred_ml[i]  *= mult_dia
                            mult_total *= mult_dia
                            _mult_dia = mult_dia
                    
                    # Segundo: ventana_pago
                    mults_ventana = self._multiplicador_pago.get('multiplicadores', {})
                    
                    if ventana in mults_ventana:
                        mult_ventana = mults_ventana[ventana]
                        y_pred_dia[i] *= mult_ventana
                        y_pred_ml[i]  *= mult_ventana
                        mult_total *= mult_ventana
                        _mult_vent = mult_ventana
                    
                    _estrategia = 'dia+ventana'
                    
                    if mult_total != 1.0:
                        nivel_str = self._multiplicador_pago.get('nivel', 'tienda')
                        
                        # Guardar algunos ejemplos
                        if len([a for a in ajustes_aplicados if a['tipo'].startswith('DÍA+VENTANA')]) < 10:
                            ajustes_aplicados.append({
                                'fecha': fecha.date(),
                                'tipo': f'DÍA+VENTANA ({dia_semana}) [{nivel_str}]',
                                'ventana': ventana,
                                'antes': valor_original,
                                'despues': y_pred_dia[i],
                                'mult': mult_total
                            })
                
                # Si no hay multiplicador de pago, no se aplica nada a días normales
                # (solo festivos tendrán ajustes)

            # ========================================
            # CYBER: se aplica ENCIMA de día semana / ventana / festivo.
            # El multiplicador mide "cuánto más que un día normal igual",
            # por eso va después de la base del día.
            # ========================================
            _off_bf = _offset_black_fut.get(pd.Timestamp(fecha).normalize())
            if _off_bf is not None and getattr(self, '_multiplicador_black', None):
                # BLACK WEEK: factor del mismo día respecto al Black Friday del año anterior
                mult_b = self._obtener_mult_black(_off_bf)
                valor_antes_cyber = y_pred_dia[i]
                y_pred_dia[i] *= mult_b
                y_pred_ml[i]  *= mult_b
                _mult_cyber = mult_b
                _estrategia = f"{_estrategia}+black_week" if _estrategia != 'sin_mult' else 'black_week'
                ajustes_aplicados.append({
                    'fecha': fecha.date(),
                    'tipo': f"BLACK WEEK BF{_off_bf:+d} [{self._multiplicador_black.get('nivel', 'tienda')}]",
                    'ventana': ventana,
                    'antes': valor_antes_cyber,
                    'despues': y_pred_dia[i],
                    'mult': mult_b,
                    'n_años': 1
                })
            elif _es_fila_cyber(row) or _off_bf is not None:
                _pos = _posicion_cyber_fut.get(pd.Timestamp(fecha).normalize(), 1)
                mult_c = self._obtener_mult_cyber(_pos)
                valor_antes_cyber = y_pred_dia[i]
                if mult_c:
                    y_pred_dia[i] *= mult_c
                    y_pred_ml[i]  *= mult_c
                    _mult_cyber = mult_c
                    _estrategia = f"{_estrategia}+cyber" if _estrategia != 'sin_mult' else 'cyber'
                    ajustes_aplicados.append({
                        'fecha': fecha.date(),
                        'tipo': f"CYBER día {_pos} [{self._multiplicador_cyber.get('nivel', 'tienda')}]",
                        'ventana': ventana,
                        'antes': valor_antes_cyber,
                        'despues': y_pred_dia[i],
                        'mult': mult_c,
                        'n_años': self._multiplicador_cyber.get('n_eventos', 0)
                    })
                else:
                    ajustes_aplicados.append({
                        'fecha': fecha.date(),
                        'tipo': f"CYBER SIN MULT día {_pos} (sin historia Cyber)",
                        'ventana': ventana,
                        'antes': valor_antes_cyber,
                        'despues': y_pred_dia[i],
                        'mult': 1.0,
                        'n_años': 0
                    })

            # Registrar multiplicadores de este día para columnas de diagnóstico
            mult_debug_por_dia[fecha.date()] = {
                'Baseline_Dia':       round(float(y_pred_dia_baseline[i]), 4),
                'Mult_Dia_Semana':    round(_mult_dia,  4),
                'Mult_Ventana_Pago':  round(_mult_vent, 4),
                'Mult_Festivo':       round(_mult_fest, 4),
                'Mult_Cyber':         round(_mult_cyber, 4),
                'Mult_Total':         round(_mult_dia * _mult_vent * _mult_fest * _mult_cyber, 4),
                'Estrategia_Mult':    _estrategia
            }
        
        # Mostrar ajustes
        if ajustes_aplicados:
            print(f"\n   📊 AJUSTES APLICADOS:")
            
            # Separar festivos, cyber y días normales
            ajustes_festivos = [a for a in ajustes_aplicados if a['tipo'].startswith('FESTIVO')]
            ajustes_cyber    = [a for a in ajustes_aplicados if a['tipo'].startswith('CYBER')]
            ajustes_normales = [a for a in ajustes_aplicados
                                if not a['tipo'].startswith('FESTIVO') and not a['tipo'].startswith('CYBER')]

            if ajustes_festivos:
                print(f"\n      🎉 FESTIVOS ({len(ajustes_festivos)}):")
                for aj in ajustes_festivos:
                    n_años_str = f"[{aj.get('n_años', 0)} años]" if 'n_años' in aj else ""
                    print(f"         {aj['fecha']} {aj['tipo']:40} {aj['ventana']:15} → {aj['antes']:.1f} × {aj['mult']:.3f} = {aj['despues']:.1f} {n_años_str}")

            if ajustes_cyber:
                print(f"\n      🛒 CYBER ({len(ajustes_cyber)}):")
                for aj in ajustes_cyber:
                    n_ev_str = f"[{aj.get('n_años', 0)} evento(s) hist.]" if aj.get('n_años', 0) else ""
                    print(f"         {aj['fecha']} {aj['tipo']:40} {aj['ventana']:15} → {aj['antes']:.1f} × {aj['mult']:.3f} = {aj['despues']:.1f} {n_ev_str}")
            
            if ajustes_normales:
                print(f"\n      📅 DÍAS NORMALES (ejemplos):")
                for aj in ajustes_normales:
                    print(f"         {aj['fecha']} {aj['tipo']:45} {aj['ventana']:15} → {aj['antes']:.1f} × {aj['mult']:.2f} = {aj['despues']:.1f}")
        else:
            print(f"\n   ⚠️ No se aplicaron multiplicadores (solo predicción base ML)")

        # ============================================================
        # RESUMEN FINAL
        # ============================================================
        total_predicho_dia = y_pred_dia.sum()

        print(f"\n{'='*60}")
        print("RESUMEN DE PREDICCIONES")
        print(f"{'='*60}")
        print(f"   Total predicho (DÍA): {total_predicho_dia:.0f} pedidos")
        print(f"   Promedio por día: {y_pred_dia.mean():.1f} pedidos")
        print(f"   Rango: [{y_pred_dia.min():.1f}, {y_pred_dia.max():.1f}]")
        
        # ── Registrar info de festivos para columnas de diagnóstico en Resumen ──
        cols_fest_fut = [c for c in df_futuro.columns if c.startswith('festivo_')]
        fechas_festivo_futuro = set()
        for _, _frow in df_futuro.iterrows():
            for _col in cols_fest_fut:
                _val = _frow.get(_col, 'ninguno')
                if pd.notna(_val) and str(_val).strip() not in ('ninguno', '0', '', 'nan'):
                    fechas_festivo_futuro.add(_frow['fecha_promesa'].date())
                    break
        fechas_con_mult = {
            aj['fecha'] for aj in ajustes_aplicados
            if aj['tipo'].startswith('FESTIVO ') and 'SIN MULT' not in aj['tipo']
        }
        self._info_festivos_aplicados = {
            'nivel': (self._multiplicadores_festivos.get('nivel', 'Sin datos')
                      if self._multiplicadores_festivos else 'Sin datos'),
            'festivos_futuros_total':    len(fechas_festivo_futuro),
            'festivos_futuros_con_mult': len(fechas_con_mult),
            'festivos_futuros_sin_mult': len(fechas_festivo_futuro - fechas_con_mult),
        }
        self._mult_debug_por_dia = mult_debug_por_dia

        # ── Info Cyber para columnas de diagnóstico en Resumen ──
        _mc = self._multiplicador_cyber or {}
        self._info_cyber_aplicado = {
            'nivel':            _mc.get('nivel', 'Sin datos') if _mc else 'Sin datos',
            'multiplicador':    round(float(_mc.get('multiplicador', 1.0)), 3) if _mc else None,
            'n_eventos_hist':   _mc.get('n_eventos', 0) if _mc else 0,
            'dias_horizonte':   len(_posicion_cyber_fut),
            'dias_con_mult':    len([a for a in ajustes_aplicados
                                     if a['tipo'].startswith('CYBER') and 'SIN MULT' not in a['tipo']]),
        }

        # PASO 5: CREAR DATAFRAME DE PREDICCIONES DÍA
        df_pred_dia = df_futuro[['fecha_promesa', 'dia_semana', 'mes']].copy()
        df_pred_dia['pedidos_predichos_dia'] = y_pred_dia

        # BASELINE SIN MULTIPLICADORES — para diagnóstico
        df_pred_dia_baseline = df_futuro[['fecha_promesa', 'dia_semana', 'mes']].copy()
        df_pred_dia_baseline['pedidos_predichos_dia'] = y_pred_dia_baseline
        
        for col in ['tipo_pago_cat', 'ventana_pago', 'dia_pago', COLUMNA_ES_CYBER, COLUMNA_CYBER]:
            if col in df_futuro.columns:
                df_pred_dia[col] = df_futuro[col].values
                df_pred_dia_baseline[col] = df_futuro[col].values
        
        # Copiar columnas de festivos
        if self._multiplicadores_festivos and 'columnas_festivos' in self._multiplicadores_festivos:
            for col in self._multiplicadores_festivos['columnas_festivos']:
                if col in df_futuro.columns:
                    df_pred_dia[col] = df_futuro[col].values
                    df_pred_dia_baseline[col] = df_futuro[col].values
        
        # Contar festivos y días especiales
        n_festivos = 0
        if self._multiplicadores_festivos and 'columnas_festivos' in self._multiplicadores_festivos:
            for col in self._multiplicadores_festivos['columnas_festivos']:
                if col in df_pred_dia.columns:
                    n_festivos += (~df_pred_dia[col].isin(['ninguno', '0', '', 'nan']) & df_pred_dia[col].notna()).sum()
        
        n_dias_pago = (df_pred_dia['tipo_pago_cat'].isin(['quincena', 'fin_mes', 'gratificacion'])).sum() if 'tipo_pago_cat' in df_pred_dia.columns else 0
        
        print(f"\n   Contexto de días futuros:")
        print(f"      Días festivos: {n_festivos}")
        print(f"      Días de pago: {n_dias_pago}")
        
        # PASO 6: DISTRIBUIR EN VENTANAS
        print(f"\n   Distribuyendo en ventanas...")
        df_pred_vent = self.distribuir_en_ventanas_similares(
            self.df_hora_historico, 
            df_pred_dia, 
            top_features if top_features else []
        )

        # Baseline: nivel_reciente puro sin multiplicadores
        df_pred_vent_baseline = self.distribuir_en_ventanas_similares(
            self.df_hora_historico,
            df_pred_dia_baseline,
            top_features if top_features else []
        )

        # ML paralelo: ML × mismo set de multiplicadores
        df_pred_dia_ml = df_futuro[['fecha_promesa', 'dia_semana', 'mes']].copy()
        df_pred_dia_ml['pedidos_predichos_dia'] = y_pred_ml
        for col in ['tipo_pago_cat', 'ventana_pago', 'dia_pago', COLUMNA_ES_CYBER, COLUMNA_CYBER]:
            if col in df_futuro.columns:
                df_pred_dia_ml[col] = df_futuro[col].values
        if self._multiplicadores_festivos and 'columnas_festivos' in self._multiplicadores_festivos:
            for col in self._multiplicadores_festivos['columnas_festivos']:
                if col in df_futuro.columns:
                    df_pred_dia_ml[col] = df_futuro[col].values

        df_pred_vent_ml = self.distribuir_en_ventanas_similares(
            self.df_hora_historico,
            df_pred_dia_ml,
            top_features if top_features else []
        ) if ml_disponible else None
        
        # PASO 7: DISTRIBUIR EN HORAS
        print(f"   Distribuyendo en horas...")
        df_pred_hora = self.distribuir_en_horas_similares(
            self.df_hora_historico, 
            df_pred_vent, 
            top_features if top_features else []
        )

        df_pred_hora_baseline = self.distribuir_en_horas_similares(
            self.df_hora_historico,
            df_pred_vent_baseline,
            top_features if top_features else []
        )

        df_pred_hora_ml = self.distribuir_en_horas_similares(
            self.df_hora_historico,
            df_pred_vent_ml,
            top_features if top_features else []
        ) if (ml_disponible and df_pred_vent_ml is not None) else None
        
        # PASO 8: FINALIZAR
        df_pred_hora = df_pred_hora.merge(
            df_pred_dia[['fecha_promesa', 'dia_semana']], 
            on='fecha_promesa', 
            how='left'
        )
        df_pred_hora_baseline = df_pred_hora_baseline.merge(
            df_pred_dia_baseline[['fecha_promesa', 'dia_semana']],
            on='fecha_promesa',
            how='left'
        )
        if df_pred_hora_ml is not None:
            df_pred_hora_ml = df_pred_hora_ml.merge(
                df_pred_dia_ml[['fecha_promesa', 'dia_semana']],
                on='fecha_promesa',
                how='left'
            )
        
        df_pred_hora['pedidos_predichos'] = df_pred_hora['pedidos_predichos'].round(2)
        df_pred_hora_baseline['pedidos_predichos'] = df_pred_hora_baseline['pedidos_predichos'].round(2)
        if df_pred_hora_ml is not None:
            df_pred_hora_ml['pedidos_predichos'] = df_pred_hora_ml['pedidos_predichos'].round(2)
        
        self._df_pred_hora_baseline_ultimo = df_pred_hora_baseline
        
        print(f"\n   ✅ Predicciones generadas: {len(df_pred_hora)} filas (hora x día)")
        print(f"   Total pedidos predichos: {df_pred_hora['pedidos_predichos'].sum():.0f}")
        print(f"   Promedio por día: {df_pred_hora.groupby('fecha_promesa')['pedidos_predichos'].sum().mean():.1f}")
        if df_pred_hora_ml is not None:
            print(f"   ML paralelo — total: {df_pred_hora_ml['pedidos_predichos'].sum():.0f} | "
                  f"promedio/día: {df_pred_hora_ml.groupby('fecha_promesa')['pedidos_predichos'].sum().mean():.1f}")
        
        return df_pred_hora, df_pred_dia, df_pred_hora_baseline, df_pred_hora_ml

    def _predecir_con_mejor_modelo(self, df_input, features_categoricas=['dia_semana', 'mes', 'tipo_pago_cat', 'festivo_nacional']):
        """
        Función compartida para predicción usando el mejor modelo.
        Usada tanto en evaluación como en predicción futura.
        """
        
        resultado_mejor = self.mejor_modelo_obj
        
        # PASO 1: DETECTAR COMPUESTO
        es_compuesto = 'modelo_dia_obj' in resultado_mejor
        
        if es_compuesto:
            modelo_dia_obj = resultado_mejor.get('modelo_dia_obj', {})
            if modelo_dia_obj:
                resultado_mejor = modelo_dia_obj
            else:
                return None
        
        # PASO 2: DETECTAR ENSEMBLE
        es_ensemble = resultado_mejor.get('es_ensemble', False)
        modelo_obj = resultado_mejor.get('modelo')
        
        if not es_ensemble and modelo_obj:
            tipo_modelo = str(type(modelo_obj).__name__)
            
            if tipo_modelo in ['Ridge', 'LinearRegression', 'Lasso']:
                if 'meta_model' in resultado_mejor:
                    meta_model = resultado_mejor.get('meta_model')
                    modelos_base_con_modelo = resultado_mejor.get('modelos_base_con_modelo', [])
                    
                    if meta_model and modelos_base_con_modelo:
                        es_ensemble = True
        
        # PASO 3: OBTENER FEATURES
        if hasattr(modelo_obj, 'feature_names_in_'):
            features_requeridas = list(modelo_obj.feature_names_in_)
        elif 'features' in resultado_mejor:
            features_requeridas = resultado_mejor['features']
        else:
            features_requeridas = self.mejor_modelo_features
        
        # PASO 4: PREPARAR FEATURES
        X_pred, _ = self.preparar_features(df_input, features_categoricas)
        
        # Agregar faltantes
        for feat in features_requeridas:
            if feat not in X_pred.columns:
                X_pred[feat] = 0.0
        
        X_pred_ordenado = X_pred[features_requeridas].copy()
        
        for feat in features_requeridas:
            X_pred_ordenado[feat] = X_pred_ordenado[feat].astype('float64')
        
        # PASO 5: PREDECIR
        if es_ensemble and 'meta_model' in resultado_mejor:
            meta_model = resultado_mejor['meta_model']
            modelos_base_con_modelo = resultado_mejor['modelos_base_con_modelo']
            
            predicciones_base = []
            for modelo_info in modelos_base_con_modelo:
                modelo_base = modelo_info['modelo']
                features_base = modelo_info['features']
                
                X_base = X_pred_ordenado.copy()
                for feat in features_base:
                    if feat not in X_base.columns:
                        X_base[feat] = 0.0
                
                X_base_ordenado = X_base[features_base].astype('float64')
                pred_base = modelo_base.predict(X_base_ordenado)
                predicciones_base.append(pred_base)
            
            X_meta = np.column_stack(predicciones_base)
            y_pred = meta_model.predict(X_meta)
        else:
            y_pred = modelo_obj.predict(X_pred_ordenado)
        
        y_pred = np.maximum(y_pred, 0)
        
        return y_pred

    def calcular_multiplicador_festivos(self, df_historico):
        """
        Calcula multiplicador de festivos con lógica jerárquica:
        1. Tienda específica
        2. Marca + Ciudad
        3. Ciudad (todas las marcas)
        4. General (todo)
        """
        
        if 'festivo_nacional' not in df_historico.columns:
            return None
        
        # ============================================================
        # 🆕 AGREGAR A NIVEL DÍA (df_historico tiene registros por HORA)
        # ============================================================
        print(f"\n{'='*70}")
        print(f"CALCULANDO MULTIPLICADOR FESTIVOS - FALLBACK JERÁRQUICO")
        print(f"{'='*70}")
        print(f"\n   🔄 Agregando datos a nivel DÍA para calcular multiplicador...")
        
        # Preservar festivo antes de agrupar
        df_dia_hist = df_historico.groupby('fecha_promesa', as_index=False).agg({
            'orden': 'sum',
            'festivo_nacional': 'first'  # Tomar primer valor (todos iguales para el día)
        })
        
        print(f"      Total días: {len(df_dia_hist)}")
        print(f"      Promedio pedidos/día: {df_dia_hist['orden'].mean():.1f}")
        
        # Usar df_dia_hist en lugar de df_historico
        df_historico_dia = df_dia_hist.copy()
        
        # Extraer contexto actual
        tienda_actual = getattr(self, 'tienda_actual', None)
        marca_actual = getattr(self, 'marca_actual', None)
        ciudad_actual = getattr(self, 'ciudad_actual', None)
        
        print(f"   Contexto: {marca_actual} - {tienda_actual} ({ciudad_actual})")
        
        MIN_FESTIVOS = 2  # Mínimo de festivos para calcular multiplicador confiable
        
        # ============================================================
        # NIVEL 1: TIENDA ESPECÍFICA
        # ============================================================
        if tienda_actual:
            df_tienda = df_historico_dia.copy()
            
            df_festivos = df_tienda[df_tienda['festivo_nacional'] == 'general'].copy()
            df_normales = df_tienda[df_tienda['festivo_nacional'].isin(['ninguno', '0'])].copy()
            
            if len(df_festivos) >= MIN_FESTIVOS and len(df_normales) > 0:
                promedio_festivo = df_festivos['orden'].mean()
                promedio_normal = df_normales['orden'].mean()
                multiplicador = promedio_festivo / promedio_normal if promedio_normal > 0 else 1.0
                
                print(f"\n   ✅ NIVEL 1 - TIENDA ESPECÍFICA:")
                print(f"      Festivos históricos: {len(df_festivos)} días")
                print(f"      Promedio festivo: {promedio_festivo:.1f} pedidos/día")
                print(f"      Promedio normal: {promedio_normal:.1f} pedidos/día")
                print(f"      Multiplicador: {multiplicador:.2f}x ({(multiplicador-1)*100:.1f}% aumento)")
                
                self._mostrar_detalle_festivos(df_festivos)
                
                return {
                    'multiplicador': multiplicador,
                    'nivel': 'tienda',
                    'n_festivos': len(df_festivos),
                    'promedio_festivo': promedio_festivo,
                    'promedio_normal': promedio_normal
                }
            else:
                print(f"\n   ⚠️ NIVEL 1 - Insuficientes festivos en tienda ({len(df_festivos)} < {MIN_FESTIVOS})")
        
        # ============================================================
        # 🆕 USAR df_completo_global PARA NIVELES 2-4
        # ============================================================
        df_global = getattr(self, 'df_completo_global', self.df_completo)
        
        # Agregar a nivel día si es necesario
        if 'hora_dia' in df_global.columns:
            print(f"\n   🔄 Agregando df_global a nivel DÍA...")
            df_global_dia = df_global.groupby(['fecha_promesa', 'Marca', 'Tienda', 'Ciudad'], as_index=False).agg({
                'orden': 'sum',
                'festivo_nacional': 'first'
            })
            print(f"      Total días (global): {len(df_global_dia)}")
        else:
            df_global_dia = df_global.copy()
        
        # ============================================================
        # NIVEL 2: MARCA + CIUDAD
        # ============================================================
        if marca_actual and ciudad_actual:
            df_marca_ciudad = df_global_dia[
                (df_global_dia['Marca'].str.upper() == marca_actual.upper()) &
                (df_global_dia['Ciudad'].str.upper() == ciudad_actual.upper())
            ].copy()
            
            if len(df_marca_ciudad) > 0:
                df_festivos = df_marca_ciudad[df_marca_ciudad['festivo_nacional'] == 'general'].copy()
                df_normales = df_marca_ciudad[df_marca_ciudad['festivo_nacional'].isin(['ninguno', '0'])].copy()
                
                if len(df_festivos) >= MIN_FESTIVOS and len(df_normales) > 0:
                    promedio_festivo = df_festivos['orden'].mean()
                    promedio_normal = df_normales['orden'].mean()
                    multiplicador = promedio_festivo / promedio_normal if promedio_normal > 0 else 1.0
                    
                    tiendas_incluidas = df_marca_ciudad['Tienda'].nunique()
                    
                    print(f"\n   ✅ NIVEL 2 - MARCA + CIUDAD:")
                    print(f"      Marca: {marca_actual} en {ciudad_actual}")
                    print(f"      Tiendas incluidas: {tiendas_incluidas}")
                    print(f"      Festivos históricos: {len(df_festivos)} días")
                    print(f"      Promedio festivo: {promedio_festivo:.1f} pedidos/día")
                    print(f"      Promedio normal: {promedio_normal:.1f} pedidos/día")
                    print(f"      Multiplicador: {multiplicador:.2f}x ({(multiplicador-1)*100:.1f}% aumento)")
                    
                    self._mostrar_detalle_festivos(df_festivos)
                    
                    return {
                        'multiplicador': multiplicador,
                        'nivel': 'marca_ciudad',
                        'n_festivos': len(df_festivos),
                        'promedio_festivo': promedio_festivo,
                        'promedio_normal': promedio_normal,
                        'tiendas': tiendas_incluidas
                    }
                else:
                    print(f"\n   ⚠️ NIVEL 2 - Insuficientes festivos en marca+ciudad ({len(df_festivos)} < {MIN_FESTIVOS})")
        
        # ============================================================
        # NIVEL 3: CIUDAD (TODAS LAS MARCAS)
        # ============================================================
        if ciudad_actual:
            df_ciudad = df_global_dia[
                df_global_dia['Ciudad'].str.upper() == ciudad_actual.upper()
            ].copy()
            
            if len(df_ciudad) > 0:
                df_festivos = df_ciudad[df_ciudad['festivo_nacional'] == 'general'].copy()
                df_normales = df_ciudad[df_ciudad['festivo_nacional'].isin(['ninguno', '0'])].copy()
                
                if len(df_festivos) >= MIN_FESTIVOS and len(df_normales) > 0:
                    promedio_festivo = df_festivos['orden'].mean()
                    promedio_normal = df_normales['orden'].mean()
                    multiplicador = promedio_festivo / promedio_normal if promedio_normal > 0 else 1.0
                    
                    marcas_incluidas = df_ciudad['Marca'].nunique()
                    tiendas_incluidas = df_ciudad['Tienda'].nunique()
                    
                    print(f"\n   ✅ NIVEL 3 - CIUDAD (TODAS LAS MARCAS):")
                    print(f"      Ciudad: {ciudad_actual}")
                    print(f"      Marcas incluidas: {marcas_incluidas}")
                    print(f"      Tiendas incluidas: {tiendas_incluidas}")
                    print(f"      Festivos históricos: {len(df_festivos)} días")
                    print(f"      Promedio festivo: {promedio_festivo:.1f} pedidos/día")
                    print(f"      Promedio normal: {promedio_normal:.1f} pedidos/día")
                    print(f"      Multiplicador: {multiplicador:.2f}x ({(multiplicador-1)*100:.1f}% aumento)")
                    
                    self._mostrar_detalle_festivos(df_festivos)
                    
                    return {
                        'multiplicador': multiplicador,
                        'nivel': 'ciudad',
                        'n_festivos': len(df_festivos),
                        'promedio_festivo': promedio_festivo,
                        'promedio_normal': promedio_normal,
                        'marcas': marcas_incluidas,
                        'tiendas': tiendas_incluidas
                    }
                else:
                    print(f"\n   ⚠️ NIVEL 3 - Insuficientes festivos en ciudad ({len(df_festivos)} < {MIN_FESTIVOS})")
        
        # ============================================================
        # NIVEL 4: GENERAL (TODO)
        # ============================================================
        df_festivos = df_global_dia[df_global_dia['festivo_nacional'] == 'general'].copy()
        df_normales = df_global_dia[df_global_dia['festivo_nacional'].isin(['ninguno', '0'])].copy()
        
        if len(df_festivos) > 0 and len(df_normales) > 0:
            promedio_festivo = df_festivos['orden'].mean()
            promedio_normal = df_normales['orden'].mean()
            multiplicador = promedio_festivo / promedio_normal if promedio_normal > 0 else 1.0
            
            ciudades_incluidas = df_global_dia['Ciudad'].nunique()
            marcas_incluidas = df_global_dia['Marca'].nunique()
            tiendas_incluidas = df_global_dia['Tienda'].nunique()
            
            print(f"\n   ✅ NIVEL 4 - GENERAL (TODO):")
            print(f"      Ciudades: {ciudades_incluidas}, Marcas: {marcas_incluidas}, Tiendas: {tiendas_incluidas}")
            print(f"      Festivos históricos: {len(df_festivos)} días")
            print(f"      Promedio festivo: {promedio_festivo:.1f} pedidos/día")
            print(f"      Promedio normal: {promedio_normal:.1f} pedidos/día")
            print(f"      Multiplicador: {multiplicador:.2f}x ({(multiplicador-1)*100:.1f}% aumento)")
            
            self._mostrar_detalle_festivos(df_festivos)
            
            return {
                'multiplicador': multiplicador,
                'nivel': 'general',
                'n_festivos': len(df_festivos),
                'promedio_festivo': promedio_festivo,
                'promedio_normal': promedio_normal,
                'ciudades': ciudades_incluidas,
                'marcas': marcas_incluidas,
                'tiendas': tiendas_incluidas
            }
        
        # ============================================================
        # SIN DATOS
        # ============================================================
        print(f"\n   ❌ Sin festivos históricos - usando multiplicador neutro (1.0)")
        return {
            'multiplicador': 1.0,
            'nivel': 'sin_datos',
            'n_festivos': 0
        }

    def calcular_multiplicadores_dia_semana(self, df_historico_dia):
        """
        Calcula multiplicadores BASE por día de semana
        SIEMPRE se aplica, independiente de pagos o festivos
        Con fallback jerárquico
        """
        
        print(f"\n{'='*70}")
        print("CALCULANDO MULTIPLICADORES BASE POR DÍA DE SEMANA")
        print(f"{'='*70}")
        
        if 'dia_semana' not in df_historico_dia.columns:
            print("   ⚠️ Sin información de día de semana")
            return None
        
        # Excluir festivos (y días Cyber) para obtener baseline limpio
        if 'festivo_nacional' in df_historico_dia.columns:
            df_sin_festivos = df_historico_dia[df_historico_dia['festivo_nacional'] == 'ninguno'].copy()
        else:
            df_sin_festivos = df_historico_dia.copy()
        df_sin_festivos = df_sin_festivos[_mask_sin_cyber(df_sin_festivos)].copy()
        
        if len(df_sin_festivos) < 20:
            print(f"   ⚠️ NIVEL 1: Pocos datos sin festivos ({len(df_sin_festivos)} días)")
            return self._calcular_multiplicadores_dia_semana_fallback()
        
        # Calcular promedio por día de semana
        promedios = df_sin_festivos.groupby('dia_semana')['orden'].agg(['mean', 'count'])
        
        # Verificar que hay suficiente data para cada día
        dias_con_poca_data = promedios[promedios['count'] < 3]
        
        if len(dias_con_poca_data) > 3:  # Si más de 3 días tienen poca data
            print(f"   ⚠️ NIVEL 1: Muchos días con poca data ({len(dias_con_poca_data)} días)")
            return self._calcular_multiplicadores_dia_semana_fallback()
        
        # Calcular baseline global
        baseline = df_sin_festivos['orden'].mean()
        
        # Calcular multiplicadores
        multiplicadores = {}
        
        print(f"\n   ✅ NIVEL 1 - TIENDA ESPECÍFICA:")
        print(f"      Días históricos (sin festivos): {len(df_sin_festivos)}")
        print(f"      Baseline global: {baseline:.1f} pedidos/día")
        print(f"\n      Día Semana | Promedio | N | Multiplicador")
        print(f"      {'-'*55}")
        
        dias_orden = DIAS_SEMANA_CANONICOS
        
        for dia in dias_orden:
            if dia not in promedios.index:
                continue
            
            promedio = promedios.loc[dia, 'mean']
            count = promedios.loc[dia, 'count']
            
            mult = promedio / baseline if baseline > 0 else 1.0
            
            # Guardar si hay suficiente data (mínimo 3 observaciones)
            if count >= 3:
                multiplicadores[dia] = mult
                print(f"      {dia:10} | {promedio:8.1f} | {int(count):2} | {mult:.2f}x ({(mult-1)*100:+.1f}%)")
            else:
                print(f"      {dia:10} | {promedio:8.1f} | {int(count):2} | ⚠️ Pocos datos")
        
        if len(multiplicadores) < 5:  # Necesitamos al menos 5 días de la semana
            print(f"\n   ⚠️ NIVEL 1: Insuficientes días con data ({len(multiplicadores)} < 5)")
            return self._calcular_multiplicadores_dia_semana_fallback()
        
        print(f"\n   ✅ {len(multiplicadores)} multiplicadores calculados")
        
        return {
            'multiplicadores': multiplicadores,
            'baseline': baseline,
            'nivel': 'tienda',
            'tipo': 'dia_semana_base'
        }

    def calcular_baseline_ml_dias_normales(self, df_con_ventanas, columnas_festivos):
        """
        Calcula el promedio que el modelo ML predice en días 'normal' del histórico.
        Este es el nivel base real del modelo, necesario para que los multiplicadores
        sean residuales (corrección sobre ML) y no absolutos (ratio contra histórico crudo).
        
        Sin este ajuste, los multiplicadores se calculan contra un baseline histórico de
        días normales (~4-5 pedidos) pero se aplican sobre predicciones ML de ~15-20,
        generando sobreestimaciones de 3x-5x.
        """
        if not hasattr(self, 'mejor_modelo_obj') or self.mejor_modelo_obj is None:
            return None
        
        # Filtrar días 'normal' sin festivos
        mask_sin_festivos = pd.Series([True] * len(df_con_ventanas), index=df_con_ventanas.index)
        for col in columnas_festivos:
            if col in df_con_ventanas.columns:
                mask_sin_festivos = mask_sin_festivos & (
                    df_con_ventanas[col].isin(['ninguno', '0', '', 'nan']) | df_con_ventanas[col].isna()
                )
        
        df_normales = df_con_ventanas[
            mask_sin_festivos & _mask_sin_cyber(df_con_ventanas) &
            (df_con_ventanas['ventana_pago'] == 'normal')
        ].copy()
        
        if len(df_normales) < 5:
            return None
        
        try:
            y_pred = self._predecir_con_mejor_modelo(df_normales)
            if y_pred is None or len(y_pred) == 0:
                return None
            y_pred = np.clip(y_pred, 0, None)
            baseline_ml = float(np.mean(y_pred))
            return baseline_ml if baseline_ml > 0.1 else None
        except Exception as e:
            print(f"      ⚠️ Error calculando baseline ML: {e}")
            return None

    def _calcular_factor_estacional_mensual(self, df_pool):
        """
        Calcula el factor de forma mensual de un pool de datos históricos.

        factor(mes) = avg_diario(mes) / avg_anual

        donde avg_diario(mes) = promedio de los pedidos diarios de ese mes
        (promedio de promedios, no suma total / días, para evitar sesgo por
        meses con distinto número de días con actividad).

        avg_anual = promedio de los avg_diario de todos los meses presentes.

        Parámetros:
          df_pool : DataFrame con columnas 'fecha_promesa', 'orden'.
                    Puede ser de una tienda, marca, producto o todo el sistema.

        Retorna:
          dict {1: factor_ene, 2: factor_feb, ..., 12: factor_dic}
          o None si el pool tiene < 12 meses distintos de historia.

        Notas:
          - Usa TODOS los días con orden > 0, excluyendo solo festivos.
            Las ventanas de pago se incluyen porque forman parte del comportamiento
            real del mes y contribuyen a su nivel promedio.
          - Para meses con solo 1 período disponible el factor se calcula igual
            (con la data que hay) pero se emite un warning en el print.
        """
        if df_pool is None or len(df_pool) == 0:
            return None

        df = df_pool.copy()
        df['fecha_promesa'] = pd.to_datetime(df['fecha_promesa'])

        # Excluir festivos (cualquier columna festivo_* con valor distinto de ninguno/0/nan)
        columnas_festivos = [c for c in df.columns if c.startswith('festivo_')]
        mask_sf = pd.Series([True] * len(df), index=df.index)
        for col in columnas_festivos:
            mask_sf = mask_sf & (df[col].isin(['ninguno', '0', '', 'nan']) | df[col].isna())
        mask_sf = mask_sf & _mask_sin_cyber(df)
        df = df[mask_sf & (df['orden'] > 0)].copy()

        if len(df) == 0:
            return None

        df['_mes'] = df['fecha_promesa'].dt.month
        df['_periodo'] = df['fecha_promesa'].dt.to_period('M')

        # Verificar cuántos meses distintos hay
        meses_distintos = df['_mes'].nunique()
        if meses_distintos < 12:
            return None

        # avg_diario por mes = promedio de los promedios diarios de ese mes
        # (agrupa por día calendario → promedia por mes)
        avg_por_dia = df.groupby('fecha_promesa')['orden'].sum().reset_index()
        avg_por_dia['_mes'] = avg_por_dia['fecha_promesa'].dt.month
        avg_por_dia['_periodo'] = avg_por_dia['fecha_promesa'].dt.to_period('M')

        avg_mensual = avg_por_dia.groupby('_mes')['orden'].mean()  # promedio de promedios diarios

        # avg_anual = promedio de los avg mensuales
        avg_anual = avg_mensual.mean()

        if avg_anual <= 0:
            return None

        factor = (avg_mensual / avg_anual).to_dict()

        # Log con advertencia para meses con poca data
        periodos_por_mes = avg_por_dia.groupby('_mes')['_periodo'].nunique()
        print(f"   📅 Factor estacional mensual calculado ({meses_distintos} meses, avg_anual={avg_anual:.1f}):")
        for mes in sorted(factor.keys()):
            n_periodos = periodos_por_mes.get(mes, 0)
            warn = " ⚠️ (1 período)" if n_periodos < 2 else ""
            print(f"      Mes {mes:02d}: {factor[mes]:.3f}x  (n={n_periodos} períodos){warn}")

        return factor

    def _calcular_factor_estacional_referencia(self, ciudad_objetivo, todas_ciudades=False):
        """
        Calcula el factor estacional mensual como promedio de factores individuales
        de las tiendas referencia definidas en ConfiguracionSistema.TIENDAS_REFERENCIA_ESTACIONAL.

        Metodología:
          1. Para cada tienda referencia elegible, se calcula su factor individual
             usando _calcular_factor_estacional_mensual (requiere ≥12 meses propios).
          2. Los factores individuales se promedian con PESO IGUAL por tienda,
             independientemente del volumen — esto elimina el sesgo de composición
             del portafolio (una tienda grande no domina a una pequeña).

        Parámetros:
          ciudad_objetivo : ciudad de la tienda que necesita el factor ('lima', 'arequipa', etc.)
          todas_ciudades  : si True, usa todas las tiendas referencia sin filtrar por ciudad
                            (para el fallback global Nivel 3).

        Lógica de ciudad:
          - Lima    → usa referencia 'lima'
          - Arequipa → usa referencia 'arequipa'
          - Cusco   → no tiene referencia propia → fallback a 'arequipa'
          - Otras   → usa todas las ciudades disponibles en la referencia

        Retorna:
          (factor_dict, n_tiendas_usadas, ciudad_referencia_usada)
          o (None, 0, None) si no hay suficientes datos.
        """
        config_ref = ConfiguracionSistema.TIENDAS_REFERENCIA_ESTACIONAL
        if not config_ref:
            return None, 0, None

        df_global = getattr(self, 'df_completo_global', getattr(self, 'df_completo', None))
        if df_global is None:
            return None, 0, None

        # ── Resolver qué ciudades usar ────────────────────────────────────────
        ciudad_lower = ciudad_objetivo.strip().lower() if ciudad_objetivo else ''

        if todas_ciudades:
            # Nivel 3: pool global — todas las ciudades referencia
            ciudades_a_usar = list(config_ref.keys())
            ciudad_log = 'global'
        elif ciudad_lower in config_ref:
            ciudades_a_usar = [ciudad_lower]
            ciudad_log = ciudad_lower
        else:
            # Cusco u otra ciudad sin referencia propia → usar arequipa
            if 'arequipa' in config_ref:
                ciudades_a_usar = ['arequipa']
                ciudad_log = f'arequipa (fallback desde {ciudad_lower})'
                print(f"   🗓️  Ciudad '{ciudad_lower}' sin referencia propia → usando referencia de arequipa")
            else:
                # Ninguna ciudad conocida → usar todas las disponibles
                ciudades_a_usar = list(config_ref.keys())
                ciudad_log = 'global (sin referencia de ciudad)'

        tiendas_a_calcular = []
        for ciudad_ref in ciudades_a_usar:
            tiendas_a_calcular.extend(config_ref.get(ciudad_ref, []))

        if not tiendas_a_calcular:
            return None, 0, None

        # ── Columnas festivo presentes en df_global ───────────────────────────
        cols_festivo = [c for c in df_global.columns if c.startswith('festivo_')]

        # ── Calcular factor individual por tienda referencia ─────────────────
        factores_individuales = []
        tiendas_usadas_log    = []
        tiendas_sin_datos     = []

        print(f"\n   📊 Calculando factores de referencia ({ciudad_log}):")

        for marca_ref, tienda_ref in tiendas_a_calcular:
            mask = (
                (df_global['Marca'].str.strip().str.upper() == marca_ref.strip().upper()) &
                (df_global['Tienda'].str.strip().str.upper() == tienda_ref.strip().upper())
            )
            df_t = df_global[mask].copy()

            if len(df_t) == 0:
                tiendas_sin_datos.append(f"{marca_ref}/{tienda_ref}")
                continue

            # Agregar a nivel día si los datos están a nivel hora
            if 'hora_dia' in df_t.columns:
                df_dia_t = df_t.groupby('fecha_promesa', as_index=False).agg({'orden': 'sum'})
                for col in cols_festivo:
                    if col in df_t.columns:
                        tmp = df_t.groupby('fecha_promesa')[col].agg(_agg_contexto_col(col)).reset_index()
                        df_dia_t = df_dia_t.merge(tmp, on='fecha_promesa', how='left')
            else:
                df_dia_t = df_t.copy()

            factor_t = self._calcular_factor_estacional_mensual(df_dia_t)
            if factor_t:
                factores_individuales.append(factor_t)
                tiendas_usadas_log.append(f"{marca_ref}/{tienda_ref}")
                meses_ok = sum(1 for v in factor_t.values() if v > 0)
                print(f"      ✅ {marca_ref:20} / {tienda_ref:25} → {meses_ok}/12 meses")
            else:
                tiendas_sin_datos.append(f"{marca_ref}/{tienda_ref}")
                print(f"      ⚠️  {marca_ref:20} / {tienda_ref:25} → < 12 meses, omitida")

        if tiendas_sin_datos:
            print(f"      ℹ️  Omitidas ({len(tiendas_sin_datos)}): {', '.join(tiendas_sin_datos)}")

        if not factores_individuales:
            print(f"      ❌ Ninguna tienda referencia con datos suficientes en '{ciudad_log}'")
            return None, 0, ciudad_log

        # ── Promediar factores con peso igual por tienda ──────────────────────
        factor_promedio = {}
        for mes in range(1, 13):
            valores = [f[mes] for f in factores_individuales if mes in f]
            factor_promedio[mes] = float(np.mean(valores)) if valores else 1.0

        n = len(factores_individuales)
        print(f"\n   📅 Factor referencia promedio ({n} tiendas, ciudad={ciudad_log}):")
        for mes in sorted(factor_promedio.keys()):
            print(f"      Mes {mes:02d}: {factor_promedio[mes]:.3f}x")

        return factor_promedio, n, ciudad_log

    def _calcular_factor_estacional_con_fallback(self, df_historico_dia):
        """
        Intenta obtener el factor estacional mensual con jerarquía de fallback:

          Nivel 1: tienda propia (≥ 12 meses)
          Nivel 2: misma marca + ciudad (≥ 12 meses combinados)
          Nivel 3: mismo producto_marca + ciudad (≥ 12 meses combinados)
          Nivel 4: todo el histórico del sistema

        Retorna:
          (factor_dict, nivel_usado) donde nivel_usado es 'tienda', 'marca_ciudad',
          'producto_ciudad', 'global' o None si no hay suficiente historia en ningún nivel.
        """
        ciudad_actual = str(getattr(self, 'ciudad_actual', '') or '').strip()

        def _periodos_min_por_mes(df):
            """
            Retorna el mínimo de períodos año-mes distintos observados para cualquier
            mes calendario. Si los 12 meses tienen ≥ 2 períodos cada uno, retorna ≥ 2.
            Necesario para que el factor sea estadísticamente defendible (n≥2 por mes).
            """
            if df is None or len(df) == 0:
                return 0
            df_c = df.copy()
            df_c['_mes']     = pd.to_datetime(df_c['fecha_promesa']).dt.month
            df_c['_periodo'] = pd.to_datetime(df_c['fecha_promesa']).dt.to_period('M')
            periodos_por_mes = df_c.groupby('_mes')['_periodo'].nunique()
            if periodos_por_mes.index.nunique() < 12:
                return 0          # no cubre los 12 meses → no califica
            return int(periodos_por_mes.min())

        # ── Nivel 1: tienda propia con ≥ 2 períodos por mes (≥ ~24 meses) ────
        # Con 1 solo año no se puede distinguir estacionalidad real de eventos
        # puntuales (ramp-up, Semana Santa, cierre temporal, etc.).
        if _periodos_min_por_mes(df_historico_dia) >= 2:
            factor = self._calcular_factor_estacional_mensual(df_historico_dia)
            if factor:
                print(f"   🗓️  Factor estacional: NIVEL 1 (tienda propia, ≥2 períodos/mes)")
                return factor, 'tienda'

        # ── Nivel 2: tiendas referencia de la misma ciudad ───────────────────
        # Promedio de factores individuales → elimina sesgo de composición
        # y de ramp-up de tiendas individuales.
        if ciudad_actual:
            factor, n_ref, ciudad_usada = self._calcular_factor_estacional_referencia(ciudad_actual)
            if factor and n_ref > 0:
                print(f"   🗓️  Factor estacional: NIVEL 2 "
                      f"(referencia {ciudad_usada}, {n_ref} tiendas)")
                return factor, f'referencia_{ciudad_usada}'

        # ── Nivel 3: todas las tiendas referencia (fallback global) ──────────
        # Si la ciudad no tiene referencia o falló, usar el pool completo.
        factor, n_ref, _ = self._calcular_factor_estacional_referencia(
            ciudad_actual, todas_ciudades=True
        )
        if factor and n_ref > 0:
            print(f"   🗓️  Factor estacional: NIVEL 3 "
                  f"(referencia global, {n_ref} tiendas)")
            return factor, 'referencia_global'

        print(f"   ⚠️  Factor estacional: sin suficiente historia en ningún nivel")
        return None, None

    def _calcular_nivel_reciente(self, df_historico_dia, mes_objetivo=None):
        """
        Calcula el nivel base reciente de pedidos/día como ancla absoluta,
        corregido por estacionalidad mensual.

        CASO A — tienda con ≥ 2 meses de historia propia:
          1. Obtener factor estacional vía jerarquía (_calcular_factor_estacional_con_fallback).
          2. Si hay factor: normalizar cada día de los últimos 60d dividiendo por
             factor_estacional(mes_del_día) → remueve la influencia estacional.
          3. Calcular nivel_norm sobre valores normalizados con ponderación habitual.
          4. Escalar al mes objetivo: retornar nivel_norm × factor_estacional(mes_objetivo).
             Si mes_objetivo es None, retornar nivel_norm sin escalar.
          Si no hay factor estacional disponible (ningún nivel con ≥ 12 meses):
             calcular sobre valores crudos, limitado a 60 días.

        CASO B — tienda con < 2 meses de historia propia:
          Usar todos los días disponibles (sin techo de 60 días).
          Peso 3x a los últimos 10 días activos, 1x al resto.
          Sin normalización ni factor estacional.

        Ponderación (Caso A, dentro de los 60 días):
          - Si hay ≥ 45 días válidos (ventana normal, sin festivos, orden > 0):
              últimos 15 → peso 2x | días 16-45 → peso 1x
          - Si hay < 45 días:
              tercios; más reciente → 3x, medio → 2x, antiguo → 1x
        """
        if df_historico_dia is None or len(df_historico_dia) == 0:
            return 0.1

        df_historico_dia = df_historico_dia.copy()
        df_historico_dia['fecha_promesa'] = pd.to_datetime(df_historico_dia['fecha_promesa'])
        fecha_max = df_historico_dia['fecha_promesa'].max()

        # ── Determinar caso: ¿cuántos meses de historia propia? ──────────────
        meses_propios = df_historico_dia['fecha_promesa'].dt.month.nunique()
        caso_b = meses_propios < 2

        if caso_b:
            # CASO B: tienda muy nueva — promedio ponderado de todos los días
            df_todos = df_historico_dia[df_historico_dia['orden'] > 0].sort_values(
                'fecha_promesa', ascending=False
            ).reset_index(drop=True)

            n = len(df_todos)
            if n == 0:
                return 0.1

            pesos = np.ones(n)
            pesos[:min(10, n)] = 3.0  # últimos 10 días activos → peso 3x

            nivel = float(np.average(df_todos['orden'].values, weights=pesos))
            nivel = max(nivel, 0.1)
            print(f"   ✅ nivel_reciente (Caso B, {n} días, sin factor estacional): {nivel:.2f} ped/día")
            return nivel

        # ── CASO A: tienda con ≥ 2 meses ─────────────────────────────────────

        # Limitar a últimos 60 días calendario
        fecha_min_ventana = fecha_max - pd.Timedelta(days=60)
        df_60 = df_historico_dia[df_historico_dia['fecha_promesa'] >= fecha_min_ventana].copy()

        try:
            df, columnas_festivos = self.preparar_datos_con_ventanas_pago(df_60)
        except Exception:
            df = df_60.copy()
            columnas_festivos = []

        # Excluir festivos y días Cyber (el nivel base debe ser el de un día normal)
        mask_sf = pd.Series([True] * len(df), index=df.index)
        for col in columnas_festivos:
            if col in df.columns:
                mask_sf = mask_sf & (df[col].isin(['ninguno', '0', '', 'nan']) | df[col].isna())
        mask_sf = mask_sf & _mask_sin_cyber(df)
        df_sf = df[mask_sf].copy()

        # Todos los días no-festivo con orden > 0 (criterio 2: mismo que baseline de multiplicadores)
        df_norm = df_sf[df_sf['orden'] > 0].copy()

        if len(df_norm) == 0:
            fallback = float(df_historico_dia['orden'].mean()) if len(df_historico_dia) > 0 else 1.0
            print(f"   ⚠️ nivel_reciente: sin días válidos en 60d → usando media global {fallback:.1f}")
            return max(fallback, 0.1)

        # ── Intentar obtener factor estacional ───────────────────────────────
        factor_estacional, nivel_factor = self._calcular_factor_estacional_con_fallback(df_historico_dia)

        df_norm = df_norm.sort_values('fecha_promesa', ascending=False).reset_index(drop=True)
        n = len(df_norm)

        if factor_estacional:
            # Normalizar cada día por su factor mensual
            df_norm['_factor_mes'] = df_norm['fecha_promesa'].dt.month.map(factor_estacional).fillna(1.0)
            df_norm['_orden_norm'] = df_norm['orden'] / df_norm['_factor_mes'].clip(lower=0.1)
            col_valores = '_orden_norm'
        else:
            # Sin factor: usar valores crudos
            col_valores = 'orden'

        if n >= 45:
            df_uso = df_norm.iloc[:45].copy()
            pesos = np.where(df_uso.index < 15, 2.0, 1.0)
        else:
            df_uso = df_norm.copy()
            tercio = max(1, n // 3)
            pesos = np.ones(n)
            pesos[:tercio] = 3.0
            pesos[tercio:2 * tercio] = 2.0

        nivel_norm = float(np.average(df_uso[col_valores].values, weights=pesos))
        nivel_norm = max(nivel_norm, 0.1)

        # Escalar al mes objetivo
        if factor_estacional and mes_objetivo is not None:
            factor_obj = factor_estacional.get(mes_objetivo, 1.0)
            nivel_final = nivel_norm * factor_obj
            print(f"   ✅ nivel_reciente: {nivel_final:.2f} ped/día "
                  f"(nivel_norm={nivel_norm:.2f} × factor_mes{mes_objetivo:02d}={factor_obj:.3f}, "
                  f"{min(n,45)} días, factor={nivel_factor})")
        else:
            nivel_final = nivel_norm
            print(f"   ✅ nivel_reciente: {nivel_final:.2f} ped/día "
                  f"({min(n,45)} días válidos, sin escalar a mes objetivo)")

        return max(nivel_final, 0.1)

    # ============================================================
    # MULTIPLICADOR CYBER
    # ============================================================
    @staticmethod
    def _posicion_en_evento_cyber(fechas_cyber):
        """
        Dado un iterable de fechas Cyber, devuelve {fecha: posición} donde la
        posición es 1 para el primer día de cada bloque de días consecutivos,
        2 para el segundo, etc. (un Cyber suele durar 2-4 días seguidos y el
        primer día no se comporta igual que el último).
        """
        fechas = sorted({pd.Timestamp(f).normalize() for f in fechas_cyber})
        posiciones = {}
        pos = 0
        anterior = None
        for f in fechas:
            if anterior is not None and (f - anterior).days == 1:
                pos += 1
            else:
                pos = 1
            posiciones[f] = pos
            anterior = f
        return posiciones

    def _calcular_ratios_cyber_sobre_df(self, df_dia, etiqueta='tienda', solo=None):
        """
        Para UNA serie diaria (una tienda), calcula el ratio
        pedidos_del_día_cyber / baseline_de_día_normal para cada día Cyber.

        Baseline de cada día Cyber: promedio de los días del MISMO día de semana
        dentro de ±35 días, que no sean Cyber ni festivo y tengan orden > 0
        (hasta 6, los más cercanos). Si hay menos de 2, se usa cualquier día
        normal dentro de ±21 días (mínimo 3). Si tampoco hay, el día se omite.
        """
        if df_dia is None or len(df_dia) == 0 or COLUMNA_ES_CYBER not in df_dia.columns:
            return []

        df = df_dia.copy()
        df['fecha_promesa'] = pd.to_datetime(df['fecha_promesa']).dt.normalize()
        df[COLUMNA_ES_CYBER] = pd.to_numeric(df[COLUMNA_ES_CYBER], errors='coerce').fillna(0).astype(int)
        df['orden'] = pd.to_numeric(df['orden'], errors='coerce').fillna(0)
        df = df.sort_values('fecha_promesa').reset_index(drop=True)

        _cy_set = set(df.loc[df[COLUMNA_ES_CYBER] == 1, 'fecha_promesa'])
        _off = {f: _offset_black(f, _cy_set) for f in df['fecha_promesa'].unique()}
        if solo == 'black':
            # Black week: los días de la semana del Black Friday cuentan aunque no estén marcados Cyber
            _es_bw = df['fecha_promesa'].map(lambda f: _off.get(f) is not None)
            df.loc[_es_bw, COLUMNA_ES_CYBER] = 1
        df_cyber = df[(df[COLUMNA_ES_CYBER] == 1) & (df['orden'] > 0)]
        if solo == 'black':
            df_cyber = df_cyber[df_cyber['fecha_promesa'].map(lambda f: _off.get(f) is not None)]
        elif solo == 'normal':
            df_cyber = df_cyber[df_cyber['fecha_promesa'].map(lambda f: _off.get(f) is None)]
        if len(df_cyber) == 0:
            return []

        # Días "normales": sin Cyber, sin festivo, con pedidos
        mask_normal = _mask_sin_cyber(df) & (df['orden'] > 0)
        for col in [c for c in df.columns if c.startswith('festivo_')]:
            mask_normal = mask_normal & (df[col].isin(['ninguno', '0', '', 'nan']) | df[col].isna())
        df_normal = df[mask_normal].copy()
        if len(df_normal) == 0:
            return []

        posiciones = self._posicion_en_evento_cyber(df_cyber['fecha_promesa'])
        ratios = []

        for _, row in df_cyber.iterrows():
            fecha = row['fecha_promesa']
            pedidos = float(row['orden'])
            delta = (df_normal['fecha_promesa'] - fecha).dt.days

            cand = df_normal[
                (delta.abs() <= 35) &
                (df_normal['fecha_promesa'].dt.dayofweek == fecha.dayofweek)
            ].copy()
            cand['_dist'] = (cand['fecha_promesa'] - fecha).dt.days.abs()
            cand = cand.sort_values('_dist').head(6)
            estrategia = f'{len(cand)} mismos días de semana ±35d'

            if len(cand) < 2:
                cand = df_normal[delta.abs() <= 21].copy()
                estrategia = f'fallback {len(cand)} días normales ±21d'
                if len(cand) < 3:
                    print(f"      {fecha.date()}: sin baseline suficiente ({len(cand)} días) → omitido")
                    continue

            baseline = float(cand['orden'].mean())
            if baseline < 0.1:
                print(f"      {fecha.date()}: baseline muy bajo ({baseline:.2f}) → omitido")
                continue

            ratio = pedidos / baseline
            if ratio < 0.5 or ratio > 15.0:
                print(f"      {fecha.date()}: ratio fuera de rango ({ratio:.2f}x) → omitido")
                continue

            ratios.append({
                'fecha': fecha,
                'posicion': posiciones.get(fecha, 1),
                'offset_bf': _off.get(fecha),
                'pedidos': pedidos,
                'baseline': baseline,
                'ratio': ratio,
                'n_base': len(cand),
                'estrategia': estrategia,
                'origen': etiqueta,
            })
            print(f"      {fecha.date()} ({'Black Friday ' + format(_off.get(fecha), '+d') if _off.get(fecha) is not None else 'día ' + str(posiciones.get(fecha, 1)) + ' del Cyber'}, {etiqueta}): "
                  f"{pedidos:.1f} / {baseline:.1f} = {ratio:.2f}x  [{estrategia}]")

        return ratios

    @staticmethod
    def _consolidar_ratios_cyber(ratios, nivel):
        """
        Convierte la lista de ratios en el diccionario de multiplicadores:
        - 'multiplicador': promedio ponderado general (el evento más reciente pesa 1.5x)
        - 'por_posicion': {posición en el evento: multiplicador} cuando esa posición
          tiene ≥ 2 observaciones (si no, se usa el general).
        El multiplicador final nunca baja de 1.0: un Cyber no vende menos que un
        día normal; si los datos dicen lo contrario se avisa y se deja en 1.0.
        """
        if not ratios:
            return None

        fecha_max = max(r['fecha'] for r in ratios)
        # El "evento más reciente" = fechas dentro de los 7 días previos a la última
        for r in ratios:
            r['peso'] = 1.5 if (fecha_max - r['fecha']).days <= 7 else 1.0

        suma_p = sum(r['ratio'] * r['peso'] for r in ratios)
        suma_w = sum(r['peso'] for r in ratios)
        mult_general = suma_p / suma_w if suma_w > 0 else 1.0

        por_posicion = {}
        posiciones = sorted({r['posicion'] for r in ratios})
        for pos in posiciones:
            rs = [r for r in ratios if r['posicion'] == pos]
            if len(rs) >= 2:
                sp = sum(r['ratio'] * r['peso'] for r in rs)
                sw = sum(r['peso'] for r in rs)
                por_posicion[pos] = max(1.0, sp / sw) if sw > 0 else mult_general

        if mult_general < 1.0:
            print(f"   ⚠️ Multiplicador Cyber calculado < 1 ({mult_general:.2f}x): se fija en 1.0 "
                  f"(revisar datos de los días Cyber)")
            mult_general = 1.0

        n_eventos = 0
        fechas_ord = sorted({r['fecha'] for r in ratios})
        anterior = None
        for f in fechas_ord:
            if anterior is None or (f - anterior).days > 1:
                n_eventos += 1
            anterior = f

        return {
            'multiplicador': mult_general,
            'por_posicion': por_posicion,
            'n_dias': len(ratios),
            'n_eventos': n_eventos,
            'nivel': nivel,
            'detalle': ratios,
        }

    def calcular_multiplicador_cyber(self, df_historico_dia):
        """
        Multiplicador Cyber con fallback jerárquico:
          Nivel 1 (tienda): la tienda tiene ≥ 2 días Cyber con baseline en su
                   propio histórico → su propio factor.
          Nivel 2 (marca): tienda sin data suficiente (p. ej. Lima Centro, cuya
                   historia empieza después del último Cyber) → PROMEDIO del
                   factor Cyber de las tiendas de la misma marca que SÍ tienen
                   data. El factor de cada tienda = sus pedidos en Cyber vs lo
                   que esa misma tienda vende un día igual (mismo día de semana)
                   sin Cyber. Cada tienda pesa igual en el promedio; si la tienda
                   actual tenía 1 solo día Cyber, entra como una tienda más.
          Sin datos → None (los días Cyber futuros quedan sin ajuste y se avisa).
        """
        print(f"\n{'='*70}")
        print("CALCULANDO MULTIPLICADOR CYBER (sin la Black week, que se mide aparte)")
        print(f"{'='*70}")

        # ── NIVEL 1: tienda ─────────────────────────────────────────────────
        print(f"\n🔄 NIVEL 1 - TIENDA:")
        ratios_tienda = self._calcular_ratios_cyber_sobre_df(df_historico_dia, etiqueta='tienda', solo='normal')
        if len(ratios_tienda) >= 2:
            res = self._consolidar_ratios_cyber(ratios_tienda, 'tienda')
            self._imprimir_mult_cyber(res)
            return res
        if len(ratios_tienda) == 1:
            print(f"   ⚠️ Solo 1 día Cyber con baseline en la tienda → se promedia con las demás tiendas de la marca")
        else:
            print(f"   ⚠️ Sin días Cyber en el histórico de la tienda → se usa el promedio de la marca")

        # ── NIVEL 2: promedio de las tiendas de la marca con data ───────────
        marca_actual = getattr(self, 'marca_actual', None)
        df_global = getattr(self, 'df_completo_global', None)
        factores_tiendas = []   # un dict por tienda con data: {tienda, multiplicador, por_posicion, ratios}

        if len(ratios_tienda) == 1:
            factores_tiendas.append(self._factor_cyber_de_tienda(ratios_tienda, 'tienda actual'))

        if marca_actual and df_global is not None and COLUMNA_ES_CYBER in df_global.columns:
            print(f"\n🔄 NIVEL 2 - PROMEDIO DE TIENDAS {str(marca_actual).upper()} CON DATA CYBER:")
            df_m = df_global[df_global['Marca'].astype(str).str.upper() == str(marca_actual).upper()].copy()
            if len(df_m) > 0 and 'Tienda' in df_m.columns:
                df_m['fecha_promesa'] = pd.to_datetime(df_m['fecha_promesa'], errors='coerce')
                df_m = df_m.dropna(subset=['fecha_promesa'])
                df_m[COLUMNA_ES_CYBER] = pd.to_numeric(df_m[COLUMNA_ES_CYBER], errors='coerce').fillna(0).astype(int)

                tiendas_con_cyber = sorted(df_m.loc[df_m[COLUMNA_ES_CYBER] == 1, 'Tienda'].astype(str).unique())
                tienda_actual = str(getattr(self, 'tienda_actual', '') or '').upper()

                for tienda in tiendas_con_cyber:
                    if tienda_actual and (tienda.upper() == tienda_actual or tienda_actual in tienda.upper()):
                        continue  # la tienda actual ya se evaluó en el nivel 1
                    df_t = df_m[df_m['Tienda'].astype(str) == tienda]
                    agg = {'orden': 'sum', COLUMNA_ES_CYBER: 'max'}
                    for col in [c for c in df_t.columns if c.startswith('festivo_')]:
                        agg[col] = 'first'
                    df_t_dia = df_t.groupby('fecha_promesa', as_index=False).agg(agg)
                    print(f"\n   • {tienda}:")
                    ratios_t = self._calcular_ratios_cyber_sobre_df(df_t_dia, etiqueta=tienda, solo='normal')
                    if len(ratios_t) == 0:
                        print(f"      (sin días Cyber con baseline → no aporta)")
                        continue
                    factores_tiendas.append(self._factor_cyber_de_tienda(ratios_t, tienda))

        if len(factores_tiendas) == 0:
            print(f"\n   ⚠️ Sin historia Cyber en la tienda ni en otras tiendas de la marca → "
                  f"los días Cyber futuros NO se ajustan")
            return None

        res = self._promediar_factores_cyber(factores_tiendas)
        self._imprimir_mult_cyber(res)
        return res

    @staticmethod
    def _factor_cyber_de_tienda(ratios, tienda):
        """Factor Cyber de UNA tienda: promedio de sus ratios (y por posición en el evento)."""
        # Misma ponderación que el nivel tienda (evento más reciente pesa 1.5x)
        res_t = SistemaJerarquicoV13._consolidar_ratios_cyber(ratios, tienda)
        mult = float(res_t['multiplicador'])
        por_pos = {}
        for pos in sorted({r['posicion'] for r in ratios}):
            rs = [r for r in ratios if r['posicion'] == pos]
            sw = sum(r.get('peso', 1.0) for r in rs)
            por_pos[pos] = float(sum(r['ratio'] * r.get('peso', 1.0) for r in rs) / sw) if sw > 0 else mult
        fechas = sorted({r['fecha'] for r in ratios})
        n_ev, ant = 0, None
        for f in fechas:
            if ant is None or (f - ant).days > 1:
                n_ev += 1
            ant = f
        print(f"      → factor {tienda}: {mult:.2f}x ({len(ratios)} días, {n_ev} evento(s))")
        return {'tienda': tienda, 'multiplicador': mult, 'por_posicion': por_pos,
                'n_dias': len(ratios), 'n_eventos': n_ev, 'ratios': ratios}

    @staticmethod
    def _promediar_factores_cyber(factores):
        """
        Nivel marca: promedio simple (una tienda = un voto) de los factores de las
        tiendas con data. Por posición en el evento solo si ≥ 2 tiendas tienen esa
        posición; si no, se usa el general. Piso 1.0.
        """
        mult_general = float(np.mean([f['multiplicador'] for f in factores]))
        if mult_general < 1.0:
            print(f"   ⚠️ Promedio de marca < 1 ({mult_general:.2f}x): se fija en 1.0")
            mult_general = 1.0

        por_posicion = {}
        posiciones = sorted({p for f in factores for p in f['por_posicion']})
        for pos in posiciones:
            vals = [f['por_posicion'][pos] for f in factores if pos in f['por_posicion']]
            if len(vals) >= 2:
                por_posicion[pos] = max(1.0, float(np.mean(vals)))

        detalle = [r for f in factores for r in f['ratios']]
        return {
            'multiplicador': mult_general,
            'por_posicion': por_posicion,
            'n_dias': len(detalle),
            'n_eventos': max(f['n_eventos'] for f in factores),
            'n_tiendas': len(factores),
            'tiendas': [f['tienda'] for f in factores],
            'nivel': 'marca',
            'detalle': detalle,
        }

    @staticmethod
    def _imprimir_mult_cyber(res):
        if not res:
            return
        if res.get('nivel') == 'marca':
            print(f"\n   ✅ Multiplicador Cyber [marca = promedio de {res.get('n_tiendas', 0)} tienda(s): "
                  f"{', '.join(res.get('tiendas', []))}]: {res['multiplicador']:.2f}x")
        else:
            print(f"\n   ✅ Multiplicador Cyber [{res['nivel']}]: {res['multiplicador']:.2f}x "
                  f"({res['n_dias']} días en {res['n_eventos']} evento(s))")
        for pos, m in sorted(res.get('por_posicion', {}).items()):
            print(f"      día {pos} del Cyber: {m:.2f}x")

    def calcular_multiplicador_black(self, df_historico_dia):
        """
        Multiplicador de la Black week, por distancia al Black Friday (offset).
        Cada día de la Black week histórica se compara con lo que la misma tienda
        vende un día normal igual (mismo día de semana, ±35 días, sin Cyber ni festivo).
          Nivel 1 (tienda): la tienda tiene ≥ 3 días de Black week con baseline.
          Nivel 2 (marca): promedio por offset de las tiendas de la marca con data
                   (una tienda = un voto), incluida la tienda actual si tiene algo.
        Devuelve {'por_offset': {offset: mult}, 'multiplicador': general, 'nivel', ...}
        o None si no hay Black week en la historia (entonces se usa el Cyber general).
        """
        print(f"\n{'='*70}")
        print("CALCULANDO MULTIPLICADOR BLACK WEEK (alineado al Black Friday)")
        print(f"{'='*70}")
        print("   Black Friday por año: " + ", ".join(f"{a}: {_black_friday_de(a).date()}" for a in sorted(FECHAS_BLACK_FRIDAY)))

        def _por_offset(ratios):
            out = {}
            for off in sorted({r['offset_bf'] for r in ratios}):
                rs = [r['ratio'] for r in ratios if r['offset_bf'] == off]
                out[off] = float(np.mean(rs))
            return out

        print(f"\n🔄 NIVEL 1 - TIENDA:")
        ratios_t = self._calcular_ratios_cyber_sobre_df(df_historico_dia, etiqueta='tienda', solo='black')
        if len(ratios_t) >= 3:
            po = {k: max(1.0, v) for k, v in _por_offset(ratios_t).items()}
            res = {'por_offset': po, 'multiplicador': max(1.0, float(np.mean([r['ratio'] for r in ratios_t]))),
                   'nivel': 'tienda', 'n_dias': len(ratios_t), 'detalle': ratios_t}
            self._imprimir_mult_black(res)
            return res

        factores = []
        if ratios_t:
            factores.append(('tienda actual', _por_offset(ratios_t)))
        marca_actual = getattr(self, 'marca_actual', None)
        df_global = getattr(self, 'df_completo_global', None)
        if marca_actual and df_global is not None and 'Tienda' in df_global.columns:
            print(f"\n🔄 NIVEL 2 - PROMEDIO DE TIENDAS {str(marca_actual).upper()} CON BLACK WEEK:")
            df_m = df_global[df_global['Marca'].astype(str).str.upper() == str(marca_actual).upper()].copy()
            if len(df_m) > 0:
                df_m['fecha_promesa'] = pd.to_datetime(df_m['fecha_promesa'], errors='coerce')
                df_m = df_m.dropna(subset=['fecha_promesa'])
                if COLUMNA_ES_CYBER not in df_m.columns:
                    df_m[COLUMNA_ES_CYBER] = 0
                df_m[COLUMNA_ES_CYBER] = pd.to_numeric(df_m[COLUMNA_ES_CYBER], errors='coerce').fillna(0).astype(int)
                tienda_actual = str(getattr(self, 'tienda_actual', '') or '').upper()
                for tienda in sorted(df_m['Tienda'].astype(str).unique()):
                    if tienda_actual and (tienda.upper() == tienda_actual or tienda_actual in tienda.upper()):
                        continue
                    df_t = df_m[df_m['Tienda'].astype(str) == tienda]
                    agg = {'orden': 'sum', COLUMNA_ES_CYBER: 'max'}
                    for col in [c for c in df_t.columns if c.startswith('festivo_')]:
                        agg[col] = 'first'
                    df_t_dia = df_t.groupby('fecha_promesa', as_index=False).agg(agg)
                    rs = self._calcular_ratios_cyber_sobre_df(df_t_dia, etiqueta=tienda, solo='black')
                    if rs:
                        factores.append((tienda, _por_offset(rs)))
        if not factores:
            print("   ⚠️ Sin Black week en la historia de la tienda ni de la marca → se usa el Cyber general")
            return None
        po = {}
        for off in sorted({o for _, f in factores for o in f}):
            vals = [f[off] for _, f in factores if off in f]
            po[off] = max(1.0, float(np.mean(vals)))
        res = {'por_offset': po, 'multiplicador': max(1.0, float(np.mean(list(po.values())))),
               'nivel': 'marca', 'tiendas': [t for t, _ in factores], 'n_tiendas': len(factores)}
        self._imprimir_mult_black(res)
        return res

    @staticmethod
    def _imprimir_mult_black(res):
        if not res:
            return
        extra = f" ({res.get('n_tiendas')} tienda(s): {', '.join(res.get('tiendas', []))})" if res.get('nivel') == 'marca' else ''
        print(f"\n   ✅ Multiplicador Black week [{res['nivel']}]{extra}: {res['multiplicador']:.2f}x")
        for off, m in sorted(res['por_offset'].items()):
            print(f"      Black Friday {off:+d}: {m:.2f}x")

    def _obtener_mult_black(self, offset):
        """Multiplicador de un día futuro de Black week. Offset sin dato → el más cercano."""
        res = getattr(self, '_multiplicador_black', None)
        if not res or not res.get('por_offset'):
            return None
        po = res['por_offset']
        if offset in po:
            return po[offset]
        cerca = min(po, key=lambda o: (abs(o - offset), o))
        return po[cerca]

    def _obtener_mult_cyber(self, posicion=1):
        """Multiplicador a aplicar a un día Cyber futuro según su posición en el evento."""
        res = getattr(self, '_multiplicador_cyber', None)
        if not res:
            return None
        return res.get('por_posicion', {}).get(posicion, res['multiplicador'])

    def calcular_multiplicadores_post_pago_dia_semana(self, df_historico_dia):
        """
        Calcula multiplicadores por día de semana y ventana de pago.

        Fórmula: hist_avg(dia, ventana) / nivel_reciente
        El baseline es lo que el ML predice en días normales sin pago ni festivo.
        Esto captura cuánto más alto es cada slot respecto al nivel base del modelo.

        Jerarquía de dos niveles:
          Nivel 1 — dia_semana × ventana_pago: si hay ≥ 3 observaciones.
          Nivel 2 — dia_semana solo (todas las ventanas): fallback cuando
                    Nivel 1 no tiene datos suficientes. Siempre disponible
                    con historial de varios meses.

        Nunca queda una combinación sin multiplicador por falta de datos.

        Fix de tildes: usa los valores reales de dia_semana presentes en los
        datos para construir las claves del diccionario, evitando el bug de
        'miercoles' vs 'miércoles' que causaba que el lookup fallara silenciosamente.
        """

        print(f"\n{'='*70}")
        print("CALCULANDO MULTIPLICADORES POR DÍA DE SEMANA Y VENTANA DE PAGO")
        print(f"{'='*70}")

        # Preparar datos con ventanas pago — histórico COMPLETO (para fallback de combos raros)
        df_completo, columnas_festivos = self.preparar_datos_con_ventanas_pago(df_historico_dia)

        # Excluir festivos (y días Cyber) en ambos conjuntos
        def _excluir_festivos(df_in, cols_fest):
            mask = pd.Series([True] * len(df_in), index=df_in.index)
            for col in cols_fest:
                if col in df_in.columns:
                    mask = mask & (df_in[col].isin(['ninguno', '0', '', 'nan']) | df_in[col].isna())
            mask = mask & _mask_sin_cyber(df_in)
            return df_in[mask].copy()

        df_sf_completo = _excluir_festivos(df_completo, columnas_festivos)

        if len(df_sf_completo) < 30:
            print(f"   ⚠️ Pocos datos sin festivos ({len(df_sf_completo)} < 30)")
            return self._calcular_multiplicadores_post_pago_fallback()

        # ── Limitar también a los últimos 60 días para hist_avg principal ────
        fecha_max = df_sf_completo['fecha_promesa'].max()
        fecha_min_60 = fecha_max - pd.Timedelta(days=60)
        df_sf_60 = df_sf_completo[df_sf_completo['fecha_promesa'] >= fecha_min_60].copy()

        if len(df_sf_60) < 5:
            print(f"   ⚠️ Insuficiente data en 60d ({len(df_sf_60)} días < 5)")
            return self._calcular_multiplicadores_post_pago_fallback()

        # ── Factor estacional ────────────────────────────────────────────────
        # Aquí solo necesitamos el factor para deseasonalizar el hist_avg.
        try:
            factor_estacional, nivel_factor_str = self._calcular_factor_estacional_con_fallback(df_historico_dia)
        except Exception as e:
            print(f"   ⚠️ Error calculando factor estacional (se continúa sin él): {e}")
            factor_estacional = None

        def _deseasonalizar(df_in, col='orden'):
            """Devuelve serie con orden / factor_estacional(mes), o orden si no hay factor."""
            if factor_estacional is None:
                return df_in[col].values.astype(float)
            factores = df_in['fecha_promesa'].dt.month.map(factor_estacional).fillna(1.0).clip(lower=0.1)
            return (df_in[col] / factores).values.astype(float)

        # ── baseline = nivel_reciente_norm (sin escalar al mes objetivo)
        # Usa TODOS los días no-festivo de los últimos 60d deseasonalizados —
        # no solo los de ventana "normal". La deseasonalización elimina el sesgo
        # por quincenas, por lo que no es necesario filtrar por ventana aquí.
        df_base_60 = df_sf_60[df_sf_60['orden'] > 0].sort_values(
            'fecha_promesa', ascending=False
        ).reset_index(drop=True)

        if len(df_base_60) < 5:
            print(f"   ⚠️ Baseline insuficiente en 60d ({len(df_base_60)} días < 5)")
            return self._calcular_multiplicadores_post_pago_fallback()

        n_norm = len(df_base_60)
        vals_norm = _deseasonalizar(df_base_60)
        if n_norm >= 45:
            pesos_b = np.where(np.arange(45) < 15, 2.0, 1.0)
            baseline = float(np.average(vals_norm[:45], weights=pesos_b))
        else:
            tercio = max(1, n_norm // 3)
            pesos_b = np.ones(n_norm)
            pesos_b[:tercio] = 3.0; pesos_b[tercio:2*tercio] = 2.0
            baseline = float(np.average(vals_norm, weights=pesos_b))
        baseline = max(baseline, 0.1)

        print(f"\n   Baseline (nivel_reciente_norm, 60d): {baseline:.2f} ped/día")
        print(f"   Factor estacional: {'sí' if factor_estacional else 'no'}")

        # ── Orden de días y ventanas ─────────────────────────────────────────
        orden_dia = {'lunes': 0, 'martes': 1, 'miércoles': 2, 'miercoles': 2,
                     'jueves': 3, 'viernes': 4, 'sábado': 5, 'sabado': 5, 'domingo': 6}
        dias_en_datos = sorted(
            df_sf_completo['dia_semana'].dropna().unique().tolist(),
            key=lambda d: orden_dia.get(str(d).lower(), 99)
        )
        ventanas_interes = ['pre_pago', 'pre_pago_inmediato', 'dia_pago', 'post_pago', 'normal']

        # ── NIVEL 2: fallback por dia_semana solo (últimos 60d deseasonalizados) ──
        mult_por_dia = {}

        print(f"\n   --- Nivel 2 (dia_semana solo, 60d deseasonalizado) ---")
        print(f"   {'Día':12} | {'HistDes':>9} | {'Base':>7} | {'N':>4} | Mult")
        print(f"   {'-'*60}")

        for dia in dias_en_datos:
            df_dia_60 = df_sf_60[df_sf_60['dia_semana'] == dia]
            if len(df_dia_60) == 0:
                # Fallback al histórico completo si no hay datos en 60d
                df_dia_60 = df_sf_completo[df_sf_completo['dia_semana'] == dia]
            if len(df_dia_60) == 0:
                continue
            hist_avg_des = float(np.mean(_deseasonalizar(df_dia_60)))
            count = len(df_dia_60)
            mult = max(0.20, min(hist_avg_des / baseline if baseline > 0 else 1.0, 3.0))
            mult_por_dia[dia] = mult
            print(f"   {dia:12} | {hist_avg_des:9.2f} | {baseline:7.2f} | {count:4} | {mult:.2f}x ({(mult-1)*100:+.1f}%)")

        if len(mult_por_dia) == 0:
            print(f"\n   ⚠️ Sin multiplicadores de día de semana, usando fallback")
            return self._calcular_multiplicadores_post_pago_fallback()

        # ── NIVEL 1: dia_semana × ventana_pago (últimos 60d deseasonalizados) ─
        multiplicadores = {}

        print(f"\n   --- Nivel 1 (dia_semana × ventana_pago, 60d deseasonalizado) ---")
        print(f"   {'Día':12} | {'Ventana':18} | {'HistDes':>9} | {'Base':>7} | {'N':>4} | Mult   | Fuente")
        print(f"   {'-'*90}")

        for dia in dias_en_datos:
            multiplicadores[dia] = {}
            fallback_dia = mult_por_dia.get(dia, 1.0)

            for ventana in ventanas_interes:
                # Primero buscar en 60d
                df_filt = df_sf_60[
                    (df_sf_60['dia_semana'] == dia) &
                    (df_sf_60['ventana_pago'] == ventana)
                ]
                count_60 = len(df_filt)

                if count_60 >= 3:
                    hist_avg_des = float(np.mean(_deseasonalizar(df_filt)))
                    mult = max(0.20, min(hist_avg_des / baseline if baseline > 0 else 1.0, 3.0))
                    fuente = f'nivel1_60d(n={count_60})'
                else:
                    # Fallback: histórico completo deseasonalizado
                    df_filt_all = df_sf_completo[
                        (df_sf_completo['dia_semana'] == dia) &
                        (df_sf_completo['ventana_pago'] == ventana)
                    ]
                    count_all = len(df_filt_all)
                    if count_all >= 3:
                        hist_avg_des = float(np.mean(_deseasonalizar(df_filt_all)))
                        mult = max(0.20, min(hist_avg_des / baseline if baseline > 0 else 1.0, 3.0))
                        fuente = f'nivel1_hist(n={count_all})'
                    elif count_all >= 2:
                        # Nivel 1b: within-day ratio con historial completo.
                        # Calcula cuánto difiere esta ventana respecto al promedio de todos
                        # los días iguales (sin festivos, historial completo), y aplica ese
                        # ratio sobre el multiplicador de día de semana ya calculado.
                        # Así el denominador siempre tiene datos suficientes aunque
                        # nunca haya un domingo "normal" puro en los 60d recientes.
                        df_dia_completo = df_sf_completo[df_sf_completo['dia_semana'] == dia]
                        avg_dia_all = float(np.mean(_deseasonalizar(df_dia_completo))) if len(df_dia_completo) > 0 else baseline
                        avg_ventana_all = float(np.mean(_deseasonalizar(df_filt_all)))
                        ratio_within = avg_ventana_all / avg_dia_all if avg_dia_all > 0 else 1.0
                        mult = max(0.20, min(fallback_dia * ratio_within, 3.0))
                        hist_avg_des = avg_ventana_all
                        fuente = f'nivel1b_ratio(n={count_all})'
                    else:
                        hist_avg_des = float(np.mean(_deseasonalizar(df_filt))) if count_60 > 0 else 0.0
                        mult = fallback_dia
                        fuente = f'nivel2(n={count_all})'

                multiplicadores[dia][ventana] = mult
                print(f"   {dia:12} | {ventana:18} | {hist_avg_des:9.2f} | {baseline:7.2f} | {count_60:4} | {mult:.2f}x | {fuente}")

        print(f"\n   ✅ Multiplicadores calculados para {len(multiplicadores)} días de semana")

        return {
            'multiplicadores': multiplicadores,
            'mult_por_dia':    mult_por_dia,
            'baseline':        baseline,
            'nivel':           'tienda',
            'tipo':            'post_pago_dia_semana'
        }
    def _calcular_multiplicadores_post_pago_fallback(self):
        """
        Fallback: Si no hay suficiente data para post_pago_dia_semana,
        usar ventana_pago (más simple)
        """
        
        print(f"\n   🔄 Fallback a VENTANA_PAGO (sin distinguir día de semana)")
        
        return self.calcular_multiplicadores_ventana_pago(self.df_dia_historico)


    def calcular_multiplicadores_ventana_pago(self, df_historico_dia):
        """
        Calcula multiplicadores SOLO por ventana pago
        (sin distinguir día de semana)
        
        Output: {ventana: multiplicador}
        Ejemplo: {
            'pre_pago': 0.88x,
            'post_pago': 1.10x,
            'normal': 1.00x
        }
        """
        
        print(f"\n{'='*70}")
        print("CALCULANDO MULTIPLICADORES VENTANA PAGO")
        print(f"{'='*70}")
        
        # Preparar datos con ventanas
        df, _ = self.preparar_datos_con_ventanas_pago(df_historico_dia)
        
        # Excluir festivos y días Cyber
        columnas_festivos = [col for col in df.columns if col.startswith('festivo_')]
        mask_sin_festivos = pd.Series([True] * len(df), index=df.index)
        for col in columnas_festivos:
            if col in df.columns:
                mask_sin_festivos = mask_sin_festivos & (
                    df[col].isin(['ninguno', '0', '', 'nan']) |
                    df[col].isna()
                )
        mask_sin_festivos = mask_sin_festivos & _mask_sin_cyber(df)

        df_sin_festivos = df[mask_sin_festivos].copy()
        
        if len(df_sin_festivos) < 30:
            print(f"   ⚠️ NIVEL 1: Pocos datos ({len(df_sin_festivos)} < 30)")
            return self._calcular_multiplicadores_ventana_pago_fallback()
        
        # Baseline: días normales
        df_baseline = df_sin_festivos[df_sin_festivos['ventana_pago'] == 'normal']
        
        if len(df_baseline) < 10:  # ✅ Reducido de 20 a 10
            print(f"   ⚠️ NIVEL 1: Baseline insuficiente ({len(df_baseline)} < 10)")
            return self._calcular_multiplicadores_ventana_pago_fallback()
        
        baseline = df_baseline['orden'].mean()
        
        print(f"\n   ✅ NIVEL 1 - TIENDA ESPECÍFICA:")
        print(f"      Baseline (normal): {baseline:.1f} pedidos/día")
        
        # Calcular por ventana
        multiplicadores = {}
        
        ventanas_orden = ['pre_pago', 'pre_pago_inmediato', 'dia_pago', 'post_pago']
        
        print(f"\n      Ventana            | Promedio | N  | Multiplicador")
        print(f"      {'-'*60}")
        
        for ventana in ventanas_orden:
            df_ventana = df_sin_festivos[df_sin_festivos['ventana_pago'] == ventana]
            
            if len(df_ventana) < 3:  # ✅ Reducido de 5 a 3
                continue
            
            promedio = df_ventana['orden'].mean()
            count = len(df_ventana)
            mult = promedio / baseline if baseline > 0 else 1.0
            
            multiplicadores[ventana] = mult
            
            print(f"      {ventana:18} | {promedio:8.1f} | {count:2} | {mult:.2f}x ({(mult-1)*100:+.1f}%)")
        
        if len(multiplicadores) == 0:
            print(f"\n   ⚠️ No se calcularon multiplicadores")
            return self._calcular_multiplicadores_ventana_pago_fallback()
        
        print(f"\n   ✅ {len(multiplicadores)} multiplicadores calculados")
        
        return {
            'multiplicadores': multiplicadores,
            'baseline': baseline,
            'nivel': 'tienda',
            'tipo': 'ventana_pago'
        }


    def _calcular_multiplicadores_ventana_pago_fallback(self):
        """
        Fallback jerárquico para ventana_pago
        """
        
        print(f"\n   ⚠️ No se pudo calcular ventana_pago en nivel 1")
        return None

    def _calcular_multiplicadores_dia_semana_fallback(self):
        """Fallback jerárquico para multiplicadores de día de semana"""
        
        # NIVEL 2: MARCA + CIUDAD
        if hasattr(self, 'marca_actual') and hasattr(self, 'ciudad_actual'):
            df_global = getattr(self, 'df_completo_global', self.df_completo)
            
            df_marca_ciudad = df_global[
                (df_global['Marca'].str.upper() == self.marca_actual.upper()) &
                (df_global['Ciudad'].str.upper() == self.ciudad_actual.upper())
            ]
            
            if len(df_marca_ciudad) > 0:
                print(f"\n   🔄 Intentando NIVEL 2 - MARCA + CIUDAD...")
                
                # Agregar a nivel día
                df_dia = df_marca_ciudad.groupby('fecha_promesa', as_index=False).agg({
                    'orden': 'sum'
                })
                
                # Copiar columnas necesarias
                for col in ['dia_semana', 'festivo_nacional']:
                    if col in df_marca_ciudad.columns:
                        df_dia = df_dia.merge(
                            df_marca_ciudad.groupby('fecha_promesa')[col].agg(_agg_contexto_col(col)).reset_index(),
                            on='fecha_promesa',
                            how='left'
                        )
                
                resultado = self._calcular_multiplicadores_dia_semana_nivel(df_dia, 'MARCA + CIUDAD', min_dias=20)
                if resultado:
                    return resultado
        
        # NIVEL 3: CIUDAD
        if hasattr(self, 'ciudad_actual'):
            df_global = getattr(self, 'df_completo_global', self.df_completo)
            
            df_ciudad = df_global[
                df_global['Ciudad'].str.upper() == self.ciudad_actual.upper()
            ]
            
            if len(df_ciudad) > 0:
                print(f"\n   🔄 Intentando NIVEL 3 - CIUDAD...")
                
                df_dia = df_ciudad.groupby('fecha_promesa', as_index=False).agg({
                    'orden': 'sum'
                })
                
                for col in ['dia_semana', 'festivo_nacional']:
                    if col in df_ciudad.columns:
                        df_dia = df_dia.merge(
                            df_ciudad.groupby('fecha_promesa')[col].agg(_agg_contexto_col(col)).reset_index(),
                            on='fecha_promesa',
                            how='left'
                        )
                
                resultado = self._calcular_multiplicadores_dia_semana_nivel(df_dia, 'CIUDAD', min_dias=30)
                if resultado:
                    return resultado
        
        # NIVEL 4: MARCA
        if hasattr(self, 'marca_actual'):
            df_global = getattr(self, 'df_completo_global', self.df_completo)
            
            df_marca = df_global[
                df_global['Marca'].str.upper() == self.marca_actual.upper()
            ]
            
            if len(df_marca) > 0:
                print(f"\n   🔄 Intentando NIVEL 4 - MARCA...")
                
                df_dia = df_marca.groupby('fecha_promesa', as_index=False).agg({
                    'orden': 'sum'
                })
                
                for col in ['dia_semana', 'festivo_nacional']:
                    if col in df_marca.columns:
                        df_dia = df_dia.merge(
                            df_marca.groupby('fecha_promesa')[col].agg(_agg_contexto_col(col)).reset_index(),
                            on='fecha_promesa',
                            how='left'
                        )
                
                resultado = self._calcular_multiplicadores_dia_semana_nivel(df_dia, 'MARCA', min_dias=30)
                if resultado:
                    return resultado
        
        print(f"\n   ⚠️ No se pudo calcular multiplicador en ningún nivel")
        return None


    def _calcular_multiplicadores_dia_semana_nivel(self, df_dia, nivel, min_dias):
        """Helper para calcular multiplicadores de día de semana en un nivel específico"""
        
        if 'dia_semana' not in df_dia.columns:
            return None
        
        # Excluir festivos
        if 'festivo_nacional' in df_dia.columns:
            df_sin_festivos = df_dia[df_dia['festivo_nacional'] == 'ninguno'].copy()
        else:
            df_sin_festivos = df_dia.copy()
        
        if len(df_sin_festivos) < min_dias:
            print(f"   ⚠️ {nivel}: Pocos datos ({len(df_sin_festivos)} < {min_dias})")
            return None
        
        # Calcular promedios
        promedios = df_sin_festivos.groupby('dia_semana')['orden'].agg(['mean', 'count'])
        
        # Verificar suficiente data por día
        dias_con_poca_data = promedios[promedios['count'] < 3]
        
        if len(dias_con_poca_data) > 3:
            print(f"   ⚠️ {nivel}: Muchos días con poca data")
            return None
        
        baseline = df_sin_festivos['orden'].mean()
        
        # Calcular multiplicadores
        multiplicadores = {}
        
        print(f"\n   ✅ {nivel}:")
        print(f"      Baseline: {baseline:.1f} pedidos/día")
        print(f"\n      Día Semana | Promedio | Multiplicador")
        print(f"      {'-'*45}")
        
        dias_orden = DIAS_SEMANA_CANONICOS
        
        for dia in dias_orden:
            if dia not in promedios.index:
                continue
            
            promedio = promedios.loc[dia, 'mean']
            count = promedios.loc[dia, 'count']
            
            mult = promedio / baseline if baseline > 0 else 1.0
            
            if count >= 3:
                multiplicadores[dia] = mult
                print(f"      {dia:10} | {promedio:8.1f} | {mult:.2f}x ({(mult-1)*100:+.1f}%)")
        
        if len(multiplicadores) < 5:
            print(f"   ⚠️ {nivel}: Insuficientes días ({len(multiplicadores)} < 5)")
            return None
        
        print(f"\n   ✅ {len(multiplicadores)} multiplicadores calculados para {nivel}")
        
        return {
            'multiplicadores': multiplicadores,
            'baseline': baseline,
            'nivel': nivel.lower().replace(' ', '_'),
            'tipo': 'dia_semana_base'
        }

    def calcular_multiplicadores_post_pago_por_dia_semana(self, df_historico_dia):
        """
        Calcula multiplicadores para días de la semana dentro de ventana post-pago
        Teoría: El efecto no depende de días exactos, sino de:
        - Estar en ventana 0-6 días post-pago (halo)
        - Y del día de la semana específico (jueves < viernes < sábado)
        """
        
        print(f"\n{'='*70}")
        print("CALCULANDO MULTIPLICADORES POST-PAGO POR DÍA DE SEMANA")
        print(f"{'='*70}")
        
        if 'tipo_pago_cat' not in df_historico_dia.columns or 'dia_semana' not in df_historico_dia.columns:
            print("   ⚠️ Sin información de días de pago o día de semana")
            return None
        
        # Ordenar por fecha
        df_dia = df_historico_dia.sort_values('fecha_promesa').copy()
        
        # Identificar días de pago
        dias_pago_mask = df_dia['tipo_pago_cat'].isin(['quincena', 'fin_mes'])
        n_dias_pago = dias_pago_mask.sum()
        
        if n_dias_pago < 6:
            print(f"   ⚠️ NIVEL 1: Insuficientes días de pago en tienda ({n_dias_pago} < 6)")
            return self._calcular_multiplicadores_post_pago_fallback()
        
        # Marcar días en ventana 0-6 post-pago
        df_dia['en_ventana_post_pago'] = False
        
        for i in range(len(df_dia)):
            if df_dia.iloc[i]['tipo_pago_cat'] in ['quincena', 'fin_mes']:
                # Marcar los siguientes 0-6 días (incluyendo el día de pago)
                for j in range(i, min(i+7, len(df_dia))):
                    df_dia.iloc[j, df_dia.columns.get_loc('en_ventana_post_pago')] = True
        
        # Excluir festivos para no contaminar el análisis
        if 'festivo_nacional' in df_dia.columns:
            df_sin_festivos = df_dia[df_dia['festivo_nacional'] == 'ninguno'].copy()
        else:
            df_sin_festivos = df_dia.copy()
        
        if len(df_sin_festivos) < 30:
            print(f"   ⚠️ Pocos datos sin festivos ({len(df_sin_festivos)} días)")
            return None
        
        # Calcular promedios por día de semana EN ventana post-pago
        df_post_pago = df_sin_festivos[df_sin_festivos['en_ventana_post_pago'] == True]
        promedios_post_pago = df_post_pago.groupby('dia_semana')['orden'].agg(['mean', 'count'])
        
        # Calcular promedios por día de semana FUERA de ventana post-pago (baseline)
        df_normal = df_sin_festivos[df_sin_festivos['en_ventana_post_pago'] == False]
        promedios_normal = df_normal.groupby('dia_semana')['orden'].agg(['mean', 'count'])
        
        if len(df_normal) < 20:
            print(f"   ⚠️ Poco baseline ({len(df_normal)} días)")
            return None
        
        # Calcular multiplicadores
        multiplicadores = {}
        
        print(f"\n   ✅ NIVEL 1 - TIENDA ESPECÍFICA:")
        print(f"      Días de pago históricos: {n_dias_pago}")
        print(f"      Días en ventana post-pago: {len(df_post_pago)}")
        print(f"      Días normales (baseline): {len(df_normal)}")
        print(f"\n      Día Semana | Post-Pago | Normal | N_post | N_norm | Multiplicador")
        print(f"      {'-'*75}")
        
        dias_orden = DIAS_SEMANA_CANONICOS
        
        for dia in dias_orden:
            if dia not in promedios_post_pago.index or dia not in promedios_normal.index:
                continue
            
            promedio_post = promedios_post_pago.loc[dia, 'mean']
            count_post = promedios_post_pago.loc[dia, 'count']
            
            promedio_norm = promedios_normal.loc[dia, 'mean']
            count_norm = promedios_normal.loc[dia, 'count']
            
            # Calcular multiplicador
            mult = promedio_post / promedio_norm if promedio_norm > 0 else 1.0
            
            # Solo guardar si:
            # 1. Incremento significativo (>5%)
            # 2. Suficiente data post-pago (mínimo 3 observaciones)
            # 3. Suficiente data normal (mínimo 5 observaciones)
            guardar = mult >= 1.05 and count_post >= 3 and count_norm >= 5
            simbolo = "✓" if guardar else " "
            
            print(f"      {dia:10} | {promedio_post:9.1f} | {promedio_norm:6.1f} | {int(count_post):6} | {int(count_norm):6} | {mult:.2f}x ({(mult-1)*100:+.1f}%) {simbolo}")
            
            if guardar:
                multiplicadores[dia] = mult
        
        if len(multiplicadores) == 0:
            print(f"\n   ⚠️ No se detectaron incrementos significativos")
            return None
        
        print(f"\n   ✅ {len(multiplicadores)} multiplicadores calculados")
        
        return {
            'multiplicadores': multiplicadores,
            'nivel': 'tienda',
            'n_dias_pago': n_dias_pago,
            'tipo': 'por_dia_semana'
        }


    def _calcular_multiplicadores_post_pago_fallback(self):
        """Fallback jerárquico cuando no hay suficiente data en tienda"""
        
        # NIVEL 2: MARCA + CIUDAD
        if hasattr(self, 'marca_actual') and hasattr(self, 'ciudad_actual'):
            df_global = getattr(self, 'df_completo_global', self.df_completo)
            
            df_marca_ciudad = df_global[
                (df_global['Marca'].str.upper() == self.marca_actual.upper()) &
                (df_global['Ciudad'].str.upper() == self.ciudad_actual.upper())
            ]
            
            if len(df_marca_ciudad) > 0:
                print(f"\n   🔄 Intentando NIVEL 2 - MARCA + CIUDAD...")
                
                df_dia = df_marca_ciudad.groupby('fecha_promesa', as_index=False).agg({
                    'orden': 'sum'
                })
                
                # Copiar columnas necesarias
                for col in ['tipo_pago_cat', 'dia_semana', 'festivo_nacional', COLUMNA_ES_CYBER, COLUMNA_CYBER]:
                    if col in df_marca_ciudad.columns:
                        df_dia = df_dia.merge(
                            df_marca_ciudad.groupby('fecha_promesa')[col].agg(_agg_contexto_col(col)).reset_index(),
                            on='fecha_promesa',
                            how='left'
                        )
                
                resultado = self._calcular_multiplicadores_nivel(df_dia, 'MARCA + CIUDAD', 6)
                if resultado:
                    return resultado
        
        # NIVEL 3: CIUDAD
        if hasattr(self, 'ciudad_actual'):
            df_global = getattr(self, 'df_completo_global', self.df_completo)
            
            df_ciudad = df_global[
                df_global['Ciudad'].str.upper() == self.ciudad_actual.upper()
            ]
            
            if len(df_ciudad) > 0:
                print(f"\n   🔄 Intentando NIVEL 3 - CIUDAD...")
                
                df_dia = df_ciudad.groupby('fecha_promesa', as_index=False).agg({
                    'orden': 'sum'
                })
                
                for col in ['tipo_pago_cat', 'dia_semana', 'festivo_nacional', COLUMNA_ES_CYBER, COLUMNA_CYBER]:
                    if col in df_ciudad.columns:
                        df_dia = df_dia.merge(
                            df_ciudad.groupby('fecha_promesa')[col].agg(_agg_contexto_col(col)).reset_index(),
                            on='fecha_promesa',
                            how='left'
                        )
                
                resultado = self._calcular_multiplicadores_nivel(df_dia, 'CIUDAD', 10)
                if resultado:
                    return resultado
        
        # NIVEL 4: MARCA
        if hasattr(self, 'marca_actual'):
            df_global = getattr(self, 'df_completo_global', self.df_completo)
            
            df_marca = df_global[
                df_global['Marca'].str.upper() == self.marca_actual.upper()
            ]
            
            if len(df_marca) > 0:
                print(f"\n   🔄 Intentando NIVEL 4 - MARCA...")
                
                df_dia = df_marca.groupby('fecha_promesa', as_index=False).agg({
                    'orden': 'sum'
                })
                
                for col in ['tipo_pago_cat', 'dia_semana', 'festivo_nacional', COLUMNA_ES_CYBER, COLUMNA_CYBER]:
                    if col in df_marca.columns:
                        df_dia = df_dia.merge(
                            df_marca.groupby('fecha_promesa')[col].agg(_agg_contexto_col(col)).reset_index(),
                            on='fecha_promesa',
                            how='left'
                        )
                
                resultado = self._calcular_multiplicadores_nivel(df_dia, 'MARCA', 10)
                if resultado:
                    return resultado
        
        print(f"\n   ⚠️ No se pudo calcular multiplicador en ningún nivel")
        return None


    def _calcular_multiplicadores_nivel(self, df_dia, nivel, min_dias_pago):
        """Helper para calcular multiplicadores en un nivel específico"""
        
        if 'tipo_pago_cat' not in df_dia.columns or 'dia_semana' not in df_dia.columns:
            return None
        
        df_dia = df_dia.sort_values('fecha_promesa').copy()
        
        dias_pago_mask = df_dia['tipo_pago_cat'].isin(['quincena', 'fin_mes'])
        n_dias_pago = dias_pago_mask.sum()
        
        if n_dias_pago < min_dias_pago:
            print(f"   ⚠️ {nivel}: Insuficientes días de pago ({n_dias_pago} < {min_dias_pago})")
            return None
        
        # Marcar ventana post-pago
        df_dia['en_ventana_post_pago'] = False
        
        for i in range(len(df_dia)):
            if df_dia.iloc[i]['tipo_pago_cat'] in ['quincena', 'fin_mes']:
                for j in range(i, min(i+7, len(df_dia))):
                    df_dia.iloc[j, df_dia.columns.get_loc('en_ventana_post_pago')] = True
        
        # Excluir festivos
        if 'festivo_nacional' in df_dia.columns:
            df_sin_festivos = df_dia[df_dia['festivo_nacional'] == 'ninguno'].copy()
        else:
            df_sin_festivos = df_dia.copy()
        
        if len(df_sin_festivos) < 30:
            return None
        
        # Calcular promedios
        df_post_pago = df_sin_festivos[df_sin_festivos['en_ventana_post_pago'] == True]
        promedios_post_pago = df_post_pago.groupby('dia_semana')['orden'].agg(['mean', 'count'])
        
        df_normal = df_sin_festivos[df_sin_festivos['en_ventana_post_pago'] == False]
        promedios_normal = df_normal.groupby('dia_semana')['orden'].agg(['mean', 'count'])
        
        if len(df_normal) < 20:
            return None
        
        # Calcular multiplicadores
        multiplicadores = {}
        
        print(f"\n   ✅ {nivel}:")
        print(f"      Días de pago: {n_dias_pago}")
        print(f"\n      Día Semana | Post-Pago | Normal | Multiplicador")
        print(f"      {'-'*55}")
        
        dias_orden = DIAS_SEMANA_CANONICOS
        
        for dia in dias_orden:
            if dia not in promedios_post_pago.index or dia not in promedios_normal.index:
                continue
            
            promedio_post = promedios_post_pago.loc[dia, 'mean']
            count_post = promedios_post_pago.loc[dia, 'count']
            
            promedio_norm = promedios_normal.loc[dia, 'mean']
            count_norm = promedios_normal.loc[dia, 'count']
            
            mult = promedio_post / promedio_norm if promedio_norm > 0 else 1.0
            
            guardar = mult >= 1.05 and count_post >= 3 and count_norm >= 5
            simbolo = "✓" if guardar else " "
            
            print(f"      {dia:10} | {promedio_post:9.1f} | {promedio_norm:6.1f} | {mult:.2f}x ({(mult-1)*100:+.1f}%) {simbolo}")
            
            if guardar:
                multiplicadores[dia] = mult
        
        if len(multiplicadores) == 0:
            return None
        
        print(f"\n   ✅ {len(multiplicadores)} multiplicadores calculados para {nivel}")
        
        return {
            'multiplicadores': multiplicadores,
            'nivel': nivel,
            'n_dias_pago': n_dias_pago,
            'tipo': 'por_dia_semana'
        }

    def _mostrar_detalle_festivos(self, df_festivos):
        """Helper para mostrar detalle de festivos"""
        if len(df_festivos) > 0:
            print(f"\n      📅 Festivos encontrados:")
            for _, row in df_festivos.head(10).iterrows():
                fecha = row['fecha_promesa'].strftime('%Y-%m-%d')
                pedidos = row['orden']
                tienda = row.get('Tienda', 'N/A')
                marca = row.get('Marca', 'N/A')
                print(f"         {fecha}: {pedidos:.0f} pedidos ({marca} - {tienda})")
            
            if len(df_festivos) > 10:
                print(f"         ... y {len(df_festivos)-10} más")

    # ============================================================
    # GENERACIÓN DE REPORTES
    # ============================================================
    
    def generar_reporte(self, resultados):
        """Genera tabla comparativa de todos los modelos"""
        
        print(f"\n{'='*70}")
        print("REPORTE FINAL V13.2")
        print(f"{'='*70}")
        
        if not resultados:
            print("Sin resultados")
            return None
        
        # Encabezado
        print(f"\n{'Modelo':<30} {'MAPE_Dia':<12} {'MAPE_Vent':<12} {'MAPE_Rush':<12} {'MAPE_Bottom':<13} {'MAPE_Hora':<12} {'R2':<10}")
        print("-" * 101)
        
        # Filas de resultados
        for r in resultados:
            # Formatear todas las métricas con manejo de None
            mape_dia_str = self._format_metric_with_limit(r.get('mape_dia'))
            mape_vent_str = self._format_metric_with_limit(r.get('mape_ventana'))
            mape_rush_str = self._format_metric_with_limit(r.get('mape_rush'))
            mape_bottom_str = self._format_metric_with_limit(r.get('mape_bottom'))
            mape_hora_str = self._format_metric_with_limit(r.get('mape_hora'))
            r2_str = self._format_metric_with_limit(r.get('r2_test'), decimals=3, suffix='', max_value=None, min_value=-10)
            
            print(f"{r['nombre']:<30} {mape_dia_str:>12} {mape_vent_str:>12} {mape_rush_str:>12} {mape_bottom_str:>13} {mape_hora_str:>12} {r2_str:>10}")
        
        # Seleccionar mejor modelo
        mejor = self._seleccionar_mejor_modelo(resultados)
        
        # Mostrar mejor modelo
        print(f"\n🏆 MEJOR MODELO: {mejor['nombre']}")
        mape_dia_mejor = self._format_metric(mejor.get('mape_dia'))
        print(f"   MAPE Día: {mape_dia_mejor}")
        
        return mejor
    
    def guardar_resultados_simplificado(self, resultados, df_pred_hora_futuro=None,
                                     poligono='N/A', marca='', tienda='',
                                     cobertura_100='no', pedidos_pos=0.0, pedidos_al_100=None):
        """
        Guarda resultados en Excel con 2 hojas:
        - Hoja 1: Resumen
        - Hoja 2: Predicciones 30 días futuros + últimos 14 días históricos a nivel hora
        """

        print(f"\n{'='*60}")
        print("GUARDANDO RESULTADOS (2 HOJAS)")
        print(f"{'='*60}")

        timestamp = datetime.now().strftime("%Y%m%d_%H%M")
        excel_path = os.path.join(self.directorio_trabajo, f'Predicciones_V13.3_{timestamp}.xlsx')

        with pd.ExcelWriter(excel_path, engine='openpyxl') as writer:

            # ============================================================
            # HOJA 1: RESUMEN
            # ============================================================
            mejor = self._seleccionar_mejor_modelo(resultados) if resultados else None

            resumen_data = []
            for r in resultados:
                resumen_data.append({
                    'Modelo': r['nombre'],
                    'MAPE_Dia_%': round(r['mape_dia'], 2) if r.get('mape_dia') is not None else 'N/A',
                    'MAPE_Ventana_%': round(r['mape_ventana'], 2) if r.get('mape_ventana') is not None and r['mape_ventana'] < 900 else 'N/A',
                    'MAPE_Rush_%': round(r['mape_rush'], 2) if r.get('mape_rush') is not None and r['mape_rush'] < 900 else 'N/A',
                    'MAPE_Bottom_%': round(r['mape_bottom'], 2) if r.get('mape_bottom') is not None and r['mape_bottom'] < 900 else 'N/A',
                    'MAPE_Hora_%': round(r['mape_hora'], 2) if r.get('mape_hora') is not None and r['mape_hora'] < 900 else 'N/A',
                    'R2': round(r['r2_test'], 3) if r.get('r2_test') is not None else 'N/A'
                })

            df_resumen = pd.DataFrame(resumen_data)

            metadata = pd.DataFrame({
                'Campo': ['Fecha Ejecución', 'Polígono', 'Marca', 'Tienda', 'Mejor Modelo', 'Versión'],
                'Valor': [
                    datetime.now().strftime("%Y-%m-%d %H:%M"),
                    str(poligono),
                    marca,
                    tienda,
                    mejor['nombre'] if mejor else 'N/A',
                    'V13.3 - Polígonos + Predicciones Futuras + Cyber'
                ]
            })

            metadata.to_excel(writer, sheet_name='Resumen', index=False, startrow=0)
            df_resumen.to_excel(writer, sheet_name='Resumen', index=False, startrow=len(metadata) + 2)

            # ============================================================
            # HOJA 2: PREDICCIONES FUTURAS + HISTÓRICO ÚLTIMOS 14 DÍAS
            # ============================================================

            # --- Bloque histórico ---
            df_historico_14d = None
            if self.df_hora_historico is not None and len(self.df_hora_historico) > 0:
                df_hist = self.df_hora_historico.copy()

                # Filtrar últimos 14 días
                if 'fecha_promesa' in df_hist.columns:
                    fecha_max = pd.to_datetime(df_hist['fecha_promesa']).dt.normalize().max()
                    fecha_corte = fecha_max - pd.Timedelta(days=13)
                    df_hist = df_hist[pd.to_datetime(df_hist['fecha_promesa']).dt.normalize() >= fecha_corte]

                if len(df_hist) > 0:
                    df_historico_14d = pd.DataFrame({
                        'Poligono': str(poligono) if poligono else 'N/A',
                        'Marca': marca,
                        'Tienda': tienda,
                        'Fecha': pd.to_datetime(df_hist['fecha_promesa']).dt.strftime('%Y-%m-%d'),
                        'Ventana': df_hist['ventana_id'] if 'ventana_id' in df_hist.columns else None,
                        'Hora': df_hist['hora_dia'] if 'hora_dia' in df_hist.columns else None,
                        'Pedidos_Estimados': df_hist['orden'],
                        'Tipo': 'Historico',
                        'cobertura_100': cobertura_100,
                        'Pedidos_POS': pedidos_pos,
                        'Pedidos al 100%': pedidos_al_100
                    })

            # --- Bloque predicciones ---
            df_pred_output = None
            if df_pred_hora_futuro is not None and len(df_pred_hora_futuro) > 0:
                df_fut = df_pred_hora_futuro.copy()
                df_fut['Poligono'] = str(poligono) if poligono else 'N/A'
                df_fut['Marca'] = marca
                df_fut['Tienda'] = tienda

                df_fut = df_fut.rename(columns={
                    'fecha_promesa': 'Fecha',
                    'ventana_id': 'Ventana',
                    'hora_dia': 'Hora',
                    'pedidos_predichos': 'Pedidos_Estimados'
                })
                df_fut['Fecha'] = pd.to_datetime(df_fut['Fecha']).dt.strftime('%Y-%m-%d')
                df_fut['Tipo'] = 'Estimado'
                df_fut['cobertura_100'] = cobertura_100
                df_fut['Pedidos_POS'] = pedidos_pos
                df_fut['Pedidos al 100%'] = pedidos_al_100

                # ── Columnas de diagnóstico: baseline y multiplicadores ──
                df_baseline_cache = getattr(self, '_df_pred_hora_baseline_ultimo', None)
                if df_baseline_cache is not None and len(df_baseline_cache) > 0:
                    df_base_mrg = df_baseline_cache.copy()
                    df_base_mrg = df_base_mrg.rename(columns={
                        'fecha_promesa': 'Fecha', 'ventana_id': 'Ventana',
                        'hora_dia': 'Hora', 'pedidos_predichos': 'Baseline_Hora'
                    })
                    df_base_mrg['Fecha'] = pd.to_datetime(df_base_mrg['Fecha']).dt.strftime('%Y-%m-%d')
                    df_base_mrg = df_base_mrg[['Fecha', 'Ventana', 'Hora', 'Baseline_Hora']]
                    df_fut = df_fut.merge(df_base_mrg, on=['Fecha', 'Ventana', 'Hora'], how='left')

                mult_debug = getattr(self, '_mult_debug_por_dia', {})
                if mult_debug:
                    df_mult = pd.DataFrame([
                        {
                            'Fecha':             k.strftime('%Y-%m-%d'),
                            'Baseline_Dia':      v['Baseline_Dia'],
                            'Mult_Dia_Semana':   v['Mult_Dia_Semana'],
                            'Mult_Ventana_Pago': v['Mult_Ventana_Pago'],
                            'Mult_Festivo':      v['Mult_Festivo'],
                            'Mult_Cyber':        v.get('Mult_Cyber', 1.0),
                            'Mult_Total':        v['Mult_Total'],
                            'Estrategia_Mult':   v['Estrategia_Mult'],
                        }
                        for k, v in mult_debug.items()
                    ])
                    df_fut = df_fut.merge(df_mult, on='Fecha', how='left')

                cols_finales = ['Poligono', 'Marca', 'Tienda', 'Fecha', 'Ventana', 'Hora',
                                'Pedidos_Estimados', 'Tipo', 'cobertura_100', 'Pedidos_POS', 'Pedidos al 100%',
                                'Baseline_Hora', 'Baseline_Dia', 'Mult_Dia_Semana', 'Mult_Ventana_Pago',
                                'Mult_Festivo', 'Mult_Cyber', 'Mult_Total', 'Estrategia_Mult']
                df_pred_output = df_fut[[c for c in cols_finales if c in df_fut.columns]]

            # --- Combinar ---
            partes = [p for p in [df_historico_14d, df_pred_output] if p is not None]

            if partes:
                df_output = pd.concat(partes, ignore_index=True)
                df_output = df_output.sort_values(['Fecha', 'Hora'])
                df_output = aplicar_split_pos(df_output)
                df_output = df_output.sort_values(['Fecha', 'Hora']).reset_index(drop=True)
                df_output.to_excel(writer, sheet_name='Predicciones_Hora', index=False)
                n_hist = len(df_historico_14d) if df_historico_14d is not None else 0
                n_pred = len(df_pred_output) if df_pred_output is not None else 0
                print(f"   Hoja 'Predicciones_Hora': {n_hist} filas históricas + {n_pred} filas estimadas")
            else:
                df_vacio = pd.DataFrame(columns=['Poligono', 'Marca', 'Tienda', 'Fecha', 'Ventana', 'Hora', 'Pedidos_Estimados', 'Tipo', 'cobertura_100', 'Pedidos_POS'])
                df_vacio.to_excel(writer, sheet_name='Predicciones_Hora', index=False)
                print(f"   Hoja 'Predicciones_Hora': Sin datos")

        print(f"\n✅ Excel guardado: {excel_path}")
        return excel_path
# ============================================================
# FUNCIÓN AUXILIAR: SPLIT POS / NO-POS
# ============================================================

def aplicar_split_pos(df):
    """
    Para tiendas con Pedidos_POS > 0, convierte cada fila en dos:
      - Fila No-POS : misma tienda, mismo polígono, pedidos × (1 - %POS), cobertura_100='no'
      - Fila POS    : tienda + ' POS',  polígono='Tienda', pedidos × %POS, cobertura_100=valor real
    Para tiendas sin POS: sin cambios, cobertura_100='no'.
    Pedidos_POS se espera como fracción decimal (0.25 = 25%).
    """
    if df is None or len(df) == 0:
        return df

    filas_resultado = []

    for _, fila in df.iterrows():
        pct_pos = fila.get('Pedidos_POS', 0)
        try:
            pct_pos = float(pct_pos) if pct_pos not in (None, '', 'nan') else 0.0
        except (ValueError, TypeError):
            pct_pos = 0.0

        if pct_pos <= 0:
            # Sin POS: solo agregar columnas informativas con valores neutros
            fila_out = fila.copy()
            fila_out['cobertura_100'] = 'no'
            fila_out['Pedidos_POS'] = 0.0
            filas_resultado.append(fila_out)
        else:
            pedidos_total = fila.get('Pedidos_Estimados', 0)
            cobertura = fila.get('cobertura_100', 'no')

            # Fila No-POS
            fila_no_pos = fila.copy()
            fila_no_pos['Pedidos_Estimados'] = round(pedidos_total * (1 - pct_pos), 4)
            fila_no_pos['cobertura_100'] = 'no'
            filas_resultado.append(fila_no_pos)

            # Fila POS
            fila_pos = fila.copy()
            fila_pos['Tienda'] = str(fila.get('Tienda', '')) + ' POS'
            fila_pos['Poligono'] = 'Tienda'
            fila_pos['Pedidos_Estimados'] = round(pedidos_total * pct_pos, 4)
            fila_pos['cobertura_100'] = cobertura
            filas_resultado.append(fila_pos)

    return pd.DataFrame(filas_resultado).reset_index(drop=True)


def _parsear_pedidos_pos(valor):
    """Convierte '25%' o '25' o 0.25 a fracción decimal 0.25"""
    if valor is None or (isinstance(valor, float) and pd.isna(valor)):
        return 0.0
    s = str(valor).strip().replace('%', '').replace(',', '.')
    try:
        v = float(s)
        # Si viene como entero tipo 25, convertir a 0.25
        return v / 100.0 if v > 1.0 else v
    except (ValueError, TypeError):
        return 0.0


# ============================================================
# FUNCIONES PARA MODO PRODUCCIÓN CON POLÍGONOS
# ============================================================

def identificar_unidades_activas(df_completo, config):
    """
    Identifica tiendas y polígonos activos.
    Retorna lista de unidades a procesar con su tipo (tienda/poligono)
    """
    
    print(f"\n{'='*60}")
    print("IDENTIFICANDO UNIDADES ACTIVAS")
    print(f"{'='*60}")
    
    col_poligono = config.COLUMNA_POLIGONO
    
    fecha_hoy  = pd.Timestamp(datetime.now().date())
    dias_act   = config.DIAS_ACTIVIDAD_RECIENTE
    max_atraso = getattr(config, 'DIAS_MAX_ATRASO_FUENTE_MANUAL', 21)

    if 'fuente' not in df_completo.columns:
        df_completo = df_completo.copy()
        df_completo['fuente'] = 'auto'

    print(f"Fecha de hoy: {fecha_hoy.strftime('%Y-%m-%d')}")

    # ============================================================
    # CORTE DE ACTIVIDAD *POR FUENTE*
    # ============================================================
    #   auto   → se mide contra HOY (sin pedidos recientes = no hubo pedidos)
    #   manual → se mide contra la ÚLTIMA FECHA CARGADA en esa hoja, porque la
    #            falta de datos recientes significa "aún no cargado", no
    #            "cero pedidos". Se descarta solo si el atraso supera el tope.
    partes_recientes = []

    for fuente, df_f in df_completo.groupby('fuente', dropna=False):
        fuente_str = str(fuente).strip().lower()
        fecha_ult = df_f['fecha_promesa'].max()

        if fuente_str == 'manual':
            if pd.isna(fecha_ult):
                print(f"   ⚠️ Fuente manual sin fechas válidas → omitida")
                continue

            hojas = 'manual'
            if 'hoja_origen' in df_f.columns:
                _h = sorted(df_f['hoja_origen'].dropna().astype(str).unique())
                if _h:
                    hojas = ', '.join(_h)

            atraso = (fecha_hoy - fecha_ult).days

            if atraso > max_atraso:
                print(f"   ⚠️ Fuente manual [{hojas}]: última carga "
                      f"{fecha_ult.strftime('%Y-%m-%d')} ({atraso} días de atraso > "
                      f"{max_atraso} permitidos) → sus tiendas NO se consideran activas")
                continue

            corte_f = fecha_ult - pd.Timedelta(days=dias_act)
            print(f"   📝 Fuente manual [{hojas}]: última carga "
                  f"{fecha_ult.strftime('%Y-%m-%d')} ({max(atraso, 0)} días de atraso) "
                  f"→ corte {corte_f.strftime('%Y-%m-%d')}")
        else:
            corte_f = fecha_hoy - pd.Timedelta(days=dias_act)
            print(f"   🔄 Fuente automática: corte {corte_f.strftime('%Y-%m-%d')}")

        partes_recientes.append(df_f[df_f['fecha_promesa'] >= corte_f])

    if partes_recientes:
        df_reciente = pd.concat(partes_recientes, ignore_index=True)
    else:
        df_reciente = df_completo.iloc[0:0]
    
    # Estadísticas por tienda
    stats_tienda = df_completo.groupby(['Marca', 'Tienda', col_poligono]).agg({
        'orden': 'sum',
        'fecha_promesa': 'nunique'
    }).reset_index()
    stats_tienda.columns = ['Marca', 'Tienda', 'Poligono', 'total_pedidos', 'dias_unicos']
    
    # Pedidos recientes por tienda
    pedidos_recientes = df_reciente.groupby(['Marca', 'Tienda'])['orden'].sum()
    stats_tienda['pedidos_recientes'] = stats_tienda.apply(
        lambda row: pedidos_recientes.get((row['Marca'], row['Tienda']), 0),
        axis=1
    )
    
    # Filtrar tiendas activas
    tiendas_activas = stats_tienda[
        (stats_tienda['pedidos_recientes'] > 0) &
        (stats_tienda['total_pedidos'] >= config.MIN_PEDIDOS_HISTORICOS) &
        (stats_tienda['dias_unicos'] >= config.MIN_DIAS_HISTORICOS)
    ].copy()
    
    print(f"\nTotal tiendas en datos: {len(stats_tienda)}")
    print(f"Tiendas activas: {len(tiendas_activas)}")
    
    # Clasificar por capacidad de estimación individual
    tiendas_activas['puede_estimar_individual'] = (
        (tiendas_activas['total_pedidos'] >= config.MIN_PEDIDOS_TIENDA_INDIVIDUAL) &
        (tiendas_activas['dias_unicos'] >= config.MIN_DIAS_TIENDA_INDIVIDUAL)
    )
    
    # Separar tiendas libres y tiendas en polígonos
    tiendas_libres = tiendas_activas[tiendas_activas['Poligono'].str.upper() == 'TIENDA'].copy()
    tiendas_en_poligono = tiendas_activas[tiendas_activas['Poligono'].str.upper() != 'TIENDA'].copy()
    
    print(f"\nTiendas libres (POLIGONO='Tienda'): {len(tiendas_libres)}")
    print(f"Tiendas en polígonos: {len(tiendas_en_poligono)}")
    
    if len(tiendas_en_poligono) > 0:
        poligonos_unicos = tiendas_en_poligono['Poligono'].unique()
        print(f"Polígonos únicos: {len(poligonos_unicos)} -> {sorted(poligonos_unicos)}")
    
    return tiendas_activas, tiendas_libres, tiendas_en_poligono


def ejecutar_tienda_individual(df_completo, marca, tienda, poligono='N/A', config=None):
    """Ejecuta forecasting para UNA tienda individual"""
    
    print(f"\n{'='*70}")
    print(f"PROCESANDO TIENDA: {marca} - {tienda}")
    print(f"{'='*70}")
    
    try:
        df_tienda = df_completo[
            (df_completo['Marca'].str.upper() == marca.upper()) &
            (df_completo['Tienda'].str.upper().str.contains(tienda.upper(), na=False))
        ].copy()
        
        sistema = SistemaJerarquicoV13()
        sistema.df_completo = df_tienda  # ← Solo datos de ESTA tienda
        sistema.df_completo_global = df_completo  # ← Guardar todas para fallback
        
        if len(df_tienda) == 0:
            print(f"   ⚠️ Sin datos")
            return None
        
        # Procesar datos
        df_tienda['fecha_promesa'] = pd.to_datetime(df_tienda['fecha_promesa'], dayfirst=True, errors='coerce')
        
        cols_num = ['hora_dia', 'orden', 'mes', 'dias_distancia_pago',
                    'dias_distancia_festivo_nacional', 'dias_distancia_festivoaqp', 
                    'dias_distancia_festivocusco']
        
        for col in cols_num:
            if col in df_tienda.columns:
                df_tienda[col] = pd.to_numeric(df_tienda[col], errors='coerce').fillna(0)
        
        for col in ['dia_pago', 'festivo_nacional', 'festivo_aqp', 'festivo_cusco']:
            if col in df_tienda.columns:
                df_tienda[col] = df_tienda[col].fillna('ninguno').astype(str).str.lower().str.strip()
        
        if 'dia_semana' in df_tienda.columns:
            df_tienda['dia_semana'] = _normalizar_dia_semana_serie(df_tienda['dia_semana'])

        # Variable Cyber (garantiza columnas 'cyber'/'es_cyber' sin NaN)
        df_tienda = _normalizar_cyber(df_tienda)
        _n_cyber_tienda = df_tienda.loc[df_tienda[COLUMNA_ES_CYBER] == 1, 'fecha_promesa'].nunique()
        if _n_cyber_tienda > 0:
            print(f"   🛒 Días Cyber en el histórico de esta tienda: {_n_cyber_tienda}")

        # ============================================================
        # 🆕 MEJORA #2: UMBRALES MEJORADOS PARA FALLBACK
        # ============================================================
        df_tienda = df_tienda.dropna(subset=['fecha_promesa', 'orden'])
        dias_unicos = df_tienda['fecha_promesa'].nunique()
        pedidos_totales = len(df_tienda)
        
        # ============================================================
        # 🆕 FILTRAR DÍAS SIN APERTURA (local cerrado)
        # ============================================================
        print(f"\n   🔍 Detectando días sin apertura...")
        
        # Calcular pedidos totales por día
        pedidos_por_dia = df_tienda.groupby('fecha_promesa')['orden'].sum()
        
        # Identificar días con 0 pedidos (local cerrado)
        dias_sin_pedidos = pedidos_por_dia[pedidos_por_dia == 0].index
        n_dias_sin_pedidos = len(dias_sin_pedidos)
        
        if n_dias_sin_pedidos > 0:
            print(f"   ⚠️ Detectados {n_dias_sin_pedidos} días SIN pedidos (local cerrado)")
            
            # Mostrar fechas ejemplo
            if n_dias_sin_pedidos <= 5:
                for fecha in dias_sin_pedidos:
                    print(f"      - {fecha.date()}")
            else:
                for fecha in list(dias_sin_pedidos[:3]):
                    print(f"      - {fecha.date()}")
                print(f"      ... y {n_dias_sin_pedidos - 3} días más")
            
            # Filtrar esos días del dataset
            df_tienda = df_tienda[~df_tienda['fecha_promesa'].isin(dias_sin_pedidos)].copy()
            
            # Recalcular estadísticas
            dias_unicos = df_tienda['fecha_promesa'].nunique()
            pedidos_totales = len(df_tienda)
            
            print(f"   ✅ Datos después de filtrar días cerrados:")
            print(f"      Días únicos: {dias_unicos}")
            print(f"      Registros: {pedidos_totales:,}")
        else:
            print(f"   ✅ No se detectaron días sin apertura")

        MIN_DIAS_CRITICO = 100   # Umbral crítico
        MIN_DIAS_MINIMO = 30     # Umbral mínimo absoluto
        MIN_PEDIDOS = 20
        
        print(f"   Registros: {pedidos_totales:,}")
        print(f"   Días únicos: {dias_unicos}")
        print(f"   Periodo: {df_tienda['fecha_promesa'].min()} a {df_tienda['fecha_promesa'].max()}")
        
        if dias_unicos < MIN_DIAS_MINIMO or pedidos_totales < MIN_PEDIDOS:
            print(f"\n   ❌ FALLBACK OBLIGATORIO:")
            print(f"      Días: {dias_unicos} < {MIN_DIAS_MINIMO} (mínimo)")
            print(f"      Pedidos: {pedidos_totales} < {MIN_PEDIDOS}")
            print(f"   → Debe usar nivel polígono/marca")
            return None
        
        if dias_unicos < MIN_DIAS_CRITICO:
            print(f"\n   ❌ FALLBACK FORZADO (<100 días):")
            print(f"      Días disponibles: {dias_unicos} < {MIN_DIAS_CRITICO}")
            print(f"      Días ANTES de filtrar cerrados: [agregar esta info]")  # 🆕
            return None
        
        # Configurar contexto
        sistema.marca_actual = marca
        sistema.tienda_actual = tienda
        sistema.poligono_actual = poligono
        if 'Ciudad' in df_tienda.columns:
            sistema.ciudad_actual = df_tienda['Ciudad'].iloc[0]
        if 'producto_marca' in df_tienda.columns:
            sistema.producto_marca_actual = df_tienda['producto_marca'].iloc[0]
        
        df_tienda['ventana_id'] = df_tienda['hora_dia'].map(sistema.hora_a_ventana)
        
        # ============================================================
        # 🆕 MEJORA #9: VALIDACIÓN CRUZADA (OPCIONAL)
        # ============================================================
        if dias_unicos >= 120:  # Solo si hay datos suficientes
            print(f"\n   🔍 Ejecutando validación cruzada para detectar overfitting...")
            try:
                cv_result = sistema.entrenar_con_validacion_cruzada(df_tienda, n_splits=3)
                
                if cv_result and cv_result['overfitting_detectado']:
                    print(f"\n   ⚠️ OVERFITTING DETECTADO - Considerando fallback")
                    # Podrías forzar return None aquí para usar fallback
                    # return None
            except Exception as e:
                print(f"   ⚠️ Validación cruzada falló: {e}")

        # Ejecutar sistema
        resultados, modelos, top_features = sistema.ejecutar_sistema_completo(df_tienda)
        
        # Generar predicciones futuras
        df_pred_hora_futuro = None
        df_pred_dia_futuro = None
        df_pred_hora_baseline = None
        df_pred_hora_ml = None
        
        if config and config.GENERAR_PREDICCIONES_FUTURAS:
            pred_result = sistema.predecir_dias_futuros(
                config.DIAS_FUTUROS, 
                top_features,
                sheet_url=config.SHEET_URL_PARAMETROS  
            )
            if pred_result:
                if len(pred_result) == 4:
                    df_pred_hora_futuro, df_pred_dia_futuro, df_pred_hora_baseline, df_pred_hora_ml = pred_result
                elif len(pred_result) == 3:
                    df_pred_hora_futuro, df_pred_dia_futuro, df_pred_hora_baseline = pred_result
                else:
                    df_pred_hora_futuro, df_pred_dia_futuro = pred_result
        
        if resultados and len(resultados) > 0:
            mejor = sistema._seleccionar_mejor_modelo(resultados)
            
            # ============================================================
            # CONSTRUIR RESULTADO CON MAPEs DE EVALUACIÓN
            # ============================================================
            pl_val             = df_tienda['PL'].dropna().iloc[0] if 'PL' in df_tienda.columns and len(df_tienda['PL'].dropna()) > 0 else None
            supervisor_val     = df_tienda['Supervisor'].dropna().iloc[0] if 'Supervisor' in df_tienda.columns and len(df_tienda['Supervisor'].dropna()) > 0 else None
            pedidos_100_val    = df_tienda['Pedidos al 100%'].dropna().iloc[0] if 'Pedidos al 100%' in df_tienda.columns and len(df_tienda['Pedidos al 100%'].dropna()) > 0 else None

            resultado = {
                'tipo': 'tienda',
                'marca': marca,
                'tienda': tienda,
                'poligono': poligono,
                'pl': pl_val,
                'supervisor': supervisor_val,
                'pedidos_al_100': pedidos_100_val,
                'ciudad': sistema.ciudad_actual if hasattr(sistema, 'ciudad_actual') else None,
                'n_registros': len(df_tienda),
                'n_dias': dias_unicos,
                'mejor_modelo': mejor['nombre'],
                
                # MAPEs de EVALUACIÓN (test set histórico)
                'mape_dia': mejor['mape_dia'],
                'mape_ventana': mejor['mape_ventana'],
                'mape_rush': mejor['mape_rush'],
                'mape_bottom': mejor['mape_bottom'],
                'mape_hora': mejor['mape_hora'],
                
                'r2': mejor['r2_test'],
                'resultados': resultados,
                'df_pred_hora_futuro': df_pred_hora_futuro,
                'df_pred_dia_futuro': df_pred_dia_futuro,
                'df_pred_hora_baseline': df_pred_hora_baseline,
                'df_pred_hora_ml': df_pred_hora_ml,
                'sistema': sistema
            }
            
            # Info de festivos aplicados (disponible tras predecir_dias_futuros)
            _info_fest = getattr(sistema, '_info_festivos_aplicados', None) or {}
            resultado['festivos_nivel']          = _info_fest.get('nivel', 'Sin datos')
            resultado['festivos_futuros_total']  = _info_fest.get('festivos_futuros_total', 0)
            resultado['festivos_con_mult']       = _info_fest.get('festivos_futuros_con_mult', 0)
            resultado['festivos_sin_mult']       = _info_fest.get('festivos_futuros_sin_mult', 0)
            resultado['mult_debug_por_dia']      = getattr(sistema, '_mult_debug_por_dia', {})
            _info_cyber = getattr(sistema, '_info_cyber_aplicado', None) or {}
            resultado['cyber_nivel']             = _info_cyber.get('nivel', 'Sin datos')
            resultado['cyber_mult']              = _info_cyber.get('multiplicador', None)
            resultado['cyber_eventos_hist']      = _info_cyber.get('n_eventos_hist', 0)
            resultado['cyber_dias_horizonte']    = _info_cyber.get('dias_horizonte', 0)
            resultado['cyber_dias_con_mult']     = _info_cyber.get('dias_con_mult', 0)
            
            # ============================================================
            # CALCULAR PROMEDIOS DE CONTEXTO
            # ============================================================
            print(f"\n   📊 Calculando promedios de contexto...")
            
            try:
                # PROMEDIO POR DÍA (ÚLTIMOS 30 DÍAS)
                # Agrupar por fecha y sumar pedidos del día
                pedidos_por_dia = df_tienda.groupby('fecha_promesa')['orden'].sum()

                # Calcular sobre últimos 30 días (refleja demanda actual)
                if len(pedidos_por_dia) >= 30:
                    promedio_pedidos_dia = pedidos_por_dia.tail(30).mean()
                    print(f"      Promedio pedidos/día (últimos 30 días): {promedio_pedidos_dia:.1f}")
                else:
                    promedio_pedidos_dia = pedidos_por_dia.mean()
                    print(f"      Promedio pedidos/día (todos los {len(pedidos_por_dia)} días): {promedio_pedidos_dia:.1f}")
                
                # PROMEDIO POR HORA (solo horas con actividad, últimos 30 días)
                df_con_actividad = df_tienda[df_tienda['orden'] > 0].copy()

                if len(df_con_actividad) > 0:
                    # Filtrar últimos 30 días
                    fecha_corte = df_tienda['fecha_promesa'].max() - pd.Timedelta(days=30)
                    df_con_actividad_reciente = df_con_actividad[df_con_actividad['fecha_promesa'] >= fecha_corte]
                    
                    if len(df_con_actividad_reciente) > 0:
                        pedidos_por_hora = df_con_actividad_reciente.groupby(['fecha_promesa', 'hora_dia'])['orden'].sum()
                        promedio_pedidos_hora = pedidos_por_hora.mean()
                        print(f"      Promedio pedidos/hora (últimos 30 días): {promedio_pedidos_hora:.1f}")
                    else:
                        # Fallback a todo el histórico
                        pedidos_por_hora = df_con_actividad.groupby(['fecha_promesa', 'hora_dia'])['orden'].sum()
                        promedio_pedidos_hora = pedidos_por_hora.mean()
                        print(f"      Promedio pedidos/hora (todos los días): {promedio_pedidos_hora:.1f}")
                    
                    total_horas_operacion = len(pedidos_por_hora)
                    
                    print(f"      Promedio pedidos/hora: {promedio_pedidos_hora:.1f}")
                    print(f"      Total registros hora: {total_horas_operacion:,}")
                else:
                    promedio_pedidos_hora = 0
                    total_horas_operacion = 0
                    print(f"      ⚠️ Sin horas con actividad registrada")

                # Horas operativas desde detectar_horas_operativas (marca+ciudad — consistente)
                lista_horas_op = sistema.detectar_horas_operativas()
                hora_apertura = min(lista_horas_op) if lista_horas_op else None
                hora_cierre   = max(lista_horas_op) if lista_horas_op else None
                print(f"      Horas operativas: {len(lista_horas_op)} ({hora_apertura}–{hora_cierre})")

                # Agregar al resultado
                resultado['promedio_pedidos_dia'] = round(promedio_pedidos_dia, 2)
                resultado['promedio_pedidos_hora'] = round(promedio_pedidos_hora, 2)
                resultado['horas_operativas'] = len(lista_horas_op)
                resultado['hora_apertura'] = hora_apertura
                resultado['hora_cierre'] = hora_cierre
                resultado['total_registros_hora'] = total_horas_operacion
                
            except Exception as e:
                print(f"      ⚠️ Error calculando promedios: {e}")
                resultado['promedio_pedidos_dia'] = 0
                resultado['promedio_pedidos_hora'] = 0
                resultado['horas_operativas'] = 0
                resultado['hora_apertura'] = None
                resultado['hora_cierre'] = None
                resultado['total_registros_hora'] = 0
            
            return resultado
        
        return None
        
    except Exception as e:
        print(f"   ❌ ERROR: {e}")
        import traceback
        traceback.print_exc()
        return None

def calcular_mape_prediccion_ultimos_30(df_tienda, marca, tienda, config=None):
    """
    Simula predicción de los últimos 30 días para calcular MAPE esperado
    """
    print(f"\n   🔮 Calculando MAPE de Predicción (últimos 30 días)...")
    
    try:
        # Identificar últimos 30 días únicos
        df_sorted = df_tienda.sort_values('fecha_promesa')
        fechas_unicas = df_sorted['fecha_promesa'].dt.normalize().unique()
        fechas_unicas_sorted = sorted(fechas_unicas)
        
        total_dias = len(fechas_unicas_sorted)
        
        print(f"      📅 Total días disponibles: {total_dias}")
        
        if total_dias < 60:
            print(f"      ❌ Insuficientes datos ({total_dias} < 60) - SALTANDO CÁLCULO")
            return None
        
        # Últimos 30 días
        fecha_corte = fechas_unicas_sorted[-30]
        
        # Calcular días para train y predicción
        dias_train = len([f for f in fechas_unicas_sorted if f < fecha_corte])
        dias_pred = len([f for f in fechas_unicas_sorted if f >= fecha_corte])
        
        print(f"      📊 Split: Train={dias_train} días, Predicción={dias_pred} días")
        print(f"      📍 Fecha corte: {fecha_corte.date()}")
        
        # Split: Todo antes de últimos 30 = Train, Últimos 30 = "Futuro a predecir"
        df_train = df_tienda[df_tienda['fecha_promesa'] < fecha_corte].copy()
        df_futuro_simul = df_tienda[df_tienda['fecha_promesa'] >= fecha_corte].copy()
        
        registros_train = len(df_train)
        registros_pred = len(df_futuro_simul)
        
        print(f"      📦 Registros: Train={registros_train:,}, Predicción={registros_pred:,}")
        
        # Crear sistema y entrenar solo con Train
        sistema = SistemaJerarquicoV13()
        sistema.df_completo = df_train
        sistema.marca_actual = marca
        sistema.tienda_actual = tienda
        
        # Ejecutar sistema completo para entrenar
        print(f"      🔧 Entrenando modelo con {dias_train} días...")
        resultados_train, modelos, top_features = sistema.ejecutar_sistema_completo(df_train)
        
        if not resultados_train or len(resultados_train) == 0:
            print(f"      ❌ No se pudo entrenar modelo")
            return None
        
        # Seleccionar mejor modelo
        mejor = sistema._seleccionar_mejor_modelo(resultados_train)
        nombre_mejor = mejor['nombre']
        
        print(f"      🎯 Modelo seleccionado: {nombre_mejor}")
        
        # ============================================================
        # BUSCAR OBJETO MODELO EN RESULTADOS
        # ============================================================
        modelo_obj = None
        
        nombre_base = nombre_mejor
        if nombre_base.startswith('Compuesto-'):
            nombre_base = nombre_base.replace('Compuesto-', '', 1)
        
        print(f"      🔍 Buscando modelo: '{nombre_mejor}'")
        if nombre_base != nombre_mejor:
            print(f"         Nombre base: '{nombre_base}'")
        
        # PASO 1: Buscar con nombre completo
        for idx, resultado in enumerate(resultados_train):
            nombre_resultado = resultado.get('nombre', '')
            if nombre_resultado == nombre_mejor:
                print(f"      ✓ Resultado encontrado (nombre completo): {nombre_resultado}")
                
                claves = list(resultado.keys())
                print(f"      📋 Claves disponibles: {claves}")
                
                modelo_obj = resultado.get('modelo')
                
                if modelo_obj is None:
                    print(f"      ⚠️ La clave 'modelo' es None o no existe")
                else:
                    print(f"      ✅ Objeto modelo encontrado: {type(modelo_obj)}")
                
                break
        
        # PASO 2: Si no encontró, buscar con nombre base
        if modelo_obj is None and nombre_base != nombre_mejor:
            print(f"      🔍 Buscando con nombre base: '{nombre_base}'")
            
            for idx, resultado in enumerate(resultados_train):
                nombre_resultado = resultado.get('nombre', '')
                if nombre_resultado == nombre_base:
                    print(f"      ✓ Resultado encontrado (nombre base): {nombre_resultado}")
                    
                    claves = list(resultado.keys())
                    print(f"      📋 Claves disponibles: {claves}")
                    
                    modelo_obj = resultado.get('modelo')
                    
                    if modelo_obj is None:
                        print(f"      ⚠️ La clave 'modelo' es None o no existe")
                    else:
                        print(f"      ✅ Objeto modelo encontrado: {type(modelo_obj)}")
                    
                    break
        
        if modelo_obj is None:
            print(f"      ❌ No se pudo obtener objeto modelo")
            print(f"      ℹ️ Esto puede deberse a que ejecutar_sistema_completo()")
            print(f"         no guarda los objetos modelo en los resultados")
            return None
        
        # ============================================================
        # PREPARAR DATOS FUTUROS
        # ============================================================
        df_futuro_prep = df_futuro_simul.copy()
        
        # Crear features temporales
        print(f"      🔨 Creando features para predicción...")
        df_futuro_prep = sistema.crear_features_temporales_avanzadas(df_futuro_prep)
        
        if df_futuro_prep is None or len(df_futuro_prep) == 0:
            print(f"      ❌ Error preparando datos futuros")
            return None
        
        # ============================================================
        # PREDECIR SEGÚN TIPO DE MODELO
        # ============================================================
        
        # Determinar tipo de predicción
        if 'Ventanas' in nombre_mejor or 'ventana' in nombre_mejor.lower():
            tipo_pred = 'ventanas'
        else:
            tipo_pred = 'dias'
        
        print(f"      🔮 Tipo predicción: {tipo_pred}")
        
        pred_result = None
        
        if tipo_pred == 'ventanas':
            # ============================================================
            # PREDICCIÓN POR VENTANAS
            # ============================================================
            if 'ventana_id' not in df_futuro_prep.columns:
                if hasattr(sistema, 'hora_a_ventana') and 'hora_dia' in df_futuro_prep.columns:
                    df_futuro_prep['ventana_id'] = df_futuro_prep['hora_dia'].map(sistema.hora_a_ventana)
                else:
                    print(f"      ❌ No se puede crear ventana_id")
                    return None
            
            # Preservar features antes de groupby
            df_vent_agg = df_futuro_prep.groupby(['fecha_promesa', 'ventana_id'], as_index=False).agg({
                'orden': 'sum'
            })
            
            df_features = df_futuro_prep.drop_duplicates(subset=['fecha_promesa', 'ventana_id'], keep='first').copy()
            
            df_vent = df_vent_agg.merge(
                df_features.drop(columns=['orden'], errors='ignore'),
                on=['fecha_promesa', 'ventana_id'],
                how='left'
            )
            
            print(f"      📊 Features preservados: {len(df_vent.columns)} columnas")
            
            try:
                # Detectar si es Ensemble
                es_ensemble = False
                meta_model = None
                modelos_base_con_modelo = []
                
                resultado_mejor = None
                for resultado in resultados_train:
                    if resultado.get('nombre') == nombre_mejor or resultado.get('nombre') == nombre_base:
                        resultado_mejor = resultado
                        break
                
                if resultado_mejor:
                    # ============================================================
                    # 🆕 DETECTAR SI ES MODELO COMPUESTO - VENTANAS
                    # ============================================================
                    es_compuesto = 'modelo_ventana_obj' in resultado_mejor  # ← CORREGIDO: ventana
                    
                    if es_compuesto:
                        print(f"      🔍 Detectado Modelo Compuesto - usando modelo ventana")
                        
                        modelo_ventana_obj = resultado_mejor.get('modelo_ventana_obj', {})
                        
                        if modelo_ventana_obj:
                            resultado_mejor = modelo_ventana_obj
                            modelo_obj = resultado_mejor.get('modelo')
                            print(f"      ✓ Usando: {resultado_mejor.get('nombre', 'Unknown')}")
                        else:
                            print(f"      ❌ modelo_ventana_obj no encontrado")
                            return None
                    
                    # PASO 2: Verificar flag explícito
                    es_ensemble = resultado_mejor.get('es_ensemble', False)
                    
                    if es_ensemble:
                        meta_model = resultado_mejor.get('meta_model')
                        modelos_base_con_modelo = resultado_mejor.get('modelos_base_con_modelo', [])
                        print(f"      ✅ Ensemble detectado (flag) con {len(modelos_base_con_modelo)} modelos base")
                    
                    # PASO 3: Detectar por tipo de modelo
                    if not es_ensemble:
                        tipo_modelo = str(type(modelo_obj).__name__)
                        
                        if tipo_modelo in ['Ridge', 'LinearRegression', 'Lasso']:
                            print(f"      🔍 Detectado meta-modelo {tipo_modelo} - buscando estructura Ensemble...")
                            
                            if 'meta_model' in resultado_mejor:
                                meta_model = resultado_mejor.get('meta_model')
                                modelos_base_con_modelo = resultado_mejor.get('modelos_base_con_modelo', [])
                                
                                if meta_model and modelos_base_con_modelo:
                                    es_ensemble = True
                                    print(f"      ✅ Ensemble confirmado con {len(modelos_base_con_modelo)} modelos base")
                                else:
                                    print(f"      ❌ ABORTANDO - Ridge sin estructura Ensemble válida")
                                    return None
                            else:
                                print(f"      ❌ ABORTANDO - Ridge sin clave 'meta_model'")
                                return None
                
                X_pred, feats = sistema.preparar_features(
                    df_vent, 
                    ['dia_semana', 'mes', 'ventana_id', 'festivo_nacional']
                )
                
                print(f"      📋 Features generados: {len(X_pred.columns)}")
                
                # Predecir
                if es_ensemble and meta_model and modelos_base_con_modelo:
                    print(f"      🔮 Predicción con Ensemble-Stacking")
                    
                    predicciones_base = []
                    for modelo_info in modelos_base_con_modelo:
                        nombre_modelo_base = modelo_info.get('nombre', 'Unknown')
                        modelo = modelo_info['modelo']
                        features = modelo_info['features']
                        
                        for feat in features:
                            if feat not in X_pred.columns:
                                X_pred[feat] = 0
                        
                        X_modelo = X_pred[features].copy()
                        for feat in features:
                            X_modelo[feat] = X_modelo[feat].astype('float64')
                        
                        pred_base = modelo.predict(X_modelo)
                        predicciones_base.append(pred_base)
                        print(f"         ✓ {nombre_modelo_base}: pred promedio = {pred_base.mean():.1f}")
                    
                    X_meta = np.column_stack(predicciones_base)
                    y_pred_vent = meta_model.predict(X_meta)
                    y_pred_vent = np.maximum(y_pred_vent, 0)
                    
                    print(f"      ✅ Ensemble predicción: promedio = {y_pred_vent.mean():.1f}")
                
                else:
                    print(f"      🔮 Predicción con modelo simple ({type(modelo_obj).__name__})")
                    
                    # Obtener features correctas
                    if hasattr(modelo_obj, 'feature_names_in_'):
                        features_requeridas = list(modelo_obj.feature_names_in_)
                        print(f"      ✅ Features del modelo sklearn: {len(features_requeridas)}")
                    elif resultado_mejor and 'features' in resultado_mejor:
                        features_requeridas = resultado_mejor['features']
                        print(f"      ✅ Features del resultado: {len(features_requeridas)}")
                    else:
                        features_requeridas = top_features
                        print(f"      ⚠️ Usando top_features: {len(features_requeridas)}")
                    
                    feats_disponibles = [f for f in features_requeridas if f in X_pred.columns]
                    print(f"      📊 Features disponibles: {len(feats_disponibles)}/{len(features_requeridas)}")
                    
                    features_faltantes = [f for f in features_requeridas if f not in X_pred.columns]
                    
                    if len(features_faltantes) > 0:
                        print(f"      📝 Agregando {len(features_faltantes)} features faltantes...")
                        for feat in features_faltantes:
                            X_pred[feat] = 0.0
                    
                    X_pred_ordenado = X_pred[features_requeridas].copy()
                    
                    for feat in features_requeridas:
                        X_pred_ordenado[feat] = X_pred_ordenado[feat].astype('float64')
                    
                    print(f"      📊 Shape final: {X_pred_ordenado.shape}")
                    
                    y_pred_vent = modelo_obj.predict(X_pred_ordenado)
                    y_pred_vent = np.maximum(y_pred_vent, 0)
                
                df_vent['pedidos_predichos_ventana'] = y_pred_vent
                print(f"      ✓ Ventanas predichas: {len(df_vent)}")
                
                # Distribuir en horas
                try:
                    df_pred_hora = sistema.distribuir_en_horas_similares(
                        df_futuro_prep,
                        df_vent[['fecha_promesa', 'ventana_id', 'pedidos_predichos_ventana']],
                        top_features
                    )
                    pred_result = df_pred_hora
                    print(f"      ✓ Horas distribuidas: {len(df_pred_hora)}")
                except Exception as e:
                    print(f"      ⚠️ Error distribuyendo horas: {e}, usando ventanas")
                    df_vent['pedidos_predichos'] = df_vent['pedidos_predichos_ventana']
                    pred_result = df_vent
            
            except Exception as e:
                print(f"      ❌ Error en predicción ventanas: {e}")
                import traceback
                traceback.print_exc()
                return None
        
        else:
            # ============================================================
            # PREDICCIÓN POR DÍA
            # ============================================================
            
            # Preservar features antes de groupby
            df_dia_agg = df_futuro_prep.groupby('fecha_promesa', as_index=False).agg({
                'orden': 'sum'
            })
            
            df_features_dia = df_futuro_prep.drop_duplicates(subset=['fecha_promesa'], keep='first').copy()
            
            df_dia = df_dia_agg.merge(
                df_features_dia.drop(columns=['orden', 'hora_dia'], errors='ignore'),
                on='fecha_promesa',
                how='left'
            )
            
            print(f"      📊 Features preservados: {len(df_dia.columns)} columnas")
            
            try:
                # ============================================================
                # DETECTAR SI ES ENSEMBLE - VERSIÓN ROBUSTA
                # ============================================================
                es_ensemble = False
                meta_model = None
                modelos_base_con_modelo = []
                
                # PASO 1: Buscar resultado del mejor modelo
                resultado_mejor = None
                for resultado in resultados_train:
                    if resultado.get('nombre') == nombre_mejor or resultado.get('nombre') == nombre_base:
                        resultado_mejor = resultado
                        break
                
                if resultado_mejor:
                    # ============================================================
                    # 🆕 DETECTAR SI ES MODELO COMPUESTO - DÍA
                    # ============================================================
                    es_compuesto = 'modelo_dia_obj' in resultado_mejor  # ← NUEVO
                    
                    if es_compuesto:
                        print(f"      🔍 Detectado Modelo Compuesto - usando modelo día")
                        
                        modelo_dia_obj = resultado_mejor.get('modelo_dia_obj', {})
                        
                        if modelo_dia_obj:
                            resultado_mejor = modelo_dia_obj
                            modelo_obj = resultado_mejor.get('modelo')
                            print(f"      ✓ Usando: {resultado_mejor.get('nombre', 'Unknown')}")
                        else:
                            print(f"      ❌ modelo_dia_obj no encontrado")
                            return None
                    
                    # PASO 2: Verificar flag explícito
                    es_ensemble = resultado_mejor.get('es_ensemble', False)
                    
                    if es_ensemble:
                        meta_model = resultado_mejor.get('meta_model')
                        modelos_base_con_modelo = resultado_mejor.get('modelos_base_con_modelo', [])
                        print(f"      ✅ Ensemble detectado (flag) con {len(modelos_base_con_modelo)} modelos base")
                    
                    # PASO 3: Si no tiene flag, detectar por tipo Ridge
                    if not es_ensemble:
                        tipo_modelo = str(type(modelo_obj).__name__)
                        
                        if tipo_modelo in ['Ridge', 'LinearRegression', 'Lasso']:
                            print(f"      🔍 Detectado meta-modelo {tipo_modelo} - buscando estructura Ensemble...")
                            
                            if 'meta_model' in resultado_mejor:
                                meta_model = resultado_mejor.get('meta_model')
                                modelos_base_con_modelo = resultado_mejor.get('modelos_base_con_modelo', [])
                                
                                if meta_model and len(modelos_base_con_modelo) > 0:
                                    es_ensemble = True
                                    print(f"      ✅ Ensemble confirmado con {len(modelos_base_con_modelo)} modelos base")
                                else:
                                    print(f"      ❌ ABORTANDO - Ridge sin estructura Ensemble válida")
                                    return None
                            else:
                                print(f"      ❌ ABORTANDO - Ridge sin clave 'meta_model'")
                                return None
                
                X_pred, feats = sistema.preparar_features(
                    df_dia, 
                    ['dia_semana', 'mes', 'festivo_nacional']
                )
                
                print(f"      📋 Features generados: {len(X_pred.columns)}")
                
                # ============================================================
                # PREDECIR
                # ============================================================
                
                if es_ensemble and meta_model and len(modelos_base_con_modelo) > 0:
                    # ENSEMBLE
                    print(f"      🔮 Predicción con Ensemble-Stacking ({len(modelos_base_con_modelo)} modelos)")
                    
                    predicciones_base = []
                    for modelo_info in modelos_base_con_modelo:
                        nombre_modelo_base = modelo_info.get('nombre', 'Unknown')
                        modelo = modelo_info['modelo']
                        features = modelo_info['features']
                        
                        for feat in features:
                            if feat not in X_pred.columns:
                                X_pred[feat] = 0
                        
                        X_modelo = X_pred[features].copy()
                        for feat in features:
                            X_modelo[feat] = X_modelo[feat].astype('float64')
                        
                        pred_base = modelo.predict(X_modelo)
                        predicciones_base.append(pred_base)
                        print(f"         ✓ {nombre_modelo_base}: pred promedio = {pred_base.mean():.1f}")
                    
                    X_meta = np.column_stack(predicciones_base)
                    y_pred = meta_model.predict(X_meta)
                    y_pred = np.maximum(y_pred, 0)
                    
                    print(f"      ✅ Ensemble predicción: promedio = {y_pred.mean():.1f}")
                
                else:
                    # MODELO SIMPLE (NO Ridge)
                    print(f"      🔮 Predicción con modelo simple ({type(modelo_obj).__name__})")
                    
                    # Obtener features correctas
                    if hasattr(modelo_obj, 'feature_names_in_'):
                        features_requeridas = list(modelo_obj.feature_names_in_)
                        print(f"      ✅ Features del modelo sklearn: {len(features_requeridas)}")
                    elif resultado_mejor and 'features' in resultado_mejor:
                        features_requeridas = resultado_mejor['features']
                        print(f"      ✅ Features del resultado: {len(features_requeridas)}")
                    else:
                        features_requeridas = top_features
                        print(f"      ⚠️ Usando top_features: {len(features_requeridas)}")
                    
                    feats_disponibles = [f for f in features_requeridas if f in X_pred.columns]
                    print(f"      📊 Features disponibles: {len(feats_disponibles)}/{len(features_requeridas)}")
                    
                    features_faltantes = [f for f in features_requeridas if f not in X_pred.columns]
                    
                    if len(features_faltantes) > 0:
                        print(f"      📝 Agregando {len(features_faltantes)} features faltantes...")
                        for feat in features_faltantes:
                            X_pred[feat] = 0.0
                    
                    X_pred_ordenado = X_pred[features_requeridas].copy()
                    
                    for feat in features_requeridas:
                        X_pred_ordenado[feat] = X_pred_ordenado[feat].astype('float64')
                    
                    print(f"      📊 Shape final: {X_pred_ordenado.shape}")
                    
                    y_pred = modelo_obj.predict(X_pred_ordenado)
                    y_pred = np.maximum(y_pred, 0)
                    
                df_dia['pedidos_predichos'] = y_pred
                pred_result = df_dia
                
                print(f"      ✓ Días predichos: {len(df_dia)}")
            
            except Exception as e:
                print(f"      ❌ Error en predicción días: {e}")
                import traceback
                traceback.print_exc()
                return None
        
        if pred_result is None:
            print(f"      ❌ Predicción resultó en None")
            return None
        
        # ============================================================
        # CALCULAR MAPEs
        # ============================================================
        
        print(f"      📊 Calculando MAPEs...")
        
        # MAPE Día
        df_real_dia = df_futuro_simul.groupby('fecha_promesa')['orden'].sum().reset_index()
        df_real_dia.columns = ['fecha_promesa', 'pedidos_real']
        
        if 'pedidos_predichos' in pred_result.columns:
            df_pred_dia = pred_result.groupby('fecha_promesa')['pedidos_predichos'].sum().reset_index()
        elif 'pedidos_predichos_ventana' in pred_result.columns:
            df_pred_dia = pred_result.groupby('fecha_promesa')['pedidos_predichos_ventana'].sum().reset_index()
            df_pred_dia.columns = ['fecha_promesa', 'pedidos_predichos']
        else:
            print(f"      ❌ No se encontró columna de predicciones")
            return None
        
        df_comp_dia = df_real_dia.merge(df_pred_dia, on='fecha_promesa', how='inner')
        
        if len(df_comp_dia) == 0:
            print(f"      ❌ Sin datos para comparar")
            return None
        
        print(f"      ✓ Días para comparación: {len(df_comp_dia)}")
        
        mape_dia_pred = sistema.sistema_metricas.calcular_mape(
            df_comp_dia['pedidos_real'],
            df_comp_dia['pedidos_predichos']
        )
        
        print(f"      ✅ MAPE Día Predicción: {mape_dia_pred:.2f}%")
        
        # MAPEs por hora (si disponible)
        mape_ventana_pred = mape_rush_pred = mape_bottom_pred = mape_hora_pred = None
        
        if 'hora_dia' in pred_result.columns and 'hora_dia' in df_futuro_simul.columns:
            try:
                if 'pedidos_predichos' not in pred_result.columns and 'pedidos_predichos_ventana' in pred_result.columns:
                    pred_result['pedidos_predichos'] = pred_result['pedidos_predichos_ventana']
                
                df_real_hora = df_futuro_simul.groupby(['fecha_promesa', 'hora_dia'])['orden'].sum().reset_index()
                df_pred_hora = pred_result.groupby(['fecha_promesa', 'hora_dia'])['pedidos_predichos'].sum().reset_index()
                
                df_comp_hora = df_real_hora.merge(df_pred_hora, on=['fecha_promesa', 'hora_dia'], how='inner')
                
                if len(df_comp_hora) > 0:
                    if 'ventana_id' not in df_comp_hora.columns and hasattr(sistema, 'hora_a_ventana'):
                        df_comp_hora['ventana_id'] = df_comp_hora['hora_dia'].map(sistema.hora_a_ventana)
                    
                    df_comp_vent = df_comp_hora.groupby(['fecha_promesa', 'ventana_id']).agg({
                        'orden': 'sum',
                        'pedidos_predichos': 'sum'
                    }).reset_index()
                    
                    if len(df_comp_vent) > 0:
                        mape_ventana_pred = sistema.sistema_metricas.calcular_mape(
                            df_comp_vent['orden'],
                            df_comp_vent['pedidos_predichos']
                        )
                        print(f"      ✓ MAPE Ventana Pred: {mape_ventana_pred:.2f}%")
                    
                    mape_rush_pred, mape_bottom_pred, _ = sistema.sistema_metricas.calcular_mape_por_ventana_separado(df_comp_hora)
                    
                    if mape_rush_pred:
                        print(f"      ✓ MAPE Rush Pred: {mape_rush_pred:.2f}%")
                    if mape_bottom_pred:
                        print(f"      ✓ MAPE Bottom Pred: {mape_bottom_pred:.2f}%")
                    
                    mape_hora_pred = sistema.sistema_metricas.calcular_mape_por_hora(df_comp_hora)
                    
                    if mape_hora_pred:
                        print(f"      ✓ MAPE Hora Pred: {mape_hora_pred:.2f}%")
            
            except Exception as e:
                print(f"      ⚠️ Error calculando MAPEs por hora: {e}")
        
        print(f"      ✅ ÉXITO TOTAL - MAPE Predicción calculado correctamente")
        
        return {
            'mape_dia_pred': mape_dia_pred,
            'mape_ventana_pred': mape_ventana_pred,
            'mape_rush_pred': mape_rush_pred,
            'mape_bottom_pred': mape_bottom_pred,
            'mape_hora_pred': mape_hora_pred
        }
    
    except Exception as e:
        print(f"      ❌ ERROR CRÍTICO: {e}")
        import traceback
        traceback.print_exc()
        return None

def ejecutar_poligono_agregado(df_completo, poligono, tiendas_excluir=None, config=None):
    """
    Ejecuta forecasting para un POLÍGONO completo (agregando tiendas).
    Excluye tiendas que ya fueron estimadas individualmente.
    """
    
    print(f"\n{'='*70}")
    print(f"PROCESANDO POLÍGONO: {poligono}")
    if tiendas_excluir:
        print(f"   Excluyendo {len(tiendas_excluir)} tiendas ya estimadas")
    print(f"{'='*70}")
    
    try:
        col_poligono = ConfiguracionSistema.COLUMNA_POLIGONO
        
        # Filtrar por polígono
        df_poligono = df_completo[
            df_completo[col_poligono].astype(str) == str(poligono)
        ].copy()
        
        # Excluir tiendas ya estimadas
        if tiendas_excluir:
            for marca, tienda in tiendas_excluir:
                mask = (df_poligono['Marca'].str.upper() == marca.upper()) & \
                       (df_poligono['Tienda'].str.upper().str.contains(tienda.upper(), na=False))
                df_poligono = df_poligono[~mask]
        
        if len(df_poligono) == 0:
            print(f"   ⚠️ Sin datos después de exclusiones")
            return None
        
        # Información de tiendas incluidas
        tiendas_incluidas = df_poligono.groupby(['Marca', 'Tienda']).size().reset_index()
        print(f"   Tiendas incluidas en estimación: {len(tiendas_incluidas)}")
        for _, row in tiendas_incluidas.iterrows():
            print(f"      - {row['Marca']} / {row['Tienda']}")
        
        sistema = SistemaJerarquicoV13()
        sistema.df_completo = df_completo
        sistema.poligono_actual = poligono
        
        # Procesar datos
        df_poligono['fecha_promesa'] = pd.to_datetime(df_poligono['fecha_promesa'], dayfirst=True, errors='coerce')
        
        cols_num = ['hora_dia', 'orden', 'mes', 'dias_distancia_pago',
                    'dias_distancia_festivo_nacional', 'dias_distancia_festivoaqp', 
                    'dias_distancia_festivocusco']
        
        for col in cols_num:
            if col in df_poligono.columns:
                df_poligono[col] = pd.to_numeric(df_poligono[col], errors='coerce').fillna(0)
        
        for col in ['dia_pago', 'festivo_nacional', 'festivo_aqp', 'festivo_cusco']:
            if col in df_poligono.columns:
                df_poligono[col] = df_poligono[col].fillna('ninguno').astype(str).str.lower().str.strip()
        
        if 'dia_semana' in df_poligono.columns:
            df_poligono['dia_semana'] = _normalizar_dia_semana_serie(df_poligono['dia_semana'])
        
        # ============================================================
        # 🆕 MEJORA #2: VERIFICAR DATOS SUFICIENTES EN POLÍGONO
        # ============================================================
        df_poligono = df_poligono.dropna(subset=['fecha_promesa', 'orden'])
        dias_unicos = df_poligono['fecha_promesa'].nunique()
        
        print(f"   Registros: {len(df_poligono):,}")
        print(f"   Días únicos: {dias_unicos}")
        print(f"   Periodo: {df_poligono['fecha_promesa'].min()} a {df_poligono['fecha_promesa'].max()}")
        
        if dias_unicos < 30:
            print(f"\n   ❌ Polígono con datos insuficientes ({dias_unicos} días < 30)")
            return None
        
        # Contexto
        if 'Ciudad' in df_poligono.columns:
            sistema.ciudad_actual = df_poligono['Ciudad'].mode().iloc[0] if len(df_poligono['Ciudad'].mode()) > 0 else ''
        if 'Marca' in df_poligono.columns:
            sistema.marca_actual = df_poligono['Marca'].mode().iloc[0] if len(df_poligono['Marca'].mode()) > 0 else ''
        
        df_poligono['ventana_id'] = df_poligono['hora_dia'].map(sistema.hora_a_ventana)
        
        # Ejecutar sistema
        resultados, modelos, top_features = sistema.ejecutar_sistema_completo(df_poligono)
        
        # Generar predicciones futuras
        df_pred_hora_futuro = None
        df_pred_dia_futuro = None
        df_pred_hora_baseline = None
        df_pred_hora_ml = None
        
        if config and config.GENERAR_PREDICCIONES_FUTURAS:
            pred_result = sistema.predecir_dias_futuros(
                config.DIAS_FUTUROS, 
                top_features,
                sheet_url=config.SHEET_URL_PARAMETROS
            )
            if pred_result:
                if len(pred_result) == 4:
                    df_pred_hora_futuro, df_pred_dia_futuro, df_pred_hora_baseline, df_pred_hora_ml = pred_result
                elif len(pred_result) == 3:
                    df_pred_hora_futuro, df_pred_dia_futuro, df_pred_hora_baseline = pred_result
                else:
                    df_pred_hora_futuro, df_pred_dia_futuro = pred_result
        
        if resultados and len(resultados) > 0:
            mejor = sistema._seleccionar_mejor_modelo(resultados)

            lista_horas_op = sistema.detectar_horas_operativas()

            return {
                'tipo': 'poligono',
                'poligono': poligono,
                'marca': sistema.marca_actual,
                'tienda': f"Polígono {poligono} (agregado)",
                'pl': df_poligono['PL'].dropna().iloc[0] if 'PL' in df_poligono.columns and len(df_poligono['PL'].dropna()) > 0 else None,
                'supervisor': df_poligono['Supervisor'].dropna().iloc[0] if 'Supervisor' in df_poligono.columns and len(df_poligono['Supervisor'].dropna()) > 0 else None,
                'pedidos_al_100': df_poligono['Pedidos al 100%'].dropna().iloc[0] if 'Pedidos al 100%' in df_poligono.columns and len(df_poligono['Pedidos al 100%'].dropna()) > 0 else None,
                'tiendas_incluidas': tiendas_incluidas[['Marca', 'Tienda']].values.tolist(),
                'n_registros': len(df_poligono),
                'n_dias': dias_unicos,
                'mejor_modelo': mejor['nombre'],
                'mape_dia': mejor['mape_dia'],
                'mape_ventana': mejor['mape_ventana'],
                'mape_rush': mejor['mape_rush'],
                'mape_bottom': mejor['mape_bottom'],
                'mape_hora': mejor['mape_hora'],
                'r2': mejor['r2_test'],
                'horas_operativas': len(lista_horas_op),
                'hora_apertura': min(lista_horas_op) if lista_horas_op else None,
                'hora_cierre': max(lista_horas_op) if lista_horas_op else None,
                'resultados': resultados,
                'df_pred_hora_futuro': df_pred_hora_futuro,
                'df_pred_dia_futuro': df_pred_dia_futuro,
                'df_pred_hora_baseline': df_pred_hora_baseline,
                'df_pred_hora_ml': df_pred_hora_ml,
                'sistema': sistema,
                # Info festivos
                **({
                    'festivos_nivel':         (sistema._info_festivos_aplicados or {}).get('nivel', 'Sin datos'),
                    'festivos_futuros_total': (sistema._info_festivos_aplicados or {}).get('festivos_futuros_total', 0),
                    'festivos_con_mult':      (sistema._info_festivos_aplicados or {}).get('festivos_futuros_con_mult', 0),
                    'festivos_sin_mult':      (sistema._info_festivos_aplicados or {}).get('festivos_futuros_sin_mult', 0),
                } if hasattr(sistema, '_info_festivos_aplicados') else {
                    'festivos_nivel': 'Sin datos', 'festivos_futuros_total': 0,
                    'festivos_con_mult': 0, 'festivos_sin_mult': 0,
                }),
                'mult_debug_por_dia': getattr(sistema, '_mult_debug_por_dia', {}),
                'cyber_nivel':          (getattr(sistema, '_info_cyber_aplicado', None) or {}).get('nivel', 'Sin datos'),
                'cyber_mult':           (getattr(sistema, '_info_cyber_aplicado', None) or {}).get('multiplicador', None),
                'cyber_eventos_hist':   (getattr(sistema, '_info_cyber_aplicado', None) or {}).get('n_eventos_hist', 0),
                'cyber_dias_horizonte': (getattr(sistema, '_info_cyber_aplicado', None) or {}).get('dias_horizonte', 0),
                'cyber_dias_con_mult':  (getattr(sistema, '_info_cyber_aplicado', None) or {}).get('dias_con_mult', 0),
            }
        
        return None
        
    except Exception as e:
        print(f"   ❌ ERROR: {e}")
        import traceback
        traceback.print_exc()
        return None


def generar_reporte_consolidado_v2(resultados, excel_path, config):
    """
    Genera reporte consolidado en Excel con MAPEs de Evaluación y Predicción
    """
    print(f"\n{'='*70}")
    print("GENERANDO REPORTE CONSOLIDADO")
    print(f"{'='*70}")
    
    try:
        resumen_data = []
        predicciones_hora_data = []
        baseline_hora_data = []
        ml_hora_data = []
        
        for resultado in resultados:
            tipo = resultado.get('tipo', 'tienda')
            poligono = resultado.get('poligono', 'N/A')
            marca = resultado.get('marca', '')
            tienda = resultado.get('tienda', '')
            n_registros = resultado.get('n_registros', 0)
            n_dias = resultado.get('n_dias', 0)
            mejor_modelo = resultado.get('mejor_modelo', '')
            mape_dia = resultado.get('mape_dia', None)
            promedio_pedidos_dia = resultado.get('promedio_pedidos_dia', None)
            promedio_pedidos_hora = resultado.get('promedio_pedidos_hora', None)
            horas_operativas = resultado.get('horas_operativas', None)
            hora_apertura = resultado.get('hora_apertura', None)
            hora_cierre   = resultado.get('hora_cierre', None)
            r2 = resultado.get('r2', None)
            cobertura_100 = resultado.get('cobertura_100', 'no')
            pedidos_pos = resultado.get('pedidos_pos', 0.0)
            pl_val = resultado.get('pl', None)
            supervisor_val = resultado.get('supervisor', None)
            pedidos_100_val = resultado.get('pedidos_al_100', None)
            
            fila = {
                'Tipo': tipo,
                'Poligono': poligono,
                'Marca': marca,
                'Tienda': tienda,
                'N_Registros': n_registros,
                'N_Dias': n_dias,
                'Fuente_Datos':      resultado.get('fuente_datos', 'auto'),
                'Ultima_Fecha_Dato': resultado.get('ultima_fecha_dato', None),
                'Desfase_Dias':      resultado.get('desfase_dias', None),
                'Prom_Pedidos_Dia': promedio_pedidos_dia,
                'Prom_Pedidos_Hora': promedio_pedidos_hora,
                'Horas_Operativas': horas_operativas,
                'Hora_Apertura': hora_apertura,
                'Hora_Cierre': hora_cierre,
                'Mejor_Modelo': mejor_modelo,
                'MAPE_Dia_Eval_%': mape_dia,
                'R2': r2,
                'Festivos_Nivel':       resultado.get('festivos_nivel', 'Sin datos'),
                'Festivos_En_Horizonte': resultado.get('festivos_futuros_total', 0),
                'Festivos_Con_Mult':    resultado.get('festivos_con_mult', 0),
                'Festivos_Sin_Mult':    resultado.get('festivos_sin_mult', 0),
                'Cyber_Nivel':          resultado.get('cyber_nivel', 'Sin datos'),
                'Cyber_Mult':           resultado.get('cyber_mult', None),
                'Cyber_Eventos_Hist':   resultado.get('cyber_eventos_hist', 0),
                'Cyber_En_Horizonte':   resultado.get('cyber_dias_horizonte', 0),
                'Cyber_Con_Mult':       resultado.get('cyber_dias_con_mult', 0),
            }
            resumen_data.append(fila)
            
            # ============================================================
            # RECOPILAR HISTÓRICO ÚLTIMOS 14 DÍAS
            # ============================================================
            sistema = resultado.get('sistema')
            if sistema is not None and hasattr(sistema, 'df_hora_historico') and sistema.df_hora_historico is not None:
                df_hist = sistema.df_hora_historico.copy()
                if 'fecha_promesa' in df_hist.columns:
                    fecha_max = pd.to_datetime(df_hist['fecha_promesa']).dt.normalize().max()
                    fecha_corte = fecha_max - pd.Timedelta(days=13)
                    df_hist = df_hist[pd.to_datetime(df_hist['fecha_promesa']).dt.normalize() >= fecha_corte]

                if len(df_hist) > 0:
                    df_hist_out = pd.DataFrame({
                        'Marca':             marca,
                        'PL':                pl_val,
                        'Supervisor':        supervisor_val,
                        'Tienda':            tienda,
                        'Poligono':          poligono,
                        'Fecha':             pd.to_datetime(df_hist['fecha_promesa']).dt.strftime('%Y-%m-%d'),
                        'Ventana':           df_hist['ventana_id'] if 'ventana_id' in df_hist.columns else None,
                        'Hora':              df_hist['hora_dia'] if 'hora_dia' in df_hist.columns else None,
                        'Pedidos_Estimados': df_hist['orden'],
                        'Tipo':              'Historico',
                        'cobertura_100':     cobertura_100,
                        'Pedidos_POS':       pedidos_pos,
                        'Pedidos al 100%':   pedidos_100_val
                    })
                    predicciones_hora_data.append(df_hist_out)

            # ============================================================
            # RECOPILAR PREDICCIONES HORA FUTURO
            # ============================================================
            df_pred_hora_futuro = resultado.get('df_pred_hora_futuro')
            if df_pred_hora_futuro is not None and len(df_pred_hora_futuro) > 0:
                df_pred_temp = df_pred_hora_futuro.copy()
                df_pred_temp['Marca']      = marca
                df_pred_temp['PL']             = pl_val
                df_pred_temp['Supervisor']     = supervisor_val
                df_pred_temp['Tienda']         = tienda
                df_pred_temp['Poligono']       = poligono

                df_pred_temp = df_pred_temp.rename(columns={
                    'fecha_promesa':     'Fecha',
                    'ventana_id':        'Ventana',
                    'hora_dia':          'Hora',
                    'pedidos_predichos': 'Pedidos_Estimados'
                })
                df_pred_temp['Fecha'] = pd.to_datetime(df_pred_temp['Fecha']).dt.strftime('%Y-%m-%d')
                df_pred_temp['Tipo'] = 'Estimado'
                df_pred_temp['cobertura_100'] = cobertura_100
                df_pred_temp['Pedidos_POS'] = pedidos_pos
                df_pred_temp['Pedidos al 100%'] = pedidos_100_val

                # ── Columnas de diagnóstico: baseline y multiplicadores ──
                df_baseline_res = resultado.get('df_pred_hora_baseline')
                if df_baseline_res is not None and len(df_baseline_res) > 0:
                    df_base_mrg = df_baseline_res.rename(columns={
                        'fecha_promesa': 'Fecha', 'ventana_id': 'Ventana',
                        'hora_dia': 'Hora', 'pedidos_predichos': 'Baseline_Hora'
                    })
                    df_base_mrg['Fecha'] = pd.to_datetime(df_base_mrg['Fecha']).dt.strftime('%Y-%m-%d')
                    df_base_mrg = df_base_mrg[['Fecha', 'Ventana', 'Hora', 'Baseline_Hora']]
                    df_pred_temp = df_pred_temp.merge(df_base_mrg, on=['Fecha', 'Ventana', 'Hora'], how='left')

                mult_debug = resultado.get('mult_debug_por_dia', {})
                if mult_debug:
                    df_mult = pd.DataFrame([
                        {
                            'Fecha':            k.strftime('%Y-%m-%d'),
                            'Baseline_Dia':     v['Baseline_Dia'],
                            'Mult_Dia_Semana':  v['Mult_Dia_Semana'],
                            'Mult_Ventana_Pago': v['Mult_Ventana_Pago'],
                            'Mult_Festivo':     v['Mult_Festivo'],
                            'Mult_Cyber':       v.get('Mult_Cyber', 1.0),
                            'Mult_Total':       v['Mult_Total'],
                            'Estrategia_Mult':  v['Estrategia_Mult'],
                        }
                        for k, v in mult_debug.items()
                    ])
                    df_pred_temp = df_pred_temp.merge(df_mult, on='Fecha', how='left')

                cols_finales = ['Marca', 'PL', 'Supervisor', 'Tienda', 'Poligono', 'Fecha', 'Ventana', 'Hora',
                                'Pedidos_Estimados', 'Tipo', 'cobertura_100', 'Pedidos_POS', 'Pedidos al 100%',
                                'Baseline_Hora', 'Baseline_Dia', 'Mult_Dia_Semana', 'Mult_Ventana_Pago',
                                'Mult_Festivo', 'Mult_Cyber', 'Mult_Total', 'Estrategia_Mult']
                df_pred_temp = df_pred_temp[[c for c in cols_finales if c in df_pred_temp.columns]]
                predicciones_hora_data.append(df_pred_temp)

            # ============================================================
            # RECOPILAR BASELINE SIN MULTIPLICADORES
            # ============================================================
            df_baseline = resultado.get('df_pred_hora_baseline')
            if df_baseline is not None and len(df_baseline) > 0:
                df_base_temp = df_baseline.copy()
                df_base_temp['Marca']    = marca
                df_base_temp['Tienda']   = tienda
                df_base_temp['Poligono'] = poligono
                df_base_temp = df_base_temp.rename(columns={
                    'fecha_promesa':     'Fecha',
                    'ventana_id':        'Ventana',
                    'hora_dia':          'Hora',
                    'pedidos_predichos': 'Pedidos_Baseline'
                })
                df_base_temp['Fecha'] = pd.to_datetime(df_base_temp['Fecha']).dt.strftime('%Y-%m-%d')
                cols_base = ['Marca', 'Tienda', 'Poligono', 'Fecha', 'Ventana', 'Hora', 'Pedidos_Baseline']
                df_base_temp = df_base_temp[[c for c in cols_base if c in df_base_temp.columns]]
                baseline_hora_data.append(df_base_temp)

            # ============================================================
            # RECOPILAR PREDICCIONES ML PARALELO
            # ============================================================
            df_ml = resultado.get('df_pred_hora_ml')
            if df_ml is not None and len(df_ml) > 0:
                df_ml_temp = df_ml.copy()
                df_ml_temp['Marca']    = marca
                df_ml_temp['Tienda']   = tienda
                df_ml_temp['Poligono'] = poligono
                df_ml_temp = df_ml_temp.rename(columns={
                    'fecha_promesa':     'Fecha',
                    'ventana_id':        'Ventana',
                    'hora_dia':          'Hora',
                    'pedidos_predichos': 'Pedidos_ML'
                })
                df_ml_temp['Fecha'] = pd.to_datetime(df_ml_temp['Fecha']).dt.strftime('%Y-%m-%d')
                cols_ml = ['Marca', 'Tienda', 'Poligono', 'Fecha', 'Ventana', 'Hora', 'Pedidos_ML']
                df_ml_temp = df_ml_temp[[c for c in cols_ml if c in df_ml_temp.columns]]
                ml_hora_data.append(df_ml_temp)

        # Crear DataFrame de resumen
        df_resumen = pd.DataFrame(resumen_data)
        if 'MAPE_Dia_Eval_%' in df_resumen.columns:
            df_resumen = df_resumen.sort_values('MAPE_Dia_Eval_%', ascending=True)
        
        # Consolidar predicciones + histórico
        if predicciones_hora_data:
            df_predicciones_consolidado = pd.concat(predicciones_hora_data, ignore_index=True)
            df_predicciones_consolidado = aplicar_split_pos(df_predicciones_consolidado)
            df_predicciones_consolidado = df_predicciones_consolidado.sort_values(
                ['Marca', 'Tienda', 'Fecha', 'Hora']
            ).reset_index(drop=True)
        else:
            df_predicciones_consolidado = None
        
        # ============================================================
        # GUARDAR EN EXCEL CON AMBAS HOJAS
        # ============================================================
        with pd.ExcelWriter(excel_path, engine='openpyxl') as writer:
            # HOJA 1: Resumen
            df_resumen.to_excel(writer, sheet_name='Resumen', index=False)
            
            # HOJA 2: Predicciones Hora + Histórico
            if df_predicciones_consolidado is not None:
                df_predicciones_consolidado.to_excel(writer, sheet_name='predicciones_hora', index=False)
            else:
                pd.DataFrame(columns=['Marca', 'PL', 'Supervisor', 'Tienda', 'Poligono', 'Fecha', 'Ventana', 'Hora', 'Pedidos_Estimados', 'Tipo', 'cobertura_100', 'Pedidos_POS', 'Pedidos al 100%']).to_excel(
                    writer, sheet_name='predicciones_hora', index=False
                )

            # HOJA 3: Baseline nivel_reciente sin multiplicadores
            mostrar_baseline = getattr(config, 'MOSTRAR_BASELINE', True)
            if mostrar_baseline:
                if baseline_hora_data:
                    df_baseline_consolidado = pd.concat(baseline_hora_data, ignore_index=True)
                    df_baseline_consolidado = df_baseline_consolidado.sort_values(
                        ['Marca', 'Tienda', 'Fecha', 'Hora']
                    ).reset_index(drop=True)
                    df_baseline_consolidado.to_excel(writer, sheet_name='baseline_sin_mult', index=False)
                else:
                    pd.DataFrame(columns=['Marca', 'Tienda', 'Poligono', 'Fecha', 'Ventana', 'Hora', 'Pedidos_Baseline']).to_excel(
                        writer, sheet_name='baseline_sin_mult', index=False
                    )

            # HOJA 4: ML en paralelo (ML × multiplicadores) — controlada por USAR_ML_PARALELO
            usar_ml = getattr(config, 'USAR_ML_PARALELO', True)
            if usar_ml:
                if ml_hora_data:
                    df_ml_consolidado = pd.concat(ml_hora_data, ignore_index=True)
                    df_ml_consolidado = df_ml_consolidado.sort_values(
                        ['Marca', 'Tienda', 'Fecha', 'Hora']
                    ).reset_index(drop=True)
                    df_ml_consolidado.to_excel(writer, sheet_name='predicciones_ml', index=False)
                    print(f"   ✅ Hoja 'predicciones_ml': {len(df_ml_consolidado)} filas")
                else:
                    pd.DataFrame(columns=['Marca', 'Tienda', 'Poligono', 'Fecha', 'Ventana', 'Hora', 'Pedidos_ML']).to_excel(
                        writer, sheet_name='predicciones_ml', index=False
                    )
            
            # Formato de Resumen
            workbook = writer.book
            worksheet_resumen = writer.sheets['Resumen']
            
            for column in worksheet_resumen.columns:
                max_length = 0
                column_letter = column[0].column_letter
                for cell in column:
                    try:
                        if len(str(cell.value)) > max_length:
                            max_length = len(str(cell.value))
                    except:
                        pass
                adjusted_width = min(max_length + 2, 50)
                worksheet_resumen.column_dimensions[column_letter].width = adjusted_width
            
            from openpyxl.styles import numbers
            
            columnas_porcentaje = ['MAPE_Dia_Eval_%']
            
            header_row = [cell.value for cell in worksheet_resumen[1]]
            
            for col_name in columnas_porcentaje:
                if col_name in header_row:
                    col_idx = header_row.index(col_name) + 1
                    for row in range(2, worksheet_resumen.max_row + 1):
                        cell = worksheet_resumen.cell(row=row, column=col_idx)
                        if cell.value is not None:
                            cell.number_format = '0.00'
            
            columnas_decimales = ['Prom_Pedidos_Dia', 'Prom_Pedidos_Hora', 'R2']
            for col_name in columnas_decimales:
                if col_name in header_row:
                    col_idx = header_row.index(col_name) + 1
                    for row in range(2, worksheet_resumen.max_row + 1):
                        cell = worksheet_resumen.cell(row=row, column=col_idx)
                        if cell.value is not None:
                            if col_name == 'R2':
                                cell.number_format = '0.000'
                            else:
                                cell.number_format = '0.0'
            
            from openpyxl.styles import PatternFill
            green_fill  = PatternFill(start_color='C6EFCE', end_color='C6EFCE', fill_type='solid')
            yellow_fill = PatternFill(start_color='FFEB9C', end_color='FFEB9C', fill_type='solid')
            red_fill    = PatternFill(start_color='FFC7CE', end_color='FFC7CE', fill_type='solid')
            
            if 'MAPE_Dia_Eval_%' in header_row:
                col_idx = header_row.index('MAPE_Dia_Eval_%') + 1
                for row in range(2, worksheet_resumen.max_row + 1):
                    cell = worksheet_resumen.cell(row=row, column=col_idx)
                    if cell.value is not None:
                        try:
                            valor = float(cell.value)
                            if valor < 10:
                                cell.fill = green_fill
                            elif valor < 20:
                                cell.fill = yellow_fill
                            else:
                                cell.fill = red_fill
                        except:
                            pass
            
            # Formato hoja predicciones
            if df_predicciones_consolidado is not None:
                worksheet_pred = writer.sheets['predicciones_hora']
                for column in worksheet_pred.columns:
                    max_length = 0
                    column_letter = column[0].column_letter
                    for cell in column:
                        try:
                            if len(str(cell.value)) > max_length:
                                max_length = len(str(cell.value))
                        except:
                            pass
                    adjusted_width = min(max_length + 2, 30)
                    worksheet_pred.column_dimensions[column_letter].width = adjusted_width
        
        print(f"✅ Excel generado: {excel_path}")
        print(f"   Tiendas en resumen: {len(df_resumen)}")
        if df_predicciones_consolidado is not None:
            n_hist = len(df_predicciones_consolidado[df_predicciones_consolidado['Tipo'] == 'Historico']) if 'Tipo' in df_predicciones_consolidado.columns else 0
            n_pred = len(df_predicciones_consolidado[df_predicciones_consolidado['Tipo'] == 'Estimado']) if 'Tipo' in df_predicciones_consolidado.columns else len(df_predicciones_consolidado)
            print(f"   Histórico hora:     {n_hist:,} registros")
            print(f"   Predicciones hora:  {n_pred:,} registros")
        
        if 'MAPE_Dia_Eval_%' in df_resumen.columns:
            mapes_validos = df_resumen['MAPE_Dia_Eval_%'].dropna()
            if len(mapes_validos) > 0:
                print(f"\n📊 ESTADÍSTICAS:")
                print(f"   MAPE Día Eval - Mediana:  {mapes_validos.median():.2f}%")
                print(f"   MAPE Día Eval - Promedio: {mapes_validos.mean():.2f}%")
                print(f"   Tiendas MAPE <10%: {len(mapes_validos[mapes_validos < 10])} ({len(mapes_validos[mapes_validos < 10])/len(mapes_validos)*100:.1f}%)")
                print(f"   Tiendas MAPE >30%: {len(mapes_validos[mapes_validos > 30])} ({len(mapes_validos[mapes_validos > 30])/len(mapes_validos)*100:.1f}%)")
        
        return excel_path
        
    except Exception as e:
        print(f"❌ Error generando reporte: {e}")
        import traceback
        traceback.print_exc()
        return None
    
# ============================================================
# FUNCIONES DE FILTRADO
# ============================================================

def debe_procesar_tienda(poligono):
    """Determina si una tienda debe ser procesada basado en su polígono"""
    if pd.isna(poligono):
        return True
    
    poligono_str = str(poligono).upper().strip()
    
    if 'EX TIENDA' in poligono_str:
        return False
    if 'NO APLICA' in poligono_str:
        return False
    
    return True


def filtrar_tiendas_validas(df):
    """Filtra el DataFrame para excluir tiendas Ex tienda / No aplica"""
    print(f"\n{'='*70}")
    print("FILTRANDO TIENDAS VÁLIDAS")
    print(f"{'='*70}")
    
    total_antes = len(df.groupby(['Marca', 'Tienda']))
    
    if 'Poligono' in df.columns:
        col_poligono = 'Poligono'
    elif 'poligono' in df.columns:
        col_poligono = 'poligono'
    elif 'POLIGONO' in df.columns:
        col_poligono = 'POLIGONO'
    else:
        print(f"   ⚠️ No se encontró columna polígono, procesando todas las tiendas")
        return df
    
    df_filtrado = df[df[col_poligono].apply(debe_procesar_tienda)].copy()
    
    total_despues = len(df_filtrado.groupby(['Marca', 'Tienda']))
    excluidas = total_antes - total_despues
    
    print(f"   Tiendas totales: {total_antes}")
    print(f"   Tiendas excluidas (Ex tienda/No aplica): {excluidas}")
    print(f"   Tiendas válidas a procesar: {total_despues}")
    
    if excluidas > 0:
        tiendas_excluidas = df[~df[col_poligono].apply(debe_procesar_tienda)].groupby(['Marca', 'Tienda', col_poligono]).size().reset_index(name='registros')
        print(f"\n   Tiendas excluidas:")
        for _, row in tiendas_excluidas.head(10).iterrows():
            print(f"      - {row['Marca']} / {row['Tienda']} ({row[col_poligono]})")
        
        if len(tiendas_excluidas) > 10:
            print(f"      ... y {len(tiendas_excluidas) - 10} más")
    
    return df_filtrado
# ============================================================
# CLASE SistemaReferenciaMarcaCiudad
# ============================================================

class SistemaReferenciaMarcaCiudad:
    """
    Gestiona tiendas de referencia por marca-ciudad y aplica sus modelos
    a tiendas con bajo rendimiento
    """
    
    def __init__(self):
        self.referencias = {}
        self.umbral_mape = 15.0
        self.modelos_referencia = {}
    
    def registrar_resultado(self, marca, ciudad, tienda, resultado):
        """
        Registra el resultado de una tienda para considerar como referencia
        
        Args:
            marca: Marca de la tienda
            ciudad: Ciudad de la tienda
            tienda: Nombre de la tienda
            resultado: Dict con métricas y sistema
        """
        if not marca or not ciudad or not resultado:
            return
        
        key = (str(marca).upper().strip(), str(ciudad).upper().strip())
        mape_dia = resultado.get('mape_dia', 999)
        
        if key not in self.referencias or mape_dia < self.referencias[key]['mape_dia']:
            self.referencias[key] = {
                'tienda': tienda,
                'mape_dia': mape_dia,
                'mejor_modelo': resultado.get('mejor_modelo', ''),
                'n_dias': resultado.get('n_dias', 0),
                'r2': resultado.get('r2', 0),
                'marca': marca,
                'ciudad': ciudad,
                'resultados': resultado.get('resultados', []),
                'sistema': resultado.get('sistema')
            }
            print(f"   📌 Nueva referencia: {marca} - {ciudad} → {tienda} (MAPE: {mape_dia:.2f}%)")
    
    def obtener_referencia(self, marca, ciudad):
        """
        Obtiene la tienda de referencia para una marca-ciudad
        
        Args:
            marca: Marca a buscar
            ciudad: Ciudad a buscar
            
        Returns:
            dict con info de referencia o None
        """
        if not marca or not ciudad:
            return None
        
        key = (str(marca).upper().strip(), str(ciudad).upper().strip())
        return self.referencias.get(key)
    
    def debe_usar_referencia(self, resultado_actual, marca, ciudad):
        """
        Determina si una tienda debe usar el modelo de referencia
        
        Args:
            resultado_actual: Dict con métricas de la tienda actual
            marca: Marca de la tienda
            ciudad: Ciudad de la tienda
            
        Returns:
            tuple: (debe_usar: bool, referencia: dict o None)
        """
        if not resultado_actual:
            return False, None
        
        mape_actual = resultado_actual.get('mape_dia', 0)
        
        if mape_actual <= self.umbral_mape:
            return False, None
        
        referencia = self.obtener_referencia(marca, ciudad)
        
        if not referencia:
            return False, None
        
        if referencia['tienda'] == resultado_actual.get('tienda'):
            return False, None
        
        if referencia['mape_dia'] < mape_actual * 0.8:
            return True, referencia
        
        return False, None
    
    def aplicar_modelo_referencia_real(self, df_test, nombre_tienda, ciudad, poligono, modelo_ref, top_features_ref):
        """
        Aplica el modelo de referencia a datos de test de otra tienda
        🆕 V13.2: Con detección de Modelo Compuesto y Ensemble
        """
        
        print(f"\n{'='*60}")
        print(f"APLICANDO MODELO DE REFERENCIA")
        print(f"{'='*60}")
        print(f"   Tienda objetivo: {nombre_tienda}")
        print(f"   Ciudad: {ciudad}")
        print(f"   Polígono: {poligono}")
        
        if modelo_ref is None or top_features_ref is None:
            print(f"   ❌ Modelo de referencia o features no disponibles")
            return None
        
        # ============================================================
        # 🆕 CREAR INSTANCIA TEMPORAL DE SistemaJerarquicoV13
        # ============================================================
        sistema_temp = SistemaJerarquicoV13()
        sistema_temp.ciudad_actual = ciudad
        sistema_temp.poligono_actual = poligono
        sistema_temp.tienda_actual = nombre_tienda
        sistema_temp.df_completo = df_test.copy()
        
        # Preparar datos
        df_test_prep = df_test.copy()
        df_test_prep = sistema_temp.crear_features_temporales_avanzadas(df_test_prep)
        
        if df_test_prep is None or len(df_test_prep) == 0:
            print(f"   ❌ Error preparando datos de test")
            return None
        
        # ============================================================
        # DETECTAR TIPO DE PREDICCIÓN
        # ============================================================
        nombre_modelo = modelo_ref.get('nombre', '')
        
        if 'Ventanas' in nombre_modelo or 'ventana' in nombre_modelo.lower():
            tipo_pred = 'ventanas'
        else:
            tipo_pred = 'dias'
        
        print(f"      🔮 Tipo predicción: {tipo_pred}")
        
        # ============================================================
        # BUSCAR MODELO OBJETO Y DETECTAR ESTRUCTURA
        # ============================================================
        modelo_obj = modelo_ref.get('modelo')
        resultado_modelo = modelo_ref
        
        # ============================================================
        # PASO 1: DETECTAR SI ES MODELO COMPUESTO
        # ============================================================
        es_compuesto = False
        
        if tipo_pred == 'dias':
            es_compuesto = 'modelo_dia_obj' in resultado_modelo
            if es_compuesto:
                print(f"      🔍 Detectado Modelo Compuesto - usando modelo día")
                modelo_dia_obj = resultado_modelo.get('modelo_dia_obj', {})
                if modelo_dia_obj:
                    resultado_modelo = modelo_dia_obj
                    modelo_obj = resultado_modelo.get('modelo')
                    print(f"      ✓ Usando: {resultado_modelo.get('nombre', 'Unknown')}")
                else:
                    print(f"      ❌ modelo_dia_obj no encontrado")
                    return None
        else:
            es_compuesto = 'modelo_ventana_obj' in resultado_modelo
            if es_compuesto:
                print(f"      🔍 Detectado Modelo Compuesto - usando modelo ventana")
                modelo_ventana_obj = resultado_modelo.get('modelo_ventana_obj', {})
                if modelo_ventana_obj:
                    resultado_modelo = modelo_ventana_obj
                    modelo_obj = resultado_modelo.get('modelo')
                    print(f"      ✓ Usando: {resultado_modelo.get('nombre', 'Unknown')}")
                else:
                    print(f"      ❌ modelo_ventana_obj no encontrado")
                    return None
        
        # ============================================================
        # PASO 2: DETECTAR SI ES ENSEMBLE
        # ============================================================
        es_ensemble = resultado_modelo.get('es_ensemble', False)
        meta_model = None
        modelos_base_con_modelo = []
        
        if es_ensemble:
            meta_model = resultado_modelo.get('meta_model')
            modelos_base_con_modelo = resultado_modelo.get('modelos_base_con_modelo', [])
            print(f"      ✅ Ensemble detectado con {len(modelos_base_con_modelo)} modelos base")
        else:
            # Detectar por tipo de modelo
            if modelo_obj:
                tipo_modelo = str(type(modelo_obj).__name__)
                
                if tipo_modelo in ['Ridge', 'LinearRegression', 'Lasso']:
                    print(f"      🔍 Detectado meta-modelo {tipo_modelo} - verificando estructura Ensemble...")
                    
                    if 'meta_model' in resultado_modelo:
                        meta_model = resultado_modelo.get('meta_model')
                        modelos_base_con_modelo = resultado_modelo.get('modelos_base_con_modelo', [])
                        
                        if meta_model and len(modelos_base_con_modelo) > 0:
                            es_ensemble = True
                            print(f"      ✅ Ensemble confirmado con {len(modelos_base_con_modelo)} modelos base")
                        else:
                            print(f"      ❌ ABORTANDO - Ridge sin estructura Ensemble válida")
                            return None
                    else:
                        print(f"      ❌ ABORTANDO - Ridge sin clave 'meta_model'")
                        return None
        
        if not es_ensemble:
            print(f"      Modelo: {type(modelo_obj).__name__} (simple)")
        
        # ============================================================
        # PREDICCIÓN SEGÚN TIPO
        # ============================================================
        
        if tipo_pred == 'ventanas':
            # ============================================================
            # PREDICCIÓN POR VENTANAS
            # ============================================================
            if 'ventana_id' not in df_test_prep.columns:
                if hasattr(sistema_temp, 'hora_a_ventana') and 'hora_dia' in df_test_prep.columns:
                    df_test_prep['ventana_id'] = df_test_prep['hora_dia'].map(sistema_temp.hora_a_ventana)
                else:
                    print(f"      ❌ No se puede crear ventana_id")
                    return None
            
            # Preservar features antes de groupby
            df_vent_agg = df_test_prep.groupby(['fecha_promesa', 'ventana_id'], as_index=False).agg({
                'orden': 'sum'
            })
            
            df_features = df_test_prep.drop_duplicates(subset=['fecha_promesa', 'ventana_id'], keep='first').copy()
            
            df_vent_test = df_vent_agg.merge(
                df_features.drop(columns=['orden'], errors='ignore'),
                on=['fecha_promesa', 'ventana_id'],
                how='left'
            )
            
            print(f"      📊 Features preservados: {len(df_vent_test.columns)} columnas")
            
            try:
                X_test, feats = sistema_temp.preparar_features(
                    df_vent_test, 
                    ['dia_semana', 'mes', 'ventana_id', 'festivo_nacional']
                )
                
                print(f"      📋 Features generados: {len(X_test.columns)}")
                
                # PREDECIR
                if es_ensemble and meta_model and len(modelos_base_con_modelo) > 0:
                    print(f"      🔮 Predicción con Ensemble-Stacking ({len(modelos_base_con_modelo)} modelos)")
                    
                    predicciones_base = []
                    for modelo_info in modelos_base_con_modelo:
                        modelo = modelo_info['modelo']
                        features = modelo_info['features']
                        
                        for feat in features:
                            if feat not in X_test.columns:
                                X_test[feat] = 0
                        
                        X_modelo = X_test[features].copy()
                        for feat in features:
                            X_modelo[feat] = X_modelo[feat].astype('float64')
                        
                        pred_base = modelo.predict(X_modelo)
                        predicciones_base.append(pred_base)
                    
                    X_meta = np.column_stack(predicciones_base)
                    y_pred = meta_model.predict(X_meta)
                    y_pred = np.maximum(y_pred, 0)
                    
                else:
                    print(f"      🔮 Predicción con modelo simple")
                    
                    # Obtener features correctas
                    if hasattr(modelo_obj, 'feature_names_in_'):
                        features_requeridas = list(modelo_obj.feature_names_in_)
                    elif 'features' in resultado_modelo:
                        features_requeridas = resultado_modelo['features']
                    else:
                        features_requeridas = top_features_ref
                    
                    print(f"      📊 Features requeridas: {len(features_requeridas)}")
                    
                    features_faltantes = [f for f in features_requeridas if f not in X_test.columns]
                    
                    if len(features_faltantes) > 0:
                        print(f"      📝 Agregando {len(features_faltantes)} features faltantes...")
                        for feat in features_faltantes:
                            X_test[feat] = 0.0
                    
                    X_test_ordenado = X_test[features_requeridas].copy()
                    
                    for feat in features_requeridas:
                        X_test_ordenado[feat] = X_test_ordenado[feat].astype('float64')
                    
                    y_pred = modelo_obj.predict(X_test_ordenado)
                    y_pred = np.maximum(y_pred, 0)
                
                df_vent_test['pedidos_predichos'] = y_pred
                
                # Calcular MAPE
                mape_ventana = sistema_temp.sistema_metricas.calcular_mape(
                    df_vent_test['orden'],
                    df_vent_test['pedidos_predichos']
                )
                
                print(f"      ✅ MAPE Ventana: {mape_ventana:.2f}%")
                
                # Agregar a nivel día
                df_dia_real = df_test_prep.groupby('fecha_promesa')['orden'].sum().reset_index()
                df_dia_pred = df_vent_test.groupby('fecha_promesa')['pedidos_predichos'].sum().reset_index()
                
                df_comp_dia = df_dia_real.merge(df_dia_pred, on='fecha_promesa', how='inner')
                
                mape_dia = sistema_temp.sistema_metricas.calcular_mape(
                    df_comp_dia['orden'],
                    df_comp_dia['pedidos_predichos']
                )
                
                print(f"      ✅ MAPE Día: {mape_dia:.2f}%")
                
                return {
                    'mape_dia': mape_dia,
                    'mape_ventana': mape_ventana
                }
            
            except Exception as e:
                print(f"      ❌ Error en predicción ventanas: {e}")
                import traceback
                traceback.print_exc()
                return None
        
        else:
            # ============================================================
            # PREDICCIÓN POR DÍA
            # ============================================================
            
            # Preservar features antes de groupby
            df_dia_agg = df_test_prep.groupby('fecha_promesa', as_index=False).agg({
                'orden': 'sum'
            })
            
            df_features_dia = df_test_prep.drop_duplicates(subset=['fecha_promesa'], keep='first').copy()
            
            df_dia_test = df_dia_agg.merge(
                df_features_dia.drop(columns=['orden', 'hora_dia'], errors='ignore'),
                on='fecha_promesa',
                how='left'
            )
            
            print(f"      📊 Features preservados: {len(df_dia_test.columns)} columnas")
            
            try:
                X_test, feats = sistema_temp.preparar_features(
                    df_dia_test, 
                    ['dia_semana', 'mes', 'festivo_nacional']
                )
                
                print(f"      📋 Features generados: {len(X_test.columns)}")
                
                # PREDECIR
                if es_ensemble and meta_model and len(modelos_base_con_modelo) > 0:
                    print(f"      🔮 Predicción con Ensemble-Stacking ({len(modelos_base_con_modelo)} modelos)")
                    
                    predicciones_base = []
                    for modelo_info in modelos_base_con_modelo:
                        modelo = modelo_info['modelo']
                        features = modelo_info['features']
                        
                        for feat in features:
                            if feat not in X_test.columns:
                                X_test[feat] = 0
                        
                        X_modelo = X_test[features].copy()
                        for feat in features:
                            X_modelo[feat] = X_modelo[feat].astype('float64')
                        
                        pred_base = modelo.predict(X_modelo)
                        predicciones_base.append(pred_base)
                    
                    X_meta = np.column_stack(predicciones_base)
                    y_pred = meta_model.predict(X_meta)
                    y_pred = np.maximum(y_pred, 0)
                    
                else:
                    print(f"      🔮 Predicción con modelo simple")
                    
                    # Obtener features correctas
                    if hasattr(modelo_obj, 'feature_names_in_'):
                        features_requeridas = list(modelo_obj.feature_names_in_)
                    elif 'features' in resultado_modelo:
                        features_requeridas = resultado_modelo['features']
                    else:
                        features_requeridas = top_features_ref
                    
                    print(f"      📊 Features requeridas: {len(features_requeridas)}")
                    
                    features_faltantes = [f for f in features_requeridas if f not in X_test.columns]
                    
                    if len(features_faltantes) > 0:
                        print(f"      📝 Agregando {len(features_faltantes)} features faltantes...")
                        for feat in features_faltantes:
                            X_test[feat] = 0.0
                    
                    X_test_ordenado = X_test[features_requeridas].copy()
                    
                    for feat in features_requeridas:
                        X_test_ordenado[feat] = X_test_ordenado[feat].astype('float64')
                    
                    y_pred = modelo_obj.predict(X_test_ordenado)
                    y_pred = np.maximum(y_pred, 0)
                
                df_dia_test['pedidos_predichos'] = y_pred
                
                # Calcular MAPE
                mape_dia = sistema_temp.sistema_metricas.calcular_mape(
                    df_dia_test['orden'],
                    df_dia_test['pedidos_predichos']
                )
                
                print(f"      ✅ MAPE Día: {mape_dia:.2f}%")
                
                return {
                    'mape_dia': mape_dia
                }
            
            except Exception as e:
                print(f"      ❌ Error en predicción día: {e}")
                import traceback
                traceback.print_exc()
                return None
    
    def mostrar_resumen_referencias(self):
        """
        Muestra resumen de tiendas de referencia identificadas
        """
        print(f"\n{'='*70}")
        print("TIENDAS DE REFERENCIA IDENTIFICADAS")
        print(f"{'='*70}")
        
        if not self.referencias:
            print("   No se identificaron tiendas de referencia")
            return
        
        por_marca = {}
        for (marca, ciudad), info in self.referencias.items():
            if marca not in por_marca:
                por_marca[marca] = []
            por_marca[marca].append((ciudad, info))
        
        for marca, ciudades in sorted(por_marca.items()):
            print(f"\n   {marca}:")
            for ciudad, info in sorted(ciudades):
                print(f"      {ciudad}: {info['tienda']} (MAPE: {info['mape_dia']:.2f}%, {info['n_dias']} días)")

# ============================================================
# URLs DE GOOGLE SHEETS
# ============================================================
URL_PARAMETROS = 'https://docs.google.com/spreadsheets/d/' + __import__('os').environ['PLAN_HOJA_C'] + '/edit?gid=0#gid=0'
# ============================================================
# FUNCIÓN AUXILIAR: CARGAR DATOS COMPLETOS
# ============================================================

# ============================================================
# NORMALIZACIÓN DE dia_semana (con o sin tilde, español o inglés)
# ============================================================
# Forma canónica SIN tilde: lunes, martes, miercoles, jueves, viernes, sabado, domingo.
# Así 'Miércoles', 'miercoles', 'MIÉRCOLES' y 'Wednesday' son el mismo día en
# los multiplicadores, los días similares y la distribución horaria.
DIAS_SEMANA_CANONICOS = ['lunes', 'martes', 'miercoles', 'jueves', 'viernes', 'sabado', 'domingo']
_MAPEO_DIA_INGLES = {'monday': 'lunes', 'tuesday': 'martes', 'wednesday': 'miercoles',
                     'thursday': 'jueves', 'friday': 'viernes', 'saturday': 'sabado',
                     'sunday': 'domingo'}


def _normalizar_dia_semana(valor):
    """Un valor de día de semana → forma canónica sin tilde (o '' si viene vacío)."""
    import unicodedata
    if valor is None or (isinstance(valor, float) and np.isnan(valor)):
        return ''
    v = unicodedata.normalize('NFKD', str(valor))
    v = ''.join(c for c in v if not unicodedata.combining(c)).lower().strip()
    if v in ('', 'nan', 'none', 'nat'):
        return ''
    return _MAPEO_DIA_INGLES.get(v, v)


def _normalizar_dia_semana_serie(serie):
    """Versión vectorizada de _normalizar_dia_semana para una columna."""
    return serie.map(_normalizar_dia_semana)


def _dia_semana_de_fecha(fecha):
    """Timestamp → día de semana canónico ('lunes'… 'domingo')."""
    return DIAS_SEMANA_CANONICOS[pd.Timestamp(fecha).dayofweek]


# ============================================================
# VARIABLE CYBER (días de campaña Cyber: ventas muy por encima de lo normal)
# ============================================================
COLUMNA_CYBER = 'cyber'        # texto normalizado: 'si' / 'no'
COLUMNA_ES_CYBER = 'es_cyber'  # entero: 1 / 0
_VALORES_CYBER_SI = {'si', 'sí', 's', 'yes', 'y', 'true', '1', 'x', 'cyber'}


def _normalizar_cyber(df):
    """
    Deja en df las columnas 'cyber' ('si'/'no') y 'es_cyber' (1/0) a partir de
    cualquier columna de origen llamada Cyber/cyber/CYBER/es_cyber.
    Si la fuente no trae la columna (p. ej. la hoja automática), todo es 'no'.
    Nunca inventa días Cyber.
    """
    df = df.copy()
    col_origen = None
    for c in df.columns:
        if str(c).strip().lower() in ('cyber', 'es_cyber', 'dia_cyber', 'es cyber'):
            col_origen = c
            break

    if col_origen is None:
        df[COLUMNA_CYBER] = 'no'
        df[COLUMNA_ES_CYBER] = 0
        return df

    valores = df[col_origen].fillna('').astype(str).str.strip().str.lower()
    es_cyber = valores.isin(_VALORES_CYBER_SI).astype(int)

    if col_origen != COLUMNA_CYBER:
        df = df.drop(columns=[col_origen])
    df[COLUMNA_CYBER] = np.where(es_cyber == 1, 'si', 'no')
    df[COLUMNA_ES_CYBER] = es_cyber
    return df


# ============================================================
# BLACK FRIDAY / BLACK WEEK (19/11/2026, Wan)
# La Black week no cae en las mismas fechas cada año: se alinea por el día del
# Black Friday. Cada día de la Black week se mide por su distancia al Black
# Friday (−4 = lunes de la semana del Black Friday 2026, 0 = Black Friday, +2…).
# Así el Black Friday 2026 (27/11) toma el factor del Black Friday 2025 (29/11),
# el día previo toma el del día previo, etc. El resto de los Cyber (abril, julio,
# noviembre) se miden aparte y NO se mezclan con la Black week.
# ============================================================
# Día real del Black Friday de cada año (agregar aquí cada año nuevo).
# Si un año no está, se usa la regla: viernes siguiente al 4.º jueves de noviembre.
FECHAS_BLACK_FRIDAY = {
    2025: '2025-11-29',   # Wan: el pico de 2025 fue el sábado 29/11 (Tottus: 304 pedidos, el mayor de la semana)
    2026: '2026-11-27',
}


def _black_friday_de(anio):
    """Fecha (Timestamp) del Black Friday del año."""
    if anio in FECHAS_BLACK_FRIDAY:
        return pd.Timestamp(FECHAS_BLACK_FRIDAY[anio]).normalize()
    d = pd.Timestamp(year=anio, month=11, day=1)
    primer_jueves = d + pd.Timedelta(days=(3 - d.dayofweek) % 7)
    return (primer_jueves + pd.Timedelta(weeks=3) + pd.Timedelta(days=1)).normalize()


def _dias_black_week(anio, fechas_cyber=None):
    """
    Días de la Black week del año: lunes a domingo de la semana del Black Friday,
    más los días Cyber pegados antes o después (p. ej. el Cyber Monday 01/12/2025).
    """
    bf = _black_friday_de(anio)
    lunes = bf - pd.Timedelta(days=bf.dayofweek)
    dias = {lunes + pd.Timedelta(days=i) for i in range(7)}
    cy = {pd.Timestamp(f).normalize() for f in (fechas_cyber or [])}
    f = lunes - pd.Timedelta(days=1)
    while f in cy:
        dias.add(f); f -= pd.Timedelta(days=1)
    f = lunes + pd.Timedelta(days=7)
    while f in cy:
        dias.add(f); f += pd.Timedelta(days=1)
    return dias


def _offset_black(fecha, fechas_cyber=None):
    """Distancia en días al Black Friday si la fecha es de la Black week; si no, None."""
    f = pd.Timestamp(fecha).normalize()
    for anio in (f.year, f.year - 1):   # el Cyber Monday puede caer en diciembre
        if f in _dias_black_week(anio, fechas_cyber):
            return int((f - _black_friday_de(anio)).days)
    return None


def _mask_sin_cyber(df):
    """Máscara booleana: True en las filas que NO son día Cyber (o si no hay columna)."""
    if df is None or len(df) == 0:
        return pd.Series([], dtype=bool)
    if COLUMNA_ES_CYBER in df.columns:
        return pd.to_numeric(df[COLUMNA_ES_CYBER], errors='coerce').fillna(0).astype(int) != 1
    if COLUMNA_CYBER in df.columns:
        return df[COLUMNA_CYBER].fillna('no').astype(str).str.strip().str.lower() != 'si'
    return pd.Series([True] * len(df), index=df.index)


def _es_fila_cyber(row):
    """True si una fila (Series o dict) está marcada como día Cyber."""
    try:
        claves = row.index if hasattr(row, 'index') else row
        if COLUMNA_ES_CYBER in claves:
            v = row[COLUMNA_ES_CYBER]
            if pd.notna(v):
                return int(float(v)) == 1
        if COLUMNA_CYBER in claves:
            return str(row[COLUMNA_CYBER]).strip().lower() == 'si'
    except Exception:
        pass
    return False


def _agg_contexto_col(col):
    """
    Cómo colapsar una columna de contexto al unir varias tiendas por fecha:
    es_cyber → 'max' (si alguna tienda marcó Cyber ese día, el día es Cyber);
    el resto → 'first' (festivos, día de semana, tipo de pago: iguales para todas).
    """
    return 'max' if col == COLUMNA_ES_CYBER else 'first'


def _normalizar_df_pedidos(df, etiqueta='hoja principal'):
    """
    Limpieza y tipado común a TODAS las fuentes de pedidos (hoja automática y
    hojas manuales).

    IMPORTANTE: no inventa filas. Un día que no está en la fuente simplemente
    no existe; nunca se convierte en un cero.
    """
    df = df.copy()

    # --- Variable Cyber (solo la traen algunas hojas, p. ej. 'Pedidos tottus') ---
    df = _normalizar_cyber(df)
    n_cyber = int(df[COLUMNA_ES_CYBER].sum())
    if n_cyber > 0:
        print(f"   🛒 [{etiqueta}] Columna Cyber detectada: {n_cyber:,} registros en días Cyber")

    # --- Fecha (puede venir dd/mm/yyyy o yyyy-mm-dd según la hoja) ---
    fechas = pd.to_datetime(df['fecha_promesa'], dayfirst=True, errors='coerce')
    if fechas.isna().any():
        reintento = pd.to_datetime(df.loc[fechas.isna(), 'fecha_promesa'],
                                   dayfirst=False, errors='coerce')
        fechas.loc[fechas.isna()] = reintento
    df['fecha_promesa'] = fechas

    # --- Columnas numéricas ---
    cols_num = ['hora_dia', 'orden', 'mes', 'dias_distancia_pago',
                'dias_distancia_festivo_nacional', 'dias_distancia_festivoaqp',
                'dias_distancia_festivocusco']

    for col in cols_num:
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors='coerce').fillna(0)

    # --- Columnas categóricas ---
    for col in ['dia_pago', 'festivo_nacional', 'festivo_aqp', 'festivo_cusco']:
        if col in df.columns:
            df[col] = df[col].fillna('ninguno').astype(str).str.lower().str.strip()

    if 'dia_semana' in df.columns:
        df['dia_semana'] = _normalizar_dia_semana_serie(df['dia_semana'])

    # --- Columna ventana_id ---
    ventanas = {
        1: list(range(0, 4)),    # 00–03 Madrugada
        2: list(range(4, 8)),    # 04–07 Madrugada tardía
        3: list(range(8, 12)),   # 08–11 Mañana
        4: list(range(12, 16)),  # 12–15 Almuerzo
        5: list(range(16, 18)),  # 16–17 Tarde
        6: list(range(18, 22)),  # 18–21 Cena
        7: list(range(22, 24))   # 22–23 Noche
    }

    hora_a_ventana = {}
    for ventana_id, horas in ventanas.items():
        for hora in horas:
            hora_a_ventana[hora] = ventana_id

    if 'hora_dia' in df.columns:
        df['ventana_id'] = df['hora_dia'].map(hora_a_ventana)
        n_con_ventana = df['ventana_id'].notna().sum()
        print(f"   ✅ [{etiqueta}] ventana_id creada ({n_con_ventana:,} registros con ventana)")
    else:
        print(f"   ⚠️ [{etiqueta}] Columna hora_dia no encontrada")

    return df


def _construir_csv_url(sheet_url, nombre_hoja=None):
    """URL de export CSV: por gid (si viene en la URL) o por NOMBRE de hoja."""
    import re
    import time
    from urllib.parse import quote

    if 'docs.google.com' not in sheet_url:
        return sheet_url

    match = re.search(r'/d/([a-zA-Z0-9-_]+)', sheet_url)
    if not match:
        return sheet_url
    sheet_id = match.group(1)

    if nombre_hoja:
        ts = int(time.time())  # anti-cache: la hoja manual cambia cada semana
        return (f'https://docs.google.com/spreadsheets/d/{sheet_id}/gviz/tq'
                f'?tqx=out:csv&sheet={quote(nombre_hoja)}&t={ts}')

    gid_match = re.search(r'[#&]gid=([0-9]+)', sheet_url)
    gid = gid_match.group(1) if gid_match else '0'
    return f'https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=csv&gid={gid}'


def cargar_hoja_manual(sheet_url, nombre_hoja):
    """
    Carga una hoja MANUAL del mismo libro (se llena a mano, no se actualiza sola).

    Reglas de esta fuente:
      - Se lee por NOMBRE de hoja, con anti-cache.
      - Se descartan filas sin fecha válida o con Marca/Tienda basura (#N/A, vacío).
      - NO se rellenan los días faltantes: si la hoja está atrasada, el último
        dato cargado se trata como el más reciente, nunca como cero pedidos.
    """
    print(f"\n   📝 Cargando fuente manual: '{nombre_hoja}'...")

    csv_url = _construir_csv_url(sheet_url, nombre_hoja=nombre_hoja)
    df = leer_csv_con_ssl_fallback(csv_url)

    if df is None or len(df) == 0:
        print(f"   ⚠️ '{nombre_hoja}': sin registros")
        return None

    if 'fecha_promesa' not in df.columns:
        print(f"   ❌ '{nombre_hoja}': no tiene columna 'fecha_promesa' → se omite")
        return None

    df = _normalizar_df_pedidos(df, etiqueta=nombre_hoja)

    filas_brutas = len(df)

    # La hoja se llena a mano: descartar filas incompletas (#N/A, vacíos)
    df = df[df['fecha_promesa'].notna()].copy()

    # ojo: pandas convierte '#N/A' a nulo al leer el CSV, así que hay que
    # cubrir el texto crudo Y el nulo (según la versión de pandas el nulo
    # se convierte a 'nan' o a '<na>' al pasar a texto)
    basura = ['', 'nan', 'none', 'nat', '<na>', '#n/a', 'n/a', '#ref!', '#value!']
    for col in ['Marca', 'Tienda']:
        if col in df.columns:
            _valores = df[col].fillna('').astype(str).str.strip().str.lower()
            df = df[~_valores.isin(basura)].copy()

    descartadas = filas_brutas - len(df)
    if descartadas > 0:
        print(f"   🧹 '{nombre_hoja}': {descartadas:,} filas descartadas "
              f"(sin fecha válida o sin Marca/Tienda)")

    if len(df) == 0:
        print(f"   ⚠️ '{nombre_hoja}': no quedaron filas válidas")
        return None

    df['fuente'] = 'manual'
    df['hoja_origen'] = nombre_hoja

    f_min = df['fecha_promesa'].min()
    f_max = df['fecha_promesa'].max()
    atraso = (pd.Timestamp(datetime.now().date()) - f_max).days
    tiendas = df['Tienda'].nunique() if 'Tienda' in df.columns else 0

    print(f"   ✅ '{nombre_hoja}': {len(df):,} registros | {tiendas} tiendas | "
          f"{f_min.strftime('%Y-%m-%d')} a {f_max.strftime('%Y-%m-%d')} "
          f"(atraso: {max(atraso, 0)} día(s))")

    return df


def _clave_tienda_historia(marca, tienda):
    """(MARCA, TIENDA) normalizadas para HISTORIA_DESDE_POR_TIENDA: mayúsculas,
    sin tildes, sin la marca repetida al inicio de la tienda ('Tottus Lima Centro')."""
    import unicodedata

    def _norm(s):
        s = unicodedata.normalize('NFKD', str(s if s is not None else ''))
        s = ''.join(c for c in s if not unicodedata.combining(c))
        return ' '.join(s.upper().split())

    m, t = _norm(marca), _norm(tienda)
    if m and t.startswith(m + ' '):
        t = t[len(m) + 1:]
    return m, t


def aplicar_historia_desde_por_tienda(df, config=None):
    """
    Descarta la historia ANTERIOR a la fecha configurada para las tiendas de
    config.HISTORIA_DESDE_POR_TIENDA (tiendas que cambiaron su horario de
    atención). Se aplica una sola vez, al cargar los datos, así todo lo que
    viene después (días similares, fallback, ML, MAPE, predicciones) mira
    solo el período con el horario vigente. Las demás tiendas no se tocan.
    """
    reglas = getattr(config, 'HISTORIA_DESDE_POR_TIENDA', None) if config is not None else None
    if not reglas or df is None or len(df) == 0:
        return df
    if 'Marca' not in df.columns or 'Tienda' not in df.columns or 'fecha_promesa' not in df.columns:
        print("   ⚠️ HISTORIA_DESDE_POR_TIENDA: faltan columnas Marca/Tienda/fecha_promesa → no se aplica")
        return df

    reglas_norm = {}
    for (marca, tienda), desde in reglas.items():
        reglas_norm[_clave_tienda_historia(marca, tienda)] = pd.Timestamp(desde)

    claves = [_clave_tienda_historia(m, t) for m, t in zip(df['Marca'], df['Tienda'])]
    desde_fila = pd.Series([reglas_norm.get(k, pd.NaT) for k in claves], index=df.index)
    mask_fuera = desde_fila.notna() & (df['fecha_promesa'] < desde_fila)

    if mask_fuera.any():
        fuera = mask_fuera.values
        for (m, t), desde in reglas_norm.items():
            n = sum(1 for k, f in zip(claves, fuera) if f and k == (m, t))
            if n:
                print(f"   ✂️ {m} {t}: {n:,} registros anteriores al {desde.strftime('%Y-%m-%d')} "
                      f"descartados (cambio de horario)")
        df = df[~mask_fuera].copy()
    else:
        for (m, t), desde in reglas_norm.items():
            if (m, t) not in set(claves):
                print(f"   ⚠️ HISTORIA_DESDE_POR_TIENDA: no hay filas de {m} {t} en los datos "
                      f"(¿nombre distinto en la hoja?)")
    return df


def cargar_datos_completos(sheet_url, config=None):
    """
    Carga todos los datos desde Google Sheets UNA SOLA VEZ con manejo robusto SSL.

    Fuentes:
      - Hoja automática (SHEET_URL)                      → fuente = 'auto'
      - Hojas manuales de config.HOJAS_MANUALES          → fuente = 'manual'
        (p. ej. 'Pedidos tottus', que se llena a mano cada semana)
    """
    print("Cargando datos completos...")

    csv_url = _construir_csv_url(sheet_url)

    df = leer_csv_con_ssl_fallback(csv_url)
    df = _normalizar_df_pedidos(df, etiqueta='hoja principal')
    df['fuente'] = 'auto'
    df['hoja_origen'] = 'principal'

    print(f"✅ {len(df):,} registros cargados (fuente automática)")

    # ============================================================
    # FUENTES MANUALES
    # ============================================================
    if config is not None and getattr(config, 'INCLUIR_FUENTES_MANUALES', False):
        for nombre_hoja in getattr(config, 'HOJAS_MANUALES', []):
            try:
                df_manual = cargar_hoja_manual(sheet_url, nombre_hoja)
            except Exception as e:
                print(f"   ❌ Error cargando '{nombre_hoja}': {e}")
                print(f"      → Se continúa solo con las fuentes ya cargadas")
                continue

            if df_manual is None or len(df_manual) == 0:
                continue

            # Evitar doble conteo si esa Marca ya viniera en la hoja principal
            if 'Marca' in df_manual.columns and 'Marca' in df.columns:
                marcas_manual = set(df_manual['Marca'].astype(str).str.strip().str.upper().unique())
                mask_dup = df['Marca'].astype(str).str.strip().str.upper().isin(marcas_manual)
                if mask_dup.any():
                    print(f"   ⚠️ {int(mask_dup.sum()):,} filas de {sorted(marcas_manual)} ya venían "
                          f"en la hoja principal → se descartan y manda '{nombre_hoja}'")
                    df = df[~mask_dup].copy()

            # Alinear columnas antes de unir
            for col in df.columns:
                if col not in df_manual.columns:
                    df_manual[col] = np.nan
            for col in df_manual.columns:
                if col not in df.columns:
                    df[col] = np.nan

            df = pd.concat([df, df_manual[df.columns]], ignore_index=True)
            print(f"   ✅ '{nombre_hoja}' integrada → total {len(df):,} registros")

    # Tiendas que cambiaron de horario: solo la historia con el horario vigente
    df = aplicar_historia_desde_por_tienda(df, config)

    df = df.sort_values('fecha_promesa').reset_index(drop=True)

    # Cyber: las fuentes sin la columna quedan en 'no' (nunca NaN)
    if COLUMNA_CYBER in df.columns:
        df[COLUMNA_CYBER] = df[COLUMNA_CYBER].fillna('no')
    else:
        df[COLUMNA_CYBER] = 'no'
    if COLUMNA_ES_CYBER in df.columns:
        df[COLUMNA_ES_CYBER] = pd.to_numeric(df[COLUMNA_ES_CYBER], errors='coerce').fillna(0).astype(int)
    else:
        df[COLUMNA_ES_CYBER] = 0

    print(f"\n✅ TOTAL: {len(df):,} registros")
    if 'fuente' in df.columns:
        for fuente, df_f in df.groupby('fuente'):
            f_max = df_f['fecha_promesa'].max()
            f_txt = f_max.strftime('%Y-%m-%d') if pd.notna(f_max) else 'sin fecha'
            print(f"   • {fuente}: {len(df_f):,} registros (hasta {f_txt})")

    n_dias_cyber = df.loc[df[COLUMNA_ES_CYBER] == 1, 'fecha_promesa'].nunique()
    if n_dias_cyber > 0:
        tiendas_cyber = df.loc[df[COLUMNA_ES_CYBER] == 1, 'Tienda'].nunique() if 'Tienda' in df.columns else 0
        print(f"   🛒 Días Cyber en histórico: {n_dias_cyber} fecha(s) en {tiendas_cyber} tienda(s)")

    return df


def calcular_ancla_global(df_completo, config=None):
    """
    Fecha a la que se ancla el horizonte de predicción de TODAS las tiendas:
    la última fecha de la fuente automática (la que sí se actualiza sola).

    Sirve para que las tiendas de hojas manuales atrasadas (Tottus) no prediquen
    un rango de fechas corrido hacia atrás respecto del resto.
    """
    if config is not None and not getattr(config, 'ANCLAR_FUTURO_FUENTES_MANUALES', True):
        return None

    if df_completo is None or len(df_completo) == 0:
        return None

    if 'fuente' in df_completo.columns:
        df_auto = df_completo[df_completo['fuente'].astype(str).str.strip().str.lower() != 'manual']
    else:
        df_auto = df_completo

    if len(df_auto) == 0:
        return None

    ancla = df_auto['fecha_promesa'].max()
    if pd.isna(ancla):
        return None

    print(f"\n📌 Ancla del horizonte futuro (última fecha de la fuente automática): "
          f"{ancla.strftime('%Y-%m-%d')}")
    return ancla


# ============================================================
# MAIN
# ============================================================

if __name__ == "__main__":
    
    print("""
    ===============================================================
       FORECASTING V13.2: Predicciones Futuras
       - Estimación por Tienda
       - Predicciones 30 días a nivel HORA
       - Output: 2 hojas (Resumen + Predicciones)
       - LÓGICA UNIFICADA: Mismo flujo en Prueba y Producción
    ===============================================================
    """)
    
    config = ConfiguracionSistema()
    
    try:
        inicio = time.time()
        
        if config.MODO_PRUEBA:
            # ============================================================
            # MODO PRUEBA - UNA SOLA TIENDA
            # ============================================================
            print(f"\n{'='*60}")
            print("MODO PRUEBA")
            print(f"   Marca: {config.TEST_MARCA}")
            print(f"   Tienda: {config.TEST_TIENDA}")
            print(f"{'='*60}")
            
            # 🆕 CARGAR TODAS las tiendas para fallback jerárquico
            df_completo_global = cargar_datos_completos(config.SHEET_URL, config)
            ancla_global = calcular_ancla_global(df_completo_global, config)
            df_completo_global = filtrar_tiendas_validas(df_completo_global)
            
            sistema = SistemaJerarquicoV13()
            
            # Filtrar datos de ESTA tienda
            df = df_completo_global[
                (df_completo_global['Marca'].str.upper() == config.TEST_MARCA.upper()) &
                (df_completo_global['Tienda'].str.upper().str.contains(config.TEST_TIENDA.upper(), na=False))
            ].copy()
            
            if df is None or len(df) == 0:
                print("❌ No se encontraron datos para esta tienda")
            else:
                # 🆕 Configurar df_completo y df_completo_global
                sistema.df_completo = df  # Solo esta tienda
                sistema.df_completo_global = df_completo_global  # Todas las tiendas (para fallback)
                sistema.fecha_ancla_futuro = ancla_global  # 🆕 horizonte común
                sistema.detectar_contexto_desde_datos(df_completo_global)  # ✅ contexto dinámico desde toda la data

                print(f"\nDatos cargados:")
                print(f"   Esta tienda: {len(df):,} registros")
                print(f"   Todas las tiendas (fallback): {len(df_completo_global):,} registros")
                
                # Configurar contexto
                sistema.marca_actual = config.TEST_MARCA
                sistema.tienda_actual = config.TEST_TIENDA
                if 'Ciudad' in df.columns:
                    sistema.ciudad_actual = df['Ciudad'].iloc[0]
                if 'Poligono' in df.columns:
                    sistema.poligono_actual = df['Poligono'].iloc[0]
                if 'producto_marca' in df.columns:
                    sistema.producto_marca_actual = df['producto_marca'].iloc[0]
                
                # Validar schema antes de ejecutar
                sistema.detectar_contexto_desde_datos(df_completo_global)
                if not sistema.validar_schema_entrada(df, contexto=f"{config.TEST_MARCA} - {config.TEST_TIENDA}"):
                    raise ValueError("Schema de entrada inválido — revisar fuente de datos")

                # Ejecutar sistema completo
                resultados, modelos, top_features = sistema.ejecutar_sistema_completo(df)
                mejor = sistema.generar_reporte(resultados)
                
                # Generar predicciones futuras
                df_pred_hora_futuro = None
                if config.GENERAR_PREDICCIONES_FUTURAS:
                    pred_result = sistema.predecir_dias_futuros(
                        config.DIAS_FUTUROS, 
                        top_features,
                        sheet_url=config.SHEET_URL_PARAMETROS
                    )
                    if pred_result:
                        if len(pred_result) >= 1:
                            df_pred_hora_futuro = pred_result[0]
                
                # Guardar resultados
                cobertura_100_tienda = 'no'
                pedidos_pos_tienda = 0.0
                pedidos_100_tienda = None
                if 'cobertura_100' in df.columns:
                    cobertura_100_tienda = str(df['cobertura_100'].iloc[0]).strip().lower()
                if 'Pedidos_POS' in df.columns:
                    pedidos_pos_tienda = _parsear_pedidos_pos(df['Pedidos_POS'].iloc[0])
                if 'Pedidos al 100%' in df.columns:
                    vals = df['Pedidos al 100%'].dropna()
                    pedidos_100_tienda = vals.iloc[0] if len(vals) > 0 else None

                excel = sistema.guardar_resultados_simplificado(
                    resultados, 
                    df_pred_hora_futuro,
                    poligono=sistema.poligono_actual if hasattr(sistema, 'poligono_actual') else '',
                    marca=sistema.marca_actual or '',
                    tienda=sistema.tienda_actual or '',
                    cobertura_100=cobertura_100_tienda,
                    pedidos_pos=pedidos_pos_tienda,
                    pedidos_al_100=pedidos_100_tienda
                )
                
                print(f"\n✅ Excel: {excel}")
        
        else:
            # ============================================================
            # MODO PRODUCCIÓN - TODAS LAS TIENDAS
            # ============================================================
            print(f"\n{'='*60}")
            print("MODO PRODUCCIÓN")
            print(f"   Últimos {config.DIAS_ACTIVIDAD_RECIENTE} días")
            print(f"   Min días históricos: {config.MIN_DIAS_HISTORICOS}")
            print(f"   Min pedidos históricos: {config.MIN_PEDIDOS_HISTORICOS}")
            print(f"{'='*60}")
            
            # 1. 🆕 CARGAR DATOS UNA SOLA VEZ
            df_completo_global = cargar_datos_completos(config.SHEET_URL, config)
            ancla_global = calcular_ancla_global(df_completo_global, config)
            
            # 2. FILTRAR TIENDAS VÁLIDAS (excluir "ex tienda", "no aplica")
            df_completo_global = filtrar_tiendas_validas(df_completo_global)
            
            # 3. IDENTIFICAR TIENDAS ACTIVAS
            tiendas_activas, tiendas_libres, tiendas_en_poligono = identificar_unidades_activas(df_completo_global, config)
            
            if len(tiendas_activas) == 0:
                print("\n❌ No hay tiendas activas")
            else:
                print(f"\n{'='*60}")
                print(f"PROCESANDO {len(tiendas_activas)} TIENDAS")
                print(f"{'='*60}")
                
                resultados_todas = []
                
                # 4. PARA CADA TIENDA: EJECUTAR FLUJO DE MODO PRUEBA
                for idx, row in tiendas_activas.iterrows():
                    marca = row['Marca']
                    tienda = row['Tienda']
                    poligono = row.get('Poligono', 'N/A')
                    
                    print(f"\n[{len(resultados_todas)+1}/{len(tiendas_activas)}] {marca} - {tienda}")
                    
                    try:
                        # 🆕 FILTRAR datos de ESTA tienda (sin cargar de nuevo)
                        df_tienda = df_completo_global[
                            (df_completo_global['Marca'].str.upper() == marca.upper()) &
                            (df_completo_global['Tienda'].str.upper().str.contains(tienda.upper(), na=False))
                        ].copy()
                        
                        if df_tienda is None or len(df_tienda) == 0:
                            print(f"   ⚠️ Sin datos")
                            continue
                        
                        # Validar cantidad de datos
                        dias_unicos = df_tienda['fecha_promesa'].nunique()
                        pedidos_totales = len(df_tienda)
                        
                        if dias_unicos < config.MIN_DIAS_HISTORICOS:
                            print(f"   ⚠️ Insuficientes días: {dias_unicos} < {config.MIN_DIAS_HISTORICOS}")
                            continue
                        
                        if pedidos_totales < config.MIN_PEDIDOS_HISTORICOS:
                            print(f"   ⚠️ Insuficientes pedidos: {pedidos_totales} < {config.MIN_PEDIDOS_HISTORICOS}")
                            continue
                        
                        # CREAR SISTEMA
                        sistema = SistemaJerarquicoV13()
                        
                        # 🆕 Configurar df_completo y df_completo_global
                        sistema.df_completo = df_tienda  # Solo esta tienda
                        sistema.df_completo_global = df_completo_global  # Todas (para fallback)
                        sistema.fecha_ancla_futuro = ancla_global  # 🆕 horizonte común
                        sistema.detectar_contexto_desde_datos(df_completo_global)  # ✅ contexto dinámico desde toda la data

                        # Configurar contexto
                        sistema.marca_actual = marca
                        sistema.tienda_actual = tienda
                        sistema.poligono_actual = poligono
                        if 'Ciudad' in df_tienda.columns:
                            sistema.ciudad_actual = df_tienda['Ciudad'].iloc[0]
                        if 'producto_marca' in df_tienda.columns:
                            sistema.producto_marca_actual = df_tienda['producto_marca'].iloc[0]
                        
                        # Validar schema antes de ejecutar
                        sistema.detectar_contexto_desde_datos(df_completo_global)
                        if not sistema.validar_schema_entrada(df_tienda, contexto=f"{marca} - {tienda}"):
                            print(f"   ⚠️ Tienda omitida por schema inválido: {tienda}")
                            continue

                        # EJECUTAR SISTEMA COMPLETO (como modo prueba)
                        resultados, modelos, top_features = sistema.ejecutar_sistema_completo(df_tienda)
                        
                        if not resultados or len(resultados) == 0:
                            print(f"   ⚠️ Sin resultados")
                            continue
                        
                        mejor = sistema.generar_reporte(resultados)
                        
                        # GENERAR PREDICCIONES FUTURAS (como modo prueba)
                        df_pred_hora_futuro = None
                        df_pred_dia_futuro = None
                        df_pred_hora_baseline = None
                        df_pred_hora_ml = None
                        
                        if config.GENERAR_PREDICCIONES_FUTURAS:
                            pred_result = sistema.predecir_dias_futuros(
                                config.DIAS_FUTUROS,
                                top_features,
                                sheet_url=config.SHEET_URL_PARAMETROS
                            )
                            if pred_result:
                                if len(pred_result) == 4:
                                    df_pred_hora_futuro, df_pred_dia_futuro, df_pred_hora_baseline, df_pred_hora_ml = pred_result
                                elif len(pred_result) == 3:
                                    df_pred_hora_futuro, df_pred_dia_futuro, df_pred_hora_baseline = pred_result
                                else:
                                    df_pred_hora_futuro, df_pred_dia_futuro = pred_result
                        
                        # CALCULAR PROMEDIOS DE CONTEXTO
                        pedidos_por_dia = df_tienda.groupby('fecha_promesa')['orden'].sum()
                        
                        if len(pedidos_por_dia) >= 30:
                            promedio_pedidos_dia = pedidos_por_dia.tail(30).mean()
                        else:
                            promedio_pedidos_dia = pedidos_por_dia.mean()
                        
                        df_con_actividad = df_tienda[df_tienda['orden'] > 0].copy()
                        if len(df_con_actividad) > 0:
                            fecha_corte = df_tienda['fecha_promesa'].max() - pd.Timedelta(days=30)
                            df_con_actividad_reciente = df_con_actividad[df_con_actividad['fecha_promesa'] >= fecha_corte]
                            
                            if len(df_con_actividad_reciente) > 0:
                                pedidos_por_hora = df_con_actividad_reciente.groupby(['fecha_promesa', 'hora_dia'])['orden'].sum()
                                promedio_pedidos_hora = pedidos_por_hora.mean()
                            else:
                                pedidos_por_hora = df_con_actividad.groupby(['fecha_promesa', 'hora_dia'])['orden'].sum()
                                promedio_pedidos_hora = pedidos_por_hora.mean()
                        else:
                            promedio_pedidos_hora = 0

                        # Horas operativas desde detectar_horas_operativas (marca+ciudad — consistente)
                        lista_horas_op = sistema.detectar_horas_operativas()
                        horas_operativas = len(lista_horas_op)
                        hora_apertura = min(lista_horas_op) if lista_horas_op else None
                        hora_cierre   = max(lista_horas_op) if lista_horas_op else None

                        # CONSTRUIR RESULTADO
                        cobertura_100_tienda = 'no'
                        pedidos_pos_tienda = 0.0
                        if 'cobertura_100' in df_tienda.columns:
                            cobertura_100_tienda = str(df_tienda['cobertura_100'].iloc[0]).strip().lower()
                        if 'Pedidos_POS' in df_tienda.columns:
                            pedidos_pos_tienda = _parsear_pedidos_pos(df_tienda['Pedidos_POS'].iloc[0])
                        pl_tienda = df_tienda['PL'].dropna().iloc[0] if 'PL' in df_tienda.columns and len(df_tienda['PL'].dropna()) > 0 else None
                        supervisor_tienda = df_tienda['Supervisor'].dropna().iloc[0] if 'Supervisor' in df_tienda.columns and len(df_tienda['Supervisor'].dropna()) > 0 else None
                        pedidos_100_tienda = df_tienda['Pedidos al 100%'].dropna().iloc[0] if 'Pedidos al 100%' in df_tienda.columns and len(df_tienda['Pedidos al 100%'].dropna()) > 0 else None

                        # Trazabilidad de la fuente (auto vs hoja manual atrasada)
                        fuente_tienda = 'auto'
                        if 'fuente' in df_tienda.columns:
                            fuente_tienda = str(df_tienda['fuente'].iloc[0]).strip().lower()
                            if fuente_tienda == 'manual' and 'hoja_origen' in df_tienda.columns:
                                fuente_tienda = f"manual: {df_tienda['hoja_origen'].iloc[0]}"
                        _ult_fecha = df_tienda['fecha_promesa'].max()
                        if pd.notna(_ult_fecha):
                            ultima_fecha_tienda = _ult_fecha.strftime('%Y-%m-%d')
                            desfase_dias_tienda = (pd.Timestamp(datetime.now().date()) - _ult_fecha).days
                        else:
                            ultima_fecha_tienda = None
                            desfase_dias_tienda = None

                        resultado = {
                            'tipo': 'tienda',
                            'marca': marca,
                            'tienda': tienda,
                            'poligono': poligono,
                            'pl': pl_tienda,
                            'supervisor': supervisor_tienda,
                            'pedidos_al_100': pedidos_100_tienda,
                            'ciudad': sistema.ciudad_actual if hasattr(sistema, 'ciudad_actual') else None,
                            'n_registros': len(df_tienda),
                            'n_dias': dias_unicos,
                            'fuente_datos': fuente_tienda,
                            'ultima_fecha_dato': ultima_fecha_tienda,
                            'desfase_dias': desfase_dias_tienda,
                            'mejor_modelo': mejor['nombre'],
                            'mape_dia': mejor['mape_dia'],
                            'mape_ventana': mejor.get('mape_ventana'),
                            'mape_rush': mejor.get('mape_rush'),
                            'mape_bottom': mejor.get('mape_bottom'),
                            'mape_hora': mejor.get('mape_hora'),
                            'r2': mejor.get('r2_test'),
                            'promedio_pedidos_dia': round(promedio_pedidos_dia, 2),
                            'promedio_pedidos_hora': round(promedio_pedidos_hora, 2),
                            'horas_operativas': horas_operativas,
                            'hora_apertura': hora_apertura,
                            'hora_cierre': hora_cierre,
                            'cobertura_100': cobertura_100_tienda,
                            'pedidos_pos': pedidos_pos_tienda,
                            'df_pred_hora_futuro': df_pred_hora_futuro,
                            'df_pred_dia_futuro': df_pred_dia_futuro,
                            'df_pred_hora_baseline': df_pred_hora_baseline,
                            'df_pred_hora_ml': df_pred_hora_ml,
                            'resultados': resultados,
                            'sistema': sistema
                        }

                        # Info de festivos aplicados (disponible tras predecir_dias_futuros)
                        _info_fest = getattr(sistema, '_info_festivos_aplicados', None) or {}
                        resultado['festivos_nivel']         = _info_fest.get('nivel', 'Sin datos')
                        resultado['festivos_futuros_total'] = _info_fest.get('festivos_futuros_total', 0)
                        resultado['festivos_con_mult']      = _info_fest.get('festivos_futuros_con_mult', 0)
                        resultado['festivos_sin_mult']      = _info_fest.get('festivos_futuros_sin_mult', 0)
                        resultado['mult_debug_por_dia']     = getattr(sistema, '_mult_debug_por_dia', {})
                        _info_cyber = getattr(sistema, '_info_cyber_aplicado', None) or {}
                        resultado['cyber_nivel']            = _info_cyber.get('nivel', 'Sin datos')
                        resultado['cyber_mult']             = _info_cyber.get('multiplicador', None)
                        resultado['cyber_eventos_hist']     = _info_cyber.get('n_eventos_hist', 0)
                        resultado['cyber_dias_horizonte']   = _info_cyber.get('dias_horizonte', 0)
                        resultado['cyber_dias_con_mult']    = _info_cyber.get('dias_con_mult', 0)
                        
                        resultados_todas.append(resultado)
                        print(f"   ✅ MAPE: {mejor['mape_dia']:.2f}%")
                        
                    except Exception as e:
                        print(f"   ❌ ERROR: {e}")
                        import traceback
                        traceback.print_exc()
                        continue
                
                # 5. GENERAR REPORTE CONSOLIDADO
                if len(resultados_todas) > 0:
                    print(f"\n{'='*60}")
                    print("GENERANDO REPORTE CONSOLIDADO")
                    print(f"{'='*60}")
                    
                    # Construir path con validación multiplataforma
                    timestamp = datetime.now().strftime("%Y%m%d_%H%M")
                    filename = f'Consolidado_V13.3_{timestamp}.xlsx'
                    
                    try:
                        # Intentar obtener directorio del script
                        directorio_base = obtener_directorio_script()
                        excel_path = os.path.join(directorio_base, filename)
                        
                        # Validar permisos de escritura
                        if not os.access(directorio_base, os.W_OK):
                            print(f"⚠️ Sin permisos en {directorio_base}, usando directorio alternativo...")
                            directorio_base = str(Path.home() / "forecast_output")
                            os.makedirs(directorio_base, exist_ok=True)
                            excel_path = os.path.join(directorio_base, filename)
                        
                        print(f"📁 Guardando en: {excel_path}")
                        generar_reporte_consolidado_v2(resultados_todas, excel_path, config)
                        
                    except Exception as e:
                        print(f"❌ Error al guardar en ruta principal: {e}")
                        print(f"🔄 Intentando ruta alternativa...")
                        
                        # Fallback: usar directorio temporal
                        import tempfile
                        directorio_temp = tempfile.gettempdir()
                        excel_path = os.path.join(directorio_temp, filename)
                        print(f"📁 Guardando en temporal: {excel_path}")
                        generar_reporte_consolidado_v2(resultados_todas, excel_path, config)
                    
                    # ESTADÍSTICAS FINALES
                    mapes = [r['mape_dia'] for r in resultados_todas]
                    print(f"\n📊 ESTADÍSTICAS:")
                    print(f"   Tiendas procesadas: {len(resultados_todas)}")
                    print(f"   MAPE Día - Mediana: {np.median(mapes):.2f}%")
                    print(f"   MAPE Día - Promedio: {np.mean(mapes):.2f}%")
                    print(f"   Tiendas MAPE <10%: {sum(1 for m in mapes if m < 10)} ({sum(1 for m in mapes if m < 10)/len(mapes)*100:.1f}%)")
                    print(f"   Tiendas MAPE >30%: {sum(1 for m in mapes if m > 30)} ({sum(1 for m in mapes if m > 30)/len(mapes)*100:.1f}%)")
                else:
                    print("\n❌ No se generaron resultados")
        
        print(f"\n⏱️ Tiempo total: {(time.time()-inicio)/60:.1f} min")
        
    except Exception as e:
        print(f"\n❌ ERROR: {e}")
        import traceback
        traceback.print_exc()