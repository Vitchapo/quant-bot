"""L'indice du copilote PEA sur 35 ans : ses courbes, ses chutes, et ce que des
versements mensuels y seraient devenus.

La question posee est "a la louche, ce placement est-il interessant ?". Une
courbe qui commence en 2019, a la naissance du fonds PEA, repondrait toujours
oui : elle ne contient ni 2000-2003 ni 2007-2009. On part donc de juillet 1991.

D'ou viennent les chiffres
--------------------------
  1991 a novembre 2026   docs/filtre_sortie_brute.txt : les rendements mensuels du
      test du filtre. Le fonds europeen de Vanguard, dividendes reinvestis, frais
      du fonds compris, converti en euros ; et le taux a 3 mois, sans risque.
      C'est la seule serie longue deja controlee et scellee, et elle est dans le
      depot : aucun telechargement, le serveur l'a aussi.
  ensuite                le fonds PEA lui-meme (Yahoo) prend le relais ; le taux
      sans risque est prolonge au dernier connu.
  un an, cinq ans        le fonds PEA, jour par jour. Sans Yahoo, un point par mois.

Rien ici ne predit quoi que ce soit : ce sont des faits passes, remis en ordre.
"""
from __future__ import annotations

import math
import re
from bisect import bisect_right
from datetime import date, timedelta
from pathlib import Path

from .pea import MOIS_LONGS, NB, euros, jour_fr, mois_long, mois_suivant

SOURCE = Path("docs/filtre_sortie_brute.txt")
RELAIS = "2026-12"                  # premier mois qui n'est plus dans le test
MISE = 10000.0
QUOTIDIENNES = (1, 5)               # en annees : assez court pour un point par seance
MENSUELLES = (10,)
#: Au-dela de 15 ans, 35 ans d'histoire ne contiennent meme plus deux periodes
#: separees : un "0 % de perte sur 20 ans" ne reposerait sur presque rien.
DUREES = (1, 5, 10, 15)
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


def points(source: list, jours: dict = None):
    """La valeur au debut de chaque mois : [(date, fonds, sans risque)], et le point du jour.

    Le rendement du mois m va de sa premiere cloture a la premiere du mois
    suivant : 425 rendements font 426 points.
    """
    P = [(source[0][0] + "-01", 1.0, 1.0)]
    for m, r, c in source:
        _, v, k = P[-1]
        P.append((mois_suivant(m) + "-01", v * (1.0 + r), k * (1.0 + c)))
    relais, taux = P[-1], source[-1][2]
    premieres = {}
    for j in sorted(jours or {}):
        premieres.setdefault(j[:7], j)
    depart = premieres.get(relais[0][:7])
    if depart is None:
        return P, None
    m, n = relais[0][:7], 0
    while mois_suivant(m) in premieres:
        m, n = mois_suivant(m), n + 1
        P.append((m + "-01", relais[1] * jours[premieres[m]] / jours[depart], relais[2] * (1.0 + taux) ** n))
    fin = max(jours)
    if fin <= premieres[m]:
        return P, None
    part = (date.fromisoformat(fin) - date.fromisoformat(premieres[m])).days / 30.4375
    return P, (fin, relais[1] * jours[fin] / jours[depart], relais[2] * (1.0 + taux) ** (n + part))


def _sans_risque(P: list, jours: list) -> list:
    """La valeur sans risque a des dates quelconques, entre deux debuts de mois."""
    X = [date.fromisoformat(p[0]).toordinal() for p in P]
    Y = [math.log(p[2]) for p in P]
    sortie = []
    for j in jours:
        x = date.fromisoformat(j).toordinal()
        i = min(max(bisect_right(X, x) - 1, 0), len(X) - 2)
        sortie.append(math.exp(Y[i] + (Y[i + 1] - Y[i]) * (x - X[i]) / (X[i + 1] - X[i])))
    return sortie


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


def _pct(x: float, d: int = 1, signe: bool = True) -> str:
    return (("%+.*f" if signe else "%.*f") % (d, 100.0 * x)).replace(".", ",") + NB + "%"


def _attente(debut: str, fin: str) -> str:
    n = int(round((date.fromisoformat(fin) - date.fromisoformat(debut)).days / 30.4375))
    ans, mois = divmod(n, 12)
    t = ([] if not ans else ["%d an%s" % (ans, "s" if ans > 1 else "")]) + ([] if not mois else ["%d mois" % mois])
    return " et ".join(t) or "moins d'un mois"


def _rond(x: float) -> float:
    """A la louche : trois chiffres suffisent pour une somme."""
    return round(x, -2) if x >= 10000 else round(x, -1)


