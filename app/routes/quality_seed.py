# app/routes/quality_seed.py
# =============================================================================
#  Paramètres de qualité, grades et règles de classement « standards » pour
#  les marchandises de Nkusu / 2tume, d'après les normes officielles :
#    · Café Robusta et Arabica : UCDA (EAS 130), normes nationales ougandaises
#    · Cacao                  : ISO 2451
#    · Soja                   : EAS 762:2011
#    · Maïs                   : EAS 2:2011
#    · Sorgho                 : EAS 757:2011
#    · Avocat Hass            : Codex CXS 197-1995 (Rev. 2013)
#    · Caoutchouc             : ASTM D2227 / ISO 2000 (TSR 5, 10, 20), À CONFIRMER
#    · Palmier à huile        : huile de palme brute (CPO), contrats MPOA / PORAM
#
#  Usage (local d'abord, puis production) :
#      flask quality seed --dry-run     # montre ce qui serait créé, n'écrit rien
#      flask quality seed               # crée ce qui manque
#
#  · Ne crée QUE ce qui manque : un paramètre, un grade ou une règle qui existe
#    déjà (même nom, même marchandise) n'est ni modifié ni dupliqué.
#  · Tout reste modifiable ensuite dans le Quality Manager.
#  · Les limites de chaque PARAMÈTRE (min / max) sont les limites d'acceptation :
#    au-delà, la livraison est refusée. Ce sont celles du grade le plus bas.
# =============================================================================

from decimal import Decimal

import click
from flask import Blueprint

from app import db
from app.models import Crop, QualityParameter, Grade, GradeRule

bp = Blueprint('quality_seed', __name__, cli_group='quality')

D = lambda v: None if v is None else Decimal(str(v))  # noqa: E731

