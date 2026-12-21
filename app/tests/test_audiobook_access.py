"""
services/audiobook_access: recording who the audiobook library check turned
away, best effort, by account identity only.
"""
import asyncio
import json
import unittest
from datetime import datetime
from unittest import mock

try:
    from app.models import AudiobookRefusal
    from app.services import audiobook_access
    from app.tests.helpers import make_sessionmaker
    from app.config import settings
    from app.integrations import plex_share
    from app.models import ListeningLog, ListeningPosition, Setting
    from app.services import insights
    from app.utils import identity_key
    from redis.exceptions import ConnectionError as RedisConnectionError
    HAVE_APP = True
except Exception:  # pragma: no cover - the laptop has no app dependencies
    HAVE_APP = False

IDENTITY = "plex:990001"
OTHER = "plex:990002"
SECTION = "14"
T1 = datetime(2026, 1, 2, 3, 4, 5)
T2 = datetime(2026, 1, 9, 10, 11, 12)
T3 = datetime(2026, 1, 10, 0, 0, 0)
T4 = datetime(2026, 1, 11, 0, 0, 0)


@unittest.skipUnless(HAVE_APP, "app import needs the container's dependencies")
class Recording(unittest.TestCase):
    def setUp(self):
        self.Session = make_sessionmaker()
        p = mock.patch.object(audiobook_access, "SessionLocal", self.Session)
        p.start()
        self.addCleanup(p.stop)

    def at(self, when):
        return mock.patch.object(audiobook_access, "_now_utc", return_value=when)

    def rows(self):
        db = self.Session()
        try:
            return {r.identity: (r.section, r.first_seen, r.last_seen, r.count, r.granted_at)
                    for r in db.query(AudiobookRefusal).all()}
        finally:
            db.close()

    def test_a_first_refusal_is_one_row(self):
        with self.at(T1):
            audiobook_access.note_refusal(IDENTITY, SECTION)
        self.assertEqual(self.rows(), {IDENTITY: (SECTION, T1, T1, 1, None)})

    def test_a_repeat_counts_up_and_keeps_first_seen(self):
        with self.at(T1):
            audiobook_access.note_refusal(IDENTITY, SECTION)
        with self.at(T2):
            audiobook_access.note_refusal(IDENTITY, "15")
        self.assertEqual(self.rows(), {IDENTITY: ("15", T1, T2, 2, None)})

    def test_accounts_are_counted_apart(self):
        with self.at(T1):
            audiobook_access.note_refusal(IDENTITY, SECTION)
            audiobook_access.note_refusal(OTHER, SECTION)
            audiobook_access.note_refusal(IDENTITY, SECTION)
        self.assertEqual(self.rows()[IDENTITY][3], 2)
        self.assertEqual(self.rows()[OTHER][3], 1)

    def test_granted_sets_the_time_on_a_refused_account(self):
        with self.at(T1):
            audiobook_access.note_refusal(IDENTITY, SECTION)
        with self.at(T2):
            audiobook_access.note_granted(IDENTITY)
        self.assertEqual(self.rows(), {IDENTITY: (SECTION, T1, T1, 1, T2)})

    def test_granted_keeps_the_first_pass_after_a_refusal(self):
        with self.at(T1):
            audiobook_access.note_refusal(IDENTITY, SECTION)
        with self.at(T2):
            audiobook_access.note_granted(IDENTITY)
        with self.at(T3):
            audiobook_access.note_granted(IDENTITY)
        self.assertEqual(self.rows()[IDENTITY][4], T2)

    def test_a_new_refusal_clears_the_grant(self):
        with self.at(T1):
            audiobook_access.note_refusal(IDENTITY, SECTION)
        with self.at(T2):
            audiobook_access.note_granted(IDENTITY)
        with self.at(T3):
            audiobook_access.note_refusal(IDENTITY, SECTION)
        self.assertEqual(self.rows(), {IDENTITY: (SECTION, T1, T3, 2, None)})
        with self.at(T4):
            audiobook_access.note_granted(IDENTITY)
        self.assertEqual(self.rows()[IDENTITY][4], T4)

    def test_granted_without_a_refusal_adds_no_row(self):
        audiobook_access.note_granted(IDENTITY)
        self.assertEqual(self.rows(), {})

    def test_an_identity_that_is_not_a_plex_account_is_not_recorded(self):
        for identity in ("", "local:abc", "oidc:xyz"):
            with self.subTest(identity=identity):
                audiobook_access.note_refusal(identity, SECTION)
                audiobook_access.note_granted(identity)
        self.assertEqual(self.rows(), {})

    def test_failures_never_raise_and_log_only_the_kind(self):
        for name, fail in (("session", mock.Mock(side_effect=RuntimeError(IDENTITY))),
                           ("execute", mock.Mock(return_value=mock.Mock(
                               execute=mock.Mock(side_effect=RuntimeError(IDENTITY)),
                               query=mock.Mock(side_effect=RuntimeError(IDENTITY)))))):
            with self.subTest(fails_at=name), mock.patch.object(audiobook_access, "SessionLocal", fail), \
                    self.assertLogs(audiobook_access.logger, level="WARNING") as logs:
                self.assertIsNone(audiobook_access.note_refusal(IDENTITY, SECTION))
                self.assertIsNone(audiobook_access.note_granted(IDENTITY))
            self.assertEqual(len(logs.output), 2)
            for line in logs.output:
                self.assertIn("RuntimeError", line)
                self.assertNotIn(IDENTITY, line)

    def test_a_failed_write_is_rolled_back_and_closed(self):
        db = mock.Mock(execute=mock.Mock(side_effect=RuntimeError("locked")))
        with mock.patch.object(audiobook_access, "SessionLocal", mock.Mock(return_value=db)), \
                self.assertLogs(audiobook_access.logger, level="WARNING"):
            audiobook_access.note_refusal(IDENTITY, SECTION)
        db.rollback.assert_called_once()
        db.close.assert_called_once()

    def test_nothing_is_cached_between_calls(self):
        # Each call opens its own session: a refusal is always a fresh write.
        with self.at(T1):
            audiobook_access.note_refusal(IDENTITY, SECTION)
        counting = mock.Mock(side_effect=self.Session)
        with mock.patch.object(audiobook_access, "SessionLocal", counting), self.at(T2):
            audiobook_access.note_refusal(IDENTITY, SECTION)
            audiobook_access.note_refusal(IDENTITY, SECTION)
        self.assertEqual(counting.call_count, 2)
        self.assertEqual(self.rows()[IDENTITY][3], 3)



