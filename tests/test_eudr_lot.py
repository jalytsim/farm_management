"""DDS d'un lot de fermes (container de plusieurs fermiers)."""
import base64
import json

from app.utils.eudr_utils import EUDRClient, producers_geojson_errors, strip_producer_geojson

POLY = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {},
        "geometry": {"type": "Polygon", "coordinates": [[[32, 0], [32.01, 0], [32.01, 0.01], [32, 0]]]}}]}


def _decoded_geometries(xml):
    import re
    return [json.loads(base64.b64decode(b)) for b in re.findall(r'<v3:geometryGeojson>([^<]+)</v3:geometryGeojson>', xml)]


def test_each_producer_sends_only_its_own_plots():
    client = EUDRClient.__new__(EUDRClient)
    producers = [{'country': 'UG', 'name': f'Farmer {i}', 'geojson': POLY} for i in range(10)]
    shared = base64.b64encode(json.dumps({'type': 'FeatureCollection', 'features': [1] * 10}).encode()).decode()
    xml = client._build_producer_xml(producers, shared, require_non_empty=True)
    geoms = _decoded_geometries(xml)
    assert len(geoms) == 10
    # Avant : chaque producteur recevait le GeoJSON commun → polygones envoyés 10 fois
    assert all(len(g['features']) == 1 for g in geoms)


def test_producer_without_own_geojson_uses_shared_one():
    client = EUDRClient.__new__(EUDRClient)
    shared = base64.b64encode(json.dumps(POLY).encode()).decode()
    xml = client._build_producer_xml([{'country': 'UG', 'name': 'Coop'}], shared, require_non_empty=True)
    assert _decoded_geometries(xml) == [POLY]


def test_validation_reports_the_farmer_name():
    bad = {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [[[32, 0], [33, 1], [32, 1]]]}}]}
    errors = producers_geojson_errors(None, [{'country': 'UG', 'name': 'Bwebale Badru', 'geojson': bad}])
    assert errors and errors[0].startswith('Bwebale Badru')
    assert producers_geojson_errors(None, [{'country': 'UG', 'name': 'ok', 'geojson': POLY}]) == []


def test_stored_producers_drop_polygons():
    assert strip_producer_geojson([{'country': 'UG', 'name': 'A', 'geojson': POLY}]) == [{'country': 'UG', 'name': 'A'}]


def test_farms_geojson_endpoint(client, admin_headers):
    from app.models import db, Farm, FarmerGroup, District, Point
    district = District(name='Kampala', region='Central')
    group = FarmerGroup(name='Coop', description='d')
    db.session.add_all([district, group])
    db.session.commit()
    with_poly = Farm(farm_id='F1', name='Milly Adong', subcounty='K', farmergroup_id=group.id, district_id=district.id, geolocation='0.1, 32.1')
    centroid_only = Farm(farm_id='F2', name='Ray Obong', subcounty='K', farmergroup_id=group.id, district_id=district.id, geolocation='0.65, 30.15')
    db.session.add_all([with_poly, centroid_only])
    db.session.add_all([Point(longitude=32 + d, latitude=0 + e, owner_type='farmer', owner_id='F1')
                        for d, e in [(0, 0), (0.01, 0), (0.01, 0.01)]])
    db.session.commit()

    r = client.post('/api/eudr/farms-geojson', json={'farmergroup_id': group.id}, headers=admin_headers)
    assert r.status_code == 200
    body = r.get_json()
    assert body['polygons'] == 1 and body['points'] == 1 and body['skipped'] == []
    kinds = {p['farm_id']: p['geojson']['features'][0]['geometry']['type'] for p in body['producers']}
    assert kinds == {'F1': 'Polygon', 'F2': 'Point'}
    ring = next(p for p in body['producers'] if p['farm_id'] == 'F1')['geojson']['features'][0]['geometry']['coordinates'][0]
    assert ring[0] == ring[-1]                                   # anneau fermé
    point = next(p for p in body['producers'] if p['farm_id'] == 'F2')['geojson']['features'][0]['geometry']['coordinates']
    assert point == [30.15, 0.65]                                # [lon, lat]

    r = client.post('/api/eudr/farms-geojson', json={'farm_ids': ['F1', 'NOPE']}, headers=admin_headers)
    assert [s['farm_id'] for s in r.get_json()['skipped']] == ['NOPE']


def test_farms_geojson_needs_a_selection(client, admin_headers):
    assert client.post('/api/eudr/farms-geojson', json={}, headers=admin_headers).status_code == 400
