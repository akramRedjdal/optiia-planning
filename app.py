import json
from pathlib import Path
import pandas as pd
import streamlit as st
from solver import (CM, CM_MODES, GROUPS, PROGRAM, RECRUIT, allocate, cm_hours, cm_owner, complete_team,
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
    ('Séance', 'Une des 15 séances de 2 h d’un groupe : 4 CM, 6 TD répartis en 10 séances (TD2, TD4, TD5 et TD6 en deux séances), 1 TP, dans l’ordre du programme.'),
    ('Partie 1 / 2', 'Cours 1–2 + TD1–TD3, puis cours 3–4 + TD4–TD6 et TP.'),
    ('Responsable', 'Enseignant qui fait les CM d’une partie et encadre les TD de cette partie.'),
    ('Intervenant', 'Personne qui assure les TD/TP d’un groupe ; un seul par groupe.'),
    ('Paire', 'Un créneau A et le créneau d’une unité voisine qui le suit ou le précède le même jour.'),
    ('Rotation', 'Sur une paire, chaque groupe fait A sur un des deux créneaux et l’unité voisine sur l’autre. '
                 'Un intervenant peut alors enchaîner deux groupes ; rien ne l’impose.'),
    ('Alternance', 'Sur une paire, A prend parfois les deux créneaux (4 h d’affilée pour un groupe) ; l’unité '
                   'voisine les prend autant de fois.'),
    ('Jour de présence', 'Jour où un intervenant vient au moins une fois en présentiel.'),
    ('Renfort à recruter', 'Personne fictive à un groupe, ajoutée pour atteindre 15 groupes.'),
]

st.set_page_config(page_title='Planning des enseignements', layout='wide')


# ---------------------------------------------------------------- état
def load_into_state(team_rows, data, compute=False):
    st.session_state.team_seed = team_rows
    st.session_state.imported = data
    st.session_state.input_version += 1
    st.session_state.result = None
    st.session_state.pop('fingerprint', None)
    st.session_state.pop('approved', None)
    if compute:
        st.session_state.auto_compute = True
    st.rerun()


if 'result' not in st.session_state:
    st.session_state.result = None
if 'input_version' not in st.session_state:
    st.session_state.input_version = 0
if 'team_seed' not in st.session_state:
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
        st.session_state.fingerprint = saved['fingerprint']
if 'study' not in st.session_state:
    try:
        st.session_state.study = scenarios.load()
    except Exception:
        st.session_state.study = None
imp = st.session_state.get('imported', {})
ver = st.session_state.input_version

st.title('Planning des enseignements 2026–2027')
st.caption('Unité A : Optimisation et introduction IA · 14 groupes E3 (2 blocs) + B3 · 15 séances de 2 h par groupe')
status_bar = st.container()
t_team, t_slots, t_plan, t_comp, t_help = st.tabs(
    ['① Équipe', '② Créneaux', '③ Planning', '④ Comparer des scénarios', 'Aide et glossaire'])

# ---------------------------------------------------------------- ① équipe (saisie)
with t_team:
    st.markdown('**Qui fait combien de groupes ?** Modifiez directement le tableau. Les groupes non attribués '
                'sont confiés à des renforts à recruter (un groupe chacun). Un coordinateur peut compter le B3 '
                'dans ses groupes.')
    ed = st.data_editor(
        pd.DataFrame(st.session_state.team_seed), num_rows='dynamic', hide_index=True, key=f'team_{ver}',
        use_container_width=True, column_order=['nom', 'statut', 'groupes', 'max', 'distance'],
        column_config={
            'nom': st.column_config.TextColumn('Intervenant', required=True),
            'statut': st.column_config.SelectboxColumn('Statut', options=STATUSES, required=True),
            'groupes': st.column_config.NumberColumn('Groupes prévus', min_value=0, max_value=15, step=1, required=True),
            'max': st.column_config.NumberColumn('Groupes max acceptés', min_value=0, max_value=15, step=1,
                                                 help='Limite déclarée. Utilisée par la comparaison de scénarios.'),
            'distance': st.column_config.CheckboxColumn('Peut enseigner à distance', default=True)})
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
    status_bar.error(team_error)
    t_team.error(team_error)
    st.stop()
