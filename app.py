import json
from pathlib import Path
import pandas as pd
import streamlit as st
from solver import (CM, CM_MODES, GROUPS, PRIORITIES, PROGRAM, RECRUIT, cm_in_person, cm_label, normalize_cm, allocate, cm_hours, cm_owner, complete_team,
                    exchange_slots, expected, make_owners, metrics, part, partial_planning, precheck, responsable,
                    search_planning, slots, validate)
import persistence
import scenarios
from team import default_team

ROOT = Path(__file__).parent
STATUSES = ['Coordination', 'Confirmé', 'Volontaire', 'Dépannage', 'Volontaire : 1 groupe', 'Proposée',
            'Statut à vérifier', 'À contacter', 'À recruter']
FIRM = ['Confirmé', 'Coordination', 'Volontaire', 'Volontaire : 1 groupe']
UNITS = {'A': 'Optimisation et introduction IA', 'B': 'Bases de données',
         'C': 'Contrôle des systèmes dynamiques (E3ST, E3E) / IA et Deep learning (E3FD)',
         'D': 'Microprocesseurs (E3ST, E3E) / Data Sciences (E3FD)', 'E': 'Options / Systèmes d’exploitation',
         'F': 'Options / C++'}
EXCHANGE = {'aucun': 'Aucun', 'rotation': 'Rotation', 'alternance': 'Alternance'}
CM_SPLIT = {'partie': 'Par partie du programme', 'bloc': 'Par bloc', 'libre': 'Personnalisé'}
DAYS = ['Lun', 'Mar', 'Mer', 'Jeu', 'Ven', 'Sam']
GLOSSARY = [
    ('Bloc', 'Ensemble de groupes qui ont cours de l’unité A aux mêmes heures. E3ST/FD : 8 groupes (E3-1s à 5s, '
             '1t, 2t, 1d). E3E : 6 groupes (E3-1e à 6e). Le B3 est hors bloc : charge réservée, sans dates.'),
    ('Unité A, B, C…', 'Lettres des grilles S2. A = Optimisation et introduction IA.'),
    ('Créneau', 'Plage de 2 h attribuée à une lettre. Le vendredi est à distance.'),
    ('Séance', 'Une des 15 séances de 2 h d’un groupe : 4 CM, 6 TD répartis en 10 séances (TD2, TD4, TD5 et TD6 '
               'en deux séances), 1 TP, dans l’ordre du programme.'),
    ('Partie 1 / 2', 'Cours 1–2 + TD1–TD3, puis cours 3–4 + TD4–TD6 et TP.'),
    ('Responsable', 'Enseignant qui fait les CM d’une partie et encadre les TD de cette partie.'),
    ('Intervenant', 'Personne qui assure les TD/TP d’un groupe ; un seul par groupe.'),
    ('Paire', 'Un créneau A et le créneau d’une unité voisine qui le suit ou le précède le même jour.'),
    ('Rotation', 'Sur une paire, chaque groupe fait A sur un des deux créneaux et l’unité voisine sur l’autre. '
                 'Un intervenant peut alors enchaîner deux groupes ; rien ne l’impose.'),
    ('Alternance', 'Sur une paire, A prend parfois les deux créneaux (4 h d’affilée pour un groupe) ; l’unité '
                   'voisine les prend autant de fois.'),
    ('Priorité du calcul', 'Ordre des objectifs : planning complet, puis moins de distanciel, puis le plus de '
                           'créneaux A (ou l’inverse pour ces deux-là), puis le moins de jours de présence.'),
    ('Jour de présence', 'Jour où un intervenant vient au moins une fois en présentiel.'),
    ('Renfort à recruter', 'Personne fictive à un groupe, ajoutée pour atteindre 15 groupes.'),
]

st.set_page_config(page_title='Planning des enseignements', layout='wide')


# ---------------------------------------------------------------- réglages qui changent le planning
def calc_view(s):
    """Partie des réglages qui influe sur le calcul (statut et maximum accepté n'y entrent pas)."""
    s = s or {}
    ech = s.get('echange') or {'mode': 'aucun'}
    ech = {'mode': 'aucun'} if ech.get('mode', 'aucun') == 'aucun' else \
        {'mode': ech['mode'], 'lettres': sorted(ech.get('lettres', [])), 'midi': bool(ech.get('midi', True))}
    return {'team': [(t['nom'], int(t['groupes']), bool(t.get('distance', True))) for t in s.get('team', [])],
            'owners': s.get('owners', {}), 'cm_modalite': normalize_cm(s.get('cm_modalite', 'presentiel')), 'echange': ech,
            'blocked': sorted(map(list, s.get('blocked', []))), 'extras': sorted(s.get('extras', [])),
            'excluded_a': sorted(s.get('excluded_a', [])), 'b3': s.get('b3', 'Automatique'),
            # La priorité ne compte que si des créneaux hors A sont possibles.
            'priorite': s.get('priorite', 'distance') if ech['mode'] != 'aucun' or s.get('extras') else 'distance'}


def calc_fp(s):
    return json.dumps(calc_view(s), sort_keys=True, ensure_ascii=False)


