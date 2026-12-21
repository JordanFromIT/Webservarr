"""
Notification poller: who gets alerts, and when.

* A monitor's snapshot in Redis keeps when its current status began. The
  marker is fixed when the change is first seen, because the status page only
  returns the last few dozen beats: for a long outage the visible "start"
  slides with every poll. (What a monitor change does, the status feed's
  outages and their pushes, is in test_status_feed.)
* Broadcasts reach users with a push subscription even when Redis holds no
  session for them (Redis is emptied on every restart, so right after a deploy
  nobody has one).
"""
import asyncio
import fnmatch
from datetime import datetime
import unittest
from unittest import mock

try:
    from app.models import NewsPost, NewsPushResult, Notification, PushSubscription, Setting, StatusUpdate, Ticket, TicketComment
    from app.services import notification_poller as poller
    from sqlalchemy.orm import Session as SASession

    from app.tests.test_push import make_session_factory
    HAVE_APP = True
except Exception:  # pragma: no cover - the laptop has no FastAPI
    HAVE_APP = False


class FakeRedis:
    """The slice of redis.asyncio the poller uses, with a hand-driven clock
    (expiry and the lease scripts are used by test_poller_lease)."""

    def __init__(self):
        self.now = 0.0
        self.store = {}
        self.hashes = {}
        self.expiry = {}

    def _live(self, key):
        exp = self.expiry.get(key)
        if exp is not None and exp <= self.now:
            self.store.pop(key, None)
            self.expiry.pop(key, None)
        return key in self.store

    async def get(self, key):
        return self.store[key] if self._live(key) else None

    async def set(self, key, value, nx=False, ex=None, get=False):
        old = self.store[key] if self._live(key) else None
        if nx and old is not None:
            return None
        self.store[key] = value.encode() if isinstance(value, str) else value
        if ex is not None:
            self.expiry[key] = self.now + ex
        else:
            self.expiry.pop(key, None)
        return old if get else True

    async def delete(self, *keys):
        n = 0
        for key in keys:
            if self._live(key):
                n += 1
            self.store.pop(key, None)
            self.expiry.pop(key, None)
        return n

    async def eval(self, script, numkeys, key, owner, *args):
        mine = self._live(key) and self.store[key] == owner.encode()
        if script == poller._RENEW_SCRIPT:
            if not mine:
                return 0
            self.expiry[key] = self.now + int(args[0])
            return 1
        if script == poller._RELEASE_SCRIPT:
            if not mine:
                return 0
            self.store.pop(key, None)
            self.expiry.pop(key, None)
            return 1
        raise AssertionError("unexpected script")

    async def scan(self, cursor, match="*", count=100):
        return 0, [k.encode() for k in self.hashes if fnmatch.fnmatch(k, match)]

    async def hgetall(self, key):
        key = key.decode() if isinstance(key, bytes) else key
        return {k.encode(): v.encode() for k, v in self.hashes.get(key, {}).items()}


def run(coro):
    return asyncio.run(coro)


@unittest.skipUnless(HAVE_APP, "app import needs the container's dependencies")
class MonitorSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.Session = make_session_factory()
        self.r = FakeRedis()
        self.pushed = []

    def _poll(self, status, since):
        monitors = [{"id": 7, "name": "Media", "status": status, "status_since": since,
                     "last_check": since}]

        async def fake_push(emails, title, body, category, url="/"):
            self.pushed.append((sorted(emails), title))
            return len(emails)

        with mock.patch.object(poller, "SessionLocal", self.Session), \
             mock.patch.object(poller, "send_push_to_users", fake_push), \
             mock.patch("app.integrations.uptime_kuma.read_monitors",
                        mock.AsyncMock(return_value=monitors)):
            run(poller._poll_monitors(self.r))
            run(poller.push_status_updates(self.r))

    def test_a_monitor_change_files_no_notification_of_its_own(self):
        # "service" alerts (one on every change) are retired: the status
        # feed posts an outage and pushes it once it has lasted.
        db = self.Session()
        try:
            db.add(PushSubscription(user_email="owner@example.com", endpoint="https://push.example.com/x",
                                    p256dh="p", auth="a"))
            db.commit()
        finally:
            db.close()
        for status in ("up", "down", "down", "up"):
            self._poll(status, None)       # each change dated when it is seen: a short outage
        db = self.Session()
        try:
            self.assertEqual(db.query(Notification).count(), 0)
        finally:
            db.close()
        self.assertEqual(self.pushed, [])

    def test_long_outage_with_a_sliding_window_keeps_one_marker(self):
        self._poll("up", "2026-01-01 10:00:00")
        # The run start is outside the status page's window: no status_since.
        self._poll("down", None)
        marker = self.r.store["poller:monitor:7"]
        self._poll("down", None)
        self._poll("down", None)
        self.assertEqual(self.r.store["poller:monitor:7"], marker)

    def test_marker_is_kept_while_the_status_holds(self):
        self._poll("up", "t0")
        self._poll("down", "t1")
        # Later polls report a different (slid) run start; the stored marker
        # from the first observation stands.
        self._poll("down", "t2")
        self.assertEqual(self.r.store["poller:monitor:7"], b"down|t1")

    def test_snapshot_from_an_older_version_is_understood(self):
        self.r.store["poller:monitor:7"] = b"up"   # pre-marker format
        self._poll("down", "t1")
        self.assertEqual(self.r.store["poller:monitor:7"], b"down|t1")
        self.r.store["poller:monitor:7"] = b"down"
        self._poll("down", "t1")
        db = self.Session()
        try:
            self.assertEqual([r.message for r in db.query(StatusUpdate).all()], ["Media is down"])
        finally:
            db.close()


