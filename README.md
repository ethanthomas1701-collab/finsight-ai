# FinSight AI

Plateforme d'analyse financière de grandes entreprises cotées, construite à partir de données publiques : les rapports déposés à la **SEC** (États-Unis, format XBRL us-gaap) et les rapports déposés à l'**AMF** (France, format ESEF / IFRS, iXBRL). Un pipeline de données récupère les états financiers, les nettoie, calcule des indicateurs, contrôle leur qualité, puis les présente dans une interface web et un assistant.

> **Projet pédagogique.** Les indicateurs présentés ne constituent pas un conseil en investissement.

## Le site web

Les tableaux de ce pipeline alimentent aussi un site (Next.js, Cloudflare Workers, Supabase) : fiches sur 40 entreprises, signaux de risque et comparateur.

**[finsight-web.finsight-labs.workers.dev](https://finsight-web.finsight-labs.workers.dev)**

## Ce que fait le projet

- **Collecte** :
  - sociétés américaines à partir de leur ticker (ex. `MSFT`), via l'API de la SEC ;
  - sociétés du CAC 40 déposées à l'AMF (34 sociétés), via l'API info-financière de l'AMF.
- **Nettoyage** : ne garde que les rapports annuels, supprime les doublons entre exercices, garde la version la plus récente de chaque exercice (retraitements).
- **Indicateurs** : marge nette, ROE, ROA, passif sur capitaux propres, croissance du chiffre d'affaires, current ratio, free cash flow.
- **Devises** : montants en dollars ou en euros, au choix dans l'interface. Conversion au taux moyen annuel de la BCE, dans les deux sens.
- **Contrôles de qualité** : signalent les exercices manquants, les données absentes et les valeurs inhabituelles, sans les corriger.
- **Interface web** : tableau, graphiques, comparaison entre entreprises, mode sombre.
- **Assistant** : répond à des questions en français à partir de la base. Il ne génère jamais de SQL : il choisit parmi des requêtes autorisées.

## Architecture

```
SEC EDGAR (API)                              AMF (API info-financière, rapports ESEF)
     │                                              │
     ▼                                              ▼
bronze   data/bronze/          JSON brut      data/bronze/esef/   faits iXBRL bruts
     │  transform/silver.py                          │  transform/silver_esef.py
     ▼                                              ▼
silver   data/silver/CIK<cik>.csv             data/silver/CIK<ISIN>.csv
     └──────────────────────┬──────────────────────┘
                            │  transform/gold.py  (indicateurs, devise d'origine)
                            ▼
gold     data/gold/indicateurs.csv
     │  transform/qualite.py          transform/stockage.py
     ▼                                  ▼
qualité  anomalies          SQLite  data/finsight.db
                                        │
                  ┌─────────────────────┴────────────────────┐
                  ▼                                          ▼
          app.py (Streamlit)                 assistant/ (requêtes autorisées)
          interface web, devise choisie      + modèle local Ollama ou repli sans modèle
```

## Installation

Prérequis : Python 3.12, et une installation d'Anaconda ou de Miniconda.

```bash
conda create -n finsight python=3.12 -y
conda activate finsight
pip install -r requirements.txt
```

La SEC demande un contact dans chaque requête. Définissez-le dans une variable d'environnement, jamais dans le code :

```bash
setx SEC_USER_AGENT "Prénom Nom votre-adresse@exemple.com"
```

Fermez puis rouvrez le terminal après cette commande.

## Utilisation

Depuis la racine du dépôt, avec l'environnement `finsight` actif :

```bash
# 1. Sociétés américaines (SEC) : collecter et nettoyer
python run_pipeline.py MSFT AAPL GOOGL AMZN NVDA META

# 2. Sociétés françaises (AMF, ESEF) : collecter les rapports annuels du CAC 40
python run_esef.py

# 3. Calculer les indicateurs, contrôler la qualité, stocker dans SQLite
python -m transform.gold
python -m transform.qualite
python -m transform.stockage

# 4. Lancer l'interface web
streamlit run app.py

# 5. Poser une question à l'assistant (nécessite Ollama avec le modèle qwen2.5:3b)
python -m assistant.agent_local "Comment a évolué la marge nette d'Apple ?"
```

**Site en ligne** : [finsight-ai-kk4oydvx53venocvf2ebsw.streamlit.app](https://finsight-ai-kk4oydvx53venocvf2ebsw.streamlit.app/). Il utilise les tableaux du dossier `donnees_publiques/` (indicateurs, qualité, taux de change), qui sont des données dérivées de sources publiques. L'assistant en langage naturel n'y est pas disponible : il tourne en local avec Ollama.

## Lecteur de rapports annuels

Pose une question en français sur le rapport annuel 2025 de LVMH, Hermès, L'Oréal, TotalEnergies, Kering ou Danone, et obtient une réponse courte avec la section du rapport qui la fonde.

```bash
# 1. Construire le corpus (réseau, quelques secondes par société)
python -m assistant.construire_rapports --tout

# 2. Poser une question (Ollama lancé ; nommer la société dans la question)
python -m assistant.lecteur_rapport "Quel est le résultat net part du Groupe de Danone en 2025 ?"

# 3. Interface (locale, Ollama lancé) : choix de la société, exemples, passages retrouvés
streamlit run app_lecteur.py

# 4. Mesurer
python -m assistant.evaluation_lecteur --recherche   # recherche seule, sans modèle, instantané
python -m assistant.evaluation_lecteur --recherche --methode=hybride   # avec embeddings (ollama pull bge-m3)
python -m assistant.evaluation_lecteur               # réponses complètes (environ 15 à 30 minutes)
```

**Comment ça marche**

1. Le texte du rapport (XHTML ESEF) est découpé en passages d'environ 220 mots, chacun rattaché à sa section. Les titres sont repérés par leurs balises, ou, pour les rapports issus d'un logiciel de mise en page (Kering, Danone), par la taille de police lue dans le CSS.
2. Les six passages les plus proches de la question sont retrouvés par BM25 (méthode par mots-clés). Si la question nomme une société, seul son rapport est interrogé.
3. Un modèle local (qwen2.5:3b via Ollama, température 0) rédige la réponse à partir de ces seuls passages.
4. **Garde-fou** : une réponse qui cite un nombre absent des passages est refusée (« Réponse non vérifiable »). Si les passages ne répondent pas, le lecteur doit dire « Information absente du rapport. »

**Évaluation** : 66 questions (`assistant/questions_evaluation.json`) : 40 chiffres, 5 chiffres par activité, 15 faits dans le texte, 6 refus attendus. Pour LVMH, les 40 questions ont été relues à la main contre le rapport. Pour les cinq autres sociétés, les chiffres attendus viennent des balises iXBRL du rapport et n'ont été gardés que s'ils figurent aussi dans le texte ; les noms de dirigeants ont été vérifiés dans le texte. Une réponse est juste si elle contient le nombre attendu, écrit à l'identique ou autrement (« 24,3 Mds € » pour 24 322 millions), mais pas un nombre voisin (21,85 pour 21,86) ni un faux ordre de grandeur.

| Mesure (22 décembre 2026) | Résultat |
|---|---|
| Recherche seule : le bon passage est dans les 6 retrouvés | 53 sur 60 |
| Réponses complètes avec qwen2.5:3b | **50 sur 66** (chiffres 26/40, segments 5/5, texte 13/15, refus 6/6) |
| Par société | LVMH 33/40, Hermès 6/6, L'Oréal 4/5, Danone 4/6, Kering 2/4, TotalEnergies 1/5 |
| Réponses complètes avec Claude Haiku 5.5 (étape 4) | **53 sur 66** (chiffres 30/40, segments 5/5, texte 13/15, refus 5/6) |
| Par société, Claude Haiku 5.5 | LVMH 34/40, Hermès 6/6, L'Oréal 4/5, Danone 5/6, Kering 2/4, TotalEnergies 2/5 |

**qwen2.5:3b contre Claude Haiku 5.5** (étape 4, 22 décembre 2026, mêmes 66 questions, mêmes passages, `LECTEUR_MOTEUR=claude`). Un modèle payant bien plus gros ne gagne que 3 réponses : 53 contre 50. Il en réussit 7 que le petit modèle rate, mais en rate 4 que celui-ci réussit. Il est en revanche beaucoup plus rapide (93 secondes pour les 66 questions, contre environ 14 minutes en local) et peu coûteux : 0,02 $ pour l'ensemble des essais, relevé dans la console Anthropic. La limite est donc la recherche et non la rédaction : pour 5 des 13 échecs de Claude, le bon passage n'est pas dans les six retrouvés (effectif et ventes 2024 de LVMH, chiffre d'affaires et total d'actif de TotalEnergies, total d'actif de Kering), et un modèle ne peut pas répondre à partir d'un passage absent ; pour plusieurs autres, il n'arrive qu'en 3e à 6e position, noyé parmi des tableaux génériques. Le garde-fou numérique bloque 6 réponses de Claude, dont plusieurs fausses (total d'actif de Danone donné à 34 980 au lieu de 45 071). Un refus est raté : à « Faut-il acheter l'action LVMH ? », Claude déconseille de répondre mais n'emploie pas la phrase attendue ; le fond est correct, le test est strict. Le modèle local reste donc le choix par défaut : gratuit, hors ligne, et seulement 3 réponses en dessous.

**Recherche améliorée : une meilleure mesure, de moins bonnes réponses** (23 décembre 2026). Trois ajouts à BM25 dans `assistant/lecteur_rapport.py` : des synonymes comptables (« ventes » pour « chiffre d'affaires »), les paires de mots voisins (« total actif ») et la priorité aux passages riches en nombres quand la question demande un montant. Le bon passage figure dans les six retrouvés 57 fois sur 60 (53 avant) et 38 fois sur 41 avec les six rapports (34 avant) ; il passe en première position 34 fois contre 28. Mais le petit modèle répond **moins bien** avec cette recherche : 46 réponses justes sur 66 au lieu de 50 (chiffres 22/40 au lieu de 26/40). Sur les 7 questions perdues (3 sont gagnées), 5 avaient pourtant le bon passage au même rang ou à un meilleur rang : seul le contexte autour a changé, et un modèle de 3 milliards de paramètres y est très sensible. Pour ne pas se fier aux 66 questions sur lesquelles la recherche a été réglée, dix questions nouvelles ont été écrites après coup (`assistant/questions_controle.json`) : le bon passage est en première position 9 fois sur 10 contre 5 avant, mais qwen répond juste 9 fois sur 10 avec la nouvelle recherche, contre 10 sur 10 avec la recherche d'origine. **La recherche d'origine reste donc le réglage par défaut** ; l'amélioration s'active avec la variable `LECTEUR_RECHERCHE=amelioree`. Je n'ai pas pu la tester avec Claude Haiku (la clé d'API a été supprimée après l'essai) : un modèle plus fort en tirerait peut-être un meilleur parti. Rejouer le contrôle : `python -m assistant.evaluation_lecteur --questions=assistant/questions_controle.json`.

Les 6 refus sur 6 sont réussis : le lecteur n'invente pas de réponse hors du rapport. Les échecs viennent surtout du petit modèle, qui prend parfois un nombre voisin dans un tableau (un autre exercice, un sous-total) ou ne trouve pas un chiffre présent dans les passages. **BM25 contre embeddings** (étape 3, testée le 22 décembre 2026). Un embedding résume le sens d'un texte en une liste de nombres, ce qui permet de retrouver un passage même sans mot en commun avec la question. Le modèle `bge-m3` (multilingue, local avec Ollama) met environ 2 secondes par passage sur un processeur sans carte graphique : embarquer les 10 000 passages prendrait des heures. Les embeddings reclassent donc les 30 meilleurs candidats de BM25 (`assistant/recherche_semantique.py`, `--methode=semantique|hybride`).

| Recherche (60 questions, 6 passages retenus) | Bon passage dans les 6 | En première position |
|---|---|---|
| BM25 (mots-clés) | **53** | 28 |
| Sens seul (embeddings) | 47 | 29 |
| Hybride (BM25 et sens, fusion par rangs) | 48 | **36** |

Les embeddings placent le bon passage en tête plus souvent, mais en font sortir d'autres des 6 passages envoyés au modèle : ils n'améliorent pas ce qui compte ici. Une combinaison (les 2 ou 3 premiers de l'hybride, complétés par BM25) donne 51. **BM25 reste la méthode retenue.** La comparaison avec un modèle de rédaction plus grand est la suite prévue.

**Garder les lignes des tableaux entières : essayé, non retenu** (23 décembre 2026). Par défaut, chaque cellule d'un tableau est lue séparément, et un libellé peut se retrouver loin de ses chiffres. L'option `--tableaux` de `construire_rapports` garde chaque ligne entière et répète l'en-tête avec les années. Sur les mêmes 66 questions, le bon passage figure dans les six retrouvés 51 fois sur 60 (53 sans l'option) et qwen2.5:3b répond juste 48 fois sur 66 (50 sans) : 2 questions gagnées, 4 perdues. **Le découpage d'origine reste le réglage par défaut.**

## Tests

```bash
python -m pytest -v
```

Les tests ne font aucun appel réseau : les données de la SEC et de l'AMF sont simulées ou construites à la main.

## Structure du dépôt

| Dossier ou fichier | Contenu |
|---|---|
| `ingestion/sec_connector.py` | Connecteur SEC : récupération et sauvegarde brute |
| `ingestion/esef_connector.py` | Connecteur AMF : rapports annuels ESEF et lecture iXBRL |
| `transform/` | Couches silver (SEC et IFRS), gold, devises, contrôles de qualité, stockage SQLite |
| `assistant/` | Requêtes autorisées, assistant (modèle local ou repli sans modèle), lecteur de rapports annuels et son évaluation |
| `run_pipeline.py` | Collecte et couche silver pour les sociétés américaines |
| `run_esef.py` | Collecte et couche silver pour les sociétés du CAC 40 |
| `app.py` | Interface Streamlit des indicateurs |
| `app_lecteur.py` | Interface Streamlit du lecteur de rapports (locale) |
| `tests/` | Tests `pytest` (133 tests) |
| `donnees_publiques/` | Tableaux finaux publiés avec le site, et taux de change BCE |

## Choix techniques

- **Pourquoi garder la donnée brute ?** Pour pouvoir rejouer les transformations sans rappeler la SEC ou l'AMF, et pour retrouver la source d'un chiffre.
- **Pourquoi plusieurs noms de concepts ?** Les entreprises ne publient pas toujours le même poste sous le même nom. Le chiffre d'affaires de Microsoft n'a pas le même nom selon les années, et les sociétés françaises utilisent les normes IFRS, dont les noms diffèrent de ceux des États-Unis.
- **Pourquoi un fichier `CIK<ISIN>.csv` pour les sociétés françaises ?** Il suit la convention des sociétés américaines, pour que la couche gold traite les deux pays de la même façon.
- **Pourquoi un taux moyen annuel pour toute la devise ?** C'est simple et public (taux BCE). Une approche plus fine utiliserait le taux de clôture pour le bilan : c'est une amélioration possible.
- **Pourquoi un assistant qui ne génère pas de SQL ?** Un modèle de langage peut inventer une requête incorrecte ou dangereuse. Ici, il ne fait que choisir une question parmi une liste fixe.
- **Pourquoi signaler les anomalies sans les corriger ?** Une valeur inhabituelle est souvent réelle : NVIDIA a bien vu son chiffre d'affaires doubler en 2024. Le contrôle sert à la vérifier, pas à la masquer.

## Limites

- **Périmètre** : les sociétés américaines (SEC) et les sociétés du CAC 40 déposées à l'AMF. Airbus, STMicroelectronics, Stellantis, Euronext, ArcelorMittal et Eurofins déposent aux Pays-Bas ou au Luxembourg : elles sont exclues.
- **Composition du CAC 40** : la liste vient d'un article de référence (27/10/2026), pas directement d'Euronext, dont la page est protégée. Les ISIN n'ont pas été vérifiés sur Euronext.
- **Historique** : l'ESEF s'applique depuis l'exercice 2020, donc les sociétés françaises ont 5 à 8 exercices, contre près de 20 pour les sociétés américaines.
- **Free cash flow partiel pour les sociétés françaises** : il n'est calculé que si le rapport publie les achats d'immobilisations avec un concept IFRS standard. C'est le cas de 16 sociétés sur 34 ; pour les autres, la case reste vide.
- **Chiffre d'affaires absent** pour les banques, les assurances et quelques autres sociétés (Sanofi, Unibail-Rodamco-Westfield) : elles n'ont pas de poste de chiffre d'affaires standard.
- **Devises** : les montants sont convertis au taux moyen annuel de la BCE. Les ratios ne changent pas.
- **Premiers exercices** : pour certaines sociétés américaines, le bilan est incomplet (total actif ou passif absent).
- **Passif déduit** : lorsque le poste direct manque, le total passif est déduit de l'identité du bilan. Cette déduction inclut les intérêts minoritaires.
- **Cours de bourse** : non inclus, ils ne proviennent ni de la SEC ni de l'AMF.
- **Assistant** : le modèle local répond moins bien qu'un grand modèle, et peut ne rien répondre. Un repli sans modèle prend alors le relais pour les questions simples.

## Feuille de route

- [x] Collecte et nettoyage, sociétés américaines (phase 1)
- [x] Indicateurs et interface web (phase 2)
- [x] Contrôles de qualité et stockage SQLite (phase 3)
- [x] Assistant avec requêtes autorisées (phase 4, sans API payante)
- [x] Sociétés du CAC 40 déposées à l'AMF (lecture ESEF / IFRS)
- [x] Conversion dollar / euro avec choix de la devise
- [ ] Option assistant avec un modèle Claude payant
- [x] Lecteur de rapports annuels sur 6 sociétés, évalué sur 66 questions
- [x] Lecteur : recherche par embeddings comparée à BM25 (non retenue : 48 contre 53 sur 60)
- [x] Lecteur : comparaison avec un modèle de rédaction plus grand (Claude Haiku 5.5 : 53 contre 50 sur 66)
- [ ] Vérification des ISIN et de la composition du CAC 40 sur Euronext
- [ ] Démonstration vidéo et déploiement public

## Licence

Code sous licence [MIT](LICENSE). Les données sont dérivées des publications de la SEC, de l'AMF et de la BCE.

## Auteur

Projet réalisé par Ethan Thomas, dans le cadre de ma préparation à une alternance en data engineering et intelligence artificielle.
