#!/usr/bin/env python3
"""Donnees du test du filtre a 200 jours : telecharger une fois, controler, consigner.

    python scripts/donnees_filtre.py

A lancer AVANT de committer docs/protocole_filtre_200_jours.md. Au momentum
intrajournalier, les donnees ont ete controlees apres le commit : un seuil mal
regle a arrete le protocole. Ici, on controle d'abord.

1. Telecharge dans data/filtre/brut/ les 16 fichiers publics du protocole
   (Yahoo, Reserve federale, FRED, Kenneth French). Un fichier deja present
   n'est JAMAIS retelecharge ; relancer le script reprend ce qui manque.
2. Controle : couverture, trous, cours figes, sauts, dividendes, et deux
   comparaisons independantes (Vanguard contre French, Vanguard contre le fonds
   PEA d'Amundi).
3. Si tout est sain, ecrit le tableau des donnees et des empreintes dans le
   protocole, qu'il reste a relire, committer et pousser.

Ce script ne calcule ni le signal du filtre, ni aucun rendement de la regle.
"""
from __future__ import annotations

import argparse
import os
import sys
import textwrap
import time
from datetime import datetime, timezone
from pathlib import Path

import _bootstrap  # noqa: F401

import donnees_tendance as DT       # le telechargement du protocole de tendance, deja commite
from quantbot import filtre as F
from quantbot import filtre_donnees as D

RACINE = Path(__file__).resolve().parent.parent
PROTOCOLE = RACINE / "docs" / "protocole_filtre_200_jours.md"
BRUT = RACINE / D.BRUT
MANIFESTE = RACINE / D.MANIFESTE
CONTROLE = RACINE / D.DOSSIER / "controle.txt"
MARQUEUR = "*(Tableau rempli par `scripts/donnees_filtre.py`, avant le commit.)*"
PAUSE_YAHOO_S = 2.0                 # Yahoo limite le rythme
MOIS = ("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre",
        "octobre", "novembre", "décembre")


def dire(texte: str) -> None:
    print(texte, flush=True)


# -- 1. telecharger ------------------------------------------------------------------
def telecharger_tout(brut: Path = None, manifeste: Path = None, chercher=DT.telecharger,
                     attendre=time.sleep, maintenant=None) -> tuple:
    """(manifeste, echecs). Garde tel quel tout fichier deja present."""
    brut, manifeste = Path(brut or BRUT), Path(manifeste or MANIFESTE)
    maintenant = maintenant or datetime.now(timezone.utc)
    brut.mkdir(parents=True, exist_ok=True)
    m = D.lire_manifeste(manifeste) if manifeste.exists() else {}
    echecs = []
    for f, (role, source, adresse) in D.FICHIERS.items():
        chemin = brut / f
        if chemin.exists():
            if f not in m:              # present, mais pas inscrit : un arret entre les deux
                m[f] = {"fichier": f, "role": role, "adresse": adresse, "telecharge_utc": "(present)",
                        "octets": chemin.stat().st_size, "sha256": D.sha256(chemin)}
            continue
        m.pop(f, None)
        try:
            octets = chercher(adresse, source)
            chemin.write_bytes(octets)
            try:
                if not len(D.lire(f, brut)):
                    raise ValueError("aucune donnee")
            except Exception as exc:    # illisible : on ne garde pas le fichier
                chemin.unlink()
                raise ValueError("fichier illisible (%s: %s)" % (type(exc).__name__, str(exc)[:80]))
            m[f] = {"fichier": f, "role": role, "adresse": adresse,
                    "telecharge_utc": maintenant.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "octets": len(octets), "sha256": D.sha256(chemin)}
            dire("  ok     %-40s %8d octets" % (f, len(octets)))
            if source == "yahoo":
                attendre(PAUSE_YAHOO_S)
        except Exception as exc:
            if f in D.OPTIONNELS:
                dire("  absent %-40s sans consequence (%s)" % (f, str(exc)[:80]))
            else:
                echecs.append("%s : %s" % (f, str(exc)[:140]))
                dire("  ECHEC  %-40s %s" % (f, str(exc)[:100]))
        D.ecrire_manifeste([m[k] for k in D.FICHIERS if k in m], manifeste)
    D.ecrire_manifeste([m[k] for k in D.FICHIERS if k in m], manifeste)
    return m, echecs


# -- 2. le compte rendu ---------------------------------------------------------------
def _j(t) -> str:
    return t.strftime("%d/%m/%Y")


def _pf(x: float, d: int = 1, signe: bool = False) -> str:
    """Un pourcentage a la francaise : virgule, vrai signe moins."""
    return (("%+.*f %%" if signe else "%.*f %%") % (d, 100 * x)).replace(".", ",").replace("-", "\u2212")


