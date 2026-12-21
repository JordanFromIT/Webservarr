"""
The Plex share client (spec section 7), against a fake plex.tv on an
httpx.MockTransport. Any call the fake doesn't expect fails the test, so the
client can never reach the real plex.tv here.
"""
import asyncio
import json
import traceback
import unittest
from unittest import mock

try:
    import httpx  # noqa: F401
    from fastapi import FastAPI  # noqa: F401
    HAVE_APP = True
except ImportError:  # pragma: no cover - the laptop has no FastAPI
    HAVE_APP = False

if HAVE_APP:
    import httpx
    from app.integrations import plex_share
    from app.tests import helpers

ADMIN_TOKEN = "ADMIN-TOKEN-SENTINEL-77"
MID = "machine-1"
ACCOUNT = {"plex_account_id": "5551", "plex_username": "newperson"}
SECTIONS = {"librarySections": [{"id": 901, "key": "1", "title": "Movies", "type": "movie"},
                                {"id": 902, "key": "2", "title": "TV", "type": "show"}]}
CREATE = "https://clients.plex.tv/api/v2/shared_servers"


class FakePlex:
    """plex.tv as far as the client uses it. A POST that succeeds files the
    share under lands_in, "pending" or "accepted" (unless confirm is False),
    and answers 201 with the share as JSON, the way route B did live
    (reply="json"), or with a body that isn't JSON."""

    def __init__(self, accepted=(), pending=(), post_status=201, confirm=True, post_error=None, listing_status=200,
                 invited_id=5551, lands_in="pending", reply="json", sections=None):
        self.accepted, self.pending = list(accepted), list(pending)
        self.post_status, self.confirm, self.post_error = post_status, confirm, post_error
        self.invited_id = invited_id   # the account Plex gives the share to
        self.lands_in, self.reply = lands_in, reply
        self.listing_status = listing_status
        self.sections = SECTIONS if sections is None else sections   # the servers answer
        self.calls, self.posted = [], []

    def handler(self, request):
        url = str(request.url)
        self.calls.append((request.method, url, request.headers.get("x-plex-token")))
        if request.method == "GET" and url == f"https://plex.tv/api/v2/servers/{MID}":
            return httpx.Response(200, json=self.sections)
        if request.method == "GET" and url == "https://clients.plex.tv/api/v2/shared_servers/owned/accepted":
            return httpx.Response(self.listing_status, json=self.accepted)
        if request.method == "GET" and url == "https://clients.plex.tv/api/v2/shared_servers/owned/pending":
            return httpx.Response(self.listing_status, json=self.pending)
        if request.method == "POST" and url == CREATE:
            self.posted.append(json.loads(request.content))
            if self.post_error:
                raise self.post_error
            share = {"id": 700 + len(self.posted), "invitedId": self.invited_id,
                     "invited": {"id": self.invited_id, "username": "someone", "title": "Someone"},
                     "invitedEmail": "whoever@example.com", "machineIdentifier": MID,
                     "inviteToken": "INVITE-SECRET", "accepted": self.lands_in == "accepted"}
            if self.post_status in (200, 201) and self.confirm:
                getattr(self, self.lands_in).append(share)
            if self.post_status not in (200, 201):
                return httpx.Response(self.post_status, json={"errors": [{"message": "no"}]})
            if self.reply == "json":
                return httpx.Response(self.post_status, json=share)
            return httpx.Response(self.post_status, text=self.reply)
        raise AssertionError(f"unexpected Plex call: {request.method} {url}")


