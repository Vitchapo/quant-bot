"""L'Europe et le monde sur 35 ans : les courbes, les chutes, et ce que des
versements mensuels y seraient devenus.

La question posee est "a la louche, ce placement est-il interessant ?". Une
courbe qui commence en 2019 ou en 2025, a la naissance des fonds PEA, repondrait
toujours oui : elle ne contient ni 2000-2003 ni 2007-2009. On part donc de juillet
1991.

D'ou viennent les chiffres
--------------------------
  l'Europe jusqu'en novembre 2026, et le sans-risque : docs/filtre_sortie_brute.txt,
      les rendements mensuels du test du filtre. Le fonds europeen de Vanguard,
      dividendes reinvestis, frais compris, en euros ; et le taux a 3 mois. C'est
      deja controle, scelle, et dans le depot.
  le monde : pea_monde.py, telecharge par chaque machine.
  ensuite, et pour les courbes d'un et cinq ans : les fonds PEA (Yahoo) ou, quand
      ils sont trop jeunes, le fonds iShares du meme indice. Le taux sans risque
      est prolonge au dernier connu.

Les deux marches sont toujours compares sur les MEMES dates. Rien ici ne predit
quoi que ce soit : ce sont des faits passes, remis en ordre.
"""
from __future__ import annotations

import math
import re
from bisect import bisect_right
from datetime import date, timedelta
from pathlib import Path

from .pea import EUROPE, MONDE, cloture, mois_suivant

SOURCE = Path("docs/filtre_sortie_brute.txt")
RELAIS = "2026-12"                  # premier mois qui n'est plus dans le test
MISE = 10000.0
QUOTIDIENNES = (1, 5)               # en annees : assez court pour un point par seance
MENSUELLES = (10,)
#: Au-dela de 15 ans, 35 ans d'histoire ne contiennent meme plus deux periodes
#: separees : un "0 % de perte sur 20 ans" ne reposerait sur presque rien.
DUREES = (1, 5, 10, 15)
JOURS_PAR_MOIS = 30.4375
_LIGNE = re.compile(r"^\d{4}-\d\d,[01],")


def lire_source(chemin=SOURCE) -> list:
    """[(mois, rendement du fonds, rendement sans risque)], un mois apres l'autre."""
    colonnes, lignes = None, []
    for l in Path(chemin).read_text(encoding="utf-8").splitlines():
        if l.startswith("mois,"):
            colonnes = l.split(",")
        elif colonnes and _LIGNE.match(l):
            c = dict(zip(colonnes, l.split(",")))
            lignes.append((c["mois"], float(c["fonds"]), float(c["taux"])))
    if not lignes:
        raise ValueError("aucun rendement mensuel dans %s" % chemin)
    for (a, _, _), (b, _, _) in zip(lignes, lignes[1:]):
        if mois_suivant(a) != b:
            raise ValueError("il manque un mois apres %s" % a)
    return lignes


class Marche:
    """La valeur d'un marche au debut de chaque mois, et n'importe quel jour recent.

    Le rendement du mois m va de sa premiere cloture a la premiere du mois
    suivant : 425 rendements font 426 debuts de mois. Apres le dernier, les cours
    quotidiens d'un fonds prennent le relais, au premier cours du mois.
    """

    def __init__(self, rendements: list, series: list = ()):
        self.valeur = {rendements[0][0]: 1.0}       # {mois: valeur a son debut}
        for m, r in rendements:
            self.valeur[mois_suivant(m)] = self.valeur[m] * (1.0 + r)
        relais = mois_suivant(rendements[-1][0])
        # La premiere serie qui remonte assez loin : le fonds PEA, sinon l'indice.
        self.jours, self._depart, self._base = None, None, None
        for jours in series:
            premieres = {}
            for j in sorted(jours):
                premieres.setdefault(j[:7], j)
            if relais not in premieres or min(jours) >= premieres[relais]:
                continue                            # ne couvre pas le relais
            self.jours, self._depart, self._base = jours, jours[premieres[relais]], self.valeur[relais]
            m = relais
            while mois_suivant(m) in premieres:
                m = mois_suivant(m)
                self.valeur[m] = self._base * jours[premieres[m]] / self._depart
            break
        self.mois = sorted(self.valeur)

    def au(self, jour: str) -> float:
        """La valeur un jour d'apres le relais."""
        return self._base * cloture(self.jours, jour) / self._depart


