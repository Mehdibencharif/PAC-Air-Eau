"""Tests de l'outil thermopompe air-eau.

Lancer depuis la racine du dépôt :  python tests/test_app.py
(ou avec pytest :  pytest tests)
"""
import json
import os
import sys

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RACINE)

from streamlit.testing.v1 import AppTest  # noqa: E402

from modules import calculs as C  # noqa: E402

APP = os.path.join(RACINE, "app.py")


def proche(a, b, tol=1e-6):
    return abs(a - b) <= tol * max(1.0, abs(b))


# ---------------------------------------------------------------------------
# Calculs
# ---------------------------------------------------------------------------
def test_besoin_postes():
    postes = [{"inclure": True, "poste": "A", "debit_gpm": 1.0, "jours_an": 100, "temperature_C": 60.0},
              {"inclure": False, "poste": "B", "debit_gpm": 9.0, "jours_an": 100, "temperature_C": 60.0},
              {"inclure": None, "poste": float("nan"), "debit_gpm": float("nan"),
               "jours_an": None, "temperature_C": None}]  # ligne vide ajoutée dans l'éditeur
    b = C.besoin_postes(postes, 10.0, 10.0)
    vol_jour = 1.0 * 60 * 10 * C.GAL_US_TO_L
    kwh_jour = vol_jour * C.CP_EAU_KWH_KG_C * 50
    assert proche(b["lignes"][0]["kwh_jour"], kwh_jour)
    assert proche(b["energie_kwh_an"], kwh_jour * 100)
    assert b["jours_max"] == 100
    assert proche(b["puissance_moyenne_kw"], kwh_jour / 10)


def test_cop_corrige():
    cop, ratio = C.cop_corrige(3.0, 20, 60, 20, 60)
    assert proche(cop, 3.0) and proche(ratio, 1.0)
    cop, ratio = C.cop_corrige(3.0, 20, 55, 20, 65)  # eau plus chaude -> COP plus faible
    assert cop < 3.0 and 0.3 <= ratio < 1


def test_couverture_sans_et_avec_stockage():
    lignes = [{"jours_an": 250, "kwh_jour": 1000.0}]
    # 50 kW x 12 h = 600 kWh/jour possibles sans stockage
    couvert, cap = C.couverture(lignes, 50.0, 12.0, 1.0, 0.0)
    assert proche(cap, 600.0) and proche(couvert, 600.0 * 250)
    # Avec 400 kWh de stockage, le jour est entièrement couvert
    couvert, cap = C.couverture(lignes, 50.0, 12.0, 1.0, 400.0)
    assert proche(couvert, 1000.0 * 250)
    vol, pmin = C.stockage_requis(1000.0, 50.0, 12.0, 1.0, 60.0, 10.0)
    assert proche(vol, 400.0 / (C.CP_EAU_KWH_KG_C * 50))
    vol, pmin = C.stockage_requis(1000.0, 20.0, 12.0, 1.0, 60.0, 10.0)
    assert vol is None and proche(pmin, 1000.0 / 24)


def test_couverture_jours_imbriques():
    lignes = [{"jours_an": 300, "kwh_jour": 100.0}, {"jours_an": 200, "kwh_jour": 500.0}]
    couvert, _ = C.couverture(lignes, 30.0, 10.0, 1.0, 0.0)  # 300 kWh/jour max
    assert proche(couvert, 300 * 200 + 100 * 100)


def test_effet_salle_et_ges():
    sal = C.effet_salle(10000.0, 4.0, 0.6, "gaz_naturel", 0.8, True, 3.0, 0.1, 0.5)
    assert proche(sal["chaleur_kwh"], 7500.0)
    assert proche(sal["gaz_compensation_m3"], 4500 / 0.8 / C.KWH_PAR_UNITE["gaz_naturel"])
    assert proche(sal["credit"], 3000 / 3.0 * 0.1)
    ges, ref, projet = C.ges_evites_kg({"gaz_naturel": 1000.0}, 2500.0, sal, C.FACTEURS_GES_DEFAUT)
    assert proche(ref, 1890.0) and proche(ges, ref - projet) and ges < ref


# ---------------------------------------------------------------------------
# Application
# ---------------------------------------------------------------------------
def _clic(at, libelle):
    [b for b in at.button if b.label == libelle][0].click().run()
    assert not at.exception, at.exception


def _ni(at, libelle):
    return [n for n in at.number_input if n.label == libelle][0]


def _metrique(at, libelle):
    return [m for m in at.metric if m.label == libelle][0].value


