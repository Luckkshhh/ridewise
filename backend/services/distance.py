"""Road network representation and manual Dijkstra shortest-path service.

The road graph is intentionally decoupled from the repositioning algorithm so
real OpenStreetMap-derived road networks (loaded from JSON or dicts) can be
dropped in later without modifying algorithm code.
"""

from __future__ import annotations

import heapq
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

@dataclass(frozen=True)
class ShortestPathResult:
    """Result of a Dijkstra shortest-path query."""

    distance_km: float | None
    path: list[str]
    reachable: bool


class RoadGraph:
    """Weighted graph of zone nodes supporting manual Dijkstra pathfinding."""

    def __init__(
        self,
        adjacency: Mapping[str, Mapping[str, float]] | None = None,
    ) -> None:
        self._adjacency: dict[str, dict[str, float]] = {}
        if adjacency:
            for source, neighbors in adjacency.items():
                self._adjacency.setdefault(source, {})
                for target, weight in neighbors.items():
                    self._validate_edge(source, target, weight)
                    self._adjacency.setdefault(target, {})
                    self._adjacency[source][target] = float(weight)

    @staticmethod
    def _validate_edge(source: str, target: str, distance_km: float) -> None:
        if not source or not target:
            raise ValueError("Zone IDs in road graph edges must be non-empty strings")
        if source == target:
            raise ValueError(f"Self-loop edge not allowed for zone '{source}'")
        if distance_km <= 0 or math.isnan(distance_km) or math.isinf(distance_km):
            raise ValueError(
                f"Edge weight for ({source}, {target}) must be a positive finite number, "
                f"got {distance_km}"
            )

    def add_node(self, zone_id: str) -> None:
        """Ensure a node exists in the graph even if isolated."""
        self._adjacency.setdefault(zone_id, {})

    def add_edge(
        self,
        from_zone: str,
        to_zone: str,
        distance_km: float,
        bidirectional: bool = True,
    ) -> None:
        """Add a weighted road connection between two zones."""
        self._validate_edge(from_zone, to_zone, distance_km)
        self._adjacency.setdefault(from_zone, {})
        self._adjacency.setdefault(to_zone, {})
        weight = float(distance_km)
        self._adjacency[from_zone][to_zone] = weight
        if bidirectional:
            self._adjacency[to_zone][from_zone] = weight

    @property
    def nodes(self) -> set[str]:
        """Return all zone node IDs present in the graph."""
        return set(self._adjacency.keys())

    def neighbors(self, zone_id: str) -> dict[str, float]:
        """Return adjacent zones and edge distances (km) for a node."""
        return dict(self._adjacency.get(zone_id, {}))

    @classmethod
    def from_edges(
        cls,
        edges: Iterable[tuple[str, str, float]],
        nodes: Iterable[str] | None = None,
        bidirectional: bool = True,
    ) -> RoadGraph:
        """Construct a RoadGraph from (from_zone, to_zone, distance_km) tuples."""
        graph = cls()
        if nodes:
            for node in nodes:
                graph.add_node(node)
        for from_zone, to_zone, distance_km in edges:
            graph.add_edge(from_zone, to_zone, distance_km, bidirectional=bidirectional)
        return graph

    @classmethod
    def from_dict(cls, payload: Mapping[str, object]) -> RoadGraph:
        """Load a road graph from an OSM-compatible dict with 'nodes' and 'edges'."""
        nodes = payload.get("nodes", [])
        edges = payload.get("edges", [])
        graph = cls()
        if isinstance(nodes, list):
            for node in nodes:
                if isinstance(node, str):
                    graph.add_node(node)
        if isinstance(edges, list):
            for edge in edges:
                if not isinstance(edge, Mapping):
                    raise ValueError("Each edge entry must be a mapping")
                from_zone = str(edge["from_zone"])
                to_zone = str(edge["to_zone"])
                distance_km = float(edge["distance_km"])
                bidirectional = bool(edge.get("bidirectional", True))
                graph.add_edge(from_zone, to_zone, distance_km, bidirectional=bidirectional)
        return graph

    @classmethod
    def from_json_file(cls, path: Path) -> RoadGraph:
        """Load a road graph from a JSON file (drop-in point for OSM exports)."""
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            raise ValueError(f"Road graph JSON at {path} must be an object")
        return cls.from_dict(data)

    def dijkstra(self, start_zone: str, target_zone: str) -> ShortestPathResult:
        """Compute shortest road distance and path using manual Dijkstra's algorithm.

        Uses a binary min-heap and never substitutes straight-line distance for
        missing road connections.
        """
        if start_zone not in self._adjacency or target_zone not in self._adjacency:
            return ShortestPathResult(distance_km=None, path=[], reachable=False)

        if start_zone == target_zone:
            return ShortestPathResult(distance_km=0.0, path=[start_zone], reachable=True)

        distances: dict[str, float] = {node: math.inf for node in self._adjacency}
        previous: dict[str, str | None] = {node: None for node in self._adjacency}
        distances[start_zone] = 0.0

        priority_queue: list[tuple[float, str]] = [(0.0, start_zone)]
        visited: set[str] = set()

        while priority_queue:
            current_dist, current_node = heapq.heappop(priority_queue)
            if current_node in visited:
                continue
            visited.add(current_node)

            if current_node == target_zone:
                break

            if current_dist > distances[current_node]:
                continue

            for neighbor, edge_weight in sorted(self._adjacency[current_node].items()):
                if neighbor in visited:
                    continue
                candidate_dist = current_dist + edge_weight
                if candidate_dist < distances[neighbor]:
                    distances[neighbor] = candidate_dist
                    previous[neighbor] = current_node
                    heapq.heappush(priority_queue, (candidate_dist, neighbor))

        if math.isinf(distances[target_zone]):
            return ShortestPathResult(distance_km=None, path=[], reachable=False)

        path: list[str] = []
        cursor: str | None = target_zone
        while cursor is not None:
            path.append(cursor)
            cursor = previous[cursor]
        path.reverse()

        return ShortestPathResult(
            distance_km=round(distances[target_zone], 2),
            path=path,
            reachable=True,
        )

    def shortest_distance_km(self, start_zone: str, target_zone: str) -> float | None:
        """Return only the shortest distance in km, or None if unreachable."""
        return self.dijkstra(start_zone, target_zone).distance_km

    def all_shortest_distances_from(self, start_zone: str) -> dict[str, float]:
        """Compute shortest road distances from one zone to all reachable zones."""
        if start_zone not in self._adjacency:
            return {}

        distances: dict[str, float] = {node: math.inf for node in self._adjacency}
        distances[start_zone] = 0.0
        priority_queue: list[tuple[float, str]] = [(0.0, start_zone)]
        visited: set[str] = set()

        while priority_queue:
            current_dist, current_node = heapq.heappop(priority_queue)
            if current_node in visited:
                continue
            visited.add(current_node)

            for neighbor, edge_weight in sorted(self._adjacency[current_node].items()):
                if neighbor in visited:
                    continue
                candidate_dist = current_dist + edge_weight
                if candidate_dist < distances[neighbor]:
                    distances[neighbor] = candidate_dist
                    heapq.heappush(priority_queue, (candidate_dist, neighbor))

        return {
            zone: round(dist, 2)
            for zone, dist in distances.items()
            if not math.isinf(dist)
        }


