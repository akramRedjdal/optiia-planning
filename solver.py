"""Solveur du planning E3 (programme linéaire en nombres entiers, scipy/HiGHS).

Vocabulaire :
- position : créneau qu'un groupe peut utiliser pour l'unité A. Un créneau A et son
  voisin apparié (rotation/alternance) comptent pour une seule position en rotation.
- paire : un créneau A et un créneau enchaîné d'une autre unité (même jour).
  * rotation   : chaque groupe fait A sur l'un des deux créneaux et l'autre unité sur
                 l'autre ; un intervenant peut ainsi enchaîner deux groupes.
  * alternance : sur certaines paires A prend les deux créneaux, sur autant d'autres
                 l'unité voisine les prend ; les autres paires restent inchangées.
"""
from collections import defaultdict
from pathlib import Path
import time as _time
import numpy as np
import pandas as pd
from scipy.optimize import milp, Bounds, LinearConstraint
from scipy.sparse import coo_matrix

ROOT = Path(__file__).parent
PROGRAM = ['COURS 1', 'TD1', 'COURS 2', 'TD2-1', 'TD2-2', 'TD3', 'COURS 3', 'TD4-1', 'TD4-2',
           'COURS 4', 'TD5-1', 'TD5-2', 'TP1', 'TD6-1', 'TD6-2']
CM = [0, 2, 6, 9]
TP = 12
PART2_START = 6  # COURS 3 ouvre la partie 2
GROUPS = {'E3ST/FD': [f'E3-{i}s-S2' for i in range(1, 6)] + ['E3-1t-S2', 'E3-2t-S2', 'E3-1d-S2'],
          'E3E': [f'E3-{i}e-S2' for i in range(1, 7)]}
RECRUIT = 'Renfort à recruter '
# Poids de l'objectif, par ordre de priorité (chaque poids dépasse le total possible du suivant) :
# couverture >> distanciel >> séances hors créneau A >> jours de présence des intervenants.
# PRIORITIES['creneaux_a'] inverse distanciel et créneaux A.
COVER_WEIGHT = 5 * 10**7
VISIT_WEIGHT = 1
PRIORITIES = {'distance': 'Moins de distanciel, puis le plus de créneaux A',
              'creneaux_a': 'Le plus de créneaux A, puis moins de distanciel'}


def weights(priority='distance'):
    """(poids d'une séance-groupe à distance, poids d'une séance-groupe hors créneau A)."""
    return (2 * 10**5, 700) if priority != 'creneaux_a' else (700, 2 * 10**5)
# Créneaux enchaînés le même jour (10h–12h puis 13h–15h : pause déjeuner entre les deux).
NEXT_SLOT = {8: 10, 10: 13, 13: 15, 15: 17}
# Modalité des cours magistraux (toujours sur un créneau, en direct). Un réglage `cm` vaut 'presentiel'
# (tous en présentiel), 'distance' (tous à distance possible) ou la liste des CM imposés en présentiel,
# par exemple ['COURS 1'] ; les autres peuvent alors être à distance.
CM_MODES = {'presentiel': 'CM en présentiel', 'distance': 'CM possibles à distance'}


def cm_in_person(cm, k):
    """Le CM d'indice k doit-il être en présentiel ?"""
    if isinstance(cm, str):
        return cm != 'distance'
    return PROGRAM[k] in set(cm)


def normalize_cm(cm):
    """Liste vide → 'distance', les 4 CM → 'presentiel', sinon liste triée dans l'ordre du programme."""
    if isinstance(cm, str):
        return cm
    chosen = [PROGRAM[k] for k in CM if PROGRAM[k] in set(cm)]
    return 'distance' if not chosen else 'presentiel' if len(chosen) == len(CM) else chosen


def cm_label(cm):
    cm = normalize_cm(cm)
    if isinstance(cm, str):
        return CM_MODES.get(cm, cm)
    names = ', '.join(c.replace('COURS ', 'cours ') for c in cm)
    return f'CM en présentiel : {names} ; autres à distance possible'
COLUMNS = ['Date', 'Début', 'Fin', 'Bloc', 'Séance', 'Type', 'Partie', 'Groupes', 'Intervenant',
           'Responsable', 'Modalité', 'Durée (h)', 'Créneau', 'Salle']