team = complete_team(rows)
positive = [t for t in team if t['groupes'] > 0]
names = [t['nom'] for t in team]
recruits = max(0, 15 - requested)

# ---------------------------------------------------------------- hypothèses (barre latérale)
with st.sidebar:
    st.header('Hypothèses de calcul')
    st.caption('Ces choix s’appliquent au calcul du planning et à l’aperçu de faisabilité.')

    def pick(label, initial, default, key, where=st):
        initial = initial or default
        return where.selectbox(label, names, index=names.index(initial) if initial in names else 0, key=key)

    st.subheader('Cours magistraux')
    saved_owners = imp.get('owners', {})
    cm_mode = imp.get('cm_mode', 'libre' if saved_owners and imp.get('cm_mode') is None else 'partie')
    cm_mode = st.radio('Partage des cours', list(CM_SPLIT), format_func=CM_SPLIT.get, key=f'cm_mode_{ver}',
                       index=list(CM_SPLIT).index(cm_mode) if cm_mode in CM_SPLIT else 0)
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
    cm_mod = imp.get('cm_modalite', 'presentiel')
    cm_mod = st.radio('Modalité des CM', list(CM_MODES), format_func=CM_MODES.get, key=f'cm_mod_{ver}',
                      index=list(CM_MODES).index(cm_mod) if cm_mod in CM_MODES else 0,
                      help='À distance possible : les CM peuvent occuper les créneaux du vendredi (à distance), '
                           'ce qui laisse les créneaux en présentiel aux TD.')

    st.subheader('Échange avec une unité voisine')
    ech = imp.get('echange', {})
    xmode = st.radio('Principe', list(EXCHANGE), format_func=EXCHANGE.get, horizontal=True, key=f'xmode_{ver}',
                     index=list(EXCHANGE).index(ech.get('mode', 'aucun')) if ech.get('mode', 'aucun') in EXCHANGE else 0,
                     help='Rotation : chaque groupe fait A sur un des deux créneaux de la paire. Alternance : A prend '
                          'parfois les deux créneaux (4 h), l’unité voisine autant de fois. Voir l’aide.')
    default_letters = [l for l in ech.get('lettres', ['C']) if l in UNITS and l != 'A']
    if xmode != 'aucun':
        xletters = st.multiselect('Unités voisines', [l for l in UNITS if l != 'A'], default=default_letters,
                                  format_func=lambda l: f'{l} — {UNITS[l]}', key=f'xletters_{ver}')
        lunch = st.checkbox('10h–12h puis 13h–15h comptent comme enchaînés', value=ech.get('midi', True),
                            key=f'xmidi_{ver}')
        st.caption('Simulation : suppose l’accord des unités concernées (en E3ST/FD, celles d’E3ST et d’E3FD).')
    else:
        xletters, lunch = default_letters, ech.get('midi', True)
    echange = {'mode': xmode, 'lettres': sorted(xletters), 'midi': lunch}

    st.subheader('Groupe B3')
    b3opts = ['Automatique'] + [t['nom'] for t in positive]
    b3choice = imp.get('b3', 'Automatique')
    b3choice = st.selectbox('Enseignant du B3', b3opts, key=f'b3_{ver}',
                            index=b3opts.index(b3choice) if b3choice in b3opts else 0)
    b3_fixed = None if b3choice == 'Automatique' else b3choice
shared = False

