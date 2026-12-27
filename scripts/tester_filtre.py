#!/usr/bin/env python3
"""LE test du filtre a 200 jours sur un fonds indiciel europeen, une seule fois.

    python scripts/tester_filtre.py            # verifie que tout est pret ; ne lance rien
    python scripts/tester_filtre.py --lancer   # verifie, demande confirmation, lance le test

Avant de lancer quoi que ce soit, le script verifie les points suivants. Au
moindre ecart, il refuse :
  1. le test n'a jamais tourne : pas de sortie brute ;
  2. le protocole a son tableau des donnees, et chaque fichier brut a encore
     l'empreinte SHA-256 qui y est consignee ;
  3. le protocole a ses cinq cases "resultat" et la case de l'etape 3, vides ;
  4. le protocole et le code du test sont commites, sans modification en
     cours, et le commit est pousse : sa date sur GitHub fait foi.
Aucune de ces verifications ne calcule un resultat du filtre.

Ensuite, le script ecrit l'en-tete de la sortie brute AVANT de lancer le
calcul. A partir de la, le test compte comme lance. S'il plante, la trace de
l'erreur reste dans la sortie. Le relancer demande d'effacer ce fichier a la
main, ce que le protocole oblige a consigner.

A la fin, il ecrit les resultats dans la sortie brute, remplit la colonne
"resultat" du protocole et la date de l'etape 3. Il reste a committer ces deux
fichiers.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

import _bootstrap  # noqa: F401

import numpy as np
import pandas as pd

import tester_tendance as TT        # les verifications du test de tendance, deja commitees
from quantbot import filtre as F
from quantbot import filtre_donnees as D

RACINE = Path(__file__).resolve().parent.parent
PROTOCOLE = RACINE / "docs" / "protocole_filtre_200_jours.md"
SORTIE = RACINE / "docs" / "filtre_sortie_brute.txt"
BRUT = RACINE / D.BRUT
#: Ce qui doit etre commite tel quel avant le test.
SUIVIS = [PROTOCOLE,
          RACINE / "src" / "quantbot" / "filtre.py",
          RACINE / "src" / "quantbot" / "filtre_donnees.py",
          RACINE / "src" / "quantbot" / "tendance.py",
          RACINE / "src" / "quantbot" / "tendance_donnees.py",
          RACINE / "scripts" / "tester_tendance.py",
          Path(__file__).resolve()]
CONFIRMATION = "LANCER"
CRITERES = {"c1": "| 1 | l'effet existe |",
            "c2": "| 2 | partout, pas sur un seul marché |",
            "c3": "| 3 | mieux que garder moins de fonds |",
            "c4": "| 4 | test du hasard |",
            "c5": "| 5 | net, dans un PEA chez BoursoBank |"}
ETAPE_3 = "| 3 | lancer le test **une seule fois**"


# -- verifications : rien n'est calcule ici -------------------------------------------
def verifier_git() -> tuple:
    """(commit, problemes) : les entrees du test sont-elles commitees et poussees ?"""
    return TT.verifier_git(RACINE, SUIVIS)


def verifier() -> dict:
    """Tout ce qui doit etre vrai avant le test. Ne calcule aucun resultat."""
    if SORTIE.exists():
        return {"problemes": ["le test a deja tourne : %s existe. Le protocole interdit de le relancer."
                              % SORTIE.name], "deja_lance": True}
    texte = PROTOCOLE.read_bytes().decode("utf-8")
    tableau = D.lire_tableau(texte)
    problemes = []
    if not tableau:
        problemes.append("le tableau des donnees manque dans le protocole : lancer d'abord "
                         "python scripts/donnees_filtre.py")
    else:
        problemes += D.verifier_empreintes({f: v[0] for f, v in tableau.items()}, BRUT)
    pays = D.pays_retenus(tableau)
    if tableau and len(pays) < D.PAYS_MIN:
        problemes.append("%d pays retenus : il en faut au moins %d" % (len(pays), D.PAYS_MIN))
    try:                                          # a vide : les cases existent-elles ?
        remplir_protocole(texte, _res_factice(), "01/01/2000")
    except ValueError as exc:
        problemes.append(str(exc))
    commit, p = verifier_git()
    problemes += p
    return {"problemes": problemes, "deja_lance": False, "pays": pays, "commit": commit}


# -- le test ------------------------------------------------------------------------------
def _res_factice() -> dict:
    """Un resultat vide, pour verifier a l'avance que le protocole a ses cases."""
    return {"score": 0,
            "c1": {"pente": 0.0, "t": 0.0, "ok": False},
            "c2": {"par_pays": {p: {"pente": 0.0, "t": 0.0} for p in F.PAYS}, "positifs": 0,
                   "pays": len(F.PAYS), "ok": False},
            "c3": {"alpha_mensuel": 0.0, "t": 0.0, "beta": 0.0, "ok": False},
            "c4": {"perte_max": 0.0, "perte_hasard_mediane": 0.0, "au_moins_aussi_bons": 0,
                   "tirages": F.TIRAGES, "p": 1.0, "ok": False},
            "c5": {"alpha_mensuel": 0.0, "t": 0.0, "alpha_2008": 0.0, "ok": False}}


