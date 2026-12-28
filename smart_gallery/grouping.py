"""Who is who: puts faces next to the people he has named, and groups the rest.

Two rules beat any likeness: two faces of the same photo are two people, and what he has confirmed is not touched.
Everything here is arithmetic over face vectors: no database, no models, so it can be tested and measured by itself.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
import heapq
from typing import Hashable, Mapping, Sequence

import numpy as np


@dataclass(frozen=True)
class Limits:
    """Cosine likenesses for one face model. They do not carry over to another one: `calibrate` finds them."""

    same: float = 0.46
    """Mean likeness between two groups for them to be one person."""
    known: float = 0.55
    """Likeness to one of the looks of somebody he has named for the face to be his."""
    margin: float = 0.06
    """How much more than to anybody else."""
    doubt: float = 0.36
    """From here up to the ones above it is asked, never done."""
    quality: float = 0.45
    """Below it a face joins a group but does not start or bridge one: blurred ones look like everybody."""


SFACE = Limits()

_BLOCK = 2048
_NEAR = 64


def unit(vectors: np.ndarray | Sequence[Sequence[float]]) -> np.ndarray:
    x = np.atleast_2d(np.asarray(vectors, dtype=np.float32))
    norms = np.linalg.norm(x, axis=1, keepdims=True)
    norms[norms < 1e-9] = 1.0
    return x / norms


def _near(x: np.ndarray, least: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Every pair at least that alike, up to the closest ones of each face. By blocks: all at once would not fit in memory."""
    n = len(x)
    keys, likes = [], []
    for start in range(0, n, _BLOCK):
        block = x[start : start + _BLOCK] @ x.T
        rows = np.arange(len(block))
        block[rows, rows + start] = -1.0
        keep = block >= least
        if n > _NEAR + 1:
            keep &= block >= np.partition(block, n - _NEAR, axis=1)[:, [n - _NEAR]]
        i, j = np.nonzero(keep)
        keys.append(np.minimum(i + start, j) * n + np.maximum(i + start, j))
        likes.append(block[i, j])
    key, first = np.unique(np.concatenate(keys), return_index=True)
    return key // n, key % n, np.concatenate(likes)[first]


def group_faces(
    embeddings: np.ndarray,
    photo_ids: Sequence[Hashable | None],
    qualities: Sequence[float] | None = None,
    limits: Limits = SFACE,
) -> np.ndarray:
    """
    One label per face. The two most alike groups join first, by the mean likeness of all their faces, until none is alike
    enough. By the mean, one face in between cannot chain two people, as it does with the closest pair (DBSCAN).
    """
    x = unit(embeddings)
    n = len(x) if len(embeddings) else 0
    if n == 0:
        return np.empty(0, dtype=int)
    clear = np.ones(n, dtype=bool) if qualities is None else np.asarray(qualities, dtype=float) >= limits.quality
    if not clear.any():
        clear[:] = True
    ids = np.flatnonzero(clear)
    labels = np.full(n, -1, dtype=int)

    total: list[np.ndarray] = [x[i].astype(np.float64) for i in ids]
    size = [1] * len(ids)
    photos: list[set[Hashable]] = [{photo_ids[i]} - {None} for i in ids]
    members: list[list[int]] = [[int(i)] for i in ids]
    beside: list[set[int]] = [set() for _ in ids]
    version = [0] * len(ids)
    heap: list[tuple[float, int, int, int, int]] = []
    for a, b, like in zip(*(found.tolist() for found in _near(x[ids], limits.same))):
        beside[a].add(b)
        beside[b].add(a)
        heap.append((-like, a, b, 0, 0))
    heapq.heapify(heap)

    while heap:
        _, a, b, seen_a, seen_b = heapq.heappop(heap)
        if version[a] != seen_a or version[b] != seen_b or photos[a] & photos[b]:
            continue
        if size[a] < size[b]:
            a, b = b, a
        total[a] = total[a] + total[b]
        size[a] += size[b]
        photos[a] |= photos[b]
        members[a] += members[b]
        version[a] += 1
        version[b] = -1
        others = {c for c in beside[a] | beside[b] if c not in (a, b) and version[c] >= 0}
        for c in beside[b]:
            beside[c].discard(b)
            if c != a and version[c] >= 0:
                beside[c].add(a)
        beside[a] = others
        if not others:
            continue
        around = list(others)
        likes = np.array([total[c] for c in around]) @ total[a] / (np.array([size[c] for c in around]) * size[a])
        for c, like in zip(around, likes):
            if like >= limits.same and not photos[a] & photos[c]:
                heapq.heappush(heap, (-float(like), a, c, version[a], version[c]))

    alive = [a for a in range(len(ids)) if version[a] >= 0]
    for label, a in enumerate(alive):
        labels[members[a]] = label

    # The blurred ones, to the end: with somebody clearly closer than the rest, or alone.
    free = len(alive)
    centers = unit(np.array([total[a] for a in alive]))
    for i in np.flatnonzero(~clear):
        likes = centers @ x[i]
        best = int(np.argmax(likes))
        second = float(np.partition(likes, -2)[-2]) if len(likes) > 1 else -1.0
        photo = photo_ids[i]
        if likes[best] >= limits.known and likes[best] - second >= limits.margin and photo not in photos[alive[best]]:
            labels[i] = best
            if photo is not None:
                photos[alive[best]].add(photo)
        else:
            labels[i] = free
            free += 1
    return labels


