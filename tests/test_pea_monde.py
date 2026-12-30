"""L'historique mondial : telecharge, controle contre un vrai fonds, jamais dans le depot."""
from __future__ import annotations

import io
import json
import math
import random
import subprocess
import zipfile
from datetime import date, timedelta
from pathlib import Path

import pytest

from quantbot import pea, pea_indice, pea_monde as M

RACINE = Path(__file__).resolve().parent.parent
CHANGE = M.lire_change(RACINE / "config" / "pea_change.csv")
SANS_FICHE = ("1999-01", "2099-12", 0.0)       # une fiche hors de la periode : rien a comparer


def en_euros(brut):
    return M.en_euros(M.lire_seances(brut), CHANGE)


def par_annee(seances):
    annees = {}
    for j, r in seances:
        annees[int(j[:4])] = annees.get(int(j[:4]), 1.0) * (1.0 + r)
    return annees


def officiel(brut, sauf=None):
    """L'indice officiel d'un marche invente : 2 % au-dessus du calcul jusqu'en 1998, 2 % en dessous ensuite."""
    a = par_annee(M.lire_seances(brut))
    return {y: a[y] * (1.0 + (sauf or {}).get(y, 0.02 if y < 1999 else -0.02)) - 1.0 for y in range(1991, 2010)}


def fichier_french(rendement, debut="1990-07-02", fin="2026-10-30", taux=0.01, sauter=()):
    """Un faux fichier de Kenneth French : meme mise en page que le vrai. `rendement(jour)` en %, taux compris."""
    lignes = ["This file was created using the 202610 Bloomberg database.", "",
              "Missing data are indicated by -99.99.", "", "", "", ",Mkt-RF,SMB,HML,RF"]
    j = date.fromisoformat(debut)
    while j <= date.fromisoformat(fin):
        if j.weekday() < 5 and j.isoformat()[:7] not in sauter:
            lignes.append("%s    ,%.4f    ,0.00   ,0.00    ,%.2f" % (j.strftime("%Y%m%d"), rendement(j) - taux, taux))
        j += timedelta(days=1)
    brut = io.BytesIO()
    with zipfile.ZipFile(brut, "w") as z:
        z.writestr("Developed_3_Factors_Daily.csv", "\r\n".join(lignes))
    return brut.getvalue()


def marche(graine=1, plus=0.0):
    """Des rendements quotidiens au hasard, toujours les memes pour un jour donne."""
    return lambda j: random.Random("%d-%s" % (graine, j)).gauss(0.03, 0.9) + plus


def cours_du_fonds(brut, retenue=0.0, debut="2009-09-25", ecart=0.0):
    """Un vrai fonds qui suivrait ce marche en euros, moins `retenue` par an : un cours par debut de mois et quelques autres."""
    jours, v = {}, 50.0
    r = dict(en_euros(brut))
    alea = random.Random(3)
    for (m, j, _), (_, k, _) in zip(CHANGE, CHANGE[1:]):
        if m < "2009-10" or m not in r:
            continue
        if not jours:
            jours[debut] = v
        jours[j] = v
        jours[(date.fromisoformat(j) + timedelta(days=14)).isoformat()] = v
        v *= (1.0 + r[m]) * math.exp(-retenue / 12.0 + alea.gauss(0.0, ecart))
        jours[k] = v
    return jours


@pytest.fixture(scope="module")
def brut():
    return fichier_french(marche())


# -- le change ---------------------------------------------------------------------------
def test_la_table_de_change():
    assert (CHANGE[0][:2], CHANGE[-1][:2]) == (("1991-07", "1991-07-01"), ("2026-12", "2026-12-01"))
    assert all(pea.mois_suivant(a[0]) == b[0] for a, b in zip(CHANGE, CHANGE[1:]))
    assert dict((m, v) for m, _, v in CHANGE)["1999-01"] == 1.1812            # premier cours de l'euro
    assert all(0.8 < v < 1.65 and d[:7] == m and int(d[8:]) <= 5 for m, d, v in CHANGE)


def test_un_dollar_qui_monte_profite_a_un_europeen():
    plat = fichier_french(lambda j: 0.01, taux=0.01)                             # +0,01 % par jour en dollars
    r = dict(en_euros(plat))
    ch = {m: v for m, _, v in CHANGE}
    m = "2008-08"                                                                # le dollar bondit
    assert ch["2008-09"] < ch[m]
    assert 1 + r[m] == pytest.approx(1.0001 ** 21 * ch[m] / ch["2008-09"], rel=3e-4)
    assert (min(r), max(r)) == ("1991-07", "2026-09")                            # octobre n'est pas fini


