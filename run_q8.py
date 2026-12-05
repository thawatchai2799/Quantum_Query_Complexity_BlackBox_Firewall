"""Q8: independent numerical checks of the adversary bounds, executed algorithms, and resource tables.

Q8a  The positive-weight adversary value ADV of identification tasks is computed numerically, without
     using any proof of the paper, from the minimax characterisation of Spalek and Szegedy:

         ADV = 1 / max_p min_{i != j} sum_{h : pi_i(h) != pi_j(h)} sqrt(p_i(h) p_j(h)),

     where p_1, ..., p_n are probability distributions over the headers. The inner function is concave,
     so the maximisation is a convex (second-order cone) program, solved with CVXPY. The result is compared
     with the value (n - 1)/sqrt(a(n - a)) of Proposition 1, where a is the separation number, and for
     ordered search with the bound (2/pi)(H_W - 1) of Fact 9. Families:
       hidden rule (n = N), hidden corner H(n), the k-field family F(n, k) of Proposition 1(e),
       ordered search OS_W (a boundary in a field of width W), and random families without symmetry.
     For the small families the optimal deterministic classical query count (depth of an optimal decision
     tree) is also computed by exhaustive search and compared with Proposition 1(b).

Q8b  Algorithms executed on compiled first-match rule lists (no closed forms):
       - the k-field family F(n, k) with n = 256: the classical group algorithm and the quantum algorithm
         (Grover over groups, state-vector simulation, then binary search in the group);
       - equal number of rules, different overlap: the hidden-corner family H(n) (2n + 1 rules) against a
         disjoint list D(n) with the same number of rules, re-localising one rule with a fixed corner and a
         known witness, by the best classical strategies, for every hidden position.

Q8c  Memory of an explicit state-vector simulation and the coherent-query budget of present hardware.

Writes results/Q8_adversary_checks.csv, results/Q8_algorithms.csv, results/Q8_resources.csv.
Needs CVXPY (pip install cvxpy). Runs in about one minute.
"""
import csv
import itertools
import math
import random
from functools import lru_cache

import numpy as np

from qfa.paths import ensure_dirs

try:
    import cvxpy as cp
    HAVE_CVXPY = True
except Exception:  # ImportError or solver problems
    HAVE_CVXPY = False


# ----------------------------------------------------------------------------- families
def family_hidden_rule(n):
    """n candidates over n headers; candidate i accepts header i only (one hidden single-header rule)."""
    return np.eye(n, dtype=int)


def family_kfield(n, k):
    """F(n, k): headers are k-tuples of field values in {0..n-1}; candidate i adds the k rules
    'accept if field j == i' (j = 1..k) to the deny-all policy, so it accepts h iff i occurs in h."""
    headers = list(itertools.product(range(n), repeat=k))
    return np.array([[1 if i in h else 0 for h in headers] for i in range(n)], dtype=int)


def hidden_corner_rules(n, W):
    """The 2n known covering rules and the n candidate rules R = D_k of the hidden-corner family H(n)
    in a W x W field, with corners (a_k, c_k) = (k, n + 1 - k), k = 1..n (an antichain, all >= 1)."""
    corners = [(k, n + 1 - k) for k in range(1, n + 1)]
    known = []
    for (a, c) in corners:
        known.append(((0, a - 1), (0, c)))      # [0, a-1] x [0, c]
        known.append(((0, a), (0, c - 1)))      # [0, a] x [0, c-1]
    candidates = [((0, a), (0, c)) for (a, c) in corners]
    return known, candidates, corners


def in_box(h, box):
    return all(lo <= x <= hi for x, (lo, hi) in zip(h, box))


def first_match(rules, default, h):
    """rules: list of (box, action); first matching rule decides, otherwise the default action."""
    for box, act in rules:
        if in_box(h, box):
            return act
    return default


def family_hidden_corner(n, W=None):
    """Membership matrix of H(n): rows are the n members, compiled as first-match rule lists
    (R placed last, accept = 1, default deny = 0), columns are all W*W headers."""
    W = W or (n + 2)
    known, candidates, _ = hidden_corner_rules(n, W)
    headers = list(itertools.product(range(W), repeat=2))
    rows = []
    for R in candidates:
        rules = [(b, 1) for b in known] + [(R, 1)]
        rows.append([first_match(rules, 0, h) for h in headers])
    return np.array(rows, dtype=int)


def family_ordered_search(W):
    """OS_W: candidate b in 1..W, header i in 1..W, x_i = 1 iff i >= b (a boundary in one field)."""
    return np.array([[1 if i >= b else 0 for i in range(1, W + 1)] for b in range(1, W + 1)], dtype=int)


