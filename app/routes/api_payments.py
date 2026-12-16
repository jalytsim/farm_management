import logging
import traceback
from datetime import datetime

import requests
from flask import Blueprint, request, jsonify, redirect, current_app
from flask_jwt_extended import get_jwt_identity, verify_jwt_in_request, jwt_required

from app.utils.feature_payment_utils import (
    create_payment_attempt,
    has_user_access,
    has_guest_access,
    consume_feature_usage,
    payment_narrative,
)
from app.models import PaidFeatureAccess, FeaturePrice, db
from app.utils.dpo_payment import DPOPayment
from app.utils.fx import to_ugx
from app.utils.site_url import on_site, site_url

logger = logging.getLogger(__name__)

api_payments_bp = Blueprint('api_payments', __name__, url_prefix='/api/payments')


def _get_current_user_id():
    """Récupère l'ID utilisateur depuis le JWT si présent, sinon None (mode invité)."""
    try:
        verify_jwt_in_request(optional=True)
        identity = get_jwt_identity()
        return identity['id'] if isinstance(identity, dict) else identity
    except Exception as e:
        logger.debug("No valid JWT, continuing as guest: %s", e)
        return None


# ==================== PAIEMENTS MOBILE MONEY (NKUSU) ====================

@api_payments_bp.route('/initiate', methods=['POST'])
def initiate_payment():
    user_id = _get_current_user_id()
    data = request.get_json(silent=True)
    if not data:
        return jsonify({"error": "Invalid or missing JSON body"}), 400

    phone = data.get("phone_number")
    txn_id = data.get("txn_id")
    feature_name = data.get("feature_name")
    currency = data.get("currency")
    # ✅ agent_id (référent terrain guest, saisi dans StepUserInfo.jsx) — permet
    # de calculer le montant réellement facturé par agent (comptabilité), pas
    # seulement le nombre de rapports générés.
    agent_id = data.get("agent_id")

    if not phone or not txn_id or not feature_name:
        return jsonify({"error": "Missing required fields"}), 400

    try:
        payment, amount_or_error = create_payment_attempt(
            user_id=user_id,
            guest_phone_number=None if user_id else phone,
            feature_name=feature_name,
            txn_id=txn_id,
            payment_method='mobile_money',
            currency=currency,
            agent_id=agent_id,
        )
    except Exception:
        logger.exception("create_payment_attempt failed")
        return jsonify({"error": "Internal server error"}), 500

    if not payment:
        return jsonify({"error": amount_or_error}), 400

    url = current_app.config["MOBILE_MONEY_API_URL"]
    verify_ssl = current_app.config["MOBILE_MONEY_VERIFY_SSL"]

    try:
        res = requests.post(
            url,
            params={"amount": amount_or_error, "msisdn": phone, "txnId": txn_id},
            verify=verify_ssl,
            timeout=15,
        )
    except requests.RequestException:
        logger.exception("Mobile money API call failed for txn %s", txn_id)
        return jsonify({"error": "Payment provider unreachable"}), 502

    return jsonify({
        "status": res.status_code,
        "msg": res.text,
        "amount": float(amount_or_error),
        "currency": payment.currency,
        "narrative": payment.narrative,
        "user_type": "logged_in" if user_id else "guest",
    }), res.status_code


@api_payments_bp.route('/status/<txn_id>', methods=['GET'])
def check_payment_status(txn_id):
    url = f"{current_app.config['MOBILE_MONEY_STATUS_URL']}/{txn_id}"
    verify_ssl = current_app.config["MOBILE_MONEY_VERIFY_SSL"]

    try:
        res = requests.get(url, verify=verify_ssl, timeout=15)
    except requests.RequestException:
        logger.exception("Status check failed for txn %s", txn_id)
        return jsonify({"error": "Payment provider unreachable"}), 502

    status_text = res.text.strip().lower()

    if status_text == "expired":
        logger.info("Status 'expired' ignoré pour %s (non pris en charge par le fournisseur).", txn_id)
        return jsonify({"status": "ignored"}), 200

    payment = PaidFeatureAccess.query.filter_by(txn_id=txn_id).first()
    if payment:
        if "success" in status_text or "confirmed" in status_text:
            payment.payment_status = "success"
        elif "failed" in status_text or "rejected" in status_text:
            payment.payment_status = "failed"
        elif "pending" in status_text:
            payment.payment_status = "pending"
        else:
            payment.payment_status = "unknown"

        db.session.commit()

    return jsonify({"status": status_text}), 200


