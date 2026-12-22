"""Évaluation du lecteur de rapports : 66 questions sur 6 rapports annuels 2025, réponses vérifiées.

Les questions sont dans `assistant/questions_evaluation.json` (type, question, réponse attendue, variantes
acceptées, rapport). Les rapports sont construits par `python -m assistant.construire_rapports --tout`.

Deux portées :
- `rapport` (défaut) : le lecteur ne reçoit que le rapport visé, comme si l'utilisateur l'avait choisi ;
- `corpus` : le lecteur reçoit les six rapports et doit reconnaître la société nommée dans la question
  (seules les questions qui nomment leur société sont posées).

Deux mesures :
- la recherche seule (sans modèle) : un des passages retrouvés contient-il la réponse attendue ?
- la réponse complète (modèle lancé) : la réponse contient-elle la réponse attendue ou une variante ?

Lancement, depuis la racine du dépôt :
    python -m assistant.evaluation_lecteur --recherche            # sans modèle, instantané
    python -m assistant.evaluation_lecteur --recherche --corpus   # idem, sur les six rapports à la fois
    python -m assistant.evaluation_lecteur --recherche --methode=hybride   # bm25 | semantique | hybride (Ollama + bge-m3)
    python -m assistant.evaluation_lecteur                        # complet (Ollama lancé)
    python -m assistant.evaluation_lecteur --reprendre            # reprend après une coupure
    python -m assistant.evaluation_lecteur --recherche --questions=assistant/questions_controle.json   # jeu de contrôle

Une question « refus » est réussie si le lecteur répond « Information absente du rapport. »
(pour la recherche seule, elle n'est pas comptée : il n'y a rien à retrouver).
"""

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

from assistant.lecteur_rapport import charger_corpus, charger_passages, rechercher, repondre, restreindre, societes_citees

QUESTIONS = Path(__file__).with_name("questions_evaluation.json")
DOSSIER = Path("data/rapports")
RAPPORT_PAR_DEFAUT = "lvmh"


def charger_questions(chemin=QUESTIONS):
    return json.loads(Path(chemin).read_text(encoding="utf-8"))


def charger_corpus_evaluation():
    """Tous les rapports de l'index ; à défaut, le seul rapport LVMH (sans marque de société)."""
    if (DOSSIER / "index.json").exists():
        return charger_corpus(DOSSIER)
    return charger_passages(DOSSIER / "lvmh-2025.json")


def _acceptables(question):
    return [a.lower() for a in (question["attendu"], *question.get("variantes", []))]


_RE_NOMBRE_REPONSE = re.compile(
    r"(\d{1,3}(?:\s\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?)\s*(milliards?|mds?\b|md\b)?", re.I)


def _valeur(texte):
    """(valeur, nombre de décimales) d'un nombre écrit à la française, ou None."""
    brut = re.sub(r"\s", "", texte).replace(",", ".")
    try:
        return float(brut), len(brut.split(".")[1]) if "." in brut else 0
    except ValueError:
        return None


def nombre_present(reponse, attendu):
    """Vrai si la réponse contient le nombre attendu, à la forme près.

    Accepte « 24,3 Mds € » ou « 24,3 milliards » pour « 24 322 » (millions), et « 35 003,8 » pour « 35 004 »,
    mais pas un chiffre voisin (21,85 pour 21,86) ni un faux ordre de grandeur (« 68,949 millions » pour 68 949).
    """
    cible = _valeur(attendu) if re.fullmatch(r"\d[\d\s]*(?:,\d+)?", attendu.strip()) else None
    if cible is None:
        return False
    attendu_val, attendu_dec = cible
    demi_attendu = 0.5 * 10 ** (-attendu_dec)
    for texte, unite in _RE_NOMBRE_REPONSE.findall(reponse):
        v = _valeur(texte)
        if v is None:
            continue
        valeur, decimales = v
        demi = 0.5 * 10 ** (-decimales)
        if unite:  # milliards : la valeur attendue est en millions
            valeur, demi = valeur * 1000, demi * 1000
        if abs(valeur - attendu_val) <= max(demi, demi_attendu):
            return True
    return False


def reponse_exacte(reponse, q):
    """Le texte attendu (ou une variante) figure tel quel dans la réponse."""
    return any(a in reponse.lower() for a in _acceptables(q))


def reponse_correcte(reponse, q):
    """Exacte, ou le même nombre écrit autrement (voir `nombre_present`)."""
    return reponse_exacte(reponse, q) or (q["type"] != "refus" and nombre_present(reponse, q["attendu"]))


def _multi(corpus):
    return any("societe" in p for p in corpus)


def _passages_pour(q, corpus, portee):
    if not _multi(corpus) or portee == "corpus":
        return corpus
    visee = q.get("rapport", RAPPORT_PAR_DEFAUT)
    return [p for p in corpus if p["societe"] == visee]


def _a_poser(q, corpus, portee):
    """En portée « corpus », seules les questions qui nomment leur société sont posées."""
    if portee != "corpus" or not _multi(corpus):
        return True
    return bool(societes_citees(q["question"], corpus))


def _moteur_recherche(methode):
    """Fonction de recherche : « bm25 » (mots-clés), « semantique » (embeddings) ou « hybride » (les deux)."""
    if methode == "bm25":
        return rechercher
    from assistant import recherche_semantique
    return {"semantique": recherche_semantique.rechercher_semantique,
            "hybride": recherche_semantique.rechercher_hybride}[methode]


