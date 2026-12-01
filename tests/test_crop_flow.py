"""
Flux « Crops » (page Crops du frontend) : cultures, catégories, variétés,
grades, Kc, irrigation et codes HS. Chaque test décrit un comportement dont
dépend l'interface.
"""
import pytest


# ── Cultures et catégories ──────────────────────────────────────────────────
def test_crop_create_edit_delete(client, admin_headers, crop):
    r = client.post('/api/crop/create', json={'name': 'Cocoa', 'weight': 2, 'category_id': crop.category_id}, headers=admin_headers)
    assert r.status_code == 201
    crops = client.get('/api/crop/', headers=admin_headers).get_json()['crops']
    cocoa = next(c for c in crops if c['name'] == 'Cocoa')

    r = client.put(f"/api/crop/{cocoa['id']}/edit", json={'name': 'Cocoa beans', 'weight': 3, 'category_id': crop.category_id}, headers=admin_headers)
    assert r.status_code == 200
    got = client.get(f"/api/crop/{cocoa['id']}", headers=admin_headers).get_json()
    assert got['name'] == 'Cocoa beans' and float(got['weight']) == 3

    assert client.delete(f"/api/crop/{cocoa['id']}/delete", headers=admin_headers).status_code in (200, 204)
    names = [c['name'] for c in client.get('/api/crop/', headers=admin_headers).get_json()['crops']]
    assert 'Cocoa beans' not in names


def test_category_create_rename_delete(client, admin_headers):
    assert client.post('/api/producecategory/create', json={'name': 'Cocoa'}, headers=admin_headers).status_code == 201
    cats = client.get('/api/producecategory/', headers=admin_headers).get_json()['categories']
    cat = next(c for c in cats if c['name'] == 'Cocoa')
    assert client.put(f"/api/producecategory/{cat['id']}/edit", json={'name': 'Cocoa beans'}, headers=admin_headers).status_code == 200
    assert client.delete(f"/api/producecategory/{cat['id']}/delete", headers=admin_headers).status_code == 200
    names = [c['name'] for c in client.get('/api/producecategory/', headers=admin_headers).get_json()['categories']]
    assert 'Cocoa beans' not in names


def test_category_in_use_cannot_be_deleted(client, admin_headers, crop):
    r = client.delete(f'/api/producecategory/{crop.category_id}/delete', headers=admin_headers)
    assert r.status_code == 409 and 'used by 1 crop' in r.get_json()['msg']


def test_category_name_required(client, admin_headers):
    assert client.post('/api/producecategory/create', json={'name': '  '}, headers=admin_headers).status_code == 400


# ── Variétés (écriture réservée aux admins) ─────────────────────────────────
def _variety(client, headers, crop_id, name='Robusta clone 1', **extra):
    return client.post('/api/crop-variety/create', json={'crop_id': crop_id, 'name': name, **extra}, headers=headers)


def test_variety_crud_and_active_toggle(client, admin_headers, crop):
    r = _variety(client, admin_headers, crop.id, description='first')
    assert r.status_code == 201
    v = r.get_json()['variety']
    assert v['is_active'] is True and v['description'] == 'first'

    r = client.put(f"/api/crop-variety/{v['id']}/edit",
                   json={'crop_id': crop.id, 'name': v['name'], 'description': 'edited', 'is_active': False}, headers=admin_headers)
    assert r.status_code == 200
    assert r.get_json()['variety']['is_active'] is False
    assert r.get_json()['variety']['description'] == 'edited'

    # La liste « toutes » (vue du milieu) contient aussi les variétés inactives
    all_v = client.get(f'/api/crop-variety/?crop_id={crop.id}', headers=admin_headers).get_json()['varieties']
    assert [x['id'] for x in all_v] == [v['id']]

    assert client.delete(f"/api/crop-variety/{v['id']}/delete", headers=admin_headers).status_code == 200


def test_variety_duplicate_name_is_rejected(client, admin_headers, crop):
    assert _variety(client, admin_headers, crop.id, name='Arabica').status_code == 201
    assert _variety(client, admin_headers, crop.id, name='arabica').status_code == 409


def test_variety_write_needs_admin(client, farmer_headers, crop):
    assert _variety(client, farmer_headers, crop.id).status_code == 403


# ── Grades ──────────────────────────────────────────────────────────────────
def _grade(client, headers, crop_id, value, **extra):
    return client.post('/api/grade/create', json={'crop_id': crop_id, 'grade_value': value, **extra}, headers=headers)


def test_grade_with_variety_and_priority(client, admin_headers, crop):
    v = _variety(client, admin_headers, crop.id).get_json()['variety']
    assert _grade(client, admin_headers, crop.id, 'A1', sort_order=1, description='best').status_code == 201
    assert _grade(client, admin_headers, crop.id, 'B', sort_order=2, variety_id=v['id']).status_code == 201

    # Liste de l'onglet Grades : TOUS les grades de la culture, y compris ceux d'une variété
    grades = client.get(f'/api/grade/?crop_id={crop.id}', headers=admin_headers).get_json()['grades']
    by_value = {g['grade_value']: g for g in grades}
    assert set(by_value) == {'A1', 'B'}
    # getbycrop (formulaires QR / reçus) ne renvoie que les grades applicables sans variété…
    applicable = client.get(f'/api/grade/getbycrop/{crop.id}', headers=admin_headers).get_json()['grades']
    assert [g['grade_value'] for g in applicable] == ['A1']
    # … et ajoute ceux de la variété quand on la précise
    with_variety = client.get(f"/api/grade/getbycrop/{crop.id}?variety_id={v['id']}", headers=admin_headers).get_json()['grades']
    assert {g['grade_value'] for g in with_variety} == {'A1', 'B'}
    assert by_value['A1']['variety_id'] is None and by_value['A1']['description'] == 'best'
    assert by_value['B']['variety_name'] == v['name']

    # Réordonner (flèches ↑ ↓ de l'interface) = modifier sort_order
    g = by_value['B']
    r = client.put(f"/api/grade/{g['id']}/edit",
                   json={'crop_id': crop.id, 'grade_value': 'B', 'variety_id': g['variety_id'], 'sort_order': 0}, headers=admin_headers)
    assert r.status_code == 200 and r.get_json()['grade']['sort_order'] == 0