# ── Référentiel ──────────────────────────────────────────────────────────────
#  parameters : (nom, unité, min accepté, max accepté, obligatoire)
#  grades     : (grade, description, [(paramètre, opérateur, min, max), ...])
#               dans l'ordre, du meilleur au moins bon (sort_order 1, 2, 3…)
STANDARDS = {
    'Coffee Robusta': {
        'source': 'UCDA national standards (EAS 130): moisture 12.5 %, extraneous matter 2 %',
        'parameters': [
            ('Moisture',                         '%', None, 12.5, True),
            ('Total defects',                    '%', None, 15,   True),
            ('Foreign matter',                   '%', None, 2,    True),
            ('Retained on screen 18',            '%', 0,    100,  True),
            ('Retained on screen 15 and above',  '%', 0,    100,  True),
            ('Retained on screen 12 and above',  '%', 0,    100,  True),
            ('Black beans',                      '%', None, None, False),
        ],
        'grades': [
            ('Screen 18', 'UCDA: 92 % retained on screen 18, total defects 7 %', [
                ('Retained on screen 18', 'gte', 92, None),
                ('Total defects', 'lte', None, 7)]),
            ('Screen 15', 'UCDA: 90 % retained on screen 15, total defects 12 %', [
                ('Retained on screen 15 and above', 'gte', 90, None),
                ('Total defects', 'lte', None, 12)]),
            ('Screen 12', 'UCDA: 85 % retained on screen 12, total defects 15 %', [
                ('Retained on screen 12 and above', 'gte', 85, None),
                ('Total defects', 'lte', None, 15)]),
        ],
    },
    'Coffee Arabica': {
        'source': 'UCDA national standards (EAS 130): moisture 12 %',
        'parameters': [
            ('Moisture',                         '%',   None, 12,   True),
            ('Total defects',                    '%',   None, 10,   True),
            ('Retained on screen 17',            '%',   0,    100,  True),
            ('Retained on screen 16 and above',  '%',   0,    100,  True),
            ('Retained on screen 15 and above',  '%',   0,    100,  True),
            ('Cup score (SCA)',                  '/100', 0,   100,  False),
        ],
        'grades': [
            ('AA', 'UCDA: 90 % retained on screen 17, total defects 5 %', [
                ('Retained on screen 17', 'gte', 90, None),
                ('Total defects', 'lte', None, 5)]),
            ('A', 'UCDA: 90 % retained on screen 16, total defects 7 %', [
                ('Retained on screen 16 and above', 'gte', 90, None),
                ('Total defects', 'lte', None, 7)]),
            ('B', 'UCDA: 90 % retained on screen 15, total defects 10 %', [
                ('Retained on screen 15 and above', 'gte', 90, None),
                ('Total defects', 'lte', None, 10)]),
        ],
    },
    'Cocoa': {
        'source': 'ISO 2451: moisture 7.5 %, cut test on beans',
        'parameters': [
            ('Moisture',                           '%',             None, 7.5, True),
            ('Mouldy beans',                       '%',             None, 4,   True),
            ('Slaty beans',                        '%',             None, 8,   True),
            ('Insect damaged, germinated or flat', '%',             None, 6,   True),
            ('Bean count',                         'beans / 100 g', None, None, False),
        ],
        'grades': [
            ('Grade I', 'ISO 2451: mouldy 3 %, slaty 3 %, insect damaged / germinated / flat 3 %', [
                ('Mouldy beans', 'lte', None, 3),
                ('Slaty beans', 'lte', None, 3),
                ('Insect damaged, germinated or flat', 'lte', None, 3)]),
            ('Grade II', 'ISO 2451: mouldy 4 %, slaty 8 %, insect damaged / germinated / flat 6 %', [
                ('Mouldy beans', 'lte', None, 4),
                ('Slaty beans', 'lte', None, 8),
                ('Insect damaged, germinated or flat', 'lte', None, 6)]),
        ],
    },
    'Soya Bean': {
        'source': 'EAS 762:2011 Dry soybeans: moisture 13 %, aflatoxin 10 ppb',
        'parameters': [
            ('Moisture',              '%',   None, 13,  True),
            ('Foreign matter',        '%',   None, 3,   True),
            ('Broken / split grains', '%',   None, 5,   True),
            ('Pest damaged grains',   '%',   None, 1.5, True),
            ('Total defects',         '%',   None, 5,   True),
            ('Total aflatoxin',       'ppb', None, 10,  False),
        ],
        'grades': [
            ('Grade 1', 'EAS 762', [
                ('Foreign matter', 'lte', None, 1),
                ('Broken / split grains', 'lte', None, 1),
                ('Pest damaged grains', 'lte', None, 0.3),
                ('Total defects', 'lte', None, 2)]),
            ('Grade 2', 'EAS 762', [
                ('Foreign matter', 'lte', None, 2),
                ('Broken / split grains', 'lte', None, 2.5),
                ('Pest damaged grains', 'lte', None, 0.8),
                ('Total defects', 'lte', None, 3)]),
            ('Grade 3', 'EAS 762', [
                ('Foreign matter', 'lte', None, 3),
                ('Broken / split grains', 'lte', None, 5),
                ('Pest damaged grains', 'lte', None, 1.5),
                ('Total defects', 'lte', None, 5)]),
        ],
    },
    'Maize': {
        'source': 'EAS 2:2011 Maize grains: moisture 13 %, total aflatoxin 10 ppb (B1 5 ppb), fumonisin 2 ppm',
        'parameters': [
            ('Moisture',                     '%',   None, 13,   True),
            ('Foreign matter',               '%',   None, 1.5,  True),
            ('Inorganic matter',             '%',   None, 0.75, True),
            ('Broken kernels',               '%',   None, 6,    True),
            ('Pest damaged grains',          '%',   None, 5,    True),
            ('Rotten and diseased grains',   '%',   None, 5,    True),
            ('Discoloured grains',           '%',   None, 1.5,  True),
            ('Immature / shrivelled grains', '%',   None, 3,    True),
            ('Filth',                        '%',   None, 0.1,  True),
            ('Total defective grains',       '%',   None, 7,    True),
            ('Total aflatoxin',              'ppb', None, 10,   False),
            ('Aflatoxin B1',                 'ppb', None, 5,    False),
            ('Fumonisin',                    'ppm', None, 2,    False),
        ],
        'grades': [
            ('Grade 1', 'EAS 2:2011 Table 1', [
                ('Foreign matter', 'lte', None, 0.5), ('Inorganic matter', 'lte', None, 0.25),
                ('Broken kernels', 'lte', None, 2), ('Pest damaged grains', 'lte', None, 1),
                ('Rotten and diseased grains', 'lte', None, 2), ('Discoloured grains', 'lte', None, 0.5),
                ('Immature / shrivelled grains', 'lte', None, 1), ('Total defective grains', 'lte', None, 4)]),
            ('Grade 2', 'EAS 2:2011 Table 1', [
                ('Foreign matter', 'lte', None, 1), ('Inorganic matter', 'lte', None, 0.5),
                ('Broken kernels', 'lte', None, 4), ('Pest damaged grains', 'lte', None, 3),
                ('Rotten and diseased grains', 'lte', None, 4), ('Discoloured grains', 'lte', None, 1),
                ('Immature / shrivelled grains', 'lte', None, 2), ('Total defective grains', 'lte', None, 5)]),
            ('Grade 3', 'EAS 2:2011 Table 1', [
                ('Foreign matter', 'lte', None, 1.5), ('Inorganic matter', 'lte', None, 0.75),
                ('Broken kernels', 'lte', None, 6), ('Pest damaged grains', 'lte', None, 5),
                ('Rotten and diseased grains', 'lte', None, 5), ('Discoloured grains', 'lte', None, 1.5),
                ('Immature / shrivelled grains', 'lte', None, 3), ('Total defective grains', 'lte', None, 7)]),
        ],
    },
    'Sorghum': {
        'source': 'EAS 757:2011 Sorghum grains: moisture 13 %, tannin 0.5 %, total aflatoxin 10 ppb',
        'parameters': [
            ('Moisture',                        '%',     None, 13,   True),
            ('Test weight',                     'kg/hl', 62,   None, True),
            ('Foreign material',                '%',     None, 4,    True),
            ('Split / broken grains',           '%',     None, 10,   True),
            ('Total defective grains',          '%',     None, 10,   True),
            ('Tannin (whole grain, dry basis)', '%',     None, 0.5,  False),
            ('Total aflatoxin',                 'ppb',   None, 10,   False),
        ],
        'grades': [
            ('Grade 1', 'EAS 757:2011 Table 1', [
                ('Test weight', 'gte', 71, None), ('Foreign material', 'lte', None, 2),
                ('Split / broken grains', 'lte', None, 7), ('Total defective grains', 'lte', None, 5)]),
            ('Grade 2', 'EAS 757:2011 Table 1', [
                ('Test weight', 'gte', 62, None), ('Foreign material', 'lte', None, 3),
                ('Split / broken grains', 'lte', None, 10), ('Total defective grains', 'lte', None, 8)]),
            ('Grade 3', 'EAS 757:2011 Table 1', [
                ('Test weight', 'gte', 62, None), ('Foreign material', 'lte', None, 4),
                ('Split / broken grains', 'lte', None, 10), ('Total defective grains', 'lte', None, 10)]),
        ],
    },
    'Hass Avocado': {
        'source': 'Codex CXS 197-1995 (Rev. 2013) Avocado: dry matter 21 % for Hass, Hass from 80 g',
        'parameters': [
            ('Dry matter',                  '%',   21,   None, True),
            ('Fruit weight',                'g',   80,   None, True),
            ('Skin defects (total area)',   'cm2', None, 6,    True),
            ('Fruit not meeting the class', '%',   None, 10,   True),
            ('Decayed fruit',               '%',   None, 2,    True),
        ],
        'grades': [
            ('Extra', 'Codex 197: superior quality, very slight superficial defects only; tolerance 5 %', [
                ('Fruit not meeting the class', 'lte', None, 5), ('Decayed fruit', 'lte', None, 1)]),
            ('Class I', 'Codex 197: skin defects 4 cm2 max; tolerance 10 %, decay 1 %', [
                ('Skin defects (total area)', 'lte', None, 4),
                ('Fruit not meeting the class', 'lte', None, 10), ('Decayed fruit', 'lte', None, 1)]),
            ('Class II', 'Codex 197: skin defects 6 cm2 max; tolerance 10 %, decay 2 %', [
                ('Skin defects (total area)', 'lte', None, 6),
                ('Fruit not meeting the class', 'lte', None, 10), ('Decayed fruit', 'lte', None, 2)]),
        ],
    },
    # TO CONFIRM against the purchased standard before production use: these
    # limits come from secondary copies of ASTM D2227, not the official text.
    'Rubber': {
        'source': 'Technically specified rubber, ASTM D2227 / ISO 2000 grading: TSR 5, 10, 20',
        'parameters': [
            ('Dirt',                             '%', None, 0.20, True),
            ('Ash',                              '%', None, 1.00, True),
            ('Volatile matter',                  '%', None, 0.80, True),
            ('Nitrogen',                         '%', None, 0.60, True),
            ('Initial plasticity (Po)',          None, None, None, False),
            ('Plasticity retention index (PRI)', None, None, None, False),
        ],
        'grades': [
            ('TSR 5',  'Dirt 0.05 %, ash 0.60 %', [('Dirt', 'lte', None, 0.05), ('Ash', 'lte', None, 0.60)]),
            ('TSR 10', 'Dirt 0.10 %, ash 0.75 %', [('Dirt', 'lte', None, 0.10), ('Ash', 'lte', None, 0.75)]),
            ('TSR 20', 'Dirt 0.20 %, ash 1.00 %', [('Dirt', 'lte', None, 0.20), ('Ash', 'lte', None, 1.00)]),
        ],
    },
    # Graded as crude palm oil (CPO), the stored and traded form. Fresh fruit
    # bunches are graded by ripeness at the mill gate, not kept in a warehouse.
    'Oil Palm': {
        'source': 'Crude palm oil, standard MPOA / PORAM contract terms: FFA 5 %, moisture and impurities 0.25 %',
        'parameters': [
            ('Free fatty acids (FFA)',        '%', None, 5,    True),
            ('Moisture and impurities (M&I)', '%', None, 0.25, True),
            ('DOBI (bleachability index)',    None, None, None, False),
            ('Iodine value',                  'g I2/100 g', None, None, False),
        ],
        'grades': [
            ('Standard CPO', 'FFA 5 % max, M&I 0.25 % max', [
                ('Free fatty acids (FFA)', 'lte', None, 5),
                ('Moisture and impurities (M&I)', 'lte', None, 0.25)]),
        ],
    },
}


