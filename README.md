# 💧 Thermopompe air-eau pour l'eau chaude sanitaire (Québec)

Outil Streamlit d'aide à la décision pour évaluer le remplacement d'un système
de production d'eau chaude (gaz, mazout, propane, électricité) par une
thermopompe air-eau, en secteur commercial, institutionnel, industriel ou agricole.

## Parcours en 5 étapes

1. **Bâtiment & énergie** — sources actuelles, équipements, rendements,
   consommation annuelle et tarification (l'électricité est toujours demandée :
   c'est elle qui alimente la thermopompe, frais de puissance compris).
2. **Prix de l'énergie** — lecture des factures Hydro-Québec / Énergir
   (PDF texte, PDF scanné ou photo via OCR) pour calculer un prix réel.
3. **Besoin en ECS** — tableau des postes de consommation (débit, jours/an,
   température) → besoin annuel, besoin un jour de pointe, puissance moyenne.
4. **Thermopompe** — fiche technique PDF (préremplissage), COP corrigé selon les
   températures réelles, couverture du besoin **avec ou sans réservoir de
   stockage** (volume recommandé), effet sur la salle mécanique, coût.
5. **Résultats** — mix de référence, économies, GES évités, aide OSE, PRI,
   COP minimum de rentabilité, contrôle de cohérence avec la consommation
   facturée et **export Excel**.

Les étapes sont accessibles directement par la barre de navigation ; les saisies
sont conservées d'une étape à l'autre. Le projet peut être **enregistré et
rouvert** (fichier `.json`, barre latérale).

## Hypothèses de calcul importantes

- **Couverture** : sans stockage, la PAC ne produit que pendant les heures
  d'opération ; un réservoir lui permet de produire aussi hors de ces heures,
  dans la limite de sa capacité. Les jours d'opération des postes sont supposés
  imbriqués.
- **COP corrigé** : le COP fabricant est ajusté dans le même rapport que le COP
  de Carnot entre les conditions de la fiche et les conditions réelles
  (désactivable si le COP saisi vient déjà des tables de performance).
- **GES** : facteurs d'émission indicatifs pour le Québec, modifiables dans
  l'interface (`modules/calculs.py`).
- **Aide OSE** : taux en $/kW et plafond saisis par l'utilisateur — valeurs de
  travail à valider avec l'outil officiel.

## Installation

```bash
python -m venv venv
venv\Scripts\activate            # ou source venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

L'OCR des factures nécessite les paquets système listés dans `packages.txt`
(installés automatiquement sur Streamlit Community Cloud).

## Structure

```
app.py                      Interface Streamlit (5 étapes)
modules/calculs.py          Calculs purs : besoin, COP, couverture, stockage, salle, GES
modules/projet.py           Enregistrement / ouverture d'un projet (.json)
modules/bill_extractor.py   Lecture des factures (texte PDF + OCR)
modules/pdf_extractor.py    Lecture des fiches techniques de thermopompes
tests/test_app.py           Tests (calculs + parcours complet de l'appli)
.streamlit/config.toml      Thème Clauger
```

## Tests

```bash
python tests/test_app.py
```
