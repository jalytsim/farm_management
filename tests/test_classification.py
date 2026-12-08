"""Cartes de classification : dernier mois ou même saison d'une année (évolution sur 5 ans).

Sentinel Hub n'est jamais appelé : _call_process_image est remplacé par une image générée.
"""
import io
from datetime import datetime

import pytest


def _png(colors_share):
    """PNG 40x40 : chaque (couleur hex, part) occupe sa part de lignes."""
    from PIL import Image
    img = Image.new('RGBA', (40, 40), (0, 0, 0, 0))
    row = 0
    for hexcolor, share in colors_share:
        rgb = tuple(int(hexcolor.lstrip('#')[i:i + 2], 16) for i in (0, 2, 4))
        for y in range(row, row + int(40 * share)):
            for x in range(40):
                img.putpixel((x, y), rgb + (255,))
        row += int(40 * share)
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    return buf.getvalue()


@pytest.fixture()
def sentinel(monkeypatch, tmp_path):
    """Faux Sentinel Hub : compte les appels et garde la fenêtre demandée."""
    from app.utils import sentinel_utils as su
    ndvi = su.CLASSIFICATION_THRESHOLDS['ndvi']
    calls = []

    def fake_process(geometry, date_from, date_to, index_name, width=1024, height=1024):
        calls.append({'from': date_from, 'to': date_to, 'index': index_name, 'size': width})
        return _png([(ndvi[0]['color'], 0.25), (ndvi[-1]['color'], 0.75)])

    monkeypatch.setattr(su, '_call_process_image', fake_process)
    monkeypatch.setattr(su, 'CLASSIFICATION_CACHE_DIR', str(tmp_path / 'cache'))
    return calls


def _farm_with_polygon():
    from app.models import db, Farm, District, FarmerGroup, Point
    d, g = District(name='Abim', region='North'), FarmerGroup(name='G', description='')
    db.session.add_all([d, g]); db.session.commit()
    db.session.add(Farm(farm_id='F1', name='Farm', subcounty='s', farmergroup_id=g.id, district_id=d.id,
                        geolocation='0.38,33.34'))
    for lon, lat in [(33.34, 0.38), (33.35, 0.38), (33.35, 0.39), (33.34, 0.39)]:
        db.session.add(Point(longitude=lon, latitude=lat, owner_type='farmer', owner_id='F1'))
    db.session.commit()


# ── Fenêtres ──────────────────────────────────────────────────────────────────

def test_years_are_this_year_and_the_four_before():
    from app.utils.sentinel_utils import classification_years
    assert classification_years(datetime(2026, 12, 8)) == [2022, 2023, 2024, 2025, 2026]


def test_latest_window_is_the_last_month():
    from app.utils.sentinel_utils import classification_window
    assert classification_window(None, datetime(2026, 12, 8, 10)) == ('2026-11-08T00:00:00Z', '2026-12-08T23:59:59Z')


def test_year_window_is_the_same_complete_season_every_year():
    from app.utils.sentinel_utils import classification_window
    now = datetime(2026, 12, 8, 10)
    assert classification_window(2026, now) == ('2026-09-01T00:00:00Z', '2026-11-30T23:59:59Z')
    assert classification_window(2022, now) == ('2022-09-01T00:00:00Z', '2022-11-30T23:59:59Z')


def test_year_window_ends_on_the_real_month_end_in_leap_years():
    from app.utils.sentinel_utils import classification_window
    # Mars 2025 : saison déc.–fév. ; en 2024 (bissextile) février finit le 29
    assert classification_window(2024, datetime(2025, 3, 15)) == ('2023-12-01T00:00:00Z', '2024-02-29T23:59:59Z')


# ── Calcul et cache ───────────────────────────────────────────────────────────

