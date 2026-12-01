"""Données de ferme (onglet Data et liste « All farm data » de la page Farms)."""


def _farm(fid='F1', owner=None):
    from app.models import db, Farm, FarmerGroup, District
    d = District.query.first() or District(name='Kampala', region='C')
    g = FarmerGroup.query.first() or FarmerGroup(name='Coop', description='c')
    db.session.add_all([d, g]); db.session.commit()
    f = Farm(farm_id=fid, name=f'Farmer {fid}', subcounty='K', farmergroup_id=g.id, district_id=d.id,
             geolocation='0.1, 32.1', created_by=owner)
    db.session.add(f); db.session.commit()
    return f


def test_farmdata_crud_for_one_farm(client, admin_headers, crop):
    _farm('F1')
    payload = {'farm_id': 'F1', 'crop_id': crop.id, 'planting_date': '2026-04-10', 'tilled_land_size': '2.5', 'actual_yield': ''}
    assert client.post('/api/farmdata/create', json=payload, headers=admin_headers).status_code == 201
    rows = client.get('/api/farmdata/?farm_id=F1', headers=admin_headers).get_json()['farmdata_list']
    assert len(rows) == 1 and rows[0]['tilled_land_size'] == 2.5

    r = client.put(f"/api/farmdata/{rows[0]['id']}/edit", json={**payload, 'actual_yield': '900'}, headers=admin_headers)
    assert r.status_code == 200
    assert client.get('/api/farmdata/?farm_id=F1', headers=admin_headers).get_json()['farmdata_list'][0]['actual_yield'] == 900

    assert client.delete(f"/api/farmdata/{rows[0]['id']}/delete", headers=admin_headers).status_code == 200
    assert client.get('/api/farmdata/?farm_id=F1', headers=admin_headers).get_json()['farmdata_list'] == []


def test_farmdata_needs_a_crop(client, admin_headers):
    _farm('F1')
    assert client.post('/api/farmdata/create', json={'farm_id': 'F1'}, headers=admin_headers).status_code == 400


def test_paged_list_search_and_scope(client, admin_headers, farmer_headers, crop):
    from app.models import db, FarmData, User
    farmer = User.query.filter_by(username='farmer1').first()
    _farm('ADM1'); _farm('OWN1', owner=farmer.id)
    for fid in ['ADM1'] * 30 + ['OWN1'] * 3:
        db.session.add(FarmData(farm_id=fid, crop_id=crop.id))
    db.session.commit()

    body = client.get('/api/farmdata/?page=2&per_page=25', headers=admin_headers).get_json()
    assert body['total'] == 33 and body['total_pages'] == 2 and len(body['farmdata_list']) == 8
    assert body['farmdata_list'][0]['farm_name'].startswith('Farmer')

    found = client.get('/api/farmdata/?page=1&search=OWN1', headers=admin_headers).get_json()
    assert found['total'] == 3

    # Un non-admin ne voit que les données de ses propres fermes
    mine = client.get('/api/farmdata/?page=1', headers=farmer_headers).get_json()
    assert mine['total'] == 3 and {r['farm_id'] for r in mine['farmdata_list']} == {'OWN1'}


def test_paged_list_requires_login(client):
    assert client.get('/api/farmdata/?page=1').status_code == 401
