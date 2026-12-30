"""Le marche mondial en euros depuis 1991, pour le comparer a l'Europe.

Le fonds PEA Monde n'existe que depuis mars 2025 : ses propres cours ne disent
rien des krachs. On remonte donc en deux morceaux :

  depuis octobre 2009   un vrai fonds, iShares Core MSCI World (Yahoo), frais et
      impots sur les dividendes deja payes ;
  de 1991 a 2009        l'indice officiel. MSCI donne son rendement annee par
      annee (OFFICIEL). Entre deux fins d'annee, la forme de la courbe vient du
      marche des 23 pays developpes de Kenneth French, jour par jour. Le tout
      converti en euros, moins les frais du fonds.

Une premiere version, le 29 decembre 2026, se passait des chiffres officiels :
elle retirait au marche de Kenneth French l'ecart mesure avec le vrai fonds apres
2009. Or ce marche compte aussi les petites valeurs, qui ont fait moins bien que
l'indice de 1992 a 1998 et mieux de 1999 a 2009. Essayee sur l'Europe, elle
tombait juste parce que ces deux erreurs s'y compensent. Sur le monde, elle
donnait 7,97 % par an depuis 1999 quand la fiche de MSCI dit 7,31 %, et une pire
chute de 52 % au lieu de 59 %. La comparaison avec cette fiche fait maintenant
partie du controle (FICHE).

La methode actuelle, essayee sur l'Europe (tests/test_pea_monde.py, la ou sont les
donnees du test du filtre) : 5,47 % par an depuis 1999, contre 5,52 % sur la fiche
de MSCI et 5,56 % pour le vrai fonds ; pire chute de 56,7 % contre 57,1 %.

Rien de tout cela n'est dans le depot, sauf les dix-neuf rendements annuels. Les
conditions de la bibliotheque de Kenneth French autorisent les graphiques et les
statistiques, mais interdisent de redistribuer les donnees, meme dans un
logiciel. Chaque machine telecharge donc le fichier elle-meme, une fois, et garde
son resultat dans data/pea/.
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
METHODE = 2                         # un historique garde sur disque par une autre methode se refait
#: Le MSCI World, annee civile par annee civile : en dollars, dividendes reinvestis, impots
#: sur ces dividendes deduits. Liste publique (alphacubator.com, WORLD.X), recoupee avec les
#: rendements bruts de Wikipedia, plus hauts de 0,3 a 0,8 point chaque annee comme il se doit,
#: et avec les fiches de MSCI pour 2008 et 2009.
OFFICIEL = {1991: 0.1828, 1992: -0.0523, 1993: 0.2250, 1994: 0.0508, 1995: 0.2072, 1996: 0.1348, 1997: 0.1576,
            1998: 0.2434, 1999: 0.2493, 2000: -0.1318, 2001: -0.1682, 2002: -0.1989, 2003: 0.3311, 2004: 0.1472,
            2005: 0.0949, 2006: 0.2007, 2007: 0.0904, 2008: -0.4071, 2009: 0.2999}
#: La fiche de MSCI en euros (dividendes nets) : 7,31 % par an du 31 decembre 1998 au 30 novembre 2026.
FICHE = ("1999-01", "2026-11", 0.0731)
FICHE_TOLERANCE = 0.0035            # par an : frais du fonds, un jour ou deux de decalage au bord
FRAIS = 0.0020                      # par an, frais du fonds, retires des annees sans vrai fonds
DEBUT_ETF = "2009-09-01"
RECOUVREMENT_MIN = 120              # mois ou les deux existent, au moins
CORRELATION_MIN = 0.95              # rendements mensuels
ECARTS = (-0.010, 0.015)            # par an, calcul moins fonds : impots, frais, petites valeurs
SEANCES_MIN = 15                    # par mois, sinon le fichier a un trou
SEANCES_AN_MIN = 240                # par annee civile, pareil
RECALAGE_MAX = 0.08                 # sur une annee : au-dela, ce n'est pas le meme marche
PERIME = 400                        # jours : au-dela, on relit tout
ENTRE_DEUX_ESSAIS = 3600.0          # apres un echec : ne pas harceler un serveur d'universite


def lire_change(chemin=CHANGE) -> list:
    """[(mois, premier jour cote, dollars par euro)]"""
    with open(str(chemin), encoding="utf-8", newline="") as fh:
        lignes = [l for l in fh if not l.startswith("#")]
    return [(l["mois"], l["date"], float(l["dollars_par_euro"])) for l in csv.DictReader(lignes)]


def lire_seances(brut: bytes) -> list:
    """[(jour, rendement en dollars)] : le marche de Kenneth French, petites valeurs et dividendes compris."""
    from .filtre_donnees import lire_french

    seances = [(j.strftime("%Y-%m-%d"), float(r)) for j, r in lire_french(brut).items()]
    if not seances:
        raise ValueError("aucun rendement dans le fichier de Kenneth French")
    return seances


def recaler(seances: list, officiel: dict) -> tuple:
    """Fait finir chaque annee civile exactement ou finit l'indice officiel. Rend (seances, {annee: correction})."""
    annees = {}
    for j, r in seances:
        annees.setdefault(int(j[:4]), []).append(r)
    corrections, par_seance = {}, {}
    for a, cible in officiel.items():
        n = len(annees.get(a, ()))
        if n < SEANCES_AN_MIN:
            raise ValueError("%d seances seulement en %d dans le fichier de Kenneth French" % (n, a))
        k = (1.0 + cible) / math.prod(1.0 + r for r in annees[a])
        if abs(k - 1.0) > RECALAGE_MAX:
            raise ValueError("en %d, %+.1f points d'ecart avec l'indice officiel" % (a, 100.0 * (k - 1.0)))
        corrections[a], par_seance[a] = k - 1.0, k ** (1.0 / n)
    return [(j, (1.0 + r) * par_seance.get(int(j[:4]), 1.0) - 1.0) for j, r in seances], corrections


