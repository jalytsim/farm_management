# Déployer la mise à jour 2tume (adhésion, OTC, nouvelles pages)

Serveur : `188.166.125.28` (le même que Nkusu). `www.2tume.com` et `2tume.com` pointent déjà dessus en HTTPS.

**Principe : un seul backend, une seule base, un seul build frontend.**
Le frontend choisit la marque selon le domaine (`src/brand.js`) : le même dossier
`/var/www/nkusu-farm` affiche Nkusu sur `www.nkusu.com` et 2tume sur `www.2tume.com`.
On ne crée **pas** de nouvelle base : 2tume et Nkusu partagent boutique, commandes,
enchères, reçus et adhésions.

Ordre : **1. base → 2. backend → 3. frontend → 4. Nginx 2tume → 5. vérifications.**
Durée d'indisponibilité : 2 à 5 minutes (étapes 1.4 à 2.3).

---

## 0. Avant de commencer (depuis le PC)

```sh
# Backend : tout est commité et poussé sur main
cd farm_management && git status && git push origin main
```

Trois migrations sont à déployer. `migrations/` est **ignoré par git** : on les copie à la main.

| Fichier | Ce qu'il fait |
| --- | --- |
| `f1b3d5a7c9e2_product_warehouse_receipt.py` | colonne `ecoproduct.receipt_id` (lot de la boutique ↔ reçu) |
| `a4c8e2f6b1d3_membership.py` | tables `membership`, `membershipdocument` |
| `b7d2f4a9c3e1_otc_contracts.py` | tables `otcrequest`, `otcoffer`, `otcofferevent`, `otccontract` ; colonnes `transferred_weight_kg`, `parent_receipt_id` sur `warehousereceipt` |

```sh
scp migrations/versions/f1b3d5a7c9e2_product_warehouse_receipt.py \
    migrations/versions/a4c8e2f6b1d3_membership.py \
    migrations/versions/b7d2f4a9c3e1_otc_contracts.py \
    root@188.166.125.28:/root/farm_management/migrations/versions/
```

---

## 1. Base de données

```sh
ssh root@188.166.125.28
cd /root/farm_management
```

### 1.1 Sauvegarde (obligatoire)

```sh
mkdir -p /root/backups
mysqldump --single-transaction --routines --triggers qrcode | gzip > /root/backups/qrcode_$(date +%F_%H%M).sql.gz
ls -lh /root/backups/          # vérifier que le fichier n'est pas vide
```

### 1.2 Où en est la base

```sh
source venv/bin/activate
FLASK_APP=run.py flask db current     # attendu : e7a9c2d4b6f8 (sinon : voir 1.5)
FLASK_APP=run.py flask db heads       # attendu après la copie : b7d2f4a9c3e1 (head)
```

### 1.3 Tables MyISAM

MySQL refuse une clé étrangère vers une table MyISAM : c'est ce qui a fait échouer
`f1b3d5a7c9e2` en local. On regarde avant de migrer :

```sh
mysql qrcode -e "SELECT table_name, engine FROM information_schema.tables
                 WHERE table_schema='qrcode' AND engine='MyISAM';"
```

Si **`warehousereceipt`** apparaît, la convertir (les données sont conservées) :

```sh
mysql qrcode -e "ALTER TABLE warehousereceipt ENGINE=InnoDB;"
```

Les migrations adhésion et OTC créent leurs tables en InnoDB et ne posent une clé
étrangère que vers des tables InnoDB : les autres tables MyISAM ne les bloquent pas.

### 1.4 Migrer

```sh
systemctl stop farm-management
FLASK_APP=run.py flask db upgrade
FLASK_APP=run.py flask db current     # attendu : b7d2f4a9c3e1 (head)
```

### 1.5 En cas de problème

- `flask db current` n'est pas `e7a9c2d4b6f8` : la base de prod a un autre historique.
  **S'arrêter** et comparer `ls migrations/versions/` entre le PC et le serveur.
- Une migration échoue à mi-chemin (MySQL ne sait pas annuler un ALTER) :
  ```sh
  systemctl stop farm-management
  gunzip < /root/backups/qrcode_<date>.sql.gz | mysql qrcode     # restaure la sauvegarde
  ```
  puis corriger (souvent : une table MyISAM, voir 1.3) et recommencer 1.4.

---

## 2. Backend

### 2.1 Code

```sh
cd /root/farm_management
git pull origin main
```

Pas de nouvelle dépendance Python : `requirements.txt` n'a pas changé.

### 2.2 `.env` de production

