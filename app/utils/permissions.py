# app/utils/permissions.py
# =============================================================================
#  Droits détaillés : module + actions.
#
#  Stockés dans le même JSON User.permissions :
#      {"eudr_dds": true, "eudr_dds.amend": false, "qr": true, "qr.export": false}
#
#  Règle : un admin peut tout ; sinon le module doit être activé, et l'action
#  est permise tant qu'elle n'est pas explicitement à false. Un compte qui avait
#  le module avant l'arrivée des actions garde donc tout ce qu'il faisait ;
#  l'admin décoche ce qu'il veut retirer.
#
#  Même catalogue que src/components/Users/permissionsConfig.js (frontend).
# =============================================================================

MODULE_ACTIONS = {
    'farmergroup': ['create', 'edit', 'delete', 'assign'],
    'store': ['stores', 'products'],
    'weather_dashboard': ['map', 'history', 'alerts', 'solar'],
    'water_advisory': [],
    'sentinel': [],
    'imagery': [],
    'reports': ['farm', 'forest', 'carbon'],
    'qr': ['produce', 'conservation', 'export', 'fertilizer', 'dashboard'],
    'eudr_dds': ['view', 'submit', 'amend', 'retract'],
}


def is_known(key):
    """'eudr_dds' ou 'eudr_dds.amend' existent-ils dans le catalogue ?"""
    module, _, action = key.partition('.')
    if module not in MODULE_ACTIONS:
        return False
    return not action or action in MODULE_ACTIONS[module]


def can(user, key):
    """user peut-il faire `key` ('module' ou 'module.action') ?"""
    if not user:
        return False
    if user.is_admin:
        return True
    perms = user.permissions or {}
    module, _, action = key.partition('.')
    if not perms.get(module):
        return False
    return not action or perms.get(key) is not False


def not_denied(user, key):
    """Pour les routes qui ne vérifiaient aucun module jusqu'ici (QR, coopératives,
    stores, produits) : refuse seulement si l'admin a décoché cette action.
    Les autres clients de ces routes ne sont pas affectés."""
    if not user:
        return False
    return bool(user.is_admin) or (user.permissions or {}).get(key) is not False