def session_type(k):
    return 'CM' if k in CM else 'TP' if k == TP else 'TD'


def expected(cm='presentiel'):
    """Indices des séances à placer sur des créneaux : tout le programme."""
    return list(range(len(PROGRAM)))


def n_cm(cm='presentiel'):
    return len(CM)


def part(k):
    return 1 if k < PART2_START else 2


def cm_owner(owners, block, session):
    """Enseignant d'un CM ; les anciennes sauvegardes donnent un enseignant par bloc."""
    assignment = owners.get(block)
    return assignment.get(PROGRAM[session]) if isinstance(assignment, dict) else assignment


def responsable(owners, block, k):
    """Responsable d'une séance : celui qui fait les CM de la partie (cours 1 ou cours 3)."""
    return cm_owner(owners, block, CM[0] if part(k) == 1 else CM[2])


def cm_hours(owners, name):
    return 2 * sum(cm_owner(owners, b, k) == name for b in GROUPS for k in CM)


def make_owners(mode, first='Akram', second='Igor', per_block=None):
    """mode 'partie' : first = cours 1–2, second = cours 3–4 dans les deux blocs.
    mode 'bloc' : per_block = {bloc: enseignant des 4 CM}."""
    if mode == 'bloc':
        per_block = per_block or {'E3ST/FD': first, 'E3E': second}
        return {b: {PROGRAM[k]: per_block[b] for k in CM} for b in GROUPS}
    return {b: {PROGRAM[k]: first if part(k) == 1 else second for k in CM} for b in GROUPS}


def slot_id(date, hour):
    return f'{date} {int(hour):02d}:00'


def slots():
    d = pd.read_csv(ROOT / 'creneaux.csv').sort_values(['date', 'heure']).reset_index(drop=True)
    d['id'] = [slot_id(a, h) for a, h in zip(d.date, d.heure)]
    d['unite'] = 'A'
    d['paire'] = ''
    d['regle'] = ''
    return d


def all_unit_slots():
    return pd.read_csv(ROOT / 'creneaux_toutes_unites.csv')


def neighbour_grid(letters, grid=None):
    """Créneaux des unités `letters` par bloc. E3ST/FD : positions communes aux deux grilles."""
    grid = all_unit_slots() if grid is None else grid
    g = grid[grid.unite.isin(list(letters)) & ~grid.controle]
    common = g[g.filiere == 'E3ST'].merge(g[g.filiere == 'E3FD'], on=['date', 'heure', 'unite', 'distance', 'controle'],
                                          suffixes=('', '_fd'))
    return {'E3ST/FD': common, 'E3E': g[g.filiere == 'E3E']}


def exchange_slots(base, letters='C', mode='rotation', lunch=True, grid=None):
    """Apparie chaque créneau A à un créneau enchaîné (avant ou après) d'une unité de `letters`.
    Renvoie les créneaux A annotés + les créneaux voisins, sans rien changer si mode == 'aucun'."""
    out = base.copy().reset_index(drop=True)
    for c in ('unite', 'paire', 'regle'):
        if c not in out:
            out[c] = 'A' if c == 'unite' else ''
    if mode not in ('rotation', 'alternance') or not letters:
        return out
    after = {k: v for k, v in NEXT_SLOT.items() if lunch or (k, v) != (10, 13)}
    before = {v: k for k, v in after.items()}
    neigh = neighbour_grid(letters, grid)
    new = []
    for block in GROUPS:
        a = out[(out.bloc == block) & ~out.controle.astype(bool) & (out.unite == 'A')].sort_values(['date', 'heure'])
        cells = {(r.date, int(r.heure)): r for r in neigh[block].itertuples()}
        occupied = set(zip(out[out.bloc == block].date, out[out.bloc == block].heure.astype(int)))
        used = set()
        for r in a.itertuples():
            for h in (after.get(int(r.heure)), before.get(int(r.heure))):
                c = cells.get((r.date, h))
                if c is None or (r.date, h) in used or (r.date, h) in occupied:
                    continue
                pid = f'{block} {r.date} {min(h, r.heure):02d}h+{max(h, r.heure):02d}h'
                out.loc[r.Index, ['paire', 'regle']] = [pid, mode]
                new.append(dict(bloc=block, date=r.date, heure=h, distance=bool(c.distance), controle=False,
                                id=slot_id(r.date, h), unite=c.unite, paire=pid, regle=mode))
                used.add((r.date, h))
                break
    if new:
        out = pd.concat([out, pd.DataFrame(new)], ignore_index=True)
    return out.sort_values(['date', 'heure', 'bloc']).reset_index(drop=True)


