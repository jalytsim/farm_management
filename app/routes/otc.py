# app/routes/otc.py
# =============================================================================
#  Contrats OTC (de gré à gré) — 2tume, V1
#
#  Au comptant, sur de la marchandise déjà en entrepôt (un reçu), entre membres
#  actifs et vérifiés (voir Membership). Le flux :
#
#    demande d'achat (facultative) → offre sur un reçu → contre-offres →
#    acceptation = contrat (quantité réservée sur le reçu) →
#    paiement confirmé par un admin → transfert de propriété (reçu enfant)
#
#  Membre
#    GET  /api/otc/me                         statut d'éligibilité
#    GET  /api/otc/requests                   demandes ouvertes (?crop_id=)
#    POST /api/otc/requests                   publier une demande
#    POST /api/otc/requests/<id>/cancel
#    GET  /api/otc/receipts/mine              mes reçus négociables
#    GET  /api/otc/offers                     mes négociations (acheteur ou vendeur)
#    POST /api/otc/offers                     nouvelle offre (sur une demande, ou directe sur un reçu)
#    POST /api/otc/offers/<id>/counter|accept|reject|withdraw
#    GET  /api/otc/contracts                  mes contrats
#    GET  /api/otc/contracts/<id>
#
#  Admin
#    GET  /api/otc/admin/overview             compteurs
#    GET  /api/otc/admin/contracts            (?status=)
#    GET  /api/otc/admin/offers
#    POST /api/otc/admin/contracts/<id>/settle   paiement reçu → transfert du reçu
#    POST /api/otc/admin/contracts/<id>/cancel
#    POST /api/otc/admin/contracts/<id>/default  non-paiement → sanction
#
#  Décisions encore ouvertes (direction) : commission (OTC_COMMISSION_RATE,
#  0 par défaut), séquestre et paiement en ligne (V2 : aujourd'hui l'admin
#  confirme le paiement reçu), durée des sanctions (OTC_DEFAULT_BLOCK_DAYS).
# =============================================================================

import os
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from flask import Blueprint, jsonify, request
from flask_jwt_extended import jwt_required
from sqlalchemy import or_

from app import db
from app.models import (
    OtcRequest, OtcOffer, OtcOfferEvent, OtcContract, Membership, BidderSanction,
    WarehouseReceipt, WarehouseReceiptFarm, WarehouseReceiptMeasurement, Crop, CropVariety, Grade,
    OPEN_RECEIPT_STATUSES, otc_available_kg, otc_reserved_kg,
)
from app.utils.decorators import admin_required, current_user_id
from app.utils.serials_utils import serial_from_id

bp = Blueprint('otc', __name__, url_prefix='/api/otc')

ZERO = Decimal('0')
RECEIPT_PREFIX = 'WR-'
COMMISSION_RATE = Decimal(os.getenv('OTC_COMMISSION_RATE', '0'))      # 0.015 = 1.5 %
DEFAULT_BLOCK_DAYS = int(os.getenv('OTC_DEFAULT_BLOCK_DAYS', '90'))
MAX_PAYMENT_DAYS = 30
CURRENCIES = ('UGX', 'USD', 'KES', 'TZS', 'RWF', 'EUR')
DEPOSITOR_TYPE_FOR = {'trader': 'trader', 'cooperative': 'cooperative'}


# ── Helpers ──────────────────────────────────────────────────────────────────

def _uid():
    """Current user id as an int: the JWT may carry it as a string, and the
    ownership checks below compare it with integer columns."""
    v = current_user_id()
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _dec(value, label, minimum=None):
    if value in (None, ''):
        return None, f'{label} is required'
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None, f'{label} must be a number'
    if minimum is not None and d < minimum:
        return None, f'{label} must be at least {minimum}'
    return d, None


def _member_check(uid):
    """(membership, error message). OTC is for active, verified members only."""
    m = Membership.query.filter_by(user_id=uid).first()
    if not m:
        return None, 'OTC trading is open to 2tume members. Apply for membership first.'
    if not m.is_active():
        return None, 'Your membership is not active.'
    if not m.is_verified:
        return None, 'Your membership profile must be verified before you can trade OTC.'
    return m, None