def describe_changes(old, new):
    """Liste (section, détail, influe sur le planning) des différences entre deux jeux de réglages."""
    if not old:
        return []
    out = []
    ot = {t['nom']: t for t in old.get('team', [])}
    nt = {t['nom']: t for t in new.get('team', [])}
    for n in nt.keys() - ot.keys():
        out.append(('Équipe', f'{n} ajouté ({nt[n]["groupes"]} groupe(s))', nt[n]['groupes'] > 0))
    for n in ot.keys() - nt.keys():
        out.append(('Équipe', f'{n} retiré', int(ot[n]['groupes']) > 0))
    for n in nt.keys() & ot.keys():
        a, b = ot[n], nt[n]
        if int(a['groupes']) != int(b['groupes']):
            out.append(('Équipe', f'{n} : {a["groupes"]} → {b["groupes"]} groupe(s)', True))
        if bool(a.get('distance', True)) != bool(b.get('distance', True)):
            out.append(('Équipe', f'{n} : enseignement à distance {"autorisé" if b.get("distance", True) else "exclu"}', True))
        if a.get('statut') != b.get('statut'):
            out.append(('Équipe', f'{n} : statut {a.get("statut")} → {b.get("statut")}', False))
        if a.get('max') != b.get('max'):
            out.append(('Équipe', f'{n} : maximum accepté {a.get("max")} → {b.get("max")}', False))
    for blk in GROUPS:
        for k in CM:
            a, b = cm_owner(old.get('owners', {}), blk, k), cm_owner(new.get('owners', {}), blk, k)
            if a != b:
                out.append(('Cours magistraux', f'{PROGRAM[k]} ({blk}) : {a} → {b}', True))
    if calc_view(old)['cm_modalite'] != calc_view(new)['cm_modalite']:
        out.append(('Cours magistraux', f"{cm_label(old.get('cm_modalite', 'presentiel'))} → "
                                        f"{cm_label(new.get('cm_modalite', 'presentiel'))}", True))
    eo, en = calc_view(old)['echange'], calc_view(new)['echange']
    if eo != en:
        fmt = lambda e: 'aucun' if e['mode'] == 'aucun' else f"{EXCHANGE[e['mode']].lower()} avec {', '.join(e['lettres']) or '—'}"
        out.append(('Échange de créneaux', f'{fmt(eo)} → {fmt(en)}', True))
    for key, label in (('excluded_a', 'créneaux A retirés'), ('extras', 'créneaux empruntés'), ('blocked', 'indisponibilités')):
        a, b = calc_view(old)[key], calc_view(new)[key]
        if a != b:
            out.append(('Créneaux' if key != 'blocked' else 'Indisponibilités', f'{label} : {len(a)} → {len(b)}', True))
    if calc_view(old)['priorite'] != calc_view(new)['priorite']:
        out.append(('Priorité du calcul', f"{PRIORITIES[calc_view(old)['priorite']]} → {PRIORITIES[calc_view(new)['priorite']]}", True))
    elif old.get('priorite', 'distance') != new.get('priorite', 'distance'):
        out.append(('Priorité du calcul', 'modifiée, sans effet sans échange ni emprunt', False))
    if old.get('b3', 'Automatique') != new.get('b3', 'Automatique'):
        out.append(('B3', f"{old.get('b3', 'Automatique')} → {new.get('b3', 'Automatique')}", True))
    return out


# ---------------------------------------------------------------- état
def load_into_state(team_rows, data, compute=False):
    st.session_state.team_seed = team_rows
    st.session_state.imported = data
    st.session_state.input_version += 1
    if compute:
        st.session_state.auto_compute = True
    st.rerun()


if 'input_version' not in st.session_state:
    st.session_state.input_version = 0
if 'team_seed' not in st.session_state:
    st.session_state.result = None
    try:
        saved = persistence.load()
    except Exception as e:
        saved = {}
        st.warning(f'Sauvegarde locale illisible : {e}')
    st.session_state.team_seed = saved.get('team', default_team())
    st.session_state.imported = saved
    if saved.get('planning') is not None:
        st.session_state.result = pd.DataFrame(saved['planning'])
        st.session_state.chosen_mapping = saved['mapping']
        st.session_state.chosen_b3 = saved['chosen_b3']
        st.session_state.diagnostic = saved['diagnostic']
        try:
            st.session_state.calc_settings = saved.get('calc_settings') or json.loads(saved['fingerprint'])
        except Exception:
            st.session_state.calc_settings = None
if 'study' not in st.session_state:
    try:
        st.session_state.study = scenarios.load()
    except Exception:
        st.session_state.study = None
imp = st.session_state.get('imported', {})
ver = st.session_state.input_version
sb = st.sidebar

# ================================================================ BARRE LATÉRALE : tous les réglages
sb.title('Réglages')
calc_box = sb.container(border=True)  # bouton de calcul et état, remplis plus bas

with sb.expander('👥 Équipe', expanded=True):
    st.caption('Groupes prévus par personne (B3 compris pour un coordinateur). Les groupes restants vont à des '
               'renforts à recruter.')
    ed = st.data_editor(
        pd.DataFrame(st.session_state.team_seed), num_rows='dynamic', hide_index=True, key=f'team_{ver}',
        use_container_width=True, column_order=['nom', 'groupes', 'max', 'statut', 'distance'],
        column_config={
            'nom': st.column_config.TextColumn('Nom', required=True),
            'groupes': st.column_config.NumberColumn('Groupes', min_value=0, max_value=15, step=1, required=True,
                                                     help='Influe sur le planning.'),
            'max': st.column_config.NumberColumn('Max', min_value=0, max_value=15, step=1,
                                                 help='Groupes acceptés. Sans effet sur le planning : sert à la comparaison.'),
            'statut': st.column_config.SelectboxColumn('Statut', options=STATUSES, required=True,
                                                       help='Sans effet sur le planning : sert à la publication.'),
            'distance': st.column_config.CheckboxColumn('Distance', default=True, help='Peut enseigner à distance.')})
    team_box = st.empty()
rows = ed.fillna({'nom': '', 'statut': 'À recruter', 'groupes': 0, 'distance': True}).to_dict('records')
for t in rows:
    t['nom'] = str(t['nom']).strip()
    t['groupes'] = int(t['groupes'])
    t['max'] = None if pd.isna(t.get('max')) else int(t['max'])
requested = sum(t['groupes'] for t in rows)
team_error = None
if requested > 15:
    team_error = f'{requested} groupes attribués pour 15 : réduisez les charges.'
elif len({t['nom'] for t in rows}) != len(rows) or any(not t['nom'] for t in rows):
    team_error = 'Renseignez des noms uniques et non vides.'
if team_error:
    team_box.error(team_error)
    st.error(team_error)
    st.stop()
team = complete_team(rows)
positive = [t for t in team if t['groupes'] > 0]
names = [t['nom'] for t in team]
recruits = max(0, 15 - requested)
team_box.caption(f'Effet : {requested}/15 groupes attribués, {recruits} renfort(s) à recruter.')


def pick(label, initial, default, key):
    initial = initial or default
    return st.selectbox(label, names, index=names.index(initial) if initial in names else 0, key=key)