def prepare(available=None):
    """Normalise une table de créneaux : colonnes manquantes, contrôles exclus, tri."""
    d = slots() if available is None else available.copy()
    if 'id' not in d:
        d['id'] = [slot_id(a, h) for a, h in zip(d.date, d.heure)]
    for c, v in (('unite', 'A'), ('paire', ''), ('regle', '')):
        if c not in d:
            d[c] = v
    d[['unite', 'paire', 'regle']] = d[['unite', 'paire', 'regle']].fillna('').astype(str)
    d.loc[d.unite == '', 'unite'] = 'A'
    d['distance'] = d.distance.astype(bool)
    d['controle'] = d.controle.astype(bool)
    d['heure'] = d.heure.astype(int)
    return d[~d.controle].sort_values(['date', 'heure']).reset_index(drop=True)


def is_neighbour(r):
    return bool(r.paire) and r.unite != 'A'


def block_capacity(d, block, cm='presentiel'):
    """(positions par groupe, créneaux utilisables au plus par un même intervenant, CM non déduits)."""
    ss = d[d.bloc == block]
    neighbour = ss.paire.astype(bool) & (ss.unite != 'A')
    positions = int((~neighbour).sum())
    rotated = set(ss.loc[neighbour & (ss.regle == 'rotation'), 'paire'])
    # Un CM occupe tous les groupes : sur une paire en rotation, il bloque les deux créneaux. Les CM
    # imposés en présentiel prennent d'abord les positions présentielles hors rotation, les autres
    # n'importe quelle position hors rotation ; au-delà, chaque CM coûte deux créneaux.
    free = (~ss.paire.isin(rotated)) & ~neighbour
    single_pres = int((free & ~ss.distance).sum())
    single_all = int(free.sum())
    p = sum(cm_in_person(cm, k) for k in CM)
    f = len(CM) - p
    a = min(p, single_pres)
    b = min(f, single_all - a)
    cm_loss = a + 2 * (p - a) + b + 2 * (f - b)
    return positions, positions + len(rotated) - (cm_loss - n_cm(cm))


class Model:
    def __init__(self):
        self.cost = []
        self.rows = []
        self.lo = []
        self.hi = []

    def var(self, c=0):
        self.cost.append(c)
        return len(self.cost) - 1

    def con(self, t, lo=0, hi=0):
        self.rows.append(t)
        self.lo.append(lo)
        self.hi.append(hi)

    def solve(self, seconds):
        rr, cc, vv = [], [], []
        for i, row in enumerate(self.rows):
            for j, v in row.items():
                if v:
                    rr.append(i)
                    cc.append(j)
                    vv.append(v)
        a = coo_matrix((vv, (rr, cc)), shape=(len(self.rows), len(self.cost))).tocsc()
        return milp(np.array(self.cost, dtype=float), integrality=np.ones(len(self.cost)), bounds=Bounds(0, 1),
                    constraints=LinearConstraint(a, self.lo, self.hi),
                    options={'time_limit': max(1.0, seconds), 'mip_rel_gap': 0.0})


