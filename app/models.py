from flask_sqlalchemy import SQLAlchemy
from sqlalchemy.dialects.mysql import LONGTEXT
from flask_login import UserMixin
from datetime import datetime
from base64 import b64encode, b64decode
from app import db
from decimal import Decimal
from datetime import timedelta
import secrets


# ── Helpers partagés ─────────────────────────────────────────────────────────

def _f(value):
    """Numeric -> float pour la sérialisation JSON."""
    return float(value) if value is not None else None
# Warehouse receipts
RECEIPT_STATUSES = ('issued', 'pledged', 'partially_released', 'released', 'sold', 'cancelled')
# Statuses where the goods are still physically in the warehouse.
OPEN_RECEIPT_STATUSES = ('issued', 'pledged', 'partially_released')
DEPOSITOR_TYPES = ('farmer', 'cooperative', 'sacco', 'aggregator', 'trader', 'other')
SUB_FREQUENCIES = (1, 2, 3, 4)          # livraison toutes les N semaines
SUB_STATUSES    = ('pending', 'active', 'paused', 'cancelled')

ZERO = Decimal('0')

# Modes de vente
#   'unit'   : article compté à la pièce (sachet 250 g)     -> unit='bag'
#   'weight' : vrac vendu au poids avec minimum et pas      -> unit='kg'
#   'lot'    : un lot indivisible, tout ou rien             -> unit='kg'
SALE_MODES = ('unit', 'weight', 'lot')

# Modes d'accès à une vente aux enchères
#   'open'     : tout compte connecté peut enchérir
#   'deposit'  : caution remboursable à payer d'abord
#   'approval' : validation manuelle par un admin
ACCESS_MODES = ('open', 'deposit', 'approval')
BUYER_TYPES = ('roaster', 'trader', 'importer', 'retailer', 'cafe', 'cooperative', 'individual', 'other')
 
BUYER_TYPE_LABELS = {
    'roaster': 'Roaster',
    'trader': 'Trader',
    'importer': 'Importer',
    'retailer': 'Retailer',
    'cafe': 'Café, restaurant or hotel',
    'cooperative': 'Cooperative',
    'individual': 'Individual buyer',
    'other': 'Other',
}

class User(UserMixin, db.Model):
    __tablename__ = 'user'
    id              = db.Column(db.Integer, primary_key=True)
    username        = db.Column(db.String(150), unique=True, nullable=False)
    email           = db.Column(db.String(150), unique=True, nullable=False)
    password        = db.Column(db.String(150), nullable=False)
    phonenumber     = db.Column(db.String(20), nullable=True)
    company_name    = db.Column(db.String(255), nullable=True)
    user_type       = db.Column(db.String(50), nullable=False)
    is_admin        = db.Column(db.Boolean, default=False)
    has_access_wbii = db.Column(db.Boolean, default=False)
    permissions     = db.Column(db.JSON, default=dict)           # ✅ permissions modulaires
    date_created    = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated    = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    id_start        = db.Column(db.String(10), nullable=True)

    def __repr__(self):
        return f'<User {self.username}>'


class District(db.Model):
    __tablename__ = 'district'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    region = db.Column(db.String(255), nullable=False)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    modified_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)


class FarmerGroup(db.Model):
    __tablename__ = 'farmergroup'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text, nullable=True)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    modified_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)


class SoilData(db.Model):
    __tablename__ = 'soildata'
    id = db.Column(db.Integer, primary_key=True)
    district_id = db.Column(db.Integer, db.ForeignKey('district.id'), nullable=False)
    internal_id = db.Column(db.Integer, nullable=False)
    device = db.Column(db.String(255), nullable=False)
    owner = db.Column(db.String(255), nullable=False)
    nitrogen = db.Column(db.Float, nullable=False)
    phosphorus = db.Column(db.Float, nullable=False)
    potassium = db.Column(db.Float, nullable=False)
    ph = db.Column(db.Float, nullable=False)
    temperature = db.Column(db.Float, nullable=False)
    humidity = db.Column(db.Float, nullable=False)
    conductivity = db.Column(db.Float, nullable=False)
    signal_level = db.Column(db.Float, nullable=False)
    date = db.Column(db.Date, nullable=False)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    modified_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)


class Farm(db.Model):
    __tablename__ = 'farm'
    id = db.Column(db.Integer, primary_key=True)
    # ★ CORRIGÉ — unique + index : indispensable, deux FK pointent dessus
    #   (FarmData.farm_id et EcoProduct.farm_id)
    farm_id = db.Column(db.String(50), nullable=False, unique=True, index=True)
    name = db.Column(db.String(255), nullable=False)
    subcounty = db.Column(db.String(255), nullable=False)
    farmergroup_id = db.Column(db.Integer, db.ForeignKey('farmergroup.id'), nullable=False)
    district_id = db.Column(db.Integer, db.ForeignKey('district.id'), nullable=False)
    geolocation = db.Column(db.String(255), nullable=False)   # centroïde "lat, lon"
    phonenumber = db.Column(db.String(20), nullable=True)
    phonenumber2 = db.Column(db.String(20), nullable=True)
    cin = db.Column(db.String(20), nullable=True)
    gender = db.Column(db.String(20), nullable=True)
    country = db.Column(db.String(100), nullable=True)
    government_id = db.Column(db.String(100), nullable=True)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    modified_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)

    farm_data = db.relationship('FarmData', backref='farm', lazy=True)
    farm_report = db.relationship('FarmReport', backref='farm', uselist=False, lazy=True)

    def __repr__(self):
        return f"<Farm(id={self.id}, farm_id={self.farm_id})>"

    def to_dict(self):
        """Expose les DEUX identifiants — le front a besoin de farm_id."""
        return {
            'id': self.id,
            'farm_id': self.farm_id,
            'name': self.name,
            'subcounty': self.subcounty,
            'country': self.country,
            'district_id': self.district_id,
            'farmergroup_id': self.farmergroup_id,
            'geolocation': self.geolocation,
            'gender': self.gender,
            'cin': self.cin,
            'government_id': self.government_id,
            'phonenumber': self.phonenumber,
            'phonenumber2': self.phonenumber2,
        }


class FarmReport(db.Model):
    __tablename__ = 'farmreport'
    id = db.Column(db.Integer, primary_key=True)
    farm_id = db.Column(db.Integer, db.ForeignKey('farm.id'), nullable=False)
    project_area = db.Column(db.String(255), nullable=True)
    country_deforestation_risk_level = db.Column(db.String(255), nullable=True)
    radd_alert = db.Column(db.String(255), nullable=True)
    tree_cover_loss = db.Column(db.String(255), nullable=True)
    forest_cover_2020 = db.Column(db.String(255), nullable=True)
    eudr_compliance_assessment = db.Column(db.String(255), nullable=True)
    protected_area_status = db.Column(db.String(255), nullable=True)
    cover_extent_summary_b64 = db.Column(LONGTEXT, nullable=True)
    tree_cover_drivers = db.Column(db.String(255), nullable=True)
    cover_extent_area = db.Column(db.String(255), nullable=True)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def set_cover_extent_summary(self, summary_text: str):
        if summary_text:
            self.cover_extent_summary_b64 = b64encode(summary_text.encode('utf-8')).decode('utf-8')

    def get_cover_extent_summary(self) -> str:
        if self.cover_extent_summary_b64:
            return b64decode(self.cover_extent_summary_b64.encode('utf-8')).decode('utf-8')
        return None


class ForestReport(db.Model):
    __tablename__ = 'forestreport'
    id = db.Column(db.Integer, primary_key=True)
    forest_id = db.Column(db.Integer, db.ForeignKey('forest.id'), nullable=False)
    project_area = db.Column(db.String(255), nullable=True)
    country_deforestation_risk_level = db.Column(db.String(255), nullable=True)
    radd_alert = db.Column(db.String(255), nullable=True)
    tree_cover_loss = db.Column(db.String(255), nullable=True)
    forest_cover_2020 = db.Column(db.String(255), nullable=True)
    eudr_compliance_assessment = db.Column(db.String(255), nullable=True)
    protected_area_status = db.Column(db.String(255), nullable=True)
    cover_extent_summary_b64 = db.Column(LONGTEXT, nullable=True)
    tree_cover_drivers = db.Column(db.String(255), nullable=True)
    cover_extent_area = db.Column(db.String(255), nullable=True)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    forest = db.relationship('Forest', backref=db.backref('forest_reports', lazy=True))

    def set_cover_extent_summary(self, summary_text: str):
        if summary_text:
            self.cover_extent_summary_b64 = b64encode(summary_text.encode('utf-8')).decode('utf-8')

    def get_cover_extent_summary(self) -> str:
        if self.cover_extent_summary_b64:
            return b64decode(self.cover_extent_summary_b64.encode('utf-8')).decode('utf-8')
        return None

    def __repr__(self):
        return f'<ForestReport {self.id} - Forest {self.forest_id}>'


class CropPredictionConfirmation(db.Model):
    """
    Confirmation humaine d'une prédiction de culture (crop_classifier_utils.py,
    SentinelDashboard > CropPredictionPanel.jsx). Ne touche PAS FarmData (données
    de production réelles : rendement, récolte, etc.) — c'est un signal ML
    séparé, utilisé par build_training_dataset() en complément/fallback de
    FarmData.crop_id pour enrichir la banque d'entraînement au fil des
    confirmations, sans polluer les vraies données agronomiques de la ferme.
    """
    __tablename__ = 'croppredictionconfirmation'
    id = db.Column(db.Integer, primary_key=True)
    farm_id = db.Column(db.String(50), db.ForeignKey('farm.farm_id'), nullable=False, unique=True, index=True)
    crop_id = db.Column(db.Integer, db.ForeignKey('crop.id'), nullable=False)
    predicted_crop = db.Column(db.String(255), nullable=True)   # ce que le modèle avait prédit
    confidence = db.Column(db.Float, nullable=True)             # confiance du modèle à ce moment
    confirmed_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    confirmed_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def __repr__(self):
        return f'<CropPredictionConfirmation farm={self.farm_id} crop_id={self.crop_id}>'


class FarmData(db.Model):
    __tablename__ = 'farmdata'
    id = db.Column(db.Integer, primary_key=True)
    farm_id = db.Column(db.String(50), db.ForeignKey('farm.farm_id'), nullable=False)
    crop_id = db.Column(db.Integer, db.ForeignKey('crop.id'), nullable=False)
    land_type = db.Column(db.String(255), nullable=True)
    tilled_land_size = db.Column(db.Float, nullable=True)
    planting_date = db.Column(db.Date, nullable=True)
    season = db.Column(db.Integer, nullable=True)
    quality = db.Column(db.String(255), nullable=True)
    quantity = db.Column(db.Integer, nullable=True)
    harvest_date = db.Column(db.Date, nullable=True)
    expected_yield = db.Column(db.Float, nullable=True)
    actual_yield = db.Column(db.Float, nullable=True)
    timestamp = db.Column(db.DateTime, nullable=True, default=datetime.utcnow)
    channel_partner = db.Column(db.String(255), nullable=True)
    destination_country = db.Column(db.String(255), nullable=True)
    customer_name = db.Column(db.String(255), nullable=True)
    number_of_tree = db.Column(db.Integer, nullable=True)
    hs_code = db.Column(db.String(10), nullable=True)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    modified_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)


class Forest(db.Model):
    __tablename__ = 'forest'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    tree_type = db.Column(db.String(255), nullable=False)
    # ★ NOUVEAU — pays de la forêt (Option B)
    country = db.Column(db.String(100), nullable=True)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    modified_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)


class Point(db.Model):
    __tablename__ = 'point'
    id = db.Column(db.Integer, primary_key=True)
    longitude = db.Column(db.Numeric(12, 8), nullable=False)
    latitude = db.Column(db.Numeric(12, 8), nullable=False)
    owner_type = db.Column(db.Enum('forest', 'farmer', 'tree'), nullable=False)
    owner_id = db.Column(db.String(100), nullable=True)
    district_id = db.Column(db.Integer, db.ForeignKey('district.id'), nullable=True)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    modified_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)

    def __repr__(self):
        return (f"<Point(id={self.id}, longitude={self.longitude}, "
                f"latitude={self.latitude}, owner_type={self.owner_type}, "
                f"owner_id={self.owner_id})>")


class Tree(db.Model):
    __tablename__ = 'tree'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    forest_id = db.Column(db.Integer, db.ForeignKey('forest.id'), nullable=False)
    point_id = db.Column(db.Integer, db.ForeignKey('point.id'), nullable=False)
    name = db.Column(db.String(255), nullable=False)
    height = db.Column(db.Float, nullable=False)
    diameter = db.Column(db.Float, nullable=False)
    date_planted = db.Column(db.Date, nullable=False)
    date_cut = db.Column(db.Date, nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    modified_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    date_created = db.Column(db.DateTime, default=db.func.current_timestamp())
    date_updated = db.Column(db.DateTime, default=db.func.current_timestamp(),
                             onupdate=db.func.current_timestamp())
    type = db.Column(db.String(50), nullable=True)


class Weather(db.Model):
    __tablename__ = 'weather'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    latitude = db.Column(db.Float, nullable=False)
    longitude = db.Column(db.Float, nullable=False)
    timestamp = db.Column(db.DateTime, nullable=False)
    air_temperature = db.Column(db.Float, nullable=True)
    air_temperature_80m = db.Column(db.Float, nullable=True)
    air_temperature_100m = db.Column(db.Float, nullable=True)
    air_temperature_1000hpa = db.Column(db.Float, nullable=True)
    air_temperature_800hpa = db.Column(db.Float, nullable=True)
    air_temperature_500hpa = db.Column(db.Float, nullable=True)
    air_temperature_200hpa = db.Column(db.Float, nullable=True)
    pressure = db.Column(db.Float, nullable=True)
    cloud_cover = db.Column(db.Float, nullable=True)
    current_direction = db.Column(db.Float, nullable=True)
    current_speed = db.Column(db.Float, nullable=True)
    gust = db.Column(db.Float, nullable=True)
    humidity = db.Column(db.Float, nullable=True)
    ice_cover = db.Column(db.Float, nullable=True)
    precipitation = db.Column(db.Float, nullable=True)
    snow_depth = db.Column(db.Float, nullable=True)
    sea_level = db.Column(db.Float, nullable=True)
    swell_direction = db.Column(db.Float, nullable=True)
    swell_height = db.Column(db.Float, nullable=True)
    swell_period = db.Column(db.Float, nullable=True)
    secondary_swell_direction = db.Column(db.Float, nullable=True)
    secondary_swell_height = db.Column(db.Float, nullable=True)
    secondary_swell_period = db.Column(db.Float, nullable=True)
    visibility = db.Column(db.Float, nullable=True)
    water_temperature = db.Column(db.Float, nullable=True)
    wave_direction = db.Column(db.Float, nullable=True)
    wave_height = db.Column(db.Float, nullable=True)
    wave_period = db.Column(db.Float, nullable=True)
    wind_wave_direction = db.Column(db.Float, nullable=True)
    wind_wave_height = db.Column(db.Float, nullable=True)
    wind_wave_period = db.Column(db.Float, nullable=True)
    wind_direction = db.Column(db.Float, nullable=True)
    wind_direction_20m = db.Column(db.Float, nullable=True)
    wind_direction_30m = db.Column(db.Float, nullable=True)
    wind_direction_40m = db.Column(db.Float, nullable=True)
    wind_direction_50m = db.Column(db.Float, nullable=True)
    wind_direction_80m = db.Column(db.Float, nullable=True)
    wind_direction_100m = db.Column(db.Float, nullable=True)
    wind_direction_1000hpa = db.Column(db.Float, nullable=True)
    wind_direction_800hpa = db.Column(db.Float, nullable=True)
    wind_direction_500hpa = db.Column(db.Float, nullable=True)
    wind_direction_200hpa = db.Column(db.Float, nullable=True)
    wind_speed = db.Column(db.Float, nullable=True)
    wind_speed_20m = db.Column(db.Float, nullable=True)
    wind_speed_30m = db.Column(db.Float, nullable=True)
    wind_speed_40m = db.Column(db.Float, nullable=True)
    wind_speed_50m = db.Column(db.Float, nullable=True)
    wind_speed_80m = db.Column(db.Float, nullable=True)
    wind_speed_100m = db.Column(db.Float, nullable=True)
    wind_speed_1000hpa = db.Column(db.Float, nullable=True)
    wind_speed_800hpa = db.Column(db.Float, nullable=True)
    wind_speed_500hpa = db.Column(db.Float, nullable=True)
    wind_speed_200hpa = db.Column(db.Float, nullable=True)
    date_created = db.Column(db.DateTime, default=db.func.current_timestamp())
    date_updated = db.Column(db.DateTime, default=db.func.current_timestamp(),
                             onupdate=db.func.current_timestamp())

    def __repr__(self):
        return f'<Weather {self.id}>'


class Solar(db.Model):
    __tablename__ = 'solar'
    id = db.Column(db.Integer, primary_key=True, autoincrement=True)
    latitude = db.Column(db.String(20), nullable=False)
    longitude = db.Column(db.String(20), nullable=False)
    timestamp = db.Column(db.DateTime, nullable=False)
    uv_index = db.Column(db.Float, nullable=True)
    downward_short_wave_radiation_flux = db.Column(db.Float, nullable=True)
    source = db.Column(db.String(100), nullable=True)
    start_time = db.Column(db.DateTime, nullable=True)
    end_time = db.Column(db.DateTime, nullable=True)
    date_created = db.Column(db.DateTime, default=db.func.current_timestamp())
    date_updated = db.Column(db.DateTime, default=db.func.current_timestamp(),
                             onupdate=db.func.current_timestamp())

    def __repr__(self):
        return f'<Solar {self.id}>'


class ProduceCategory(db.Model):
    __tablename__ = 'producecategory'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    crops = db.relationship('Crop', backref='category', lazy=True)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    modified_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)


