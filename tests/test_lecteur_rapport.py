"""Tests du lecteur de rapports, sans réseau ni Ollama (le modèle est simulé)."""

from assistant.lecteur_rapport import (
    ABSENT,
    decouper,
    extraire_sections,
    rechercher,
    repondre,
    sections_sources,
)

XHTML = """
<html><body>
<p>Introduction générale du rapport.</p>
<p style="font-weight:700;">Facteurs de risques</p>
<p>Le groupe est exposé au risque de change sur ses ventes en dollars.</p>
<p>Le risque fiscal dépend des réglementations de chaque pays.</p>
<p style="font-weight:700;">Dividende</p>
<p>Le dividende proposé est de 13,00 euros par action au titre de 2025.</p>
</body></html>
"""


def test_detecte_les_titres_en_gras_et_rattache_les_blocs():
    blocs = extraire_sections(XHTML)
    sections = {s for s, _ in blocs}
    assert "Facteurs de risques" in sections
    assert "Dividende" in sections
    assert ("Dividende", "Le dividende proposé est de 13,00 euros par action au titre de 2025.") in blocs


def test_decoupe_sans_melanger_deux_sections():
    passages = decouper(extraire_sections(XHTML), mots_max=500)
    for passage in passages:
        assert passage["section"] in {"Introduction", "Facteurs de risques", "Dividende"}
    assert [p["id"] for p in passages] == list(range(len(passages)))


def test_recherche_privilegie_le_passage_qui_repond():
    passages = decouper(extraire_sections(XHTML), mots_max=500)
    meilleur = rechercher("Quel est le dividende proposé ?", passages, k=1)[0]
    assert meilleur["section"] == "Dividende"


def test_question_sans_rapport_renvoie_absent_sans_appeler_le_modele():
    passages = decouper(extraire_sections(XHTML), mots_max=500)
    appels = []
    resultat = repondre("Quel est le cours de bourse de demain ?", passages, appel=lambda m: appels.append(m) or "x")
    assert resultat["reponse"] == ABSENT
    assert appels == []


def test_source_deterministe_selon_le_chiffre_de_la_reponse():
    passages = decouper(extraire_sections(XHTML), mots_max=500)
    extraits = rechercher("dividende 13,00 euros", passages)
    sources = sections_sources("Le dividende est de 13,00 euros.", extraits)
    assert sources == ["Dividende"]


def test_refuse_un_chiffre_absent_des_passages():
    from assistant.lecteur_rapport import NON_VERIFIE

    passages = decouper(extraire_sections(XHTML), mots_max=500)
    resultat = repondre(
        "Quel est le dividende ?",
        passages,
        appel=lambda m: "Le dividende est de 999 euros par action.",
    )
    assert resultat["reponse"] == NON_VERIFIE
    assert resultat["sources"] == []


def test_accepte_un_chiffre_present_dans_les_passages():
    passages = decouper(extraire_sections(XHTML), mots_max=500)
    resultat = repondre(
        "Quel est le dividende ?",
        passages,
        appel=lambda m: "Le dividende est de 13,00 euros par action.",
    )
    assert "13,00" in resultat["reponse"]


def test_retire_la_citation_inventee_par_le_modele():
    passages = decouper(extraire_sections(XHTML), mots_max=500)
    resultat = repondre(
        "Quel est le dividende ?",
        passages,
        appel=lambda m: "Le dividende est de 13,00 euros. [Section : Inventée]",
    )
    assert "Inventée" not in resultat["reponse"]
    assert resultat["sources"] == ["Dividende"]


# --- jeu de questions d'évaluation ---

def test_questions_evaluation_bien_formees():
    from assistant.evaluation_lecteur import charger_questions, resume_par_type
    questions = charger_questions()
    assert len(questions) == 40
    assert len({q["id"] for q in questions}) == len(questions)
    for q in questions:
        assert q["type"] in {"chiffre", "segment", "texte", "refus"}
        assert q["question"].endswith("?") and q["attendu"]
        if q["type"] == "refus":
            assert q["attendu"] == ABSENT
    assert sum(t for _, t in resume_par_type([{**q, "reussi": True} for q in questions]).values()) == 40


def test_evaluer_recherche_trouve_le_passage_attendu():
    from assistant.evaluation_lecteur import evaluer_recherche
    passages = [{"section": "Résultat", "texte": "Les ventes consolidées s'élèvent à 80 807 millions d'euros."},
                {"section": "Autre", "texte": "Sans rapport."}]
    questions = [{"id": "x", "type": "chiffre", "question": "Quelles sont les ventes consolidées ?",
                  "attendu": "80 807", "variantes": []},
                 {"id": "y", "type": "refus", "question": "Faut-il acheter ?", "attendu": ABSENT, "variantes": []}]
    lignes = evaluer_recherche(passages, questions)
    assert len(lignes) == 1 and lignes[0]["reussi"] and lignes[0]["rang"] == 1


def test_chiffres_separe_les_nombres_voisins_d_un_tableau():
    from assistant.lecteur_rapport import _chiffres, chiffres_non_sources
    assert _chiffres("Ventes 37 770 41 060 42 169") == {"37770", "41060", "42169"}
    assert _chiffres("Marge 22,0 23,1 26,5") == {"220", "231", "265"}
    assert _chiffres("au 31 décembre 2025 6 283 boutiques") >= {"2025", "6283"}
    extraits = [{"section": "Mode", "texte": "Ventes (en millions d'euros) 37 770 41 060 42 169"}]
    assert chiffres_non_sources("Les ventes sont de 37 770 millions.", extraits) == set()
    assert chiffres_non_sources("Les ventes sont de 99 999 millions.", extraits) == {"99999"}
