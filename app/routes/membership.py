# app/routes/membership.py
# =============================================================================
#  Nkusu buyers: one verified profile for every auction (was 2tume Membership)
#
#  Public
#    GET  /api/membership/categories            catégories, documents exigés
#    GET  /api/membership/directory             annuaire des membres approuvés
#
#  Candidat (connecté)
#    GET  /api/membership/me                    mon dossier (ou null)
#    POST /api/membership/me                    créer / mettre à jour le brouillon
#    POST /api/membership/me/documents          envoyer une pièce (multipart)
#    DELETE /api/membership/me/documents/<id>   retirer une pièce
#    POST /api/membership/me/submit             soumettre pour examen
#
#  Admin
#    GET  /api/membership/admin/members         liste filtrable
#    GET  /api/membership/admin/members/<id>
#    POST /api/membership/admin/members/<id>/verify     verified | failed | pending | unverified
#    POST /api/membership/admin/members/<id>/approve    numéro de membre, validité
#    POST /api/membership/admin/members/<id>/reject
#    POST /api/membership/admin/members/<id>/suspend
#    POST /api/membership/admin/members/<id>/reinstate
#    POST /api/membership/admin/members/<id>/directory  afficher / masquer dans l'annuaire
#    POST /api/membership/admin/members/<id>/warehouse  relier l'opérateur à son entrepôt
#    GET  /api/membership/admin/documents/<id>          télécharger une pièce (privée)
#    POST /api/membership/admin/documents/<id>/review   accepted | rejected
#    POST /api/membership/admin/import-auctions         reprendre les KYC des enchères
#
#  Les documents KYC sont stockés sous le préfixe 'kyc/', que la route publique
#  /api/ecommerce/media refuse de servir.
# =============================================================================

import os
import mimetypes
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from flask import Blueprint, jsonify, request, send_file, redirect
from flask_jwt_extended import jwt_required
from sqlalchemy import or_

from app import db
from app.models import (
    Membership, MembershipDocument, AuctionRegistration, Store, User,
    MEMBERSHIP_CATEGORIES, MEMBERSHIP_DOC_TYPES, MEMBERSHIP_VERIFICATION,
)
from app.utils.decorators import admin_required, current_user_id
from app.utils.storage import get_storage, build_key, LocalStorage

bp = Blueprint('membership', __name__, url_prefix='/api/membership')

KYC_PREFIX = 'kyc'
ALLOWED_DOC_EXT = {'pdf', 'png', 'jpg', 'jpeg', 'webp'}
MAX_DOC_MB = 10
DEFAULT_VALIDITY_MONTHS = 12

# Champs que le candidat peut remplir lui-même.
EDITABLE_FIELDS = (
    'company_name', 'legal_name', 'registration_number', 'tax_id',
    'country_of_incorporation', 'business_address', 'website', 'description',
    'contact_name', 'contact_role', 'contact_phone', 'contact_email',
)
# Une fois approuvé, l'identité légale est figée : la changer imposerait une
# nouvelle vérification. Seuls ces champs restent modifiables.
EDITABLE_WHEN_APPROVED = ('website', 'description', 'contact_name', 'contact_role',
                          'contact_phone', 'contact_email', 'business_address')


# ── Helpers ──────────────────────────────────────────────────────────────────

def _clean(value, max_len=None):
    v = str(value).strip() if value is not None else ''
    if max_len:
        v = v[:max_len]
    return v or None


def _apply_fields(m, data, allowed):
    lengths = {'company_name': 255, 'legal_name': 255, 'registration_number': 100, 'tax_id': 100,
               'country_of_incorporation': 100, 'business_address': 500, 'website': 255,
               'contact_name': 150, 'contact_role': 100, 'contact_phone': 20, 'contact_email': 255}
    for f in allowed:
        if f in data:
            setattr(m, f, _clean(data.get(f), lengths.get(f)) if f != 'description' else _clean(data.get(f)))


