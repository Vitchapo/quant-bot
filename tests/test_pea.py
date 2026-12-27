"""Le copilote PEA : combien acheter, et un journal qui ne ment pas.

Aucun reseau : les cours viennent d'un faux telechargement. Les montants sont
inventes : ceux du vrai PEA ne sont pas dans le depot, qui est public.
"""
from __future__ import annotations

import json
import random
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from quantbot import pea
from quantbot.config import Config

RACINE = Path(__file__).resolve().parent.parent
PARIS = timezone(timedelta(hours=1))
FONDS, INDICE = "PCEU.PA", "IMAE.AS"


class Horloge:
    def __init__(self, texte="2027-01-05T10:00"):
        self.regler(texte)

    def regler(self, texte):
        self.t = datetime.fromisoformat(texte).replace(tzinfo=PARIS)

    def __call__(self):
        return self.t


def serie(jours, symbole="x"):
    dernier = max(jours)
    return {"dernier": jours[dernier], "date": dernier, "jours": dict(jours)}


class FauxCours:
    """Ce que `Cours.lire` rend, sans fil ni fichier."""

    def __init__(self, fonds=None, indice=None):
        self.fonds, self.indice = fonds, indice

    def lire(self, depuis, forcer=False):
        return {"fonds": serie(self.fonds) if self.fonds else None,
                "indice": serie(self.indice) if self.indice else None,
                "en_cours": False, "erreur": None}


def copilote(tmp_path, cours=None, horloge=None):
    cfg = Config.load(RACINE / "config" / "pea.yaml")
    return pea.Copilote(cfg, tmp_path / "pea", cours=cours or FauxCours({"2027-01-05": 40.0}),
                        horloge=horloge or Horloge())


# -- 1. l'ordre --------------------------------------------------------------------
def test_l_ordre_achete_le_plus_de_parts_entieres_au_cours_limite():
    o = pea.ordre(1000.0, 40.95, marge=0.01, minimum=100.0)
    assert o["limite"] == 41.36                      # 41,3595, arrondi au centime du dessus
    assert o["parts"] == 24                          # 24 x 41,36 = 992,64 ; 25 en couteraient 1 034
    assert (o["cout"], o["cout_max"]) == (982.80, 992.64)
    assert (o["reste"], o["reste_min"]) == (17.20, 7.36)
    assert o["raison"] is None


def test_l_ordre_ne_depasse_jamais_l_argent_disponible():
    hasard = random.Random(7)
    for _ in range(3000):
        argent, cours = round(hasard.uniform(0, 5000), 2), round(hasard.uniform(5, 300), 2)
        o = pea.ordre(argent, cours, marge=0.01, minimum=100.0)
        assert o["cout_max"] <= argent + 0.005 and o["reste_min"] >= -0.005
        assert o["limite"] >= cours * 1.01 - 1e-9
        if o["parts"]:
            assert o["parts"] * cours >= 100.0 - 1e-6           # jamais sous le minimum
            assert (o["parts"] + 1) * o["limite"] > argent       # et jamais une part de moins que possible
        else:
            assert o["raison"]


def test_un_achat_sous_le_minimum_de_la_banque_attend():
    o = pea.ordre(110.0, 40.0, marge=0.01, minimum=100.0)       # deux parts : 80 euros
    assert o["parts"] == 0 and "3 parts" in o["raison"] and o["reste"] == 110.0
    assert pea.ordre(122.0, 40.0, 0.01, 100.0)["parts"] == 3
    assert pea.ordre(0.0, 40.0, 0.01, 100.0)["raison"] == "Rien a investir."
    assert "ne suffisent pas pour une part" in pea.ordre(150.0, 200.0, 0.01, 100.0)["raison"]