@unittest.skipUnless(HAVE_APP, "needs the app's dependencies")
class ShareClient(unittest.TestCase):
    def use(self, plex):
        self.plex = plex
        server = plex_share.PlexServer(MID, {"Accept": "application/json", "X-Plex-Token": ADMIN_TOKEN})
        for p in (mock.patch.object(plex_share, "_server", mock.AsyncMock(return_value=server)),
                  mock.patch.object(plex_share, "_client", lambda: httpx.AsyncClient(
                      transport=httpx.MockTransport(plex.handler), timeout=plex_share.TIMEOUT))):
            p.start()
            self.addCleanup(p.stop)
        return plex

    def share(self, keys=("1",)):
        return asyncio.run(plex_share.share_server(dict(ACCOUNT), list(keys)))

    def posts(self):
        return [c for c in self.plex.calls if c[0] == "POST"]

    def test_an_existing_share_means_no_post(self):
        for where in ("accepted", "pending"):
            with self.subTest(where):
                entry = {"invitedId": 5551, "machineIdentifier": MID}
                self.use(FakePlex(**{where: [entry]}))
                self.assertEqual(self.share(), ("existing", None))
                self.assertEqual(self.posts(), [])

    def test_a_share_for_another_server_or_account_is_not_existing(self):
        self.use(FakePlex(accepted=[{"invitedId": 5551, "machineIdentifier": "other"},
                                    {"invitedId": 1, "machineIdentifier": MID}]))
        self.assertEqual(self.share(), ("shared", None))
        self.assertEqual(len(self.posts()), 1)

    def test_shared_sends_route_b_by_account_id_and_is_confirmed(self):
        self.use(FakePlex())
        self.assertEqual(self.share(("1", "2")), ("shared", None))
        self.assertEqual(self.plex.posted, [{
            "machineIdentifier": MID,
            "invitedId": 5551,
            "librarySectionIds": [901, 902],
            "settings": {"allowSync": False, "allowCameraUpload": False, "allowChannels": False,
                         "filterMovies": "", "filterTelevision": "", "filterMusic": ""},
        }])
        self.assertNotIn("newperson", json.dumps(self.plex.posted))   # never a username
        for method, url, token in self.plex.calls:
            self.assertEqual(token, ADMIN_TOKEN, url)
            self.assertNotIn(ADMIN_TOKEN, url)

    def test_a_share_plex_files_as_accepted_straight_away_is_confirmed(self):
        self.use(FakePlex(lands_in="accepted"))
        self.assertEqual(self.share(), ("shared", None))
        self.assertEqual(self.plex.pending, [])
        self.assertEqual(len(self.posts()), 1)

    def test_a_reply_that_is_not_json_is_confirmed_from_the_listing(self):
        for reply in ("", "true", "<MediaContainer/>"):
            with self.subTest(reply=reply):
                self.use(FakePlex(reply=reply))
                self.assertEqual(self.share(), ("shared", None))
                self.use(FakePlex(reply=reply, confirm=False))
                self.assertEqual(self.share(), ("failed", "Plex didn't confirm the share"))

    def test_without_a_usable_account_id_nothing_is_sent(self):
        for bad in ("", None, "abc", "55 51", "-5551", "\u00b2"):
            with self.subTest(account_id=bad):
                self.use(FakePlex())
                state = asyncio.run(plex_share.share_server({"plex_account_id": bad, "plex_username": "newperson"},
                                                            ["1"]))
                self.assertEqual(state, ("failed", plex_share.NO_ACCOUNT_ID))
                self.assertEqual(self.plex.calls, [])

    def test_a_refusal_is_failed_with_the_status_and_never_retried(self):
        for status in (400, 401, 422, 500, 503):
            with self.subTest(status):
                self.use(FakePlex(post_status=status))
                self.assertEqual(self.share(), ("failed", f"Plex refused the share (HTTP {status})"))
                self.assertEqual(len(self.posts()), 1)

    def test_no_confirming_listing_is_failed(self):
        self.use(FakePlex(confirm=False))
        self.assertEqual(self.share(), ("failed", "Plex didn't confirm the share"))

    def test_a_dropped_post_is_failed_once(self):
        self.use(FakePlex(post_error=httpx.ConnectError("down")))
        self.assertEqual(self.share(), ("failed", "Plex didn't answer the share"))
        self.assertEqual(len(self.posts()), 1)

    def test_a_library_no_longer_on_the_server_is_failed_without_a_post(self):
        self.use(FakePlex())
        self.assertEqual(self.share(("1", "77")), ("failed", "Those libraries aren't on the server any more"))
        self.assertEqual(self.posts(), [])

    def test_plex_not_configured_is_failed_with_its_reason(self):
        with mock.patch.object(plex_share, "_server",
                               mock.AsyncMock(side_effect=plex_share.PlexShareUnavailable("Plex isn't connected"))):
            self.assertEqual(asyncio.run(plex_share.share_server(dict(ACCOUNT), ["1"])),
                             ("failed", "Plex isn't connected"))

    def test_no_reason_carries_a_token(self):
        for plex in (FakePlex(post_status=400), FakePlex(confirm=False), FakePlex(listing_status=500)):
            self.use(plex)
            state, reason = self.share()
            self.assertEqual(state, "failed")
            self.assertNotIn(ADMIN_TOKEN, reason)
            self.assertNotIn("INVITE-SECRET", reason)
            self.assertLessEqual(len(reason), 200)

    def test_a_request_without_a_username_is_shared_by_its_id(self):
        self.use(FakePlex())
        state = asyncio.run(plex_share.share_server({"plex_account_id": "5551"}, ["1"]))
        self.assertEqual(state, ("shared", None))
        self.assertEqual(self.plex.posted[0]["invitedId"], 5551)
        self.use(FakePlex())   # an id with a leading zero is the same account to Plex
        self.assertEqual(asyncio.run(plex_share.share_server({"plex_account_id": "05551"}, ["1"])), ("shared", None))

    def test_a_share_plex_says_is_for_another_account_is_reported_and_left_alone(self):
        self.use(FakePlex(invited_id=6662))
        self.assertEqual(self.share(), ("failed", plex_share.WRONG_ACCOUNT))
        self.assertEqual(len(self.posts()), 1)
        self.assertEqual({c[0] for c in self.plex.calls}, {"GET", "POST"})   # never a DELETE
        self.assertNotIn("INVITE-SECRET", plex_share.WRONG_ACCOUNT)

    def test_only_an_entry_for_this_account_id_confirms(self):
        # Plex's reply says nothing useful and the only new entry is someone else's.
        self.use(FakePlex(invited_id=6662, reply=""))
        self.assertEqual(self.share(), ("failed", "Plex didn't confirm the share"))

    def test_list_libraries(self):
        self.use(FakePlex())
        self.assertEqual(asyncio.run(plex_share.list_libraries()),
                         [{"key": "1", "title": "Movies", "type": "movie"}, {"key": "2", "title": "TV", "type": "show"}])

    def test_find_share(self):
        self.use(FakePlex(accepted=[{"invitedId": 5551, "machineIdentifier": MID}]))
        self.assertEqual(asyncio.run(plex_share.find_share("5551")), "accepted")
        self.use(FakePlex(pending=[{"invitedId": "5551", "machineIdentifier": MID}]))
        self.assertEqual(asyncio.run(plex_share.find_share("5551")), "pending")
        self.use(FakePlex())
        self.assertIsNone(asyncio.run(plex_share.find_share("5551")))
        self.use(FakePlex(listing_status=500))
        with self.assertRaises(plex_share.PlexShareUnavailable):
            asyncio.run(plex_share.find_share("5551"))


