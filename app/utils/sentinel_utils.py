"""
sentinel_utils.py — Sentinel-2 + Prophet ML Forecast

Changes in this version:
  - INDEX_LTV_CONFIG: per-index agronomic parameters (optimal, invert, weight, factor logic)
  - _compute_index_factor: normalises any index value to a crop-productivity factor [0.3, 1.0]
  - compute_ltv_multi: replaces compute_ltv — returns per-index breakdown + weighted composite
    · backward-compatible keys kept at top level (ndvi_factor, adjusted_yield_t_ha, …)
  - get_sat_index_full: both cache and fresh-data paths now call compute_ltv_multi
  - _parse_response returns (data, out_of_bounds_log) tuple (unchanged from previous version)

  PATCH (guest 500 fix):
  - get_sat_index_full_guest: la lecture initiale de GuestSentinelCache n'était
    pas protégée par try/except. Si la table 'guestsentinelcache' n'existe pas
    encore en base (migration non appliquée) ou en cas d'erreur DB, l'exception
    remontait telle quelle jusqu'à Flask -> 500 générique, uniquement visible
    côté guest puisque SentinelCache (mode connecté) existe déjà en base.
"""

import os, time, warnings, logging
import requests
import pandas as pd
from datetime import datetime
from dateutil.relativedelta import relativedelta
from app.utils.sar_fill_utils import fill_rows_with_sar

warnings.filterwarnings('ignore')
logger = logging.getLogger(__name__)

# SENTINEL_CLIENT_ID     = os.environ.get('SENTINEL_CLIENT_ID',     '932e6314-b550-4211-9680-02c6c1b8acf6')
# SENTINEL_CLIENT_SECRET = os.environ.get('SENTINEL_CLIENT_SECRET', 'WghCT9aY9eA9fq6a6OsBw9zeYv4FTwhv')
# TOKEN_URL = 'https://services.sentinel-hub.com/auth/realms/main/protocol/openid-connect/token'
# STATS_URL = 'https://services.sentinel-hub.com/api/v1/statistics'


SENTINEL_CLIENT_ID     = os.environ.get('SENTINEL_CLIENT_ID',     'sh-b11f7794-68d5-4af9-bc82-59142ecd29a1')
SENTINEL_CLIENT_SECRET = os.environ.get('SENTINEL_CLIENT_SECRET', 'TlVMVmjbZlo8PzyGswL5lbiPpSfLHh0K')

TOKEN_URL = 'https://identity.dataspace.copernicus.eu/auth/realms/CDSE/protocol/openid-connect/token'
STATS_URL = 'https://sh.dataspace.copernicus.eu/api/v1/statistics'

_token_cache = {'token': None, 'expires_at': 0}


def _get_token():
    now = time.time()
    if _token_cache['token'] and _token_cache['expires_at'] > now + 60:
        logger.info(
            f'[Sentinel][Token] Cache réutilisé — client_id={SENTINEL_CLIENT_ID} '
            f'expire dans {int(_token_cache["expires_at"] - now)}s'
        )
        return _token_cache['token']

    logger.info(f'[Sentinel][Token] Nouvelle demande de token — client_id={SENTINEL_CLIENT_ID}')
    resp = requests.post(TOKEN_URL, data={
        'grant_type':    'client_credentials',
        'client_id':     SENTINEL_CLIENT_ID,
        'client_secret': SENTINEL_CLIENT_SECRET,
    }, headers={'Content-Type': 'application/x-www-form-urlencoded'}, timeout=15)

    if not resp.ok:
        logger.error(f'[Sentinel][Token] Échec {resp.status_code}: {resp.text}')
    resp.raise_for_status()

    d = resp.json()
    _token_cache['token']      = d['access_token']
    _token_cache['expires_at'] = now + d.get('expires_in', 3600)
    logger.info(
        f'[Sentinel][Token] OK — token={d["access_token"][:25]}... '
        f'(len={len(d["access_token"])}, expires_in={d.get("expires_in")})'
    )
    return _token_cache['token']

    
def _compute_safe_resolution(geometry, max_dim=500, min_res=0.0001):
    """
    Calcule resx/resy pour le raster utilisé par l'API Statistics.
    max_dim=500 suffit largement pour un mean/stdDev fiable et évite
    les timeouts sur les grands polygones (bien en dessous de la limite
    dure de 2500px, qui elle sert surtout à l'image de classification).
    """
    coords = geometry.get('coordinates', [[]])[0]
    if not coords:
        return min_res, min_res

    lons = [c[0] for c in coords]
    lats = [c[1] for c in coords]
    bbox_width  = max(lons) - min(lons)
    bbox_height = max(lats) - min(lats)

    safety = 1.05
    resx = max(min_res, (bbox_width  * safety) / max_dim)
    resy = max(min_res, (bbox_height * safety) / max_dim)

    logger.info(
        f'[Sentinel] bbox={bbox_width:.6f}x{bbox_height:.6f}° → '
        f'resx={resx:.6f}, resy={resy:.6f} '
        f'(≈{int(bbox_width/resx)}x{int(bbox_height/resy)} px)'
    )
    return round(resx, 6), round(resy, 6)

# Nuages, ombres et cirrus (SCL 3, 8, 9, 10) sortent de la moyenne : sans ce
# masque, un mois partiellement nuageux faisait chuter le NDVI et passait pour
# une perte de biomasse dans le bilan carbone.
EVALSCRIPT = """//VERSION=3
function setup(){return{input:[{bands:['B02','B03','B04','B05','B08','B11','B12','SCL','dataMask']}],output:[
  {id:'ndvi',bands:1},{id:'ndmi',bands:1},{id:'ndwi',bands:1},{id:'nmdi',bands:1},
  {id:'evi',bands:1},{id:'savi',bands:1},{id:'nbr',bands:1},{id:'bsi',bands:1},
  {id:'ndre',bands:1},{id:'dataMask',bands:1}
]};}
function clamp(v,lo,hi){return Math.max(lo,Math.min(hi,v));}
function evaluatePixel(s){
  var cloud=(s.SCL===3||s.SCL===8||s.SCL===9||s.SCL===10);
  if(s.dataMask===0||cloud)return{ndvi:[0],ndmi:[0],ndwi:[0],nmdi:[0],evi:[0],savi:[0],nbr:[0],bsi:[0],ndre:[0],dataMask:[0]};
  var ndvi=(s.B08-s.B04)/(s.B08+s.B04+1e-10);
  var ndmi=(s.B08-s.B11)/(s.B08+s.B11+1e-10);
  var ndwi=(s.B03-s.B08)/(s.B03+s.B08+1e-10);
  var nmdiD=s.B08+(s.B11-s.B12); var nmdi=Math.abs(nmdiD)>1e-6?(s.B08-(s.B11-s.B12))/nmdiD:0;
  var eviD=s.B08+6*s.B04-7.5*s.B02+1; var evi=Math.abs(eviD)>1e-6?2.5*(s.B08-s.B04)/eviD:0;
  var savi=1.5*(s.B08-s.B04)/(s.B08+s.B04+0.5+1e-10);
  var nbr=(s.B08-s.B12)/(s.B08+s.B12+1e-10);
  var bsiD=(s.B11+s.B04)+(s.B08+s.B02); var bsi=Math.abs(bsiD)>1e-6?((s.B11+s.B04)-(s.B08+s.B02))/bsiD:0;
  var ndre=(s.B08-s.B05)/(s.B08+s.B05+1e-10);
  return{
    ndvi:[clamp(ndvi,-1,1)],ndmi:[clamp(ndmi,-1,1)],ndwi:[clamp(ndwi,-1,1)],nmdi:[clamp(nmdi,-1,1)],
    evi:[clamp(evi,-1,1)],savi:[clamp(savi,-1,1)],nbr:[clamp(nbr,-1,1)],bsi:[clamp(bsi,-1,1)],
    ndre:[clamp(ndre,-1,1)],dataMask:[s.dataMask]
  };
}"""  

def _call_statistics(geometry, date_from, date_to, interval='P3M', mosaicking_order=None,
                     evalscript=None, data_type='sentinel-2-l2a', data_filter=None,
                     processing=None):
    token   = _get_token()
    if data_filter is None:
        # Scène la moins nuageuse de l'intervalle ; les pixels nuageux restants
        # sont masqués par l'evalscript (SCL).
        data_filter = {
            'timeRange':       {'from': date_from, 'to': date_to},
            'maxCloudCoverage': 30,
            'mosaickingOrder': mosaicking_order or 'leastCC',
        }

    resx, resy = _compute_safe_resolution(geometry)

    payload = {
        'input': {
            'bounds': {
                'geometry': geometry,
                'properties': {'crs': 'http://www.opengis.net/def/crs/EPSG/0/4326'},
            },
            'data': [{'type': data_type, 'dataFilter': data_filter,
                      **({'processing': processing} if processing else {})}],
        },
        'aggregation': {
            'timeRange':           {'from': date_from, 'to': date_to},
            'aggregationInterval': {'of': interval},
            'resx': resx, 'resy': resy,
            'evalscript': evalscript or EVALSCRIPT,
        },
        'calculations': {'default': {}},
    }

    logger.info(
        f'[Sentinel][Statistics] token={token[:25]}... '
        f'geometry_type={geometry.get("type")} '
        f'n_points={len(geometry.get("coordinates", [[]])[0])} '
        f'resx={resx} resy={resy} from={date_from} to={date_to} interval={interval}'
    )

    last_exc = None
    for attempt in range(1, 4):  # 1 essai + 2 retries
        try:
            resp = requests.post(
                STATS_URL, json=payload,
                headers={'Authorization': f'Bearer {token}', 'Content-Type': 'application/json'},
                timeout=180,  # 3 min — les grands polygones sur 5 ans sont lents côté Copernicus
            )
            # Erreurs passagères de Copernicus (quota, surcharge) : on retente au
            # lieu de faire échouer un rapport déjà payé par un invité.
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < 3:
                logger.warning(f'[Sentinel][Statistics] {resp.status_code} tentative {attempt}/3 — retry...')
                time.sleep(3 * attempt)
                continue
            if not resp.ok:
                logger.error(f'[Sentinel][Statistics] {resp.status_code} Bad Request: {resp.text}')
            resp.raise_for_status()
            return resp.json()
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            last_exc = e
            logger.warning(f'[Sentinel][Statistics] {type(e).__name__} tentative {attempt}/3 — retry...')
    raise last_exc

