"""Évaluation du lecteur de rapports sur le rapport LVMH 2025 : 40 questions, réponses vérifiées à la main.

Les questions sont dans `assistant/questions_lvmh_2025.json` (type, question, réponse attendue, variantes
acceptées, section source). Deux mesures :

- la recherche seule (sans modèle) : un des passages retrouvés contient-il la réponse attendue ?
- la réponse complète (modèle lancé) : la réponse contient-elle la réponse attendue ou une variante ?

Lancement, depuis la racine du dépôt :
    python -m assistant.evaluation_lecteur --recherche   # sans modèle, instantané
    python -m assistant.evaluation_lecteur               # complet (Ollama lancé)

Une question « refus » est réussie si le lecteur répond « Information absente du rapport. »
(pour la recherche seule, elle n'est pas comptée : il n'y a rien à retrouver).
"""

import json
import sys
from collections import defaultdict
from pathlib import Path

from assistant.lecteur_rapport import ABSENT, charger_passages, rechercher, repondre

PASSAGES = Path("data/rapports/lvmh-2025.json")
QUESTIONS = Path(__file__).with_name("questions_lvmh_2025.json")


def charger_questions(chemin=QUESTIONS):
    return json.loads(Path(chemin).read_text(encoding="utf-8"))


def _acceptables(question):
    return [a.lower() for a in (question["attendu"], *question.get("variantes", []))]


def evaluer_recherche(passages=None, questions=None):
    """Recherche seule : le bon texte figure-t-il dans les passages retrouvés ?"""
    passages = passages if passages is not None else charger_passages(PASSAGES)
    lignes = []
    for q in questions if questions is not None else charger_questions():
        if q["type"] == "refus":
            continue
        extraits = rechercher(q["question"], passages)
        rang = next((r for r, p in enumerate(extraits, 1)
                     if any(a in p["texte"].lower() for a in _acceptables(q))), None)
        lignes.append({**q, "reussi": rang is not None, "rang": rang})
    return lignes


def evaluer(passages=None, questions=None):
    """Réponse complète : le lecteur répond-il juste (ou refuse-t-il quand il le faut) ?"""
    passages = passages if passages is not None else charger_passages(PASSAGES)
    lignes = []
    for q in questions if questions is not None else charger_questions():
        resultat = repondre(q["question"], passages)
        reponse = resultat["reponse"]
        reussi = any(a in reponse.lower() for a in _acceptables(q))
        lignes.append({**q, "reussi": reussi, "reponse": reponse, "sources": resultat["sources"]})
    return lignes


def resume_par_type(lignes):
    """{type: (réussies, total)} pour voir où le lecteur est faible."""
    comptes = defaultdict(lambda: [0, 0])
    for l in lignes:
        comptes[l["type"]][1] += 1
        comptes[l["type"]][0] += l["reussi"]
    return {t: tuple(c) for t, c in comptes.items()}


def main():
    recherche_seule = "--recherche" in sys.argv[1:]
    lignes = evaluer_recherche() if recherche_seule else evaluer()
    for l in lignes:
        statut = "OK " if l["reussi"] else "KO "
        detail = f"rang {l['rang']}" if recherche_seule and l["rang"] else l.get("reponse", "")[:200]
        print(f"{statut}[{l['type']}] {l['question']}\n    attendu : {l['attendu']}\n    {detail}")
    reussies = sum(1 for l in lignes if l["reussi"])
    print(f"\nRésultat : {reussies}/{len(lignes)} réussies")
    for t, (ok, total) in sorted(resume_par_type(lignes).items()):
        print(f"  {t} : {ok}/{total}")
    nom = "evaluation_recherche.json" if recherche_seule else "evaluation_lecteur.json"
    Path("data/rapports", nom).write_text(json.dumps(lignes, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
