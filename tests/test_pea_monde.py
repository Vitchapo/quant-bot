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
    r = dict(M.rendements_french(brut, CHANGE))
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
    r = dict(M.rendements_french(plat, CHANGE))
    ch = {m: v for m, _, v in CHANGE}
    m = "2008-08"                                                                # le dollar bondit
    assert ch["2008-09"] < ch[m]
    assert 1 + r[m] == pytest.approx(1.0001 ** 21 * ch[m] / ch["2008-09"], rel=3e-4)
    assert (min(r), max(r)) == ("1991-07", "2026-09")                            # octobre n'est pas fini


def test_un_fichier_a_trous_est_refuse():
    with pytest.raises(ValueError, match="2001-0"):
        M.rendements_french(fichier_french(marche(), sauter=("2001-05",)), CHANGE)


def test_les_mois_du_fonds():
    j = {"2009-09-25": 9.0, "2009-10-01": 10.0, "2009-10-20": 14.0, "2009-11-02": 11.0, "2009-12-01": 12.1}
    r = M.rendements_fonds(j)
    assert [m for m, _ in r] == ["2009-10", "2009-11"]                            # ne le 25 : septembre ne compte pas
    assert [x for _, x in r] == pytest.approx([0.1, 0.1])
    with pytest.raises(ValueError, match="2009-11"):
        M.rendements_fonds({k: v for k, v in j.items() if k[:7] != "2009-11"})


# -- le controle ---------------------------------------------------------------------------
def test_le_controle_mesure_l_ecart_et_en_fait_la_retenue(brut):
    f = M.rendements_french(brut, CHANGE)
    c = M.controler(f, M.rendements_fonds(cours_du_fonds(brut, retenue=0.006, ecart=0.001)))
    assert c["ok"] and c["mois"] == 204 and c["correlation"] > 0.98 and c["ecart"] == pytest.approx(0.006, abs=0.002)
    assert c["retenue"] == c["ecart"]
    # Un calcul en dessous du vrai fonds n'est jamais embelli : au moins les frais.
    c = M.controler(f, M.rendements_fonds(cours_du_fonds(brut, retenue=-0.005)))
    assert c["ok"] and c["ecart"] < 0 and c["retenue"] == M.FRAIS


@pytest.mark.parametrize("fonds, raison", [
    (lambda b: cours_du_fonds(fichier_french(marche(2))), "correlation"),         # un autre marche
    (lambda b: cours_du_fonds(b, retenue=0.03), "ecart"),                         # trois points par an d'ecart
])
def test_un_calcul_qui_ne_ressemble_pas_au_fonds_est_ecarte(brut, fonds, raison):
    c = M.controler(M.rendements_french(brut, CHANGE), M.rendements_fonds(fonds(brut)))
    assert not c["ok"] and raison in c["raison"]


def test_trop_peu_de_mois_en_commun_ne_prouve_rien(brut):
    c = M.controler(M.rendements_french(brut, CHANGE), M.rendements_fonds(cours_du_fonds(brut))[:100])
    assert not c["ok"] and "100 mois" in c["raison"]


# -- l'assemblage ----------------------------------------------------------------------------
def construire(brut, fonds, change=CHANGE):
    def lire_fonds(symbole, depuis):
        assert depuis == M.DEBUT_ETF
        if symbole not in fonds:
            raise OSError("404")
        return {"jours": fonds[symbole]}

    return M.construire(["IWDA.AS", "EUNL.DE"], lire_zip=lambda: brut, lire_fonds=lire_fonds, change=change)


