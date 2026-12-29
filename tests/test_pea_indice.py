"""L'Europe et le monde sur 35 ans : des faits passes, compares sur les memes dates."""
from __future__ import annotations

import json
import math
import re
from datetime import date, timedelta
from pathlib import Path

import pytest

from quantbot import pea, pea_indice as I

from test_pea import FauxCours, FauxMonde, Horloge, JSON, copilote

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


def mois_de_suite(n, debut="1991-07"):
    m = [debut]
    while len(m) < n:
        m.append(pea.mois_suivant(m[-1]))
    return m


def fabriquer(rendements, debut="1991-07"):
    return list(zip(mois_de_suite(len(rendements), debut), rendements))


def sans_risque(taux, debut="1991-07"):
    return I.SansRisque([(m, 0.0, c) for m, c in fabriquer(taux, debut)])


@pytest.fixture(scope="module")
def source():
    return I.lire_source(SOURCE)


@pytest.fixture(scope="module")
def monde(source):
    """Un monde invente, sur les memes mois : l'Europe, un peu decalee."""
    return [(m, 0.9 * r + 0.002 * math.cos(i)) for i, (m, r, _) in enumerate(source)]


# -- la source --------------------------------------------------------------------------
def test_la_source_est_celle_du_test_du_filtre(source):
    """Meme fonds, memes mois : 10 000 euros y deviennent ce que dit le test, au centime."""
    assert (len(source), source[0][0], source[-1][0]) == (425, "1991-07", "2026-11")
    texte = SOURCE.read_text(encoding="utf-8")
    attendu = json.loads(texte[texte.index("{"):texte.rindex("}") + 1])["description"]["choix"]["garde"]
    m = I.Marche([(a, r) for a, r, _ in source])
    assert m.jours is None and m.mois[-1] == "2026-12"
    assert 10000 * m.valeur["2026-12"] == pytest.approx(attendu["dix_mille"], abs=0.01)
    b = I.resume({}, source=SOURCE)["periodes"]["tout"]["bilans"]["europe"]
    assert b["par_an"] == pytest.approx(attendu["rendement"], abs=2e-4)


def test_une_source_a_trous_est_refusee(tmp_path):
    f = tmp_path / "s.txt"
    f.write_text("mois,signal,fonds,taux,filtre_net\n2001-01,1,0.01,0.002,0.01\n2001-03,1,0.01,0.002,0.01\n")
    with pytest.raises(ValueError, match="2001-01"):
        I.lire_source(f)
    f.write_text("rien\n")
    with pytest.raises(ValueError):
        I.lire_source(f)


# -- la suite de l'histoire -------------------------------------------------------------
def test_le_fonds_prend_la_suite_sans_marche():
    jours = seances("2026-11-02", "2027-02-10")
    m = I.Marche(fabriquer([0.0] * 12, "2025-12"), [jours])        # va jusqu'au debut de decembre 2026
    base = jours["2026-12-01"]
    assert m.mois[-3:] == ["2026-12", "2027-01", "2027-02"] and m.valeur["2026-12"] == 1.0
    assert m.valeur["2027-01"] == pytest.approx(jours["2027-01-01"] / base)
    assert m.au("2027-02-10") == pytest.approx(jours["2027-02-10"] / base)
    assert m.au("2027-02-07") == pytest.approx(jours["2027-02-05"] / base)      # un dimanche


def test_le_sans_risque_continue_au_dernier_taux_connu():
    t = sans_risque([0.001] * 11 + [0.002], "2025-12")
    assert t.au("2025-12-01") == 1.0 and t.au("2026-12-01") == pytest.approx(1.001 ** 11 * 1.002)
    assert t.au("2027-12-01") / t.au("2026-12-01") == pytest.approx(1.002 ** (365 / 30.4375))
    assert t.au("2026-12-01") < t.au("2026-12-15") < t.au("2027-01-01")
    assert t.au("2026-01-16") == pytest.approx(1.001 ** (1 + 15 / 31))