# ---------------------------------------------------------------- ② créneaux
all_slots = pd.read_csv(ROOT / 'creneaux_toutes_unites.csv')
base = slots()
base_keys = base.bloc + ' | ' + base.id
with t_slots:
    st.markdown('**Sur quels créneaux le calcul peut-il placer les séances ?** Par défaut, les créneaux de l’unité A '
                '(hors semaine de contrôles). Vous pouvez en retirer, en emprunter à d’autres unités ou activer un '
                'échange (barre latérale).')
    with st.expander('Retirer des créneaux A'):
        removable = base_keys[~base.controle].tolist()
        excluded_a = st.multiselect('Créneaux A à ne pas utiliser', removable, key=f'excluded_a_{ver}',
                                    default=[v for v in imp.get('excluded_a', []) if v in removable])
    retained = base[~base_keys.isin(excluded_a)]
    with st.expander('Emprunter des créneaux d’autres unités (à négocier)'):
        st.caption('Simulation : aucun créneau B–F n’est acquis. Pour E3ST/FD, seules les positions communes aux deux '
                   'grilles sont proposées. Publication impossible avec ces créneaux.')
        x = all_slots[(all_slots.unite != 'A') & (~all_slots.controle)].copy()
        common = x[x.filiere == 'E3ST'].merge(x[x.filiere == 'E3FD'], on=['date', 'heure', 'unite', 'distance', 'controle'],
                                              suffixes=('', '_fd'))
        cand = pd.concat([common.assign(bloc='E3ST/FD'), x[x.filiere == 'E3E'].assign(bloc='E3E')], ignore_index=True)
        cand['id'] = cand.date + ' ' + cand.heure.map(lambda h: f'{h:02d}:00')
        cand['paire'] = ''
        cand['regle'] = ''
        cand['label'] = cand.bloc + ' | ' + cand.id + ' | ' + cand.unite + cand.distance.map({True: ' | distance', False: ' | présentiel'})
        extras = st.multiselect('Créneaux à ajouter', cand.label.tolist(), key=f'extras_{ver}',
                                default=[v for v in imp.get('extras', []) if v in set(cand.label)])
        extra_rows = cand[cand.label.isin(extras)][base.columns]
paired = exchange_slots(retained, ''.join(xletters), xmode, lunch)
keys = set(zip(paired.bloc, paired.id))
extra_rows = extra_rows[[k not in keys for k in zip(extra_rows.bloc, extra_rows.id)]]
available = pd.concat([paired, extra_rows], ignore_index=True).sort_values(['date', 'heure']).reset_index(drop=True)


def semester_grid(av, block):
    """Semaines × jours ; chaque case liste les créneaux utilisables (A, voisin apparié, emprunté)."""
    q = av[(av.bloc == block) & ~av.controle.astype(bool)].copy()
    d = pd.to_datetime(q.date)
    q['sem'] = d.dt.isocalendar().week.astype(int)
    q['jour'] = d.dt.dayofweek.map(dict(enumerate(DAYS)))
    q['txt'] = q.heure.map(lambda h: f'{h}h') + ' ' + q.unite + q.paire.ne('').map({True: '↔', False: ''}) + \
        q.distance.map({True: ' (dist.)', False: ''})
    g = q.groupby(['sem', 'jour']).txt.apply(' · '.join).unstack().reindex(columns=DAYS).fillna('')
    monday = {w: (pd.Timestamp('2027-03-01') + pd.Timedelta(weeks=w - 9)).strftime('%d/%m') for w in g.index}
    g.index = [f'S{w} ({monday[w]})' for w in g.index]
    return g.loc[:, (g != '').any()]


with t_slots:
    st.markdown('#### Créneaux utilisables pour le calcul')
    st.caption('A = créneau de l’unité · ↔ = créneau d’une paire (échange) · lettre B–F sans ↔ = créneau emprunté.')
    c1, c2, c3 = st.columns(3)
    for col, b in zip((c1, c2), GROUPS):
        n_a = int(((available.bloc == b) & (available.unite == 'A') & ~available.controle.astype(bool)).sum())
        col.metric(f'{b} : créneaux A', n_a, help='Un groupe a 15 séances : il faut au moins 15 créneaux.')
    c3.metric('Paires d’échange', int(available.loc[available.paire != '', 'paire'].nunique()))
    for b in GROUPS:
        st.write(f'**{b}**')
        st.dataframe(semester_grid(available, b), use_container_width=True)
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

