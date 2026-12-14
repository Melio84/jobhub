# Guide pas à pas — Compte développeur France Travail (gratuit)

Objectif : obtenir un `client_id` et un `client_secret` pour que JobHub
récupère les **vraies offres** de l'API officielle France Travail
« Offres d'emploi v2 ». Comptez **10 à 15 minutes**.

> Sans cette étape, JobHub fonctionne en « MODE DÉMONSTRATION » avec des
> offres fictives. Le tableau de bord est identique dans les deux cas.

---

## Étape 1 — Créer un compte France Travail « professionnel »

1. Aller sur **https://developer.francetravail.io** (portail développeur
   officiel, distinct de votre compte candidat habituel).
2. Cliquer sur **« Inscription » / « Créer un compte »**.
3. Renseigner : email, mot de passe, coordonnées. Le compte est **gratuit**.
4. Confirmer votre email (pensez aux indésirables/spams).

> ℹ️ Si le portail vous oriente vers une demande d'accès par formulaire
> (changement de politique de distribution du service), remplir le formulaire
> en précisant un **usage personnel** : « agrégateur local personnel pour
> suivre des offres d'emploi autour de mon domicile ». L'accès à l'API
> « Offres d'emploi » est ouvert après validation.

## Étape 2 — Créer votre « application »

1. Une fois connecté, ouvrir la section **« Mes applications »**.
2. Cliquer sur **« Créer une application »**.
3. Renseigner :
   - **Nom** : `JobHub` (ou autre nom au choix) ;
   - **Description** : « Agrégateur local personnel d'offres d'emploi » ;
   - **URL de redirection** : `http://localhost:8000` (non utilisée par
     JobHub qui utilise le flux client_credentials, mais requise par le portail).
4. Valider. L'application affiche alors :
   - un **Client ID** (identifiant public de l'application) ;
   - un **Client Secret** (secret — à ne jamais partager ni committer).

## Étape 3 — Souscrire à l'API « Offres d'emploi »

1. Dans le portail, ouvrir le **catalogue des produits/API**.
2. Trouver **« Offres d'emploi » / « API Offres d'emploi v2 »**
   (recherche d'offres par mots-clés et géolocalisation).
3. Cliquer sur **« Souscrire » / « Ajouter à mon application »** et rattacher
   l'application créée à l'étape 2.
4. L'abonnement est gratuit ; la limite d'usage (10 appels/seconde, volumes
   quotidiens larges) est largement suffisante pour JobHub
   (une dizaine d'appels toutes les 15 minutes).

## Étape 4 — Renseigner les identifiants dans JobHub

1. Ouvrir le fichier **`.env`** dans le dossier du projet (s'il n'existe pas,
   copier `.env.example` et le renommer `.env`).
2. Remplacer les valeurs vides :

   ```
   FT_CLIENT_ID=collez_ici_votre_client_id
   FT_CLIENT_SECRET=collez_ici_votre_client_secret
   ```

3. Enregistrer le fichier.

> 🔒 Le fichier `.env` est **ignoré par git** : vos identifiants ne seront
> jamais publiés. Ne les mettez jamais dans `config.example.json` ni dans
> des captures d'écran.

## Étape 5 — Vérifier que JobHub utilise les vraies offres

1. Double-cliquer sur **`ARRETER.bat`** puis **`DEMARRER.bat`**.
2. Le bandeau **« ⚠ MODE DÉMO »** doit avoir disparu de l'en-tête.
3. La « dernière synchro » affiche l'heure courante et de vraies offres
   France Travail apparaissent dans la liste.

Le **token d'accès est géré automatiquement** : JobHub l'obtient, le
rafraîchit avant expiration et le régénère en cas de 401. Vous n'avez rien
à faire de plus.

---

## En cas de problème

| Message / symptôme | Cause probable | Solution |
|---|---|---|
| `Authentification refusée (HTTP 400) : invalid_client` | client_id/secret mal collés (espaces, retours à la ligne) | Recopier depuis le portail, sans guillemets |
| `HTTP 403` sur la recherche | l'application n'est pas abonnée à l'API Offres d'emploi | Refaire l'étape 3 |
| `Quota atteint (HTTP 429)` | limite d'appels momentanément dépassée | JobHub réessaie seul à la synchro suivante |
| Le portail demande une validation | politique d'accès restreint | Utiliser le formulaire de contact de francetravail.io en expliquant l'usage personnel |