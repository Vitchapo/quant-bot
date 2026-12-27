"""L'indice sur 35 ans : des faits passes, bien remis en ordre."""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

from quantbot import pea, pea_indice as I

from test_pea import FauxCours, Horloge, JSON, copilote

RACINE = Path(__file__).resolve().parent.parent
SOURCE = RACINE / "docs" / "filtre_sortie_brute.txt"


def seances(debut, fin, cours=lambda k: 40.0 + 0.01 * k):
    j, k, d = date.fromisoformat(debut), 0, {}
    while j <= date.fromisoformat(fin):
        if j.weekday() < 5:
            d[j.isoformat()] = cours(k)
            k += 1
        j += timedelta(days=1)
    return d


def fabriquer(rendements, taux, debut="1991-07"):
    m, lignes = debut, []
    for r, c in zip(rendements, taux):
        lignes.append((m, r, c))
        m = pea.mois_suivant(m)
    return lignes


# -- la source --------------------------------------------------------------------------
def test_la_source_est_celle_du_test_du_filtre():
    """Meme fonds, memes mois : 10 000 euros y deviennent ce que dit le test, au centime."""
    s = I.lire_source(SOURCE)
    assert (len(s), s[0][0], s[-1][0]) == (425, "1991-07", "2026-11")
    texte = SOURCE.read_text(encoding="utf-8")
    attendu = json.loads(texte[texte.index("{"):texte.rindex("}") + 1])["description"]["choix"]["garde"]
    P, queue = I.points(s)
    assert queue is None and P[-1][0] == "2026-12-01"
    assert 10000 * P[-1][1] == pytest.approx(attendu["dix_mille"], abs=0.01)
    d = I.periodes(s)["tout"]
    assert d["par_an"] == pytest.approx(attendu["rendement"], abs=2e-4)


def test_une_source_a_trous_est_refusee(tmp_path):
    f = tmp_path / "s.txt"
    f.write_text("mois,signal,fonds,taux,filtre_net\n2001-01,1,0.01,0.002,0.01\n2001-03,1,0.01,0.002,0.01\n")
    with pytest.raises(ValueError, match="2001-01"):
        I.lire_source(f)
    f.write_text("rien\n")
    with pytest.raises(ValueError):
        I.lire_source(f)


# -- la suite de l'histoire -------------------------------------------------------------
def test_le_fonds_pea_prend_la_suite_sans_marche():
    s = fabriquer([0.0] * 12, [0.002] * 12, "2025-12")            # va jusqu'au debut de decembre 2026
    jours = seances("2026-11-02", "2027-02-10")
    P, queue = I.points(s, jours)
    assert [p[0] for p in P[-3:]] == ["2026-12-01", "2027-01-01", "2027-02-01"]
    base = jours["2026-12-01"]
    assert P[-3][1] == 1.0 and P[-1][1] == pytest.approx(jours["2027-02-01"] / base)
    assert P[-2][1] == pytest.approx(jours["2027-01-01"] / base)
    assert queue[0] == "2027-02-10" and queue[1] == pytest.approx(jours["2027-02-10"] / base)
    # Le taux sans risque continue au dernier connu.
    assert P[-1][2] / P[-2][2] == pytest.approx(1.002) and 1.0 < queue[2] / P[-1][2] < 1.002


def test_un_mois_manquant_chez_yahoo_n_est_pas_saute():
    s = fabriquer([0.0] * 12, [0.0] * 12, "2025-12")
    jours = {j: c for j, c in seances("2026-12-01", "2027-03-10").items() if j[:7] != "2027-01"}
    P, _ = I.points(s, jours)
    assert P[-1][0] == "2026-12-01"                                # la suite s'arrete, elle n'invente rien


def test_sans_yahoo_les_courbes_restent_la():
    d = I.periodes(I.lire_source(SOURCE), None)
    assert set(d) == {"1", "5", "10", "tout"} and all(p["pas"] == "mois" for p in d.values())
    assert [len(d[k]["dates"]) for k in ("1", "5", "10", "tout")] == [13, 61, 121, 426]
    assert d["1"]["indice"][0] == d["1"]["sans_risque"][0] == 10000.0
    assert "par an" not in d["1"]["phrase"] and "par an" in d["5"]["phrase"]


def test_un_an_et_cinq_ans_jour_par_jour():
    jours = seances("2021-11-01", "2027-01-20")
    d = I.periodes(I.lire_source(SOURCE), jours)
    assert (d["1"]["pas"], d["5"]["pas"], d["10"]["pas"], d["tout"]["pas"]) == ("jour", "jour", "mois", "mois")
    assert d["1"]["dates"][0] == "2026-01-20" and d["1"]["dates"][-1] == "2027-01-20"
    assert d["5"]["dates"][0] == "2022-01-20"
    assert d["10"]["dates"][-1] == d["tout"]["dates"][-1] == "2027-01-20"
    assert d["1"]["indice"][-1] == pytest.approx(10000 * jours["2027-01-20"] / jours["2026-01-20"], abs=0.1)
    assert all(b >= a for a, b in zip(d["1"]["sans_risque"], d["1"]["sans_risque"][1:]))
    # Un historique plus court que cinq ans ne se fait pas passer pour cinq ans.
    court = I.periodes(I.lire_source(SOURCE), seances("2025-06-02", "2027-01-20"))
    assert (court["1"]["pas"], court["5"]["pas"]) == ("jour", "mois")


