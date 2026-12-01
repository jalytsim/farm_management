"""
Vue d'ensemble du système pour le dashboard (GET /api/dashboard/overview).

Un seul appel rassemble tout ce que le dashboard affiche : fermes, données de
culture, conformité EUDR, forêts et arbres, tampons QR, DDS, certificats,
reçus d'entrepôt, boutiques — et, pour un admin, utilisateurs, référentiels,
paiements, e-commerce, enchères et abonnements.

Périmètre : admin → tout le système ; autre compte → ce qu'il a créé.
Les agrégats se font en SQL (GROUP BY) : rapide avec 50 000+ fermes.
"""
from collections import Counter, OrderedDict
from datetime import datetime, timedelta

from sqlalchemy import func

from app import db
from app.models import (
    Auction, Certificate, Crop, CropVariety, District, EcoOrder, EUDRStatement,
    Farm, FarmData, FarmerGroup, FarmReport, Forest, ForestReport, Grade, HSCode,
    PaidFeatureAccess, Point, Product, QRCode, SMSLog, Store, Subscription, Tree,
    User, WarehouseReceipt,
)


def _n(q):
    """Compte les lignes sans charger toutes les colonnes (Query.count() les liste toutes :
    plante si une colonne du modèle manque en base, et c'est plus lent)."""
    model = q.column_descriptions[0]['entity']
    return int(q.with_entities(func.count(model.id)).scalar() or 0)


def _num(v):
    return float(v) if v is not None else 0.0


def _top(rows, limit=8):
    """[(label, n)] → [{label, count}] triés, le reste regroupé dans « Other »."""
    rows = sorted(((str(l) if l not in (None, '') else 'Not set'), int(n)) for l, n in rows)
    rows.sort(key=lambda r: -r[1])
    out = [{'label': l, 'count': n} for l, n in rows[:limit]]
    rest = sum(n for _, n in rows[limit:])
    if rest:
        out.append({'label': 'Other', 'count': rest})
    return out


def _months(n=6):
    """Les n derniers mois, du plus ancien au plus récent : ['2026-07', …]."""
    now = datetime.utcnow().replace(day=1)
    keys = []
    y, m = now.year, now.month
    for _ in range(n):
        keys.append(f'{y:04d}-{m:02d}')
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return list(reversed(keys))


def _monthly(query, date_col, months):
    """Nombre d'éléments créés par mois (calculé en Python : portable MySQL / SQLite)."""
    start = datetime.strptime(months[0] + '-01', '%Y-%m-%d')
    counts = Counter(d.strftime('%Y-%m') for (d,) in query.with_entities(date_col).filter(date_col >= start).all() if d)
    return [counts.get(k, 0) for k in months]


def _scoped(model, user):
    q = model.query
    if user is not None and not user.is_admin and hasattr(model, 'created_by'):
        q = q.filter(model.created_by == user.id)
    return q


def _compliance(rows):
    """eudr_compliance_assessment texte libre → compliant / likely / not / unknown."""
    out = OrderedDict([('compliant', 0), ('likely_compliant', 0), ('not_compliant', 0), ('unknown', 0)])
    for label, n in rows:
        t = str(label or '').lower()
        key = ('not_compliant' if 'not' in t or 'non' in t else 'likely_compliant' if 'likely' in t
               else 'compliant' if 'compliant' in t or 'conform' in t else 'unknown')
        out[key] += int(n)
    return out


