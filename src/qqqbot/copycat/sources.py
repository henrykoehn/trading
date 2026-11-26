"""Network helpers for the copycat bot: an SEC download cache and OpenFIGI lookups."""

import hashlib
import json
import os
from collections.abc import Callable, Iterable
from pathlib import Path

from qqqbot.copycat import edgar13f as e13


class CachingFetcher(e13.Fetcher):
    """An edgar13f.Fetcher that keeps SEC archive files on disk.

    Filed documents under /Archives/ never change, so each is downloaded once.
    Everything else (filing lists, the ticker list) is always fetched fresh, so
    a new 13F is never missed."""

    def __init__(self, ua=None, cache_dir: Path | str = "data", pause: float = 0.15):
        super().__init__(ua=ua, pause=pause)
        self.cache_dir = Path(cache_dir) / "sec"

    def get(self, url, sec=True):
        if "/Archives/" not in url:
            return super().get(url, sec=sec)
        path = self.cache_dir / (hashlib.sha256(url.encode()).hexdigest()[:32] + "_" + url.rsplit("/", 1)[-1][-40:])
        if path.exists():
            return path.read_bytes()
        data = super().get(url, sec=sec)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)
        return data


def cached_figi(fetcher, path: Path | str) -> Callable[[Iterable[str]], dict[str, str]]:
    """CUSIP -> ticker through OpenFIGI, remembered in a JSON file (misses too)."""
    path = Path(path)

    def resolve(cusips: Iterable[str]) -> dict[str, str]:
        cusips = list(dict.fromkeys(cusips))
        known = json.loads(path.read_text()) if path.exists() else {}
        todo = [c for c in cusips if c not in known]
        if todo:
            found = e13.figi_lookup(fetcher, todo)
            known.update({c: found.get(c) for c in todo})
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(known, indent=1, sort_keys=True))
        return {c: known[c] for c in cusips if known.get(c)}

    return resolve
