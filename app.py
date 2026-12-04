import hashlib
import io
import os
import re
import tempfile
from datetime import date

import pandas as pd
import streamlit as st

from modules import calculs as C
from modules import projet
from modules.bill_extractor import extraire_prix_facture
from modules.pdf_extractor import champs_manquants, extraire_specs

# ═══════════════════════════════════════════════════════════════════════════
# RÉFÉRENTIELS
# ═══════════════════════════════════════════════════════════════════════════
ENERGIE_LABELS = {
    "electricite": "Électricité",
    "gaz_naturel": "Gaz naturel",
    "mazout": "Mazout",
    "propane": "Propane",
    "bois": "Bois",
    "autre": "Autre / inconnu",
}

TYPES_EQUIPEMENT = {
    "electricite": ["Chauffe-eau électrique", "Chaudière électrique", "Éléments électriques",
                    "Thermopompe existante", "Autre"],
    "gaz_naturel": ["Chauffe-eau gaz naturel", "Chaudière gaz naturel (standard)",
                    "Chaudière gaz naturel (condensation)", "Chaudière vapeur", "Brûleur direct", "Autre"],
    "mazout": ["Chaudière au mazout", "Fournaise au mazout", "Autre"],
    "propane": ["Chauffe-eau propane", "Chaudière propane", "Brûleur propane", "Autre"],
    "bois": ["Chaudière à biomasse", "Autre"],
    "autre": ["Chaudière", "Chauffe-eau", "Autre"],
}

# Rendements typiques (%) préremplis à titre indicatif — à corriger si la valeur
# réelle de l'équipement (plaque signalétique, rapport d'efficacité) est connue.
RENDEMENT_TYPIQUE = {
    "Chaudière gaz naturel (standard)": 80.0,
    "Chaudière gaz naturel (condensation)": 95.0,
    "Chauffe-eau gaz naturel": 80.0,
    "Chaudière vapeur": 75.0,
    "Brûleur direct": 85.0,
    "Chaudière au mazout": 82.0,
    "Fournaise au mazout": 80.0,
    "Chauffe-eau électrique": 98.0,
    "Chaudière électrique": 99.0,
    "Éléments électriques": 100.0,
    "Thermopompe existante": 250.0,  # COP typique ~2,5 exprimé en « rendement » équivalent
    "Chauffe-eau propane": 78.0,
    "Chaudière propane": 82.0,
    "Brûleur propane": 83.0,
    "Chaudière à biomasse": 70.0,
}

UNITE_CONSO = {
    "electricite": "kWh/an",
    "gaz_naturel": "m³/an",
    "mazout": "L/an",
    "propane": "L/an",
    "bois": "cordes/an",
    "autre": "unité/an",
}

UNITE_PRIX = {
    "electricite": "$/kWh",
    "gaz_naturel": "$/m³",
    "mazout": "$/L",
    "propane": "$/L",
}

PRIX_DEFAUT = {"electricite": 0.110, "gaz_naturel": 0.420}

TARIFS_OPTIONS = {
    "electricite": ["G", "M", "LG", "DP", "DM", "Personnalisé", "Inconnu"],
    "gaz_naturel": ["Tarif D1", "Tarif D3", "Tarif D4", "Tarif D5", "Contrat particulier",
                    "Personnalisé", "Inconnu"],
}

SECTEURS = {
    "commercial_institutionnel": "Commercial & institutionnel",
    "industriel": "Industriel",
    "agricole": "Agricole",
}

NATURES = {
    "batiment_existant": "Bâtiment existant",
    "nouveau_batiment": "Nouveau bâtiment",
    "agrandissement": "Agrandissement",
    "renovation_majeure": "Rénovation majeure",
}

MODES_SALLE = {
    "non_chauffee": "Aucun chauffage d'appoint",
    "electricite": "Chauffage électrique",
    "gaz_naturel": "Chauffage au gaz naturel",
}

MODES_APPORTS = {
    "equipements": "Liste d'équipements",
    "global": "Valeur globale (kW)",
}

ETAPES = {
    1: "Bâtiment & énergie",
    2: "Prix de l'énergie",
    3: "Besoin en ECS",
    4: "Thermopompe",
    5: "Résultats",
}

# Débits par défaut = anciens volumes (gal US/jour) ÷ (12 h × 60 min)
POSTES_DEFAUT = [
    {"inclure": True, "poste": "Lavage et assainissement des équipements",
     "debit_gpm": round(3200.0 / 720, 2), "jours_an": 250, "temperature_C": 60.0},
    {"inclure": True, "poste": "Nettoyage en place (CIP)",
     "debit_gpm": round(1320.0 / 720, 2), "jours_an": 250, "temperature_C": 60.0},
    {"inclure": True, "poste": "Lavage des planchers et surfaces",
     "debit_gpm": round(800.0 / 720, 2), "jours_an": 250, "temperature_C": 60.0},
    {"inclure": True, "poste": "Sanitaires et vestiaires du personnel",
     "debit_gpm": round(530.0 / 720, 2), "jours_an": 300, "temperature_C": 60.0},
]
COLONNES_POSTES = ["inclure", "poste", "debit_gpm", "jours_an", "temperature_C"]

# Équipements qui dégagent de la chaleur dans la salle mécanique
COLONNES_APPORTS = ["equipement", "puissance_kw", "pertes_pct", "charge_pct", "heures_an"]

# Modèles de thermopompes à comparer
COLONNES_MODELES = ["modele", "unites", "puissance_kw", "cop", "t_air_ref", "t_eau_ref",
                    "t_eau_max", "t_air_max", "cout_unitaire", "bruit_db"]

# Tableaux modifiables : nom -> (colonnes, lignes par défaut)
TABLEAUX = {
    "postes": (COLONNES_POSTES, POSTES_DEFAUT),
    "apports": (COLONNES_APPORTS, []),
    "modeles": (COLONNES_MODELES, []),
}

# Valeurs par défaut de tous les champs « projet ». Les clés préfixées « p_ »
# sont conservées d'une étape à l'autre et enregistrées dans le fichier projet.
DEFAUTS = {
    "p_nom_batiment": "Bâtiment 1",
    "p_secteur": "commercial_institutionnel",
    "p_nature": "batiment_existant",
    "p_energie": ["electricite"],
    "p_prix_puissance": 0.0,
    # Étape 3
    "p_t_froide": 10.0,
    "p_t_chaude": 60.0,
    "p_h_op": 12.0,
    # Étape 4
    "p_pac_modele": "",
    "p_pac_n": 1,
    "p_pac_p": 0.0,
    "p_pac_cop": 3.0,
    "p_t_air_ref": 20.0,
    "p_t_eau_ref": 60.0,
    "p_t_salle": 20.0,
    "p_t_eau_in": 45.0,
    "p_t_eau_out": 60.0,
    "p_cop_auto": True,
    "p_fcorr": 1.0,
    "p_dispo": 90.0,
    "p_stock_l": 0.0,
    "p_stock_t": 60.0,
    "p_t_air_max": 0.0,
    "p_apports_mode": "equipements",
    "p_apports_kw": 0.0,
    "p_apports_h": 8760.0,
    "p_apports_simultanes": False,
    "p_vent_kw": 0.0,
    "p_vent_h": 0.0,
    "p_salle_part": 60.0,
    "p_salle_clim": False,
    "p_cop_clim": 3.0,
    "p_clim_part": 30.0,
    "p_cout_u": 0.0,
    # Étape 5
    "p_ose_taux": 530.0,
    "p_ose_auto": True,
    "p_ose_kw": 0.0,
    "p_plafond": 100.0,
}
for _src, _f in C.FACTEURS_GES_DEFAUT.items():
    DEFAUTS[f"p_ges_{_src}"] = _f

st.set_page_config(page_title="Thermopompe air-eau — ECS (Québec)", page_icon="💧", layout="wide")

ss = st.session_state

# Conserve les champs « p_ » même quand leur widget n'est pas affiché
# (sinon Streamlit les efface en changeant d'étape et les saisies sont perdues).
for _k in [k for k in ss.keys() if str(k).startswith("p_")]:
    ss[_k] = ss[_k]

for _k, _v in DEFAUTS.items():
    ss.setdefault(_k, list(_v) if isinstance(_v, list) else _v)
ss.setdefault("step", 1)
ss.setdefault("prix_energie", {})
for _nom, (_cols, _defaut) in TABLEAUX.items():
    ss.setdefault(_nom, [dict(l) for l in _defaut])
    ss.setdefault(f"{_nom}_ver", 0)
    if f"{_nom}_base" not in ss:
        ss[f"{_nom}_base"] = pd.DataFrame(ss[_nom], columns=_cols)


def sources_tarif():
    """Sources à tarifer : celles du site + l'électricité (qui alimente la PAC)."""
    src = list(ss.p_energie)
    return src if "electricite" in src else src + ["electricite"]


def init_sources():
    """Valeurs par défaut des champs propres à chaque source d'énergie."""
    for src in sources_tarif():
        types = TYPES_EQUIPEMENT.get(src, ["Autre"])
        ss.setdefault(f"p_eqtype_{src}", types[0])
        ss.setdefault(f"p_eqmodele_{src}", "")
        ss.setdefault(f"p_rdt_{src}", RENDEMENT_TYPIQUE.get(ss[f"p_eqtype_{src}"], 80.0))
        ss.setdefault(f"p_conso_{src}", 0.0)
        opts = TARIFS_OPTIONS.get(src)
        if opts:
            ss.setdefault(f"p_tarifsel_{src}", opts[0])
        ss.setdefault(f"p_tarifnom_{src}", "")
        ss.setdefault(f"p_cout_{src}", PRIX_DEFAUT.get(src, 0.0))
    refs = sources_reference()
    if ss.get("p_parts_sources") != refs:  # sources modifiées : répartition égale
        ss.p_parts_sources = list(refs)
        for src in refs:
            ss[f"p_part_{src}"] = round(100.0 / len(refs), 1)
    ss.setdefault("p_salle_mode", "gaz_naturel" if "gaz_naturel" in ss.p_energie else "electricite")
    ss.setdefault("p_salle_rdt", 80.0 if ss.p_salle_mode == "gaz_naturel" else 100.0)