@unittest.skipUnless(HAVE_APP, "app import needs the container's dependencies")
class AtomicDedupTests(unittest.TestCase):
    """Two pollers on the same item at once create one notification."""

    def test_concurrent_creators_insert_once(self):
        Session = make_session_factory()
        r = FakeRedis()
        db1, db2 = Session(), Session()
        try:
            args = ("owner@example.com", "service", "Media is down", "b", "monitor:7:down:t1")
            # Both table checks run before either commits, as in a race.
            first = run(poller._create_notification_once(r, db1, *args))
            second = run(poller._create_notification_once(r, db2, *args))
            db1.commit()
            db2.commit()
            self.assertIsNotNone(first)
            self.assertIsNone(second)
            self.assertEqual(db1.query(Notification).count(), 1)
        finally:
            db1.close()
            db2.close()

    def test_other_users_and_references_are_independent(self):
        Session = make_session_factory()
        r = FakeRedis()
        db = Session()
        try:
            a = run(poller._create_notification_once(r, db, "a@example.com", "service", "t", "b", "ref1"))
            b = run(poller._create_notification_once(r, db, "b@example.com", "service", "t", "b", "ref1"))
            c = run(poller._create_notification_once(r, db, "a@example.com", "service", "t", "b", "ref2"))
            self.assertTrue(a and b and c)
        finally:
            db.close()


@unittest.skipUnless(HAVE_APP, "app import needs the container's dependencies")
class FailedSaveTests(unittest.TestCase):
    """A notification that fails to save is not lost, and costs nobody else theirs."""

    def _failing_commit_for(self, bad_email, times=1):
        """Patch Session.commit to fail while a row for bad_email is pending."""
        real_commit = SASession.commit
        state = {"left": times}

        def commit(session):
            pending = [o for o in session.new if isinstance(o, Notification)]
            if state["left"] and any(o.user_email == bad_email for o in pending):
                state["left"] -= 1
                raise RuntimeError("disk I/O error")
            return real_commit(session)

        return mock.patch.object(SASession, "commit", autospec=True, side_effect=commit)

    def test_failed_commit_releases_the_claim_and_a_retry_saves_it(self):
        Session = make_session_factory()
        r = FakeRedis()
        args = ("owner@example.com", "service", "Media is down", "b", "monitor:7:down:t1")
        db = Session()
        try:
            with self._failing_commit_for("owner@example.com"):
                with self.assertLogs(poller.logger, level="WARNING"):
                    self.assertIsNone(run(poller._create_notification_once(r, db, *args)))
            self.assertEqual([k for k in r.store if k.startswith("poller:notified:")], [])
            self.assertIsNotNone(run(poller._create_notification_once(r, db, *args)))
            self.assertEqual(db.query(Notification).count(), 1)
        finally:
            db.close()

    def test_claim_is_short_lived(self):
        self.assertLessEqual(poller.DEDUP_CLAIM_TTL, 15 * 60)


