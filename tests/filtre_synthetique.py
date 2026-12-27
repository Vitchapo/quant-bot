"""Les 16 fichiers bruts du test du filtre, FABRIQUES aux formats des vraies sources.

Aucune vraie donnee. Les cours viennent de filtre.synthetique() ; ils sont
passes en dollars avec un change fabrique, puis ecrits comme les ecrivent
Yahoo, la Reserve federale, FRED et Kenneth French. `modifier` permet a un test
d'abimer une serie avant l'ecriture.
"""
from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from quantbot import filtre as F
from quantbot import filtre_donnees as D

JOURS = pd.bdate_range("1990-01-02", "2026-12-24")
MOIS_COURTS = {v: k for k, v in D.MOIS_ANGLAIS.items()}


def change_fabrique(graine: int = 5) -> pd.Series:
    """Dollars par euro : une marche au hasard bornee, de 1,00 a 1,30."""
    rng = np.random.default_rng(graine)
    x = np.cumsum(rng.normal(0.0, 0.004, len(JOURS)))
    return pd.Series(1.15 + 0.15 * np.sin(x), index=JOURS)


def yahoo(ajuste: pd.Series, rendement: float = 0.025) -> bytes:
    """Un fichier Yahoo : un dividende chaque 15 decembre, cours et cours ajuste."""
    i = ajuste.index
    noel = (i.month == 12) & (i.day >= 15) & ~((i.shift(-1, freq="B").month == 12) & (i.shift(-1, freq="B").day >= 15))
    facteur = np.cumprod(np.where(noel, 1.0 + rendement, 1.0))
    cours = ajuste.to_numpy() / (facteur / facteur[-1])
    ts = [int((t + pd.Timedelta(hours=9, minutes=30)).tz_localize("America/New_York").timestamp()) for t in i]
    return json.dumps({"chart": {"result": [{
        "meta": {"exchangeTimezoneName": "America/New_York"}, "timestamp": ts,
        "indicators": {"quote": [{"close": [float(x) for x in cours]}],
                       "adjclose": [{"adjclose": [float(x) for x in ajuste]}]}}], "error": None}}).encode("utf-8")


def fed(marks: pd.Series) -> bytes:
    L = ["", "           GERMANY -- SPOT EXCHANGE RATE, DM/US$", "           -------------------------------------", ""]
    for t in pd.bdate_range("1990-01-01", "1998-12-31"):
        v = "ND" if t not in marks.index or (t.month, t.day) in ((1, 1), (12, 25)) else "%.4f" % marks[t]
        L.append("%2d-%s-%02d%39s" % (t.day, MOIS_COURTS[t.month], t.year % 100, v))
    return "\r\n".join(L).encode("latin-1")


def fred(nom: str, s: pd.Series, vides=()) -> bytes:
    return ("observation_date,%s\n" % nom + "".join(
        "%s,%s\n" % (t.strftime("%Y-%m-%d"), "." if t in vides else "%.10f" % v) for t, v in s.items())).encode("utf-8")


def french(rendements: pd.Series) -> bytes:
    """Rendements en %, deux decimales, comme la vraie base ; un pied de page."""
    L = ["This file was created using the 202610 Bloomberg database.",
         "Missing data are indicated by -99.99.", "", ",Mkt-RF,SMB,HML,RF"]
    L += ["%s,%7.2f,%7.2f,%7.2f,%7.3f" % (t.strftime("%Y%m%d"), 100 * r - 0.01, 0.1, -0.1, 0.01)
          for t, r in rendements.items()]
    L += ["", "Copyright 2026 Eugene F. Fama and Kenneth R. French"]
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("Europe_3_Factors_Daily.csv", "\r\n".join(L))
    return b.getvalue()


def series(graine: int = 1, effet: float = 1.0) -> dict:
    """Tout ce qui sera ecrit, sous forme de series, pour qu'un test puisse l'abimer."""
    europe, pays, _ = F.synthetique(graine, effet=effet, fin="2026-12-24")
    c = change_fabrique()
    s = {D.VANGUARD: europe * c.reindex(europe.index)}
    for p, x in pays.items():
        s["yahoo_%s.json" % p] = x * c.reindex(x.index)
    amundi = europe[europe.index >= "2019-05-20"]
    s[D.AMUNDI] = amundi * 0.25
    r = s[D.VANGUARD] / s[D.VANGUARD].shift(1) - 1.0
    r = r[(r.index >= "1990-07-02") & (r.index <= "2026-10-30")]
    s[D.FRENCH] = r + 0.006 / 261                       # les frais et impots que le fonds paie en plus
    s[D.MARK] = (D.MARKS_PAR_EURO / c)[c.index < "1999-01-01"]
    s[D.EURO] = c[c.index >= "1999-01-04"]
    s[D.TAUX] = pd.Series(3.0, index=pd.date_range("1960-01-01", "2026-11-01", freq="MS"))
    return s


def octets(s: dict) -> dict:
    out = {}
    for f, x in s.items():
        source = D.FICHIERS[f][1]
        out[f] = (yahoo(x) if source == "yahoo" else fed(x) if source == "fed" else french(x) if source == "french"
                  else fred("DEXUSEU" if f == D.EURO else "IR3TIB01DEM156N", x))
    return out


def ecrire(dossier: Path, fichiers: dict) -> None:
    Path(dossier).mkdir(parents=True, exist_ok=True)
    for f, b in fichiers.items():
        (Path(dossier) / f).write_bytes(b)


#: Un protocole aux cases vides, avec les seuls passages dont les scripts ont besoin.
PROTOCOLE = "\n".join([
    "# Protocole du filtre fabrique pour les tests", "",
    "### Les donnees", "", "*(Tableau rempli par `scripts/donnees_filtre.py`, avant le commit.)*", "",
    "| # | crit\u00e8re | mesure | seuil | r\u00e9sultat |", "|---|---|---|---|---|",
    "| 1 | l'effet existe | r\u00e9gression | pente > 0, t > 2,5 | |",
    "| 2 | partout, pas sur un seul march\u00e9 | pays par pays | tous sauf deux | |",
    "| 3 | mieux que garder moins de fonds | alpha | t > 2,5 | |",
    "| 4 | test du hasard | 1 000 calendriers | p < 0,005 | |",
    "| 5 | net, dans un PEA chez BoursoBank | alpha | t > 2,5 | |", "",
    "| # | \u00e9tape | fait le |", "|---|---|---|",
    "| 2 | relire, valider, committer et pousser ce protocole | |",
    "| 3 | lancer le test **une seule fois**, remplir la colonne \u00ab r\u00e9sultat \u00bb, committer | |",
    "| 4 | appliquer la d\u00e9cision | |", ""])