Les retours de paiement suivent le domaine de l'acheteur, à condition qu'il soit dans
`SITE_URLS` (sinon l'acheteur est renvoyé vers `FRONTEND_URL`, donc Nkusu) :

```sh
grep -E '^(SITE_URLS|CORS_ORIGINS|FRONTEND_URL)=' .env
```

`SITE_URLS` doit contenir `https://www.2tume.com` et `https://2tume.com`. Si la ligne
n'existe pas, la valeur par défaut les contient déjà. Facultatif (valeurs par défaut) :

```sh
# OTC_COMMISSION_RATE=0        # 0.015 = 1,5 % de commission sur chaque contrat OTC
# OTC_DEFAULT_BLOCK_DAYS=90    # durée de la sanction en cas de non-paiement
```

### 2.3 Redémarrer

```sh
systemctl start farm-management
systemctl status farm-management --no-pager
journalctl -u farm-management -n 50 --no-pager
curl -s http://127.0.0.1:5002/api/membership/categories | head -c 200      # doit répondre du JSON
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:5002/api/ecommerce/products   # 200
```

---

## 3. Frontend (build sur le PC)

```sh
cd District          # dossier du frontend
yarn build           # ou npm run build ; VITE_MAPBOX_TOKEN doit être dans .env
tar -C dist -cf - . | ssh root@188.166.125.28 'tar -C /var/www/nkusu-farm -xf -'
```

Un seul build pour les deux sites : **ne pas** utiliser `build:2tume` (il forcerait 2tume
aussi sur nkusu.com s'il était envoyé dans le même dossier).

---

## 4. Nginx : titre et aperçus de lien pour 2tume.com

Le titre de l'onglet et l'icône s'adaptent déjà dans le navigateur (`index.html`). Mais
WhatsApp, Facebook et Google lisent le HTML **sans** exécuter le JavaScript : sans
cette règle, un lien vers 2tume.com s'affiche « Nkusu ».

```sh
grep -rln "2tume" /etc/nginx/sites-enabled/      # trouver le site qui sert 2tume.com
```

Dans le bloc `server` de **2tume.com** (pas celui de nkusu.com), dans `location /` :

```nginx
location / {
    add_header Cache-Control "no-cache";
    try_files $uri /index.html;

    # Same build as Nkusu: rewrite the brand tags of index.html for 2tume.com
    sub_filter_once off;
    sub_filter '<title>Nkusu</title>' '<title>2tume</title>';
    sub_filter '/parrotlogo.svg' '/2tume-icon.svg';
    sub_filter '<meta property="og:title" content="Nkusu" />' '<meta property="og:title" content="2tume" />';
    sub_filter 'Nkusu: traceable coffee, cocoa and more, mapped to the plot and documented for EUDR.' '2tume: a certified commodity exchange. Graded lots in certified warehouses, sold at a fixed price, at auction or over the counter.';
    sub_filter 'Traceable coffee, cocoa and more, mapped to the plot and documented for EUDR.' 'A certified commodity exchange: graded lots, warehouse receipts, auctions and OTC deals.';
}
```

`location /api/` doit garder `proxy_set_header Host $host;` (c'est lui qui dit au backend
que la requête vient de 2tume.com). Puis :

```sh
nginx -t && systemctl reload nginx
curl -s https://www.2tume.com | grep -o "<title>[^<]*</title>"     # attendu : <title>2tume</title>
```

`sub_filter` fait partie du Nginx d'Ubuntu (`nginx -V 2>&1 | grep -o http_sub_module`).
Ne pas toucher aux sites des autres applis du serveur (maps, qrcode, agriyields).

---

## 5. Vérifications

**www.2tume.com**
- [ ] Onglet « 2tume » avec l'icône 2t ; landing bleu nuit et orange
- [ ] `/shop`, une fiche produit, le cœur « Save »
- [ ] `/membership` et le formulaire `/membership/apply` (création de compte)
- [ ] `/otc` (message « For verified members » si pas membre)
- [ ] `/verify` et un vrai numéro de reçu
- [ ] `/terms`, `/privacy`
- [ ] Admin : Exchange → Members, Exchange → OTC contracts, Exchange → Warehouses
- [ ] Un paiement de test : le retour se fait sur www.2tume.com

**www.nkusu.com**
- [ ] Onglet « Nkusu » avec le perroquet, couleurs Nkusu inchangées
- [ ] Boutique, enchères, vérification de reçu
- [ ] `/otc` et `/membership` n'existent pas sur Nkusu (normal)

---

## Après le déploiement

- Remplir `LEGAL` dans `src/components/Shop/LegalPage.jsx` (raison sociale, adresse,
  email, droit applicable), faire relire, puis `reviewed: true`.
- Lien reçu ↔ compte du déposant dans l'écran de réception (nécessaire pour qu'un
  vendeur voie ses reçus dans l'OTC).
- Décisions en attente : catégories et frais d'adhésion, commission OTC, séquestre.