def _apply_profile(m, data):
    """Champs numériques et listes, validés. Renvoie un message d'erreur ou None."""
    if 'years_in_business' in data:
        y = data.get('years_in_business')
        try:
            m.years_in_business = int(y) if y not in (None, '') else None
        except (TypeError, ValueError):
            return 'Years in business must be a whole number'
    if 'annual_volume_kg' in data:
        v = data.get('annual_volume_kg')
        try:
            m.annual_volume_kg = Decimal(str(v)) if v not in (None, '') else None
        except (InvalidOperation, ValueError):
            return 'Annual volume must be a number'
        if m.annual_volume_kg is not None and m.annual_volume_kg < 0:
            return 'Annual volume cannot be negative'
    if 'commodities' in data:
        c = data.get('commodities') or []
        if isinstance(c, str):
            c = [x.strip() for x in c.split(',')]
        m.commodities = [str(x).strip()[:60] for x in c if str(x).strip()][:20] or None
    # store_id is NOT set here: only an admin links an operator to a warehouse
    # (POST /admin/members/<id>/warehouse), otherwise anyone could claim one.
    if 'show_in_directory' in data:
        m.show_in_directory = bool(data.get('show_in_directory'))
    return None


def _validate_email(email):
    return bool(email) and '@' in email and '.' in email.split('@')[-1]


def _save_private(file_storage, key):
    """Enregistre un fichier SANS accès public.

    LocalStorage : sur disque (la route publique refuse le préfixe kyc/).
    S3 : envoi direct sans ACL public-read, même si le bucket sert les images
    produit en public.
    """
    storage = get_storage()
    if isinstance(storage, LocalStorage):
        storage.save(file_storage, key)
        return
    content_type = file_storage.content_type or mimetypes.guess_type(key)[0] or 'application/octet-stream'
    file_storage.seek(0)
    storage.client.upload_fileobj(file_storage, storage.bucket, key,
                                  ExtraArgs={'ContentType': content_type, 'CacheControl': 'private, no-store'})


def _delete_private(key):
    try:
        get_storage().delete(key)
    except Exception:
        pass


def _next_member_number(m):
    return f"MBR-{m.id:06d}"


# ── Public ───────────────────────────────────────────────────────────────────

@bp.route('/categories', methods=['GET'])
def categories():
    out = []
    for key, conf in MEMBERSHIP_CATEGORIES.items():
        if conf.get('hidden'):
            continue          # old 2tume exchange categories, not offered any more
        docs = list(conf.get('required_docs', ()))
        company_docs = [d for d in conf.get('required_docs_company', ()) if d not in docs]
        out.append({
            'key': key,
            'label': conf['label'],
            'description': conf['description'],
            'entity_types': list(conf.get('entity_types', ())),
            'required_docs': [{'type': d, 'label': MEMBERSHIP_DOC_TYPES.get(d, d)} for d in docs],
            'required_docs_company': [{'type': d, 'label': MEMBERSHIP_DOC_TYPES.get(d, d)} for d in company_docs],
            'optional_docs': [{'type': d, 'label': MEMBERSHIP_DOC_TYPES.get(d, d)} for d in conf.get('optional_docs', ())],
        })
    return jsonify({'categories': out, 'doc_types': MEMBERSHIP_DOC_TYPES})


@bp.route('/directory', methods=['GET'])
def directory():
    now = datetime.utcnow()
    q = Membership.query.filter(
        Membership.status == 'approved',
        Membership.show_in_directory.is_(True),
        or_(Membership.valid_until.is_(None), Membership.valid_until > now),
    )
    category = request.args.get('category')
    if category:
        q = q.filter(Membership.category == category)
    members = q.order_by(Membership.approved_at.asc()).all()
    return jsonify([m.public_dict() for m in members if m.is_active()])


# ── Candidat ─────────────────────────────────────────────────────────────────

@bp.route('/me', methods=['GET'])
@jwt_required()
def my_membership():
    m = Membership.query.filter_by(user_id=current_user_id()).first()
    return jsonify({'membership': m.to_dict() if m else None})