# ---------------------------------------------------------------- ① équipe (indisponibilités, faisabilité, charges)
with t_team:
    with st.expander('Indisponibilités des intervenants'):
        times = sorted(available[~available.controle.astype(bool)].id.unique())
        blocked = []
        for n in names:
            init = [t for nn, t in imp.get('blocked', []) if nn == n and t in times]
            for t in st.multiselect(n, times, default=init, key=f'blocked_{n}_{ver}'):
                blocked.append((n, t))
    check = precheck(team, owners, b3_fixed, blocked, available, cm_mod)
    n_ko = int((check['état'] == 'ko').sum()) if len(check) else 0
    st.markdown('#### Faisabilité des charges (instantané)')
    st.caption('Dans un bloc, tous les groupes ont cours en même temps : un intervenant ne peut pas suivre plus de '
               'groupes que ses créneaux le permettent. Ce contrôle ne remplace pas le calcul, mais évite d’attendre '
               'pour une charge impossible.')
    if n_ko:
        st.error(f'{n_ko} charge(s) impossible(s) avec les hypothèses actuelles.')
    shown = check.assign(**{'': check['état'].map({'ok': '✅', 'b3': '🟡', 'ko': '❌'})})
    st.dataframe(shown[['', 'Intervenant', 'Demandé', 'Possible en E3', 'Explication']], hide_index=True,
                 use_container_width=True)
    over = [t['nom'] for t in rows if t.get('max') is not None and t['groupes'] > t['max']]
    if over:
        st.warning('Charge supérieure au nombre de groupes accepté : ' + ', '.join(over) + '.')

# ---------------------------------------------------------------- paramètres, sauvegarde
settings = {'team': rows, 'owners': owners, 'cm_mode': cm_mode, 'cm_modalite': cm_mod, 'echange': echange,
            'blocked': blocked, 'extras': extras, 'excluded_a': excluded_a, 'b3': b3choice, 'shared': shared}
fp = json.dumps(settings, sort_keys=True, ensure_ascii=False)


def autosave():
    data = dict(settings)
    if st.session_state.get('fingerprint') == fp and st.session_state.result is not None:
        data.update(planning=st.session_state.result.to_dict('records'), mapping=st.session_state.chosen_mapping,
                    chosen_b3=st.session_state.chosen_b3, diagnostic=st.session_state.diagnostic, fingerprint=fp)
    try:
        persistence.save(data)
    except Exception as e:
        st.sidebar.error(f'Sauvegarde impossible : {e}')


autosave()
with st.sidebar:
    st.divider()
    with st.expander('Sauvegarde, import, export'):
        st.caption('Les paramètres sont enregistrés automatiquement sur cet ordinateur.')
        st.download_button('Télécharger les paramètres (JSON)', json.dumps(settings, ensure_ascii=False, indent=2),
                           'scenario.json', 'application/json')
        up = st.file_uploader('Importer des paramètres (JSON)', type='json')
        if up and st.button('Charger ces paramètres'):
            try:
                data = json.load(up)
                load_into_state(data['team'], data)
            except Exception as e:
                st.error(str(e))
        if st.button('Revenir aux valeurs par défaut'):
            persistence.reset()
            load_into_state(default_team(), {})

# ---------------------------------------------------------------- ③ planning
with t_plan:
    c1, c2 = st.columns([1, 3])
    run = c1.button('Calculer le planning', type='primary', use_container_width=True)
    c2.caption('Durée : jusqu’à une minute. Le calcul cherche un planning complet avec le moins de TD à distance, '
               'puis le moins de jours de présence des intervenants.' +
               (' Des charges sont impossibles (onglet ①) : au mieux un planning partiel.' if n_ko else ''))
    if run or st.session_state.pop('auto_compute', False):
        bar = st.progress(0.0, 'Recherche d’un planning complet…')
        result, chosen, chosen_b3, msg = search_planning(team, owners, b3_fixed, blocked, available, seconds=30,
                                                         cm=cm_mod, progress=lambda f, m: bar.progress(f, m))
        if result is None:
            bar.progress(1.0, 'Aucun planning complet : recherche d’un planning partiel…')
            result, chosen, chosen_b3, msg = partial_planning(team, owners, b3_fixed, blocked, available, seconds=20, cm=cm_mod)
        bar.empty()
        st.session_state.result = result
        st.session_state.chosen_mapping = chosen
        st.session_state.chosen_b3 = chosen_b3
        st.session_state.diagnostic = msg
        st.session_state.fingerprint = fp
        st.session_state.pop('approved', None)
        autosave()

