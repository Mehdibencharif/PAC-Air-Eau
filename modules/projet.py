"""Enregistrement et ouverture d'un projet (fichier JSON)."""
import json
from datetime import date

FORMAT = "pac-air-eau"
PREFIXE = "p_"


def _json_defaut(o):
    if hasattr(o, "item"):  # types numpy (issus de l'éditeur de tableau)
        return o.item()
    return str(o)


def _propre(v):
    """Remplace les NaN (cellules vides) par None : JSON valide."""
    if isinstance(v, float) and v != v:
        return None
    return v


def serialiser(etat, tableaux, prix_energie):
    """etat : valeurs de session ; tableaux : {nom: liste de lignes (dicts)}."""
    contenu = {
        "format": FORMAT,
        "version": 2,
        "enregistre_le": date.today().isoformat(),
        "valeurs": {k: etat[k] for k in sorted(etat.keys(), key=str) if str(k).startswith(PREFIXE)},
        "tableaux": {nom: [{k: _propre(v) for k, v in l.items()} for l in lignes]
                     for nom, lignes in tableaux.items()},
        "prix_energie": prix_energie,
    }
    return json.dumps(contenu, ensure_ascii=False, indent=2, default=_json_defaut)


def deserialiser(texte):
    """Retourne (valeurs, tableaux, prix_energie) ; lève ValueError si le fichier est invalide.

    Les fichiers de la version 1 (un seul tableau « postes ») restent lisibles.
    """
    try:
        data = json.loads(texte)
    except json.JSONDecodeError as e:
        raise ValueError(f"fichier JSON illisible ({e.msg})") from e
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError("ce fichier n'est pas un projet de l'outil thermopompe air-eau")
    valeurs = {k: v for k, v in (data.get("valeurs") or {}).items() if str(k).startswith(PREFIXE)}
    tableaux = dict(data.get("tableaux") or {})
    if "postes" in data and "postes" not in tableaux:
        tableaux["postes"] = data["postes"]
    return valeurs, tableaux, data.get("prix_energie") or {}
