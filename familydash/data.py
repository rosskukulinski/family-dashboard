"""Skylight API responses -> the dashboard's data model.

The model (also accepted from a static JSON file, see load()):
  {"kids":   [{"name", "stars", "chores": [{"title", "done", "points", "time", "position"}]}],
   "family": {"stars", "goal": {"name", "emoji", "points"} | None} | None,
   "grabs":  [{"title", "points", "emoji", "done", "who"}],
   "events": [{"title", "start", "end", "all_day", "location", "who"}],
   "note": text for the footer (optional)}
"""
from __future__ import annotations

import datetime as dt
import json
import time
import traceback
from collections import Counter
from pathlib import Path

from .config import Config
from .render import parse_when


class BadRecord(ValueError):
    """A record the dashboard can't use. The message names the field, never its contents."""


def _field(obj: dict, name: str, *types: type, required: bool = False):
    """obj[name] if it has one of the expected types; None if it's absent or empty."""
    value = obj.get(name)
    if isinstance(value, types):
        return value
    if value is None and required:
        raise BadRecord(f"no {name}")
    if value or required:
        raise BadRecord(f"unexpected {type(value).__name__} in {name}")
    return None


def _text(attrs: dict, name: str) -> str | None:
    return _field(attrs, name, str)


def _number(attrs: dict, name: str) -> int | float | None:
    return _field(attrs, name, int, float)


def _attrs(record: dict) -> dict:
    return _field(record, "attributes", dict, required=True)


def _rel_id(record: dict, name: str) -> str | None:
    rel = _field(_field(record, "relationships", dict) or {}, name, dict) or {}
    return _field(_field(rel, "data", dict) or {}, "id", str, int)


def _time(attrs: dict, name: str, tz, required: bool = False) -> str | None:
    value = _field(attrs, name, str, required=required)
    if value or required:
        try:
            parse_when(value, tz).astimezone(tz)
        except (ValueError, OverflowError):
            raise BadRecord(f"unreadable time in {name}") from None
    return value


def log_skip(skip: str) -> None:
    print(f"skylight: skipped {skip}", flush=True)


def _parse(kind: str, records: list, parse, on_skip) -> list:
    """parse() every record, skipping the ones it can't use: on_skip() gets the type, id and
    reason of each, never its contents. Raises when the response as a whole is unusable, so
    that Loader keeps the last good copy."""
    if not isinstance(records, list):
        raise ValueError(f"{kind} response is not a list")
    out = []
    for r in records:
        try:
            if not isinstance(r, dict):
                raise BadRecord("not an object")
            out.append(parse(r))
        except BadRecord as e:
            rid = r.get("id") if isinstance(r, dict) else None
            rid = repr(rid)[:40] if isinstance(rid, str | int) else "without id"
            on_skip(f"{kind} {rid}: {e}")
    if len(records) > 1 and not out:    # not one odd record: Skylight changed something
        raise ValueError(f"no usable {kind} in {len(records)} records")
    return out