def sources_reference():
    refs = [s for s in ss.p_energie if s in C.KWH_PAR_UNITE]
    return refs or ["electricite"]


def prix(src):
    return float(ss.get(f"p_cout_{src}", PRIX_DEFAUT.get(src, 0.0)) or 0.0)


def rebaser_tableaux():
    """Fige les tableaux édités comme nouvelle base de leur éditeur.

    L'éditeur garde ses modifications par rapport à une base fixe : on ne
    change la base (et la clé de l'éditeur) qu'en changeant d'étape.
    """
    for nom, (cols, _) in TABLEAUX.items():
        ss[f"{nom}_base"] = pd.DataFrame(ss[nom], columns=cols)
        ss[f"{nom}_ver"] += 1


def editeur(nom, **kwargs):
    """Tableau modifiable dont le contenu est conservé entre les étapes."""
    df = st.data_editor(ss[f"{nom}_base"], key=f"ed_{nom}_{ss[f'{nom}_ver']}",
                        num_rows="dynamic", hide_index=True, width="stretch", **kwargs)
    ss[nom] = df.to_dict("records")
    return ss[nom]


def aller(n):
    rebaser_tableaux()
    ss.step = n


def _on_nav():
    if ss.get("nav") is None:
        ss.nav = ss.step
        return
    aller(ss.nav)


def _maj_rendement(src):
    ss[f"p_rdt_{src}"] = RENDEMENT_TYPIQUE.get(ss[f"p_eqtype_{src}"], 80.0)


def _maj_rdt_salle():
    ss.p_salle_rdt = 80.0 if ss.p_salle_mode == "gaz_naturel" else 100.0


init_sources()


# ═══════════════════════════════════════════════════════════════════════════
# PROJET : SAUVEGARDE / OUVERTURE
# ═══════════════════════════════════════════════════════════════════════════
def projet_json():
    return projet.serialiser({k: ss[k] for k in ss.keys()},
                             {nom: ss[nom] for nom in TABLEAUX}, ss.prix_energie)


def charger_projet(texte):
    valeurs, tableaux, prix_energie = projet.deserialiser(texte)
    for k, v in valeurs.items():
        ss[k] = v
    for nom, (_, defaut) in TABLEAUX.items():
        lignes = tableaux.get(nom)
        ss[nom] = lignes if lignes is not None else [dict(l) for l in defaut]
    ss.prix_energie = prix_energie
    rebaser_tableaux()


with st.sidebar:
    st.markdown("### 📁 Projet")
    st.caption("Enregistrez votre projet pour le reprendre plus tard : les données ne sont "
               "conservées que pendant la session.")
    _zone_sauvegarde = st.container()
    _proj = st.file_uploader("Ouvrir un projet (.json)", type=["json"], key="projet_upload")
    if _proj is not None:
        _h = hashlib.md5(_proj.getvalue()).hexdigest()
        if ss.get("_projet_charge") != _h:
            try:
                charger_projet(_proj.getvalue().decode("utf-8"))
                ss._projet_charge = _h
                init_sources()
                st.success("Projet chargé.")
            except Exception as e:  # fichier corrompu ou d'un autre outil
                st.error(f"Impossible d'ouvrir ce projet : {e}")


# ═══════════════════════════════════════════════════════════════════════════
# CALCULS DU SCÉNARIO
# ═══════════════════════════════════════════════════════════════════════════
def besoin():
    return C.besoin_postes(ss.postes, ss.p_t_froide, ss.p_h_op)


def apports_salle():
    """Apports de chaleur de la salle : (kWh/an, kW moyens, heures/an)."""
    if ss.p_apports_mode == "global":
        h = min(max(float(ss.p_apports_h), 0.0), 8760.0)
        return ss.p_apports_kw * h, float(ss.p_apports_kw), h
    return C.apports_equipements(ss.apports)


def pac_saisie():
    """Caractéristiques de la PAC saisies à l'étape 4."""
    return {"modele": ss.p_pac_modele, "n": ss.p_pac_n, "p": ss.p_pac_p, "cop": ss.p_pac_cop,
            "t_air_ref": ss.p_t_air_ref, "t_eau_ref": ss.p_t_eau_ref,
            "t_air_max": ss.p_t_air_max, "t_eau_max": 0.0, "cout_u": ss.p_cout_u}


def pac_depuis_ligne(l):
    """Caractéristiques d'une ligne du comparateur de modèles."""
    return {"modele": l.get("modele") if isinstance(l.get("modele"), str) else "",
            "n": l.get("unites"), "p": l.get("puissance_kw"), "cop": l.get("cop"),
            "t_air_ref": l.get("t_air_ref"), "t_eau_ref": l.get("t_eau_ref"),
            "t_eau_max": l.get("t_eau_max"), "t_air_max": l.get("t_air_max"),
            "cout_u": l.get("cout_unitaire")}


def _retenir_modele(ligne):
    """Copie un modèle du comparateur dans les champs de l'étape 4."""
    pac = pac_depuis_ligne(ligne)
    ss.p_pac_modele = pac["modele"]
    ss.p_pac_n = max(int(C.num(pac["n"], 1)), 1)
    ss.p_pac_p = C.num(pac["p"])
    ss.p_pac_cop = max(C.num(pac["cop"], 3.0), 0.1)
    ss.p_t_air_ref = C.num(pac["t_air_ref"], 20.0)
    ss.p_t_eau_ref = C.num(pac["t_eau_ref"], 60.0)
    ss.p_t_air_max = C.num(pac["t_air_max"])
    ss.p_cout_u = C.num(pac["cout_u"])


def salle_pour(couvert, cop, p_corr):
    apports_kwh, _, apports_h = apports_salle()
    return C.bilan_salle(couvert, cop, p_corr, apports_kwh, apports_h,
                         ss.p_salle_part / 100, ss.p_salle_mode, ss.p_salle_rdt / 100,
                         ss.p_salle_clim, ss.p_cop_clim, ss.p_clim_part / 100,
                         ss.p_vent_kw, ss.p_vent_h, prix("electricite"), prix("gaz_naturel"),
                         simultanes=ss.p_apports_simultanes)


def scenario_pac(pac=None):
    """Performances d'une PAC dans les conditions du site (étapes 3 et 4).

    pac : caractéristiques à évaluer (par défaut, celles saisies à l'étape 4) —
    permet d'évaluer plusieurs modèles avec les mêmes conditions de site.
    """
    pac = pac or pac_saisie()
    b = besoin()
    n = max(int(C.num(pac["n"], 1)), 1)
    p_unit = C.num(pac["p"])
    cop_nom = max(C.num(pac["cop"], 3.0), 0.1)
    if ss.p_cop_auto:
        cop, ratio = C.cop_corrige(cop_nom, C.num(pac["t_air_ref"], 20.0),
                                   C.num(pac["t_eau_ref"], 60.0), ss.p_t_salle, ss.p_t_eau_out)
    else:
        cop, ratio = cop_nom, 1.0
    cop = max(cop, 1.0)
    p_corr = p_unit * ss.p_fcorr * n
    dispo = ss.p_dispo / 100
    stockage = C.capacite_stockage_kwh(ss.p_stock_l, ss.p_stock_t, ss.p_t_froide)
    couvert, prod_jour = C.couverture(b["lignes"], p_corr, ss.p_h_op, dispo, stockage)
    vol_requis, p_min = C.stockage_requis(b["kwh_jour_pointe"], p_corr, ss.p_h_op, dispo,
                                          ss.p_stock_t, ss.p_t_froide)
    salle = salle_pour(couvert, cop, p_corr)
    chaleur_pour_tout, debouche = C.debouche_chaleur(salle["apports_kwh"], salle["fraction"],
                                                     b["energie_kwh_an"])
    delta_eau = ss.p_t_eau_out - ss.p_t_eau_in
    alertes = []
    t_eau_max, t_air_max = C.num(pac.get("t_eau_max")), C.num(pac.get("t_air_max"))
    if t_eau_max and ss.p_t_eau_out > t_eau_max:
        alertes.append(f"eau max. {t_eau_max:.0f} °C < sortie visée {ss.p_t_eau_out:.0f} °C")
    if t_air_max and ss.p_t_salle > t_air_max:
        alertes.append(f"air max. admis {t_air_max:.0f} °C < salle {ss.p_t_salle:.0f} °C")
    return {
        "modele": pac.get("modele") or "",
        "besoin": b,
        "n": n,
        "cop": cop,
        "ratio_cop": ratio,
        "p_nominale_totale": p_unit * n,
        "p_corrigee": p_corr,
        "p_elec_kw": p_corr / cop,
        "stockage_kwh": stockage,
        "prod_jour": prod_jour,
        "couvert": couvert,
        "couverture_pct": couvert / b["energie_kwh_an"] * 100 if b["energie_kwh_an"] > 0 else 0.0,
        "vol_requis": vol_requis,
        "p_min": p_min,
        "conso_elec": couvert / cop,
        "salle": salle,
        "chaleur_pour_tout_evacuer": chaleur_pour_tout,
        "debouche": debouche,
        "debit_eau_l_h": p_corr / (C.CP_EAU_KWH_KG_C * delta_eau) if delta_eau > 0 else None,
        "cout_total": C.num(pac.get("cout_u")) * n,
        "alertes": alertes,
    }


