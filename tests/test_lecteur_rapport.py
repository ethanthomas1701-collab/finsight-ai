"""Tests du lecteur de rapports, sans réseau ni Ollama (le modèle est simulé)."""

from assistant.lecteur_rapport import (
    ABSENT,
    decouper,
    extraire_sections,
    morceaux_de_tableau,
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
    from assistant.construire_rapports import SOCIETES
    assert len(questions) >= 40
    assert len({q["id"] for q in questions}) == len(questions)
    for q in questions:
        assert q["type"] in {"chiffre", "segment", "texte", "refus"}
        assert q["rapport"] in SOCIETES
        assert q["question"].endswith("?") and q["attendu"]
        if q["type"] == "refus":
            assert q["attendu"] == ABSENT
    assert sum(t for _, t in resume_par_type([{**q, "reussi": True} for q in questions]).values()) == len(questions)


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


def test_titre_imbrique_dans_un_div_est_detecte():
    from assistant.lecteur_rapport import extraire_sections
    xhtml = ('<div class="a"><h2>Résultats 2025</h2><p>Le chiffre d\'affaires atteint 16 002 millions.</p></div>'
             '<div class="a"><h2>Bilan</h2><p>Le total de l\'actif est de 24 322 millions.</p></div>')
    blocs = extraire_sections(xhtml)
    assert blocs == [("Résultats 2025", "Le chiffre d'affaires atteint 16 002 millions."),
                     ("Bilan", "Le total de l'actif est de 24 322 millions.")]


def test_titre_detecte_par_la_taille_de_police():
    from assistant.lecteur_rapport import extraire_sections, tailles_de_police
    css = ("<style>.charStyle-corps{font-size:8pt;font-weight:normal}"
           ".charStyle-titre{font-size:14pt;font-weight:normal}</style>")
    corps = "".join(f'<div><span class="f charStyle-corps">Texte courant numéro {i}.</span></div>' for i in range(6))
    xhtml = (css + corps + '<div><span class="f charStyle-titre">Résultats de l\'exercice</span></div>'
             '<div><span class="f charStyle-corps">Le chiffre d\'affaires atteint 27 283 millions.</span></div>')
    tailles, courant = tailles_de_police(xhtml)
    assert courant == 8.0 and tailles["charStyle-titre"] == 14.0
    blocs = extraire_sections(xhtml)
    assert blocs[-1] == ("Résultats de l'exercice", "Le chiffre d'affaires atteint 27 283 millions.")


def test_sans_regles_charstyle_aucune_detection_par_taille():
    from assistant.lecteur_rapport import tailles_de_police
    assert tailles_de_police("<p>Texte sans style</p>") == ({}, 0.0)


def test_evaluer_reprend_les_lignes_deja_faites_et_signale_chaque_question():
    from assistant.evaluation_lecteur import evaluer
    passages = [{"section": "Résultat", "texte": "Les ventes s'élèvent à 80 807 millions d'euros."}]
    questions = [{"id": "a", "type": "chiffre", "question": "Quelles sont les ventes ?", "attendu": "80 807", "variantes": []},
                 {"id": "b", "type": "chiffre", "question": "Quelles sont les ventes nettes ?", "attendu": "80 807", "variantes": []}]
    deja = [{"id": "a", "reussi": True, "reponse": "déjà faite"}]
    vues = []
    import assistant.evaluation_lecteur as ev
    ancien = ev.repondre
    ev.repondre = lambda q, p: {"reponse": "Les ventes : 80 807 millions.", "sources": []}
    try:
        lignes = evaluer(passages, questions, deja=deja, apres=vues.append)
    finally:
        ev.repondre = ancien
    assert [l["id"] for l in lignes] == ["a", "b"]
    assert lignes[0]["reponse"] == "déjà faite"
    assert [v["id"] for v in vues] == ["b"] and vues[0]["reussi"]


def test_nombre_present_tolere_le_format_mais_pas_l_erreur():
    from assistant.evaluation_lecteur import nombre_present
    assert nombre_present("Le total de l'actif est de 24,3 Mds €.", "24 322")
    assert nombre_present("La dette nette est de 6,857 milliards d'euros.", "6 857")
    assert nombre_present("Capitaux propres : 35 003,8 millions d'euros.", "35 004")
    assert nombre_present("Le résultat est de 21,86 euros.", "21,86")
    assert not nombre_present("Le résultat est de 21,85 euros.", "21,86")      # chiffre voisin
    assert not nombre_present("Capitaux propres : 68,949 millions d'euros.", "68 949")  # faux ordre de grandeur
    assert not nombre_present("Le total est de 20 443 millions.", "41 182")
    assert not nombre_present("Information absente du rapport.", "80 807")


def test_reclassement_semantique_et_hybride_avec_embedder_factice(tmp_path):
    import numpy as np
    from assistant.recherche_semantique import CacheVecteurs, rechercher_hybride, rechercher_semantique
    passages = [
        {"id": 0, "societe": "x", "section": "Bilan", "texte": "Le total de l'actif atteint 24 322 millions d'euros."},
        {"id": 1, "societe": "x", "section": "Marques", "texte": "Les boutiques de l'actif réseau ouvrent à Tokyo."},
        {"id": 2, "societe": "x", "section": "Divers", "texte": "Rien de particulier pour l'actif."},
    ]
    appels = []

    def embedder(textes):  # vecteur factice : proche de [1, 0] si le texte parle de « total »
        appels.append(len(textes))
        return [[1.0, 0.1] if "total" in t else [0.1, 1.0] for t in textes]

    cache = CacheVecteurs(tmp_path / "cache.npz", embedder=embedder)
    sem = rechercher_semantique("Quel est le total de l'actif ?", passages, k=2, cache=cache, embedder=embedder)
    assert sem[0]["id"] == 0 and len(sem) == 2
    hyb = rechercher_hybride("Quel est le total de l'actif ?", passages, k=2, cache=cache, embedder=embedder)
    assert hyb[0]["id"] == 0
    assert (tmp_path / "cache.npz").exists()
    # les vecteurs des passages ne sont calculés qu'une fois : seuls les appels pour la question reviennent
    assert sum(1 for n in appels if n == 3) == 1


def test_reclassement_sans_candidat_ne_renvoie_rien(tmp_path):
    from assistant.recherche_semantique import CacheVecteurs, rechercher_semantique
    cache = CacheVecteurs(tmp_path / "c.npz", embedder=lambda t: [[1.0, 0.0]] * len(t))
    assert rechercher_semantique("zzz", [{"id": 0, "section": "a", "texte": "b"}], cache=cache) == []


def test_repondre_avec_extraits_renvoie_la_reponse_et_les_passages():
    from assistant.lecteur_rapport import repondre_avec_extraits
    passages = [
        {"id": 0, "societe": "a", "societe_nom": "Alpha", "alias": ["alpha"], "section": "Résultats",
         "texte": "Le chiffre d'affaires d'Alpha atteint 1 200 millions d'euros."},
        {"id": 1, "societe": "b", "societe_nom": "Beta", "alias": ["beta"], "section": "Résultats",
         "texte": "Le chiffre d'affaires de Beta atteint 3 400 millions d'euros."},
    ]
    vu = {}

    def faux_modele(prompt):
        vu["prompt"] = prompt
        return "Le chiffre d'affaires est de 1 200 millions d'euros."

    resultat = repondre_avec_extraits("Quel est le chiffre d'affaires d'Alpha ?", passages, appel=faux_modele)
    assert "1 200" in resultat["reponse"]
    assert [e["societe"] for e in resultat["extraits"]] == ["a"]          # seul le rapport d'Alpha est interrogé
    assert "3 400" not in vu["prompt"]
    assert resultat["sources"]


def test_appeler_claude_n_envoie_ni_temperature_ni_reflexion(monkeypatch):
    import sys
    import types
    from assistant import lecteur_rapport as L
    vus = {}

    class FauxClient:
        class messages:
            @staticmethod
            def create(**kwargs):
                vus.update(kwargs)
                bloc = types.SimpleNamespace(type="text", text="Réponse de 1 200 millions.")
                return types.SimpleNamespace(content=[types.SimpleNamespace(type="thinking"), bloc], stop_reason="end_turn")

    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=lambda: FauxClient()))
    assert L.appeler_claude("question") == "Réponse de 1 200 millions."
    assert "temperature" not in vus and "top_p" not in vus and "top_k" not in vus
    assert vus["thinking"] == {"type": "disabled"} and vus["model"] == "claude-haiku-5-5"

    class Refus(FauxClient):
        class messages:
            @staticmethod
            def create(**kwargs):
                return types.SimpleNamespace(content=[], stop_reason="refusal")

    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=lambda: Refus()))
    assert L.appeler_claude("question") == L.REFUS_MODELE