# -- 2. le montant du mois ---------------------------------------------------------
def test_le_premier_mois_prend_le_montant_de_depart_puis_le_montant_habituel(tmp_path):
    h = Horloge("2027-01-05T10:00")
    c = copilote(tmp_path, horloge=h)
    assert c.etat()["demarre"] is False
    d = c.commencer("900", "300,50")
    assert d["ce_mois"]["prevu"] == 900.0 and d["ce_mois"]["prevu_suivant"] == 900.0
    d = c.verser("2027-01-05")
    assert d["ce_mois"]["a_verser"] == 0.0 and d["ce_mois"]["prevu_suivant"] == 300.5
    h.regler("2027-02-01T00:05")
    d = c.etat()
    assert d["ce_mois"]["prevu"] == 300.5 and d["ce_mois"]["premier"] is False


def test_changer_le_montant_du_mois_change_l_ordre_et_rien_d_autre(tmp_path):
    h = Horloge()
    c = copilote(tmp_path, horloge=h)
    c.commencer(900, 300)
    assert c.etat()["ordre"]["parts"] == 22                      # 900 / 40,40
    d = c.regler("450")
    assert d["ce_mois"]["prevu"] == 450.0 and d["ordre"]["parts"] == 11
    assert d["reglages"]["mensuel"] == 300.0                     # les autres mois ne bougent pas
    assert d["ce_mois"]["verse"] == 0.0 and d["operations"] == []
    c.verser("2027-01-05")
    h.regler("2027-02-03T09:00")
    assert c.etat()["ce_mois"]["prevu"] == 300.0


def test_garder_un_montant_pour_les_mois_suivants(tmp_path):
    h = Horloge()
    c = copilote(tmp_path, horloge=h)
    c.commencer(900, 300)
    c.verser("2027-01-05")
    h.regler("2027-02-03T09:00")
    d = c.regler(250, garder=True)
    assert d["ce_mois"]["prevu"] == 250.0 and d["reglages"]["mensuel"] == 250.0
    assert d["ce_mois"]["prevu_suivant"] == 250.0
    assert json.loads((tmp_path / "pea" / "reglages.json").read_text())["mois"] == {}


def test_augmenter_le_montant_apres_avoir_verse_ne_demande_que_la_difference(tmp_path):
    c = copilote(tmp_path)
    c.commencer(500, 300)
    c.verser("2027-01-05")
    c.acheter("2027-01-05", 12, "40,10")
    d = c.regler(700)
    assert d["ce_mois"]["a_verser"] == 200.0
    # 18,80 euros d'especes restantes + 200 a verser, au cours limite de 40,40
    assert d["ordre"]["disponible"] == 218.8 and d["ordre"]["parts"] == 5
    assert d["titre"] == "Janvier 2027 : verse encore 200\u00a0€, puis achete 5 parts."
    assert c.verser("2027-01-05")["compte"]["verse"] == 700.0
    # Baisser le montant sous ce qui est deja verse ne reprend rien.
    assert c.regler(100)["ce_mois"]["a_verser"] == 0.0


def test_un_mois_sans_versement(tmp_path):
    h = Horloge()
    c = copilote(tmp_path, horloge=h)
    c.commencer(500, 300)
    c.verser("2027-01-05")
    c.acheter("2027-01-05", 12, 40)
    h.regler("2027-02-03T09:00")
    d = c.regler(0)
    assert d["ce_mois"]["a_verser"] == 0.0 and d["ordre"]["parts"] == 0
    assert d["titre"] == "Fevrier 2027 : rien a faire."
    with pytest.raises(pea.Refus):
        c.verser("2027-02-03")


def test_les_especes_qui_restent_servent_le_mois_suivant(tmp_path):
    h = Horloge()
    c = copilote(tmp_path, horloge=h)
    c.commencer(500, 300)
    c.verser("2027-01-05")
    d = c.acheter("2027-01-05", 12, 40)
    assert d["compte"]["especes"] == 20.0
    h.regler("2027-02-03T09:00")
    assert c.etat()["ordre"]["disponible"] == 320.0


