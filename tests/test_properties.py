"""Skylight has no public API, so its responses can change without notice: one odd record
must cost only itself, and no text from Skylight may ever reach the page unescaped."""
import copy
import html
import json
from pathlib import Path

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from familydash.data import Loader, build_model
from familydash.render import build_html, place
from tests.conftest import at, make_cfg

# Fixed examples, so CI never fails on a case nobody has seen before.
settings.register_profile("familydash", max_examples=200, derandomize=True, deadline=None)
settings.load_profile("familydash")

API = json.loads((Path(__file__).parent / "fixtures" / "skylight_api.json").read_text())
CFG = make_cfg(star_sweep=True)
REMOVED = "<removed>"


def records(api, section):
    return api[section] if section == "reward_points" else api[section]["data"]


def model(api, cfg=CFG):
    return build_model(cfg, api["categories"], api["reward_points"], api["chores"], api["rewards"], api["events"])


def render(m, cfg=CFG):
    return "".join(build_html(cfg, m, at(h, day=d)) for h, d in ((9, 9), (18, 9), (9, 10)))


def field_paths(obj, prefix=()):
    """Every field inside a record, however deeply nested."""
    for key, value in obj.items():
        yield (*prefix, key)
        if isinstance(value, dict):
            yield from field_paths(value, (*prefix, key))


FIELDS = [(section, i, path) for section in API for i, r in enumerate(records(API, section)) for path in field_paths(r)]


def changed(*changes):
    """The fixture with each (section, index, path) set to a value, or removed."""
    api = copy.deepcopy(API)
    for (section, i, path), value in changes:
        obj = records(api, section)[i]
        for key in path[:-1]:
            obj = obj.get(key) if isinstance(obj, dict) else None
        if not isinstance(obj, dict):
            continue        # an earlier change already replaced the parent
        if value is REMOVED:
            obj.pop(path[-1], None)
        else:
            obj[path[-1]] = copy.deepcopy(value)
    return api


def without(section, i):
    api = copy.deepcopy(API)
    del records(api, section)[i]
    return api


def rows(m):
    """Everything listed on the dashboard, labelled with the list it is in."""
    return ([("chore", k["name"], c) for k in m["kids"] for c in k["chores"]]
            + [("grab", g) for g in m["grabs"]] + [("event", e) for e in m["events"]])


def check_others_survive(section, i, m):
    """Whatever happened to one record, all the others are still there and unchanged."""
    if section in ("categories", "reward_points"):      # either harmless, or as if the record weren't there
        assert m in (model(API), model(without(section, i)))
        return
    rest = model(without(section, i))
    assert [r for r in rows(rest) if r not in rows(m)] == []
    assert [k["stars"] for k in m["kids"]] == [k["stars"] for k in rest["kids"]]
    assert m["family"]["stars"] == rest["family"]["stars"] and m["family"]["goal"]


def test_any_single_field_null_or_removed_costs_only_its_own_record():
    failures = []
    for field in FIELDS:
        for value in (None, REMOVED):
            try:
                m = model(changed((field, value)))
                render(m)
                check_others_survive(*field[:2], m)
            except Exception as e:
                failures.append(f"{field} -> {value}: {e!r}"[:200])
    assert failures == []


# Up to two changes: every list in the fixture has at least three records, so some always stay usable.
JUNK = st.sampled_from([None, REMOVED, "", "junk", 0, 7, -1.5, True, [], ["x"], {}, {"x": 1}])


@given(st.lists(st.tuples(st.sampled_from(FIELDS), JUNK), min_size=1, max_size=2))
def test_unexpected_values_never_raise(changes):
    render(model(changed(*changes)))


@pytest.mark.parametrize("junk", [None, "junk", 7, [], {}])
@pytest.mark.parametrize("section", list(API))
def test_a_record_that_is_not_an_object_is_skipped(section, junk):
    api = copy.deepcopy(API)
    records(api, section)[0] = junk
    m = model(api)
    render(m)
    assert m == model(without(section, 0))


