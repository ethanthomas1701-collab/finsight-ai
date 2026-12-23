"""Lecteur de rapports annuels : répond à une question à partir d'un rapport ESEF, avec citation.

Chaîne (tout en local) :
1. texte du rapport XHTML, découpé en passages rattachés à leur section ;
2. recherche lexicale BM25 des passages qui répondent à la question ;
3. le modèle local (Ollama) rédige une réponse à partir de ces seuls passages, en citant la section.

Projet pédagogique : une réponse ne constitue pas un conseil en investissement.
"""

import html
import json
import math
import re
import sys
import unicodedata
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

URL_OLLAMA = "http://localhost:11434/api/chat"
MODELE = "qwen2.5:3b"
DELAI = 300
MOTS_PAR_PASSAGE = 220
NOMBRE_PASSAGES = 6  # 10 passages dégradent le modèle 3B (mesuré : 5/10 contre 8/10)
ABSENT = "Information absente du rapport."

MOTS_VIDES = set("""
le la les un une des du de d l et ou en au aux a à est sont sur par pour dans qui que quoi
ce cet cette ces il elle ils elles on se sa son ses leur leurs pas ne plus qu avec sans
the of and to in for is are on by an as at be this that with from
""".split())

_RE_BLOC = re.compile(r"<(h[1-6]|p|div|td|li)\b([^>]*)>(.*?)</\1>", re.S | re.I)
_RE_GRAS_STYLE = re.compile(r"font-weight:\s*(?:600|700|bold)", re.I)
_RE_BALISE = re.compile(r"<[^>]+>")
_RE_SCRIPT = re.compile(r"<(script|style)\b.*?</\1>", re.S | re.I)
# Dans les rapports ESEF, un titre n'est pas une balise h1-h6 : c'est un bloc court tout en gras.
_RE_GRAS = re.compile(r"<span[^>]*font-weight:\s*(?:600|700|bold)[^>]*>(.*?)</span>", re.S | re.I)


# Rapports exportés d'un logiciel de mise en page (Kering, Danone) : ni balise de titre ni gras sur le bloc,
# seulement des classes CSS « charStyle-xxx ». Un titre est alors un bloc court dont la police est
# nettement plus grande que celle du texte courant.
_RE_CLASSE_STYLE = re.compile(r"charStyle-[\w-]+")
_RE_REGLE_STYLE = re.compile(r"\.(charStyle-[\w-]+)\s*\{([^}]*)\}")
_RE_TAILLE = re.compile(r"font-size:\s*([\d.]+)pt")
RATIO_TITRE = 1.25


def tailles_de_police(xhtml):
    """({classe: taille en pt}, taille du texte courant) d'après les règles CSS du document.

    Le texte courant est la taille la plus utilisée (médiane pondérée par le nombre d'emplois).
    Sans règle `charStyle`, renvoie ({}, 0) : la détection par taille est alors désactivée.
    """
    css = " ".join(re.findall(r"<style[^>]*>(.*?)</style>", xhtml, re.S | re.I))
    tailles = {}
    for classe, corps in _RE_REGLE_STYLE.findall(css):
        m = _RE_TAILLE.search(corps)
        if m:
            tailles[classe] = float(m.group(1))
    if not tailles:
        return {}, 0.0
    emplois = Counter(_RE_CLASSE_STYLE.findall(_RE_SCRIPT.sub(" ", xhtml)))
    pondere = sorted((tailles[c], n) for c, n in emplois.items() if c in tailles)
    total = sum(n for _, n in pondere)
    cumul = 0
    for taille, n in pondere:
        cumul += n
        if cumul >= total / 2:
            return tailles, taille
    return tailles, 0.0


def _est_titre_par_taille(contenu, texte, styles):
    tailles, courant = styles
    if not courant or len(texte) > 120 or len(texte) < 4:
        return False
    if sum(c.isalpha() for c in texte) < 0.5 * len(texte):
        return False  # un chiffre ou un montant en gros caractères n'est pas un titre
    classes = {tailles[c] for c in _RE_CLASSE_STYLE.findall(contenu) if c in tailles}
    return bool(classes) and min(classes) >= RATIO_TITRE * courant


