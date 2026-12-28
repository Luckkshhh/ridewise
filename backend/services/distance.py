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

# Simulated illustrative road links (in km) connecting the 10 core Bengaluru zones.
# Distances are approximate corridor estimates, not exact real-world road routing.
DEFAULT_ROAD_EDGES: list[tuple[str, str, float]] = [
    ("Z01", "Z03", 4.2),   # Chinnaswamy Stadium <-> Palace Grounds
    ("Z01", "Z08", 5.8),   # Chinnaswamy Stadium <-> Indiranagar
    ("Z01", "Z06", 7.1),   # Chinnaswamy Stadium <-> Koramangala
    ("Z01", "Z09", 7.5),   # Chinnaswamy Stadium <-> Jayanagar
    ("Z02", "Z03", 15.8),  # BIEC <-> Palace Grounds
    ("Z02", "Z04", 18.6),  # BIEC <-> Manyata Tech Park
    ("Z03", "Z04", 8.4),   # Palace Grounds <-> Manyata Tech Park
    ("Z03", "Z08", 8.9),   # Palace Grounds <-> Indiranagar
    ("Z04", "Z08", 11.2),  # Manyata Tech Park <-> Indiranagar
    ("Z04", "Z10", 14.5),  # Manyata Tech Park <-> Marathahalli
    ("Z05", "Z10", 7.3),   # Whitefield <-> Marathahalli
    ("Z05", "Z08", 14.8),  # Whitefield <-> Indiranagar
    ("Z06", "Z08", 5.5),   # Koramangala <-> Indiranagar
    ("Z06", "Z09", 4.6),   # Koramangala <-> Jayanagar
    ("Z06", "Z07", 14.2),  # Koramangala <-> Electronic City
    ("Z06", "Z10", 10.4),  # Koramangala <-> Marathahalli
    ("Z07", "Z09", 15.9),  # Electronic City <-> Jayanagar
    ("Z07", "Z10", 18.7),  # Electronic City <-> Marathahalli
    ("Z08", "Z10", 7.9),   # Indiranagar <-> Marathahalli
]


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


def build_default_road_graph(zone_ids: Iterable[str] | None = None) -> RoadGraph:
    """Create the default simulated Bengaluru road graph."""
    return RoadGraph.from_edges(DEFAULT_ROAD_EDGES, nodes=zone_ids, bidirectional=True)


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
