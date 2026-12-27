"""Les donnees du test du filtre : lecture, euros, controles, sur des fichiers FABRIQUES.

Aucune vraie donnee ici. Chaque format est relu a partir d'un exemple au format
de la vraie source ; chaque controle doit attraper le defaut qu'il vise, sans
condamner une serie saine.
"""
from __future__ import annotations

import io
import json
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import filtre_synthetique as SY  # noqa: E402
from quantbot import filtre as F  # noqa: E402
from quantbot import filtre_donnees as D  # noqa: E402

T = pd.Timestamp


@pytest.fixture(scope="module")
def series():
    return SY.series(1)


@pytest.fixture(scope="module")
def fichiers(series):
    return SY.octets(series)


def _controler(tmp_path, fichiers, series, **abimes):
    """Ecrit le depot fabrique, certaines series abimees, et le controle."""
    f = dict(fichiers)
    f.update(SY.octets({k: v for k, v in abimes.items()}))
    SY.ecrire(tmp_path, f)
    return D.controler(tmp_path)


# -- les formats --------------------------------------------------------------------------
def test_yahoo_sans_cours_nuls_ni_doublons():
    brut = json.dumps({"chart": {"result": [{
        "meta": {"exchangeTimezoneName": "America/New_York"},
        "timestamp": [645715800, 645802200, 645802200, 645888600],       # 18, 19, 19, 20 juin 1990 a 9:30
        "indicators": {"quote": [{"close": [10.0, 10.1, 10.2, None]}],
                       "adjclose": [{"adjclose": [3.0, 3.03, 3.06, None]}]}}]}}).encode()
    d = D.lire_yahoo(brut)
    assert list(d.index) == [T("1990-06-18"), T("1990-06-19")]
    assert list(d["cours"]) == [10.0, 10.2] and list(d["ajuste"]) == [3.0, 3.06]


def test_la_reserve_federale_note_nd_les_jours_sans_cours():
    s = D.lire_mark(b"\r\n   GERMANY -- SPOT EXCHANGE RATE, DM/US$\r\n   ------\r\n\r\n"
                    b" 1-Jan-90                                     ND\r\n"
                    b" 2-Jan-90                                 1.7088\r\n"
                    b"30-Dec-98                                 1.6765\r\n"
                    b"31-Dec-98                                 1.6670\r\n")
    assert list(s.index) == [T("1990-01-02"), T("1998-12-30"), T("1998-12-31")] and s.iloc[0] == 1.7088


def test_fred_note_un_point_les_jours_sans_cours():
    s = D.lire_fred(b"observation_date,DEXUSEU\n1999-01-04,1.1812\n1999-01-05,.\n1999-01-06,1.1636\n")
    assert list(s.index) == [T("1999-01-04"), T("1999-01-06")] and s.iloc[1] == 1.1636


def test_french_en_tete_donnees_absentes_et_pied_de_page():
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr("Europe_3_Factors_Daily.csv",
                   "This file was created using the 202610 Bloomberg database.\r\nMissing data are indicated by -99.99."
                   "\r\n\r\n,Mkt-RF,SMB,HML,RF\r\n19900702,   0.70,   0.06,  -0.30,   0.03\r\n"
                   "19900703, -99.99, -99.99, -99.99,   0.03\r\n19900704,  -1.20,   0.06,  -0.30,   0.03\r\n\r\n"
                   "Copyright 2026 19900705, 9.99, 0, 0, 0\r\n")
    s = D.lire_french(b.getvalue())
    assert list(s.index) == [T("1990-07-02"), T("1990-07-04")]
    assert list(s) == pytest.approx([0.0073, -0.0117])


# -- en euros ------------------------------------------------------------------------------
def test_avant_1999_l_euro_vaut_1_95583_mark():
    c = D.dollars_par_euro(pd.Series([1.6765, 1.6670], index=[T("1998-12-30"), T("1998-12-31")]),
                           pd.Series([1.1812], index=[T("1999-01-04")]))
    assert c[T("1998-12-31")] == pytest.approx(1.95583 / 1.6670) and c[T("1999-01-04")] == 1.1812
    usd = pd.Series([100.0, 100.0], index=[T("1998-12-31"), T("1999-01-01")])
    e = D.en_euros(usd, c)
    assert e.iloc[1] == e.iloc[0]                                     # jour sans change : le dernier connu
    with pytest.raises(ValueError, match="pas de change"):
        D.en_euros(pd.Series([1.0], index=[T("1998-12-01")]), c)