def test_parcours_et_persistance():
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception, at.exception
    at.radio(key="p_secteur").set_value("industriel").run()
    at.multiselect(key="p_energie").set_value(["gaz_naturel"]).run()
    # Site 100 % gaz : la tarification électrique est quand même demandée
    assert at.number_input(key="p_cout_electricite").value == 0.110
    at.number_input(key="p_cout_gaz_naturel").set_value(0.50).run()
    at.number_input(key="p_conso_gaz_naturel").set_value(500000.0).run()
    _clic(at, "Suivant →")
    _clic(at, "Suivant →")                                   # -> 3
    at.number_input(key="p_t_froide").set_value(8.0).run()
    _clic(at, "Suivant →")                                   # -> 4
    at.number_input(key="p_pac_p").set_value(100.0).run()
    at.number_input(key="p_cout_u").set_value(150000.0).run()
    at.number_input(key="p_stock_l").set_value(5000.0).run()
    _clic(at, "Suivant →")                                   # -> 5
    assert _metrique(at, "Puissance PAC (corrigée)") == "100.0 kW"
    assert "t CO₂e/an" in _metrique(at, "GES évités")
    assert any(b.label.startswith("📥") for b in at.get("download_button"))

    # Retour en arrière : rien n'est perdu
    _clic(at, "← Précédent")
    assert at.number_input(key="p_pac_p").value == 100.0
    assert at.number_input(key="p_cout_u").value == 150000.0
    assert at.number_input(key="p_stock_l").value == 5000.0
    _clic(at, "← Précédent")
    assert at.number_input(key="p_t_froide").value == 8.0
    _clic(at, "← Précédent")
    _clic(at, "← Précédent")
    assert at.radio(key="p_secteur").value == "industriel"
    assert at.multiselect(key="p_energie").value == ["gaz_naturel"]
    assert at.number_input(key="p_cout_gaz_naturel").value == 0.50


def test_navigation_directe_et_sans_stockage():
    at = AppTest.from_file(APP, default_timeout=60).run()
    at.session_state["p_pac_p"] = 10.0
    at.session_state["step"] = 4
    at.run()
    assert not at.exception, at.exception
    textes = [m.value for m in list(at.info) + list(at.warning)]
    # 10 kW ne suffisent pas, même 24 h/24, pour les postes par défaut (~1 290 kWh/jour)
    assert any("24 h/24" in t for t in textes), textes
    assert float(_metrique(at, "Part du besoin couverte").split()[0]) < 25
    # 60 kW sans stockage : l'outil propose un volume de réservoir
    at.number_input(key="p_pac_p").set_value(60.0).run()
    textes = [m.value for m in at.info]
    assert any("stockage d'environ" in t for t in textes), textes
    # ... et avec ce volume, le jour de pointe est couvert
    at.number_input(key="p_stock_l").set_value(20000.0).run()
    assert any("suffit" in m.value for m in at.success)
    assert _metrique(at, "Part du besoin couverte").startswith("100")


def test_projet_json_aller_retour():
    import numpy as np
    from modules import projet

    etat = {"p_nom_batiment": "Usine test", "p_pac_p": 77.0, "p_pac_n": 2,
            "p_energie": ["electricite", "gaz_naturel"], "postes_base": object(), "nav": 3}
    postes = [{"inclure": np.bool_(True), "poste": "X", "debit_gpm": np.float64(2.0),
               "jours_an": np.int64(200), "temperature_C": float("nan")}]
    texte = projet.serialiser(etat, postes, {"gaz_naturel": {"prix_unitaire": 0.5}})
    data = json.loads(texte)  # JSON strict : pas de NaN ni de type numpy
    assert "NaN" not in texte and "postes_base" not in data["valeurs"] and "nav" not in data["valeurs"]

    valeurs, postes2, prix2 = projet.deserialiser(texte)
    assert valeurs["p_pac_n"] == 2 and valeurs["p_energie"] == ["electricite", "gaz_naturel"]
    assert postes2[0]["jours_an"] == 200 and postes2[0]["temperature_C"] is None
    assert prix2["gaz_naturel"]["prix_unitaire"] == 0.5
    for mauvais in ("pas du json", json.dumps({"format": "autre"})):
        try:
            projet.deserialiser(mauvais)
            raise AssertionError("fichier invalide accepté")
        except ValueError:
            pass

    # Les valeurs rechargées alimentent bien l'appli (y compris l'étape 4)
    at = AppTest.from_file(APP, default_timeout=60).run()
    for k, v in valeurs.items():
        at.session_state[k] = v
    at.session_state["step"] = 4
    at.run()
    assert not at.exception, at.exception
    assert at.number_input(key="p_pac_p").value == 77.0
    assert at.number_input(key="p_pac_n").value == 2


if __name__ == "__main__":
    echecs = 0
    for nom, f in list(globals().items()):
        if nom.startswith("test_") and callable(f):
            try:
                f()
                print(f"OK   {nom}")
            except Exception as e:  # noqa: BLE001
                echecs += 1
                print(f"ÉCHEC {nom}: {type(e).__name__}: {e}")
    print(f"\n{'Tout est OK' if not echecs else f'{echecs} échec(s)'}")
    sys.exit(1 if echecs else 0)