def test_un_mois_manquant_chez_yahoo_n_est_pas_saute():
    jours = {j: c for j, c in seances("2026-11-20", "2027-03-10").items() if j[:7] != "2027-01"}
    assert I.Marche(fabriquer([0.0] * 12, "2025-12"), [jours]).mois[-1] == "2026-12"


def test_un_fonds_trop_jeune_laisse_la_place_a_l_indice():
    jeune, indice = seances("2027-01-15", "2027-03-10"), seances("2024-01-02", "2027-03-10", lambda k: 90 + k)
    m = I.Marche(fabriquer([0.0] * 12, "2025-12"), [jeune, indice])
    assert m.jours is indice and m.mois[-1] == "2027-03"
    # Ne en cours de mois : son premier cours n'est pas celui du debut du mois.
    assert I.Marche(fabriquer([0.0] * 12, "2025-12"), [seances("2026-12-10", "2027-03-10")]).jours is None


def test_sans_yahoo_les_courbes_restent_la():
    d = I.resume({}, source=SOURCE)["periodes"]
    assert set(d) == {"1", "5", "10", "tout"} and all(p["pas"] == "mois" for p in d.values())
    assert [len(d[k]["dates"]) for k in ("1", "5", "10", "tout")] == [13, 61, 121, 426]
    assert set(d["1"]["series"]) == {"europe", "sans_risque"}
    assert all(V[0] == 10000.0 for p in d.values() for V in p["series"].values())


def test_un_an_et_cinq_ans_jour_par_jour():
    fonds = seances("2021-11-01", "2027-01-20")
    d = I.resume({"europe": [fonds]}, source=SOURCE)["periodes"]
    assert [d[k]["pas"] for k in ("1", "5", "10", "tout")] == ["jour", "jour", "mois", "mois"]
    assert (d["1"]["dates"][0], d["1"]["dates"][-1], d["5"]["dates"][0]) == ("2026-01-20", "2027-01-20", "2022-01-20")
    assert d["10"]["dates"][-1] == d["tout"]["dates"][-1] == "2027-01-20"
    assert d["1"]["series"]["europe"][-1] == pytest.approx(10000 * fonds["2027-01-20"] / fonds["2026-01-20"], abs=0.1)
    # Un historique plus court que cinq ans ne se fait pas passer pour cinq ans.
    court = I.resume({"europe": [seances("2025-06-02", "2027-01-20")]}, source=SOURCE)["periodes"]
    assert (court["1"]["pas"], court["5"]["pas"]) == ("jour", "mois")


# -- deux marches, les memes dates ---------------------------------------------------------
def test_les_deux_marches_partagent_toutes_leurs_dates(monde):
    europe, indice = seances("2021-11-01", "2027-01-20"), seances("2021-11-01", "2027-01-19", lambda k: 100 + 0.05 * k)
    jeune = seances("2025-03-04", "2027-01-20", lambda k: 5 + 0.002 * k)          # le fonds PEA Monde
    r = I.resume({"europe": [europe], "monde": [jeune, indice]}, monde, source=SOURCE)
    for p in r["periodes"].values():
        assert set(p["series"]) == {"europe", "monde", "sans_risque"}
        assert {len(V) for V in p["series"].values()} == {len(p["dates"])}
        assert all(V[0] == 10000.0 for V in p["series"].values()) and p["dates"] == sorted(set(p["dates"]))
    # Sur un an, le fonds PEA suffit ; sur cinq, il est trop jeune : l'indice, dont le dernier jour manque.
    un, cinq = r["periodes"]["1"], r["periodes"]["5"]
    assert un["dates"][-1] == "2027-01-20"
    assert un["series"]["monde"][-1] == pytest.approx(10000 * jeune["2027-01-20"] / jeune["2026-01-20"], abs=0.1)
    assert cinq["pas"] == "jour" and cinq["dates"][-1] == "2027-01-19"
    assert cinq["series"]["monde"][-1] == pytest.approx(10000 * indice["2027-01-19"] / indice["2022-01-20"], abs=0.1)
    assert [l["ans"] for l in r["durees"]] == [1, 5, 10, 15]
    assert all(set(l["marches"]) == {"europe", "monde"} for l in r["durees"])