ROAD_FACTOR = 1.3  # road km per straight-line km (the frontend map uses the same estimate)
NEAREST_NEIGHBOURS = 4


def build_zone_road_graph(zones: Iterable[object]) -> RoadGraph:
    """Build a connected road graph from zone coordinates.

    Each zone is linked to its nearest neighbours (edge = straight line x ROAD_FACTOR),
    then the closest pair across any remaining separate parts is linked, so every zone is
    reachable. Zones need `zone_id`, `latitude` and `longitude`. Replace with an OSM export
    through `RoadGraph.from_json_file` when real road data exists.
    """
    zs = list(zones)
    graph = RoadGraph.from_edges([], nodes=[z.zone_id for z in zs])

    def road_km(a: object, b: object) -> float:
        return max(0.01, haversine_km(a.latitude, a.longitude, b.latitude, b.longitude) * ROAD_FACTOR)

    for z in zs:
        nearest = sorted((o for o in zs if o.zone_id != z.zone_id), key=lambda o: (road_km(z, o), o.zone_id))
        for o in nearest[:NEAREST_NEIGHBOURS]:
            graph.add_edge(z.zone_id, o.zone_id, road_km(z, o))

    by_id = {z.zone_id: z for z in zs}
    while zs:
        seen = set(graph.all_shortest_distances_from(zs[0].zone_id))
        if len(seen) == len(zs):
            break
        a, b = min(
            ((by_id[x], by_id[y]) for x in seen for y in by_id if y not in seen),
            key=lambda p: (road_km(*p), p[0].zone_id, p[1].zone_id),
        )
        graph.add_edge(a.zone_id, b.zone_id, road_km(a, b))
    return graph


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance (km) strictly for event proximity scoring.

    NOTE: Never used as a substitute for Dijkstra road distance.
    """
    radius_km = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)

    a = (
        math.sin(delta_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return radius_km * c