with sb.expander('🎓 Cours magistraux'):
    saved_owners = imp.get('owners', {})
    cm_mode = imp.get('cm_mode', 'libre' if saved_owners and imp.get('cm_mode') is None else 'partie')
    cm_mode = st.radio('Partage', list(CM_SPLIT), format_func=CM_SPLIT.get, key=f'cm_mode_{ver}',
                       index=list(CM_SPLIT).index(cm_mode) if cm_mode in CM_SPLIT else 0,
                       help='Change seulement les sélecteurs ci-dessous ; seul le choix des enseignants influe sur le planning.')
    owners = {}
    if cm_mode == 'partie':
        p1 = pick('Partie 1 (cours 1–2, TD1–TD3)', cm_owner(saved_owners, 'E3ST/FD', CM[0]), 'Akram', f'cm_p1_{ver}')
        p2 = pick('Partie 2 (cours 3–4, TD4–TD6, TP)', cm_owner(saved_owners, 'E3ST/FD', CM[2]), 'Igor', f'cm_p2_{ver}')
        owners = make_owners('partie', p1, p2)
    elif cm_mode == 'bloc':
        per = {b: pick(f'Cours 1 à 4 — {b}', cm_owner(saved_owners, b, CM[0]), d, f'cm_bloc_{b}_{ver}')
               for b, d in zip(GROUPS, ['Akram', 'Igor'])}
        owners = make_owners('bloc', per_block=per)
    else:
        for b in GROUPS:
            owners[b] = {}
            for label, sessions, default in [('Cours 1–2', CM[:2], 'Akram'), ('Cours 3–4', CM[2:], 'Igor')]:
                who = pick(f'{label} — {b}', cm_owner(saved_owners, b, sessions[0]), default, f'cm_{b}_{sessions[0]}_{ver}')
                for k in sessions:
                    owners[b][PROGRAM[k]] = who
    saved_mod = normalize_cm(imp.get('cm_modalite', 'presentiel'))
    mod_opts = {'presentiel': 'Tous en présentiel', 'distance': 'Tous à distance possible', 'choix': 'Au choix par cours'}
    mod_kind = st.radio('Modalité', list(mod_opts), format_func=mod_opts.get, key=f'cm_mod_{ver}',
                        index=list(mod_opts).index(saved_mod if isinstance(saved_mod, str) else 'choix'),
                        help='« À distance possible » : le CM peut aller sur un créneau du vendredi (à distance), '
                             'ce qui laisse les créneaux en présentiel aux TD. Le calcul choisit.')
    if mod_kind == 'choix':
        cm_names = [PROGRAM[k] for k in CM]
        forced = st.multiselect('CM obligatoirement en présentiel', cm_names, key=f'cm_forced_{ver}',
                                default=saved_mod if isinstance(saved_mod, list) else ['COURS 1'],
                                format_func=lambda c: c.replace('COURS ', 'Cours '),
                                help='Les autres CM peuvent être à distance si cela libère du présentiel pour les TD.')
        cm_mod = normalize_cm(forced)
    else:
        cm_mod = mod_kind
    cm_box = st.empty()

all_slots = pd.read_csv(ROOT / 'creneaux_toutes_unites.csv')
base = slots()
base_keys = base.bloc + ' | ' + base.id
with sb.expander('🔁 Échange avec une unité voisine'):
    ech = imp.get('echange', {})
    xmode = st.radio('Principe', list(EXCHANGE), format_func=EXCHANGE.get, horizontal=True, key=f'xmode_{ver}',
                     index=list(EXCHANGE).index(ech.get('mode', 'aucun')) if ech.get('mode', 'aucun') in EXCHANGE else 0,
                     help='Rotation : chaque groupe fait A sur un des deux créneaux de la paire. Alternance : A prend '
                          'parfois les deux créneaux (4 h), l’unité voisine autant de fois.')
    default_letters = [l for l in ech.get('lettres', ['C']) if l in UNITS and l != 'A']
    if xmode != 'aucun':
        xletters = st.multiselect('Unités voisines', [l for l in UNITS if l != 'A'], default=default_letters,
                                  format_func=lambda l: f'{l} — {UNITS[l]}', key=f'xletters_{ver}')
        lunch = st.checkbox('10h–12h puis 13h–15h comptent comme enchaînés', value=ech.get('midi', True),
                            key=f'xmidi_{ver}')
    else:
        xletters, lunch = default_letters, ech.get('midi', True)
    echange = {'mode': xmode, 'lettres': sorted(xletters), 'midi': lunch}
    x_box = st.empty()
    prio = imp.get('priorite', 'distance')
    prio = st.radio('Priorité du calcul', list(PRIORITIES), format_func=PRIORITIES.get, key=f'prio_{ver}',
                    index=list(PRIORITIES).index(prio) if prio in PRIORITIES else 0,
                    help='Quand un créneau d’une autre unité réduirait le distanciel : le prendre (1er choix) ou '
                         'rester sur les créneaux A (2e choix). Dans tous les cas, les jours de présence viennent ensuite.')
    prio_box = st.empty()

with sb.expander('📅 Créneaux A et emprunts'):
    removable = base_keys[~base.controle].tolist()
    excluded_a = st.multiselect('Créneaux A à ne pas utiliser', removable, key=f'excluded_a_{ver}',
                                default=[v for v in imp.get('excluded_a', []) if v in removable])
    x = all_slots[(all_slots.unite != 'A') & (~all_slots.controle)].copy()
    common = x[x.filiere == 'E3ST'].merge(x[x.filiere == 'E3FD'], on=['date', 'heure', 'unite', 'distance', 'controle'],
                                          suffixes=('', '_fd'))
    cand = pd.concat([common.assign(bloc='E3ST/FD'), x[x.filiere == 'E3E'].assign(bloc='E3E')], ignore_index=True)
    cand['id'] = cand.date + ' ' + cand.heure.map(lambda h: f'{h:02d}:00')
    cand['paire'] = ''
    cand['regle'] = ''
    cand['label'] = cand.bloc + ' | ' + cand.id + ' | ' + cand.unite + cand.distance.map({True: ' | distance', False: ' | présentiel'})
    extras = st.multiselect('Créneaux d’autres unités à emprunter (à négocier)', cand.label.tolist(), key=f'extras_{ver}',
                            default=[v for v in imp.get('extras', []) if v in set(cand.label)])
    slot_box = st.empty()
retained = base[~base_keys.isin(excluded_a)]
extra_rows = cand[cand.label.isin(extras)][base.columns]
paired = exchange_slots(retained, ''.join(xletters), xmode, lunch)
keys = set(zip(paired.bloc, paired.id))
extra_rows = extra_rows[[k not in keys for k in zip(extra_rows.bloc, extra_rows.id)]]
available = pd.concat([paired, extra_rows], ignore_index=True).sort_values(['date', 'heure']).reset_index(drop=True)

with sb.expander('🚫 Indisponibilités'):
    times = sorted(available[~available.controle.astype(bool)].id.unique())
    blocked = []
    for n in names:
        init = [t for nn, t in imp.get('blocked', []) if nn == n and t in times]
        for t in st.multiselect(n, times, default=init, key=f'blocked_{n}_{ver}'):
            blocked.append((n, t))

with sb.expander('B3'):
    b3opts = ['Automatique'] + [t['nom'] for t in positive]
    b3choice = imp.get('b3', 'Automatique')
    b3choice = st.selectbox('Enseignant du B3', b3opts, key=f'b3_{ver}',
                            index=b3opts.index(b3choice) if b3choice in b3opts else 0,
                            help='Le B3 n’a pas de créneau : il compte seulement dans la charge.')