def test_un_monde_sans_passe_ne_se_compare_pas_sur_35_ans(monde):
    """Commence en 2009, il aurait l'air d'avoir echappe a deux krachs."""
    r = I.resume({}, [l for l in monde if l[0] >= "2009-10"], source=SOURCE)
    assert "monde" not in r["periodes"]["tout"]["series"]
    assert "monde" in r["periodes"]["10"]["series"] and "monde" in r["periodes"]["5"]["series"]
    assert all(set(l["marches"]) == {"europe"} and "monde_mieux" not in l for l in r["durees"])


def test_un_monde_qui_s_arrete_plus_tot_arrete_les_deux(monde):
    r = I.resume({}, monde[:-3], source=SOURCE)
    assert r["periodes"]["tout"]["dates"][-1] == "2026-09-01"
    assert r["durees"][0]["departs"] == 422 - 12 + 1


def test_l_europe_ne_change_pas_quand_le_monde_arrive(source, monde):
    fonds, indice = seances("2021-11-01", "2027-01-20"), seances("2021-11-01", "2027-01-20", lambda k: 100 + k)
    seule = I.resume({"europe": [fonds]}, None, 700, 250, SOURCE)
    deux = I.resume({"europe": [fonds], "monde": [indice]}, monde, 700, 250, SOURCE)
    for k in ("1", "5", "10", "tout"):
        assert seule["periodes"][k]["bilans"]["europe"] == deux["periodes"][k]["bilans"]["europe"]
    assert [l["marches"]["europe"] for l in seule["durees"]] == [l["marches"]["europe"] for l in deux["durees"]]


# -- les chutes -------------------------------------------------------------------------
def test_la_pire_chute():
    dates = ["2001-0%d-01" % k for k in range(1, 9)]
    c = I.pire_chute(dates, [100, 120, 90, 60, 80, 121, 110, 130])
    assert c == {"taille": 0.5, "sommet": "2001-02-01", "creux": "2001-04-01", "retour": "2001-06-01"}
    assert I.pire_chute(dates[:5], [100, 120, 90, 60, 80])["retour"] is None
    assert I.pire_chute(dates[:3], [1, 2, 3])["taille"] == 0.0


def test_le_bilan_dit_ce_que_la_courbe_montre():
    b = I.resume({}, source=SOURCE)["periodes"]["tout"]["bilans"]["europe"]
    assert (round(b["valeur"]), round(100 * b["par_an"], 1)) == (147565, 7.9)
    c = b["chute"]
    assert (round(100 * c["taille"]), c["sommet"][:7], c["creux"][:7], c["retour"][:7], c["attente"]) == (
        57, "2007-06", "2009-03", "2014-04", "6 ans et 10 mois")
    p = I._periode(1, "mois", ["2001-01-01", "2001-02-01", "2001-03-01"], {"europe": [1.0, 0.5, 0.55]})
    assert p["bilans"]["europe"]["chute"]["retour"] is None and p["bilans"]["europe"]["chute"]["attente"] is None


# -- les versements mensuels --------------------------------------------------------------
def naif(V, i, n, depart, mensuel):
    """Le meme calcul, versement par versement."""
    return sum((depart if k == 0 else mensuel) * V[i + n] / V[i + k] for k in range(n))


