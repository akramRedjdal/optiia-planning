"""Étude comparative de scénarios : créneaux échangés × hypothèse de charge des intervenants.

Pour chaque combinaison, on part des charges souhaitées, on les ramène aux capacités
physiques (créneaux), puis on réduit si aucun planning complet n'est trouvé. Les groupes
restants vont à des renforts à recruter. Résultat : planning vérifié + indicateurs.
"""
import json
from pathlib import Path
import pandas as pd
from solver import (CM_MODES, GROUPS, RECRUIT, complete_team, exchange_slots, metrics, search_planning, slots,
                    teacher_caps)

PATH = Path(__file__).resolve().parent / '.local' / 'etude.json'

SCENARIOS = [
    dict(code='S1', titre='Créneaux A seuls', lettres='', mode='aucun',
         idee='Référence : aucune autre unité n’est sollicitée.'),
    dict(code='S2', titre='Rotation A/C', lettres='C', mode='rotation',
         idee='Sur un créneau A et un créneau C qui se suivent, une partie des groupes fait A puis C, '
              'l’autre C puis A. Chaque groupe garde ses heures ; un intervenant peut enchaîner deux groupes.'),
    dict(code='S3', titre='Alternance A/C', lettres='C', mode='alternance',
         idee='Une fois A prend les deux créneaux (4 h d’affilée pour un groupe), une autre fois C les prend. '
              'Autant de créneaux donnés que reçus.'),
    dict(code='S4', titre='Rotation A/C et A/D', lettres='CD', mode='rotation',
         idee='Comme S2, avec en plus les créneaux D enchaînés à un créneau A.'),
    dict(code='S5', titre='Rotation avec B, C et D', lettres='BCD', mode='rotation',
         idee='Rotation avec toute unité voisine. Seul cas où un intervenant peut suivre deux groupes '
              'dans un même bloc ; demande l’accord de trois unités.'),
]
VARIANTES = [
    dict(code='V1', titre='Intervenants à 1 groupe', charge=1),
    dict(code='V2', titre='Intervenants jusqu’à 2 groupes', charge=2),
    dict(code='V3', titre='Intervenants jusqu’à 4 groupes', charge=4),
]
FIXED = {'Volontaire : 1 groupe': 1}
NO_LIMIT = 15


def declared_max(p):
    """Nombre de groupes accepté ; non renseigné = pas de limite déclarée."""
    try:
        return int(p.get('max'))
    except (TypeError, ValueError):
        return NO_LIMIT


def available_for(sc, base=None, lunch=True):
    return exchange_slots(slots() if base is None else base, sc['lettres'], sc['mode'], lunch)


def desired_loads(people, charge, coord=3):
    """Charges souhaitées : coordination 3 groupes (B3 compris), autres `charge`, toujours dans la limite
    déclarée (colonne max). Les personnes à 0 groupe accepté sont écartées."""
    rows = []
    for p in people:
        if p['statut'] == 'À recruter':
            continue
        g = coord if p['statut'] == 'Coordination' else FIXED.get(p['statut'], charge)
        g = min(g, declared_max(p))
        if g > 0:
            rows.append(dict(p, groupes=g))
    return rows


def clamp(rows, owners, available, cm='presentiel'):
    """Ramène chaque charge à la capacité physique (un B3 au plus en plus), total ≤ 15."""
    caps = teacher_caps(rows, owners, available=available, cm=cm)
    b3_used = False
    out = []
    for r in rows:
        cap = sum(caps[r['nom'], b] for b in GROUPS)
        extra = 0
        if not b3_used and r['groupes'] > cap:
            extra, b3_used = 1, True
        out.append(dict(r, groupes=min(r['groupes'], cap + extra)))
    total = sum(r['groupes'] for r in out)
    for r in reversed(out):
        cut = min(r['groupes'], max(0, total - 15))
        r['groupes'] -= cut
        total -= cut
    return out