def _parse_response(api_response):
    """
    Parse the Sentinel Statistics API response.

    Returns:
        (result, out_of_bounds_log)
        result           : list of row dicts  {date, idx, idx_raw, ...}
        out_of_bounds_log: list of dicts      {date, index, raw, clamped_to}
    """
    result            = []
    out_of_bounds_log = []

    for item in api_response.get('data', []):
        date = item['interval']['from'][:10]
        row  = {'date': date}

        for idx, idx_data in item.get('outputs', {}).items():
            if idx == 'dataMask':
                continue
            try:
                raw_val = float(idx_data['bands']['B0']['stats']['mean'])

                if raw_val != raw_val:  # NaN check
                    row[idx]           = None
                    row[f'{idx}_raw']  = None
                else:
                    is_oob = raw_val < -1.0 or raw_val > 1.0
                    if is_oob:
                        entry = {
                            'date':       date,
                            'index':      idx,
                            'raw':        round(raw_val, 6),
                            'clamped_to': round(max(-1.0, min(1.0, raw_val)), 6),
                        }
                        out_of_bounds_log.append(entry)
                        logger.warning(
                            f'[Sentinel] OUT_OF_BOUNDS {idx}@{date}: '
                            f'raw={raw_val:.6f} — clamped to [-1, 1]'
                        )

                    row[idx]          = round(max(-1.0, min(1.0, raw_val)), 4)
                    row[f'{idx}_raw'] = round(raw_val, 4)

            except Exception:
                row[idx]          = None
                row[f'{idx}_raw'] = None

        result.append(row)

    return result, out_of_bounds_log


# ── Tiers ────────────────────────────────────────────────────────────────────
TIERS = {
    'ndvi': [
        {'max': -0.10, 'label': 'Water / Ice',               'color': '#0284c7', 'bg': '#eff6ff'},
        {'max':  0.10, 'label': 'Barren Land',                'color': '#92400e', 'bg': '#fef3c7'},
        {'max':  0.30, 'label': 'Sparse / Stressed',          'color': '#f97316', 'bg': '#fff7ed'},
        {'max':  0.60, 'label': 'Moderate Vegetation',        'color': '#ca8a04', 'bg': '#fefce8'},
        {'max':  1.00, 'label': 'Dense / Healthy',            'color': '#15803d', 'bg': '#dcfce7'},
    ],
    'evi': [
        {'max':  0.00, 'label': 'Water / Barren',             'color': '#0284c7', 'bg': '#eff6ff'},
        {'max':  0.20, 'label': 'Dry / Stressed',             'color': '#f97316', 'bg': '#fff7ed'},
        {'max':  1.00, 'label': 'Healthy Vegetation',         'color': '#15803d', 'bg': '#dcfce7'},
    ],
    'savi': [
        {'max':  0.10, 'label': 'Non-Vegetated',              'color': '#92400e', 'bg': '#fef3c7'},
        {'max':  0.30, 'label': 'Sparse / Stressed',          'color': '#f97316', 'bg': '#fff7ed'},
        {'max':  1.00, 'label': 'Dense / Healthy',            'color': '#15803d', 'bg': '#dcfce7'},
    ],
    'ndmi': [
        {'max': -0.60, 'label': 'Bare Soil / Severe Drought', 'color': '#7f1d1d', 'bg': '#fef2f2'},
        {'max': -0.20, 'label': 'Dry / Sparse Canopy',        'color': '#dc2626', 'bg': '#fef2f2'},
        {'max':  0.00, 'label': 'Water Stress',               'color': '#f97316', 'bg': '#fff7ed'},
        {'max':  0.20, 'label': 'Initial Water Stress',       'color': '#ca8a04', 'bg': '#fefce8'},
        {'max':  0.40, 'label': 'Low Water Stress',           'color': '#16a34a', 'bg': '#f0fdf4'},
        {'max':  1.00, 'label': 'High Moisture',              'color': '#0284c7', 'bg': '#eff6ff'},
    ],
    'ndwi': [
        {'max': -0.30, 'label': 'High Water Stress',          'color': '#dc2626', 'bg': '#fef2f2'},
        {'max':  0.00, 'label': 'Moderate Drought',           'color': '#f97316', 'bg': '#fff7ed'},
        {'max':  0.30, 'label': 'Shallow / Wetland',          'color': '#16a34a', 'bg': '#f0fdf4'},
        {'max':  1.00, 'label': 'Clear Water',                'color': '#0284c7', 'bg': '#eff6ff'},
    ],
    'nmdi': [
        {'max':  0.60, 'label': 'Wet Soil',                   'color': '#0284c7', 'bg': '#eff6ff'},
        {'max':  0.70, 'label': 'Moderate Drought',           'color': '#ca8a04', 'bg': '#fefce8'},
        {'max':  1.00, 'label': 'Extremely Dry',              'color': '#dc2626', 'bg': '#fef2f2'},
    ],
    'nbr': [
        {'max': -0.10, 'label': 'Burned Area',                'color': '#7f1d1d', 'bg': '#fef2f2'},
        {'max':  0.10, 'label': 'Bare / Dry Soil',            'color': '#ca8a04', 'bg': '#fefce8'},
        {'max':  1.00, 'label': 'Healthy Vegetation',         'color': '#15803d', 'bg': '#dcfce7'},
    ],
    'bsi': [
        {'max':  0.00, 'label': 'Good Vegetation',            'color': '#15803d', 'bg': '#dcfce7'},
        {'max':  0.10, 'label': 'Sparse / Mixed',             'color': '#ca8a04', 'bg': '#fefce8'},
        {'max':  1.00, 'label': 'Bare Soil',                  'color': '#92400e', 'bg': '#fef3c7'},
    ],
}


def get_tier(index_name, value):
    if value is None:
        return {'label': 'N/A', 'color': '#9ca3af', 'bg': '#f9fafb'}
    for t in TIERS.get(index_name, TIERS['ndvi']):
        if value <= t['max']:
            return {'label': t['label'], 'color': t['color'], 'bg': t['bg']}
    last = TIERS.get(index_name, TIERS['ndvi'])[-1]
    return {'label': last['label'], 'color': last['color'], 'bg': last['bg']}


# ══════════════════════════════════════════════════════════════════════════════
# MULTI-INDEX LTV
# ══════════════════════════════════════════════════════════════════════════════

INDEX_LTV_CONFIG = {
    'ndvi': {
        'label':    'NDVI: Vegetation Health',
        'icon':     '🌱',
        'color':    '#16a34a',
        'optimal':  0.70,
        'range_lo': 0.0,
        'range_hi': 1.0,
        'invert':   False,
        'weight':   0.28,
    },
    'evi': {
        'label':    'EVI: Enhanced Vegetation',
        'icon':     '🌿',
        'color':    '#0d9488',
        'optimal':  0.50,
        'range_lo': 0.0,
        'range_hi': 1.0,
        'invert':   False,
        'weight':   0.18,
    },
    'savi': {
        'label':    'SAVI: Soil-Adj Vegetation',
        'icon':     '🌾',
        'color':    '#65a30d',
        'optimal':  0.50,
        'range_lo': 0.0,
        'range_hi': 1.0,
        'invert':   False,
        'weight':   0.14,
    },
    'ndmi': {
        'label':    'NDMI: Canopy Moisture',
        'icon':     '💧',
        'color':    '#0284c7',
        'optimal':  0.30,
        'range_lo': -1.0,
        'range_hi':  1.0,
        'invert':   False,
        'weight':   0.18,
    },
    'ndwi': {
        'label':    'NDWI: Water Content',
        'icon':     '🌊',
        'color':    '#0ea5e9',
        'optimal':  0.15,
        'range_lo': -1.0,
        'range_hi':  1.0,
        'invert':   False,
        'weight':   0.10,
    },
    'nmdi': {
        'label':    'NMDI: Drought Index',
        'icon':     '☀️',
        'color':    '#f97316',
        'optimal':  0.65,
        'range_lo':  0.0,
        'range_hi':  1.0,
        'invert':   True,
        'weight':   0.06,
    },
    'nbr': {
        'label':    'NBR: Burn Ratio',
        'icon':     '🔥',
        'color':    '#ef4444',
        'optimal':  0.40,
        'range_lo': -1.0,
        'range_hi':  1.0,
        'invert':   False,
        'weight':   0.04,
    },
    'bsi': {
        'label':    'BSI: Bare Soil Index',
        'icon':     '⛰️',
        'color':    '#92400e',
        'optimal':  0.00,
        'range_lo': -1.0,
        'range_hi':  1.0,
        'invert':   True,
        'weight':   0.02,
    },
}