def _phrase(intro: str, p: dict) -> str:
    quand = jour_fr if p["pas"] == "jour" else (lambda j: mois_long(j[:7]))
    chute = p["chute"]
    t = ("%s, %s sont devenus %s : %s%s, contre %s sans risque."
         % (intro, euros(MISE), euros(_rond(MISE * p["indice"][-1] / p["indice"][0])), _pct(p["par_an"]),
            "" if p["ans"] == 1 else " par an", _pct(p["par_an_sans_risque"])))
    t += (" Pire chute : -%s, de %s a %s." if p["pas"] == "mois" else " Pire chute : -%s, du %s au %s.") % (
        _pct(chute["taille"], 0, signe=False), quand(chute["sommet"]), quand(chute["creux"]))
    if chute["retour"] is None:
        return t + " Le niveau d'avant n'est pas encore revenu."
    return t + " Retour au niveau d'avant %s, %s apres le sommet." % (
        ("en " if p["pas"] == "mois" else "le ") + quand(chute["retour"]), _attente(chute["sommet"], chute["retour"]))


def _periode(intro: str, ans, pas: str, dates: list, indice: list, taux: list) -> dict:
    p = {"ans": ans, "pas": pas, "dates": dates,
         "indice": [round(MISE * v / indice[0], 1) for v in indice],
         "sans_risque": [round(MISE * k / taux[0], 1) for k in taux],
         "chute": pire_chute(dates, indice),
         "par_an": _par_an(dates[0], dates[-1], indice[-1] / indice[0]),
         "par_an_sans_risque": _par_an(dates[0], dates[-1], taux[-1] / taux[0])}
    p["phrase"] = _phrase(intro, p)
    return p


def periodes(source: list, jours: dict = None) -> dict:
    P, queue = points(source, jours)
    tous = P + ([queue] if queue else [])
    d = {}
    for ans in QUOTIDIENNES + MENSUELLES + ("tout",):
        intro = ("Depuis %s" % mois_long(P[0][0][:7]) if ans == "tout"
                 else "Sur un an" if ans == 1 else "Sur %d ans" % ans)
        if ans in QUOTIDIENNES and jours:
            fin = date.fromisoformat(max(jours))
            debut = (fin - timedelta(days=int(round(365.25 * ans)))).isoformat()
            if min(jours) <= debut:
                J = [j for j in sorted(jours) if j >= debut]
                d[str(ans)] = _periode(intro, ans, "jour", J, [jours[j] for j in J], _sans_risque(tous, J))
                continue
        # `ans` annees avant le dernier debut de mois, et jusqu'au point du jour.
        k = 0 if ans == "tout" else max(0, len(P) - 1 - 12 * ans)
        X = tous[k:]
        d[str(ans)] = _periode(intro, ans, "mois", [x[0] for x in X], [x[1] for x in X], [x[2] for x in X])
    return d


def durees(source: list, jours: dict, depart: float, mensuel: float) -> list:
    """Ce que `depart` puis `mensuel` par mois seraient devenus, pour CHAQUE mois de depart possible.

    Un versement par debut de mois, place aussitot et en entier. Le dernier
    versement travaille un mois, le premier toute la duree.
    """
    P, _ = points(source, jours)
    sortie = []
    for ans in DUREES:
        n = 12 * ans
        if len(P) <= n:
            continue
        verse = depart + mensuel * (n - 1)
        fins = []
        for c in (1, 2):                            # le fonds, puis le sans-risque
            V = [p[c] for p in P]
            S = [0.0]
            for v in V:
                S.append(S[-1] + 1.0 / v)           # S[j] : somme des 1/V avant j
            fins.append([V[i + n] * (depart / V[i] + mensuel * (S[i + n] - S[i + 1]))
                         for i in range(len(V) - n)])
        F, K = fins
        ordre = sorted(range(len(F)), key=lambda i: F[i])
        milieu = ordre[len(ordre) // 2]
        sortie.append({"ans": ans, "departs": len(F), "verse": verse,
                       "pire": F[ordre[0]], "pire_depart": P[ordre[0]][0][:7],
                       "milieu": F[milieu], "meilleur": F[ordre[-1]], "meilleur_depart": P[ordre[-1]][0][:7],
                       "en_perte": sum(f < verse for f in F) / len(F),
                       "sans_risque_mieux": sum(k > f for f, k in zip(F, K)) / len(F)})
    return sortie


def resume(jours: dict = None, depart: float = 0.0, mensuel: float = 0.0, source=SOURCE) -> dict:
    """Tout ce que la page montre. Sans montants regles : 100 euros par mois."""
    if depart + mensuel <= 0:
        depart = mensuel = 100.0
    lignes = lire_source(source)
    return {"ok": True, "depuis": lignes[0][0], "mise": MISE, "depart": depart, "mensuel": mensuel,
            "periodes": periodes(lignes, jours), "durees": durees(lignes, jours, depart, mensuel)}
