"""Le copilote PEA : un fonds, un achat par mois, jamais de vente.

Le filtre a 200 jours a rate son test (docs/protocole_filtre_200_jours.md, 4 sur
5 le 27 decembre 2026). La decision prevue d'avance s'applique : on garde le
fonds, sans filtre. Il reste une question chaque mois : avec l'argent verse,
combien de parts acheter ?

Ce module y repond et tient le journal de ce qui a VRAIMENT ete fait. Il ne
parle jamais a la banque : aucun identifiant, aucun ordre envoye. L'ordre se
passe a la main, puis se note ici.

Deux fonds au choix, Europe ou Monde (config/pea.yaml). On en suit un a la fois :
changer de fonds change les prochains achats, jamais les parts deja achetees. Les
courbes des deux marches sur 35 ans sont dans pea_indice.py et pea_monde.py.

Quatre fichiers dans data/pea/, hors du depot parce que le depot est public :
  reglages.json   fonds suivi, montant de depart, montant habituel, montants
                  changes pour un mois
  journal.csv     versements et achats notes ; une ligne annulee y reste, datee
  cours.json      derniers cours des fonds et des indices (un simple cache)
  monde.json      l'historique du marche mondial (un simple cache aussi)

Ce qui compte pour le calcul de l'ordre :
  * le montant du mois se compte en entier : ce qui est deja verse ce mois-ci en
    est deduit. Passer de 500 a 700 apres avoir verse 500, c'est 200 de plus ;
  * les especes qui restent d'un mois sur l'autre servent au mois suivant ;
  * on compte les parts au cours LIMITE, pas au dernier cours : l'ordre passe
    toujours, meme si le fonds a un peu monte depuis.
"""
from __future__ import annotations

import csv
import io
import json
import math
import os
import platform
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from .config import Config

CONFIG = Path("config/pea.yaml")
DOSSIER = Path("data/pea")
VERSEMENT, ACHAT = "versement", "achat"
CHAMPS = ("id", "date", "operation", "fonds", "montant", "parts", "prix", "frais", "saisi_le", "annule_le")
#: Les journaux d'avant le choix du fonds n'ont pas cette colonne : tout y etait en Europe.
ANCIENS_CHAMPS = tuple(c for c in CHAMPS if c != "fonds")
EUROPE, MONDE = "europe", "monde"
MOIS_LONGS = ("janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout",
              "septembre", "octobre", "novembre", "decembre")
NB = "\u00a0"                       # espace insecable
CENT = 0.005                        # tolerance : un demi-centime
ECART_PRIX_MAX = 0.25               # prix saisi contre cours du jour : au-dela, faute de frappe
SEANCES_VIEUX = 2                   # au-dela, le dernier cours connu est trop vieux
CINQ_ANS = 1830                     # jours : la plus longue courbe jour par jour
DUREE_VIE = 900.0                   # un cours se relit au plus tous les quarts d'heure
ENTRE_DEUX_ESSAIS = 120.0           # apres un echec


class Refus(ValueError):
    """Une saisie impossible. Le message s'affiche tel quel dans la page."""


class FichierIllisible(RuntimeError):
    """Un fichier abime n'est jamais reecrit : on le signale, on le repare a la main."""


# =============================================================================
# 1. Petits outils
# =============================================================================
def heure_de_paris() -> datetime:
    """Le mois change a minuit a PARIS ; le serveur, lui, vit en temps universel."""
    import pandas as pd

    return pd.Timestamp.now(tz="Europe/Paris").to_pydatetime()


def nombre(x, nom: str) -> float:
    """Un nombre saisi : 41.36, "41,36" ou "1 250 €". Refuse tout le reste."""
    if isinstance(x, str):
        for c in (" ", NB, "\u202f", "€"):
            x = x.replace(c, "")
        x = x.replace(",", ".")
    try:
        if x is None or isinstance(x, bool):
            raise ValueError
        v = float(x)
    except (TypeError, ValueError):
        raise Refus("%s : nombre attendu." % nom)
    if not math.isfinite(v):
        raise Refus("%s : nombre attendu." % nom)
    return v


def euros(x: float) -> str:
    """600.0 -> "600 €" ; 1234.5 -> "1 234,50 €"."""
    v = round(float(x), 2)
    t = "{:,.2f}".format(abs(v)).replace(",", NB).replace(".", ",")
    if t.endswith(",00"):
        t = t[:-3]
    return ("-" if v < 0 else "") + t + NB + "€"


def prix_fr(x: float) -> str:
    """Un cours garde ses decimales : 4.095 -> "4,095 €", 40.9 -> "40,90 €"."""
    t = ("%.4f" % x).rstrip("0")
    while len(t.split(".")[1]) < 2:
        t += "0"
    return t.replace(".", ",") + NB + "€"


def jour_fr(iso: str) -> str:
    return "%s/%s/%s" % (iso[8:10], iso[5:7], iso[:4])


def mois_long(mois: str) -> str:
    return "%s %s" % (MOIS_LONGS[int(mois[5:7]) - 1], mois[:4])