def test_le_mois_change_a_minuit_a_paris(monkeypatch):
    import pandas as pd

    vrai = pd.Timestamp.now
    monkeypatch.setattr(pd.Timestamp, "now", staticmethod(
        lambda tz=None: pd.Timestamp("2026-12-31T23:30", tz="UTC").tz_convert(tz)), raising=False)
    try:
        assert pea.heure_de_paris().strftime("%Y-%m-%d %H:%M") == "2027-01-01 00:30"
    finally:
        monkeypatch.setattr(pd.Timestamp, "now", vrai, raising=False)
    assert pea.mois_suivant("2026-12") == "2027-01" and pea.mois_suivant("2027-01") == "2027-02"


# -- 3. la phrase du haut de page --------------------------------------------------
def test_la_phrase_suit_le_mois(tmp_path):
    h = Horloge()
    c = copilote(tmp_path, horloge=h)
    assert c.commencer(600.5, 300)["titre"] == "Janvier 2027 : verse 600,50\u00a0€, puis achete 14 parts."
    assert c.verser("2027-01-05")["titre"] == "Janvier 2027 : achete 14 parts."
    d = c.acheter("2027-01-05", 14, 40)
    assert d["titre"] == "C'est fait pour janvier 2027. En fevrier 2027 : verse 300\u00a0€."
    h.regler("2027-02-03T09:00")
    assert c.regler(50)["titre"] == "Fevrier 2027 : verse 50\u00a0€. Trop peu pour acheter ce mois-ci."


def test_sans_cours_la_page_le_demande(tmp_path):
    c = copilote(tmp_path, cours=FauxCours())
    d = c.commencer(600, 300)
    assert d["ordre"] is None and "Il manque le cours" in d["titre"]
    d = c.etat(cours_saisi="40,10")
    assert d["ordre"]["parts"] == 14 and d["cours"]["saisi"] == 40.1
    c.verser("2027-01-05")
    c.acheter("2027-01-05", 14, "40,12")
    assert c.etat()["compte"]["valeur"] is None                  # jamais une valeur inventee
    assert c.etat(cours_saisi=41)["compte"]["valeur"] == round(600 - 14 * 40.12 + 14 * 41, 2)


# -- 4. le journal ne ment pas -----------------------------------------------------
def test_un_achat_sans_versement_est_refuse(tmp_path):
    c = copilote(tmp_path)
    c.commencer(600, 300)
    with pytest.raises(pea.Refus, match="Commence par le versement"):
        c.acheter("2027-01-05", 14, 40)
    assert c.etat()["operations"] == []


def test_un_double_clic_ne_verse_pas_deux_fois(tmp_path):
    c = copilote(tmp_path)
    c.commencer(600, 300)
    c.verser("2027-01-05")
    with pytest.raises(pea.Refus, match="deja dans le journal"):
        c.verser("2027-01-05")
    assert c.etat()["compte"]["verse"] == 600.0


def test_le_montant_note_est_celui_qui_etait_affiche(tmp_path):
    c = copilote(tmp_path)
    c.commencer(600, 300)
    c.regler(350)                                                # un autre onglet a change le montant
    with pytest.raises(pea.Refus, match="350"):
        c.verser("2027-01-05", attendu=600)
    assert c.etat()["compte"]["verse"] == 0.0
    assert c.verser("2027-01-05", attendu=350)["compte"]["verse"] == 350.0


@pytest.mark.parametrize("saisie", [
    dict(jour="2027-01-06", parts=2, prix=40),        # demain
    dict(jour="", parts=2, prix=40),
    dict(jour="2027-01-05", parts=2.5, prix=40),      # une demi-part
    dict(jour="2027-01-05", parts=0, prix=40),
    dict(jour="2027-01-05", parts=2, prix=""),
    dict(jour="2027-01-05", parts=2, prix="quarante"),
    dict(jour="2027-01-05", parts=2, prix=4.01),      # une virgule deplacee
    dict(jour="2027-01-05", parts=2, prix=401),
    dict(jour="2027-01-05", parts=2, prix=40, frais=-1),
    dict(jour="2027-01-05", parts=2, prix=float("nan")),
])
def test_une_faute_de_frappe_n_entre_pas_dans_le_journal(tmp_path, saisie):
    c = copilote(tmp_path)
    c.commencer(6000, 300)
    c.verser("2027-01-05")
    avant = (tmp_path / "pea" / "journal.csv").read_bytes()
    with pytest.raises(pea.Refus):
        c.acheter(**saisie)
    assert (tmp_path / "pea" / "journal.csv").read_bytes() == avant


