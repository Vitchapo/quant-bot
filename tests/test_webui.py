"""La page se construit, et les cartes du compte y sont."""
from __future__ import annotations

import re

from quantbot import webui


def _page(mode="live"):
    return webui.render(mode, {"values": {}, "years": [], "n_assets": 0}, "", "titre",
                        "periode", "pied")


def test_les_cartes_du_compte_sont_dans_la_page():
    page = _page()
    for ident in ("ops-capital", "cv-capital", "cv-variations", "ops-capital-tuiles",
                  "cv-domaines", "leg-domaines", "tv-domaines", "ops-argent", "cv-defi"):
        assert 'id="%s"' % ident in page, ident
    for mode in ("seance", "semaine", "mois"):
        assert 'data-capital="%s"' % mode in page


def test_depuis_internet_les_ordres_sont_en_lecture_seule():
    """nginx refuse envoyer et annuler depuis Internet (403). La page grise les
    boutons et dit pourquoi, au lieu d'afficher la page d'erreur de nginx."""
    page = _page()
    assert "Lecture seule depuis Internet" in page
    assert "indexOf(location.hostname)" in page
    assert page.count("if (e.status === 403) { opsLectureSeule(); return; }") == 2


def test_aucun_gabarit_oublie():
    """Un __MARQUEUR__ non remplace casserait le script de la page."""
    for mode in ("live", "static"):
        assert not re.findall(r"__[A-Z]+__", _page(mode)), mode


def test_un_identifiant_n_apparait_qu_une_fois():
    ids = re.findall(r'\bid="([^"]+)"', _page())
    doublons = sorted({i for i in ids if ids.count(i) > 1})
    assert not doublons, doublons


def test_la_page_tient_sur_un_telephone():
    """Ce qui empeche la page de deborder d'un ecran de 360 px de large."""
    page = _page()
    assert '<meta name="viewport" content="width=device-width' in page
    # Une piste de grille de largeur minimale fixe deborde d'un ecran plus
    # etroit qu'elle : toujours min(<largeur>, 100%).
    assert not re.findall(r"minmax\(\s*\d+px", page)
    # Les tableaux defilent dans leur carte au lieu d'elargir la page.
    assert '<div class="defile"><table>' in page
    # Sous 900 px, les reglages ne collent plus en haut de l'ecran : ils se
    # replient derriere un bouton.
    assert "aside { position: static" in page
    assert 'id="reglages-bascule"' in page and 'aria-expanded="false"' in page
    assert 'id="reglages-corps"' in page


def test_l_onglet_pea_est_dans_la_page():
    page = _page()
    for ident in ("vue-pea", "pea", "pea-depart", "pea-suivi", "pea-montant", "pea-garder",
                  "pea-form-versement", "pea-form-achat", "pea-tuiles", "pea-journal",
                  "pea-journal-carte", "pea-limites"):
        assert 'id="%s"' % ident in page, ident
    # `display: flex` l'emporte sur l'attribut hidden : sans cette regle, le
    # formulaire du versement restait a l'ecran une fois le versement fait.
    assert ".pea-ligne[hidden], .pea-ordre[hidden] { display: none; }" in page
    assert ".niveau[hidden] { display: none; }" in page      # meme piege, dans l'export


def test_l_onglet_pea_n_envoie_d_ordre_a_personne():
    """Toutes ses requetes vont a /api/pea/, jamais aux operations du compte, et
    aucun montant ne reste dans le navigateur."""
    page = _page()
    bloc = page[page.index('// Vue "PEA"'):page.index("// -- bascule entre les trois vues")]
    routes = re.findall(r'\bpost\(([^,]*),', bloc)
    assert routes == ['"/api/pea/" + route', '"/api/pea/indice"']
    assert "/api/ops/" not in bloc and "localStorage" not in bloc


def test_les_courbes_de_l_indice_sont_visibles_avant_de_commencer():
    """C'est avant de commencer qu'on se demande si le placement vaut le coup : la carte
    ne doit donc pas etre dans le bloc cache tant que le suivi n'a pas demarre."""
    page = _page()
    suivi = page[page.index('<div id="pea-suivi" hidden>'):page.index('<section class="card" id="pea-indice">')]
    assert suivi.count("<div") == suivi.count("</div>")
    for periode in ("1", "5", "10", "tout"):
        assert 'data-periode="%s"' % periode in page
    for ident in ("cv-indice", "tip-indice", "legend-indice", "tv-indice", "pea-durees", "pea-bilans",
                  "pea-monde-dit"):
        assert 'id="%s"' % ident in page


def test_le_choix_du_fonds_reste_a_l_utilisateur():
    """La page compare deux fonds, elle n'en propose aucun : rien n'est coche d'avance, et
    tant que rien n'est choisi, rien ne part."""
    page = _page()
    assert 'id="pea-choix-depart"' in page and 'id="pea-choix"' in page
    bloc = page[page.index("function peaOptions"):page.index("function peaFiche")]
    assert "i.required = true" in bloc and "i.checked = f.cle === garde" in bloc
    # La couleur suit le marche, jamais son rang : l'Europe reste bleue meme seule a l'ecran.
    assert 'europe: "--series-1", sans_risque: "--series-2", monde: "--series-3"' in page
    # Le nom du fonds accompagne toujours un nombre de parts, sinon on melange les deux.
    assert "peaPartsFonds(c.lignes)" in page and "peaPartsFonds([l])" in page


def test_la_vue_operations_est_cachee_pas_retiree():
    """En pause depuis le 30 decembre 2026 : l'onglet disparait, tout le reste demeure."""
    page = _page()
    assert '<button id="vue-ops" aria-pressed="false" hidden>' in page
    # Un navigateur qui l'avait retenue retombe sur l'Analyse au lieu d'ouvrir une vue sans onglet.
    assert 'if (v === "ops" && el("vue-ops").hidden) v = "analyse";' in page
    assert 'id="ops"' in page and "/api/ops/etat" in page
