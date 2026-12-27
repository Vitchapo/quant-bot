# Protocole : le filtre à 200 jours sur un fonds indiciel européen, dans un PEA

**Écrit le 27 décembre 2026, AVANT tout calcul du filtre sur données réelles.**
**Brouillon tant qu'il n'est pas commité : la date du commit fait foi.**

> Verdict accepté d'avance, quel qu'il soit : une hypothèse testée une fois ne
> se re-teste pas avec d'autres réglages jusqu'à ce qu'elle passe.
>
> — `src/quantbot/volatilite.py`, écrit par Nathan

Les challenges FTMO sont abandonnés. Le bot servirait maintenant à un PEA chez
BoursoBank, dont on passe les ordres à la main. Des idées déjà testées, une
seule brique a tenu : le filtre qui sort du marché quand il passe sous sa
moyenne à 200 jours. Ce protocole la teste seule, sur un fonds indiciel
européen. Comme toute idée testée après la tendance, elle doit passer
**t > 2,5**.

La question est simple : **vaut-il mieux garder le fonds en permanence, ou en
sortir quand il passe sous sa moyenne ?** Garder ne demande rien et ne coûte
rien. C'est donc au filtre de faire ses preuves.

### Ce qui a déjà été vu

- **Le filtre du bot**, sur 505 actions américaines de 2005 à 2026
  (`docs/verdict_edge_2026-09-21.md`) : perte maximale ramenée de 59 % à 30 %,
  3 points de rendement de moins par an.
