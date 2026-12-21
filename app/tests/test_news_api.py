"""
GET /api/news/ draft gating.

The /news page asks for published_only=false when the viewer is an admin, so
admins can see and manage drafts in place. The server, not the page, decides
who gets drafts: a member who sends the same flag still gets published posts
only, and never the editor's `content` copy.
"""
import unittest
from unittest import mock

try:
    from app.tests import helpers
    HAVE_APP = True
except Exception:  # pragma: no cover
    HAVE_APP = False


@unittest.skipUnless(HAVE_APP, "app import needs the container's dependencies")
class DraftGating(unittest.TestCase):
    user = None

    def setUp(self):
        from app.models import NewsPost

        self.Session = helpers.make_sessionmaker()
        db = self.Session()
        live = NewsPost(title="Live post", content="<p>live</p>", content_html="<p>live</p>",
                        author_id="a", author_name="Admin", published=True)
        draft = NewsPost(title="Draft post", content="<p>draft</p>", content_html="<p>draft</p>",
                         author_id="a", author_name="Admin", published=False)
        db.add_all([live, draft])
        db.commit()
        self.draft_id = draft.id
        db.close()
        self.setup_patch = mock.patch("app.routers.setup.is_setup_completed", return_value=True)
        self.setup_patch.start()

    def tearDown(self):
        helpers.reset_overrides()
        self.setup_patch.stop()

    def titles(self, client, query):
        r = client.get("/api/news/" + query)
        self.assertEqual(r.status_code, 200, r.text)
        return sorted(p["title"] for p in r.json()), r.json()

    def test_a_member_asking_for_drafts_gets_published_posts_only(self):
        client = helpers.api_client(self.Session, helpers.MEMBER)
        titles, posts = self.titles(client, "?published_only=false&limit=21&offset=0")
        self.assertEqual(titles, ["Live post"])
        self.assertTrue(all("content" not in p for p in posts))
        self.assertEqual(client.get(f"/api/news/{self.draft_id}").status_code, 404)

    def test_an_admin_asking_for_drafts_gets_them(self):
        client = helpers.api_client(self.Session, helpers.ADMIN)
        titles, posts = self.titles(client, "?published_only=false&limit=21&offset=0")
        self.assertEqual(titles, ["Draft post", "Live post"])
        self.assertTrue(all("content" in p for p in posts))
        r = client.get(f"/api/news/{self.draft_id}")
        self.assertEqual((r.status_code, r.json()["published"]), (200, False))

    def test_without_the_flag_even_an_admin_gets_published_posts_only(self):
        # The homepage feed omits the flag; an admin's home must not show drafts.
        client = helpers.api_client(self.Session, helpers.ADMIN)
        titles, _ = self.titles(client, "?limit=21")
        self.assertEqual(titles, ["Live post"])


@unittest.skipUnless(HAVE_APP, "app import needs the container's dependencies")
class SeededPostOpensRendered(unittest.TestCase):
    """The seeded posts keep Markdown in `content` and rendered HTML in
    `content_html`. The /news editor opens content_html, so an admin's single
    post read must carry it, rendered, next to the Markdown copy."""

    def setUp(self):
        from app.seed import seed_default_news

        self.Session = helpers.make_sessionmaker()
        db = self.Session()
        seed_default_news(db)
        db.close()
        self.setup_patch = mock.patch("app.routers.setup.is_setup_completed", return_value=True)
        self.setup_patch.start()

    def tearDown(self):
        helpers.reset_overrides()
        self.setup_patch.stop()

    def test_admin_read_of_a_seeded_post_carries_rendered_html(self):
        client = helpers.api_client(self.Session, helpers.ADMIN)
        posts = client.get("/api/news/?published_only=false&limit=21").json()
        example = next(p for p in posts if p["title"].startswith("[Example]"))
        r = client.get(f"/api/news/{example['id']}")
        self.assertEqual(r.status_code, 200, r.text)
        post = r.json()
        self.assertIn("**Note:**", post["content"])            # the Markdown copy
        html = post["content_html"]                              # what the editor opens
        self.assertIn("<blockquote>", html)
        self.assertIn("<strong>Note:</strong>", html)
        self.assertIn("<strong>News</strong> page", html)
        self.assertNotIn("**", html)
        # The affected services are a real list (a blank line before it in the seed).
        self.assertIn("<ul>", html)
        self.assertIn("<li>Media streaming (Plex)</li>", html)
        self.assertIn("<li>Media requests (Seerr)</li>", html)