def test_les_versements_mensuels_contre_le_calcul_un_par_un(source, monde):
    r = I.resume({}, monde, 700.0, 250.0, SOURCE)
    M = {"europe": I.Marche([(m, x) for m, x, _ in source]), "monde": I.Marche(monde)}
    mois, taux = M["europe"].mois, I.SansRisque(source)
    K = [taux.au(m + "-01") for m in mois]
    for l in r["durees"]:
        n, fins = 12 * l["ans"], {}
        for c, marche in M.items():
            V = [marche.valeur[m] for m in mois]
            F = fins[c] = [naif(V, i, n, 700.0, 250.0) for i in range(len(V) - n)]
            S = [naif(K, i, n, 700.0, 250.0) for i in range(len(V) - n)]
            b = l["marches"][c]
            assert l["verse"] == 700.0 + 250.0 * (n - 1) and l["departs"] == len(F)
            assert b["pire"] == pytest.approx(min(F)) and b["meilleur"] == pytest.approx(max(F))
            assert b["milieu"] == pytest.approx(sorted(F)[len(F) // 2]) and b["pire_depart"] == mois[F.index(min(F))]
            assert b["en_perte"] == pytest.approx(sum(f < l["verse"] for f in F) / len(F))
            assert b["sans_risque_mieux"] == pytest.approx(sum(k > f for f, k in zip(F, S)) / len(F))
        assert l["monde_mieux"] == pytest.approx(
            sum(b > a for a, b in zip(fins["europe"], fins["monde"])) / len(fins["europe"]))


def test_un_marche_plat_ne_gagne_ni_ne_perd():
    marches = {"europe": I.Marche(fabriquer([0.0] * 36))}
    (un_an,) = I.durees(marches, sans_risque([0.001] * 36), 500.0, 100.0)          # trop court pour cinq ans
    b = un_an["marches"]["europe"]
    assert b["pire"] == b["meilleur"] == pytest.approx(1600.0) == un_an["verse"] and b["sans_risque_mieux"] == 1.0


def test_les_longues_durees_sans_preuve_ne_sont_pas_montrees():
    """Vingt ans sur 35 : moins de deux periodes separees, un "0 % de perte" qui ne prouve rien."""
    assert max(I.DUREES) == 15 and [l["ans"] for l in I.resume({}, source=SOURCE)["durees"]] == [1, 5, 10, 15]


# -- par la page --------------------------------------------------------------------------
def test_la_route_de_l_indice(tmp_path, monkeypatch, monde):
    monkeypatch.chdir(RACINE)
    jours = seances("2021-12-01", "2027-01-05")
    c = copilote(tmp_path, cours=FauxCours(jours, jours, None, jours), monde=FauxMonde(monde, True, raison=None))
    code, d = c.repondre("indice", {}, JSON)
    assert code == 200 and (d["depart"], d["mensuel"]) == (100.0, 100.0)      # avant de commencer
    assert d["noms"] == {"europe": "Europe", "monde": "Monde"} and d["monde"]["complet"]
    assert set(d["periodes"]["5"]["series"]) == {"europe", "monde", "sans_risque"} and d["periodes"]["5"]["pas"] == "jour"
    c.commencer(700, 250, "monde")
    d = c.repondre("indice", {}, JSON)[1]
    assert (d["depart"], d["mensuel"]) == (700.0, 250.0) and d["durees"][0]["verse"] == 700 + 11 * 250
    c.regler(300, garder=True)
    assert c.repondre("indice", {}, JSON)[1]["mensuel"] == 300.0
    json.dumps(d, allow_nan=False)
    assert c.repondre("indice", {}, "text/plain")[0] == 415


def test_le_monde_en_panne_laisse_l_europe(tmp_path, monkeypatch):
    monkeypatch.chdir(RACINE)
    d = copilote(tmp_path, monde=FauxMonde(raison="le site ne repond pas")).repondre("indice", {}, JSON)[1]
    assert set(d["periodes"]["tout"]["series"]) == {"europe", "sans_risque"}
    assert d["monde"] == {"complet": False, "en_cours": False, "raison": "le site ne repond pas"}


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
        def lire(self, depuis, forcer=False, d_abord=None):
            demandes.append((depuis, d_abord))
            return FauxCours.lire(self, depuis, forcer)

    h = Horloge("2027-01-05T10:00")
    c = copilote(tmp_path, cours=Espion({"2027-01-05": 40.0}, monde={"2027-01-05": 6.4}), horloge=h)
    c.commencer(600, 300, "monde")
    assert demandes[-1] == ("2022-01-01", "fonds:monde")           # cinq ans et quelques jours
    h.regler("2036-06-01T10:00")
    c.etat()
    assert demandes[-1][0] == "2026-12-01"


def test_l_historique_ne_telecharge_rien():
    source = (RACINE / "src" / "quantbot" / "pea_indice.py").read_text(encoding="utf-8")
    assert not re.search(r"https?://|import requests|urllib|yfinance", source)
