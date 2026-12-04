"""
Calculs purs (sans Streamlit) de l'outil PAC air-eau : besoin en eau chaude,
correction du COP, couverture du besoin avec ou sans stockage, effet sur la
salle mécanique et émissions de GES.

Tout est regroupé ici pour pouvoir être testé indépendamment de l'interface.
"""

GAL_US_TO_L = 3.78541
CP_EAU_KWH_KG_C = 0.001163          # kWh / (kg·°C) ; 1 L d'eau ≈ 1 kg
BTU_PAR_KWH = 3412.14
KW_PAR_TR = 3.517                   # 1 tonne de réfrigération = 3,517 kW

# Contenu énergétique (kWh par unité physique) — valeurs approximatives
KWH_PAR_UNITE = {
    "electricite": 1.0,
    "gaz_naturel": 10.55,   # kWh/m³
    "mazout": 10.7,         # kWh/L
    "propane": 7.08,        # kWh/L
}

UNITE_PHYSIQUE = {
    "electricite": "kWh",
    "gaz_naturel": "m³",
    "mazout": "L",
    "propane": "L",
}

# Facteurs d'émission (kg CO2e par unité physique) — valeurs indicatives pour
# le Québec, inspirées du Rapport d'inventaire national (RIN) et des données
# d'Hydro-Québec. Modifiables dans l'interface.
FACTEURS_GES_DEFAUT = {
    "electricite": 0.0017,  # kg CO2e/kWh (réseau d'Hydro-Québec)
    "gaz_naturel": 1.89,    # kg CO2e/m³
    "mazout": 2.73,         # kg CO2e/L (mazout léger)
    "propane": 1.54,        # kg CO2e/L
}