# --- Recherche améliorée (22 décembre 2026) : synonymes, paires de mots, passages riches en nombres ---

def test_synonyme_chiffre_d_affaires_retrouve_les_ventes():
    passages = [
        {"id": 0, "section": "Gouvernance", "texte": "Le conseil se réunit quatre fois par an."},
        {"id": 1, "section": "Compte de résultat", "texte": "Ventes 80 807 84 683 86 153"},
    ]
    assert rechercher("Quel est le chiffre d'affaires ?", passages, k=1, ameliore=True)[0]["id"] == 1
    assert rechercher("Quel est le chiffre d'affaires ?", passages, k=1, ameliore=False) == []


def test_question_chiffree_prefere_le_tableau_au_texte():
    prose = "Le total de l'actif est commenté dans le rapport de gestion avec de nombreux détails sur le bilan."
    tableau = "Total actif 41 182 43 346 Total passif 25 000 26 100 Bilan 2025 2024"
    passages = [{"id": 0, "section": "Bilan", "texte": prose}, {"id": 1, "section": "Bilan", "texte": tableau}]
    assert rechercher("Quel est le total de l'actif ?", passages, k=1, ameliore=True)[0]["id"] == 1


def test_question_de_texte_n_est_pas_biaisee_vers_les_nombres():
    prose = "Le directeur général est Antoine de Saint-Affrique depuis 2021."
    tableau = "Directeur 1 2 3 4 5 6 7 8 9 10 11 12 13 14"
    passages = [{"id": 0, "section": "Gouvernance", "texte": prose}, {"id": 1, "section": "Autre", "texte": tableau}]
    # « Qui est… » ne demande pas un montant : le passage rempli de nombres ne reçoit aucune priorité.
    assert rechercher("Qui est le directeur général ?", passages, k=1, ameliore=True)[0]["id"] == 0


