"""Le marche mondial en euros depuis 1991, pour le comparer a l'Europe.

Le fonds PEA Monde n'existe que depuis mars 2025 : ses propres cours ne disent
rien des krachs. On remonte donc en deux morceaux :

  depuis octobre 2009   un vrai fonds, iShares Core MSCI World (Yahoo), frais et
      impots sur les dividendes deja payes ;
  de 1991 a 2009        le marche des 23 pays developpes de Kenneth French,
      converti en euros.

Le marche de Kenneth French compte les dividendes en entier et aucun frais :
personne n'a jamais touche ce rendement-la. Les dix-sept annees ou les deux
existent servent donc deux fois. Elles CONTROLENT le calcul : s'il ne ressemble
pas au vrai fonds, on ne montre rien d'avant 2009. Et elles donnent la RETENUE :
l'ecart annuel avec le vrai fonds, retire des annees 1991-2009 (au moins les
frais du fonds, pour ne jamais embellir).

La methode a ete essayee sur l'Europe, ou un vrai fonds existe depuis 1991 : la
retenue mesuree apres 2009 (0,32 % par an), appliquee a 1991-2009, donne 6,96 %
par an contre 7,03 % pour le fonds, et une pire chute de 56 % contre 57 %
(tests/test_pea_monde.py, sur la machine qui a les donnees du test du filtre).

Rien de tout cela n'est dans le depot. Les conditions de la bibliotheque de
Kenneth French autorisent les graphiques et les statistiques, mais interdisent de
redistribuer les donnees, meme dans un logiciel. Chaque machine telecharge donc
le fichier elle-meme, une fois, et garde son resultat dans data/pea/.
"""
from __future__ import annotations

import csv
import json
import math
import threading
import time
from datetime import date
from pathlib import Path

from .pea import Refus, _ecrire, _panne, mois_suivant, telecharger

FRENCH = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Developed_3_Factors_Daily_CSV.zip"
CHANGE = Path("config/pea_change.csv")
FRAIS = 0.0020                      # par an, frais du fonds : la retenue minimale
DEBUT_ETF = "2009-09-01"
RECOUVREMENT_MIN = 120              # mois ou les deux existent, au moins
CORRELATION_MIN = 0.95              # rendements mensuels
ECARTS = (-0.010, 0.015)            # par an, calcul moins fonds : impots, frais, petites valeurs
SEANCES_MIN = 15                    # par mois, sinon le fichier a un trou
PERIME = 400                        # jours : au-dela, on relit tout
ENTRE_DEUX_ESSAIS = 3600.0          # apres un echec : ne pas harceler un serveur d'universite


def lire_change(chemin=CHANGE) -> list:
    """[(mois, premier jour cote, dollars par euro)]"""
    with open(str(chemin), encoding="utf-8", newline="") as fh:
        lignes = [l for l in fh if not l.startswith("#")]
    return [(l["mois"], l["date"], float(l["dollars_par_euro"])) for l in csv.DictReader(lignes)]


def rendements_french(brut: bytes, change: list) -> list:
    """[(mois, rendement brut en euros)], du premier jour cote d'un mois au premier du suivant."""
    from .filtre_donnees import lire_french

    q = lire_french(brut)
    seances = [(j.strftime("%Y-%m-%d"), float(r)) for j, r in q.items()]
    if not seances:
        raise ValueError("aucun rendement dans le fichier de Kenneth French")
    sortie, k = [], 0
    for (m, a, ca), (_, b, cb) in zip(change, change[1:]):
        if b > seances[-1][0]:
            break
        while k < len(seances) and seances[k][0] <= a:
            k += 1
        v, n = 1.0, 0
        while k < len(seances) and seances[k][0] <= b:
            v, n, k = v * (1.0 + seances[k][1]), n + 1, k + 1
        if n < SEANCES_MIN:
            raise ValueError("%d seances seulement en %s dans le fichier de Kenneth French" % (n, m))
        sortie.append((m, v * ca / cb - 1.0))
    return sortie


def rendements_fonds(jours: dict) -> list:
    """Les memes mois, pour un fonds : de sa premiere cloture du mois a la premiere du suivant."""
    premieres = {}
    for j in sorted(jours):
        premieres.setdefault(j[:7], j)
    mois = sorted(premieres)
    if mois and int(premieres[mois[0]][8:]) > 5:
        mois = mois[1:]                             # ne en cours de mois
    sortie = []
    for a, b in zip(mois, mois[1:]):
        if mois_suivant(a) != b:
            raise ValueError("aucun cours en %s" % mois_suivant(a))
        sortie.append((a, jours[premieres[b]] / jours[premieres[a]] - 1.0))
    return sortie