def test_un_fichier_a_trous_est_refuse():
    with pytest.raises(ValueError, match="2001-0"):
        en_euros(fichier_french(marche(), sauter=("2001-05",)))


def test_les_mois_du_fonds():
    j = {"2009-09-25": 9.0, "2009-10-01": 10.0, "2009-10-20": 14.0, "2009-11-02": 11.0, "2009-12-01": 12.1}
    r = M.rendements_fonds(j)
    assert [m for m, _ in r] == ["2009-10", "2009-11"]                            # ne le 25 : septembre ne compte pas
    assert [x for _, x in r] == pytest.approx([0.1, 0.1])
    with pytest.raises(ValueError, match="2009-11"):
        M.rendements_fonds({k: v for k, v in j.items() if k[:7] != "2009-11"})


# -- le controle ---------------------------------------------------------------------------
def test_le_controle_mesure_l_ecart_avec_le_vrai_fonds(brut):
    c = M.controler(en_euros(brut), M.rendements_fonds(cours_du_fonds(brut, retenue=0.006, ecart=0.001)))
    assert c["ok"] and c["mois"] == 204 and c["correlation"] > 0.98 and c["ecart"] == pytest.approx(0.006, abs=0.002)


@pytest.mark.parametrize("fonds, raison", [
    (lambda b: cours_du_fonds(fichier_french(marche(2))), "correlation"),         # un autre marche
    (lambda b: cours_du_fonds(b, retenue=0.03), "ecart"),                         # trois points par an d'ecart
])
def test_un_calcul_qui_ne_ressemble_pas_au_fonds_est_ecarte(brut, fonds, raison):
    c = M.controler(en_euros(brut), M.rendements_fonds(fonds(brut)))
    assert not c["ok"] and raison in c["raison"]


def test_trop_peu_de_mois_en_commun_ne_prouve_rien(brut):
    c = M.controler(en_euros(brut), M.rendements_fonds(cours_du_fonds(brut))[:100])
    assert not c["ok"] and "100 mois" in c["raison"]


# -- le niveau : celui de l'indice officiel --------------------------------------------------
#: Les memes annees, dividendes bruts (Wikipedia, MSCI World) : une coquille dans OFFICIEL se verrait ici.
BRUTS = {1991: 18.97, 1992: -4.66, 1993: 23.13, 1994: 5.58, 1995: 21.32, 1996: 14.00, 1997: 16.23, 1998: 24.80, 1999: 25.34,
         2000: -12.92, 2001: -16.52, 2002: -19.54, 2003: 33.76, 2004: 15.25, 2005: 10.02, 2006: 20.65, 2007: 9.57,
         2008: -40.33, 2009: 30.79}


def test_les_rendements_officiels_sont_bien_recopies():
    assert sorted(M.OFFICIEL) == sorted(BRUTS) == list(range(1991, 2010))
    # Net des impots sur les dividendes : toujours un peu moins que le brut, jamais plus.
    assert all(0.2 < BRUTS[a] - 100 * M.OFFICIEL[a] < 0.9 for a in BRUTS)


def test_chaque_annee_finit_ou_finit_l_indice_officiel(brut):
    avant, cible = M.lire_seances(brut), officiel(brut)
    apres, corrections = M.recaler(avant, cible)
    A, B = par_annee(avant), par_annee(apres)
    for a in range(1991, 2010):
        assert B[a] == pytest.approx(1 + cible[a], rel=1e-9)
        assert corrections[a] == pytest.approx(0.02 if a < 1999 else -0.02)
    assert B[1990] == A[1990] and B[2015] == pytest.approx(A[2015], rel=1e-12)      # ailleurs, rien ne bouge
    # La forme de l'annee reste : la correction est la meme a chaque seance.
    k = {(1 + y) / (1 + x) for (j, x), (_, y) in zip(avant, apres) if j[:4] == "2002"}
    assert max(k) - min(k) < 1e-12


@pytest.mark.parametrize("fichier, sauf, raison", [
    ({}, {2003: 0.12}, r"en 2003, \+12.0 points"),                                 # pas le meme marche
    ({"sauter": ("2003-05", "2003-06")}, {}, "seances seulement en 2003"),
])
def test_une_annee_impossible_a_recaler_est_refusee(fichier, sauf, raison):
    b = fichier_french(marche(), **fichier)
    with pytest.raises(ValueError, match=raison):
        M.recaler(M.lire_seances(b), officiel(b, sauf))