def family_random(n, N, rng):
    """n distinct random rows over N headers (no symmetry)."""
    rows = set()
    while len(rows) < n:
        rows.add(tuple(int(b) for b in rng.integers(0, 2, N)))
    return np.array(sorted(rows), dtype=int)


# ----------------------------------------------------------------------------- quantities
def separation_number(F):
    n = F.shape[0]
    ah = F.sum(axis=0)
    return int(np.max(np.minimum(ah, n - ah)))


def prop1_value(n, a):
    return (n - 1) / math.sqrt(a * (n - a))


def adversary_minimax(F):
    """Positive-weight adversary value by the convex minimax program (see module docstring)."""
    n, N = F.shape
    P = cp.Variable((n, N), nonneg=True)
    t = cp.Variable()
    cons = [cp.sum(P, axis=1) == 1]
    for i, j in itertools.combinations(range(n), 2):
        H = np.where(F[i] != F[j])[0]
        s = cp.Variable(len(H))
        x, y = P[i, H], P[j, H]
        # s_h <= sqrt(x_h y_h)  <=>  || (2 s_h, x_h - y_h) || <= x_h + y_h
        cons += [cp.SOC(x + y, cp.vstack([2 * s, x - y]), axis=0), cp.sum(s) >= t]
    prob = cp.Problem(cp.Maximize(t), cons)
    try:
        prob.solve(solver="CLARABEL")
    except Exception:
        prob.solve(solver="SCS", eps=1e-9)
    return 1.0 / float(t.value)


def optimal_decision_tree_depth(F):
    """Exact worst-case number of membership queries of the best deterministic classical algorithm."""
    n, N = F.shape
    cols = [frozenset(np.where(F[:, h] == 1)[0]) for h in range(N)]

    @lru_cache(maxsize=None)
    def depth(S):
        if len(S) <= 1:
            return 0
        best = None
        for A in cols:
            S1 = S & A
            if 0 < len(S1) < len(S):
                d = 1 + max(depth(S1), depth(S - S1))
                if best is None or d < best:
                    best = d
        return best

    return depth(frozenset(range(n)))


def harmonic(W):
    return sum(1.0 / k for k in range(1, W + 1))


# ----------------------------------------------------------------------------- Q8a
def q8a(rng):
    rows = []

    def add(name, params, F, compare="prop1", tree=False):
        n = F.shape[0]
        a = separation_number(F)
        adv = adversary_minimax(F)
        p1 = prop1_value(n, a)
        rec = dict(exp="Q8a", family=name, params=params, n=n, headers=F.shape[1], a=a,
                   adv_numeric="%.6f" % adv, prop1_bound="%.6f" % p1,
                   ratio="%.6f" % (adv / p1), fact9_bound="", classical_opt_depth="",
                   classical_prop1b="%d" % max(math.ceil(math.log2(n)), math.ceil((n - 1) / a)))
        if compare == "os":
            rec["fact9_bound"] = "%.6f" % (2.0 * (harmonic(n) - 1) / math.pi)
        if tree:
            rec["classical_opt_depth"] = str(optimal_decision_tree_depth(F))
        rows.append(rec)
        print("  %-14s %-10s n=%3d a=%3d ADV=%.5f  Prop1=%.5f %s %s" % (
            name, params, n, a, adv, p1,
            ("Fact9=" + rec["fact9_bound"]) if rec["fact9_bound"] else "",
            ("tree=" + rec["classical_opt_depth"]) if rec["classical_opt_depth"] else ""))

    for n in (4, 6, 8, 12, 16):
        add("hidden_rule", "N=%d" % n, family_hidden_rule(n), tree=(n <= 12))
    for n in (3, 4, 5, 6, 7):
        add("hidden_corner", "n=%d" % n, family_hidden_corner(n), tree=True)
    for n, k in [(6, 2), (8, 2), (8, 3), (9, 2), (10, 2), (10, 3), (12, 2), (8, 4)]:
        add("k_field", "n=%d,k=%d" % (n, k), family_kfield(n, k), tree=(n <= 10))
    for W in (4, 8, 12, 16, 24, 32):
        add("ordered_search", "W=%d" % W, family_ordered_search(W), compare="os", tree=(W <= 16))
    for r in range(20):
        n = int(rng.integers(5, 9))
        N = int(rng.integers(8, 13))
        add("random", "seed%d" % r, family_random(n, N, rng), tree=True)
    return rows