def test_malformed_event_is_logged_without_its_contents(capsys):
    m = model(changed((("events", 0, ("attributes", "starts_at")), "next Tuesday")))
    assert [e["title"] for e in m["events"]] == ["Board meeting", "No school"]
    out = capsys.readouterr().out
    assert out.count("\n") == 1 and "event" in out and "'e1'" in out and "starts_at" in out
    assert "Max swim" not in out and "next Tuesday" not in out


def test_well_formed_response_logs_nothing(capsys):
    model(API)
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("name", [None, REMOVED, ""])
def test_reward_without_a_name_gets_a_fallback_label(name):
    m = model(changed((("rewards", 0, ("attributes", "name")), name)))
    assert m["family"]["goal"] == {"name": "Reward", "emoji": "🍕", "points": 20}


def test_kid_whose_profile_is_unusable_is_not_given_unassigned_chores():
    m = model(changed((("categories", 0, ("id",)), None), (("chores", 6, ("relationships", "category")), None)))
    assert m["kids"][0] == {"name": "Ada", "stars": None, "chores": []}


# ------------------------------------------------------- whole response unusable: raise

@pytest.mark.parametrize("response", [None, [], {}, {"data": None}, {"data": {}}, {"data": "junk"}, {"errors": []}])
@pytest.mark.parametrize("section", ["categories", "chores", "rewards", "events"])
def test_response_without_a_data_list_raises(section, response):
    with pytest.raises((KeyError, TypeError, ValueError)):
        model({**API, section: response})


@pytest.mark.parametrize("response", [None, {}, {"data": []}, "junk"])
def test_reward_points_that_are_not_a_list_raise(response):
    with pytest.raises((TypeError, ValueError)):
        model({**API, "reward_points": response})


def test_field_missing_from_every_record_raises():
    """A renamed field is an API change, not a bad record: don't show an empty calendar."""
    n = len(records(API, "events"))
    with pytest.raises(ValueError, match="event"):
        model(changed(*((("events", i, ("attributes", "starts_at")), REMOVED) for i in range(n))))


def test_a_lone_malformed_event_is_just_skipped():
    api = changed((("events", 0, ("attributes", "starts_at")), REMOVED))
    del api["events"]["data"][1:]
    m = model(api)
    assert m == {**model(API), "events": []}


def test_empty_lists_are_fine():
    empty = {s: [] if s == "reward_points" else {"data": []} for s in API}
    assert model(empty) == {"kids": [{"name": n, "stars": None, "chores": []} for n in CFG.kids],
                            "family": None, "grabs": [], "events": []}


class Refreshes:
    """A Loader whose cache has always expired: each call is a refresh that sees `api`."""

    def __init__(self, data_dir):
        self.time = 0.0
        self.cfg = make_cfg(data_dir=data_dir)
        self.loader = Loader(self.cfg, self, clock=lambda: self.time)

    def get(self, path, params=None):
        if self.api is None:
            raise OSError("down")
        key = path.rsplit("/", 1)[1]
        return self.api[{"calendar_events": "events"}.get(key, key)]

    def __call__(self, api):
        self.api = api
        self.time += self.cfg.skylight_every
        return self.loader.load(at(9))


def footer(data):
    return build_html(CFG, data, at(9)).split('<div class="foot">')[1].split("</div>")[0]


@pytest.fixture
def refresh(tmp_path):
    return Refreshes(tmp_path)


BAD_EVENT = (("events", 0, ("attributes", "starts_at")), "next Tuesday")
BAD_CHORE = (("chores", 0, ("attributes",)), None)


def test_footer_counts_skipped_records_until_they_are_gone(refresh):
    assert footer(refresh(API)) == "updated 9:00 am"
    assert footer(refresh(changed(BAD_EVENT))) == "updated 9:00 am · 1 Skylight item skipped"
    assert footer(refresh(changed(BAD_EVENT, BAD_CHORE))) == "updated 9:00 am · 2 Skylight items skipped"
    assert footer(refresh(API)) == "updated 9:00 am"


def test_footer_still_counts_skipped_records_while_skylight_is_down(refresh):
    refresh(changed(BAD_EVENT))
    for _ in range(2):
        assert footer(refresh(None)).endswith("showing last data · 1 Skylight item skipped")