class Crop(db.Model):
    __tablename__ = 'crop'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    weight = db.Column(db.Float, nullable=False)
    category_id = db.Column(db.Integer, db.ForeignKey('producecategory.id'), nullable=False)
    grades = db.relationship('Grade', backref='crop', lazy=True)
    kc_values = db.relationship('CropCoefficient', backref='crop', lazy=True)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    modified_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)

    def __repr__(self):
        return f"<Crop(id={self.id}, name={self.name})>"

class CropVariety(db.Model):
    """Variety of a commodity: Coffee -> Arabica, Robusta; Sorghum -> Red, White."""
    __tablename__ = 'cropvariety'
    id           = db.Column(db.Integer, primary_key=True)
    crop_id      = db.Column(db.Integer, db.ForeignKey('crop.id'), nullable=False, index=True)
    name         = db.Column(db.String(100), nullable=False)
    description  = db.Column(db.Text, nullable=True)
    # A variety already used on receipts is deactivated, never deleted.
    is_active    = db.Column(db.Boolean, nullable=False, default=True)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    modified_by  = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_by   = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)

    crop = db.relationship('Crop', backref=db.backref('varieties', lazy=True))

    __table_args__ = (
        db.UniqueConstraint('crop_id', 'name', name='uq_crop_variety_name'),
    )

    def __repr__(self):
        return f"<CropVariety(crop_id={self.crop_id}, name={self.name})>"

    def to_dict(self):
        return {
            'id': self.id,
            'crop_id': self.crop_id,
            'crop_name': self.crop.name if self.crop else None,
            'name': self.name,
            'description': self.description,
            'is_active': self.is_active,
            'date_created': self.date_created.isoformat() if self.date_created else None,
            'date_updated': self.date_updated.isoformat() if self.date_updated else None,
        }

class Grade(db.Model):
    __tablename__ = 'grade'
    id = db.Column(db.Integer, primary_key=True)
    crop_id = db.Column(db.Integer, db.ForeignKey('crop.id'), nullable=False)
    # NULL means the grade applies to every variety of the commodity.
    variety_id = db.Column(db.Integer, db.ForeignKey('cropvariety.id'), nullable=True, index=True)
    grade_value = db.Column(db.String(50), nullable=False)
    description = db.Column(db.Text, nullable=True)
    # Lower is better: grades are checked from best to worst when grading a delivery.
    sort_order = db.Column(db.Integer, nullable=False, default=0)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    modified_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)

    variety = db.relationship('CropVariety', backref=db.backref('grades', lazy=True))

    def __repr__(self):
        return f"<Grade(crop_id={self.crop_id}, grade_value={self.grade_value})>"

    def to_dict(self):
        return {
            'id': self.id,
            'crop_id': self.crop_id,
            'crop_name': self.crop.name if self.crop else None,
            'variety_id': self.variety_id,
            'variety_name': self.variety.name if self.variety else None,
            'grade_value': self.grade_value,
            'description': self.description,
            'sort_order': self.sort_order,
        }


class QualityParameter(db.Model):
    """What a warehouse measures on delivery, per commodity or per variety."""
    __tablename__ = 'qualityparameter'
    id           = db.Column(db.Integer, primary_key=True)
    crop_id      = db.Column(db.Integer, db.ForeignKey('crop.id'), nullable=False, index=True)
    # NULL means the parameter is measured for every variety of the commodity.
    variety_id   = db.Column(db.Integer, db.ForeignKey('cropvariety.id'), nullable=True, index=True)
    name         = db.Column(db.String(100), nullable=False)
    unit         = db.Column(db.String(20), nullable=True)            # %, kg, count…
    value_type   = db.Column(db.String(10), nullable=False, default='number')  # number|choice|boolean
    options      = db.Column(db.JSON, default=list)                   # for value_type 'choice'
    # Acceptance range: outside it, the delivery is rejected at reception.
    min_value    = db.Column(db.Numeric(12, 3), nullable=True)
    max_value    = db.Column(db.Numeric(12, 3), nullable=True)
    is_required  = db.Column(db.Boolean, nullable=False, default=True)
    is_active    = db.Column(db.Boolean, nullable=False, default=True)
    position     = db.Column(db.Integer, nullable=False, default=0)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by   = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    modified_by  = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)

    crop    = db.relationship('Crop', backref=db.backref('quality_parameters', lazy=True))
    variety = db.relationship('CropVariety', backref=db.backref('quality_parameters', lazy=True))

    __table_args__ = (
        db.UniqueConstraint('crop_id', 'variety_id', 'name', name='uq_quality_parameter_name'),
    )

    def to_dict(self):
        return {
            'id': self.id,
            'crop_id': self.crop_id,
            'variety_id': self.variety_id,
            'variety_name': self.variety.name if self.variety else None,
            'name': self.name,
            'unit': self.unit,
            'value_type': self.value_type,
            'options': self.options or [],
            'min_value': _f(self.min_value),
            'max_value': _f(self.max_value),
            'is_required': self.is_required,
            'is_active': self.is_active,
            'position': self.position,
        }


class GradeRule(db.Model):
    """One condition a measurement must satisfy for a grade to be assigned."""
    __tablename__ = 'graderule'
    id             = db.Column(db.Integer, primary_key=True)
    grade_id       = db.Column(db.Integer, db.ForeignKey('grade.id'), nullable=False, index=True)
    parameter_id   = db.Column(db.Integer, db.ForeignKey('qualityparameter.id'), nullable=False, index=True)
    operator       = db.Column(db.String(10), nullable=False)    # lte | gte | between | eq
    min_value      = db.Column(db.Numeric(12, 3), nullable=True)
    max_value      = db.Column(db.Numeric(12, 3), nullable=True)
    expected_value = db.Column(db.String(100), nullable=True)    # choice / boolean
    date_created   = db.Column(db.DateTime, default=datetime.utcnow)
    created_by     = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)

    grade     = db.relationship('Grade', backref=db.backref('rules', lazy=True, cascade='all, delete-orphan'))
    parameter = db.relationship('QualityParameter', backref=db.backref('rules', lazy=True))

    __table_args__ = (
        db.UniqueConstraint('grade_id', 'parameter_id', name='uq_grade_rule_parameter'),
    )

    def to_dict(self):
        return {
            'id': self.id,
            'grade_id': self.grade_id,
            'parameter_id': self.parameter_id,
            'parameter_name': self.parameter.name if self.parameter else None,
            'unit': self.parameter.unit if self.parameter else None,
            'operator': self.operator,
            'min_value': _f(self.min_value),
            'max_value': _f(self.max_value),
            'expected_value': self.expected_value,
        }
    
class CropCoefficient(db.Model):
    __tablename__ = 'cropcoefficient'
    id = db.Column(db.Integer, primary_key=True)
    crop_id = db.Column(db.Integer, db.ForeignKey('crop.id'), nullable=False)
    stage = db.Column(db.String(50), nullable=False)
    kc_value = db.Column(db.Float, nullable=False)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    modified_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)

    def __repr__(self):
        return f"<CropCoefficient(stage={self.stage}, kc_value={self.kc_value})>"


class Irrigation(db.Model):
    __tablename__ = 'irrigation'
    id = db.Column(db.Integer, primary_key=True)
    crop_id = db.Column(db.Integer, db.ForeignKey('crop.id'), nullable=False)
    farm_id = db.Column(db.Integer, db.ForeignKey('farm.id'), nullable=False)
    irrigation_date = db.Column(db.Date, nullable=False)
    water_applied = db.Column(db.Float, nullable=False)
    method = db.Column(db.String(100), nullable=False)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    modified_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)


class Pays(db.Model):
    __tablename__ = 'pays'
    id = db.Column(db.SmallInteger, primary_key=True)
    code = db.Column(db.Integer, nullable=False, unique=True)
    alpha2 = db.Column(db.String(2), nullable=False, unique=True)
    alpha3 = db.Column(db.String(3), nullable=False, unique=True)
    nom_en_gb = db.Column(db.String(45), nullable=False)
    nom_fr_fr = db.Column(db.String(45), nullable=False)

    def __repr__(self):
        return (f"<Pays(id={self.id}, code={self.code}, "
                f"alpha2={self.alpha2}, alpha3={self.alpha3})>")

# Marchandises acceptées par un entrepôt (vide = toutes acceptées)
store_crop = db.Table(
    'store_crop',
    db.Column('store_id', db.Integer, db.ForeignKey('store.id'), primary_key=True),
    db.Column('crop_id', db.Integer, db.ForeignKey('crop.id'), primary_key=True),
)

class Store(db.Model):
    __tablename__ = 'store'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    location = db.Column(db.String(255), nullable=False)
    country = db.Column(db.String(255), nullable=False)
    district = db.Column(db.String(255), nullable=False)
    store_type = db.Column(db.String(50), nullable=False, default="agricultural")
    status = db.Column(db.Boolean, default=True)
    phone_number = db.Column(db.String(20), nullable=True)
    email = db.Column(db.String(255), nullable=True)
    owner_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    farm_id = db.Column(db.Integer, db.ForeignKey('farm.id'), nullable=True)
    inventory_count = db.Column(db.Integer, default=0)
    sales_count = db.Column(db.Integer, default=0)
    revenue = db.Column(db.Float, default=0.0)
        # ── Entrepôt certifié (bourse 2tume) ─────────────────────────────────────
    code            = db.Column(db.String(20), unique=True, nullable=True)       # WH-KLA-01
    is_certified    = db.Column(db.Boolean, nullable=False, default=False, server_default='0')
    capacity_tonnes = db.Column(db.Numeric(12, 3), nullable=True)
    accepted_crops  = db.relationship('Crop', secondary='store_crop', lazy='subquery',
                                      backref=db.backref('stores', lazy=True))
    last_stock_update = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    modified_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)

    def __repr__(self):
        return f"<Store {self.name}, {self.district}, {self.country}>"


class Product(db.Model):
    __tablename__ = 'product'
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    description = db.Column(db.Text, nullable=True)
    price = db.Column(db.Float, nullable=False)
    stock = db.Column(db.Integer, default=0)
    store_id = db.Column(db.Integer, db.ForeignKey('store.id'), nullable=False)

    def __repr__(self):
        return f"<Product {self.name} - Store {self.store_id}>"


class PaidFeatureAccess(db.Model):
    __tablename__ = 'paidfeatureaccess'
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'))
    guest_phone_number = db.Column(db.String(20), nullable=True)
    feature_name = db.Column(db.String(100), nullable=False)
    txn_id = db.Column(db.String(100), nullable=False, unique=True)
    payment_status = db.Column(db.String(50), default="pending")
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    access_expires_at = db.Column(db.DateTime, nullable=True)
    usage_left = db.Column(db.Integer, nullable=True)
    payment_method = db.Column(db.String(50), default='mobile_money')
    dpo_trans_token = db.Column(db.String(100), nullable=True, unique=True)
    dpo_trans_ref = db.Column(db.String(100), nullable=True)
    currency = db.Column(db.String(10), default='UGX')
    amount = db.Column(db.Numeric(12, 2), nullable=True)
    # ✅ Référent/agent de terrain (même convention que GFWLog.agent_id) — permet
    # de calculer le montant réellement facturé par agent sur une période (le
    # prix pouvant varier dans le temps, on ne recalcule jamais depuis le prix
    # courant : `amount` ci-dessus est déjà celui figé au moment du paiement).
    agent_id = db.Column(db.String(100), nullable=True, index=True)
    # Libellé lisible du paiement (fonctionnalité, guest/compte, moyen, montant, réf.)
    # — figé à la création, envoyé à DPO comme ServiceDescription.
    narrative = db.Column(db.String(255), nullable=True)

    def __repr__(self):
        return f'<PaidFeatureAccess {self.feature_name} - {self.payment_status}>'

class PaymentCharge(db.Model):
    """Paiement à montant libre demandé par une application partenaire (2tume…).

    Contrairement à PaidFeatureAccess (prix fixe d'une fonctionnalité), le
    montant vient du serveur du partenaire, authentifié par sa clé
    (PAYMENT_PARTNERS) : jamais du navigateur. Le navigateur ne connaît que
    `token`, qui permet de payer cette charge-là et rien d'autre.
    Une charge peut avoir plusieurs tentatives (Mobile Money échoué, puis carte…).
    """
    __tablename__ = 'paymentcharge'
    id = db.Column(db.Integer, primary_key=True)
    token = db.Column(db.String(64), unique=True, nullable=False, index=True)
    partner = db.Column(db.String(50), nullable=False, index=True)
    reference = db.Column(db.String(100), nullable=False, index=True)   # référence du partenaire
    description = db.Column(db.String(255), nullable=False)
    amount = db.Column(db.Numeric(14, 2), nullable=False)
    currency = db.Column(db.String(10), nullable=False)
    # pending | paid | cancelled | expired
    status = db.Column(db.String(20), nullable=False, default='pending', index=True)
    customer_name = db.Column(db.String(150), nullable=True)
    customer_phone = db.Column(db.String(20), nullable=True)
    customer_email = db.Column(db.String(255), nullable=True)
    return_url = db.Column(db.String(500), nullable=True)     # page du partenaire après la carte DPO
    callback_url = db.Column(db.String(500), nullable=True)   # webhook signé quand la charge est payée
    meta = db.Column(db.JSON, nullable=True)
    paid_method = db.Column(db.String(30), nullable=True)
    paid_amount = db.Column(db.Numeric(14, 2), nullable=True)  # ce qui a été prélevé (devise du moyen)
    paid_currency = db.Column(db.String(10), nullable=True)
    paid_at = db.Column(db.DateTime, nullable=True)
    callback_sent_at = db.Column(db.DateTime, nullable=True)
    expires_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    attempts = db.relationship('PaymentChargeAttempt', backref='charge', lazy=True,
                               order_by='PaymentChargeAttempt.id', cascade='all, delete-orphan')

    @property
    def is_expired(self):
        return self.status == 'pending' and self.expires_at is not None and self.expires_at < datetime.utcnow()

    def public_status(self):
        if self.status == 'pending' and self.is_expired:
            return 'expired'
        return self.status

    def to_public(self):
        """Ce que voit le navigateur qui paie : ni callback, ni métadonnées."""
        return {
            'token': self.token,
            'partner': self.partner,
            'description': self.description,
            'amount': float(self.amount),
            'currency': self.currency,
            'status': self.public_status(),
            'customer_name': self.customer_name,
            'customer_phone': self.customer_phone,
            'customer_email': self.customer_email,
            'paid_at': self.paid_at.isoformat() if self.paid_at else None,
            'expires_at': self.expires_at.isoformat() if self.expires_at else None,
        }

    def to_partner(self):
        """Ce que voit le serveur du partenaire."""
        data = self.to_public()
        data.update({
            'id': self.id,
            'reference': self.reference,
            'meta': self.meta,
            'paid_method': self.paid_method,
            'paid_amount': float(self.paid_amount) if self.paid_amount is not None else None,
            'paid_currency': self.paid_currency,
            'created_at': self.created_at.isoformat() if self.created_at else None,
            'attempts': [a.to_dict() for a in self.attempts],
        })
        return data


class PaymentChargeAttempt(db.Model):
    __tablename__ = 'paymentchargeattempt'
    id = db.Column(db.Integer, primary_key=True)
    charge_id = db.Column(db.Integer, db.ForeignKey('paymentcharge.id'), nullable=False, index=True)
    method = db.Column(db.String(30), nullable=False)          # mobile_money | dpo | cybersource
    txn_id = db.Column(db.String(100), unique=True, nullable=False)
    dpo_trans_token = db.Column(db.String(100), unique=True, nullable=True)
    provider_ref = db.Column(db.String(100), nullable=True)    # réf. DPO / id Cybersource
    amount = db.Column(db.Numeric(14, 2), nullable=False)      # montant prélevé par ce moyen
    currency = db.Column(db.String(10), nullable=False)
    phone = db.Column(db.String(20), nullable=True)
    # pending | processing | success | failed | review | error
    status = db.Column(db.String(20), nullable=False, default='pending')
    last_checked_at = db.Column(db.DateTime, nullable=True)
    verified_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    def to_dict(self):
        return {
            'method': self.method, 'txn_id': self.txn_id, 'status': self.status,
            'amount': float(self.amount), 'currency': self.currency,
            'created_at': self.created_at.isoformat() if self.created_at else None,
        }


