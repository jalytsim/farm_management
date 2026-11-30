# app/routes/api_pricing.py
# =============================================================================
#  Régions de prix.
#    GET /api/pricing/regions        public : régions, coefficients, pays
#    PUT /api/pricing/regions/<id>   admin  : { "multiplier": 1.3, "name": "Europe" }
#    GET /api/pricing/fx-rates       public : taux du jour, pour afficher les
#                                    prix dans la devise du pays de livraison
# =============================================================================

from decimal import Decimal, InvalidOperation
from datetime import datetime, date

from flask import Blueprint, jsonify, request

from app import db
from app.models import PriceRegion
from app.utils.decorators import admin_required
from app.utils.fx import rates_for
from app.utils.pricing import regions_payload

# Devises dans lesquelles la boutique peut afficher ses prix. Le front choisit
# celle du pays de livraison ; les autres pays voient l'USD.
DISPLAY_CURRENCIES = (
    'USD', 'EUR', 'GBP', 'CHF', 'CAD', 'AUD', 'NZD', 'JPY', 'CNY', 'INR', 'AED', 'SAR',
    'SEK', 'NOK', 'DKK', 'PLN', 'CZK', 'HUF', 'RON', 'TRY', 'ZAR', 'NGN', 'GHS', 'XOF', 'XAF',
    'EGP', 'MAD', 'UGX', 'KES', 'TZS', 'RWF', 'BIF', 'ETB', 'CDF', 'BRL', 'MXN', 'SGD',
    'HKD', 'KRW',
)

bp = Blueprint('api_pricing', __name__, url_prefix='/api/pricing')

MIN_MULTIPLIER = Decimal('0.5')
MAX_MULTIPLIER = Decimal('5')


@bp.route('/regions', methods=['GET'])
def list_regions():
    return jsonify(regions_payload())


@bp.route('/fx-rates', methods=['GET'])
def fx_rates():
    """Taux du jour pour 1 `base` (défaut USD) : ?base=USD.
    Même source et même cache que les paiements (app/utils/fx.py), donc le
    prix converti affiché en boutique correspond à ce qui sera prélevé."""
    base = (request.args.get('base') or 'USD').upper()[:3]
    table = rates_for(base)
    if not table:
        return jsonify({"error": f"No exchange rates available for {base}"}), 503
    rates = {code: float(table[code]) for code in DISPLAY_CURRENCIES if code in table}
    rates[base] = 1.0
    response = jsonify({"base": base, "date": date.today().isoformat(), "rates": rates})
    response.headers['Cache-Control'] = 'public, max-age=3600'
    return response


@bp.route('/regions/<int:id>', methods=['PUT'])
@admin_required
def update_region(id):
    region = PriceRegion.query.get_or_404(id)
    data = request.get_json(silent=True) or {}

    if 'multiplier' in data:
        try:
            multiplier = Decimal(str(data.get('multiplier')))
        except (InvalidOperation, ValueError, TypeError):
            return jsonify({"msg": "The coefficient must be a number."}), 400
        if not (MIN_MULTIPLIER <= multiplier <= MAX_MULTIPLIER):
            return jsonify({"msg": f"The coefficient must be between {MIN_MULTIPLIER} and {MAX_MULTIPLIER}."}), 400
        region.multiplier = multiplier

    if (data.get('name') or '').strip():
        region.name = data['name'].strip()[:100]

    region.date_updated = datetime.utcnow()
    db.session.commit()
    return jsonify({"msg": "Region updated", **regions_payload()})