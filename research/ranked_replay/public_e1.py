"""Custodian projection and public-only generator for the three #49 synthetic cases."""
from pathlib import Path

from benchmarks.blind.blindlib.canonical import digest_obj, sha256_hex
from research.amplifier import discovery
from research.relation_evidence.e1_top1_probe import BASE_SEED, MAX_BRIDGES, code_digests
from .freeze import freeze_ranked

PUBLIC_SCHEMA = 'pm725.ranked-replay/synthetic-e1/v1'


def prepare(seeds):
    """Custodian only. Project the answer into opaque symbols, discard both maps."""
    from research.amplifier.replay_bench import _build_e1_cases, anonymize_proof_graph
    if type(seeds) is not int or seeds < 1:
        raise ValueError('positive seed count required')
    cases = _build_e1_cases()
    pack = {'schema': PUBLIC_SCHEMA, 'items': []}
    answers = []
    for offset in range(seeds):
        for index, case in enumerate(cases):
            identity = {'item_id': f'Q{index + 1:03d}', 'seed': BASE_SEED + offset + index}
            hidden = case['nodes'][case['hidden_index']]
            anon = anonymize_proof_graph(available_facts=case['available_facts'], goal=case['goal'],
                                         nodes=[n for n in case['nodes'] if n is not hidden], seed=identity['seed'])
            names = {v: k for k, v in anon['reverse_fact_map'].items()}
            pack['items'].append(identity | {'available_facts': anon['available_facts'], 'goal': anon['goal'],
                                             'nodes': [n.to_dict() for n in anon['nodes']]})
            bridge = {'premises': [names[p] for p in hidden.premises], 'conclusion': names[hidden.conclusion]}
            answers.append(identity | {'family': 'hidden_step', 'hidden': bridge, 'reverse_complete': True})
    return pack, {'pack_sha256': digest_obj(pack), 'answers': answers}


def graph(item):
    return [discovery.TheoremNode(**(n | {'premises': tuple(n['premises']), 'assumptions': tuple(n['assumptions'])}))
            for n in item['nodes']]


def simple_candidate(item, nodes):
    """Visible structure only. Take all dangling facts and a unique unsourced input."""
    known = {d['fact'] for d in discovery.derive_closure(item['available_facts'], nodes).values()}
    consumed = {p for n in nodes for p in n.premises}
    holes = consumed - known - {n.conclusion for n in nodes}
    dangling = sorted(known - consumed - {item['goal']})
    if not dangling or len(holes) != 1:
        return None
    return dict(candidate_id='simple', premises=dangling, conclusion=next(iter(holes)),
                path_node_ids=[n.node_id for n in nodes], v4_trivial_bridge=False, cross_slot_unaligned=False)


def generate(pack, *, k):
    """Only the public projection is an input. Keep search order, even for vetoed routes."""
    if pack['schema'] != PUBLIC_SCHEMA or not 1 <= k <= MAX_BRIDGES:
        raise ValueError('expected synthetic E1 and 1 <= k <= 5')
    rows = []
    for item in pack['items']:
        nodes = graph(item)
        found = discovery.discover_routes(available_facts=item['available_facts'], goal=item['goal'],
                                          nodes=nodes, max_depth=3, max_bridges=MAX_BRIDGES)
        candidates = []
        for route in found['routes']:
            lemma = route.get('bridge_lemma')
            if lemma:
                # #49 produces single-premise routes. Preserve a list if supplied by a future generator.
                premises = lemma['premises'] if 'premises' in lemma else [lemma['premise']]
                candidates.append(dict(candidate_id=route['route_id'], premises=premises,
                                       conclusion=lemma['conclusion'], path_node_ids=route['path_node_ids'],
                                       v4_trivial_bridge=route['v4_trivial_bridge'],
                                       cross_slot_unaligned=route['cross_slot_unaligned']))
        rows.append(dict(item_id=item['item_id'], seed=item['seed'], candidates=candidates,
                         status='answered' if candidates else 'empty', simple=simple_candidate(item, nodes)))
    version = digest_obj({'code': code_digests(), 'generator': sha256_hex(Path(__file__).read_bytes()),
                          'max_depth': 3, 'max_bridges': MAX_BRIDGES})
    return freeze_ranked(pack, rows, k=k, run_id='synthetic-e1', model_id='discover_routes', version_sha256=version)