def test_le_rendement_annuel_demande_tous_les_mois():
    L = [("2020-%02d" % m, 0.01) for m in range(1, 13)]
    assert M.par_an(L, "2020-01", "2020-12") == pytest.approx(1.01 ** 12 - 1)
    assert M.par_an(L, "2020-01", "2021-01") is None and M.par_an(L[:5] + L[6:], "2020-01", "2020-12") is None


# -- l'assemblage ----------------------------------------------------------------------------
def construire(brut, fonds, cible=None, fiche=SANS_FICHE):
    def lire_fonds(symbole, depuis):
        assert depuis == M.DEBUT_ETF
        if symbole not in fonds:
            raise OSError("404")
        return {"jours": fonds[symbole]}

    return M.construire(["IWDA.AS", "EUNL.DE"], lire_zip=lambda: brut, lire_fonds=lire_fonds, change=CHANGE,
                        officiel=cible or officiel(brut), fiche=fiche)


def test_la_serie_complete(brut):
    vrai = cours_du_fonds(brut, retenue=0.006)
    d = construire(brut, {"EUNL.DE": vrai})                                       # Amsterdam ne repond pas
    assert d["complet"] and d["symbole"] == "EUNL.DE" and d["fonds_depuis"] == "2009-10" and d["methode"] == M.METHODE
    L = dict(d["lignes"])
    assert (min(L), max(L)) == ("1991-07", "2026-09") and len(L) == 423
    assert L["2015-03"] == dict(M.rendements_fonds(vrai))["2015-03"]              # le vrai fonds, tel quel
    # Avant lui : l'indice officiel, en euros, moins les frais. Sur dix ans entiers, au change pres.
    dollar = {m: c for m, _, c in CHANGE}
    dollars = math.prod(1 + r for m, r in L.items() if "1999-01" <= m <= "2008-12") * dollar["2009-01"] / dollar["1999-01"]
    cible = math.prod(1 + r for a, r in officiel(brut).items() if 1999 <= a <= 2008) * math.exp(-10 * M.FRAIS)
    assert dollars == pytest.approx(cible, rel=0.04)                              # deux ou trois seances de decalage
    json.dumps(d, allow_nan=False)


def test_la_fiche_de_msci_a_le_dernier_mot(brut):
    """Le controle qui manquait le 29 decembre 2026 : tout concordait apres 2009, et le niveau d'avant etait faux."""
    vrai = {"IWDA.AS": cours_du_fonds(brut)}
    juste = M.par_an(construire(brut, vrai)["lignes"], "1999-01", "2026-08")
    d = construire(brut, vrai, fiche=("1999-01", "2026-08", juste + 0.003))
    assert d["complet"] and d["controle"]["fiche"] == {"depuis": "1999-01", "msci": juste + 0.003, "calcul": juste}
    d = construire(brut, vrai, fiche=("1999-01", "2026-08", juste - 0.006))
    assert not d["complet"] and "la fiche de MSCI dit" in d["raison"] and d["lignes"][0][0] == "2009-10"


def test_sans_french_rien_avant_2009(brut):
    def panne():
        raise OSError("connexion refusee")

    vrai = cours_du_fonds(brut)
    d = M.construire(["IWDA.AS"], lire_zip=panne, lire_fonds=lambda s, j: {"jours": vrai}, change=CHANGE)
    assert not d["complet"] and d["lignes"][0][0] == "2009-10" and "refusee" in d["raison"]
    d = construire(b"<html>page d'erreur</html>", {"IWDA.AS": vrai}, cible=M.OFFICIEL)   # pas un zip
    assert not d["complet"] and d["lignes"][0][0] == "2009-10" and d["raison"]


def test_sans_vrai_fonds_rien_du_tout(brut):
    with pytest.raises(RuntimeError):
        construire(brut, {})


# -- le cache -----------------------------------------------------------------------------
class Usine:
    def __init__(self, *resultats):
        self.resultats, self.appels = list(resultats), 0

    def __call__(self, indices):
        self.appels += 1
        r = self.resultats[min(self.appels, len(self.resultats)) - 1]
        if isinstance(r, Exception):
            raise r
        return r


