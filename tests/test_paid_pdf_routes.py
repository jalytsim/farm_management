"""Les PDF payants (reçus d'export, rapports ferme) se paient côté serveur :
sans accès ouvert la route répond 402, un accès payé perd un usage par PDF,
un admin et une fonctionnalité sans prix passent."""
from datetime import datetime, timedelta

import pytest

from conftest import _make_user, _token
from app.models import db, FeaturePrice, FeaturePriceCurrency, PaidFeatureAccess

EXPORT = {'qr_data_list': [{'crop': 'coffee', 'batch_number': '1'}], 'qr_type': 'export'}


@pytest.fixture
def no_browser(monkeypatch):
    import app.routes.api_qr as qr
    monkeypatch.setattr(qr, 'generate_pdf_with_playwright', lambda html: b'%PDF-1.4 test')


def _price(feature='qrexport'):
    fp = FeaturePrice(feature_name=feature, duration_days=30, usage_limit=2, default_currency='UGX')
    db.session.add(fp)
    db.session.flush()
    db.session.add(FeaturePriceCurrency(feature_price_id=fp.id, currency='UGX', price=800))
    db.session.commit()


def _exporter(app, name='exporter'):
    with app.app_context():
        u = _make_user(name, permissions={'qr': True})
        return u.id, {'Authorization': f'Bearer {_token(u)}'}


def test_export_receipts_need_a_payment(app, client, no_browser):
    with app.app_context():
        _price()
    _, h = _exporter(app)
    r = client.post('/api/qrcode/generate_pdf', json=EXPORT, headers=h)
    assert r.status_code == 402
    body = r.get_json()
    assert body['payment_required'] is True and body['feature'] == 'qrexport'


def test_a_paid_access_loses_one_use_per_pdf_then_stops(app, client, no_browser):
    with app.app_context():
        _price()
    uid, h = _exporter(app)
    with app.app_context():
        db.session.add(PaidFeatureAccess(user_id=uid, feature_name='qrexport', txn_id='T1', payment_status='success',
                                         access_expires_at=datetime.utcnow() + timedelta(days=30), usage_left=2))
        db.session.commit()
    assert client.post('/api/qrcode/generate_pdf', json=EXPORT, headers=h).status_code == 200
    assert client.post('/api/qrcode/generate_pdf', json=EXPORT, headers=h).status_code == 200
    assert client.post('/api/qrcode/generate_pdf', json=EXPORT, headers=h).status_code == 402
    with app.app_context():
        assert PaidFeatureAccess.query.filter_by(txn_id='T1').first().usage_left == 0


def test_other_stamp_types_stay_free(app, client, no_browser):
    with app.app_context():
        _price()
    _, h = _exporter(app)
    r = client.post('/api/qrcode/generate_pdf', json={**EXPORT, 'qr_type': 'produce'}, headers=h)
    assert r.status_code == 200


def test_admin_and_unpriced_feature_pass(app, client, no_browser, admin_headers):
    _, h = _exporter(app)
    # pas de prix en base : rien à payer
    assert client.post('/api/qrcode/generate_pdf', json=EXPORT, headers=h).status_code == 200
    with app.app_context():
        _price()
    assert client.post('/api/qrcode/generate_pdf', json=EXPORT, headers=admin_headers).status_code == 200


def test_farm_reports_check_the_payment_before_any_work(app, client):
    from app.models import Farm, District, FarmerGroup
    with app.app_context():
        _price('reportcarbon')
        _price('reportfarmer')
        u = _make_user('grower')
        d, g = District(name='Abim', region='North'), FarmerGroup(name='G', description='')
        db.session.add_all([d, g])
        db.session.flush()
        db.session.add(Farm(farm_id='F-1', name='Plot', subcounty='s', farmergroup_id=g.id, district_id=d.id,
                            geolocation='0,32', created_by=u.id))
        db.session.commit()
        h = {'Authorization': f'Bearer {_token(u)}'}
    assert client.get('/api/gfw/farm/F-1/carbon-pdf', headers=h).status_code == 402
    assert client.post('/api/gfw/farm/F-1/eudr-pdf', json={}, headers=h).status_code == 402
