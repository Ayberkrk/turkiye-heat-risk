"""OSM yol ağı üzerinde yürüme mesafesi.

Kuş uçuşu mesafe otoyol, demiryolu, dere ve kapalı site duvarlarını yok
sayar; durağa 300 m görünen bir ev gerçekte 700 m yürüyebilir. Bu modül
OSM çizgilerinden yürünebilir bir ağ kurar ve durak başına sınırlı bir
Dijkstra araması yapar.

`roads_with_hvi.geojson` yalnızca taşıt yollarını içerdiği için kullanılmaz:
yaya yolu, merdiven ve patikalar ağın parçasıdır.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd
import numpy as np
import pyogrio
import shapely

from core.osm_amenities import _other_tags_get

# Yayaya kapalı ya da henüz var olmayan yollar. `corridor` bina içidir.
NOT_WALKABLE = {"motorway", "motorway_link", "construction", "proposed", "raceway", "corridor", "bus_guideway",
                "abandoned", "razed", "platform", "elevator"}
CLOSED_ACCESS = {"no", "private"}

# Uzun kenarlar bu aralıkla bölünür; noktalar ağa en yakın düğümden bağlandığı
# için bağlanma hatası en çok yarısı kadardır.
MAX_EDGE_M = 25.0
# Ana ağdan kopuk, bundan kısa parçalar (çizim hatası, kapalı site içi) atılır;
# aksi halde böyle bir parçaya bağlanan durak hiçbir yere ulaşamazdı.
MIN_COMPONENT_M = 1000.0


def is_walkable(highway: str | None, other_tags: str | None) -> bool:
    if not isinstance(highway, str) or highway in NOT_WALKABLE:
        return False
    foot = _other_tags_get(other_tags, "foot")
    if foot is not None:
        return foot not in CLOSED_ACCESS
    return _other_tags_get(other_tags, "access") not in CLOSED_ACCESS


def load_walk_lines(pbf_path: Path, bounds: tuple[float, float, float, float]) -> gpd.GeoDataFrame:
    """`bounds` (EPSG:4326) penceresindeki yürünebilir OSM çizgileri."""
    lines = pyogrio.read_dataframe(pbf_path, layer="lines", bbox=tuple(bounds), columns=["highway", "other_tags"],
                                   where="highway IS NOT NULL")
    keep = [is_walkable(h, t) for h, t in zip(lines["highway"], lines["other_tags"], strict=True)]
    return lines.loc[keep, ["geometry"]].reset_index(drop=True)


@dataclass
class WalkNetwork:
    xy: np.ndarray         # düğüm koordinatları, m
    start: np.ndarray      # CSR: düğümün ilk kenarının sırası
    neighbour: np.ndarray
    length: np.ndarray

    @classmethod
    def from_lines(cls, lines: gpd.GeoDataFrame, crs: str) -> WalkNetwork:
        """OSM çizgileri ortak düğümde aynı koordinatı taşır; ağ bu eşitlikten kurulur.

        Köprü ile altındaki yol düğüm paylaşmadığı için birbirine bağlanmaz.
        """
        # Eşleştirme projeksiyondan ve bölmeden önce, özgün koordinatla yapılır.
        coords, line = shapely.get_coordinates(lines.geometry.to_numpy(), return_index=True)
        keys, node = np.unique(np.round(coords * 1e7).astype(np.int64) if lines.crs.is_geographic
                               else np.round(coords * 1e3).astype(np.int64), axis=0, return_inverse=True)
        node = node.ravel()
        first = np.zeros(len(keys), dtype=np.int64)
        first[node] = np.arange(len(node))
        points = gpd.GeoSeries(gpd.points_from_xy(coords[first, 0], coords[first, 1]), crs=lines.crs).to_crs(crs)
        xy = np.c_[points.x, points.y]
        joined = line[1:] == line[:-1]
        a, b = node[:-1][joined], node[1:][joined]
        length = np.hypot(*(xy[a] - xy[b]).T)
        keep = length > 0
        a, b, length = a[keep], b[keep], length[keep]

        parts = np.maximum(np.ceil(length / MAX_EDGE_M).astype(int), 1)
        extra = parts - 1
        edge = np.repeat(np.arange(len(a)), extra)
        order = np.arange(extra.sum()) - np.repeat(np.cumsum(extra) - extra, extra) + 1
        share = (order / parts[edge])[:, None]
        added = len(xy) + np.arange(len(edge))
        xy = np.r_[xy, xy[a[edge]] * (1 - share) + xy[b[edge]] * share]
        # Zincir: a -> ara düğümler -> b.
        heads = np.r_[a, added]
        tails = np.empty(len(heads), dtype=np.int64)
        offset = np.cumsum(extra) - extra
        split = extra > 0
        tails[:len(a)] = b
        tails[:len(a)][split] = len(keys) + offset[split]
        is_last = order == extra[edge]
        tails[len(a):] = np.where(is_last, b[edge], added + 1)
        piece = np.r_[length / parts, (length / parts)[edge]]
        return cls._assemble(xy, heads, tails, piece)

    @classmethod
    def _assemble(cls, xy: np.ndarray, a: np.ndarray, b: np.ndarray, length: np.ndarray) -> WalkNetwork:
        label = np.arange(len(xy))
        # Etiketler her turda en küçük komşuya iner, sonra kısaltılır (union-find'ın dizi hali).
        while True:
            low = np.minimum(label[a], label[b])
            updated = label.copy()
            np.minimum.at(updated, label[a], low)
            np.minimum.at(updated, label[b], low)
            while not np.array_equal(updated, updated[updated]):
                updated = updated[updated]
            updated = updated[label]
            if np.array_equal(updated, label):
                break
            label = updated
        total = np.bincount(label[a], weights=length, minlength=len(xy))
        kept_node = total[label] >= min(MIN_COMPONENT_M, total.max(initial=0))
        new_id = np.cumsum(kept_node) - 1
        kept_edge = kept_node[a]
        a, b, length = new_id[a[kept_edge]], new_id[b[kept_edge]], length[kept_edge]
        source, target, both = np.r_[a, b], np.r_[b, a], np.r_[length, length]
        order = np.argsort(source, kind="stable")
        count = int(kept_node.sum())
        start = np.r_[0, np.cumsum(np.bincount(source, minlength=count))]
        return cls(xy[kept_node], start, target[order], both[order])

    def snap(self, geometry: gpd.GeoSeries) -> tuple[np.ndarray, np.ndarray]:
        """Her noktanın en yakın ağ düğümü ve ona uzaklığı."""
        tree = shapely.STRtree(shapely.points(self.xy))
        points = shapely.points(np.c_[geometry.x, geometry.y])
        node = tree.nearest(points)
        return node, np.hypot(*(np.c_[geometry.x, geometry.y] - self.xy[node]).T)

    def reach(self, node: int, limit: float, initial: float = 0.0) -> dict[int, float]:
        """`limit` metre içinde ulaşılan düğümler ve mesafeleri (sınırlı Dijkstra)."""
        done: dict[int, float] = {}
        heap = [(initial, int(node))]
        start, neighbour, length = self.start, self.neighbour, self.length
        while heap:
            distance, u = heapq.heappop(heap)
            if distance > limit:
                break
            if u in done:
                continue
            done[u] = distance
            lo, hi = start[u], start[u + 1]
            for v, w in zip(neighbour[lo:hi].tolist(), length[lo:hi].tolist(), strict=True):
                if v not in done and distance + w <= limit:
                    heapq.heappush(heap, (distance + w, v))
        return done

    def distances(self, origins: gpd.GeoSeries, targets: gpd.GeoSeries,
                  limit: float) -> list[tuple[np.ndarray, np.ndarray]]:
        """Her başlangıç için `limit` içindeki hedeflerin sıra numarası ve yürüme mesafesi.

        Noktadan ağa ve ağdan noktaya olan düz parçalar mesafeye dahildir.
        """
        origin_node, origin_gap = self.snap(origins)
        target_node, target_gap = self.snap(targets)
        by_node = np.argsort(target_node, kind="stable")
        first = np.searchsorted(target_node[by_node], np.arange(len(self.xy) + 1))
        result = []
        for node, gap in zip(origin_node, origin_gap, strict=True):
            reached = self.reach(node, limit, float(gap))
            nodes = np.fromiter(reached.keys(), dtype=np.int64, count=len(reached))
            at = np.fromiter(reached.values(), dtype=float, count=len(reached))
            size = first[nodes + 1] - first[nodes] if len(nodes) else np.zeros(0, dtype=np.int64)
            index = np.repeat(first[nodes] if len(nodes) else size, size)
            index = index + np.arange(size.sum()) - np.repeat(np.cumsum(size) - size, size)
            found = by_node[index]
            distance = np.repeat(at, size) + target_gap[found]
            inside = distance <= limit
            result.append((found[inside], distance[inside]))
        return result

    def nearest(self, origins: gpd.GeoSeries, targets: gpd.GeoSeries, limit: float) -> np.ndarray:
        """Her hedefin en yakın başlangıca yürüme mesafesi; `limit` dışındakiler sonsuz.

        Arama bütün başlangıçlardan aynı anda yayılır, maliyeti başlangıç sayısına bağlı değildir.
        """
        distance = np.full(len(self.xy), np.inf)
        heap = [(float(gap), int(node)) for node, gap in zip(*self.snap(origins), strict=True)]
        heapq.heapify(heap)
        start, neighbour, length = self.start.tolist(), self.neighbour.tolist(), self.length.tolist()
        done = bytearray(len(self.xy))
        while heap:
            at, u = heapq.heappop(heap)
            if at > limit:
                break
            if done[u]:
                continue
            done[u] = 1
            distance[u] = at
            for k in range(start[u], start[u + 1]):
                if not done[neighbour[k]]:
                    heapq.heappush(heap, (at + length[k], neighbour[k]))
        node, gap = self.snap(targets)
        total = distance[node] + gap
        return np.where(total <= limit, total, np.inf)

    def reached_streets(self, origin: gpd.GeoSeries, limit: float) -> list[shapely.Geometry]:
        """Her noktadan `limit` içinde yürünebilen sokak parçaları (harita çizimi için)."""
        nodes, gaps = self.snap(origin)
        shapes = []
        for node, gap in zip(nodes, gaps, strict=True):
            reached = self.reach(node, limit, float(gap))
            pairs = [(u, v) for u in reached for v in self.neighbour[self.start[u]:self.start[u + 1]].tolist()
                     if u < v and v in reached]
            lines = shapely.linestrings(self.xy[np.array(pairs, dtype=np.int64).reshape(-1, 2)])
            shapes.append(shapely.line_merge(shapely.multilinestrings(lines)))
        return shapes