class FeaturePrice(db.Model):
    __tablename__ = 'featureprice'
    id = db.Column(db.Integer, primary_key=True)
    feature_name = db.Column(db.String(100), unique=True, nullable=False)
    duration_days = db.Column(db.Integer, nullable=True)
    usage_limit = db.Column(db.Integer, nullable=True)
    description = db.Column(db.Text, nullable=True)
    default_currency = db.Column(db.String(10), nullable=False, default='UGX')

    prices = db.relationship(
        'FeaturePriceCurrency', backref='feature', lazy=True,
        cascade='all, delete-orphan'
    )

    def price_for(self, currency):
        currency = (currency or self.default_currency).upper()
        entry = next((p for p in self.prices if p.currency == currency), None)
        if entry:
            return entry.price
        fallback = next((p for p in self.prices if p.currency == self.default_currency), None)
        return fallback.price if fallback else None

    def to_dict(self):
        from app.utils.paid_features import PAID_FEATURES   # catalogue : libellé lisible
        entry = PAID_FEATURES.get(self.feature_name) or {}
        return {
            'id': self.id,
            'feature_name': self.feature_name,
            'label': entry.get('label') or self.feature_name,
            'description': self.description or entry.get('description'),
            'duration_days': self.duration_days,
            'usage_limit': self.usage_limit,
            'default_currency': self.default_currency,
            'prices': {p.currency: float(p.price) for p in self.prices},
        }


class FeaturePriceCurrency(db.Model):
    __tablename__ = 'featurepricecurrency'
    id = db.Column(db.Integer, primary_key=True)
    feature_price_id = db.Column(db.Integer, db.ForeignKey('featureprice.id'), nullable=False)
    currency = db.Column(db.String(10), nullable=False)
    price = db.Column(db.Numeric(12, 2), nullable=False)

    __table_args__ = (
        db.UniqueConstraint('feature_price_id', 'currency', name='uq_feature_currency'),
    )




class EUDRStatement(db.Model):
    __tablename__ = 'eudr_statements'
    id = db.Column(db.Integer, primary_key=True)
    internal_reference_number = db.Column(db.String(255), nullable=False)
    dds_identifier = db.Column(db.String(255), unique=True, nullable=True)
    activity_type = db.Column(db.String(50), nullable=True)
    border_cross_country = db.Column(db.String(10), nullable=True)
    country_of_activity = db.Column(db.String(100), nullable=True)
    comment = db.Column(db.Text, nullable=True)
    geo_location_confidential = db.Column(db.Boolean, default=False)
    operator_identifier_type = db.Column(db.String(100), nullable=True)
    operator_identifier_value = db.Column(db.String(255), nullable=True)
    operator_name = db.Column(db.String(255), nullable=True)
    operator_country = db.Column(db.String(100), nullable=True)
    operator_address = db.Column(db.String(255), nullable=True)   # garde pour fullAddress (rétro-compat)
    operator_street = db.Column(db.String(255), nullable=True)     # ★ NOUVEAU
    operator_postal_code = db.Column(db.String(20), nullable=True) # ★ NOUVEAU
    operator_city = db.Column(db.String(150), nullable=True)       # ★ NOUVEAU
    operator_email = db.Column(db.String(255), nullable=True)
    operator_phone = db.Column(db.String(50), nullable=True)
    description_of_goods = db.Column(db.String(255), nullable=True)
    hs_heading = db.Column(db.String(50), nullable=True)
    scientific_name = db.Column(db.String(255), nullable=True)
    common_name = db.Column(db.String(255), nullable=True)
    volume = db.Column(db.Float, nullable=True)
    net_weight = db.Column(db.Float, nullable=True)
    supplementary_unit = db.Column(db.String(50), nullable=True)
    supplementary_unit_qualifier = db.Column(db.String(50), nullable=True)
    producers_json = db.Column(db.Text, nullable=True)
    last_response_code = db.Column(db.Integer, nullable=True)
    last_response_text = db.Column(db.Text, nullable=True)
    reference_number = db.Column(db.String(255), nullable=True)
    verification_code = db.Column(db.String(255), nullable=True)
    status = db.Column(db.String(100), nullable=True)
    status_date = db.Column(db.DateTime, nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    modified_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class QRCode(db.Model):
    __tablename__ = 'qrcode'
    id = db.Column(db.Integer, primary_key=True)
    hash_md5 = db.Column(db.String(32), unique=True, nullable=False)
    data_base64 = db.Column(db.Text, nullable=False)
    description = db.Column(db.Text, nullable=True)
    qr_type = db.Column(db.String(50), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    modified_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    @property
    def data_dict(self):
        """Décode data_base64 -> dict JSON. Retourne {} si absent/invalide."""
        import json
        if not self.data_base64:
            return {}
        try:
            return json.loads(b64decode(self.data_base64.encode('utf-8')).decode('utf-8'))
        except Exception:
            return {}

    def __repr__(self):
        return f"<QRCode(id={self.id}, hash={self.hash_md5}, user={self.created_by})>"


class Certificate(db.Model):
    __tablename__ = 'certificate'
    id = db.Column(db.Integer, primary_key=True)
    certificate_id = db.Column(db.String(100), unique=True, nullable=False)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    certificate_type = db.Column(db.String(50), nullable=False)
    total_farms = db.Column(db.Integer, nullable=False)
    compliant_100_count = db.Column(db.Integer, default=0)
    likely_compliant_count = db.Column(db.Integer, default=0)
    not_compliant_count = db.Column(db.Integer, default=0)
    compliant_100_percent = db.Column(db.Float, default=0.0)
    likely_compliant_percent = db.Column(db.Float, default=0.0)
    not_compliant_percent = db.Column(db.Float, default=0.0)
    overall_compliance_rate = db.Column(db.Float, default=0.0)
    title = db.Column(db.String(255), nullable=False)
    issue_date = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    valid_until = db.Column(db.DateTime, nullable=False)
    pdf_data_base64 = db.Column(db.Text, nullable=True)
    qr_code_data = db.Column(db.Text, nullable=True)
    status = db.Column(db.String(50), default='active')
    download_count = db.Column(db.Integer, default=0)
    last_downloaded = db.Column(db.DateTime, nullable=True)
    ip_address = db.Column(db.String(50), nullable=True)
    user_agent = db.Column(db.String(255), nullable=True)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    modified_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)

    user = db.relationship('User', foreign_keys=[user_id], backref='certificates')

    def __repr__(self):
        return (f"<Certificate(id={self.certificate_id}, "
                f"user_id={self.user_id}, type={self.certificate_type})>")

    def to_dict(self):
        return {
            'id': self.id,
            'certificate_id': self.certificate_id,
            'user_id': self.user_id,
            'certificate_type': self.certificate_type,
            'total_farms': self.total_farms,
            'compliance_status': {
                'compliant_100':    self.compliant_100_count,
                'likely_compliant': self.likely_compliant_count,
                'not_compliant':    self.not_compliant_count,
            },
            'compliance_percentages': {
                'compliant_100_percent':    self.compliant_100_percent,
                'likely_compliant_percent': self.likely_compliant_percent,
                'not_compliant_percent':    self.not_compliant_percent,
                'overall_rate':             self.overall_compliance_rate,
            },
            'title':          self.title,
            'issue_date':     self.issue_date.isoformat() if self.issue_date else None,
            'valid_until':    self.valid_until.isoformat() if self.valid_until else None,
            'status':         self.status,
            'download_count': self.download_count,
        }


class BlogPost(db.Model):
    __tablename__ = 'blogpost'
    id          = db.Column(db.Integer, primary_key=True)
    slug        = db.Column(db.String(200), unique=True, nullable=False)
    title       = db.Column(db.String(255), nullable=False)
    excerpt     = db.Column(db.Text, nullable=False)
    author      = db.Column(db.String(100), nullable=False)
    category    = db.Column(db.String(50), nullable=False)
    tags        = db.Column(db.JSON, default=list)
    read_time   = db.Column(db.String(20), nullable=True)
    cover_image = db.Column(db.String(500), nullable=True)
    created_at  = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at  = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by  = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)

    def to_dict(self):
        return {
            'id':          self.id,
            'slug':        self.slug,
            'title':       self.title,
            'excerpt':     self.excerpt,
            'author':      self.author,
            'category':    self.category,
            'tags':        self.tags or [],
            'read_time':   self.read_time,
            'cover_image': self.cover_image,
            'created_at':  self.created_at.isoformat(),
        }


class GFWLog(db.Model):
    __tablename__ = 'gfwlog'
    id          = db.Column(db.Integer, primary_key=True)
    user_id     = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    guest_phone = db.Column(db.String(20), nullable=True)
    action_type = db.Column(db.String(50), nullable=False)
    entity_type = db.Column(db.String(20), nullable=True)
    entity_id   = db.Column(db.String(100), nullable=True)
    # ✅ Référent/agent de terrain ayant accompagné la soumission guest (saisi
    # librement dans StepUserInfo.jsx côté frontend) — permet l'export CSV
    # des soumissions par agent (commissions, suivi terrain).
    agent_id    = db.Column(db.String(100), nullable=True, index=True)
    ip_address  = db.Column(db.String(50), nullable=True)
    user_agent  = db.Column(db.String(255), nullable=True)
    created_at  = db.Column(db.DateTime, default=datetime.utcnow)


class SMSLog(db.Model):
    __tablename__ = 'smslog'
    id        = db.Column(db.Integer, primary_key=True)
    user_id   = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    phone     = db.Column(db.String(20), nullable=False)
    message   = db.Column(db.Text, nullable=True)
    status    = db.Column(db.String(20), nullable=False, default='pending')
    http_code = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)


class SentinelCache(db.Model):
    __tablename__ = 'sentinelcache'
    id            = db.Column(db.Integer, primary_key=True)
    farm_id       = db.Column(db.String(50), nullable=False, unique=True, index=True)
    history_json  = db.Column(LONGTEXT, nullable=True)
    forecast_json = db.Column(LONGTEXT, nullable=True)
    ltv_json      = db.Column(db.Text, nullable=True)
    period_from   = db.Column(db.String(20), nullable=True)
    period_to     = db.Column(db.String(20), nullable=True)
    stale_after   = db.Column(db.DateTime, nullable=True)
    created_at    = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at    = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def is_stale(self):
        if not self.stale_after:
            return True
        return datetime.utcnow() > self.stale_after

    def get_history(self):
        import json
        return json.loads(self.history_json) if self.history_json else []

    def get_forecast(self):
        import json
        return json.loads(self.forecast_json) if self.forecast_json else {}

    def get_ltv(self):
        import json
        return json.loads(self.ltv_json) if self.ltv_json else None

    def __repr__(self):
        return f'<SentinelCache farm={self.farm_id} stale={self.is_stale()}>'


class GuestSentinelCache(db.Model):
    __tablename__ = 'guestsentinelcache'
    id                  = db.Column(db.Integer, primary_key=True)
    guest_phone_number  = db.Column(db.String(20), nullable=False, index=True)
    polygon_hash        = db.Column(db.String(32), nullable=False, index=True)
    history_json        = db.Column(LONGTEXT, nullable=True)
    forecast_json       = db.Column(LONGTEXT, nullable=True)
    ltv_json            = db.Column(db.Text, nullable=True)
    period_from         = db.Column(db.String(20), nullable=True)
    period_to           = db.Column(db.String(20), nullable=True)
    stale_after         = db.Column(db.DateTime, nullable=True)
    created_at          = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at          = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint('guest_phone_number', 'polygon_hash', name='uq_guest_phone_polygon'),
    )

    def is_stale(self):
        if not self.stale_after:
            return True
        return datetime.utcnow() > self.stale_after

    def get_history(self):
        import json
        return json.loads(self.history_json) if self.history_json else []

    def get_forecast(self):
        import json
        return json.loads(self.forecast_json) if self.forecast_json else {}

    def get_ltv(self):
        import json
        return json.loads(self.ltv_json) if self.ltv_json else None

    def __repr__(self):
        return f'<GuestSentinelCache phone={self.guest_phone_number} hash={self.polygon_hash[:8]} stale={self.is_stale()}>'


crop_hscode = db.Table(
    'crop_hscode',
    db.Column('crop_id', db.Integer, db.ForeignKey('crop.id'), primary_key=True),
    db.Column('hscode_id', db.Integer, db.ForeignKey('hscode.id'), primary_key=True),
)


class HSCode(db.Model):
    __tablename__ = 'hscode'
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(10), nullable=False, unique=True)       # ex: "1801", "ex 4101"
    description = db.Column(db.String(500), nullable=False)
    eudr_commodity = db.Column(db.String(50), nullable=False)          # Cattle, Cocoa, Coffee, Oil palm, Rubber, Soya, Wood
    is_ex_code = db.Column(db.Boolean, default=False)                  # True si "ex" (couverture partielle du code)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    modified_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    created_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)

    crops = db.relationship('Crop', secondary=crop_hscode, backref=db.backref('hs_codes', lazy=True))

    # Verdict TRACES pour le code tel quel (ex. "0901") : True accepté, False refusé
    # (EUDR-COMMODITIES-HS-CODE-INVALID), None pas encore vérifié. Voir hscode_sync.py.
    traces_valid = db.Column(db.Boolean, nullable=True)
    traces_checked_at = db.Column(db.DateTime, nullable=True)
    subheadings = db.relationship('HSCodeSubheading', backref='hscode', lazy=True,
                                  cascade='all, delete-orphan', order_by='HSCodeSubheading.code')

    @property
    def digits(self):
        return ''.join(ch for ch in (self.code or '') if ch.isdigit())

    def __repr__(self):
        return f"<HSCode(code={self.code}, commodity={self.eudr_commodity})>"

    def to_dict(self):
        return {
            'id': self.id,
            'code': self.code,
            'description': self.description,
            'eudr_commodity': self.eudr_commodity,
            'is_ex_code': self.is_ex_code,
        }



class HSCodeSubheading(db.Model):
    """
    Sous-positions HS à 6 chiffres (nomenclature du Système harmonisé) d'un code
    de l'Annexe I, avec le verdict de TRACES. Alimentée par hscode_sync.py, pour
    que le formulaire DDS ne propose que des codes acceptés par l'EUDR.
    """
    __tablename__ = 'hscode_subheading'
    id = db.Column(db.Integer, primary_key=True)
    hscode_id = db.Column(db.Integer, db.ForeignKey('hscode.id', ondelete='CASCADE'), nullable=False, index=True)
    code = db.Column(db.String(6), nullable=False)
    description = db.Column(db.String(500), nullable=True)
    traces_valid = db.Column(db.Boolean, nullable=True)
    traces_checked_at = db.Column(db.DateTime, nullable=True)

    __table_args__ = (db.UniqueConstraint('hscode_id', 'code', name='uq_hscode_subheading_code'),)

class ProductCategory(db.Model):
    __tablename__ = 'productcategory'
    id           = db.Column(db.Integer, primary_key=True)
    name         = db.Column(db.String(100), nullable=False, unique=True)
    slug         = db.Column(db.String(100), unique=True, nullable=False)
    description  = db.Column(db.Text, nullable=True)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    created_by   = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)

    def to_dict(self):
        return {'id': self.id, 'name': self.name, 'slug': self.slug, 'description': self.description}


 