def test_charger_rend_les_cours_en_euros_d_origine(tmp_path, fichiers):
    SY.ecrire(tmp_path, fichiers)
    europe, pays, taux = D.charger(tmp_path, pays=["EWG", "EWO"])
    e0, p0, _ = F.synthetique(1, effet=1.0, fin="2026-12-24")
    # le change relu a quatre decimales (marks) laisse un ecart d'un dix-millieme ; les
    # jours sans change ("ND"), c'est celui de la veille
    ferie = (e0.index < "1999-01-04") & (((e0.index.month == 12) & (e0.index.day == 25))
                                         | ((e0.index.month == 1) & (e0.index.day == 1)))
    ecart = (europe / europe.iloc[0]) / (e0 / e0.iloc[0]) - 1.0
    assert ecart[~ferie].abs().max() < 2e-4 and ecart[ferie].abs().max() < 0.02
    assert sorted(pays) == ["EWG", "EWO"] and len(pays["EWG"]) == len(p0["EWG"])
    assert taux[pd.Period("2026-10", "M")] == 3.0


# -- les controles ---------------------------------------------------------------------------
def test_des_donnees_saines_passent(tmp_path, fichiers, series):
    r = _controler(tmp_path, fichiers, series)
    assert r["problemes"] == [] and r["retenus"] == list(F.PAYS)
    assert r["vanguard"]["defauts"] == [] and r["vanguard"]["annees_sans_dividende"] == []
    assert r["croise"]["correlation"] > 0.99 and -0.01 < r["croise"]["ecart_annuel"] < -0.003
    assert r["amundi"]["correlation"] > 0.99


def test_sans_le_fonds_d_amundi_le_reste_passe(tmp_path, fichiers, series):
    SY.ecrire(tmp_path, {k: v for k, v in fichiers.items() if k != D.AMUNDI})
    r = D.controler(tmp_path)
    assert r["problemes"] == [] and r["amundi"] is None


@pytest.mark.parametrize("abimer, attendu", [
    (lambda s: s[s.index >= "1991-01-15"], "commence le 1991-01-15"),
    (lambda s: s[s.index <= "2026-10-30"], "s'arrete le 2026-10-30"),
    (lambda s: s[(s.index < "2003-05-05") | (s.index > "2003-05-14")], "trou de 8 jours ouvres"),
    (lambda s: s.where((s.index < "2015-03-02") | (s.index >= "2015-03-05"), s * 1.30), "non confirme"),
    (lambda s: s * np.exp(0.03 * np.arange(len(s)) / 261.0), "points par an"),     # 3 points de trop par an
])
def test_un_defaut_du_fonds_de_vanguard_arrete_tout(tmp_path, fichiers, series, abimer, attendu):
    r = _controler(tmp_path, fichiers, series, **{D.VANGUARD: abimer(series[D.VANGUARD])})
    assert r["problemes"] and all(p.startswith("fonds de Vanguard : ") for p in r["problemes"])
    assert any(attendu in p for p in r["problemes"]), r["problemes"]


def test_des_cours_dates_du_week_end_sont_un_defaut(tmp_path, fichiers, series):
    """Un fuseau mal lu decalerait les cours d'un jour : le lundi tomberait un dimanche."""
    s = series[D.VANGUARD].copy()
    s.index = s.index - pd.Timedelta(days=1)
    d = pd.DataFrame({"cours": s, "ajuste": s})
    c = D.controler_cours(d, D.DEBUT_VANGUARD, 5, series[D.FRENCH], F.DEBUT_JUGE)
    assert any("samedi ou d'un dimanche" in x for x in c["defauts"])


