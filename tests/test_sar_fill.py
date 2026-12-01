"""Comblement des mois nuageux par Sentinel-1 : repli « ratio » quand la régression est impossible."""
from app.utils.sar_fill_utils import fill_with_sar


def test_ratio_fallback_with_a_single_common_month():
    rows = [{'date': '2026-01-01', 'ndvi': 0.6, 'ndvi_raw': 0.6},
            {'date': '2026-02-01', 'ndvi': None, 'ndvi_raw': None}]
    s1 = {'2026-01': {'rvi': 0.3, 'vh_db': -15.0}, '2026-02': {'rvi': 0.4, 'vh_db': -14.0}}
    out, info = fill_with_sar(rows, s1, ['ndvi'])
    feb = next(r for r in out if r['date'].startswith('2026-02'))
    # k = 0.6 / 0.3 = 2 → février = 2 × 0.4 = 0.8 (avant : laissé vide)
    assert feb['ndvi'] == 0.8
    assert feb.get('sar_filled')


def test_nothing_filled_without_any_common_month():
    rows = [{'date': '2026-02-01', 'ndvi': None, 'ndvi_raw': None}]
    out, info = fill_with_sar(rows, {'2026-02': {'rvi': 0.4, 'vh_db': -14.0}}, ['ndvi'])
    assert out[0]['ndvi'] is None