class EcoProduct(db.Model):
    __tablename__ = 'ecoproduct'
 
    id          = db.Column(db.Integer, primary_key=True)
    name        = db.Column(db.String(255), nullable=False)
    slug        = db.Column(db.String(191), unique=True, nullable=False)
    description = db.Column(db.Text, nullable=True)
    category_id = db.Column(db.Integer, db.ForeignKey('productcategory.id'), nullable=False)
 
    # ── Prix ─────────────────────────────────────────────────────────────────
    # `price` est TOUJOURS un prix par `unit`. En mode 'lot' et 'weight',
    # unit='kg', donc price = prix au kg — exactement comme sur une enchère.
    price            = db.Column(db.Numeric(12, 2), nullable=False)
    compare_at_price = db.Column(db.Numeric(12, 2), nullable=True)
    currency         = db.Column(db.String(10), default='USD')
    unit             = db.Column(db.String(20), default='kg')
 
    # ── Mode de vente & stock ────────────────────────────────────────────────
    # stock_qty est exprimé en `unit`. Numeric(12,3) et pas Integer : on doit
    # pouvoir vendre 12.500 kg. Le millième suffit largement pour du café.
    sale_mode           = db.Column(db.String(10), nullable=False, default='unit')
    stock_qty           = db.Column(db.Numeric(12, 3), nullable=False, default=0)
    min_order_qty       = db.Column(db.Numeric(12, 3), nullable=False, default=1)
    order_step          = db.Column(db.Numeric(12, 3), nullable=False, default=1)
    low_stock_threshold = db.Column(db.Numeric(12, 3), default=5)
 
    # Produit réservé aux enchères : n'apparaît pas dans la grille boutique.
    is_auction_only = db.Column(db.Boolean, default=False)
 
    sku = db.Column(db.String(100), unique=True, nullable=True)
 
    # ── Traçabilité — le lien qui manquait ───────────────────────────────────
    # Rattache le produit à une parcelle réelle. C'est ce qui permet d'afficher
    # la géolocalisation, le couvert forestier 2020 et le statut EUDR sur la
    # fiche produit, au lieu d'une simple promesse marketing.
    farm_id               = db.Column(db.String(50), db.ForeignKey('farm.farm_id'), nullable=True)
    # Warehouse receipt of the lot: its grade and quality measurements are shown to buyers.
    receipt_id            = db.Column(db.Integer, db.ForeignKey('warehousereceipt.id'), nullable=True, index=True)
    origin_country        = db.Column(db.String(100), nullable=True)
    is_deforestation_free = db.Column(db.Boolean, default=False)
    certification_labels  = db.Column(db.JSON, default=list)
 
    # ── Storytelling ─────────────────────────────────────────────────────────
    # origin_story reste pour la compatibilité, mais story_blocks est le nouveau
    # format : [{"type": "text"|"quote"|"image"|"stat", "content": "...",
    #            "caption": "...", "author": "..."}]
    origin_story   = db.Column(db.Text, nullable=True)
    story_blocks   = db.Column(db.JSON, default=list)
    farmer_name    = db.Column(db.String(150), nullable=True)
    harvest_year   = db.Column(db.Integer, nullable=True)
 
    # Fiche technique — le vocabulaire attendu par un acheteur de spécialité.
    altitude_m     = db.Column(db.Integer, nullable=True)
    varietal       = db.Column(db.String(120), nullable=True)   # SL28, Trinitario…
    process_method = db.Column(db.String(80), nullable=True)    # Washed, Natural…
    tasting_notes  = db.Column(db.JSON, default=list)
    cupping_score  = db.Column(db.Float, nullable=True)
 
    is_active    = db.Column(db.Boolean, default=True)
    is_featured  = db.Column(db.Boolean, default=False)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by   = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
 
    category = db.relationship('ProductCategory', backref='products')
    images   = db.relationship('EcoProductImage', backref='product', lazy=True,
                               cascade='all, delete-orphan',
                               order_by='EcoProductImage.position')
    farm     = db.relationship('Farm', foreign_keys=[farm_id],
                               primaryjoin='EcoProduct.farm_id == Farm.farm_id',
                               uselist=False, viewonly=True)
    receipt  = db.relationship('WarehouseReceipt', foreign_keys=[receipt_id])
 
    # ── Règles métier ────────────────────────────────────────────────────────
 
    @property
    def is_lot(self):
        return self.sale_mode == 'lot'
 
    @property
    def total_price(self):
        """Prix du lot entier — n'a de sens qu'en mode 'lot'."""
        if not self.is_lot or self.price is None or self.stock_qty is None:
            return None
        return Decimal(str(self.price)) * self.stock_qty
     
    def is_valid_quantity(self, qty):
        """Une quantité est valide si elle respecte min, pas et stock disponible.
 
        Mode 'lot' : min = pas = stock_qty, donc la seule quantité acceptée est
        le lot entier. La règle est la même pour les trois modes, c'est la
        configuration qui change — pas le code.
        """
        qty = Decimal(str(qty))
        if qty <= ZERO or qty > self.stock_qty:
            return False
        if qty < self.min_order_qty:
            return False
        step = self.order_step or Decimal('1')
        if step > ZERO and ((qty - self.min_order_qty) % step) != ZERO:
            return False
        return True
 
    def stock_status(self):
        if self.stock_qty is None or self.stock_qty <= ZERO:
            return 'out'
        if self.low_stock_threshold and self.stock_qty <= self.low_stock_threshold:
            return 'low'
        return 'ok'
 
    def to_dict(self, with_traceability=False):
        data = {
            'id': self.id, 'name': self.name, 'slug': self.slug,
            'description': self.description,
            'category_id': self.category_id,
            'category': self.category.name if self.category else None,
 
            'price': _f(self.price),
            'compare_at_price': _f(self.compare_at_price),
            'currency': self.currency,
            'unit': self.unit,
 
            'sale_mode': self.sale_mode,
            'stock_qty': _f(self.stock_qty),
            'min_order_qty': _f(self.min_order_qty),
            'order_step': _f(self.order_step),
            'low_stock_threshold': _f(self.low_stock_threshold),
            'stock_status': self.stock_status(),
            'total_price': _f(self.total_price),
            'is_auction_only': self.is_auction_only,
 
            'sku': self.sku,
            'origin_country': self.origin_country,
            'is_deforestation_free': self.is_deforestation_free,
            'certification_labels': self.certification_labels or [],
            'images': [img.public_url for img in self.images],
            'images_detail': [{'key': img.storage_key, 'url': img.public_url}
                              for img in self.images],
            'origin_story': self.origin_story,
            'story_blocks': self.story_blocks or [],
            'farmer_name': self.farmer_name,
            'harvest_year': self.harvest_year,
            'farm_id': self.farm_id,
            'receipt_serial': self.receipt.serial if self.receipt else None,
 
            'altitude_m': self.altitude_m,
            'varietal': self.varietal,
            'process_method': self.process_method,
            'tasting_notes': self.tasting_notes or [],
            'cupping_score': self.cupping_score,
 
            'is_active': self.is_active,
            'is_featured': self.is_featured,
            # Lets the storefront flag new lots ("NEW") and list recent listings.
            'date_created': self.date_created.isoformat() if self.date_created else None,
        }
        if with_traceability:
            data['traceability'] = self.traceability_dict()
            data['quality'] = self.receipt.quality_dict() if self.receipt else None
        return data
 
    def traceability_dict(self):
        """Les preuves réelles tirées de la base Nkusu, pas des affirmations.
 
        Retourne None si le produit n'est rattaché à aucune parcelle — dans ce
        cas le front n'affiche simplement pas le panneau de preuve.
        """
        from app.models import FarmReport, Farm  # import local : évite le cycle
 
        farm = Farm.query.filter_by(farm_id=self.farm_id).first() if self.farm_id else None
        if not farm:
            return None
 
        report = FarmReport.query.filter_by(farm_id=farm.id) \
                                 .order_by(FarmReport.date_created.desc()).first()
        return {
            'farm_id': farm.farm_id,
            'farm_name': farm.name,
            'subcounty': farm.subcounty,
            'country': farm.country,
            'geolocation': farm.geolocation,
            'forest_cover_2020': report.forest_cover_2020 if report else None,
            'tree_cover_loss': report.tree_cover_loss if report else None,
            'radd_alert': report.radd_alert if report else None,
            'protected_area_status': report.protected_area_status if report else None,
            'eudr_compliance_assessment': report.eudr_compliance_assessment if report else None,
            'assessed_on': report.date_created.isoformat() if report and report.date_created else None,
        }

class EcoProductImage(db.Model):
    __tablename__ = 'ecoproductimage'
    id          = db.Column(db.Integer, primary_key=True)
    product_id  = db.Column(db.Integer, db.ForeignKey('ecoproduct.id'), nullable=False)
    # La clé de stockage : "products/ab12cd.jpg". C'est elle qui fait foi.
    storage_key = db.Column(db.String(500), nullable=True)
    # `url` reste pour les lignes antérieures à la migration 02. nullable=True
    # est indispensable : les nouvelles images ne renseignent que storage_key.
    url         = db.Column(db.String(500), nullable=True)
    is_primary  = db.Column(db.Boolean, default=False)
    position    = db.Column(db.Integer, default=0)

    @property
    def public_url(self):
        """L'URL est construite à la demande, jamais stockée. Migrer vers S3
        ne demandera alors aucune réécriture de la base."""
        if self.storage_key:
            from app.utils.storage import get_storage
            return get_storage().url(self.storage_key)
        return self.url


class EcoOrder(db.Model):
    __tablename__ = 'ecoorder'
    id                = db.Column(db.Integer, primary_key=True)
    user_id           = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    guest_email       = db.Column(db.String(255), nullable=True)
    guest_name        = db.Column(db.String(255), nullable=True)
    guest_phone       = db.Column(db.String(20), nullable=True)
    shipping_address  = db.Column(db.Text, nullable=True)
    total_amount = db.Column(db.Numeric(12, 2), nullable=False)
    currency          = db.Column(db.String(10), default='UGX')
    status            = db.Column(db.String(50), default='pending')  # pending, paid, shipped, delivered, cancelled, refunded
    payment_method    = db.Column(db.String(50), default='dpo')
    dpo_trans_token   = db.Column(db.String(100), nullable=True, unique=True)
    dpo_trans_ref     = db.Column(db.String(100), nullable=True)
    date_created      = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated      = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)  # ★ NOUVEAU

    items = db.relationship('EcoOrderItem', backref='order', lazy=True, cascade='all, delete-orphan')
    user  = db.relationship('User', foreign_keys=[user_id])  # ★ NOUVEAU — pour afficher le nom du compte si connecté

    def to_dict(self):
        # Nom/contact affiché à l'admin : priorité au compte utilisateur si présent, sinon aux infos invité
        customer_name  = self.guest_name or (self.user.username if self.user else None)
        customer_email = self.guest_email or (self.user.email if self.user else None)

        return {
            'id': self.id,
            'user_id': self.user_id,
            'customer_name': customer_name,
            'customer_email': customer_email,
            'guest_phone': self.guest_phone,
            'shipping_address': self.shipping_address,
            'status': self.status,
            'total_amount': _f(self.total_amount),
            'currency': self.currency,
            'payment_method': self.payment_method,
            'dpo_trans_ref': self.dpo_trans_ref,
            'date_created': self.date_created.isoformat() if self.date_created else None,
            'date_updated': self.date_updated.isoformat() if self.date_updated else None,
            'items': [i.to_dict() for i in self.items],
            'item_count': _f(sum(i.quantity for i in self.items)),        }


 
class EcoOrderItem(db.Model):
    __tablename__ = 'ecoorderitem'
    id         = db.Column(db.Integer, primary_key=True)
    order_id   = db.Column(db.Integer, db.ForeignKey('ecoorder.id'), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey('ecoproduct.id'), nullable=False)
    quantity   = db.Column(db.Numeric(12, 3), nullable=False)   # en `unit` (kg le plus souvent)
    unit_price = db.Column(db.Numeric(12, 2), nullable=False)   # gelé au moment de l'achat
    unit       = db.Column(db.String(20), nullable=True)        # gelé aussi : 'kg', 'bag'…
 
    # Renseigné si la ligne provient d'une enchère gagnée.
    auction_lot_id = db.Column(db.Integer, db.ForeignKey('auctionlot.id'), nullable=True)
 
    product = db.relationship('EcoProduct')
 
    def to_dict(self):
        return {
            'id': self.id,
            'product_id': self.product_id,
            'product_name': self.product.name if self.product else 'Deleted product',
            'product_image': (self.product.images[0].public_url
                              if self.product and self.product.images else None),
            'quantity': _f(self.quantity),
            'unit': self.unit or (self.product.unit if self.product else None),
            'unit_price': _f(self.unit_price),
            'line_total': _f(Decimal(str(self.unit_price)) * self.quantity)
                          if self.unit_price is not None and self.quantity is not None else None,
            'auction_lot_id': self.auction_lot_id,
        }


class StockMovement(db.Model):
    __tablename__ = 'stockmovement'
    id              = db.Column(db.Integer, primary_key=True)
    product_id      = db.Column(db.Integer, db.ForeignKey('ecoproduct.id'), nullable=False)
    order_id        = db.Column(db.Integer, db.ForeignKey('ecoorder.id'), nullable=True)
    quantity_change = db.Column(db.Numeric(12, 3), nullable=False)
    stock_before    = db.Column(db.Numeric(12, 3), nullable=False)
    stock_after     = db.Column(db.Numeric(12, 3), nullable=False)
    # 'sale', 'initial', 'manual_adjustment', 'restock', 'damage', 'return', 'auction_sale'
    reason          = db.Column(db.String(30), nullable=False)
    note            = db.Column(db.String(255), nullable=True)
    created_by      = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    date_created    = db.Column(db.DateTime, default=datetime.utcnow)
 
    product = db.relationship(
        'EcoProduct',
        backref=db.backref('stock_movements', lazy=True,
                           order_by='StockMovement.date_created.desc()')
    )
 
    def to_dict(self):
        return {
            'id': self.id,
            'product_id': self.product_id,
            'order_id': self.order_id,
            'quantity_change': _f(self.quantity_change),
            'stock_before': _f(self.stock_before),
            'stock_after': _f(self.stock_after),
            'reason': self.reason,
            'note': self.note,
            'created_by': self.created_by,
            'date_created': self.date_created.isoformat() if self.date_created else None,
        }
# =============================================================================
#  ENCHÈRES
# =============================================================================
 
class Auction(db.Model):
    """Une vente aux enchères : une fenêtre de temps, plusieurs lots."""
    __tablename__ = 'auction'
 
    id            = db.Column(db.Integer, primary_key=True)
    name          = db.Column(db.String(255), nullable=False)
    slug          = db.Column(db.String(191), unique=True, nullable=False)
    subtitle      = db.Column(db.String(255), nullable=True)
    description   = db.Column(db.Text, nullable=True)
    cover_image   = db.Column(db.String(500), nullable=True)
 
    starts_at     = db.Column(db.DateTime, nullable=False)
    ends_at       = db.Column(db.DateTime, nullable=False)
 
    # Anti-sniping : toute enchère posée dans les N dernières minutes repousse
    # la fin du lot d'autant. Sans ça, un script rafle tous les lots à la
    # dernière seconde et les vrais acheteurs abandonnent.
    anti_snipe_minutes = db.Column(db.Integer, default=3)
 
    currency      = db.Column(db.String(10), default='USD')
    # draft -> scheduled -> live -> closed
    status        = db.Column(db.String(20), nullable=False, default='draft')
    is_published  = db.Column(db.Boolean, default=False)
    # ── Accès et garantie de paiement ────────────────────────────────────────
    access_mode            = db.Column(db.String(20), nullable=False, default='open')
    deposit_amount         = db.Column(db.Numeric(12, 2), nullable=True)
    # Plafond accordé = caution × multiplicateur. 10 est le réglage courant
    # dans les ventes de café : 500 de caution ouvrent 5 000 d'exposition.
    deposit_multiplier     = db.Column(db.Integer, default=10)
    payment_deadline_hours = db.Column(db.Integer, default=72)
 
    date_created  = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated  = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by    = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
 
    lots = db.relationship('AuctionLot', backref='auction', lazy=True,
                           cascade='all, delete-orphan',
                           order_by='AuctionLot.lot_number')
 
    @property
    def is_live(self):
        now = datetime.utcnow()
        return self.status == 'live' and self.starts_at <= now < self.ends_at
 
    def stats(self):
        """Les quatre chiffres de l'en-tête : nombre d'enchères, valeur totale,
        moyenne pondérée au kg, prix du lot le plus cher."""
        total_bids = sum(l.bid_count or 0 for l in self.lots)
        total_value = sum((l.current_price_per_kg or ZERO) * l.weight_kg
                          for l in self.lots if l.bid_count)
        total_weight = sum(l.weight_kg for l in self.lots if l.bid_count)
        highest = max((l.current_price_per_kg or ZERO for l in self.lots), default=ZERO)
        return {
            'total_bids': total_bids,
            'total_value': _f(total_value),
            'weighted_average_per_kg': _f(total_value / total_weight) if total_weight else 0.0,
            'highest_lot_price_per_kg': _f(highest),
            'lot_count': len(self.lots),
        }
 
    def to_dict(self, with_lots=False):
        data = {
            'id': self.id, 'name': self.name, 'slug': self.slug,
            'subtitle': self.subtitle, 'description': self.description,
            'cover_image': self.cover_image,
            'starts_at': self.starts_at.isoformat() if self.starts_at else None,
            'ends_at': self.ends_at.isoformat() if self.ends_at else None,
            'anti_snipe_minutes': self.anti_snipe_minutes,
            'currency': self.currency,
            'status': self.status,
            'is_live': self.is_live,
            'is_published': self.is_published,
            'stats': self.stats(),
            'access_mode': self.access_mode,
            'deposit_amount': _f(self.deposit_amount),
            'deposit_multiplier': self.deposit_multiplier,
            'payment_deadline_hours': self.payment_deadline_hours,
        }
        if with_lots:
            data['lots'] = [l.to_dict() for l in self.lots]
        return data
 
 
class AuctionLot(db.Model):
    """Un lot mis aux enchères.
 
    Pointe obligatoirement vers un EcoProduct : c'est lui qui porte le nom, les
    images, l'histoire et la traçabilité. Le lot ne porte que l'état de
    l'enchère. Aucune duplication de contenu.
    """
    __tablename__ = 'auctionlot'
 
    id         = db.Column(db.Integer, primary_key=True)
    auction_id = db.Column(db.Integer, db.ForeignKey('auction.id'), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey('ecoproduct.id'), nullable=False)
    lot_number = db.Column(db.Integer, nullable=False)
 
    weight_kg             = db.Column(db.Numeric(12, 3), nullable=False)
    starting_price_per_kg = db.Column(db.Numeric(12, 2), nullable=False)
    min_increment         = db.Column(db.Numeric(12, 2), nullable=False, default=Decimal('0.50'))
    # Prix de réserve : en dessous, le lot n'est pas adjugé. Jamais exposé au public.
    reserve_price_per_kg  = db.Column(db.Numeric(12, 2), nullable=True)
 
    current_price_per_kg  = db.Column(db.Numeric(12, 2), nullable=True)
    bid_count             = db.Column(db.Integer, default=0)
    winner_user_id        = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
 
    # Fin propre au lot : décalée par l'anti-sniping, indépendamment des autres.
    ends_at = db.Column(db.DateTime, nullable=True)
 