# ==================== PAIEMENTS DPO PAY ====================

@api_payments_bp.route('/dpo/initiate', methods=['POST'])
def initiate_dpo_payment():
    user_id = _get_current_user_id()
    logger.info("[DPO] Nouvelle requête de paiement, user_id=%s", user_id or "GUEST")

    data = request.get_json(silent=True)
    if not data:
        return jsonify({"error": "Invalid or missing JSON body"}), 400

    feature_name = data.get("feature_name")
    phone = data.get("phone_number", "")
    email = data.get("email", "")
    currency = data.get("currency") or current_app.config["DEFAULT_CURRENCY"]
    agent_id = data.get("agent_id")

    if not feature_name:
        return jsonify({"error": "Missing feature_name"}), 400

    txn_id = f"DPO-{user_id or 'GUEST'}-{int(datetime.now().timestamp())}"

    try:
        payment, amount = create_payment_attempt(
            user_id=user_id,
            guest_phone_number=None if user_id else phone,
            feature_name=feature_name,
            txn_id=txn_id,
            payment_method='dpo',
            currency=currency,
            agent_id=agent_id,
        )
    except Exception:
        logger.exception("create_payment_attempt failed for DPO")
        return jsonify({"error": "Internal server error"}), 500

    if not payment:
        return jsonify({"error": amount}), 400

    dpo = DPOPayment()

    result = dpo.create_payment_token(
        amount=amount,
        currency=payment.currency,   # devise réellement tarifée (peut différer de la demande)
        reference=txn_id,
        redirect_url=on_site(current_app.config["DPO_REDIRECT_URL"]),
        back_url=on_site(current_app.config["DPO_BACK_URL"]),
        customer_phone=phone,
        customer_email=email,
        description=f"Nkusu Services - {payment.narrative}",
    )

    if result['success']:
        payment.dpo_trans_token = result['trans_token']
        payment.dpo_trans_ref = result['trans_ref']
        db.session.commit()

        logger.info("[DPO] Token créé pour txn %s", txn_id)

        return jsonify({
            "success": True,
            "payment_url": result['payment_url'],
            "trans_token": result['trans_token'],
            "trans_ref": result['trans_ref'],
            "amount": float(amount),
            "currency": payment.currency,
            "txn_id": txn_id,
            "narrative": payment.narrative,
        }), 200

    logger.warning("[DPO] Échec création token: %s", result.get('error'))
    return jsonify({
        "success": False,
        "error": result['error'],
        "result_code": result.get('result_code'),
        "raw_response": result.get('raw'),
    }), 400


@api_payments_bp.route('/dpo/verify/<trans_token>', methods=['GET'])
def verify_dpo_payment(trans_token):
    """
    Vérifie le statut d'un paiement DPO.
    Retourne toujours 202 (pending) sauf si le paiement est définitivement payé (200).
    Ne retourne jamais d'échec pour éviter les faux négatifs dus aux 429 ou erreurs temporaires.
    """
    payment = PaidFeatureAccess.query.filter_by(dpo_trans_token=trans_token).first()

    if not payment:
        return jsonify({
            "success": False,
            "status": "pending",
            "message": "Payment record not found yet",
        }), 202

    if payment.payment_status == "success":
        return jsonify({"success": True, "status": "paid", "message": "Payment already confirmed"}), 200

    dpo = DPOPayment()
    try:
        verification = dpo.verify_payment(trans_token)
    except Exception:
        logger.exception("DPO verify_payment failed for %s", trans_token)
        return jsonify({"success": False, "status": "pending", "message": "Verification error, will retry"}), 202

    if verification.get("success") and verification.get("status") == "verified":
        payment.payment_status = "success"
        payment.verified_at = datetime.utcnow()
        db.session.commit()
        return jsonify({"success": True, "status": "paid"}), 200

    if verification.get("status") in ["error", "rate_limited"]:
        return jsonify({"success": False, "status": "pending", "message": "Temporary error, retrying later"}), 202

    return jsonify({"success": False, "status": "pending"}), 202


