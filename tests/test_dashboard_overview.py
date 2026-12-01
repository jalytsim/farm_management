"""Dashboard : vue d'ensemble de tout le système, limitée aux données du compte."""
from datetime import datetime


def _seed(app, crop):
    from app.models import db, User, Farm, FarmData, District, FarmerGroup, Forest, Tree, QRCode, EUDRStatement, FarmReport, Point
    farmer = User.query.filter_by(username='farmer1').first()
    other = User(username='other2', email='o2@test.local', password='x', user_type='farmer')
    d, g = District(name='Abim', region='North'), FarmerGroup(name='Buikwe Cocoa', description='')
    db.session.add_all([other, d, g]); db.session.commit()
    mine = Farm(farm_id='M1', name='Mine', subcounty='s', farmergroup_id=g.id, district_id=d.id, geolocation='0,32', gender='Male', created_by=farmer.id)
    theirs = Farm(farm_id='T1', name='Theirs', subcounty='s', farmergroup_id=g.id, district_id=d.id, geolocation='0,32', created_by=other.id)
    db.session.add_all([mine, theirs]); db.session.commit()
    db.session.add_all([
        FarmData(farm_id='M1', crop_id=crop.id, tilled_land_size=2.5),
        FarmData(farm_id='T1', crop_id=crop.id, tilled_land_size=9),
        Point(owner_type='farmer', owner_id='M1', latitude=0, longitude=32),
        FarmReport(farm_id=mine.id, eudr_compliance_assessment='Likely compliant'),
        QRCode(hash_md5='a' * 32, data_base64='x', qr_type='produce', created_by=farmer.id),
        QRCode(hash_md5='b' * 32, data_base64='x', qr_type='export', created_by=other.id),
        EUDRStatement(internal_reference_number='AGY-1', dds_identifier='dds-1', status='AVAILABLE', created_by=farmer.id, created_at=datetime.utcnow()),
    ])
    f = Forest(name='Mabira', tree_type='Natural', created_by=farmer.id)
    db.session.add(f); db.session.commit()
    p = Point(owner_type='tree', owner_id='T', latitude=0, longitude=32)
    db.session.add(p); db.session.commit()
    db.session.add(Tree(forest_id=f.id, point_id=p.id, name='T', type='Mahogany', height=12, diameter=40, date_planted=datetime(2020, 1, 1).date(), created_by=farmer.id)); db.session.commit()


def test_overview_admin_sees_the_whole_system(app, client, admin_headers, farmer_headers, crop):
    _seed(app, crop)
    d = client.get('/api/dashboard/overview', headers=admin_headers).get_json()
    assert d['scope'] == 'all'
    assert d['farms']['total'] == 2 and d['farms']['with_polygon'] == 1
    assert d['farms']['by_cooperative'][0] == {'label': 'Buikwe Cocoa', 'count': 2}
    assert d['farm_data']['records'] == 2 and d['farm_data']['tilled_ha'] == 11.5
    assert d['eudr_farms']['compliance']['likely_compliant'] == 1
    assert d['qr']['total'] == 2 and d['dds']['total'] == 1
    assert d['forests'] == {**d['forests'], 'total': 1, 'trees': 1}
    assert len(d['farms']['monthly']) == 6 and sum(d['farms']['monthly']) == 2
    for k in ('users', 'reference', 'payments', 'commerce'):
        assert k in d


def test_overview_farmer_sees_only_own_data(app, client, farmer_headers, crop):
    _seed(app, crop)
    d = client.get('/api/dashboard/overview', headers=farmer_headers).get_json()
    assert d['scope'] == 'mine'
    assert d['farms']['total'] == 1 and d['farm_data']['records'] == 1
    assert d['qr']['total'] == 1 and d['dds']['total'] == 1
    assert d['recent']['farms'][0]['id'] == 'M1'
    assert 'payments' not in d and 'users' not in d


def test_overview_needs_login(client):
    assert client.get('/api/dashboard/overview').status_code == 401
