"""Le moteur du test du filtre a 200 jours, sur donnees FABRIQUEES.

Aucune vraie donnee ici. On verifie que la decision ne lit que le passe, que
l'ordre passe une seance plus tard, que les couts et les pertes sont comptes
comme le dit le protocole. On verifie aussi que, sans effet, aucun critere ne se
declenche plus souvent qu'annonce, et qu'un effet implante est bien detecte.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from quantbot import filtre as F

P = pd.Period


@pytest.fixture(scope="module")
def donnees():
    return F.synthetique(3, effet=1.0)


@pytest.fixture(scope="module")
def fonds(donnees):
    return F.Fonds(donnees[0], donnees[2])


# -- la decision et les mois de detention ------------------------------------------------
def test_la_decision_se_prend_a_la_derniere_cloture_et_l_ordre_passe_a_la_suivante(donnees, fonds):
    c = donnees[0]
    k = list(fonds.mois).index(P("2008-10", "M"))
    d, e, x = c.index[fonds.d[k]], c.index[fonds.e[k]], c.index[fonds.x[k]]
    assert (d, e, x) == (pd.Timestamp("2008-09-30"), pd.Timestamp("2008-10-01"), pd.Timestamp("2008-11-03"))
    assert fonds.signal[k] == float(c[d] > c[c.index <= d].iloc[-200:].mean())
    assert fonds.R[k] == pytest.approx(c[x] / c[e] - 1.0)
    assert fonds.cash[k] == pytest.approx(0.03 * (x - e).days / 360.0)
    assert fonds.mois[0] == P("1991-07", "M") and fonds.mois[-1] == P("2026-11", "M") and len(fonds.mois) == 425
    assert (fonds.e[1:] == fonds.x[:-1]).all()                 # les mois s'enchainent sans trou


def test_modifier_l_avenir_ne_change_aucune_decision_passee(donnees, fonds):
    c = donnees[0].copy()
    coupe = pd.Timestamp("2009-06-30")
    c[c.index > coupe] *= np.linspace(0.5, 3.0, int((c.index > coupe).sum()))
    g = F.Fonds(c, donnees[2])
    connus = np.asarray(fonds.mois <= P("2009-07", "M"))           # decide le 30 juin 2009 au plus tard
    assert np.array_equal(fonds.signal[connus], g.signal[connus])
    assert np.array_equal(fonds.sigma[connus], g.sigma[connus])
    assert not np.array_equal(fonds.signal[~connus], g.signal[~connus])


def test_le_taux_est_celui_du_mois_precedent(donnees):
    t = donnees[2].copy()
    t[P("2008-09", "M")] = 6.0
    f, g = F.Fonds(donnees[0], donnees[2]), F.Fonds(donnees[0], t)
    assert list(f.mois[f.cash != g.cash]) == [P("2008-10", "M")]


def test_un_historique_trop_court_ou_troue_est_refuse(donnees):
    c, _, t = donnees
    with pytest.raises(ValueError, match="200 seances"):
        F.Fonds(c[c.index >= "1991-01-15"], t)
    with pytest.raises(ValueError, match="pas de cours"):
        F.Fonds(c[c.index.to_period("M") != P("2003-05", "M")], t)
    with pytest.raises(ValueError, match="pas de taux"):
        F.Fonds(c, t.drop(P("2010-01", "M")))
    with pytest.raises(ValueError, match="desordre"):
        F.Fonds(c.iloc[::-1], t)


# -- les couts et les liquidites ------------------------------------------------------------
def test_seuls_les_changements_coutent_et_la_vente_bien_plus_que_l_achat():
    c = F.Fonds.couts(np.array([1.0, 1.0, 0.0, 0.0, 1.0, 1.0]))
    assert list(c) == [0.0, 0.0, F.COUT_VENTE, 0.0, F.COUT_ACHAT, 0.0]
    assert F.COUT_VENTE == pytest.approx(0.0055) and F.COUT_ACHAT == pytest.approx(0.0005)
    assert F.Fonds.couts(np.array([0.0, 0.0, 1.0]))[0] == 0.0          # partir dehors ne coute rien


def test_dans_le_pea_les_liquidites_ne_rapportent_rien(fonds):
    n = len(fonds.mois)
    assert np.allclose(fonds.net(np.zeros(n)), 0.0)
    assert np.allclose(fonds.net(np.ones(n)), fonds.R)
    assert np.allclose(fonds.exces(np.zeros(n)), 0.0)                  # au taux monetaire : aucun exces
    assert np.allclose(fonds.exces(np.ones(n)), fonds.R - fonds.cash)


def _courbe_naive(f, D):
    """La courbe du PEA, jour par jour, en boucle : pour verifier le calcul vectorise."""
    v = f.cours.to_numpy()
    valeur, out, avant = 1.0, [1.0], D[0]
    for k in range(len(D)):
        if avant == 1 and D[k] == 0:
            valeur *= 1.0 - F.COUT_VENTE
        if avant == 0 and D[k] == 1:
            valeur *= 1.0 - F.COUT_ACHAT
        avant = D[k]
        for j in range(f.e[k] + 1, f.x[k] + 1):
            if D[k] == 1:
                valeur *= v[j] / v[j - 1]
            out.append(valeur)
    return np.array(out)


def test_la_perte_maximale_suit_la_courbe_quotidienne_couts_compris(fonds):
    rng = np.random.default_rng(0)
    calendriers = [fonds.signal, np.ones(len(fonds.mois)), (rng.random(len(fonds.mois)) < 0.6).astype(float)]
    attendu = []
    for D in calendriers:
        c = _courbe_naive(fonds, D)
        attendu.append(1.0 - (c / np.maximum.accumulate(c)).min())
        assert c[-1] == pytest.approx(np.prod(1.0 + fonds.net(D)))     # la courbe et les mois disent pareil
    assert np.allclose(fonds.pertes(np.array(calendriers)), attendu, atol=2e-6)


def test_un_melange_constant_va_du_fonds_garde_a_rien(fonds):
    garde = fonds.pertes(np.ones(len(fonds.mois)))[0]
    assert fonds.perte_melange(1.0) == pytest.approx(garde)
    assert fonds.perte_melange(0.0) == 0.0
    assert 0.0 < fonds.perte_melange(0.5) < garde


# -- les criteres ------------------------------------------------------------------------------
def test_les_calendriers_au_hasard_gardent_les_memes_durees_et_les_memes_ventes(fonds):
    D = fonds.signal
    rng = np.random.default_rng(1)
    ventes = lambda x: int(((x[:-1] == 1) & (x[1:] == 0)).sum())
    vus = set()
    for _ in range(50):
        h = F.melanger(D, np.ones(len(D), dtype=bool), rng)
        assert h.sum() == D.sum() and ventes(h) == ventes(D) and set(h) == {0.0, 1.0}
        vus.add(h.tobytes())
    assert len(vus) == 50 and D.tobytes() not in vus


def test_le_resultat_est_reproductible_et_complet(donnees):
    a, b = F.tester(*donnees, tirages=200), F.tester(*donnees, tirages=200)
    assert a["c4"] == b["c4"] and a["score"] == b["score"]
    assert a["mois"] == 425 and list(a["mensuel"].columns) == ["signal", "fonds", "taux", "filtre_net"]
    assert a["c4"]["p"] == (1 + a["c4"]["au_moins_aussi_bons"]) / 201
    texte = F.rapport(a)
    texte.encode("ascii")                                            # la console Windows l'affiche telle quelle
    assert "SCORE : %d sur 5" % a["score"] in texte and "Allemagne" in texte


def test_un_pays_de_moins_laisse_deux_negatifs_au_plus(donnees):
    e, pays, t = donnees
    r = F.tester(e, {p: pays[p] for p in list(pays)[:8]}, t, tirages=20)
    assert r["c2"]["pays"] == 8 and r["c2"]["ok"] == (r["c2"]["positifs"] >= 6)


def test_sans_effet_les_criteres_se_trompent_au_taux_annonce():
    """150 marches au hasard : t > 2,5 et p < 0,05 restent rares, et le filtre coute."""
    n, c1, c3, c5, c4_5pc, cinq, cout = 150, 0, 0, 0, 0, 0, []
    for g in range(n):
        r = F.tester(*F.synthetique(500 + g, regimes=False), tirages=99)
        c1 += r["c1"]["ok"]
        c3 += r["c3"]["ok"]
        c5 += r["c5"]["ok"]
        c4_5pc += r["c4"]["p"] <= 0.05
        cinq += r["score"] == 5
        x = r["description"]["choix"]
        cout.append(x["garde"]["rendement"] - x["filtre"]["rendement"])
    assert c1 / n <= 0.03 and c3 / n <= 0.03 and c5 / n <= 0.03
    assert 0.01 <= c4_5pc / n <= 0.10                                # 5 % annonces
    assert cinq == 0
    assert 0.025 < np.mean(cout) < 0.045                             # le filtre coute 3 a 4 points par an


def test_un_effet_fort_est_detecte():
    scores = [F.tester(*F.synthetique(900 + g, effet=2.0), tirages=999)["score"] for g in range(12)]
    assert sum(s == 5 for s in scores) >= 8