@unittest.skipUnless(HAVE_APP, "app import needs the container's dependencies")
class NewsBaselineTests(unittest.TestCase):
    """News gates on the stored last-check time, not on a per-process flag."""

    def setUp(self):
        self.Session = make_session_factory()
        self.r = FakeRedis()
        db = self.Session()
        try:
            db.add(PushSubscription(user_email="owner@example.com",
                                    endpoint="https://push.example.com/x", p256dh="p", auth="a"))
            db.add(NewsPost(title="Maintenance tonight", content="x", content_html="x",
                            author_id="1", author_name="admin", published=True,
                            published_at=datetime(2026, 1, 1, 12, 0)))
            db.commit()
        finally:
            db.close()

    def _poll(self):
        async def fake_push(*a, **kw):
            return {"attempted": 1, "succeeded": 1}

        with mock.patch.object(poller, "SessionLocal", self.Session), \
             mock.patch.object(poller, "dispatch_push", fake_push), \
             mock.patch.object(poller, "send_push_to_users", side_effect=AssertionError("news uses dispatch_push")):
            run(poller._poll_news(self.r))

    def _count(self):
        db = self.Session()
        try:
            return db.query(Notification).filter(Notification.category == "news").count()
        finally:
            db.close()

    def test_empty_redis_seeds_silently(self):
        self._poll()
        self.assertEqual(self._count(), 0)

    def test_new_leader_announces_posts_since_the_stored_check(self):
        self.r.store["poller:news:last_check"] = b"2026-01-01T11:00:00"
        self._poll()
        self.assertEqual(self._count(), 1)


