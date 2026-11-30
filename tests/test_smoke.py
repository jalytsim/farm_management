def test_app_and_tables(app, crop):
    from app.models import Crop
    assert Crop.query.count() == 1