def run_one(people, owners, sc, var, seconds=45, lunch=True, tries=6, cm='presentiel'):
    """cm : clé de STUDY_CM."""
    key, cm = cm, STUDY_CM[cm]
    available = available_for(sc, lunch=lunch)
    rows = clamp(desired_loads(people, var['charge']), owners, available, cm)
    msg = ''
    for _ in range(tries):
        team = complete_team(rows)
        df, mapping, b3, msg = search_planning(team, owners, None, (), available, seconds=seconds, cm=cm)
        if df is not None:
            mt = metrics(df)
            loads = {t['nom']: t['groupes'] for t in team if t['groupes'] > 0}
            return dict(code=code(sc, var, key), scenario=sc['code'], variante=var['code'], cm=key,
                        titre=title(sc, var, key), faisable=True,
                        recrues=sum(n.startswith(RECRUIT) for n in loads), intervenants_td=len(loads),
                        charges=loads, b3=b3, mapping=mapping, message=msg, **mt,
                        team=[{k: t.get(k) for k in ('nom', 'statut', 'groupes', 'max', 'distance')} for t in team],
                        planning=df.to_dict('records'))
        # Réduire la charge la plus lourde (vacataires d'abord) et réessayer.
        cand = [r for r in rows if r['groupes'] > 1]
        if not cand:
            break
        r = max(cand, key=lambda r: (r['groupes'], r['statut'] != 'Coordination'))
        r['groupes'] -= 1
    return dict(code=code(sc, var, key), scenario=sc['code'], variante=var['code'], cm=key,
                titre=title(sc, var, key), faisable=False, message=msg)


# Modalités des CM comparées : clé → réglage du solveur.
STUDY_CM = {'presentiel': 'presentiel', 'cours1': ['COURS 1'], 'distance': 'distance'}
CM_SHORT = {'presentiel': 'P', 'cours1': '1', 'distance': 'D'}
CM_LABEL = {'presentiel': 'CM en présentiel', 'cours1': 'Cours 1 en présentiel, autres à distance possible',
            'distance': 'CM à distance possibles'}
CM_SHORT_LABEL = {'presentiel': 'présentiel', 'cours1': 'cours 1 en présentiel', 'distance': 'à distance possible'}


def code(sc, var, cm):
    return f"{sc['code']}-{CM_SHORT[cm]}-{var['code']}"


def title(sc, var, cm):
    return f"{sc['titre']} · {CM_LABEL[cm]} · {var['titre']}"


def combos(owners, people, cms=('presentiel', 'cours1', 'distance'), scenarios=None, variantes=None, lunch=True):
    """Combinaisons à calculer ; une variante qui ne change aucune charge après bornage est omise."""
    out = []
    for cm in cms:
        for sc in (scenarios or SCENARIOS):
            av = available_for(sc, lunch=lunch)
            seen = []
            for var in (variantes or VARIANTES):
                loads = [r['groupes'] for r in clamp(desired_loads(people, var['charge']), owners, av, STUDY_CM[cm])]
                if loads in seen:
                    continue
                seen.append(loads)
                out.append((sc, var, cm))
    return out


def run_study(people, owners, seconds=45, lunch=True, progress=None, scenarios=None, variantes=None,
              cms=('presentiel', 'cours1', 'distance')):
    results = []
    todo = combos(owners, people, cms, scenarios, variantes, lunch)
    for i, (sc, var, cm) in enumerate(todo):
        if progress:
            progress(i / len(todo), title(sc, var, cm))
        results.append(run_one(people, owners, sc, var, seconds, lunch, cm=cm))
    return results


def summary(results):
    rows = []
    for r in results:
        if not r['faisable']:
            rows.append({'Scénario': r['code'], 'Description': r['titre'], 'Planning complet': 'Non'})
            continue
        named = {n: g for n, g in r['charges'].items() if not n.startswith(RECRUIT)}
        rows.append({'Scénario': r['code'], 'Description': r['titre'], 'Planning complet': 'Oui',
                     'Intervenants TD/TP': r['intervenants_td'], 'À recruter': r['recrues'],
                     'Heures-groupe TD/TP à distance': r['distance_h'], 'Jours de présence (total)': r['venues'],
                     'Jours de présence max. (vacataire)': r['venues_max'],
                     'Jours avec 2 séances enchaînées': r['enchainements'],
                     'Séances hors créneau A': hors_a(r),
                     'Charges (groupes)': ', '.join(f'{n} {g}' for n, g in named.items())})
    return pd.DataFrame(rows)


