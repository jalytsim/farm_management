# app/routes/api_charges.py
# =============================================================================
#  Paiements à montant libre pour les applications partenaires (2tume…).
#
#  L'API des fonctionnalités (/api/payments/initiate…) prend le prix en base :
#  elle ne sait pas faire payer « ce lot à 12 430 USD » ni « cette adhésion ».
#  Ici, c'est le SERVEUR du partenaire qui fixe le montant, authentifié par sa
#  clé (PAYMENT_PARTNERS, en-tête X-Payment-Key). Le navigateur ne reçoit que
#  le jeton public de la charge : il peut la payer, pas en changer le montant.
#
#  Serveur du partenaire (X-Payment-Key)
#    POST /api/payments/charges                  créer (idempotent par `reference`)
#    GET  /api/payments/charges                  lister ses charges
#    GET  /api/payments/charges/<id>             état (revérifie les tentatives en cours)
#    POST /api/payments/charges/<id>/cancel      annuler une charge non payée
#
#  Navigateur (jeton public de la charge)
#    GET  /api/payments/charges/c/<token>                  montant, description, moyens
#    POST /api/payments/charges/c/<token>/mobile-money     { phone_number }
#    POST /api/payments/charges/c/<token>/dpo              { phone_number, email }
#    GET  /api/payments/charges/c/<token>/cybersource      { enabled, test_mode, currencies }
#    GET  /api/payments/charges/c/<token>/cybersource/quote?currency=EUR
#    POST /api/payments/charges/c/<token>/cybersource/initiate   { currency }
#    POST /api/payments/charges/c/<token>/cybersource/complete   { txn_id, transient_token, email? }
#    GET  /api/payments/charges/c/<token>/status[?txn_id=]  pending | paid | failed | expired
#    GET  /api/payments/charges/c/<token>/dpo-return        retour DPO → return_url du partenaire
#
#  Quand une charge passe à « paid », le partenaire est prévenu par un POST
#  signé sur son callback_url (X-Nkusu-Signature: sha256=<hmac du corps avec sa
#  clé>). Le webhook peut échouer : le partenaire doit aussi pouvoir relire
#  GET /charges/<id>, qui fait foi.
# =============================================================================

import hashlib
import hmac
import json
import logging
import secrets
import time
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode, urlsplit

import requests
from flask import Blueprint, current_app, jsonify, redirect, request

from app.models import PaymentCharge, PaymentChargeAttempt, db
from app.utils.dpo_payment import DPOPayment
from app.utils.fx import MOBILE_MONEY_CURRENCY, convert, to_ugx
from app.utils.site_url import site_url

logger = logging.getLogger(__name__)

bp = Blueprint('api_charges', __name__, url_prefix='/api/payments/charges')

DEFAULT_EXPIRY_HOURS = 24
MAX_EXPIRY_HOURS = 24 * 90
MOBILE_RECHECK_SECONDS = 4
DPO_RECHECK_SECONDS = 8          # en dessous, DPO répond 429
CALLBACK_TIMEOUT = 6


# ── Partenaire ───────────────────────────────────────────────────────────────

def _partner():
    """Nom du partenaire dont la clé est dans X-Payment-Key, sinon None."""
    key = (request.headers.get('X-Payment-Key') or '').strip()
    if not key:
        return None
    for name, secret in current_app.config.get('PAYMENT_PARTNERS', {}).items():
        if hmac.compare_digest(secret, key):
            return name
    return None


def _partner_or_401():
    name = _partner()
    if not name:
        return None, (jsonify({"error": "Invalid or missing X-Payment-Key"}), 401)
    return name, None


def sign(body_bytes, secret):
    return 'sha256=' + hmac.new(secret.encode(), body_bytes, hashlib.sha256).hexdigest()


def _accepted_currencies():
    cfg = current_app.config
    return {MOBILE_MONEY_CURRENCY, *cfg.get('SUPPORTED_CURRENCIES', []), *cfg.get('CYBERSOURCE_CURRENCIES', [])}


def _clean(value, max_len):
    value = str(value).strip() if value is not None else ''
    return value[:max_len] or None


def _http_url(value):
    value = _clean(value, 500)
    if value and urlsplit(value).scheme not in ('http', 'https'):
        return None
    return value