def test_annuler_garde_la_ligne_et_protege_les_achats(tmp_path):
    c = copilote(tmp_path)
    c.commencer(600, 300)
    c.verser("2027-01-05")
    d = c.acheter("2027-01-05", 14, 40, "1,50")
    assert d["compte"]["especes"] == 38.5 and d["compte"]["frais"] == 1.5
    versement, achat = 1, 2
    with pytest.raises(pea.Refus, match="Annule d'abord l'achat"):
        c.annuler(versement)
    d = c.annuler(achat)
    assert d["compte"]["parts"] == 0 and d["compte"]["especes"] == 600.0
    c.annuler(versement)
    with pytest.raises(pea.Refus):
        c.annuler(versement)
    ops = pea.lire_journal(tmp_path / "pea" / "journal.csv")
    assert len(ops) == 2 and all(o["annule_le"].startswith("2027-01-05T10:00") for o in ops)
    # Le numero d'une ligne annulee ne ressert pas.
    c.verser("2027-01-05")
    assert c.etat()["operations"][0]["id"] == 3


def test_le_plafond_du_pea(tmp_path):
    c = copilote(tmp_path)
    c.commencer(149900, 300)
    c.verser("2027-01-05")
    c.cours.fonds = {"2027-02-03": 40.0}
    c._horloge.regler("2027-02-03T09:00")
    with pytest.raises(pea.Refus, match="plafond"):
        c.regler(101)
    assert c.regler(100)["ce_mois"]["a_verser"] == 100.0
    with pytest.raises(pea.Refus, match="plafond"):
        copilote(tmp_path / "autre").commencer(150001, 0)
    # Le journal lui-meme refuse, meme si les reglages ont ete retouches a la main.
    trop = [dict(id=k, date="2027-01-0%d" % k, operation="versement", montant=80000.0, parts=0,
                 prix=0.0, frais=0.0, saisi_le="", annule_le="") for k in (1, 2)]
    with pytest.raises(pea.Refus, match="plafond"):
        pea.verifier(trop, 150000.0)
    pea.verifier(trop[:1], 150000.0)


def test_le_journal_relu_est_celui_qu_on_a_ecrit(tmp_path):
    c = copilote(tmp_path)
    c.commencer(1000, 300)
    c.verser("2027-01-04")
    c.acheter("2027-01-05", 7, "40,1234", "0,99")
    ops = pea.lire_journal(tmp_path / "pea" / "journal.csv")
    assert [o["operation"] for o in ops] == ["versement", "achat"]
    assert ops[1]["prix"] == 40.1234 and ops[1]["frais"] == 0.99
    assert ops[1]["montant"] == 281.85                           # 7 x 40,1234 + 0,99
    assert pea.lire_journal(tmp_path / "absent.csv") == []
    assert not list((tmp_path / "pea").glob("*.tmp"))


def test_un_journal_ouvert_dans_excel_reste_lisible(tmp_path):
    texte = ",".join(pea.CHAMPS) + "\n1,2027-01-05,versement,5.00,,,,x,\n"
    (tmp_path / "j.csv").write_bytes(b"\xef\xbb\xbf" + texte.replace("\n", "\r\n").encode("utf-8"))
    assert pea.lire_journal(tmp_path / "j.csv")[0]["montant"] == 5.0