def save(results, meta):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PATH.write_text(json.dumps(dict(meta=meta, results=results), ensure_ascii=False, indent=1), encoding='utf-8')


def load():
    if not PATH.exists():
        return None
    return json.loads(PATH.read_text(encoding='utf-8'))


def intervenant_recap(df, owners, status=None):
    """Récapitulatif par intervenant : groupes, heures, jours de présence, dates."""
    from solver import cm_hours
    status = status or {}
    rows = []
    for n, q in df.groupby('Intervenant'):
        pres = q[q.Modalité == 'Présentiel']
        days = pres.groupby('Date').size()
        gs = sorted({x for g in q.loc[q.Type != 'CM', 'Groupes'] for x in g.split(' / ')})
        slot = q['Créneau'] if 'Créneau' in q else pd.Series('A', index=q.index)
        dates = '; '.join(f"{r.Date[8:10]}/{r.Date[5:7]} {r.Début[:2]}h {r.Séance}"
                          f"{'' if r.Type == 'CM' else ' ' + r.Groupes} ({'dist.' if r.Modalité == 'Distance' else 'prés.'}"
                          f"{'' if c == 'A' else ', créneau ' + c})"
                          for r, c in zip(q.itertuples(), slot))
        resp = set(q.loc[q.Type != 'CM', 'Responsable']) - {n} if 'Responsable' in q else set()
        rows.append({'Intervenant': n, 'Statut': status.get(n, ''), 'Groupes TD/TP': ', '.join(gs),
                     'Nb groupes': len(gs), 'Séances': len(q),
                     'Heures': 2 * int((q.Type != 'CM').sum()) + cm_hours(owners, n), 'dont CM (h)': cm_hours(owners, n),
                     'Jours en présentiel': len(days), 'Jours avec 2 séances': int((days >= 2).sum()),
                     'Séances à distance': int((q.Modalité == 'Distance').sum()),
                     'Séances sur créneau A': int((slot == 'A').sum()),
                     'Séances sur autre créneau': ', '.join(f'{n} en {c}' for c, n in slot[slot != 'A'].value_counts().items()),
                     'Encadré par': ', '.join(sorted(resp)), 'Dates': dates})
    return pd.DataFrame(rows)


def excel_export(results, owners):
    """Classeur : synthèse + un onglet planning et un onglet récapitulatif par scénario calculé."""
    import io
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine='openpyxl') as xl:
        synthesis(results).to_excel(xl, sheet_name='Synthèse', index=False)
        summary(results).to_excel(xl, sheet_name='Détail', index=False)
        for r in results:
            if not r['faisable']:
                continue
            df = pd.DataFrame(r['planning'])
            status = {t['nom']: t['statut'] for t in r.get('team', [])}
            df.to_excel(xl, sheet_name=r['code'][:31], index=False)
            intervenant_recap(df, owners, status).to_excel(xl, sheet_name=(r['code'] + ' recap')[:31], index=False)
            sc = next((x for x in SCENARIOS if x['code'] == r['scenario']), None)
            if sc:
                slot_usage(df, available_for(sc)).to_excel(xl, sheet_name=(r['code'] + ' créneaux')[:31], index=False)
    return buf.getvalue()