def test_la_serie_complete(brut):
    vrai = cours_du_fonds(brut, retenue=0.006)
    d = construire(brut, {"EUNL.DE": vrai})                                       # Amsterdam ne repond pas
    assert d["complet"] and d["symbole"] == "EUNL.DE" and d["fonds_depuis"] == "2009-10"
    L, F = dict(d["lignes"]), dict(M.rendements_french(brut, CHANGE))
    assert (min(L), max(L)) == ("1991-07", "2026-09") and len(L) == 423
    assert L["2015-03"] == dict(M.rendements_fonds(vrai))["2015-03"]              # le vrai fonds, tel quel
    k = math.exp(-d["controle"]["retenue"] / 12)
    assert 1 + L["2000-03"] == pytest.approx((1 + F["2000-03"]) * k)              # le calcul, retenue faite
    json.dumps(d, allow_nan=False)


def test_sans_french_rien_avant_2009(brut):
    def panne():
        raise OSError("connexion refusee")

    vrai = cours_du_fonds(brut)
    d = M.construire(["IWDA.AS"], lire_zip=panne, lire_fonds=lambda s, j: {"jours": vrai}, change=CHANGE)
    assert not d["complet"] and d["lignes"][0][0] == "2009-10" and "refusee" in d["raison"]
    d = construire(b"<html>page d'erreur</html>", {"IWDA.AS": vrai})              # pas un zip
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
    return {"lignes": L, "complet": complet, "raison": None if complet else "le site ne repond pas", "controle": None}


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


@pytest.mark.parametrize("abime", ["{", "[]", '{"lignes": []}', '{"lignes": [["2001-01", 0.1], ["2001-03", 0.1]], "complet": true}'])
def test_un_fichier_abime_se_refait(tmp_path, abime):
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


@pytest.mark.skipif(not VRAI.exists(), reason="donnees du test du filtre absentes de cette machine")
def test_la_methode_retrouve_le_vrai_fonds_europeen():
    """La retenue est mesuree apres 2009, puis jugee sur 1991-2009, qu'elle n'a pas vu."""
    fonds = [(m, r) for m, r, _ in pea_indice.lire_source(RACINE / "docs" / "filtre_sortie_brute.txt")]
    french = M.rendements_french(VRAI.read_bytes(), CHANGE)
    tard = [l for l in fonds if l[0] >= "2009-10"]
    c = M.controler(french, tard)
    assert c["ok"] and c["correlation"] > 0.98 and c["retenue"] == pytest.approx(0.0032, abs=5e-4)
    calcul, vrai = dict(M.assembler(french, tard, c["retenue"])), dict(fonds)
    avant = [m for m in sorted(vrai) if m < "2009-10"]

    def par_an(r):
        return math.exp(sum(math.log(1 + r[m]) for m in avant) * 12 / len(avant)) - 1

    assert par_an(calcul) == pytest.approx(par_an(vrai), abs=0.002)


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
    code = S.main(["--depart", "1000", "--mensuel", "300"], sortie.append, lambda i: construire(brut, {"IWDA.AS": vrai}),
                  cours, tmp_path)
    texte = "\n".join(sortie)
    assert code == 0 and sortie[-1] == "HISTORIQUE SAIN."
    assert texte.isascii() and "monde fait mieux que l'Europe" in texte and "1 000 puis 300 euros" in texte
    assert M.Monde([], tmp_path / "monde.json", construire=None, horloge=lambda: M.time.mktime((2026, 12, 29) + (0,) * 6)).lire()["complet"]

    # Ecarte par le controle : le script le dit, n'ecrit rien, et montre quand meme l'Europe.
    sortie, ailleurs = [], tmp_path / "ailleurs"
    faux = cours_du_fonds(fichier_french(marche(2)))
    code = S.main([], sortie.append, lambda i: construire(brut, {"IWDA.AS": faux}), cours, ailleurs)
    assert code == 3 and any(l.startswith("PROBLEME : avant 2009 : correlation") for l in sortie) and not ailleurs.exists()
    code = S.main([], sortie.append, lambda i: construire(brut, {}), lambda f, d: ({"europe": [], "monde": []}, ["Monde, indice"]), ailleurs)
    assert code == 3 and "PROBLEME : cours introuvables : Monde, indice" in sortie