fresh = st.session_state.get('fingerprint') == fp
df = st.session_state.result.copy() if fresh and st.session_state.result is not None else None
if df is not None:
    mapping, b3 = st.session_state.chosen_mapping, st.session_state.chosen_b3
    if 'Créneau' not in df:
        df['Créneau'] = 'A'
    if 'Partie' not in df:
        df['Partie'] = [part(PROGRAM.index(k)) for k in df.Séance]
    if 'Responsable' not in df:
        df['Responsable'] = [responsable(owners, b, PROGRAM.index(k)) for b, k in zip(df.Bloc, df.Séance)]
else:
    mapping, b3 = allocate(team, b3_fixed, owners=owners, cm=cm_mod)


def short(n):
    return n.replace(RECRUIT, 'Renfort ') if n.startswith(RECRUIT) else n.split()[0]


def group_grid(df, block):
    """Dates × groupes ; chaque case : séance · intervenant. CM sur tous les groupes du bloc."""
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


with t_plan:
    if not fresh:
        st.info('Paramètres modifiés depuis le dernier calcul : cliquez sur « Calculer le planning ».')
    elif st.session_state.result is None:
        st.warning(st.session_state.diagnostic)
    if df is not None:
        st.success(st.session_state.diagnostic)
        n_exp = len(expected(cm_mod))
        coverage = {g: int(df.Groupes.str.split(' / ').apply(lambda gs: g in gs).sum()) for g in mapping}
        partial = any(v != n_exp for v in coverage.values())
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
                                        'Séances manquantes': ', '.join(PROGRAM[i] for i in expected(cm_mod) if PROGRAM[i] not in set(
                                            df.loc[df.Groupes.str.split(' / ').apply(lambda gs: g in gs), 'Séance']))}
                                       for g, v in coverage.items() if v != n_exp]), hide_index=True)
        vue = st.radio('Affichage', ['Grille par groupe', 'Agenda d’un intervenant', 'Tableau détaillé'], horizontal=True)
        if vue == 'Grille par groupe':
            st.caption('Bleu : CM · vert : TD · orange : TP · 🏠 : à distance · [C], [D]… encadré : séance placée sur '
                       'le créneau d’une autre unité (échange ou emprunt) ; sans mention : créneau A.')
            for blk in GROUPS:
                st.write(f'**{blk}**')
                st.dataframe(group_grid(df, blk).style.map(color), use_container_width=True, height=420)
        elif vue == 'Agenda d’un intervenant':
            who = st.selectbox('Intervenant', sorted(df.Intervenant.unique()))
            ag = df[df.Intervenant == who]
            days_p = ag[ag.Modalité == 'Présentiel'].Date.nunique()
            st.caption(f'{len(ag)} séances · {days_p} jours de présence · {(ag.Modalité == "Distance").sum()} séances à distance')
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
        st.caption('Base pour le mail aux intervenants. Le CSV contient aussi la liste des dates.')
        recap = scenarios.intervenant_recap(df, owners, {t['nom']: t['statut'] for t in team})
        st.dataframe(recap.drop(columns='Dates'), hide_index=True, use_container_width=True)
        st.download_button('Télécharger le récapitulatif (CSV, avec les dates et créneaux)',
                           recap.to_csv(index=False, sep=';').encode('utf-8-sig'), 'recap_intervenants.csv', 'text/csv')
        st.markdown('#### Créneaux utilisés')
        usage = scenarios.slot_usage(df, available, excluded_a)
        st.caption(scenarios.slot_counts(usage) + '. Un créneau A non utilisé ou cédé n’est pas rendu automatiquement '
                   'à la scolarité ; un créneau pris à une autre unité reste à négocier.')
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
        c1, c2 = st.columns(2)
        c1.download_button('Télécharger le planning (CSV)', df.to_csv(index=False, sep=';').encode('utf-8-sig'),
                           'planning_E3_provisoire.csv', 'text/csv', use_container_width=True)
        c2.download_button('Télécharger le bilan des créneaux (CSV)', usage.to_csv(index=False, sep=';').encode('utf-8-sig'),
                           'bilan_creneaux.csv', 'text/csv', use_container_width=True)
        with st.expander('Publier dans Google Sheets'):
            used = set(df.Intervenant)
            tentative = [t['nom'] for t in team if t['nom'] in used and t['statut'] != 'Confirmé']
            exchanged = echange['mode'] != 'aucun'
            reasons = (['planning incomplet'] if partial else []) + (['créneaux empruntés à négocier'] if extras else []) + \
                (['échange de créneaux non validé'] if exchanged else []) + \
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

