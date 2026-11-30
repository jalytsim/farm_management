"""Page DDS : historique (liste) et vérification sans envoi à TRACES."""
from datetime import datetime, timedelta


def test_history_lists_newest_first_with_status_and_codes(app, client, admin_headers):
    from app.models import db, EUDRStatement
    old = EUDRStatement(internal_reference_number='OLD', dds_identifier='dds-old', status='SUBMITTED',
                        created_at=datetime.utcnow() - timedelta(days=2))
    new = EUDRStatement(internal_reference_number='NEW', dds_identifier='dds-new', status='AVAILABLE',
                        reference_number='26UGABC', verification_code='XYZ123', net_weight=20000.0,
                        created_at=datetime.utcnow())
    db.session.add_all([old, new]); db.session.commit()
    rows = client.get('/api/eudr/', headers=admin_headers).get_json()['statements']
    assert [r['internal_reference_number'] for r in rows] == ['NEW', 'OLD']
    assert rows[0]['status'] == 'AVAILABLE'
    assert rows[0]['reference_number'] == '26UGABC' and rows[0]['verification_code'] == 'XYZ123'
    assert rows[0]['net_weight'] == 20000.0


def test_history_needs_login(client):
    assert client.get('/api/eudr/').status_code == 401


def test_validate_reports_errors_without_sending(client, admin_headers, monkeypatch):
    from app.utils import eudr_utils
    sent = []
    monkeypatch.setattr(eudr_utils.requests, 'post', lambda *a, **k: sent.append(a))
    r = client.post('/api/eudr/validate', json={'statement': {'producers': []}, 'geojson': None}, headers=admin_headers)
    body = r.get_json()
    assert r.status_code == 200 and body['valid'] is False and body['errors']
    assert sent == []  # rien n'est parti vers TRACES


import pytest


@pytest.mark.parametrize('call', [
    lambda c, h: c.get('/api/eudr/info/by-dds-id/test', headers=h),
    lambda c, h: c.delete('/api/eudr/retract/test', headers=h),
    lambda c, h: c.post('/api/eudr/amend', json={'ddsIdentifier': 'test', 'statement': {}}, headers=h),
    lambda c, h: c.get('/api/eudr/identity-check?dds_id=test', headers=h),
])
def test_a_non_uuid_dds_id_never_reaches_traces(client, admin_headers, monkeypatch, call):
    # Avant : TRACES répondait « SAXParseException … 'test' is not facet-valid … UuidType »
    from app.utils import eudr_utils
    sent = []
    monkeypatch.setattr(eudr_utils.requests, 'post', lambda *a, **k: sent.append(a))
    r = call(client, admin_headers)
    assert r.status_code == 400
    assert r.get_json()['error'] == 'This is not a DDS identifier.'
    assert sent == []