@pytest.mark.parametrize("abime", [
    "n'importe quoi\n1,2,3\n",
    ",".join(pea.CHAMPS) + "\n1,2027-01-05,versement,5,,,,x,,colonne en trop\n",
    ",".join(pea.CHAMPS) + "\n1,2027-01-05,versement,5\n",
    ",".join(pea.CHAMPS) + "\n1,2027-01-05,retrait,5,,,,x,\n",
    ",".join(pea.CHAMPS) + "\n1,2027-01-05,versement,nan,,,,x,\n",
    ",".join(pea.CHAMPS) + "\n1,2027-01-05,versement,-5,,,,x,\n",
    ",".join(pea.CHAMPS) + "\n1,2027-01-05,versement,5,,,,x,\n1,2027-01-05,versement,5,,,,x,\n",
])
def test_un_journal_abime_n_est_jamais_reecrit(tmp_path, abime):
    c = copilote(tmp_path)
    c.commencer(600, 300)
    chemin = tmp_path / "pea" / "journal.csv"
    chemin.write_text(abime, encoding="utf-8")
    for geste in (c.etat, lambda: c.verser("2027-01-05"), lambda: c.annuler(1)):
        with pytest.raises(pea.FichierIllisible):
            geste()
    assert chemin.read_text(encoding="utf-8") == abime


def test_des_reglages_abimes_ne_sont_pas_remplaces(tmp_path):
    c = copilote(tmp_path)
    c.commencer(600, 300)
    chemin = tmp_path / "pea" / "reglages.json"
    chemin.write_text("{", encoding="utf-8")
    with pytest.raises(pea.FichierIllisible):
        c.regler(10)
    assert chemin.read_text(encoding="utf-8") == "{"


def test_plusieurs_onglets_a_la_fois(tmp_path):
    """Le serveur repond dans plusieurs fils : aucun achat perdu, aucun numero en double."""
    c = copilote(tmp_path)
    c.commencer(100000, 300)
    c.verser("2027-01-05")
    fils = [threading.Thread(target=c.acheter, args=("2027-01-05", 1, 40)) for _ in range(12)]
    [f.start() for f in fils]
    [f.join() for f in fils]
    d = c.etat()
    assert d["compte"]["parts"] == 12
    assert len({o["id"] for o in d["operations"]}) == 13


# -- 5. la valeur et l'indice ------------------------------------------------------
def test_la_valeur_et_l_ecart_avec_l_indice(tmp_path):
    h = Horloge("2027-02-10T18:00")
    cours = FauxCours({"2027-01-04": 39.0, "2027-01-05": 40.0, "2027-02-03": 42.0, "2027-02-10": 44.0},
                      {"2027-01-04": 95.0, "2027-01-05": 100.0, "2027-02-03": 105.0, "2027-02-10": 110.0})
    c = copilote(tmp_path, cours=cours, horloge=Horloge("2027-01-05T10:00"))
    c.commencer(500, 300)
    c.verser("2027-01-05")
    c.acheter("2027-01-05", 12, 40)                              # reste 20 euros
    c._horloge = h
    h.regler("2027-02-03T10:00")
    c.verser("2027-02-03")
    c.acheter("2027-02-03", 7, 42)                               # reste 26 euros
    h.regler("2027-02-10T18:00")
    d = c.etat()
    assert d["compte"]["especes"] == 26.0
    assert d["compte"]["valeur"] == 26.0 + 19 * 44.0             # 862
    assert d["compte"]["gain"] == 62.0
    assert d["compte"]["prix_moyen"] == pytest.approx((480 + 294) / 19)
    x = d["indice"]["comparaison"]
    # Les memes versements dans l'indice : 500 x 110/100 + 300 x 110/105
    assert x["date"] == "2027-02-10" and x["reference"] == round(550 + 300 * 110 / 105, 2)
    assert x["ecart"] == pytest.approx(862 - x["reference"], abs=0.01)