def en_euros(seances: list, change: list) -> list:
    """[(mois, rendement en euros)], du premier jour cote d'un mois au premier du suivant."""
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
    """Le marche de Kenneth French ressemble-t-il au vrai fonds, la ou les deux existent ?"""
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
    return c


def assembler(avant: list, fonds: list) -> list:
    """L'indice moins les frais, jusqu'a la naissance du fonds ; le fonds ensuite."""
    k = math.exp(-FRAIS / 12.0)
    return [(m, (1.0 + r) * k - 1.0) for m, r in avant if m < fonds[0][0]] + list(fonds)


def par_an(lignes: list, debut: str, fin: str):
    """Rendement annuel de `debut` a `fin` compris ; None si un de ces mois manque."""
    R = [r for m, r in lignes if debut <= m <= fin]
    if len(R) != 12 * (int(fin[:4]) - int(debut[:4])) + int(fin[5:7]) - int(debut[5:7]) + 1:
        return None
    return math.exp(12.0 * sum(math.log(1.0 + r) for r in R) / len(R)) - 1.0


def telecharger_french() -> bytes:
    import requests

    from .tendance_donnees import entete

    rep = requests.get(FRENCH, timeout=60, headers={"User-Agent": entete("french")})
    rep.raise_for_status()
    return rep.content


def construire(indices, lire_zip=telecharger_french, lire_fonds=telecharger, change=None, officiel=OFFICIEL,
               fiche=FICHE) -> dict:
    """Assemble la serie. Sans le vrai fonds, rien ; sans French ou s'il rate un controle, rien avant 2009."""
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
    d = {"methode": METHODE, "symbole": symbole, "fonds_depuis": fonds[0][0], "controle": None, "raison": None,
         "lignes": fonds}
    try:
        seances, change = lire_seances(lire_zip()), change or lire_change()
        c = d["controle"] = controler(en_euros(seances, change), fonds)
        if c["ok"]:
            recalees, corrections = recaler(seances, officiel)
            pire = max(corrections, key=lambda a: abs(corrections[a]))
            c["recalage"] = {"annee": pire, "correction": corrections[pire]}
            lignes = assembler(en_euros(recalees, change), fonds)
            c["fiche"] = {"depuis": fiche[0], "msci": fiche[2], "calcul": par_an(lignes, fiche[0], fiche[1])}
            if c["fiche"]["calcul"] is not None and abs(c["fiche"]["calcul"] - fiche[2]) > FICHE_TOLERANCE:
                c["raison"] = ("%.2f %% par an depuis %s, la fiche de MSCI dit %.2f %%"
                               % (100.0 * c["fiche"]["calcul"], fiche[0][:4], 100.0 * fiche[2]))
                c["ok"] = False
            else:
                d["lignes"] = lignes
        d["raison"] = c["raison"]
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
            if d["methode"] != METHODE:
                raise ValueError
            lignes = [(str(m), float(r)) for m, r in d["lignes"]]
            if not lignes or any(mois_suivant(a[0]) != b[0] for a, b in zip(lignes, lignes[1:])):
                raise ValueError
            self._d = dict(d, lignes=lignes, complet=bool(d["complet"]))
        except (OSError, ValueError, KeyError, TypeError):
            self._d = None                          # absent, abime ou d'une autre methode : on le refait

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