# scheduled -> live -> awaiting_payment -> sold | unsold | cancelled    
    status   = db.Column(db.String(20), nullable=False, default='scheduled')
    order_id = db.Column(db.Integer, db.ForeignKey('ecoorder.id'), nullable=True)
    # Échéance de paiement du lot adjugé. Passé ce délai, la caution est
    # saisie et le lot repart au second enchérisseur.
    payment_due_at = db.Column(db.DateTime, nullable=True)
    default_count  = db.Column(db.Integer, default=0)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
 
    product = db.relationship('EcoProduct')
    bids    = db.relationship('Bid', backref='lot', lazy=True,
                              cascade='all, delete-orphan',
                              order_by='Bid.date_created.desc()')
 
    __table_args__ = (
        db.UniqueConstraint('auction_id', 'lot_number', name='uq_auction_lot_number'),
    )
 
    @property
    def next_min_bid(self):
        """Le montant minimum acceptable pour la prochaine enchère."""
        if self.current_price_per_kg is None:
            return self.starting_price_per_kg
        return self.current_price_per_kg + self.min_increment
 
    @property
    def effective_ends_at(self):
        return self.ends_at or (self.auction.ends_at if self.auction else None)
 
    @property
    def is_open(self):
        end = self.effective_ends_at
        return (self.status == 'live'
                and end is not None
                and datetime.utcnow() < end)
 
    def extend_for_anti_snipe(self):
        """Repousse la fin du lot si l'enchère arrive dans la fenêtre critique.
        Retourne True si une prolongation a eu lieu."""
        window = timedelta(minutes=self.auction.anti_snipe_minutes or 0)
        if not window:
            return False
        end = self.effective_ends_at
        now = datetime.utcnow()
        if end and (end - now) < window:
            self.ends_at = now + window
            return True
        return False
 
    def to_dict(self, include_product=True, for_admin=False):
        data = {
            'id': self.id,
            'auction_id': self.auction_id,
            'product_id': self.product_id,
            'lot_number': self.lot_number,
            'weight_kg': _f(self.weight_kg),
            'starting_price_per_kg': _f(self.starting_price_per_kg),
            'min_increment': _f(self.min_increment),
            'current_price_per_kg': _f(self.current_price_per_kg),
            'next_min_bid': _f(self.next_min_bid),
            'current_total': _f((self.current_price_per_kg or self.starting_price_per_kg) * self.weight_kg),
            'bid_count': self.bid_count or 0,
            'status': self.status,
            'is_open': self.is_open,
            'ends_at': self.effective_ends_at.isoformat() if self.effective_ends_at else None,
            'currency': self.auction.currency if self.auction else 'USD',
            'auction_slug': self.auction.slug if self.auction else None,
        }
        if include_product and self.product:
            data['name'] = self.product.name
            data['image'] = self.product.images[0].public_url if self.product.images else None
            data['origin_country'] = self.product.origin_country
            data['process_method'] = self.product.process_method
            data['varietal'] = self.product.varietal
            data['is_deforestation_free'] = self.product.is_deforestation_free
        if for_admin:
            data['reserve_price_per_kg'] = _f(self.reserve_price_per_kg)
            data['winner_user_id'] = self.winner_user_id
            data['order_id'] = self.order_id
        return data
 
 
class Bid(db.Model):
    """Une enchère posée. Table en append-only : on n'édite ni ne supprime
    jamais une ligne — c'est l'historique qui fait foi en cas de litige."""
    __tablename__ = 'bid'
 
    id            = db.Column(db.Integer, primary_key=True)
    lot_id        = db.Column(db.Integer, db.ForeignKey('auctionlot.id'), nullable=False)
    user_id       = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    amount_per_kg = db.Column(db.Numeric(12, 2), nullable=False)
    is_auto       = db.Column(db.Boolean, default=False)  # posée par le proxy bidding
    date_created  = db.Column(db.DateTime, default=datetime.utcnow, index=True)
 
    user = db.relationship('User', foreign_keys=[user_id])
 
    def _bidder_type_label(self):
        """Le TYPE d'acheteur est public, son identité non.
 
        Un producteur a le droit de savoir si ses lots partent chez des
        torréfacteurs ou chez des négociants — c'est une information de
        marché, pas une levée d'anonymat.
        """
        reg = AuctionRegistration.query.filter_by(
            auction_id=self.lot.auction_id, user_id=self.user_id).first()
        return BUYER_TYPE_LABELS.get(reg.buyer_type) if reg else None
 
    def to_dict(self, mask_identity=True):
        return {
            'id': self.id,
            'lot_id': self.lot_id,
            'bidder': (f"Bidder #{self.user_id}" if mask_identity
                       else (self.user.username if self.user else None)),
            'bidder_type': self._bidder_type_label(),
            'user_id': None if mask_identity else self.user_id,
            'amount_per_kg': _f(self.amount_per_kg),
            'is_auto': self.is_auto,
            'date_created': self.date_created.isoformat() if self.date_created else None,
        }
 
 
class AutoBid(db.Model):
    """Enchère automatique (proxy bidding) : l'utilisateur fixe son maximum,
    le système enchérit pour lui au minimum nécessaire pour rester en tête.
 
    Un seul AutoBid actif par (lot, utilisateur) — relever son maximum met à
    jour la ligne existante.
    """
    __tablename__ = 'autobid'
 
    id                = db.Column(db.Integer, primary_key=True)
    lot_id            = db.Column(db.Integer, db.ForeignKey('auctionlot.id'), nullable=False)
    user_id           = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    max_amount_per_kg = db.Column(db.Numeric(12, 2), nullable=False)
    is_active         = db.Column(db.Boolean, default=True)
    date_created      = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated      = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
 
    lot  = db.relationship('AuctionLot')
    user = db.relationship('User', foreign_keys=[user_id])
 
    __table_args__ = (
        db.UniqueConstraint('lot_id', 'user_id', name='uq_autobid_lot_user'),
    )
 
    def to_dict(self):
        return {
            'id': self.id,
            'lot_id': self.lot_id,
            'max_amount_per_kg': _f(self.max_amount_per_kg),
            'is_active': self.is_active,
        }
    
class AuctionRegistration(db.Model):
    """L'inscription d'un enchérisseur à une vente.
 
    Une ligne par (vente, utilisateur). Elle porte le droit d'enchérir, le
    plafond, l'état de la caution — et désormais l'identité légale de
    l'entreprise. `company_name` est une chaîne libre : n'importe qui peut
    écrire « Coffee Co ». Un numéro d'immatriculation, lui, se vérifie, et
    c'est ce qui permet de poursuivre un défaillant.
    """
    __tablename__ = 'auctionregistration'
 
    id         = db.Column(db.Integer, primary_key=True)
    auction_id = db.Column(db.Integer, db.ForeignKey('auction.id'), nullable=False)
    user_id    = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
 
    # pending -> deposit_pending -> approved
    #                            -> rejected
    #         approved -> defaulted   (n'a pas payé un lot remporté)
    status = db.Column(db.String(20), nullable=False, default='pending')
 
    # Exposition maximale autorisée, toutes enchères menées confondues.
    bid_limit = db.Column(db.Numeric(12, 2), nullable=True)
 
    # ── Caution ──────────────────────────────────────────────────────────────
    # none | held | forfeited | refunded
    deposit_status   = db.Column(db.String(20), nullable=False, default='none')
    deposit_amount   = db.Column(db.Numeric(12, 2), nullable=True)
    deposit_currency = db.Column(db.String(10), nullable=True)
    deposit_paid_at  = db.Column(db.DateTime, nullable=True)
    # La caution n'est pas une commande : aucun produit, aucun stock, aucune
    # livraison. Elle porte donc ses propres références DPO.
    dpo_trans_token  = db.Column(db.String(100), nullable=True, unique=True)
    dpo_trans_ref    = db.Column(db.String(100), nullable=True)
 
    # ── Identité commerciale ─────────────────────────────────────────────────
    company_name     = db.Column(db.String(255), nullable=True)   # nom commercial
    contact_phone    = db.Column(db.String(20), nullable=True)
    contact_email    = db.Column(db.String(255), nullable=True)
    shipping_country = db.Column(db.String(100), nullable=True)
 
    # ── ★ NOUVEAU — Entité légale ────────────────────────────────────────────
    # `legal_name` est la raison sociale telle qu'elle figure au registre.
    # Elle diffère souvent du nom commercial, et c'est elle qui engage.
    legal_name               = db.Column(db.String(255), nullable=True)
    registration_number      = db.Column(db.String(100), nullable=True)
    tax_id                   = db.Column(db.String(100), nullable=True)
    country_of_incorporation = db.Column(db.String(100), nullable=True)
    business_address         = db.Column(db.String(500), nullable=True)
    website                  = db.Column(db.String(255), nullable=True)
 
    # ── ★ NOUVEAU — Profil acheteur ──────────────────────────────────────────
    buyer_type        = db.Column(db.String(20), nullable=True)
    years_in_business = db.Column(db.Integer, nullable=True)
    annual_volume_kg  = db.Column(db.Numeric(12, 2), nullable=True)
    sourcing_notes    = db.Column(db.Text, nullable=True)
 
    # ── ★ NOUVEAU — Contact responsable ──────────────────────────────────────
    # Qui engage l'entreprise. « contact@ » ne suffit pas quand un lot de
    # 3 000 $ n'est pas payé.
    contact_name = db.Column(db.String(150), nullable=True)
    contact_role = db.Column(db.String(100), nullable=True)
 
    # ── ★ NOUVEAU — Vérification ─────────────────────────────────────────────
    # unverified | pending | verified | failed
    verification_status = db.Column(db.String(20), nullable=False, default='unverified')
    verified_at         = db.Column(db.DateTime, nullable=True)
    verified_by         = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    document_key        = db.Column(db.String(500), nullable=True)
 
    approved_at  = db.Column(db.DateTime, nullable=True)
    approved_by  = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    admin_note   = db.Column(db.String(500), nullable=True)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
 
    auction = db.relationship('Auction', backref=db.backref('registrations', lazy=True))
    user    = db.relationship('User', foreign_keys=[user_id])
 
    __table_args__ = (
        db.UniqueConstraint('auction_id', 'user_id', name='uq_registration_auction_user'),
    )
 
    # ── Règles métier ────────────────────────────────────────────────────────
 
    @property
    def can_bid(self):
        return self.status == 'approved'
 
    @property
    def is_verified(self):
        return self.verification_status == 'verified'
 
    def profile_completeness(self):
        """Part du profil renseignée, de 0 à 100.
 
        Sert à deux choses : afficher une progression à l'acheteur, et
        permettre à l'admin de trier les inscriptions par sérieux plutôt que
        par date d'arrivée.
        """
        fields = [
            self.company_name, self.legal_name, self.registration_number,
            self.country_of_incorporation, self.business_address,
            self.buyer_type, self.contact_name, self.contact_phone,
            self.contact_email, self.shipping_country,
        ]
        return round(sum(1 for f in fields if f) / len(fields) * 100)
 
    def committed_exposure(self):
        """Somme de ce que l'utilisateur mène actuellement sur cette vente.
 
        On ne compte que les lots où il est en tête et encore engageants : un
        lot déjà payé ne pèse plus sur son plafond, un lot où il a été dépassé
        non plus.
        """
        from app.models import AuctionLot
        lots = AuctionLot.query.filter(
            AuctionLot.auction_id == self.auction_id,
            AuctionLot.winner_user_id == self.user_id,
            AuctionLot.status.in_(('live', 'awaiting_payment')),
        ).all()
        return sum(((l.current_price_per_kg or ZERO) * l.weight_kg for l in lots), ZERO)
 
    def remaining_limit(self):
        if self.bid_limit is None:
            return None            # aucun plafond configuré
        return self.bid_limit - self.committed_exposure()
 
    def public_profile(self):
        """Ce qui peut être montré aux autres participants.
 
        Pendant les enchères l'identité reste masquée — sinon on enchérit
        contre un nom plutôt que contre un prix. Mais le TYPE d'acheteur et le
        pays sont des informations de marché légitimes : un producteur a le
        droit de savoir si ses lots partent chez des torréfacteurs ou chez des
        négociants.
        """
        return {
            'buyer_type': self.buyer_type,
            'buyer_type_label': BUYER_TYPE_LABELS.get(self.buyer_type),
            'country': self.shipping_country or self.country_of_incorporation,
            'is_verified': self.is_verified,
        }
 
    def to_dict(self, for_admin=False):
        data = {
            'id': self.id,
            'auction_id': self.auction_id,
            'status': self.status,
            'can_bid': self.can_bid,
            'bid_limit': _f(self.bid_limit),
            'committed_exposure': _f(self.committed_exposure()),
            'remaining_limit': _f(self.remaining_limit()),
            'deposit_status': self.deposit_status,
            'deposit_amount': _f(self.deposit_amount),
            'deposit_currency': self.deposit_currency,
 
            'company_name': self.company_name,
            'buyer_type': self.buyer_type,
            'buyer_type_label': BUYER_TYPE_LABELS.get(self.buyer_type),
            'verification_status': self.verification_status,
            'is_verified': self.is_verified,
            'profile_completeness': self.profile_completeness(),
 
            # Renvoyés à l'acheteur pour qu'il retrouve son formulaire pré-rempli
            'legal_name': self.legal_name,
            'registration_number': self.registration_number,
            'tax_id': self.tax_id,
            'country_of_incorporation': self.country_of_incorporation,
            'business_address': self.business_address,
            'website': self.website,
            'years_in_business': self.years_in_business,
            'annual_volume_kg': _f(self.annual_volume_kg),
            'sourcing_notes': self.sourcing_notes,
            'contact_name': self.contact_name,
            'contact_role': self.contact_role,
            'contact_phone': self.contact_phone,
            'contact_email': self.contact_email,
            'shipping_country': self.shipping_country,
        }
        if for_admin:
            data.update({
                'user_id': self.user_id,
                'username': self.user.username if self.user else None,
                'document_key': self.document_key,
                'verified_at': self.verified_at.isoformat() if self.verified_at else None,
                'deposit_paid_at': self.deposit_paid_at.isoformat() if self.deposit_paid_at else None,
                'dpo_trans_ref': self.dpo_trans_ref,
                'admin_note': self.admin_note,
                'date_created': self.date_created.isoformat() if self.date_created else None,
            })
        return data
 
 
class BidderSanction(db.Model):
    """Trace des défauts de paiement.
 
    Une maison de vente qui ne garde pas cette mémoire réinvite l'année
    suivante celui qui n'a pas payé. La sanction porte sur l'utilisateur, pas
    sur la vente : elle bloque l'inscription aux ventes futures.
    """
    __tablename__ = 'biddersanction'
 
    id         = db.Column(db.Integer, primary_key=True)
    user_id    = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    auction_id = db.Column(db.Integer, db.ForeignKey('auction.id'), nullable=True)
    lot_id     = db.Column(db.Integer, db.ForeignKey('auctionlot.id'), nullable=True)
 
    # payment_default | manipulation | admin_block
    reason        = db.Column(db.String(30), nullable=False)
    amount_lost   = db.Column(db.Numeric(12, 2), nullable=True)   # caution saisie
    note          = db.Column(db.String(500), nullable=True)
    # Blocage à durée déterminée. NULL = définitif.
    blocked_until = db.Column(db.DateTime, nullable=True)
    is_active     = db.Column(db.Boolean, default=True)
 
    created_by   = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    date_created = db.Column(db.DateTime, default=datetime.utcnow)
 
    user = db.relationship('User', foreign_keys=[user_id])
 
    @staticmethod
    def is_blocked(user_id):
        """True si l'utilisateur a une sanction active et non expirée."""
        now = datetime.utcnow()
        q = BidderSanction.query.filter(
            BidderSanction.user_id == user_id,
            BidderSanction.is_active.is_(True),
        )
        for sanction in q.all():
            if sanction.blocked_until is None or sanction.blocked_until > now:
                return True
        return False
 
    def to_dict(self):
        return {
            'id': self.id,
            'user_id': self.user_id,
            'auction_id': self.auction_id,
            'lot_id': self.lot_id,
            'reason': self.reason,
            'amount_lost': _f(self.amount_lost),
            'note': self.note,
            'blocked_until': self.blocked_until.isoformat() if self.blocked_until else None,
            'is_active': self.is_active,
            'date_created': self.date_created.isoformat() if self.date_created else None,
        }
 
 


# ══════════════════════════════════════════════════════════════════════════════
#  ADHÉSION À LA BOURSE (2tume Membership)
# ══════════════════════════════════════════════════════════════════════════════
#
#  Jusqu'ici l'identité légale d'un acheteur vivait dans AuctionRegistration,
#  une ligne PAR VENTE : un importateur qui participe à cinq ventes refaisait
#  cinq fois son KYC. Membership porte cette identité UNE fois, au niveau de la
#  plateforme, avec une catégorie (trader, coopérative, entrepôt…), des
#  documents vérifiés par un admin et une date de validité.
#
#  Une inscription à une enchère d'un membre approuvé et vérifié est approuvée
#  d'office (voir routes/auction.py).
#
#  Catégories et documents sont PROVISOIRES : à valider avec la direction.
#  Les modifier ici suffit, le front lit /api/membership/categories.
# ══════════════════════════════════════════════════════════════════════════════

MEMBERSHIP_DOC_TYPES = {
    'certificate_of_incorporation': 'Certificate of incorporation / registration',
    'id_document':                  'ID document (passport or national ID card)',
    'tax_certificate':              'Tax registration certificate',
    'board_resolution':             'Board resolution appointing the representative',
    'warehouse_licence':            'Warehouse operating licence',
    'insurance_certificate':        'Insurance certificate (building and stock)',
    'business_licence':             'Trading or business licence',
    'member_list':                  'List of members (cooperatives)',
    'financial_statement':          'Latest financial statement',
    'other':                        'Other supporting document',
}