@unittest.skipUnless(HAVE_APP, "needs the app's dependencies")
class NothingLeaksThroughAnError(unittest.TestCase):
    """A PlexShareUnavailable that escapes the module carries no httpx error
    (whose text names the URL, so the machine id), not even in a traceback.
    The fake's errors and bodies name the machine id and the token on purpose."""

    @staticmethod
    def fail_with(failure):
        def handler(request):
            leak = f"{request.url} {request.headers.get('x-plex-token')}"
            if failure == "connect":
                raise httpx.ConnectError(f"cannot reach {leak}", request=request)
            if failure == "timeout":
                raise httpx.ReadTimeout(f"timed out on {leak}", request=request)
            if failure == "unreadable":
                return httpx.Response(200, text=f"<MediaContainer>{leak}</MediaContainer>")
            return httpx.Response(503, text=leak)
        return handler

    def caught(self, failure, call):
        server = plex_share.PlexServer(MID, {"Accept": "application/json", "X-Plex-Token": ADMIN_TOKEN})
        with mock.patch.object(plex_share, "_server", mock.AsyncMock(return_value=server)), \
             mock.patch.object(plex_share, "_client", lambda: httpx.AsyncClient(
                 transport=httpx.MockTransport(self.fail_with(failure)), timeout=plex_share.TIMEOUT)):
            with self.assertRaises(plex_share.PlexShareUnavailable) as caught:
                asyncio.run(call())
        return caught.exception

    def test_each_failure_path(self):
        expected = {"connect": "Plex didn't answer", "timeout": "Plex didn't answer",
                    "non-200": "Plex answered HTTP 503", "unreadable": "Plex sent something unreadable"}
        calls = {"list_libraries": plex_share.list_libraries, "find_share": lambda: plex_share.find_share("5551")}
        for failure, text in expected.items():
            for name, call in calls.items():
                with self.subTest(failure=failure, call=name):
                    exc = self.caught(failure, call)
                    self.assertEqual(str(exc), text)
                    self.assertIsNone(exc.__cause__)
                    if failure == "non-200":   # raised outside any except: nothing to suppress
                        self.assertIsNone(exc.__context__)
                    else:
                        self.assertTrue(exc.__suppress_context__)
                    shown = "".join(traceback.format_exception(exc))
                    self.assertNotIn(MID, shown)
                    self.assertNotIn(ADMIN_TOKEN, shown)