def test_l_indice_se_compare_a_la_meme_date(tmp_path):
    ops = [dict(id=1, date="2027-01-02", operation="versement", montant=100.0, parts=0, prix=0.0,
                frais=0.0, saisi_le="", annule_le="")]
    fonds = {"2027-01-04": 40.0, "2027-01-05": 41.0}
    indice = {"2026-12-31": 90.0, "2027-01-04": 100.0}           # l'indice d'aujourd'hui manque
    x = pea.contre_indice(ops, fonds, indice)
    # Verse un samedi : l'indice part du premier cours qui suit, le lundi.
    assert x["date"] == "2027-01-04" and x["reference"] == 100.0 and x["ecart"] == 0.0
    assert pea.contre_indice(ops, fonds, {"2027-01-04": 100.0}) is None     # historique trop court
    assert pea.contre_indice([], fonds, indice) is None
    assert pea.contre_indice(ops, None, indice) is None
    plus_tard = [dict(ops[0], date="2027-01-05")]
    assert pea.contre_indice(plus_tard, fonds, indice) is None   # rien a comparer encore


# -- 6. les cours ------------------------------------------------------------------
def reponse_yahoo(devise="EUR", prix=40.95):
    t0 = 1798099200                                              # 24/12/2026 08:00 UTC
    return json.dumps({"chart": {"result": [{
        "meta": {"currency": devise, "gmtoffset": 3600, "regularMarketPrice": prix,
                 "regularMarketTime": t0 + 5 * 3600},
        "timestamp": [t0 - 2 * 86400, t0 - 86400, t0],
        "indicators": {"quote": [{"close": [40.28, None, 40.9]}]}}]}})


def test_lire_yahoo():
    s = pea.lire_yahoo(reponse_yahoo())
    assert s == {"dernier": 40.95, "date": "2026-12-24", "jours": {"2026-12-22": 40.28, "2026-12-24": 40.95}}
    with pytest.raises(ValueError, match="pas en euros"):
        pea.lire_yahoo(reponse_yahoo(devise="GBp"))


class Reseau:
    def __init__(self, pannes=()):
        self.appels, self.pannes = [], set(pannes)

    def __call__(self, symbole, depuis):
        self.appels.append((symbole, depuis))
        if symbole in self.pannes:
            raise OSError("429 Too Many Requests")
        return serie({"2027-01-04": 40.0 if symbole == FONDS else 100.0})


def cours_de_test(tmp_path, reseau, t):
    return pea.Cours(FONDS, [INDICE, "EUNK.DE"], tmp_path / "cours.json", telecharger=reseau,
                     horloge=lambda: t[0], fond=False)


def test_les_cours_viennent_du_cache_entre_deux_lectures(tmp_path):
    reseau, t = Reseau(), [1000.0]
    c = cours_de_test(tmp_path, reseau, t)
    r = c.lire("2027-01-04")
    assert r["fonds"]["dernier"] == 40.0 and r["indice"]["dernier"] == 100.0 and r["erreur"] is None
    assert reseau.appels == [(FONDS, "2026-12-25"), (INDICE, "2026-12-25")]
    t[0] += pea.DUREE_VIE - 1
    c.lire("2027-01-04")
    assert len(reseau.appels) == 2
    # Un autre processus, ou un redemarrage : le cache sur disque suffit.
    assert cours_de_test(tmp_path, reseau, t).lire("2027-01-04")["fonds"]["dernier"] == 40.0
    assert len(reseau.appels) == 2
    # Un achat plus ancien que l'historique garde en cache oblige a relire plus loin.
    t[0] += pea.ENTRE_DEUX_ESSAIS
    c.lire("2026-11-02")
    assert reseau.appels[-1] == (INDICE, "2026-10-23")


def test_une_panne_garde_les_anciens_cours_et_n_insiste_pas(tmp_path):
    reseau, t = Reseau(), [1000.0]
    c = cours_de_test(tmp_path, reseau, t)
    c.lire("2027-01-04")
    reseau.pannes = {FONDS}
    t[0] += pea.DUREE_VIE + 1
    r = c.lire("2027-01-04")
    assert r["fonds"]["dernier"] == 40.0 and r["erreur"].startswith("429") and r["en_cours"] is False
    n = len(reseau.appels)
    t[0] += pea.ENTRE_DEUX_ESSAIS - 1
    c.lire("2027-01-04")
    assert len(reseau.appels) == n
    c.lire("2027-01-04", forcer=True)                            # le bouton, lui, insiste
    assert len(reseau.appels) > n