def _find_crop(name):
    return Crop.query.filter(db.func.lower(Crop.name) == name.lower()).first()


def seed_quality(dry_run=False):
    """Crée les paramètres, grades et règles manquants. Retourne un rapport."""
    report = {'parameters': 0, 'grades': 0, 'rules': 0, 'missing_crops': []}

    for crop_name, spec in STANDARDS.items():
        crop = _find_crop(crop_name)
        if not crop:
            report['missing_crops'].append(crop_name)
            continue
        click.echo(f"\n== {crop.name} (id {crop.id}) — {spec['source']}")

        # 1. Paramètres
        params = {}
        for position, (name, unit, lo, hi, required) in enumerate(spec['parameters'], start=1):
            param = QualityParameter.query.filter_by(crop_id=crop.id, variety_id=None, name=name).first()
            if param:
                click.echo(f"   = parameter '{name}' already exists, kept as is")
            else:
                param = QualityParameter(
                    crop_id=crop.id, variety_id=None, name=name, unit=unit,
                    value_type='number', options=[], min_value=D(lo), max_value=D(hi),
                    is_required=required, is_active=True, position=position,
                )
                db.session.add(param)
                report['parameters'] += 1
                click.echo(f"   + parameter '{name}' ({unit}) accepted "
                           f"{'≥ ' + str(lo) if lo is not None else ''}"
                           f"{' ≤ ' + str(hi) if hi is not None else ''}")
            params[name] = param
        db.session.flush()

        # 2. Grades et 3. règles
        for sort_order, (grade_value, description, rules) in enumerate(spec['grades'], start=1):
            grade = Grade.query.filter_by(crop_id=crop.id, variety_id=None, grade_value=grade_value).first()
            if grade:
                click.echo(f"   = grade '{grade_value}' already exists, kept as is")
            else:
                grade = Grade(crop_id=crop.id, variety_id=None, grade_value=grade_value,
                              description=description, sort_order=sort_order)
                db.session.add(grade)
                db.session.flush()
                report['grades'] += 1
                click.echo(f"   + grade '{grade_value}' (order {sort_order})")

            for param_name, operator, lo, hi in rules:
                param = params[param_name]
                exists = GradeRule.query.filter_by(grade_id=grade.id, parameter_id=param.id).first()
                if exists:
                    continue
                db.session.add(GradeRule(grade_id=grade.id, parameter_id=param.id,
                                         operator=operator, min_value=D(lo), max_value=D(hi)))
                report['rules'] += 1
                click.echo(f"     + rule {param_name} {operator} {lo if lo is not None else hi}")

    if dry_run:
        db.session.rollback()
    else:
        db.session.commit()
    return report


@bp.cli.command('seed')
@click.option('--dry-run', is_flag=True, help="Show what would be created without writing anything.")
def seed_command(dry_run):
    """flask quality seed — standard quality parameters, grades and rules."""
    report = seed_quality(dry_run=dry_run)
    click.echo(f"\n{'[DRY RUN] would create' if dry_run else 'Created'}: "
               f"{report['parameters']} parameters, {report['grades']} grades, {report['rules']} rules.")
    if report['missing_crops']:
        click.echo(f"Commodities not found in the crop table (skipped): {', '.join(report['missing_crops'])}")