# ── Paiement confirmé ────────────────────────────────────────────────────────

def _notify_partner(charge):
    """Webhook signé vers le partenaire. Best effort : il peut aussi relire la charge."""
    secret = current_app.config.get('PAYMENT_PARTNERS', {}).get(charge.partner)
    if not charge.callback_url or not secret or charge.callback_sent_at:
        return
    body = json.dumps({"event": "charge.paid", "charge": charge.to_partner()},
                      sort_keys=True, separators=(',', ':')).encode()
    try:
        res = requests.post(charge.callback_url, data=body, timeout=CALLBACK_TIMEOUT, headers={
            'Content-Type': 'application/json', 'X-Nkusu-Signature': sign(body, secret)})
        if 200 <= res.status_code < 300:
            charge.callback_sent_at = datetime.utcnow()
            db.session.commit()
        else:
            logger.warning("[Charges] callback %s for charge %s answered %s",
                           charge.callback_url, charge.id, res.status_code)
    except requests.RequestException:
        logger.exception("[Charges] callback failed for charge %s", charge.id)


def _mark_paid(attempt):
    """Tentative réussie → charge payée. Idempotent (verrou de ligne)."""
    charge = PaymentCharge.query.filter_by(id=attempt.charge_id).with_for_update().first()
    attempt.status = 'success'
    attempt.verified_at = attempt.verified_at or datetime.utcnow()
    newly_paid = charge.status != 'paid'
    if newly_paid:
        # Payé même si la charge avait expiré ou été annulée entre-temps :
        # l'argent est pris, le partenaire doit le savoir.
        charge.status = 'paid'
        charge.paid_method = attempt.method
        charge.paid_amount = attempt.amount
        charge.paid_currency = attempt.currency
        charge.paid_at = datetime.utcnow()
    db.session.commit()
    if newly_paid:
        logger.info("[Charges] charge %s (%s %s) paid by %s", charge.id, charge.partner,
                    charge.reference, attempt.method)
    _notify_partner(charge)
    return charge


def _recent(attempt, seconds):
    return attempt.last_checked_at and (datetime.utcnow() - attempt.last_checked_at).total_seconds() < seconds


def _refresh_attempt(attempt):
    """Demande l'état d'une tentative en cours au prestataire. Ne lève jamais."""
    if attempt.status != 'pending':
        return
    try:
        if attempt.method == 'mobile_money':
            if _recent(attempt, MOBILE_RECHECK_SECONDS):
                return
            attempt.last_checked_at = datetime.utcnow()
            res = requests.get(f"{current_app.config['MOBILE_MONEY_STATUS_URL']}/{attempt.txn_id}",
                               verify=current_app.config['MOBILE_MONEY_VERIFY_SSL'], timeout=15)
            text = res.text.strip().lower()
            if 'success' in text or 'confirmed' in text:
                _mark_paid(attempt)
                return
            if 'failed' in text or 'rejected' in text:
                attempt.status = 'failed'
            db.session.commit()
        elif attempt.method == 'dpo' and attempt.dpo_trans_token:
            if _recent(attempt, DPO_RECHECK_SECONDS):
                return
            attempt.last_checked_at = datetime.utcnow()
            db.session.commit()
            result = DPOPayment().verify_payment(attempt.dpo_trans_token)
            if result.get('success') and result.get('status') == 'verified':
                _mark_paid(attempt)
    except Exception:
        db.session.rollback()
        logger.exception("[Charges] refresh failed for attempt %s", attempt.txn_id)


def _refresh(charge):
    if charge.status == 'paid':
        return
    for attempt in list(charge.attempts):
        _refresh_attempt(attempt)
        if charge.status == 'paid':
            return


# ── API partenaire ───────────────────────────────────────────────────────────

