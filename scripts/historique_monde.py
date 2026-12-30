#!/usr/bin/env python3
"""Telecharge et controle l'historique mondial de l'onglet PEA, puis le compare a l'Europe.

    python scripts/historique_monde.py
    python scripts/historique_monde.py --depart 1000 --mensuel 300

Le tableau de bord le fait tout seul en tache de fond ; ce script sert a voir le
controle et les chiffres avant de s'y fier. Il ecrit data/pea/monde.json, jamais
dans le depot : les conditions de la bibliotheque de Kenneth French interdisent de
redistribuer ses donnees.

Code de sortie : 0 = historique sain ; 3 = quelque chose manque ou ne ressemble
pas au vrai fonds (colle alors toute la sortie a Claude).
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import _bootstrap  # noqa: F401

from quantbot import pea, pea_indice, pea_monde
from quantbot.config import Config


def pct(x: float, d: int = 1, signe: bool = False) -> str:
    return (("%+.*f %%" if signe else "%.*f %%") % (d, 100.0 * x)).replace(".", ",")


def euros(x: float) -> str:
    return "{:,.0f}".format(x).replace(",", " ")


def lire_les_cours(fonds: dict, dire) -> tuple:
    """Les cours des quatre groupes, dans l'ordre que la page prefere. Rend (jours, ce qui manque)."""
    depuis = (date.today() - timedelta(days=pea.CINQ_ANS + 10)).isoformat()
    jours, manque = {}, []
    for cle, f in fonds.items():
        jours[cle] = []
        for quoi, symboles in (("fonds PEA", [f["yahoo"]]), ("indice", f["indice_yahoo"])):
            for s in symboles:
                try:
                    r = pea.telecharger(s, depuis)
                except Exception as exc:
                    dire("  %-8s %-10s %-8s %s" % (f["court"], quoi, s, pea._panne(exc)))
                    continue
                dire("  %-8s %-10s %-8s %10s EUR le %s, %d cours" % (
                    f["court"], quoi, s, ("%.2f" % r["dernier"]).replace(".", ","), pea.jour_fr(r["date"]), len(r["jours"])))
                jours[cle].append(r["jours"])
                break
            else:
                manque.append("%s, %s" % (f["court"], quoi))
    return jours, manque


def comparer(r: dict, dire) -> None:
    def quand(j, pas):
        return pea.jour_fr(j) if pas == "jour" else pea.mois_long(j[:7])

    for k, nom in (("tout", "Depuis %s" % pea.mois_long(r["depuis"]["europe"])), ("10", "Sur 10 ans"),
                   ("5", "Sur 5 ans"), ("1", "Sur 1 an")):
        p = r["periodes"][k]
        dire("\n%s (jusqu'au %s)" % (nom, pea.jour_fr(p["dates"][-1])))
        for c in ("europe", "monde", "sans_risque"):
            b = p["bilans"].get(c)
            if not b:
                continue
            t = "  %-12s 10 000 -> %8s   %7s%s" % (c.replace("_", " "), euros(b["valeur"]), pct(b["par_an"], 1, True),
                                                   " par an" if p["ans"] != 1 else "")
            if "chute" in b:
                h = b["chute"]
                t += "   pire chute -%s, %s a %s, retour %s" % (
                    pct(h["taille"], 0), quand(h["sommet"], p["pas"]), quand(h["creux"], p["pas"]),
                    "%s (%s)" % (quand(h["retour"], p["pas"]), h["attente"]) if h["retour"] else "pas encore")
            dire(t)
    dire("\n%s puis %s euros par mois, tous les departs possibles" % (euros(r["depart"]), euros(r["mensuel"])))
    dire("  duree   verse     marche   en perte   pire depart         au milieu   meilleur   sans risque mieux")
    for l in r["durees"]:
        for c, b in l["marches"].items():
            dire("  %2d ans  %7s   %-7s  %8s   %7s (%s)   %8s   %8s   %8s" % (
                l["ans"], euros(l["verse"]), c, pct(b["en_perte"], 0), euros(b["pire"]), b["pire_depart"],
                euros(b["milieu"]), euros(b["meilleur"]), pct(b["sans_risque_mieux"], 0)))
        if "monde_mieux" in l:
            dire("          le monde fait mieux que l'Europe dans %s des departs" % pct(l["monde_mieux"], 0))


def main(argv=None, dire=print, construire=pea_monde.construire, cours=lire_les_cours, dossier=pea.DOSSIER) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--depart", type=float, default=100.0, help="premier versement, pour le tableau")
    ap.add_argument("--mensuel", type=float, default=100.0, help="versement de chaque mois, pour le tableau")
    args = ap.parse_args(argv)
    fonds = Config.load(pea.CONFIG).get("fonds")

    dire("1. Les cours chez Yahoo")
    jours, manque = cours(fonds, dire)
    dire("\n2. L'historique mondial (le fichier de Kenneth French, puis le vrai fonds)")
    problemes = ["cours introuvables : %s" % m for m in manque]
    lignes = None
    try:
        d = construire(fonds[pea.MONDE]["indice_yahoo"])
        lignes = d["lignes"]
        dire("  vrai fonds : %s, depuis %s" % (d["symbole"], pea.mois_long(d["fonds_depuis"])))
        c = d["controle"]
        if c and "correlation" in c:
            dire(("  controle sur %d mois communs : correlation %.3f (il faut %.2f), ecart %+.2f point par an"
                  % (c["mois"], c["correlation"], pea_monde.CORRELATION_MIN, 100 * c["ecart"])).replace(".", ","))
        if c and "recalage" in c:
            dire(("  avant 2009 : recale chaque annee sur l'indice officiel (correction la plus forte : %+.1f %% en %d), "
                  "moins %.2f %% de frais par an" % (100 * c["recalage"]["correction"], c["recalage"]["annee"],
                                                     100 * pea_monde.FRAIS)).replace(".", ","))
        if c and c.get("fiche") and c["fiche"]["calcul"] is not None:
            dire(("  depuis %s : %.2f %% par an ; la fiche de MSCI dit %.2f %%"
                  % (c["fiche"]["depuis"][:4], 100 * c["fiche"]["calcul"], 100 * c["fiche"]["msci"])).replace(".", ","))
        if d["complet"]:
            pea._ecrire(Path(dossier) / "monde.json", json.dumps(d))
            dire("  %d mois, de %s a %s -> %s" % (len(lignes), lignes[0][0], lignes[-1][0], (Path(dossier) / "monde.json").as_posix()))
        else:
            problemes.append("avant 2009 : %s" % d["raison"])
    except Exception as exc:
        problemes.append("historique mondial : %s" % pea._panne(exc))

    dire("\n3. La comparaison")
    comparer(pea_indice.resume(jours, lignes, args.depart, args.mensuel), dire)
    dire("")
    if problemes:
        for p in problemes:
            dire("PROBLEME : %s" % p)
        return 3
    dire("HISTORIQUE SAIN.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
