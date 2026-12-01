from flask import Blueprint, jsonify, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from flask_cors import cross_origin
from app.utils import farmdata_utils
from app.models import Farm, Crop, FarmData, User
from app import db

from app.utils.report_access import check_owner_access


def _me():
    return User.query.get(get_jwt_identity()['id'])


def _farm_denied(farm_id):
    """Réponse 404/403 si la ferme n'existe pas ou n'appartient pas à l'utilisateur (admin : tout)."""
    farm = Farm.query.filter_by(farm_id=farm_id).first()
    if not farm:
        return jsonify({"msg": "Farm not found."}), 404
    return check_owner_access(farm, 'farm')

bp = Blueprint('api_farmdata', __name__, url_prefix='/api/farmdata')

def _paged_farmdata():
    """Liste paginée (page Farms → « All farm data ») : ?page=&per_page=&search=&crop_id=.
    Connexion requise ; un non-admin ne voit que les données de ses fermes."""
    from flask_jwt_extended import verify_jwt_in_request
    verify_jwt_in_request()
    user = User.query.get(get_jwt_identity()['id'])
    page = request.args.get('page', 1, type=int)
    per_page = min(max(request.args.get('per_page', 25, type=int), 1), 100)
    search = request.args.get('search', '').strip()
    crop_id = request.args.get('crop_id', type=int)

    q = db.session.query(FarmData, Farm.name).join(Farm, Farm.farm_id == FarmData.farm_id)
    if not user.is_admin:
        q = q.filter(Farm.created_by == user.id)
    if crop_id:
        q = q.filter(FarmData.crop_id == crop_id)
    if search:
        like = f'%{search}%'
        q = q.filter(db.or_(Farm.name.ilike(like), FarmData.farm_id.ilike(like), FarmData.destination_country.ilike(like)))
    result = q.order_by(FarmData.id.desc()).paginate(page=page, per_page=per_page, error_out=False)
    rows = [{
        'id': d.id, 'farm_id': d.farm_id, 'farm_name': name, 'crop_id': d.crop_id,
        'planting_date': d.planting_date, 'harvest_date': d.harvest_date, 'season': d.season,
        'tilled_land_size': d.tilled_land_size, 'number_of_tree': d.number_of_tree,
        'expected_yield': d.expected_yield, 'actual_yield': d.actual_yield,
        'destination_country': d.destination_country,
    } for d, name in result.items]
    return jsonify(farmdata_list=rows, total=result.total, total_pages=result.pages, current_page=result.page)


@bp.route('/', methods=['GET'])
@jwt_required()
def index():
    if request.args.get('page'):
        return _paged_farmdata()
    farm_id = request.args.get('farm_id')
    if farm_id:
        denied = _farm_denied(farm_id)
        if denied:
            return denied
        farmdata_list = FarmData.query.filter_by(farm_id=farm_id).all()
    else:
        # Sans filtre : toutes les données pour un admin, celles de ses fermes sinon
        user = _me()
        q = FarmData.query
        if not user.is_admin:
            q = q.join(Farm, Farm.farm_id == FarmData.farm_id).filter(Farm.created_by == user.id)
        farmdata_list = q.all()

    farmdata_json = [
        {
            'id': data.id,
            'farm_id': data.farm_id,
            'crop_id': data.crop_id,
            'land_type': data.land_type,
            'tilled_land_size': data.tilled_land_size,
            'planting_date': data.planting_date,
            'season': data.season,
            'quality': data.quality,
            'quantity': data.quantity,
            'harvest_date': data.harvest_date,
            'expected_yield': data.expected_yield,
            'actual_yield': data.actual_yield,
            'timestamp': data.timestamp,
            'channel_partner': data.channel_partner,
            'destination_country': data.destination_country,
            'customer_name': data.customer_name,
            'number_of_tree': data.number_of_tree,
            'hs_code': data.hs_code
        } for data in farmdata_list
    ]
    return jsonify(farmdata_list=farmdata_json)

@bp.route('/create', methods=['POST'])
@jwt_required()
def create_farmdata():
    identity = get_jwt_identity()
    user_id = identity['id']
    user = User.query.get(user_id)

    data = request.json
    if not data:
        return jsonify({"msg": "Request body is empty or not valid JSON."}), 400

    # Ensure hs_code is included if provided
    data['hs_code'] = data.get('hs_code')
    if data.get('farm_id'):
        denied = _farm_denied(data['farm_id'])
        if denied:
            return denied

    try:
        farmdata_utils.create_farmdata(data, user)
        return jsonify({"msg": "FarmData created successfully."}), 201
    except ValueError as e:
        return jsonify({"msg": str(e)}), 400
    except Exception as e:
        return jsonify({"msg": "An unexpected error occurred while creating farm data.", "error": str(e)}), 500