@bp.route('', methods=['POST'])
def create_charge():
    """Body : { reference, description, amount, currency,
                customer: {name, phone, email}, return_url, callback_url,
                meta: {...}, expires_in_hours }"""
    partner, error = _partner_or_401()
    if error:
        return error
    data = request.get_json(silent=True) or {}

    reference = _clean(data.get('reference'), 100)
    description = _clean(data.get('description'), 255)
    currency = (_clean(data.get('currency'), 10) or '').upper()
    if not reference or not description:
        return jsonify({"error": "reference and description are required"}), 400
    try:
        amount = Decimal(str(data.get('amount'))).quantize(Decimal('0.01'))
    except (InvalidOperation, ValueError, TypeError):
        return jsonify({"error": "amount must be a number"}), 400
    if amount <= 0:
        return jsonify({"error": "amount must be greater than zero"}), 400
    if currency not in _accepted_currencies():
        return jsonify({"error": f"Unsupported currency: {currency or '(none)'}"}), 400
    try:
        hours = int(data.get('expires_in_hours') or DEFAULT_EXPIRY_HOURS)
    except (TypeError, ValueError):
        return jsonify({"error": "expires_in_hours must be a whole number"}), 400
    hours = max(1, min(hours, MAX_EXPIRY_HOURS))

    # Idempotence : rejouer la même demande rend la même charge.
    existing = (PaymentCharge.query.filter_by(partner=partner, reference=reference)
                .order_by(PaymentCharge.id.desc()).all())
    for charge in existing:
        if charge.status == 'paid':
            return jsonify(charge.to_partner()), 200
    for charge in existing:
        if charge.status == 'pending' and not charge.is_expired \
                and charge.amount == amount and charge.currency == currency:
            return jsonify(charge.to_partner()), 200
    for charge in existing:                 # montant changé : l'ancienne n'est plus payable
        if charge.status == 'pending':
            _refresh(charge)
            if charge.status == 'paid':
                return jsonify(charge.to_partner()), 200
            charge.status = 'cancelled'

    customer = data.get('customer') or {}
    meta = data.get('meta')
    charge = PaymentCharge(
        token=secrets.token_urlsafe(24),
        partner=partner,
        reference=reference,
        description=description,
        amount=amount,
        currency=currency,
        customer_name=_clean(customer.get('name'), 150),
        customer_phone=_clean(customer.get('phone'), 20),
        customer_email=_clean(customer.get('email'), 255),
        return_url=_http_url(data.get('return_url')),
        callback_url=_http_url(data.get('callback_url')),
        meta=meta if isinstance(meta, dict) else None,
        expires_at=datetime.utcnow() + timedelta(hours=hours),
    )
    db.session.add(charge)
    db.session.commit()
    return jsonify(charge.to_partner()), 201


@bp.route('', methods=['GET'])
def list_charges():
    partner, error = _partner_or_401()
    if error:
        return error
    query = PaymentCharge.query.filter_by(partner=partner)
    if request.args.get('status'):
        query = query.filter_by(status=request.args['status'])
    if request.args.get('reference'):
        query = query.filter_by(reference=request.args['reference'])
    limit = min(request.args.get('limit', 100, type=int) or 100, 500)
    charges = query.order_by(PaymentCharge.id.desc()).limit(limit).all()
    return jsonify([c.to_partner() for c in charges]), 200


def _own_charge(charge_id, partner):
    charge = PaymentCharge.query.get(charge_id)
    return charge if charge and charge.partner == partner else None


@bp.route('/<int:charge_id>', methods=['GET'])
def get_charge(charge_id):
    partner, error = _partner_or_401()
    if error:
        return error
    charge = _own_charge(charge_id, partner)
    if not charge:
        return jsonify({"error": "Charge not found"}), 404
    _refresh(charge)
    return jsonify(charge.to_partner()), 200


@bp.route('/<int:charge_id>/cancel', methods=['POST'])
def cancel_charge(charge_id):
    partner, error = _partner_or_401()
    if error:
        return error
    charge = _own_charge(charge_id, partner)
    if not charge:
        return jsonify({"error": "Charge not found"}), 404
    _refresh(charge)
    if charge.status == 'paid':
        return jsonify({"error": "This charge is already paid", "charge": charge.to_partner()}), 409
    charge.status = 'cancelled'
    db.session.commit()
    return jsonify(charge.to_partner()), 200


# ── API navigateur (jeton public) ────────────────────────────────────────────