b3_fixed = None if b3choice == 'Automatique' else b3choice
shared = False


# ---- effets immédiats des réglages
def n_slots(av, cm='presentiel'):
    out = {}
    for b in GROUPS:
        q = av[(av.bloc == b) & ~av.controle.astype(bool)]
        out[b] = dict(a=int((q.unite == 'A').sum()), pairs=int(q.loc[q.paire != '', 'paire'].nunique()),
                      pres=int((~q.distance).sum()), all=len(q))
    return out


eff = n_slots(available, cm_mod)
n_pres = sum(cm_in_person(cm_mod, k) for k in CM)
cm_box.caption(f'Effet : {n_pres} CM sur 4 en présentiel (créneaux possibles : ' +
               ' · '.join(f"{b} {v['pres']}" for b, v in eff.items()) + ')' +
               (f' ; {4 - n_pres} à distance possible (créneaux possibles : ' +
                ' · '.join(f"{b} {v['all']}" for b, v in eff.items()) + '), ce qui libère du présentiel pour les TD.'
                if n_pres < 4 else '.'))
if xmode == 'aucun':
    x_box.caption('Effet : aucun.')
elif not sum(v['pairs'] for v in eff.values()):
    x_box.warning('Aucune paire trouvée : ce réglage n’a aucun effet.')
else:
    no_lunch = n_slots(exchange_slots(retained, ''.join(xletters), xmode, False))
    dl = sum(v['pairs'] for v in eff.values()) - sum(v['pairs'] for v in no_lunch.values())
    x_box.caption('Effet : ' + ' · '.join(f"{b} {v['pairs']} paire(s)" for b, v in eff.items()) +
                  (f' (dont {dl} avec la pause déjeuner)' if lunch and dl else '') +
                  '. Hypothèse : les unités concernées acceptent. Publication impossible.')
prio_box.caption('Effet : ' + ('sans effet tant qu’aucun échange ni emprunt n’est activé.' if xmode == 'aucun' and not extras
                 else 'un créneau d’une autre unité n’est pris que s’il réduit le distanciel.' if prio == 'distance'
                 else 'un créneau d’une autre unité n’est pris que s’il est indispensable ; le distanciel passe après.'))
slot_box.caption('Effet : créneaux A utilisables — ' + ' · '.join(f"{b} {v['a']}" for b, v in eff.items()) +
                 (f' · {len(extras)} emprunté(s), publication impossible' if extras else '') +
                 '. Il en faut au moins 15 par bloc.')
check = precheck(team, owners, b3_fixed, blocked, available, cm_mod)
n_ko = int((check['état'] == 'ko').sum()) if len(check) else 0

# ---- état du calcul
settings = {'team': rows, 'owners': owners, 'cm_mode': cm_mode, 'cm_modalite': cm_mod, 'echange': echange,
            'blocked': blocked, 'extras': extras, 'excluded_a': excluded_a, 'b3': b3choice, 'shared': shared,
            'priorite': prio}
fp = calc_fp(settings)
last = st.session_state.get('calc_settings')
has_result = last is not None and (st.session_state.get('result') is not None or 'diagnostic' in st.session_state)
fresh = has_result and calc_fp(last) == fp
changes = describe_changes(last, settings) if has_result else []


def autosave():
    data = dict(settings)
    if st.session_state.get('result') is not None and st.session_state.get('calc_settings'):
        data.update(planning=st.session_state.result.to_dict('records'), mapping=st.session_state.chosen_mapping,
                    chosen_b3=st.session_state.chosen_b3, diagnostic=st.session_state.diagnostic,
                    calc_settings=st.session_state.calc_settings,
                    fingerprint=json.dumps(st.session_state.calc_settings, sort_keys=True, ensure_ascii=False))
    try:
        persistence.save(data)
    except Exception as e:
        sb.error(f'Sauvegarde impossible : {e}')


with sb.expander('📊 Comparaison de scénarios'):
    st.caption('Calcule un planning complet pour chaque organisation et compte les renforts nécessaires. Utilise '
               'l’équipe (dont « Max ») et les enseignants de CM ; ignore indisponibilités, créneaux retirés et '
               'empruntés. Résultats dans l’onglet Comparer.')
    study_cms = st.multiselect('Modalités des CM à comparer', list(scenarios.CM_LABEL), default=list(scenarios.CM_LABEL),
                               format_func=scenarios.CM_LABEL.get)
    run_study = st.button('Lancer la comparaison (≈ 1 min par combinaison)', disabled=not study_cms, use_container_width=True)
    if st.session_state.get('study'):
        st.download_button('Télécharger l’étude (JSON)', json.dumps(st.session_state.study, ensure_ascii=False),
                           'etude_comparateur.json', 'application/json', use_container_width=True)
    up_study = st.file_uploader('Importer une étude (JSON)', type='json', key='study_upload')
    if up_study is not None and st.session_state.get('study_upload_name') != up_study.name + str(up_study.size):
        try:
            data = json.loads(up_study.getvalue().decode('utf-8'))
            assert isinstance(data.get('results'), list)
            scenarios.save(data['results'], data.get('meta', {}))
            st.session_state.study = data
            st.session_state.study_upload_name = up_study.name + str(up_study.size)
            st.success(f"Étude importée : {sum(r.get('faisable', False) for r in data['results'])} combinaison(s).")
        except Exception:
            st.error('Fichier non reconnu : il faut un JSON produit par « Télécharger l’étude ».')

with sb.expander('💾 Sauvegarde et import'):
    st.caption('Les réglages sont enregistrés automatiquement sur cet ordinateur.')
    st.download_button('Télécharger les réglages (JSON)', json.dumps(settings, ensure_ascii=False, indent=2),
                       'scenario.json', 'application/json', use_container_width=True)
    up = st.file_uploader('Importer des réglages (JSON)', type='json')
    if up and st.button('Charger ces réglages', use_container_width=True):
        try:
            data = json.load(up)
            load_into_state(data['team'], data)
        except Exception as e:
            st.error(str(e))
    if st.button('Revenir aux valeurs par défaut', use_container_width=True):
        persistence.reset()
        st.session_state.result = None
        st.session_state.pop('calc_settings', None)
        st.session_state.pop('diagnostic', None)
        load_into_state(default_team(), {})

with calc_box:
    run = st.button('Calculer le planning', type='primary', use_container_width=True)
    state_box = st.empty()

