"""PDF EUDR d'une ferme : les données GFW peuvent arriver en dict ou en liste de lignes."""
from app.utils.pdf_reports import _extract_eudr_metrics, _gfw_fields

SQUARE = [[[32.0, 0.0], [32.001, 0.0], [32.001, 0.001], [32.0, 0.001], [32.0, 0.0]]]


def _gfw(jrc_fields, tcl_fields=None):
    return {
        'jrc global forest cover': [{'coordinates': SQUARE, 'data_fields': jrc_fields}],
        'tree cover loss': [{'data_fields': tcl_fields if tcl_fields is not None else {'area__ha': 0}}],
    }


def test_single_row_dict_still_works():
    m = _extract_eudr_metrics(_gfw({'area__ha': 0.5}))
    assert m['forest_cover_ha'] == 0.5 and m['has_forest'] is True


def test_list_of_rows_is_summed_instead_of_crashing():
    # Cas réel (COMMFA0020) : 'list' object has no attribute 'get'
    m = _extract_eudr_metrics(_gfw([{'area__ha': 0.25}, {'area__ha': 0.5}], [{'area__ha': 0.1}, {'area__ha': 0.2}]))
    assert m['forest_cover_ha'] == 0.75
    assert round(m['tree_cover_loss_ha'], 6) == 0.3


def test_missing_or_empty_blocks():
    assert _gfw_fields({}, 'wur radd alerts') == {}
    assert _gfw_fields({'wur radd alerts': []}, 'wur radd alerts') == {}
    assert _gfw_fields({'wur radd alerts': [{'data_fields': []}]}, 'wur radd alerts') == {}
    m = _extract_eudr_metrics(_gfw([]))
    assert m['forest_cover_ha'] == 0 and m['has_forest'] is False


def test_tree_cover_extent_reads_pixel_count():
    g = _gfw({'area__ha': 0})
    g['wri tropical tree cover extent'] = [{'pixel': 'decile, COUNT(*) as pixel_count (grouped by decile)', 'data_fields': [
        {'wri_tropical_tree_cover_extent__decile': 0, 'pixel_count': 30},
        {'wri_tropical_tree_cover_extent__decile': 40, 'pixel_count': 70}]}]
    m = _extract_eudr_metrics(g)
    assert m['cover_count'] == 70 and m['cover_pct'] == 70


def test_map_page_starts_a_new_page_and_keeps_square_heatmap():
    import base64, io
    from PIL import Image as PImage
    from reportlab.platypus import PageBreak
    from app.utils.pdf_reports import _image_from_base64, _map_page, _styles, CONTENT_W
    b = io.BytesIO(); PImage.new('RGB', (1200, 1200), 'white').save(b, 'PNG')
    img = _image_from_base64('data:image/png;base64,' + base64.b64encode(b.getvalue()).decode())
    assert abs(img.drawWidth - img.drawHeight) < 0.01 and img.drawWidth <= CONTENT_W
    assert isinstance(_map_page('Heatmap', img, 'caption', _styles())[0], PageBreak)