def une_serie(complet=True, debut="1991-07", n=30):
    m, L = debut, []
    for _ in range(n):
        L.append((m, 0.01))
        m = pea.mois_suivant(m)
    return {"methode": M.METHODE, "lignes": L, "complet": complet, "raison": None if complet else "le site ne repond pas",
            "controle": None}


def monde(tmp_path, usine, t, fond=False):
    return M.Monde(["IWDA.AS"], tmp_path / "pea" / "monde.json", construire=usine, horloge=lambda: t[0], fond=fond)


def test_construit_une_fois_puis_relu_sur_disque(tmp_path):
    t, usine = [M.time.mktime((1994, 1, 15, 0, 0, 0, 0, 0, 0))], Usine(une_serie())
    m = monde(tmp_path, usine, t)
    assert m.lire()["complet"] and m.lire()["complet"] and usine.appels == 1
    assert monde(tmp_path, usine, t).lire()["lignes"][0] == ("1991-07", 0.01) and usine.appels == 1
    t[0] += 86400 * M.PERIME                                                      # plus d'un an apres : on refait
    monde(tmp_path, usine, t).lire()
    assert usine.appels == 2


def test_une_serie_amputee_se_retente_sans_harceler(tmp_path):
    t, usine = [M.time.mktime((1994, 1, 15, 0, 0, 0, 0, 0, 0))], Usine(une_serie(False), une_serie())
    m = monde(tmp_path, usine, t)
    r = m.lire()
    assert not r["complet"] and r["raison"] == "le site ne repond pas" and r["lignes"]
    m.lire()
    assert usine.appels == 1
    t[0] += M.ENTRE_DEUX_ESSAIS
    assert m.lire()["complet"] and usine.appels == 2


def test_une_panne_n_efface_pas_une_serie_complete(tmp_path):
    t = [M.time.mktime((1994, 1, 15, 0, 0, 0, 0, 0, 0))]
    monde(tmp_path, Usine(une_serie()), t).lire()
    t[0] += 86400 * M.PERIME
    for suite in (une_serie(False, "2009-10"), RuntimeError("Yahoo ne repond pas")):
        r = monde(tmp_path, Usine(suite), t).lire()
        assert r["complet"] and r["lignes"][0][0] == "1991-07"


@pytest.mark.parametrize("abime", [
    "{", "[]", '{"methode": 2, "lignes": []}', '{"methode": 2, "lignes": [["2001-01", 0.1], ["2001-03", 0.1]], "complet": true}',
    '{"lignes": [["2001-01", 0.1], ["2001-02", 0.1]], "complet": true}',              # la methode du 29 decembre 2026
])
def test_un_fichier_abime_ou_d_une_ancienne_methode_se_refait(tmp_path, abime):
    assert M.METHODE == 2
    (tmp_path / "pea").mkdir()
    (tmp_path / "pea" / "monde.json").write_text(abime)
    usine = Usine(une_serie())
    assert monde(tmp_path, usine, [M.time.mktime((1994, 1, 15, 0, 0, 0, 0, 0, 0))]).lire()["complet"] and usine.appels == 1


def test_la_page_n_attend_jamais_le_telechargement(tmp_path):
    import threading

    feu = threading.Event()

    def lente(indices):
        feu.wait(10)
        return une_serie()

    m = monde(tmp_path, lente, [M.time.mktime((1994, 1, 15, 0, 0, 0, 0, 0, 0))], fond=True)
    r = m.lire()
    assert r["en_cours"] and r["lignes"] is None
    feu.set()
    for _ in range(200):
        if not m.lire()["en_cours"]:
            break
        M.time.sleep(0.02)
    assert m.lire()["complet"]


# -- la methode, sur un marche ou l'on connait la reponse -----------------------------------
VRAI = RACINE / "data" / "filtre" / "brut" / "french_Europe_3_Factors_Daily_CSV.zip"


#: MSCI Europe, net, en dollars. Le fonds de Vanguard, qui le suivait, donne les memes annees a un point pres environ.
MSCI_EUROPE = {1991: .1311, 1992: -.0471, 1993: .2928, 1994: .0228, 1995: .2162, 1996: .2109, 1997: .2380, 1998: .2853,
               1999: .1589, 2000: -.0839, 2001: -.1990, 2002: -.1838, 2003: .3854, 2004: .2088, 2005: .0942, 2006: .3372,
               2007: .1386, 2008: -.4642, 2009: .3583}