def evaluer_recherche(passages=None, questions=None, portee="rapport", methode="bm25"):
    """Recherche seule : le bon texte figure-t-il dans les passages retrouvés ?"""
    corpus = passages if passages is not None else charger_corpus_evaluation()
    moteur = _moteur_recherche(methode)
    lignes = []
    for q in questions if questions is not None else charger_questions():
        if q["type"] == "refus" or not _a_poser(q, corpus, portee):
            continue
        retenus = restreindre(q["question"], _passages_pour(q, corpus, portee))
        extraits = moteur(q["question"], retenus)
        rang = next((r for r, p in enumerate(extraits, 1)
                     if any(a in p["texte"].lower() for a in _acceptables(q))), None)
        lignes.append({**q, "reussi": rang is not None, "rang": rang})
    return lignes


def evaluer(passages=None, questions=None, portee="rapport", deja=None, apres=None):
    """Réponse complète : le lecteur répond-il juste (ou refuse-t-il quand il le faut) ?

    `deja` : lignes déjà évaluées (reprise après une coupure) ; `apres(ligne)` est appelé après chaque question.
    """
    corpus = passages if passages is not None else charger_corpus_evaluation()
    deja = {l["id"]: l for l in (deja or [])}
    lignes = []
    for q in questions if questions is not None else charger_questions():
        if not _a_poser(q, corpus, portee):
            continue
        if q["id"] in deja:
            lignes.append(deja[q["id"]])
            continue
        resultat = repondre(q["question"], _passages_pour(q, corpus, portee))
        reponse = resultat["reponse"]
        ligne = {**q, "reussi": reponse_correcte(reponse, q), "exact": reponse_exacte(reponse, q),
                 "reponse": reponse, "sources": resultat["sources"]}
        lignes.append(ligne)
        if apres:
            apres(ligne)
    return lignes


def _resume(lignes, cle):
    comptes = defaultdict(lambda: [0, 0])
    for l in lignes:
        valeur = l.get(cle, RAPPORT_PAR_DEFAUT)
        comptes[valeur][1] += 1
        comptes[valeur][0] += l["reussi"]
    return {k: tuple(c) for k, c in comptes.items()}


def resume_par_type(lignes):
    """{type: (réussies, total)} pour voir où le lecteur est faible."""
    return _resume(lignes, "type")


def resume_par_rapport(lignes):
    """{rapport: (réussies, total)} pour voir si un rapport pose problème."""
    return _resume(lignes, "rapport")


def main():
    args = sys.argv[1:]
    recherche_seule = "--recherche" in args
    portee = "corpus" if "--corpus" in args else "rapport"
    methode = next((a.split("=", 1)[1] for a in args if a.startswith("--methode=")), "bm25")
    chemin = next((a.split("=", 1)[1] for a in args if a.startswith("--questions=")), None)
    questions = charger_questions(chemin) if chemin else None
    suffixe = (("_corpus" if portee == "corpus" else "") + ("" if methode == "bm25" else f"_{methode}")
               + (f"_{Path(chemin).stem}" if chemin else ""))
    DOSSIER.mkdir(parents=True, exist_ok=True)
    if recherche_seule:
        lignes = evaluer_recherche(questions=questions, portee=portee, methode=methode)
    else:
        # Sauvegarde après chaque question : --reprendre repart de là où une coupure s'est produite.
        partiel = DOSSIER / f"evaluation_lecteur{suffixe}.partiel.json"
        faites = json.loads(partiel.read_text(encoding="utf-8")) if "--reprendre" in args and partiel.exists() else []
        cumul = list(faites)

        def sauver(ligne):
            cumul.append(ligne)
            partiel.write_text(json.dumps(cumul, ensure_ascii=False), encoding="utf-8")

        lignes = evaluer(questions=questions, portee=portee, deja=faites, apres=sauver)
        partiel.unlink(missing_ok=True)
    for l in lignes:
        statut = "OK " if l["reussi"] else "KO "
        detail = f"rang {l['rang']}" if recherche_seule and l["rang"] else l.get("reponse", "")[:200]
        print(f"{statut}[{l.get('rapport', RAPPORT_PAR_DEFAUT)}/{l['type']}] {l['question']}\n"
              f"    attendu : {l['attendu']}\n    {detail}")
    reussies = sum(1 for l in lignes if l["reussi"])
    print(f"\nRésultat ({portee}) : {reussies}/{len(lignes)} réussies")
    if not recherche_seule:
        exactes = sum(1 for l in lignes if l.get("exact"))
        print(f"  dont à l'identique du texte attendu : {exactes}/{len(lignes)} (le reste : même nombre écrit autrement)")
    for t, (ok, total) in sorted(resume_par_type(lignes).items()):
        print(f"  type {t} : {ok}/{total}")
    for r, (ok, total) in sorted(resume_par_rapport(lignes).items()):
        print(f"  rapport {r} : {ok}/{total}")
    nom = ("evaluation_recherche" if recherche_seule else "evaluation_lecteur") + suffixe + ".json"
    (DOSSIER / nom).write_text(json.dumps(lignes, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