def test_paire_de_mots_voisins_pese_plus_que_deux_mots_separes():
    proche = {"id": 0, "section": "Bilan", "texte": "Le total actif atteint un niveau stable pour le groupe."}
    separes = {"id": 1, "section": "Bilan", "texte": "Le total des charges et l'actif immobilisé sont détaillés ici."}
    assert rechercher("total actif", [separes, proche], k=1, ameliore=True)[0]["id"] == 0


def test_recherche_simple_par_defaut_et_option_par_variable(monkeypatch):
    from assistant.lecteur_rapport import recherche_amelioree_par_defaut
    monkeypatch.delenv("LECTEUR_RECHERCHE", raising=False)
    assert recherche_amelioree_par_defaut() is False
    monkeypatch.setenv("LECTEUR_RECHERCHE", "amelioree")
    assert recherche_amelioree_par_defaut() is True


def test_tableau_de_chiffres_garde_les_lignes_et_repete_l_entete():
    lignes = "".join(f"<tr><td><p>Poste {i}</p></td><td>{i} 000</td><td>{i} 500</td></tr>" for i in range(1, 9))
    tableau = f"<table><tr><td>En millions</td><td>2025</td><td>2024</td></tr>{lignes}</table>"
    morceaux = morceaux_de_tableau(tableau, mots_max=20)
    assert len(morceaux) > 1
    assert all(m.startswith("En millions | 2025 | 2024 ; ") for m in morceaux)
    assert "Poste 1 | 1 000 | 1 500" in morceaux[0]


def test_tableau_de_mise_en_page_reste_du_texte():
    tableau = "<table><tr><td><p>Un paragraphe de texte courant.</p></td></tr></table>"
    assert morceaux_de_tableau(tableau) == []
    assert extraire_sections(tableau) == [("Introduction", "Un paragraphe de texte courant.")]
