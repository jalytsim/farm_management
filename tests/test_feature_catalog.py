"""Écran Features : catalogue des fonctionnalités payantes, prix et chiffres."""
from datetime import datetime, timedelta
from decimal import Decimal


def _price(name, prices=None, duration=None, limit=None):
    from app.models import db, FeaturePrice, FeaturePriceCurrency
    f = FeaturePrice(feature_name=name, duration_days=duration, usage_limit=limit, default_currency='UGX')
    db.session.add(f); db.session.flush()
    for cur, amt in (prices or {'UGX': 1000}).items():
        db.session.add(FeaturePriceCurrency(feature_price_id=f.id, currency=cur, price=amt))
    db.session.commit()
    return f


def test_catalog_lists_unpriced_features_with_a_suggestion(client, admin_headers):
    _price('qrexport', {'UGX': 1000, 'USD': 5}, duration=10)
    _price('old_feature')   # en base, plus utilisé par l'app
    data = {f['feature_name']: f for f in client.get('/api/feature/catalog', headers=admin_headers).get_json()}

    assert data['qrexport']['priced'] and data['qrexport']['label'] == 'Export stamps (PDF receipts)'
    assert data['qrexport']['where'][0]['path'] == '/qrexport'
    assert not data['receipt_verification']['priced']
    assert data['receipt_verification']['suggested']['prices']['UGX'] > 0
    assert data['old_feature']['in_catalog'] is False


def test_catalog_counts_payments_revenue_and_active_accesses(client, admin_headers):
    from app.models import db, PaidFeatureAccess
    _price('reportcarbon')
    now = datetime.utcnow()
    db.session.add_all([
        PaidFeatureAccess(feature_name='reportcarbon', txn_id='A', payment_status='success', currency='UGX',
                          amount=Decimal('1000'), access_expires_at=now + timedelta(days=5)),
        PaidFeatureAccess(feature_name='reportcarbon', txn_id='B', payment_status='success', currency='UGX',
                          amount=Decimal('1000'), access_expires_at=now - timedelta(days=1)),
        PaidFeatureAccess(feature_name='reportcarbon', txn_id='C', payment_status='failed', currency='UGX', amount=Decimal('1000')),
    ])
    db.session.commit()
    st = next(f for f in client.get('/api/feature/catalog', headers=admin_headers).get_json()
              if f['feature_name'] == 'reportcarbon')['stats']
    assert st['payments'] == 3 and st['paid'] == 2 and st['failed'] == 1
    assert st['revenue'] == {'UGX': 2000.0}
    assert st['active'] == 1


def test_access_granted_by_hand_gets_the_feature_terms(client, admin_headers):
    from app.models import PaidFeatureAccess
    _price('reportfarmer', duration=30, limit=10)
    r = client.post('/api/feature/access/create', headers=admin_headers, json={
        'feature_name': 'reportfarmer', 'txn_id': 'MANUAL-1', 'user_id': None,
        'guest_phone_number': '256772000000', 'payment_status': 'success'})
    assert r.status_code == 201, r.get_json()
    a = PaidFeatureAccess.query.get(r.get_json()['id'])
    assert a.usage_left == 10
    assert a.access_expires_at > datetime.utcnow() + timedelta(days=29)


def test_catalog_is_admin_only(client, farmer_headers):
    assert client.get('/api/feature/catalog', headers=farmer_headers).status_code in (401, 403)


def test_my_purchases_say_what_was_bought_where_to_reopen_it_and_if_still_open(client, farmer_headers):
    from app.models import db, PaidFeatureAccess, User
    uid = User.query.filter_by(username='farmer1').first().id
    now = datetime.utcnow()
    db.session.add_all([
        PaidFeatureAccess(user_id=uid, feature_name='reportcarbon', txn_id='P1', payment_status='success',
                          access_expires_at=now + timedelta(days=3), usage_left=2, created_at=now),
        PaidFeatureAccess(user_id=uid, feature_name='qrexport', txn_id='P2', payment_status='success',
                          access_expires_at=now - timedelta(days=1), created_at=now - timedelta(days=40)),
    ])
    db.session.commit()
    rows = client.get('/api/payments/my-access', headers=farmer_headers).get_json()
    assert [r['feature'] for r in rows] == ['reportcarbon', 'qrexport']          # newest first
    assert rows[0]['label'] == 'Carbon Report' and rows[0]['active'] is True
    assert rows[0]['where'][0]['path'] == '/reportcarbon'
    assert rows[1]['active'] is False
