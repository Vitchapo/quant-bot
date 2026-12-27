"""Le filtre a 200 jours sur un fonds indiciel europeen, dans un PEA : le test.

Les regles sont figees par docs/protocole_filtre_200_jours.md. Ce module les
applique, rien de plus : aucune variante n'est calculee.

La regle
--------
A la cloture de la derniere seance du mois, on compare le cours du fonds
(dividendes reinvestis, en euros) a la moyenne de ses 200 dernieres clotures.
Au-dessus : on detient le fonds le mois suivant. En dessous : on n'a que des
liquidites. L'ordre passe a la cloture de la premiere seance du mois suivant.

Un "mois de detention" va donc de la cloture de la premiere seance du mois m a
celle de la premiere seance du mois m+1. Tout est calcule sur ces mois-la : ce
que rapporte le fonds, ce que rapportent les liquidites, ce que rapporte la
regle. Les pertes maximales, elles, sont mesurees sur la courbe quotidienne.

Deux facons de compter les liquidites
-------------------------------------
Criteres 1 a 3 (l'effet lui-meme, avant couts) : elles rapportent le taux
monetaire. Criteres 4 et 5 (ce qu'on toucherait dans un PEA chez BoursoBank) :
elles ne rapportent rien, et chaque ordre est paye.

Ce que ce test peut voir, et ce qu'il ne peut pas
-------------------------------------------------
Trente-cinq ans d'un seul marche, c'est court pour un filtre qui n'agit que
quelques fois par decennie. La table du protocole ("Ce que ce test peut voir")
donne, sur donnees FABRIQUEES par `synthetique`, la probabilite d'un 5 sur 5
selon la force de l'effet. Un echec veut dire "pas demontre", pas "sans effet".
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from quantbot.tendance import melanger, ols_nw

MOYENNE = 200                   # seances de la moyenne mobile
COM_VOL = 60                    # centre de gravite de la volatilite estimee, en seances
MIN_VOL = 60
JOURS_AN = 261
DEBUT_JUGE = pd.Period("1991-07", "M")
FIN_JUGE = pd.Period("2026-11", "M")
DEBUT_APRES = pd.Period("2008-01", "M")         # apres Faber (2007)
DEBUT_SANS_CRISE = pd.Period("2010-01", "M")    # pour information : sans la crise de 2008
DEBUT_PAYS = pd.Period("1997-07", "M")          # les fonds par pays existent depuis mars 1996
PAYS = ("EWG", "EWQ", "EWU", "EWI", "EWP", "EWN", "EWL", "EWD", "EWK", "EWO")
NOMS_PAYS = {"EWG": "Allemagne", "EWQ": "France", "EWU": "Royaume-Uni", "EWI": "Italie",
             "EWP": "Espagne", "EWN": "Pays-Bas", "EWL": "Suisse", "EWD": "Suede",
             "EWK": "Belgique", "EWO": "Autriche"}
PAYS_NEGATIFS_MAX = 2           # critere 2 : positif partout sauf dans deux pays au plus
#: Un PEA chez BoursoBank (offre Decouverte) : l'achat d'un ETF de la selection
#: Amundi est gratuit, la vente coute 0,5 %. Moitie de l'ecart achat-vente a chaque ordre.
COURTAGE_VENTE = 0.005
COURTAGE_ACHAT = 0.0
DEMI_ECART = 0.0005
COUT_VENTE = COURTAGE_VENTE + DEMI_ECART
COUT_ACHAT = COURTAGE_ACHAT + DEMI_ECART
RETARDS_NW = 3
TIRAGES = 1000
GRAINE = 20261227
SEUIL_T = 2.5
#: A 0,01, ce critere se trompe dans 1,8 % des marches au hasard (1 000 marches
#: fabriques) : le vrai calendrier depend des cours, les calendriers tires au
#: sort non. A 0,005, il se trompe dans 1,1 % des cas. C'est ce seuil qui est fige.
SEUIL_P = 0.005


# =============================================================================
# 1. Le fonds, mois de detention par mois de detention
# =============================================================================
class Fonds:
    """Un fonds, le signal du filtre et ce que rapporte chaque mois de detention.

    cours : cloture quotidienne, dividendes reinvestis, en euros.
    taux  : taux monetaire mensuel, en % par an (index : mois). Le taux d'un
            mois de detention est celui du mois precedent, deja connu.

    Pour le mois m (tableaux de meme longueur que `mois`) :
      signal   1 si, a la derniere cloture du mois m-1, le cours depasse la
               moyenne de ses 200 dernieres clotures, 0 sinon
      R        rendement du fonds, de la 1re cloture de m a la 1re de m+1
      cash     rendement des liquidites au taux monetaire, sur la meme duree
      sigma    volatilite annuelle estimee a la derniere cloture de m-1
      e, x     positions, dans la serie quotidienne, de l'entree et de la sortie
    """

    def __init__(self, cours: pd.Series, taux: pd.Series, debut=DEBUT_JUGE, fin=FIN_JUGE):
        c = cours.dropna()
        if c.index.has_duplicates or not c.index.is_monotonic_increasing:
            raise ValueError("cours en double ou dans le desordre")
        self.cours = c
        self.mois = pd.period_range(debut, fin, freq="M")
        rang = pd.Series(np.arange(len(c)), index=c.index.to_period("M"))
        dernier, premier = rang.groupby(level=0).last(), rang.groupby(level=0).first()
        reperes = pd.DataFrame({"d": dernier.reindex(self.mois - 1).to_numpy(),
                                "e": premier.reindex(self.mois).to_numpy(),
                                "x": premier.reindex(self.mois + 1).to_numpy()}, index=self.mois)
        if reperes.isna().any().any():
            manque = reperes.index[reperes.isna().any(axis=1)]
            raise ValueError("pas de cours pour %d mois de detention (le premier : %s)" % (len(manque), manque[0]))
        self.d, self.e, self.x = (reperes[k].to_numpy().astype(int) for k in ("d", "e", "x"))
        v = c.to_numpy(dtype=float)
        moyenne = c.rolling(MOYENNE).mean().to_numpy()
        r2 = (c / c.shift(1) - 1.0) ** 2
        sigma = np.sqrt(r2.ewm(com=COM_VOL, min_periods=MIN_VOL).mean().to_numpy() * JOURS_AN)
        if not (np.isfinite(moyenne[self.d]).all() and np.isfinite(sigma[self.d]).all()):
            raise ValueError("moins de %d seances avant le premier mois juge" % MOYENNE)
        self.signal = (v[self.d] > moyenne[self.d]).astype(float)
        self.sigma = sigma[self.d]
        self.R = v[self.x] / v[self.e] - 1.0
        t = taux.reindex(self.mois - 1)
        if t.isna().any():
            raise ValueError("pas de taux monetaire pour %s" % (t.index[t.isna()][0],))
        duree = np.asarray((c.index[self.x] - c.index[self.e]).days, dtype=float)
        self.cash = t.to_numpy(dtype=float) / 100.0 * duree / 360.0
        # la courbe quotidienne, de la premiere entree a la derniere sortie
        self._lr = np.diff(np.log(v[self.e[0]:self.x[-1] + 1]))
        self._debuts = self.e - self.e[0]
        self._mois_du_jour = np.searchsorted(self._debuts, np.arange(len(self._lr)), side="right") - 1

    # -- ce que rapporte un calendrier D (1 : dedans, 0 : dehors) ----------------
    @staticmethod
    def couts(D) -> np.ndarray:
        """Cout de l'ordre passe a l'entree de chaque mois, en fraction de la valeur.
        Le premier achat n'est pas compte : garder le fonds le paie aussi."""
        D = np.asarray(D, dtype=float)
        avant = np.concatenate([D[..., :1], D[..., :-1]], axis=-1)
        return COUT_VENTE * ((avant == 1) & (D == 0)) + COUT_ACHAT * ((avant == 0) & (D == 1))

    def net(self, D) -> np.ndarray:
        """Rendement mensuel dans le PEA : couts payes, liquidites a 0 %."""
        return (1.0 - self.couts(D)) * (1.0 + np.asarray(D, dtype=float) * self.R) - 1.0

    def exces(self, D) -> np.ndarray:
        """Rendement mensuel au-dela du taux monetaire, sans aucun cout."""
        return np.asarray(D, dtype=float) * (self.R - self.cash)

    def pertes(self, D) -> np.ndarray:
        """Perte maximale (0,30 = 30 %) sur la courbe quotidienne du PEA, couts
        compris, pour un ou plusieurs calendriers (une ligne par calendrier)."""
        D = np.atleast_2d(np.asarray(D, dtype=float))
        L = D[:, self._mois_du_jour] * self._lr[None, :]
        L[:, self._debuts] += np.log1p(-self.couts(D))
        V = np.concatenate([np.zeros((len(D), 1)), np.cumsum(L, axis=1)], axis=1)
        return 1.0 - np.exp((V - np.maximum.accumulate(V, axis=1)).min(axis=1))

    def perte_melange(self, part: float) -> float:
        """Perte maximale d'un melange constant : `part` de fonds, le reste en
        liquidites a 0 %, remis a sa part a chaque debut de mois, sans cout."""
        v = self.cours.to_numpy(dtype=float)
        valeur, courbe = 1.0, [1.0]
        for e, x in zip(self.e, self.x):
            jour = valeur * (1.0 + part * (v[e + 1:x + 1] / v[e] - 1.0))
            courbe.extend(jour)
            valeur = jour[-1]
        courbe = np.asarray(courbe)
        return float(1.0 - (courbe / np.maximum.accumulate(courbe)).min())