def _build(team, owners, mapping, blocked, d, complete, cm='presentiel', priority='distance'):
    """Construit le modèle. complete=True : toutes les séances, dans l'ordre exact.
    complete=False : séances facultatives (maximiser la couverture), ordre relatif respecté."""
    people = {t['nom']: t for t in team}
    blocked = set(map(tuple, blocked))
    w_dist, w_other = weights(priority)
    m = Model()
    records = {}
    seq = {}
    teacher_slot = defaultdict(list)
    group_pair = defaultdict(list)
    pair_slot = defaultdict(list)
    presence = defaultdict(list)
    for b, gg in GROUPS.items():
        ss = list(d[d.bloc == b].itertuples())
        L = len(ss)
        todo = expected(cm)
        for i, k in enumerate(todo):
            units = [' / '.join(gg)] if k in CM else gg
            for g in units:
                n = cm_owner(owners, b, k) if k in CM else mapping[g]
                members = g.split(' / ')
                vmap = {}
                for j, s in enumerate(ss):
                    if complete and (j < i or L - 1 - j < len(todo) - 1 - i):
                        continue
                    if (n, s.id) in blocked:
                        continue
                    if s.distance and ((k in CM and cm_in_person(cm, k)) or k == TP
                                       or not people.get(n, {}).get('distance', True)):
                        continue
                    # CM à distance autorisés : pas de pénalité, les créneaux présentiels vont aux TD.
                    penalty = w_dist * int(s.distance) * int(k not in CM) + w_other * int(s.unite != 'A')
                    cost = len(members) * (penalty - (0 if complete else COVER_WEIGHT))
                    v = m.var(cost)
                    vmap[j] = v
                    records[v] = (b, s, k, g, n)
                    teacher_slot[n, s.id].append(v)
                    if s.paire:
                        pair_slot[s.paire, s.unite == 'A'].append(v)
                        for x in members:
                            group_pair[x, s.paire].append(v)
                    if not s.distance:
                        presence[n, s.date].append(v)
                if complete and not vmap:
                    return None, f'Aucun créneau pour {n}, {g}, {PROGRAM[k]}.'
                if vmap:
                    m.con({v: 1 for v in vmap.values()}, 1 if complete else 0, 1)
                for x in members:
                    seq[x, k] = vmap
        for g in gg:
            if complete:
                for k, l in zip(todo, todo[1:]):
                    terms = {v: j for j, v in seq[g, l].items()}
                    terms.update({v: -j for j, v in seq[g, k].items()})
                    m.con(terms, 1, np.inf)
            else:
                for x, k in enumerate(todo):
                    for l in todo[x + 1:]:
                        a, z = seq[g, k], seq[g, l]
                        if a and z:
                            terms = {v: j + L for j, v in a.items()}
                            terms.update({v: L - j for j, v in z.items()})
                            m.con(terms, -np.inf, 2 * L - 1)
    for vs in teacher_slot.values():
        if len(vs) > 1:
            m.con({v: 1 for v in vs}, 0, 1)
    rule = dict(zip(d.paire, d.regle))
    for (g, p), vs in group_pair.items():
        if rule.get(p) == 'rotation' and len(vs) > 1:
            m.con({v: 1 for v in vs}, 0, 1)
    balance = defaultdict(dict)
    for p in sorted({p for p in d.paire if p and rule.get(p) == 'alternance'}):
        u, w = m.var(), m.var()  # u : A prend les deux créneaux ; w : l'unité voisine les prend
        m.con({u: 1, w: 1}, 0, 1)
        block = d.loc[d.paire == p, 'bloc'].iloc[0]
        balance[block][u] = 1
        balance[block][w] = -1
        own, other = pair_slot.get((p, True), []), pair_slot.get((p, False), [])
        if own:
            m.con({**{v: 1 for v in own}, w: len(own)}, -np.inf, len(own))
        if other:
            m.con({**{v: 1 for v in other}, u: -len(other)}, -np.inf, 0)
    for terms in balance.values():
        m.con(terms, 0, 0)
    for vs in presence.values():
        z = m.var(VISIT_WEIGHT)
        m.con({**{v: 1 for v in vs}, z: -len(vs)}, -np.inf, 0)
    return (m, records), None


def _rows(res, records, owners):
    rows = []
    for v, (b, s, k, g, n) in records.items():
        if res.x[v] > .5:
            rows.append({'Date': s.date, 'Début': f'{s.heure:02d}:00', 'Fin': f'{s.heure + 2:02d}:00', 'Bloc': b,
                         'Séance': PROGRAM[k], 'Type': session_type(k), 'Partie': part(k), 'Groupes': g,
                         'Intervenant': n, 'Responsable': responsable(owners, b, k),
                         'Modalité': 'Distance' if s.distance else 'Présentiel', 'Durée (h)': 2,
                         'Créneau': s.unite, 'Salle': ''})
    if not rows:
        return None
    return pd.DataFrame(rows, columns=COLUMNS).sort_values(['Date', 'Début', 'Bloc', 'Groupes']).reset_index(drop=True)