class SansRisque:
    """La valeur d'un placement au taux a 3 mois, n'importe quel jour ; prolongee au dernier taux connu."""

    def __init__(self, source: list):
        self.X, self.Y = [date.fromisoformat(source[0][0] + "-01").toordinal()], [0.0]
        for m, _, c in source:
            self.X.append(date.fromisoformat(mois_suivant(m) + "-01").toordinal())
            self.Y.append(self.Y[-1] + math.log(1.0 + c))
        self.pente = math.log(1.0 + source[-1][2]) / JOURS_PAR_MOIS

    def au(self, jour: str) -> float:
        x, X, Y = date.fromisoformat(jour).toordinal(), self.X, self.Y
        if x >= X[-1]:
            return math.exp(Y[-1] + self.pente * (x - X[-1]))
        i = max(bisect_right(X, x) - 1, 0)
        return math.exp(Y[i] + (Y[i + 1] - Y[i]) * (x - X[i]) / (X[i + 1] - X[i]))


# =============================================================================
# Une periode : les courbes, et le bilan de chacune
# =============================================================================
def pire_chute(dates: list, valeurs: list) -> dict:
    """La plus forte baisse depuis un sommet, et le jour ou ce sommet est revenu (None : pas encore)."""
    sommet, pire = 0, {"taille": 0.0, "sommet": dates[0], "creux": dates[0], "retour": dates[0]}
    i_sommet = i_creux = 0
    for i, v in enumerate(valeurs):
        if v >= valeurs[sommet]:
            sommet = i
        elif 1.0 - v / valeurs[sommet] > pire["taille"]:
            pire["taille"], i_sommet, i_creux = 1.0 - v / valeurs[sommet], sommet, i
    if pire["taille"]:
        retour = next((dates[i] for i in range(i_creux, len(valeurs)) if valeurs[i] >= valeurs[i_sommet]), None)
        pire.update(sommet=dates[i_sommet], creux=dates[i_creux], retour=retour)
    return pire


def _par_an(debut: str, fin: str, rapport: float) -> float:
    """Rendement annuel moyen ; en dessous de 13 mois, le rendement tel quel."""
    ans = (date.fromisoformat(fin) - date.fromisoformat(debut)).days / 365.25
    return rapport ** (1.0 / ans) - 1.0 if ans > 1.08 else rapport - 1.0


def attente(debut: str, fin: str) -> str:
    n = int(round((date.fromisoformat(fin) - date.fromisoformat(debut)).days / JOURS_PAR_MOIS))
    ans, mois = divmod(n, 12)
    t = ([] if not ans else ["%d an%s" % (ans, "s" if ans > 1 else "")]) + ([] if not mois else ["%d mois" % mois])
    return " et ".join(t) or "moins d'un mois"


def _periode(ans, pas: str, dates: list, series: dict) -> dict:
    """`series` : {marche ou "sans_risque": valeurs}. Tout part de MISE a la premiere date."""
    p = {"ans": ans, "pas": pas, "dates": dates, "series": {}, "bilans": {}}
    for cle, V in series.items():
        p["series"][cle] = [round(MISE * v / V[0], 1) for v in V]
        b = {"valeur": round(MISE * V[-1] / V[0], 2), "par_an": _par_an(dates[0], dates[-1], V[-1] / V[0])}
        if cle != "sans_risque":
            c = pire_chute(dates, V)
            b["chute"] = dict(c, attente=attente(c["sommet"], c["retour"]) if c["retour"] else None)
        p["bilans"][cle] = b
    return p


def _mensuelle(ans, marches: dict, taux: SansRisque) -> dict:
    """Un point par debut de mois, et le dernier jour connu. Seulement les marches qui remontent assez loin."""
    fin = min(m.mois[-1] for m in marches.values())
    tous = [m for m in marches[EUROPE].mois if m <= fin]
    mois = tous if ans == "tout" else tous[-12 * ans - 1:]
    ici = {c: m for c, m in marches.items() if m.mois[0] <= mois[0]}
    dates = [m + "-01" for m in mois]
    series = {c: [m.valeur[x] for x in mois] for c, m in ici.items()}
    if all(m.jours for m in ici.values()):
        jour = min(max(m.jours) for m in ici.values())
        if jour > min(j for j in ici[EUROPE].jours if j[:7] == fin):
            dates.append(jour)
            for c, m in ici.items():
                series[c].append(m.au(jour))
    series["sans_risque"] = [taux.au(j) for j in dates]
    return _periode(ans, "mois", dates, series)