@bp.route('/me', methods=['POST'])
@jwt_required()
def save_my_membership():
    uid = current_user_id()
    data = request.get_json() or {}
    m = Membership.query.filter_by(user_id=uid).first()

    if m and m.status == 'suspended':
        return jsonify({'msg': 'Your membership is suspended. Please contact us.'}), 403

    if not m:
        category = _clean(data.get('category'))
        if category not in MEMBERSHIP_CATEGORIES or MEMBERSHIP_CATEGORIES[category].get('hidden'):
            return jsonify({'msg': 'Please choose a membership category'}), 400
        m = Membership(user_id=uid, category=category, status='draft')
        user = User.query.get(uid)
        # Pré-remplissage depuis le compte, pour ne pas tout retaper.
        if user:
            m.contact_email = user.email
            m.contact_phone = user.phonenumber
            m.company_name = user.company_name
        db.session.add(m)

    if m.status == 'approved':
        _apply_fields(m, data, EDITABLE_WHEN_APPROVED)
    else:
        if 'category' in data and data.get('category') in MEMBERSHIP_CATEGORIES \
                and not MEMBERSHIP_CATEGORIES[data.get('category')].get('hidden'):
            m.category = data.get('category')
        entity = _clean(data.get('entity_type')) if 'entity_type' in data else m.entity_type
        allowed = MEMBERSHIP_CATEGORIES[m.category].get('entity_types', ('company',))
        m.entity_type = entity if entity in allowed else allowed[0]
        _apply_fields(m, data, EDITABLE_FIELDS)
        err = _apply_profile(m, data)
        if err:
            db.session.rollback()
            return jsonify({'msg': err}), 400
        # Corriger un dossier refusé le remet en brouillon.
        if m.status == 'rejected':
            m.status = 'draft'

    if 'show_in_directory' in data:
        m.show_in_directory = bool(data.get('show_in_directory'))
    if m.contact_email and not _validate_email(m.contact_email):
        db.session.rollback()
        return jsonify({'msg': 'Representative email is not valid'}), 400

    db.session.commit()
    return jsonify({'msg': 'Saved', 'membership': m.to_dict()})


@bp.route('/me/documents', methods=['POST'])
@jwt_required()
def upload_document():
    m = Membership.query.filter_by(user_id=current_user_id()).first()
    if not m:
        return jsonify({'msg': 'Save your application before adding documents'}), 400
    if m.status in ('approved', 'suspended'):
        return jsonify({'msg': 'Contact us to update the documents of an approved membership'}), 409

    doc_type = _clean(request.form.get('doc_type'))
    if doc_type not in MEMBERSHIP_DOC_TYPES:
        return jsonify({'msg': 'Unknown document type'}), 400
    file = request.files.get('file')
    if not file or not file.filename:
        return jsonify({'msg': 'No file received'}), 400
    ext = file.filename.rsplit('.', 1)[-1].lower() if '.' in file.filename else ''
    if ext not in ALLOWED_DOC_EXT:
        return jsonify({'msg': 'Unsupported format. Use PDF, PNG, JPG or WEBP'}), 400
    file.seek(0, os.SEEK_END)
    size = file.tell()
    file.seek(0)
    if size > MAX_DOC_MB * 1024 * 1024:
        return jsonify({'msg': f'File is too large. Maximum {MAX_DOC_MB} MB'}), 400

    key = build_key(file.filename, prefix=f'{KYC_PREFIX}/{m.id}')
    _save_private(file, key)

    # Un seul document actif par type : le nouveau remplace l'ancien.
    for old in [d for d in m.documents if d.doc_type == doc_type and doc_type != 'other']:
        _delete_private(old.storage_key)
        db.session.delete(old)

    doc = MembershipDocument(membership_id=m.id, doc_type=doc_type, storage_key=key,
                             original_name=file.filename[:255], content_type=file.content_type,
                             size_bytes=size, status='pending')
    db.session.add(doc)
    db.session.commit()
    return jsonify({'msg': 'Document uploaded', 'membership': m.to_dict()}), 201