def fractions_reference():
    refs = sources_reference()
    total = sum(float(ss.get(f"p_part_{x}", 0.0)) for x in refs)
    if total <= 0:
        return {x: 1.0 / len(refs) for x in refs}, total
    return {x: float(ss.get(f"p_part_{x}", 0.0)) / total for x in refs}, total


def analyse(s):
    """Bilan économique et GES d'un scénario (référence, économies, OSE, PRI)."""
    fractions, _ = fractions_reference()
    couvert, sal = s["couvert"], s["salle"]
    cout_reference = energie_evitee = 0.0
    quantites, lignes_ref = {}, []
    for src, f in fractions.items():
        rdt = max(float(ss.get(f"p_rdt_{src}", 80.0)), 1.0) / 100
        utile = couvert * f
        primaire = utile / rdt
        quantite = primaire / C.KWH_PAR_UNITE[src]
        cout_src = quantite * prix(src)
        cout_reference += cout_src
        energie_evitee += primaire
        quantites[src] = quantite
        lignes_ref.append({
            "Source": ENERGIE_LABELS[src], "Part (%)": f * 100, "Besoin couvert (kWh/an)": utile,
            "Rendement (%)": rdt * 100, "Énergie consommée (kWh/an)": primaire,
            "Quantité": quantite, "Unité": f"{C.UNITE_PHYSIQUE[src]}/an",
            "Prix unitaire": prix(src), "Coût de référence ($/an)": cout_src,
        })
    cout_pac_energie = s["conso_elec"] * prix("electricite")
    cout_pac_puissance = s["p_elec_kw"] * ss.p_prix_puissance * 12
    cout_pac = cout_pac_energie + cout_pac_puissance
    economie_brute = cout_reference - cout_pac
    economie = economie_brute - sal["net"]
    cout_projet = s["cout_total"]
    puissance_ose = s["p_corrigee"] if ss.p_ose_auto else ss.p_ose_kw
    appui_ose = min(puissance_ose * ss.p_ose_taux, cout_projet * ss.p_plafond / 100)
    cout_net = cout_projet - appui_ose
    facteurs = {src: float(ss[f"p_ges_{src}"]) for src in C.FACTEURS_GES_DEFAUT}
    ges_kg, ges_ref_kg, _ = C.ges_evites_kg(quantites, s["conso_elec"], sal, facteurs)
    return {
        "fractions": fractions, "lignes_ref": lignes_ref, "quantites": quantites,
        "cout_reference": cout_reference, "energie_evitee": energie_evitee,
        "cout_pac_energie": cout_pac_energie, "cout_pac_puissance": cout_pac_puissance,
        "cout_pac": cout_pac, "economie_brute": economie_brute, "economie": economie,
        "cout_projet": cout_projet, "puissance_ose": puissance_ose, "appui_ose": appui_ose,
        "cout_net": cout_net,
        "pri_avant": cout_projet / economie if economie > 0 else None,
        "pri_apres": cout_net / economie if economie > 0 else None,
        "facteurs": facteurs, "ges_kg": ges_kg, "ges_ref_kg": ges_ref_kg,
    }


def economie_pour_cop(cop_test, s, cout_reference):
    """Économie nette annuelle si la PAC avait le COP cop_test."""
    couvert = s["couvert"]
    sal = salle_pour(couvert, cop_test, s["p_corrigee"])
    cout_pac = couvert / cop_test * prix("electricite")
    cout_puissance = s["p_corrigee"] / cop_test * ss.p_prix_puissance * 12
    return cout_reference - cout_pac - cout_puissance - sal["net"]


def fmt_pri(v):
    return f"{v:.1f} ans" if v is not None else "Non rentable"


# ═══════════════════════════════════════════════════════════════════════════
# EN-TÊTE ET NAVIGATION
# ═══════════════════════════════════════════════════════════════════════════
st.title("💧 Thermopompe air-eau pour l'eau chaude sanitaire")
st.caption("Outil d'aide à la décision — Québec. Les aides financières affichées sont des "
           "estimations à valider auprès des programmes officiels.")

ss.nav = ss.step
st.segmented_control("Étapes", options=list(ETAPES), key="nav", on_change=_on_nav,
                     format_func=lambda n: f"{n}. {ETAPES[n]}", label_visibility="collapsed",
                     width="stretch")
st.progress((ss.step - 1) / 4)


def navigation(prec=None, suiv=None, suiv_actif=True):
    st.divider()
    c1, _, c2 = st.columns([1, 3, 1])
    if prec:
        c1.button("← Précédent", key=f"prev_{ss.step}", on_click=aller, args=(prec,),
                  width="stretch")
    if suiv:
        c2.button("Suivant →", type="primary", key=f"next_{ss.step}", on_click=aller,
                  args=(suiv,), disabled=not suiv_actif, width="stretch")


# ═══════════════════════════════════════════════════════════════════════════
# ÉTAPE 1 — IDENTIFICATION DU SITE ET SITUATION DE RÉFÉRENCE
# ═══════════════════════════════════════════════════════════════════════════
if ss.step == 1:
    st.subheader("1. Identification du bâtiment et situation énergétique actuelle")

    st.markdown("#### 🏢 Identification du bâtiment")
    st.text_input("Nom du bâtiment / projet", key="p_nom_batiment",
                  placeholder="Ex. Usine Victoriaville - Salle mécanique 1")

    c1, c2 = st.columns(2)
    with c1:
        st.markdown("#### Marché")
        st.radio("Secteur", options=list(SECTEURS), format_func=SECTEURS.get,
                 key="p_secteur", horizontal=True, label_visibility="collapsed")
    with c2:
        st.markdown("#### Nature du projet")
        st.radio("Nature", options=list(NATURES), format_func=NATURES.get,
                 key="p_nature", horizontal=True, label_visibility="collapsed")
    st.caption("Le besoin en eau chaude est calculé par postes de consommation (étape 3) : "
               "adaptez-les aux usages réels du site (procédé, cheptel, occupants, horaires…).")

    st.divider()
    st.markdown("#### 🔥⚡ Source d'énergie actuelle")
    st.multiselect(
        "Source(s) d'énergie utilisée(s) actuellement pour l'eau chaude — plusieurs choix "
        "possibles si le site est multisource",
        options=list(ENERGIE_LABELS), format_func=ENERGIE_LABELS.get, key="p_energie",
    )
    init_sources()
    energie = ss.p_energie
    if not energie:
        st.warning("Sélectionnez au moins une source d'énergie.")
    elif len(energie) > 1:
        st.info("Site multisource : les consommations sont analysées séparément.")

    st.divider()
    st.markdown("#### ⚙️ Équipement actuel, rendement et consommation")
    st.caption("Ces valeurs servent de référence pour comparer la thermopompe au système "
               "existant (économies d'énergie, de coûts et de GES).")
    for src in energie:
        unite = UNITE_CONSO.get(src, "unité/an")
        with st.expander(f"Équipement actuel — {ENERGIE_LABELS[src]}", expanded=True):
            c1, c2 = st.columns(2)
            c1.selectbox("Type d'équipement", options=TYPES_EQUIPEMENT.get(src, ["Autre"]),
                         key=f"p_eqtype_{src}", on_change=_maj_rendement, args=(src,))
            c2.text_input("Modèle / description (optionnel)", key=f"p_eqmodele_{src}")
            c3, c4 = st.columns(2)
            c3.number_input(
                "Rendement de l'équipement existant (%)", min_value=1.0, max_value=400.0,
                key=f"p_rdt_{src}",
                help="Valeur typique préremplie selon le type d'équipement : ajustez-la selon la "
                     "plaque signalétique ou un rapport d'efficacité. Pour une thermopompe "
                     "existante, saisissez COP × 100 (ex. COP 2,5 → 250 %).",
            )
            c4.number_input(
                f"Consommation annuelle totale ({unite})", min_value=0.0, key=f"p_conso_{src}",
                help="Consommation annuelle réelle de cette source (relevé annuel, sommaire de "
                     "compte). Elle sert à vérifier que le besoin calculé est plausible. "
                     "Préremplie × 12 si une facture mensuelle est enregistrée à l'étape 2.",
            )

    st.divider()
    st.markdown("#### 💲 Tarification énergétique")
    st.caption("Indiquez le coût moyen réel tiré de vos factures. Un prix calculé à partir "
               "d'une facture à l'étape 2 remplace automatiquement la valeur saisie ici.")
    for src in sources_tarif():
        titre = f"Tarification — {ENERGIE_LABELS.get(src, src)}"
        if src == "electricite" and "electricite" not in energie:
            titre += " (alimentation de la thermopompe)"
        with st.expander(titre, expanded=True):
            c1, c2 = st.columns(2)
            opts = TARIFS_OPTIONS.get(src)
            if opts:
                c1.selectbox("Tarif", options=opts, key=f"p_tarifsel_{src}")
                if ss[f"p_tarifsel_{src}"] == "Personnalisé":
                    c1.text_input("Nom du tarif personnalisé", key=f"p_tarifnom_{src}",
                                  placeholder="Ex. Tarif expérimental, contrat spécial…")
            else:
                c1.text_input("Tarif / fournisseur", key=f"p_tarifnom_{src}",
                              placeholder="Ex. Contrat fournisseur")
            c2.number_input(f"Coût moyen réel ({UNITE_PRIX.get(src, '$/unité')})",
                            min_value=0.0, format="%.4f", step=0.001, key=f"p_cout_{src}")
            if src == "electricite":
                c2.number_input(
                    "Prix de la puissance appelée ($/kW par mois)", min_value=0.0, step=0.5,
                    key="p_prix_puissance",
                    help="Pour les tarifs avec frais de puissance (ex. M, G au-delà du seuil) : "
                         "voir la ligne « puissance » de votre facture. La puissance électrique "
                         "ajoutée par la thermopompe est alors facturée chaque mois. "
                         "Laissez 0 si vous ne payez que l'énergie.",
                )
            if prix(src) <= 0:
                st.warning("Prix à 0 $ : le coût de référence sera sous-estimé.")

    navigation(suiv=2, suiv_actif=bool(energie))