- **La tendance multi-actifs**, une idée voisine (12 mois au lieu de 200 jours,
  à l'achat comme à la vente) : 1 sur 5 en novembre 2026. L'Allemagne et le
  Royaume-Uni en faisaient partie ; seuls les résultats d'ensemble ont été lus.
- **L'histoire, que tout le monde connaît.** L'Europe a subi deux longs krachs,
  en 2000-2003 et en 2007-2009. C'est le terrain idéal d'un filtre lent. Qu'il
  y réduise la perte maximale ne surprendra personne ; il faut qu'il fasse
  mieux que le hasard, et mieux que détenir moins de fonds.
- **Aucun résultat de ce filtre sur des cours européens n'a été calculé.**

---

## L'hypothèse

**Sortir d'un fonds européen quand son cours passe sous sa moyenne à 200 jours
protège mieux que détenir simplement moins de ce fonds.**

### Pourquoi elle pourrait être vraie

- **Un effet publié.** Faber (2007, mis à jour en 2013) applique la règle au
  S&P 500 de 1901 à 2012, avec une moyenne de 10 mois : 10,2 % par an au lieu
  de 9,3 %, et une perte maximale de 42 % au lieu de 84 %, en étant investi 70 %
  du temps. C'est avant tout coût, avec des liquidités rémunérées.
- **Un mécanisme plausible.** Les grands krachs durent, et la volatilité monte
  quand les cours baissent. Un filtre lent quitte le marché au moment où il est
  le plus agité.

### Pourquoi elle peut échouer

- **Un effet contesté.** Zakamulin (2014) juge la performance de ces règles
  « highly overstated » une fois testée hors échantillon et avec des coûts. En
  2015, sur 155 ans de données, il ne trouve plus d'avantage significatif sur la
  seconde moitié.
- **Le PEA aggrave la note.** Chez BoursoBank, chaque vente coûte 0,5 %, et
  l'argent qui attend sur le compte espèces ne rapporte rien.
- **Les krachs rapides.** En mars 2020, la baisse puis le rebond ont tenu en
  quelques semaines : une décision par mois arrive trop tard des deux côtés.
- **Peu d'événements.** Trente-cinq ans ne contiennent que quelques grandes
  baisses. Tout se joue sur elles.

### Ce que ce test peut voir, et ce qu'il ne peut pas

Mesuré avant le commit avec le code du test, sur des marchés **fabriqués**, mille
par ligne. Les écarts de rendement sont en points par an, contre le fonds gardé :

| force de l'effet | filtre avant coûts | filtre net, dans le PEA | perte maximale, fonds gardé puis filtre | 5 sur 5 |
|---|---|---|---|---|
| aucune : un marché au hasard | −1,6 | −3,5 | 47 %, 46 % | 0 % |
| environ la moitié de celle de Faber | −0,6 | −2,3 | 56 %, 44 % | 1 % |
| celle de Faber (+0,9 point avant coûts) | +0,9 | −0,7 | 62 %, 43 % | 5 % |
| 1,7 fois celle de Faber | +3,9 | +2,4 | 72 %, 39 % | 37 % |
| 2,2 fois celle de Faber | +7,0 | +5,5 | 79 %, 36 % | 74 % |

Trois choses à savoir avant de lancer :

- **Le test est sévère, exprès.** Adopter un filtre sans valeur coûterait 3,5
  points par an : frais, argent qui dort, hausses manquées. Ne pas adopter un
  bon filtre coûte moins cher, puisqu'on peut toujours réduire le risque en
  détenant moins de fonds.
- **Même si Faber a raison, le test ne donnerait 5 sur 5 qu'une fois sur vingt.**
  Trente-cinq ans d'un seul marché ne suffisent pas à prouver un effet de cette
  taille. Un échec voudra dire « pas démontré », pas « sans effet ».
- **Même à cette force, le filtre rapporterait un peu moins que le fonds gardé**
  dans un PEA. Ce qu'il achète, c'est une perte maximale plus faible.

---

## Ce qui est figé

Rien de cette section ne change après le commit, hormis les cases prévues pour
être remplies. Une erreur de code se corrige ; si elle est trouvée après le
test, elle doit être démontrée par un test unitaire sur données fabriquées, et
les résultats avant et après correction sont publiés tous les deux. Un
paramètre ne se change pas.

### Le fonds

**Le fonds testé** est le Vanguard European Stock Index Fund (VEURX), ouvert le
18 juin 1990 : un vrai fonds indiciel, avec ses frais (0,23 % par an), dividendes
réinvestis, converti en euros. Il a suivi l'indice MSCI Europe jusqu'en mars
2013, puis l'indice FTSE de l'Europe développée.

**Le fonds du PEA auquel il ressemble** suit l'indice MSCI Europe : Amundi PEA
MSCI Europe (PCEU, FR0013412038, 0,15 % par an), dans la sélection d'ETF que
BoursoBank laisse acheter sans courtage. Il est trop récent pour un test. Les
deux fonds sont comparés sous le tableau des données.

### La règle

| élément | valeur figée |
|---|---|
| cours | clôture du fonds, dividendes réinvestis, en euros |
| moyenne | des 200 dernières clôtures, celle du jour comprise |
| décision | une fois par mois, à la dernière clôture du mois |
| au-dessus de la moyenne | le fonds, à 100 %, pendant le mois suivant |
| en dessous, ou à égalité | liquidités, à 100 %, pendant le mois suivant |
| ordre | passé à la clôture de la première séance du mois suivant |
| mois de détention | de la première clôture d'un mois à la première du suivant |

**Aucune variante n'est calculée :** ni une autre moyenne, ni une autre
fréquence, ni une sortie partielle, ni un autre filtre (volatilité, tendance à
12 mois), ni un autre fonds.

### Les données

- **Fonds :** cours quotidiens de Yahoo Finance, ajustés des dividendes versés.
  Pour le critère 2, dix fonds indiciels par pays (iShares, cotés à New York
  depuis mars 1996) : Allemagne, France, Royaume-Uni, Italie, Espagne, Pays-Bas,
  Suisse, Suède, Belgique, Autriche.
- **Change :** dollars par euro de la Réserve fédérale. Avant 1999, marks par
  dollar, au taux fixe de 1,95583 mark pour un euro.
- **Taux monétaire :** taux interbancaire allemand à 3 mois (OCDE, par FRED).
- **Contrôle :** le marché européen de Kenneth French, 16 pays, dividendes
  compris. Il ne sert qu'à vérifier les cours de Vanguard.

Les fichiers sont téléchargés une seule fois et scellés par leur empreinte. Le
test refuse de tourner si l'un d'eux a changé. Au momentum intrajournalier, un
contrôle mal réglé avait arrêté le protocole après son commit : ici, les
données sont contrôlées **avant**. Les contrôles ne regardent que les cours :
dates, trous, cours figés, sauts, dividendes. Un défaut du fonds de Vanguard ou
des changes arrête tout ; un pays dont les cours ont un défaut est exclu, et il
doit en rester au moins huit.

| fichier | contenu | empreinte SHA-256 | du | au | contrôle |
|---|---|---|---|---|---|
| `yahoo_VEURX.json` | fonds européen de Vanguard, en dollars | `bf39275a2690d048eba421962bc4849084fb2b53a95da376f83306dfa06fb0d9` | 18/06/1990 | 24/12/2026 | sain ; 1 saut confirmé |
| `yahoo_EWG.json` | fonds Allemagne (EWG), en dollars | `84cb8e3574f984a74e6d2e0548d5f2aecf5ff8fe3d97f338737cd03de25059df` | 18/03/1996 | 24/12/2026 | sain ; 1 saut confirmé |
| `yahoo_EWQ.json` | fonds France (EWQ), en dollars | `508c2cec3a64963f5fbc69baabffb0d4ab71f1c146eaf0eeaa44fde8a6952d48` | 18/03/1996 | 24/12/2026 | sain |
| `yahoo_EWU.json` | fonds Royaume-Uni (EWU), en dollars | `e779e1a935af8adc43b2168cc65c59265b916c86d3b5b790a1fd34cdda646f96` | 18/03/1996 | 24/12/2026 | sain ; 2 sauts confirmés |
| `yahoo_EWI.json` | fonds Italie (EWI), en dollars | `22ffea2b85c37093ffcf782d0646d312c810bc07c62e0497f11db5aaf9584004` | 18/03/1996 | 24/12/2026 | sain ; 2 sauts confirmés |
| `yahoo_EWP.json` | fonds Espagne (EWP), en dollars | `fe833d642b88bbb2f2643745d89319a244baa3f66b4767893915eb79b1b4183d` | 18/03/1996 | 24/12/2026 | sain ; 1 saut confirmé |
| `yahoo_EWN.json` | fonds Pays-Bas (EWN), en dollars | `2664af616d01cd292b92f15a429b42402bedc30936a1b77e1fc7c23254d9da77` | 18/03/1996 | 24/12/2026 | sain |
| `yahoo_EWL.json` | fonds Suisse (EWL), en dollars | `4550557e3bd33a7be9d2bde419f5776465f8f995804e3e027d57e06445701ced` | 18/03/1996 | 24/12/2026 | sain |
| `yahoo_EWD.json` | fonds Suède (EWD), en dollars | `65434215ea31b540a25c4aa374de88d9467ca1f7b2ee2fc75bcafe75744432da` | 18/03/1996 | 24/12/2026 | sain |
| `yahoo_EWK.json` | fonds Belgique (EWK), en dollars | `a331c7ae893198f8102b2d219ef05dbbe24cd7ff109e79da167c147ad1e8907c` | 18/03/1996 | 24/12/2026 | **exclu** : 12 cours identiques a partir du 1996-07-18 |
| `yahoo_EWO.json` | fonds Autriche (EWO), en dollars | `0dcd9d6b5859b1de52532b7a0710076bf15c94efe683df2ed650b533aac3af36` | 18/03/1996 | 24/12/2026 | **exclu** : 11 cours identiques a partir du 1996-07-15 |
| `yahoo_PCEU_PA.json` | fonds PEA d'Amundi, pour information | `7dcbc828b93d386f82bd59187ffe8c4239c6dd39a8bed7e4fae1d48bfd7aae4e` | 25/04/2019 | 24/12/2026 | ne sert pas au test |
| `french_Europe_3_Factors_Daily_CSV.zip` | marché européen, contrôle | `23542b0392a94b3307081d4f087a8d018cec410c5d623c8939990fb02edfe414` | 02/07/1990 | 30/10/2026 | sain |
| `fed_dat96_ge.txt` | marks par dollar | `0411ba5595fbdd63e75695d494f0d992b663187517511621b0d6857a2ca69e7a` | 02/01/1990 | 31/12/1998 | sain |
| `fred_DEXUSEU.csv` | dollars par euro | `d2271cecb75416684437aa384631ae891f157911293f4d7468573fa5aea19e6a` | 04/01/1999 | 18/12/2026 | sain |
| `fred_IR3TIB01DEM156N.csv` | taux interbancaire allemand à 3 mois | `14a33d55398cb9e738975a98bdc1e3b591ff6bd0934ef9451dfcc4f3c4e3faae` | 01/01/1960 | 01/11/2026 | sain |

Téléchargé et contrôlé le 27 décembre 2026 par `scripts/donnees_filtre.py`,
avant le commit de ce protocole. Les fichiers sont dans `data/filtre/brut/`
(hors du dépôt). **Exclus : Belgique, Autriche.**

- **Le fonds de Vanguard est-il bien le marché européen ?** Ses rendements
  mensuels ont une corrélation de 0,992 avec ceux du marché européen de
  Kenneth French, sur 433 mois. L'écart de rendement est de −0,20 % par an ;
  le fonds paie des frais et des impôts sur les dividendes que la base de
  French ne compte pas.
- **Ressemble-t-il au fonds qu'on achèterait ?** Avec le fonds PEA d'Amundi,
  en euros, la corrélation est de 0,986 sur 90 mois (2019-06 à 2026-11), et
  l'écart de +0,00 % par an.
- **Sauts** de plus de 15 % ou de 10 écarts-types en un jour, tous retrouvés
  dans la base de French : Vanguard le 28/10/2008 (+12,5 %) ; Allemagne le
  28/10/2008 (+19,8 %) ; Royaume-Uni le 13/10/2008 (+14,1 %) ; Royaume-Uni le
  28/10/2008 (+17,1 %) ; Italie le 13/10/2008 (+15,3 %) ; Italie le 12/03/2020
  (−15,6 %) ; Espagne le 24/06/2016 (−16,3 %) ; Autriche le 13/10/2008
  (+16,4 %) ; Autriche le 12/03/2020 (−15,1 %) ; Autriche le 16/03/2020
  (−15,3 %).

### Les coûts, dans un PEA chez BoursoBank

| élément | valeur figée | source |
|---|---|---|
| vente | 0,5 % du montant | offre Découverte, plafond légal du PEA |
| achat | 0 € | ETF Amundi de la sélection BoursoMarkets, dès 100 € |
| écart achat-vente | 0,05 % à chaque ordre | hypothèse, à relever avant tout usage réel |
| liquidités | 0 % | compte espèces du PEA |
| impôt | aucun | les ventes ne sont pas imposées tant que l'argent reste dans le PEA |

Ces tarifs d'octobre 2026 sont appliqués à toutes les années. Le premier achat
n'est pas compté : garder le fonds le paie aussi.

### La période

- Mois de détention jugés : **juillet 1991 à novembre 2026** (425 mois). La
  première année du fonds sert à calculer la moyenne.
- Par pays : juillet 1997 à novembre 2026.
- Après publication : **janvier 2008 à novembre 2026**, après Faber (2007).

---

## Les cinq critères, au seuil t > 2,5

| # | critère | mesure | seuil | résultat |
|---|---|---|---|---|
| 1 | l'effet existe | rendement du mois au-delà du taux monétaire, divisé par la volatilité estimée, régressé sur le signal (1 au-dessus de la moyenne, 0 en dessous) ; Newey-West, 3 retards | pente > 0, t > 2,5 | pente 0,233, t = 2,33 : non |
| 2 | partout, pas sur un seul marché | la même pente, pays par pays | positive dans tous les pays retenus sauf deux au plus | 8 sur 8 : **oui** |
| 3 | mieux que garder moins de fonds | rendements mensuels du filtre au-delà du taux monétaire, régressés sur ceux du fonds, avant coûts ; Newey-West, 3 retards | alpha > 0, t > 2,5 | alpha 0,325 % par mois, t = 2,81 (bêta 0,46) : **oui** |
| 4 | test du hasard | 1 000 calendriers où les mêmes périodes, dedans et dehors, sont remises dans un ordre tiré au hasard, avec les mêmes coûts ; perte maximale, sur la courbe quotidienne | p < 0,005 | perte maximale 29,3 %, contre 58,0 % pour le hasard médian ; 0 tirages sur 1000 au moins aussi bons ; p = 0,0010 : **oui** |
| 5 | net, dans un PEA chez BoursoBank | rendements mensuels du filtre, coûts payés et liquidités à 0 %, régressés sur ceux du fonds ; Newey-West, 3 retards | alpha > 0, t > 2,5 sur juillet 1991-novembre 2026, **et** alpha > 0 sur janvier 2008-novembre 2026 | alpha 0,336 % par mois, t = 2,80 ; depuis 2008 : 0,226 % par mois : **oui** |

Volatilité estimée : moyenne exponentielle des carrés des rendements quotidiens,
centre de gravité 60 séances, connue au moment de la décision. Critère 4 :
p = (1 + nombre de tirages dont la perte maximale est au plus égale à celle du
filtre) ÷ 1 001 ; graine du hasard `20261227`. Les protocoles précédents fixaient
son seuil à 0,01. Il est ici de 0,005 : sur mille marchés fabriqués au hasard, ce
critère se trompe dans 1,8 % des cas à 0,01, et dans 1,1 % à 0,005.

### Résultat du 27 décembre 2026 : 4 sur 5

Test lancé une seule fois, le 27 décembre 2026 à 13:40 UTC, sur le commit
`4b31471`. Sortie brute : `docs/filtre_sortie_brute.txt`. Décision prévue
d'avance : **le copilote PEA garde le fonds, sans filtre, et l'idée n'est pas
retouchée.**

- **Critère 1, raté de peu.** Les mois passés au-dessus de la moyenne sont
  meilleurs que les autres, mais t = 2,33 reste sous le seuil de 2,5.
- **Critère 2, réussi.** La pente est positive dans les 8 pays. Elle ne se
  distingue nettement du hasard qu'en Italie (t = 2,94), et ces marchés baissent
  ensemble : ce ne sont pas huit preuves indépendantes.
- **Critère 3, réussi.** Alpha de 0,325 % par mois contre le fonds, t = 2,81.
- **Critère 4, réussi.** Perte maximale de 29,3 %, contre 58,0 % pour le hasard
  médian. Aucun des 1 000 calendriers tirés au hasard ne fait aussi bien.
- **Critère 5, réussi.** Alpha net de 0,336 % par mois, t = 2,80. Depuis 2008 il
  reste positif, comme le critère le demandait (0,226 % par mois), mais il ne se
  distingue plus du hasard (t = 1,44).

Les critères 1, 2, 3 et 5, les pertes maximales et les rendements ont été
recalculés avec un second programme, écrit sans reprendre le premier : mêmes
chiffres, mois par mois.

**Le prix de l'assurance**, dans un PEA, frais compris, pour 10 000 € placés au
début de chaque période :

| période | fonds gardé | filtre | perte maximale, fonds gardé puis filtre |
|---|---|---|---|
| juillet 1991 à 1999 | 43 049 € | 32 401 € | 33 %, 23 % |
| 2000 à 2009 | 8 744 € | 21 589 € | 59 %, 19 % |
| 2010 à novembre 2026 | 39 201 € | 20 618 € | 36 %, 29 % |
| les 35 ans | 147 565 € | 144 220 € | 59 %, 29 % |

**D'où vient ce résultat.** Lecture faite après le test, qui ne compte pas. Le
filtre est sorti 22 fois, et trois sorties ont fait tout le gain : décembre 2000
à mars 2002, juin 2002 à juin 2003, décembre 2007 à mai 2009. À elles trois,
elles multiplient par 2,5 la valeur du filtre rapportée à celle du fonds ; les 19
autres la multiplient par 0,39. Depuis 2010, une seule sortie sur 13 a rapporté
quelque chose (1 %). Le filtre est une assurance contre les krachs longs : il n'y
en a pas eu depuis 2009, et la prime a coûté 4 points de rendement par an.

**Est-ce du hasard ?** Sur les marchés fabriqués sans effet, un score de 4 ou
plus sort dans moins de 1 % des cas. Le hasard seul est donc peu probable. Mais
ce calcul ignore que le terrain a été choisi en connaissant ses deux longs
krachs. La conclusion reste « pas démontré ».

**Et détenir moins de fonds ?** Le mélange constant à 72 % a fait moins bien que
le filtre sur les 35 ans (5,9 % par an, 47 % de perte maximale), et mieux depuis
2010 (6,2 % par an contre 4,4 %).

### Pourquoi ces critères

- **Critère 1.** Le filtre n'a de sens que si les mois qui suivent un signal
  « dehors » sont vraiment moins bons que les autres.
- **Critère 2.** Une règle qui ne marche que dans un pays ressemble à un
  accident.
- **Critère 3.** Sortir 30 % du temps réduit les pertes à coup sûr, comme
  détenir 30 % de fonds en moins. L'alpha mesure ce que le filtre apporte de
  plus.
- **Critère 4.** La protection est la promesse du filtre : on la compare à
  celle de calendriers qui sortent aussi souvent et aussi longtemps, mais au
  hasard.
- **Critère 5.** Ce qui resterait vraiment dans le PEA, et ce qui en reste
  depuis que la règle est connue.

### Affiché pour information, sans compter

Pour trois choix, dans un PEA : le fonds gardé, le filtre, et un mélange constant
qui détient en permanence la même part de fonds que le filtre en moyenne, sans
compter les frais pour l'y ramener chaque mois. Pour chacun : rendement annuel, volatilité, perte maximale, pire année, ce que
deviennent 10 000 €. Et le rendement depuis 2010, sans la crise de 2008.

---

## Décision prévue d'avance

**5 sur 5** → la valeur du filtre est démontrée au standard du projet. Le
copilote PEA l'applique.

**Moins de 5** → elle n'est pas démontrée. Le copilote PEA garde le fonds, sans
filtre. On consigne ce qui a échoué et pourquoi, et l'idée n'est pas retouchée.

Dans les deux cas, le tableau d'information donne le prix de l'assurance : ce
que le filtre a coûté par an, et ce qu'il a évité. Pour prendre moins de risque
sans filtre, il suffit de détenir moins de fonds.

Ce test ne dit pas s'il faut avoir des actions européennes, ni combien. Ce n'est
pas un conseil en investissement.

## Ce qui NE compte pas comme critère

- le résultat de toute moyenne, de toute fréquence, de tout filtre ou de tout
  fonds autres que ceux figés ici ;
- une sous-période choisie après coup ;
- une seule crise, évitée ou non ;
- le tableau d'information, même s'il est flatteur.

---

## Étapes

| # | étape | fait le |
|---|---|---|
| 0 | écrire le code et ses tests sur données fabriquées : modifier l'avenir ne change aucune décision passée ; sans effet, les critères se trompent au taux annoncé ; un effet fort est détecté | 27 décembre 2026 |
| 1 | données : télécharger une fois, contrôler, consigner le tableau et les empreintes | avant le commit, date sous le tableau |
| 2 | relire, valider, committer et pousser ce protocole | 27 décembre 2026 (`22a30bd`) |
| 3 | lancer le test **une seule fois**, remplir la colonne « résultat », committer la sortie brute | 27/12/2026, score 4 sur 5 |
| 4 | appliquer la décision | 27 décembre 2026 : le copilote garde le fonds, sans filtre |

## Sources

- M. Faber, *A Quantitative Approach to Tactical Asset Allocation*, The Journal
  of Wealth Management, 2007, mise à jour de 2013 :
  https://mebfaber.com/wp-content/uploads/2016/05/SSRN-id962461.pdf
- V. Zakamulin, *The real-life performance of market timing with moving average
  and time-series momentum rules*, Journal of Asset Management, 2014 :
  https://ideas.repec.org/a/pal/assmgt/v15y2014i4d10.1057_jam.2014.25.html
- V. Zakamulin, *A Comprehensive Look at the Empirical Performance of Moving
  Average Trading Strategies*, 2015 : https://papers.ssrn.com/abstract=2677212
- Vanguard, fiche du fonds européen (VEURX), 30 septembre 2026 :
  https://workplace.vanguard.com/assets/corp/fund_communications/pdf_publish/us-products/investment-profiles/0079.pdf
- Tarifs du PEA BoursoBank, 9 octobre 2026 : https://pea.fr/courtiers/boursobank/
- Sélection d'ETF Amundi sans courtage à l'achat, 24 décembre 2026 :
  https://quentinarioli.fr/liste-etf-boursomarkets-chez-boursobank/
- Compte espèces du PEA et fonds monétaires, 22 décembre 2026 :
  https://culture-financiere.com/meilleurs-fonds-monetaires-pea/