def rapport(res: dict) -> str:
    """En ASCII : la console Windows l'affiche telle quelle."""
    def fonds(nom, c):
        L = ["%s : du %s au %s, %d cours ; plus long trou %d jour(s) ouvre(s), plus longue suite de cours "
             "identiques %d" % (nom, _j(c["debut"]), _j(c["fin"]), c["n"], c["trou_max"], c["fige_max"])]
        L += ["    saut du %s : %+.1f %% ; temoin %+.1f %% -> %s"
              % (_j(s["jour"]), 100 * s["rendement"], 100 * s["temoin"], "confirme" if s["ok"] else "NON confirme")
              for s in c["sauts"]]
        L += ["    DEFAUT : " + x for x in c["defauts"]]
        return L
    L = fonds("Vanguard Europe (VEURX)", res["vanguard"])
    c = res["croise"]
    L += ["    contre le marche europeen de French : correlation %.3f sur %d mois, %+.2f point(s) par an"
          % (c["correlation"], c["mois"], 100 * c["ecart_annuel"]), ""]
    for p, x in res["pays"].items():
        L += fonds("%s (%s)" % (F.NOMS_PAYS[p], p), x)
        if x["annees_sans_dividende"]:
            L.append("    annees sans dividende vu : %s" % ", ".join(map(str, x["annees_sans_dividende"])))
    L.append("")
    for f, (a, b, n) in res["bornes"].items():
        L.append("%s : du %s au %s, %d valeurs" % (D.FICHIERS[f][0].replace("\u00e9", "e"), _j(a), _j(b), n))
    a = res["amundi"]
    L += ["", "Fonds PEA d'Amundi (PCEU), pour information : %s"
          % ("pas de donnees" if a is None else "correlation %.3f avec Vanguard sur %d mois (%s a %s), "
             "%+.2f point(s) par an" % (a["correlation"], a["mois"], a["debut"], a["fin"], 100 * a["ecart_annuel"])),
          "Pays retenus : %d sur %d" % (len(res["retenus"]), len(F.PAYS)), ""]
    L += ["PROBLEME : " + x for x in res["problemes"]] or ["DONNEES SAINES."]
    return "\n".join(L)


def _paragraphe(texte: str, puce: str = "") -> str:
    return "\n".join(textwrap.wrap(texte.replace(" %", "\u00a0%"), width=78, initial_indent=puce,
                                   subsequent_indent=" " * len(puce), break_long_words=False,
                                   break_on_hyphens=False)).replace("\u00a0%", " %")


NOMS_FR = dict(F.NOMS_PAYS, EWD="Suède")
CONTENU = {D.VANGUARD: "fonds européen de Vanguard, en dollars", D.AMUNDI: "fonds PEA d'Amundi, pour information",
           D.FRENCH: "marché européen, contrôle", D.MARK: "marks par dollar", D.EURO: "dollars par euro",
           D.TAUX: "taux interbancaire allemand à 3 mois"}


def _verdict(c: dict) -> str:
    return ("sain" if not c["sauts"] else "sain ; %d saut%s confirmé%s" % (
        len(c["sauts"]), "s" * (len(c["sauts"]) > 1), "s" * (len(c["sauts"]) > 1)))