@unittest.skipUnless(HAVE_APP, "needs the app's dependencies")
class ServerContext(unittest.TestCase):
    """_server: the admin token and exactly one machine id, or a reason."""

    def setUp(self):
        self.Session = helpers.make_sessionmaker()
        p = mock.patch.object(plex_share, "SessionLocal", self.Session)
        p.start()
        self.addCleanup(p.stop)

    def test_no_token_is_not_connected(self):
        with mock.patch.object(plex_share.integration_config, "read", return_value={}):
            with self.assertRaises(plex_share.PlexShareUnavailable) as caught:
                asyncio.run(plex_share._server())
        self.assertEqual(str(caught.exception), "Plex isn't connected")

    def test_not_exactly_one_server_id(self):
        values = {"integration.plex.url": "http://192.168.1.2:32400", "integration.plex.token": ADMIN_TOKEN}
        for ids in (set(), {"a", "b"}):
            with self.subTest(ids=sorted(ids)), \
                 mock.patch.object(plex_share.integration_config, "read", return_value=values), \
                 mock.patch("app.routers.auth._fetch_configured_server_identifiers", mock.AsyncMock(return_value=ids)):
                with self.assertRaises(plex_share.PlexShareUnavailable):
                    asyncio.run(plex_share._server())

    def test_one_server_id(self):
        values = {"integration.plex.url": "http://192.168.1.2:32400", "integration.plex.token": ADMIN_TOKEN}
        with mock.patch.object(plex_share.integration_config, "read", return_value=values), \
             mock.patch("app.routers.auth._fetch_configured_server_identifiers", mock.AsyncMock(return_value={MID})):
            server = asyncio.run(plex_share._server())
        self.assertEqual(server.machine_id, MID)
        self.assertEqual(server.headers["X-Plex-Token"], ADMIN_TOKEN)
        self.assertIn("X-Plex-Client-Identifier", server.headers)



EMAIL = "listener-sentinel@example.com"
INVITE_TOKEN = "INVITE-TOKEN-SENTINEL-88"


