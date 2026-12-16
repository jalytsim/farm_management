"""
Contrôles d'accès des rapports (EUDR, Carbon, CO2…).

Même règle que les listes de fermes/forêts (api_farm.py, api_forest.py) :
un utilisateur ne voit que ce qu'il a créé (created_by), un admin voit tout.
Les rapports invités, eux, exigent un paiement actif pour le numéro de
téléphone (même contrôle que /api/sentinel/guest/sat-index).

Chaque fonction renvoie None si l'accès est autorisé, sinon une réponse
d'erreur Flask prête à être retournée par la route.
"""
from flask import jsonify, request
from flask_jwt_extended import get_jwt_identity, verify_jwt_in_request

from app.models import User
from app.utils.feature_payment_utils import consume_feature_usage, has_guest_access, has_user_access


def current_user():
    """Utilisateur du JWT (en-tête Authorization), ou None si absent/invalide."""
    try:
        verify_jwt_in_request(optional=True)
        identity = get_jwt_identity()
    except Exception:
        return None
    user_id = identity.get('id') if isinstance(identity, dict) else identity
    return User.query.get(user_id) if user_id is not None else None


def check_owner_access(entity, label='resource'):
    """Accès à une ferme/forêt : admin (vérifié en base, pas dans le JWT) ou créateur."""
    user = current_user()
    if user is None:
        return jsonify({"error": "Authentication required"}), 401
    if user.is_admin or entity.created_by == user.id:
        return None
    return jsonify({"error": f"You do not have access to this {label}"}), 403


def check_guest_report_access(feature_name, phone=None):
    """
    Rapport invité : paiement actif pour ce numéro (body `phone` ou en-tête
    X-Guest-Phone). Un utilisateur connecté passe s'il est admin ou a lui-même
    payé la fonctionnalité.
    """
    user = current_user()
    if user is not None and (user.is_admin or has_user_access(user.id, feature_name)):
        return None

    phone = phone or request.headers.get('X-Guest-Phone')
    if not phone:
        return jsonify({"error": "Phone number required"}), 400
    if not has_guest_access(phone, feature_name):
        return jsonify({"error": "No active paid access for this phone number"}), 403
    return None


def _priced(feature_name):
    from app.models import FeaturePrice
    return FeaturePrice.query.filter_by(feature_name=feature_name).first() is not None


def paid_feature_denied(feature_name):
    """
    Fonctionnalité payante pour un compte (rapport, export…) : None si
    l'utilisateur peut générer — admin, fonctionnalité sans prix (rien à payer)
    ou accès payé encore ouvert —, sinon une réponse 402 que le front transforme
    en fenêtre de paiement. Appeler `charge_paid_feature` une fois le fichier
    produit : un échec de génération ne coûte pas d'usage.
    """
    user = current_user()
    if user is None:
        return jsonify({"error": "Authentication required"}), 401
    if user.is_admin or not _priced(feature_name) or has_user_access(user.id, feature_name):
        return None
    from app.utils.feature_payment_utils import feature_label
    return jsonify({
        "error": f"{feature_label(feature_name)} is a paid feature: pay to generate it.",
        "payment_required": True,
        "feature": feature_name,
    }), 402


def charge_paid_feature(feature_name):
    """Compte un usage de l'accès payé (rien pour un admin ou une fonctionnalité sans prix)."""
    user = current_user()
    if user is None or user.is_admin or not _priced(feature_name):
        return
    consume_feature_usage(user.id, feature_name)
