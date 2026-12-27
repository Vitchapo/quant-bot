"""Le telechargement et le controle des donnees du filtre, sur un web FABRIQUE.

Aucune vraie donnee ni aucune connexion ici. On verifie qu'un fichier present
n'est jamais retelecharge, qu'un echec n'ecrit rien dans le protocole, et que
le tableau y entre une seule fois, a sa place, sans toucher a rien d'autre.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import donnees_filtre as S  # noqa: E402
import filtre_synthetique as SY  # noqa: E402
from quantbot import filtre as F  # noqa: E402
from quantbot import filtre_donnees as D  # noqa: E402

VRAIS_DOCS = Path(__file__).resolve().parent.parent / "docs"


@pytest.fixture(scope="module")
def fichiers():
    return SY.octets(SY.series(1))


class Web:
    """Rend les fichiers fabriques par leur adresse ; `pannes` : adresses en echec."""

    def __init__(self, fichiers, pannes=()):
        self.par_adresse = {D.FICHIERS[f][2]: b for f, b in fichiers.items()}
        self.pannes, self.demandes = set(D.FICHIERS[f][2] for f in pannes), []

    def __call__(self, adresse, source):
        self.demandes.append((adresse, source))
        if adresse in self.pannes:
            raise RuntimeError("HTTP Error 503: Service Unavailable")
        return self.par_adresse[adresse]


@pytest.fixture
def depot(tmp_path, monkeypatch, fichiers):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "docs").mkdir()
    protocole = tmp_path / "docs" / "protocole_filtre_200_jours.md"
    protocole.write_bytes(SY.PROTOCOLE.encode("utf-8"))
    monkeypatch.setattr(S, "RACINE", tmp_path)
    monkeypatch.setattr(S, "PROTOCOLE", protocole)
    monkeypatch.setattr(S, "BRUT", tmp_path / D.BRUT)
    monkeypatch.setattr(S, "MANIFESTE", tmp_path / D.MANIFESTE)
    monkeypatch.setattr(S, "CONTROLE", tmp_path / D.DOSSIER / "controle.txt")

    def brancher(web):
        vrai = S.telecharger_tout
        monkeypatch.setattr(S, "telecharger_tout", lambda: vrai(chercher=web, attendre=lambda _: None))
        return web
    return brancher


def test_tout_va_bien_le_tableau_entre_dans_le_protocole(depot, fichiers, capsys):
    web = depot(Web(fichiers))
    assert S.main([]) == 0
    assert len(web.demandes) == len(D.FICHIERS)
    assert {s for _, s in web.demandes} == {"yahoo", "fed", "fred", "french"}
    texte = S.PROTOCOLE.read_text(encoding="utf-8")
    tab = D.lire_tableau(texte)
    assert sorted(tab) == sorted(D.FICHIERS) and D.pays_retenus(tab) == list(F.PAYS)
    assert D.verifier_empreintes({f: v[0] for f, v in tab.items()}, S.BRUT) == []
    # rien d'autre n'a change
    debut, fin = SY.PROTOCOLE.split(S.MARQUEUR)
    assert texte.startswith(debut) and texte.endswith(fin) and S.MARQUEUR not in texte
    sortie = capsys.readouterr().out
    sortie.encode("ascii")
    assert "DONNEES SAINES." in sortie and S.CONTROLE.exists()


def test_une_seconde_fois_rien_n_est_retelecharge_ni_reecrit(depot, fichiers, capsys):
    web = depot(Web(fichiers))
    assert S.main([]) == 0
    texte, n = S.PROTOCOLE.read_bytes(), len(web.demandes)
    assert S.main([]) == 0
    assert S.PROTOCOLE.read_bytes() == texte and len(web.demandes) == n
    f = S.BRUT / "yahoo_EWQ.json"
    f.write_bytes(f.read_bytes() + b"\n")
    assert S.main([]) == 1
    assert "yahoo_EWQ.json : l'empreinte a change" in capsys.readouterr().out


def test_un_echec_n_ecrit_rien_et_la_relance_reprend_ce_qui_manque(depot, fichiers, capsys):
    web = depot(Web(fichiers, pannes=("yahoo_EWI.json", D.FRENCH)))
    assert S.main([]) == 2
    assert S.PROTOCOLE.read_text(encoding="utf-8") == SY.PROTOCOLE
    assert "2 fichier(s) manquant(s)" in capsys.readouterr().out
    avant = {f.name: f.read_bytes() for f in S.BRUT.iterdir()}
    web.pannes.clear()
    web.demandes.clear()
    assert S.main([]) == 0
    assert sorted(a for a, _ in web.demandes) == sorted(D.FICHIERS[f][2] for f in ("yahoo_EWI.json", D.FRENCH))
    assert all((S.BRUT / f).read_bytes() == b for f, b in avant.items())


def test_une_page_web_a_la_place_d_un_fichier_n_est_pas_gardee(depot, fichiers, capsys):
    depot(Web(dict(fichiers, **{D.EURO: b"<html>erreur</html>", "yahoo_EWG.json": b"{}"})))
    assert S.main([]) == 2
    assert not (S.BRUT / D.EURO).exists() and not (S.BRUT / "yahoo_EWG.json").exists()
    assert "fichier illisible" in capsys.readouterr().out


def test_le_fonds_d_amundi_est_facultatif(depot, fichiers, capsys):
    depot(Web(fichiers, pannes=(D.AMUNDI,)))
    assert S.main([]) == 0
    assert "sans consequence" in capsys.readouterr().out
    tab = D.lire_tableau(S.PROTOCOLE.read_text(encoding="utf-8"))
    assert D.AMUNDI not in tab and D.verifier_empreintes({f: v[0] for f, v in tab.items()}, S.BRUT) == []


def test_des_donnees_abimees_n_entrent_pas_dans_le_protocole(depot, fichiers, capsys):
    s = SY.series(1)
    court = SY.octets({D.VANGUARD: s[D.VANGUARD]["1995-01-02":]})
    depot(Web(dict(fichiers, **court)))
    assert S.main([]) == 3
    assert S.PROTOCOLE.read_text(encoding="utf-8") == SY.PROTOCOLE
    assert "PROBLEME : fonds de Vanguard : commence le 1995-01-02" in capsys.readouterr().out


def test_un_pays_exclu_est_dit_dans_le_tableau(depot, fichiers):
    s = SY.series(1)
    court = SY.octets({"yahoo_EWD.json": s["yahoo_EWD.json"]["1999-01-04":]})
    depot(Web(dict(fichiers, **court)))
    assert S.main([]) == 0
    texte = S.PROTOCOLE.read_text(encoding="utf-8")
    ligne = [l for l in texte.split("\n") if l.startswith("| `yahoo_EWD.json`")][0]
    assert "**Exclu : Suède.**" in texte and "| **exclu** : " in ligne and "commence le 1999-01-04" in ligne
    assert "EWD" not in D.pays_retenus(D.lire_tableau(texte))


def test_un_krach_confirme_est_dit_sous_le_tableau(depot, fichiers):
    s = SY.series(1)
    v, r, jour = s[D.VANGUARD].copy(), s[D.FRENCH].copy(), pd.Timestamp("2008-10-10")
    v[v.index >= jour] *= 0.80
    r[jour] = (1 + r[jour]) * 0.80 - 1
    depot(Web(dict(fichiers, **SY.octets({D.VANGUARD: v, D.FRENCH: r}))))
    assert S.main([]) == 0
    texte = " ".join(S.PROTOCOLE.read_text(encoding="utf-8").split())
    assert "sain ; 1 saut confirmé |" in texte
    assert "**Sauts** de plus de 15 % ou de 10 écarts-types en un jour" in texte
    assert "Vanguard le 10/10/2008 (−" in texte


def test_le_protocole_garde_ses_fins_de_ligne_windows(depot, fichiers):
    S.PROTOCOLE.write_bytes(SY.PROTOCOLE.replace("\n", "\r\n").encode("utf-8"))
    depot(Web(fichiers))
    assert S.main([]) == 0
    texte = S.PROTOCOLE.read_bytes().decode("utf-8")
    assert texte.count("\r\n") == texte.count("\n") and D.lire_tableau(texte)


def test_le_vrai_protocole_a_la_place_du_tableau_ou_le_tableau():
    texte = (VRAIS_DOCS / "protocole_filtre_200_jours.md").read_text(encoding="utf-8")
    assert (texte.count(S.MARQUEUR + "\n") == 1) != bool(D.lire_tableau(texte))