def _require_member():
    m, err = _member_check(_uid())
    return m, ((jsonify({'msg': err, 'code': 'not_member'}), 403) if err else None)


def _event(offer, side, action, qty=None, price=None, note=None):
    db.session.add(OtcOfferEvent(offer_id=offer.id, actor_user_id=_uid(), side=side,
                                 action=action, quantity_kg=qty, price_per_kg=price,
                                 note=(str(note).strip()[:500] if note else None)))


def _receipt_for_trade(receipt_id=None, serial=None):
    q = WarehouseReceipt.query
    r = q.get(receipt_id) if receipt_id else q.filter_by(serial=(serial or '').strip().upper()).first()
    if not r:
        return None, 'Warehouse receipt not found'
    if r.status not in OPEN_RECEIPT_STATUSES or r.status == 'pledged':
        return None, f'Receipt {r.serial} cannot be traded (status: {r.status})'
    if not r.depositor_user_id:
        return None, f'Receipt {r.serial} is not linked to a member account yet'
    return r, None


def _create_contract(offer):
    """Acceptance: freeze the terms, reserve the weight. Caller commits."""
    r = WarehouseReceipt.query.filter_by(id=offer.receipt_id).with_for_update().first()
    available = otc_available_kg(r)
    if offer.quantity_kg > available:
        return None, f'Only {available} kg are still available on receipt {r.serial}'
    total = (offer.quantity_kg * offer.price_per_kg).quantize(Decimal('0.01'))
    commission = (total * COMMISSION_RATE).quantize(Decimal('0.01'))
    buyer_m = Membership.query.filter_by(user_id=offer.buyer_user_id).first()
    seller_m = Membership.query.filter_by(user_id=offer.seller_user_id).first()
    now = datetime.utcnow()
    c = OtcContract(
        offer_id=offer.id, request_id=offer.request_id, receipt_id=r.id,
        buyer_user_id=offer.buyer_user_id, seller_user_id=offer.seller_user_id,
        buyer_name=buyer_m.display_name() if buyer_m else None,
        seller_name=seller_m.display_name() if seller_m else r.depositor_name,
        receipt_serial=r.serial, commodity=r.crop.name if r.crop else None,
        grade=r.grade.grade_value if r.grade else None, warehouse_name=r.store.name if r.store else None,
        quantity_kg=offer.quantity_kg, price_per_kg=offer.price_per_kg, currency=offer.currency,
        total_amount=total, commission_rate=COMMISSION_RATE, commission_amount=commission,
        status='awaiting_payment', accepted_at=now,
        payment_due_at=now + timedelta(days=offer.payment_days or 3),
    )
    db.session.add(c)
    db.session.flush()
    c.number = serial_from_id('OTC-', c.id)
    return c, None