def metrics(df):
    """Indicateurs : heures-groupe à distance, jours de présence, enchaînements, créneaux voisins."""
    if df is None or df.empty:
        return dict(distance_h=0, venues=0, venues_max=0, enchainements=0, voisins=0)
    w = df.Groupes.str.split(' / ').str.len()
    pres = df[df.Modalité == 'Présentiel']
    days = pres.groupby(['Intervenant', 'Date']).size()
    per = days.groupby(level=0).size()
    vac = per[[n not in set(df.loc[df.Type == 'CM', 'Intervenant']) for n in per.index]]
    return dict(distance_h=int(2 * w[(df.Modalité == 'Distance') & (df.Type != 'CM')].sum()), venues=int(per.sum()),
                venues_max=int(vac.max()) if len(vac) else 0, enchainements=int((days >= 2).sum()),
                voisins=int((df['Créneau'] != 'A').sum()) if 'Créneau' in df else 0)


def complete_team(rows):
    """Chaque renfort fictif est une personne distincte à un groupe, jamais une confirmation."""
    team = [dict(r, groupes=int(r['groupes'])) for r in rows]
    missing = max(0, 15 - sum(t['groupes'] for t in team))
    used = {t['nom'] for t in team}
    for i in range(1, missing + 1):
        n = f'{RECRUIT}{i:02d}'
        while n in used:
            n += ' bis'
        used.add(n)
        team.append(dict(nom=n, statut='À recruter', groupes=1, distance=True))
    return team