@bp.route('/<int:id>/edit', methods=['PUT'])
@jwt_required()
def edit_farmdata(id):
    identity = get_jwt_identity()
    user = User.query.get(identity['id'])

    farmdata = farmdata_utils.get_farmdata_by_id(id)
    denied = _farm_denied(farmdata.farm_id)
    if denied:
        return denied
    data = request.json or {}

    data.pop('timestamp', None)
    data.pop('date_created', None)
    data.pop('created_by', None)

    try:
        farmdata_utils.update_farmdata(farmdata, data, user)
        return jsonify({"msg": "FarmData updated successfully."})
    except ValueError as e:
        return jsonify({"msg": str(e)}), 400
    except Exception as e:
        return jsonify({"msg": "An unexpected error occurred while updating farm data.", "error": str(e)}), 500


@bp.route('/<int:id>', methods=['GET'])
@jwt_required()
def get_farmdata(id):
    farmdata = farmdata_utils.get_farmdata_by_id(id)
    denied = _farm_denied(farmdata.farm_id)
    if denied:
        return denied
    farmdata_json = {
        'id': farmdata.id,
        'farm_id': farmdata.farm_id,
        'crop_id': farmdata.crop_id,
        'land_type': farmdata.land_type,
        'tilled_land_size': farmdata.tilled_land_size,
        'planting_date': farmdata.planting_date,
        'season': farmdata.season,
        'quality': farmdata.quality,
        'quantity': farmdata.quantity,
        'harvest_date': farmdata.harvest_date,
        'expected_yield': farmdata.expected_yield,
        'actual_yield': farmdata.actual_yield,
        'timestamp': farmdata.timestamp,
        'channel_partner': farmdata.channel_partner,
        'destination_country': farmdata.destination_country,
        'customer_name': farmdata.customer_name,
        'number_of_tree': farmdata.number_of_tree,
        'hs_code': farmdata.hs_code,
    }
    return jsonify(farmdata_json)

@bp.route('/<int:id>/delete', methods=['DELETE'])
@jwt_required()
def delete_farmdata(id):
    denied = _farm_denied(farmdata_utils.get_farmdata_by_id(id).farm_id)
    if denied:
        return denied
    farmdata_utils.delete_farmdata(id)  # 👈 Passe l'ID au lieu de l'objet
    return jsonify({"msg": "FarmData deleted successfully."})


@bp.route('/count/total', methods=['GET'])
@jwt_required()
def count_total_farmdata():
    total = FarmData.query.count()
    return jsonify({
        'status': 'success',
        'total_farmdata': total
    })

@bp.route('/count/by-farm/<int:farm_id>', methods=['GET'])
@jwt_required()
def count_farmdata_by_farm(farm_id):
    count = FarmData.query.filter_by(farm_id=farm_id).count()
    return jsonify({
        'status': 'success',
        'farm_id': farm_id,
        'farmdata_count': count
    })

# Nouveau endpoint pour récupérer la dernière date de plantation
@bp.route('/latest-planting-date/<string:farm_id>', methods=['GET', 'OPTIONS'])
@jwt_required()
@cross_origin()
def get_latest_planting_date(farm_id):
    """Retourne la date de plantation la plus récente pour une ferme donnée."""
    latest = (FarmData.query
              .filter_by(farm_id=farm_id)
              .order_by(FarmData.timestamp.desc())
              .first())

    if not latest: 
        return jsonify({'msg': 'Aucun enregistrement trouvé'}), 404
    # 🔥 Récupération de la culture plantée
    crop = Crop.query.get(latest.crop_id)
    crop_name = crop.name if crop else None

    return jsonify({
        'farm_id': farm_id,
        'planting_date': latest.planting_date.isoformat(),
        'crop_name': crop_name     # ✅ ajouté ici
    
        
    }), 200

@bp.route('/save-planting-date', methods=['GET'])
@jwt_required()
def save_planting_date_via_get():
    identity = get_jwt_identity()
    user = User.query.get(identity['id'])

    farm_id       = request.args.get('farm_id')
    crop_id       = request.args.get('crop_id')
    planting_date = request.args.get('planting_date')

    if not farm_id or not crop_id or not planting_date:
        return jsonify({'msg': 'Il manque farm_id, crop_id ou planting_date'}), 400

    # 1) Recherche du dernier FarmData existant
    existing = (FarmData.query
                .filter_by(farm_id=farm_id, crop_id=crop_id)
                .order_by(FarmData.timestamp.desc())
                .first())

    if existing:
        # 2) Mise à jour
        existing.planting_date = planting_date
        db.session.commit()
        msg = 'Date de plantation mise à jour'
    else:
        # 3) Création si aucun enregistrement
        data = {'farm_id': farm_id, 'crop_id': crop_id, 'planting_date': planting_date}
        farmdata_utils.create_farmdata(data, user)
        msg = 'Date de plantation créée'

    return jsonify({'msg': msg}), 200
