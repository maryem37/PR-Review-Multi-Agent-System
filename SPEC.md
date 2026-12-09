# Spécification produit — ai_prev

> Statut : brouillon. Aucun code produit ne doit être implémenté avant approbation de cette spécification via Genesis.

## Problem

Les mainteneurs de dépôts GitHub ont besoin d’une revue de pull request rapide et structurée, couvrant sécurité, qualité, tests et documentation. Le MVP automatise cette revue tout en envoyant les résultats incertains ou critiques à une validation humaine.

## Users

- Utilisateur principal : mainteneur du dépôt de test qui veut obtenir une revue préliminaire de ses pull requests.
- Utilisateur secondaire : personne chargée de traiter la file d’approbation humaine.

## Functional requirements

- FR-1 : Recevoir les événements GitHub d’ouverture et de mise à jour d’une pull request par webhook.
- FR-2 : Vérifier la signature HMAC du webhook avant toute mise en file ; rejeter les signatures invalides.
- FR-3 : Dédupliquer les livraisons à l’aide d’une clé d’idempotence afin qu’une livraison répétée ne crée pas une seconde revue.
- FR-4 : Mettre les événements acceptés en file avec Redis et ARQ pour traitement asynchrone.
- FR-5 : Orchestrer en parallèle quatre agents LangGraph spécialisés en sécurité, qualité, tests et documentation.
- FR-6 : Agréger les résultats, fusionner les findings équivalents, dédupliquer et calculer une confiance globale.
- FR-7 : Produire pour chaque finding les champs agent_type, severity, category, file/line, confidence et rationale. severity doit être l’une des valeurs CRITICAL, MAJOR, MINOR ou INFO.
- FR-8 : Publier sur la pull request une revue GitHub avec des commentaires associés aux lignes concernées et un résumé global.
- FR-9 : Rechercher le contexte du code avec un RAG hybride vectoriel et full-text dans Tiger Cloud, sur Postgres avec pgvector ou pgvectorscale et TimescaleDB.
- FR-10 : Enregistrer dans agent_events (hypertable) les événements de traitement nécessaires aux traces, à l’audit et au suivi des coûts.
- FR-11 : Envoyer à la file d’approbation humaine toute revue dont la confiance globale est inférieure à 0,6 ou qui contient un finding CRITICAL. Le seuil de 0,6 est fixe et ne peut pas être modifié dans le dashboard.
- FR-12 : Fournir un dashboard Next.js minimal avec une file d’approbation et les actions approuver ou rejeter.
- FR-13 : Supprimer de l’index RAG les chunks de code 30 jours après leur dernier indexage ou réindexage réussi.

## Non-functional requirements

- NFR-1 : Le service doit vérifier HMAC et l’idempotence avant de déclencher tout traitement de revue.
- NFR-2 : Les secrets GitHub, la clé HMAC et les identifiants de base de données ne doivent jamais être exposés dans les findings ou les journaux applicatifs.
- NFR-3 : L’architecture du MVP doit utiliser FastAPI, Redis/ARQ, LangGraph, Next.js et Tiger Cloud, avec déploiement Railway.
- NFR-4 : Le coût total récurrent du MVP doit rester entre 0 et 10 USD par mois, en privilégiant le palier gratuit ou peu coûteux d’Upstash Redis et les crédits Tiger Cloud.
- NFR-5 : La file d’approbation humaine doit préserver le lien entre une revue, ses findings, la pull request source et les événements d’audit correspondants.
- NFR-6 : Les traces de `agent_events` doivent être conservées 30 jours, puis supprimées automatiquement.
- NFR-7 : Pour un diff pris en charge, la revue doit être publiée au plus tard 5 minutes après l’acceptation du webhook signé.
- NFR-8 : Chaque chunk de code indexé doit porter un horodatage de dernier indexage; les chunks âgés de plus de 30 jours depuis cet horodatage doivent être supprimés automatiquement.

## Constraints

- Périmètre MVP ; interface frontend très simple.
- Hébergement visé : Railway ; Redis visé : Upstash ; base de données visée : Tiger Cloud.
- Stack imposée : FastAPI, Redis/ARQ, LangGraph, Next.js, Postgres avec pgvector/pgvectorscale et TimescaleDB.
- Intégration via une GitHub App installée sur un seul dépôt de test pour le MVP.
- Langages prioritaires : Python et TypeScript. Limite de traitement : diff de pull request jusqu’à 2 000 lignes.
- Le workflow doit inclure une validation humaine si la confiance est faible ou si un finding est CRITICAL.

## Non-goals

- Support multi-tenant.
- Mise à l’échelle à 10 000 pull requests par minute.

## Acceptance criteria

- AC-1 : Un webhook GitHub valide et signé pour l’ouverture ou la mise à jour d’une PR de test déclenche une revue GitHub contenant un résumé et des commentaires par ligne sur cette PR.
- AC-2 : Un webhook avec une signature invalide est rejeté et ne déclenche aucun travail de revue.
- AC-3 : La rediffusion de la même livraison ne produit pas de revue en double.
- AC-4 : Une revue exécutée comprend des résultats des quatre spécialistes et un résultat agrégé avec findings dédupliqués et confiance globale.
- AC-5 : Chaque finding publié contient agent_type, severity, category, file/line, confidence et rationale.
- AC-6 : Les événements associés à la revue, à l’audit et aux coûts sont consultables dans agent_events.
- AC-7 : Une revue dont la confiance globale est strictement inférieure à 0,6, ainsi qu’une revue contenant un finding CRITICAL, apparaît dans la file d’approbation humaine.
- AC-8 : Depuis le dashboard, un utilisateur peut approuver ou rejeter un élément de la file, et l’action est reliée à la revue et à ses événements d’audit.
- AC-9 : Une PR de test avec un diff de 2 000 lignes ou moins en Python ou TypeScript peut être traitée ; les diffs supérieurs à 2 000 lignes sont refusés proprement sans démarrer une revue partielle.
- AC-10 : Les traces de plus de 30 jours sont supprimées automatiquement.
- AC-11 : En environnement de test, une revue pour un diff pris en charge est publiée dans les 5 minutes suivant l’acceptation du webhook signé.
- AC-12 : Chaque finding publié utilise exactement l’une des sévérités CRITICAL, MAJOR, MINOR ou INFO.
- AC-13 : Un test de rétention prouve qu’un chunk indexé est supprimé après 30 jours sans réindexage et qu’un chunk réindexé reste disponible 30 jours après son dernier indexage.

## Risks

- Les permissions GitHub nécessaires à la lecture du diff et à la publication peuvent être trop larges ; demander uniquement les permissions nécessaires au MVP.
- Les sorties des agents peuvent contenir des findings inexacts ou des références de ligne invalides ; exiger une validation humaine pour les cas critiques et incertains.
- Les crédits gratuits et les paliers fournisseurs peuvent changer ou ne pas couvrir l’usage ; surveiller les coûts pour rester dans le budget mensuel de 10 USD.
- La compatibilité et la disponibilité des extensions Postgres demandées sur le palier Tiger Cloud choisi doivent être vérifiées avant l’implémentation.
- La conservation des diffs, du contexte RAG et des résultats peut exposer du code privé ; définir les durées de conservation distinctes des chunks et des traces.

## Open questions

- Définir les règles de suppression des diffs et résultats de revue, distinctes des chunks conservés jusqu’à 30 jours après réindexage et des traces conservées 30 jours.
- Confirmer les catégories et règles de localisation file/line acceptées par l’API.