# ================================================================ PARTIE CENTRALE : résultats
st.title('Planning des enseignements 2026–2027')
st.caption('Unité A : Optimisation et introduction IA · 14 groupes E3 (2 blocs) + B3 · 15 séances de 2 h par groupe')
status_bar = st.container()
progress_box = st.empty()

if run or st.session_state.pop('auto_compute', False):
    bar = progress_box.progress(0.0, 'Recherche d’un planning complet…')
    result, chosen, chosen_b3, msg = search_planning(team, owners, b3_fixed, blocked, available, seconds=30,
                                                     cm=cm_mod, progress=lambda f, m: bar.progress(f, m), priority=prio)
    if result is None:
        bar.progress(1.0, 'Aucun planning complet : recherche d’un planning partiel…')
        result, chosen, chosen_b3, msg = partial_planning(team, owners, b3_fixed, blocked, available, seconds=20,
                                                          cm=cm_mod, priority=prio)
    progress_box.empty()
    st.session_state.result = result
    st.session_state.chosen_mapping = chosen
    st.session_state.chosen_b3 = chosen_b3
    st.session_state.diagnostic = msg
    st.session_state.calc_settings = json.loads(json.dumps(settings))
    st.session_state.pop('approved', None)
    last, has_result, fresh, changes = st.session_state.calc_settings, True, True, []
autosave()
if run_study:
    bar = progress_box.progress(0.0, 'Comparaison en cours…')
    res = scenarios.run_study(rows, owners, seconds=40, cms=study_cms, progress=lambda f, m: bar.progress(f, f'Calcul : {m}'))
    progress_box.empty()
    meta = {'team': rows, 'owners': owners, 'cm_mode': cm_mode}
    scenarios.save(res, meta)
    st.session_state.study = {'meta': meta, 'results': res}

impact = [c for c in changes if c[2]]
neutral = [c for c in changes if not c[2]]
if not has_result:
    state_box.caption('Aucun planning calculé.')
elif fresh:
    state_box.caption('✅ Le planning affiché correspond aux réglages.' +
                      (' Changements sans effet sur le planning : ' + str(len(neutral)) + '.' if neutral else ''))
else:
    state_box.caption(f'🟠 {len(impact)} changement(s) depuis le dernier calcul : recalculez (détail en haut de page).')
if n_ko:
    calc_box.caption(f'❌ {n_ko} charge(s) impossible(s) : au mieux un planning partiel.')

df = st.session_state.result.copy() if has_result and st.session_state.get('result') is not None else None
calc_owners = (last or {}).get('owners', owners)
calc_cm = (last or {}).get('cm_modalite', cm_mod)
if df is not None:
    mapping, b3 = st.session_state.chosen_mapping, st.session_state.chosen_b3
    if 'Créneau' not in df:
        df['Créneau'] = 'A'
    if 'Partie' not in df:
        df['Partie'] = [part(PROGRAM.index(k)) for k in df.Séance]
    if 'Responsable' not in df:
        df['Responsable'] = [responsable(calc_owners, b, PROGRAM.index(k)) for b, k in zip(df.Bloc, df.Séance)]
    n_exp = len(expected(calc_cm))
    coverage = {g: int(df.Groupes.str.split(' / ').apply(lambda gs: g in gs).sum()) for g in mapping}
    partial = any(v != n_exp for v in coverage.values())
else:
    mapping, b3 = allocate(team, b3_fixed, owners=owners, cm=cm_mod)
    partial = False

with status_bar:
    a, b_, c, d = st.columns(4)
    firm = sum(t['groupes'] for t in rows if t['statut'] in FIRM)
    a.metric('Groupes attribués', f'{requested}/15', help=f'Dont {firm} sous statut coordination/confirmé/volontaire.')
    b_.metric('Renforts à recruter', recruits)
    c.metric('Faisabilité des charges', '❌ à corriger' if n_ko else '✅ possible', help='Détail : onglet Synthèse.')
    d.metric('Planning', ('non calculé' if not has_result else 'aucun trouvé' if df is None else
                          'partiel' if partial else 'complet') + ('' if fresh or not has_result else ' · périmé'))
    hyp = [cm_label(cm_mod)] + ([f"{EXCHANGE[xmode]} avec {', '.join(xletters) or '—'}"] if xmode != 'aucun' else []) + \
        ([f'{len(extras)} créneau(x) emprunté(s)'] if extras else []) + \
        ([f'{len(excluded_a)} créneau(x) A retiré(s)'] if excluded_a else []) + \
        ([f'{len(blocked)} indisponibilité(s)'] if blocked else [])
    st.caption('Réglages en cours : ' + ' · '.join(hyp))
    if has_result and not fresh:
        with st.container(border=True):
            st.markdown('**🟠 Le planning affiché a été calculé avec d’autres réglages.** Cliquez sur « Calculer le '
                        'planning » (barre latérale) pour prendre en compte :')
            st.markdown('\n'.join(f'- **{s}** — {t}' for s, t, _ in impact) or '- (réglages modifiés)')
    if has_result and neutral:
        st.caption('Sans effet sur le planning : ' + ' ; '.join(f'{s} — {t}' for s, t, _ in neutral) + '.')


def short(n):
    return n.replace(RECRUIT, 'Renfort ') if n.startswith(RECRUIT) else n.split()[0]


def semester_grid(av, block):
    q = av[(av.bloc == block) & ~av.controle.astype(bool)].copy()
    dd = pd.to_datetime(q.date)
    q['sem'] = dd.dt.isocalendar().week.astype(int)
    q['jour'] = dd.dt.dayofweek.map(dict(enumerate(DAYS)))
    q['txt'] = q.heure.map(lambda h: f'{h}h') + ' ' + q.unite + q.paire.ne('').map({True: '↔', False: ''}) + \
        q.distance.map({True: ' (dist.)', False: ''})
    g = q.groupby(['sem', 'jour']).txt.apply(' · '.join).unstack().reindex(columns=DAYS).fillna('')
    monday = {w: (pd.Timestamp('2027-03-01') + pd.Timedelta(weeks=w - 9)).strftime('%d/%m') for w in g.index}
    g.index = [f'S{w} ({monday[w]})' for w in g.index]
    return g.loc[:, (g != '').any()]