# ==================== PAIEMENTS CARTE CYBERSOURCE ====================
# Unified Checkout : le formulaire carte s'affiche dans la page (bibliothèque
# Cybersource), le numéro de carte ne passe jamais par nos serveurs. Le
# montant et la devise sont figés en base à l'initiation ; /complete débite
# toujours ce montant-là. L'id de transaction Cybersource est rangé dans
# PaidFeatureAccess.dpo_trans_ref (colonne de référence prestataire).

def _cybersource_origin():
    """Origine de la page qui affichera le formulaire, si elle est autorisée."""
    origin = (request.headers.get('Origin') or '').rstrip('/')
    allowed = [u.rstrip('/') for u in current_app.config['SITE_URLS']]
    if current_app.config.get('CYBERSOURCE_ENV') != 'production':
        allowed += current_app.config.get('CYBERSOURCE_DEV_ORIGINS', [])
    return origin if origin in allowed else site_url()


def _cybersource_allowed(user_id):
    """
    Clés de test (CYBERSOURCE_ENV != 'production') : la carte de test 4111…
    ouvrirait l'accès gratuitement, donc réservé aux admins connectés.
    En production : ouvert à tous (comptes et invités).
    """
    from app.models import User
    from app.utils.cybersource_payment import is_configured
    if not is_configured():
        return False
    if current_app.config.get('CYBERSOURCE_ENV') == 'production':
        return True
    user = User.query.get(user_id) if user_id else None
    return bool(user and user.is_admin)


@api_payments_bp.route('/cybersource/currencies', methods=['GET'])
def cybersource_currencies():
    return jsonify({
        "enabled": _cybersource_allowed(_get_current_user_id()),
        "test_mode": current_app.config.get('CYBERSOURCE_ENV') != 'production',
        "currencies": current_app.config.get("CYBERSOURCE_CURRENCIES", []),
    }), 200


@api_payments_bp.route('/cybersource/quote', methods=['GET'])
def cybersource_quote():
    """Montant carte d'une feature dans une devise : ?feature_name=reportcarbonguest&currency=EUR."""
    from app.utils.feature_payment_utils import card_amount
    currency = (request.args.get('currency') or '').upper()
    if currency not in current_app.config.get("CYBERSOURCE_CURRENCIES", []):
        return jsonify({"error": f"Unsupported currency: {currency}"}), 400
    feature = FeaturePrice.query.filter_by(feature_name=request.args.get('feature_name')).first()
    if not feature:
        return jsonify({"error": "Unknown feature"}), 404
    amount, error = card_amount(feature, currency)
    if amount is None:
        return jsonify({"error": error}), 503
    return jsonify({"amount": float(amount), "currency": currency}), 200


@api_payments_bp.route('/cybersource/initiate', methods=['POST'])
def initiate_cybersource_payment():
    from app.utils.cybersource_payment import CybersourceError, create_capture_context

    user_id = _get_current_user_id()
    if not _cybersource_allowed(user_id):
        return jsonify({"error": "Card payment (Cybersource) is not available"}), 403
    data = request.get_json(silent=True) or {}
    feature_name = data.get("feature_name")
    phone = data.get("phone_number", "")
    currency = (data.get("currency") or "USD").upper()
    if not feature_name:
        return jsonify({"error": "Missing feature_name"}), 400
    if not user_id and not phone:
        return jsonify({"error": "Phone number is required"}), 400

    txn_id = f"CYB-{user_id or 'GUEST'}-{int(datetime.now().timestamp() * 1000)}"
    try:
        payment, amount = create_payment_attempt(
            user_id=user_id,
            guest_phone_number=None if user_id else phone,
            feature_name=feature_name,
            txn_id=txn_id,
            payment_method='cybersource',
            currency=currency,
            agent_id=data.get("agent_id"),
        )
    except Exception:
        logger.exception("create_payment_attempt failed for Cybersource")
        return jsonify({"error": "Internal server error"}), 500
    if not payment:
        return jsonify({"error": amount}), 400

    try:
        capture_context = create_capture_context(payment.amount, payment.currency, _cybersource_origin())
    except (CybersourceError, requests.RequestException) as e:
        payment.payment_status = "failed"
        db.session.commit()
        return jsonify({"error": str(e) if isinstance(e, CybersourceError) else "Card payment service unreachable"}), 502

    return jsonify({
        "success": True,
        "capture_context": capture_context,
        "txn_id": txn_id,
        "amount": float(payment.amount),
        "currency": payment.currency,
        "narrative": payment.narrative,
    }), 200


