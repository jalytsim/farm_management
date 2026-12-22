"""Charges à montant libre des partenaires (/api/payments/charges)."""
import json
from datetime import datetime, timedelta

import pytest

KEY = 'partner-secret-key'
H = {'X-Payment-Key': KEY}


@pytest.fixture(autouse=True)
def partners(app):
    app.config['PAYMENT_PARTNERS'] = {'2tume': KEY}
    app.config['MOBILE_MONEY_API_URL'] = 'https://mm.test/pay'
    app.config['MOBILE_MONEY_STATUS_URL'] = 'https://mm.test/status'


class Res:
    def __init__(self, text='', status_code=200):
        self.text, self.status_code = text, status_code


def _create(client, **over):
    body = {'reference': 'auction_order:12', 'description': 'Lot 4 · Arabica AA', 'amount': 1250.5,
            'currency': 'USD', 'customer': {'name': 'Coffee Co', 'phone': '256771234567'},
            'return_url': 'https://2tume.com/pay/return?ref=X', 'callback_url': 'https://2tume.com/api/pay/webhook',
            'meta': {'purpose': 'auction_order'}}
    body.update(over)
    return client.post('/api/payments/charges', json=body, headers=H)


def test_key_required(client):
    assert client.post('/api/payments/charges', json={}).status_code == 401
    assert client.post('/api/payments/charges', json={}, headers={'X-Payment-Key': 'wrong'}).status_code == 401


def test_amount_is_validated(client):
    assert _create(client, amount=0).status_code == 400
    assert _create(client, amount='abc').status_code == 400
    assert _create(client, currency='XXX').status_code == 400


def test_create_is_idempotent_and_new_amount_replaces_old(client):
    first = _create(client)
    assert first.status_code == 201
    again = _create(client)
    assert again.status_code == 200 and again.json['id'] == first.json['id']

    changed = _create(client, amount=1300)
    assert changed.status_code == 201 and changed.json['id'] != first.json['id']
    old = client.get(f"/api/payments/charges/{first.json['id']}", headers=H).json
    assert old['status'] == 'cancelled'


def test_public_view_hides_partner_fields(client):
    token = _create(client).json['token']
    data = client.get(f'/api/payments/charges/c/{token}').json
    assert data['amount'] == 1250.5 and data['currency'] == 'USD'
    assert 'callback_url' not in data and 'meta' not in data and 'reference' not in data


def test_other_partner_cannot_read(client, app):
    cid = _create(client).json['id']
    app.config['PAYMENT_PARTNERS'] = {'2tume': KEY, 'other': 'other-key'}
    assert client.get(f'/api/payments/charges/{cid}', headers={'X-Payment-Key': 'other-key'}).status_code == 404


def test_mobile_money_paid_sends_signed_webhook(client, monkeypatch):
    from app.routes import api_charges
    from decimal import Decimal
    monkeypatch.setattr(api_charges, 'to_ugx', lambda amount, cur: (Decimal('4626850'), Decimal('3700')))
    sent = {}

    def fake_post(url, params=None, data=None, headers=None, **kw):
        if url == 'https://mm.test/pay':
            sent['pay'] = params
            return Res('Request sent')
        sent['callback'] = (url, data, headers)
        return Res('ok')

    monkeypatch.setattr(api_charges.requests, 'post', fake_post)
    monkeypatch.setattr(api_charges.requests, 'get', lambda url, **kw: Res('SUCCESSFUL'))

    token = _create(client).json['token']
    r = client.post(f'/api/payments/charges/c/{token}/mobile-money', json={'phone_number': '+256 771 234567'})
    assert r.status_code == 200
    assert sent['pay']['amount'] == 4626850 and sent['pay']['msisdn'] == '256771234567'
    assert sent['pay']['txnId'].isdigit()

    status = client.get(f"/api/payments/charges/c/{token}/status?txn_id={r.json['txn_id']}").json
    assert status['status'] == 'paid'

    url, body, headers = sent['callback']
    assert url == 'https://2tume.com/api/pay/webhook'
    assert headers['X-Nkusu-Signature'] == api_charges.sign(body, KEY)
    payload = json.loads(body)
    assert payload['event'] == 'charge.paid' and payload['charge']['paid_currency'] == 'UGX'

    # Payée : on ne peut plus lancer de paiement, et recréer rend la charge payée
    assert client.post(f'/api/payments/charges/c/{token}/mobile-money',
                       json={'phone_number': '256771234567'}).status_code == 409
    assert _create(client, amount=999).json['status'] == 'paid'


def test_failed_mobile_money_attempt_reports_failed(client, monkeypatch):
    from app.routes import api_charges
    from decimal import Decimal
    monkeypatch.setattr(api_charges, 'to_ugx', lambda amount, cur: (Decimal('1000'), Decimal('1')))
    monkeypatch.setattr(api_charges.requests, 'post', lambda *a, **kw: Res('sent'))
    monkeypatch.setattr(api_charges.requests, 'get', lambda url, **kw: Res('FAILED'))
    token = _create(client, currency='UGX', amount=1000).json['token']
    txn = client.post(f'/api/payments/charges/c/{token}/mobile-money', json={'phone_number': '256771234567'}).json['txn_id']
    assert client.get(f'/api/payments/charges/c/{token}/status?txn_id={txn}').json['status'] == 'failed'
    # la charge reste payable par un autre moyen
    assert client.get(f'/api/payments/charges/c/{token}').json['status'] == 'pending'


def test_dpo_return_does_not_trust_the_url(client, monkeypatch):
    from app.routes import api_charges
    monkeypatch.setattr(api_charges.DPOPayment, '__init__', lambda self: None)
    monkeypatch.setattr(api_charges.DPOPayment, 'create_payment_token',
                        lambda self, **kw: {'success': True, 'payment_url': 'https://dpo/pay', 'trans_token': 'TT1', 'trans_ref': 'R1'})
    monkeypatch.setattr(api_charges.DPOPayment, 'verify_payment', lambda self, t: {'success': False, 'status': 'pending'})
    token = _create(client).json['token']
    assert client.post(f'/api/payments/charges/c/{token}/dpo', json={'email': 'a@b.co'}).status_code == 200

    r = client.get(f'/api/payments/charges/c/{token}/dpo-return?TransactionToken=TT1')
    assert r.status_code == 302
    assert r.headers['Location'].startswith('https://2tume.com/pay/return?ref=X&')
    assert 'status=pending' in r.headers['Location']

    monkeypatch.setattr(api_charges.DPOPayment, 'verify_payment', lambda self, t: {'success': True, 'status': 'verified'})
    monkeypatch.setattr(api_charges.requests, 'post', lambda *a, **kw: Res('ok'))
    r = client.get(f'/api/payments/charges/c/{token}/dpo-return?TransactionToken=TT1')
    assert 'status=paid' in r.headers['Location']


def test_expired_charge_cannot_be_paid(client):
    from app.models import db, PaymentCharge
    created = _create(client).json
    charge = PaymentCharge.query.get(created['id'])
    charge.expires_at = datetime.utcnow() - timedelta(minutes=1)
    db.session.commit()
    r = client.post(f"/api/payments/charges/c/{created['token']}/mobile-money", json={'phone_number': '256771234567'})
    assert r.status_code == 410
    # une nouvelle demande avec la même référence crée une nouvelle charge
    assert _create(client).json['id'] != created['id']


def test_cancel(client):
    cid = _create(client).json['id']
    assert client.post(f'/api/payments/charges/{cid}/cancel', headers=H).json['status'] == 'cancelled'