def group_grid(df, block):
    q = df[df.Bloc == block].assign(G=df.Groupes.str.split(' / ')).explode('G')
    q['quand'] = pd.to_datetime(q.Date).dt.dayofweek.map(dict(enumerate(DAYS))) + ' ' + q.Date.str[8:10] + '/' + \
        q.Date.str[5:7] + ' ' + q.Début.str[:2] + 'h'
    slot = q['Créneau'] if 'Créneau' in q else pd.Series('A', index=q.index)
    q['txt'] = q.Séance.str.replace('COURS ', 'CM ') + ' · ' + q.Intervenant.map(short) + \
        slot.map(lambda c: '' if c == 'A' else f' [{c}]') + q.Modalité.map({'Distance': ' 🏠', 'Présentiel': ''})
    q = q.sort_values(['Date', 'Début'])
    g = q.pivot_table(index='quand', columns='G', values='txt', aggfunc='first', sort=False)
    return g.reindex(columns=[x for x in GROUPS[block] if x in g.columns]).fillna('')


def color(v):
    if not v:
        return ''
    c = '#cfe2ff' if v.startswith('CM') else '#ffe0b3' if v.startswith('TP') else '#d4edda'
    return (f'background-color:{c};color:#222' + (';font-style:italic;opacity:0.75' if '🏠' in v else '')
            + (';font-weight:bold;border:2px solid #b8860b' if '[' in v else ''))


GRID_LEGEND = ('Bleu : CM · vert : TD · orange : TP · 🏠 : à distance · [C], [D]… encadré : séance sur le créneau '
               'd’une autre unité ; sans mention : créneau A.')

t_syn, t_plan, t_slots, t_comp, t_help = st.tabs(['Synthèse', 'Planning', 'Créneaux', 'Comparer', 'Aide'])

with t_syn:
    st.markdown('#### Faisabilité des charges')
    st.caption('Contrôle instantané, mis à jour à chaque réglage. Dans un bloc, tous les groupes ont cours en même '
               'temps : un intervenant ne peut pas suivre plus de groupes que ses créneaux le permettent.')
    if n_ko:
        st.error(f'{n_ko} charge(s) impossible(s) avec les réglages actuels.')
    shown = check.assign(**{'': check['état'].map({'ok': '✅', 'b3': '🟡', 'ko': '❌'})})
    st.dataframe(shown[['', 'Intervenant', 'Demandé', 'Possible en E3', 'Explication']], hide_index=True,
                 use_container_width=True)
    over = [t['nom'] for t in rows if t.get('max') is not None and t['groupes'] > t['max']]
    if over:
        st.warning('Charge supérieure au maximum accepté : ' + ', '.join(over) + '.')
    charge = []
    for t in team:
        n = t['nom']
        gs = [g for g, v in mapping.items() if v == n]
        cmh = cm_hours(owners, n)
        reserve = 22 * int(n == b3)
        if gs or cmh or reserve:
            charge.append({'Intervenant': n, 'Statut': t['statut'], 'Groupes E3': len(gs), 'B3': '✓' if reserve else '',
                           'TD/TP E3 (h)': 22 * len(gs), 'CM (h)': cmh, 'Total E3 (h)': 22 * len(gs) + cmh,
                           'Groupes': ', '.join(gs + (['B3'] if reserve else []))})
    st.markdown('#### Charges ' + ('du planning calculé' if df is not None else '(aperçu avant calcul)'))
    st.dataframe(pd.DataFrame(charge), hide_index=True, use_container_width=True)
    st.caption('324 h de service E3 = 308 h TD/TP + 16 h CM. B3 : 22 h réservées, sans dates.')

with t_plan:
    if not has_result:
        st.info('Aucun planning : réglez les paramètres dans la barre latérale puis cliquez sur « Calculer le planning ».')
    elif df is None:
        st.warning(st.session_state.diagnostic)
    else:
        if not fresh:
            st.warning('Planning calculé avec d’autres réglages (détail en haut de page).')
        st.success(st.session_state.diagnostic)
        mt = metrics(df)
        a, b_, c, d, e = st.columns(5)
        a.metric('Groupes complets', f'{sum(v == n_exp for v in coverage.values())}/14')
        b_.metric('TD/TP à distance', f"{mt['distance_h'] / 14:.1f} h / groupe")
        c.metric('Jours de présence', mt['venues'], help='Total sur les intervenants, en présentiel.')
        d.metric('Jours avec 2 séances', mt['enchainements'])
        e.metric('Séances sur un créneau voisin', mt['voisins'])
        if partial:
            st.warning('Planning partiel : des séances restent à placer. Publication impossible.')
            st.dataframe(pd.DataFrame([{'Groupe': g, 'Séances placées': v, 'Heures manquantes': 2 * (n_exp - v),
                                        'Séances manquantes': ', '.join(PROGRAM[i] for i in expected(calc_cm) if PROGRAM[i] not in set(
                                            df.loc[df.Groupes.str.split(' / ').apply(lambda gs: g in gs), 'Séance']))}
                                       for g, v in coverage.items() if v != n_exp]), hide_index=True)
        vue = st.radio('Affichage', ['Grille par groupe', 'Agenda d’un intervenant', 'Tableau détaillé'], horizontal=True)
        if vue == 'Grille par groupe':
            st.caption(GRID_LEGEND)
            for blk in GROUPS:
                st.write(f'**{blk}**')
                st.dataframe(group_grid(df, blk).style.map(color), use_container_width=True, height=420)
        elif vue == 'Agenda d’un intervenant':
            who = st.selectbox('Intervenant', sorted(df.Intervenant.unique()))
            ag = df[df.Intervenant == who]
            st.caption(f'{len(ag)} séances · {ag[ag.Modalité == "Présentiel"].Date.nunique()} jours de présence · '
                       f'{(ag.Modalité == "Distance").sum()} séances à distance')
            st.dataframe(ag[['Date', 'Début', 'Fin', 'Créneau', 'Bloc', 'Séance', 'Groupes', 'Modalité', 'Responsable']],
                         hide_index=True, use_container_width=True)
        else:
            f1, f2, f3 = st.columns(3)
            blk = f1.selectbox('Bloc', ['Tous'] + list(GROUPS))
            who = f2.selectbox('Intervenant', ['Tous'] + sorted(df.Intervenant.unique()))
            grp = f3.selectbox('Groupe', ['Tous'] + sum(GROUPS.values(), []))
            view = df
            if blk != 'Tous':
                view = view[view.Bloc == blk]
            if who != 'Tous':
                view = view[view.Intervenant == who]
            if grp != 'Tous':
                view = view[view.Groupes.str.split(' / ').apply(lambda gs: grp in gs)]
            cols = ['Date', 'Début', 'Fin', 'Créneau'] + [c for c in view.columns if c not in ('Date', 'Début', 'Fin', 'Créneau')]
            st.dataframe(view[cols], hide_index=True, use_container_width=True, height=460)
        st.markdown('#### Récapitulatif par intervenant')
        st.caption('Base pour le mail aux intervenants. Le CSV contient aussi les dates et créneaux.')
        recap = scenarios.intervenant_recap(df, calc_owners, {t['nom']: t['statut'] for t in team})
        st.dataframe(recap.drop(columns='Dates'), hide_index=True, use_container_width=True)
        c1, c2 = st.columns(2)
        c1.download_button('Télécharger le planning (CSV)', df.to_csv(index=False, sep=';').encode('utf-8-sig'),
                           'planning_E3_provisoire.csv', 'text/csv', use_container_width=True)
        c2.download_button('Télécharger le récapitulatif (CSV)', recap.to_csv(index=False, sep=';').encode('utf-8-sig'),
                           'recap_intervenants.csv', 'text/csv', use_container_width=True)
        with st.expander('Publier dans Google Sheets'):
            used = set(df.Intervenant)
            tentative = [t['nom'] for t in team if t['nom'] in used and t['statut'] != 'Confirmé']
            reasons = (['planning périmé'] if not fresh else []) + (['planning incomplet'] if partial else []) + \
                (['créneaux empruntés à négocier'] if extras else []) + \
                (['échange de créneaux non validé'] if xmode != 'aucun' else []) + \
                ([f"statuts à confirmer : {', '.join(tentative)}"] if tentative else [])
            if reasons:
                st.warning('Publication bloquée : ' + ' ; '.join(reasons) + '.')
            try:
                cfg = st.secrets.get('sheets', {})
                service = st.secrets.get('gcp_service_account', {})
            except Exception:
                cfg, service = {}, {}
            if not cfg.get('official_id') or not service:
                st.info('Google Sheets non connecté (voir README). Le CSV reste disponible.')
            else:
                st.caption('Remplace le contenu de l’onglet Planning E3. Hors B3, contrôles, salles et HETD.')
                approved = st.checkbox('Je valide le planning E3 et autorise le remplacement de l’onglet Planning E3.',
                                       key='approved')
                if st.button('Publier dans Google Sheets', disabled=bool(reasons or not approved)):
                    errors = validate(df, team, owners, mapping, blocked, available, cm_mod)
                    if errors:
                        st.error('; '.join(errors))
                    else:
                        try:
                            from sheets import publish
                            url = publish(df, dict(service), cfg['official_id'])
                            st.success('Planning publié.')
                            st.link_button('Ouvrir le planning dans Google Sheets', url)
                        except Exception as e:
                            st.error(f'Publication non confirmée : {e}')