def shared(plex_id, title, username, all_libraries=False, libraries=None, mid=MID, **extra):
    """One owned/accepted entry, with the email and tokens Plex sends that
    must never come out."""
    entry = {"id": 7000 + plex_id, "machineIdentifier": mid, "invitedId": plex_id, "invitedEmail": EMAIL,
             "inviteToken": INVITE_TOKEN, "accessToken": INVITE_TOKEN, "allLibraries": all_libraries,
             "invited": {"id": plex_id, "title": title, "username": username, "email": EMAIL,
                         "thumb": "https://plex.tv/users/abc/avatar"}}
    if libraries is not None:
        entry["libraries"] = libraries
        entry["numLibraries"] = len(libraries)
    entry.update(extra)
    return entry


@unittest.skipUnless(HAVE_APP, "needs the app's dependencies")
class ServerPeople(unittest.TestCase):
    use = ShareClient.use

    def people(self, *entries, owner=None):
        plex = FakePlex(accepted=list(entries))
        answer = owner or {"id": 99, "title": "Owner", "username": "owner"}
        handler = plex.handler
        plex.handler = lambda request: (httpx.Response(200, json=answer)
                                        if str(request.url) == "https://plex.tv/api/v2/user" else handler(request))
        self.use(plex)
        return asyncio.run(plex_share.server_people())

    def test_no_name_or_username_that_looks_like_an_email(self):
        friendly = shared(3, "robin@example.com", "robin@example.com")
        friendly["invited"]["friendlyName"] = "Rob"
        got = self.people(shared(1, "", "robin@example.com"),
                          shared(2, "robin@example.com", "robin"),
                          friendly,
                          shared(4, "x" * 95 + " jsmith@example.com", "plain"),
                          owner={"id": 99, "title": "o@example.com", "username": "o@example.com"})
        self.assertEqual(got["names"], {"1": "", "2": "robin", "3": "Rob", "4": "plain", "99": ""})
        self.assertEqual(got["usernames"], {"2": "robin", "4": "plain"})
        self.assertNotIn("@", json.dumps(got))

    def test_only_shares_of_this_server(self):
        other = shared(5, "Elsewhere", "elsewhere", mid="machine-2")
        unnamed = shared(6, "Nowhere", "nowhere")
        unnamed.pop("machineIdentifier")
        got = self.people(other, unnamed, shared(7, "Here", "here"))
        self.assertEqual(got["names"], {"7": "Here", "99": "Owner"})
        self.assertEqual(got["usernames"], {"7": "here", "99": "owner"})
        self.assertEqual(set(got["thumbs"]), {"7"})