def _transfer_title(contract, admin_id):
    """Issue a child receipt to the buyer and reduce the seller's receipt."""
    r = WarehouseReceipt.query.filter_by(id=contract.receipt_id).with_for_update().first()
    qty = contract.quantity_kg
    reserved_by_others = otc_reserved_kg(r.id, exclude_contract_id=contract.id)
    if r.remaining_weight_kg - reserved_by_others < qty:
        return None, f'Receipt {r.serial} no longer holds {qty} kg'
    buyer_m = Membership.query.filter_by(user_id=contract.buyer_user_id).first()
    ratio = (qty / r.net_weight_kg) if r.net_weight_kg else Decimal('1')
    child = WarehouseReceipt(
        store_id=r.store_id,
        depositor_type=DEPOSITOR_TYPE_FOR.get(buyer_m.category if buyer_m else '', 'other'),
        depositor_name=(contract.buyer_name or (buyer_m.display_name() if buyer_m else 'Buyer'))[:255],
        depositor_user_id=contract.buyer_user_id,
        crop_id=r.crop_id, variety_id=r.variety_id, grade_id=r.grade_id,
        gross_weight_kg=((r.gross_weight_kg or qty) * ratio).quantize(Decimal('0.001')),
        net_weight_kg=qty, released_weight_kg=ZERO, transferred_weight_kg=ZERO,
        price_per_kg=contract.price_per_kg, currency=contract.currency, status='issued',
        quality_note=f'Transferred from {r.serial} under OTC contract {contract.number}.',
        received_at=r.received_at, created_by=admin_id, parent_receipt_id=r.id,
    )
    db.session.add(child)
    db.session.flush()
    child.serial = serial_from_id(RECEIPT_PREFIX, child.id)
    # Same quality, same farms (pro rata): traceability survives the sale.
    for m in r.measurements:
        db.session.add(WarehouseReceiptMeasurement(receipt_id=child.id, parameter_id=m.parameter_id,
                                                   value_number=m.value_number, value_text=m.value_text))
    for f in r.farms:
        db.session.add(WarehouseReceiptFarm(receipt_id=child.id, farm_id=f.farm_id, farm_name=f.farm_name,
                                            weight_kg=((f.weight_kg or ZERO) * ratio).quantize(Decimal('0.001'))))
    r.transferred_weight_kg = (r.transferred_weight_kg or ZERO) + qty
    if r.remaining_weight_kg <= ZERO:
        r.status = 'sold'
    r.date_updated = datetime.utcnow()
    return child, None


# ── Eligibility ──────────────────────────────────────────────────────────────

@bp.route('/me', methods=['GET'])
@jwt_required()
def me():
    m, err = _member_check(_uid())
    return jsonify({'eligible': err is None, 'reason': err,
                    'member': m.public_dict() if m else None,
                    'commission_rate': float(COMMISSION_RATE)})


# ── Buy requests ─────────────────────────────────────────────────────────────

@bp.route('/requests', methods=['GET'])
@jwt_required()
def list_requests():
    _, denied = _require_member()
    if denied:
        return denied
    uid = _uid()
    q = OtcRequest.query.filter(OtcRequest.status == 'open',
                                or_(OtcRequest.expires_at.is_(None), OtcRequest.expires_at > datetime.utcnow()))
    if request.args.get('mine'):
        q = OtcRequest.query.filter(OtcRequest.buyer_user_id == uid)
    if request.args.get('crop_id'):
        q = q.filter(OtcRequest.crop_id == request.args.get('crop_id', type=int))
    rows = q.order_by(OtcRequest.date_created.desc()).limit(200).all()
    return jsonify([r.to_dict(viewer_id=uid) for r in rows])


@bp.route('/requests', methods=['POST'])
@jwt_required()
def create_request():
    _, denied = _require_member()
    if denied:
        return denied
    data = request.get_json() or {}
    crop = Crop.query.get(data.get('crop_id')) if data.get('crop_id') else None
    if not crop:
        return jsonify({'msg': 'Please choose a commodity'}), 400
    qty, err = _dec(data.get('quantity_kg'), 'Quantity', Decimal('1'))
    if err:
        return jsonify({'msg': err}), 400
    price = None
    if data.get('price_per_kg') not in (None, ''):
        price, err = _dec(data.get('price_per_kg'), 'Target price', Decimal('0.01'))
        if err:
            return jsonify({'msg': err}), 400
    variety = CropVariety.query.get(data.get('variety_id')) if data.get('variety_id') else None
    grade = Grade.query.get(data.get('grade_id')) if data.get('grade_id') else None
    if variety and variety.crop_id != crop.id:
        return jsonify({'msg': 'That variety belongs to another commodity'}), 400
    if grade and grade.crop_id != crop.id:
        return jsonify({'msg': 'That grade belongs to another commodity'}), 400
    currency = (data.get('currency') or 'UGX').upper()
    if currency not in CURRENCIES:
        return jsonify({'msg': f'Currency must be one of {", ".join(CURRENCIES)}'}), 400
    try:
        payment_days = max(1, min(MAX_PAYMENT_DAYS, int(data.get('payment_days') or 3)))
        expires_days = int(data.get('expires_days') or 14)
    except (TypeError, ValueError):
        return jsonify({'msg': 'Days must be whole numbers'}), 400

    r = OtcRequest(buyer_user_id=_uid(), crop_id=crop.id,
                   variety_id=variety.id if variety else None, grade_id=grade.id if grade else None,
                   quantity_kg=qty, price_per_kg=price, currency=currency,
                   delivery_location=(data.get('delivery_location') or '').strip()[:255] or None,
                   payment_days=payment_days, notes=(data.get('notes') or '').strip() or None,
                   status='open',
                   expires_at=datetime.utcnow() + timedelta(days=max(1, min(90, expires_days))))
    db.session.add(r)
    db.session.flush()
    r.number = serial_from_id('RFQ-', r.id)
    db.session.commit()
    return jsonify({'msg': f'Buy request {r.number} published', 'request': r.to_dict(viewer_id=_uid())}), 201