with t_slots:
    if df is not None:
        lv = calc_view(last)
        calc_av = available if fresh else exchange_slots(
            base[~base_keys.isin(lv['excluded_a'])], ''.join(lv['echange'].get('lettres', [])), lv['echange']['mode'],
            lv['echange'].get('midi', True))
        st.markdown('#### Bilan des créneaux du planning' + ('' if fresh else ' (planning périmé)'))
        usage = scenarios.slot_usage(df, calc_av, lv['excluded_a'])
        st.caption(scenarios.slot_counts(usage) + '. Un créneau A non utilisé ou cédé n’est pas rendu automatiquement ; '
                   'un créneau pris à une autre unité reste à négocier.')
        only = st.radio('Afficher', ['Tous', 'Créneaux A non utilisés ou cédés', 'Créneaux pris à d’autres unités',
                                     'Paires d’échange'], horizontal=True, key='usage_filter')
        uv = usage
        if only == 'Créneaux A non utilisés ou cédés':
            uv = usage[(usage.Créneau == 'A') & ~usage.Statut.str.startswith('Utilisé')]
        elif only == 'Créneaux pris à d’autres unités':
            uv = usage[usage.Créneau != 'A']
        elif only == 'Paires d’échange':
            uv = usage[usage['Échange sur la paire'] != '']
        st.dataframe(uv, hide_index=True, use_container_width=True)
        st.download_button('Télécharger le bilan des créneaux (CSV)', usage.to_csv(index=False, sep=';').encode('utf-8-sig'),
                           'bilan_creneaux.csv', 'text/csv')
    st.markdown('#### Créneaux utilisables avec les réglages actuels')
    st.caption('A = créneau de l’unité · ↔ = créneau d’une paire d’échange · lettre B–F sans ↔ = créneau emprunté.')
    for blk in GROUPS:
        st.write(f'**{blk}**')
        st.dataframe(semester_grid(available, blk), use_container_width=True)
    with st.expander('Grille complète des unités A à F (par filière et semaine)'):
        c1, c2, c3 = st.columns(3)
        fil = c1.selectbox('Filière', ['E3ST', 'E3FD', 'E3E'])
        week = c2.selectbox('Semaine', list(range(9, 19)))
        letters = c3.multiselect('Unités affichées', list('ABCDEF'), default=['A', 'C'])
        start = pd.Timestamp('2027-03-01') + pd.Timedelta(weeks=week - 9)
        days = [(start + pd.Timedelta(days=i)).strftime('%Y-%m-%d') for i in range(6)]
        view = all_slots[(all_slots.filiere == fil) & (all_slots.semaine == week) & all_slots.unite.isin(letters)]
        grid = view.pivot(index='heure', columns='date', values='unite').reindex(index=[8, 10, 13, 15, 17], columns=days).fillna('—')
        grid.index = [f'{h:02d}h–{h + 2:02d}h' for h in grid.index]
        grid.columns = [f'{j} {d[8:10]}/{d[5:7]}' for j, d in zip(['Lun', 'Mar', 'Mer', 'Jeu', 'Ven · distance', 'Sam'], days)]
        palette = {'A': '#b9dfbc', 'B': '#c5ddf5', 'C': '#f5d5a8', 'D': '#e2d1ef', 'E': '#f5e6a5', 'F': '#f3c8ce'}
        st.dataframe(grid.style.map(lambda v: f'background-color:{palette[v]};color:#222' if v in palette else ''),
                     use_container_width=True)
        if week in (14, 15):
            st.info('Vacances scolaires.')
        if week == 18:
            st.info('Semaine de contrôles : aucun cours planifié.')
        st.download_button('Exporter les créneaux A–F (CSV)', all_slots.to_csv(index=False, sep=';').encode('utf-8-sig'),
                           'creneaux_A_F.csv', 'text/csv')

