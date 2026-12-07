# OptiIA Planner V6

Installation : `pip install -r requirements.txt` puis `streamlit run app.py`.

- Akram et Igor : trois groupes chacun par défaut, les autres un groupe. Les engagements restent des hypothèses sauf indication contraire. B3 : charge réservée, dates inconnues.
- Les CM peuvent être répartis par bloc entre deux enseignants : cours 1–2 et cours 3–4 (Akram puis Igor, ou l’inverse). Les charges et les disponibilités tiennent compte de chaque séance. Les anciennes sauvegardes avec un seul enseignant par bloc restent lisibles.
- Répartition des CM au choix : par partie du programme (cours 1–2 avec TD1–TD3, cours 3–4 avec TD4–TD6 et TP, mêmes enseignants dans les deux blocs), par bloc (un enseignant fait les 4 cours d’un bloc) ou personnalisée. La colonne « Responsable » du planning indique qui encadre chaque séance.
- Échange de créneaux avec une unité voisine (simulation, publication bloquée) : un créneau A est apparié à un créneau enchaîné le même jour. Rotation : chaque groupe fait A sur l’un des deux créneaux, l’unité voisine sur l’autre, et un intervenant peut enchaîner deux groupes. Alternance : A prend parfois les deux créneaux (4 h d’affilée) et en rend autant.
- Modalité des CM : présentiel, ou à distance possible (les CM peuvent occuper les créneaux à distance du vendredi, les créneaux présentiels vont aux TD). Le TP reste en présentiel.
- Objectif du calcul : planning complet, puis minimum de séances à distance, puis le plus de séances sur des créneaux A (ordre de ces deux critères réglable), puis minimum de jours de présence des intervenants. Un créneau d’une autre unité n’est donc pris que s’il réduit le distanciel ou s’il est indispensable.
- Étude de scénarios (`scenarios.py`) : 5 organisations des créneaux × modalité des CM × hypothèses de charge des vacataires. Indique le nombre de renforts à recruter, le distanciel et les jours de présence. Modalités des CM comparées : tous en présentiel, cours 1 en présentiel (autres à distance possible), tous à distance possible. Vue de synthèse avec meilleures valeurs en vert et conclusions chiffrées générées automatiquement. Un scénario peut être chargé puis calculé dans l’application. Résultats enregistrés dans `.local/etude.json` ; l’étude s’exporte et s’importe en JSON (utile pour l’application en ligne, où un calcul complet est long).
- Récapitulatif par intervenant (groupes, heures, jours de présence, dates), exportable en CSV pour préparer les mails.
- Tableau des charges, calendrier A–F (A par défaut), créneaux hypothétiques, indisponibilités.
- Le calcul tente un planning complet sans mutualisation TD/TP. Si aucun résultat complet n'est trouvé, il propose un planning partiel sur une répartition équilibrée des groupes. Les séances manquantes et heures restantes sont affichées. Les séances placées respectent leur ordre relatif ; compléter les prérequis manquants avant validation. Le résultat partiel n'est pas nécessairement optimal globalement.
- Sauvegarde automatique des paramètres valides et du planning correspondant dans `.local/scenario.json`, dans le dossier du projet. Le fichier est rechargé au redémarrage. Le bouton de réinitialisation supprime les données et remet les valeurs par défaut. Export/import JSON des paramètres pour transférer le travail. Ne pas partager ce fichier sans accord ; il contient les disponibilités et charges de l'équipe. Pas de sauvegarde collaborative ni de secrets enregistrés dans ce fichier.
- Export CSV. Publication Google Sheets bloquée en cas de planning incomplet, créneaux hypothétiques ou enseignants non confirmés. B3, contrôles et salles ne sont pas finalisés.

## Google Sheets
Créer un classeur, activer l'API Google Sheets et partager le classeur avec le compte de service. Copier `.streamlit/secrets.example.toml` vers `.streamlit/secrets.toml` et renseigner les valeurs. La publication remplace les valeurs de l'onglet dédié Planning E3 ; vérifier les autorisations et valider explicitement. Ne pas versionner les secrets.

## Vérifications
Tests unitaires (`python -m pytest tests`) : répartition des CM, planning partiel, rotation, alternance, responsables. Compilation Python, sauvegarde/relecture/réinitialisation JSON et génération partielle testées. Interface Streamlit et connexion Google non testées dans l'environnement de création.