@bp.route('/requests/<int:id>/cancel', methods=['POST'])
@jwt_required()
def cancel_request(id):
    r = OtcRequest.query.get_or_404(id)
    if r.buyer_user_id != _uid():
        return jsonify({'msg': 'Only the buyer can cancel this request'}), 403
    if r.status != 'open':
        return jsonify({'msg': f'This request is already {r.status}'}), 409
    r.status = 'cancelled'
    # Open negotiations on it end too; signed contracts are not affected.
    for o in r.offers:
        if o.status == 'pending':
            o.status = 'withdrawn'
            _event(o, 'buyer', 'withdraw', note='Buy request cancelled')
    db.session.commit()
    return jsonify({'msg': 'Buy request cancelled', 'request': r.to_dict(viewer_id=_uid())})


# ── Receipts I can sell ──────────────────────────────────────────────────────

@bp.route('/receipts/mine', methods=['GET'])
@jwt_required()
def my_receipts():
    _, denied = _require_member()
    if denied:
        return denied
    rows = WarehouseReceipt.query.filter(
        WarehouseReceipt.depositor_user_id == _uid(),
        WarehouseReceipt.status.in_(OPEN_RECEIPT_STATUSES),
    ).order_by(WarehouseReceipt.received_at.desc()).all()
    out = []
    for r in rows:
        d = r.to_dict()
        d['available_kg'] = float(otc_available_kg(r))
        d['reserved_kg'] = float(otc_reserved_kg(r.id))
        out.append(d)
    return jsonify(out)


# ── Offers (negotiations) ────────────────────────────────────────────────────

@bp.route('/offers', methods=['GET'])
@jwt_required()
def my_offers():
    uid = _uid()
    rows = OtcOffer.query.filter(or_(OtcOffer.buyer_user_id == uid, OtcOffer.seller_user_id == uid)) \
        .order_by(OtcOffer.date_updated.desc()).limit(200).all()
    return jsonify([o.to_dict(viewer_id=uid) for o in rows])