def test_class_shares_and_areas(app, sentinel):
    from app.utils.sentinel_utils import get_classification
    geometry = {'type': 'Polygon', 'coordinates': [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
    r = get_classification(geometry, 'ndvi', area_km2=2.0)
    shares = {c['label']: c['pct'] for c in r['classes']}
    assert sorted(v for v in shares.values() if v) == [25.0, 75.0]
    assert sum(c['area_km2'] for c in r['classes']) == pytest.approx(2.0)
    assert r['no_data'] is False and r['year'] is None and r['from_cache'] is False


def test_a_past_year_is_fetched_once_then_read_from_the_cache(app, sentinel):
    from app.utils.sentinel_utils import get_classification
    geometry = {'type': 'Polygon', 'coordinates': [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
    first = get_classification(geometry, 'ndvi', 1.0, year=2023)
    again = get_classification(geometry, 'ndvi', 1.0, year=2023)
    assert len(sentinel) == 1
    assert again['from_cache'] is True
    assert again['classes'] == first['classes'] and again['image_base64'] == first['image_base64']
    # Autre indice ou autre polygone : nouvelle carte
    get_classification(geometry, 'ndmi', 1.0, year=2023)
    get_classification({'type': 'Polygon', 'coordinates': [[[0, 0], [2, 0], [2, 2], [0, 0]]]}, 'ndvi', 1.0, year=2023)
    assert len(sentinel) == 3


def test_the_latest_map_is_never_cached(app, sentinel):
    from app.utils.sentinel_utils import get_classification
    geometry = {'type': 'Polygon', 'coordinates': [[[0, 0], [1, 0], [1, 1], [0, 0]]]}
    get_classification(geometry, 'ndvi', 1.0)
    get_classification(geometry, 'ndvi', 1.0)
    assert len(sentinel) == 2


def test_a_cloudy_season_is_reported_as_no_data(app, monkeypatch, tmp_path):
    from app.utils import sentinel_utils as su
    monkeypatch.setattr(su, '_call_process_image', lambda *a, **k: _png([]))
    monkeypatch.setattr(su, 'CLASSIFICATION_CACHE_DIR', str(tmp_path))
    r = su.get_classification({'type': 'Polygon', 'coordinates': [[[0, 0], [1, 0], [1, 1], [0, 0]]]}, 'ndvi', 1.0, year=2024)
    assert r['no_data'] is True


# ── Routes (ferme, forêt, invité : même réponse) ──────────────────────────────

def test_farm_route_latest_and_year(app, client, admin_headers, sentinel):
    from app.utils.sentinel_utils import classification_years, classification_window
    _farm_with_polygon()
    year = classification_years()[0]

    latest = client.get('/api/sentinel/farm/F1/classification/ndvi', headers=admin_headers)
    assert latest.status_code == 200
    assert latest.json['year'] is None and latest.json['years'] == classification_years()

    past = client.get(f'/api/sentinel/farm/F1/classification/ndvi?year={year}', headers=admin_headers)
    assert past.status_code == 200
    assert past.json['year'] == year
    assert (past.json['period']['from'], past.json['period']['to']) == tuple(d[:10] for d in classification_window(year))
    assert sentinel[-1]['from'] == classification_window(year)[0]
    assert sum(c['area_km2'] for c in past.json['classes']) > 0


def test_route_rejects_a_year_outside_the_five_years_and_unknown_index(app, client, admin_headers, sentinel):
    _farm_with_polygon()
    assert client.get('/api/sentinel/farm/F1/classification/ndvi?year=1999', headers=admin_headers).status_code == 400
    assert client.get('/api/sentinel/farm/F1/classification/ndvi?year=abc', headers=admin_headers).status_code == 400
    assert client.get('/api/sentinel/farm/F1/classification/foo', headers=admin_headers).status_code == 400
    assert sentinel == []


def test_route_unknown_farm_and_forest(app, client, admin_headers, sentinel):
    assert client.get('/api/sentinel/farm/NOPE/classification/ndvi', headers=admin_headers).status_code == 404
    assert client.get('/api/sentinel/forest/999/classification/ndvi', headers=admin_headers).status_code == 404


def test_route_requires_login(app, client):
    assert client.get('/api/sentinel/farm/F1/classification/ndvi').status_code == 401


def test_sentinel_failure_is_a_500_with_the_reason(app, client, admin_headers, monkeypatch):
    from app.utils import sentinel_utils as su
    _farm_with_polygon()

    def boom(*a, **k):
        raise RuntimeError('quota exceeded')
    monkeypatch.setattr(su, '_call_process_image', boom)
    r = client.get('/api/sentinel/farm/F1/classification/ndvi', headers=admin_headers)
    assert r.status_code == 500 and 'quota exceeded' in r.json['error']


GUEST_POLY = {'type': 'Polygon', 'coordinates': [[[33.34, 0.38], [33.35, 0.38], [33.35, 0.39], [33.34, 0.39]]]}


def test_guest_route_needs_paid_access(app, client, sentinel, monkeypatch):
    from app.utils import feature_payment_utils as fp
    monkeypatch.setattr(fp, 'has_guest_access', lambda phone, feature: False)
    r = client.post('/api/sentinel/guest/classification/ndvi', json={'phone': '256700000000', 'geojson': GUEST_POLY})
    assert r.status_code == 403
    assert client.post('/api/sentinel/guest/classification/ndvi', json={'phone': '256700000000'}).status_code == 400
    assert sentinel == []


def test_guest_route_takes_the_year_from_the_body(app, client, sentinel, monkeypatch):
    from app.utils import feature_payment_utils as fp
    from app.utils.sentinel_utils import classification_years
    monkeypatch.setattr(fp, 'has_guest_access', lambda phone, feature: True)
    year = classification_years()[2]
    r = client.post('/api/sentinel/guest/classification/ndvi',
                    json={'phone': '256700000000', 'geojson': GUEST_POLY, 'year': year})
    assert r.status_code == 200
    assert r.json['year'] == year and sentinel[-1]['size'] == 800
    assert sum(c['area_km2'] for c in r.json['classes']) > 0