def mois_suivant(mois: str) -> str:
    a, m = int(mois[:4]), int(mois[5:7])
    return "%04d-%02d" % (a + m // 12, m % 12 + 1)


def _parts(n: int) -> str:
    return "%d part%s" % (n, "s" if n > 1 else "")


def _ecrire(chemin: Path, texte: str) -> None:
    """Ecriture atomique : un lecteur voit l'ancien fichier ou le nouveau, jamais la moitie."""
    chemin.parent.mkdir(parents=True, exist_ok=True)
    tmp = chemin.with_name("%s.%d-%d.tmp" % (chemin.name, os.getpid(), threading.get_ident()))
    try:
        with open(tmp, "w", encoding="utf-8", newline="") as fh:
            fh.write(texte)
            fh.flush()
            os.fsync(fh.fileno())
        for essai in range(10):
            try:
                os.replace(tmp, chemin)
                return
            except PermissionError:
                # Windows : un lecteur (Excel, l'antivirus) tient le fichier ouvert.
                if essai == 9:
                    raise Refus("%s est ouvert dans un autre programme : ferme-le et recommence."
                                % chemin.name)
                time.sleep(0.05)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


# =============================================================================
# 2. Le journal
# =============================================================================
def lire_journal(chemin: Path) -> list:
    if not chemin.exists():
        return []
    try:
        with open(chemin, newline="", encoding="utf-8-sig") as fh:
            lecteur = csv.DictReader(fh)
            if tuple(lecteur.fieldnames or ()) not in (CHAMPS, ANCIENS_CHAMPS):
                raise ValueError("colonnes inattendues")
            ops = []
            for l in lecteur:
                if None in l or None in l.values():
                    raise ValueError("ligne %s : colonnes en trop ou manquantes" % l.get("id"))
                if l["operation"] not in (VERSEMENT, ACHAT):
                    raise ValueError("operation inconnue : %r" % l["operation"])
                date.fromisoformat(l["date"])
                o = {"id": int(l["id"]), "date": l["date"], "operation": l["operation"],
                     "fonds": l.get("fonds", EUROPE), "montant": float(l["montant"]), "parts": int(l["parts"] or 0),
                     "prix": float(l["prix"] or 0.0), "frais": float(l["frais"] or 0.0),
                     "saisi_le": l["saisi_le"], "annule_le": l["annule_le"] or ""}
                achat = o["operation"] == ACHAT
                if not (o["fonds"] and 0 < o["montant"] < math.inf and 0 <= o["prix"] < math.inf
                        and 0 <= o["frais"] < math.inf and (not achat or (o["parts"] >= 1 and o["prix"] > 0))):
                    raise ValueError("ligne %s incoherente" % l["id"])
                ops.append(o)
            if len({o["id"] for o in ops}) != len(ops):
                raise ValueError("deux lignes ont le meme numero")
            return ops
    except (OSError, UnicodeDecodeError, csv.Error, KeyError, TypeError, ValueError) as exc:
        raise FichierIllisible("journal illisible (%s) : %s. Rien n'a ete modifie." % (chemin, exc))


def texte_journal(ops: list) -> str:
    sortie = io.StringIO()
    w = csv.writer(sortie, lineterminator="\n")
    w.writerow(CHAMPS)
    for o in ops:
        achat = o["operation"] == ACHAT
        w.writerow([o["id"], o["date"], o["operation"], o["fonds"], "%.2f" % o["montant"],
                    o["parts"] if achat else "", ("%.4f" % o["prix"]) if achat else "",
                    ("%.2f" % o["frais"]) if achat else "", o["saisi_le"], o["annule_le"]])
    return sortie.getvalue()


def actives(ops: list) -> list:
    """Les operations non annulees, dans l'ordre : le meme jour, le versement passe avant l'achat."""
    return sorted((o for o in ops if not o["annule_le"]),
                  key=lambda o: (o["date"], o["operation"] != VERSEMENT, o["id"]))


def solde(ops: list, jusqua: str = "9999-12-31") -> dict:
    """Les totaux ; `parts` et `cout` sont tenus fonds par fonds."""
    s = {"verse": 0.0, "achats": 0.0, "frais": 0.0, "parts": {}, "cout": {}}
    for o in actives(ops):
        if o["date"] > jusqua:
            continue
        if o["operation"] == VERSEMENT:
            s["verse"] += o["montant"]
        else:
            s["achats"] += o["montant"]
            s["frais"] += o["frais"]
            s["parts"][o["fonds"]] = s["parts"].get(o["fonds"], 0) + o["parts"]
            s["cout"][o["fonds"]] = s["cout"].get(o["fonds"], 0.0) + o["montant"]
    s["especes"] = round(s["verse"] - s["achats"], 2)
    s["verse"], s["achats"], s["frais"] = (round(s[c], 2) for c in ("verse", "achats", "frais"))
    return s


def verifier(ops: list, plafond: float) -> None:
    """Refuse un journal impossible : plus d'achats que d'especes, ou plafond depasse."""
    verse = achats = 0.0
    for o in actives(ops):
        if o["operation"] == VERSEMENT:
            verse += o["montant"]
            if verse > plafond + CENT:
                raise Refus("Le total verse atteindrait %s, au-dessus du plafond du PEA (%s)."
                            % (euros(verse), euros(plafond)))
        else:
            if achats + o["montant"] > verse + CENT:
                raise Refus("L'achat du %s coute %s, mais le journal n'a que %s d'especes a cette "
                            "date. Commence par le versement."
                            % (jour_fr(o["date"]), euros(o["montant"]), euros(verse - achats)))
            achats += o["montant"]


# =============================================================================
# 3. Le montant du mois et l'ordre
# =============================================================================
def prevu(reglages: dict, ops: list, mois: str) -> float:
    """Ce qu'on compte verser pendant `mois`, en tout.

    Le montant change expres pour ce mois ; sinon celui du depart, tant qu'aucun
    versement n'est note avant ce mois ; sinon le montant habituel.
    """
    if mois in reglages["mois"]:
        return reglages["mois"][mois]
    return reglages["depart"] if premier_mois(ops, mois) else reglages["mensuel"]


def premier_mois(ops: list, mois: str) -> bool:
    return not any(o["operation"] == VERSEMENT and o["date"][:7] < mois for o in actives(ops))


def verse_pendant(ops: list, mois: str) -> float:
    return round(sum(o["montant"] for o in actives(ops)
                     if o["operation"] == VERSEMENT and o["date"][:7] == mois), 2)


def ordre(disponible: float, cours: float, marge: float, minimum: float) -> dict:
    """Le plus de parts entieres qui tiennent dans `disponible` AU COURS LIMITE.

    `parts` vaut 0 quand aucun achat n'est possible, et `raison` dit pourquoi.
    """
    limite = math.ceil(round(cours * (1.0 + marge) * 100.0, 6)) / 100.0
    n = int((disponible + CENT) // limite)
    r = {"parts": n, "limite": limite, "cours": cours, "disponible": round(disponible, 2),
         "raison": None}
    # Le minimum se verifie au dernier cours, le plus bas des deux : un ordre
    # accepte au cours limite pourrait etre refuse au prix du marche.
    necessaires = max(1, int(math.ceil(minimum / cours - 1e-9)))
    if n < necessaires:
        r["parts"] = 0
        if disponible < CENT:
            r["raison"] = "Rien a investir."
        elif necessaires == 1:
            r["raison"] = ("%s ne suffisent pas pour une part (%s au plus)."
                           % (euros(disponible), euros(limite)))
        else:
            r["raison"] = ("%s ne suffisent pas : BoursoBank refuse un achat de moins de %s, soit "
                           "%d parts au cours actuel." % (euros(disponible), euros(minimum), necessaires))
    r["cout"] = round(r["parts"] * cours, 2)
    r["cout_max"] = round(r["parts"] * limite, 2)
    r["reste"] = round(disponible - r["cout"], 2)
    r["reste_min"] = round(disponible - r["cout_max"], 2)
    return r


# =============================================================================
# 4. La valeur, et la comparaison avec l'indice
# =============================================================================
def cloture(jours: dict, jour: str):
    """Dernier cours connu a `jour` inclus ; None s'il n'y en a pas encore."""
    connus = [j for j in jours if j <= jour]
    return jours[max(connus)] if connus else None


def contre_indice(ops: list, fonds: dict, indices: dict):
    """Le PEA contre les MEMES versements places en entier dans l'indice, sans frais.

    `fonds` et `indices` : {cle du fonds: {date: cours}}. Chaque versement va dans
    l'indice du fonds suivi ce jour-la : apres un changement de fonds, l'ecart
    mesure toujours l'execution, pas le choix du marche.

    A la derniere date ou tous ont un cours : comparer le fonds de ce soir a
    l'indice d'hier ferait passer une journee de bourse pour un ecart. Un
    versement fait un jour sans bourse part du premier cours qui suit.
    """
    faites = actives(ops)
    utiles = ([fonds.get(c) for c in {o["fonds"] for o in faites if o["operation"] == ACHAT}]
              + [indices.get(c) for c in {o["fonds"] for o in faites if o["operation"] == VERSEMENT}])
    if not utiles or not all(utiles):
        return None
    fin = min(max(jours) for jours in utiles)
    versements = [o for o in faites if o["operation"] == VERSEMENT and o["date"] <= fin]
    if not versements:
        return None
    reference = 0.0
    for o in versements:
        indice = indices[o["fonds"]]
        suivants = [j for j in indice if o["date"] <= j <= fin]
        if not suivants or min(indice) > o["date"]:
            return None                             # historique trop court pour ce versement
        reference += o["montant"] * cloture(indice, fin) / indice[min(suivants)]
    s = solde(ops, fin)
    if any(cloture(fonds[c], fin) is None for c in s["parts"]):
        return None
    valeur = s["especes"] + sum(n * cloture(fonds[c], fin) for c, n in s["parts"].items())
    return {"date": fin, "valeur": round(valeur, 2), "reference": round(reference, 2),
            "ecart": round(valeur - reference, 2), "ecart_pct": valeur / reference - 1.0}


# =============================================================================
# 5. Les cours
# =============================================================================
_YAHOO = "https://query1.finance.yahoo.com/v8/finance/chart/%s"


def lire_yahoo(brut: str) -> dict:
    """La reponse de Yahoo -> {"dernier", "date", "jours": {date: cours}}. Refuse tout ce qui n'est pas en euros."""
    res = json.loads(brut)["chart"]["result"][0]
    meta = res["meta"]
    if meta.get("currency") != "EUR":
        raise ValueError("cours en %s, pas en euros" % meta.get("currency"))
    decalage = int(meta.get("gmtoffset") or 0)

    def jour(t):
        return (datetime(1970, 1, 1) + timedelta(seconds=int(t) + decalage)).strftime("%Y-%m-%d")

    jours = {}
    clotures = res["indicators"]["quote"][0].get("close") or []
    for t, c in zip(res.get("timestamp") or [], clotures):
        if c is not None and math.isfinite(c) and c > 0:
            jours[jour(t)] = round(float(c), 4)
    p, t = meta.get("regularMarketPrice"), meta.get("regularMarketTime")
    if p and t and math.isfinite(p) and p > 0:
        jours[jour(t)] = round(float(p), 4)
    if not jours:
        raise ValueError("aucun cours dans la reponse")
    dernier = max(jours)
    return {"dernier": jours[dernier], "date": dernier, "jours": jours}


def telecharger(symbole: str, depuis: str) -> dict:
    """Cours quotidiens en euros depuis `depuis` : Yahoo en direct, sinon par yfinance."""
    import requests

    from .tendance_donnees import entete

    debut = int((datetime.strptime(depuis, "%Y-%m-%d") - datetime(1970, 1, 1)).total_seconds())
    try:
        rep = requests.get(_YAHOO % symbole, timeout=20, headers={"User-Agent": entete("yahoo")},
                           params={"period1": debut, "period2": int(time.time()) + 86400,
                                   "interval": "1d"})
        rep.raise_for_status()
        return lire_yahoo(rep.text)
    except Exception as exc:
        premiere = exc
    try:
        from .datafeed import _download_yfinance

        d = _download_yfinance([symbole], depuis, None)[symbole]
        jours = {j.strftime("%Y-%m-%d"): round(float(c), 4) for j, c in d["close"].items()}
        dernier = max(jours)
        return {"dernier": jours[dernier], "date": dernier, "jours": jours}
    except Exception:
        raise premiere


MUET = "Yahoo ne repond pas"


def _panne(exc: Exception) -> str:
    """Une panne de reseau en trois mots : la page n'a que faire d'une adresse de 200 caracteres."""
    code = getattr(getattr(exc, "response", None), "status_code", None)
    if code:
        return "Yahoo refuse (erreur %d)" % code
    if type(exc).__name__ in ("ConnectionError", "ProxyError", "SSLError", "Timeout",
                              "ConnectTimeout", "ReadTimeout"):
        return MUET
    return (str(exc) or type(exc).__name__)[:80]


class Cours:
    """Les cours des fonds et des indices : lus dans le cache, rafraichis en tache de fond.

    `groupes` : {cle: [symboles]}, un groupe par serie voulue ; dans un groupe, le
    premier symbole qui repond sert. `lire()` n'attend jamais le reseau. Un echec
    garde les anciens cours et laisse son message ; la page sait s'en passer, on y
    tape le cours a la main.
    """

    def __init__(self, groupes: dict, chemin, telecharger=telecharger, horloge=time.time, fond=True):
        self.groupes = {cle: list(symboles) for cle, symboles in groupes.items()}
        self.chemin = Path(chemin)
        self._telecharger, self._horloge, self._fond = telecharger, horloge, fond
        self._verrou = threading.Lock()
        self._table = None
        self._en_cours = False
        self._dernier_essai = None
        self._pannes = {}

    def _charger(self) -> None:
        if self._table is None:
            try:
                t = json.loads(self.chemin.read_text(encoding="utf-8"))
                series = {}
                for cle, s in t["series"].items():
                    if s["jours"][s["date"]] != s["dernier"]:
                        raise ValueError
                    # Un symbole qui n'est plus celui de la configuration ne sert plus.
                    if s["symbole"] in self.groupes.get(cle, []):
                        series[cle] = s
                self._table = {"lu_a": float(t["lu_a"]), "depuis": str(t["depuis"]), "series": series}
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                self._table = {}                    # un cache abime, ou d'une ancienne version, se refait

    def lire(self, depuis: str, forcer: bool = False, d_abord: str = None) -> dict:
        with self._verrou:
            self._charger()
            t, maintenant = self._table, self._horloge()
            perime = (abs(maintenant - t.get("lu_a", 0.0)) > DUREE_VIE or bool(self._pannes)
                      or any(cle not in t.get("series", {}) for cle in self.groupes)
                      or t.get("depuis", "9999") > depuis)
            assez_attendu = (self._dernier_essai is None or forcer
                             or maintenant - self._dernier_essai >= ENTRE_DEUX_ESSAIS)
            essayer = (perime or forcer) and assez_attendu and not self._en_cours
            if essayer:
                self._en_cours, self._dernier_essai = True, maintenant
        if essayer:
            if self._fond:
                threading.Thread(target=self._rafraichir, args=(depuis, d_abord), name="cours-pea",
                                 daemon=True).start()
            else:
                self._rafraichir(depuis, d_abord)
        with self._verrou:
            return {"series": dict(self._table.get("series", {})), "en_cours": self._en_cours,
                    "pannes": dict(self._pannes)}

    def _rafraichir(self, depuis: str, d_abord: str = None) -> None:
        # Dix jours de marge : le cours de la veille d'un pont doit y etre.
        debut = (date.fromisoformat(depuis) - timedelta(days=10)).isoformat()
        neuves, pannes = {}, {}
        try:
            for cle in sorted(self.groupes, key=lambda c: c != d_abord):      # le fonds suivi d'abord
                for symbole in self.groupes[cle]:
                    try:
                        neuves[cle] = dict(self._telecharger(symbole, debut), symbole=symbole)
                        pannes.pop(cle, None)
                        break
                    except Exception as exc:        # reseau, blocage, page changee : jamais fatal
                        pannes[cle] = _panne(exc)
                if pannes.get(cle) == MUET and not neuves:
                    # Rien ne repond du tout : inutile d'attendre dix fois de suite.
                    pannes = {c: MUET for c in self.groupes}
                    break
            with self._verrou:
                self._pannes = pannes
                if neuves:
                    # Une serie muette garde ses anciens cours.
                    series = dict(self._table.get("series", {}), **neuves)
                    self._table = {"lu_a": self._horloge(), "depuis": depuis, "series": series}
                    texte = json.dumps(self._table)
            if neuves:
                try:
                    _ecrire(self.chemin, texte)
                except (OSError, Refus):
                    pass                            # garde en memoire : ce n'est qu'un cache
        finally:
            with self._verrou:
                self._en_cours = False


# =============================================================================
# 6. Le copilote
# =============================================================================
class Copilote:
    """Ce que la page PEA demande : l'etat, les courbes, et des gestes qui rendent tous le nouvel etat."""

    def __init__(self, cfg: Config, dossier=DOSSIER, cours: Cours = None, horloge=heure_de_paris, monde=None):
        from .pea_monde import Monde

        self.cfg, self.dossier, self._horloge = cfg, Path(dossier), horloge
        self.fonds = {cle: dict(f, cle=cle) for cle, f in cfg.get("fonds").items()}
        self.minimum = float(cfg.get("ordre.minimum"))
        self.marge = float(cfg.get("ordre.marge_limite"))
        self.plafond = float(cfg.get("versements.plafond"))
        groupes = {"fonds:" + cle: [f["yahoo"]] for cle, f in self.fonds.items()}
        groupes.update({"indice:" + cle: f["indice_yahoo"] for cle, f in self.fonds.items()})
        self.cours = cours or Cours(groupes, self.dossier / "cours.json")
        self.monde = monde or Monde(self.fonds[MONDE]["indice_yahoo"], self.dossier / "monde.json")
        self._verrou = threading.RLock()

    # -- fichiers ----------------------------------------------------------------
    @property
    def _chemin_reglages(self) -> Path:
        return self.dossier / "reglages.json"

    @property
    def _chemin_journal(self) -> Path:
        return self.dossier / "journal.csv"

    def _reglages(self):
        """None tant qu'on n'a pas commence sur cette machine."""
        if not self._chemin_reglages.exists():
            return None
        try:
            r = json.loads(self._chemin_reglages.read_text(encoding="utf-8"))
            # Un suivi commence avant le choix du fonds est en Europe.
            suivi = str(r.get("fonds") or EUROPE)
            if suivi not in self.fonds:
                raise ValueError("fonds inconnu : %s" % suivi)
            return {"depart": float(r["depart"]), "mensuel": float(r["mensuel"]),
                    "mois": {str(m): float(v) for m, v in (r.get("mois") or {}).items()},
                    "commence_le": str(r.get("commence_le") or ""), "fonds": suivi}
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            raise FichierIllisible("reglages illisibles (%s) : %s. Rien n'a ete modifie."
                                   % (self._chemin_reglages, exc))

    def _journal(self) -> list:
        ops = lire_journal(self._chemin_journal)
        inconnus = sorted({o["fonds"] for o in ops} - set(self.fonds))
        if inconnus:
            raise FichierIllisible("journal illisible (%s) : fonds inconnu, %s. Rien n'a ete modifie."
                                   % (self._chemin_journal, ", ".join(inconnus)))
        return ops

    def _ecrire_reglages(self, r: dict) -> None:
        _ecrire(self._chemin_reglages, json.dumps(r, indent=1, sort_keys=True))

    def _commence(self) -> dict:
        r = self._reglages()
        if r is None:
            raise Refus("Le suivi n'a pas commence sur cette machine.")
        return r

    # -- lecture -----------------------------------------------------------------
    @staticmethod
    def _depuis(ops: list, jour: str) -> str:
        """Jusqu'ou remonter dans les cours : le premier versement, les cinq ans de la courbe, et le
        mois ou le fonds PEA prend la suite de l'historique du test."""
        from .pea_indice import RELAIS

        cinq_ans = (date.fromisoformat(jour) - timedelta(days=CINQ_ANS)).isoformat()
        return min([o["date"] for o in actives(ops)] + [cinq_ans, RELAIS + "-01"])

    def _lire_cours(self, ops: list, suivi: str, forcer: bool = False) -> dict:
        jour = self._horloge().date().isoformat()
        return self.cours.lire(self._depuis(ops, jour), forcer, "fonds:" + suivi)

    def indice(self) -> dict:
        """Les courbes des deux marches depuis 1991, et le sort de versements mensuels aux montants regles."""
        from . import pea_indice

        with self._verrou:
            r, ops = self._reglages(), self._journal()
        series = self._lire_cours(ops, r["fonds"] if r else EUROPE)["series"]
        jours = {c: [series[g]["jours"] for g in ("fonds:" + c, "indice:" + c) if g in series] for c in self.fonds}
        monde = self.monde.lire()
        try:
            d = pea_indice.resume(jours, monde["lignes"], r["depart"] if r else 0.0, r["mensuel"] if r else 0.0)
        except (OSError, ValueError) as exc:
            raise FichierIllisible("Historique de l'indice illisible : %s" % exc)
        d["monde"] = {c: monde[c] for c in ("complet", "en_cours", "raison")}
        d["noms"] = {c: f["court"] for c, f in self.fonds.items()}
        return d

    def etat(self, cours_saisi=None, forcer: bool = False) -> dict:
        maintenant = self._horloge()
        jour = maintenant.date().isoformat()
        mois = jour[:7]
        with self._verrou:
            reglages, ops = self._reglages(), self._journal()
        faites = actives(ops)
        suivi = reglages["fonds"] if reglages else EUROPE
        lus = self._lire_cours(ops, suivi, forcer)
        series = lus["series"]
        dernier = {c: series.get("fonds:" + c) for c in self.fonds}
        connu = dernier[suivi]
        d = {"ok": True, "demarre": reglages is not None, "machine": platform.node() or "inconnue",
             "journal": self._chemin_journal.as_posix(), "aujourdhui": jour, "mois": mois,
             "minimum": self.minimum,
             "choix": [dict({k: f.get(k) for k in ("cle", "court", "nom", "isin", "mnemonique", "frais",
                                                   "indice", "contenu")},
                            cours=dernier[c]["dernier"] if dernier[c] else None,
                            date=dernier[c]["date"] if dernier[c] else None)
                       for c, f in self.fonds.items()],
             "cours": {"valeur": connu["dernier"] if connu else None,
                       "date": connu["date"] if connu else None,
                       "vieux": bool(connu) and _seances(connu["date"], jour) > SEANCES_VIEUX,
                       "saisi": None, "en_cours": lus["en_cours"], "erreur": lus["pannes"].get("fonds:" + suivi)}}
        if reglages is None:
            return d
        f = self.fonds[suivi]
        d["fonds"] = {k: f.get(k) for k in ("cle", "court", "nom", "isin", "mnemonique", "indice")}
        if cours_saisi not in (None, ""):
            c = nombre(cours_saisi, "Cours")
            if c <= 0:
                raise Refus("Cours : nombre positif attendu.")
            if connu and abs(c / connu["dernier"] - 1.0) > ECART_PRIX_MAX:
                raise Refus("Cours de %s, alors que le dernier connu est %s : verifie la saisie."
                            % (prix_fr(c), prix_fr(connu["dernier"])))
            d["cours"]["saisi"] = c
        # -- le mois ---------------------------------------------------------------
        s = solde(ops)
        du_mois, verse = prevu(reglages, ops, mois), verse_pendant(ops, mois)
        a_verser = round(max(0.0, du_mois - verse), 2)
        achats = solde([o for o in faites if o["operation"] == ACHAT and o["date"][:7] == mois])["parts"]
        suivant = mois_suivant(mois)
        d["reglages"] = {"mensuel": reglages["mensuel"], "depart": reglages["depart"], "fonds": suivi}
        d["ce_mois"] = {"prevu": du_mois, "verse": verse, "a_verser": a_verser, "parts": sum(achats.values()),
                        "achats": [{"parts": n, "mnemonique": self.fonds[c]["mnemonique"]} for c, n in achats.items()],
                        "premier": premier_mois(ops, mois), "nom": mois_long(mois),
                        "suivant": mois_long(suivant), "prevu_suivant": prevu(reglages, ops, suivant)}
        prix = d["cours"]["saisi"] or d["cours"]["valeur"]
        d["ordre"] = (ordre(s["especes"] + a_verser, prix, self.marge, self.minimum)
                      if prix else None)
        d["titre"] = self._titre(d)
        # -- le compte -------------------------------------------------------------
        lignes = []
        for c, n in s["parts"].items():
            x = dernier[c]["dernier"] if dernier[c] else (d["cours"]["saisi"] if c == suivi else None)
            lignes.append({"fonds": c, "mnemonique": self.fonds[c]["mnemonique"], "parts": n, "cours": x,
                           "valeur": None if x is None else round(n * x, 2), "prix_moyen": s["cout"][c] / n})
        inconnue = any(l["valeur"] is None for l in lignes)
        valeur = None if inconnue else round(s["especes"] + sum(l["valeur"] for l in lignes), 2)
        d["compte"] = {"verse": s["verse"], "plafond": self.plafond, "especes": s["especes"],
                       "lignes": lignes, "parts": sum(s["parts"].values()), "frais": s["frais"],
                       "valeur": valeur, "gain": None if valeur is None else round(valeur - s["verse"], 2)}
        jours = {g: x["jours"] for g, x in series.items()}
        suivis = {o["fonds"] for o in faites if o["operation"] == VERSEMENT} or {suivi}
        d["indice"] = {"noms": [self.fonds[c]["indice"] for c in self.fonds if c in suivis],
                       "comparaison": contre_indice(ops, {c: jours.get("fonds:" + c) for c in self.fonds},
                                                    {c: jours.get("indice:" + c) for c in self.fonds}),
                       "disponible": all("indice:" + c in series for c in suivis)}
        d["operations"] = [dict(o, mnemonique=self.fonds[o["fonds"]]["mnemonique"])
                           for o in sorted(ops, key=lambda o: (o["date"], o["id"]), reverse=True)]
        d["csv"] = texte_journal(ops)           # la copie de sauvegarde, a l'identique du fichier
        return d

    def _titre(self, d: dict) -> str:
        m, o, code = d["ce_mois"], d["ordre"], d["fonds"]["mnemonique"]
        nom = m["nom"][0].upper() + m["nom"][1:]
        verser = "verse %s%s" % ("encore " if m["verse"] else "", euros(m["a_verser"]))
        if o is None:
            return ("%s : %s. Il manque le cours du fonds pour calculer l'achat." % (nom, verser)
                    if m["a_verser"] else "%s : il manque le cours du fonds." % nom)
        if m["a_verser"] and o["parts"]:
            return "%s : %s, puis achete %s de %s." % (nom, verser, _parts(o["parts"]), code)
        if m["a_verser"]:
            return "%s : %s. Trop peu pour acheter ce mois-ci." % (nom, verser)
        if o["parts"]:
            return "%s : achete %s de %s%s." % (nom, _parts(o["parts"]), code, " en plus" if m["parts"] else "")
        if m["verse"] or m["parts"]:
            return ("C'est fait pour %s. En %s : verse %s."
                    % (m["nom"], m["suivant"], euros(m["prevu_suivant"])) if m["prevu_suivant"]
                    else "C'est fait pour %s." % m["nom"])
        return "%s : rien a faire." % nom

    # -- gestes ------------------------------------------------------------------
    def commencer(self, depart, mensuel, fonds=None) -> dict:
        with self._verrou:
            if self._reglages() is not None:
                raise Refus("Le suivi a deja commence sur cette machine.")
            fonds = self._fonds(fonds)
            depart, mensuel = self._montant(depart, "Premier versement"), self._montant(mensuel, "Versement mensuel")
            if depart <= 0:
                raise Refus("Premier versement : montant positif attendu.")
            self._ecrire_reglages({"depart": depart, "mensuel": mensuel, "mois": {}, "fonds": fonds,
                                   "commence_le": self._horloge().isoformat(timespec="seconds")})
        return self.etat()

    def suivre(self, fonds) -> dict:
        """Change le fonds des PROCHAINS achats. Les parts deja achetees restent : on ne vend jamais."""
        fonds = self._fonds(fonds)
        with self._verrou:
            r = self._commence()
            r["fonds"] = fonds
            self._ecrire_reglages(r)
        return self.etat()

    def regler(self, montant, garder=False) -> dict:
        """Change le montant du mois en cours ; `garder` en fait aussi le montant habituel."""
        montant = self._montant(montant, "Montant du mois")
        mois = self._horloge().date().isoformat()[:7]
        with self._verrou:
            r, ops = self._commence(), self._journal()
            autres = solde(ops)["verse"] - verse_pendant(ops, mois)
            if autres + montant > self.plafond + CENT:
                raise Refus("Avec %s ce mois-ci, le total verse atteindrait %s, au-dessus du plafond "
                            "du PEA (%s)." % (euros(montant), euros(autres + montant), euros(self.plafond)))
            if garder:
                r["mensuel"] = montant
            r["mois"].pop(mois, None)
            if prevu(r, ops, mois) != montant:      # sinon le montant par defaut suffit
                r["mois"][mois] = montant
            self._ecrire_reglages(r)
        return self.etat()

    def verser(self, jour, attendu=None) -> dict:
        """Note le versement du mois : ce qu'il reste a verser, a la date donnee.

        `attendu` est le montant affiche par la page. Si un autre onglet l'a change
        entre-temps, on refuse au lieu de noter une somme que personne n'a lue.
        """
        jour = self._jour(jour)
        attendu = None if attendu is None else nombre(attendu, "Montant")
        mois = self._horloge().date().isoformat()[:7]
        with self._verrou:
            r, ops = self._commence(), self._journal()
            montant = round(prevu(r, ops, mois) - verse_pendant(ops, mois), 2)
            if montant <= 0:
                raise Refus("Le versement de %s est deja dans le journal. Pour en ajouter un, augmente "
                            "le montant du mois." % mois_long(mois))
            if attendu is not None and abs(attendu - montant) > CENT:
                raise Refus("Le montant du mois a change (%s a verser) : relis la page avant de "
                            "continuer." % euros(montant))
            self._ajouter(ops, {"date": jour, "operation": VERSEMENT, "fonds": r["fonds"], "montant": montant,
                                "parts": 0, "prix": 0.0, "frais": 0.0})
        return self.etat()

    def acheter(self, jour, parts, prix, frais=0.0, fonds=None) -> dict:
        """Note un achat execute : ce que la banque a vraiment fait, pas ce qui etait prevu.

        `fonds` est celui que la page affichait. Si un autre onglet en a change
        entre-temps, on refuse : l'achat serait note sur le mauvais fonds.
        """
        jour = self._jour(jour)
        n = nombre(parts, "Parts")
        if n != int(n) or n < 1:
            raise Refus("Parts : nombre entier positif attendu.")
        prix = round(nombre(prix, "Prix par part"), 4)
        frais = round(nombre(frais if frais not in (None, "") else 0.0, "Frais"), 2)
        if prix <= 0 or frais < 0:
            raise Refus("Prix par part : nombre positif attendu." if prix <= 0
                        else "Frais : nombre positif ou nul attendu.")
        with self._verrou:
            r = self._commence()
            if fonds is not None and fonds != r["fonds"]:
                raise Refus("Le fonds suivi a change (%s) : relis la page avant de continuer."
                            % self.fonds[r["fonds"]]["mnemonique"])
            ops = self._journal()
            connu = self._lire_cours(ops, r["fonds"])["series"].get("fonds:" + r["fonds"])
            repere = cloture(connu["jours"], jour) if connu else None
            if repere and abs(prix / repere - 1.0) > ECART_PRIX_MAX:
                raise Refus("Prix de %s, alors que %s cotait %s : verifie la saisie."
                            % (prix_fr(prix), self.fonds[r["fonds"]]["mnemonique"], prix_fr(repere)))
            self._ajouter(ops, {"date": jour, "operation": ACHAT, "fonds": r["fonds"], "parts": int(n),
                                "prix": prix, "frais": frais, "montant": round(int(n) * prix + frais, 2)})
        return self.etat()

    def annuler(self, identifiant) -> dict:
        """Annule une ligne du journal. Elle y reste, avec la date de l'annulation."""
        with self._verrou:
            self._commence()
            ops = self._journal()
            cible = next((o for o in ops if o["id"] == identifiant and not o["annule_le"]), None)
            if cible is None:
                raise Refus("Cette ligne n'est plus dans le journal.")
            cible["annule_le"] = self._horloge().isoformat(timespec="seconds")
            try:
                verifier(ops, self.plafond)
            except Refus:
                raise Refus("Sans ce versement, un achat du journal n'est plus couvert. Annule d'abord "
                            "l'achat.")
            _ecrire(self._chemin_journal, texte_journal(ops))
        return self.etat()

    # -- controles des saisies ---------------------------------------------------
    def _fonds(self, x) -> str:
        if not isinstance(x, str) or x not in self.fonds:
            raise Refus("Choisis un fonds : %s." % " ou ".join(f["court"] for f in self.fonds.values()))
        return x

    def _montant(self, x, nom: str) -> float:
        v = round(nombre(x, nom), 2)
        if v < 0:
            raise Refus("%s : montant positif ou nul attendu." % nom)
        if v > self.plafond:
            raise Refus("%s : au-dessus du plafond du PEA (%s)." % (nom, euros(self.plafond)))
        return v

    def _jour(self, x) -> str:
        try:
            j = date.fromisoformat(str(x))
        except ValueError:
            raise Refus("Date : jour attendu.")
        if j > self._horloge().date():
            raise Refus("Le %s n'est pas encore passe." % jour_fr(j.isoformat()))
        if j.year < 2000:
            raise Refus("Date : verifie l'annee.")
        return j.isoformat()

    def _ajouter(self, ops: list, o: dict) -> None:
        o.update(id=max([x["id"] for x in ops] + [0]) + 1, annule_le="",
                 saisi_le=self._horloge().isoformat(timespec="seconds"))
        ops.append(o)
        verifier(ops, self.plafond)
        _ecrire(self._chemin_journal, texte_journal(ops))

    # -- routes HTTP -------------------------------------------------------------
    def repondre(self, route: str, corps, type_contenu: str):
        """(code, contenu) pour une requete /api/pea/<route>. Contenu : dict, ou texte d'erreur."""
        # Un autre site ouvert dans le meme navigateur peut poster un formulaire ici, avec le
        # mot de passe que le navigateur a retenu. Il ne peut pas l'envoyer en JSON.
        if (type_contenu or "").split(";")[0].strip().lower() != "application/json":
            return 415, "requete JSON attendue"
        if not isinstance(corps, dict):
            return 400, "requete illisible"
        c = corps.get
        gestes = {"etat": None, "indice": None,
                  "commencer": lambda: self.commencer(c("depart"), c("mensuel"), c("fonds")),
                  "fonds": lambda: self.suivre(c("fonds")),
                  "montant": lambda: self.regler(c("montant"), c("garder") is True),
                  "versement": lambda: self.verser(c("date"), c("montant")),
                  "achat": lambda: self.acheter(c("date"), c("parts"), c("prix"), c("frais"), c("fonds")),
                  "annuler": lambda: self.annuler(c("id"))}
        if route not in gestes:
            return 404, "route inconnue"
        try:
            if route == "etat":
                return 200, self.etat(c("cours"), bool(c("forcer")))
            if route == "indice":
                return 200, self.indice()
            d = gestes[route]()
            try:
                # Le cours tape a la main reste celui du calcul apres le geste.
                return 200, self.etat(c("cours"))
            except Refus:
                return 200, d                       # le geste est fait : jamais une erreur pour le cours
        except Refus as exc:
            return 400, str(exc)
        except FichierIllisible as exc:
            return 500, str(exc)


def _seances(derniere: str, jour: str) -> int:
    from .datafeed import seances_ecoulees

    return seances_ecoulees(derniere, jour)


def charger(chemin=CONFIG, dossier=DOSSIER) -> Copilote:
    return Copilote(Config.load(chemin), dossier)