def cellules(res: dict) -> dict:
    """La colonne "resultat" du protocole, critere par critere."""
    def v(ok):
        return "**oui**" if ok else "non"
    n = TT._n
    c1, c2, c3, c4, c5 = (res[k] for k in ("c1", "c2", "c3", "c4", "c5"))
    negatifs = [F.NOMS_PAYS[p].replace("Suede", "Suède") for p, x in c2["par_pays"].items() if x["pente"] <= 0]
    return {
        "c1": "pente %s, t = %s : %s" % (n(c1["pente"], 3), n(c1["t"]), v(c1["ok"])),
        "c2": "%d sur %d%s : %s" % (c2["positifs"], c2["pays"],
                                    " (négative : %s)" % ", ".join(negatifs) if negatifs else "", v(c2["ok"])),
        "c3": "alpha %s %% par mois, t = %s (bêta %s) : %s"
              % (n(100 * c3["alpha_mensuel"], 3), n(c3["t"]), n(c3["beta"]), v(c3["ok"])),
        "c4": "perte maximale %s %%, contre %s %% pour le hasard médian ; %d tirages sur %d au moins aussi bons ; "
              "p = %s : %s" % (n(100 * c4["perte_max"], 1), n(100 * c4["perte_hasard_mediane"], 1),
                               c4["au_moins_aussi_bons"], c4["tirages"], n(c4["p"], 4), v(c4["ok"])),
        "c5": "alpha %s %% par mois, t = %s ; depuis 2008 : %s %% par mois : %s"
              % (n(100 * c5["alpha_mensuel"], 3), n(c5["t"]), n(100 * c5["alpha_2008"], 3), v(c5["ok"])),
    }


def remplir_protocole(texte: str, res: dict, jour: str) -> str:
    """Remplit les cinq cases "resultat" et la date de l'etape 3, rien d'autre."""
    crlf = "\r\n" in texte
    lignes = texte.replace("\r\n", "\n").split("\n")
    cel = cellules(res)
    faits = set()
    for i, l in enumerate(lignes):
        if not l.rstrip().endswith("| |"):
            continue
        for k, debut in CRITERES.items():
            if l.startswith(debut):
                lignes[i] = l.rstrip()[:-1] + cel[k] + " |"
                faits.add(k)
        if l.startswith(ETAPE_3):
            lignes[i] = l.rstrip()[:-1] + "%s, score %d sur 5 |" % (jour, res["score"])
            faits.add("etape 3")
    manque = (set(CRITERES) | {"etape 3"}) - faits
    if manque:
        raise ValueError("cases introuvables ou deja remplies dans le protocole : %s"
                         % ", ".join(sorted(manque)))
    texte = "\n".join(lignes)
    return texte.replace("\n", "\r\n") if crlf else texte


def decision(score: int) -> str:
    """La decision prevue d'avance par le protocole."""
    if score == 5:
        return "5 sur 5 : la valeur du filtre est demontree au standard du projet. Le copilote PEA l'applique."
    return ("%d sur 5 : la valeur du filtre n'est pas demontree. Le copilote PEA garde le fonds, sans filtre. "
            "Cette idee n'est pas retouchee." % score)