@dataclass(frozen=True)
class Match:
    person: Hashable | None
    likeness: float
    ask: bool = False
    """It could be this person, but it is his to say."""


def match_faces(
    embeddings: np.ndarray,
    photo_ids: Sequence[Hashable | None],
    looks: Mapping[Hashable, np.ndarray],
    taken: Mapping[Hashable, set[Hashable]] | None = None,
    limits: Limits = SFACE,
) -> list[Match]:
    """
    Each face with one of the people he has named, or nobody. In a photo nobody is twice: the most alike pair goes first,
    and who is already there (`taken`, by photo) is out for the rest.
    """
    if not len(embeddings):
        return []
    people = [person for person, vectors in looks.items() if len(vectors)]
    if not people:
        return [Match(None, 0.0)] * len(embeddings)
    x = unit(embeddings)
    likes = np.stack([(x @ unit(looks[person]).T).max(axis=1) for person in people], axis=1)
    found = [Match(None, float(best)) for best in likes.max(axis=1)]
    there: dict[Hashable, set[Hashable]] = defaultdict(set, {photo: set(who) for photo, who in (taken or {}).items()})
    settled: set[int] = set()
    for flat in np.argsort(likes, axis=None)[::-1]:
        face, who = divmod(int(flat), len(people))
        like = float(likes[face, who])
        if like < limits.doubt:
            break
        photo = photo_ids[face]
        if face in settled or (photo is not None and people[who] in there[photo]):
            continue
        settled.add(face)
        # Against the runner-up, unless he is already somebody else in this photo.
        rest = [float(likes[face, other]) for other, person in enumerate(people) if other != who and (photo is None or person not in there[photo])]
        sure = like >= limits.known and like - max(rest, default=-1.0) >= limits.margin
        found[face] = Match(people[who], like, ask=not sure)
        if sure and photo is not None:
            there[photo].add(people[who])
    return found


def bcubed(truth: Sequence[Hashable], labels: Sequence[Hashable]) -> tuple[float, float]:
    """(how pure the groups are, how whole each person is). 1 and 1 is perfect."""
    both: dict[tuple[Hashable, Hashable], int] = defaultdict(int)
    people: dict[Hashable, int] = defaultdict(int)
    groups: dict[Hashable, int] = defaultdict(int)
    for who, label in zip(truth, labels):
        both[who, label] += 1
        people[who] += 1
        groups[label] += 1
    n = max(1, len(truth))
    pure = sum(count * count / groups[label] for (_, label), count in both.items()) / n
    whole = sum(count * count / people[who] for (who, _), count in both.items()) / n
    return pure, whole


def calibrate(
    embeddings: np.ndarray,
    photo_ids: Sequence[Hashable | None],
    truth: Sequence[Hashable],
    limits: Limits = SFACE,
    mixed: float = 0.005,
) -> Limits:
    """
    The limits for his photos and his model, from the faces he has confirmed: the ones that keep people most together
    while no more than `mixed` of the groups gets mixed up. With few confirmed there is nothing to measure with.
    """
    people = set(truth)
    if len(truth) < 200 or len(people) < 10:
        return limits
    x = unit(embeddings)
    best: tuple[float, float] | None = None
    for same in np.arange(0.34, 0.66, 0.02):
        pure, whole = bcubed(truth, group_faces(x, photo_ids, None, replace(limits, same=float(same), quality=0.0)).tolist())
        if pure >= 1 - mixed and (best is None or whole > best[0]):
            best = (whole, float(same))
    # For a face to be somebody: above what almost nobody gets with a person who is not him.
    centers = {who: x[[i for i, other in enumerate(truth) if other == who]].mean(axis=0) for who in people}
    names = list(centers)
    likes = x @ unit(np.array([centers[who] for who in names])).T
    strangers = likes[np.array([[who != name for name in names] for who in truth])]
    known = float(np.quantile(strangers, 1 - 0.001))
    same = best[1] if best else limits.same
    return replace(limits, same=round(same, 3), known=round(max(known, same), 3), doubt=round(max(0.2, same - 0.1), 3))