def _est_titre(attributs, contenu, texte, styles=({}, 0.0)):
    """Vrai si le bloc est un titre : court et en gras (ESEF), ou en grande police (rapports mis en page)."""
    if len(texte) > 120 or len(texte) < 4:
        return False
    if _est_titre_par_taille(contenu, texte, styles):
        return True
    if _RE_GRAS_STYLE.search(attributs):  # gras porté par le paragraphe lui-même
        return True
    if not _RE_GRAS.search(contenu):  # gras porté par des spans
        return False
    reste = _RE_GRAS.sub(" ", contenu)
    return not _texte_propre(reste)


def _texte_propre(brut):
    texte = html.unescape(_RE_BALISE.sub(" ", brut))
    return re.sub(r"\s+", " ", texte.replace("\xa0", " ")).strip()


# Une balise de titre h1-h6 peut être imbriquée dans un <div> : on découpe donc le document aux titres
# avant de lire les blocs, sinon le <div> englobant avale le titre et la section n'est jamais détectée.
_RE_TITRE_HN = re.compile(r"(<h[1-6]\b[^>]*>.*?</h[1-6]>)", re.S | re.I)


# Tableaux : lus cellule par cellule, un libellé perd ses chiffres et son année. On garde donc chaque
# ligne entière (« Total actif | 143 000 | 149 000 ») et on répète l'en-tête à chaque morceau.
_RE_TABLEAU = re.compile(r"(<table\b[^>]*>.*?</table>)", re.S | re.I)
_RE_LIGNE = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.S | re.I)
_RE_CELLULE = re.compile(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", re.S | re.I)
_RE_ANNEE = re.compile(r"\b20[12]\d\b")
_RE_MONTANT = re.compile(r"^[(\-–]?\s?\d[\d\s.,]*\)?\s?%?$")
MOTS_PAR_MORCEAU = 110


def morceaux_de_tableau(tableau, mots_max=MOTS_PAR_MORCEAU):
    """Découpe un tableau de chiffres en morceaux « en-tête + lignes ». Liste vide si ce n'en est pas un.

    Certains rapports mettent du texte courant dans des tableaux de mise en page : on ne traite comme
    tableau de chiffres que celui où au moins deux lignes portent un montant à côté d'un libellé.
    """
    lignes = []
    for corps in _RE_LIGNE.findall(tableau):
        cellules = [c for c in (_texte_propre(c) for c in _RE_CELLULE.findall(corps)) if c]
        if cellules:
            lignes.append(cellules)
    chiffrees = sum(1 for c in lignes if len(c) >= 2 and any(_RE_MONTANT.match(x) for x in c[1:]))
    if chiffrees < 2:
        return []
    entete = next((i for i, c in enumerate(lignes[:4]) if _RE_ANNEE.search(" ".join(c))), None)
    tete = [" | ".join(c) for c in lignes[: entete + 1]] if entete is not None else []
    morceaux, courant, nb_mots = [], [], 0
    for cellules in lignes[len(tete):]:
        ligne = " | ".join(cellules)
        courant.append(ligne)
        nb_mots += len(ligne.split())
        if nb_mots >= mots_max:
            morceaux.append(" ; ".join(tete + courant))
            courant, nb_mots = [], 0
    if courant:
        morceaux.append(" ; ".join(tete + courant))
    return morceaux


def extraire_sections(xhtml, tableaux=False):
    """Renvoie une liste de (section, texte) : chaque bloc de texte porte le titre qui le précède.

    `tableaux=True` garde les lignes des tableaux de chiffres entières. Désactivé par défaut : mesuré le
    23 décembre 2026, qwen2.5:3b répond alors moins bien (48/66 contre 50/66).
    """
    styles = tailles_de_police(xhtml)
    xhtml = _RE_SCRIPT.sub(" ", xhtml)
    section = "Introduction"
    blocs = []
    for fragment in _RE_TITRE_HN.split(xhtml):
        if _RE_TITRE_HN.fullmatch(fragment):
            titre = _texte_propre(fragment)
            if len(titre) >= 3:
                section = titre[:120]
            continue
        for partie in _RE_TABLEAU.split(fragment) if tableaux else [fragment]:
            if tableaux and _RE_TABLEAU.fullmatch(partie):
                morceaux = morceaux_de_tableau(partie)
                if morceaux:
                    blocs.extend((section, m) for m in morceaux)
                    continue
            for balise, attributs, contenu in _RE_BLOC.findall(partie):
                texte = _texte_propre(contenu)
                if len(texte) < 3:
                    continue
                if balise.lower().startswith("h") or _est_titre(attributs, contenu, texte, styles):
                    section = texte[:120]
                    continue
                blocs.append((section, texte))
    return blocs


def decouper(blocs, mots_max=MOTS_PAR_PASSAGE):
    """Regroupe les blocs en passages d'environ `mots_max` mots, sans mélanger deux sections."""
    passages = []
    section_courante, morceaux, nb_mots = None, [], 0

    def vider():
        if morceaux:
            passages.append({"section": section_courante, "texte": " ".join(morceaux)})

    for section, texte in blocs:
        if section != section_courante or nb_mots >= mots_max:
            vider()
            section_courante, morceaux, nb_mots = section, [], 0
        morceaux.append(texte)
        nb_mots += len(texte.split())
    vider()
    for i, passage in enumerate(passages):
        passage["id"] = i
    return passages


def _jetons(texte):
    """Mots en minuscules, sans accents ni mots vides."""
    sans_accents = unicodedata.normalize("NFKD", texte.lower())
    sans_accents = "".join(c for c in sans_accents if not unicodedata.combining(c))
    return [m for m in re.findall(r"[a-z0-9]+", sans_accents) if m not in MOTS_VIDES and len(m) > 1]


# Synonymes comptables : un rapport dit « ventes » (LVMH) là où la question dit « chiffre d'affaires ».
SYNONYMES = {
    "affaires": ("ventes", "revenus"), "ventes": ("affaires",),
    "collaborateurs": ("effectif", "salaries"), "effectif": ("collaborateurs", "salaries"),
    "benefice": ("resultat",), "dividende": ("dividendes",),
}
# Une question qui demande un montant a sa réponse dans un tableau : les passages riches en nombres montent.
_RE_QUESTION_CHIFFREE = re.compile(
    r"\b(combien|montant|total|chiffre|r[ée]sultat|quel(le)?s? (est|sont|[ée]taient)|nombre)\b", re.I)
_RE_NOMBRE_ISOLE = re.compile(r"[\(\-]?\d[\d.,]*\)?")
POIDS_NOMBRES = 1.0
POIDS_BIGRAMME = 1.5


def _bigrammes(jetons):
    return [a + "_" + b for a, b in zip(jetons, jetons[1:])]


def _densite_nombres(texte):
    mots = texte.split()
    return sum(1 for m in mots if _RE_NOMBRE_ISOLE.fullmatch(m)) / max(1, len(mots))


def recherche_amelioree_par_defaut():
    """Vrai si LECTEUR_RECHERCHE=amelioree. Par défaut le BM25 simple : mesuré le 23 décembre 2026, la recherche
    améliorée retrouve mieux le bon passage (53 -> 57 sur 60) mais qwen2.5:3b répond moins bien (46/66 contre 50/66)."""
    import os

    return os.environ.get("LECTEUR_RECHERCHE", "simple").lower() in ("amelioree", "ameliore", "améliorée")


def rechercher(question, passages, k=NOMBRE_PASSAGES, ameliore=None):
    """Classe les passages par BM25 pour la question ; renvoie les k meilleurs avec leur score.

    `ameliore=False` (défaut) donne le BM25 simple (mots seuls). `ameliore=True`, ou LECTEUR_RECHERCHE=amelioree,
    ajoute trois choses : paires de mots voisins (« total actif »), synonymes comptables, et priorité aux passages
    riches en nombres quand la question demande un montant.
    """
    if ameliore is None:
        ameliore = recherche_amelioree_par_defaut()
    jetons_question = _jetons(question)
    termes = set(jetons_question)
    if not termes or not passages:
        return []
    paires = set()
    if ameliore:
        for t in list(termes):
            termes.update(SYNONYMES.get(t, ()))
        paires = set(_bigrammes(jetons_question))
    # Le titre de section compte double : « Facteurs de risques » doit peser plus qu'un mot isolé.
    docs = []
    for p in passages:
        texte, section = _jetons(p["texte"]), _jetons(p["section"])
        doc = texte + 2 * section
        if ameliore:
            doc += _bigrammes(texte) + 2 * _bigrammes(section)
        docs.append(doc)
    n = len(docs)
    longueur_moyenne = sum(len(d) for d in docs) / n
    freq_doc = [Counter(d) for d in docs]
    df = Counter(t for d in docs for t in set(d))
    k1, b = 1.5, 0.75
    question_chiffree = ameliore and bool(_RE_QUESTION_CHIFFREE.search(question))
    scores = []
    for i, freq in enumerate(freq_doc):
        s = 0.0
        for t in termes | paires:
            if t not in freq:
                continue
            idf = math.log(1 + (n - df[t] + 0.5) / (df[t] + 0.5))
            f = freq[t]
            poids = POIDS_BIGRAMME if t in paires and t not in termes else 1.0
            s += poids * idf * f * (k1 + 1) / (f + k1 * (1 - b + b * len(docs[i]) / longueur_moyenne))
        if question_chiffree and s > 0:
            s *= 1 + POIDS_NOMBRES * min(1.0, _densite_nombres(passages[i]["texte"]) / 0.5)
        scores.append(s)
    classes = sorted(range(n), key=lambda i: scores[i], reverse=True)
    return [dict(passages[i], score=scores[i]) for i in classes[:k] if scores[i] > 0]


def construire_prompt(question, extraits):
    plusieurs = len({e.get("societe") for e in extraits}) > 1  # le nom ne sert qu'à distinguer deux rapports
    blocs = "\n\n".join(
        (f"Rapport de {e['societe_nom']}\n" if plusieurs and e.get("societe_nom") else "")
        + f"[Section : {e['section']}]\n{e['texte']}" for e in extraits)
    consignes = (
        "Tu réponds en français, à partir des extraits du rapport annuel ci-dessous, et uniquement à partir d'eux.\n"
        "Cite la section entre crochets à la fin de chaque affirmation, par exemple [Section : Résultats].\n"
        f"Si les extraits ne permettent pas de répondre, réponds exactement : « {ABSENT} »\n"
        "Ne donne aucun conseil d'investissement. Réponds en quelques phrases."
    )
    return f"{consignes}\n\nExtraits :\n{blocs}\n\nQuestion : {question}"


def appeler_ollama(message, modele=MODELE, url=URL_OLLAMA):
    corps = json.dumps({
        "model": modele,
        "messages": [{"role": "user", "content": message}],
        "stream": False,
        "options": {"temperature": 0},
    }).encode("utf-8")
    requete = urllib.request.Request(url, data=corps, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(requete, timeout=DELAI) as reponse:
            return json.loads(reponse.read().decode("utf-8"))["message"]["content"].strip()
    except (urllib.error.URLError, KeyError, json.JSONDecodeError) as erreur:
        raise RuntimeError(f"Ollama indisponible ou réponse invalide : {erreur}") from erreur


# Un nombre : groupes de milliers séparés par une espace (« 80 807 »), sinon une suite de chiffres avec décimale.
# Deux nombres voisins d'un tableau (« 37 770 41 060 ») restent distincts.
_RE_CHIFFRE = re.compile(r"\d{1,3}(?:\s\d{3})+(?:[.,]\d+)?|\d+(?:[.,]\d+)?")
_RE_CITATION_MODELE = re.compile(r"\s*\[Section[^\]]*\]")


def _chiffres(texte):
    """Nombres d'un texte, sans séparateurs (« 80 807 » et « 80807 » donnent la même valeur)."""
    return {re.sub(r"[\s  .,]", "", m) for m in _RE_CHIFFRE.findall(texte)}


def _etiquette(passage):
    """Section d'un passage, précédée du nom de la société quand le corpus en compte plusieurs."""
    nom = passage.get("societe_nom")
    return f"{nom} · {passage['section']}" if nom else passage["section"]


def sections_sources(reponse, extraits):
    """Sections où figurent les chiffres de la réponse. La source est ainsi vérifiable, pas rédigée."""
    chiffres = _chiffres(reponse)
    retenues = [_etiquette(e) for e in extraits if chiffres & _chiffres(e["texte"])]
    if not retenues:  # réponse sans chiffre : on cite les passages retenus par la recherche
        retenues = [_etiquette(e) for e in extraits]
    return sorted(set(retenues))


NON_VERIFIE = "Réponse non vérifiable : un chiffre cité n'apparaît pas dans les passages du rapport."


def chiffres_non_sources(reponse, extraits, question=""):
    """Chiffres de la réponse qui n'apparaissent dans aucun passage retrouvé.

    Les chiffres repris de la question (par exemple « 2025 ») ne sont pas contrôlés : ils ne viennent
    pas du modèle. Les nombres d'un seul chiffre sont ignorés (trop de faux positifs).
    """
    dans_les_passages = _chiffres(" ".join(e["texte"] for e in extraits))
    dans_la_question = _chiffres(question)
    return {c for c in _chiffres(reponse)
            if len(c) >= 2 and c not in dans_les_passages and c not in dans_la_question}


MODELE_CLAUDE = "claude-haiku-5-5"


REFUS_MODELE = "Le modèle a refusé de répondre."


def appeler_claude(message, modele=MODELE_CLAUDE):
    """Rédaction par l'API Claude. Nécessite ANTHROPIC_API_KEY ; le SDK la lit dans l'environnement.

    Claude Haiku 5.5 refuse `temperature`, `top_p` et `top_k` (erreur 400) : on ne les envoie pas.
    La réflexion adaptative est active par défaut et compte dans `max_tokens` : on la désactive, car la
    réponse tient dans les extraits fournis et le test doit rester reproductible et peu coûteux.
    """
    import anthropic

    client = anthropic.Anthropic()
    reponse = client.messages.create(
        model=modele,
        max_tokens=1024,
        thinking={"type": "disabled"},
        messages=[{"role": "user", "content": message}],
    )
    if getattr(reponse, "stop_reason", None) == "refusal":
        return REFUS_MODELE
    return "".join(bloc.text for bloc in reponse.content if getattr(bloc, "type", "") == "text").strip()


_RE_PHRASE = re.compile(r"(?<=[.;:!?])\s+")


def phrases_du_rapport(passages):
    """Phrases complètes du rapport, chacune avec sa section d'origine."""
    sortie = []
    for passage in passages:
        for morceau in _RE_PHRASE.split(passage["texte"]):
            phrase = morceau.strip()
            if 25 <= len(phrase) <= 400:
                sortie.append({"section": passage["section"], "texte": phrase})
    return sortie


def repondre_extractif(question, passages, couverture_min=2):
    """Réponse sans modèle : la phrase du rapport qui répond à la question, citée telle quelle.

    La phrase doit contenir au moins `couverture_min` termes de la question (ou tous, si la question
    en compte moins). Sinon, « Information absente du rapport ».
    """
    termes = set(_jetons(question))
    if not termes:
        return {"reponse": ABSENT, "sources": []}
    # 1. Passages retenus par la même recherche que le mode rédigé.
    passages_retenus = rechercher(question, passages, k=NOMBRE_PASSAGES)
    phrases = phrases_du_rapport(passages_retenus)
    if not phrases:
        return {"reponse": ABSENT, "sources": []}
    # 2. Termes rares : présents dans peu de phrases du rapport entier (« lvmh », « groupe » ne comptent pas).
    toutes = [set(_jetons(p["texte"])) for p in phrases_du_rapport(passages)]
    seuil_rare = 0.03 * len(toutes)
    frequence = Counter(t for ph in toutes for t in ph)
    rares = {t for t in termes if frequence[t] <= seuil_rare}
    # 3. La phrase la plus riche en termes rares, avec au moins deux termes distincts de la question.
    meilleure, meilleur_score = None, 0
    for p in phrases:
        mots = set(_jetons(p["texte"]))
        communs = termes & mots
        if len(communs) < min(couverture_min, len(termes)):
            continue
        score = len(communs & rares) * 2 + len(communs)
        if score > meilleur_score:
            meilleure, meilleur_score = p, score
    if meilleure is None or not (termes & rares) & set(_jetons(meilleure["texte"])):
        return {"reponse": ABSENT, "sources": []}
    return {"reponse": f"Extrait du rapport : « {meilleure['texte']} »", "sources": [meilleure["section"]]}


def moteur_par_defaut():
    """Moteur de rédaction : Ollama par défaut (local, sans clé), ou LECTEUR_MOTEUR=claude|extractif.

    Le mode extractif (sans modèle) reste disponible, mais il obtient 2 réponses sur 10 sur le test :
    il n'est pas recommandé.
    """
    import os

    choix = os.environ.get("LECTEUR_MOTEUR", "ollama").lower()
    if choix == "claude":
        return appeler_claude
    if choix == "extractif":
        return None
    return appeler_ollama


def _normaliser(texte):
    sans_accents = unicodedata.normalize("NFKD", texte.lower())
    sans_accents = "".join(c for c in sans_accents if not unicodedata.combining(c))
    return " ".join(re.findall(r"[a-z0-9]+", sans_accents))


def societes_citees(question, passages):
    """Sociétés du corpus dont le nom (ou un alias) figure dans la question."""
    q = f" {_normaliser(question)} "
    return {p["societe"] for p in passages if "societe" in p
            and any(f" {_normaliser(a)} " in q for a in p.get("alias", []))}


def restreindre(question, passages):
    """Corpus de plusieurs rapports : ne garde que celui de la société nommée dans la question.

    Sans société nommée (ou sans corpus multiple), tous les passages restent en lice.
    """
    citees = societes_citees(question, passages)
    return [p for p in passages if p.get("societe") in citees] if citees else passages


def repondre(question, passages, appel=None):
    """Répond à la question à partir des passages. `appel` est injectable pour les tests.

    Garde-fou : une réponse qui cite un chiffre absent des passages est refusée, plutôt que
    transmise comme si elle était vérifiée.
    """
    appel = appel or moteur_par_defaut()
    passages = restreindre(question, passages)
    if appel is None:  # mode extractif : aucune rédaction, donc aucun risque d'invention
        return repondre_extractif(question, passages)
    extraits = rechercher(question, passages)
    if not extraits:
        return {"reponse": ABSENT, "sources": []}
    brute = appel(construire_prompt(question, extraits))
    reponse = _RE_CITATION_MODELE.sub("", brute).strip()
    if reponse == ABSENT:
        return {"reponse": ABSENT, "sources": []}
    if chiffres_non_sources(reponse, extraits, question):
        return {"reponse": NON_VERIFIE, "sources": []}
    return {"reponse": reponse, "sources": sections_sources(reponse, extraits)}


def repondre_avec_extraits(question, passages, appel=None):
    """Comme `repondre`, avec en plus les passages retrouvés (`extraits`) pour les montrer à l'utilisateur."""
    retenus = restreindre(question, passages)
    resultat = repondre(question, retenus, appel)
    return {**resultat, "extraits": rechercher(question, retenus)}


def charger_passages(cache):
    return json.loads(Path(cache).read_text(encoding="utf-8"))


def charger_corpus(dossier="data/rapports", societes=None):
    """Passages de tous les rapports de l'index (`construire_rapports`), chacun marqué de sa société."""
    dossier = Path(dossier)
    index = json.loads((dossier / "index.json").read_text(encoding="utf-8"))
    passages = []
    for slug, entree in index.items():
        if societes is not None and slug not in societes:
            continue
        for passage in charger_passages(dossier / entree["fichier"]):
            passages.append({**passage, "societe": slug, "societe_nom": entree["nom"], "alias": entree["alias"]})
    return passages


def main():
    if len(sys.argv) < 2:
        print('Usage : python -m assistant.lecteur_rapport "votre question (nommez la société : Hermès, LVMH...)"')
        return
    if Path("data/rapports/index.json").exists():  # plusieurs rapports : nommer la société dans la question
        passages = charger_corpus()
    else:
        passages = charger_passages("data/rapports/lvmh-2025.json")
    resultat = repondre(" ".join(sys.argv[1:]), passages)
    print(resultat["reponse"])
    if resultat["sources"]:
        print("\nSections consultées :", " ; ".join(resultat["sources"]))


if __name__ == "__main__":
    main()