# ═══════════════════════════════════════════════════════════════════════════
# ÉTAPE 2 — PRIX DE L'ÉNERGIE À PARTIR DES FACTURES
# ═══════════════════════════════════════════════════════════════════════════
@st.cache_data(show_spinner="Lecture de la facture…", max_entries=50)
def lire_facture(contenu: bytes, nom: str):
    suffix = os.path.splitext(nom)[1].lower()
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp:
        tmp.write(contenu)
        chemin = tmp.name
    try:
        return extraire_prix_facture(chemin, nom_fichier=nom)
    finally:
        os.remove(chemin)


def _enregistrer_prix(src, prix_unitaire, unite, montant, conso, fichier):
    ss.prix_energie[src] = {
        "prix_unitaire": prix_unitaire,
        "unite": unite,
        "montant_total": montant,
        "consommation": conso,
        "fichier_source": fichier,
    }
    if prix_unitaire:
        ss[f"p_cout_{src}"] = float(prix_unitaire)
    msg = f"Prix enregistré pour {ENERGIE_LABELS.get(src, src)}"
    if conso and not ss.get(f"p_conso_{src}"):
        ss[f"p_conso_{src}"] = float(conso) * 12
        msg += " — consommation annuelle préremplie (× 12) à l'étape 1, à vérifier"
    ss._msg_prix = msg + "."


if ss.step == 2:
    st.subheader("2. Prix réel de l'énergie à partir de vos factures")
    st.caption(
        "Déposez un PDF téléchargé du site du fournisseur ou une photo de la facture papier. "
        "L'outil détecte Hydro-Québec (kWh) ou Énergir (m³), extrait la consommation et le "
        "montant, puis calcule un prix unitaire. La lecture des photos (OCR) peut se tromper : "
        "vérifiez toujours les valeurs avant d'enregistrer. Étape facultative."
    )
    if ss.get("_msg_prix"):
        st.success(ss.pop("_msg_prix"))

    factures = st.file_uploader("Factures (PDF ou photo JPG/PNG)", type=["pdf", "jpg", "jpeg", "png"],
                                accept_multiple_files=True, key="upload_factures")
    options_src = ["electricite", "gaz_naturel", "propane", "mazout", "autre"]

    for i, f in enumerate(factures or []):
        try:
            facture = lire_facture(f.getvalue(), f.name)
        except Exception as e:
            st.error(f"Erreur de lecture pour {f.name} : {e}")
            continue

        with st.expander(f"🧾 {f.name} — méthode de lecture : {facture.methode}", expanded=True):
            col1, col2, col3 = st.columns(3)
            src = col1.selectbox(
                "Source d'énergie de cette facture", options=options_src,
                index=options_src.index(facture.type_source) if facture.type_source in options_src else 4,
                format_func=ENERGIE_LABELS.get, key=f"src_{i}_{f.name}",
            )
            unite = {"electricite": "kWh", "gaz_naturel": "m³", "propane": "L", "mazout": "L"}.get(src, "unité")
            conso = col2.number_input(f"Consommation ({unite})", min_value=0.0,
                                      value=float(facture.consommation or 0.0), key=f"conso_{i}_{f.name}")
            montant = col3.number_input("Montant facturé ($)", min_value=0.0,
                                        value=float(facture.montant_total or 0.0), key=f"mnt_{i}_{f.name}")

            prix_unitaire = montant / conso if conso > 0 else None
            if prix_unitaire is not None:
                st.success(f"💲 Prix calculé : **{prix_unitaire:.4f} $/{unite}**")
            else:
                st.warning("Indiquez une consommation supérieure à 0 pour calculer le prix unitaire.")

            manquants = [n for n, v in (("consommation", facture.consommation),
                                        ("montant total", facture.montant_total)) if v is None]
            if manquants:
                st.warning(f"Non détecté automatiquement, à compléter : {', '.join(manquants)}")
            if facture.methode in ("ocr_image", "ocr_pdf_scanne"):
                st.caption("⚠️ Valeurs lues par OCR : plus sujettes à erreur qu'un PDF texte.")
            if facture.lignes_source:
                with st.popover("Voir les lignes sources détectées"):
                    for champ, ligne in facture.lignes_source.items():
                        st.write(f"**{champ}** : `{ligne}`")

            st.button("Enregistrer ce prix", key=f"save_{i}_{f.name}", disabled=prix_unitaire is None,
                      on_click=_enregistrer_prix,
                      args=(src, prix_unitaire, unite, montant, conso, f.name))

    st.divider()
    if ss.prix_energie:
        st.markdown("**Prix enregistrés pour ce site :**")
        for src, d in ss.prix_energie.items():
            if d.get("prix_unitaire") is not None:
                st.write(f"- **{ENERGIE_LABELS.get(src, src)}** : {d['prix_unitaire']:.4f} $/{d['unite']}"
                         f"  _(facture : {d['fichier_source']})_")
    else:
        st.info("Aucun prix enregistré : les prix saisis à l'étape 1 seront utilisés.")

    navigation(prec=1, suiv=3)


# ═══════════════════════════════════════════════════════════════════════════
# ÉTAPE 3 — BESOIN THERMIQUE / CONSOMMATION D'EAU CHAUDE
# ═══════════════════════════════════════════════════════════════════════════
if ss.step == 3:
    st.subheader("3. Besoin thermique et consommation d'eau chaude")
    st.caption("Définissez les principaux postes de consommation d'eau chaude du site. L'outil "
               "calcule le besoin thermique annuel et la puissance moyenne requise.")

    st.markdown("#### 🌡️ Paramètres généraux")
    c1, c2, c3 = st.columns(3)
    c1.number_input("Température de l'eau froide entrante (°C)", step=1.0, key="p_t_froide")
    c2.number_input("Température d'eau chaude par défaut (°C)", step=1.0, key="p_t_chaude",
                    help="Température proposée pour les nouveaux postes.")
    c3.number_input("Heures d'opération par jour", min_value=1.0, max_value=24.0, step=1.0,
                    key="p_h_op",
                    help="Durée quotidienne pendant laquelle l'eau chaude est consommée.")

    st.markdown("#### 🚿 Postes de consommation")
    st.caption("Modifiez directement le tableau. Ajoutez une ligne en bas du tableau ; "
               "décochez « Inclure » pour exclure un poste sans le supprimer.")
    editeur(
        "postes",
        column_config={
            "inclure": st.column_config.CheckboxColumn("Inclure", default=True, width="small"),
            "poste": st.column_config.TextColumn("Poste de consommation", default="Nouveau poste",
                                                 width="large", required=True),
            "debit_gpm": st.column_config.NumberColumn("Débit (GPM)", min_value=0.0, step=0.01,
                                                       format="%.2f", default=0.0),
            "jours_an": st.column_config.NumberColumn("Jours d'opération / an", min_value=0,
                                                      max_value=365, step=1, default=250),
            "temperature_C": st.column_config.NumberColumn(
                "Température requise (°C)", min_value=0.0, max_value=100.0, step=1.0,
                default=float(ss.p_t_chaude), format="%.1f"),
        },
    )

    b = besoin()
    if b["lignes"]:
        st.markdown("#### 📊 Résumé des besoins")
        df = pd.DataFrame([{
            "Poste de consommation": l["poste"],
            "Débit (GPM)": l["debit_gpm"],
            "Jours/an": l["jours_an"],
            "Température (°C)": l["temperature_C"],
            "ΔT (°C)": l["delta_t"],
            "Besoin par jour (kWh)": l["kwh_jour"],
            "Besoin thermique (kWh/an)": l["kwh_an"],
            "Besoin thermique (Btu/an)": l["kwh_an"] * C.BTU_PAR_KWH,
        } for l in b["lignes"]])
        st.dataframe(df.style.format({
            "Débit (GPM)": "{:,.2f}", "Jours/an": "{:,.0f}", "Température (°C)": "{:.1f}",
            "ΔT (°C)": "{:.1f}", "Besoin par jour (kWh)": "{:,.0f}",
            "Besoin thermique (kWh/an)": "{:,.0f}", "Besoin thermique (Btu/an)": "{:,.0f}",
        }), width="stretch", hide_index=True)

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Débit cumulé", f"{b['debit_gpm']:,.2f} GPM")
        c2.metric("Besoin thermique (kWh/an)", f"{b['energie_kwh_an']:,.0f}",
                  help=f"{b['energie_btu_an']:,.0f} Btu/an")
        c3.metric("Besoin un jour de pointe (kWh)", f"{b['kwh_jour_pointe']:,.0f}")
        c4.metric("Puissance moyenne requise", f"{b['puissance_moyenne_kw']:,.1f} kW",
                  help="Puissance moyenne pendant les heures d'opération.")
    else:
        st.warning("Aucun poste de consommation n'est inclus.")

    navigation(prec=2, suiv=4, suiv_actif=bool(b["lignes"]))