@bp.route('/offers', methods=['POST'])
@jwt_required()
def create_offer():
    """Two ways in:
       · seller answers a buy request: {request_id, receipt_id, quantity_kg, price_per_kg, note}
       · buyer makes a direct offer on a receipt: {receipt_serial, quantity_kg, price_per_kg, payment_days, note}
    """
    _, denied = _require_member()
    if denied:
        return denied
    uid = _uid()
    data = request.get_json() or {}
    qty, err = _dec(data.get('quantity_kg'), 'Quantity', Decimal('1'))
    if err:
        return jsonify({'msg': err}), 400
    price, err = _dec(data.get('price_per_kg'), 'Price per kg', Decimal('0.01'))
    if err:
        return jsonify({'msg': err}), 400

    if data.get('request_id'):
        req = OtcRequest.query.get_or_404(data.get('request_id'))
        if req.effective_status != 'open':
            return jsonify({'msg': 'This buy request is no longer open'}), 409
        if req.buyer_user_id == uid:
            return jsonify({'msg': 'You cannot answer your own buy request'}), 400
        receipt, err = _receipt_for_trade(receipt_id=data.get('receipt_id'))
        if err:
            return jsonify({'msg': err}), 400
        if receipt.depositor_user_id != uid:
            return jsonify({'msg': 'You can only offer receipts you hold'}), 403
        if receipt.crop_id != req.crop_id:
            return jsonify({'msg': 'This receipt is for another commodity'}), 400
        buyer_id, seller_id, turn, side = req.buyer_user_id, uid, 'buyer', 'seller'
        currency, payment_days, request_id = req.currency, req.payment_days, req.id
    else:
        receipt, err = _receipt_for_trade(serial=data.get('receipt_serial'))
        if err:
            return jsonify({'msg': err}), 400
        if receipt.depositor_user_id == uid:
            return jsonify({'msg': 'This receipt is yours'}), 400
        _, seller_err = _member_check(receipt.depositor_user_id)
        if seller_err:
            return jsonify({'msg': 'The holder of this receipt cannot trade OTC yet'}), 409
        buyer_id, seller_id, turn, side = uid, receipt.depositor_user_id, 'seller', 'buyer'
        currency = (data.get('currency') or receipt.currency or 'UGX').upper()
        try:
            payment_days = max(1, min(MAX_PAYMENT_DAYS, int(data.get('payment_days') or 3)))
        except (TypeError, ValueError):
            return jsonify({'msg': 'Payment days must be a whole number'}), 400
        request_id = None

    available = otc_available_kg(receipt)
    if qty > available:
        return jsonify({'msg': f'Only {available} kg are available on receipt {receipt.serial}'}), 400
    if OtcOffer.query.filter_by(receipt_id=receipt.id, buyer_user_id=buyer_id, status='pending').first():
        return jsonify({'msg': 'A negotiation on this receipt is already open between you. Continue it instead.'}), 409

    offer = OtcOffer(request_id=request_id, receipt_id=receipt.id, buyer_user_id=buyer_id, seller_user_id=seller_id,
                     quantity_kg=qty, price_per_kg=price, currency=currency, payment_days=payment_days,
                     status='pending', turn=turn)
    db.session.add(offer)
    db.session.flush()
    _event(offer, side, 'offer', qty, price, data.get('note'))
    db.session.commit()
    return jsonify({'msg': 'Offer sent', 'offer': offer.to_dict(viewer_id=uid)}), 201


def _offer_for_move(id, must_be_my_turn=True):
    offer = OtcOffer.query.get_or_404(id)
    uid = _uid()
    side = offer.side_of(uid)
    if not side:
        return None, None, (jsonify({'msg': 'This negotiation is not yours'}), 403)
    if offer.status != 'pending':
        return None, None, (jsonify({'msg': f'This negotiation is already {offer.status}'}), 409)
    if must_be_my_turn and offer.turn != side:
        return None, None, (jsonify({'msg': 'Waiting for the other party to answer'}), 409)
    if not must_be_my_turn and offer.turn == side:
        return None, None, (jsonify({'msg': 'It is your turn: accept, reject or counter instead'}), 409)
    _, err = _member_check(uid)
    if err:
        return None, None, (jsonify({'msg': err, 'code': 'not_member'}), 403)
    return offer, side, None


@bp.route('/offers/<int:id>/counter', methods=['POST'])
@jwt_required()
def counter_offer(id):
    offer, side, denied = _offer_for_move(id)
    if denied:
        return denied
    data = request.get_json() or {}
    qty, err = _dec(data.get('quantity_kg', offer.quantity_kg), 'Quantity', Decimal('1'))
    if err:
        return jsonify({'msg': err}), 400
    price, err = _dec(data.get('price_per_kg'), 'Price per kg', Decimal('0.01'))
    if err:
        return jsonify({'msg': err}), 400
    available = otc_available_kg(offer.receipt)
    if qty > available:
        return jsonify({'msg': f'Only {available} kg are available on receipt {offer.receipt.serial}'}), 400
    offer.quantity_kg, offer.price_per_kg = qty, price
    offer.turn = 'seller' if side == 'buyer' else 'buyer'
    _event(offer, side, 'counter', qty, price, data.get('note'))
    db.session.commit()
    return jsonify({'msg': 'Counter-offer sent', 'offer': offer.to_dict(viewer_id=_uid())})