assert abs(sum(c['weight'] for c in INDEX_LTV_CONFIG.values()) - 1.0) < 1e-9, \
    'INDEX_LTV_CONFIG weights must sum to 1.0'


def _compute_index_factor(idx_name: str, value) -> float:
    if value is None:
        return 0.30

    cfg      = INDEX_LTV_CONFIG.get(idx_name)
    if not cfg:
        return 0.30

    optimal  = cfg['optimal']
    range_lo = cfg['range_lo']
    invert   = cfg['invert']

    if invert:
        if optimal == 0.0:
            raw = 1.0 - abs(value)
        else:
            raw = optimal / max(abs(value), 1e-4)
    else:
        shifted_val     = value - range_lo
        shifted_optimal = optimal - range_lo
        if shifted_optimal <= 0:
            raw = 0.30
        else:
            raw = shifted_val / shifted_optimal

    return round(max(0.30, min(1.0, raw)), 4)


def _regression_calibrate(ndvi_values: list, base_yields: list,
                           hist_yield_1: float | None,
                           hist_yield_2: float | None,
                           current_ndvi: float | None) -> dict:
    import numpy as np

    xs = list(ndvi_values)
    ys = list(base_yields)

    calibrated = False
    n = len(xs)

    if hist_yield_1 is not None and n >= 8:
        anchor_ndvi_1 = float(np.mean(xs[max(0, n-8):max(1, n-4)]))
        xs.append(anchor_ndvi_1)
        ys.append(hist_yield_1)
        calibrated = True

    if hist_yield_2 is not None and n >= 4:
        anchor_ndvi_2 = float(np.mean(xs[max(0, n-4):n]))
        xs.append(anchor_ndvi_2)
        ys.append(hist_yield_2)
        calibrated = True

    xs_arr = np.array(xs, dtype=float)
    ys_arr = np.array(ys, dtype=float)

    if len(xs_arr) >= 2 and xs_arr.std() > 1e-6:
        coeffs   = np.polyfit(xs_arr, ys_arr, 1)
        slope    = float(coeffs[0])
        intercept = float(coeffs[1])
        y_hat = slope * xs_arr + intercept
        ss_res = float(np.sum((ys_arr - y_hat) ** 2))
        ss_tot = float(np.sum((ys_arr - ys_arr.mean()) ** 2))
        r2 = round(1 - ss_res / ss_tot, 4) if ss_tot > 0 else 1.0
    else:
        slope    = 0.0
        intercept = float(np.mean(ys_arr)) if len(ys_arr) else 0.0
        r2       = 0.0

    predicted = None
    if current_ndvi is not None:
        predicted = round(max(0.0, slope * current_ndvi + intercept), 3)

    return {
        'slope':           round(slope, 4),
        'intercept':       round(intercept, 4),
        'r2':              r2,
        'predicted_yield': predicted,
        'calibrated':      calibrated,
        'ndvi_points':     [round(x, 4) for x in list(ndvi_values)],
        'yield_points':    [round(y, 4) for y in list(base_yields)],
    }


def compute_ltv_multi(history_out: list, area_ha: float,
                      yield_t_per_ha: float = 1.5,
                      price_per_t: float = 500.0,
                      loan_amount: float = None,
                      hist_yield_1: float = None,
                      hist_yield_2: float = None) -> dict | None:
    if not history_out or area_ha <= 0:
        return None

    per_index      = {}
    composite_factor_sum   = 0.0
    composite_weight_sum   = 0.0

    for idx_name, cfg in INDEX_LTV_CONFIG.items():
        recent_val = None
        for row in reversed(history_out):
            v = row.get(idx_name)
            val = v.get('value') if isinstance(v, dict) else v
            if val is not None:
                recent_val = val
                break

        factor         = _compute_index_factor(idx_name, recent_val)
        adj_yield      = round(yield_t_per_ha * factor, 3)
        crop_value     = round(area_ha * adj_yield * price_per_t, 2)

        ltv_ratio = (
            round(loan_amount / crop_value * 100, 1)
            if loan_amount and crop_value > 0
            else None
        )

        base       = 3.0
        health_risk = max(0.0, (0.6 - factor) * 5.0)
        ltv_risk    = max(0.0, ((ltv_ratio or 60.0) - 60.0) * 0.05) if ltv_ratio else 0.0
        insurance   = round(base + health_risk + ltv_risk, 2)

        per_index[idx_name] = {
            'label':                    cfg['label'],
            'icon':                     cfg['icon'],
            'color':                    cfg['color'],
            'index_value':              recent_val,
            'factor':                   factor,
            'adjusted_yield_t_ha':      adj_yield,
            'estimated_crop_value_usd': crop_value,
            'ltv_ratio_pct':            ltv_ratio,
            'insurance_premium_pct':    insurance,
            'weight':                   cfg['weight'],
        }

        composite_factor_sum  += factor * cfg['weight']
        composite_weight_sum  += cfg['weight']

    comp_factor = round(composite_factor_sum / max(composite_weight_sum, 1e-9), 4)
    comp_yield  = round(yield_t_per_ha * comp_factor, 3)
    comp_crop   = round(area_ha * comp_yield * price_per_t, 2)
    comp_ltv    = (
        round(loan_amount / comp_crop * 100, 1)
        if loan_amount and comp_crop > 0
        else None
    )
    comp_health_risk = max(0.0, (0.6 - comp_factor) * 5.0)
    comp_ltv_risk    = max(0.0, ((comp_ltv or 60.0) - 60.0) * 0.05) if comp_ltv else 0.0
    comp_insurance   = round(3.0 + comp_health_risk + comp_ltv_risk, 2)

    regressions = {}
    for idx_name in INDEX_LTV_CONFIG:
        idx_history  = []
        yield_hist   = []
        for row in history_out:
            v = row.get(idx_name)
            val = v.get('value') if isinstance(v, dict) else v
            if val is not None:
                idx_history.append(val)
                f = _compute_index_factor(idx_name, val)
                yield_hist.append(round(yield_t_per_ha * f, 3))

        current_val = None
        for row in reversed(history_out):
            v = row.get(idx_name)
            val = v.get('value') if isinstance(v, dict) else v
            if val is not None:
                current_val = val
                break

        regressions[idx_name] = _regression_calibrate(
            idx_history, yield_hist,
            hist_yield_1, hist_yield_2,
            current_val,
        )

    ndvi_entry = per_index.get('ndvi', {})

    return {
        'indices':   per_index,
        'composite': {
            'factor':                   comp_factor,
            'adjusted_yield_t_ha':      comp_yield,
            'estimated_crop_value_usd': comp_crop,
            'ltv_ratio_pct':            comp_ltv,
            'insurance_premium_pct':    comp_insurance,
        },
        'regression':       regressions,
        'area_ha':          round(area_ha, 2),
        'yield_t_per_ha':   yield_t_per_ha,
        'price_per_t':      price_per_t,
        'loan_amount_usd':  loan_amount,
        'hist_yield_1':     hist_yield_1,
        'hist_yield_2':     hist_yield_2,
        'ndvi_factor':                  ndvi_entry.get('factor'),
        'adjusted_yield_t_ha':          ndvi_entry.get('adjusted_yield_t_ha'),
        'estimated_crop_value_usd':     ndvi_entry.get('estimated_crop_value_usd'),
        'ltv_ratio_pct':                ndvi_entry.get('ltv_ratio_pct'),
        'insurance_premium_pct':        ndvi_entry.get('insurance_premium_pct'),
    }


def compute_ltv(ndvi_mean, area_ha, yield_t_per_ha=1.5,
                price_per_t=500, loan_amount=None):
    synthetic_history = [{'ndvi': ndvi_mean}]
    result = compute_ltv_multi(
        synthetic_history, area_ha,
        yield_t_per_ha=yield_t_per_ha,
        price_per_t=price_per_t,
        loan_amount=loan_amount,
    )
    if result is None:
        return None
    return {
        'area_ha':                  result['area_ha'],
        'ndvi_factor':              result['ndvi_factor'],
        'adjusted_yield_t_ha':      result['adjusted_yield_t_ha'],
        'estimated_crop_value_usd': result['estimated_crop_value_usd'],
        'loan_amount_usd':          loan_amount,
        'ltv_ratio_pct':            result['ltv_ratio_pct'],
        'insurance_premium_pct':    result['insurance_premium_pct'],
    }


# ── Forecast ─────────────────────────────────────────────────────────────────

def _extract_rows(data, index_name):
    rows = []
    for d in data:
        raw = d.get(index_name)
        if raw is None:
            continue
        val = raw.get('value') if isinstance(raw, dict) else raw
        if val is not None:
            rows.append((d['date'], float(val)))
    return rows