@pytest.mark.skipif(not VRAI.exists(), reason="donnees du test du filtre absentes de cette machine")
def test_la_methode_retrouve_le_vrai_fonds_europeen():
    """L'Europe a un vrai fonds depuis 1991 : la meme recette doit retomber dessus, krachs compris."""
    fonds = [(m, r) for m, r, _ in pea_indice.lire_source(RACINE / "docs" / "filtre_sortie_brute.txt")]
    recalees, corrections = M.recaler(M.lire_seances(VRAI.read_bytes()), MSCI_EUROPE)
    calcul = M.assembler(M.en_euros(recalees, CHANGE), [l for l in fonds if l[0] >= "2009-10"])
    assert max(abs(c) for c in corrections.values()) < M.RECALAGE_MAX

    def pire_chute(lignes):
        n = haut = 1.0
        pire = 0.0
        for m, r in lignes:
            if m < "2009-10":
                n *= 1 + r
                haut = max(haut, n)
                pire = min(pire, n / haut - 1)
        return pire

    assert pire_chute(calcul) == pytest.approx(pire_chute(fonds), abs=0.01)
    assert M.par_an(calcul, "1991-07", "2009-09") == pytest.approx(M.par_an(fonds, "1991-07", "2009-09"), abs=0.004)
    assert M.par_an(calcul, "1999-01", "2026-11") == pytest.approx(0.0552, abs=M.FICHE_TOLERANCE)       # la fiche MSCI Europe


# -- les conditions de la bibliotheque de Kenneth French --------------------------------------
def test_aucune_donnee_de_kenneth_french_dans_le_depot():
    if not (RACINE / ".git").exists():
        pytest.skip("pas un depot git")
    r = subprocess.run(["git", "-c", "safe.directory=*", "-C", str(RACINE), "ls-files"], capture_output=True, text=True)
    if r.returncode:
        pytest.skip("git indisponible")
    suivis = r.stdout.split("\n")
    assert not [f for f in suivis if f.startswith("data/") or "monde.json" in f or f.lower().endswith(".zip")]
    entete = (RACINE / "config" / "pea_change.csv").read_text(encoding="utf-8").splitlines()[:3]
    assert "Reserve federale" in entete[0] and entete[2] == "mois,date,dollars_par_euro"


# -- le script ----------------------------------------------------------------------------
def test_le_script_dit_si_l_historique_est_sain(brut, tmp_path, monkeypatch):
    monkeypatch.chdir(RACINE)
    monkeypatch.syspath_prepend(str(RACINE / "scripts"))
    import historique_monde as S

    vrai = cours_du_fonds(brut, retenue=0.004)
    recents = {j: c for j, c in vrai.items() if j >= "2021-11"}
    cours = lambda fonds, dire: ({"europe": [recents], "monde": [recents]}, [])
    sortie = []
    juste = M.par_an(construire(brut, {"IWDA.AS": vrai})["lignes"], "1999-01", "2026-08")
    fiche = ("1999-01", "2026-08", juste)
    code = S.main(["--depart", "1000", "--mensuel", "300"], sortie.append, lambda i: construire(brut, {"IWDA.AS": vrai}, fiche=fiche),
                  cours, tmp_path)
    texte = "\n".join(sortie)
    assert code == 0 and sortie[-1] == "HISTORIQUE SAIN."
    assert texte.isascii() and "monde fait mieux que l'Europe" in texte and "1 000 puis 300 euros" in texte
    assert "la fiche de MSCI dit" in texte and "recale chaque annee sur l'indice officiel" in texte
    assert M.Monde([], tmp_path / "monde.json", construire=None, horloge=lambda: M.time.mktime((2026, 12, 29) + (0,) * 6)).lire()["complet"]

    # Ecarte par le controle : le script le dit, n'ecrit rien, et montre quand meme l'Europe.
    sortie, ailleurs = [], tmp_path / "ailleurs"
    faux = cours_du_fonds(fichier_french(marche(2)))
    code = S.main([], sortie.append, lambda i: construire(brut, {"IWDA.AS": faux}), cours, ailleurs)
    assert code == 3 and any(l.startswith("PROBLEME : avant 2009 : correlation") for l in sortie) and not ailleurs.exists()
    code = S.main([], sortie.append, lambda i: construire(brut, {}), lambda f, d: ({"europe": [], "monde": []}, ["Monde, indice"]), ailleurs)
    assert code == 3 and "PROBLEME : cours introuvables : Monde, indice" in sortie