# ----------------------------------------------------------------------------- Q8b
def kfield_member_oracle(n, k, hidden):
    """Compiled first-match list of candidate 'hidden' in F(n, k): k accept rules, default deny."""
    rules = []
    for j in range(k):
        box = tuple((hidden, hidden) if jj == j else (0, n - 1) for jj in range(k))
        rules.append((box, 1))
    return lambda h: first_match(rules, 0, h)


def kfield_header(values, k):
    """A header whose k fields carry the given values (repeated to fill k fields)."""
    values = list(values)
    return tuple(values[j % len(values)] for j in range(k))


def kfield_classical(n, k, oracle):
    """Probe the groups {0..k-1}, {k..2k-1}, ... one header each; then binary search in the group."""
    q = 0
    groups = [list(range(s, min(s + k, n))) for s in range(0, n, k)]
    found = groups[-1]
    for g in groups[:-1]:
        q += 1
        if oracle(kfield_header(g, k)):
            found = g
            break
    while len(found) > 1:
        half = found[: len(found) // 2]
        q += 1
        found = half if oracle(kfield_header(half, k)) else found[len(found) // 2:]
    return found[0], q


def kfield_quantum(n, k, hidden):
    """Grover over the G = ceil(n/k) groups (explicit state vector, marked group = the one containing
    'hidden'), k* = floor(pi/4 sqrt(G)) iterations, then a classical binary search in the measured group.
    Returns (success probability, number of oracle calls)."""
    G = math.ceil(n / k)
    marked = hidden // k
    s = np.ones(G) / math.sqrt(G)
    psi = s.copy()
    kstar = int(math.floor(math.pi / 4 * math.sqrt(G)))
    for _ in range(kstar):
        psi[marked] *= -1.0
        psi = 2.0 * s * (s @ psi) - psi
    p_group = psi[marked] ** 2
    size = len(range(marked * k, min(marked * k + k, n)))
    calls = kstar + 1 + math.ceil(math.log2(size)) if size > 1 else kstar + 1  # +1 verifying query
    return p_group, calls


def disjoint_rules(n, W):
    """D(n): 2n known, pairwise disjoint single-header accept rules in the two top rows, and the rule
    R = [0,x] x [0,y] with x, y unknown in [0, W-3]; R is disjoint from the known rules. Same number of
    rules as H(n) (needs 2n <= 2W)."""
    assert 2 * n <= 2 * W
    known = [((j % W, j % W), (W - 1 - j // W, W - 1 - j // W)) for j in range(2 * n)]
    return known


def relocalise_disjoint(n, W, x, y):
    """Classical: binary search along y = 0 for x and along x = 0 for y (fixed corner (0,0), witness (0,0))."""
    known = disjoint_rules(n, W)
    rules = [(b, 1) for b in known] + [(((0, x), (0, y)), 1)]
    q = 0

    def in_R(h):
        nonlocal q
        q += 1
        return first_match(rules, 0, h) == 1 and not any(in_box(h, b) for b in known)

    lo, hi = 0, W - 3               # largest x' with (x', 0) in R
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if in_R((mid, 0)):
            lo = mid
        else:
            hi = mid - 1
    xf = lo
    lo, hi = 0, W - 3
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if in_R((0, mid)):
            lo = mid
        else:
            hi = mid - 1
    return (xf, lo) == (x, y), q


def relocalise_corner(n, W, kstar):
    """Classical on H(n): probe the corner headers one by one (the best strategy by Theorem 8)."""
    known, candidates, corners = hidden_corner_rules(n, W)
    rules = [(b, 1) for b in known] + [(candidates[kstar], 1)]
    q = 0
    for k, c in enumerate(corners[:-1]):
        q += 1
        if first_match(rules, 0, c):
            return k == kstar, q
    return (n - 1) == kstar, q


def q8b():
    rows = []
    n = 256
    for k in (1, 2, 4, 8, 16, 32):
        worst_c = 0
        ok = True
        for hidden in range(n):
            got, q = kfield_classical(n, k, kfield_member_oracle(n, k, hidden))
            ok &= (got == hidden)
            worst_c = max(worst_c, q)
        p, calls = kfield_quantum(n, k, hidden=0)
        rows.append(dict(exp="Q8b", task="k_field", n=n, k=k, rules_per_candidate=k,
                         classical_worst=worst_c, classical_all_correct=int(ok),
                         classical_lower_prop1b="%.2f" % ((n - 1) / k),
                         quantum_calls=calls, quantum_success="%.4f" % p,
                         quantum_lower_adv="%.3f" % prop1_value(n, k), W="", rules="", hidden_positions=""))
        print("  k-field n=%d k=%2d: classical worst %3d (all correct %s, Prop1(b) %.1f); "
              "quantum %3d calls, success %.4f (ADV %.2f)" % (n, k, worst_c, ok, (n - 1) / k, calls, p,
                                                             prop1_value(n, k)))
    W = 64
    for n in (4, 8, 16, 32, 62):
        if n > W - 2:
            continue
        # hidden corner
        worst_h, okh = 0, True
        for kstar in range(n):
            ok, q = relocalise_corner(n, W, kstar)
            okh &= ok
            worst_h = max(worst_h, q)
        # disjoint list with the same number of rules, every hidden position (x, y)
        worst_d, okd = 0, True
        for x in range(W - 2):
            for y in range(W - 2):
                ok, q = relocalise_disjoint(n, W, x, y)
                okd &= ok
                worst_d = max(worst_d, q)
        rows.append(dict(exp="Q8b", task="equal_rules", n=n, k="", rules_per_candidate="",
                         classical_worst=worst_h, classical_all_correct=int(okh),
                         classical_lower_prop1b="", quantum_calls="", quantum_success="",
                         quantum_lower_adv="%.3f" % math.sqrt(n - 1), W=W, rules=2 * n + 1,
                         hidden_positions=n))
        rows.append(dict(exp="Q8b", task="equal_rules_disjoint", n=n, k="", rules_per_candidate="",
                         classical_worst=worst_d, classical_all_correct=int(okd),
                         classical_lower_prop1b="", quantum_calls="", quantum_success="",
                         quantum_lower_adv="", W=W, rules=2 * n + 1, hidden_positions=(W - 2) ** 2))
        print("  %2d+1 rules, W=%d: hidden corner %3d queries (correct %s); disjoint list %2d queries "
              "over %d positions (correct %s)" % (2 * n, W, worst_h, okh, worst_d, (W - 2) ** 2, okd))
    return rows


# ----------------------------------------------------------------------------- Q8c
def q8c():
    rows = []
    for label, q in [("E1 largest state vector", 14), ("one qubit per header bit, N=2^20", 21),
                     ("N=2^30", 31), ("N=2^40", 41), ("IPv4 five-tuple, N=2^104", 105),
                     ("IPv6 five-tuple, N=2^296", 297)]:
        b = 16.0 * 2.0 ** q
        rows.append(dict(exp="Q8c", item="statevector", label=label, qubits=q, bytes="%.3e" % b,
                         tau_s="", t_call_s="", calls_budget="", N_max="", log2_N_max=""))
    for label, tau, tcall in [("transmon, T1 = 1.68 ms, 1 us per oracle call", 1.68e-3, 1e-6),
                              ("transmon, T1 = 1.68 ms, 10 us per oracle call", 1.68e-3, 1e-5),
                              ("trapped ion, 5500 s, 10 ms per oracle call", 5500.0, 1e-2),
                              ("trapped ion, 5500 s, 100 ms per oracle call", 5500.0, 1e-1)]:
        K = tau / tcall
        Nmax = (4.0 * K / math.pi) ** 2
        rows.append(dict(exp="Q8c", item="coherence", label=label, qubits="", bytes="", tau_s=tau,
                         t_call_s=tcall, calls_budget="%.3e" % K, N_max="%.3e" % Nmax,
                         log2_N_max="%.1f" % math.log2(Nmax)))
    for label, logN in [("IPv4, N=2^104", 104), ("IPv6, N=2^296", 296)]:
        calls = math.pi / 4 * 2.0 ** (logN / 2)
        rows.append(dict(exp="Q8c", item="grover_calls_needed", label=label, qubits="", bytes="",
                         tau_s="", t_call_s="", calls_budget="%.3e" % calls, N_max="",
                         log2_N_max=str(logN)))
    for r in rows:
        print("  ", {k: v for k, v in r.items() if v not in ("", None)})
    return rows


def write(path, rows):
    keys = []
    for r in rows:
        for k in r:
            if k not in keys:
                keys.append(k)
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        for r in rows:
            w.writerow(r)
    print("wrote", path)


if __name__ == "__main__":
    results, _ = ensure_dirs()
    rng = np.random.default_rng(20261205)
    random.seed(20261205)
    if HAVE_CVXPY:
        print("Q8a: numerical adversary values")
        write(results / "Q8_adversary_checks.csv", q8a(rng))
    else:
        print("Q8a skipped: CVXPY is not installed (pip install cvxpy)")
    print("Q8b: executed algorithms")
    write(results / "Q8_algorithms.csv", q8b())
    print("Q8c: resources")
    write(results / "Q8_resources.csv", q8c())