@unittest.skipUnless(HAVE_APP, "app import needs the container's dependencies")
class NewsPushResultTests(unittest.TestCase):
    """Each news post the poller pushes gets one row of counts for the admin:
    people notified, devices targeted, succeeded and failed. No emails."""

    EMAILS = ("reader-one@example.com", "reader-two@example.com", "reader-off@example.com")

    def setUp(self):
        self.Session = make_session_factory()
        self.r = FakeRedis()
        self.r.store["poller:news:last_check"] = b"2026-01-01T11:00:00"
        self.dispatched = []
        self.results = {}
        self.on_dispatch = None  # called with the post title, before the result is returned
        db = self.Session()
        try:
            for i, email in enumerate(self.EMAILS):
                db.add(PushSubscription(user_email=email, endpoint=f"https://push.example.com/{i}",
                                        p256dh="p", auth="a"))
            # One reader turned news notifications off.
            db.add(Setting(key=f"notify.{poller._email_hash(self.EMAILS[2])}.news", value="false"))
            db.commit()
        finally:
            db.close()

    def _post(self, title, minute=0):
        db = self.Session()
        try:
            post = NewsPost(title=title, content="x", content_html="x", author_id="1", author_name="admin",
                            published=True, published_at=datetime(2026, 1, 1, 12, minute))
            db.add(post)
            db.commit()
            return post.id
        finally:
            db.close()

    def _poll(self):
        async def fake_dispatch(emails, title, body, category, url="/"):
            self.dispatched.append((sorted(emails), body, category))
            if self.on_dispatch:
                self.on_dispatch(body)
            return self.results.get(body, {"attempted": 0, "succeeded": 0})

        with mock.patch.object(poller, "SessionLocal", self.Session), \
             mock.patch.object(poller, "dispatch_push", fake_dispatch), \
             mock.patch.object(poller, "send_push_to_users", side_effect=AssertionError("news uses dispatch_push")):
            run(poller._poll_news(self.r))

    def _rows(self):
        db = self.Session()
        try:
            return {row.post_id: (row.people, row.targeted, row.succeeded, row.failed)
                    for row in db.query(NewsPushResult).all()}
        finally:
            db.close()

    def _sent_at(self, post_id):
        db = self.Session()
        try:
            return db.query(NewsPushResult.sent_at).filter(NewsPushResult.post_id == post_id).scalar()
        finally:
            db.close()

    def _delete(self, model, *criteria):
        db = self.Session()
        try:
            db.query(model).filter(*criteria).delete(synchronize_session=False)
            db.commit()
        finally:
            db.close()

    def _row_values(self):
        db = self.Session()
        try:
            return [str(getattr(row, c.name)) for row in db.query(NewsPushResult).all()
                    for c in NewsPushResult.__table__.columns]
        finally:
            db.close()

    def test_a_row_records_people_devices_and_outcome(self):
        post_id = self._post("Maintenance tonight")
        self.results["Maintenance tonight"] = {"attempted": 3, "succeeded": 2}
        self._poll()
        self.assertEqual(self.dispatched, [(sorted(self.EMAILS[:2]), "Maintenance tonight", "news")])
        self.assertEqual(self._rows(), {post_id: (2, 3, 2, 1)})

    def test_a_post_that_reached_no_device_still_gets_a_row(self):
        post_id = self._post("Quiet news")
        self._poll()
        self.assertEqual(self._rows(), {post_id: (2, 0, 0, 0)})

    def test_a_post_nobody_is_notified_of_gets_a_zero_row_and_no_push(self):
        post_id = self._post("Already announced")
        db = self.Session()
        try:
            for email in self.EMAILS[:2]:
                db.add(Notification(user_email=email, category="news", title="New announcement",
                                    body="Already announced", reference_id=f"news:{post_id}"))
            db.commit()
        finally:
            db.close()
        self._poll()
        self.assertEqual(self.dispatched, [])
        self.assertEqual(self._rows(), {post_id: (0, 0, 0, 0)})

    def test_a_later_push_of_the_same_post_adds_to_the_row(self):
        post_id = self._post("Maintenance tonight")
        self.results["Maintenance tonight"] = {"attempted": 2, "succeeded": 2}
        self._poll()
        # A new reader arrives; the post is seen again (the stored check is older).
        db = self.Session()
        try:
            db.add(PushSubscription(user_email="reader-new@example.com", endpoint="https://push.example.com/n",
                                    p256dh="p", auth="a"))
            db.commit()
        finally:
            db.close()
        self.r.store["poller:news:last_check"] = b"2026-01-01T11:00:00"
        self.results["Maintenance tonight"] = {"attempted": 1, "succeeded": 0}
        self._poll()
        self.assertEqual(self.dispatched[-1][0], ["reader-new@example.com"])
        self.assertEqual(self._rows(), {post_id: (3, 3, 2, 1)})

    def test_a_later_push_keeps_the_first_sent_at(self):
        post_id = self._post("Maintenance tonight")
        self.results["Maintenance tonight"] = {"attempted": 2, "succeeded": 2}
        self._poll()
        first = self._sent_at(post_id)
        db = self.Session()
        try:
            db.add(PushSubscription(user_email="reader-new@example.com", endpoint="https://push.example.com/n",
                                    p256dh="p", auth="a"))
            db.commit()
        finally:
            db.close()
        self.r.store["poller:news:last_check"] = b"2026-01-01T11:00:00"
        self._poll()
        self.assertEqual(len(self.dispatched), 2)
        self.assertEqual(self._sent_at(post_id), first)

    def test_a_later_pass_that_notifies_nobody_leaves_the_row_alone(self):
        post_id = self._post("Maintenance tonight")
        self.results["Maintenance tonight"] = {"attempted": 2, "succeeded": 1}
        self._poll()
        first = self._sent_at(post_id)
        # Seen again: everyone already has it (dedup), so nothing is dispatched.
        self.r.store["poller:news:last_check"] = b"2026-01-01T11:00:00"
        self._poll()
        self.assertEqual(len(self.dispatched), 1)
        self.assertEqual(self._rows(), {post_id: (2, 2, 1, 1)})
        self.assertEqual(self._sent_at(post_id), first)

    def test_with_nobody_reachable_each_new_post_gets_a_zero_row(self):
        self._delete(PushSubscription)
        first = self._post("First post", minute=0)
        second = self._post("Second post", minute=1)
        self._poll()
        self.assertEqual(self.dispatched, [])
        self.assertEqual(self._rows(), {first: (0, 0, 0, 0), second: (0, 0, 0, 0)})

    def test_a_post_deleted_during_its_push_leaves_no_row(self):
        post_id = self._post("Deleted soon")
        self.results["Deleted soon"] = {"attempted": 2, "succeeded": 2}
        self.on_dispatch = lambda title: self._delete(NewsPost, NewsPost.id == post_id)
        self._poll()
        self.assertEqual(len(self.dispatched), 1)
        self.assertEqual(self._rows(), {})

    def test_a_failed_dispatch_records_the_people_and_moves_on(self):
        first = self._post("First post", minute=0)
        second = self._post("Second post", minute=1)
        self.results["Second post"] = {"attempted": 2, "succeeded": 2}

        def fail_first(title):
            if title == "First post":
                raise RuntimeError("database is locked for reader-one@example.com")

        self.on_dispatch = fail_first
        with self.assertLogs(poller.logger, level="WARNING") as logs:
            self._poll()
        self.assertEqual(sorted(d[1] for d in self.dispatched), ["First post", "Second post"])
        self.assertEqual(self._rows(), {first: (2, 0, 0, 0), second: (2, 2, 2, 0)})
        self.assertIn(f"news post {first} could not be sent: RuntimeError", "\n".join(logs.output))
        for line in logs.output:
            self.assertNotIn("@", line)

    def test_a_failed_write_does_not_stop_the_next_post(self):
        first = self._post("First post", minute=0)
        second = self._post("Second post", minute=1)
        self.results = {"First post": {"attempted": 2, "succeeded": 2},
                        "Second post": {"attempted": 2, "succeeded": 1}}
        real_execute = SASession.execute
        state = {"left": 1}

        def execute(session, statement, *args, **kwargs):
            table = getattr(statement, "table", None)
            if state["left"] and getattr(table, "name", None) == NewsPushResult.__tablename__:
                state["left"] -= 1
                raise RuntimeError("database is locked by reader-one@example.com")
            return real_execute(session, statement, *args, **kwargs)

        with mock.patch.object(SASession, "execute", autospec=True, side_effect=execute), \
             self.assertLogs(poller.logger, level="WARNING") as logs:
            self._poll()
        self.assertEqual(state["left"], 0)
        rows = self._rows()
        self.assertEqual(len(rows), 1)
        failed_id = ({first, second} - set(rows)).pop()
        self.assertIn(f"news post {failed_id}: RuntimeError", "\n".join(logs.output))
        # Both posts were still announced and pushed.
        self.assertEqual(sorted(d[1] for d in self.dispatched), ["First post", "Second post"])
        db = self.Session()
        try:
            self.assertEqual(db.query(Notification).filter(Notification.category == "news").count(), 4)
        finally:
            db.close()
        for line in logs.output:
            self.assertNotIn("@", line)

    def test_no_email_in_the_row_or_the_logs(self):
        self._post("Maintenance tonight")
        self.results["Maintenance tonight"] = {"attempted": 2, "succeeded": 2}
        with self.assertLogs(poller.logger, level="DEBUG") as logs:
            poller.logger.debug("marker")  # assertLogs needs at least one line
            self._poll()
        self.assertEqual(len(self._rows()), 1)
        for value in self._row_values():
            self.assertNotIn("@", value)
        for line in logs.output:
            self.assertNotIn("@", line)


