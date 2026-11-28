"""Per-request accounting of external API usage (reported in the response so it can be audited)."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class CallLog:
    osrm: int = 0  # HTTP requests sent to routing servers (a failed attempt before a fallback counts too)
    nominatim: int = 0  # HTTP requests sent to the geocoder
    cache_hits: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "routing_api": self.osrm,
            "geocoding_api": self.nominatim,
            "total": self.osrm + self.nominatim,
            "served_from_cache": sorted(set(self.cache_hits)),
        }