@bp.route('/offers/<int:id>/accept', methods=['POST'])
@jwt_required()
def accept_offer(id):
    offer, side, denied = _offer_for_move(id)
    if denied:
        return denied
    _, other_err = _member_check(offer.buyer_user_id if side == 'seller' else offer.seller_user_id)
    if other_err:
        return jsonify({'msg': 'The other party is no longer an active member'}), 409
    contract, err = _create_contract(offer)
    if err:
        db.session.rollback()
        return jsonify({'msg': err}), 409
    offer.status = 'accepted'
    _event(offer, side, 'accept', offer.quantity_kg, offer.price_per_kg, (request.get_json(silent=True) or {}).get('note'))
    db.session.commit()
    return jsonify({'msg': f'Deal agreed: contract {contract.number}', 'offer': offer.to_dict(viewer_id=_uid()),
                    'contract': contract.to_dict(viewer_id=_uid())}), 201


@bp.route('/offers/<int:id>/reject', methods=['POST'])
@jwt_required()
def reject_offer(id):
    offer, side, denied = _offer_for_move(id)
    if denied:
        return denied
    offer.status = 'rejected'
    _event(offer, side, 'reject', note=(request.get_json(silent=True) or {}).get('note'))
    db.session.commit()
    return jsonify({'msg': 'Offer rejected', 'offer': offer.to_dict(viewer_id=_uid())})


@bp.route('/offers/<int:id>/withdraw', methods=['POST'])
@jwt_required()
def withdraw_offer(id):
    offer, side, denied = _offer_for_move(id, must_be_my_turn=False)
    if denied:
        return denied
    offer.status = 'withdrawn'
    _event(offer, side, 'withdraw', note=(request.get_json(silent=True) or {}).get('note'))
    db.session.commit()
    return jsonify({'msg': 'Offer withdrawn', 'offer': offer.to_dict(viewer_id=_uid())})


# ── Contracts ────────────────────────────────────────────────────────────────

@bp.route('/contracts', methods=['GET'])
@jwt_required()
def my_contracts():
    uid = _uid()
    rows = OtcContract.query.filter(or_(OtcContract.buyer_user_id == uid, OtcContract.seller_user_id == uid)) \
        .order_by(OtcContract.date_created.desc()).all()
    return jsonify([c.to_dict(viewer_id=uid) for c in rows])


@bp.route('/contracts/<int:id>', methods=['GET'])
@jwt_required()
def get_contract(id):
    from app.utils.decorators import load_current_user
    c = OtcContract.query.get_or_404(id)
    user = load_current_user()
    if not c.side_of(_uid()) and not (user and user.is_admin):
        return jsonify({'msg': 'This contract is not yours'}), 403
    return jsonify(c.to_dict(viewer_id=_uid(), for_admin=bool(user and user.is_admin)))


# ── Admin ────────────────────────────────────────────────────────────────────

@bp.route('/admin/overview', methods=['GET'])
@admin_required
def admin_overview():
    counts = dict(db.session.query(OtcContract.status, db.func.count(OtcContract.id))
                  .group_by(OtcContract.status).all())
    overdue = sum(1 for c in OtcContract.query.filter_by(status='awaiting_payment').all() if c.is_overdue)
    return jsonify({
        'contracts': counts,
        'overdue': overdue,
        'open_requests': OtcRequest.query.filter_by(status='open').count(),
        'open_offers': OtcOffer.query.filter_by(status='pending').count(),
        'settled_value': {cur: float(v) for cur, v in db.session.query(
            OtcContract.currency, db.func.sum(OtcContract.total_amount))
            .filter(OtcContract.status == 'settled').group_by(OtcContract.currency).all()},
        'commission_rate': float(COMMISSION_RATE),
    })