@api_payments_bp.route('/cybersource/complete', methods=['POST'])
def complete_cybersource_payment():
    """Body : {txn_id, transient_token, email?}. Débite le montant figé en base."""
    from app.utils.cybersource_payment import pay_with_transient_token
    data = request.get_json(silent=True) or {}
    txn_id, token = data.get("txn_id"), data.get("transient_token")
    if not txn_id or not token:
        return jsonify({"error": "txn_id and transient_token are required"}), 400

    # Verrou de ligne : deux /complete simultanés ne débitent pas deux fois.
    payment = (PaidFeatureAccess.query
               .filter_by(txn_id=txn_id, payment_method='cybersource')
               .with_for_update().first())
    if not payment:
        db.session.rollback()
        return jsonify({"error": "Payment not found"}), 404
    if payment.payment_status == "success":
        db.session.commit()
        return jsonify({"success": True, "status": "paid"}), 200
    if payment.payment_status != "pending":
        db.session.commit()
        return jsonify({"success": False, "status": "failed",
                        "error": "This payment can no longer be completed, please start again."}), 409

    payment.payment_status = "processing"
    db.session.commit()

    try:
        result = pay_with_transient_token(token, payment.amount, payment.currency, txn_id,
                                          email=data.get("email") or None)
    except requests.RequestException:
        logger.exception("[Cybersource] payment call failed for %s", txn_id)
        result = {'status': 'error', 'message': None, 'transaction_id': None}

    payment.dpo_trans_ref = result.get('transaction_id') or payment.dpo_trans_ref
    if result['status'] == 'paid':
        payment.payment_status = "success"
        payment.verified_at = datetime.utcnow()
        db.session.commit()
        return jsonify({"success": True, "status": "paid"}), 200
    if result['status'] == 'pending':
        payment.payment_status = "review"     # à confirmer dans le Business Center
        db.session.commit()
        return jsonify({"success": False, "status": "pending",
                        "error": "Your payment is under review. Access opens once it is approved."}), 202
    if result['status'] == 'error':
        # Erreur système Cybersource : on ne sait pas si la banque a débité.
        # Statut à part, à rapprocher dans le Business Center (id rangé ci-dessus).
        payment.payment_status = "error"
        db.session.commit()
        return jsonify({"success": False, "status": "failed",
                        "error": "The card payment service had a problem and could not confirm your payment. "
                                 "If your card was charged, contact support with reference " + txn_id + "."}), 502
    payment.payment_status = "failed"
    db.session.commit()
    return jsonify({"success": False, "status": "failed",
                    "error": f"Payment declined{': ' + result['message'] if result.get('message') else ''}."}), 402


@api_payments_bp.route('/cybersource/status/<txn_id>', methods=['GET'])
def cybersource_payment_status(txn_id):
    payment = PaidFeatureAccess.query.filter_by(txn_id=txn_id, payment_method='cybersource').first()
    if not payment:
        return jsonify({"error": "Payment not found"}), 404
    status = {"success": "paid", "failed": "failed"}.get(payment.payment_status, "pending")
    return jsonify({"status": status}), 200


# ==================== ROUTES COMMUNES ====================

@api_payments_bp.route('/fx/ugx', methods=['GET'])
def quote_ugx():
    """Montant Mobile Money (UGX, taux du jour) d'un prix : ?amount=10&currency=USD.
    Sert au front à afficher ce qui sera réellement prélevé sur le téléphone."""
    currency = (request.args.get('currency') or '').upper()
    try:
        amount = float(request.args.get('amount', ''))
    except ValueError:
        return jsonify({"error": "Invalid amount"}), 400

    ugx, rate = to_ugx(amount, currency)
    if ugx is None:
        return jsonify({"error": f"No exchange rate for {currency}"}), 503
    return jsonify({"amount": float(ugx), "currency": "UGX", "rate": float(rate)}), 200


