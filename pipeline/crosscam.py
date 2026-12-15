"""Cross-camera de-duplication: give one global ID to a person seen by several cameras (M7).

Each camera already tracks people on its own (ByteTrack in the workers). The matcher only joins those local
tracks, using two kinds of evidence:

  * Overlapping views: two cameras that see the same floor see a person at the same place at the same time.
    Every time step, for each pair of overlapping cameras, a Hungarian assignment pairs their floor points
    (pairs further apart than gate_m are not allowed). Each pairing is a vote "track A is track B". Two tracks are
    joined once they have min_votes votes and agree at least min_agree of the times both were seen close-ish.
    Hungarian matters in a crowd: nearest-neighbour would let one person "match" two people standing together.

  * Gaps between cameras: nobody sees the person in between, so place and time are not enough. A topology says
    which camera's area leads to which, and a transit window says how long the walk can take. Within that,
    candidates are scored by appearance (ReID embedding from a few good crops) and by where the person should
    reappear given the direction they left in. This decision waits until the transit window has closed: the
    global ID of a gap crossing is only final then, and that delay is what the 15-minute report has to wait for.

Two rules keep joins sane (cannot-link):
  * two tracks from the same camera that were alive at the same time are two people;
  * two groups are not joined if any of their members were clearly apart (> far_m) more often than together.

Why join tracks and not raw detections: workers already do the per-camera tracking, so the matcher only needs
small floor points (a few bytes per person per half-second), which is cheap for 30 cameras on one box.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import linear_sum_assignment

Key = tuple  # (cam, local track id)


@dataclass
class Track:
    cam: int
    lid: object
    first_t: float
    last_t: float
    pts: list = field(default_factory=list)      # (t, x, y) floor metres
    emb: np.ndarray | None = None                 # appearance, for gap matching (unit vector)
    ended: bool = False
    gap_done: bool = False                        # its successor search has been decided
    stitch_done: bool = False
    entry_cam: int | None = None                  # camera it was first seen on (= cam for a local track)

    def __post_init__(self):
        if self.entry_cam is None:
            self.entry_cam = self.cam

    def velocity(self, span_s: float = 2.0) -> np.ndarray:
        """Floor velocity (m/s) over the last span_s seconds of the track."""
        if len(self.pts) < 2:
            return np.zeros(2)
        t_end = self.pts[-1][0]
        recent = [p for p in self.pts if p[0] >= t_end - span_s]
        if len(recent) < 2:
            recent = self.pts[-2:]
        (t0, x0, y0), (t1, x1, y1) = recent[0], recent[-1]
        return np.array([x1 - x0, y1 - y0]) / max(t1 - t0, 1e-6)


class CrossCamMatcher:
    def __init__(self, overlaps: dict[int, set[int]] | None = None, gate_m: float = 1.0, far_m: float = 2.0,
                 min_votes: int = 3, min_agree: float = 0.6, end_after_s: float = 2.0,
                 topology: dict[int, set[int]] | None = None, max_transit_s: float = 12.0,
                 max_pred_err_m: float = 2.0, reid_max: float | None = 0.5, use_reid: bool = True,
                 reid_weight: float = 1.0, stitch_s: float = 2.0, stitch_m: float = 1.0):
        self.overlaps = overlaps or {}
        self.gate_m, self.far_m = gate_m, far_m
        self.min_votes, self.min_agree = min_votes, min_agree
        self.end_after_s = end_after_s
        self.topology = topology or {}          # cam -> cams whose area a person can walk into next (no overlap)
        self.max_transit_s, self.max_pred_err_m = max_transit_s, max_pred_err_m
        self.reid_max, self.use_reid, self.reid_weight = reid_max, use_reid, reid_weight
        self.stitch_s, self.stitch_m = stitch_s, stitch_m   # 0 = no stitching

        self.tracks: dict[Key, Track] = {}
        self.parent: dict[Key, Key] = {}
        self.members: dict[Key, list[Key]] = {}           # root -> member keys
        self.votes = defaultdict(lambda: [0, 0])           # (ka, kb) sorted -> [together, apart]
        self.now = None
        self.merges = {"overlap": 0, "stitch": 0, "gap": 0}
        self.refused = {"same_camera": 0, "apart": 0}
        self.merge_delay_s: list[float] = []               # how long after both tracks existed the join happened
        self._nums: dict[Key, int] = {}                     # track -> number, in order of first appearance
        self._next_num = 1

    # ---------- union-find over local tracks
    def find(self, k: Key) -> Key:
        while self.parent[k] != k:
            self.parent[k] = self.parent[self.parent[k]]
            k = self.parent[k]
        return k

    def _can_join(self, ra: Key, rb: Key) -> bool:
        A, B = self.members[ra], self.members[rb]
        for ka in A:
            ta = self.tracks[ka]
            for kb in B:
                tb = self.tracks[kb]
                if ta.cam == tb.cam and ta.first_t <= tb.last_t and tb.first_t <= ta.last_t:
                    self.refused["same_camera"] += 1
                    return False
                v = self.votes.get(_pair(ka, kb))
                if v and v[1] >= self.min_votes and v[1] > v[0]:
                    self.refused["apart"] += 1
                    return False
        return True

    def _group_votes(self, ra: Key, rb: Key) -> tuple[int, int]:
        together = apart = 0
        for ka in self.members[ra]:
            for kb in self.members[rb]:
                v = self.votes.get(_pair(ka, kb))
                if v:
                    together += v[0]
                    apart += v[1]
        return together, apart

    def _join(self, ka: Key, kb: Key, kind: str) -> bool:
        ra, rb = self.find(ka), self.find(kb)
        if ra == rb:
            return False
        if not self._can_join(ra, rb):
            return False
        if len(self.members[ra]) < len(self.members[rb]):
            ra, rb = rb, ra
        self.parent[rb] = ra
        self.members[ra] += self.members.pop(rb)
        self.merges[kind] += 1
        return True

    # ---------- input
    def step(self, t: float, obs: list[tuple]):
        """One time step: obs = [(cam, local_id, x_m, y_m[, sigma_m]), ...], at most one point per track."""
        self.now = t
        by_cam: dict[int, list] = defaultdict(list)
        for cam, lid, x, y, *_ in obs:
            k = (cam, lid)
            tr = self.tracks.get(k)
            if tr is None:
                tr = self.tracks[k] = Track(cam, lid, t, t)
                self.parent[k] = k
                self.members[k] = [k]
                self._nums[k] = self._next_num
                self._next_num += 1
            tr.last_t = t
            tr.ended = False
            tr.pts.append((t, x, y))
            by_cam[cam].append((k, x, y))

        changed = set()
        cams = sorted(by_cam)
        for i, a in enumerate(cams):
            for b in cams[i + 1:]:
                if b not in self.overlaps.get(a, ()):
                    continue
                PA, PB = by_cam[a], by_cam[b]
                D = np.linalg.norm(np.array([[p[1], p[2]] for p in PA])[:, None, :]
                                   - np.array([[p[1], p[2]] for p in PB])[None, :, :], axis=2)
                C = np.where(D <= self.gate_m, D, 1e6)
                rows, cols = linear_sum_assignment(C)
                matched = {(r, c) for r, c in zip(rows, cols) if D[r, c] <= self.gate_m}
                for r, c in matched:
                    pk = _pair(PA[r][0], PB[c][0])
                    self.votes[pk][0] += 1
                    changed.add(pk)
                for r in range(len(PA)):
                    for c in range(len(PB)):
                        if (r, c) not in matched and D[r, c] > self.far_m:
                            pk = _pair(PA[r][0], PB[c][0])
                            if pk in self.votes:
                                self.votes[pk][1] += 1

        # Evidence is pooled per group, not per track: a person whose track on camera A broke into short pieces
        # (stitched or joined already) still adds up votes against camera B. Strongest evidence first.
        group_pairs = {}
        for pk in changed:
            ra, rb = self.find(pk[0]), self.find(pk[1])
            if ra != rb:
                group_pairs[_pair(ra, rb)] = pk
        scored = [(self._group_votes(ra, rb), pk) for (ra, rb), pk in group_pairs.items()]
        for (together, apart), pk in sorted(scored, key=lambda s: -s[0][0]):
            if together >= self.min_votes and together / (together + apart) >= self.min_agree:
                if self._join(pk[0], pk[1], "overlap"):
                    ta, tb = self.tracks[pk[0]], self.tracks[pk[1]]
                    self.merge_delay_s.append(t - max(ta.first_t, tb.first_t))

        for k, tr in self.tracks.items():
            if not tr.ended and t - tr.last_t > self.end_after_s:
                tr.ended = True
        if self.stitch_s:
            self._stitch(final=False)
        if self.topology:
            self._match_gaps(final=False)

    def set_embedding(self, cam: int, lid, emb: np.ndarray):
        tr = self.tracks.get((cam, lid))
        if tr is not None and emb is not None and len(emb):
            e = np.asarray(emb, dtype=np.float32).reshape(-1, np.asarray(emb).shape[-1]).mean(axis=0)
            tr.emb = e / (np.linalg.norm(e) + 1e-9)

    def finish(self):
        for tr in self.tracks.values():
            tr.ended = True
        if self.stitch_s:
            self._stitch(final=True)
        if self.topology:
            self._match_gaps(final=True)

    # ---------- broken tracks
    def _stitch(self, final: bool):
        """Re-join a track that broke: it ended, and a new one started close to where it was heading, within
        stitch_s, on the same camera or one that overlaps it. Per-camera trackers break people into pieces at
        occlusions and ID switches (badly at low frame rates); each piece would otherwise count as a person."""
        ready = [k for k, tr in self.tracks.items() if not tr.stitch_done
                 and (final or self.now - tr.last_t > max(self.stitch_s, self.end_after_s))]
        if not ready:
            return
        t_lo = min(self.tracks[k].last_t for k in ready)
        t_hi = max(self.tracks[k].last_t for k in ready) + self.stitch_s
        cands = [k for k, tr in self.tracks.items() if t_lo < tr.first_t <= t_hi]
        cost = {}
        for ka in ready:
            A = self.tracks[ka]
            A.stitch_done = True
            near = self._stitch_near(A)
            exit_pt, vel = np.array(A.pts[-1][1:]), A.velocity()
            for kb in cands:
                B = self.tracks[kb]
                dt = B.first_t - A.last_t
                if (near is not None and B.entry_cam not in near) or not (0 < dt <= self.stitch_s) \
                        or self.find(kb) == self.find(ka):
                    continue
                err = np.linalg.norm(exit_pt + vel * dt - np.array(B.pts[0][1:]))
                if err <= self.stitch_m * (1 + dt / 2):
                    cost[(ka, kb)] = err
        for ka, kb in _assign(cost):
            self._join(ka, kb, "stitch")

    def _stitch_near(self, A: Track):
        return {A.cam} | set(self.overlaps.get(A.cam, ()))

    # ---------- gaps
    def _cluster_span(self, root: Key) -> tuple[float, float]:
        ts = [self.tracks[k] for k in self.members[root]]
        return min(t.first_t for t in ts), max(t.last_t for t in ts)

    def _match_gaps(self, final: bool):
        """Decide successors for ended tracks whose transit window has closed (or everything, at the end)."""
        ready = [k for k, tr in self.tracks.items()
                 if tr.ended and not tr.gap_done and self.topology.get(tr.cam)
                 and (final or self.now - tr.last_t > self.max_transit_s)]
        if not ready:
            return
        t_lo = min(self.tracks[k].last_t for k in ready)
        t_hi = max(self.tracks[k].last_t for k in ready) + self.max_transit_s
        cands = [k for k, tr in self.tracks.items() if t_lo < tr.first_t <= t_hi]
        cost = {}
        for ka in ready:
            A = self.tracks[ka]
            ra = self.find(ka)
            _, a_end = self._cluster_span(ra)
            if A.last_t < a_end - 1e-6:
                continue           # the person is still seen elsewhere after this track ended: not a gap exit
            exit_pt, vel = np.array(A.pts[-1][1:]), A.velocity()
            for kb in cands:
                B = self.tracks[kb]
                if B.entry_cam not in self.topology[A.cam]:
                    continue
                dt = B.first_t - A.last_t
                if not (0 < dt <= self.max_transit_s):
                    continue
                rb = self.find(kb)
                if rb == ra:
                    continue
                b_start, _ = self._cluster_span(rb)
                if b_start < B.first_t - 1e-6:
                    continue       # B's group was already seen before B appeared: B is not a fresh entry
                entry = np.array(B.pts[0][1:])
                pred = exit_pt + vel * dt
                # allowed error grows with the time unseen (people change speed and direction)
                err = np.linalg.norm(pred - entry) / (self.max_pred_err_m * (1 + dt / 6))
                if err > 1:
                    continue
                c = err
                if self.use_reid:
                    if A.emb is None or B.emb is None:
                        # no usable crop (always occluded or cut by the frame edge): place and time only,
                        # at a price, so a pair *with* matching appearance wins
                        c = self.reid_weight * (self.reid_max if self.reid_max is not None else 0.5) + 0.5 * err
                    else:
                        d = 1 - float(A.emb @ B.emb)
                        if self.reid_max is not None and d > self.reid_max:
                            continue
                        c = self.reid_weight * d + 0.5 * err
                cost[(ka, kb)] = c
        for ka in ready:
            self.tracks[ka].gap_done = True
        for ka, kb in _assign(cost):
            if self._join(ka, kb, "gap"):
                self.merge_delay_s.append(self.now - self.tracks[kb].first_t)

    def prune(self, before_t: float) -> int:
        """Forget groups that are finished: every member ended before before_t and its gap search is decided.
        A live matcher runs for days; without this, every person ever seen would stay in memory."""
        gone = [r for r, ms in self.members.items()
                if all(self.tracks[k].ended and self.tracks[k].last_t < before_t
                       and (self.tracks[k].gap_done or not self.topology.get(self.tracks[k].cam))
                       and (self.tracks[k].stitch_done or not self.stitch_s) for k in ms)]
        dead = set()
        for r in gone:
            for k in self.members.pop(r):
                dead.add(k)
                del self.tracks[k]
                del self.parent[k]
                self._nums.pop(k, None)
        if dead:
            for pk in [pk for pk in self.votes if pk[0] in dead or pk[1] in dead]:
                del self.votes[pk]
        return len(gone)

    # ---------- output
    def gid(self, cam: int, lid) -> int:
        """Stable global ID: the smallest track number in the group."""
        r = self.find((cam, lid))
        return min(self._nums[k] for k in self.members[r])

    def groups(self, min_points: int = 1) -> dict[int, list[Key]]:
        out = {}
        for r, ms in self.members.items():
            if sum(len(self.tracks[k].pts) for k in ms) >= min_points:
                out[self.gid(*ms[0])] = ms
        return out


def _assign(cost: dict) -> list[tuple[Key, Key]]:
    """One-to-one assignment (Hungarian) over {(a, b): cost}; pairs not in the dict are not allowed."""
    if not cost:
        return []
    R = sorted({a for a, _ in cost}, key=str)
    C = sorted({b for _, b in cost}, key=str)
    ri, ci = {k: i for i, k in enumerate(R)}, {k: i for i, k in enumerate(C)}
    M = np.full((len(R), len(C)), 1e6)
    for (a, b), c in cost.items():
        M[ri[a], ci[b]] = c
    return [(R[r], C[c]) for r, c in zip(*linear_sum_assignment(M)) if M[r, c] < 1e6]


def _pair(a: Key, b: Key) -> tuple[Key, Key]:
    return (a, b) if str(a) <= str(b) else (b, a)


class FloorTracker(CrossCamMatcher):
    """Fuse, then track: the matcher used live (CrossCamMatcher above is the simpler baseline it replaced).

    Joining whole per-camera tracks fails when those tracks are wrong. On WILDTRACK (2 fps, dense crowd) half of
    ByteTrack's tracks switch from one person to another at some point, and one switched track welds two people
    into one group (and keeps their other views apart). So here per-camera track IDs are only hints:

      1. every step, cluster all cameras' floor points into people: at most one point per camera, members within
         gate_m of each other (complete linkage), cheapest pairs first. Two points whose local tracks belonged to
         the same global track a moment ago are cheaper to pair; to different global tracks, dearer;
      2. assign clusters to global floor tracks (Hungarian on distance to the predicted position, again with a
         bonus for matching local-track hints). Leftover clusters start tentative tracks, confirmed on a second hit;
      3. a global track not seen for end_after_s ends. Broken ones are re-joined by the stitch step, and with a
         topology, across gaps by appearance (inherited from CrossCamMatcher).

    A person seen by four cameras becomes one floor point averaged over four views, which is also more accurate
    than any single view.
    """

    # Defaults chosen on WILDTRACK t < 100 s with YOLO boxes (docs/M3_M7_cross_camera.md, Step 5): a 1.5 m "same
    # place" gate, tracks end after 3 s unseen, broken ones re-joined within 4 s and 1.5 m. Against the tightest
    # settings they lose < 0.01 IDF1 and cut the count error from +49% to +16% (YOLO 640).
    def __init__(self, overlaps=None, gate_m: float = 1.5, assoc_m: float = 1.0, hint_bonus: float = 0.3,
                 hint_penalty: float = 0.5, confirm_hits: int = 2, sigma_k: float = 2.0, max_gate_m: float = 3.0,
                 default_sigma: float = 0.15, **kw):
        kw.setdefault("end_after_s", 3.0)
        kw.setdefault("stitch_s", 4.0)
        kw.setdefault("stitch_m", 1.5)
        super().__init__(overlaps=overlaps, gate_m=gate_m, **kw)
        self.sigma_k, self.max_gate_m, self.default_sigma = sigma_k, max_gate_m, default_sigma
        self.assoc_m, self.hint_bonus, self.hint_penalty = assoc_m, hint_bonus, hint_penalty
        self.confirm_hits = confirm_hits
        self.hint: dict[Key, int] = {}          # local track -> global track it was last part of
        self.hits: dict[int, int] = {}
        self.local_embs: dict[int, list] = defaultdict(list)
        self.next_gid = 1

    # local tracks never become matcher tracks here; global tracks do, keyed (-1, gid)
    def step(self, t: float, obs: list[tuple]):
        self.now = t
        clusters = self._cluster(obs)
        active = [k for k, tr in self.tracks.items() if not tr.ended]
        cost = {}
        for ci, cl in enumerate(clusters):
            hinted = defaultdict(int)
            for cam, lid, *_ in cl["pts"]:
                g = self.hint.get((cam, lid))
                if g is not None:
                    hinted[g] += 1
            for k in active:
                tr = self.tracks[k]
                dt = t - tr.last_t
                pred = np.array(tr.pts[-1][1:]) + tr.velocity() * dt
                d = float(np.linalg.norm(cl["xy"] - pred))
                if d <= max(self.assoc_m, 2 * cl["sigma"]) * (1 + max(0.0, dt - 0.5)):
                    cost[(ci, k)] = d - self.hint_bonus * hinted.get(k[1], 0) / len(cl["pts"])
        used = set()
        for ci, k in _assign(cost):
            self._add_point(k, t, clusters[ci])
            used.add(ci)
        for ci, cl in enumerate(clusters):
            if ci not in used:
                k = (-1, self.next_gid)
                self.next_gid += 1
                cam0 = cl["pts"][0][0]
                self.tracks[k] = Track(-1, k[1], t, t, entry_cam=cam0)
                self.parent[k] = k
                self.members[k] = [k]
                self._nums[k] = k[1]
                self.hits[k[1]] = 0
                self._add_point(k, t, cl)
        for k, tr in self.tracks.items():
            if not tr.ended and t - tr.last_t > self.end_after_s:
                tr.ended = True
        if self.stitch_s:
            self._stitch(final=False)
        if self.topology:
            self._match_gaps(final=False)

    def _add_point(self, k, t, cl):
        tr = self.tracks[k]
        tr.pts.append((t, float(cl["xy"][0]), float(cl["xy"][1])))
        tr.last_t = t
        tr.cam = cl["pts"][0][0]                # where it is now (exit camera, for gap topology)
        self.hits[k[1]] += 1
        for cam, lid, *_ in cl["pts"]:
            self.hint[(cam, lid)] = k[1]
            for _, e in self.local_embs.pop((cam, lid), []):
                self._add_emb(tr, e)

    def _cluster(self, obs):
        n = len(obs)
        if not n:
            return []
        P = np.array([[o[2], o[3]] for o in obs], dtype=float)
        S = np.array([o[4] if len(o) > 4 and o[4] == o[4] else self.default_sigma for o in obs], dtype=float)
        D = np.linalg.norm(P[:, None] - P[None], axis=2)
        # "same place" depends on how precise both points are: a far camera's point may be a metre off, a near
        # camera's a few cm. The gate widens with their combined sigma (never below gate_m, never above max_gate_m),
        # and pairs are ranked by distance relative to their gate.
        G = np.clip(self.sigma_k * np.sqrt(S[:, None] ** 2 + S[None] ** 2), self.gate_m, self.max_gate_m)
        hints = [self.hint.get((o[0], o[1])) for o in obs]
        edges = []
        for i in range(n):
            for j in range(i + 1, n):
                ci, cj = obs[i][0], obs[j][0]
                if ci == cj or D[i, j] > G[i, j]:
                    continue
                if self.overlaps and cj not in self.overlaps.get(ci, ()):
                    continue
                c = D[i, j] / G[i, j] * self.gate_m
                if hints[i] is not None and hints[j] is not None:
                    c += -self.hint_bonus if hints[i] == hints[j] else self.hint_penalty
                edges.append((c, i, j))
        root = list(range(n))
        mem = {i: [i] for i in range(n)}

        def f(i):
            while root[i] != i:
                root[i] = root[root[i]]
                i = root[i]
            return i
        for c, i, j in sorted(edges):
            a, b = f(i), f(j)
            if a == b:
                continue
            A, B = mem[a], mem[b]
            if {obs[x][0] for x in A} & {obs[y][0] for y in B}:
                continue                                   # one point per camera per person
            if max(D[x, y] / G[x, y] for x in A for y in B) > 1.5:
                continue                                   # complete linkage: everyone in it is close
            root[b] = a
            mem[a] = A + mem.pop(b)
        out = []
        for members in mem.values():
            w = 1.0 / S[members] ** 2                      # precise views count more
            out.append({"pts": [obs[i] for i in members], "xy": (P[members] * w[:, None]).sum(0) / w.sum(),
                        "sigma": float(np.sqrt(1.0 / w.sum()))})
        return out

    def set_embedding(self, cam: int, lid, emb):
        if emb is None or not len(emb):
            return
        g = self.hint.get((cam, lid))
        if g is None:                                      # not seen on the floor yet: hold it
            self.local_embs[(cam, lid)].append((self.now or 0.0, emb))
        else:
            self._add_emb(self.tracks[(-1, g)], emb) if (-1, g) in self.tracks else None

    @staticmethod
    def _add_emb(tr: Track, emb):
        e = np.asarray(emb, dtype=np.float32)
        e = e.reshape(-1, e.shape[-1]).mean(axis=0)
        e = e / (np.linalg.norm(e) + 1e-9)
        tr.emb = e if tr.emb is None else (tr.emb + e) / (np.linalg.norm(tr.emb + e) + 1e-9)

    def _stitch_near(self, A: Track):
        return None                                        # a floor track can continue anywhere nearby

    def _can_join(self, ra, rb) -> bool:
        """Two global tracks alive at the same time are two people."""
        for ka in self.members[ra]:
            ta = self.tracks[ka]
            for kb in self.members[rb]:
                tb = self.tracks[kb]
                if ta.first_t <= tb.last_t and tb.first_t <= ta.last_t:
                    self.refused["same_camera"] += 1
                    return False
        return True

    def groups(self, min_points: int = 1) -> dict[int, list[Key]]:
        out = {}
        for r, ms in self.members.items():
            if sum(len(self.tracks[k].pts) for k in ms) >= min_points and \
                    max(self.hits.get(k[1], 0) for k in ms) >= self.confirm_hits:
                out[min(k[1] for k in ms)] = ms
        return out

    def prune(self, before_t: float) -> int:
        n = super().prune(before_t)
        live = {k[1] for k in self.tracks}
        self.hint = {lk: g for lk, g in self.hint.items() if g in live}
        self.hits = {g: h for g, h in self.hits.items() if g in live}
        for k in [k for k, v in self.local_embs.items() if v[-1][0] < before_t]:
            del self.local_embs[k]                         # embeddings of tracks that never reached the floor
        return n