@bp.route('/admin/contracts', methods=['GET'])
@admin_required
def admin_contracts():
    q = OtcContract.query
    status = request.args.get('status')
    if status == 'overdue':
        q = q.filter(OtcContract.status == 'awaiting_payment', OtcContract.payment_due_at < datetime.utcnow())
    elif status:
        q = q.filter(OtcContract.status == status)
    return jsonify([c.to_dict(for_admin=True) for c in q.order_by(OtcContract.date_created.desc()).all()])


@bp.route('/admin/offers', methods=['GET'])
@admin_required
def admin_offers():
    q = OtcOffer.query
    if request.args.get('status'):
        q = q.filter(OtcOffer.status == request.args.get('status'))
    return jsonify([o.to_dict(for_admin=True) for o in q.order_by(OtcOffer.date_updated.desc()).limit(300).all()])


@bp.route('/admin/contracts/<int:id>/settle', methods=['POST'])
@admin_required
def admin_settle(id):
    """Payment received: transfer the weight to the buyer under a new receipt."""
    c = OtcContract.query.get_or_404(id)
    if c.status != 'awaiting_payment':
        return jsonify({'msg': f'This contract is {c.status}'}), 409
    data = request.get_json() or {}
    reference = (data.get('payment_reference') or '').strip()
    if not reference:
        return jsonify({'msg': 'Enter the payment reference (bank or mobile money transaction)'}), 400
    child, err = _transfer_title(c, _uid())
    if err:
        db.session.rollback()
        return jsonify({'msg': err}), 409
    now = datetime.utcnow()
    c.status, c.paid_at, c.payment_reference = 'settled', now, reference[:120]
    c.settled_at, c.settled_by, c.new_receipt_id = now, _uid(), child.id
    if c.request_id:
        req = OtcRequest.query.get(c.request_id)
        if req and req.status == 'open' and req.contracted_kg() >= req.quantity_kg:
            req.status = 'closed'
    db.session.commit()
    return jsonify({'msg': f'Settled: {c.quantity_kg} kg transferred to {c.buyer_name} under receipt {child.serial}',
                    'contract': c.to_dict(for_admin=True)})


@bp.route('/admin/contracts/<int:id>/cancel', methods=['POST'])
@admin_required
def admin_cancel(id):
    c = OtcContract.query.get_or_404(id)
    if c.status != 'awaiting_payment':
        return jsonify({'msg': f'This contract is {c.status}'}), 409
    reason = ((request.get_json() or {}).get('reason') or '').strip()
    if not reason:
        return jsonify({'msg': 'Please give a reason: both parties will see it'}), 400
    c.status, c.cancel_reason = 'cancelled', reason[:500]
    db.session.commit()
    return jsonify({'msg': 'Contract cancelled; the weight is available again', 'contract': c.to_dict(for_admin=True)})


@bp.route('/admin/contracts/<int:id>/default', methods=['POST'])
@admin_required
def admin_default(id):
    """The buyer did not pay in time: end the contract and sanction them."""
    c = OtcContract.query.get_or_404(id)
    if c.status != 'awaiting_payment':
        return jsonify({'msg': f'This contract is {c.status}'}), 409
    note = ((request.get_json() or {}).get('note') or '').strip()
    c.status = 'defaulted'
    c.cancel_reason = (note or 'Payment not received in time')[:500]
    db.session.add(BidderSanction(
        user_id=c.buyer_user_id, reason='payment_default',
        note=f'OTC contract {c.number} not paid. {note}'.strip()[:500],
        blocked_until=datetime.utcnow() + timedelta(days=DEFAULT_BLOCK_DAYS) if DEFAULT_BLOCK_DAYS > 0 else None,
        is_active=True, created_by=_uid(),
    ))
    db.session.commit()
    return jsonify({'msg': f'Contract marked as defaulted; the buyer is blocked for {DEFAULT_BLOCK_DAYS} days',
                    'contract': c.to_dict(for_admin=True)})