def teacher_caps(team, owners, blocked=(), available=None, cm='presentiel'):
    """Borne supérieure du nombre de groupes par intervenant et par bloc (condition nécessaire)."""
    d = prepare(available)
    blocked = set(map(tuple, blocked))
    caps = {}
    for t in team:
        n = t['nom']
        for block in GROUPS:
            ss = d[d.bloc == block]
            positions, most = block_capacity(d, block, cm)
            usable = sum((n, r.id) not in blocked and (t['distance'] or not r.distance) for r in ss.itertuples())
            own_cm = sum(cm_owner(owners or {}, block, k) == n for k in CM)
            capacity = min(most - n_cm(cm), min(usable, most) - own_cm)
            caps[n, block] = max(0, capacity // 11)
    return caps


def allocation_candidates(team, b3=None, blocked=(), available=None, owners=None, shared=False, cm='presentiel'):
    """Énumère les répartitions groupes → intervenants compatibles avec les capacités par bloc.
    Les groupes d'un même bloc sont interchangeables dans ce modèle."""
    if sum(t['groupes'] for t in team) != 15:
        raise ValueError('Le total doit être de 15 groupes.')
    names = [t['nom'] for t in team]
    if len(set(names)) != len(names) or any(not n.strip() for n in names):
        raise ValueError('Noms vides ou en double.')
    positive = [t for t in team if t['groupes'] > 0]
    if b3 is not None and b3 not in [t['nom'] for t in positive]:
        raise ValueError('Référent B3 sans groupe disponible.')
    ordered = sorted(positive, key=lambda t: (-t['groupes'], not t['nom'].startswith(RECRUIT)))
    b3choices = [b3] if b3 else [t['nom'] for t in sorted(positive, key=lambda t: (
        0 if t['groupes'] >= 3 else 1 if t['nom'].startswith(RECRUIT) else 2, -t['groupes']))]
    blocks = list(GROUPS)
    caps = teacher_caps(ordered, owners, blocked, available, cm)
    for owner in b3choices:
        counts = [t['groupes'] - int(t['nom'] == owner) for t in ordered]

        def walk(i, left, assign):
            if i == len(ordered):
                if left == 0:
                    groups = {b: iter(gs) for b, gs in GROUPS.items()}
                    mapping = {}
                    for t, xy in zip(ordered, assign):
                        for block, k in zip(blocks, xy):
                            for _ in range(k):
                                mapping[next(groups[block])] = t['nom']
                    yield mapping, owner
                return
            n = ordered[i]['nom']
            k = counts[i]
            right = sum(counts[i:]) - left
            lo = max(0, k - caps[n, blocks[1]], k - right)
            hi = min(k, caps[n, blocks[0]], left)
            for x in sorted(range(lo, hi + 1), key=lambda x: (abs(2 * x - k), -x if left >= right else x)):
                yield from walk(i + 1, left - x, assign + [(x, k - x)])

        yield from walk(0, len(GROUPS[blocks[0]]), [])


def allocate(team, b3=None, shared=False, owners=None, available=None, cm='presentiel'):
    """Aperçu initial. S'il n'existe aucune répartition compatible, garde seulement les charges demandées."""
    candidate = next(allocation_candidates(team, b3, available=available, owners=owners, cm=cm), None)
    if candidate:
        return candidate
    positive = [t for t in team if t['groupes'] > 0]
    owner = b3 or max(positive, key=lambda t: t['groupes'])['nom']
    names = [t['nom'] for t in team for _ in range(t['groupes'] - int(t['nom'] == owner))]
    return dict(zip(sum(GROUPS.values(), []), names)), owner


def generate(team, owners, mapping, blocked=(), available=None, seconds=20, shared=False, cm='presentiel',
             priority='distance'):
    d = prepare(available)
    for b, gg in GROUPS.items():
        positions, most = block_capacity(d, b, cm)
        if positions < len(expected(cm)):
            return None, f'{b} : moins de {len(expected(cm))} créneaux.'
        for n in set(mapping[g] for g in gg):
            k = sum(mapping[g] == n for g in gg)
            if k * 11 > most - n_cm(cm):
                return None, (f'{n} : {k} groupes dans {b} nécessitent {k * 11} créneaux TD/TP, mais seulement '
                              f'{most - n_cm(cm)} hors CM. Modifier la répartition ou les créneaux.')
    built, err = _build(team, owners, mapping, blocked, d, complete=True, cm=cm, priority=priority)
    if err:
        return None, err
    m, records = built
    res = m.solve(seconds)
    if res.x is None:
        return None, ('Pas de solution pour cette répartition et ces contraintes.' if res.status == 2
                      else 'Aucune solution trouvée dans le temps imparti ; impossibilité non démontrée.')
    df = _rows(res, records, owners)
    errors = validate(df, team, owners, mapping, blocked, available, cm)
    if errors:
        return None, 'Validation : ' + '; '.join(errors)
    return df, ('Optimum démontré pour cette répartition.' if res.status == 0
                else 'Planning réalisable vérifié ; optimalité non démontrée.')


def validate(df, team, owners, mapping, blocked=(), available=None, cm='presentiel'):
    d = prepare(available)
    allowed = {(r.bloc, r.date, f'{r.heure:02d}:00'): r for r in d.itertuples()}
    people = {t['nom']: t for t in team}
    seen = set()
    bygroup = defaultdict(list)
    issues = []
    blocked = set(map(tuple, blocked))
    pair_use = defaultdict(list)
    for r in df.to_dict('records'):
        b, g, n, k = r['Bloc'], r['Groupes'], r['Intervenant'], r['Séance']
        when = r['Date'] + ' ' + r['Début']
        dist = r['Modalité'] == 'Distance'
        slot = allowed.get((b, r['Date'], r['Début']))
        if slot is None or slot.distance != dist:
            issues.append('Créneau interdit')
        if (n, when) in seen or (n, when) in blocked:
            issues.append('Conflit enseignant')
        seen.add((n, when))
        if n not in people or (dist and not people[n]['distance']):
            issues.append('Modalité interdite')
        if k not in PROGRAM:
            issues.append('Séance inconnue')
            continue
        i = PROGRAM.index(k)
        typ = session_type(i)
        if r['Type'] != typ or r['Durée (h)'] != 2:
            issues.append('Type ou durée incorrecte')
        if (typ == 'TP' or (typ == 'CM' and cm_in_person(cm, i))) and dist:
            issues.append('CM/TP à distance')
        if typ == 'CM' and (cm_owner(owners, b, i) != n or g.split(' / ') != GROUPS[b]):
            issues.append('CM incorrect')
        if typ != 'CM' and any(mapping.get(x) != n for x in g.split(' / ')):
            issues.append('Référent incorrect')
        if typ != 'CM' and ' / ' in g:
            issues.append('TD/TP mutualisé interdit')
        for gg in g.split(' / '):
            if gg not in GROUPS[b]:
                issues.append('Groupe hors bloc')
            bygroup[gg].append((when, k))
            if slot is not None and slot.paire:
                pair_use[slot.paire].append((gg, slot.unite == 'A'))
    rule = dict(zip(d.paire, d.regle))
    for p, uses in pair_use.items():
        if rule.get(p) == 'rotation' and len({x for x, _ in uses}) != len(uses):
            issues.append('Rotation : deux séances A pour un même groupe sur une paire')
    for block in GROUPS:
        pairs = [p for p in set(d.loc[(d.bloc == block) & (d.regle == 'alternance'), 'paire']) if p]
        taken = sum(any(not own for _, own in pair_use.get(p, [])) for p in pairs)
        given = sum(not any(own for _, own in pair_use.get(p, [])) for p in pairs)
        if taken > given:
            issues.append(f'Alternance déséquilibrée ({block})')
    names = [PROGRAM[k] for k in expected(cm)]
    for gg in mapping:
        q = sorted(bygroup[gg])
        if [k for _, k in q] != names or len(set(w for w, _ in q)) != len(names):
            issues.append('Couverture/ordre : ' + gg)
    return sorted(set(issues))


def search_planning(team, owners, b3=None, blocked=(), available=None, seconds=30, shared=False, cm='presentiel',
                    progress=None, priority='distance'):
    """progress(fraction, texte) : appelé après chaque répartition testée."""
    start = _time.monotonic()
    best = best_mapping = best_b3 = None
    best_cost = (float('inf'),) * 3
    tested = 0
    all_proven = True
    d = prepare(available)
    lower = sum(len(gs) * max(0, len(expected(cm)) - n_cm(cm) - int((~d[d.bloc == b].distance).sum()))
                for b, gs in GROUPS.items())
    seen = set()
    for mapping, owner in allocation_candidates(team, b3, blocked, available, owners, cm=cm):
        if _time.monotonic() - start >= seconds:
            all_proven = False
            break
        # Évite les essais équivalents entre renforts fictifs interchangeables.
        signature = tuple(sorted((n, b, sum(mapping[g] == n for g in gs)) for b, gs in GROUPS.items()
                                 for n in set(mapping.values())
                                 if not n.startswith(RECRUIT) or any(cm_owner(owners, bl, k) == n for bl in GROUPS for k in CM)
                                 or any(nn == n for nn, _ in blocked)))
        if signature in seen:
            continue
        seen.add(signature)
        remaining = seconds - (_time.monotonic() - start)
        if remaining <= 0:
            all_proven = False
            break
        tested += 1
        if progress:
            progress(min(1.0, (_time.monotonic() - start) / seconds),
                     f'{tested} répartition(s) testée(s)' + (' — un planning trouvé' if best is not None else ''))
        df, msg = generate(team, owners, mapping, blocked, available, seconds=min(remaining, 10), cm=cm,
                           priority=priority)
        if df is None:
            if 'temps imparti' in msg or msg.startswith('Validation :'):
                all_proven = False
            continue
        mt = metrics(df)
        other = int((df['Créneau'] != 'A').sum())
        cost = ((mt['distance_h'] // 2, other) if priority != 'creneaux_a' else (other, mt['distance_h'] // 2)) + (mt['venues'],)
        if cost < best_cost:
            best, best_mapping, best_b3, best_cost = df, mapping, owner, cost
        if 'démontré pour' not in msg:
            all_proven = False
        if priority != 'creneaux_a' and cost[0] == lower and 'démontré pour' in msg:
            return best, best_mapping, best_b3, (f'Planning vérifié : minimum de distanciel démontré ; créneaux A puis '
                                                 f'jours de présence optimisés pour cette répartition '
                                                 f'({tested} affectation(s) testée(s)).')
    if best is not None:
        return best, best_mapping, best_b3, (f'Planning vérifié ({tested} affectation(s) testée(s)). '
                                             + ('Optimum démontré.' if all_proven else 'Optimalité globale non démontrée.'))
    if tested == 0 and all_proven:
        return None, None, None, ('Aucune répartition compatible avec les capacités des blocs et les disponibilités. '
                                  'Avec les seuls créneaux A, un intervenant ne peut suivre qu’un groupe par bloc. '
                                  'Envisager une rotation avec une unité voisine, des créneaux supplémentaires ou un recrutement.')
    return None, None, None, (('Aucune affectation réalisable sous les contraintes retenues.' if all_proven
                               else 'Aucun planning trouvé dans le temps imparti ; impossibilité non démontrée.')
                              + f' ({tested} affectation(s) testée(s)).')


def partial_planning(team, owners, b3=None, blocked=(), available=None, seconds=20, cm='presentiel',
                     priority='distance'):
    """Affectation de référence équilibrée ; maximise les séances couvertes, puis le présentiel."""
    d = prepare(available)
    positive = sorted([t for t in team if t['groupes'] > 0], key=lambda t: -t['groupes'])
    owner = b3 or positive[0]['nom']
    remaining = {b: list(gs) for b, gs in GROUPS.items()}
    mapping = {}
    for t in positive:
        n = t['nom']
        used = defaultdict(int)
        for _ in range(t['groupes'] - int(n == owner)):
            b = max((b for b in remaining if remaining[b]), key=lambda b: (-used[b], len(remaining[b])))
            mapping[remaining[b].pop(0)] = n
            used[b] += 1
    built, _ = _build(team, owners, mapping, blocked, d, complete=False, cm=cm, priority=priority)
    m, records = built
    if not records:
        return None, mapping, owner, 'Aucun créneau utilisable.'
    res = m.solve(seconds)
    if res.x is None:
        return None, mapping, owner, 'Aucun planning partiel trouvé dans le temps imparti.'
    df = _rows(res, records, owners)
    if df is None:
        return None, mapping, owner, 'Aucune séance affectée.'
    # Le validateur complet vérifie les mêmes contraintes ; seule la couverture incomplète est permise.
    errors = [e for e in validate(df, team, owners, mapping, blocked, available, cm) if not e.startswith('Couverture/ordre : ')]
    for g in mapping:
        q = df[df.Groupes.str.split(' / ').apply(lambda gs: g in gs)]
        ix = [PROGRAM.index(k) for k in q.Séance]
        if ix != sorted(set(ix)) or q.duplicated(['Date', 'Début']).any():
            errors.append('Ordre/conflit groupe : ' + g)
    if errors:
        return None, mapping, owner, 'Validation : ' + '; '.join(errors)
    return df, mapping, owner, ('Proposition partielle sur une affectation équilibrée. Les séances manquantes restent '
                                'à négocier ; optimalité globale non démontrée.')



def precheck(team, owners, b3=None, blocked=(), available=None, cm='presentiel'):
    """Contrôle instantané : groupes demandés / groupes possibles par personne (bornes des créneaux).
    État : ok, b3 (possible seulement en prenant le B3, une seule personne), ko."""
    caps = teacher_caps(team, owners, blocked, available, cm)
    rows = []
    for t in team:
        if t['groupes'] <= 0:
            continue
        per = {b: caps[t['nom'], b] for b in GROUPS}
        e3 = sum(per.values())
        detail = ', '.join(f'{v} en {b}' for b, v in per.items())
        if t['groupes'] <= e3:
            state, msg = 'ok', f'Au plus {detail}.'
        elif t['groupes'] == e3 + 1 and (b3 in (None, t['nom'])):
            state, msg = 'b3', f'Au plus {detail} : le groupe en plus doit être le B3.'
        else:
            state, msg = 'ko', (f'Au plus {detail}' + (' + B3' if b3 in (None, t['nom']) else '') +
                                '. Réduire la charge ou essayer un échange de créneaux.')
        rows.append({'Intervenant': t['nom'], 'Demandé': t['groupes'], 'Possible en E3': e3, 'état': state,
                     'Explication': msg})
    out = pd.DataFrame(rows)
    if len(out) and (out['état'] == 'b3').sum() > 1:
        out.loc[out['état'] == 'b3', 'état'] = 'ko'
        out.loc[out['état'] == 'ko', 'Explication'] += ' (un seul B3 pour plusieurs personnes)'
    return out