# -- les chutes -------------------------------------------------------------------------
def test_la_pire_chute():
    dates = ["2001-0%d-01" % k for k in range(1, 9)]
    c = I.pire_chute(dates, [100, 120, 90, 60, 80, 121, 110, 130])
    assert c == {"taille": 0.5, "sommet": "2001-02-01", "creux": "2001-04-01", "retour": "2001-06-01"}
    assert I.pire_chute(dates[:5], [100, 120, 90, 60, 80])["retour"] is None
    assert I.pire_chute(dates[:3], [1, 2, 3])["taille"] == 0.0


def test_la_phrase_dit_ce_que_la_courbe_montre():
    d = I.periodes(I.lire_source(SOURCE))["tout"]["phrase"].replace(pea.NB, " ")
    assert d == ("Depuis juillet 1991, 10 000 € sont devenus 147 600 € : +7,9 % par an, contre +2,6 % sans "
                 "risque. Pire chute : -57 %, de juin 2007 a mars 2009. Retour au niveau d'avant en avril 2014, "
                 "6 ans et 10 mois apres le sommet.")
    s = fabriquer([0.0, -0.5, 0.1], [0.0] * 3)
    assert I.periodes(s)["tout"]["phrase"].endswith("Le niveau d'avant n'est pas encore revenu.")


# -- les versements mensuels --------------------------------------------------------------
def naif(P, i, n, depart, mensuel, c):
    """Le meme calcul, versement par versement."""
    return sum((depart if k == 0 else mensuel) * P[i + n][c] / P[i + k][c] for k in range(n))


def test_les_versements_mensuels_contre_le_calcul_un_par_un():
    s = I.lire_source(SOURCE)
    P, _ = I.points(s)
    for l in I.durees(s, None, 700.0, 250.0):
        n = 12 * l["ans"]
        F = [naif(P, i, n, 700.0, 250.0, 1) for i in range(len(P) - n)]
        K = [naif(P, i, n, 700.0, 250.0, 2) for i in range(len(P) - n)]
        assert l["verse"] == 700.0 + 250.0 * (n - 1) and l["departs"] == len(F)
        assert l["pire"] == pytest.approx(min(F)) and l["meilleur"] == pytest.approx(max(F))
        assert l["milieu"] == pytest.approx(sorted(F)[len(F) // 2])
        assert l["pire_depart"] == P[F.index(min(F))][0][:7]
        assert l["en_perte"] == pytest.approx(sum(f < l["verse"] for f in F) / len(F))
        assert l["sans_risque_mieux"] == pytest.approx(sum(k > f for f, k in zip(F, K)) / len(F))


def test_un_marche_plat_ne_gagne_ni_ne_perd():
    s = fabriquer([0.0] * 36, [0.001] * 36)
    (un_an,) = I.durees(s, None, 500.0, 100.0)                    # trop court pour cinq ans
    assert un_an["pire"] == un_an["meilleur"] == pytest.approx(1600.0) == un_an["verse"]
    assert un_an["sans_risque_mieux"] == 1.0


def test_les_longues_durees_sans_preuve_ne_sont_pas_montrees():
    """Vingt ans sur 35 : moins de deux periodes separees, un "0 % de perte" qui ne prouve rien."""
    assert max(I.DUREES) == 15 and [l["ans"] for l in I.durees(I.lire_source(SOURCE), None, 1, 1)] == [1, 5, 10, 15]


# -- par la page --------------------------------------------------------------------------
def test_la_route_de_l_indice(tmp_path, monkeypatch):
    monkeypatch.chdir(RACINE)
    c = copilote(tmp_path, cours=FauxCours(seances("2021-12-01", "2027-01-05")))
    code, d = c.repondre("indice", {}, JSON)
    assert code == 200 and (d["depart"], d["mensuel"]) == (100.0, 100.0)      # avant de commencer
    assert d["periodes"]["1"]["pas"] == "jour"
    c.commencer(700, 250)
    d = c.repondre("indice", {}, JSON)[1]
    assert (d["depart"], d["mensuel"]) == (700.0, 250.0) and d["durees"][0]["verse"] == 700 + 11 * 250
    c.regler(300, garder=True)
    assert c.repondre("indice", {}, JSON)[1]["mensuel"] == 300.0
    json.dumps(d, allow_nan=False)
    assert c.repondre("indice", {}, "text/plain")[0] == 415


def test_un_historique_absent_se_dit_sans_casser_le_reste(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    c = copilote(tmp_path)
    code, texte = c.repondre("indice", {}, JSON)
    assert code == 500 and "Historique de l'indice illisible" in texte
    assert c.repondre("etat", {}, JSON)[0] == 200


def test_les_cours_demandes_couvrent_la_courbe_et_le_relais(tmp_path):
    """Dans dix ans, il faudra encore remonter a decembre 2026 pour enchainer l'historique."""
    demandes = []

    class Espion(FauxCours):
        def lire(self, depuis, forcer=False):
            demandes.append(depuis)
            return FauxCours.lire(self, depuis, forcer)

    h = Horloge("2027-01-05T10:00")
    c = copilote(tmp_path, cours=Espion({"2027-01-05": 40.0}), horloge=h)
    c.etat()
    assert demandes[-1] == "2022-01-01"                            # cinq ans et quelques jours
    h.regler("2036-06-01T10:00")
    c.etat()
    assert demandes[-1] == "2026-12-01"


def test_l_historique_ne_telecharge_rien():
    source = (RACINE / "src" / "quantbot" / "pea_indice.py").read_text(encoding="utf-8")
    assert not re.search(r"https?://|requests|urllib|yfinance", source)
