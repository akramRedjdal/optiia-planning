"""Équipe par défaut (2026–2027) : équipe de l'année précédente, plus Andrea Persici en dépannage.

groupes : charge prévue (B3 compris pour un coordinateur) ; max : nombre de groupes accepté
(None = pas de limite déclarée). Dépannage : un groupe au plus, éventuellement moins.
"""
TEAM = [
    ('Akram', 'Coordination', 2, None),
    ('Igor', 'Coordination', 2, None),
    ('Giovanni Chierchia', 'Confirmé', 1, 4),
    ('Selsabil-Belkis Bakhouche', 'Confirmé', 2, None),
    ('Amani', 'Confirmé', 2, None),
    ('Khaoula', 'Confirmé', 2, None),
    ('Secil Ercan', 'Statut à vérifier', 2, None),
    ('Andrea Persici', 'Dépannage', 1, 1),
]


def default_team():
    return [dict(nom=n, statut=s, groupes=g, max=m, distance=True) for n, s, g, m in TEAM]