def build_model(cfg: Config, categories: dict, reward_points: list, chores: dict,
                rewards: dict, events: dict, on_skip=log_skip) -> dict:
    """Pure transform of raw Skylight responses (JSON:API style) into the model. A malformed
    record is skipped and reported to on_skip; a malformed response raises."""
    cats = dict(_parse("category", categories["data"], lambda c: (
        _field(c, "id", str, int, required=True), _text(_attrs(c), "label")), on_skip))
    by_name = {v: k for k, v in cats.items()}
    points = dict(_parse("reward_points", reward_points, lambda p: (
        str(_field(p, "category_id", str, int, required=True)), _number(p, "current_point_balance")),
        on_skip))

    def parse_chore(c: dict) -> dict:
        a = _attrs(c)
        return {"title": _text(a, "summary") or "", "done": a.get("status") == "complete",
                "points": _number(a, "reward_points") or 0, "time": _text(a, "start_time"),
                "position": _number(a, "position"), "emoji": _text(a, "emoji_icon"),
                "grab": bool(a.get("up_for_grabs")), "category": _rel_id(c, "category"),
                # whoever claimed an up-for-grabs chore is recorded as the "completed_category"
                "claimed_by": _rel_id(c, "completed_category")}

    all_chores = _parse("chore", chores["data"], parse_chore, on_skip)
    grabs = [{"title": c["title"], "points": c["points"], "emoji": c["emoji"], "done": c["done"],
              "who": cats.get(c["claimed_by"]) if c["done"] else None} for c in all_chores if c["grab"]]
    grabs.sort(key=lambda g: (g["done"], -g["points"]))

    kids = []
    for name in cfg.kids:
        cid = by_name.get(name)
        mine = [c for c in all_chores if cid and not c["grab"] and c["category"] == cid]
        mine.sort(key=lambda c: (c["position"] is None, c["position"] or 0))
        kids.append({"name": name, "stars": points.get(cid) if cid else None,
                     "chores": [{k: c[k] for k in ("title", "done", "points", "time", "position")} for c in mine]})

    def parse_reward(r: dict) -> dict:
        a = _attrs(r)
        return {"name": _text(a, "name") or "Reward", "emoji": _text(a, "emoji_icon") or "🎉",
                "points": _number(a, "point_value") or 0, "redeemed": bool(a.get("redeemed_at")),
                "category": _rel_id(r, "category")}

    all_rewards = _parse("reward", rewards["data"], parse_reward, on_skip)
    family = None
    fam_id = by_name.get(cfg.family_profile)
    if fam_id:
        bal = points.get(fam_id) or 0
        goals = sorted((r for r in all_rewards if r["category"] == fam_id and not r["redeemed"]),
                       key=lambda r: r["points"])
        # next goal: the cheapest one not yet reached, else the biggest one already reached
        goal = next((g for g in goals if g["points"] > bal), goals[-1] if goals else None)
        family = {"stars": bal, "goal": goal and {k: goal[k] for k in ("name", "emoji", "points")}}

    def parse_event(e: dict) -> dict:
        a = _attrs(e)
        return {"title": _text(a, "summary") or "(busy)", "start": _time(a, "starts_at", cfg.tz, required=True),
                "end": _time(a, "ends_at", cfg.tz), "all_day": bool(a.get("all_day")),
                "location": _text(a, "location"), "who": cats.get(_rel_id(e, "category"))}

    return {"kids": kids, "family": family, "grabs": grabs,
            "events": _parse("event", events["data"], parse_event, on_skip)}


def fetch(sky, cfg: Config, now: dt.datetime, on_skip=log_skip) -> dict:
    today = now.date().isoformat()
    return build_model(
        cfg,
        categories=sky.get("/api/frames/{f}/categories"),
        reward_points=sky.get("/api/frames/{f}/reward_points"),
        # up-for-grabs chores are only returned when asked for explicitly
        chores=sky.get("/api/frames/{f}/chores", {"after": today, "before": today, "include_up_for_grabs": "true"}),
        rewards=sky.get("/api/frames/{f}/rewards"),
        events=sky.get("/api/frames/{f}/calendar_events", {
            "date_min": today, "date_max": (now.date() + dt.timedelta(days=2)).isoformat(),
            "timezone": str(cfg.tz)}),
        on_skip=on_skip,
    )


class Loader:
    """Skylight, cached for cfg.skylight_every seconds; on failure keeps the last good
    copy (with a note); without Skylight configured, reads <data_dir>/data.json. Skipped
    records are counted in the note, and logged when they are new or their reason changes."""

    def __init__(self, cfg: Config, sky=None, clock=time.time):
        self.cfg, self.sky, self.clock = cfg, sky, clock
        self.data: dict | None = None
        self.at = 0.0
        self.error: str | None = None
        self.logged: Counter[str] = Counter()   # skips already in the log

    def load(self, now: dt.datetime) -> dict:
        if self.sky is not None and self.clock() - self.at >= self.cfg.skylight_every:
            skips: list[str] = []
            try:
                self.data, self.error = fetch(self.sky, self.cfg, now, on_skip=skips.append), None
                self.logged &= Counter(skips)   # only a full response shows which ones are gone
                if skips:
                    self.data["note"] = f" · {len(skips)} Skylight item{'s' if len(skips) > 1 else ''} skipped"
                (self.cfg.data_dir / "skylight-last.json").write_text(json.dumps(self.data, indent=1))
            except Exception as e:
                traceback.print_exc()
                self.error = str(e)[:80]
            for skip in (Counter(skips) - self.logged).elements():
                log_skip(skip)
            self.logged |= Counter(skips)
            self.at = self.clock()
        if self.data:
            d = dict(self.data)
            if self.error:
                d["note"] = " · Skylight unreachable, showing last data" + d.get("note", "")
            return d
        static = Path(self.cfg.data_dir) / "data.json"
        if static.exists():
            return json.loads(static.read_text())
        return {"kids": [{"name": n, "stars": None, "chores": []} for n in self.cfg.kids],
                "family": None, "grabs": [], "events": [],
                "note": " · waiting for data" if self.sky is not None else " · no data source configured"}