def _seasonal_naive_forecast(df, index_name, periods=4):
    import numpy as np
    df = df.copy()
    df['quarter'] = df['ds'].dt.quarter
    q_stats       = df.groupby('quarter')['y'].agg(['mean', 'std'])
    x             = np.arange(len(df))
    slope         = float(np.polyfit(x, df['y'].values, 1)[0])
    last_date     = df['ds'].max()
    result        = []

    for i in range(1, periods + 1):
        future_date = last_date + pd.DateOffset(months=3 * i)
        q           = future_date.quarter
        row         = q_stats.loc[q] if q in q_stats.index else None
        q_mean      = float(row['mean']) if row is not None else df['y'].mean()
        q_std       = float(row['std'])  if row is not None and not pd.isna(row['std']) else df['y'].std()
        if pd.isna(q_std) or q_std < 0.005:
            q_std = max(df['y'].std(), 0.005)

        val = round(max(-1.0, min(1.0, q_mean + slope * i * 0.1)), 4)
        ci  = max(q_std * 1.28, 0.01)
        lo  = round(max(-1.0, min(1.0, val - ci)), 4)
        hi  = round(max(-1.0, min(1.0, val + ci)), 4)

        result.append({
            'date':        future_date.strftime('%Y-%m-%d'),
            'quarter':     f"{future_date.year}-Q{q}",
            'value':       val,
            'lower_80':    lo,
            'upper_80':    hi,
            'tier':        get_tier(index_name, val),
            'is_forecast': True,
        })

    logger.info(f'[SeasonalNaive] {index_name}: {len(result)} quarters → {[r["value"] for r in result]}')
    return result