# ═══════════════════════════════════════════════════════════════════════════
# ÉTAPE 4 — SÉLECTION ET CONDITIONS D'OPÉRATION DE LA THERMOPOMPE
# ═══════════════════════════════════════════════════════════════════════════
@st.cache_data(show_spinner="Lecture de la fiche technique…", max_entries=20)
def lire_fiche(contenu: bytes, nom: str):
    with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
        tmp.write(contenu)
        chemin = tmp.name
    try:
        return extraire_specs(chemin, nom_fichier=nom)
    finally:
        os.remove(chemin)


CHAMPS_FICHE = {
    "cop": "COP", "puissance_kw": "Puissance (kW)", "volume_reservoir_l": "Réservoir (L)",
    "temp_min_C": "Température min. (°C)", "temp_max_eau_C": "Eau max. (°C)",
    "niveau_sonore_dB": "Niveau sonore (dB)", "refrigerant": "Réfrigérant",
}

if ss.step == 4:
    st.subheader("4. Sélection et conditions d'opération de la thermopompe")
    st.caption("Définissez la thermopompe et ses conditions réelles d'installation : l'outil en "
               "déduit la capacité disponible, l'énergie couverte et la consommation électrique.")

    st.markdown("#### 📄 Fiche technique")
    fiche = st.file_uploader("Ajouter une fiche technique PDF — facultatif", type=["pdf"], key="fiche_pac")
    if fiche is not None:
        try:
            specs = lire_fiche(fiche.getvalue(), fiche.name)
        except Exception as e:
            specs = None
            st.warning(f"L'extraction automatique n'a pas fonctionné : {e}. "
                       "Saisissez les valeurs manuellement.")
        if specs is not None:
            vue = (fiche.name, fiche.size)
            if ss.get("_fiche_vue") != vue:  # nouvelle fiche : préremplit une seule fois
                ss._fiche_vue = vue
                ss.p_pac_modele = re.sub(r"\.pdf$", "", fiche.name, flags=re.I)
                if specs.puissance_kw:
                    ss.p_pac_p = float(specs.puissance_kw)
                if specs.cop:
                    ss.p_pac_cop = float(specs.cop)
            trouves = {lbl: getattr(specs, c) for c, lbl in CHAMPS_FICHE.items()
                       if getattr(specs, c) is not None}
            if trouves:
                st.success("Valeurs détectées : " + " · ".join(f"{k} **{v}**" for k, v in trouves.items()))
            manquants = [CHAMPS_FICHE[c] for c in champs_manquants(specs)]
            if manquants:
                st.caption("Non trouvé dans la fiche (à vérifier manuellement) : " + ", ".join(manquants))
            if specs.temp_max_eau_C is not None and ss.p_t_eau_out > specs.temp_max_eau_C:
                st.error(f"La température de sortie visée ({ss.p_t_eau_out:.0f} °C) dépasse la "
                         f"température d'eau maximale de la fiche ({specs.temp_max_eau_C:.0f} °C).")

    st.markdown("#### ⚙️ Caractéristiques de la thermopompe")
    c1, c2, c3, c4 = st.columns(4)
    c1.text_input("Modèle", key="p_pac_modele")
    c2.number_input("Nombre d'unités", min_value=1, step=1, key="p_pac_n")
    c3.number_input("Puissance thermique nominale par unité (kW)", min_value=0.0, step=1.0, key="p_pac_p")
    c4.number_input("COP nominal (fiche)", min_value=0.1, step=0.1, key="p_pac_cop")

    st.markdown("#### 🌡️ Conditions d'opération")
    st.caption("Conditions de la fiche (auxquelles le COP nominal est annoncé) et conditions réelles du site.")
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.number_input("Air — conditions fiche (°C)", key="p_t_air_ref",
                    help="Température d'air utilisée par le fabricant pour annoncer la puissance et le COP.")
    c2.number_input("Eau sortie — conditions fiche (°C)", key="p_t_eau_ref",
                    help="Température d'eau de sortie utilisée par le fabricant pour annoncer le COP.")
    c3.number_input("Air réel de la salle mécanique (°C)", key="p_t_salle")
    c4.number_input("Eau entrée PAC réelle (°C)", key="p_t_eau_in")
    c5.number_input("Eau sortie PAC réelle (°C)", key="p_t_eau_out")
    st.checkbox("Corriger le COP selon les conditions réelles (méthode du rendement relatif de Carnot)",
                key="p_cop_auto",
                help="Le COP est ajusté dans le même rapport que le COP théorique de Carnot entre "
                     "les conditions de la fiche et les conditions réelles. Décochez si vous saisissez "
                     "directement un COP déjà adapté (ex. tiré des tables de performance).")
    c1, _ = st.columns([1, 4])
    c1.number_input("Air max. admis par la PAC (°C)", min_value=0.0, step=1.0, key="p_t_air_max",
                    help="Température d'air maximale en entrée de l'évaporateur selon la fiche "
                         "(souvent 35 à 43 °C). Laissez 0 si inconnue.")
    if ss.p_t_eau_out <= ss.p_t_eau_in:
        st.warning("La température de sortie doit être supérieure à la température d'entrée.")
    if ss.p_t_air_max and ss.p_t_salle > ss.p_t_air_max:
        st.error(f"La salle ({ss.p_t_salle:.0f} °C) dépasse la température d'air maximale admise par "
                 f"la PAC ({ss.p_t_air_max:.0f} °C) : risque d'arrêt en haute pression.")

    st.markdown("#### 📉 Capacité et disponibilité")
    c1, c2 = st.columns(2)
    c1.number_input("Facteur de correction de capacité", min_value=0.1, max_value=1.5, step=0.01,
                    key="p_fcorr",
                    help="1,00 = puissance nominale. À ajuster selon les tables de performance du fabricant.")
    c2.number_input("Disponibilité réelle (%)", min_value=0.0, max_value=100.0, step=1.0, key="p_dispo",
                    help="Tient compte des arrêts, de l'entretien et des dégivrages.")

    st.markdown("#### 🛢️ Stockage d'eau chaude")
    st.caption("Sans réservoir, la thermopompe ne produit que pendant les heures d'opération "
               f"({ss.p_h_op:.0f} h/jour). Un réservoir lui permet de produire aussi en dehors de ces heures.")
    c1, c2 = st.columns(2)
    c1.number_input("Volume de stockage utile (L)", min_value=0.0, step=500.0, key="p_stock_l")
    c2.number_input("Température de stockage (°C)", step=1.0, key="p_stock_t")

    s = scenario_pac()
    b = s["besoin"]

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Puissance nominale totale", f"{s['p_nominale_totale']:,.1f} kW")
    c2.metric("Puissance corrigée", f"{s['p_corrigee']:,.1f} kW")
    c3.metric("COP retenu", f"{s['cop']:.2f}",
              delta=f"{(s['ratio_cop'] - 1) * 100:+.0f} % vs fiche" if ss.p_cop_auto else None,
              delta_color="normal")
    c4.metric("Débit d'eau dans la PAC",
              f"{s['debit_eau_l_h'] / C.GAL_US_TO_L / 60:,.1f} GPM" if s["debit_eau_l_h"] else "—",
              help="Débit nécessaire pour livrer la puissance corrigée avec l'écart entrée/sortie saisi.")

    st.markdown("#### 🎯 Couverture du besoin")
    if b["energie_kwh_an"] <= 0:
        st.warning("Aucun besoin thermique : complétez l'étape 3.")
    else:
        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Besoin un jour de pointe", f"{b['kwh_jour_pointe']:,.0f} kWh")
        c2.metric("Production possible par jour", f"{s['prod_jour']:,.0f} kWh")
        c3.metric("Énergie couverte (kWh/an)", f"{s['couvert']:,.0f}",
                  help=f"Besoin du site : {b['energie_kwh_an']:,.0f} kWh/an")
        c4.metric("Part du besoin couverte", f"{s['couverture_pct']:,.1f} %")

        if s["vol_requis"] is None and s["p_min"]:
            st.warning(f"Même en fonctionnant 24 h/24, la thermopompe ne couvre pas le jour de pointe : "
                       f"il faudrait au moins **{s['p_min']:,.1f} kW** corrigés.")
        elif s["vol_requis"]:
            if ss.p_stock_l >= s["vol_requis"]:
                st.success(f"Le stockage de {ss.p_stock_l:,.0f} L suffit à couvrir le jour de pointe "
                           f"(minimum ≈ {s['vol_requis']:,.0f} L).")
            else:
                st.info(f"Pour couvrir 100 % du jour de pointe, prévoyez un stockage d'environ "
                        f"**{s['vol_requis']:,.0f} L** à {ss.p_stock_t:.0f} °C.")
        if b["puissance_moyenne_kw"] > 0:
            st.caption(f"Puissance moyenne requise pendant les heures d'opération : "
                       f"{b['puissance_moyenne_kw']:,.1f} kW (corrigée disponible : {s['p_corrigee']:,.1f} kW).")

    st.markdown("#### ⚡ Consommation électrique estimée")
    c1, c2 = st.columns(2)
    c1.metric("Consommation électrique PAC", f"{s['conso_elec']:,.0f} kWh/an")
    c2.metric("Puissance électrique appelée", f"{s['p_elec_kw']:,.1f} kW")

    st.divider()
    st.markdown("#### ❄️ Salle mécanique : apports de chaleur et refroidissement")
    st.caption(
        "La PAC prélève dans l'air de la salle : énergie fournie × (1 − 1/COP). Tant que ce "
        "prélèvement ne dépasse pas la chaleur dégagée par les équipements, c'est de la chaleur "
        "**récupérée** : la ventilation ou la climatisation n'a plus à l'évacuer. Seul l'excédent "
        "refroidit la salle et doit, en saison de chauffage, être compensé par un chauffage d'appoint."
    )

    st.markdown("**Apports de chaleur des équipements de la salle**")
    st.radio("Mode de saisie des apports", options=list(MODES_APPORTS), format_func=MODES_APPORTS.get,
             key="p_apports_mode", horizontal=True, label_visibility="collapsed")
    if ss.p_apports_mode == "global":
        c1, c2 = st.columns(2)
        c1.number_input("Apports moyens de la salle (kW)", min_value=0.0, step=5.0, key="p_apports_kw",
                        help="Chaleur moyenne dégagée dans l'air de la salle quand les équipements "
                             "fonctionnent (mesure, bilan de ventilation ou estimation).")
        c2.number_input("Heures de présence des apports (h/an)", min_value=0.0, max_value=8760.0,
                        step=100.0, key="p_apports_h")
    else:
        st.caption(
            "Repères pour « pertes dans la salle » : compresseur d'air refroidi par air ≈ 90 % · "
            "refroidi par eau ≈ 10 % · moteur ≈ 100 − rendement (5 à 10 %) · chaudière, pertes "
            "d'enveloppe ≈ 0,5 à 2 % de la puissance · transformateur ≈ 1 à 2 %."
        )
        editeur(
            "apports",
            column_config={
                "equipement": st.column_config.TextColumn("Équipement", default="Nouvel équipement",
                                                          width="large"),
                "puissance_kw": st.column_config.NumberColumn("Puissance (kW)", min_value=0.0,
                                                              step=1.0, default=0.0),
                "pertes_pct": st.column_config.NumberColumn(
                    "Pertes dans la salle (%)", min_value=0.0, max_value=100.0, step=1.0, default=90.0,
                    help="Part de la puissance dégagée en chaleur dans l'air de la salle."),
                "charge_pct": st.column_config.NumberColumn(
                    "Charge moyenne (%)", min_value=0.0, max_value=100.0, step=5.0, default=70.0),
                "heures_an": st.column_config.NumberColumn(
                    "Heures de marche / an", min_value=0, max_value=8760, step=100, default=6000),
            },
        )

    st.checkbox("Les apports sont présents pendant la marche de la PAC (mêmes horaires de production)",
                key="p_apports_simultanes",
                help="Décoché (prudent) : les apports et la marche de la PAC sont supposés indépendants. "
                     "Cochez si l'eau chaude est produite pendant que les équipements de la salle "
                     "tournent (ex. production de jour, sans stockage hors heures).")
    st.markdown("**Évacuation actuelle de la chaleur**")
    c1, c2 = st.columns(2)
    c1.number_input("Puissance des ventilateurs d'extraction (kW)", min_value=0.0, step=1.0,
                    key="p_vent_kw")
    c2.number_input("Heures de ventilation (h/an)", min_value=0.0, max_value=8760.0, step=100.0,
                    key="p_vent_h",
                    help="Leur consommation est réduite au prorata des apports évacués par la PAC.")
    c1, c2, c3 = st.columns(3)
    c1.checkbox("La salle est aussi climatisée (ou refroidie par un groupe froid)", key="p_salle_clim")
    c2.number_input("COP de la climatisation", min_value=0.5, max_value=10.0, step=0.1,
                    key="p_cop_clim", disabled=not ss.p_salle_clim)
    c3.number_input("Part de l'année climatisée (%)", min_value=0.0, max_value=100.0, step=5.0,
                    key="p_clim_part", disabled=not ss.p_salle_clim)

    st.markdown("**Si la PAC extrait plus que les apports (saison de chauffage)**")
    st.radio("Chauffage d'appoint de la salle", options=list(MODES_SALLE),
             format_func=MODES_SALLE.get, key="p_salle_mode", horizontal=True, on_change=_maj_rdt_salle)
    c1, c2 = st.columns(2)
    c1.number_input("Part de l'année en saison de chauffage (%)", min_value=0.0, max_value=100.0,
                    step=5.0, key="p_salle_part", help="Au Québec, environ 55 à 65 % de l'année.")
    c2.number_input("Rendement du chauffage d'appoint (%)", min_value=1.0, max_value=400.0,
                    step=1.0, key="p_salle_rdt", disabled=ss.p_salle_mode == "non_chauffee")
    if ss.p_salle_clim and ss.p_salle_part + ss.p_clim_part > 100:
        st.warning("Saison de chauffage + période climatisée dépassent 100 % de l'année.")

    s = scenario_pac()
    sal = s["salle"]
    if sal["apports_kwh"] <= 0:
        st.info("Aucun apport déclaré : toute la chaleur prélevée est considérée comme excédentaire "
                "(cas d'une salle sans équipements chauds). Déclarez les apports pour évaluer le "
                "refroidissement de la salle.")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Apports moyens de la salle", f"{sal['apports_moy_kw']:,.1f} kW",
              help=f"{sal['apports_kwh']:,.0f} kWh/an")
    c2.metric("Puissance frigorifique PAC", f"{sal['p_evap_kw']:,.1f} kW",
              help=f"≈ {sal['p_evap_kw'] / C.KW_PAR_TR:,.1f} tonnes de réfrigération, quand la PAC tourne")
    c3.metric("Apports évacués par la PAC", f"{sal['part_apports_evacues'] * 100:,.0f} %")
    c4.metric("Heures de marche PAC (équiv.)", f"{sal['heures_pac']:,.0f} h/an")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Chaleur récupérée (kWh/an)", f"{sal['recupere_kwh']:,.0f}")
    c2.metric("Prélèvement excédentaire (kWh/an)", f"{sal['excedent_kwh']:,.0f}")
    c3.metric("Gains ventilation + clim", f"{sal['credit']:,.0f} $/an")
    c4.metric("Chauffage d'appoint", f"{sal['penalite']:,.0f} $/an")

    if sal["apports_kwh"] > 0:
        if sal["p_evap_kw"] < sal["apports_moy_kw"]:
            st.caption(f"La puissance frigorifique ({sal['p_evap_kw']:,.1f} kW) est inférieure aux apports "
                       f"moyens ({sal['apports_moy_kw']:,.1f} kW) : la PAC ne peut évacuer qu'une partie "
                       "des apports, même en marche.")
        if s["debouche"] is not None and s["debouche"] < 1:
            st.warning(
                f"**Débouché de chaleur limité.** Pour évacuer tous les apports, la PAC devrait produire "
                f"{s['chaleur_pour_tout_evacuer']:,.0f} kWh/an d'eau chaude, mais l'eau chaude sanitaire "
                f"n'en absorbe que {s['debouche'] * 100:,.0f} %. Le refroidissement de la salle est donc "
                "limité par le besoin d'eau chaude : ajoutez un débouché (préchauffage de procédé, "
                "chauffage des locaux) ou augmentez le stockage."
            )
        elif s["debouche"] is not None:
            st.success("Le besoin d'eau chaude suffit à absorber la chaleur de tous les apports de la salle.")
    if ss.p_salle_mode == "non_chauffee" and sal["excedent_kwh"] > 0:
        st.warning("Sans chauffage d'appoint, le prélèvement excédentaire refroidit la salle et fait "
                   "baisser le COP : vérifiez la température minimale admise par la PAC.")

    st.divider()
    st.markdown("#### 💰 Coût du projet")
    c1, c2 = st.columns(2)
    c1.number_input("Coût estimé par unité, installation comprise ($)", min_value=0.0, step=1000.0,
                    key="p_cout_u")
    c2.metric("Investissement total", f"{s['cout_total']:,.0f} $")

    # -----------------------------------------------------------------------
    # COMPARATEUR DE MODÈLES
    # -----------------------------------------------------------------------
    st.divider()
    st.markdown("#### 🔀 Comparer plusieurs modèles")
    st.caption("Saisissez les modèles candidats : chacun est évalué avec les mêmes conditions de site "
               "(besoin, températures, stockage, salle, prix). Le modèle saisi plus haut est "
               "toujours inclus.")
    editeur(
        "modeles",
        column_config={
            "modele": st.column_config.TextColumn("Modèle", default="Nouveau modèle", width="medium"),
            "unites": st.column_config.NumberColumn("Unités", min_value=1, step=1, default=1),
            "puissance_kw": st.column_config.NumberColumn("Puissance/unité (kW)", min_value=0.0,
                                                          step=1.0, default=0.0),
            "cop": st.column_config.NumberColumn("COP fiche", min_value=0.1, step=0.1, default=3.0),
            "t_air_ref": st.column_config.NumberColumn("Air fiche (°C)", step=1.0, default=20.0),
            "t_eau_ref": st.column_config.NumberColumn("Eau fiche (°C)", step=1.0, default=60.0),
            "t_eau_max": st.column_config.NumberColumn("Eau max. (°C)", step=1.0),
            "t_air_max": st.column_config.NumberColumn("Air max. (°C)", step=1.0),
            "cout_unitaire": st.column_config.NumberColumn("Coût/unité ($)", min_value=0.0,
                                                           step=1000.0, default=0.0, format="%.0f"),
            "bruit_db": st.column_config.NumberColumn("Bruit (dB)", min_value=0.0, step=1.0),
        },
    )
    choix = [l for l in ss.modeles if C.num(l.get("puissance_kw")) > 0]
    if choix:
        candidats = [(f"{ss.p_pac_modele or 'Modèle saisi'} (actuel)", pac_saisie(), None)] + [
            (str(l.get("modele") or f"Modèle {i + 1}") if isinstance(l.get("modele"), str)
             else f"Modèle {i + 1}", pac_depuis_ligne(l), l.get("bruit_db"))
            for i, l in enumerate(choix)
        ]
        lignes_comp = []
        for nom, pac, bruit in candidats:
            sc = scenario_pac(pac)
            an = analyse(sc)
            lignes_comp.append({
                "Modèle": nom,
                "Unités": sc["n"],
                "Puissance corrigée (kW)": sc["p_corrigee"],
                "COP réel": sc["cop"],
                "Froid (kW)": sc["salle"]["p_evap_kw"],
                "ECS couverte (%)": sc["couverture_pct"],
                "Apports évacués (%)": sc["salle"]["part_apports_evacues"] * 100,
                "Économie ($/an)": an["economie"],
                "Investissement ($)": sc["cout_total"],
                "PRI après aide (ans)": an["pri_apres"],
                "GES évités (t/an)": an["ges_kg"] / 1000,
                "Bruit (dB)": C.num(bruit, None),
                "Alertes": " · ".join(sc["alertes"]) or "—",
            })
        comp = pd.DataFrame(lignes_comp).sort_values("PRI après aide (ans)", na_position="last")
        st.dataframe(comp, width="stretch", hide_index=True, column_config={
            "Puissance corrigée (kW)": st.column_config.NumberColumn(format="%.1f"),
            "COP réel": st.column_config.NumberColumn(format="%.2f"),
            "Froid (kW)": st.column_config.NumberColumn(format="%.1f"),
            "ECS couverte (%)": st.column_config.ProgressColumn(min_value=0, max_value=100,
                                                                format="%.0f %%"),
            "Apports évacués (%)": st.column_config.ProgressColumn(min_value=0, max_value=100,
                                                                   format="%.0f %%"),
            "Économie ($/an)": st.column_config.NumberColumn(format="localized"),
            "Investissement ($)": st.column_config.NumberColumn(format="localized"),
            "PRI après aide (ans)": st.column_config.NumberColumn(format="%.1f"),
            "GES évités (t/an)": st.column_config.NumberColumn(format="%.1f"),
        })
        st.caption("Classement par PRI après aide ; un PRI vide signifie « non rentable ».")
        c1, c2 = st.columns([3, 1])
        idx = c1.selectbox("Modèle à retenir pour l'analyse", options=list(range(len(choix))),
                           format_func=lambda i: candidats[i + 1][0], key="choix_modele")
        c2.button("Utiliser ce modèle", on_click=_retenir_modele, args=(choix[idx or 0],),
                  width="stretch")
    else:
        st.caption("Ajoutez au moins un modèle (avec sa puissance) pour afficher la comparaison.")

    navigation(prec=3, suiv=5)


