"""
Sécurité des routes : les routes privées exigent une connexion, les données
d'une ferme ne sont accessibles qu'à son propriétaire (ou à un admin), et les
routes publiques (pages invité, listes de référence) restent ouvertes.
"""
import pytest

PRIVATE = [
    ('GET', '/api/farmdata/'), ('GET', '/api/farmdata/1'), ('DELETE', '/api/farmdata/1/delete'),
    ('GET', '/api/farmdata/count/total'), ('GET', '/api/farmdata/count/by-farm/1'),
    ('GET', '/api/farmreport/'), ('GET', '/api/farmreport/1'), ('PUT', '/api/farmreport/1/edit'),
    ('DELETE', '/api/farmreport/1/delete'), ('GET', '/api/farmreport/byfarm/1'), ('GET', '/api/farmreport/count/total'),
    ('GET', '/api/forestreport/'), ('POST', '/api/forestreport/create'), ('GET', '/api/forestreport/1'),
    ('PUT', '/api/forestreport/1/edit'), ('DELETE', '/api/forestreport/1/delete'), ('GET', '/api/forestreport/byforest/1'),
    ('GET', '/api/forestreport/count/total'), ('GET', '/api/forestreport/stats/compliance'),
    ('GET', '/api/irrigation/'), ('POST', '/api/irrigation/create'), ('PUT', '/api/irrigation/1/edit'),
    ('GET', '/api/irrigation/1'), ('DELETE', '/api/irrigation/1/delete'), ('GET', '/api/irrigation/getbycrop/1'),
    ('POST', '/api/crop/create'), ('PUT', '/api/crop/1/edit'), ('DELETE', '/api/crop/1/delete'), ('GET', '/api/crop/count/by-user/1'),
    ('POST', '/api/kc/create'), ('PUT', '/api/kc/1/edit'), ('DELETE', '/api/kc/1/delete'),
    ('POST', '/api/product/create'), ('PUT', '/api/product/1/edit'), ('DELETE', '/api/product/1/delete'),
    ('POST', '/api/district/'), ('PUT', '/api/district/1'), ('DELETE', '/api/district/1'),
    ('POST', '/api/pays/create'), ('PUT', '/api/pays/1/edit'), ('DELETE', '/api/pays/1/delete'),
    ('GET', '/api/farm/F1/allprop'),
]


@pytest.mark.parametrize('method,url', PRIVATE)
def test_private_routes_need_login(client, method, url):
    r = client.open(url, method=method, json={})
    assert r.status_code == 401, f'{method} {url} answered {r.status_code} without a token'


def test_country_writes_are_admin_only(client, farmer_headers, admin_headers):
    assert client.post('/api/pays/create', json={'nom_en_gb': 'X'}, headers=farmer_headers).status_code == 403


@pytest.mark.parametrize('url', ['/api/pays/', '/api/crop/', '/api/hscode/', '/api/district/', '/api/tree-co2/species-params'])
def test_reference_lists_stay_public(client, url):
    assert client.get(url).status_code == 200


def test_guest_farm_report_creation_stays_public(client):
    # Les pages invité enregistrent leur rapport sans compte
    r = client.post('/api/farmreport/create', json={'farm_id': 'NOPE'})
    assert r.status_code == 404  # public (pas 401) et plus d'erreur 500 pour une ferme inconnue


# ── Données d'une ferme : propriétaire ou admin seulement ───────────────────
@pytest.fixture()
def two_farms(app, crop, farmer_headers):
    from app.models import db, User, Farm, FarmerGroup, District, FarmData
    owner = User.query.filter_by(username='farmer1').first()
    other = User(username='other', email='other@test.local', password='x', user_type='farmer')
    d, g = District(name='K', region='C'), FarmerGroup(name='G', description='g')
    db.session.add_all([other, d, g]); db.session.commit()
    mine = Farm(farm_id='MINE', name='Mine', subcounty='s', farmergroup_id=g.id, district_id=d.id, geolocation='0, 32', created_by=owner.id)
    theirs = Farm(farm_id='THEIRS', name='Theirs', subcounty='s', farmergroup_id=g.id, district_id=d.id, geolocation='0, 32', created_by=other.id)
    db.session.add_all([mine, theirs]); db.session.commit()
    rows = [FarmData(farm_id='MINE', crop_id=crop.id), FarmData(farm_id='THEIRS', crop_id=crop.id)]
    db.session.add_all(rows); db.session.commit()
    return {'mine': rows[0].id, 'theirs': rows[1].id, 'crop': crop.id}


def test_farmer_sees_only_own_farm_data(client, farmer_headers, two_farms):
    all_rows = client.get('/api/farmdata/', headers=farmer_headers).get_json()['farmdata_list']
    assert {r['farm_id'] for r in all_rows} == {'MINE'}
    assert client.get('/api/farmdata/?farm_id=MINE', headers=farmer_headers).status_code == 200
    assert client.get('/api/farmdata/?farm_id=THEIRS', headers=farmer_headers).status_code == 403
    assert client.get(f"/api/farmdata/{two_farms['theirs']}", headers=farmer_headers).status_code == 403
    assert client.get('/api/farm/THEIRS/allprop', headers=farmer_headers).status_code == 403


def test_farmer_cannot_write_on_someone_elses_farm(client, farmer_headers, two_farms):
    assert client.post('/api/farmdata/create', json={'farm_id': 'THEIRS', 'crop_id': two_farms['crop']}, headers=farmer_headers).status_code == 403
    assert client.put(f"/api/farmdata/{two_farms['theirs']}/edit", json={'actual_yield': 1}, headers=farmer_headers).status_code == 403
    assert client.delete(f"/api/farmdata/{two_farms['theirs']}/delete", headers=farmer_headers).status_code == 403
    # Sa propre ferme : autorisé
    assert client.post('/api/farmdata/create', json={'farm_id': 'MINE', 'crop_id': two_farms['crop']}, headers=farmer_headers).status_code == 201


def test_admin_sees_every_farm(client, admin_headers, two_farms):
    rows = client.get('/api/farmdata/', headers=admin_headers).get_json()['farmdata_list']
    assert {r['farm_id'] for r in rows} == {'MINE', 'THEIRS'}
    assert client.get(f"/api/farmdata/{two_farms['theirs']}", headers=admin_headers).status_code == 200