def _prophet_forecast(data, index_name, periods=4):
    rows = _extract_rows(data, index_name)
    if len(rows) < 8:
        logger.warning(f'[Forecast] {index_name}: only {len(rows)} points (need ≥ 8) — skipping.')
        return []

    df = pd.DataFrame({
        'ds': pd.to_datetime([r[0] for r in rows]),
        'y':  [r[1] for r in rows],
    })

    historical_mean = df['y'].mean()
    historical_std  = max(df['y'].std(), 0.005)
    prophet_result  = []

    try:
        from prophet import Prophet

        y_min  = df['y'].min()
        y_max  = df['y'].max()
        margin = max((y_max - y_min) * 0.5, 0.05)
        cap    = min(y_max + margin,  1.0)
        floor  = max(y_min - margin, -1.0)

        df_p          = df.copy()
        df_p['cap']   = cap
        df_p['floor'] = floor

        model = Prophet(
            growth='logistic',
            yearly_seasonality=2,
            weekly_seasonality=False,
            daily_seasonality=False,
            seasonality_mode='additive',
            changepoint_prior_scale=0.005,
            seasonality_prior_scale=0.5,
            interval_width=0.80,
        )
        model.fit(df_p)

        future          = model.make_future_dataframe(periods=periods, freq='QS')
        future['cap']   = cap
        future['floor'] = floor
        forecast        = model.predict(future)
        pred            = forecast[forecast['ds'] > df['ds'].max()]

        for _, row in pred.iterrows():
            val = float(row['yhat'])
            if abs(val - historical_mean) > 3 * historical_std:
                logger.warning(
                    f'[Prophet] {index_name}: prediction {val:.4f} is '
                    f'{abs(val - historical_mean) / historical_std:.1f}σ from mean '
                    f'{historical_mean:.4f} — falling back to seasonal naive.'
                )
                prophet_result = []
                break
            val = round(max(-1.0, min(1.0, val)), 4)
            lo  = round(max(-1.0, min(1.0, float(row['yhat_lower']))), 4)
            hi  = round(max(-1.0, min(1.0, float(row['yhat_upper']))), 4)
            prophet_result.append({
                'date':        row['ds'].strftime('%Y-%m-%d'),
                'quarter':     row['ds'].strftime('%Y-Q') + str((row['ds'].month - 1) // 3 + 1),
                'value':       val,
                'lower_80':    lo,
                'upper_80':    hi,
                'tier':        get_tier(index_name, val),
                'is_forecast': True,
            })

        if prophet_result:
            logger.info(f'[Prophet] {index_name}: {len(prophet_result)} quarters → {[r["value"] for r in prophet_result]}')
            return prophet_result

    except ImportError:
        logger.warning('[Forecast] Prophet not installed — using seasonal naive.')
    except Exception as e:
        logger.error(f'[Prophet] {index_name} failed: {e}')

    return _seasonal_naive_forecast(df, index_name, periods)


def _is_forecast_empty(forecast_dict):
    if not forecast_dict:
        return True
    return all(len(v) == 0 for v in forecast_dict.values())


def _run_forecast_all(history_data, indices):
    result = {}
    for idx in indices:
        result[idx] = _prophet_forecast(history_data, idx, periods=4)
    return result


# ── LTV / geometry helpers ────────────────────────────────────────────────────

def _compute_area_ha_from_coords(coords):
    if not coords or len(coords) < 3:
        return 0.0, None
    try:
        from shapely.geometry import Polygon
        import pyproj
        from shapely.ops import transform as shapely_transform

        polygon = Polygon(coords)
        if not polygon.is_valid:
            polygon = polygon.buffer(0)
        if polygon.is_empty:
            return 0.0, None

        cx, cy = polygon.centroid.x, polygon.centroid.y
        zone = int((cx + 180) / 6) + 1
        hemi = 'north' if cy >= 0 else 'south'
        epsg = 32600 + zone if hemi == 'north' else 32700 + zone

        transformer = pyproj.Transformer.from_crs(
            pyproj.CRS('EPSG:4326'), pyproj.CRS(f'EPSG:{epsg}'), always_xy=True
        )
        projected = shapely_transform(transformer.transform, polygon)
        return round(projected.area / 10_000, 4), 'gps'
    except ImportError:
        logger.warning('[Sentinel] shapely/pyproj not installed.')
        return 0.0, None
    except Exception as e:
        logger.warning(f'[Sentinel] Area calculation failed: {e}')
        return 0.0, None


def _compute_area_ha_from_points(points):
    if not points or len(points) < 3:
        return 0.0, None
    coords = [(p.longitude, p.latitude) for p in points]
    area_ha, source = _compute_area_ha_from_coords(coords)
    if source:
        logger.info(f'[Sentinel] GPS area computed: {area_ha} ha ({len(points)} points)')
    return area_ha, source


def _build_geometry(points, geolocation=None):
    if len(points) >= 3:
        coords = [[p.longitude, p.latitude] for p in points]
        if coords[0] != coords[-1]:
            coords.append(coords[0])
        return {'type': 'Polygon', 'coordinates': [coords]}
    if geolocation:
        try:
            lat, lon = [float(x.strip()) for x in geolocation.split(',')]
            d = 0.005
            return {'type': 'Polygon', 'coordinates': [[
                [lon-d, lat-d], [lon+d, lat-d], [lon+d, lat+d],
                [lon-d, lat+d], [lon-d, lat-d],
            ]]}
        except Exception:
            pass
    return None


# ── Main entry point ──────────────────────────────────────────────────────────

async def get_sat_index_full(entity_type, entity_id,
                       loan_amount=None, yield_t_per_ha=1.5, price_per_t=500,
                       force_refresh=False,
                       hist_yield_1=None, hist_yield_2=None):
    """
    Main entry point for Sat-Index data.

    LTV is always recomputed from live GPS points (pure arithmetic, no API call)
    using the full multi-index breakdown (compute_ltv_multi).
    """
    from app.models import Farm, Forest, Point, SentinelCache
    from app import db
    import json
    from datetime import timedelta

    indices = ['ndvi', 'ndmi', 'ndwi', 'nmdi', 'evi', 'savi', 'nbr', 'bsi']

    if entity_type == 'farm':
        entity = Farm.query.filter_by(farm_id=entity_id).first()
        if not entity:
            return None, 'Farm not found'
        points   = Point.query.filter_by(owner_type='farmer', owner_id=str(entity_id)).order_by(Point.id).all()
        geometry = _build_geometry(points, entity.geolocation)
        name     = entity.name
        logger.info(f'[Sentinel] Farm {entity_id}: {len(points)} polygon points')
    else:
        entity = Forest.query.filter_by(id=entity_id).first()
        if not entity:
            return None, 'Forest not found'
        points   = Point.query.filter_by(owner_type='forest', owner_id=str(entity_id)).order_by(Point.id).all()
        geometry = _build_geometry(points)
        name     = entity.name
        logger.info(f'[Sentinel] Forest {entity_id}: {len(points)} polygon points')

    if not geometry:
        return None, 'No geometry available — add polygon points first'

    cache = SentinelCache.query.filter_by(farm_id=entity_id).first() if entity_type == 'farm' else None

    if cache and not cache.is_stale() and not force_refresh:
        history_out  = cache.get_history()
        forecast_out = cache.get_forecast()

        if _is_forecast_empty(forecast_out) and history_out:
            logger.warning(f'[SentinelCache] Empty forecast for {entity_id} — recomputing.')
            forecast_out = _run_forecast_all(history_out, indices)
            if not _is_forecast_empty(forecast_out):
                try:
                    cache.forecast_json = json.dumps(forecast_out)
                    db.session.commit()
                except Exception as e:
                    logger.error(f'[SentinelCache] Could not save recomputed forecast: {e}')
                    db.session.rollback()

        ltv_data = None
        if entity_type == 'farm':
            area_ha, _ = _compute_area_ha_from_points(points)
            if area_ha > 0:
                ltv_data = compute_ltv_multi(
                    history_out, area_ha,
                    yield_t_per_ha=yield_t_per_ha,
                    price_per_t=price_per_t,
                    loan_amount=loan_amount,
                    hist_yield_1=hist_yield_1,
                    hist_yield_2=hist_yield_2,
                )
            else:
                ltv_data = cache.get_ltv()
                
        soc_data = None
        if entity_type == 'farm' and points:
            lon_c = sum(float(p.longitude) for p in points) / len(points)
            lat_c = sum(float(p.latitude) for p in points) / len(points)
            soc_data = await _fetch_soc_soilgrids(lat_c, lon_c)

        return {
            'entity_id':        entity_id,
            'entity_type':      entity_type,
            'name':             name,
            'period':           {'from': cache.period_from, 'to': cache.period_to},
            'history':          history_out,
            'forecast':         forecast_out,
            'ltv':              ltv_data,
            'soc':              soc_data,
            'tiers_meta':       TIERS,
            'from_cache':       True,
            'cache_updated_at': cache.updated_at.isoformat() if cache.updated_at else None,
            'out_of_bounds':    [],
        }, None

    now       = datetime.utcnow()
    date_to   = now.strftime('%Y-%m-%dT23:59:59Z')
    date_from = (now - relativedelta(years=5)).strftime('%Y-%m-%dT00:00:00Z')

    try:
        raw                       = _call_statistics(geometry, date_from, date_to)
        historical, out_of_bounds = _parse_response(raw)
    except Exception as e:
        logger.error(f'[Sentinel] API call failed for {entity_id}: {e}')
        if cache:
            history_out  = cache.get_history()
            forecast_out = cache.get_forecast()
            if _is_forecast_empty(forecast_out) and history_out:
                forecast_out = _run_forecast_all(history_out, indices)
            ltv_data = None
            if entity_type == 'farm':
                area_ha, _ = _compute_area_ha_from_points(points)
                if area_ha > 0:
                    ltv_data = compute_ltv_multi(
                        history_out, area_ha,
                        yield_t_per_ha=yield_t_per_ha,
                        price_per_t=price_per_t,
                        loan_amount=loan_amount,
                        hist_yield_1=hist_yield_1,
                        hist_yield_2=hist_yield_2,
                    )
                else:
                    ltv_data = cache.get_ltv()
                    
            soc_data = None
            if entity_type == 'farm' and points:
                lon_c = sum(float(p.longitude) for p in points) / len(points)
                lat_c = sum(float(p.latitude) for p in points) / len(points)
                soc_data = await _fetch_soc_soilgrids(lat_c, lon_c)
                
            return {
                'entity_id':        entity_id,
                'entity_type':      entity_type,
                'name':             name,
                'period':           {'from': cache.period_from, 'to': cache.period_to},
                'history':          history_out,
                'forecast':         forecast_out,
                'ltv':              ltv_data,
                'soc':              soc_data,
                'tiers_meta':       TIERS,
                'from_cache':       True,
                'cache_stale':      True,
                'cache_updated_at': cache.updated_at.isoformat() if cache.updated_at else None,
                'out_of_bounds':    [],
            }, None
        return None, f'Sentinel API error: {e}'

    if not historical:
        return None, 'No satellite data for this location'

    history_out = _build_history_rows(historical, indices)

    forecast_out = _run_forecast_all(historical, indices)

    ltv_data = None
    if entity_type == 'farm':
        area_ha, _ = _compute_area_ha_from_points(points)
        if area_ha > 0:
            ltv_data = compute_ltv_multi(
                history_out, area_ha,
                yield_t_per_ha=yield_t_per_ha,
                price_per_t=price_per_t,
                loan_amount=loan_amount,
                hist_yield_1=hist_yield_1,
                hist_yield_2=hist_yield_2,
            )
    soc_data = None
    if entity_type == 'farm' and points:
        lon_c = sum(float(p.longitude) for p in points) / len(points)
        lat_c = sum(float(p.latitude) for p in points) / len(points)
        soc_data = await _fetch_soc_soilgrids(lat_c, lon_c)
    if entity_type == 'farm':
        try:
            if not cache:
                cache = SentinelCache(farm_id=entity_id)
                db.session.add(cache)
            cache.history_json  = json.dumps(history_out)
            cache.forecast_json = json.dumps(forecast_out)
            cache.ltv_json      = json.dumps(ltv_data) if ltv_data else None
            cache.period_from   = date_from[:10]
            cache.period_to     = date_to[:10]
            cache.stale_after   = now + timedelta(days=90)
            db.session.commit()
        except Exception as e:
            logger.error(f'[SentinelCache] Save error: {e}')
            db.session.rollback()

    return {
        'entity_id':     entity_id,
        'entity_type':   entity_type,
        'name':          name,
        'period':        {'from': date_from[:10], 'to': date_to[:10]},
        'history':       history_out,
        'forecast':      forecast_out,
        'ltv':           ltv_data,
        'soc':           soc_data,
        'tiers_meta':    TIERS,
        'from_cache':    False,
        'out_of_bounds': out_of_bounds,
    }, None
    
    
async def get_sat_index_full_guest(geojson, guest_phone_number,
                              loan_amount=None, yield_t_per_ha=1.5, price_per_t=500,
                              force_refresh=False,
                              hist_yield_1=None, hist_yield_2=None):
    """
    Variante guest de get_sat_index_full : geometrie fournie directement par le
    frontend (PolygonDrawer), pas de lookup Farm/Point en DB. Cache indexe par
    (guest_phone_number, polygon_hash) via GuestSentinelCache.
    """
    from app.models import GuestSentinelCache
    from app import db
    import json
    from datetime import timedelta
    from sqlalchemy.exc import SQLAlchemyError

    indices = ['ndvi', 'ndmi', 'ndwi', 'nmdi', 'evi', 'savi', 'nbr', 'bsi']

    coords = _extract_polygon_coords(geojson)
    if not coords:
        return None, 'Invalid or missing polygon geometry'

    ring = list(coords)
    if ring[0] != ring[-1]:
        ring.append(ring[0])
    geometry = {'type': 'Polygon', 'coordinates': [ring]}
    polygon_hash = _polygon_hash(coords)

    # ✅ FIX (500 en mode guest) : cette lecture n'était pas protégée. Si la
    # table 'guestsentinelcache' n'existe pas en base (migration manquante)
    # ou si la connexion DB échoue, l'exception remontait brute jusqu'à Flask
    # et produisait un 500 générique sans message exploitable. On dégrade
    # maintenant proprement : cache=None -> on retombe sur l'appel Sentinel
    # "à froid" ci-dessous, et on journalise l'erreur DB pour investigation.
    cache = None
    try:
        cache = GuestSentinelCache.query.filter_by(
            guest_phone_number=guest_phone_number, polygon_hash=polygon_hash
        ).first()
    except SQLAlchemyError as e:
        logger.error(
            f'[GuestSentinelCache] DB read failed (table missing / migration '
            f'not applied?) for phone={guest_phone_number}: {e}'
        )
        try:
            db.session.rollback()
        except Exception:
            pass
        cache = None

    def _ltv_from_area(history_out):
        area_ha, _ = _compute_area_ha_from_coords(coords)
        if area_ha > 0:
            return compute_ltv_multi(
                history_out, area_ha,
                yield_t_per_ha=yield_t_per_ha,
                price_per_t=price_per_t,
                loan_amount=loan_amount,
                hist_yield_1=hist_yield_1,
                hist_yield_2=hist_yield_2,
            )
        return None

    if cache and not cache.is_stale() and not force_refresh:
        history_out = cache.get_history()
        forecast_out = cache.get_forecast()

        if _is_forecast_empty(forecast_out) and history_out:
            forecast_out = _run_forecast_all(history_out, indices)
            if not _is_forecast_empty(forecast_out):
                try:
                    cache.forecast_json = json.dumps(forecast_out)
                    db.session.commit()
                except Exception as e:
                    logger.error(f'[GuestSentinelCache] Could not save recomputed forecast: {e}')
                    db.session.rollback()

        ltv_data = _ltv_from_area(history_out) or cache.get_ltv()

        return {
            'entity_type': 'guest',
            'name': 'Guest polygon',
            'period': {'from': cache.period_from, 'to': cache.period_to},
            'history': history_out,
            'forecast': forecast_out,
            'ltv': ltv_data,
            'tiers_meta': TIERS,
            'from_cache': True,
            'cache_updated_at': cache.updated_at.isoformat() if cache.updated_at else None,
            'out_of_bounds': [],
        }, None

    now = datetime.utcnow()
    date_to = now.strftime('%Y-%m-%dT23:59:59Z')
    date_from = (now - relativedelta(years=5)).strftime('%Y-%m-%dT00:00:00Z')

    try:
        raw = _call_statistics(geometry, date_from, date_to)
        historical, out_of_bounds = _parse_response(raw)
    except Exception as e:
        logger.error(f'[Sentinel] Guest API call failed for phone={guest_phone_number}: {e}')
        if cache:
            history_out = cache.get_history()
            forecast_out = cache.get_forecast()
            if _is_forecast_empty(forecast_out) and history_out:
                forecast_out = _run_forecast_all(history_out, indices)
            ltv_data = _ltv_from_area(history_out) or cache.get_ltv()
            return {
                'entity_type': 'guest',
                'name': 'Guest polygon',
                'period': {'from': cache.period_from, 'to': cache.period_to},
                'history': history_out,
                'forecast': forecast_out,
                'ltv': ltv_data,
                'tiers_meta': TIERS,
                'from_cache': True,
                'cache_stale': True,
                'cache_updated_at': cache.updated_at.isoformat() if cache.updated_at else None,
                'out_of_bounds': [],
            }, None
        return None, f'Sentinel API error: {e}'

    if not historical:
        return None, 'No satellite data for this location'

    history_out = _build_history_rows(historical, indices)
    forecast_out = _run_forecast_all(historical, indices)
    ltv_data = _ltv_from_area(history_out)

    # ✅ FIX : la sauvegarde était déjà protégée par try/except, mais si la
    # table n'existe pas, on log maintenant un message explicite pointant
    # vers la cause probable (migration manquante) plutôt qu'une simple trace.
    try:
        if not cache:
            cache = GuestSentinelCache(guest_phone_number=guest_phone_number, polygon_hash=polygon_hash)
            db.session.add(cache)
        cache.history_json = json.dumps(history_out)
        cache.forecast_json = json.dumps(forecast_out)
        cache.ltv_json = json.dumps(ltv_data) if ltv_data else None
        cache.period_from = date_from[:10]
        cache.period_to = date_to[:10]
        cache.stale_after = now + timedelta(days=90)
        db.session.commit()
    except SQLAlchemyError as e:
        logger.error(
            f'[GuestSentinelCache] Save error — vérifier que la table '
            f'"guestsentinelcache" existe (migration appliquée ?) : {e}'
        )
        db.session.rollback()
    except Exception as e:
        logger.info(f'[Sentinel][Guest] geometry envoyée: {geometry}')
        logger.error(f'[GuestSentinelCache] Save error: {e}')
        db.session.rollback()

    return {
        'entity_type': 'guest',
        'name': 'Guest polygon',
        'period': {'from': date_from[:10], 'to': date_to[:10]},
        'history': history_out,
        'forecast': forecast_out,
        'ltv': ltv_data,
        'tiers_meta': TIERS,
        'from_cache': False,
        'out_of_bounds': out_of_bounds,
    }, None
    
def get_weekly_trend(entity_type, entity_id, weeks=13):
    from app.models import Farm, Forest, Point
    from datetime import timedelta

    indices = ['ndvi', 'ndmi', 'ndwi', 'nmdi', 'evi', 'savi', 'nbr', 'bsi']

    if entity_type == 'farm':
        entity = Farm.query.filter_by(farm_id=entity_id).first()
        if not entity:
            return None, 'Farm not found'
        points   = Point.query.filter_by(owner_type='farmer', owner_id=str(entity_id)).order_by(Point.id).all()
        geometry = _build_geometry(points, entity.geolocation)
        name     = entity.name
    else:
        entity = Forest.query.filter_by(id=entity_id).first()
        if not entity:
            return None, 'Forest not found'
        points   = Point.query.filter_by(owner_type='forest', owner_id=str(entity_id)).order_by(Point.id).all()
        geometry = _build_geometry(points)
        name     = entity.name

    if not geometry:
        return None, 'No geometry available — add polygon points first'

    now       = datetime.utcnow()
    date_to   = now.strftime('%Y-%m-%dT23:59:59Z')
    date_from = (now - timedelta(weeks=weeks)).strftime('%Y-%m-%dT00:00:00Z')

    try:
        raw = _call_statistics(
            geometry, date_from, date_to,
            interval='P1W', mosaicking_order='leastCC',
        )
        historical, out_of_bounds = _parse_response(raw)
    except Exception as e:
        logger.error(f'[Sentinel] Weekly trend API call failed for {entity_id}: {e}')
        return None, f'Sentinel API error: {e}'

    by_date = {row['date']: row for row in historical}
    start   = datetime.strptime(date_from[:10], '%Y-%m-%d')

    full_weeks = []
    for i in range(weeks):
        week_date = (start + timedelta(weeks=i)).strftime('%Y-%m-%d')
        if week_date in by_date:
            full_weeks.append(by_date[week_date])
        else:
            empty_row = {'date': week_date}
            for idx in indices:
                empty_row[idx]          = None
                empty_row[f'{idx}_raw'] = None
            full_weeks.append(empty_row)

    history_out    = _build_history_rows(full_weeks, indices)
    weeks_with_data = sum(1 for r in full_weeks if r.get('ndvi') is not None)

    return {
        'entity_id':       entity_id,
        'entity_type':     entity_type,
        'name':            name,
        'granularity':     'weekly',
        'weeks':           weeks,
        'weeks_with_data': weeks_with_data,
        'period':          {'from': date_from[:10], 'to': date_to[:10]},
        'history':         history_out,
        'tiers_meta':      TIERS,
        'out_of_bounds':   out_of_bounds,
    }, None

GENERIC_CLASSIFICATION_EVALSCRIPT = """//VERSION=3
function setup() {
  return {
    input: ['B02','B03','B04','B05','B08','B11','B12','dataMask'],
    output: { bands: 4 }
  };
}

function clamp(v, lo, hi) { return Math.max(lo, Math.min(hi, v)); }

function evaluatePixel(s) {
  if (s.dataMask === 0) return [0, 0, 0, 0];

  var indices = {};
  indices.ndvi = (s.B08 - s.B04) / (s.B08 + s.B04 + 1e-10);
  indices.ndmi = (s.B08 - s.B11) / (s.B08 + s.B11 + 1e-10);
  indices.ndwi = (s.B03 - s.B08) / (s.B03 + s.B08 + 1e-10);
  var nmdiD = s.B08 + (s.B11 - s.B12);
  indices.nmdi = Math.abs(nmdiD) > 1e-6 ? (s.B08 - (s.B11 - s.B12)) / nmdiD : 0;
  var eviD = s.B08 + 6*s.B04 - 7.5*s.B02 + 1;
  indices.evi = Math.abs(eviD) > 1e-6 ? 2.5*(s.B08 - s.B04) / eviD : 0;
  indices.savi = 1.5*(s.B08 - s.B04) / (s.B08 + s.B04 + 0.5 + 1e-10);
  indices.nbr = (s.B08 - s.B12) / (s.B08 + s.B12 + 1e-10);
  var bsiD = (s.B11 + s.B04) + (s.B08 + s.B02);
  indices.bsi = Math.abs(bsiD) > 1e-6 ? ((s.B11 + s.B04) - (s.B08 + s.B02)) / bsiD : 0;
  indices.ndre = (s.B08 - s.B05) / (s.B08 + s.B05 + 1e-10);

  var TARGET = '__INDEX_PLACEHOLDER__';
  var THRESHOLDS = __THRESHOLDS_PLACEHOLDER__;  // [{max, r, g, b}, ...] injecté en Python

  var val = clamp(indices[TARGET], -1, 1);

  for (var i = 0; i < THRESHOLDS.length; i++) {
    if (val <= THRESHOLDS[i].max) {
      return [THRESHOLDS[i].r, THRESHOLDS[i].g, THRESHOLDS[i].b, 1];
    }
  }
  var last = THRESHOLDS[THRESHOLDS.length - 1];
  return [last.r, last.g, last.b, 1];
}
"""

CLASSIFICATION_THRESHOLDS = {
    'ndvi': [
        {'max': 0.1, 'label': 'Bare Soil / Newly Planted',      'color': '#dc1414'},
        {'max': 0.2, 'label': 'Very Sparse Vegetation',         'color': '#f28c1a'},
        {'max': 0.3, 'label': 'Sparse Vegetation',              'color': '#f2e633'},
        {'max': 0.5, 'label': 'Moderate Vegetation',            'color': '#8cbf40'},
        {'max': 1.0, 'label': 'Dense Vegetation',               'color': '#0d7319'},
    ],
    'evi': [
        {'max': 0.0, 'label': 'Bare Soil / Water',              'color': '#dc1414'},
        {'max': 0.2, 'label': 'Dry / Stressed Vegetation',      'color': '#f28c1a'},
        {'max': 0.4, 'label': 'Moderate Vegetation',            'color': '#f2e633'},
        {'max': 0.6, 'label': 'Healthy Vegetation',             'color': '#8cbf40'},
        {'max': 1.0, 'label': 'Very Healthy Vegetation',        'color': '#0d7319'},
    ],
    'savi': [
        {'max': 0.1, 'label': 'Non-Vegetated Area',             'color': '#dc1414'},
        {'max': 0.2, 'label': 'Very Sparse Vegetation',         'color': '#f28c1a'},
        {'max': 0.3, 'label': 'Sparse Vegetation',              'color': '#f2e633'},
        {'max': 0.5, 'label': 'Moderate Vegetation',            'color': '#8cbf40'},
        {'max': 1.0, 'label': 'Dense Vegetation',               'color': '#0d7319'},
    ],
    'ndmi': [
        {'max': -0.2, 'label': 'Very Dry / Non-Vegetated',      'color': '#dc1414'},
        {'max':  0.0, 'label': 'Low Moisture',                  'color': '#f28c1a'},
        {'max':  0.2, 'label': 'Moderate Moisture',             'color': '#f2e633'},
        {'max':  0.4, 'label': 'High Moisture',                 'color': '#8cbf40'},
        {'max':  1.0, 'label': 'Saturated',                     'color': '#0d7319'},
    ],
    'ndwi': [
        {'max': -0.3, 'label': 'Severe Water Stress',           'color': '#dc1414'},
        {'max':  0.0, 'label': 'Moderate Drought',              'color': '#f28c1a'},
        {'max':  0.15, 'label': 'Normal Moisture',              'color': '#f2e633'},
        {'max':  0.3, 'label': 'Wet Area',                      'color': '#8cbf40'},
        {'max':  1.0, 'label': 'Open Water',                    'color': '#0d7319'},
    ],
    'nmdi': [
        {'max': 0.6,  'label': 'Moist Soil',                    'color': '#0d7319'},
        {'max': 0.65, 'label': 'Adequate Moisture',             'color': '#8cbf40'},
        {'max': 0.7,  'label': 'Moderate Drought',              'color': '#f2e633'},
        {'max': 0.8,  'label': 'Severe Drought',                'color': '#f28c1a'},
        {'max': 1.0,  'label': 'Extreme Drought',               'color': '#dc1414'},
    ],
    'nbr': [
        {'max': -0.1, 'label': 'Burned Area',                   'color': '#dc1414'},
        {'max':  0.1, 'label': 'Bare / Dry Soil',               'color': '#f28c1a'},
        {'max':  0.3, 'label': 'Moderate Vegetation',           'color': '#f2e633'},
        {'max':  0.6, 'label': 'Healthy Vegetation',            'color': '#8cbf40'},
        {'max':  1.0, 'label': 'Very Healthy Vegetation',       'color': '#0d7319'},
    ],
    'bsi': [
        {'max': -0.3, 'label': 'Full Vegetation Cover',         'color': '#0d7319'},
        {'max':  0.0, 'label': 'Healthy Vegetation',            'color': '#8cbf40'},
        {'max':  0.1, 'label': 'Sparse Vegetation',             'color': '#f2e633'},
        {'max':  0.3, 'label': 'Partially Exposed Soil',        'color': '#f28c1a'},
        {'max':  1.0, 'label': 'Bare Soil',                     'color': '#dc1414'},
    ],
    'ndre': [
        {'max': 0.1, 'label': 'No Vegetation',                  'color': '#dc1414'},
        {'max': 0.2, 'label': 'Low Vegetation',                 'color': '#f28c1a'},
        {'max': 0.3, 'label': 'Moderate Vegetation',            'color': '#f2e633'},
        {'max': 0.4, 'label': 'High Vegetation',                'color': '#8cbf40'},
        {'max': 1.0, 'label': 'Very High Vegetation',           'color': '#0d7319'},
    ],
}

def _hex_to_rgb01(hexcolor):
    h = hexcolor.lstrip('#')
    return tuple(int(h[i:i+2], 16) / 255 for i in (0, 2, 4))


def _build_classification_evalscript(index_name):
    thresholds = CLASSIFICATION_THRESHOLDS[index_name]
    js_thresholds = '[' + ','.join(
        '{{max:{},r:{:.4f},g:{:.4f},b:{:.4f}}}'.format(
            t['max'], *_hex_to_rgb01(t['color'])
        ) for t in thresholds
    ) + ']'

    return (
        GENERIC_CLASSIFICATION_EVALSCRIPT
        .replace('__INDEX_PLACEHOLDER__', index_name)
        .replace('__THRESHOLDS_PLACEHOLDER__', js_thresholds)
    )

def _call_process_image(geometry, date_from, date_to, index_name, width=1024, height=1024):
    if index_name not in CLASSIFICATION_THRESHOLDS:
        raise ValueError(f'Index "{index_name}" is not supported for classification')

    token = _get_token()
    evalscript = _build_classification_evalscript(index_name)

    payload = {
        'input': {
            'bounds': {
                'geometry': geometry,
                'properties': {'crs': 'http://www.opengis.net/def/crs/EPSG/0/4326'}
            },
            'data': [{
                'type': 'sentinel-2-l2a',
                'dataFilter': {
                    'timeRange': {'from': date_from, 'to': date_to},
                    'maxCloudCoverage': 30,
                    'mosaickingOrder': 'leastCC',
                }
            }],
        },
        'output': {
            'width': width,
            'height': height,
            'responses': [{
                'identifier': 'default',
                'format': {'type': 'image/png'}
            }]
        },
        'evalscript': evalscript,
    }

    resp = requests.post(
        'https://sh.dataspace.copernicus.eu/api/v1/process',
        json=payload,
        headers={'Authorization': f'Bearer {token}'},
        timeout=60,
    )
    resp.raise_for_status()
    return resp.content

def _compute_class_areas(geometry, date_from, date_to, index_name, points=None, width=1024, height=1024,
                         area_km2=None, png_bytes=None):
    """Surfaces par classe. area_km2 prime sur points ; png_bytes évite l'appel
    Sentinel Hub quand l'image est déjà connue (cache)."""
    from PIL import Image
    import io
    import numpy as np

    if png_bytes is None:
        png_bytes = _call_process_image(geometry, date_from, date_to, index_name, width, height)
    img = Image.open(io.BytesIO(png_bytes)).convert('RGBA')
    arr = np.array(img)

    thresholds = CLASSIFICATION_THRESHOLDS[index_name]

    if area_km2 is not None:
        poly_area_km2 = area_km2
    elif points:
        area_ha, _ = _compute_area_ha_from_points(points)
        poly_area_km2 = area_ha / 100.0
    else:
        poly_area_km2 = 0.0

    valid_mask = arr[:, :, 3] > 0
    total_valid_px = valid_mask.sum()

    results = []
    for t in thresholds:
        color_rgb = tuple(int(t['color'].lstrip('#')[i:i+2], 16) for i in (0, 2, 4))
        match = (
            (np.abs(arr[:, :, 0].astype(int) - color_rgb[0]) < 10) &
            (np.abs(arr[:, :, 1].astype(int) - color_rgb[1]) < 10) &
            (np.abs(arr[:, :, 2].astype(int) - color_rgb[2]) < 10) &
            valid_mask
        )
        px_count = int(match.sum())
        pct = px_count / total_valid_px if total_valid_px > 0 else 0
        results.append({
            'label':    t['label'],
            'color':    t['color'],
            'area_km2': round(pct * poly_area_km2, 4),
            'pct':      round(pct * 100, 2),
        })

    return results, png_bytes

# ── Classification : carte du dernier mois, ou d'une année pour suivre l'évolution ──

CLASSIFICATION_HISTORY_YEARS = 5     # années proposées : l'année en cours et les 4 précédentes
CLASSIFICATION_SEASON_MONTHS = 3     # même saison chaque année, pour que les cartes se comparent
CLASSIFICATION_CACHE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    'output', 'classification_cache')