PUSH_KEYS = {"sent_at", "people", "targeted", "succeeded", "failed"}


@unittest.skipUnless(HAVE_APP, "app import needs the container's dependencies")
class PushResults(unittest.TestCase):
    """An admin's news reads carry what each post's push notification reached
    (``push``). Nobody else ever gets the key: not a member, not an anonymous
    reader, not Home's server-rendered news cards."""

    def setUp(self):
        from datetime import datetime, timedelta

        from sqlalchemy import event

        from app.models import NewsPost, NewsPushResult

        self.Session = helpers.make_sessionmaker()
        now = datetime.utcnow()
        db = self.Session()
        tracked = NewsPost(title="Tracked", content="<p>t</p>", content_html="<p>t</p>",
                           author_id="a", author_name="Admin", published=True,
                           published_at=now - timedelta(hours=1), created_at=now - timedelta(hours=1))
        untracked = NewsPost(title="Untracked", content="<p>u</p>", content_html="<p>u</p>",
                             author_id="a", author_name="Admin", published=True,
                             published_at=now - timedelta(hours=2), created_at=now - timedelta(hours=2))
        draft = NewsPost(title="Draft", content="<p>d</p>", content_html="<p>d</p>",
                         author_id="a", author_name="Admin", published=False)
        db.add_all([tracked, untracked, draft])
        db.commit()
        self.ids = {"Tracked": tracked.id, "Untracked": untracked.id, "Draft": draft.id}
        db.add(NewsPushResult(post_id=tracked.id, sent_at=datetime(2026, 1, 2, 3, 4, 5),
                              people=3, targeted=5, succeeded=4, failed=1))
        db.commit()
        db.close()

        # Every statement that reads or writes the push table, to pin one read per list.
        self.push_statements = []
        engine = self.Session.kw["bind"]

        def _seen(conn, cursor, statement, *args):
            if "news_push_results" in statement:
                self.push_statements.append(statement)

        event.listen(engine, "before_cursor_execute", _seen)
        self.addCleanup(event.remove, engine, "before_cursor_execute", _seen)
        self.setup_patch = mock.patch("app.routers.setup.is_setup_completed", return_value=True)
        self.setup_patch.start()

    def tearDown(self):
        helpers.reset_overrides()
        self.setup_patch.stop()

    def by_title(self, client, query):
        r = client.get("/api/news/" + query)
        self.assertEqual(r.status_code, 200, r.text)
        return {p["title"]: p for p in r.json()}

    def test_an_admin_list_carries_each_posts_push(self):
        client = helpers.api_client(self.Session, helpers.ADMIN)
        posts = self.by_title(client, "?published_only=false&limit=21")
        self.assertEqual(posts["Tracked"]["push"], {
            "sent_at": "2026-01-02T03:04:05.000Z", "people": 3, "targeted": 5,
            "succeeded": 4, "failed": 1,
        })
        self.assertEqual(set(posts["Tracked"]["push"]), PUSH_KEYS)
        self.assertEqual(posts["Untracked"]["push"], {"tracked": False})
        self.assertIn("push", posts["Draft"])
        self.assertIsNone(posts["Draft"]["push"])

    def test_an_admin_list_reads_the_push_table_once(self):
        client = helpers.api_client(self.Session, helpers.ADMIN)
        self.by_title(client, "?published_only=false&limit=21")
        self.assertEqual(len(self.push_statements), 1, self.push_statements)

    def test_an_admin_single_post_read_carries_its_push(self):
        client = helpers.api_client(self.Session, helpers.ADMIN)
        got = {title: client.get(f"/api/news/{pid}").json().get("push", "absent")
               for title, pid in self.ids.items()}
        self.assertEqual(got["Tracked"]["targeted"], 5)
        self.assertEqual(got["Untracked"], {"tracked": False})
        self.assertIsNone(got["Draft"])

    def assert_no_push_anywhere(self, user):
        client = helpers.api_client(self.Session, user)
        for query in ("", "?published_only=false&limit=21", "?limit=4&max_age_days=30"):
            posts = self.by_title(client, query)
            self.assertEqual(sorted(posts), ["Tracked", "Untracked"])
            for post in posts.values():
                self.assertNotIn("push", post)
        for title in ("Tracked", "Untracked"):
            r = client.get(f"/api/news/{self.ids[title]}")
            self.assertEqual(r.status_code, 200, r.text)
            self.assertNotIn("push", r.json())
        self.assertEqual(self.push_statements, [])

    def test_a_member_never_gets_push(self):
        self.assert_no_push_anywhere(helpers.MEMBER)

    def test_an_anonymous_reader_never_gets_push(self):
        self.assert_no_push_anywhere(None)

    def test_homes_server_rendered_news_never_gets_push(self):
        from app import home_news, main

        with mock.patch("app.database.SessionLocal", self.Session):
            news = main._home_news({})
        self.assertEqual(sorted(p["title"] for p in news["posts"]), ["Tracked", "Untracked"])
        for post in news["posts"]:
            self.assertNotIn("push", post)
        html = home_news.render_home_news(news["posts"], news["count"], news["now_ms"])
        self.assertNotIn("push", html.lower().replace("push_pin", ""))
        self.assertEqual(self.push_statements, [])

    def test_a_post_published_minutes_ago_with_no_result_is_pending(self):
        # The poller has not written the row yet: not "sent before results
        # were recorded". Untracked (published hours ago) stays untracked.
        from datetime import datetime, timedelta

        from app.models import NewsPost

        db = self.Session()
        fresh = NewsPost(title="Fresh", content="<p>f</p>", content_html="<p>f</p>",
                         author_id="a", author_name="Admin", published=True,
                         published_at=datetime.utcnow() - timedelta(minutes=1))
        db.add(fresh)
        db.commit()
        fresh_id = fresh.id
        db.close()
        client = helpers.api_client(self.Session, helpers.ADMIN)
        posts = self.by_title(client, "?published_only=false&limit=21")
        self.assertEqual(posts["Fresh"]["push"], {"pending": True})
        self.assertEqual(posts["Untracked"]["push"], {"tracked": False})
        self.assertEqual(client.get(f"/api/news/{fresh_id}").json()["push"], {"pending": True})

    def test_writes_answer_with_the_push_a_read_would(self):
        client = helpers.api_client(self.Session, helpers.ADMIN, headers=helpers.SAME_ORIGIN)
        for title in ("Tracked", "Untracked", "Draft"):
            with self.subTest(title=title):
                pid = self.ids[title]
                r = client.put(f"/api/news/{pid}", json={"pinned": True})
                self.assertEqual(r.status_code, 200, r.text)
                self.assertEqual(r.json()["push"], client.get(f"/api/news/{pid}").json()["push"])
        self.assertEqual(client.put(f"/api/news/{self.ids['Tracked']}",
                                    json={"pinned": False}).json()["push"]["targeted"], 5)

        r = client.post("/api/news/", json={"title": "Now", "content": "<p>n</p>", "published": True})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(r.json()["push"], {"pending": True})
        self.assertIn("content", r.json())
        r = client.post("/api/news/", json={"title": "Later", "content": "<p>l</p>", "published": False})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertIsNone(r.json()["push"])

        # Publishing a draft for the first time: pending, like a fresh POST.
        r = client.put(f"/api/news/{self.ids['Draft']}", json={"published": True})
        self.assertEqual(r.json()["push"], {"pending": True})

    def test_deleting_a_post_deletes_its_push_result(self):
        from app.models import NewsPushResult

        client = helpers.api_client(self.Session, helpers.ADMIN, headers=helpers.SAME_ORIGIN)
        r = client.delete(f"/api/news/{self.ids['Tracked']}")
        self.assertEqual(r.status_code, 204, r.text)
        db = self.Session()
        try:
            self.assertEqual(db.query(NewsPushResult).count(), 0)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