@unittest.skipUnless(HAVE_APP, "app import needs the container's dependencies")
class TicketAlertTests(unittest.TestCase):
    """Ticket alerts go to the creator's recorded email, never by username.

    Usernames come from separate namespaces (local accounts, Plex handles,
    OIDC preferred_username), so a Plex user named like the local admin must
    never receive the admin's ticket replies.
    """

    def setUp(self):
        self.Session = make_session_factory()
        self.r = FakeRedis()
        self.pushed = []

    def _ticket(self, creator_email, creator_identity=None):
        db = self.Session()
        try:
            t = Ticket(title="Buffering", description="d", category="other", status="open",
                       creator_username="bob", creator_name="Bob", creator_email=creator_email,
                       creator_identity=creator_identity)
            db.add(t)
            db.commit()
            tid = t.id
        finally:
            db.close()
        self.r.store[f"poller:ticket:{tid}"] = b"0:open"   # baseline
        db = self.Session()
        try:
            db.add(TicketComment(ticket_id=tid, author_username="admin",
                                 author_name="Admin", is_admin=True, message="Fixed"))
            db.commit()
        finally:
            db.close()

    def _subscribe(self, email):
        db = self.Session()
        try:
            db.add(PushSubscription(user_email=email, endpoint=f"https://push.example.com/{email}",
                                    p256dh="p", auth="a"))
            db.commit()
        finally:
            db.close()

    def _poll(self):
        async def fake_push(emails, title, body, category, url="/"):
            self.pushed.append((sorted(emails), title))
            return 1

        with mock.patch.object(poller, "SessionLocal", self.Session), \
             mock.patch.object(poller, "send_push_to_users", fake_push):
            run(poller._poll_tickets(self.r))

    def _rows(self):
        db = self.Session()
        try:
            return [(n.user_email, n.title) for n in db.query(Notification).all()]
        finally:
            db.close()

    def test_creator_is_reached_by_email_with_no_session(self):
        self._subscribe("bob@plex.example")
        self._ticket("bob@plex.example")
        self._poll()
        self.assertEqual(self._rows(), [("bob@plex.example", "New response on your ticket")])
        self.assertEqual(self.pushed, [(["bob@plex.example"], "New response on your ticket")])

    def test_same_username_on_another_sign_in_method_gets_nothing(self):
        # The creator is Plex "bob"; a local account also called "bob" is
        # signed in and subscribed. Only the creator may be alerted.
        self._subscribe("bob@plex.example")
        self._subscribe("bob@local.example")
        self.r.hashes["session:local"] = {"username": "bob", "email": "bob@local.example"}
        self._ticket("bob@plex.example")
        self._poll()
        self.assertEqual(self._rows(), [("bob@plex.example", "New response on your ticket")])

    def test_unreachable_creator_is_not_replaced_by_a_username_match(self):
        self._subscribe("bob@local.example")
        self.r.hashes["session:local"] = {"username": "bob", "email": "bob@local.example"}
        self._ticket("bob@plex.example")     # creator: no session, no push
        self._poll()
        self.assertEqual(self._rows(), [])

    def test_a_ticket_without_email_reaches_its_owners_live_session_by_identity(self):
        # The owner signed in through Authentik: another username, the same
        # Plex account, so the same identity.
        self.r.hashes["session:x"] = {"username": "robert", "email": "Bob@Example.com",
                                      "auth_method": "oidc", "user_id": "sub-1",
                                      "plex_account_id": "123456", "plex_token": "t"}
        self._ticket(None, creator_identity="plex:123456")
        self._poll()
        self.assertEqual(self._rows(), [("bob@example.com", "New response on your ticket")])

    def test_a_namesakes_session_is_never_the_recipient(self):
        # A local "bob" is signed in; the ticket is Plex bob's.
        self.r.hashes["session:local"] = {"username": "bob", "email": "bob@local.example",
                                          "auth_method": "simple", "user_id": "7", "account_uid": "u-7"}
        self._ticket(None, creator_identity="plex:123456")
        self._poll()
        self.assertEqual(self._rows(), [])

    def test_a_ticket_with_no_identity_and_no_email_reaches_nobody(self):
        # The username alone never picks a recipient.
        self.r.hashes["session:x"] = {"username": "bob", "email": "bob@example.com",
                                      "auth_method": "plex", "user_id": "123456",
                                      "plex_account_id": "123456"}
        self._ticket(None)
        self._poll()
        self.assertEqual(self._rows(), [])

    def test_legacy_ticket_without_session_gets_nothing(self):
        self._subscribe("bob@example.com")
        self._ticket(None)
        self._poll()
        self.assertEqual(self._rows(), [])


