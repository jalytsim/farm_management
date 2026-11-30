from datetime import timedelta
from flask import Blueprint, flash, jsonify, redirect, render_template, request, url_for
from flask_cors import cross_origin
from flask_login import login_required, login_user, logout_user, current_user as login_current_user
from werkzeug.security import generate_password_hash, check_password_hash
from flask_jwt_extended import create_access_token, jwt_required, get_jwt_identity, current_user as jwt_current_user
from ..models import User
from app import db

bp = Blueprint('auth', __name__)


def farmer_or_admin_required(f):
    @login_required
    def wrap(*args, **kwargs):
        if current_user.user_type != 'farmer' and not current_user.is_admin:
            flash('You do not have permission to access this page.', 'danger')
            return redirect(url_for('main.home'))
        return f(*args, **kwargs)
    wrap.__name__ = f.__name__
    return wrap


@bp.route('/api/login', methods=['POST'])
def api_login():
    email    = request.json.get('email')
    password = request.json.get('password')
    user     = User.query.filter_by(email=email).first()

    if user and check_password_hash(user.password, password):
        access_token = create_access_token(
            identity={
                'id':              user.id,
                'is_admin':        user.is_admin,
                'user_type':       user.user_type,
                'has_access_wbii': user.has_access_wbii,
                'permissions':     user.permissions or {},   # ✅ permissions modulaires
            },
            expires_delta=timedelta(days=7)
        )
        return jsonify(token=access_token), 200
    else:
        return jsonify({"msg": "Login Unsuccessful. Please check email and password"}), 401


# Self-service sign-up only creates buyer accounts (exchange members, shop
# customers). Other account types (farmer, weather, admin...) unlock back-office
# screens and are created by an administrator from the Users screen.
SELF_SIGNUP_USER_TYPES = ('buyer',)


@bp.route('/api/signup', methods=['POST'])
def api_signup():
    data        = request.get_json(silent=True) or {}
    username    = (data.get('username') or '').strip()
    email       = (data.get('email') or '').strip().lower()
    password    = data.get('password') or ''
    phonenumber = (data.get('phonenumber') or '').strip() or None
    user_type   = data.get('user_type') if data.get('user_type') in SELF_SIGNUP_USER_TYPES else 'buyer'

    if not username or not email or not password:
        return jsonify({"msg": "Name, email and password are required"}), 400
    if '@' not in email or '.' not in email.split('@')[-1]:
        return jsonify({"msg": "Email address is not valid"}), 400
    if len(password) < 8:
        return jsonify({"msg": "Password must be at least 8 characters"}), 400

    user = User.query.filter_by(email=email).first()
    if user:
        return jsonify({"msg": "Email address already exists"}), 400
    if User.query.filter_by(username=username).first():
        return jsonify({"msg": "This name is already used. Please choose another one"}), 400

    new_user = User(
        username=username,
        email=email,
        password=generate_password_hash(password, method='pbkdf2:sha256'),
        phonenumber=phonenumber,
        user_type=user_type,
        permissions={},   # ✅ vide par défaut, l'admin activera les modules
    )
    db.session.add(new_user)
    db.session.commit()

    access_token = create_access_token(
        identity={
            'id':              new_user.id,
            'is_admin':        new_user.is_admin,
            'user_type':       new_user.user_type,
            'has_access_wbii': new_user.has_access_wbii,
            'permissions':     new_user.permissions or {},
        },
        expires_delta=timedelta(days=7)
    )
    return jsonify(token=access_token), 201


@bp.route('/api/dashboard')
@jwt_required()
def api_dashboard():
    user_id = get_jwt_identity()
    user    = User.query.get(user_id)

    if user.user_type == 'farmer':
        return render_template('farmer_dashboard.html')
    elif user.user_type == 'forest':
        return render_template('forest_dashboard.html')
    else:
        return jsonify({"msg": "Invalid user type"}), 403


@bp.route('/login', methods=['GET', 'POST'])
def login():
    if login_current_user.is_authenticated:
        return redirect(url_for('main.home'))

    if request.method == 'POST':
        email    = request.form.get('email')
        password = request.form.get('password')
        user     = User.query.filter_by(email=email).first()

        if user and check_password_hash(user.password, password):
            login_user(user)
            return redirect(url_for('main.home'))
        else:
            flash('Login Unsuccessful. Please check email and password', 'danger')

    return render_template('main/login.html')


@bp.route('/signup', methods=['GET', 'POST'])
def signup():
    if login_current_user.is_authenticated:
        return redirect(url_for('main.home'))

    if request.method == 'POST':
        username    = request.form.get('username')
        email       = request.form.get('email')
        password    = request.form.get('password')
        phonenumber = request.form.get('phonenumber')
        user_type   = request.form.get('user_type')

        user = User.query.filter_by(email=email).first()
        if user:
            flash('Email address already exists', 'danger')
            return redirect(url_for('auth.signup'))

        new_user = User(
            username=username,
            email=email,
            password=generate_password_hash(password, method='pbkdf2:sha256'),
            phonenumber=phonenumber,
            user_type=user_type,
            permissions={},
        )
        db.session.add(new_user)
        db.session.commit()
        login_user(new_user)
        return redirect(url_for('main.home'))

    return render_template('signup.html')


@bp.route('/logout')
@login_required
def logout():
    logout_user()
    return redirect(url_for('auth.login'))


@bp.route('/dashboard')
@login_required
def dashboard():
    if login_current_user.user_type == 'farmer':
        return render_template('farmer_dashboard.html')
    elif login_current_user.user_type == 'forest':
        return render_template('forest_dashboard.html')
    else:
        flash('Invalid user type', 'danger')
        return redirect(url_for('auth.logout'))
    
# Dans app/routes/auth.py — ajouter après les imports existants

@bp.route('/api/token/refresh', methods=['POST'])
@jwt_required()
def refresh_token():
    """
    Réémet un JWT avec les permissions fraîches depuis la DB.
    Appelé silencieusement par le frontend à chaque navigation.
    """
    identity = get_jwt_identity()
    user = User.query.get(identity['id'])

    if not user:
        return jsonify({"msg": "User not found"}), 404

    access_token = create_access_token(
        identity={
            'id':              user.id,
            'is_admin':        user.is_admin,
            'user_type':       user.user_type,
            'has_access_wbii': user.has_access_wbii,
            'permissions':     user.permissions or {},
        },
        expires_delta=timedelta(days=7)
    )
    return jsonify(token=access_token), 200