@bp.route('/me/documents/<int:doc_id>', methods=['DELETE'])
@jwt_required()
def delete_document(doc_id):
    m = Membership.query.filter_by(user_id=current_user_id()).first()
    doc = MembershipDocument.query.get_or_404(doc_id)
    if not m or doc.membership_id != m.id:
        return jsonify({'msg': 'Document not found'}), 404
    if m.status in ('approved', 'suspended', 'submitted'):
        return jsonify({'msg': 'Documents can no longer be removed at this stage'}), 409
    _delete_private(doc.storage_key)
    db.session.delete(doc)
    db.session.commit()
    return jsonify({'msg': 'Document removed', 'membership': m.to_dict()})


@bp.route('/me/submit', methods=['POST'])
@jwt_required()
def submit_application():
    m = Membership.query.filter_by(user_id=current_user_id()).first()
    if not m:
        return jsonify({'msg': 'No application to submit'}), 404
    if m.status not in ('draft', 'rejected'):
        return jsonify({'msg': f'Your application is already {m.status}'}), 409
    missing_fields = m.missing_fields()
    missing_docs = [MEMBERSHIP_DOC_TYPES.get(d, d) for d in m.missing_docs()]
    if missing_fields or missing_docs:
        return jsonify({'msg': 'Your application is incomplete',
                        'missing_fields': missing_fields, 'missing_docs': missing_docs}), 400
    m.status = 'submitted'
    m.submitted_at = datetime.utcnow()
    if m.verification_status in ('unverified', 'failed'):
        m.verification_status = 'pending'
    m.admin_note = None
    db.session.commit()
    return jsonify({'msg': 'Application submitted. We will review it shortly.', 'membership': m.to_dict()})


# ── Admin ────────────────────────────────────────────────────────────────────

@bp.route('/admin/members', methods=['GET'])
@admin_required
def admin_list():
    q = Membership.query
    status = request.args.get('status')
    if status == 'expired':
        q = q.filter(Membership.status == 'approved', Membership.valid_until < datetime.utcnow())
    elif status:
        q = q.filter(Membership.status == status)
    category = request.args.get('category')
    if category:
        q = q.filter(Membership.category == category)
    search = _clean(request.args.get('q'))
    if search:
        like = f'%{search}%'
        q = q.outerjoin(User, Membership.user_id == User.id).filter(or_(
            Membership.company_name.ilike(like), Membership.legal_name.ilike(like),
            Membership.registration_number.ilike(like), Membership.member_number.ilike(like),
            Membership.contact_name.ilike(like), Membership.contact_email.ilike(like),
            User.username.ilike(like), User.email.ilike(like)))
    members = q.order_by(Membership.date_updated.desc()).all()

    all_rows = Membership.query.all()
    counts = {s: 0 for s in ('draft', 'submitted', 'approved', 'rejected', 'suspended', 'expired')}
    for r in all_rows:
        counts[r.effective_status] = counts.get(r.effective_status, 0) + 1
    counts['to_review'] = sum(1 for r in all_rows if r.status == 'submitted'
                              or any(d.status == 'pending' for d in r.documents) and r.status != 'draft')
    return jsonify({'members': [m.to_dict(for_admin=True) for m in members], 'counts': counts})


@bp.route('/admin/members/<int:id>', methods=['GET'])
@admin_required
def admin_get(id):
    return jsonify(Membership.query.get_or_404(id).to_dict(for_admin=True))


@bp.route('/admin/members/<int:id>/verify', methods=['POST'])
@admin_required
def admin_verify(id):
    m = Membership.query.get_or_404(id)
    data = request.get_json() or {}
    status = _clean(data.get('status')) or 'verified'
    if status not in MEMBERSHIP_VERIFICATION:
        return jsonify({'msg': 'Invalid verification status'}), 400
    m.verification_status = status
    m.verified_at = datetime.utcnow() if status == 'verified' else None
    m.verified_by = current_user_id() if status == 'verified' else None
    if data.get('note'):
        m.admin_note = _clean(data.get('note'), 500)
    db.session.commit()
    return jsonify({'msg': f'Profile marked as {status}', 'member': m.to_dict(for_admin=True)})