def lancer(etat: dict, maintenant: datetime = None) -> dict:
    """Le test, une seule fois. L'en-tete est ecrit AVANT le calcul."""
    maintenant = maintenant or datetime.now(timezone.utc)
    entete = [
        "Test du filtre a 200 jours sur un fonds indiciel europeen - sortie brute",
        "Etape 3 de docs/protocole_filtre_200_jours.md, lancee une seule fois.",
        "Lance le %s, sur le commit %s." % (maintenant.strftime("%Y-%m-%d %H:%M:%S UTC"), etat["commit"]),
        "Python %s, numpy %s, pandas %s." % (platform.python_version(), np.__version__, pd.__version__),
        "Fichiers bruts : empreintes conformes au protocole.",
        "Fonds : Vanguard European Stock Index (VEURX), dividendes reinvestis, en euros.",
        "Pays (%d) : %s" % (len(etat["pays"]), ", ".join("%s %s" % (F.NOMS_PAYS[p], p) for p in etat["pays"])),
        "Regle : cours > moyenne de %d seances a la derniere cloture du mois ; ordre a la premiere cloture du "
        "mois suivant." % F.MOYENNE,
        "Mois juges : %s a %s ; apres publication : des %s ; pays : des %s."
        % (F.DEBUT_JUGE, F.FIN_JUGE, F.DEBUT_APRES, F.DEBUT_PAYS),
        "Couts : vente %.2f %%, achat %.2f %% ; liquidites a 0 %% (criteres 4 et 5)."
        % (100 * F.COUT_VENTE, 100 * F.COUT_ACHAT),
        "Tirages du critere 4 : %d, graine %d." % (F.TIRAGES, F.GRAINE),
        "", "A partir d'ici, le test compte comme lance.", ""]
    with SORTIE.open("x", encoding="utf-8", newline="\n") as fh:     # "x" : echoue s'il existe
        fh.write("\n".join(entete))
        fh.flush()
        os.fsync(fh.fileno())
    try:
        europe, pays, taux = D.charger(BRUT, etat["pays"])
        res = F.tester(europe, pays, taux)
    except Exception:
        with SORTIE.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write("ECHEC DU CALCUL :\n" + traceback.format_exc())
        raise
    complet = {k: v for k, v in res.items() if k != "mensuel"}
    with SORTIE.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write("--- resultats ---\n" + F.rapport(res) + "\n")
        fh.write("Decision prevue d'avance : %s\n\n" % decision(res["score"]))
        fh.write("--- resultats complets ---\n"
                 + json.dumps(complet, indent=1, ensure_ascii=False, default=TT._json) + "\n\n")
        fh.write("--- mois de detention (signal : 1 dedans, 0 dehors ; fonds : rendement du fonds en euros ;"
                 " taux : liquidites au taux monetaire ; filtre_net : dans le PEA, couts payes) ---\n")
        fh.write("mois,signal,fonds,taux,filtre_net\n")
        for mois, l in res["mensuel"].iterrows():
            fh.write("%s,%d,%.8f,%.8f,%.8f\n" % (mois, l["signal"], l["fonds"], l["taux"], l["filtre_net"]))
    texte = PROTOCOLE.read_bytes().decode("utf-8")
    jour = maintenant.strftime("%d/%m/%Y")
    PROTOCOLE.write_bytes(remplir_protocole(texte, res, jour).encode("utf-8"))
    return res


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lancer", action="store_true", help="lancer le test (une seule fois)")
    args = ap.parse_args(argv)
    os.chdir(str(RACINE))
    etat = verifier()
    if etat["problemes"]:
        print("PAS PRET :")
        for p in etat["problemes"]:
            print("  - " + p)
        return 1 if etat["deja_lance"] else 2
    print("PRET : empreintes conformes, %d pays retenus ; commit %s." % (len(etat["pays"]), etat["commit"][:7]))
    if not args.lancer:
        print("Rien n'a ete lance. Pour lancer LE test : python scripts/tester_filtre.py --lancer")
        return 0
    print()
    print("Le test ne tourne qu'une fois : il ne pourra pas etre relance avec d'autres reglages.")
    if input("Tape %s pour le lancer : " % CONFIRMATION).strip() != CONFIRMATION:
        print("Abandon : rien n'a ete lance.")
        return 3
    print("Calcul en cours (quelques secondes)...")
    res = lancer(etat)
    print()
    print(F.rapport(res))
    print()
    print("Decision prevue d'avance : " + decision(res["score"]))
    print()
    print("Sortie brute : docs/%s ; colonne \"resultat\" du protocole remplie." % SORTIE.name)
    print("A committer et pousser tels quels :")
    print("  git add docs/%s docs/%s" % (SORTIE.name, PROTOCOLE.name))
    print("  git commit -m \"filtre a 200 jours, fonds europeen : le test, %d sur 5\"" % res["score"])
    print("  git push")
    return 0


if __name__ == "__main__":
    sys.exit(main())
