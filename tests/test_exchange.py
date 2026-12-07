import unittest
from collections import Counter
from solver import (GROUPS, PROGRAM, CM, exchange_slots, generate, make_owners, prepare, responsable, slots,
                    validate)


def one_group_per_block_team():
    """Chaque intervenant suit un groupe dans chaque bloc (configuration réalisable sur les seuls A)."""
    st, e = GROUPS['E3ST/FD'], GROUPS['E3E']
    mapping, team = {}, [dict(nom='Akram', groupes=0, distance=True), dict(nom='Igor', groupes=0, distance=True)]
    for i in range(len(st)):
        n = f'P{i}'
        mapping[st[i]] = n
        if i < len(e):
            mapping[e[i]] = n
        team.append(dict(nom=n, groupes=2 if i < len(e) else 1, distance=True))
    return team, mapping


class ExchangeTests(unittest.TestCase):
    def setUp(self):
        self.team, self.mapping = one_group_per_block_team()
        self.owners = make_owners('partie', 'Akram', 'Igor')

    def test_pairs_are_same_day_neighbours(self):
        d = prepare(exchange_slots(slots(), 'C', 'rotation'))
        for p, q in d[d.paire != ''].groupby('paire'):
            self.assertEqual(len(q), 2)
            self.assertEqual(q.date.nunique(), 1)
            self.assertEqual(sorted(q.unite), ['A', 'C'])

    def test_rotation_plan_is_valid(self):
        av = exchange_slots(slots(), 'C', 'rotation')
        df, msg = generate(self.team, self.owners, self.mapping, available=av, seconds=20)
        self.assertIsNotNone(df, msg)
        self.assertEqual(validate(df, self.team, self.owners, self.mapping, available=av), [])
        d = prepare(av)
        pair = {(r.bloc, r.date, f'{r.heure:02d}:00'): r.paire for r in d.itertuples() if r.paire}
        uses = Counter((g, pair[b, dt, h]) for b, dt, h, gs in zip(df.Bloc, df.Date, df['Début'], df.Groupes)
                       if (b, dt, h) in pair for g in gs.split(' / '))
        self.assertTrue(all(v == 1 for v in uses.values()))
        # Créneaux A maximisés : ici un créneau C n'apporte rien, aucun ne doit être pris.
        self.assertTrue((df['Créneau'] == 'A').all())
        # Un groupe ne fait jamais A sur les deux créneaux d'une paire : le validateur le détecte.
        bad = df.copy()
        row = next(r for r in bad.itertuples() if r.Type == 'TD' and (r.Bloc, r.Date, r.Début) in pair)
        p = pair[row.Bloc, row.Date, row.Début]
        other = d[(d.paire == p) & (d.unite != 'A')].iloc[0]
        twin = bad[(bad.Groupes == row.Groupes) & (bad.index != row.Index) & (bad.Type == 'TD')].index[0]
        bad.loc[twin, ['Date', 'Début']] = [other.date, f'{other.heure:02d}:00']
        self.assertIn('Rotation : deux séances A pour un même groupe sur une paire',
                      validate(bad, self.team, self.owners, self.mapping, available=av))

    def test_alternance_is_balanced(self):
        av = exchange_slots(slots(), 'C', 'alternance')
        df, msg = generate(self.team, self.owners, self.mapping, available=av, seconds=20)
        self.assertIsNotNone(df, msg)
        self.assertEqual(validate(df, self.team, self.owners, self.mapping, available=av), [])

    def test_remote_cm_valid_and_tp_presential(self):
        av = exchange_slots(slots(), 'C', 'rotation')
        df, msg = generate(self.team, self.owners, self.mapping, available=av, seconds=30, cm='distance')
        self.assertIsNotNone(df, msg)
        self.assertEqual(validate(df, self.team, self.owners, self.mapping, available=av, cm='distance'), [])
        self.assertFalse(((df.Type == 'TP') & (df.Modalité == 'Distance')).any())
        # Un CM à distance reste interdit en mode présentiel.
        if ((df.Type == 'CM') & (df.Modalité == 'Distance')).any():
            self.assertIn('CM/TP à distance', validate(df, self.team, self.owners, self.mapping, available=av))

    def test_chosen_cm_in_person(self):
        df, msg = generate(self.team, self.owners, self.mapping, seconds=30, cm=['COURS 1'])
        self.assertIsNotNone(df, msg)
        self.assertEqual(validate(df, self.team, self.owners, self.mapping, cm=['COURS 1']), [])
        self.assertTrue((df.loc[df.Séance == 'COURS 1', 'Modalité'] == 'Présentiel').all())
        # Un cours imposé en présentiel placé à distance est refusé par le validateur.
        remote = df[(df.Type == 'CM') & (df.Modalité == 'Distance')]
        if len(remote):
            bad = df.copy()
            bad.loc[remote.index, 'Séance'] = 'COURS 1'
            self.assertIn('CM/TP à distance', validate(bad, self.team, self.owners, self.mapping, cm=['COURS 1']))

    def test_responsable_by_part_and_block(self):
        part = make_owners('partie', 'Akram', 'Igor')
        self.assertEqual(responsable(part, 'E3E', PROGRAM.index('TD3')), 'Akram')
        self.assertEqual(responsable(part, 'E3E', PROGRAM.index('TP1')), 'Igor')
        bloc = make_owners('bloc', per_block={'E3ST/FD': 'Igor', 'E3E': 'Akram'})
        self.assertEqual({responsable(bloc, 'E3ST/FD', k) for k in range(len(PROGRAM))}, {'Igor'})
        self.assertEqual({bloc['E3E'][PROGRAM[k]] for k in CM}, {'Akram'})


if __name__ == '__main__':
    unittest.main()
