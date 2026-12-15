# JobHub — Agrégateur et tri automatique d'offres d'emploi

Application **locale Windows** qui centralise, filtre, classe et suit les offres
d'emploi dans une zone configurable, via un tableau de bord web sombre, en français.

- Source : **API officielle France Travail** (Offres d'emploi v2) — voir le guide
  [GUIDE_COMPTE_FRANCE_TRAVAIL.md](GUIDE_COMPTE_FRANCE_TRAVAIL.md) pour obtenir
  `client_id` / `client_secret` (gratuit).
- Sans identifiants configurés, JobHub démarre en **MODE DÉMONSTRATION**
  (offres fictives) pour tester l'interface.
- Persistance locale : **SQLite** (`jobhub.db`), déduplication absolue par
  ID France Travail.
- Technique : Python (FastAPI + Uvicorn), frontend HTML/CSS/JS vanilla, aucun
  framework, aucun build.

---

## 1. Installation (première fois)

1. Installer Python 3.10+ (https://www.python.org/downloads/ — cocher
   « Add Python to PATH » pendant l'installation).
2. Récupérer le dossier du projet, puis **double-cliquer sur `DEMARRER.bat`**.
   C'est tout : les dépendances sont installées automatiquement, le serveur
   démarre et http://localhost:8000 s'ouvre dans le navigateur.

Pour arrêter : **double-cliquer sur `ARRETER.bat`** (ou fermer la fenêtre
minimisée « JobHub Serveur »).

## 2. Obtenir les identifiants API France Travail

Suivre le guide pas à pas : **[GUIDE_COMPTE_FRANCE_TRAVAIL.md](GUIDE_COMPTE_FRANCE_TRAVAIL.md)**.

Ensuite, renseigner dans le fichier **`.env`** (copié depuis `.env.example`) :

```
FT_CLIENT_ID=votre_client_id
FT_CLIENT_SECRET=votre_client_secret
```

Redémarrer JobHub. Le bandeau « ⚠ MODE DÉMO » disparaît : ce sont de vraies
offres qui remontent. Le token OAuth est géré **entièrement automatiquement**
(obtention, expiration, rafraîchissement) — vous n'aurez jamais à y toucher.

> Les identifiants peuvent aussi être mis dans `config.json` (section `api`),
> mais `.env` est recommandé.

## 3. Sécurité / Git

Fichiers **ignorés par git** (données sensibles ou locales) :

| Fichier | Contenu | Pourquoi ignoré |
|---|---|---|
| `.env` | `FT_CLIENT_ID`, `FT_CLIENT_SECRET` | secrets API |
| `config.json` | critères + éventuels identifiants | peut contenir des secrets |
| `*.db`, `*.pid`, `*.log` | données locales d'exécution | inutiles dans le dépôt |
| `*.pdf` | **données personnelles** | NE JAMAIS committer |
| `offre_*.html`, `Prompt_Adaptation_CV.md` | données locales ou privées | NE JAMAIS committer |

À committer sans crainte : le code, `config.example.json`, `.env.example`
(sans véritables identifiants), `.gitignore`, `README.md`, les guides.

Avant tout `git add`, vérifier : `git status` ne doit jamais lister `.env`,
`config.json`, les PDF ni les fichiers locaux de collecte.

## 4. Configuration des critères

Tout est dans **`config.json`** (modifiable à la main OU à chaud depuis le
tableau de bord — les deux se synchronisent) :

```jsonc
{
  "centre": {
    "latitude": 48.8566, "longitude": 2.3522,   // centre de recherche (exemple)
    "commune": "75056",                          // code INSEE (filtre géo API)
    "rayon_km": 20                               // rayon : 10, 20, ou toute autre valeur
  },
  "mots_cles": ["Directeur", "Gérant", "Président", "Auditeur", "Intégrateur"],
  "teletravail": true,                            // inclure télétravail/visio hors rayon
  "salaire": { "min_mensuel_brut": 3000, "min_annuel_brut": 36000 },
  "synchronisation": { "intervalle_minutes": 15 }
}
```

### Règles de filtrage appliquées

- **Postes — logique OU** : une offre correspond si son intitulé/description
  contient **au moins un** des mots-clés cochés dans le dashboard. Chaque mot-clé se sélectionne/désélectionne d'un clic (pastilles en haut de page).
- **Lieu** : filtre géolocalisation de l'API France Travail (commune INSEE +
  distance) autour du centre paramétrable ; la distance approximative affichée
  est calculée localement (haversine) depuis les coordonnées du centre.
- **Télétravail** : si l'option est cochée, une recherche nationale par
  mot-clé est ajoutée et seules les offres mentionnant explicitement
  télétravail/visio/full remote sont conservées, **même hors du rayon**.
- **Salaire — règle stricte** :
  - salaire affiché **et inférieur aux deux seuils** → offre **exclue** ;
  - salaire affiché conforme → badge vert « Salaire OK » ;
  - **aucun salaire affiché** (ou illisible) → catégorie **« À vérifier »**
    (badge orange), jamais mélangée aux offres salaire-ok, mais visible.

## 5. Utilisation quotidienne

1. `DEMARRER.bat` → le tableau de bord s'ouvre.
2. **Onglet « Offres »** : offres triées de la plus récente à la plus
   ancienne. Badge **NOUVEAU** vert clignotant + surbrillance pour les offres
   apparues depuis la dernière consultation.
3. **Rafraîchissement automatique** : synchronisation serveur toutes les
   15 minutes (compte à rebours et « dernière synchro » dans l'en-tête),
   sans recharger la page. Bouton « ⟳ Synchroniser » pour forcer.
4. **Clic sur une offre** → panneau latéral : description intégrale,
   référence, contact si fourni, lien direct, « copier le lien », « copier
   l'ID », et boutons de statut.
5. **Onglet « Suivi des candidatures »** : statut éditable d'un clic
   (Nouvelle → Sauvegardée → Postulée → Entretien → Refusée), notes libres
   par offre, filtres/compteurs par statut, case « masquer les refusées »,
   export **CSV/Excel** de la sélection.
6. **Notifications** : à l'arrivée de nouvelles offres correspondantes,
   notification navigateur + petit son. Interrupteur ON/OFF en permanence
   dans l'en-tête. La permission navigateur est demandée au premier lancement.
7. `ARRETER.bat` pour tout fermer proprement.

## 6. Limites API et fiabilité

- Les appels sont espacés et bornés (max 150 offres par recherche, plafond
  API 0-149). **Une seule synchronisation à la fois** (verrou interne).
- En cas de quota atteint, d'erreur d'authentification ou de panne réseau,
  un **message clair s'affiche dans une bannière rouge** du dashboard ; la
  prochaine synchronisation réessaie automatiquement.
- Déduplication **strictement définitive** : la clé primaire SQLite est
  l'ID France Travail ; une offre déjà vue ne peut jamais apparaître deux fois.
- Le serveur n'écoute que `127.0.0.1` : aucune exposition réseau.
- **En-têtes de sécurité** sur toutes les réponses : CSP stricte
  (`script-src 'self'`, aucun script/style externe), `nosniff`,
  `Referrer-Policy`, `Permissions-Policy`, pages non encadrables.
- Côté client : tous les contenus API sont échappés avant injection dans le
  DOM, et seules les URL `http(s)` sont acceptées comme liens cliquables.

## 7. Structure du projet

```
offre d'emploi/
├── DEMARRER.bat                  ← lanceur (installe + démarre + ouvre le navigateur)
├── ARRETER.bat                   ← arrêt propre du serveur
├── config.json                   ← critères (ignoré par git, modifiable à chaud)
├── config.example.json           ← modèle sans secrets (committable)
├── .env / .env.example           ← secrets API (ignoré par git)
├── requirements.txt
├── app/
│   ├── main.py                   ← serveur FastAPI + routes API
│   ├── config.py                 ← lecture/fusion config (.env > config.json)
│   ├── db.py                     ← SQLite : offres, statuts, notes, état
│   ├── auth.py                   ← cycle de vie automatique du token OAuth
│   ├── filtres.py                ← mots-clés OU, rayon, télétravail, salaires
│   ├── synchroniseur.py          ← thread de synchro périodique (15 min)
│   └── connecteurs/
│       ├── __init__.py           ← choix du connecteur actif
│       ├── francetravail.py      ← connecteur API officielle (implémenté)
│       └── demo.py               ← connecteur de démonstration
│       (ajouter APEC plus tard = un nouveau module fetch_offres() ici)
├── static/
│   ├── index.html / style.css / app.js   ← dashboard vanilla
├── tests/
│   ├── test_jobhub.py            ← logique métier (salaires, filtres, base, CSV, démo)
│   ├── test_api.py               ← routes API (base et config temporaires, sans serveur)
│   └── test_connecteurs.py       ← France Travail / OAuth / synchro (HTTP simulé)
└── jobhub.db                     ← base locale (ignorée par git)
```

## 8. Dépannage

| Symptôme | Solution |
|---|---|
| « Mode démo » affiché | `.env` non renseigné → suivre le guide, puis redémarrer |
| Bannière rouge « Authentification refusée » | client_id/secret faux, ou abonnement « API Offres d'emploi » inactif |
| Bannière rouge « Quota atteint » | trop de requêtes ; Patienter, JobHub réessaie seul à la prochaine synchro |
| Port 8000 occupé | changer `JOBHUB_PORT` dans `.env`, puis redémarrer |
| Le navigateur ne s'ouvre pas | ouvrir manuellement http://localhost:8000 |
| Pas de notifications | vérifier l'interrupteur 🔔, l'autorisation du navigateur, et le son du système |

## 9. Tests automatisés

La bibliothèque de tests n'utilise AUCUNE dépendance externe (unittest de la
bibliothèque standard ; les appels HTTP sont simulés, jamais réels) :

```bash
python -m unittest discover -s tests -v
```

Résultat attendu : `Ran 86 tests … OK`. Les tests utilisent des bases SQLite
et des configurations **temporaires** : ni `jobhub.db`, ni `config.json`,
ni `.env` réels ne sont modifiés.

Couverture : analyse et catégorisation des salaires (formats français),
mots-clés (féminins/pluriels/accents), détection télétravail, distances,
déduplication et suivi en base, injection de formules CSV, validation des
requêtes API (400/404), retry OAuth sur 401, quota 429, pannes réseau,
réservation d'une synchro à la fois, et connecteur de démonstration.