def classification_years(now=None):
    """Années disponibles pour l'évolution, de la plus ancienne à la plus récente."""
    year = (now or datetime.utcnow()).year
    return list(range(year - CLASSIFICATION_HISTORY_YEARS + 1, year + 1))


def classification_window(year=None, now=None):
    """Fenêtre (date_from, date_to) d'une carte de classification.

    Sans année : le dernier mois (carte « actuelle »).
    Avec une année : les CLASSIFICATION_SEASON_MONTHS derniers mois calendaires complets,
    pris dans cette année-là — la même saison chaque année, donc des cartes comparables.
    Ces fenêtres sont dans le passé : leur image ne change plus et se met en cache.
    """
    now = now or datetime.utcnow()
    if year is None:
        return (now - relativedelta(months=1)).strftime('%Y-%m-%dT00:00:00Z'), now.strftime('%Y-%m-%dT23:59:59Z')
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    end = month_start - relativedelta(years=now.year - year) - relativedelta(days=1)
    start = (end.replace(day=1) - relativedelta(months=CLASSIFICATION_SEASON_MONTHS - 1))
    return start.strftime('%Y-%m-%dT00:00:00Z'), end.strftime('%Y-%m-%dT23:59:59Z')


def get_classification(geometry, index_name, area_km2, year=None, size=1024, now=None):
    """Carte classée + surfaces par classe : réponse commune des routes ferme, forêt et invité.

    Les cartes d'une année (fenêtre passée) sont gardées sur disque, par polygone,
    indice, fenêtre et taille : un second affichage ne rappelle pas Sentinel Hub.
    """
    import base64, hashlib, json

    date_from, date_to = classification_window(year, now)
    cache_file = None
    png_bytes = None
    if year is not None:
        geo_hash = hashlib.sha1(json.dumps(geometry, sort_keys=True, default=float).encode()).hexdigest()[:16]  # Point : Decimal
        cache_file = os.path.join(CLASSIFICATION_CACHE_DIR,
                                  f'{geo_hash}_{index_name}_{date_from[:10]}_{date_to[:10]}_{size}.png')
        if os.path.exists(cache_file):
            with open(cache_file, 'rb') as f:
                png_bytes = f.read()

    from_cache = png_bytes is not None
    classes, png_bytes = _compute_class_areas(
        geometry, date_from, date_to, index_name,
        width=size, height=size, area_km2=area_km2, png_bytes=png_bytes)

    if cache_file and not from_cache:
        try:
            os.makedirs(CLASSIFICATION_CACHE_DIR, exist_ok=True)
            with open(cache_file, 'wb') as f:
                f.write(png_bytes)
        except OSError as e:
            logger.warning(f'[Classification cache] write failed: {e}')

    return {
        'index':        index_name,
        'year':         year,
        'classes':      classes,
        # Aucun pixel exploitable (nuages sur toute la saison) : la carte est vide
        'no_data':      not any(c['pct'] for c in classes),
        'image_base64': base64.b64encode(png_bytes).decode('utf-8'),
        'period':       {'from': date_from[:10], 'to': date_to[:10]},
        'from_cache':   from_cache,
    }