with t_comp:
    study = st.session_state.study
    if not study:
        st.info('Aucune comparaison enregistrée. Lancez-la depuis la barre latérale (📊), plusieurs minutes.')
    else:
        meta = study.get('meta', {})
        if [(t.get('nom'), t.get('groupes'), t.get('max')) for t in meta.get('team', [])] != \
                [(t['nom'], t['groupes'], t['max']) for t in rows] or meta.get('owners') != owners:
            st.info('Comparaison faite avec une autre équipe ou d’autres enseignants de CM : relancez-la pour l’actualiser.')
        with st.expander('Scénarios et hypothèses'):
            for sc in scenarios.SCENARIOS:
                st.markdown(f"**{sc['code']} — {sc['titre']}** : {sc['idee']}")
            st.markdown('**Charges** : coordination 3 groupes (B3 compris) ; autres personnes 1 groupe (V1), jusqu’à 2 '
                        '(V2) ou jusqu’à 4 (V3), dans la limite « Max ». Charges réduites tant qu’aucun planning complet '
                        'n’est trouvé ; le reste va à des renforts.')
        st.markdown('#### Synthèse')
        for ptxt in scenarios.key_points(study['results']):
            st.markdown('- ' + ptxt)
        syn = scenarios.synthesis(study['results'])
        if not syn.empty:
            fc = st.columns(3)
            f_sc = fc[0].multiselect('Créneaux', sorted(syn['Créneaux'].unique()), placeholder='Tous')
            f_cm = fc[1].multiselect('CM', sorted(syn['CM'].unique()), placeholder='Toutes')
            f_v = fc[2].multiselect('Groupes par intervenant', sorted(syn['Groupes par intervenant'].unique()), placeholder='Tous')
            sv = syn
            for col, sel in (('Créneaux', f_sc), ('CM', f_cm), ('Groupes par intervenant', f_v)):
                if sel:
                    sv = sv[sv[col].isin(sel)]
            lower_better = ['À recruter', 'TD à distance (h/groupe)', 'Jours de présence', 'Max. pour un vacataire',
                            'Séances hors créneau A']

            def best_cells(col):
                return ['background-color:#c8e6c9;font-weight:bold' if col.name in lower_better and v == col.min() else ''
                        for v in col]
            st.dataframe(sv.style.apply(best_cells).format({'TD à distance (h/groupe)': '{:.1f}'}),
                         hide_index=True, use_container_width=True)
            st.caption('En vert : la meilleure valeur de chaque colonne parmi les lignes affichées. « À recruter » '
                       'dépend de l’équipe ; les autres colonnes surtout de l’organisation. Totaux sur les 14 groupes E3.')
        with st.expander('Tableau détaillé (toutes les colonnes, scénarios non aboutis)'):
            st.dataframe(scenarios.summary(study['results']), hide_index=True, use_container_width=True)
        ok = [r for r in study['results'] if r['faisable']]
        if ok:
            so = meta.get('owners', owners)
            label = {r['code']: f"{r['code']} — {r['titre']}" for r in ok}
            seen = st.selectbox('Voir une planification étudiée', list(label), format_func=label.get, key='seen_sc')
            r = next(r for r in ok if r['code'] == seen)
            p = pd.DataFrame(r['planning'])
            a, b_, c, d = st.columns(4)
            a.metric('À recruter', r['recrues'])
            b_.metric('TD/TP à distance', f"{r['distance_h'] / 14:.1f} h / groupe")
            c.metric('Jours de présence', r['venues'])
            d.metric('Jours avec 2 séances', r['enchainements'])
            st.caption('Charges : ' + ', '.join(f'{n} {g}' for n, g in r['charges'].items()) + '. ' + r['message'])
            sc_r = next((x for x in scenarios.SCENARIOS if x['code'] == r['scenario']), None)
            if sc_r:
                us = scenarios.slot_usage(p, scenarios.available_for(sc_r))
                st.caption('Créneaux : ' + scenarios.slot_counts(us))
            rc = scenarios.intervenant_recap(p, so, {t['nom']: t['statut'] for t in r.get('team', [])})
            st.dataframe(rc.drop(columns='Dates'), hide_index=True, use_container_width=True)
            with st.expander('Grille par groupe'):
                st.caption(GRID_LEGEND)
                for blk in GROUPS:
                    st.write(f'**{blk}**')
                    st.dataframe(group_grid(p, blk).style.map(color), use_container_width=True, height=380)
            if sc_r:
                with st.expander('Bilan des créneaux'):
                    st.dataframe(us, hide_index=True, use_container_width=True)
            c1, c2, c3 = st.columns(3)
            c1.download_button('Cette planification (CSV)', p.to_csv(index=False, sep=';').encode('utf-8-sig'),
                               f'planning_{seen}.csv', 'text/csv', use_container_width=True)
            c2.download_button('Toutes les planifications (Excel)', scenarios.excel_export(study['results'], so),
                               'planifications_etudiees.xlsx',
                               'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', use_container_width=True)
            if c3.button('Appliquer ces réglages et calculer', use_container_width=True,
                         help='Remplace l’équipe et les réglages de la barre latérale par ceux du scénario.'):
                data = {'team': [t for t in r['team'] if not t['nom'].startswith(RECRUIT)], 'owners': so,
                        'cm_mode': meta.get('cm_mode', cm_mode),
                        'cm_modalite': scenarios.STUDY_CM.get(r.get('cm', 'presentiel'), 'presentiel'),
                        'echange': {'mode': sc_r['mode'], 'lettres': list(sc_r['lettres']), 'midi': True},
                        'blocked': [], 'extras': [], 'excluded_a': [], 'b3': r['b3'] or 'Automatique'}
                load_into_state(data['team'], data, compute=True)

with t_help:
    st.markdown('#### Comment s’en servir')
    st.markdown('Tous les réglages sont dans la **barre latérale**, de haut en bas :\n'
                '1. **👥 Équipe** : groupes de chacun. L’onglet **Synthèse** dit tout de suite si une charge est impossible.\n'
                '2. **🎓 Cours magistraux**, **🔁 Échange**, **📅 Créneaux**, **🚫 Indisponibilités**, **B3** : sous chaque '
                'réglage, une ligne « Effet » indique ce qu’il change (créneaux, paires).\n'
                '3. **Calculer le planning** (en haut). Si un réglage change ensuite, le cadre orange en haut de page dit '
                'ce qui doit être recalculé ; les changements sans effet sur le planning (statut, max) sont signalés à part.\n'
                '4. **📊 Comparaison** : chiffrer plusieurs organisations (recrutements, distanciel, déplacements).')
    st.markdown('#### Glossaire')
    st.dataframe(pd.DataFrame(GLOSSARY, columns=['Terme', 'Sens']), hide_index=True, use_container_width=True)
    st.markdown('#### Ordre des séances')
    st.write(' → '.join(PROGRAM))