# =============================================================================
# 2. Les criteres
# =============================================================================
def pente(f: Fonds) -> tuple:
    """Critere 1 : (pente, t) du rendement du mois au-dela du taux monetaire,
    divise par la volatilite estimee, sur le signal."""
    y = (f.R - f.cash) / (f.sigma / np.sqrt(12.0))
    b, t = ols_nw(y, np.column_stack([np.ones(len(y)), f.signal]), RETARDS_NW)
    return float(b[1]), float(t[1])


def alpha(strategie, fonds) -> tuple:
    """(alpha mensuel, t, beta) de la strategie contre le fonds garde."""
    b, t = ols_nw(strategie, np.column_stack([np.ones(len(fonds)), fonds]), RETARDS_NW)
    return float(b[0]), float(t[0]), float(b[1])


def _annuel(r) -> float:
    return float(np.prod(1.0 + r) ** (12.0 / len(r)) - 1.0)


def _pire_annee(mois, r) -> tuple:
    a = (1.0 + pd.Series(r, index=mois)).groupby(mois.year).agg(["prod", "size"])
    a = a[a["size"] == 12]["prod"] - 1.0
    return int(a.idxmin()), float(a.min())


def decrire(f: Fonds) -> dict:
    """Ce que chaque choix aurait donne dans un PEA. Pour information : ces
    chiffres ne comptent pas dans le verdict."""
    part = float(f.signal.mean())
    choix = {"garde": f.R, "filtre": f.net(f.signal), "melange": part * f.R}
    pertes = {"garde": float(f.pertes(np.ones(len(f.mois)))[0]),
              "filtre": float(f.pertes(f.signal)[0]), "melange": f.perte_melange(part)}
    out = {}
    for k, r in choix.items():
        annee, pire = _pire_annee(f.mois, r)
        apres = r[f.mois >= DEBUT_SANS_CRISE]
        out[k] = {"rendement": _annuel(r), "volatilite": float(np.std(r, ddof=1) * np.sqrt(12.0)),
                  "perte_max": pertes[k], "pire_annee": annee, "pire_annee_rendement": pire,
                  "dix_mille": float(10000.0 * np.prod(1.0 + r)),
                  "rendement_sans_crise": _annuel(apres)}
    s = f.signal
    ventes = int(((s[:-1] == 1) & (s[1:] == 0)).sum())
    a, t, _ = alpha(f.net(s)[f.mois >= DEBUT_SANS_CRISE], f.R[f.mois >= DEBUT_SANS_CRISE])
    return {"choix": out, "part_investie": part, "ventes": ventes, "annees": len(f.mois) / 12.0,
            "alpha_sans_crise": a, "t_sans_crise": t}