def test_skipped_record_is_logged_once_until_its_reason_changes(refresh, capsys):
    def log(api):
        refresh(api)
        return capsys.readouterr().out.splitlines()

    unreadable = "skylight: skipped event 'e1': unreadable time in starts_at"
    assert log(changed(BAD_EVENT)) == [unreadable]
    assert log(changed(BAD_EVENT)) == []
    assert log(changed(BAD_EVENT, BAD_CHORE)) == ["skylight: skipped chore '1': no attributes"]
    assert log(changed((BAD_EVENT[0], None))) == ["skylight: skipped event 'e1': no starts_at"]
    assert log(API) == []
    assert log(changed(BAD_EVENT)) == [unreadable]                  # back after being fixed: new again


def test_failed_refresh_does_not_make_skipped_records_log_again(refresh, capsys):
    refresh(changed(BAD_EVENT))
    refresh(None)
    capsys.readouterr()
    refresh(changed(BAD_EVENT))
    assert capsys.readouterr().out == ""


def test_records_that_make_a_response_unusable_are_logged_once(refresh, capsys):
    refresh(API)
    renamed = changed(*((("events", i, ("attributes", "starts_at")), REMOVED) for i in range(len(records(API, "events")))))
    refresh(renamed)
    assert capsys.readouterr().out.count("skipped event") == len(records(API, "events"))
    refresh(renamed)
    assert capsys.readouterr().out == ""


def test_loader_keeps_last_good_copy_when_a_response_has_no_data(tmp_path):
    class Sky:
        api = API

        def get(self, path, params=None):
            key = path.rsplit("/", 1)[1]
            return self.api[{"calendar_events": "events"}.get(key, key)]

    clock = [1000.0]
    cfg = make_cfg(data_dir=tmp_path)
    loader = Loader(cfg, Sky(), clock=lambda: clock[0])
    first = loader.load(at(9))
    Sky.api, clock[0] = {**API, "events": {}}, clock[0] + cfg.skylight_every
    stale = loader.load(at(9))
    assert stale["events"] == first["events"] and "note" in stale


# ------------------------------------------------------- escaping

TEXT = st.text(min_size=1, max_size=20) | st.text(alphabet="<>&\"'/=ab ", min_size=1, max_size=20)


def plain(text):
    return "".join("_" if c in "<>&\"'" else c for c in text)


def assert_adds_no_markup(page, plain_page):
    """Not one more markup character than the same page has with harmless text."""
    assert [page.count(c) for c in "<>\"'"] == [plain_page.count(c) for c in "<>\"'"]


@given(title=TEXT, location=TEXT, chore=TEXT, grab=TEXT, reward=TEXT, emoji=TEXT)
def test_text_is_always_escaped(**texts):
    def page(t):
        m = model(changed((("events", 0, ("attributes", "summary")), t["title"]),
                          (("events", 0, ("attributes", "location")), t["location"]),
                          (("chores", 1, ("attributes", "summary")), t["chore"]),
                          (("chores", 7, ("attributes", "summary")), t["grab"]),
                          (("chores", 7, ("attributes", "emoji_icon")), t["emoji"]),
                          (("rewards", 0, ("attributes", "name")), t["reward"]),
                          (("rewards", 0, ("attributes", "emoji_icon")), t["emoji"])))
        return build_html(CFG, m, at(9))

    out = page(texts)
    assert_adds_no_markup(out, page({k: plain(v) for k, v in texts.items()}))
    for text in (texts["title"], place(texts["location"]), texts["chore"], texts["grab"], texts["reward"], texts["emoji"]):
        assert html.escape(text) in out


@given(TEXT)
def test_profile_names_are_always_escaped(name):
    assume(name not in ("Ada", "family", "Parent"))

    def page(n):
        cfg = make_cfg(kids={"Ada": "#f472b6", n: "#60a5fa"}, star_sweep=True)
        return build_html(cfg, model(changed((("categories", 1, ("attributes", "label")), n)), cfg), at(9))

    out = page(name)
    assert_adds_no_markup(out, page(plain(name)))
    assert f'<span class="name">{html.escape(name)}</span>' in out      # the kid's card
    assert f"✓ {html.escape(name)}</span>" in out                       # who did the up-for-grabs chore
