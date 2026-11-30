"""Liste des forêts : recherche, taille de page et total (page Forests)."""


def _forests(n):
    from app.models import db, Forest
    for i in range(n):
        db.session.add(Forest(name=f'Forest {i:02d}', tree_type='Pine' if i % 2 else 'Eucalyptus'))
    db.session.commit()


def test_forest_list_pagination_and_total(client, admin_headers):
    _forests(30)
    body = client.get('/api/forest/?page=2&per_page=25', headers=admin_headers).get_json()
    assert body['total_forests'] == 30 and body['total_pages'] == 2
    assert len(body['forests']) == 5


def test_forest_list_default_page_size_is_unchanged(client, admin_headers):
    _forests(8)
    assert len(client.get('/api/forest/', headers=admin_headers).get_json()['forests']) == 6


def test_forest_search_by_name_or_tree_type(client, admin_headers):
    _forests(10)
    assert client.get('/api/forest/?search=pine', headers=admin_headers).get_json()['total_forests'] == 5
    assert client.get('/api/forest/?search=Forest 03', headers=admin_headers).get_json()['total_forests'] == 1
