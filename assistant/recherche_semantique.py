"""Reclassement par le sens (embeddings) des candidats BM25, et recherche hybride (étape 3 du lecteur).

Un embedding est une liste de nombres qui résume le sens d'un texte : deux textes qui parlent de la même
chose ont des vecteurs proches, même sans mot en commun. Le modèle `bge-m3` (multilingue) tourne en local
avec Ollama (`ollama pull bge-m3`).

Sur un processeur sans carte graphique, calculer un vecteur prend environ 2 secondes : embarquer les
10 000 passages du corpus prendrait des heures. On procède donc en deux temps :
1. BM25 propose les `candidats` passages les plus proches par les mots (30 par défaut) ;
2. les embeddings reclassent seulement ces candidats (méthode « semantique »), ou sont fusionnés avec le
   rang BM25 par rangs réciproques (méthode « hybride »).

Les vecteurs calculés sont gardés dans `data/rapports/embeddings-cache.npz` (non versionné) : un passage
n'est jamais embarqué deux fois.
"""

import json
import time
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

from assistant.lecteur_rapport import rechercher

URL_EMBED = "http://localhost:11434/api/embed"
MODELE_EMBED = "bge-m3"
DOSSIER = Path("data/rapports")
CARACTERES_MAX = 1000  # un passage de tableau peut être très long : on borne le texte envoyé
TAILLE_LOT = 8
CANDIDATS = 30
CONSTANTE_RRF = 60  # valeur usuelle de la fusion par rangs réciproques


def embarquer(textes, modele=MODELE_EMBED, url=URL_EMBED, delai=600):
    """Vecteurs (un par texte) calculés par Ollama."""
    corps = json.dumps({"model": modele, "input": [t[:CARACTERES_MAX] for t in textes],
                        "truncate": True, "keep_alive": "10m"}).encode("utf-8")
    requete = urllib.request.Request(url, data=corps, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(requete, timeout=delai) as reponse:
            return json.loads(reponse.read().decode("utf-8"))["embeddings"]
    except (urllib.error.URLError, KeyError, json.JSONDecodeError) as erreur:
        raise RuntimeError(f"Ollama indisponible ou modèle {modele} absent : {erreur}") from erreur


def _normaliser(matrice):
    matrice = np.asarray(matrice, dtype=np.float32)
    normes = np.linalg.norm(matrice, axis=-1, keepdims=True)
    return matrice / np.where(normes == 0, 1, normes)


class CacheVecteurs:
    """Vecteurs déjà calculés, indexés par « société|identifiant du passage », sauvegardés sur disque."""

    def __init__(self, chemin=DOSSIER / "embeddings-cache.npz", embedder=embarquer, journal=None):
        self.chemin, self.embedder, self.journal = Path(chemin), embedder, journal
        self.vecteurs = {}
        if self.chemin.exists():
            with np.load(self.chemin) as f:
                self.vecteurs = {cle: f[cle] for cle in f.files}
        self._depuis_sauvegarde = 0

    @staticmethod
    def cle(passage):
        return f"{passage.get('societe', '')}|{passage['id']}"

    def sauver(self):
        self.chemin.parent.mkdir(parents=True, exist_ok=True)
        np.savez(self.chemin, **self.vecteurs)
        self._depuis_sauvegarde = 0

    def vecteurs_de(self, passages):
        """Vecteurs normalisés des passages (calculés par lots seulement pour ceux qui manquent)."""
        manquants = [p for p in passages if self.cle(p) not in self.vecteurs]
        debut = time.time()
        for i in range(0, len(manquants), TAILLE_LOT):
            lot = manquants[i:i + TAILLE_LOT]
            for p, v in zip(lot, _normaliser(self.embedder([p["texte"] for p in lot]))):
                self.vecteurs[self.cle(p)] = v
            self._depuis_sauvegarde += len(lot)
            if self._depuis_sauvegarde >= 80:
                self.sauver()
                if self.journal:
                    self.journal(f"{len(self.vecteurs)} vecteurs en cache ({int(time.time() - debut)} s)")
        if manquants:
            self.sauver()
        return np.vstack([self.vecteurs[self.cle(p)] for p in passages]) if passages else np.zeros((0, 1))


_CACHE = None


def cache_par_defaut():
    global _CACHE
    if _CACHE is None:
        _CACHE = CacheVecteurs()
    return _CACHE


def _classer_semantique(question, candidats, cache, embedder):
    matrice = cache.vecteurs_de(candidats)
    q = _normaliser(embedder([question]))[0]
    scores = matrice @ q
    return [(candidats[i], float(scores[i])) for i in np.argsort(-scores)]


def rechercher_semantique(question, passages, k=6, nb_candidats=CANDIDATS, cache=None, embedder=embarquer):
    """Les k passages de plus proche sens parmi les `nb_candidats` meilleurs de BM25."""
    candidats = rechercher(question, passages, k=nb_candidats)
    if not candidats:
        return []
    cache = cache or cache_par_defaut()
    classes = _classer_semantique(question, candidats, cache, embedder)
    return [dict(p, score=s) for p, s in classes[:k]]


def rechercher_hybride(question, passages, k=6, nb_candidats=CANDIDATS, cache=None, embedder=embarquer):
    """Fusion par rangs réciproques : un passage bien classé par BM25 ET par le sens passe devant."""
    candidats = rechercher(question, passages, k=nb_candidats)
    if not candidats:
        return []
    cache = cache or cache_par_defaut()
    par_sens = [p for p, _ in _classer_semantique(question, candidats, cache, embedder)]
    scores, par_cle = {}, {}
    for liste in (candidats, par_sens):
        for rang, p in enumerate(liste, 1):
            cle = cache.cle(p)
            scores[cle] = scores.get(cle, 0.0) + 1.0 / (CONSTANTE_RRF + rang)
            par_cle.setdefault(cle, p)
    meilleurs = sorted(scores, key=scores.get, reverse=True)[:k]
    return [dict(par_cle[c], score=scores[c]) for c in meilleurs]
