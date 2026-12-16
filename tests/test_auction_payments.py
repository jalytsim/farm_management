"""Enchères : caution et lot remporté payables par Mobile Money (en plus de DPO)."""
from datetime import datetime, timedelta
from decimal import Decimal

import pytest

from conftest import _make_user, _token


class _Res:
    def __init__(self, text, status_code=200):
        self.text, self.status_code = text, status_code


@pytest.fixture()
def gateway(monkeypatch):
    """Passerelle IO simulée : on garde les demandes, on répond `state['status']`."""
    from app.routes import auction
    state = {'sent': [], 'status': 'PENDING'}
    monkeypatch.setattr(auction, 'to_ugx', lambda amount, cur: (Decimal(str(amount)) * 3700, Decimal('3700')))
    monkeypatch.setattr(auction.requests, 'post', lambda url, params, **kw: state['sent'].append(params) or _Res('sent'))
    monkeypatch.setattr(auction.requests, 'get', lambda url, **kw: _Res(state['status']))
    return state


@pytest.fixture()
def buyer(app):
    u = _make_user('buyer1')
    return u.id, {'Authorization': f'Bearer {_token(u)}'}


@pytest.fixture()
def auction_(app):
    from app.models import db, Auction
    a = Auction(name='Coffee sale', slug='coffee-sale', starts_at=datetime.utcnow(),
                ends_at=datetime.utcnow() + timedelta(days=1), currency='USD',
                access_mode='deposit', deposit_amount=Decimal('500'), deposit_multiplier=10)
    db.session.add(a); db.session.commit()
    return a.id


def test_deposit_by_mobile_money_opens_bidding(client, gateway, buyer, auction_):
    from app.models import db, AuctionRegistration
    uid, headers = buyer
    reg = AuctionRegistration(auction_id=auction_, user_id=uid, status='deposit_pending',
                              deposit_amount=Decimal('500'), deposit_currency='USD')
    db.session.add(reg); db.session.commit()

    r = client.post(f'/api/auction/registrations/{reg.id}/pay-deposit', headers=headers,
                    json={'payment_method': 'mobile_money', 'phone_number': '0772 123 456'})
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body['charged_currency'] == 'UGX' and body['charged_amount'] == 1850000
    assert gateway['sent'][0]['msisdn'] == '0772123456'

    # Pas encore confirmé : 202, la caution n'est pas encaissée
    assert client.get(f"/api/auction/deposit/mobile/status/{body['txn_id']}").status_code == 202
    gateway['status'] = 'SUCCESSFUL'
    r = client.get(f"/api/auction/deposit/mobile/status/{body['txn_id']}")
    assert r.get_json()['status'] == 'paid'
    reg = AuctionRegistration.query.get(reg.id)
    assert reg.deposit_status == 'held' and reg.status == 'approved'
    assert reg.bid_limit == Decimal('5000')


def test_won_lot_paid_by_mobile_money_is_sold(client, gateway, buyer, auction_):
    from app.models import db, EcoProduct, EcoOrder, EcoOrderItem, AuctionLot, ProductCategory
    uid, headers = buyer
    cat = ProductCategory(name='Coffee', slug='coffee')
    db.session.add(cat); db.session.flush()
    product = EcoProduct(name='Lot 1', slug='lot-1', category_id=cat.id, price=Decimal('5'),
                         currency='USD', stock_qty=Decimal('100'))
    db.session.add(product); db.session.flush()
    order = EcoOrder(user_id=uid, total_amount=Decimal('500'), currency='USD', status='payment_failed')
    db.session.add(order); db.session.flush()
    lot = AuctionLot(auction_id=auction_, product_id=product.id, lot_number=1, weight_kg=Decimal('100'),
                     starting_price_per_kg=Decimal('4'), status='awaiting_payment',
                     winner_user_id=uid, order_id=order.id,
                     payment_due_at=datetime.utcnow() + timedelta(hours=72))
    db.session.add(lot); db.session.flush()
    db.session.add(EcoOrderItem(order_id=order.id, product_id=product.id, quantity=Decimal('100'),
                                unit_price=Decimal('5'), auction_lot_id=lot.id))
    db.session.commit()

    # La fiche du lot dit au gagnant ce qu'il doit payer
    won = client.get(f'/api/auction/lots/{lot.id}/my-status', headers=headers).get_json()['won_order']
    assert won['id'] == order.id and won['total_amount'] == 500 and won['payment_due_at']

    # Un essai échoué se relance par Mobile Money
    r = client.post(f'/api/auction/orders/{order.id}/pay', headers=headers,
                    json={'payment_method': 'mobile_money', 'phone_number': '256772123456'})
    assert r.status_code == 200, r.get_json()
    txn = r.get_json()['txn_id']

    gateway['status'] = 'SUCCESSFUL'   # même module requests : la boutique vérifie aussi par là
    r = client.get(f'/api/ecommerce/checkout/mobile/status/{txn}')
    assert r.get_json()['status'] == 'paid'
    assert EcoOrder.query.get(order.id).status == 'paid'
    assert AuctionLot.query.get(lot.id).status == 'sold'


def test_order_of_someone_else_cannot_be_paid(client, gateway, buyer):
    from app.models import db, EcoOrder
    other = _make_user('other')
    order = EcoOrder(user_id=other.id, total_amount=Decimal('10'), currency='USD', status='pending')
    db.session.add(order); db.session.commit()
    _, headers = buyer
    r = client.post(f'/api/auction/orders/{order.id}/pay', headers=headers,
                    json={'payment_method': 'mobile_money', 'phone_number': '256772123456'})
    assert r.status_code == 403
    assert gateway['sent'] == []