def tester(europe: pd.Series, pays: dict, taux: pd.Series, tirages: int = TIRAGES,
           graine: int = GRAINE) -> dict:
    """Le test complet. `europe` et `pays` : cours quotidiens en euros."""
    f = Fonds(europe, taux)
    D = f.signal
    out = {"mois": len(f.mois)}

    b, t = pente(f)
    out["c1"] = {"pente": b, "t": t, "ok": bool(b > 0 and t > SEUIL_T)}

    par_pays = {}
    for n, c in pays.items():
        bp, tp = pente(Fonds(c, taux, debut=DEBUT_PAYS))
        par_pays[n] = {"pente": bp, "t": tp}
    positifs = sum(x["pente"] > 0 for x in par_pays.values())
    out["c2"] = {"par_pays": par_pays, "positifs": positifs, "pays": len(par_pays),
                 "ok": bool(len(par_pays) > PAYS_NEGATIFS_MAX and positifs >= len(par_pays) - PAYS_NEGATIFS_MAX)}

    a, t, beta = alpha(f.exces(D), f.R - f.cash)
    out["c3"] = {"alpha_mensuel": a, "t": t, "beta": beta, "ok": bool(a > 0 and t > SEUIL_T)}

    vraie = float(f.pertes(D)[0])
    rng = np.random.default_rng(graine)
    dispo = np.ones(len(D), dtype=bool)
    hasard = f.pertes(np.array([melanger(D, dispo, rng) for _ in range(tirages)]))
    aussi_bons = int((hasard <= vraie + 1e-12).sum())
    p = (1.0 + aussi_bons) / (tirages + 1.0)
    out["c4"] = {"perte_max": vraie, "perte_hasard_mediane": float(np.median(hasard)), "tirages": tirages,
                 "au_moins_aussi_bons": aussi_bons, "p": p, "ok": bool(p < SEUIL_P)}

    net = f.net(D)
    a, t, beta = alpha(net, f.R)
    apres = np.asarray(f.mois >= DEBUT_APRES)
    a2, t2, _ = alpha(net[apres], f.R[apres])
    out["c5"] = {"alpha_mensuel": a, "t": t, "beta": beta, "alpha_2008": a2, "t_2008": t2,
                 "ok": bool(a > 0 and t > SEUIL_T and a2 > 0)}

    out["score"] = sum(out[k]["ok"] for k in ("c1", "c2", "c3", "c4", "c5"))
    out["description"] = decrire(f)
    out["mensuel"] = pd.DataFrame({"signal": D, "fonds": f.R, "taux": f.cash, "filtre_net": net}, index=f.mois)
    return out