def _quotidienne(ans, quotidiens: dict, taux: SansRisque):
    """Un point par seance commune aux marches ; None si l'Europe ne remonte pas assez loin."""
    if not quotidiens.get(EUROPE):
        return None
    recent = date.fromisoformat(min(max(max(s) for s in series) for series in quotidiens.values() if series))
    debut = (recent - timedelta(days=int(round(365.25 * ans)))).isoformat()
    frais = (recent - timedelta(days=10)).isoformat()
    ici = {}
    for c, series in quotidiens.items():
        for s in series:                            # le fonds PEA d'abord, l'indice s'il est trop jeune
            if min(s) <= debut and max(s) >= frais:
                ici[c] = s
                break
    if EUROPE not in ici:
        return None
    fin = min(max(s) for s in ici.values())         # une place peut avoir un jour de retard sur l'autre
    dates = sorted(set.intersection(*(({j for j in s if debut <= j <= fin}) for s in ici.values())))
    if len(dates) < 100 * ans:
        return None                                 # les places n'ont pas les memes jours : on se rabat
    series = {c: [s[j] for j in dates] for c, s in ici.items()}
    series["sans_risque"] = [taux.au(j) for j in dates]
    return _periode(ans, "jour", dates, series)


def periodes(marches: dict, quotidiens: dict, taux: SansRisque) -> dict:
    d = {}
    for ans in QUOTIDIENNES + MENSUELLES + ("tout",):
        p = _quotidienne(ans, quotidiens, taux) if ans in QUOTIDIENNES else None
        # Un marche absent du quotidien l'est peut-etre pas du mensuel : on prend la vue la plus complete.
        m = _mensuelle(ans, marches, taux)
        d[str(ans)] = p if p and len(p["series"]) >= len(m["series"]) else m
    return d


# =============================================================================
# Tous les departs possibles, avec des versements mensuels
# =============================================================================
def _fins(V: list, n: int, depart: float, mensuel: float) -> list:
    """Pour chaque depart, la somme apres n mois : un versement par debut de mois, place aussitot en entier."""
    S = [0.0]
    for v in V:
        S.append(S[-1] + 1.0 / v)                   # S[j] : somme des 1/V avant j
    return [V[i + n] * (depart / V[i] + mensuel * (S[i + n] - S[i + 1])) for i in range(len(V) - n)]


def durees(marches: dict, taux: SansRisque, depart: float, mensuel: float) -> list:
    """Le sort de `depart` puis `mensuel` par mois, pour CHAQUE mois de depart possible, marche par marche.

    Memes departs pour tous : un marche dont l'histoire est plus courte n'est pas
    compare, il aurait l'air d'avoir echappe aux krachs.
    """
    fin = min(m.mois[-1] for m in marches.values())
    mois = [m for m in marches[EUROPE].mois if m <= fin]
    ici = {c: [m.valeur[x] for x in mois] for c, m in marches.items() if m.mois[0] <= mois[0]}
    K = [taux.au(m + "-01") for m in mois]
    sortie = []
    for ans in DUREES:
        n = 12 * ans
        if len(mois) <= n:
            continue
        verse, sr = depart + mensuel * (n - 1), _fins(K, n, depart, mensuel)
        l = {"ans": ans, "verse": verse, "departs": len(mois) - n, "marches": {}}
        for c, V in ici.items():
            F = _fins(V, n, depart, mensuel)
            ordre = sorted(range(len(F)), key=lambda i: F[i])
            l["marches"][c] = {
                "pire": F[ordre[0]], "pire_depart": mois[ordre[0]], "milieu": F[ordre[len(ordre) // 2]],
                "meilleur": F[ordre[-1]], "meilleur_depart": mois[ordre[-1]],
                "en_perte": sum(f < verse for f in F) / len(F),
                "sans_risque_mieux": sum(k > f for f, k in zip(F, sr)) / len(F)}
        if len(ici) == 2:
            E, M = (_fins(ici[c], n, depart, mensuel) for c in (EUROPE, MONDE))
            l["monde_mieux"] = sum(b > a for a, b in zip(E, M)) / len(E)
        sortie.append(l)
    return sortie


def resume(jours: dict, monde: list = None, depart: float = 0.0, mensuel: float = 0.0, source=SOURCE) -> dict:
    """Tout ce que la page montre.

    `jours` : {marche: [series quotidiennes, la preferee d'abord]}. `monde` : les
    rendements mensuels du marche mondial, ou None s'ils manquent encore. Sans
    montants regles : 100 euros par mois.
    """
    if depart + mensuel <= 0:
        depart = mensuel = 100.0
    lignes = lire_source(source)
    taux = SansRisque(lignes)
    marches = {EUROPE: Marche([(m, r) for m, r, _ in lignes], jours.get(EUROPE, ()))}
    if monde:
        # Le monde s'enchaine avec le fonds qui a servi a le construire, pas avec le fonds PEA.
        marches[MONDE] = Marche(monde, list(reversed(jours.get(MONDE, ()))))
    quotidiens = {c: s for c, s in jours.items() if s}
    return {"ok": True, "mise": MISE, "depart": depart, "mensuel": mensuel,
            "depuis": {c: m.mois[0] for c, m in marches.items()},
            "periodes": periodes(marches, quotidiens, taux), "durees": durees(marches, taux, depart, mensuel)}