# required : sans eux, la candidature ne peut pas être soumise.
# optional : proposés dans le formulaire, jamais bloquants.
# Nkusu buyers (boss, 2026-12-08): a buyer applies ONCE (profile + ID, plus the
# company registration for a business), an admin verifies, then the buyer
# registers for any auction in one click. Individuals are welcome.
# The 2tume exchange categories below are kept HIDDEN ('hidden': True) so that a
# member created before keeps working; they are no longer offered.
# Changing this dict is enough: no table change, the front reads
# /api/membership/categories.
MEMBERSHIP_CATEGORIES = {
    'individual': {
        'label': 'Individual buyer',
        'description': 'Coffee lovers and private buyers who want to bid on rare lots in their own name.',
        'entity_types': ('individual',),
        'required_docs': ('id_document',),
        'required_docs_company': (),
        'optional_docs': (),
        'buyer_type': 'individual',
    },
    'roaster': {
        'label': 'Coffee roaster',
        'description': 'Roasteries, from micro-roasters to industrial roasters, buying green coffee by the lot.',
        'entity_types': ('company', 'individual'),
        'required_docs': ('id_document',),
        'required_docs_company': ('certificate_of_incorporation',),
        'optional_docs': ('tax_certificate', 'business_licence'),
        'buyer_type': 'roaster',
    },
    'importer': {
        'label': 'Importer or distributor',
        'description': 'Green coffee and cocoa importers, traders and distributors buying for resale.',
        'entity_types': ('company',),
        'required_docs': ('certificate_of_incorporation', 'id_document'),
        'required_docs_company': (),
        'optional_docs': ('tax_certificate', 'business_licence', 'board_resolution'),
        'buyer_type': 'importer',
    },
    'cafe': {
        'label': 'Café, restaurant or hotel',
        'description': 'Cafés, restaurants, hotels and offices serving traceable coffee.',
        'entity_types': ('company',),
        'required_docs': ('id_document',),
        'required_docs_company': ('certificate_of_incorporation',),
        'optional_docs': ('business_licence',),
        'buyer_type': 'cafe',
    },
    'retailer': {
        'label': 'Retailer or grocery',
        'description': 'Shops, delis and online stores selling coffee and cocoa to consumers.',
        'entity_types': ('company',),
        'required_docs': ('id_document',),
        'required_docs_company': ('certificate_of_incorporation',),
        'optional_docs': ('business_licence', 'tax_certificate'),
        'buyer_type': 'retailer',
    },
    'trader': {
        'label': 'Other business',
        'description': 'Any other business buying lots at a fixed price or at auction.',
        'entity_types': ('company', 'individual'),
        'required_docs': ('id_document',),
        'required_docs_company': ('certificate_of_incorporation',),
        'optional_docs': ('tax_certificate', 'business_licence', 'board_resolution'),
        'buyer_type': 'trader',
    },
    # ── 2tume exchange categories: hidden, kept for existing members only ──
    'cooperative': {
        'label': 'Cooperative / Farmer group', 'hidden': True,
        'description': 'Cooperatives, SACCOs and farmer groups.',
        'entity_types': ('company',), 'required_docs': ('certificate_of_incorporation', 'id_document'),
        'required_docs_company': (), 'optional_docs': ('member_list', 'tax_certificate'), 'buyer_type': 'cooperative',
    },
    'warehouse_operator': {
        'label': 'Warehouse operator', 'hidden': True,
        'description': 'Warehouse operators.',
        'entity_types': ('company',), 'required_docs': ('certificate_of_incorporation', 'id_document'),
        'required_docs_company': (), 'optional_docs': (), 'buyer_type': 'other',
    },
    'service_provider': {
        'label': 'Agri service provider', 'hidden': True,
        'description': 'Agri service providers.',
        'entity_types': ('company',), 'required_docs': ('certificate_of_incorporation', 'id_document'),
        'required_docs_company': (), 'optional_docs': (), 'buyer_type': 'other',
    },
    'financier': {
        'label': 'Financier / Lender', 'hidden': True,
        'description': 'Banks and lenders.',
        'entity_types': ('company',), 'required_docs': ('certificate_of_incorporation', 'id_document'),
        'required_docs_company': (), 'optional_docs': (), 'buyer_type': 'other',
    },
}

# draft -> submitted -> approved
#                    -> rejected   (peut corriger et resoumettre)
# approved -> suspended -> approved (réintégration)
# approved -> expired               (valid_until dépassée, calculé)
MEMBERSHIP_STATUSES = ('draft', 'submitted', 'approved', 'rejected', 'suspended')
# Même vocabulaire que AuctionRegistration, pour que l'admin s'y retrouve.
MEMBERSHIP_VERIFICATION = ('unverified', 'pending', 'verified', 'failed')
MEMBERSHIP_DOC_STATUSES = ('pending', 'accepted', 'rejected')


def membership_required_docs(category, entity_type):
    conf = MEMBERSHIP_CATEGORIES.get(category) or {}
    docs = list(conf.get('required_docs', ()))
    if entity_type == 'company':
        docs += [d for d in conf.get('required_docs_company', ()) if d not in docs]
    return docs


class Membership(db.Model):
    """Adhésion d'un utilisateur à la bourse. Une seule par utilisateur."""
    __tablename__ = 'membership'
    __table_args__ = (
        db.UniqueConstraint('user_id', name='uq_membership_user'),
        {'mysql_engine': 'InnoDB'},
    )

    id       = db.Column(db.Integer, primary_key=True)
    user_id  = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
    category = db.Column(db.String(30), nullable=False, index=True)
    # company | individual
    entity_type = db.Column(db.String(20), nullable=False, default='company')

    status              = db.Column(db.String(20), nullable=False, default='draft', index=True)
    verification_status = db.Column(db.String(20), nullable=False, default='unverified')
    # Attribué à la première approbation, ne change plus ensuite : MBR-000012.
    member_number = db.Column(db.String(20), unique=True, nullable=True)

    # ── Entité légale (mêmes champs que AuctionRegistration) ─────────────────
    company_name             = db.Column(db.String(255), nullable=True)   # nom commercial
    legal_name               = db.Column(db.String(255), nullable=True)   # raison sociale
    registration_number      = db.Column(db.String(100), nullable=True)
    tax_id                   = db.Column(db.String(100), nullable=True)
    country_of_incorporation = db.Column(db.String(100), nullable=True)
    business_address         = db.Column(db.String(500), nullable=True)
    website                  = db.Column(db.String(255), nullable=True)

    # ── Activité ─────────────────────────────────────────────────────────────
    years_in_business = db.Column(db.Integer, nullable=True)
    annual_volume_kg  = db.Column(db.Numeric(14, 2), nullable=True)
    commodities       = db.Column(db.JSON, nullable=True)        # ["Maize", "Coffee"]
    description       = db.Column(db.Text, nullable=True)
    # Opérateur d'entrepôt : l'entrepôt (Store) qu'il exploite.
    store_id = db.Column(db.Integer, db.ForeignKey('store.id'), nullable=True)

    # ── Représentant ─────────────────────────────────────────────────────────
    contact_name  = db.Column(db.String(150), nullable=True)
    contact_role  = db.Column(db.String(100), nullable=True)
    contact_phone = db.Column(db.String(20), nullable=True)
    contact_email = db.Column(db.String(255), nullable=True)

    # ── Annuaire public ──────────────────────────────────────────────────────
    show_in_directory = db.Column(db.Boolean, nullable=False, default=True, server_default='1')

    # ── Décisions ────────────────────────────────────────────────────────────
    submitted_at = db.Column(db.DateTime, nullable=True)
    verified_at  = db.Column(db.DateTime, nullable=True)
    verified_by  = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    approved_at  = db.Column(db.DateTime, nullable=True)
    approved_by  = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    valid_until  = db.Column(db.DateTime, nullable=True)        # NULL = sans échéance
    admin_note   = db.Column(db.String(500), nullable=True)     # motif de refus / suspension
    # D'où vient le dossier : 'application' ou 'auction_import'.
    source       = db.Column(db.String(30), nullable=False, default='application')

    date_created = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    user      = db.relationship('User', foreign_keys=[user_id])
    store     = db.relationship('Store', foreign_keys=[store_id])
    documents = db.relationship('MembershipDocument', backref='membership', lazy=True,
                                cascade='all, delete-orphan',
                                order_by='MembershipDocument.uploaded_at')

    # ── Règles métier ────────────────────────────────────────────────────────

    @property
    def is_expired(self):
        return self.valid_until is not None and self.valid_until < datetime.utcnow()

    @property
    def effective_status(self):
        """Le statut tel qu'on doit l'afficher : 'expired' n'est pas stocké."""
        if self.status == 'approved' and self.is_expired:
            return 'expired'
        return self.status

    def is_active(self):
        """Membre en règle : approuvé, non expiré, sans sanction active."""
        return (self.status == 'approved' and not self.is_expired
                and not BidderSanction.is_blocked(self.user_id))

    @property
    def is_verified(self):
        return self.verification_status == 'verified'

    def required_docs(self):
        return membership_required_docs(self.category, self.entity_type)

    def missing_docs(self):
        have = {d.doc_type for d in self.documents if d.status != 'rejected'}
        return [d for d in self.required_docs() if d not in have]

    def missing_fields(self):
        fields = {
            'contact_name': 'Representative name',
            'contact_phone': 'Representative phone',
            'contact_email': 'Representative email',
            'country_of_incorporation': 'Country',
        }
        if self.entity_type == 'company':
            fields.update({
                'company_name': 'Company name',
                'legal_name': 'Registered legal name',
                'registration_number': 'Registration number',
            })
        return [label for f, label in fields.items() if not str(getattr(self, f) or '').strip()]

    def profile_completeness(self):
        """0 à 100 : champs utiles renseignés + documents requis fournis."""
        fields = [self.company_name, self.legal_name, self.registration_number,
                  self.country_of_incorporation, self.business_address,
                  self.contact_name, self.contact_phone, self.contact_email,
                  self.years_in_business, self.commodities]
        if self.entity_type == 'individual':
            fields = [self.country_of_incorporation, self.business_address, self.contact_name,
                      self.contact_phone, self.contact_email, self.commodities]
        required = self.required_docs()
        provided = len(required) - len(self.missing_docs())
        total = len(fields) + len(required)
        done = sum(1 for f in fields if f) + provided
        return round(done / total * 100) if total else 100

    def display_name(self):
        return self.company_name or self.legal_name or self.contact_name or (self.user.username if self.user else '')

    def public_dict(self):
        """Ce que montre l'annuaire public : jamais de contact ni de document."""
        conf = MEMBERSHIP_CATEGORIES.get(self.category, {})
        return {
            'member_number': self.member_number,
            'name': self.display_name(),
            'category': self.category,
            'category_label': conf.get('label', self.category),
            'country': self.country_of_incorporation,
            'commodities': self.commodities or [],
            'website': self.website,
            'is_verified': self.is_verified,
            'member_since': self.approved_at.isoformat() if self.approved_at else None,
            'warehouse': ({'name': self.store.name, 'code': self.store.code, 'district': self.store.district,
                           'location': self.store.location, 'country': self.store.country,
                           'capacity_tonnes': _f(self.store.capacity_tonnes),
                           'is_certified': bool(self.store.is_certified),
                           'commodities': [c.name for c in (self.store.accepted_crops or [])]}
                          if self.store else None),
        }

    def to_dict(self, for_admin=False):
        conf = MEMBERSHIP_CATEGORIES.get(self.category, {})
        data = {
            'id': self.id,
            'category': self.category,
            'category_label': conf.get('label', self.category),
            'entity_type': self.entity_type,
            'status': self.effective_status,
            'verification_status': self.verification_status,
            'is_verified': self.is_verified,
            'is_active': self.is_active(),
            'member_number': self.member_number,
            'company_name': self.company_name,
            'legal_name': self.legal_name,
            'registration_number': self.registration_number,
            'tax_id': self.tax_id,
            'country_of_incorporation': self.country_of_incorporation,
            'business_address': self.business_address,
            'website': self.website,
            'years_in_business': self.years_in_business,
            'annual_volume_kg': _f(self.annual_volume_kg),
            'commodities': self.commodities or [],
            'description': self.description,
            'store_id': self.store_id,
            'contact_name': self.contact_name,
            'contact_role': self.contact_role,
            'contact_phone': self.contact_phone,
            'contact_email': self.contact_email,
            'show_in_directory': self.show_in_directory,
            'profile_completeness': self.profile_completeness(),
            'required_docs': self.required_docs(),
            'missing_docs': self.missing_docs(),
            'missing_fields': self.missing_fields(),
            'documents': [d.to_dict() for d in self.documents],
            'submitted_at': self.submitted_at.isoformat() if self.submitted_at else None,
            'approved_at': self.approved_at.isoformat() if self.approved_at else None,
            'valid_until': self.valid_until.isoformat() if self.valid_until else None,
            'admin_note': self.admin_note,
        }
        if for_admin:
            sanctions = BidderSanction.query.filter_by(user_id=self.user_id).order_by(
                BidderSanction.date_created.desc()).all()
            data.update({
                'user_id': self.user_id,
                'username': self.user.username if self.user else None,
                'user_email': self.user.email if self.user else None,
                'source': self.source,
                'verified_at': self.verified_at.isoformat() if self.verified_at else None,
                'store': ({'id': self.store.id, 'name': self.store.name, 'code': self.store.code,
                           'is_certified': bool(self.store.is_certified)}
                          if self.store else None),
                'sanctions': [s.to_dict() for s in sanctions],
                'is_blocked': BidderSanction.is_blocked(self.user_id),
                'date_created': self.date_created.isoformat() if self.date_created else None,
                'date_updated': self.date_updated.isoformat() if self.date_updated else None,
            })
        return data


class MembershipDocument(db.Model):
    """Pièce justificative d'une adhésion.

    Le fichier est stocké sous le préfixe PRIVÉ 'kyc/' : la route publique
    /api/ecommerce/media le refuse, seul un admin peut le télécharger.
    """
    __tablename__ = 'membershipdocument'
    __table_args__ = {'mysql_engine': 'InnoDB'}

    id            = db.Column(db.Integer, primary_key=True)
    membership_id = db.Column(db.Integer, db.ForeignKey('membership.id'), nullable=False, index=True)
    doc_type      = db.Column(db.String(40), nullable=False)
    storage_key   = db.Column(db.String(500), nullable=False)
    original_name = db.Column(db.String(255), nullable=True)
    content_type  = db.Column(db.String(100), nullable=True)
    size_bytes    = db.Column(db.Integer, nullable=True)
    status        = db.Column(db.String(20), nullable=False, default='pending')
    review_note   = db.Column(db.String(500), nullable=True)
    reviewed_by   = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    reviewed_at   = db.Column(db.DateTime, nullable=True)
    uploaded_at   = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {
            'id': self.id,
            'doc_type': self.doc_type,
            'doc_label': MEMBERSHIP_DOC_TYPES.get(self.doc_type, self.doc_type),
            'original_name': self.original_name,
            'content_type': self.content_type,
            'size_bytes': self.size_bytes,
            'status': self.status,
            'review_note': self.review_note,
            'reviewed_at': self.reviewed_at.isoformat() if self.reviewed_at else None,
            'uploaded_at': self.uploaded_at.isoformat() if self.uploaded_at else None,
        }



# ══════════════════════════════════════════════════════════════════════════════
#  CONTRATS OTC (de gré à gré) — 2tume
# ══════════════════════════════════════════════════════════════════════════════
#
#  V1 : au comptant, sur de la marchandise DÉJÀ en entrepôt (un reçu), entre
#  membres actifs et vérifiés.
#
#    OtcRequest      demande d'achat publiée par un acheteur (« 50 t de soja grade 1 »)
#    OtcOffer        une négociation sur UN reçu : offre, contre-offres, acceptation
#    OtcOfferEvent   chaque coup de la négociation (historique)
#    OtcContract     né de l'acceptation : réserve la quantité sur le reçu,
#                    attend le paiement, puis transfère la propriété
#
#  Transfert de propriété : un reçu ENFANT est émis au nom de l'acheteur
#  (même entrepôt, même qualité, fermes au prorata) et le reçu d'origine est
#  diminué de `transferred_weight_kg`. Ce n'est pas une sortie physique :
#  aucun WarehouseMovement n'est écrit, le stock de l'entrepôt ne bouge pas.
# ══════════════════════════════════════════════════════════════════════════════

OTC_REQUEST_STATUSES  = ('open', 'closed', 'cancelled')
OTC_OFFER_STATUSES    = ('pending', 'accepted', 'rejected', 'withdrawn')
OTC_CONTRACT_STATUSES = ('awaiting_payment', 'settled', 'cancelled', 'defaulted')
# Contrats qui immobilisent encore de la marchandise sur leur reçu.
OTC_RESERVING_STATUSES = ('awaiting_payment',)


def otc_reserved_kg(receipt_id, exclude_contract_id=None):
    """Quantité déjà engagée sur un reçu par des contrats non réglés."""
    q = db.session.query(db.func.coalesce(db.func.sum(OtcContract.quantity_kg), 0)).filter(
        OtcContract.receipt_id == receipt_id,
        OtcContract.status.in_(OTC_RESERVING_STATUSES),
    )
    if exclude_contract_id:
        q = q.filter(OtcContract.id != exclude_contract_id)
    return Decimal(str(q.scalar() or 0))


