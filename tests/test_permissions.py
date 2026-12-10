"""Droits détaillés : module + actions (app/utils/permissions.py)."""
from types import SimpleNamespace

from app.utils.permissions import can, not_denied, is_known
from conftest import _make_user, _token


def _u(perms, admin=False):
    return SimpleNamespace(is_admin=admin, permissions=perms)


def test_can_rules():
    assert can(_u({}, admin=True), 'eudr_dds.retract')
    assert not can(_u({}), 'eudr_dds.view')                                    # module off
    assert can(_u({'eudr_dds': True}), 'eudr_dds.amend')                       # module on, action not set
    assert not can(_u({'eudr_dds': True, 'eudr_dds.amend': False}), 'eudr_dds.amend')
    assert can(_u({'eudr_dds': True, 'eudr_dds.amend': False}), 'eudr_dds.submit')
    assert not can(_u({'eudr_dds.amend': True}), 'eudr_dds.amend')             # action without the module


def test_not_denied_only_blocks_unticked_actions():
    assert not_denied(_u({}), 'qr.export')
    assert not not_denied(_u({'qr.export': False}), 'qr.export')
    assert not_denied(_u({'qr.export': False}, admin=True), 'qr.export')


def test_catalogue():
    assert is_known('eudr_dds') and is_known('eudr_dds.retract') and is_known('qr.fertilizer')
    assert not is_known('eudr_dds.fly') and not is_known('nope')


def _headers(app, name, perms):
    with app.app_context():
        return {'Authorization': f'Bearer {_token(_make_user(name, permissions=perms))}'}


def test_dds_actions_enforced(app, client):
    h = _headers(app, 'ddsviewer', {'eudr_dds': True, 'eudr_dds.submit': False, 'eudr_dds.amend': False, 'eudr_dds.retract': False})
    assert client.post('/api/eudr/submit', json={}, headers=h).status_code == 403
    assert client.post('/api/eudr/amend', json={}, headers=h).status_code == 403
    assert client.post('/api/eudr/validate', json={}, headers=h).status_code == 403
    assert client.delete('/api/eudr/retract/abc', headers=h).status_code == 403
    assert client.get('/api/eudr/', headers=h).status_code == 200


def test_dds_view_off_hides_the_list(app, client):
    h = _headers(app, 'ddsblind', {'eudr_dds': True, 'eudr_dds.view': False})
    assert client.get('/api/eudr/', headers=h).status_code == 403


def test_unticked_qr_stamp_type_is_refused(app, client):
    h = _headers(app, 'noexport', {'qr': True, 'qr.export': False})
    r = client.post('/api/qrcode/generate_pdf', json={'qr_data_list': [{'a': 1}], 'qr_type': 'export'}, headers=h)
    assert r.status_code == 403 and r.get_json()['permission'] == 'qr.export'


def test_unticked_farmergroup_and_product_actions(app, client):
    h = _headers(app, 'nofg', {'farmergroup': True, 'farmergroup.create': False, 'store': True, 'store.products': False})
    assert client.post('/api/farmergroup/create', json={'name': 'X'}, headers=h).status_code == 403
    assert client.post('/api/product/create', json={'name': 'X'}, headers=h).status_code == 403


def test_update_permissions_keeps_only_known_keys(app, client, admin_headers):
    with app.app_context():
        target = _make_user('target', permissions={'qr': True})
        tid = target.id
    r = client.patch(f'/api/users/{tid}/update-permissions', headers=admin_headers,
                     json={'permissions': {'qr.export': False, 'eudr_dds': 1, 'hack': True}})
    assert r.status_code == 200
    with app.app_context():
        from app.models import User
        perms = User.query.get(tid).permissions
    assert perms == {'qr': True, 'qr.export': False, 'eudr_dds': True}