def test_une_panne_se_dit_en_trois_mots():
    import requests

    rep = requests.Response()
    rep.status_code = 429
    assert pea._panne(requests.HTTPError("429 for url https://...", response=rep)) == "Yahoo refuse (erreur 429)"
    assert pea._panne(requests.ConnectionError("x" * 500)) == "Yahoo ne repond pas"
    assert pea._panne(ValueError("cours en GBp, pas en euros")) == "cours en GBp, pas en euros"


def test_l_indice_passe_a_la_place_suivante(tmp_path):
    reseau = Reseau(pannes={INDICE})
    r = cours_de_test(tmp_path, reseau, [1000.0]).lire("2027-01-04")
    assert [s for s, _ in reseau.appels] == [FONDS, INDICE, "EUNK.DE"]
    assert r["indice"]["dernier"] == 100.0 and r["erreur"] is None


def test_sans_indice_tout_le_reste_marche(tmp_path):
    reseau = Reseau(pannes={INDICE, "EUNK.DE"})
    r = cours_de_test(tmp_path, reseau, [1000.0]).lire("2027-01-04")
    assert r["fonds"]["dernier"] == 40.0 and r["indice"] is None and r["erreur"] is None


@pytest.mark.parametrize("abime", [
    "{", "[]", '{"series": 3}', '{"lu_a": 1000, "depuis": "2027-01-04", "series": {"PCEU.PA": {}}}',
    '{"lu_a": 1000, "depuis": "2027-01-04", "series": {"PCEU.PA": {"dernier": 9, "date": "x", "jours": {}}}}'])
def test_un_cache_abime_se_refait(tmp_path, abime):
    (tmp_path / "cours.json").write_text(abime, encoding="utf-8")
    assert cours_de_test(tmp_path, Reseau(), [1000.0]).lire("2027-01-04")["fonds"]["dernier"] == 40.0


def test_une_panne_de_l_indice_garde_le_precedent(tmp_path):
    reseau, t = Reseau(), [1000.0]
    c = cours_de_test(tmp_path, reseau, t)
    c.lire("2027-01-04")
    reseau.pannes = {INDICE, "EUNK.DE"}
    t[0] += pea.DUREE_VIE + 1
    assert c.lire("2027-01-04")["indice"]["dernier"] == 100.0


def test_une_horloge_qui_recule_ne_fige_pas_les_cours(tmp_path):
    reseau, t = Reseau(), [9e9]
    cours_de_test(tmp_path, reseau, t).lire("2027-01-04")
    n = len(reseau.appels)
    t[0] = 1000.0
    cours_de_test(tmp_path, reseau, t).lire("2027-01-04")
    assert len(reseau.appels) > n


def test_un_cours_trop_vieux_se_signale(tmp_path):
    c = copilote(tmp_path, cours=FauxCours({"2026-12-24": 40.95}), horloge=Horloge("2026-12-28T09:30"))
    assert c.commencer(600, 300)["cours"]["vieux"] is False      # Noel et un week-end, rien de plus
    c._horloge.regler("2027-01-05T09:30")
    assert c.etat()["cours"]["vieux"] is True


# -- 7. les routes -----------------------------------------------------------------
JSON = "application/json"