def _payable(token):
    """(charge, None) si la charge peut encore être payée, sinon (charge|None, réponse d'erreur)."""
    charge = PaymentCharge.query.filter_by(token=token).first()
    if not charge:
        return None, (jsonify({"error": "Payment not found"}), 404)
    if charge.status == 'paid':
        return charge, (jsonify({"error": "This payment is already done", "status": "paid"}), 409)
    if charge.status == 'cancelled':
        return charge, (jsonify({"error": "This payment was cancelled", "status": "cancelled"}), 410)
    if charge.is_expired:
        return charge, (jsonify({"error": "This payment link has expired", "status": "expired"}), 410)
    return charge, None


def _new_txn_id(charge):
    # Chiffres seulement : la passerelle Mobile Money n'accepte pas les lettres.
    return f"{int(time.time() * 1000)}{charge.id % 100000:05d}{secrets.randbelow(100):02d}"


def _dpo_currency_amount(charge):
    """DPO prend la devise de la charge si elle est prise en charge, sinon l'USD."""
    if charge.currency in current_app.config.get('SUPPORTED_CURRENCIES', []):
        return charge.amount, charge.currency
    amount, _ = convert(charge.amount, charge.currency, 'USD')
    return amount, 'USD'


@bp.route('/c/<token>', methods=['GET'])
def public_charge(token):
    charge = PaymentCharge.query.filter_by(token=token).first()
    if not charge:
        return jsonify({"error": "Payment not found"}), 404
    data = charge.to_public()
    ugx, _ = to_ugx(charge.amount, charge.currency)
    data['methods'] = {
        'mobile_money': {'currency': MOBILE_MONEY_CURRENCY,
                         'amount': float(ugx) if ugx is not None else None},
        'dpo': bool(current_app.config.get('DPO_COMPANY_TOKEN')),
    }
    return jsonify(data), 200


@bp.route('/c/<token>/mobile-money', methods=['POST'])
def pay_mobile_money(token):
    charge, error = _payable(token)
    if error:
        return error
    data = request.get_json(silent=True) or {}
    msisdn = ''.join(ch for ch in str(data.get('phone_number') or '') if ch.isdigit())
    if len(msisdn) < 9:
        return jsonify({"error": "A valid phone number is required (international format, e.g. 2567…)"}), 400
    amount, _ = to_ugx(charge.amount, charge.currency)
    if amount is None:
        return jsonify({"error": f"No exchange rate for {charge.currency} today, please pay by card."}), 503

    attempt = PaymentChargeAttempt(charge_id=charge.id, method='mobile_money', txn_id=_new_txn_id(charge),
                                   amount=amount, currency=MOBILE_MONEY_CURRENCY, phone=msisdn)
    db.session.add(attempt)
    db.session.commit()
    try:
        res = requests.post(current_app.config['MOBILE_MONEY_API_URL'],
                            params={"amount": int(amount), "msisdn": msisdn, "txnId": attempt.txn_id},
                            verify=current_app.config['MOBILE_MONEY_VERIFY_SSL'], timeout=15)
    except requests.RequestException:
        logger.exception("[Charges] Mobile Money call failed for %s", attempt.txn_id)
        attempt.status = 'failed'
        db.session.commit()
        return jsonify({"error": "Mobile Money provider unreachable"}), 502
    if res.status_code >= 400:
        attempt.status = 'failed'
        db.session.commit()
        return jsonify({"error": res.text or "Mobile Money request rejected"}), 400
    return jsonify({"success": True, "txn_id": attempt.txn_id, "msg": res.text,
                    "amount": float(amount), "currency": MOBILE_MONEY_CURRENCY}), 200


def _backend_url(path):
    """URL absolue de ce backend (celle que DPO rappellera)."""
    parts = urlsplit(current_app.config['DPO_REDIRECT_URL'])
    return f"{parts.scheme}://{parts.netloc}{path}"