def num(v, defaut=0.0):
    """Nombre propre : None, NaN ou texte invalide -> valeur par défaut."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return defaut
    return defaut if f != f else f  # f != f <=> NaN


# ---------------------------------------------------------------------------
# BESOIN EN EAU CHAUDE
# ---------------------------------------------------------------------------
def besoin_postes(postes, temp_froide, heures_jour):
    """Besoin thermique par poste de consommation.

    postes : liste de dicts {poste, debit_gpm, jours_an, temperature_C, inclure}
    Retourne un dict avec le détail par poste (dont l'énergie par jour
    d'opération, utilisée pour la couverture) et les totaux.
    """
    lignes = []
    for p in postes:
        if p.get("inclure") is False:
            continue
        debit = num(p.get("debit_gpm"))
        jours = int(min(max(num(p.get("jours_an")), 0), 366))
        temp = num(p.get("temperature_C"), temp_froide)
        delta_t = max(temp - temp_froide, 0.0)
        volume_jour_l = debit * 60 * heures_jour * GAL_US_TO_L
        kwh_jour = volume_jour_l * CP_EAU_KWH_KG_C * delta_t
        lignes.append({
            "poste": p.get("poste") if isinstance(p.get("poste"), str) else "",
            "debit_gpm": debit,
            "jours_an": jours,
            "temperature_C": temp,
            "delta_t": delta_t,
            "volume_jour_l": volume_jour_l,
            "kwh_jour": kwh_jour,
            "kwh_an": kwh_jour * jours,
        })

    total_kwh_an = sum(l["kwh_an"] for l in lignes)
    jours_max = max((l["jours_an"] for l in lignes), default=0)
    heures_an = jours_max * heures_jour
    return {
        "lignes": lignes,
        "debit_gpm": sum(l["debit_gpm"] for l in lignes),
        "energie_kwh_an": total_kwh_an,
        "energie_btu_an": total_kwh_an * BTU_PAR_KWH,
        "kwh_jour_pointe": sum(l["kwh_jour"] for l in lignes if l["jours_an"] > 0),
        "jours_max": jours_max,
        "puissance_moyenne_kw": total_kwh_an / heures_an if heures_an > 0 else 0.0,
    }


# ---------------------------------------------------------------------------
# COP
# ---------------------------------------------------------------------------
def cop_carnot(t_source_C, t_eau_C):
    """COP de Carnot en chauffage, avec un écart minimal de 5 °C."""
    t_chaud = t_eau_C + 273.15
    return t_chaud / max(t_eau_C - t_source_C, 5.0)


def cop_corrige(cop_nominal, t_air_ref, t_eau_ref, t_air_reel, t_eau_reel):
    """Ajuste le COP fabricant aux conditions réelles en conservant le même
    rendement relatif à Carnot. Le ratio est borné à [0,3 ; 1,5] pour éviter
    des valeurs aberrantes en cas de saisie extrême."""
    ratio = cop_carnot(t_air_reel, t_eau_reel) / cop_carnot(t_air_ref, t_eau_ref)
    ratio = min(max(ratio, 0.3), 1.5)
    return cop_nominal * ratio, ratio


# ---------------------------------------------------------------------------
# COUVERTURE DU BESOIN
# ---------------------------------------------------------------------------
def capacite_stockage_kwh(volume_l, t_stockage, temp_froide):
    return max(volume_l, 0.0) * CP_EAU_KWH_KG_C * max(t_stockage - temp_froide, 0.0)


def production_jour_kwh(puissance_kw, heures_op, dispo, stockage_kwh):
    """Énergie qu'une PAC peut livrer sur un jour d'opération.

    Sans stockage, elle ne produit que pendant les heures d'opération. Avec un
    réservoir, elle peut aussi chauffer de l'eau hors des heures d'opération,
    dans la limite de la capacité du réservoir et des heures restantes.
    """
    heures_op = min(max(heures_op, 0.0), 24.0)
    direct = puissance_kw * heures_op
    hors_heures = min(stockage_kwh, puissance_kw * (24.0 - heures_op))
    return (direct + hors_heures) * dispo


def couverture(lignes, puissance_kw, heures_op, dispo, stockage_kwh):
    """Énergie annuelle couverte par la PAC.

    Hypothèse : les jours d'opération sont imbriqués (un poste qui fonctionne
    200 j/an fonctionne lors de jours où ceux à 250 j/an fonctionnent aussi).
    On découpe l'année en « types de jour » et on plafonne chaque jour à la
    production journalière possible.
    """
    cap = production_jour_kwh(puissance_kw, heures_op, dispo, stockage_kwh)
    paliers = sorted({l["jours_an"] for l in lignes if l["jours_an"] > 0}, reverse=True)
    couvert = 0.0
    for i, d in enumerate(paliers):
        suivant = paliers[i + 1] if i + 1 < len(paliers) else 0
        besoin_jour = sum(l["kwh_jour"] for l in lignes if l["jours_an"] >= d)
        couvert += min(besoin_jour, cap) * (d - suivant)
    return couvert, cap


def stockage_requis(besoin_jour_pointe, puissance_kw, heures_op, dispo, t_stockage, temp_froide):
    """Volume (L) de réservoir pour couvrir 100 % du jour de pointe.

    Retourne (volume_l, puissance_min_kw) : volume_l vaut None si la PAC ne
    suffit pas même en tournant 24 h/24 ; puissance_min_kw est alors la
    puissance minimale requise.
    """
    if dispo <= 0:
        return None, None
    a_produire = besoin_jour_pointe / dispo
    puissance_min = a_produire / 24.0
    if puissance_kw < puissance_min:
        return None, puissance_min
    deficit = a_produire - puissance_kw * min(heures_op, 24.0)
    if deficit <= 0:
        return 0.0, puissance_min
    par_litre = CP_EAU_KWH_KG_C * max(t_stockage - temp_froide, 1.0)
    return deficit / par_litre, puissance_min


# ---------------------------------------------------------------------------
# SALLE MÉCANIQUE
# ---------------------------------------------------------------------------
def apports_equipements(lignes):
    """Apports de chaleur d'une liste d'équipements de la salle.

    lignes : dicts {equipement, puissance_kw, pertes_pct, charge_pct, heures_an}
      - pertes_pct : part de la puissance dégagée en chaleur dans l'air de la salle
      - charge_pct : facteur de charge moyen pendant les heures de marche
    Retourne (kWh/an, puissance moyenne pendant les heures de présence en kW,
    heures de présence/an = maximum des heures saisies).
    """
    kwh = 0.0
    heures = 0.0
    for l in lignes:
        p = num(l.get("puissance_kw"))
        h = min(max(num(l.get("heures_an")), 0.0), 8760.0)
        kw = p * num(l.get("pertes_pct"), 100.0) / 100 * num(l.get("charge_pct"), 100.0) / 100
        kwh += kw * h
        heures = max(heures, h)
    return kwh, (kwh / heures if heures > 0 else 0.0), heures


def bilan_salle(energie_couverte, cop, p_corrigee, apports_kwh, apports_h,
                part_hiver, mode, rdt, climatisee, cop_clim, part_clim,
                vent_kw, vent_h, prix_elec, prix_gaz, simultanes=False):
    """Bilan thermique de la salle mécanique où est installée la PAC.

    La PAC prélève dans l'air de la salle : énergie fournie × (1 − 1/COP).
    - Tant que ce prélèvement ne dépasse pas les apports internes des
      équipements (compresseurs, chaudières, moteurs…), c'est de la chaleur
      récupérée : elle n'a plus à être évacuée par la ventilation ou la
      climatisation (gain).
    - L'excédent refroidit la salle : en saison de chauffage, il doit être
      compensé par le chauffage du bâtiment (pénalité).
    - En période de climatisation, tout le prélèvement réduit la charge de la
      climatisation (gain).

    Simultanéité : si `simultanes` est faux (prudent), les apports sont supposés
    répartis indépendamment des heures de marche de la PAC ; s'il est vrai, ils
    sont présents pendant toute la marche de la PAC (mêmes horaires de production).
    Retourne un dict (énergies en kWh/an, montants en $/an, net positif = coût).
    """
    fraction = max(0.0, 1 - 1 / cop) if cop > 0 else 0.0
    chaleur = energie_couverte * fraction
    p_evap = p_corrigee * fraction
    heures_pac = min(energie_couverte / p_corrigee, 8760.0) if p_corrigee > 0 else 0.0
    apports_h = min(max(apports_h, 0.0), 8760.0)
    g_moy = apports_kwh / apports_h if apports_h > 0 else 0.0
    if simultanes:
        heures_communes = min(heures_pac, apports_h)
    else:
        heures_communes = heures_pac * apports_h / 8760.0
    recupere = min(chaleur, apports_kwh, min(p_evap, g_moy) * heures_communes)
    excedent = chaleur - recupere
    rdt = max(rdt, 0.01)

    # Excédent en saison de chauffage -> compensé par le chauffage du bâtiment
    a_compenser = excedent * part_hiver
    elec_comp = gaz_comp = 0.0
    if mode == "electricite":
        elec_comp = a_compenser / rdt
    elif mode == "gaz_naturel":
        gaz_comp = a_compenser / rdt / KWH_PAR_UNITE["gaz_naturel"]
    penalite = elec_comp * prix_elec + gaz_comp * prix_gaz

    # Climatisation : tout le prélèvement pendant la période de climatisation
    elec_clim = chaleur * part_clim / max(cop_clim, 0.01) if climatisee else 0.0
    # Ventilation : réduite au prorata des apports évacués par la PAC
    part_evacuee = recupere / apports_kwh if apports_kwh > 0 else 0.0
    elec_vent = max(vent_kw, 0.0) * min(max(vent_h, 0.0), 8760.0) * part_evacuee

    credit_clim = elec_clim * prix_elec
    credit_vent = elec_vent * prix_elec
    return {
        "fraction": fraction,
        "chaleur_kwh": chaleur,
        "p_evap_kw": p_evap,
        "heures_pac": heures_pac,
        "apports_kwh": apports_kwh,
        "apports_moy_kw": g_moy,
        "recupere_kwh": recupere,
        "excedent_kwh": excedent,
        "a_compenser_kwh": a_compenser,
        "part_apports_evacues": part_evacuee,
        "elec_compensation_kwh": elec_comp,
        "gaz_compensation_m3": gaz_comp,
        "elec_clim_evitee_kwh": elec_clim,
        "elec_vent_evitee_kwh": elec_vent,
        "penalite": penalite,
        "credit_clim": credit_clim,
        "credit_vent": credit_vent,
        "credit": credit_clim + credit_vent,
        "net": penalite - credit_clim - credit_vent,
    }


def debouche_chaleur(apports_kwh, fraction, besoin_ecs_kwh):
    """Part de la chaleur nécessaire pour évacuer tous les apports que l'ECS
    peut absorber. Retourne (chaleur à produire kWh/an, ratio ou None)."""
    if apports_kwh <= 0 or fraction <= 0:
        return 0.0, None
    a_produire = apports_kwh / fraction
    return a_produire, besoin_ecs_kwh / a_produire


# ---------------------------------------------------------------------------
# GES
# ---------------------------------------------------------------------------
def ges_evites_kg(quantites_ref, conso_pac_kwh, salle, facteurs):
    """Émissions évitées (kg CO2e/an).

    quantites_ref : {source: quantité physique/an évitée}
    salle         : résultat de bilan_salle()
    """
    ref = sum(q * facteurs.get(src, 0.0) for src, q in quantites_ref.items())
    f_elec = facteurs.get("electricite", 0.0)
    f_gaz = facteurs.get("gaz_naturel", 0.0)
    projet = (
        conso_pac_kwh * f_elec
        + salle["elec_compensation_kwh"] * f_elec
        + salle["gaz_compensation_m3"] * f_gaz
        - (salle["elec_clim_evitee_kwh"] + salle["elec_vent_evitee_kwh"]) * f_elec
    )
    return ref - projet, ref, projet