@unittest.skipUnless(HAVE_APP, "app import needs the container's dependencies")
class StatusSinceTests(unittest.TestCase):
    """get_monitors reports when the current status began."""

    def _monitors(self, beats):
        from app.integrations import uptime_kuma

        class Resp:
            def __init__(self, data):
                self.status_code = 200
                self._data = data

            def json(self):
                return self._data

        class Client:
            def __init__(self, **kw):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

            async def get(self, url, **kw):
                if "/heartbeat/" in url:
                    return Resp({"heartbeatList": {"7": beats}, "uptimeList": {}})
                return Resp({"publicGroupList": []})

        with mock.patch.object(uptime_kuma, "_get_config",
                               return_value={"url": "http://kuma.invalid", "slug": "s"}), \
             mock.patch.object(uptime_kuma.httpx, "AsyncClient", Client):
            return run(uptime_kuma.get_monitors())

    def test_status_since_is_the_first_beat_of_the_current_run(self):
        beats = [
            {"status": 1, "time": "t1"},
            {"status": 0, "time": "t2"},
            {"status": 0, "time": "t3"},
            {"status": 0, "time": "t4"},
        ]
        mon = self._monitors(beats)[0]
        self.assertEqual(mon["status"], "down")
        self.assertEqual(mon["status_since"], "t2")
        self.assertEqual(mon["last_check"], "t4")

    def test_status_since_is_none_when_the_run_fills_the_window(self):
        beats = [{"status": 0, "time": f"t{i}"} for i in range(50)]
        mon = self._monitors(beats)[0]
        self.assertEqual(mon["status"], "down")
        self.assertIsNone(mon["status_since"])


if __name__ == "__main__":
    unittest.main()