def slot_usage(df, available, excluded=()):
    """Bilan des créneaux : chaque créneau A (utilisé, partagé, cédé, non utilisé, retiré) et chaque créneau
    d'une autre unité réellement utilisé, avec le résultat de l'échange sur chaque paire."""
    from collections import defaultdict
    from solver import GROUPS, prepare
    d = prepare(available)
    use = defaultdict(set)
    for r in df.itertuples():
        for g in r.Groupes.split(' / '):
            use[r.Bloc, r.Date, r.Début].add(g)
    n_of = {r.Index: len(use.get((r.bloc, r.date, f'{r.heure:02d}:00'), ())) for r in d.itertuples()}
    d['n'] = pd.Series(n_of)
    pair_note = {}
    for p, q in d[d.paire != ''].groupby('paire'):
        a, x = q[q.unite == 'A'], q[q.unite != 'A']
        if a.empty or x.empty:
            continue
        a, x = a.iloc[0], x.iloc[0]
        total = len(GROUPS[a.bloc])
        if x.n == 0 and a.n > 0:
            note = 'Inchangé : A sur son créneau, ' + x.unite + ' sur le sien'
        elif x.n == 0:
            note = f'{x.unite} prend les deux créneaux' if a.regle == 'alternance' else 'Aucun groupe en A sur la paire'
        elif a.regle == 'alternance':
            note = f'A prend les deux créneaux ({x.unite} n’a pas cours)'
        else:
            note = (f'Rotation : {a.n} groupe(s) font A à {a.heure}h (créneau A), {x.n} groupe(s) font A à '
                    f'{x.heure}h (créneau {x.unite}) ; chacun a l’unité {x.unite} sur l’autre créneau')
        pair_note[p] = note
    rows = []
    for r in d.itertuples():
        total = len(GROUPS[r.bloc])
        if r.unite != 'A' and r.n == 0:
            continue
        if r.unite == 'A':
            if r.n == 0:
                status = 'Cédé à ' + d[(d.paire == r.paire) & (d.unite != 'A')].unite.iloc[0] \
                    if r.paire and r.regle == 'alternance' else 'Non utilisé'
            else:
                status = 'Utilisé' if r.n >= total else f'Utilisé par {r.n} groupe(s) sur {total}'
        else:
            status = f'Pris à l’unité {r.unite}' + ('' if r.n >= total else f' par {r.n} groupe(s) sur {total}')
        rows.append({'Bloc': r.bloc, 'Date': r.date, 'Heure': f'{r.heure:02d}h', 'Créneau': r.unite,
                     'Modalité': 'Distance' if r.distance else 'Présentiel', 'Groupes en A': r.n, 'Statut': status,
                     'Échange sur la paire': pair_note.get(r.paire, '')})
    for k in excluded:
        b, when = k.split(' | ')
        rows.append({'Bloc': b, 'Date': when[:10], 'Heure': when[11:13] + 'h', 'Créneau': 'A', 'Modalité': '',
                     'Groupes en A': 0, 'Statut': 'Retiré du calcul', 'Échange sur la paire': ''})
    out = pd.DataFrame(rows)
    return out.sort_values(['Date', 'Heure', 'Bloc']).reset_index(drop=True) if len(out) else out


def slot_counts(usage):
    """Résumé : par bloc, créneaux A utilisés / non utilisés / cédés, et créneaux pris aux autres unités."""
    if usage is None or usage.empty:
        return ''
    parts = []
    for b, q in usage.groupby('Bloc', sort=False):
        a = q[q.Créneau == 'A']
        used = int(a.Statut.str.startswith('Utilisé').sum())
        bits = [f'A utilisés {used}', f'A non utilisés {int((a.Statut == "Non utilisé").sum())}']
        ced = int(a.Statut.str.startswith('Cédé').sum())
        if ced:
            bits.append(f'A cédés {ced}')
        ret = int((a.Statut == 'Retiré du calcul').sum())
        if ret:
            bits.append(f'A retirés {ret}')
        for c, n in q[q.Créneau != 'A'].Créneau.value_counts().items():
            bits.append(f'{c} pris {n}')
        parts.append(f"{b} : " + ', '.join(bits))
    return ' · '.join(parts)


def hors_a(r):
    p = r.get('planning') or []
    return sum(x.get('Créneau', 'A') != 'A' for x in p)


VAR_SHORT = {'V1': '1', 'V2': 'jusqu’à 2', 'V3': 'jusqu’à 4'}


