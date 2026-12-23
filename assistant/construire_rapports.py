"""Construit le corpus du lecteur de rapports : un fichier de passages par société, plus un index.

Pour chaque société, le dernier rapport annuel ESEF déposé à l'AMF est téléchargé, son texte est extrait
(sections et passages d'environ 220 mots) et sauvegardé dans `data/rapports/<slug>-<année>.json`.
L'index `data/rapports/index.json` liste les sociétés disponibles pour le lecteur.

Lancement, depuis la racine du dépôt (réseau nécessaire) :
    python -m assistant.construire_rapports hermes loreal totalenergies
    python -m assistant.construire_rapports --tout
    python -m assistant.construire_rapports --tout --tableaux   # lignes de tableaux entières (option)
"""

import json
import re
import sys
from pathlib import Path

from assistant.lecteur_rapport import decouper, extraire_sections
from ingestion.esef_connector import EsefError, rapport_xhtml, telecharger, trouver_depots_annuels

DOSSIER = Path("data/rapports")

# slug, nom, ISIN (les mêmes que run_esef.py), alias reconnus dans une question
SOCIETES = {
    "lvmh": ("LVMH", "FR0000121014", ["lvmh", "louis vuitton moet hennessy"]),
    "hermes": ("Hermès", "FR0000052292", ["hermes"]),
    "loreal": ("L'Oréal", "FR0000120321", ["loreal", "l oreal"]),
    "totalenergies": ("TotalEnergies", "FR0000120271", ["totalenergies", "total energies"]),
    "kering": ("Kering", "FR0000121485", ["kering"]),
    "danone": ("Danone", "FR0000120644", ["danone"]),
}


def _annee_du_depot(depot):
    """Année de l'exercice : le dépôt de février-avril N+1 porte l'exercice N."""
    date = depot.get("date_depot") or ""
    annee = int(date[:4]) if date[:4].isdigit() else 0
    mois = int(date[5:7]) if date[5:7].isdigit() else 12
    return annee - 1 if mois <= 7 else annee


def construire(slug, dossier=DOSSIER, tableaux=False):
    """Télécharge le dernier rapport de la société et enregistre ses passages. Renvoie l'entrée d'index."""
    nom, isin, alias = SOCIETES[slug]
    depots = trouver_depots_annuels(isin)
    if not depots:
        raise EsefError(f"aucun rapport annuel trouvé pour {nom}")
    depot = depots[0]
    annee = _annee_du_depot(depot)
    xhtml = rapport_xhtml(telecharger(depot["url"]))
    passages = decouper(extraire_sections(xhtml, tableaux=tableaux))
    dossier.mkdir(parents=True, exist_ok=True)
    fichier = f"{slug}-{annee}.json"
    (dossier / fichier).write_text(json.dumps(passages, ensure_ascii=False), encoding="utf-8")
    return {"slug": slug, "nom": nom, "isin": isin, "alias": alias, "annee": annee, "fichier": fichier,
            "passages": len(passages), "mots": sum(len(p["texte"].split()) for p in passages),
            "depot": depot["url"].rsplit("/", 1)[-1]}


def mettre_a_jour_index(entrees, dossier=DOSSIER):
    chemin = dossier / "index.json"
    index = json.loads(chemin.read_text(encoding="utf-8")) if chemin.exists() else {}
    for e in entrees:
        index[e["slug"]] = e
    chemin.write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    return index


def main(arguments=None):
    arguments = sys.argv[1:] if arguments is None else arguments
    slugs = list(SOCIETES) if "--tout" in arguments else [a for a in arguments if not a.startswith("--")]
    inconnus = [s for s in slugs if s not in SOCIETES]
    if not slugs or inconnus:
        print(f"Usage : python -m assistant.construire_rapports {' '.join(SOCIETES)} | --tout")
        return 1
    entrees = []
    for slug in slugs:
        try:
            entree = construire(slug, tableaux="--tableaux" in arguments)
        except EsefError as erreur:
            print(f"ÉCHEC {slug} : {erreur}")
            continue
        entrees.append(entree)
        print(f"OK {entree['nom']} {entree['annee']} : {entree['passages']} passages, {entree['mots']} mots")
    if entrees:
        mettre_a_jour_index(entrees)
    return 0 if len(entrees) == len(slugs) else 1


if __name__ == "__main__":
    sys.exit(main())