# =============================================================================
# 3. Le compte rendu
# =============================================================================
def rapport(res: dict) -> str:
    """Les criteres puis la description, en ASCII (console Windows comprise)."""
    def v(ok):
        return "OUI" if ok else "non"
    c1, c2, c3, c4, c5 = (res[k] for k in ("c1", "c2", "c3", "c4", "c5"))
    d = res["description"]
    L = ["%d mois de detention, de %s a %s" % (res["mois"], res["mensuel"].index[0], res["mensuel"].index[-1]),
         "1. l'effet existe : pente %.4f, t = %.2f  -> %s" % (c1["pente"], c1["t"], v(c1["ok"])),
         "2. partout : positif dans %d pays sur %d (%s)  -> %s"
         % (c2["positifs"], c2["pays"], ", ".join("%s %+.3f" % (NOMS_PAYS.get(n, n), x["pente"])
                                                 for n, x in c2["par_pays"].items()), v(c2["ok"])),
         "3. mieux que garder moins de fonds : alpha %.3f %% par mois, t = %.2f (beta %.2f)  -> %s"
         % (100 * c3["alpha_mensuel"], c3["t"], c3["beta"], v(c3["ok"])),
         "4. hasard : perte maximale %.1f %% (mediane du hasard %.1f %%) ; %d tirage(s) sur %d au moins aussi bons ; "
         "p = %.4f  -> %s" % (100 * c4["perte_max"], 100 * c4["perte_hasard_mediane"], c4["au_moins_aussi_bons"],
                             c4["tirages"], c4["p"], v(c4["ok"])),
         "5. net, dans un PEA : alpha %.3f %% par mois, t = %.2f ; depuis 2008 : %.3f %% par mois  -> %s"
         % (100 * c5["alpha_mensuel"], c5["t"], 100 * c5["alpha_2008"], v(c5["ok"])),
         "SCORE : %d sur 5" % res["score"], "",
         "Pour information (ne compte pas), dans un PEA, liquidites a 0 % :",
         "%-34s %12s %12s %12s" % ("", "fonds garde", "filtre", "melange %d %%" % round(100 * d["part_investie"]))]
    x = d["choix"]
    for titre, cle, forme in (("rendement par an", "rendement", "%.1f %%"),
                              ("volatilite", "volatilite", "%.1f %%"),
                              ("perte maximale", "perte_max", "%.1f %%")):
        L.append("%-34s %12s %12s %12s" % ((titre,) + tuple(forme % (100 * x[k][cle])
                                                            for k in ("garde", "filtre", "melange"))))
    L += ["%-34s %12s %12s %12s" % (("pire annee civile",) + tuple(
              "%d %+.0f %%" % (x[k]["pire_annee"], 100 * x[k]["pire_annee_rendement"])
              for k in ("garde", "filtre", "melange"))),
          "%-34s %12s %12s %12s" % (("10 000 euros deviennent",) + tuple(
              "%.0f" % x[k]["dix_mille"] for k in ("garde", "filtre", "melange"))),
          "%-34s %12s %12s %12s" % (("rendement par an depuis 2010",) + tuple(
              "%.1f %%" % (100 * x[k]["rendement_sans_crise"]) for k in ("garde", "filtre", "melange"))),
          "Le filtre est investi %.0f %% du temps et vend %d fois en %.0f ans."
          % (100 * d["part_investie"], d["ventes"], d["annees"]),
          "Depuis 2010 (sans la crise de 2008) : alpha net %.3f %% par mois, t = %.2f."
          % (100 * d["alpha_sans_crise"], d["t_sans_crise"])]
    return "\n".join(L)