@unittest.skipUnless(HAVE_APP, "needs the app's dependencies")
class AudiobookShareGaps(unittest.TestCase):
    """Section key "2" (plex.tv id 902) is the audiobook library in these fixtures."""
    use = ShareClient.use

    def gaps(self, *entries, key="2"):
        self.use(FakePlex(accepted=list(entries)))
        return asyncio.run(plex_share.audiobook_share_gaps(key))

    def test_all_libraries_or_a_listed_section_is_ok(self):
        got = self.gaps(shared(11, "All", "all", all_libraries=True),
                        shared(12, "By id", "byid", libraries=[{"id": 902, "key": "2", "title": "Books"}]),
                        shared(13, "By key", "bykey", libraries=[{"key": "2"}]),
                        shared(14, "By id only", "idonly", libraries=[{"id": "902"}]),
                        shared(15, "Bare", "bare", libraries=[902]),
                        shared(16, "Section id field", "sid", libraries=[{"librarySectionID": 2}]))
        self.assertEqual((got["state"], got["total"], got["missing"], got["unknown"]), ("ok", 6, [], 0))
        self.assertTrue(got["checked_at"].endswith("Z"))

    def test_a_share_without_the_section_is_missing_with_name_and_username(self):
        got = self.gaps(shared(21, "Sam", "sam-reads", libraries=[{"id": 901, "key": "1", "title": "Movies"}]),
                        shared(22, "Kim", "kim", libraries=[], numLibraries=None))
        self.assertEqual(got["missing"], [{"id": "21", "name": "Sam", "username": "sam-reads"}])
        self.assertEqual((got["total"], got["unknown"]), (2, 1))   # an empty list without a count is unknown

    def test_the_live_shape_with_integer_ids_and_keys(self):
        # As plex.tv sent it (probe 2026-12-20): {id, key, title, type}, numbers
        # not strings; an allLibraries share lists every library too.
        movies = {"id": 901, "key": 1, "title": "Movies", "type": "movie"}
        books = {"id": 902, "key": 2, "title": "Books", "type": "artist"}
        got = self.gaps(shared(81, "Has", "has", libraries=[movies, books]),
                        shared(82, "Lacks", "lacks", libraries=[movies]),
                        shared(83, "All", "all", all_libraries=True, libraries=[movies, books]),
                        shared(84, "Key only", "keyonly", libraries=[{"id": 555, "key": 2, "title": "B", "type": "x"}]))
        self.assertEqual((got["total"], got["unknown"]), (4, 0))
        self.assertEqual(got["missing"], [{"id": "82", "name": "Lacks", "username": "lacks"}])
        self.assertNotIn(EMAIL, json.dumps(got))

    def test_a_share_with_nothing_shared_is_missing(self):
        got = self.gaps(shared(23, "Ann", "ann", libraries=[]))
        self.assertEqual([m["id"] for m in got["missing"]], ["23"])

    def test_a_shape_this_module_does_not_know_is_unknown_never_missing(self):
        got = self.gaps(shared(31, "A", "a"),                                            # no libraries field
                        shared(32, "B", "b", libraries="2"),                             # not a list
                        shared(33, "C", "c", libraries=[{"name": "Movies"}]),            # no known field
                        shared(34, "D", "d", libraries=[[901]]),                         # a nested list
                        shared(35, "E", "e", libraries=[{"id": 901}, None]),             # one unreadable item
                        shared(36, "F", "f", libraries=[{"id": 901}], numLibraries=3),   # fewer than counted
                        shared(37, "G", "g", libraries=[True]))                          # a bool is no id
        self.assertEqual((got["total"], got["missing"], got["unknown"]), (7, [], 7))

    def test_a_match_wins_over_an_unreadable_item(self):
        got = self.gaps(shared(38, "H", "h", libraries=[{"name": "?"}, {"key": "2"}]))
        self.assertEqual((got["missing"], got["unknown"]), ([], 0))

    def test_shares_of_another_server_are_left_out(self):
        got = self.gaps(shared(41, "Elsewhere", "elsewhere", libraries=[], mid="machine-2"),
                        shared(42, "Here", "here", all_libraries=True))
        self.assertEqual((got["total"], got["missing"], got["unknown"]), (1, [], 0))

    def test_a_key_not_on_the_server_is_no_library(self):
        for key in ("99", "", "abc"):
            with self.subTest(key=key):
                self.assertEqual(self.gaps(shared(51, "X", "x", libraries=[]), key=key), {"state": "no_library"})
                self.assertNotIn("https://clients.plex.tv/api/v2/shared_servers/owned/accepted",
                                 [c[1] for c in self.plex.calls])

    def test_no_email_or_token_ever_comes_out(self):
        got = self.gaps(shared(61, "Named", EMAIL, libraries=[]),
                        shared(62, EMAIL, "plainuser", libraries=[]),
                        shared(63, "", EMAIL, libraries=[]))
        self.assertEqual(got["missing"], [{"id": "61", "name": "Named", "username": ""},
                                          {"id": "62", "name": "plainuser", "username": "plainuser"},
                                          {"id": "63", "name": "", "username": ""}])
        text = json.dumps(got)
        for secret in (EMAIL, INVITE_TOKEN, ADMIN_TOKEN, "@", "avatar"):
            self.assertNotIn(secret, text)

    def test_a_missing_share_with_no_account_id_is_unknown(self):
        entry = shared(71, "Nobody", "nobody", libraries=[])
        entry.pop("invitedId")
        entry["invited"].pop("id")
        got = self.gaps(entry)
        self.assertEqual((got["total"], got["missing"], got["unknown"]), (1, [], 1))

    def test_a_leading_zero_or_padded_setting_means_the_same_section(self):
        # The setting accepts "02" (and "014"); plex_player reads it as "2" too.
        for key in ("02", " 2", "002"):
            with self.subTest(key=key):
                got = self.gaps(shared(91, "Has", "has", libraries=[{"key": 2}]),
                                shared(92, "Lacks", "lacks", libraries=[{"key": 1}]), key=key)
                self.assertEqual(got["state"], "ok")
                self.assertEqual([m["id"] for m in got["missing"]], ["92"])

    def test_a_bool_or_null_id_never_matches(self):
        # True == 1 in Python: a bool must not pass for section id 1, nor None for anything.
        self.use(FakePlex(accepted=[shared(93, "Bool", "bool", libraries=[{"id": True}, {"key": None, "id": 5}]),
                                    shared(94, "Null", "null", libraries=[{"id": None, "key": 5}])],
                          sections={"librarySections": [{"id": 1, "key": 1}, {"id": 5, "key": 5}]}))
        got = asyncio.run(plex_share.audiobook_share_gaps("1"))
        self.assertEqual([m["id"] for m in got["missing"]], ["94"])
        self.assertEqual(got["unknown"], 1)   # 93's {"id": True} is an item this module can't read

    def test_an_overlong_digit_string_is_no_section_and_no_account(self):
        long = "9" * 4301
        entry = shared(95, "Long", "long", libraries=[{"key": long}])   # an unreadable item
        nameless = shared(96, "Nameless", "nameless", libraries=[{"key": "1"}])
        nameless["invited"]["id"] = long
        nameless["invitedId"] = long
        got = self.gaps(entry, nameless)
        self.assertEqual((got["total"], got["missing"], got["unknown"]), (2, [], 2))
        self.assertEqual(self.gaps(shared(97, "X", "x", libraries=[]), key=long), {"state": "no_library"})

    def test_an_accepted_answer_that_is_not_a_list_raises_unavailable(self):
        for answer in ({"errors": [{"code": 1}]}, "nope", 5, True, {"MediaContainer": {"size": 0}}):
            with self.subTest(answer=answer):
                self.use(FakePlex())
                self.plex.accepted = answer
                with self.assertRaises(plex_share.PlexShareUnavailable) as ctx:
                    asyncio.run(plex_share.audiobook_share_gaps("2"))
                self.assertEqual(str(ctx.exception), "Plex sent something unreadable")

    def test_a_servers_answer_without_a_section_list_raises_unavailable(self):
        for answer in ({"errors": [{"code": 1}]}, {"librarySections": "x"}, {"librarySections": None},
                       {"librarySections": {"2": {}}}, [{"id": 902, "key": 2}], "nope"):
            with self.subTest(answer=answer):
                self.use(FakePlex(accepted=[shared(98, "X", "x", libraries=[])], sections=answer))
                with self.assertRaises(plex_share.PlexShareUnavailable):
                    asyncio.run(plex_share.audiobook_share_gaps("2"))

    def test_a_section_list_without_the_key_is_still_no_library(self):
        for sections in ([], [{"id": 901, "key": 1}], [{"key": 2}], ["2", None]):
            with self.subTest(sections=sections):
                self.use(FakePlex(accepted=[shared(99, "X", "x", libraries=[])],
                                  sections={"librarySections": sections}))
                self.assertEqual(asyncio.run(plex_share.audiobook_share_gaps("2")), {"state": "no_library"})

    def test_plex_trouble_raises_unavailable(self):
        self.use(FakePlex(listing_status=500))
        with self.assertRaises(plex_share.PlexShareUnavailable):
            asyncio.run(plex_share.audiobook_share_gaps("2"))
        for method, url, token in self.plex.calls:
            self.assertEqual((method, token), ("GET", ADMIN_TOKEN))


if __name__ == "__main__":
    unittest.main()
