"""Équipe par défaut (liste d'intervenants transmise pour 2026–2027).

groupes : charge prévue (B3 compris pour un coordinateur) ; max : nombre de groupes accepté.
Dépannage : peut prendre un groupe au plus, éventuellement moins.
"""
TEAM = [
    ('Akram', 'Coordination', 3, 3),
    ('Igor', 'Coordination', 2, 3),
    ('Giovanni Chierchia', 'Volontaire', 2, 4),
    ('Secil Ercan', 'Dépannage', 1, 1),
    ('Andrea Persici', 'Dépannage', 1, 1),
    ('Benjamin Perret', 'Dépannage', 1, 1),
    ('Clément Possoz', 'Dépannage', 1, 1),
    ('Clément Chenevière', 'Dépannage', 1, 1),
    # Absents de la liste transmise : à confirmer avant de leur attribuer des groupes.
    ('Selsabil-Belkis Bakhouche', 'Statut à vérifier', 0, 0),
    ('Amani', 'Statut à vérifier', 0, 0),
    ('Khaoula', 'Statut à vérifier', 0, 0),
]


def default_team():
    return [dict(nom=n, statut=s, groupes=g, max=m, distance=True) for n, s, g, m in TEAM]