LIBRARY = "integration.plex.audiobook_library"
EMAIL = "view-sentinel@example.com"
GAPS = {"state": "ok", "total": 3, "missing": [{"id": "990003", "name": "Share Name", "username": "share-user"}],
        "unknown": 1, "checked_at": "2026-01-11T00:00:00.000Z"}


@unittest.skipUnless(HAVE_APP, "app import needs the container's dependencies")
class View(unittest.TestCase):
    """view(), listeners() and the share cache, with plex.tv faked."""

    def setUp(self):
        from app.tests.test_ticket_claim_signin import FakeRedis
        self.Session = make_sessionmaker()
        self.db = self.Session()
        self.addCleanup(self.db.close)
        self.redis = FakeRedis()
        self.gaps = mock.AsyncMock(return_value=json.loads(json.dumps(GAPS)))
        self.people = mock.AsyncMock(return_value=("1", {"990002": "Plex Name"}))
        for p in (mock.patch("app.integrations.config.SessionLocal", self.Session),
                  mock.patch.object(audiobook_access, "SessionLocal", self.Session),
                  mock.patch.object(settings, "app_secret_key", "audiobook-view-secret"),
                  mock.patch.object(plex_share, "audiobook_share_gaps", self.gaps),
                  mock.patch.object(insights, "plex_people", self.people)):
            p.start()
            self.addCleanup(p.stop)

    def configure(self, section):
        self.db.add(Setting(key=LIBRARY, value=section))
        self.db.commit()

    def place(self, identity, at, source="web"):
        self.db.add(ListeningPosition(identity=identity, book_key="5:1", track_key="6", offset_ms=0, duration_ms=0,
                                      updated_at=at, device="Chrome", source=source))
        self.db.commit()

    def log(self, identity, at, source="web"):
        self.db.add(ListeningLog(identity=identity, book_key="5:1", track_key="6", offset_ms=0, event="checkin",
                                 at=at, source=source))
        self.db.commit()

    def view(self, refresh=False, r="default"):
        return asyncio.run(audiobook_access.view(self.db, self.redis if r == "default" else r, refresh=refresh))

    def test_listeners_are_web_only_with_first_from_the_log_and_last_from_either(self):
        self.place(IDENTITY, T2)
        self.log(IDENTITY, T1)
        self.place(OTHER, T3)
        self.log(OTHER, T4)
        self.place("plex:990009", T4, source="plex")
        self.log("local:abc", T4, source="local")
        self.assertEqual(audiobook_access.listeners(self.db), [(OTHER, T3, T4), (IDENTITY, T1, T2)])

    def test_with_no_section_plex_tv_is_not_asked(self):
        got = self.view()
        self.assertEqual((got["share"], got["section_configured"]), ({"state": "off"}, False))
        self.gaps.assert_not_called()

    def test_the_whole_answer_is_keyed_and_named(self):
        self.configure("14")
        with mock.patch.object(audiobook_access, "_now_utc", return_value=T1):
            audiobook_access.note_refusal(OTHER, "14")
        self.place(IDENTITY, T3)
        got = self.view()
        self.gaps.assert_awaited_once_with("14")
        self.assertEqual(got["share"], {"state": "ok", "total": 3, "unknown": 1, "checked_at": GAPS["checked_at"],
                                        "missing": [{"key": identity_key("plex:990003"), "name": "Share Name",
                                                     "username": "share-user"}]})
        self.assertEqual(got["listeners"], {"count": 1, "people": [
            {"key": identity_key(IDENTITY), "name": "Account 0001", "first": "2026-01-10T00:00:00.000Z",
             "last": "2026-01-10T00:00:00.000Z"}]})
        self.assertTrue(got["section_configured"])
        text = json.dumps(got)
        for raw in ("plex:", "990001", "990002", "990003"):
            self.assertNotIn(raw, text)

    def test_refusals_are_read_fresh_every_time(self):
        self.configure("14")
        self.assertEqual(self.view()["refusals"], [])
        with mock.patch.object(audiobook_access, "_now_utc", return_value=T1):
            audiobook_access.note_refusal(OTHER, "14")
        self.assertEqual(self.view()["refusals"], [
            {"key": identity_key(OTHER), "name": "Plex Name", "first_seen": "2026-01-02T03:04:05.000Z",
             "last_seen": "2026-01-02T03:04:05.000Z", "count": 1, "granted_at": None}])
        with mock.patch.object(audiobook_access, "_now_utc", return_value=T2):
            audiobook_access.note_granted(OTHER)
        self.assertEqual(self.view()["refusals"][0]["granted_at"], "2026-01-09T10:11:12.000Z")
        self.assertEqual([k for k in self.redis.data if "refus" in k], [])

    def test_the_share_check_is_kept_and_refresh_asks_again(self):
        self.configure("14")
        self.view()
        self.view()
        self.assertEqual(self.gaps.await_count, 1)
        self.assertIn(audiobook_access.SHARES_KEY, self.redis.data)
        self.view(refresh=True)
        self.assertEqual(self.gaps.await_count, 2)
        self.redis.ttl = mock.AsyncMock(return_value=17)
        with self.assertRaises(audiobook_access.RefreshTooSoon) as caught:
            self.view(refresh=True)                   # inside the cooldown: told, not the kept answer
        self.assertEqual((caught.exception.retry_after, self.gaps.await_count), (17, 2))
        self.redis.ttl.assert_awaited_once_with(audiobook_access.REFRESH_KEY)
        self.assertEqual(self.view()["share"]["total"], 3)    # a plain load is never held back
        self.assertEqual(self.gaps.await_count, 2)
        self.redis.data.pop(audiobook_access.REFRESH_KEY)
        self.view(refresh=True)
        self.assertEqual(self.gaps.await_count, 3)
        self.assertEqual(audiobook_access.REFRESH_COOLDOWN, 30)

    def test_retry_after_is_at_least_a_second(self):
        self.configure("14")
        self.view()
        self.view(refresh=True)
        for ttl, want in ((0, 1), (-2, 1), (1, 1), (30, 30)):
            self.redis.ttl = mock.AsyncMock(return_value=ttl)
            with self.assertRaises(audiobook_access.RefreshTooSoon) as caught:
                self.view(refresh=True)
            self.assertEqual(caught.exception.retry_after, want, ttl)
        self.redis.ttl = mock.AsyncMock(side_effect=RedisConnectionError("down"))
        with self.assertRaises(audiobook_access.RefreshTooSoon) as caught:
            self.view(refresh=True)
        self.assertEqual(caught.exception.retry_after, audiobook_access.REFRESH_COOLDOWN)

    def test_a_refresh_inside_the_cooldown_with_nothing_kept_asks_plex_tv(self):
        self.configure("14")
        self.view(refresh=True)
        self.redis.data.pop(audiobook_access.SHARES_KEY)
        self.assertEqual(self.view(refresh=True)["share"]["total"], 3)
        self.assertEqual(self.gaps.await_count, 2)

    def test_with_redis_down_a_refresh_still_asks_plex_tv(self):
        self.configure("14")
        down = mock.Mock()
        down.get = down.set = down.ttl = mock.AsyncMock(side_effect=RedisConnectionError("down"))
        for _ in range(2):
            self.assertEqual(self.view(refresh=True, r=down)["share"]["total"], 3)
        self.assertEqual(self.gaps.await_count, 2)

    def test_an_email_is_never_a_name_from_either_source(self):
        self.configure("14")
        self.gaps.return_value = {"state": "ok", "total": 2, "unknown": 0, "checked_at": GAPS["checked_at"],
                                  "missing": [{"id": "990003", "name": EMAIL, "username": EMAIL},
                                              {"id": "990004", "name": "Safe Share", "username": "safe"}]}
        self.people.return_value = ("1", {"990003": EMAIL, "990002": EMAIL, IDENTITY[5:]: EMAIL,
                                          "990004": "x" + EMAIL})
        with mock.patch.object(audiobook_access, "_now_utc", return_value=T1):
            audiobook_access.note_refusal(OTHER, "14")
        self.place(IDENTITY, T3)
        got = self.view()
        self.assertNotIn("@", json.dumps(got))
        self.assertEqual(got["share"]["missing"], [
            {"key": identity_key("plex:990003"), "name": "Account 0003", "username": ""},
            {"key": identity_key("plex:990004"), "name": "Safe Share", "username": "safe"}])
        self.assertEqual(got["refusals"][0]["name"], "Account 0002")
        self.assertEqual(got["listeners"]["people"][0]["name"], "Account 0001")

    def test_a_new_section_is_not_answered_from_the_old_ones_cache(self):
        self.configure("14")
        self.view()
        self.db.query(Setting).filter(Setting.key == LIBRARY).update({Setting.value: "15"})
        self.db.commit()
        self.view()
        self.assertEqual([c.args for c in self.gaps.await_args_list], [("14",), ("15",)])

    def test_plex_tv_down_is_unavailable_and_never_kept(self):
        self.configure("14")
        self.gaps.side_effect = plex_share.PlexShareUnavailable("Plex didn't answer")
        self.assertEqual(self.view()["share"], {"state": "unavailable"})
        self.assertNotIn(audiobook_access.SHARES_KEY, self.redis.data)

    def test_no_library_and_no_redis(self):
        self.configure("14")
        self.gaps.return_value = {"state": "no_library"}
        self.assertEqual(self.view(r=None)["share"], {"state": "no_library"})
        self.view(r=None)
        self.assertEqual(self.gaps.await_count, 2)


if __name__ == "__main__":
    unittest.main()