def synthesis(results):
    """Tableau compact façon présentation : une ligne par combinaison calculée."""
    sc_title = {x['code']: x['titre'] for x in SCENARIOS}
    rows = []
    for r in results:
        if not r.get('faisable'):
            continue
        rows.append({'Scénario': r['code'], 'Créneaux': sc_title.get(r['scenario'], r['scenario']),
                     'CM': CM_SHORT_LABEL.get(r.get('cm'), r.get('cm')),
                     'Groupes par intervenant': VAR_SHORT.get(r['variante'], r['variante']),
                     'À recruter': r['recrues'], 'TD à distance (h/groupe)': round(r['distance_h'] / 14, 1),
                     'Jours de présence': r['venues'], 'Max. pour un vacataire': r['venues_max'],
                     'Séances hors créneau A': hors_a(r)})
    return pd.DataFrame(rows)


def key_points(results):
    """Conclusions chiffrées générées à partir des résultats (formulées seulement si les lignes existent)."""
    t = synthesis(results)
    if t.empty:
        return []
    get = {(r['scenario'], r.get('cm'), r['variante']): r for r in results if r.get('faisable')}
    sc_title = {x['code']: x['titre'] for x in SCENARIOS}
    pts = []
    best = t['À recruter'].min()
    win = t[t['À recruter'] == best]
    simplest = win.sort_values(['Scénario']).iloc[0]
    pts.append(f"**Recrutement minimal : {best} renfort(s)**, par exemple avec « {simplest['Créneaux']} », CM "
               f"{simplest['CM']}, intervenants à {simplest['Groupes par intervenant']} groupe(s).")
    for var in ('V1', 'V2', 'V3'):
        a, b = get.get(('S1', 'presentiel', var)), get.get(('S1', 'distance', var))
        if a and b and a['distance_h'] != b['distance_h']:
            pts.append(f"**CM à distance possibles** : TD à distance {a['distance_h'] / 14:.1f} → "
                       f"{b['distance_h'] / 14:.1f} h par groupe (créneaux A seuls), sans rien demander aux autres unités.")
            c = get.get(('S1', 'cours1', var))
            if c:
                pts.append(f"**Cours 1 en présentiel imposé** : {c['distance_h'] / 14:.1f} h par groupe, "
                           + ('sans coût.' if c['distance_h'] == b['distance_h'] else
                              f"soit {(c['distance_h'] - b['distance_h']) / 14:+.1f} h par groupe."))
            break
    for cm in ('distance', 'cours1', 'presentiel'):
        a, b = get.get(('S1', cm, 'V1')), get.get(('S1', cm, 'V2'))
        if a and b and a['recrues'] != b['recrues']:
            pts.append(f"**Charges acceptées** : intervenants à 1 groupe → {a['recrues']} renfort(s) ; jusqu’à 2 → "
                       f"{b['recrues']}.")
            break
    for sc in ('S2', 'S3', 'S4', 'S5'):
        for cm in ('distance', 'cours1', 'presentiel'):
            ref = min((get[k] for k in get if k[0] == 'S1' and k[1] == cm), key=lambda r: r['recrues'], default=None)
            alt = min((get[k] for k in get if k[0] == sc and k[1] == cm), key=lambda r: r['recrues'], default=None)
            if ref and alt:
                bits = []
                if alt['recrues'] != ref['recrues']:
                    bits.append(f"{alt['recrues'] - ref['recrues']:+d} renfort(s)")
                if alt['distance_h'] != ref['distance_h']:
                    bits.append(f"{(alt['distance_h'] - ref['distance_h']) / 14:+.1f} h de TD à distance par groupe")
                if alt['venues'] != ref['venues']:
                    bits.append(f"{alt['venues'] - ref['venues']:+d} jours de présence")
                pts.append(f"**{sc_title[sc]}** (CM {CM_SHORT_LABEL[cm]}, meilleur cas) par rapport aux créneaux A seuls : "
                           + (', '.join(bits) if bits else 'aucun gain') + '.')
                break
    return pts
