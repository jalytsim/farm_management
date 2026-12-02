"""Remplacement d'un contour en une seule requête (éditeur de polygone)."""


def _farm(created_by=None):
    from app.models import db, Farm, District, FarmerGroup
    d, g = District(name='Abim', region='North'), FarmerGroup(name='G', description='')
    db.session.add_all([d, g]); db.session.commit()
    f = Farm(farm_id='F1', name='Farm', subcounty='s', farmergroup_id=g.id, district_id=d.id,
             geolocation='32,0', created_by=created_by)
    db.session.add(f); db.session.commit()
    return f


def _ring(pts):
    from app.models import Point
    rows = Point.query.filter_by(owner_type='farmer', owner_id='F1').order_by(Point.id).all()
    return [[float(p.longitude), float(p.latitude)] for p in rows]


def test_replace_polygon_creates_then_replaces(app, client, admin_headers):
    from app.models import db, Point, User
    owner = User(username='owner', email='ow@test.local', password='x', user_type='farmer')
    db.session.add(owner); db.session.commit()
    _farm(owner.id)
    db.session.add(Point(longitude=1, latitude=1, owner_type='farmer', owner_id='F1', created_by=owner.id))
    db.session.add(Point(longitude=5, latitude=5, owner_type='forest', owner_id='F1'))  # autre entité, même id
    db.session.commit()

    r = client.put('/api/points/polygon/farmer/F1', headers=admin_headers,
                   json={'coordinates': [[32, 0], [32.01, 0], [32.01, 0.01]]})
    assert r.status_code == 200, r.get_json()
    assert _ring(None) == [[32, 0], [32.01, 0], [32.01, 0.01], [32, 0]]  # fermé, ancien point supprimé
    pts = Point.query.filter_by(owner_type='farmer', owner_id='F1').all()
    assert all(p.created_by == owner.id for p in pts)  # le propriétaire garde la ferme visible
    assert Point.query.filter_by(owner_type='forest', owner_id='F1').count() == 1

    # Un anneau déjà fermé n'est pas fermé deux fois
    r = client.put('/api/points/polygon/farmer/F1', headers=admin_headers,
                   json={'coordinates': [[32, 0], [32.02, 0], [32.02, 0.02], [32, 0.02], [32, 0]]})
    assert r.status_code == 200
    assert len(_ring(None)) == 5


def test_replace_polygon_rejects_bad_input(app, client, admin_headers):
    _farm()
    bad = [
        ('farmer', 'F1', [[32, 0], [32.01, 0]]),            # 2 sommets
        ('farmer', 'F1', [[32, 0], [32, 0], [32, 0]]),        # sommets identiques
        ('farmer', 'F1', [[200, 0], [32, 0], [32, 1]]),       # hors limites
        ('farmer', 'NOPE', [[32, 0], [32.01, 0], [32, 1]]),   # ferme inconnue
        ('house', 'F1', [[32, 0], [32.01, 0], [32, 1]]),      # type inconnu
    ]
    for owner_type, owner_id, coords in bad:
        r = client.put(f'/api/points/polygon/{owner_type}/{owner_id}', headers=admin_headers,
                       json={'coordinates': coords})
        assert r.status_code == 400, (owner_type, owner_id, coords)
    assert _ring(None) == []


def test_replace_polygon_requires_login(app, client):
    assert client.put('/api/points/polygon/farmer/F1', json={'coordinates': []}).status_code in (401, 422)