def test_un_dividende_oublie_ou_un_cours_fige_se_voit(tmp_path, fichiers, series):
    d = D.lire_yahoo(fichiers[D.VANGUARD])
    fige = d.copy()
    fige.loc["2005-02-01":"2005-02-11", "cours"] = 12.34
    c = D.controler_cours(fige, D.DEBUT_VANGUARD, 5, series[D.FRENCH], F.DEBUT_JUGE)
    assert any("9 cours identiques a partir du 2005-02-01" in x for x in c["defauts"])
    sans = d.copy()
    rapport = sans["ajuste"] / sans["cours"]
    saut = rapport["1997-12-16"] / rapport["1997-12-12"]
    sans.loc[:"1997-12-14", "ajuste"] *= saut                       # le dividende de 1997 n'est pas reinvesti
    c = D.controler_cours(sans, D.DEBUT_VANGUARD, 5, series[D.FRENCH], F.DEBUT_JUGE)
    assert c["annees_sans_dividende"] == [1997]


def test_un_krach_vu_ailleurs_est_garde(tmp_path, fichiers, series):
    s, r = series[D.VANGUARD].copy(), series[D.FRENCH].copy()
    s[s.index >= "2008-10-10"] *= 0.80
    r[T("2008-10-10")] = (1 + r[T("2008-10-10")]) * 0.80 - 1
    x = _controler(tmp_path, fichiers, series, **{D.VANGUARD: s, D.FRENCH: r})
    sauts = x["vanguard"]["sauts"]
    assert x["problemes"] == [] and [j["jour"] for j in sauts] == [T("2008-10-10")] and sauts[0]["ok"]


def test_un_pays_defaillant_est_exclu_et_il_en_faut_huit(tmp_path, fichiers, series):
    court = lambda p: {"yahoo_%s.json" % p: series["yahoo_%s.json" % p]["1999-01-01":]}
    r = _controler(tmp_path / "a", fichiers, series, **court("EWO"))
    assert r["problemes"] == [] and "EWO" not in r["retenus"] and len(r["retenus"]) == 9
    trois = dict(court("EWO"), **dict(court("EWK"), **court("EWD")))
    r = _controler(tmp_path / "b", fichiers, series, **trois)
    assert len(r["problemes"]) == 1 and r["problemes"][0].startswith("7 pays sains sur 10")


def test_un_change_ou_un_taux_incomplet_arrete_tout(tmp_path, fichiers, series):
    r = _controler(tmp_path, fichiers, series, **{
        D.EURO: series[D.EURO][:"2026-10-15"], D.TAUX: series[D.TAUX].drop(T("2003-04-01"))})
    assert any(p.startswith("euro : du 1999-01-04 au 2026-10-15") for p in r["problemes"])
    assert any(p.startswith("taux : 424 mois sur 425") for p in r["problemes"])


# -- le tableau du protocole ---------------------------------------------------------------------
def test_le_tableau_se_relit_et_dit_quels_pays_sont_retenus():
    sha = "ab" * 32
    texte = "\n".join(["avant", D.ENTETE, "|---|---|---|---|---|---|",
                       "| `yahoo_VEURX.json` | fonds | `%s` | 18/06/1990 | 24/12/2026 | sain |" % sha]
                      + ["| `yahoo_%s.json` | fonds | `%s` | a | b | %s |"
                         % (p, sha, "**exclu** : trou" if p == "EWK" else "sain") for p in F.PAYS] + ["", "| x |"])
    for t in (texte, texte.replace("\n", "\r\n")):
        tab = D.lire_tableau(t)
        assert len(tab) == 11 and tab["yahoo_VEURX.json"] == (sha, "sain")
        assert D.pays_retenus(tab) == [p for p in F.PAYS if p != "EWK"]
    assert D.lire_tableau("rien") == {} and D.pays_retenus({}) == []


def test_les_empreintes_attrapent_un_octet_change(tmp_path, fichiers):
    SY.ecrire(tmp_path, fichiers)
    m = {f: D.sha256(tmp_path / f) for f in fichiers}
    assert D.verifier_empreintes(m, tmp_path) == []
    f = tmp_path / "yahoo_EWG.json"
    f.write_bytes(f.read_bytes() + b" ")
    (tmp_path / D.TAUX).unlink()
    sans_amundi = {k: v for k, v in m.items() if k != D.AMUNDI}
    assert D.verifier_empreintes(sans_amundi, tmp_path) == [
        "yahoo_EWG.json : l'empreinte a change", "%s : fichier absent de %s" % (D.TAUX, tmp_path)]
    del m[D.MARK]
    assert "%s : pas d'empreinte" % D.MARK in D.verifier_empreintes(m, tmp_path)
