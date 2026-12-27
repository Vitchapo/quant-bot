"""Les donnees du test du filtre a 200 jours : sources, lecture, conversion en
euros, controles.

docs/protocole_filtre_200_jours.md, "Les donnees". Ce module ne calcule AUCUN
signal du filtre ni aucun rendement de la regle : il lit des fichiers bruts,
les convertit en euros et controle leur qualite. Le premier calcul du filtre
sur donnees reelles est le test.

Les fichiers bruts sont gardes tels que telecharges, octet pour octet. Leur
empreinte SHA-256 est dans le protocole quand il est commite, et le test refuse
de tourner si un fichier a change.

Sources, toutes publiques :
  Yahoo Finance       le fonds indiciel europeen de Vanguard (VEURX, ouvert en
                      juin 1990), dix fonds indiciels par pays (iShares, mars
                      1996) et le fonds PEA d'Amundi (PCEU) : cours en dollars
                      ou en euros, ajustes des dividendes verses
  Reserve federale    marks par dollar jusqu'a fin 1998 (H.10) ; dollars par
                      euro depuis (FRED, DEXUSEU)
  FRED / OCDE         taux interbancaire allemand a 3 mois (IR3TIB01DEM156N)
  Kenneth French      le marche europeen (16 pays), dividendes compris, en
                      dollars : controle independant du fonds de Vanguard
"""
from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd

from quantbot.filtre import DEBUT_JUGE, DEBUT_PAYS, FIN_JUGE, MOYENNE, PAYS
from quantbot.tendance_donnees import sha256

DOSSIER = Path("data/filtre")
BRUT = DOSSIER / "brut"
MANIFESTE = DOSSIER / "manifeste.csv"
CHAMPS_MANIFESTE = ("fichier", "role", "adresse", "telecharge_utc", "octets", "sha256")

_YAHOO = ("https://query1.finance.yahoo.com/v8/finance/chart/%s?period1=631152000&period2=1893456000"
          "&interval=1d&events=div%%2Csplits&includeAdjustedClose=true")
_FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=%s"
VANGUARD, AMUNDI = "yahoo_VEURX.json", "yahoo_PCEU_PA.json"
FRENCH = "french_Europe_3_Factors_Daily_CSV.zip"
MARK, EURO, TAUX = "fed_dat96_ge.txt", "fred_DEXUSEU.csv", "fred_IR3TIB01DEM156N.csv"
#: fichier -> (role, source, adresse)
FICHIERS = {VANGUARD: ("fonds europeen de Vanguard", "yahoo", _YAHOO % "VEURX")}
FICHIERS.update({"yahoo_%s.json" % p: ("fonds par pays", "yahoo", _YAHOO % p) for p in PAYS})
FICHIERS.update({
    AMUNDI: ("fonds PEA d'Amundi (information)", "yahoo", _YAHOO % "PCEU.PA"),
    FRENCH: ("marche europeen, controle", "french",
             "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/Europe_3_Factors_Daily_CSV.zip"),
    MARK: ("marks par dollar, 1990-1998", "fed", "https://www.federalreserve.gov/releases/h10/hist/dat96_ge.txt"),
    EURO: ("dollars par euro, depuis 1999", "fred", _FRED % "DEXUSEU"),
    TAUX: ("taux interbancaire allemand a 3 mois", "fred", _FRED % "IR3TIB01DEM156N"),
})
OPTIONNELS = (AMUNDI,)          # une information en moins, rien d'autre
MARKS_PAR_EURO = 1.95583
MOIS_ANGLAIS = {m: i + 1 for i, m in enumerate(
    ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"))}

# -- controles -------------------------------------------------------------------
DEBUT_VANGUARD = pd.Timestamp("1990-07-31")     # premier cours, au plus tard
DEBUT_PAYS_MAX = pd.Timestamp("1996-04-30")
FIN_MIN = pd.Timestamp("2026-12-01")            # la sortie du mois de detention de novembre 2026
TROU_MAX = 5                                    # jours ouvres sans cotation
FIGE_MAX = {"fonds": 5, "pays": 10}             # cours identiques de suite ; les fonds par pays
                                                # s'echangeaient peu dans les annees 1990
SAUT_MAX, SIGMAS_MAX = 0.15, 10.0               # un saut plus grand doit se voir ailleurs
CORRELATION_MIN = 0.95                          # rendements mensuels, Vanguard contre French
ECART_ANNUEL = (-0.025, 0.010)                  # Vanguard moins French : frais, impots retenus
PAYS_MIN = 8                                    # pays sains, sur 10
SEANCES_MOIS_MIN = 12                           # seances par mois de detention, au moins
MOIS_DE_TAUX = 425                              # juin 1991 a octobre 2026


# =============================================================================
# 1. Lecture des fichiers bruts
# =============================================================================
def lire_yahoo(brut: bytes) -> pd.DataFrame:
    """Colonnes `cours` (non ajuste) et `ajuste` (dividendes reinvestis)."""
    res = json.loads(brut.decode("utf-8"))["chart"]["result"][0]
    tz = res["meta"].get("exchangeTimezoneName") or "UTC"
    jours = pd.to_datetime(res["timestamp"], unit="s", utc=True).tz_convert(tz).tz_localize(None).normalize()
    ind = res["indicators"]
    d = pd.DataFrame({"cours": ind["quote"][0]["close"], "ajuste": ind["adjclose"][0]["adjclose"]},
                     index=jours, dtype=float)
    d = d[np.isfinite(d["cours"]) & np.isfinite(d["ajuste"]) & (d["cours"] > 0) & (d["ajuste"] > 0)]
    return d[~d.index.duplicated(keep="last")].sort_index()


def lire_mark(brut: bytes) -> pd.Series:
    """Marks par dollar, fichier H.10 de la Reserve federale : " 2-Jan-90   1.7088"."""
    jours, valeurs = [], []
    for ligne in brut.decode("latin-1").splitlines():
        mots = ligne.split()
        if len(mots) != 2 or mots[0].count("-") != 2 or mots[1] == "ND":
            continue
        j, m, a = mots[0].split("-")
        if m not in MOIS_ANGLAIS:
            continue
        a = int(a)
        jours.append(pd.Timestamp(1900 + a if a >= 50 else 2000 + a, MOIS_ANGLAIS[m], int(j)))
        valeurs.append(float(mots[1]))
    return pd.Series(valeurs, index=pd.DatetimeIndex(jours), dtype=float).sort_index()


def lire_fred(brut: bytes) -> pd.Series:
    lignes = list(csv.reader(io.StringIO(brut.decode("utf-8-sig"))))
    couples = [(l[0], float(l[1])) for l in lignes[1:] if len(l) >= 2 and l[1] not in ("", ".")]
    return pd.Series([v for _, v in couples], index=pd.to_datetime([j for j, _ in couples]), dtype=float).sort_index()


def lire_french(brut: bytes) -> pd.Series:
    """Rendement quotidien du marche europeen, dividendes compris, en dollars."""
    with zipfile.ZipFile(io.BytesIO(brut)) as z:
        texte = z.read(z.namelist()[0]).decode("latin-1")
    lignes = texte.splitlines()
    k = next(i for i, l in enumerate(lignes) if "Mkt-RF" in l and "RF" in l.split(",")[-1])
    colonnes = [c.strip() for c in lignes[k].split(",")]
    im, ir = colonnes.index("Mkt-RF"), colonnes.index("RF")
    jours, valeurs = [], []
    for l in lignes[k + 1:]:
        c = [x.strip() for x in l.split(",")]
        if len(c[0]) != 8 or not c[0].isdigit():
            if jours:
                break                               # fin du tableau quotidien
            continue
        m, r = float(c[im]), float(c[ir])
        if m > -99.0 and r > -99.0:                 # -99.99 : donnee absente
            jours.append(pd.Timestamp(c[0]))
            valeurs.append((m + r) / 100.0)
    return pd.Series(valeurs, index=pd.DatetimeIndex(jours), dtype=float).sort_index()


LECTEURS = {"yahoo": lire_yahoo, "fed": lire_mark, "fred": lire_fred, "french": lire_french}


def lire(fichier: str, dossier=BRUT):
    return LECTEURS[FICHIERS[fichier][1]]((Path(dossier) / fichier).read_bytes())


# =============================================================================
# 2. En euros
# =============================================================================
def dollars_par_euro(mark: pd.Series, euro: pd.Series) -> pd.Series:
    """Avant 1999, l'euro vaut 1,95583 mark : le taux fixe de conversion."""
    avant = MARKS_PAR_EURO / mark[mark.index < "1999-01-01"]
    return pd.concat([avant, euro[euro.index >= "1999-01-01"]]).sort_index()


def en_euros(cours_usd: pd.Series, change: pd.Series) -> pd.Series:
    """Le jour sans cotation du change prend la derniere connue."""
    c = change.reindex(change.index.union(cours_usd.index)).ffill().reindex(cours_usd.index)
    if c.isna().any():
        raise ValueError("pas de change avant le %s" % change.index.min().date())
    return cours_usd / c


def charger(dossier=BRUT, pays=PAYS) -> tuple:
    """(europe, pays, taux) pour le test : cours en euros, taux mensuel en %."""
    change = dollars_par_euro(lire(MARK, dossier), lire(EURO, dossier))
    t = lire(TAUX, dossier)
    t.index = t.index.to_period("M")
    return (en_euros(lire(VANGUARD, dossier)["ajuste"], change),
            {p: en_euros(lire("yahoo_%s.json" % p, dossier)["ajuste"], change) for p in pays}, t)


# =============================================================================
# 3. Manifeste et empreintes
# =============================================================================
def ecrire_manifeste(lignes: list, chemin=MANIFESTE) -> None:
    with open(str(chemin), "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CHAMPS_MANIFESTE, lineterminator="\n")
        w.writeheader()
        w.writerows(lignes)


def lire_manifeste(chemin=MANIFESTE) -> dict:
    with open(str(chemin), encoding="utf-8", newline="") as fh:
        return {l["fichier"]: l for l in csv.DictReader(fh)}


#: Le tableau des donnees dans le protocole : ecrit par scripts/donnees_filtre.py,
#: relu par scripts/tester_filtre.py.
ENTETE = "| fichier | contenu | empreinte SHA-256 | du | au | contr\u00f4le |"
LIGNE = re.compile(r"^\| `([^`]+)` \| [^|]* \| `([0-9a-f]{64})` \| [^|]* \| [^|]* \| (.*) \|$")


def lire_tableau(texte: str) -> dict:
    """fichier -> (empreinte, verdict), d'apres le protocole ; vide s'il n'est pas rempli."""
    lignes = texte.replace("\r\n", "\n").split("\n")
    if ENTETE not in lignes:
        return {}
    out = {}
    for l in lignes[lignes.index(ENTETE) + 2:]:
        if not l.startswith("|"):
            break
        m = LIGNE.match(l.rstrip())
        if m:
            out[m.group(1)] = (m.group(2), m.group(3))
    return out


def pays_retenus(tableau: dict) -> list:
    return [p for p in PAYS if not tableau.get("yahoo_%s.json" % p, ("", "**exclu**"))[1].startswith("**exclu**")]


def verifier_empreintes(attendues: dict, dossier=BRUT) -> list:
    """Les ecarts entre les fichiers presents et `attendues` (fichier -> sha256)."""
    problemes = []
    for f in FICHIERS:
        if not attendues.get(f):
            if f not in OPTIONNELS:
                problemes.append("%s : pas d'empreinte" % f)
        elif not (Path(dossier) / f).exists():
            problemes.append("%s : fichier absent de %s" % (f, dossier))
        elif sha256(Path(dossier) / f) != attendues[f]:
            problemes.append("%s : l'empreinte a change" % f)
    return problemes


# =============================================================================
# 4. Controles : les cours seulement, jamais le filtre
# =============================================================================
def _plus_longue_serie_figee(s: pd.Series) -> tuple:
    """(longueur, premier jour) de la plus longue suite de cours identiques."""
    v = s.to_numpy()
    debut, meilleur = 0, (1, s.index[0])
    for k in range(1, len(v) + 1):
        if k == len(v) or v[k] != v[debut]:
            if k - debut > meilleur[0]:
                meilleur = (k - debut, s.index[debut])
            debut = k
    return meilleur


def confirmer(r: pd.Series, jour, x: float) -> float:
    """Le mouvement du temoin `r` qui ressemble le plus a x, le meme jour ou a
    une seance pres (les heures de releve different). NaN s'il ne couvre pas."""
    k = r.index.searchsorted(jour)
    voisins = r.iloc[max(0, k - 1):k + 2]
    voisins = voisins[np.abs((voisins.index - jour).days) <= 5]
    if not len(voisins):
        return float("nan")
    return float(voisins.iloc[int(np.argmax(voisins.to_numpy() * np.sign(x)))])


def controler_cours(d: pd.DataFrame, debut_max, fige_max: int, temoin: pd.Series, premier_mois) -> dict:
    """Couverture, trous, cours figes, sauts d'un fonds. `temoin` : les rendements
    quotidiens d'une autre serie, pour confirmer les sauts. `premier_mois` : le
    premier mois de detention juge, avant lequel il faut les 200 seances de la moyenne."""
    s = d["ajuste"]
    out = {"debut": s.index.min(), "fin": s.index.max(), "n": len(s), "defauts": []}
    if (s.index.dayofweek >= 5).any():
        out["defauts"].append("%d cours dates d'un samedi ou d'un dimanche" % int((s.index.dayofweek >= 5).sum()))
    avant = int((s.index < premier_mois.start_time).sum())
    if avant < MOYENNE:
        out["defauts"].append("%d seances avant %s, il en faut %d" % (avant, premier_mois, MOYENNE))
    par_mois = pd.Series(1, index=s.index.to_period("M")).groupby(level=0).sum()
    maigres = par_mois.reindex(pd.period_range(premier_mois - 1, FIN_JUGE, freq="M")).fillna(0)
    maigres = maigres[maigres < SEANCES_MOIS_MIN]
    if len(maigres):
        out["defauts"].append("%d mois de moins de %d seances (le premier : %s)"
                              % (len(maigres), SEANCES_MOIS_MIN, maigres.index[0]))
    if out["debut"] > debut_max:
        out["defauts"].append("commence le %s" % out["debut"].date())
    if out["fin"] < FIN_MIN:
        out["defauts"].append("s'arrete le %s" % out["fin"].date())
    j = s.index.values.astype("datetime64[D]")
    entre = np.busday_count(j[:-1] + np.timedelta64(1, "D"), j[1:])
    out["trou_max"] = int(entre.max())
    for k in np.where(entre > TROU_MAX)[0]:
        out["defauts"].append("trou de %d jours ouvres apres le %s" % (entre[k], s.index[k].date()))
    longueur, jour = _plus_longue_serie_figee(d["cours"])
    out["fige_max"] = longueur
    if longueur > fige_max:
        out["defauts"].append("%d cours identiques a partir du %s" % (longueur, jour.date()))
    r = (s / s.shift(1) - 1.0).dropna()
    sigma = float(r.std())
    out["sauts"] = []
    for jour, x in r[(r.abs() > SAUT_MAX) | (r.abs() > SIGMAS_MAX * sigma)].items():
        m = confirmer(temoin, jour, x)
        ok = bool(np.isfinite(m) and np.sign(m) == np.sign(x) and abs(m) >= abs(x) / 3.0)
        out["sauts"].append({"jour": jour, "rendement": float(x), "temoin": m, "ok": ok})
        if not ok:
            out["defauts"].append("saut de %+.1f %% le %s, non confirme" % (100 * x, jour.date()))
    # dividendes : le rapport ajuste / cours monte a chaque versement
    rapport = d["ajuste"] / d["cours"]
    hausse = (rapport / rapport.shift(1) - 1.0) > 1e-4
    annees = sorted(set(hausse.index[hausse].year))
    out["annees_sans_dividende"] = [a for a in range(out["debut"].year + 1, 2026) if a not in annees]
    return out


def comparer(a: pd.Series, b: pd.Series) -> dict:
    """Deux cours quotidiens : correlation des rendements mensuels, ecart annuel."""
    ma, mb = (x.groupby(x.index.to_period("M")).last() for x in (a, b))
    m = pd.concat([ma / ma.shift(1) - 1.0, mb / mb.shift(1) - 1.0], axis=1).dropna().iloc[1:-1]
    x, y = m.iloc[:, 0], m.iloc[:, 1]
    an = 12.0 / len(m)
    return {"mois": len(m), "debut": m.index[0], "fin": m.index[-1], "correlation": float(x.corr(y)),
            "ecart_annuel": float((1.0 + x).prod() ** an - (1.0 + y).prod() ** an),
            "ecart_mensuel_max": float((x - y).abs().max())}


def controler(dossier=BRUT) -> dict:
    """Tous les controles. Un defaut du fonds de Vanguard ou des changes arrete
    tout ; un fonds par pays qui a un defaut est exclu, et il doit en rester 8."""
    french = lire(FRENCH, dossier)
    vanguard = lire(VANGUARD, dossier)
    cv = controler_cours(vanguard, DEBUT_VANGUARD, FIGE_MAX["fonds"], french, DEBUT_JUGE)
    if cv["annees_sans_dividende"]:
        cv["defauts"].append("aucun dividende en %s" % ", ".join(map(str, cv["annees_sans_dividende"])))
    croise = comparer(vanguard["ajuste"], (1.0 + french).cumprod())
    if croise["correlation"] < CORRELATION_MIN:
        cv["defauts"].append("correlation de %.3f avec la base de French" % croise["correlation"])
    if not ECART_ANNUEL[0] <= croise["ecart_annuel"] <= ECART_ANNUEL[1]:
        cv["defauts"].append("ecart de %+.2f points par an avec la base de French" % (100 * croise["ecart_annuel"]))

    pays = {p: controler_cours(lire("yahoo_%s.json" % p, dossier), DEBUT_PAYS_MAX, FIGE_MAX["pays"], french,
                               DEBUT_PAYS) for p in PAYS}
    retenus = [p for p in PAYS if not pays[p]["defauts"]]

    mark, euro, taux = lire(MARK, dossier), lire(EURO, dossier), lire(TAUX, dossier)
    bornes = {MARK: (mark.index.min(), mark.index.max(), len(mark)),
              EURO: (euro.index.min(), euro.index.max(), len(euro)),
              TAUX: (taux.index.min(), taux.index.max(), len(taux)),
              FRENCH: (french.index.min(), french.index.max(), len(french))}
    problemes = ["fonds de Vanguard : " + x for x in cv["defauts"]]
    if mark.index.min() > pd.Timestamp("1990-06-18") or mark.index.max() < pd.Timestamp("1998-12-28"):
        problemes.append("marks : du %s au %s" % (mark.index.min().date(), mark.index.max().date()))
    if not 1.0 < mark.min() < mark.max() < 2.5:
        problemes.append("marks par dollar entre %.2f et %.2f" % (mark.min(), mark.max()))
    if euro.index.min() > pd.Timestamp("1999-01-04") or euro.index.max() < FIN_MIN:
        problemes.append("euro : du %s au %s" % (euro.index.min().date(), euro.index.max().date()))
    mois = taux[(taux.index >= "1991-06-01") & (taux.index <= "2026-10-31")]
    if len(mois) != MOIS_DE_TAUX:
        problemes.append("taux : %d mois sur %d entre juin 1991 et octobre 2026" % (len(mois), MOIS_DE_TAUX))
    if len(retenus) < PAYS_MIN:
        detail = " ; ".join("%s : %s" % (p, ", ".join(pays[p]["defauts"])) for p in PAYS if p not in retenus)
        problemes.append("%d pays sains sur %d : il en faut au moins %d (%s)"
                         % (len(retenus), len(PAYS), PAYS_MIN, detail))

    amundi = None                                   # information seulement
    try:
        a = lire(AMUNDI, dossier)["ajuste"]
        amundi = dict(comparer(a, en_euros(vanguard["ajuste"], dollars_par_euro(mark, euro))),
                      debut_cours=a.index.min(), fin_cours=a.index.max())
    except (OSError, KeyError, IndexError, TypeError, ValueError):
        pass
    return {"vanguard": cv, "croise": croise, "pays": pays, "retenus": retenus, "bornes": bornes,
            "amundi": amundi, "problemes": problemes}