@api_payments_bp.route('/access/<feature_name>', methods=['GET'])
def check_access(feature_name):
    user_id = _get_current_user_id()
    phone = request.args.get("phone_number")

    if user_id:
        access = has_user_access(user_id, feature_name)
    elif phone:
        access = has_guest_access(phone, feature_name)
    else:
        return jsonify({"access": False, "reason": "Missing credentials"}), 400

    return jsonify({"access": access}), 200


@api_payments_bp.route('/consume/<feature_name>', methods=['POST'])
@jwt_required()
def consume_feature(feature_name):
    identity = get_jwt_identity()
    user_id = identity['id'] if isinstance(identity, dict) else identity

    success = consume_feature_usage(user_id, feature_name)
    if success:
        return jsonify({"success": True})
    return jsonify({"success": False, "error": "Access denied or usage exceeded"}), 403


@api_payments_bp.route('/my-access', methods=['GET'])
@jwt_required()
def list_my_payments():
    identity = get_jwt_identity()
    user_id = identity['id'] if isinstance(identity, dict) else identity

    from app.utils.paid_features import PAID_FEATURES
    from app.utils.feature_payment_utils import feature_label
    results = (PaidFeatureAccess.query.filter_by(user_id=user_id)
               .order_by(PaidFeatureAccess.created_at.desc()).all())
    features_by_name = {f.feature_name: f for f in FeaturePrice.query.all()}
    now = datetime.utcnow()

    def is_open(a):
        return (a.payment_status == 'success'
                and (a.access_expires_at is None or a.access_expires_at > now)
                and (a.usage_left is None or a.usage_left > 0))

    # « Mes achats » : libellé lisible, où rouvrir l'achat, et s'il est encore ouvert
    return jsonify([
        {
            "id": a.id,
            "label": feature_label(a.feature_name, features_by_name.get(a.feature_name)),
            "where": (PAID_FEATURES.get(a.feature_name) or {}).get('where', []),
            "active": is_open(a),
            "created_at": a.created_at.isoformat() if a.created_at else None,
            "feature": a.feature_name,
            "narrative": payment_narrative(a, features_by_name),
            "txn_id": a.txn_id,
            "status": a.payment_status,
            "payment_method": a.payment_method,
            "currency": a.currency,
            "amount": float(a.amount) if a.amount is not None else None,
            "usage_left": a.usage_left,
            "expires": a.access_expires_at.isoformat() if a.access_expires_at else None,
        }
        for a in results
    ])


# ==================== ROUTES DE REDIRECTION DPO ====================

@api_payments_bp.route('/payment/success', methods=['GET'])
def dpo_payment_success():
    trans_token = request.args.get('TransactionToken')
    frontend_url = site_url()

    if not trans_token:
        return redirect(f"{frontend_url}/payment/error?error=Missing+token")

    try:
        payment = PaidFeatureAccess.query.filter_by(dpo_trans_token=trans_token).first()

        # Cette URL est publique : n'importe qui peut l'appeler avec un token.
        # L'accès ne s'ouvre que si DPO confirme le paiement (verifyToken) ;
        # sinon la page /payment/success continue de vérifier via /dpo/verify.
        if payment and payment.payment_status != "success":
            verification = DPOPayment().verify_payment(trans_token)
            if verification.get("success") and verification.get("status") == "verified":
                payment.payment_status = "success"
                payment.verified_at = datetime.utcnow()
                db.session.commit()
            else:
                logger.info("[DPO] Return for %s not confirmed yet: %s", trans_token, verification.get("status"))

        return redirect(f"{frontend_url}/payment/success?TransactionToken={trans_token}")

    except Exception:
        logger.exception("dpo_payment_success failed for token %s", trans_token)
        return redirect(f"{frontend_url}/payment/error?error=Server+error")


@api_payments_bp.route('/payment/cancelled', methods=['GET'])
def dpo_payment_cancelled():
    trans_token = request.args.get('TransactionToken')
    frontend_url = site_url()

    # Ne pas toucher au statut : le paiement peut encore réussir après annulation
    return redirect(f"{frontend_url}/payment/cancelled?TransactionToken={trans_token}")