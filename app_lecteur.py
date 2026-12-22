"""Interface du lecteur de rapports annuels : une question, une réponse sourcée, les passages retrouvés.

Lancement (depuis la racine du dépôt, Ollama lancé pour le modèle local) :
    streamlit run app_lecteur.py

Les rapports se construisent d'abord avec `python -m assistant.construire_rapports --tout`.
Cette interface tourne en local : elle a besoin d'Ollama (ou d'une clé ANTHROPIC_API_KEY pour Claude).
Projet pédagogique : ce n'est pas un conseil en investissement.
"""

import json
import os
from pathlib import Path

import streamlit as st

from assistant.lecteur_rapport import (ABSENT, appeler_claude, appeler_ollama, charger_corpus,
                                       repondre_avec_extraits)

DOSSIER = Path("data/rapports")
QUESTIONS = Path("assistant/questions_evaluation.json")
MOTEURS = {"Modèle local (Ollama, qwen2.5:3b)": appeler_ollama, "Claude Haiku (clé d'API requise)": appeler_claude}


@st.cache_resource(show_spinner="Chargement des rapports...")
def corpus():
    return charger_corpus(DOSSIER)


def exemples(slug, nombre=4):
    """Quelques questions du jeu d'évaluation pour la société choisie."""
    if not QUESTIONS.exists():
        return []
    questions = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    return [q["question"] for q in questions if q.get("rapport") == slug and q["type"] != "refus"][:nombre]


def main():
    st.set_page_config(page_title="Lecteur de rapports annuels", page_icon="📄", layout="wide")
    st.title("Lecteur de rapports annuels")
    st.caption("Projet pédagogique. Ce n'est pas un conseil en investissement. "
               "Les réponses viennent uniquement des passages du rapport, et un chiffre absent de ces passages fait refuser la réponse.")

    if not (DOSSIER / "index.json").exists():
        st.error("Aucun rapport construit. Lancez d'abord : python -m assistant.construire_rapports --tout")
        return
    passages = corpus()
    societes = {p["societe"]: p["societe_nom"] for p in passages}

    colonne_gauche, colonne_droite = st.columns([1, 2])
    with colonne_gauche:
        slug = st.selectbox("Société", list(societes), format_func=societes.get)
        moteur = st.radio("Moteur de rédaction", list(MOTEURS))
        if moteur.startswith("Claude") and not os.environ.get("ANTHROPIC_API_KEY"):
            st.warning("ANTHROPIC_API_KEY n'est pas définie : choisissez le modèle local.")
        for exemple in exemples(slug):
            if st.button(exemple, key=f"ex-{exemple}"):
                st.session_state["question"] = exemple
    with colonne_droite:
        question = st.text_input("Votre question", key="question",
                                 placeholder=f"Quel est le chiffre d'affaires de {societes[slug]} en 2025 ?")
        if st.button("Répondre", type="primary") and question.strip():
            # La société choisie est ajoutée à la question si elle n'y figure pas, pour limiter la recherche à son rapport.
            texte = question if societes[slug].lower() in question.lower() else f"{question} ({societes[slug]})"
            with st.spinner("Recherche des passages et rédaction de la réponse..."):
                try:
                    resultat = repondre_avec_extraits(texte, passages, appel=MOTEURS[moteur])
                except RuntimeError as erreur:
                    st.error(f"Le moteur de rédaction est indisponible : {erreur}")
                    return
            if resultat["reponse"] == ABSENT:
                st.info(ABSENT)
            elif resultat["reponse"].startswith("Réponse non vérifiable"):
                st.warning(resultat["reponse"])
            else:
                st.success(resultat["reponse"])
            if resultat["sources"]:
                st.markdown("**Sections consultées :** " + " ; ".join(resultat["sources"]))
            with st.expander(f"Passages retrouvés ({len(resultat['extraits'])})"):
                for i, extrait in enumerate(resultat["extraits"], 1):
                    st.markdown(f"**{i}. {extrait['section']}**")
                    st.write(extrait["texte"])


if __name__ == "__main__":
    main()
