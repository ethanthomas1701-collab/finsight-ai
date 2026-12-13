"""Couche silver pour les sociétés françaises (ESEF / IFRS).

Même schéma que transform/silver.py, pour que transform/gold.py calcule les indicateurs
sans changement. Correspondance IFRS -> colonnes silver, avec les écarts assumés :

- chiffre_affaires       : Revenue
- resultat_net           : ProfitLossAttributableToOwnersOfParent (part du groupe, comme NetIncomeLoss)
- total_actif            : Assets
- total_passif           : EquityAndLiabilities - Equity (IFRS ne publie pas de total « passif »)
- actif_courant          : CurrentAssets
- passif_courant         : CurrentLiabilities
- flux_operationnel      : CashFlowsFromUsedInOperatingActivities
- investissements        : achats d'immobilisations (capex), lus seulement avec les concepts IFRS standard :
                           le total corporel + incorporel s'il existe, sinon l'achat d'immobilisations
                           corporelles plus, s'il est publié, celui d'incorporelles. Sans achat
                           d'immobilisations corporelles lisible, la colonne reste vide : le flux
                           d'investissement total mélange acquisitions et placements, il n'est jamais
                           utilisé, et un free cash flow calculé sans capex serait faussement bon.
"""

import logging
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)

SILVER_DIR = Path("data/silver")
COLONNES = ["cik", "entreprise", "annee", "date_fin", "chiffre_affaires", "resultat_net",
            "total_actif", "total_passif", "actif_courant", "passif_courant",
            "flux_operationnel", "investissements", "devise"]
DEVISE = "EUR"  # les rapports ESEF sont publiés en euros
# Concepts IFRS à lire pour chaque colonne ; (concepts, est_un_flux)
CORRESPONDANCE = {
    # Par ordre de priorité : Revenue (total), sinon le revenu des contrats clients (IFRS 15).
    "chiffre_affaires": (["Revenue", "RevenueFromContractsWithCustomers"], True),
    "resultat_net": (["ProfitLossAttributableToOwnersOfParent"], True),
    "total_actif": (["Assets"], False),
    "actif_courant": (["CurrentAssets"], False),
    "passif_courant": (["CurrentLiabilities"], False),
    "flux_operationnel": (["CashFlowsFromUsedInOperatingActivities"], True),
}
CAPEX_TOTAL = (
    "PurchaseOfPropertyPlantAndEquipmentIntangibleAssetsOtherThanGoodwillInvestmentPropertyAndOtherNoncurrentAssets"
)
CAPEX_CORPOREL = "PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"
CAPEX_INCORPOREL = "PurchaseOfIntangibleAssetsClassifiedAsInvestingActivities"


def _serie(faits, concepts, est_un_flux):
    """Valeur par date de fin. Si plusieurs concepts sont donnés, le premier disponible l'emporte."""
    resultat = None
    for concept in concepts:
        serie = _serie_unique(faits, concept, est_un_flux)
        resultat = serie if resultat is None else resultat.combine_first(serie)
    return resultat if resultat is not None else pd.Series(dtype="float64")


def _serie_unique(faits, concept, est_un_flux):
    """Valeur par date de fin, pour un concept IFRS. Les flux doivent couvrir un exercice complet."""
    lignes = faits[faits["concept"] == concept].copy()
    if est_un_flux:
        duree = (pd.to_datetime(lignes["fin"]) - pd.to_datetime(lignes["debut"])).dt.days
        lignes = lignes[duree.between(350, 380)]
    else:
        lignes = lignes[lignes["debut"].isna()]
    if lignes.empty:
        return pd.Series(dtype="float64")
    return lignes.drop_duplicates(subset=["fin"], keep="first").set_index("fin")["valeur"].astype("float64")


def _capex(faits):
    """Achats d'immobilisations par date de fin, en valeur positive (argent sorti). Vide si non lisible.

    Le total corporel + incorporel l'emporte (pas de double compte) ; sinon le corporel, auquel on ajoute
    l'incorporel s'il est publié. L'incorporel seul ne suffit pas : le résultat serait incomplet.
    """
    total = _serie(faits, [CAPEX_TOTAL], True).abs()
    corporel = _serie(faits, [CAPEX_CORPOREL], True).abs()
    incorporel = _serie(faits, [CAPEX_INCORPOREL], True).abs()
    somme = corporel.add(incorporel, fill_value=0).reindex(corporel.index)
    return total.combine_first(somme)


def construire_silver_esef(faits, isin, nom):
    """Transforme les faits iXBRL d'une société en tableau annuel au schéma silver."""
    sorties = {}
    for colonne, (concepts, est_un_flux) in CORRESPONDANCE.items():
        sorties[colonne] = _serie(faits, concepts, est_un_flux)

    # Total passif déduit de l'identité du bilan, aligné sur la date de fin.
    passif_et_capitaux = _serie(faits, ["EquityAndLiabilities"], False)
    capitaux = _serie(faits, ["Equity"], False)
    sorties["total_passif"] = passif_et_capitaux - capitaux
    sorties["investissements"] = _capex(faits)

    tableau = pd.DataFrame(sorties)
    tableau = tableau.dropna(subset=["chiffre_affaires", "resultat_net"], how="all")
    tableau = tableau.reset_index().rename(columns={"index": "date_fin", "fin": "date_fin"})
    tableau["date_fin"] = pd.to_datetime(tableau["date_fin"]).dt.date.astype(str)
    tableau["annee"] = pd.to_datetime(tableau["date_fin"]).dt.year
    tableau["devise"] = DEVISE
    tableau.insert(0, "entreprise", nom)
    tableau.insert(0, "cik", isin)
    return tableau[COLONNES].sort_values("annee").reset_index(drop=True)


def sauvegarder_silver_esef(tableau, isin, dossier=SILVER_DIR):
    """Écrit data/silver/CIK<ISIN>.csv (le préfixe CIK permet à transform.gold de le lire)."""
    dossier = Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    chemin = dossier / f"CIK{isin}.csv"
    tableau.to_csv(chemin, index=False)
    logger.info("%d exercices -> %s", len(tableau), chemin)
    return chemin