def otc_available_kg(receipt):
    """Ce qui peut encore être négocié sur ce reçu."""
    if receipt.status not in OPEN_RECEIPT_STATUSES or receipt.status == 'pledged':
        return ZERO
    return max(ZERO, receipt.remaining_weight_kg - otc_reserved_kg(receipt.id))


def _member_name(user_id):
    m = Membership.query.filter_by(user_id=user_id).first()
    if m:
        return m.display_name()
    u = User.query.get(user_id)
    return u.username if u else None


class OtcRequest(db.Model):
    """Demande d'achat publiée par un membre acheteur."""
    __tablename__ = 'otcrequest'
    __table_args__ = {'mysql_engine': 'InnoDB'}

    id            = db.Column(db.Integer, primary_key=True)
    number        = db.Column(db.String(20), unique=True, nullable=True)      # RFQ-00001
    buyer_user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    crop_id       = db.Column(db.Integer, db.ForeignKey('crop.id'), nullable=False, index=True)
    variety_id    = db.Column(db.Integer, db.ForeignKey('cropvariety.id'), nullable=True)
    grade_id      = db.Column(db.Integer, db.ForeignKey('grade.id'), nullable=True)
    quantity_kg   = db.Column(db.Numeric(14, 3), nullable=False)
    price_per_kg  = db.Column(db.Numeric(12, 2), nullable=True)               # prix visé, facultatif
    currency      = db.Column(db.String(10), nullable=False, default='UGX')
    delivery_location = db.Column(db.String(255), nullable=True)
    payment_days  = db.Column(db.Integer, nullable=False, default=3)          # délai de paiement
    notes         = db.Column(db.Text, nullable=True)
    status        = db.Column(db.String(20), nullable=False, default='open', index=True)
    expires_at    = db.Column(db.DateTime, nullable=True)
    date_created  = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated  = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    crop    = db.relationship('Crop')
    variety = db.relationship('CropVariety')
    grade   = db.relationship('Grade')

    @property
    def is_expired(self):
        return self.expires_at is not None and self.expires_at < datetime.utcnow()

    @property
    def effective_status(self):
        return 'expired' if self.status == 'open' and self.is_expired else self.status

    def contracted_kg(self):
        q = db.session.query(db.func.coalesce(db.func.sum(OtcContract.quantity_kg), 0)).filter(
            OtcContract.request_id == self.id,
            OtcContract.status.in_(('awaiting_payment', 'settled')))
        return Decimal(str(q.scalar() or 0))

    def to_dict(self, viewer_id=None):
        return {
            'id': self.id,
            'number': self.number,
            'is_mine': viewer_id == self.buyer_user_id,
            'buyer_name': _member_name(self.buyer_user_id),
            'crop_id': self.crop_id,
            'commodity': self.crop.name if self.crop else None,
            'variety_id': self.variety_id,
            'variety': self.variety.name if self.variety else None,
            'grade_id': self.grade_id,
            'grade': self.grade.grade_value if self.grade else None,
            'quantity_kg': _f(self.quantity_kg),
            'contracted_kg': _f(self.contracted_kg()),
            'price_per_kg': _f(self.price_per_kg),
            'currency': self.currency,
            'delivery_location': self.delivery_location,
            'payment_days': self.payment_days,
            'notes': self.notes,
            'status': self.effective_status,
            'expires_at': self.expires_at.isoformat() if self.expires_at else None,
            'date_created': self.date_created.isoformat() if self.date_created else None,
        }


class OtcOffer(db.Model):
    """Une négociation sur un reçu, entre un acheteur et le détenteur du reçu.

    `turn` dit qui doit répondre : 'buyer' ou 'seller'. Seule cette partie
    peut accepter, refuser ou contre-proposer ; l'autre peut retirer sa
    dernière proposition.
    """
    __tablename__ = 'otcoffer'
    __table_args__ = {'mysql_engine': 'InnoDB'}

    id             = db.Column(db.Integer, primary_key=True)
    request_id     = db.Column(db.Integer, db.ForeignKey('otcrequest.id'), nullable=True, index=True)
    receipt_id     = db.Column(db.Integer, db.ForeignKey('warehousereceipt.id'), nullable=False, index=True)
    buyer_user_id  = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    seller_user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    quantity_kg    = db.Column(db.Numeric(14, 3), nullable=False)
    price_per_kg   = db.Column(db.Numeric(12, 2), nullable=False)
    currency       = db.Column(db.String(10), nullable=False, default='UGX')
    payment_days   = db.Column(db.Integer, nullable=False, default=3)
    status         = db.Column(db.String(20), nullable=False, default='pending', index=True)
    turn           = db.Column(db.String(10), nullable=False)                 # buyer | seller
    date_created   = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated   = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    request = db.relationship('OtcRequest', backref=db.backref('offers', lazy=True))
    receipt = db.relationship('WarehouseReceipt')
    events  = db.relationship('OtcOfferEvent', backref='offer', lazy=True,
                              cascade='all, delete-orphan', order_by='OtcOfferEvent.created_at')

    def side_of(self, user_id):
        if user_id == self.buyer_user_id:
            return 'buyer'
        if user_id == self.seller_user_id:
            return 'seller'
        return None

    @property
    def total_amount(self):
        return (self.quantity_kg or ZERO) * (self.price_per_kg or ZERO)

    def to_dict(self, viewer_id=None, for_admin=False):
        r = self.receipt
        contract = OtcContract.query.filter_by(offer_id=self.id).first()
        data = {
            'id': self.id,
            'request_id': self.request_id,
            'request_number': self.request.number if self.request else None,
            'my_side': self.side_of(viewer_id),
            'buyer_name': _member_name(self.buyer_user_id),
            'seller_name': _member_name(self.seller_user_id),
            'receipt': {
                'id': r.id, 'serial': r.serial, 'commodity': r.crop.name if r.crop else None,
                'variety': r.variety.name if r.variety else None, 'grade': r.grade.grade_value if r.grade else None,
                'warehouse': r.store.name if r.store else None,
                'warehouse_location': ', '.join(x for x in [r.store.district, r.store.country] if x) if r.store else None,
                'available_kg': _f(otc_available_kg(r)),
            } if r else None,
            'quantity_kg': _f(self.quantity_kg),
            'price_per_kg': _f(self.price_per_kg),
            'total_amount': _f(self.total_amount),
            'currency': self.currency,
            'payment_days': self.payment_days,
            'status': self.status,
            'turn': self.turn,
            'contract_id': contract.id if contract else None,
            'contract_number': contract.number if contract else None,
            'events': [e.to_dict() for e in self.events],
            'date_created': self.date_created.isoformat() if self.date_created else None,
            'date_updated': self.date_updated.isoformat() if self.date_updated else None,
        }
        if for_admin:
            data.update({'buyer_user_id': self.buyer_user_id, 'seller_user_id': self.seller_user_id})
        return data


class OtcOfferEvent(db.Model):
    __tablename__ = 'otcofferevent'
    __table_args__ = {'mysql_engine': 'InnoDB'}

    id            = db.Column(db.Integer, primary_key=True)
    offer_id      = db.Column(db.Integer, db.ForeignKey('otcoffer.id'), nullable=False, index=True)
    actor_user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    side          = db.Column(db.String(10), nullable=False)         # buyer | seller | admin
    action        = db.Column(db.String(20), nullable=False)         # offer | counter | accept | reject | withdraw
    quantity_kg   = db.Column(db.Numeric(14, 3), nullable=True)
    price_per_kg  = db.Column(db.Numeric(12, 2), nullable=True)
    note          = db.Column(db.String(500), nullable=True)
    created_at    = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {
            'id': self.id, 'side': self.side, 'action': self.action,
            'quantity_kg': _f(self.quantity_kg), 'price_per_kg': _f(self.price_per_kg),
            'note': self.note, 'created_at': self.created_at.isoformat() if self.created_at else None,
        }


class OtcContract(db.Model):
    """Contrat né de l'acceptation d'une offre.

    awaiting_payment -> settled    (paiement confirmé, reçu transféré)
                     -> cancelled  (annulé par un admin, quantité libérée)
                     -> defaulted  (non payé dans le délai : sanction)
    """
    __tablename__ = 'otccontract'
    __table_args__ = {'mysql_engine': 'InnoDB'}

    id             = db.Column(db.Integer, primary_key=True)
    number         = db.Column(db.String(20), unique=True, nullable=True)     # OTC-00001
    offer_id       = db.Column(db.Integer, db.ForeignKey('otcoffer.id'), nullable=False, unique=True)
    request_id     = db.Column(db.Integer, db.ForeignKey('otcrequest.id'), nullable=True, index=True)
    receipt_id     = db.Column(db.Integer, db.ForeignKey('warehousereceipt.id'), nullable=False, index=True)
    buyer_user_id  = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    seller_user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)

    # Conditions figées à la signature : le reçu ou le profil peuvent changer
    # ensuite, le contrat garde ce qui a été convenu.
    buyer_name      = db.Column(db.String(255), nullable=True)
    seller_name     = db.Column(db.String(255), nullable=True)
    receipt_serial  = db.Column(db.String(20), nullable=True)
    commodity       = db.Column(db.String(120), nullable=True)
    grade           = db.Column(db.String(60), nullable=True)
    warehouse_name  = db.Column(db.String(255), nullable=True)
    quantity_kg     = db.Column(db.Numeric(14, 3), nullable=False)
    price_per_kg    = db.Column(db.Numeric(12, 2), nullable=False)
    currency        = db.Column(db.String(10), nullable=False, default='UGX')
    total_amount    = db.Column(db.Numeric(16, 2), nullable=False)
    commission_rate   = db.Column(db.Numeric(6, 4), nullable=False, default=0)   # 0.0150 = 1.5 %
    commission_amount = db.Column(db.Numeric(16, 2), nullable=False, default=0)

    status          = db.Column(db.String(20), nullable=False, default='awaiting_payment', index=True)
    accepted_at     = db.Column(db.DateTime, default=datetime.utcnow)
    payment_due_at  = db.Column(db.DateTime, nullable=True)
    paid_at         = db.Column(db.DateTime, nullable=True)
    payment_reference = db.Column(db.String(120), nullable=True)
    settled_at      = db.Column(db.DateTime, nullable=True)
    settled_by      = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    new_receipt_id  = db.Column(db.Integer, db.ForeignKey('warehousereceipt.id'), nullable=True)
    cancel_reason   = db.Column(db.String(500), nullable=True)
    date_created    = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated    = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    offer       = db.relationship('OtcOffer', foreign_keys=[offer_id])
    receipt     = db.relationship('WarehouseReceipt', foreign_keys=[receipt_id])
    new_receipt = db.relationship('WarehouseReceipt', foreign_keys=[new_receipt_id])

    @property
    def is_overdue(self):
        return (self.status == 'awaiting_payment' and self.payment_due_at is not None
                and self.payment_due_at < datetime.utcnow())

    def side_of(self, user_id):
        if user_id == self.buyer_user_id:
            return 'buyer'
        if user_id == self.seller_user_id:
            return 'seller'
        return None

    def to_dict(self, viewer_id=None, for_admin=False):
        data = {
            'id': self.id,
            'number': self.number,
            'my_side': self.side_of(viewer_id),
            'buyer_name': self.buyer_name,
            'seller_name': self.seller_name,
            'receipt_serial': self.receipt_serial,
            'new_receipt_serial': self.new_receipt.serial if self.new_receipt else None,
            'commodity': self.commodity,
            'grade': self.grade,
            'warehouse_name': self.warehouse_name,
            'quantity_kg': _f(self.quantity_kg),
            'price_per_kg': _f(self.price_per_kg),
            'currency': self.currency,
            'total_amount': _f(self.total_amount),
            'commission_rate': _f(self.commission_rate),
            'commission_amount': _f(self.commission_amount),
            'net_to_seller': _f((self.total_amount or ZERO) - (self.commission_amount or ZERO)),
            'status': self.status,
            'is_overdue': self.is_overdue,
            'accepted_at': self.accepted_at.isoformat() if self.accepted_at else None,
            'payment_due_at': self.payment_due_at.isoformat() if self.payment_due_at else None,
            'paid_at': self.paid_at.isoformat() if self.paid_at else None,
            'settled_at': self.settled_at.isoformat() if self.settled_at else None,
            'cancel_reason': self.cancel_reason,
            'request_id': self.request_id,
            'offer_id': self.offer_id,
        }
        if for_admin:
            data.update({
                'buyer_user_id': self.buyer_user_id, 'seller_user_id': self.seller_user_id,
                'payment_reference': self.payment_reference,
                'receipt_available_kg': _f(self.receipt.remaining_weight_kg) if self.receipt else None,
            })
        return data

# ══════════════════════════════════════════════════════════════════════════════
# À AJOUTER dans app/models.py (par exemple juste après la classe Tree, ligne ~276)
# ══════════════════════════════════════════════════════════════════════════════

class SpeciesGrowthParams(db.Model):
    """
    Paramètres de la courbe sigmoid (modèle logistique de croissance) par espèce.
    Utilisés pour estimer la trajectoire de séquestration CO2 dans le temps :

        M(t) = Mmax / (1 + exp(-Km * (t - t_half)))

    où :
        t       = âge de l'arbre (années)
        Km      = taux de croissance de l'espèce
        t_half  = âge auquel l'arbre atteint la moitié de sa biomasse max (années)
        Mmax    = biomasse maximale atteignable par l'espèce (kg)
    """
    __tablename__ = 'species_growth_params'

    id = db.Column(db.Integer, primary_key=True, autoincrement=True)

    # Doit correspondre à Tree.type (nom d'espèce)
    species_name = db.Column(db.String(255), nullable=False, unique=True, index=True)

    km      = db.Column(db.Float, nullable=False)   # taux de croissance
    t_half  = db.Column(db.Float, nullable=False)    # âge à 50% de Mmax (années)
    mmax    = db.Column(db.Float, nullable=False)     # biomasse max totale (kg)

    date_created = db.Column(db.DateTime, default=db.func.current_timestamp())
    date_updated = db.Column(db.DateTime, default=db.func.current_timestamp(),
                              onupdate=db.func.current_timestamp())

    def __repr__(self):
        return (f"<SpeciesGrowthParams(species={self.species_name}, "
                f"km={self.km}, t_half={self.t_half}, mmax={self.mmax})>")

    def to_dict(self):
        return {
            'species_name': self.species_name,
            'km': self.km,
            't_half': self.t_half,
            'mmax': self.mmax,
        }