# =============================================================================
# 4. Donnees fabriquees, pour les tests et pour la puissance
# =============================================================================
#: Un marche a deux regimes : calme (600 seances en moyenne, volatilite 13 %) et
#: crise (170 seances, volatilite 27 %). A effet 1, le calme rapporte 39 points
#: par an de plus que la crise ; la moyenne, elle, ne change pas avec l'effet.
DUREE_CALME, DUREE_CRISE = 600.0, 170.0
VOL_CALME, VOL_CRISE, VOL_UNIQUE = 0.13, 0.27, 0.17
ECART_EFFET_1 = 0.39
MOYENNE_AN = 0.085


def synthetique(graine: int = 0, effet: float = 0.0, regimes: bool = True, debut: str = "1990-06-18",
                fin: str = "2026-12-31", taux_an: float = 3.0) -> tuple:
    """(europe, pays, taux) : cours quotidiens fabriques, en euros.

    effet    0 : le rendement attendu est le meme dans les deux regimes ; 1 : 39
             points par an d'ecart ; le filtre n'a de valeur que si effet > 0
    regimes  False : marche au hasard a volatilite constante, aucun effet possible
    """
    rng = np.random.default_rng(graine)
    jours = pd.bdate_range(debut, fin)
    n = len(jours)
    crise = np.zeros(n, dtype=bool)
    u = rng.random(n)
    for k in range(1, n):
        crise[k] = (u[k] >= 1.0 / DUREE_CRISE) if crise[k - 1] else (u[k] < 1.0 / DUREE_CALME)
    part = DUREE_CRISE / (DUREE_CRISE + DUREE_CALME)
    ecart = ECART_EFFET_1 * effet if regimes else 0.0
    mu = np.where(crise, MOYENNE_AN - ecart * (1.0 - part), MOYENNE_AN + ecart * part) / JOURS_AN
    vol = np.where(crise, VOL_CRISE, VOL_CALME) if regimes else np.full(n, VOL_UNIQUE)
    vol = vol / np.sqrt(JOURS_AN)
    commun = rng.standard_normal(n)
    europe = pd.Series(100.0 * np.cumprod(1.0 + mu + vol * commun), index=jours)
    pays = {}
    for p in PAYS:                      # un pays bouge comme l'Europe, plus son propre bruit
        r = mu + vol * (0.95 * commun + 0.55 * rng.standard_normal(n))
        s = pd.Series(100.0 * np.cumprod(1.0 + r), index=jours)
        pays[p] = s[s.index >= "1996-03-18"]
    mois = pd.period_range("1990-01", "2026-12", freq="M")
    return europe, pays, pd.Series(float(taux_an), index=mois)
