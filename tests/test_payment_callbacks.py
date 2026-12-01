"""Retour de paiement DPO : l'URL est publique, l'accès ne s'ouvre que si DPO confirme."""
import pytest


@pytest.fixture()
def pending(app):
    from app.models import db, PaidFeatureAccess
    p = PaidFeatureAccess(feature_name='eudrsubmission', txn_id='TXN-1', dpo_trans_token='TOK-1', payment_status='pending')
    db.session.add(p); db.session.commit()
    return p.id


def _status(pid):
    from app.models import PaidFeatureAccess
    return PaidFeatureAccess.query.get(pid).payment_status


def test_success_url_alone_does_not_mark_paid(client, pending, monkeypatch):
    # Avant : appeler /payment/success?TransactionToken=… suffisait à ouvrir l'accès
    from app.routes import api_payments
    monkeypatch.setattr(api_payments.DPOPayment, 'verify_payment', lambda self, t: {'success': False, 'status': 'pending'})
    r = client.get('/api/payments/payment/success?TransactionToken=TOK-1')
    assert r.status_code == 302 and '/payment/success' in r.headers['Location']
    assert _status(pending) == 'pending'


def test_paid_when_dpo_confirms(client, pending, monkeypatch):
    from app.routes import api_payments
    monkeypatch.setattr(api_payments.DPOPayment, 'verify_payment', lambda self, t: {'success': True, 'status': 'verified'})
    client.get('/api/payments/payment/success?TransactionToken=TOK-1')
    assert _status(pending) == 'success'


def test_missing_token_goes_to_error(client):
    r = client.get('/api/payments/payment/success')
    assert r.status_code == 302 and '/payment/error' in r.headers['Location']