@bp.route('/c/<token>/dpo', methods=['POST'])
def pay_dpo(token):
    charge, error = _payable(token)
    if error:
        return error
    data = request.get_json(silent=True) or {}
    amount, currency = _dpo_currency_amount(charge)
    if amount is None:
        return jsonify({"error": f"No exchange rate for {charge.currency} today."}), 503

    attempt = PaymentChargeAttempt(charge_id=charge.id, method='dpo', txn_id=f"CHG-{charge.id}-{_new_txn_id(charge)}",
                                   amount=amount, currency=currency,
                                   phone=_clean(data.get('phone_number'), 20))
    db.session.add(attempt)
    db.session.commit()
    result = DPOPayment().create_payment_token(
        amount=float(amount), currency=currency, reference=attempt.txn_id,
        redirect_url=_backend_url(f"/api/payments/charges/c/{charge.token}/dpo-return"),
        back_url=_backend_url(f"/api/payments/charges/c/{charge.token}/dpo-return?cancelled=1"),
        customer_phone=data.get('phone_number') or charge.customer_phone or '',
        customer_email=data.get('email') or charge.customer_email or '',
        description=f"{charge.partner} - {charge.description}"[:250],
    )
    if not result.get('success'):
        attempt.status = 'failed'
        db.session.commit()
        return jsonify({"error": result.get('error') or "Card payment could not be started"}), 400
    attempt.dpo_trans_token = result['trans_token']
    attempt.provider_ref = result.get('trans_ref')
    db.session.commit()
    return jsonify({"success": True, "payment_url": result['payment_url'], "trans_token": result['trans_token'],
                    "txn_id": attempt.txn_id, "amount": float(amount), "currency": currency}), 200


@bp.route('/c/<token>/dpo-return', methods=['GET'])
def dpo_return(token):
    """DPO revient ici. On ne croit pas l'URL : on demande à DPO, puis on renvoie
    l'acheteur sur la page du partenaire, qui relira l'état."""
    charge = PaymentCharge.query.filter_by(token=token).first()
    if not charge:
        return redirect(f"{site_url()}/payment/error?error=Payment+not+found")
    trans_token = request.args.get('TransactionToken')
    if trans_token and not request.args.get('cancelled'):
        attempt = PaymentChargeAttempt.query.filter_by(charge_id=charge.id, dpo_trans_token=trans_token).first()
        if attempt:
            attempt.last_checked_at = None
            _refresh_attempt(attempt)
    params = {'charge': charge.token, 'status': charge.public_status()}
    if request.args.get('cancelled'):
        params['cancelled'] = '1'
    base = charge.return_url or f"{site_url()}/payment/success"
    return redirect(f"{base}{'&' if '?' in base else '?'}{urlencode(params)}")


@bp.route('/c/<token>/status', methods=['GET'])
def charge_status(token):
    charge = PaymentCharge.query.filter_by(token=token).first()
    if not charge:
        return jsonify({"error": "Payment not found"}), 404
    txn_id = request.args.get('txn_id')
    attempts = [a for a in charge.attempts if not txn_id or a.txn_id == txn_id]
    for attempt in attempts:
        _refresh_attempt(attempt)
        if charge.status == 'paid':
            break
    status = charge.public_status()
    if status == 'pending' and txn_id and attempts and attempts[0].status in ('failed', 'error'):
        status = 'failed'
    return jsonify({"status": status, "paid_method": charge.paid_method}), 200


# ── Cybersource (formulaire carte dans la page) ──────────────────────────────

def _cybersource_enabled():
    from app.routes.api_payments import _cybersource_allowed, _get_current_user_id
    return _cybersource_allowed(_get_current_user_id())


@bp.route('/c/<token>/cybersource', methods=['GET'])
def cybersource_info(token):
    if not PaymentCharge.query.filter_by(token=token).first():
        return jsonify({"error": "Payment not found"}), 404
    return jsonify({
        "enabled": _cybersource_enabled(),
        "test_mode": current_app.config.get('CYBERSOURCE_ENV') != 'production',
        "currencies": current_app.config.get('CYBERSOURCE_CURRENCIES', []),
    }), 200


def _card_amount(charge, currency):
    if currency == charge.currency:
        return charge.amount
    amount, _ = convert(charge.amount, charge.currency, currency)
    return amount


@bp.route('/c/<token>/cybersource/quote', methods=['GET'])
def cybersource_quote(token):
    charge = PaymentCharge.query.filter_by(token=token).first()
    if not charge:
        return jsonify({"error": "Payment not found"}), 404
    currency = (request.args.get('currency') or '').upper()
    if currency not in current_app.config.get('CYBERSOURCE_CURRENCIES', []):
        return jsonify({"error": f"Unsupported currency: {currency}"}), 400
    amount = _card_amount(charge, currency)
    if amount is None:
        return jsonify({"error": f"No exchange rate for {currency}"}), 503
    return jsonify({"amount": float(amount), "currency": currency}), 200