def _build_history_rows(historical, indices):
    """
    Convertit une liste de lignes brutes {date, idx, idx_raw, ...} (sortie de
    _parse_response) en lignes enrichies {date, idx: {value, raw, oob, tier}}.
    Factorisé pour être réutilisé par get_sat_index_full (P3M) et
    get_weekly_trend (P1W).
    """
    history_out = []
    for row in historical:
        out = {'date': row['date']}
        if row.get('sar_filled'):
            out['sar_filled'] = row['sar_filled']
        for idx in indices:
            val     = row.get(idx)
            raw_val = row.get(f'{idx}_raw')
            out[idx] = {
                'value': val,
                'raw':   raw_val,
                'oob':   raw_val is not None and (raw_val < -1.0 or raw_val > 1.0),
                'tier':  get_tier(idx, val),
            }
        history_out.append(out)
    return history_out


def get_monthly_trend(entity_type, entity_id, months=12):
    """
    Vue mensuelle (P1M), pour superposer NDVI/NDMI/etc. à la pluviométrie
    Open-Meteo (récupérée côté frontend). Grille de mois calendaires
    reconstruite comme pour get_weekly_trend, pour éviter le décalage
    visuel quand un mois n'a aucune image Sentinel-2 exploitable.
    """
    from app.models import Farm, Forest, Point

    indices = ['ndvi', 'ndmi', 'ndwi', 'nmdi', 'evi', 'savi', 'nbr', 'bsi']
    geolocation = None

    if entity_type == 'farm':
        entity = Farm.query.filter_by(farm_id=entity_id).first()
        if not entity:
            return None, 'Farm not found'
        points      = Point.query.filter_by(owner_type='farmer', owner_id=str(entity_id)).order_by(Point.id).all()
        geometry    = _build_geometry(points, entity.geolocation)
        name        = entity.name
        geolocation = entity.geolocation
    else:
        entity = Forest.query.filter_by(id=entity_id).first()
        if not entity:
            return None, 'Forest not found'
        points   = Point.query.filter_by(owner_type='forest', owner_id=str(entity_id)).order_by(Point.id).all()
        geometry = _build_geometry(points)
        name     = entity.name

    if not geometry:
        return None, 'No geometry available — add polygon points first'

    now = datetime.utcnow()
    first_of_this_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    start_month = first_of_this_month - relativedelta(months=months - 1)

    date_from = start_month.strftime('%Y-%m-%dT00:00:00Z')
    date_to   = now.strftime('%Y-%m-%dT23:59:59Z')

    try:
        raw = _call_statistics(
            geometry, date_from, date_to,
            interval='P1M', mosaicking_order='leastCC',
        )
        historical, out_of_bounds = _parse_response(raw)
    except Exception as e:
        logger.error(f'[Sentinel] Monthly trend API call failed for {entity_id}: {e}')
        return None, f'Sentinel API error: {e}'
    historical, sar_fill = fill_rows_with_sar(historical, geometry, date_from, date_to, indices)

    by_month = {row['date'][:7]: row for row in historical}

    full_months = []
    for i in range(months):
        month_dt  = start_month + relativedelta(months=i)
        month_key = month_dt.strftime('%Y-%m')
        if month_key in by_month:
            row = dict(by_month[month_key])
            row['date'] = month_dt.strftime('%Y-%m-01')
            full_months.append(row)
        else:
            empty_row = {'date': month_dt.strftime('%Y-%m-01')}
            for idx in indices:
                empty_row[idx]          = None
                empty_row[f'{idx}_raw'] = None
            full_months.append(empty_row)

    history_out       = _build_history_rows(full_months, indices)
    months_with_data  = sum(1 for r in full_months if r.get('ndvi') is not None)

    return {
        'entity_id':        entity_id,
        'entity_type':      entity_type,
        'name':             name,
        'geolocation':      geolocation,
        'granularity':      'monthly',
        'months':           months,
        'months_with_data': months_with_data,
        'period':           {'from': date_from[:10], 'to': date_to[:10]},
        'history':          history_out,
        'tiers_meta':       TIERS,
        'out_of_bounds':    out_of_bounds,
        'sar_fill':         sar_fill,
    }, None