# ---------------------------------------------------------------- ① équipe (charges)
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
with t_team:
    st.markdown('#### Charges ' + ('du planning calculé' if df is not None else 'prévues (aperçu avant calcul)'))
    st.dataframe(pd.DataFrame(charge), hide_index=True, use_container_width=True)
    st.caption('324 h de service E3 = 308 h TD/TP + 16 h CM. B3 : 22 h réservées, sans dates.')

# ---------------------------------------------------------------- bandeau d'état
with status_bar:
    a, b_, c, d = st.columns(4)
    firm = sum(t['groupes'] for t in rows if t['statut'] in FIRM)
    a.metric('Groupes attribués', f'{requested}/15', help=f'Dont {firm} sous statut coordination/confirmé/volontaire.')
    b_.metric('Renforts à recruter', recruits)
    c.metric('Faisabilité des charges', '❌ à corriger' if n_ko else '✅ possible',
             help='Contrôle instantané, voir onglet ①.')
    state = ('à calculer' if not fresh else 'aucun trouvé' if df is None else 'partiel' if partial else 'complet')
    d.metric('Planning', state)
    hyp = [CM_SPLIT[cm_mode], CM_MODES[cm_mod]] + \
        ([f"{EXCHANGE[xmode]} avec {', '.join(xletters) or '—'}"] if xmode != 'aucun' else []) + \
        ([f'{len(extras)} créneau(x) emprunté(s)'] if extras else []) + ([f'{len(excluded_a)} créneau(x) A retiré(s)'] if excluded_a else [])
    st.caption('Hypothèses : ' + ' · '.join(hyp))