@bp.route('/admin/members/<int:id>/approve', methods=['POST'])
@admin_required
def admin_approve(id):
    m = Membership.query.get_or_404(id)
    data = request.get_json() or {}
    if m.status == 'draft' and not data.get('force'):
        return jsonify({'msg': 'This application has not been submitted yet'}), 409
    months = data.get('valid_months', DEFAULT_VALIDITY_MONTHS)
    try:
        months = int(months) if months not in (None, '', 0, '0') else None
    except (TypeError, ValueError):
        return jsonify({'msg': 'Validity must be a whole number of months'}), 400

    now = datetime.utcnow()
    m.status = 'approved'
    m.approved_at = m.approved_at or now
    m.approved_by = current_user_id()
    m.valid_until = now + timedelta(days=30 * months) if months else None
    m.admin_note = _clean(data.get('note'), 500)
    if 'show_in_directory' in data:
        m.show_in_directory = bool(data.get('show_in_directory'))
    db.session.flush()
    if not m.member_number:
        m.member_number = _next_member_number(m)
    db.session.commit()
    return jsonify({'msg': f'Membership approved ({m.member_number})', 'member': m.to_dict(for_admin=True)})


@bp.route('/admin/members/<int:id>/reject', methods=['POST'])
@admin_required
def admin_reject(id):
    m = Membership.query.get_or_404(id)
    note = _clean((request.get_json() or {}).get('note'), 500)
    if not note:
        return jsonify({'msg': 'Please give a reason: the applicant will see it'}), 400
    m.status = 'rejected'
    m.admin_note = note
    db.session.commit()
    return jsonify({'msg': 'Application rejected', 'member': m.to_dict(for_admin=True)})


@bp.route('/admin/members/<int:id>/suspend', methods=['POST'])
@admin_required
def admin_suspend(id):
    m = Membership.query.get_or_404(id)
    note = _clean((request.get_json() or {}).get('note'), 500)
    if not note:
        return jsonify({'msg': 'Please give a reason for the suspension'}), 400
    if m.status != 'approved':
        return jsonify({'msg': 'Only an approved membership can be suspended'}), 409
    m.status = 'suspended'
    m.admin_note = note
    db.session.commit()
    return jsonify({'msg': 'Membership suspended', 'member': m.to_dict(for_admin=True)})


@bp.route('/admin/members/<int:id>/reinstate', methods=['POST'])
@admin_required
def admin_reinstate(id):
    m = Membership.query.get_or_404(id)
    if m.status != 'suspended':
        return jsonify({'msg': 'Only a suspended membership can be reinstated'}), 409
    m.status = 'approved'
    m.admin_note = None
    db.session.commit()
    return jsonify({'msg': 'Membership reinstated', 'member': m.to_dict(for_admin=True)})


@bp.route('/admin/members/<int:id>/directory', methods=['POST'])
@admin_required
def admin_directory(id):
    m = Membership.query.get_or_404(id)
    m.show_in_directory = bool((request.get_json() or {}).get('show_in_directory'))
    db.session.commit()
    return jsonify({'msg': 'Directory listing updated', 'member': m.to_dict(for_admin=True)})


@bp.route('/admin/members/<int:id>/warehouse', methods=['POST'])
@admin_required
def admin_link_warehouse(id):
    """Relie un opérateur d'entrepôt membre à l'entrepôt qu'il exploite.

    L'entrepôt est créé et certifié dans Exchange → Warehouses ; ici on dit
    seulement QUI l'exploite. Il apparaît alors dans l'annuaire public, sur
    la fiche du membre. store_id vide = retirer le lien.
    """
    m = Membership.query.get_or_404(id)
    if m.category != 'warehouse_operator':
        return jsonify({'msg': 'Only a warehouse operator can be linked to a warehouse'}), 400
    sid = (request.get_json() or {}).get('store_id')
    if sid in (None, '', 0, '0'):
        m.store_id = None
        db.session.commit()
        return jsonify({'msg': 'Warehouse unlinked', 'member': m.to_dict(for_admin=True)})
    store = Store.query.get(sid)
    if not store or store.store_type != 'warehouse':
        return jsonify({'msg': 'Warehouse not found'}), 404
    other = Membership.query.filter(Membership.store_id == store.id, Membership.id != m.id).first()
    if other:
        return jsonify({'msg': f'This warehouse is already linked to {other.display_name()}'}), 409
    m.store_id = store.id
    db.session.commit()
    return jsonify({'msg': f'Linked to {store.name}', 'member': m.to_dict(for_admin=True)})