def get_overview(user):
    admin = bool(user and user.is_admin)
    months = _months(6)
    since_30 = datetime.utcnow() - timedelta(days=30)
    data = {'scope': 'all' if admin else 'mine', 'months': months}

    # ── Fermes ────────────────────────────────────────────────────────────────
    farms = _scoped(Farm, user)
    farm_ids = farms.with_entities(Farm.farm_id)
    farm_pk = farms.with_entities(Farm.id)
    try:
        data['farms'] = {
            'total': _n(farms),
            'new_30d': _n(farms.filter(Farm.date_created >= since_30)),
            'with_polygon': db.session.query(func.count(func.distinct(Point.owner_id)))
                             .filter(Point.owner_type == 'farmer', Point.owner_id.in_(farm_ids)).scalar() or 0,
            'by_district': _top(farms.outerjoin(District, District.id == Farm.district_id)
                                .with_entities(District.name, func.count(Farm.id)).group_by(District.name).all()),
            'by_cooperative': _top(farms.outerjoin(FarmerGroup, FarmerGroup.id == Farm.farmergroup_id)
                                   .with_entities(FarmerGroup.name, func.count(Farm.id)).group_by(FarmerGroup.name).all()),
            'by_gender': _top(farms.with_entities(func.lower(Farm.gender), func.count(Farm.id)).group_by(func.lower(Farm.gender)).all(), 4),
            'monthly': _monthly(farms, Farm.date_created, months),
        }
    except Exception as e:  # noqa: BLE001 — section indisponible, le reste s'affiche
        db.session.rollback(); data['farms'] = {'error': str(e).splitlines()[0][:200]}

    # ── Données de culture ────────────────────────────────────────────────────
    fd = FarmData.query.filter(FarmData.farm_id.in_(farm_ids)) if not admin else FarmData.query
    agg = fd.with_entities(func.count(FarmData.id), func.sum(FarmData.tilled_land_size),
                           func.sum(FarmData.expected_yield), func.sum(FarmData.actual_yield)).one()
    try:
        data['farm_data'] = {
            'records': int(agg[0] or 0), 'tilled_ha': round(_num(agg[1]), 1),
            'expected_yield': round(_num(agg[2]), 1), 'actual_yield': round(_num(agg[3]), 1),
            'by_crop': _top(fd.outerjoin(Crop, Crop.id == FarmData.crop_id)
                            .with_entities(Crop.name, func.count(FarmData.id)).group_by(Crop.name).all()),
        }
    except Exception as e:  # noqa: BLE001 — section indisponible, le reste s'affiche
        db.session.rollback(); data['farm_data'] = {'error': str(e).splitlines()[0][:200]}

    # ── Conformité EUDR des fermes (rapports enregistrés) ─────────────────────
    fr = FarmReport.query if admin else FarmReport.query.filter(FarmReport.farm_id.in_(farm_pk))
    try:
        data['eudr_farms'] = {
            'reports': _n(fr),
            'compliance': _compliance(fr.with_entities(FarmReport.eudr_compliance_assessment, func.count(FarmReport.id))
                                      .group_by(FarmReport.eudr_compliance_assessment).all()),
        }
    except Exception as e:  # noqa: BLE001 — section indisponible, le reste s'affiche
        db.session.rollback(); data['eudr_farms'] = {'error': str(e).splitlines()[0][:200]}

    # ── Forêts et arbres ──────────────────────────────────────────────────────
    forests = _scoped(Forest, user)
    forest_pk = forests.with_entities(Forest.id)
    trees = Tree.query if admin else Tree.query.filter(Tree.forest_id.in_(forest_pk))
    forest_reports = ForestReport.query if admin else ForestReport.query.filter(ForestReport.forest_id.in_(forest_pk))
    try:
        data['forests'] = {
            'total': _n(forests),
            'trees': _n(trees),
            'by_tree_type': _top(forests.with_entities(Forest.tree_type, func.count(Forest.id)).group_by(Forest.tree_type).all(), 6),
            'tree_species': _top(trees.with_entities(Tree.type, func.count(Tree.id)).group_by(Tree.type).all(), 6),
            'reports': _n(forest_reports),
            'compliance': _compliance(forest_reports.with_entities(ForestReport.eudr_compliance_assessment, func.count(ForestReport.id))
                                      .group_by(ForestReport.eudr_compliance_assessment).all()),
            'monthly': _monthly(forests, Forest.date_created, months),
        }
    except Exception as e:  # noqa: BLE001 — section indisponible, le reste s'affiche
        db.session.rollback(); data['forests'] = {'error': str(e).splitlines()[0][:200]}

    # ── Digital Trace : tampons QR ────────────────────────────────────────────
    qr = _scoped(QRCode, user)
    try:
        data['qr'] = {
            'total': _n(qr),
            'new_30d': _n(qr.filter(QRCode.date_created >= since_30)),
            'by_type': _top(qr.with_entities(QRCode.qr_type, func.count(QRCode.id)).group_by(QRCode.qr_type).all(), 8),
            'monthly': _monthly(qr, QRCode.date_created, months),
        }
    except Exception as e:  # noqa: BLE001 — section indisponible, le reste s'affiche
        db.session.rollback(); data['qr'] = {'error': str(e).splitlines()[0][:200]}

    # ── DDS (EUDR / TRACES) ──────────────────────────────────────────────────
    dds = _scoped(EUDRStatement, user)
    try:
        data['dds'] = {
            'total': _n(dds),
            'by_status': _top(dds.with_entities(EUDRStatement.status, func.count(EUDRStatement.id)).group_by(EUDRStatement.status).all(), 6),
            'net_weight_kg': round(_num(dds.with_entities(func.sum(EUDRStatement.net_weight)).scalar()), 1),
            'monthly': _monthly(dds, EUDRStatement.created_at, months),
        }
    except Exception as e:  # noqa: BLE001 — section indisponible, le reste s'affiche
        db.session.rollback(); data['dds'] = {'error': str(e).splitlines()[0][:200]}

    # ── Certificats EUDR, entrepôts, boutiques ───────────────────────────────
    certs = Certificate.query if admin else Certificate.query.filter(Certificate.user_id == user.id)
    try:
        data['certificates'] = {
            'total': _n(certs),
            'by_type': _top(certs.with_entities(Certificate.certificate_type, func.count(Certificate.id)).group_by(Certificate.certificate_type).all(), 6),
            'avg_compliance': round(_num(certs.with_entities(func.avg(Certificate.overall_compliance_rate)).scalar()), 1),
        }
    except Exception as e:  # noqa: BLE001 — section indisponible, le reste s'affiche
        db.session.rollback(); data['certificates'] = {'error': str(e).splitlines()[0][:200]}
    wr = WarehouseReceipt.query if admin else WarehouseReceipt.query.filter(WarehouseReceipt.depositor_user_id == user.id)
    try:
        data['warehouse'] = {
            'receipts': _n(wr),
            'net_kg': round(_num(wr.with_entities(func.sum(WarehouseReceipt.net_weight_kg)).scalar()), 1),
            'by_status': _top(wr.with_entities(WarehouseReceipt.status, func.count(WarehouseReceipt.id)).group_by(WarehouseReceipt.status).all(), 6),
        }
    except Exception as e:  # noqa: BLE001 — section indisponible, le reste s'affiche
        db.session.rollback(); data['warehouse'] = {'error': str(e).splitlines()[0][:200]}
    stores = _scoped(Store, user)
    data['stores'] = {'total': _n(stores), 'certified': _n(stores.filter(Store.is_certified.is_(True))),
                      'products': _n(Product.query) if admin else 0}

    # ── Dernières entrées ─────────────────────────────────────────────────────
    def _latest(q, col, fmt):
        return [fmt(r) for r in q.order_by(col.desc()).limit(6).all()]
    try:
        data['recent'] = {
            'farms': _latest(farms, Farm.date_created, lambda f: {'id': f.farm_id, 'label': f.name, 'date': f.date_created}),
            'forests': _latest(forests, Forest.date_created, lambda f: {'id': f.id, 'label': f.name, 'date': f.date_created}),
            'qr': _latest(qr, QRCode.date_created, lambda q: {'id': q.hash_md5, 'label': (q.description or q.qr_type or 'QR')[:80], 'type': q.qr_type, 'date': q.date_created}),
            'dds': _latest(dds, EUDRStatement.created_at, lambda d: {'id': d.dds_identifier, 'label': d.internal_reference_number, 'status': d.status, 'date': d.created_at}),
        }
    except Exception as e:  # noqa: BLE001 — section indisponible, le reste s'affiche
        db.session.rollback(); data['recent'] = {'error': str(e).splitlines()[0][:200]}

    if not admin:
        return data

    # ── Admin : comptes, référentiels, ventes ────────────────────────────────
    try:
        data['users'] = {
            'total': _n(User.query),
            'new_30d': _n(User.query.filter(User.date_created >= since_30)),
            'by_type': _top(db.session.query(User.user_type, func.count(User.id)).group_by(User.user_type).all(), 8),
            'admins': _n(User.query.filter(User.is_admin.is_(True))),
        }
    except Exception as e:  # noqa: BLE001 — section indisponible, le reste s'affiche
        db.session.rollback(); data['users'] = {'error': str(e).splitlines()[0][:200]}
    try:
        data['reference'] = {
            'cooperatives': _n(FarmerGroup.query), 'districts': _n(District.query),
            'crops': _n(Crop.query), 'varieties': _n(CropVariety.query),
            'grades': _n(Grade.query), 'hs_codes': _n(HSCode.query),
        }
    except Exception as e:  # noqa: BLE001 — section indisponible, le reste s'affiche
        db.session.rollback(); data['reference'] = {'error': str(e).splitlines()[0][:200]}
    paid = PaidFeatureAccess.query.filter(PaidFeatureAccess.payment_status == 'success')
    try:
        data['payments'] = {
            'paid': _n(paid),
            'pending': _n(PaidFeatureAccess.query.filter(PaidFeatureAccess.payment_status == 'pending')),
            'revenue': [{'currency': c or '—', 'amount': round(_num(a), 2)}
                        for c, a in paid.with_entities(PaidFeatureAccess.currency, func.sum(PaidFeatureAccess.amount))
                        .group_by(PaidFeatureAccess.currency).all()],
            'by_feature': _top(paid.with_entities(PaidFeatureAccess.feature_name, func.count(PaidFeatureAccess.id))
                               .group_by(PaidFeatureAccess.feature_name).all(), 6),
            'by_method': _top(paid.with_entities(PaidFeatureAccess.payment_method, func.count(PaidFeatureAccess.id))
                              .group_by(PaidFeatureAccess.payment_method).all(), 4),
        }
    except Exception as e:  # noqa: BLE001 — section indisponible, le reste s'affiche
        db.session.rollback(); data['payments'] = {'error': str(e).splitlines()[0][:200]}
    try:
        data['commerce'] = {
            'orders': _n(EcoOrder.query),
            'orders_by_status': _top(db.session.query(EcoOrder.status, func.count(EcoOrder.id)).group_by(EcoOrder.status).all(), 6),
            'paid_revenue': [{'currency': c or '—', 'amount': round(_num(a), 2)}
                             for c, a in db.session.query(EcoOrder.currency, func.sum(EcoOrder.total_amount))
                             .filter(EcoOrder.status == 'paid').group_by(EcoOrder.currency).all()],
            'auctions': _top(db.session.query(Auction.status, func.count(Auction.id)).group_by(Auction.status).all(), 6),
            'subscriptions': _top(db.session.query(Subscription.status, func.count(Subscription.id)).group_by(Subscription.status).all(), 6),
        }
    except Exception as e:  # noqa: BLE001 — section indisponible, le reste s'affiche
        db.session.rollback(); data['commerce'] = {'error': str(e).splitlines()[0][:200]}
    data['sms'] = {'total': _n(SMSLog.query)}
    return data