def controler(french: list, fonds: list) -> dict:
    """Le calcul d'avant 2009 ressemble-t-il au vrai fonds, la ou les deux existent ?"""
    f = dict(fonds)
    X = [(math.log(1.0 + r), math.log(1.0 + f[m])) for m, r in french if m in f]
    n = len(X)
    if n < RECOUVREMENT_MIN:
        return {"ok": False, "mois": n, "raison": "%d mois en commun, il en faut %d" % (n, RECOUVREMENT_MIN)}
    ma, mb = sum(a for a, _ in X) / n, sum(b for _, b in X) / n
    saa, sbb = sum((a - ma) ** 2 for a, _ in X), sum((b - mb) ** 2 for _, b in X)
    c = {"mois": n, "correlation": sum((a - ma) * (b - mb) for a, b in X) / math.sqrt(saa * sbb),
         "ecart": 12.0 * (ma - mb), "raison": None}
    if c["correlation"] < CORRELATION_MIN:
        c["raison"] = ("correlation de %.3f avec le vrai fonds, il faut %.2f" % (c["correlation"], CORRELATION_MIN))
    elif not ECARTS[0] <= c["ecart"] <= ECARTS[1]:
        c["raison"] = "ecart de %+.2f points par an avec le vrai fonds" % (100.0 * c["ecart"])
    c["ok"] = c["raison"] is None
    c["retenue"] = max(FRAIS, c["ecart"])
    return c


def assembler(french: list, fonds: list, retenue: float) -> list:
    """Le calcul, retenue faite, jusqu'a la naissance du fonds ; le fonds ensuite."""
    k = math.exp(-retenue / 12.0)
    return [(m, (1.0 + r) * k - 1.0) for m, r in french if m < fonds[0][0]] + list(fonds)


def telecharger_french() -> bytes:
    import requests

    from .tendance_donnees import entete

    rep = requests.get(FRENCH, timeout=60, headers={"User-Agent": entete("french")})
    rep.raise_for_status()
    return rep.content


def construire(indices, lire_zip=telecharger_french, lire_fonds=telecharger, change=None) -> dict:
    """Assemble la serie. Sans le vrai fonds, rien ; sans French ou s'il rate le controle, rien avant 2009."""
    fonds, symbole, panne = None, None, None
    for symbole in indices:
        try:
            fonds = rendements_fonds(lire_fonds(symbole, DEBUT_ETF)["jours"])
            if len(fonds) < RECOUVREMENT_MIN:
                raise ValueError("historique trop court")
            break
        except Exception as exc:                    # reseau, symbole inconnu : place suivante
            fonds, panne = None, panne or _panne(exc)
    if fonds is None:
        raise RuntimeError(panne or "aucun cours du fonds mondial")
    d = {"symbole": symbole, "fonds_depuis": fonds[0][0], "controle": None, "raison": None, "lignes": fonds}
    try:
        french = rendements_french(lire_zip(), change or lire_change())
        d["controle"] = controler(french, fonds)
        d["raison"] = d["controle"]["raison"]
        if d["controle"]["ok"]:
            d["lignes"] = assembler(french, fonds, d["controle"]["retenue"])
    except Exception as exc:                        # le site, le format : le reste marche quand meme
        d["raison"] = _panne(exc).replace("Yahoo", "le site de Kenneth French")
    d["complet"] = d["raison"] is None
    return d


class Monde:
    """La serie mondiale, gardee sur disque, construite en tache de fond la premiere fois."""

    def __init__(self, indices, chemin, construire=construire, horloge=time.time, fond=True):
        self.indices, self.chemin = list(indices), Path(chemin)
        self._construire, self._horloge, self._fond = construire, horloge, fond
        self._verrou = threading.Lock()
        self._d = None
        self._lu = self._en_cours = False
        self._essai = None
        self._panne = None

    def _charger(self) -> None:
        if self._lu:
            return
        self._lu = True
        try:
            d = json.loads(self.chemin.read_text(encoding="utf-8"))
            lignes = [(str(m), float(r)) for m, r in d["lignes"]]
            if not lignes or any(mois_suivant(a[0]) != b[0] for a, b in zip(lignes, lignes[1:])):
                raise ValueError
            self._d = dict(d, lignes=lignes, complet=bool(d["complet"]))
        except (OSError, ValueError, KeyError, TypeError):
            self._d = None                          # absent ou abime : on le refait

    def lire(self) -> dict:
        with self._verrou:
            self._charger()
            t = self._horloge()
            vieux = self._d and (date.fromtimestamp(t) - date.fromisoformat(self._d["lignes"][-1][0] + "-01")).days > PERIME
            a_faire = self._d is None or not self._d["complet"] or vieux
            lancer = (a_faire and not self._en_cours
                      and (self._essai is None or t - self._essai >= ENTRE_DEUX_ESSAIS))
            if lancer:
                self._en_cours, self._essai = True, t
        if lancer:
            if self._fond:
                threading.Thread(target=self._refaire, name="historique-monde", daemon=True).start()
            else:
                self._refaire()
        with self._verrou:
            d = self._d or {}
            return {"lignes": d.get("lignes"), "complet": bool(d.get("complet")), "en_cours": self._en_cours,
                    "raison": self._panne or d.get("raison"), "controle": d.get("controle")}

    def _refaire(self) -> None:
        try:
            d = self._construire(self.indices)
            with self._verrou:
                # Une serie complete ne se remplace pas par une serie amputee.
                if d["complet"] or not (self._d and self._d["complet"]):
                    self._d = d
                self._panne = None
            try:
                _ecrire(self.chemin, json.dumps(self._d))
            except (OSError, Refus):
                pass                                # garde en memoire
        except Exception as exc:                    # jamais fatal : la page montre l'Europe seule
            with self._verrou:
                self._panne = _panne(exc)
        finally:
            with self._verrou:
                self._en_cours = False