@bp.route('/admin/documents/<int:doc_id>', methods=['GET'])
@admin_required
def admin_download(doc_id):
    doc = MembershipDocument.query.get_or_404(doc_id)
    storage = get_storage()
    if isinstance(storage, LocalStorage):
        try:
            path = storage._path(doc.storage_key)
        except ValueError:
            return jsonify({'msg': 'Invalid file'}), 400
        if not os.path.exists(path):
            return jsonify({'msg': 'File not found'}), 404
        return send_file(path, mimetype=doc.content_type or None, as_attachment=False,
                         download_name=doc.original_name or os.path.basename(path))
    # S3 : lien signé de courte durée, jamais une URL publique.
    url = storage.client.generate_presigned_url(
        'get_object', Params={'Bucket': storage.bucket, 'Key': doc.storage_key}, ExpiresIn=300)
    return redirect(url)


@bp.route('/admin/documents/<int:doc_id>/review', methods=['POST'])
@admin_required
def admin_review_document(doc_id):
    doc = MembershipDocument.query.get_or_404(doc_id)
    data = request.get_json() or {}
    status = _clean(data.get('status'))
    if status not in ('accepted', 'rejected', 'pending'):
        return jsonify({'msg': 'Invalid document status'}), 400
    if status == 'rejected' and not _clean(data.get('note')):
        return jsonify({'msg': 'Please say why the document is rejected'}), 400
    doc.status = status
    doc.review_note = _clean(data.get('note'), 500)
    doc.reviewed_by = current_user_id()
    doc.reviewed_at = datetime.utcnow()
    db.session.commit()
    return jsonify({'msg': f'Document {status}', 'member': doc.membership.to_dict(for_admin=True)})


@bp.route('/admin/import-auctions', methods=['POST'])
@admin_required
def admin_import_auctions():
    """Crée un dossier d'adhésion pour chaque acheteur déjà inscrit aux enchères.

    On reprend la DERNIÈRE inscription de chaque utilisateur (la plus complète
    en pratique). Les dossiers créés arrivent en 'submitted' : un admin les
    examine et les approuve, rien n'est approuvé automatiquement. Les profils
    déjà vérifiés pour une enchère gardent ce statut. Un utilisateur qui a déjà
    un dossier n'est pas touché.
    """
    regs = AuctionRegistration.query.order_by(AuctionRegistration.date_updated.desc()).all()
    seen, created = set(), 0
    for r in regs:
        if r.user_id in seen:
            continue
        seen.add(r.user_id)
        if Membership.query.filter_by(user_id=r.user_id).first():
            continue
        if not (r.company_name or r.legal_name or r.contact_name):
            continue
        m = Membership(
            user_id=r.user_id, category='trader',
            entity_type='company' if (r.legal_name or r.registration_number) else 'individual',
            status='submitted', submitted_at=r.date_created or datetime.utcnow(),
            verification_status=r.verification_status or 'unverified',
            verified_at=r.verified_at, verified_by=r.verified_by,
            company_name=r.company_name, legal_name=r.legal_name,
            registration_number=r.registration_number, tax_id=r.tax_id,
            country_of_incorporation=r.country_of_incorporation,
            business_address=r.business_address, website=r.website,
            years_in_business=r.years_in_business, annual_volume_kg=r.annual_volume_kg,
            description=r.sourcing_notes,
            contact_name=r.contact_name, contact_role=r.contact_role,
            contact_phone=r.contact_phone, contact_email=r.contact_email,
            source='auction_import', show_in_directory=False,
        )
        db.session.add(m)
        created += 1
    db.session.commit()
    return jsonify({'msg': f'{created} application(s) created from auction registrations', 'created': created})
