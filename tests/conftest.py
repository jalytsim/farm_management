"""
Tests unitaires du backend : base SQLite en mémoire, jamais la base MySQL.
Lancer :  venv/Scripts/python.exe -m pytest tests -q
"""
import os
import sys
from datetime import timedelta

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.environ.setdefault('JWT_SECRET_KEY', 'test-jwt-secret')
os.environ.setdefault('SECRET_KEY', 'test-secret')

# Types MySQL → équivalents SQLite pour que db.create_all() fonctionne
from sqlalchemy.ext.compiler import compiles            # noqa: E402
from sqlalchemy.dialects.mysql import LONGTEXT           # noqa: E402


@compiles(LONGTEXT, 'sqlite')
def _longtext_sqlite(element, compiler, **kw):
    return 'TEXT'


from config import Config                                # noqa: E402
Config.SQLALCHEMY_DATABASE_URI = 'sqlite://'             # en mémoire
Config.SQLALCHEMY_ENGINE_OPTIONS = {}
Config.TESTING = True
Config.JWT_SECRET_KEY = 'test-jwt-secret'


@pytest.fixture()
def app():
    from app import create_app
    from app.models import db
    application = create_app()
    application.config.update(TESTING=True, SQLALCHEMY_DATABASE_URI='sqlite://', JWT_SECRET_KEY='test-jwt-secret')
    with application.app_context():
        # Garde-fou : ne jamais lancer les tests sur MySQL (create_all / drop_all)
        assert db.engine.url.drivername == 'sqlite', f'Tests must use SQLite, got {db.engine.url.drivername}'
        db.create_all()
        yield application
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


def _make_user(username, is_admin=False, user_type='farmer', permissions=None):
    from app.models import db, User
    u = User(username=username, email=f'{username}@test.local', password='x', user_type=user_type,
             is_admin=is_admin, permissions=permissions or {})
    db.session.add(u)
    db.session.commit()
    return u


def _token(user):
    from flask_jwt_extended import create_access_token
    return create_access_token(identity={
        'id': user.id, 'is_admin': user.is_admin, 'user_type': user.user_type,
        'has_access_wbii': False, 'permissions': user.permissions or {},
    }, expires_delta=timedelta(hours=1))


@pytest.fixture()
def admin_headers(app):
    return {'Authorization': f'Bearer {_token(_make_user("admin", is_admin=True, user_type="admin"))}'}


@pytest.fixture()
def farmer_headers(app):
    return {'Authorization': f'Bearer {_token(_make_user("farmer1"))}'}


@pytest.fixture()
def crop(app):
    """Une catégorie et une culture prêtes à l'emploi."""
    from app.models import db, ProduceCategory, Crop
    cat = ProduceCategory(name='Coffee')
    db.session.add(cat)
    db.session.commit()
    c = Crop(name='Coffee Arabica', weight=1, category_id=cat.id)
    db.session.add(c)
    db.session.commit()
    return c