def bloc_protocole(res: dict, manifeste: dict, jour: str) -> str:
    """Le tableau des donnees et ses notes, pour le protocole."""
    L = [D.ENTETE, "|---|---|---|---|---|---|"]
    for f in [f for f in D.FICHIERS if f in manifeste]:
        code = f[len("yahoo_"):-len(".json")]
        contenu = CONTENU.get(f) or "fonds %s (%s), en dollars" % (NOMS_FR[code], code)
        if f == D.VANGUARD:
            du, au, avis = res["vanguard"]["debut"], res["vanguard"]["fin"], _verdict(res["vanguard"])
        elif code in res["pays"]:
            c = res["pays"][code]
            du, au = c["debut"], c["fin"]
            avis = _verdict(c) if not c["defauts"] else "**exclu** : " + " ; ".join(c["defauts"])
        elif f == D.AMUNDI:
            a = res["amundi"]
            du, au = (None, None) if a is None else (a["debut_cours"], a["fin_cours"])
            avis = "trop court, sans conséquence" if a is None else "ne sert pas au test"
        else:
            du, au, _ = res["bornes"][f]
            avis = "sain"
        L.append("| `%s` | %s | `%s` | %s | %s | %s |" % (
            f, contenu, manifeste[f]["sha256"], "" if du is None else _j(du), "" if au is None else _j(au), avis))
    c, a = res["croise"], res["amundi"]
    exclus = [NOMS_FR[p] for p in F.PAYS if p not in res["retenus"]]
    L += ["", _paragraphe("Téléchargé et contrôlé le %s par `scripts/donnees_filtre.py`, avant le commit de ce "
                          "protocole. Les fichiers sont dans `data/filtre/brut/` (hors du dépôt). %s"
                          % (jour, "**Aucun pays n'est exclu.**" if not exclus
                             else "**Exclu%s : %s.**" % ("s" * (len(exclus) > 1), ", ".join(exclus)))), "",
          _paragraphe("**Le fonds de Vanguard est-il bien le marché européen ?** Ses rendements mensuels ont une "
                      "corrélation de %s avec ceux du marché européen de Kenneth French, sur %d mois. L'écart de "
                      "rendement est de %s par an ; le fonds paie des frais et des impôts sur les dividendes que "
                      "la base de French ne compte pas."
                      % (("%.3f" % c["correlation"]).replace(".", ","), c["mois"],
                         _pf(c["ecart_annuel"], 2, True)), "- ")]
    if a is not None:
        L.append(_paragraphe("**Ressemble-t-il au fonds qu'on achèterait ?** Avec le fonds PEA d'Amundi, en euros, "
                             "la corrélation est de %s sur %d mois (%s à %s), et l'écart de %s par an."
                             % (("%.3f" % a["correlation"]).replace(".", ","), a["mois"], a["debut"], a["fin"],
                                _pf(a["ecart_annuel"], 2, True)), "- "))
    sauts = [(NOMS_FR.get(p, p), s) for p, x in [("Vanguard", res["vanguard"])] + list(res["pays"].items())
             for s in x["sauts"] if s["ok"]]
    if sauts:
        liste = " ; ".join("%s le %s (%s)" % (n, _j(s["jour"]), _pf(s["rendement"], 1, True)) for n, s in sauts)
        L.append(_paragraphe("**Sauts** de plus de 15 %% ou de 10 écarts-types en un jour, tous retrouvés dans la "
                             "base de French : %s." % liste, "- "))
    return "\n".join(L)


# -- 3. consigner ------------------------------------------------------------------------
def consigner(texte: str, bloc: str) -> str:
    """Remplace le marqueur par le tableau. Rien d'autre ne change."""
    crlf = "\r\n" in texte
    t = texte.replace("\r\n", "\n")
    if t.count(MARQUEUR + "\n") != 1:
        raise ValueError("l'emplacement du tableau des donnees est introuvable dans le protocole")
    t = t.replace(MARQUEUR, bloc)
    return t.replace("\n", "\r\n") if crlf else t


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.parse_args(argv)
    os.chdir(str(RACINE))
    texte = PROTOCOLE.read_bytes().decode("utf-8")
    deja = D.lire_tableau(texte)
    if deja:
        ecarts = D.verifier_empreintes({f: v[0] for f, v in deja.items()}, BRUT)
        print("Le tableau des donnees est deja dans le protocole : rien n'est telecharge ni reecrit.")
        print("Empreintes : " + ("toutes conformes." if not ecarts else " ; ".join(ecarts)))
        return 1 if ecarts else 0
    dire("Telechargement (un fichier deja present est garde tel quel) :")
    m, echecs = telecharger_tout()
    if echecs:
        print()
        print("%d fichier(s) manquant(s). Relancer le script reprend la ou il s'est arrete ; si l'echec revient,"
              % len(echecs))
        print("colle cette sortie a Claude :")
        for e in echecs:
            print("  - " + e)
        return 2
    ecarts = D.verifier_empreintes({f: l["sha256"] for f, l in m.items()}, BRUT)
    if ecarts:
        print("Un fichier brut a change depuis son telechargement : " + " ; ".join(ecarts))
        return 2
    res = D.controler(BRUT)
    compte_rendu = rapport(res)
    CONTROLE.write_text(compte_rendu + "\n", encoding="utf-8")
    print()
    print(compte_rendu)
    if res["problemes"]:
        print()
        print("Rien n'est ecrit dans le protocole. Colle cette sortie a Claude avant de committer quoi que ce soit.")
        return 3
    t = datetime.now()
    jour = "%d %s %d" % (t.day, MOIS[t.month - 1], t.year)
    PROTOCOLE.write_bytes(consigner(texte, bloc_protocole(res, m, jour)).encode("utf-8"))
    print()
    print("Tableau ecrit dans docs/%s. Reste a le relire, le committer et le pousser." % PROTOCOLE.name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