def get_monthly_trend_guest(geojson, months=12):
    """
    Variante guest de get_monthly_trend() : géométrie fournie directement par
    le frontend (polygone dessiné/uploadé), pas de lookup Farm/Forest en DB —
    permet à SeasonalNdviRainfallPanel.jsx de fonctionner pour un guest, comme
    pour un utilisateur connecté (même format de retour, y compris
    `geolocation` pour le lookup pluviométrie Open-Meteo côté frontend).
    """
    indices = ['ndvi', 'ndmi', 'ndwi', 'nmdi', 'evi', 'savi', 'nbr', 'bsi']

    coords = _extract_polygon_coords(geojson)
    if not coords:
        return None, 'Invalid or missing polygon geometry'

    ring = list(coords)
    if ring[0] != ring[-1]:
        ring.append(ring[0])
    geometry = {'type': 'Polygon', 'coordinates': [ring]}

    lons = [c[0] for c in coords]
    lats = [c[1] for c in coords]
    geolocation = f'{sum(lats) / len(lats):.6f}, {sum(lons) / len(lons):.6f}'

    now = datetime.utcnow()
    first_of_this_month = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    start_month = first_of_this_month - relativedelta(months=months - 1)

    date_from = start_month.strftime('%Y-%m-%dT00:00:00Z')
    date_to   = now.strftime('%Y-%m-%dT23:59:59Z')

    try:
        raw = _call_statistics(
            geometry, date_from, date_to,
            interval='P1M', mosaicking_order='leastCC',
        )
        historical, out_of_bounds = _parse_response(raw)
    except Exception as e:
        logger.error(f'[Sentinel] Guest monthly trend API call failed: {e}')
        return None, f'Sentinel API error: {e}'
    historical, sar_fill = fill_rows_with_sar(historical, geometry, date_from, date_to, indices)

    by_month = {row['date'][:7]: row for row in historical}

    full_months = []
    for i in range(months):
        month_dt  = start_month + relativedelta(months=i)
        month_key = month_dt.strftime('%Y-%m')
        if month_key in by_month:
            row = dict(by_month[month_key])
            row['date'] = month_dt.strftime('%Y-%m-01')
            full_months.append(row)
        else:
            empty_row = {'date': month_dt.strftime('%Y-%m-01')}
            for idx in indices:
                empty_row[idx]          = None
                empty_row[f'{idx}_raw'] = None
            full_months.append(empty_row)

    history_out      = _build_history_rows(full_months, indices)
    months_with_data = sum(1 for r in full_months if r.get('ndvi') is not None)

    return {
        'entity_type':      'guest',
        'name':             'Guest polygon',
        'geolocation':      geolocation,
        'granularity':      'monthly',
        'months':           months,
        'months_with_data': months_with_data,
        'period':           {'from': date_from[:10], 'to': date_to[:10]},
        'history':          history_out,
        'tiers_meta':       TIERS,
        'out_of_bounds':    out_of_bounds,
        'sar_fill':         sar_fill,
    }, None


def _extract_polygon_coords(geojson):
    """Normalise Polygon / Feature / FeatureCollection en liste [[lon, lat], ...]."""
    if not geojson:
        return None
    geom = geojson
    if geom.get('type') == 'FeatureCollection':
        features = geom.get('features') or []
        if not features:
            return None
        geom = features[0].get('geometry')
    if geom and geom.get('type') == 'Feature':
        geom = geom.get('geometry')
    if not geom or geom.get('type') != 'Polygon':
        return None
    coords = geom.get('coordinates')
    if not coords or not coords[0] or len(coords[0]) < 3:
        return None
    return coords[0]


def _polygon_hash(coords):
    import hashlib, json
    rounded = [[round(lon, 6), round(lat, 6)] for lon, lat in coords]
    return hashlib.md5(json.dumps(rounded, separators=(',', ':')).encode('utf-8')).hexdigest()

async def _fetch_soc_soilgrids(lat: float, lon: float) -> dict | None:
    """SOC via ISRIC SoilGrids v2.0 (gratuit, sans clé)."""
    import aiohttp
    url = "https://rest.isric.org/soilgrids/v2.0/properties/query"
    params = [
        ("lon", lon), ("lat", lat),
        ("property", "ocs"), ("property", "soc"),
        ("depth", "0-30cm"), ("depth", "0-5cm"), ("depth", "5-15cm"), ("depth", "15-30cm"),
        ("value", "mean"),
    ]
    try:
        # ✅ FIX : timeout=20s trop court — vérifié en direct, l'API ISRIC met
        # couramment 25-30s à répondre (elle répond bien, juste lentement),
        # donc cet appel timeoutait quasi systématiquement et renvoyait None
        # silencieusement (le SOC n'apparaissait jamais dans les rapports).
        async with aiohttp.ClientSession() as session:
            async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=45)) as resp:
                data = await resp.json()
                out = {}
                for layer in data.get("properties", {}).get("layers", []):
                    for d in layer["depths"]:
                        v = d["values"].get("mean")
                        out[f"{layer['name']}_{d['label']}"] = round(v / 10, 2) if v is not None else None
                return out
    except Exception as e:
        # ✅ FIX : str(e) est vide pour asyncio.TimeoutError, ce qui donnait
        # "[SoilGrids] Erreur: " sans aucune info exploitable dans les logs.
        logger.warning(f'[SoilGrids] Erreur: {type(e).__name__}: {e!r}')
        return None