class WarehouseReceipt(db.Model):
    """The Produce Stamp, made structured and verifiable.

    It states that a given weight of a given commodity, of a known grade, is
    held in a certified warehouse on behalf of a depositor. It is the document
    a bank can lend against.
    """
    __tablename__ = 'warehousereceipt'
    id            = db.Column(db.Integer, primary_key=True)
    serial        = db.Column(db.String(20), unique=True, index=True, nullable=True)  # WR-00001

    store_id      = db.Column(db.Integer, db.ForeignKey('store.id'), nullable=False, index=True)

    # Who deposited: a farmer, but just as often a cooperative or a SACCO.
    depositor_type    = db.Column(db.String(20), nullable=False)
    depositor_name    = db.Column(db.String(255), nullable=False)
    depositor_code    = db.Column(db.String(50), nullable=True)   # their own id, if any
    depositor_user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True, index=True)

    crop_id       = db.Column(db.Integer, db.ForeignKey('crop.id'), nullable=False, index=True)
    variety_id    = db.Column(db.Integer, db.ForeignKey('cropvariety.id'), nullable=True)
    grade_id      = db.Column(db.Integer, db.ForeignKey('grade.id'), nullable=True)

    gross_weight_kg    = db.Column(db.Numeric(12, 3), nullable=False)
    net_weight_kg      = db.Column(db.Numeric(12, 3), nullable=False)
    released_weight_kg = db.Column(db.Numeric(12, 3), nullable=False, default=0)
    # Sold to another holder under an OTC contract (title transfer, not a
    # physical release: the goods stay in the warehouse, under a child receipt).
    transferred_weight_kg = db.Column(db.Numeric(12, 3), nullable=False, default=0, server_default='0')
    parent_receipt_id     = db.Column(db.Integer, db.ForeignKey('warehousereceipt.id'), nullable=True, index=True)

    price_per_kg  = db.Column(db.Numeric(12, 2), nullable=True)
    currency      = db.Column(db.String(10), default='UGX')

    status        = db.Column(db.String(20), nullable=False, default='issued', index=True)
    quality_note  = db.Column(db.Text, nullable=True)
    qr_hash       = db.Column(db.String(32), nullable=True)       # links to QRCode.hash_md5

    received_at   = db.Column(db.DateTime, default=datetime.utcnow, index=True)
    date_created  = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated  = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    created_by    = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)

    store   = db.relationship('Store', backref=db.backref('receipts', lazy=True))
    crop    = db.relationship('Crop')
    variety = db.relationship('CropVariety')
    grade   = db.relationship('Grade')
    farms   = db.relationship('WarehouseReceiptFarm', backref='receipt', lazy=True,
                              cascade='all, delete-orphan')
    measurements = db.relationship('WarehouseReceiptMeasurement', backref='receipt', lazy=True,
                                   cascade='all, delete-orphan')

    @property
    def remaining_weight_kg(self):
        return ((self.net_weight_kg or ZERO) - (self.released_weight_kg or ZERO)
                - (self.transferred_weight_kg or ZERO))

    @property
    def total_value(self):
        if self.price_per_kg is None:
            return None
        return self.price_per_kg * (self.net_weight_kg or ZERO)

    def quality_dict(self):
        """Grade and quality measured at reception, each value next to the
        acceptance limit of its parameter. Public: no weight, no depositor."""
        rows = []
        for m in sorted(self.measurements,
                        key=lambda m: (m.parameter.position if m.parameter else 0, m.id)):
            p = m.parameter
            value = _f(m.value_number) if m.value_number is not None else m.value_text
            lo = _f(p.min_value) if p else None
            hi = _f(p.max_value) if p else None
            within = None
            if isinstance(value, (int, float)) and (lo is not None or hi is not None):
                within = (lo is None or value >= lo) and (hi is None or value <= hi)
            rows.append({
                'name': p.name if p else None,
                'unit': p.unit if p else None,
                'value': value,
                'min': lo,
                'max': hi,
                'within': within,
            })
        if not rows and not self.grade:
            return None
        return {
            'serial': self.serial,
            'commodity': self.crop.name if self.crop else None,
            'grade': self.grade.grade_value if self.grade else None,
            'grade_description': self.grade.description if self.grade else None,
            'measured_at': self.received_at.isoformat() if self.received_at else None,
            'measurements': rows,
        }

    def to_dict(self, with_detail=False):
        data = {
            'id': self.id,
            'serial': self.serial,
            'status': self.status,
            'store_id': self.store_id,
            'warehouse_name': self.store.name if self.store else None,
            'warehouse_code': getattr(self.store, 'code', None) if self.store else None,
            'country': self.store.country if self.store else None,
            'depositor_type': self.depositor_type,
            'depositor_name': self.depositor_name,
            'depositor_code': self.depositor_code,
            'commodity': self.crop.name if self.crop else None,
            'crop_id': self.crop_id,
            'variety': self.variety.name if self.variety else None,
            'variety_id': self.variety_id,
            'grade': self.grade.grade_value if self.grade else None,
            'grade_id': self.grade_id,
            'gross_weight_kg': _f(self.gross_weight_kg),
            'net_weight_kg': _f(self.net_weight_kg),
            'released_weight_kg': _f(self.released_weight_kg),
            'transferred_weight_kg': _f(self.transferred_weight_kg),
            'remaining_weight_kg': _f(self.remaining_weight_kg),
            'parent_receipt_id': self.parent_receipt_id,
            'price_per_kg': _f(self.price_per_kg),
            'total_value': _f(self.total_value),
            'currency': self.currency,
            'qr_hash': self.qr_hash,
            'received_at': self.received_at.isoformat() if self.received_at else None,
        }
        if with_detail:
            data['farms'] = [f.to_dict() for f in self.farms]
            data['measurements'] = [m.to_dict() for m in self.measurements]
            data['note'] = self.quality_note
        return data


class WarehouseReceiptFarm(db.Model):
    """Which farms contributed to this delivery, and how much each brought.

    This is what keeps the EUDR traceability of Nkusu alive once a cooperative
    aggregates several plots into one receipt.
    """
    __tablename__ = 'warehousereceiptfarm'
    id         = db.Column(db.Integer, primary_key=True)
    receipt_id = db.Column(db.Integer, db.ForeignKey('warehousereceipt.id'), nullable=False, index=True)
    farm_id    = db.Column(db.String(50), db.ForeignKey('farm.farm_id'), nullable=True)
    farm_name  = db.Column(db.String(255), nullable=True)
    weight_kg  = db.Column(db.Numeric(12, 3), nullable=False, default=0)

    def to_dict(self):
        return {'id': self.id, 'farm_id': self.farm_id,
                'farm_name': self.farm_name, 'weight_kg': _f(self.weight_kg)}


class WarehouseReceiptMeasurement(db.Model):
    """One quality value, as measured at reception. Append-only in practice:
    this is the evidence behind the grade."""
    __tablename__ = 'warehousereceiptmeasurement'
    id           = db.Column(db.Integer, primary_key=True)
    receipt_id   = db.Column(db.Integer, db.ForeignKey('warehousereceipt.id'), nullable=False, index=True)
    parameter_id = db.Column(db.Integer, db.ForeignKey('qualityparameter.id'), nullable=False)
    value_number = db.Column(db.Numeric(12, 3), nullable=True)
    value_text   = db.Column(db.String(100), nullable=True)

    parameter = db.relationship('QualityParameter')

    def to_dict(self):
        return {
            'id': self.id,
            'parameter_id': self.parameter_id,
            'name': self.parameter.name if self.parameter else None,
            'unit': self.parameter.unit if self.parameter else None,
            'value': _f(self.value_number) if self.value_number is not None else self.value_text,
        }
class WarehouseMovement(db.Model):
    """One line of history per kilogram in or out.

    The receipt holds the current state; this table holds what happened and
    when — which is what a daily dashboard and an auditor both need.
    """
    __tablename__ = 'warehousemovement'
    id           = db.Column(db.Integer, primary_key=True)
    store_id     = db.Column(db.Integer, db.ForeignKey('store.id'), nullable=False, index=True)
    receipt_id   = db.Column(db.Integer, db.ForeignKey('warehousereceipt.id'), nullable=True, index=True)
    direction    = db.Column(db.String(4), nullable=False)       # 'in' | 'out'
    weight_kg    = db.Column(db.Numeric(12, 3), nullable=False)
    reason       = db.Column(db.String(20), nullable=False)      # reception | release | cancellation…
    crop_id      = db.Column(db.Integer, db.ForeignKey('crop.id'), nullable=True)
    variety_id   = db.Column(db.Integer, db.ForeignKey('cropvariety.id'), nullable=True)
    grade_id     = db.Column(db.Integer, db.ForeignKey('grade.id'), nullable=True)
    note         = db.Column(db.String(255), nullable=True)
    created_by   = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    date_created = db.Column(db.DateTime, default=datetime.utcnow, index=True)

    store   = db.relationship('Store')
    receipt = db.relationship('WarehouseReceipt', backref=db.backref('movements', lazy=True))
    crop    = db.relationship('Crop')

    def to_dict(self):
        return {
            'id': self.id,
            'store_id': self.store_id,
            'warehouse': self.store.name if self.store else None,
            'receipt_id': self.receipt_id,
            'serial': self.receipt.serial if self.receipt else None,
            'direction': self.direction,
            'weight_kg': _f(self.weight_kg),
            'reason': self.reason,
            'commodity': self.crop.name if self.crop else None,
            'note': self.note,
            'date_created': self.date_created.isoformat() if self.date_created else None,
        }

class CropCalibrationPlot(db.Model):
    """
    Parcelle de mesure terrain servant à calibrer, par culture pérenne, la
    relation indice Sentinel-2 → biomasse (crop_calibration_utils.py).
    AGB = équation allométrique de la culture × densité de plantation ;
    indices = Sentinel-2 de la ferme autour de la date de mesure.
    """
    __tablename__ = 'crop_calibration_plot'
    id             = db.Column(db.Integer, primary_key=True)
    # Pas de ForeignKey : farm.farm_id vient du dump MariaDB (collation
    # différente), MySQL 8 refuse la contrainte (erreur 3780).
    farm_id        = db.Column(db.String(50), nullable=False, index=True)
    crop_name      = db.Column(db.String(100), nullable=False)
    crop_key       = db.Column(db.String(50), nullable=False)
    family         = db.Column(db.String(50), nullable=False, index=True)
    measured_on    = db.Column(db.Date, nullable=False)
    mean_dbh_cm    = db.Column(db.Float, nullable=True)
    mean_height_m  = db.Column(db.Float, nullable=True)
    plants_per_ha  = db.Column(db.Float, nullable=False)
    wood_density   = db.Column(db.Float, nullable=True)
    agb_t_ha       = db.Column(db.Float, nullable=False)
    ndvi           = db.Column(db.Float, nullable=True)
    evi            = db.Column(db.Float, nullable=True)
    savi           = db.Column(db.Float, nullable=True)
    ndre           = db.Column(db.Float, nullable=True)
    index_date     = db.Column(db.String(10), nullable=True)
    notes          = db.Column(db.String(255), nullable=True)
    created_by     = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    date_created   = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {
            'id': self.id, 'farm_id': self.farm_id, 'crop_name': self.crop_name,
            'crop_key': self.crop_key, 'family': self.family,
            'measured_on': self.measured_on.isoformat() if self.measured_on else None,
            'mean_dbh_cm': self.mean_dbh_cm, 'mean_height_m': self.mean_height_m,
            'plants_per_ha': self.plants_per_ha, 'wood_density': self.wood_density,
            'agb_t_ha': self.agb_t_ha,
            'ndvi': self.ndvi, 'evi': self.evi, 'savi': self.savi, 'ndre': self.ndre,
            'index_date': self.index_date, 'notes': self.notes,
            'date_created': self.date_created.isoformat() if self.date_created else None,
        }

class ForestCalibrationPlot(db.Model):
    """
    Parcelle d'inventaire forestier servant à calibrer la relation indice
    Sentinel-2 → biomasse des forêts (forest_calibration_utils.py), à la place
    du modèle NDVI générique (tree_co2_utils.NDVI_AGB_A / NDVI_AGB_B).
    AGB = Σ Chave 2014 des arbres mesurés / surface de la parcelle ;
    indices = Sentinel-2 du polygone de la forêt autour de la date de mesure.
    """
    __tablename__ = 'forest_calibration_plot'
    id             = db.Column(db.Integer, primary_key=True)
    # Pas de ForeignKey, comme crop_calibration_plot (collations du dump MariaDB).
    forest_id      = db.Column(db.Integer, nullable=False, index=True)
    measured_on    = db.Column(db.Date, nullable=False)
    plot_area_m2   = db.Column(db.Float, nullable=False)
    n_trees        = db.Column(db.Integer, nullable=False)
    mean_dbh_cm    = db.Column(db.Float, nullable=True)
    mean_height_m  = db.Column(db.Float, nullable=True)
    wood_density   = db.Column(db.Float, nullable=False)
    trees_json     = db.Column(db.Text, nullable=True)   # [[D cm, H m], ...] mesurés
    agb_t_ha       = db.Column(db.Float, nullable=False)
    ndvi           = db.Column(db.Float, nullable=True)
    evi            = db.Column(db.Float, nullable=True)
    savi           = db.Column(db.Float, nullable=True)
    ndre           = db.Column(db.Float, nullable=True)
    index_date     = db.Column(db.String(10), nullable=True)
    notes          = db.Column(db.String(255), nullable=True)
    created_by     = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True)
    date_created   = db.Column(db.DateTime, default=datetime.utcnow)

    def to_dict(self):
        return {
            'id': self.id, 'forest_id': self.forest_id,
            'measured_on': self.measured_on.isoformat() if self.measured_on else None,
            'plot_area_m2': self.plot_area_m2, 'n_trees': self.n_trees,
            'mean_dbh_cm': self.mean_dbh_cm, 'mean_height_m': self.mean_height_m,
            'wood_density': self.wood_density, 'agb_t_ha': self.agb_t_ha,
            'ndvi': self.ndvi, 'evi': self.evi, 'savi': self.savi, 'ndre': self.ndre,
            'index_date': self.index_date, 'notes': self.notes,
            'date_created': self.date_created.isoformat() if self.date_created else None,
        }

class Subscription(db.Model):
    """Un client reçoit X kg d'un produit toutes les N semaines.
    À chaque échéance, le cron crée une EcoOrder normale (payée via DPO)."""
    __tablename__ = 'subscription'

    id = db.Column(db.Integer, primary_key=True)

    # Compte OU invité — même convention que EcoOrder
    user_id     = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=True, index=True)
    guest_email = db.Column(db.String(255), nullable=True)
    guest_name  = db.Column(db.String(255), nullable=True)
    guest_phone = db.Column(db.String(20), nullable=True)
    # Lien "gérer mon abonnement" pour les invités
    manage_token = db.Column(db.String(64), unique=True, nullable=False,
                             default=lambda: secrets.token_urlsafe(32))

    product_id       = db.Column(db.Integer, db.ForeignKey('ecoproduct.id'), nullable=False, index=True)
    quantity_kg      = db.Column(db.Numeric(12, 3), nullable=False)
    frequency_weeks  = db.Column(db.SmallInteger, nullable=False)
    shipping_address = db.Column(db.Text, nullable=False)
    shipping_country = db.Column(db.String(2), nullable=True)

    status             = db.Column(db.String(20), nullable=False, default='pending', index=True)
    next_delivery_date = db.Column(db.Date, nullable=False, index=True)
    cancelled_at       = db.Column(db.DateTime, nullable=True)
    date_created       = db.Column(db.DateTime, default=datetime.utcnow)
    date_updated       = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    product = db.relationship('EcoProduct')
    user    = db.relationship('User', foreign_keys=[user_id])
    links   = db.relationship('SubscriptionOrder', backref='subscription', lazy=True,
                              cascade='all, delete-orphan',
                              order_by='SubscriptionOrder.delivery_date.desc()')

    # ── Règles métier ────────────────────────────────────────────────────────

    @staticmethod
    def is_valid_quantity(product, qty):
        """Minimum et pas viennent du produit. Pas de maximum, pas de contrôle
        de stock ici : le stock est vérifié à chaque livraison."""
        try:
            qty = Decimal(str(qty))
        except Exception:
            return False
        min_qty = product.min_order_qty or Decimal('1')
        step = product.order_step or Decimal('1')
        if qty < min_qty:
            return False
        return step <= ZERO or (qty - min_qty) % step == ZERO

    @staticmethod
    def is_valid_frequency(weeks):
        try:
            return int(weeks) in SUB_FREQUENCIES
        except (TypeError, ValueError):
            return False

    @staticmethod
    def is_subscribable(product):
        """Seul le vrac au kilo est abonnable."""
        return bool(product and product.is_active and not product.is_auction_only
                    and product.sale_mode == 'weight' and product.unit == 'kg')

    def advance(self):
        self.next_delivery_date += timedelta(weeks=self.frequency_weeks)

    def to_dict(self, for_admin=False):
        p = self.product
        from app.utils.pricing import regional_price
        unit_price = (regional_price(p.price, p.currency, self.shipping_country)
                      if p and p.price is not None else None)
        data = {
            'id': self.id,
            'product_id': self.product_id,
            'product_name': p.name if p else None,
            'product_image': p.images[0].public_url if p and p.images else None,
            'unit_price': _f(unit_price),
            'estimated_total': _f(unit_price * self.quantity_kg) if unit_price is not None else None,
            'currency': p.currency if p else None,
            'quantity_kg': _f(self.quantity_kg),
            'min_order_qty': _f(p.min_order_qty) if p else None,
            'order_step': _f(p.order_step) if p else None,
            'frequency_weeks': self.frequency_weeks,
            'shipping_address': self.shipping_address,
            'shipping_country': self.shipping_country,
            'status': self.status,
            'next_delivery_date': self.next_delivery_date.isoformat() if self.next_delivery_date else None,
            'date_created': self.date_created.isoformat() if self.date_created else None,
            'orders': [l.to_dict() for l in self.links],
        }
        if for_admin:
            data.update({
                'user_id': self.user_id,
                'customer_name': self.guest_name or (self.user.username if self.user else None),
                'customer_email': self.guest_email or (self.user.email if self.user else None),
                'customer_phone': self.guest_phone,
                'cancelled_at': self.cancelled_at.isoformat() if self.cancelled_at else None,
            })
        return data


class SubscriptionOrder(db.Model):
    """Lien abonnement -> commande générée pour une échéance."""
    __tablename__ = 'subscriptionorder'

    id              = db.Column(db.Integer, primary_key=True)
    subscription_id = db.Column(db.Integer, db.ForeignKey('subscription.id'), nullable=False, index=True)
    order_id        = db.Column(db.Integer, db.ForeignKey('ecoorder.id'), nullable=False, unique=True)
    delivery_date   = db.Column(db.Date, nullable=False)
    date_created    = db.Column(db.DateTime, default=datetime.utcnow)

    order = db.relationship('EcoOrder')

    # Le cron peut tourner deux fois le même jour sans créer de doublon.
    __table_args__ = (
        db.UniqueConstraint('subscription_id', 'delivery_date', name='uq_sub_delivery_date'),
    )

    def to_dict(self):
        return {
            'order_id': self.order_id,
            'delivery_date': self.delivery_date.isoformat() if self.delivery_date else None,
            'status': self.order.status if self.order else None,
            'total_amount': _f(self.order.total_amount) if self.order else None,
        }
class PriceRegion(db.Model):
    __tablename__ = 'priceregion'

    id           = db.Column(db.Integer, primary_key=True)
    code         = db.Column(db.String(30), nullable=False, unique=True)
    name         = db.Column(db.String(100), nullable=False)
    multiplier   = db.Column(db.Numeric(6, 3), nullable=False, default=1)
    position     = db.Column(db.Integer, nullable=False, default=0)
    date_updated = db.Column(db.DateTime, default=datetime.utcnow)