@bp.route('/c/<token>/cybersource/initiate', methods=['POST'])
def cybersource_initiate(token):
    from app.routes.api_payments import _cybersource_origin
    from app.utils.cybersource_payment import CybersourceError, create_capture_context
    charge, error = _payable(token)
    if error:
        return error
    if not _cybersource_enabled():
        return jsonify({"error": "Card payment (Cybersource) is not available"}), 403
    currency = ((request.get_json(silent=True) or {}).get('currency') or 'USD').upper()
    if currency not in current_app.config.get('CYBERSOURCE_CURRENCIES', []):
        return jsonify({"error": f"Unsupported currency: {currency}"}), 400
    amount = _card_amount(charge, currency)
    if amount is None:
        return jsonify({"error": f"No exchange rate for {currency}"}), 503

    attempt = PaymentChargeAttempt(charge_id=charge.id, method='cybersource',
                                   txn_id=f"CYBCHG-{charge.id}-{_new_txn_id(charge)}",
                                   amount=amount, currency=currency)
    db.session.add(attempt)
    db.session.commit()
    try:
        context = create_capture_context(amount, currency, _cybersource_origin())
    except (CybersourceError, requests.RequestException) as e:
        attempt.status = 'failed'
        db.session.commit()
        return jsonify({"error": str(e) if isinstance(e, CybersourceError) else "Card payment service unreachable"}), 502
    return jsonify({"success": True, "capture_context": context, "txn_id": attempt.txn_id,
                    "amount": float(amount), "currency": currency}), 200


@bp.route('/c/<token>/cybersource/complete', methods=['POST'])
def cybersource_complete(token):
    from app.utils.cybersource_payment import pay_with_transient_token
    data = request.get_json(silent=True) or {}
    txn_id, transient = data.get('txn_id'), data.get('transient_token')
    if not txn_id or not transient:
        return jsonify({"error": "txn_id and transient_token are required"}), 400
    charge = PaymentCharge.query.filter_by(token=token).first()
    if not charge:
        return jsonify({"error": "Payment not found"}), 404

    # Verrou : deux /complete simultanés ne débitent pas deux fois.
    attempt = (PaymentChargeAttempt.query
               .filter_by(charge_id=charge.id, txn_id=txn_id, method='cybersource')
               .with_for_update().first())
    if not attempt:
        db.session.rollback()
        return jsonify({"error": "Payment not found"}), 404
    if attempt.status == 'success':
        db.session.commit()
        return jsonify({"success": True, "status": "paid"}), 200
    if attempt.status != 'pending':
        db.session.commit()
        return jsonify({"success": False, "status": "failed",
                        "error": "This payment can no longer be completed, please start again."}), 409
    attempt.status = 'processing'
    db.session.commit()

    try:
        result = pay_with_transient_token(transient, attempt.amount, attempt.currency, txn_id,
                                          email=data.get('email') or charge.customer_email or None)
    except requests.RequestException:
        logger.exception("[Charges] Cybersource call failed for %s", txn_id)
        result = {'status': 'error', 'message': None, 'transaction_id': None}

    attempt.provider_ref = result.get('transaction_id') or attempt.provider_ref
    if result['status'] == 'paid':
        _mark_paid(attempt)
        return jsonify({"success": True, "status": "paid"}), 200
    if result['status'] == 'pending':
        attempt.status = 'review'
        db.session.commit()
        return jsonify({"success": False, "status": "pending",
                        "error": "Your payment is under review. It is confirmed once approved."}), 202
    if result['status'] == 'error':
        attempt.status = 'error'
        db.session.commit()
        return jsonify({"success": False, "status": "failed",
                        "error": "The card payment service had a problem and could not confirm your payment. "
                                 f"If your card was charged, contact support with reference {txn_id}."}), 502
    attempt.status = 'failed'
    db.session.commit()
    return jsonify({"success": False, "status": "failed",
                    "error": f"Payment declined{': ' + result['message'] if result.get('message') else ''}."}), 402