def test_grade_variety_must_belong_to_the_crop(client, admin_headers, crop):
    from app.models import db, Crop
    other = Crop(name='Maize', weight=1, category_id=crop.category_id)
    db.session.add(other)
    db.session.commit()
    v_other = _variety(client, admin_headers, other.id, name='Yellow').get_json()['variety']
    assert _grade(client, admin_headers, crop.id, 'A1', variety_id=v_other['id']).status_code == 400


def test_grade_duplicate_is_rejected(client, admin_headers, crop):
    assert _grade(client, admin_headers, crop.id, 'A1').status_code == 201
    assert _grade(client, admin_headers, crop.id, 'a1').status_code == 400


def test_grades_getbycrop_empty_returns_404(client, admin_headers, crop):
    # L'interface traite ce 404 comme une liste vide (getList dans cropProperties.jsx)
    assert client.get(f'/api/grade/getbycrop/{crop.id}', headers=admin_headers).status_code == 404


def test_grade_write_needs_admin(client, farmer_headers, crop):
    assert _grade(client, farmer_headers, crop.id, 'A1').status_code == 403


# ── Kc ──────────────────────────────────────────────────────────────────────
def test_kc_create_edit_delete(client, admin_headers, crop):
    assert client.post('/api/kc/create', json={'crop_id': crop.id, 'stage': 'Initial', 'kc_value': 0.4}, headers=admin_headers).status_code == 201
    kc = client.get(f'/api/kc/getbycrop/{crop.id}', headers=admin_headers).get_json()['kc_value']
    assert len(kc) == 1 and kc[0]['stage'] == 'Initial'

    r = client.put(f"/api/kc/{kc[0]['id']}/edit", json={'crop_id': crop.id, 'stage': 'Flowering', 'kc_value': 1.05}, headers=admin_headers)
    assert r.status_code == 200
    kc = client.get(f'/api/kc/getbycrop/{crop.id}', headers=admin_headers).get_json()['kc_value']
    assert kc[0]['stage'] == 'Flowering' and kc[0]['kc_value'] == pytest.approx(1.05)

    assert client.delete(f"/api/kc/{kc[0]['id']}/delete", headers=admin_headers).status_code == 200
    assert client.get(f'/api/kc/getbycrop/{crop.id}', headers=admin_headers).status_code == 404


# ── Irrigation ──────────────────────────────────────────────────────────────
def test_irrigation_create_edit_delete(client, admin_headers, crop):
    payload = {'crop_id': crop.id, 'farm_id': 1, 'irrigation_date': '2026-11-30', 'water_applied': 250, 'method': 'Drip'}
    assert client.post('/api/irrigation/create', json=payload, headers=admin_headers).status_code == 201
    rows = client.get(f'/api/irrigation/getbycrop/{crop.id}', headers=admin_headers).get_json()['irrigation']
    assert len(rows) == 1 and rows[0]['method'] == 'Drip'

    r = client.put(f"/api/irrigation/{rows[0]['id']}/edit", json={**payload, 'water_applied': 300, 'method': 'Sprinkler'}, headers=admin_headers)
    assert r.status_code == 200
    rows = client.get(f'/api/irrigation/getbycrop/{crop.id}', headers=admin_headers).get_json()['irrigation']
    assert float(rows[0]['water_applied']) == 300 and rows[0]['method'] == 'Sprinkler'

    assert client.delete(f"/api/irrigation/{rows[0]['id']}/delete", headers=admin_headers).status_code == 200


# ── Codes HS : catalogue + liaison aux cultures ─────────────────────────────
@pytest.fixture()
def no_traces(monkeypatch):
    """Pas d'appel réseau vers TRACES pendant les tests."""
    import app.routes.api_hscode as api
    monkeypatch.setattr(api, 'populate_subheadings', lambda h: None)
    monkeypatch.setattr(api, 'start_background_sync', lambda *a, **k: False)


def test_hscode_catalog_and_link(client, admin_headers, crop, no_traces):
    r = client.post('/api/hscode/create', json={'code': '0901', 'description': 'Coffee', 'eudr_commodity': 'Coffee', 'is_ex_code': False}, headers=admin_headers)
    assert r.status_code == 201
    hs_id = r.get_json()['id']

    assert client.put(f'/api/hscode/{hs_id}/edit', json={'description': 'Coffee, not roasted'}, headers=admin_headers).status_code == 200

    assert client.post(f'/api/hscode/{hs_id}/link/{crop.id}', headers=admin_headers).status_code == 200
    linked = client.get(f'/api/hscode/getbycrop/{crop.id}', headers=admin_headers).get_json()['hscodes']
    assert [h['id'] for h in linked] == [hs_id]
    listing = client.get('/api/hscode/', headers=admin_headers).get_json()['hscodes']
    assert next(h for h in listing if h['id'] == hs_id)['crop_ids'] == [crop.id]

    assert client.delete(f'/api/hscode/{hs_id}/unlink/{crop.id}', headers=admin_headers).status_code == 200
    assert client.get(f'/api/hscode/getbycrop/{crop.id}', headers=admin_headers).get_json()['hscodes'] == []

    assert client.delete(f'/api/hscode/{hs_id}/delete', headers=admin_headers).status_code == 200