def test_les_routes(tmp_path):
    c = copilote(tmp_path)
    assert c.repondre("etat", {}, JSON)[1]["demarre"] is False
    assert c.repondre("versement", {"date": "2027-01-05"}, JSON) == (
        400, "Le suivi n'a pas commence sur cette machine.")
    assert c.repondre("commencer", {"depart": "600", "mensuel": "300"}, JSON + "; charset=utf-8")[0] == 200
    assert c.repondre("commencer", {"depart": "1", "mensuel": "1"}, JSON)[0] == 400
    assert c.repondre("montant", {"montant": "350", "garder": True}, JSON)[1]["reglages"]["mensuel"] == 350.0
    assert c.repondre("versement", {"date": "2027-01-05"}, JSON)[1]["compte"]["verse"] == 350.0
    code, d = c.repondre("achat", {"date": "2027-01-05", "parts": "8", "prix": "40,05", "frais": ""}, JSON)
    assert code == 200 and d["compte"]["parts"] == 8
    assert c.repondre("annuler", {"id": 2}, JSON)[1]["compte"]["parts"] == 0
    assert c.repondre("vendre", {}, JSON)[0] == 404              # il n'y a pas de vente
    assert c.repondre("etat", [], JSON)[0] == 400
    json.dumps(d, allow_nan=False)


def test_le_cours_tape_a_la_main_suit_chaque_geste(tmp_path):
    """Un jour ou Yahoo ne repond pas, noter le versement ne doit pas effacer l'ordre."""
    c = copilote(tmp_path, cours=FauxCours())
    c.repondre("commencer", {"depart": 600, "mensuel": 300}, JSON)
    assert c.repondre("montant", {"montant": 500, "cours": "40"}, JSON)[1]["ordre"]["parts"] == 12
    code, d = c.repondre("versement", {"date": "2027-01-05", "montant": 500, "cours": "40"}, JSON)
    assert code == 200 and d["ordre"]["parts"] == 12
    # Un cours illisible ne transforme pas un geste reussi en erreur.
    c.cours.fonds = {"2027-01-05": 40.0}
    code, d = c.repondre("achat", {"date": "2027-01-05", "parts": 2, "prix": 40, "cours": "4"}, JSON)
    assert code == 200 and d["compte"]["parts"] == 2


def test_un_autre_site_ne_peut_rien_ecrire(tmp_path):
    """Un formulaire HTML ne sait envoyer que ces trois types, jamais du JSON."""
    c = copilote(tmp_path)
    for t in ("text/plain", "application/x-www-form-urlencoded", "multipart/form-data", "", None):
        assert c.repondre("commencer", {"depart": 1, "mensuel": 1}, t)[0] == 415
    assert not (tmp_path / "pea").exists()


# -- 8. rien de personnel, aucune banque -------------------------------------------
def test_la_configuration_ne_contient_aucun_montant_personnel():
    cfg = Config.load(RACINE / "config" / "pea.yaml")
    assert set(cfg.as_dict()["versements"]) == {"plafond"}
    assert cfg.get("fonds.isin") == "FR0013412038" and cfg.get("ordre.minimum") == 100
    assert "data/" in (RACINE / ".gitignore").read_text(encoding="utf-8").split()
    assert pea.DOSSIER.parts[0] == "data"


def test_le_module_ne_parle_qu_a_yahoo():
    source = (RACINE / "src" / "quantbot" / "pea.py").read_text(encoding="utf-8")
    assert re.findall(r"https?://([^/\"]+)", source) == ["query1.finance.yahoo.com"]
    assert "requests.post" not in source


def test_les_montants_en_clair():
    assert pea.euros(600) == "600\u00a0€" and pea.euros(1234.5) == "1\u00a0234,50\u00a0€"
    assert pea.euros(-0.05) == "-0,05\u00a0€"
    assert pea.prix_fr(4.095) == "4,095\u00a0€" and pea.prix_fr(40.9) == "40,90\u00a0€"
    assert pea.prix_fr(41.0) == "41,00\u00a0€" and pea.prix_fr(40.1234) == "40,1234\u00a0€"
    for saisie, attendu in (("41,36", 41.36), ("41.36", 41.36), ("1 250 €", 1250.0), ("1\u202f250", 1250.0)):
        assert pea.nombre(saisie, "x") == attendu
    for faux in (None, "", "abc", True, float("inf"), "1,2,3"):
        with pytest.raises(pea.Refus):
            pea.nombre(faux, "x")
