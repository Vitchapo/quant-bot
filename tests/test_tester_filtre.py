"""Le script du test du filtre, sur un depot FABRIQUE.

Aucune vraie donnee ici. On verifie que le script refuse tout ecart avant de
lancer, qu'il ecrit l'en-tete avant de calculer, qu'il ne tourne qu'une fois et
qu'il remplit le protocole sans toucher a rien d'autre.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import donnees_filtre as DF  # noqa: E402
import filtre_synthetique as SY  # noqa: E402
import tester_filtre as S  # noqa: E402
import tester_tendance as TT  # noqa: E402
from quantbot import filtre as F  # noqa: E402
from quantbot import filtre_donnees as D  # noqa: E402

VRAI_TESTER = F.tester
VRAIS_DOCS = Path(__file__).resolve().parent.parent / "docs"


@pytest.fixture(scope="module")
def fichiers():
    return SY.octets(SY.series(2))


def _protocole(brut: Path) -> str:
    m = {f: {"sha256": D.sha256(brut / f)} for f in D.FICHIERS}
    return DF.consigner(SY.PROTOCOLE, DF.bloc_protocole(D.controler(brut), m, "27 décembre 2026"))


@pytest.fixture
def depot(tmp_path, monkeypatch, fichiers):
    monkeypatch.chdir(tmp_path)                      # main() change de dossier : on le rendra
    brut = tmp_path / D.BRUT
    SY.ecrire(brut, fichiers)
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "protocole_filtre_200_jours.md").write_bytes(_protocole(brut).encode("utf-8"))
    monkeypatch.setattr(S, "RACINE", tmp_path)
    monkeypatch.setattr(S, "PROTOCOLE", docs / "protocole_filtre_200_jours.md")
    monkeypatch.setattr(S, "SORTIE", docs / "filtre_sortie_brute.txt")
    monkeypatch.setattr(S, "BRUT", brut)
    monkeypatch.setattr(S, "verifier_git", lambda: ("c0ffee1234567", []))
    monkeypatch.setattr(F, "tester", lambda e, p, t: VRAI_TESTER(e, p, t, tirages=20))
    return tmp_path


# -- avant le test --------------------------------------------------------------------------
def test_sans_lancer_il_verifie_et_ne_lance_rien(depot, capsys):
    assert S.main([]) == 0
    assert "PRET : empreintes conformes, 10 pays retenus" in capsys.readouterr().out
    assert not S.SORTIE.exists()


def test_refuse_si_une_empreinte_a_change_ou_si_un_fichier_manque(depot):
    f = S.BRUT / D.MARK
    octets = f.read_bytes()
    f.write_bytes(octets + b"\n")
    assert S.verifier()["problemes"] == ["%s : l'empreinte a change" % D.MARK]
    f.write_bytes(octets)
    assert S.verifier()["problemes"] == []
    f.unlink()
    assert S.verifier()["problemes"] == ["%s : fichier absent de %s" % (D.MARK, S.BRUT)]


def test_refuse_sans_le_tableau_des_donnees(depot, capsys):
    S.PROTOCOLE.write_bytes(SY.PROTOCOLE.encode("utf-8"))
    assert S.main(["--lancer"]) == 2
    assert "lancer d'abord python scripts/donnees_filtre.py" in capsys.readouterr().out
    assert not S.SORTIE.exists()


def test_refuse_si_une_case_est_introuvable_ou_si_rien_n_est_commite(depot, monkeypatch):
    ligne = "| 4 | test du hasard | 1 000 calendriers | p < 0,005 | |"
    texte = S.PROTOCOLE.read_text(encoding="utf-8")
    S.PROTOCOLE.write_bytes(texte.replace(ligne, ligne[:-1] + "déjà rempli |").encode("utf-8"))
    assert any("cases introuvables" in x and "c4" in x for x in S.verifier()["problemes"])
    S.PROTOCOLE.write_bytes(texte.encode("utf-8"))
    monkeypatch.setattr(S, "verifier_git", lambda: ("", ["docs/x.md n'est pas commite"]))
    assert S.verifier()["problemes"] == ["docs/x.md n'est pas commite"]


# -- le test, une seule fois -----------------------------------------------------------------
def test_le_test_ne_tourne_qu_une_fois(depot, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", lambda _: "LANCER")
    avant = S.PROTOCOLE.read_text(encoding="utf-8")
    assert S.main(["--lancer"]) == 0
    capsys.readouterr().out.encode("ascii")
    sortie = S.SORTIE.read_text(encoding="utf-8")
    assert sortie.index("le test compte comme lance") < sortie.index("--- resultats ---")
    assert "c0ffee1234567" in sortie and "SCORE :" in sortie and "Decision prevue d'avance" in sortie
    assert "graine 20261227" in sortie and "vente 0.55 %, achat 0.05 %" in sortie
    mois = [l for l in sortie.splitlines() if re.match(r"^\d{4}-\d{2},[01],", l)]
    assert mois[0].startswith("1991-07,") and mois[-1].startswith("2026-11,") and len(mois) == 425
    # seules les cinq cases "resultat" et la date de l'etape 3 ont change
    apres = S.PROTOCOLE.read_text(encoding="utf-8")
    changees = [(a, b) for a, b in zip(avant.splitlines(), apres.splitlines()) if a != b]
    assert len(avant.splitlines()) == len(apres.splitlines()) and len(changees) == 6
    assert all(a.endswith("| |") and b.startswith(a[:-1]) and not b.endswith("| |") for a, b in changees)
    # une seconde fois : refus, sans rien toucher
    octets = S.SORTIE.read_bytes()
    assert S.main(["--lancer"]) == 1
    assert S.SORTIE.read_bytes() == octets and "deja tourne" in capsys.readouterr().out


def test_les_pays_exclus_ne_sont_pas_charges(depot, monkeypatch):
    texte = S.PROTOCOLE.read_text(encoding="utf-8")
    lignes = [l.replace("| sain |", "| **exclu** : trou |") if l.startswith("| `yahoo_EWP.json`") else l
              for l in texte.split("\n")]
    S.PROTOCOLE.write_bytes("\n".join(lignes).encode("utf-8"))
    vus = {}

    def espion(e, p, t):
        vus.update(pays=list(p))
        return VRAI_TESTER(e, p, t, tirages=5)
    monkeypatch.setattr(F, "tester", espion)
    monkeypatch.setattr("builtins.input", lambda _: "LANCER")
    assert S.main(["--lancer"]) == 0
    assert vus["pays"] == [p for p in F.PAYS if p != "EWP"]


def test_sans_confirmation_rien_n_est_lance(depot, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda _: "oui")
    assert S.main(["--lancer"]) == 3 and not S.SORTIE.exists()


def test_un_plantage_laisse_sa_trace_et_bloque_la_relance(depot, monkeypatch):
    def plante(e, p, t):
        raise RuntimeError("panne simulee")
    monkeypatch.setattr(F, "tester", plante)
    monkeypatch.setattr("builtins.input", lambda _: "LANCER")
    avant = S.PROTOCOLE.read_bytes()
    with pytest.raises(RuntimeError):
        S.main(["--lancer"])
    sortie = S.SORTIE.read_text(encoding="utf-8")
    assert "ECHEC DU CALCUL" in sortie and "panne simulee" in sortie
    assert S.verifier()["deja_lance"] and S.PROTOCOLE.read_bytes() == avant


def test_la_colonne_resultat_en_clair():
    res = {"score": 2,
           "c1": {"pente": 0.1234, "t": 1.614, "ok": False},
           "c2": {"par_pays": {"EWG": {"pente": 0.1, "t": 1.0}, "EWD": {"pente": -0.02, "t": -0.1}},
                  "positifs": 1, "pays": 2, "ok": False},
           "c3": {"alpha_mensuel": 0.0021, "t": 2.31, "beta": 0.58, "ok": False},
           "c4": {"perte_max": 0.2514, "perte_hasard_mediane": 0.4821, "au_moins_aussi_bons": 4,
                  "tirages": 1000, "p": 0.004995, "ok": True},
           "c5": {"alpha_mensuel": -0.0004, "t": -0.52, "alpha_2008": 0.0011, "ok": False}}
    c = S.cellules(res)
    assert c["c1"] == "pente 0,123, t = 1,61 : non"
    assert c["c2"] == "1 sur 2 (négative : Suède) : non"
    assert c["c3"] == "alpha 0,210 % par mois, t = 2,31 (bêta 0,58) : non"
    assert c["c4"] == ("perte maximale 25,1 %, contre 48,2 % pour le hasard médian ; 4 tirages sur 1000 au moins "
                       "aussi bons ; p = 0,0050 : **oui**")
    assert c["c5"] == "alpha −0,040 % par mois, t = −0,52 ; depuis 2008 : 0,110 % par mois : non"
    assert S.decision(5).startswith("5 sur 5 : la valeur du filtre est demontree")
    assert "garde le fonds, sans filtre" in S.decision(3)


# -- les vrais documents (lus, jamais calcules) ---------------------------------------------------
def test_les_entrees_du_test_doivent_etre_commitees_et_poussees(monkeypatch):
    vu = {}
    monkeypatch.setattr(TT, "verifier_git", lambda racine, suivis: (vu.update(suivis=suivis), ("abc", []))[1])
    assert S.verifier_git() == ("abc", [])
    assert {p.name for p in vu["suivis"]} == {
        "protocole_filtre_200_jours.md", "filtre.py", "filtre_donnees.py", "tendance.py",
        "tendance_donnees.py", "tester_tendance.py", "tester_filtre.py"}
    assert all(Path(p).exists() for p in vu["suivis"])


def test_le_vrai_protocole_a_ses_cases():
    if (VRAIS_DOCS / "filtre_sortie_brute.txt").exists():
        pytest.skip("le test a tourne : les cases sont remplies")
    texte = (VRAIS_DOCS / "protocole_filtre_200_jours.md").read_text(encoding="utf-8")
    rempli = S.remplir_protocole(texte, S._res_factice(), "01/01/2000")
    assert sum(a != b for a, b in zip(texte.splitlines(), rempli.splitlines())) == 6
