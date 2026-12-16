"""
Catalogue des fonctionnalités payantes — LA liste de référence.

Ajouter un nouveau produit payant
---------------------------------
1. Ajouter une entrée ici (clé courte, libellé, où elle est utilisée, prix suggéré).
2. Côté front, protéger l'action avec la même clé :
     - un bouton  : usePaidFeature('<clé>')            (src/hooks/usePaidFeature.jsx)
     - un rapport : <BackendPdfPanel feature="<clé>" …> (src/components/gfw/BackendPdfPanel.jsx)
     - une page   : { path, feature: '<clé>' } dans App.jsx (FeatureRoute)
   et ajouter la clé dans src/components/Payment/paidFeatures.js.
3. Dans l'écran Features (/featuresManager), la fonctionnalité apparaît « Not priced » :
   « Set price » pré-remplit le prix suggéré, on ajuste, on enregistre. C'est tout :
   paiement Mobile Money / carte, accès, usages et comptabilité suivent.

Tant qu'une fonctionnalité n'a pas de prix en base, elle ne peut pas être payée :
l'écran Features la signale en tête de liste.

audience :
  account  — utilisateur connecté (l'accès est rattaché à son compte)
  guest    — visiteur sans compte (l'accès est rattaché à son téléphone)
  receipt  — un paiement par reçu d'entrepôt, sans compte (2tume)
"""

PAID_FEATURES = {
    'reportfarmer': {
        'label': 'EUDR Compliance Report',
        'description': 'Deforestation check of one farm against the EU regulation, as a PDF.',
        'audience': 'account',
        'where': [{'label': 'Reports › Farm report', 'path': '/reportfarmer'},
                  {'label': 'Farms › EUDR tab', 'path': '/farmmanager'}],
        'suggested': {'duration_days': 30, 'usage_limit': 10, 'prices': {'UGX': 20000, 'USD': 5}},
    },
    'reportcarbon': {
        'label': 'Carbon Report',
        'description': 'Carbon stock and yearly CO₂ balance of one farm, as a PDF.',
        'audience': 'account',
        'where': [{'label': 'Reports › Carbon report', 'path': '/reportcarbon'},
                  {'label': 'Farms › Carbon tab', 'path': '/farmmanager'}],
        'suggested': {'duration_days': 30, 'usage_limit': 10, 'prices': {'UGX': 20000, 'USD': 5}},
    },
    'qrexport': {
        'label': 'Export stamps (PDF receipts)',
        'description': 'Download of the Digital Trace export receipts with their QR codes.',
        'audience': 'account',
        'where': [{'label': 'Digital Trace › Export', 'path': '/qrexport'}],
        'suggested': {'duration_days': 30, 'usage_limit': None, 'prices': {'UGX': 20000, 'USD': 5}},
    },
    'eudrsubmission': {
        'label': 'EUDR DDS Submission',
        'description': 'Submission of a due diligence statement to the EU TRACES system.',
        'audience': 'account',
        'where': [{'label': 'EUDR › Submit DDS', 'path': '/EUDRSubmission'}],
        'suggested': {'duration_days': 30, 'usage_limit': 10, 'prices': {'UGX': 50000, 'USD': 14}},
    },
    'reporteudrguest': {
        'label': 'EUDR Compliance Report (guest)',
        'description': 'One EUDR report for a visitor without an account.',
        'audience': 'guest',
        'where': [{'label': 'Guest reports', 'path': '/EUDRSubmissionForGuest'}],
        'suggested': {'duration_days': 1, 'usage_limit': 1, 'prices': {'UGX': 20000, 'USD': 5}},
    },
    'reportcarbonguest': {
        'label': 'Carbon Report (guest)',
        'description': 'One carbon report for a visitor without an account.',
        'audience': 'guest',
        'where': [{'label': 'Guest reports', 'path': '/EUDRSubmissionForGuest'}],
        'suggested': {'duration_days': 1, 'usage_limit': 1, 'prices': {'UGX': 20000, 'USD': 5}},
    },
    'reportndviguest': {
        'label': 'Satellite NDVI Report (guest)',
        'description': 'One vegetation (NDVI) report for a visitor without an account.',
        'audience': 'guest',
        'where': [{'label': 'Guest reports', 'path': '/EUDRSubmissionForGuest'}],
        'suggested': {'duration_days': 30, 'usage_limit': 1, 'prices': {'UGX': 20000, 'USD': 5}},
    },
    'receipt_verification': {
        'label': 'Warehouse Receipt Verification',
        'description': 'Full detail of one warehouse receipt: grade, weights, depositor, farms (2tume).',
        'audience': 'receipt',
        'where': [{'label': '2tume › Verify a receipt', 'path': '/verify'}],
        'suggested': {'duration_days': 30, 'usage_limit': None, 'prices': {'UGX': 10000, 'USD': 3}},
    },
}

AUDIENCES = ('account', 'guest', 'receipt')


def catalog_entry(feature_name):
    return PAID_FEATURES.get(feature_name)
