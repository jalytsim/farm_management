"""Liste des fermes (page Farms) : pagination, recherche et filtres de la colonne gauche."""


def _setup():
    from app.models import db, Farm, FarmerGroup, District
    d1, d2 = District(name='Kampala', region='C'), District(name='Mbale', region='E')
    g1, g2 = FarmerGroup(name='Coop A', description='a'), FarmerGroup(name='Coop B', description='b')
    db.session.add_all([d1, d2, g1, g2])
    db.session.commit()
    farms = []
    for i in range(30):
        farms.append(Farm(farm_id=f'F{i:03d}', name=f'Farmer {i:02d}', subcounty='Bugisu' if i < 10 else 'Kira',
                          farmergroup_id=g1.id if i % 2 else g2.id, district_id=d1.id if i < 20 else d2.id,
                          geolocation='0.1, 32.1', cin=f'CM{i:04d}'))
    db.session.add_all(farms)
    db.session.commit()
    return g1, g2, d1, d2


def test_pagination_and_total(client, admin_headers):
    _setup()
    body = client.get('/api/farm/?page=2&per_page=25', headers=admin_headers).get_json()
    assert body['total_farms'] == 30 and body['total_pages'] == 2 and len(body['farms']) == 5


def test_filter_by_farmer_group_and_district(client, admin_headers):
    g1, g2, d1, d2 = _setup()
    assert client.get(f'/api/farm/?farmergroup_id={g1.id}', headers=admin_headers).get_json()['total_farms'] == 15
    assert client.get(f'/api/farm/?district_id={d2.id}', headers=admin_headers).get_json()['total_farms'] == 10
    both = client.get(f'/api/farm/?farmergroup_id={g1.id}&district_id={d2.id}', headers=admin_headers).get_json()
    assert both['total_farms'] == 5
    assert all(f['farmergroup_id'] == g1.id and f['district_id'] == d2.id for f in both['farms'])


def test_search_combines_with_filters(client, admin_headers):
    g1, *_ = _setup()
    body = client.get(f'/api/farm/?search=Bugisu&farmergroup_id={g1.id}', headers=admin_headers).get_json()
    assert body['total_farms'] == 5


def test_non_admin_only_sees_own_farms(client, farmer_headers, admin_headers):
    _setup()
    assert client.get('/api/farm/', headers=farmer_headers).get_json()['total_farms'] == 0