# ---------------------------------------------------------------- ④ comparer
with t_comp:
    st.markdown('**Quelle organisation demande le moins de recrutements, de distanciel et de déplacements ?** '
                'L’étude calcule un planning complet pour chaque combinaison et indique les renforts nécessaires. '
                'Elle part de l’équipe de l’onglet ① (colonne « Groupes max acceptés ») et de la répartition des CM.')
    with st.expander('Scénarios et hypothèses étudiés'):
        for sc in scenarios.SCENARIOS:
            st.markdown(f"**{sc['code']} — {sc['titre']}** : {sc['idee']}")
        st.markdown('**Charges** : coordination 3 groupes (B3 compris) ; autres personnes 1 groupe (V1), jusqu’à 2 (V2) '
                    'ou jusqu’à 4 (V3), dans la limite « Groupes max acceptés ». Charges réduites tant qu’aucun planning '
                    'complet n’est trouvé ; le reste va à des renforts. Indisponibilités et créneaux retirés ignorés.')
    c1, c2 = st.columns([3, 1])
    study_cms = c1.multiselect('Modalités des CM à comparer', list(CM_MODES), default=list(CM_MODES), format_func=CM_MODES.get)
    if c2.button('Lancer l’étude', disabled=not study_cms, use_container_width=True,
                 help='Environ une minute par combinaison.'):
        bar = st.progress(0.0, 'Étude en cours…')
        res = scenarios.run_study(rows, owners, seconds=40, cms=study_cms, progress=lambda f, m: bar.progress(f, f'Calcul : {m}'))
        bar.empty()
        meta = {'team': rows, 'owners': owners, 'cm_mode': cm_mode}
        scenarios.save(res, meta)
        st.session_state.study = {'meta': meta, 'results': res}
    study = st.session_state.study
    if not study:
        st.info('Aucune étude enregistrée. Lancez-la (plusieurs minutes).')
    else:
        meta = study.get('meta', {})
        if [(t.get('nom'), t.get('groupes'), t.get('max')) for t in meta.get('team', [])] != \
                [(t['nom'], t['groupes'], t['max']) for t in rows] or meta.get('owners') != owners:
            st.info('Étude réalisée avec une autre équipe ou une autre répartition des CM : relancez-la pour l’actualiser.')
        summ = scenarios.summary(study['results'])
        if 'À recruter' in summ:
            best = summ['À recruter'] == summ['À recruter'].min()
            st.caption('Lignes surlignées : le moins de renforts à recruter.')
            st.dataframe(summ.style.apply(lambda r: ['background-color:#e8f5e9' if best[r.name] else '' for _ in r], axis=1),
                         hide_index=True, use_container_width=True)
        else:
            st.dataframe(summ, hide_index=True, use_container_width=True)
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
            rc = scenarios.intervenant_recap(p, so, {t['nom']: t['statut'] for t in r.get('team', [])})
            st.dataframe(rc.drop(columns='Dates'), hide_index=True, use_container_width=True)
            sc_r = next((x for x in scenarios.SCENARIOS if x['code'] == r['scenario']), None)
            if sc_r:
                us = scenarios.slot_usage(p, scenarios.available_for(sc_r))
                st.caption('Créneaux : ' + scenarios.slot_counts(us))
                with st.expander('Bilan des créneaux de cette planification'):
                    st.dataframe(us, hide_index=True, use_container_width=True)
            with st.expander('Grille par groupe de cette planification'):
                for blk in GROUPS:
                    st.write(f'**{blk}**')
                    st.dataframe(group_grid(p, blk).style.map(color), use_container_width=True, height=380)
            c1, c2, c3 = st.columns(3)
            c1.download_button('Cette planification (CSV)', p.to_csv(index=False, sep=';').encode('utf-8-sig'),
                               f'planning_{seen}.csv', 'text/csv', use_container_width=True)
            c2.download_button('Toutes les planifications (Excel)', scenarios.excel_export(study['results'], so),
                               'planifications_etudiees.xlsx',
                               'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', use_container_width=True)
            if c3.button('Reprendre ce scénario dans l’onglet ③', use_container_width=True,
                         help='Remplace l’équipe et les hypothèses actuelles par celles du scénario, puis calcule.'):
                sc = next(x for x in scenarios.SCENARIOS if x['code'] == r['scenario'])
                data = {'team': [t for t in r['team'] if not t['nom'].startswith(RECRUIT)], 'owners': so,
                        'cm_mode': meta.get('cm_mode', cm_mode), 'cm_modalite': r.get('cm', 'presentiel'),
                        'echange': {'mode': sc['mode'], 'lettres': list(sc['lettres']), 'midi': True},
                        'blocked': [], 'extras': [], 'excluded_a': [], 'b3': r['b3'] or 'Automatique'}
                load_into_state(data['team'], data, compute=True)

# ---------------------------------------------------------------- aide
with t_help:
    st.markdown('#### Comment s’en servir')
    st.markdown('1. **① Équipe** : saisir les groupes de chacun ; le contrôle de faisabilité dit tout de suite si une '
                'charge est impossible.\n'
                '2. **Barre latérale** : choisir qui fait les CM, leur modalité, un éventuel échange de créneaux.\n'
                '3. **② Créneaux** : vérifier les créneaux utilisables ; en retirer ou en emprunter.\n'
                '4. **③ Planning** : calculer, lire la grille, exporter le récapitulatif pour les mails.\n'
                '5. **④ Comparer** : chiffrer plusieurs organisations (recrutements, distanciel, déplacements).')
    st.markdown('#### Glossaire')
    st.dataframe(pd.DataFrame(GLOSSARY, columns=['Terme', 'Sens']), hide_index=True, use_container_width=True)
    st.markdown('#### Ordre des séances')
    st.write(' → '.join(PROGRAM))