# ═══════════════════════════════════════════════════════════════════════════
# ÉTAPE 5 — ANALYSE FINALE : ÉNERGIE, GES, PRI ET ESTIMATION OSE
# ═══════════════════════════════════════════════════════════════════════════
if ss.step == 5:
    st.subheader("5. Analyse énergétique, économique et estimation OSE")

    s = scenario_pac()
    b = s["besoin"]
    sal = s["salle"]
    couvert = s["couvert"]

    if s["p_corrigee"] <= 0:
        st.warning("La puissance de la thermopompe est nulle : complétez l'étape 4.")
    if not ss.get("p_cout_electricite"):
        st.warning("Prix de l'électricité à 0 $ : indiquez-le à l'étape 1 pour calculer le coût de la PAC.")
    for alerte in s["alertes"]:
        st.error(f"Thermopompe hors plage : {alerte}.")

    # --- Situation de référence ---------------------------------------------
    st.markdown("#### Situation de référence — mix énergétique actuel")
    st.caption("Répartissez le besoin couvert entre les sources d'énergie actuelles. Rendements "
               "et prix viennent de l'étape 1 (ou des factures de l'étape 2).")
    refs = sources_reference()
    ignorees = [x for x in ss.p_energie if x not in C.KWH_PAR_UNITE]
    if ignorees:
        st.warning("Sources non prises en compte (contenu énergétique non défini) : "
                   + ", ".join(ENERGIE_LABELS.get(x, x) for x in ignorees))
    cols = st.columns(len(refs))
    for col, src in zip(cols, refs):
        col.number_input(f"Part du besoin — {ENERGIE_LABELS[src]} (%)", min_value=0.0,
                         max_value=100.0, step=5.0, key=f"p_part_{src}")
    fractions, total_parts = fractions_reference()
    if total_parts <= 0:
        st.error("Les parts totalisent 0 % : répartition égale utilisée pour le calcul.")
    elif abs(total_parts - 100.0) > 0.01:
        st.warning(f"Les parts totalisent {total_parts:.0f} % au lieu de 100 % : elles sont "
                   "normalisées automatiquement.")

    a = analyse(s)
    st.dataframe(pd.DataFrame(a["lignes_ref"]).style.format({
        "Part (%)": "{:.1f}", "Besoin couvert (kWh/an)": "{:,.0f}", "Rendement (%)": "{:.1f}",
        "Énergie consommée (kWh/an)": "{:,.0f}", "Quantité": "{:,.0f}", "Prix unitaire": "{:.4f}",
        "Coût de référence ($/an)": "{:,.0f}",
    }), width="stretch", hide_index=True)

    for src, f in fractions.items():
        if prix(src) <= 0:
            st.warning(f"Prix de {ENERGIE_LABELS[src]} à 0 $ : le coût de référence est sous-estimé.")
        conso_reelle = float(ss.get(f"p_conso_{src}", 0.0) or 0.0)
        if conso_reelle <= 0:
            continue
        rdt = max(float(ss.get(f"p_rdt_{src}", 80.0)), 1.0) / 100
        besoin_src = b["energie_kwh_an"] * f / rdt / C.KWH_PAR_UNITE[src]
        unite = C.UNITE_PHYSIQUE[src]
        ratio = besoin_src / conso_reelle
        if ratio > 1.0:
            st.error(f"Incohérence — {ENERGIE_LABELS[src]} : l'eau chaude calculée demanderait "
                     f"{besoin_src:,.0f} {unite}/an, soit plus que la consommation totale du site "
                     f"({conso_reelle:,.0f} {unite}/an). Vérifiez les débits, heures et jours de l'étape 3.")
        else:
            st.caption(f"Contrôle — {ENERGIE_LABELS[src]} : l'eau chaude représente environ "
                       f"{ratio * 100:,.0f} % de la consommation annuelle déclarée.")

    # --- OSE ----------------------------------------------------------------
    st.divider()
    st.markdown("#### Estimation OSE")
    c1, c2, c3 = st.columns(3)
    c1.number_input("Taux d'aide utilisé ($/kW)", min_value=0.0, step=10.0, key="p_ose_taux",
                    help="Valeur de travail à valider avec la version officielle de l'outil OSE.")
    with c2:
        st.checkbox("Puissance admissible = puissance corrigée de la PAC", key="p_ose_auto")
        if not ss.p_ose_auto:
            st.number_input("Puissance admissible OSE (kW)", min_value=0.0, step=1.0, key="p_ose_kw")
    c3.number_input("Plafond d'aide (% du coût du projet)", min_value=0.0, max_value=100.0,
                    step=5.0, key="p_plafond")

    # --- Résultats ----------------------------------------------------------
    st.divider()
    st.markdown("#### Résultats")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Puissance PAC (corrigée)", f"{s['p_corrigee']:,.1f} kW")
    c2.metric("Énergie couverte (kWh/an)", f"{couvert:,.0f}", help=f"{s['couverture_pct']:.1f} % du besoin")
    c3.metric("Consommation PAC (kWh/an)", f"{s['conso_elec']:,.0f}")
    c4.metric("COP retenu", f"{s['cop']:.2f}")

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Énergie évitée (kWh/an)", f"{a['energie_evitee']:,.0f}")
    c2.metric("Coût de référence", f"{a['cout_reference']:,.0f} $/an")
    c3.metric("Coût PAC", f"{a['cout_pac']:,.0f} $/an",
              help=f"Énergie : {a['cout_pac_energie']:,.0f} $ · puissance appelée : "
                   f"{a['cout_pac_puissance']:,.0f} $")
    c4.metric("Économie annuelle nette", f"{a['economie']:,.0f} $/an")

    st.markdown("**Salle mécanique**")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Apports évacués par la PAC", f"{sal['part_apports_evacues'] * 100:,.0f} %",
              help=f"{sal['recupere_kwh']:,.0f} kWh/an de chaleur récupérée")
    c2.metric("Gains ventilation + clim", f"{sal['credit']:,.0f} $/an",
              help=f"Ventilation : {sal['credit_vent']:,.0f} $ · climatisation : {sal['credit_clim']:,.0f} $")
    c3.metric("Chauffage d'appoint", f"{sal['penalite']:,.0f} $/an")
    c4.metric("Effet net salle (+ = coût)", f"{sal['net']:+,.0f} $/an")

    st.divider()
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Coût projet", f"{a['cout_projet']:,.0f} $")
    c2.metric("Aide OSE estimée", f"{a['appui_ose']:,.0f} $")
    c3.metric("PRI avant aide", fmt_pri(a["pri_avant"]))
    c4.metric("PRI après aide", fmt_pri(a["pri_apres"]))

    ges_kg = a["ges_kg"]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("GES évités", f"{ges_kg / 1000:,.1f} t CO₂e/an")
    c2.metric("Sur 15 ans", f"{ges_kg * 15 / 1000:,.0f} t CO₂e")
    c3.metric("Réduction vs référence",
              f"{ges_kg / a['ges_ref_kg'] * 100:,.0f} %" if a["ges_ref_kg"] > 0 else "—")
    c4.metric("Coût par tonne évitée (15 ans)",
              f"{a['cout_net'] / (ges_kg * 15 / 1000):,.0f} $/t" if ges_kg > 0 else "—",
              help="Coût net du projet (après aide) ÷ GES évités sur 15 ans, sans actualisation.")
    with st.expander("Facteurs d'émission utilisés"):
        st.caption("Valeurs indicatives pour le Québec (kg CO₂e par unité) — modifiables.")
        cols = st.columns(len(C.FACTEURS_GES_DEFAUT))
        for col, src in zip(cols, C.FACTEURS_GES_DEFAUT):
            col.number_input(f"{ENERGIE_LABELS[src]} (kg/{C.UNITE_PHYSIQUE[src]})", min_value=0.0,
                             format="%.4f", step=0.01, key=f"p_ges_{src}")

    # --- Diagnostic ---------------------------------------------------------
    pri_apres = a["pri_apres"]
    if pri_apres is None:
        st.error("🔴 Le projet augmente actuellement les coûts d'exploitation.")
    elif pri_apres <= 5:
        st.success("🟢 Projet économiquement très intéressant.")
    elif pri_apres <= 10:
        st.success("🟢 Projet économiquement intéressant.")
    elif pri_apres <= 15:
        st.warning("🟡 Projet à considérer selon les objectifs de décarbonation et les aides disponibles.")
    else:
        st.error("🔴 Rentabilité économique faible avec les hypothèses actuelles.")

    if couvert > 0:
        st.caption(
            f"Coût par kWh de chaleur utile — référence : {a['cout_reference'] / couvert:.4f} $/kWh · "
            f"PAC (électricité) : {a['cout_pac'] / couvert:.4f} $/kWh · effet salle : "
            f"{sal['net'] / couvert:+.4f} $/kWh. Le projet est rentable seulement si la référence "
            "coûte plus cher que PAC + effet salle."
        )
        cop_min = None
        cop_test = 1.0
        while cop_test <= 10.0:
            if economie_pour_cop(cop_test, s, a["cout_reference"]) > 0:
                cop_min = cop_test
                break
            cop_test += 0.05
        if cop_min is None:
            st.caption("Aucun COP jusqu'à 10 ne donne une économie nette positive avec ces "
                       "hypothèses (prix des énergies et effet sur la salle).")
        else:
            st.caption("Le projet dégage une économie nette dès un COP de 1 (chauffage résistif "
                       "équivalent)." if cop_min <= 1.0 else
                       f"COP minimum pour une économie nette positive : ≈ {cop_min:.2f} "
                       f"(COP retenu : {s['cop']:.2f}).")

    # --- Synthèse -----------------------------------------------------------
    st.markdown("#### Synthèse du scénario")
    synthese = pd.DataFrame({
        "Paramètre": [
            "Bâtiment / projet", "Modèle de thermopompe", "Nombre d'unités", "Puissance admissible",
            "COP retenu", "Puissance frigorifique", "Stockage", "Besoin thermique du site",
            "Besoin couvert", "Électricité consommée", "Énergie de référence évitée",
            "Apports de la salle évacués", "Économie annuelle nette",
            "Effet net sur la salle (+ = coût)", "GES évités", "Investissement",
            "Aide OSE estimée", "PRI avant aide", "PRI après aide",
        ],
        "Valeur": [
            ss.p_nom_batiment, ss.p_pac_modele or "—", str(s["n"]), f"{a['puissance_ose']:,.1f} kW",
            f"{s['cop']:.2f}", f"{sal['p_evap_kw']:,.1f} kW",
            f"{ss.p_stock_l:,.0f} L à {ss.p_stock_t:.0f} °C",
            f"{b['energie_kwh_an']:,.0f} kWh/an",
            f"{couvert:,.0f} kWh/an ({s['couverture_pct']:.1f} %)",
            f"{s['conso_elec']:,.0f} kWh/an", f"{a['energie_evitee']:,.0f} kWh/an",
            f"{sal['recupere_kwh']:,.0f} kWh/an ({sal['part_apports_evacues'] * 100:.0f} %)",
            f"{a['economie']:,.0f} $/an", f"{sal['net']:+,.0f} $/an",
            f"{ges_kg / 1000:,.1f} t CO₂e/an", f"{a['cout_projet']:,.0f} $", f"{a['appui_ose']:,.0f} $",
            fmt_pri(a["pri_avant"]), fmt_pri(pri_apres),
        ],
    })
    st.dataframe(synthese, width="stretch", hide_index=True, height=35 * (len(synthese) + 1) + 3)

    # --- Export Excel -------------------------------------------------------
    apports_kwh, apports_kw, apports_h = apports_salle()
    hypotheses = pd.DataFrame([
        ("Secteur", SECTEURS.get(ss.p_secteur)), ("Nature du projet", NATURES.get(ss.p_nature)),
        ("Sources actuelles", ", ".join(ENERGIE_LABELS.get(x, x) for x in ss.p_energie)),
        *[(f"Prix {ENERGIE_LABELS[x]} ({UNITE_PRIX.get(x, '$/unité')})", prix(x)) for x in sources_tarif()],
        ("Prix de la puissance ($/kW·mois)", ss.p_prix_puissance),
        ("Eau froide (°C)", ss.p_t_froide), ("Heures d'opération / jour", ss.p_h_op),
        ("Puissance nominale par unité (kW)", ss.p_pac_p), ("COP nominal (fiche)", ss.p_pac_cop),
        ("Conditions fiche air / eau (°C)", f"{ss.p_t_air_ref} / {ss.p_t_eau_ref}"),
        ("Conditions réelles air / eau sortie (°C)", f"{ss.p_t_salle} / {ss.p_t_eau_out}"),
        ("Correction du COP", "Oui" if ss.p_cop_auto else "Non"),
        ("Facteur de correction de capacité", ss.p_fcorr), ("Disponibilité (%)", ss.p_dispo),
        ("Apports de la salle", f"{apports_kwh:,.0f} kWh/an ({apports_kw:,.1f} kW sur {apports_h:,.0f} h)"),
        ("Apports simultanés à la marche de la PAC", "Oui" if ss.p_apports_simultanes else "Non (prudent)"),
        ("Ventilation d'extraction", f"{ss.p_vent_kw} kW × {ss.p_vent_h:,.0f} h/an"),
        ("Climatisation", f"COP {ss.p_cop_clim}, {ss.p_clim_part:.0f} % de l'année"
         if ss.p_salle_clim else "Non"),
        ("Chauffage d'appoint", MODES_SALLE.get(ss.p_salle_mode)),
        ("Part saison de chauffage (%)", ss.p_salle_part),
        ("Taux OSE ($/kW)", ss.p_ose_taux), ("Plafond OSE (%)", ss.p_plafond),
        *[(f"Facteur GES {ENERGIE_LABELS[x]}", a["facteurs"][x]) for x in a["facteurs"]],
    ], columns=["Hypothèse", "Valeur"])
    hypotheses["Valeur"] = hypotheses["Valeur"].astype(str)
    besoins_df = pd.DataFrame(b["lignes"]).rename(columns={
        "poste": "Poste", "debit_gpm": "Débit (GPM)", "jours_an": "Jours/an",
        "temperature_C": "Température (°C)", "delta_t": "ΔT (°C)", "volume_jour_l": "Volume (L/jour)",
        "kwh_jour": "Besoin (kWh/jour)", "kwh_an": "Besoin (kWh/an)",
    })
    tampon = io.BytesIO()
    with pd.ExcelWriter(tampon, engine="openpyxl") as xw:
        synthese.to_excel(xw, sheet_name="Synthèse", index=False)
        hypotheses.to_excel(xw, sheet_name="Hypothèses", index=False)
        besoins_df.to_excel(xw, sheet_name="Besoins", index=False)
        pd.DataFrame(a["lignes_ref"]).to_excel(xw, sheet_name="Référence", index=False)
        if ss.p_apports_mode == "equipements" and ss.apports:
            pd.DataFrame(ss.apports, columns=COLONNES_APPORTS).to_excel(
                xw, sheet_name="Apports salle", index=False)
        for feuille in xw.sheets.values():
            for colonne in feuille.columns:
                largeur = max(len(str(c.value or "")) for c in colonne)
                feuille.column_dimensions[colonne[0].column_letter].width = min(largeur + 2, 60)
    nom_fichier = re.sub(r"[^\w-]+", "-", ss.p_nom_batiment or "projet").strip("-") or "projet"
    st.download_button("📥 Télécharger l'analyse (Excel)", data=tampon.getvalue(),
                       file_name=f"analyse-PAC-{nom_fichier}-{date.today().isoformat()}.xlsx",
                       mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       type="primary")

    navigation(prec=4)


# ═══════════════════════════════════════════════════════════════════════════
# SAUVEGARDE DU PROJET (en fin de script pour inclure les dernières saisies)
# ═══════════════════════════════════════════════════════════════════════════
with _zone_sauvegarde:
    _nom = re.sub(r"[^\w-]+", "-", ss.p_nom_batiment or "projet").strip("-") or "projet"
    st.download_button("💾 Enregistrer le projet (.json)", data=projet_json(),
                       file_name=f"projet-PAC-{_nom}.json", mime="application/json",
                       width="stretch")
