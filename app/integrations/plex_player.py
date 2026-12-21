"""
The audiobook player's Plex bridge: books, chapters, a listener's server
access, Plex's own listening state, and timeline write-through.

The audiobook library is a Plex music library: artist (author), album, disc
(the book), tracks (the files). A book's key is "<album ratingKey>:<disc>".
Chapters come from the files where they carry them; a multi-part book whose
files carry none has its parts as chapters.

Two tokens are in play and never mix:

- The admin token (integration.plex.token) reads the library structure,
  which is the same for every listener.
- The listener's own server access token, which plex.tv hands to their Plex
  account for this server, reads their listening state, writes their
  timeline, and goes to their browser for streaming. It is cached in their
  session (Redis), because uvicorn's two workers share nothing else.

Every token travels in the X-Plex-Token header, never in a query string, so
no URL in a log line or an exception can carry one. Nothing here logs a
response body.
"""

import asyncio
import hashlib
import json
import logging
import re
import time
import unicodedata
from datetime import datetime, timezone
from typing import Optional
from urllib.parse import urlsplit

import httpx

from app.auth import session_manager
from app.integrations import config as integration_config
from app.integrations import plex
from app.utils import utc_iso

logger = logging.getLogger(__name__)

LIBRARY_KEY = "integration.plex.audiobook_library"
# The session field holding the listener's server access, and how long it is
# trusted before plex.tv is asked again.
SERVER_FIELD = "player_server"
SERVER_TTL = 6 * 60 * 60

PMS_TIMEOUT = 10.0
PLEX_TV_TIMEOUT = 10.0
RESOURCES_URL = "https://plex.tv/api/v2/resources"

# "<album>:<disc>", ASCII digits only and bounded (the store caps keys at 64).
_BOOK_KEY = re.compile(r"([0-9]{1,20}):([0-9]{1,6})", re.ASCII)
_RATING_KEY = re.compile(r"[0-9]{1,20}", re.ASCII)
# Plex's history gives a play's album only as its parentKey, never as a
# parentRatingKey (Insights Task 4 proof).
_PARENT_KEY = re.compile(r"/library/metadata/([0-9]{1,20})", re.ASCII)

TIMELINE_STATES = ("playing", "paused", "stopped")

# Generic client identity for every Plex call made on a listener's behalf.
PRODUCT = "WebServarr"
PLATFORM = "Web"
VERSION = "1.0"


class PlayerUnavailable(Exception):
    """Plex or plex.tv could not answer (maps to 503)."""


class NoServerAccess(PlayerUnavailable):
    """The listener has no Plex token, or plex.tv does not list the configured
    server for them. A PlayerUnavailable, so it maps to 503 unless the caller
    chooses to treat it as the listener's own lack of access."""


class NoLibraryAccess(NoServerAccess):
    """The listener reaches the server, but their share does not include the
    audiobook library: their server token cannot read that section."""


class TokenRejected(PlayerUnavailable):
    """Plex answered 401 to the token sent. On the listener's server token it
    means the cached access is stale (revoked share, changed token): the
    cache is dropped so the next call asks plex.tv again."""


class PlexStateUnreadable(PlayerUnavailable):
    """plex_position(strict=True): Plex answered the listener's state read,
    but not with anything readable (a 404, or a shape we can't read), so
    whether Plex holds a place is unknown, not "no place"."""


class NotInLibrary(Exception):
    """The key is malformed or not in the configured audiobook library (maps to 404)."""


class PlayerOff(NotInLibrary):
    """No audiobook library is configured: the player is off (404)."""


class NoCover(NotInLibrary):
    """Plex has no image for the book's cover at all (404): no thumbnail and
    no stored poster, or Plex said it has none for every one tried. A cover
    that only failed to load (a transcoder error, a timeout) is the plain
    NotInLibrary, which says nothing about whether an image exists."""


# --- Config -------------------------------------------------------------------

def _admin() -> dict:
    """The admin Plex address and token, and the audiobook library section."""
    config = plex._get_config()
    section = (integration_config.read((LIBRARY_KEY,)).get(LIBRARY_KEY) or "").strip()
    # Canonical decimal, as Plex writes a section key: the setting accepts
    # "014", which must mean section 14 here and in plex_share._ref.
    return {"url": config["url"], "token": config["token"],
            "section": str(int(section)) if _RATING_KEY.fullmatch(section) else ""}


def player_on() -> bool:
    """True when an audiobook library is configured (the player is on)."""
    return bool(_admin()["section"])


def _configured(need_section: bool = True) -> dict:
    admin = _admin()
    if need_section and not admin["section"]:
        raise PlayerOff("No audiobook library is configured")
    if not admin["url"] or not admin["token"]:
        raise PlayerUnavailable("Plex is not configured")
    return admin


def parse_key(key) -> tuple:
    """(album, disc) from a book key, or NotInLibrary before any Plex call."""
    m = _BOOK_KEY.fullmatch(key) if isinstance(key, str) else None
    if not m:
        raise NotInLibrary("Malformed book key")
    return m.group(1), int(m.group(2))


def client_identifier(session: dict) -> str:
    """The X-Plex-Client-Identifier for this listener's player.

    Derived from the listener's Plex account id alone, so both workers (and
    every request) compute the same value with nothing shared between them,
    and Plex sees one steady player per listener instead of one per request.
    Hashed so the id itself is not sent as a device name."""
    who = session.get("plex_account_id") or session.get("user_id") or ""
    digest = hashlib.sha256(f"webservarr-player:{who}".encode()).hexdigest()[:16]
    return f"webservarr-player-{digest}"


def _client_headers(session: dict) -> dict:
    return {
        "Accept": "application/json",
        "X-Plex-Product": PRODUCT,
        "X-Plex-Version": VERSION,
        "X-Plex-Platform": PLATFORM,
        "X-Plex-Device-Name": PRODUCT,
        "X-Plex-Client-Identifier": client_identifier(session),
    }


async def _pms_get(client: httpx.AsyncClient, admin: dict, token: str, path: str,
                   params: Optional[dict] = None) -> Optional[dict]:
    """GET a Plex Media Server path as JSON: its MediaContainer, or None on a
    404. Anything else that is not a 200 is PlayerUnavailable."""
    try:
        resp = await client.get(f"{admin['url']}{path}", params=params,
                                headers={"X-Plex-Token": token, "Accept": "application/json"})
    except httpx.HTTPError as exc:
        logger.warning("Plex request for %s failed: %s", path, type(exc).__name__)
        raise PlayerUnavailable("Plex is unavailable") from None
    if resp.status_code == 404:
        return None
    if resp.status_code == 401:
        logger.warning("Plex refused the token for %s (HTTP 401)", path)
        raise TokenRejected("Plex refused the token")
    if resp.status_code != 200:
        logger.warning("Plex returned HTTP %d for %s", resp.status_code, path)
        raise PlayerUnavailable("Plex is unavailable")
    try:
        body = resp.json()
    except ValueError:
        logger.warning("Plex sent a response that is not JSON for %s", path)
        raise PlayerUnavailable("Plex is unavailable") from None
    # An empty answer is an empty container, as before; any other shape than
    # {"MediaContainer": {...}} is Plex misbehaving, not a crash here.
    container = body.get("MediaContainer") if isinstance(body, dict) else None
    if container is None:
        container = {}
    if not isinstance(body, (dict, type(None))) or not isinstance(container, dict):
        logger.warning("Plex sent a response of an unexpected shape for %s", path)
        raise PlayerUnavailable("Plex is unavailable")
    return container


def _items(container, key: str = "Metadata") -> list:
    """A container's list of objects under `key` ([] when there is none).
    Any other shape (an object, a string, a list holding something that is
    not an object) is Plex misbehaving: PlayerUnavailable (503), not a crash."""
    value = container.get(key) if isinstance(container, dict) else None
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(v, dict) for v in value):
        logger.warning("Plex sent %s of an unexpected shape", key)
        raise PlayerUnavailable("Plex is unavailable")
    return value


def _first(container, key: str) -> dict:
    """The first object of a container's list under `key`, or {} (lenient:
    the Media and Part of a track that is otherwise fine)."""
    value = container.get(key) if isinstance(container, dict) else None
    first = value[0] if isinstance(value, list) and value else None
    return first if isinstance(first, dict) else {}


def _pms_client() -> httpx.AsyncClient:
    # The admin address is usually the LAN server with a self-signed
    # certificate, as for every other Plex call in the app.
    return httpx.AsyncClient(timeout=PMS_TIMEOUT, verify=False)


# --- Server access --------------------------------------------------------------

def _cached_access(session: dict, admin: dict) -> Optional[dict]:
    raw = session.get(SERVER_FIELD)
    if not raw:
        return None
    try:
        blob = json.loads(raw)
        at = int(blob["at"])
        token = blob["token"]
        uris = blob["uris"]
        if not (isinstance(token, str) and token and isinstance(uris, dict)):
            return None
        local, remote = list(uris.get("local") or []), list(uris.get("remote") or [])
    except (ValueError, TypeError, KeyError):
        return None
    now = time.time()
    if not (now - SERVER_TTL < at <= now) or blob.get("base") != admin["url"]:
        return None
    return {"token": token, "uris": {"local": local, "remote": remote}}


def _usable_uri(conn: dict) -> Optional[str]:
    """The connection's URI when it is a direct https plex.direct address."""
    if conn.get("relay") or (conn.get("protocol") or "").lower() != "https":
        return None
    uri = (conn.get("uri") or "").strip().rstrip("/")
    try:
        parts = urlsplit(uri)
        parts.port  # noqa: B018 - raises on a malformed port
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if (parts.scheme != "https" or not host.endswith(".plex.direct") or parts.path or parts.query
            or parts.fragment or parts.username or parts.password):
        return None
    return uri


async def _server_machine_id(admin: dict) -> str:
    async with _pms_client() as client:
        container = await _pms_get(client, admin, admin["token"], "/identity")
    mid = (container or {}).get("machineIdentifier")
    if not mid:
        logger.warning("Plex /identity gave no machine identifier")
        raise PlayerUnavailable("Plex is unavailable")
    return str(mid)


async def _fetch_access(session: dict, admin: dict) -> dict:
    machine = await _server_machine_id(admin)
    try:
        async with httpx.AsyncClient(timeout=PLEX_TV_TIMEOUT) as client:
            resp = await client.get(
                RESOURCES_URL, params={"includeHttps": 1},
                headers={**_client_headers(session), "X-Plex-Token": session["plex_token"]},
            )
    except httpx.HTTPError as exc:
        logger.warning("plex.tv resources request failed: %s", type(exc).__name__)
        raise PlayerUnavailable("plex.tv is unavailable") from None
    if resp.status_code != 200:
        logger.warning("plex.tv resources returned HTTP %d", resp.status_code)
        raise PlayerUnavailable("plex.tv is unavailable")
    try:
        resources = resp.json()
    except ValueError:
        logger.warning("plex.tv resources sent a response that is not JSON")
        raise PlayerUnavailable("plex.tv is unavailable") from None

    server = next((r for r in (resources if isinstance(resources, list) else [])
                   if isinstance(r, dict) and str(r.get("clientIdentifier")) == machine
                   and "server" in (r.get("provides") or "").split(",")), None)
    if server is None:
        logger.info("plex.tv does not list the configured server for this listener")
        raise NoServerAccess("The configured Plex server is not shared with this account")
    token = server.get("accessToken")
    if not token:
        logger.warning("plex.tv listed the configured server without an access token")
        raise NoServerAccess("No access token for the configured Plex server")

    uris = {"local": [], "remote": []}
    # IPv4 before IPv6: a browser is likelier to reach it.
    conns = sorted((c for c in (server.get("connections") or []) if isinstance(c, dict)),
                   key=lambda c: bool(c.get("IPv6")))
    for conn in conns:
        uri = _usable_uri(conn)
        side = uris["local" if conn.get("local") else "remote"]
        if uri and uri not in side:
            side.append(uri)
    if not uris["local"] and not uris["remote"]:
        logger.warning("The configured server advertises no direct https plex.direct connection")
        raise PlayerUnavailable("No usable connection to the Plex server")
    return {"token": token, "uris": uris}


async def forget_access(session: dict, session_id: Optional[str] = None) -> None:
    """Drop the cached server access from the session (the dict and Redis),
    so the next server_access asks plex.tv again."""
    session.pop(SERVER_FIELD, None)
    if session_id:
        try:
            await session_manager.update_session(session_id, {SERVER_FIELD: ""})
        except Exception as exc:  # noqa: BLE001 - the cache still expires within SERVER_TTL
            logger.warning("Could not drop the cached Plex server access: %s", type(exc).__name__)


async def server_access(session: dict, session_id: Optional[str] = None, force: bool = False) -> dict:
    """The listener's access to the configured server:
    {"token": str, "uris": {"local": [...], "remote": [...]}}.

    `session` is the listener's session dict and `session_id` its id: the
    result is written back to the session (field SERVER_FIELD) for SERVER_TTL
    and also set on the dict, so the rest of this request reuses it. Without
    a session_id nothing is persisted. `force` skips the cache and rewrites
    it (for a caller that saw the cached token fail, e.g. a stream refused).
    The cache is also dropped whenever Plex answers 401 to the cached token
    (plex_position, timeline); the configured server's identity is not
    re-checked on every request.

    Raises NoServerAccess (a PlayerUnavailable) for a session without a Plex
    token or an account the server is not shared with, and PlayerUnavailable
    when Plex or plex.tv cannot answer."""
    if not session.get("plex_token"):
        raise NoServerAccess("This session has no Plex token")
    admin = _configured(need_section=False)
    cached = None if force else _cached_access(session, admin)
    if cached:
        return cached
    access = await _fetch_access(session, admin)
    blob = json.dumps({**access, "at": int(time.time()), "base": admin["url"]})
    session[SERVER_FIELD] = blob
    if session_id:
        await session_manager.update_session(session_id, {SERVER_FIELD: blob})
    return access


async def library_access(session: dict, session_id: Optional[str] = None, force: bool = False) -> dict:
    """server_access(), once the listener's own server token is known to read
    the audiobook library section.

    A share can leave a library out, and list_books reads with the admin
    token, so without this a listener outside the library would see every
    book and then fail on the stream. The server's /library/sections lists
    only the sections the token may read. A confirmed check is remembered in
    the same session field as the access ("section"), so it is made once per
    cached access: a refetch (expiry, force, a 401) or a different library
    setting checks again. A refusal is not remembered, so a library shared
    later works at once.

    Raises NoLibraryAccess (a NoServerAccess) when the section is not
    readable, and what server_access raises. A 401 on the listener's token
    drops the cached access and raises TokenRejected."""
    admin = _configured()
    access = await server_access(session, session_id=session_id, force=force)
    try:
        blob = json.loads(session.get(SERVER_FIELD) or "")
    except (ValueError, TypeError):
        blob = None
    if not isinstance(blob, dict):
        blob = None
    if blob and blob.get("section") == admin["section"] and blob.get("token") == access["token"]:
        return access

    async with _pms_client() as client:
        try:
            container = await _pms_get(client, admin, access["token"], "/library/sections")
        except TokenRejected:
            await forget_access(session, session_id)
            raise
    if container is None:
        logger.warning("Plex has no /library/sections for the listener's token")
        raise PlayerUnavailable("Plex is unavailable")
    readable = {str(d.get("key")) for d in _items(container, "Directory")}
    # Recorded for the admin (services/audiobook_access), best effort: neither
    # call raises, and nothing is kept in the session. Off the event loop, so a
    # write lock held elsewhere stalls only this request, not the worker.
    from app.routers.tickets import account_identity      # the router module imports the services
    from app.services import audiobook_access
    identity = account_identity(session)
    if admin["section"] not in readable:
        logger.info("The listener's share does not include the audiobook library")
        await asyncio.to_thread(audiobook_access.note_refusal, identity, admin["section"])
        raise NoLibraryAccess("This account cannot read the audiobook library")
    await asyncio.to_thread(audiobook_access.note_granted, identity)

    if blob:
        raw = json.dumps({**blob, "section": admin["section"]})
        session[SERVER_FIELD] = raw
        if session_id:
            try:
                await session_manager.update_session(session_id, {SERVER_FIELD: raw})
            except Exception as exc:  # noqa: BLE001 - the check is simply made again next time
                logger.warning("Could not remember the library check: %s", type(exc).__name__)
    return access


# --- Books ------------------------------------------------------------------------

_READ_BY = (
    re.compile(r"^(?P<title>.*?)\s+-\s+Read by\s+(?P<narrator>.+?)\s*$", re.IGNORECASE),
    re.compile(r"^(?P<title>.*?)\s*\((?:Narrated|Read) by\s+(?P<narrator>.+?)\)\s*$", re.IGNORECASE),
)
_PART_SUFFIX = re.compile(r"[\s,\-]+Part\s*[0-9]+\s*$", re.IGNORECASE)


def _split_narrator(title: str) -> tuple:
    """("Title", "Narrator") from "Title - Read by Narrator" or
    "Title (Narrated by Narrator)"; the narrator is "" when not named.

    This names the book for display only. The work key does not depend on
    where a book number falls here: it takes the numbers from the whole
    title (see the Work key notes)."""
    title = (title or "").strip()
    for pattern in _READ_BY:
        m = pattern.match(title)
        if m and m.group("title").strip():
            return m.group("title").strip(), m.group("narrator").strip()
    return title, ""


def _int(value) -> int:
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _part(t: dict) -> dict:
    return _first(_first(t, "Media"), "Part")


def _format(t: dict) -> dict:
    """The track's container, codec and codec profile as Plex reports them
    (lower case, "" when Plex gives none): the player asks the browser with
    them whether it can decode the file itself."""
    media = _first(t, "Media")

    def text(value) -> str:
        return str(value or "").strip().lower()[:64]

    return {"container": text(media.get("container") or _part(t).get("container")),
            "codec": text(media.get("audioCodec")),
            "profile": text(media.get("audioProfile") or _part(t).get("audioProfile"))}


def _track_duration(t: dict) -> int:
    return _int(t.get("duration")) or _int(_part(t).get("duration"))


def _natural(text: str) -> tuple:
    """A sort key that orders "CD2" before "CD10".

    A digit run compares by its value at any length (spec 2.6 s6): leading
    zeros stripped, then by length, then by the digits, so "999999" sorts
    before "1000000". Never int(): a run past its digit limit (4300) would
    be a ValueError, a 500 on list_books (T5N1). "01" and "1" tie, as
    before. The split's own groups are the runs (odd places), so a text
    part made of other digits ("²") is text, never a number."""
    key = []
    for i, part in enumerate(re.split(r"([0-9]+)", text)):
        if not part:
            continue
        if i % 2:
            value = part.lstrip("0")
            key.append((0, len(value), value))
        else:
            key.append((1, 0, part.casefold()))
    return tuple(key)


def _close(a: int, b: int) -> bool:
    """Two durations the same within max(2 s, 1%)."""
    return abs(a - b) <= max(2000, 0.01 * max(a, b))


# The number is capped at 6 digits (T5N1, the same class as T1Z2): a run
# past int()'s digit limit (4300) would be a ValueError, a 500 on
# list_books. A real disc, CD or part number never has a digit run that
# long, so this never changes ordering for a real name.
_DISC_NUMBER = re.compile(r"(?<![a-z])(?:cd|disc|disk|part)[\s._-]*([0-9]{1,6})(?![0-9])", re.IGNORECASE)


def _disc_parts(folder: str) -> tuple:
    """(the folder's last name with each disc, CD or part number replaced by
    "#", casefolded; those numbers as ints)."""
    name = folder.rsplit("/", 1)[-1]
    return _DISC_NUMBER.sub("#", name).casefold(), tuple(int(n) for n in _DISC_NUMBER.findall(name))


def _disc_siblings(a: str, b: str) -> bool:
    """True when two folder names differ only by a disc, CD or part number
    ("CD1"/"CD2", "Disc 1"/"Disc 2", "Title - CD3"/"Title - CD4"): the discs
    of one rip, never copies of each other, however alike their lengths
    (audio CDs all run 70-79 minutes, and a rip cut into fixed-length tracks
    matches track for track)."""
    (rest_a, nums_a), (rest_b, nums_b) = _disc_parts(a), _disc_parts(b)
    return bool(nums_a) and rest_a == rest_b and nums_a != nums_b


def _same_book(a: list, b: list) -> bool:
    """True when two folders' tracks are copies of one book: the same track
    numbers with durations matching track for track and in total, or one
    whole file whose length matches the other folder's parts put together.

    One track in ten may differ (a re-rip can cut one part differently: a
    live library holds two 22-part copies whose 17th parts differ by 3 min
    while the other 21 agree within 5 s). A short set gets no such slack, so
    two real CDs with numbering restarting at 1 are never taken for copies."""
    da = {_int(t.get("index")): _track_duration(t) for t in a}
    db = {_int(t.get("index")): _track_duration(t) for t in b}
    if len(a) == len(b) == len(da) == len(db) and set(da) == set(db):
        misses = sum(not _close(da[i], db[i]) for i in da)
        return misses <= len(da) // 10 and _close(sum(da.values()), sum(db.values()))
    if (len(a) == 1) != (len(b) == 1):
        return _close(sum(_track_duration(t) for t in a), sum(_track_duration(t) for t in b))
    return False


def _pick_copy(tracks: list) -> list:
    """One disc's tracks in play order, with a duplicate copy left out.

    Some discs hold the same book twice, from two folders (a whole file and a
    set of parts, or two sets of parts), which shows as repeated track
    numbers. Playing both would repeat the book. A multi-CD rip whose folders
    each restart at track 1 repeats numbers too, so folders only count as
    copies when _same_book says so; one of each set of copies is kept (a
    copy whose track numbers do not repeat, then the longest, then the
    earliest added). A folder whose name differs from another folder's only
    by a disc, CD or part number (_disc_siblings) belongs to a CD set: it is
    always kept and never counted as a copy of anything, even though a
    whole-book copy beside a CD set then plays twice. Kept folders play in
    order: a CD set by its disc numbers (CD1, Disc2, CD3), other folders in
    natural order (CD2 before CD10), then by track number. Without a
    repeated number every track is kept in track order."""
    def order(t):
        return (_int(t.get("index")), _int(t.get("ratingKey")))

    indexes = [_int(t.get("index")) for t in tracks]
    if len(set(indexes)) == len(indexes):
        return sorted(tracks, key=order)
    folders = {}
    for t in tracks:
        folder = (_part(t).get("file") or "").rsplit("/", 1)[0]
        folders.setdefault(folder, []).append(t)
    if len(folders) == 1:
        return sorted(tracks, key=order)

    def rank(folder):
        group = folders[folder]
        numbers = [_int(t.get("index")) for t in group]
        return (len(set(numbers)) == len(numbers), sum(_track_duration(t) for t in group),
                -min(_int(t.get("ratingKey")) for t in group))

    # A folder with a disc sibling on this disc is part of a CD set: it is
    # always kept and never joins a set of copies, so no third folder can
    # stand in for it. The rest are grouped into sets of copies, of which one
    # each is kept.
    names = sorted(folders, key=_natural)
    in_sequence = [n for n in names if any(_disc_siblings(n, o) for o in names if o != n)]
    sets = []
    for name in (n for n in names if n not in in_sequence):
        home = next((c for c in sets if any(_same_book(folders[name], folders[o]) for o in c)), None)
        if home is None:
            sets.append([name])
        else:
            home.append(name)

    def folder_order(name):
        # A CD set plays by its disc numbers whatever the keyword (CD1,
        # Disc2, CD3); any other folder in natural order.
        if name in in_sequence:
            parent = name.rsplit("/", 1)[0] if "/" in name else ""
            rest, numbers = _disc_parts(name)
            return _natural(f"{parent}/{rest}"), numbers
        return _natural(name), ()

    kept = sorted(in_sequence + [max(c, key=rank) for c in sets], key=folder_order)
    return [t for name in kept for t in sorted(folders[name], key=order)]


def _discs(tracks: list) -> dict:
    """{disc number: [tracks in play order]} for one album's tracks."""
    discs = {}
    for t in tracks:
        if t.get("type", "track") == "track" and t.get("ratingKey"):
            discs.setdefault(_int(t.get("parentIndex")) or 1, []).append(t)
    return {disc: _pick_copy(ts) for disc, ts in discs.items()}


def _album_title(album: dict) -> str:
    """The album's whole title as Plex gives it, narration and all."""
    return album.get("title") or album.get("parentTitle") or ""


def _describe(album: dict, disc: int, tracks: list, disc_count: int) -> dict:
    """The fields a book shows, from its album and its tracks."""
    album_title, narrator = _split_narrator(_album_title(album))
    collection = next((c.get("tag") for c in (album.get("Collection") or [])
                       if isinstance(c, dict) and c.get("tag")), "")
    series, series_narrator = _split_narrator(collection)
    first = tracks[0] if tracks else {}
    if disc_count > 1:
        # The album is a series and each disc a book: the book is named by
        # its tracks, and the album names the series.
        title = _PART_SUFFIX.sub("", (first.get("title") or "").strip()) or f"{album_title}, Disc {disc}"
        series = series or album_title
    else:
        title = album_title
    return {
        "title": title,
        "author": (album.get("parentTitle") or first.get("grandparentTitle") or "").strip(),
        "series": series,
        "narrator": narrator or series_narrator,
        "cover": album.get("thumb") or first.get("parentThumb") or first.get("thumb") or _stamped_thumb(album),
    }


def _stamped_thumb(album: dict) -> str:
    """For an album Plex gives no thumbnail: its own thumbnail path stamped
    with its updatedAt, so the player still asks for a cover (cover_image
    falls back to the album's posters) and a poster added later, which moves
    updatedAt, gets a new URL. "" without a usable stamp."""
    rating_key, updated = str(album.get("ratingKey") or ""), str(album.get("updatedAt") or "")
    if not (_RATING_KEY.fullmatch(rating_key) and updated.isascii() and updated.isdigit()):
        return ""
    return f"/library/metadata/{rating_key}/thumb/{updated}"


def _summary(album: dict, disc: int, tracks: list, disc_count: int) -> dict:
    return {
        "key": f"{album.get('ratingKey')}:{disc}",
        **_describe(album, disc, tracks, disc_count),
        "duration_ms": sum(_track_duration(t) for t in tracks),
        "shape": "single" if len(tracks) == 1 else "parts",
    }


async def _library() -> list:
    """Every book in the audiobook library, read with the admin token, as
    (album, disc, the disc's tracks in play order, disc count, summary), in
    the order list_books gives them."""
    admin = _configured()
    path = f"/library/sections/{admin['section']}/all"
    async with _pms_client() as client:
        albums = await _pms_get(client, admin, admin["token"], path, {"type": 9})
        tracks = await _pms_get(client, admin, admin["token"], path, {"type": 10})
    if albums is None or tracks is None:
        logger.warning("The configured audiobook library section was not found")
        raise PlayerUnavailable("The audiobook library was not found")

    by_album = {}
    for t in _items(tracks):
        by_album.setdefault(str(t.get("parentRatingKey")), []).append(t)
    books = []
    for album in _items(albums):
        discs = _discs(by_album.get(str(album.get("ratingKey")), []))
        for disc, ts in discs.items():
            books.append((album.get("titleSort") or album.get("title") or "", album, disc, ts, len(discs),
                          _summary(album, disc, ts, len(discs))))
    books.sort(key=lambda b: (b[5]["author"].casefold(), b[0].casefold(), b[2]))
    return [b[1:] for b in books]


HISTORY_PAGE = 500
HISTORY_MAX = 20000          # plays one read goes through at most


def _album_key(item: dict) -> str:
    """A history play's album rating key: its parentRatingKey, else the id in
    its parentKey ("/library/metadata/<digits>" only), else ""."""
    album = str(item.get("parentRatingKey") or "")
    if _RATING_KEY.fullmatch(album):
        return album
    found = _PARENT_KEY.fullmatch(str(item.get("parentKey") or ""))
    return found.group(1) if found else ""


async def play_events(since: datetime) -> list:
    """Every track play in the audiobook library since `since` (naive UTC),
    from Plex's own history (the web player's timeline writes and every Plex
    app), read with the admin token, newest first: [{"account", "book_key",
    "track_key", "viewed_at"}]. `viewed_at` is when Plex counted the play
    (naive UTC). The account ids are Plex's own: the server's owner is "1",
    everyone else their plex.tv id. They count people for Books' Popular
    shelf and, for the admin only, show who listened on Insights; they are
    never sent to a member. A play with no album or no track key (a track
    since deleted from Plex) is skipped, and only how many is logged. Paged
    until the plays are older than `since`, at most HISTORY_MAX. Raises
    PlayerOff or PlayerUnavailable."""
    admin = _configured()
    floor = int(since.replace(tzinfo=timezone.utc).timestamp())
    plays = []
    skipped = 0
    async with _pms_client() as client:
        for start in range(0, HISTORY_MAX, HISTORY_PAGE):
            container = await _pms_get(client, admin, admin["token"], "/status/sessions/history/all", {
                "librarySectionID": admin["section"], "sort": "viewedAt:desc",
                "X-Plex-Container-Start": start, "X-Plex-Container-Size": HISTORY_PAGE})
            items = _items(container) if container is not None else []
            older = False
            for item in items:
                viewed = _int(item.get("viewedAt"))
                if viewed < floor:
                    older = True
                    continue
                account = item.get("accountID")
                if item.get("type") != "track" or account in (None, ""):
                    continue
                album = _album_key(item)
                track = str(item.get("ratingKey") or "")
                if not album or not _RATING_KEY.fullmatch(track):
                    skipped += 1
                    continue
                plays.append({"account": str(account), "book_key": f"{album}:{_int(item.get('parentIndex')) or 1}",
                              "track_key": track,
                              "viewed_at": datetime.fromtimestamp(viewed, tz=timezone.utc).replace(tzinfo=None)})
            if older or len(items) < HISTORY_PAGE:
                break
    if skipped:
        logger.debug("Plex history: skipped %d track plays with no album or track key", skipped)
    return plays


async def play_history(since: datetime) -> list:
    """[(Plex account id, book key)] for every track play since `since`
    (play_events), for Books' Popular shelf. Raises PlayerOff or
    PlayerUnavailable."""
    return [(p["account"], p["book_key"]) for p in await play_events(since)]


async def track_durations() -> dict:
    """{track rating key: its length in ms} for every track in the audiobook
    library, in one read with the admin token (Insights counts a Plex app play
    at its track's length). Raises PlayerOff or PlayerUnavailable."""
    admin = _configured()
    async with _pms_client() as client:
        tracks = await _pms_get(client, admin, admin["token"], f"/library/sections/{admin['section']}/all",
                                {"type": 10})
    if tracks is None:
        logger.warning("The configured audiobook library section was not found")
        raise PlayerUnavailable("The audiobook library was not found")
    found = {}
    for t in _items(tracks):
        key = str(t.get("ratingKey") or "")
        if _RATING_KEY.fullmatch(key):
            found[key] = _track_duration(t)
    return found


async def list_books() -> list:
    """Every book in the audiobook library, read with the admin token:
    [{key, title, author, series, narrator, cover, duration_ms, shape}].

    `cover` is the album's Plex thumbnail path, not a URL. Raises PlayerOff
    when no library is configured and PlayerUnavailable when Plex fails."""
    return [b[4] for b in await _library()]


async def catalog_books() -> list:
    """list_books with what the Books catalog stores about each book:
    {**list_books fields, work_key, sort_title, description, added_at,
    series_number}.

    `work_key` is the key the player stores for the book (book_identity's, so
    a disc of a box set is named as the player names it); None when no key can
    be made. `added_at` is epoch seconds (None when Plex gives none) and
    `series_number` the book's place in its series (None when unknown, see the
    Series notes). Raises PlayerOff or PlayerUnavailable as list_books does."""
    library = await _library()
    discs = {}
    for album, disc, tracks, _count, _summary_ in library:
        discs.setdefault(str(album.get("ratingKey")), {})[disc] = tracks
    numbers = {e["book"]["key"]: e["number"] for e in _series_entries(library)}
    books = []
    for album, disc, _tracks, disc_count, summary in library:
        try:
            title = _disc_work_title(album, disc, discs[str(album.get("ratingKey"))])
        except Exception as exc:  # noqa: BLE001 - as in _identity: a title no key can be made of is a book with no key
            logger.warning("No work key could be made of a book's title: %s", type(exc).__name__)
            title = ""
        books.append({
            **summary,
            "work_key": _hash_work(summary["author"], title) if title else None,
            "sort_title": (album.get("titleSort") if disc_count < 2 else "") or summary["title"],
            "description": (album.get("summary") or "").strip(),
            "added_at": _int(album.get("addedAt")) or None,
            "series_number": numbers.get(summary["key"]),
        })
    return books


# --- Series ---------------------------------------------------------------------------
#
# Plex keeps no series or series number for a music album. A book's series is
# its album's collection ("<Series> - Read by <Narrator>", one collection per
# series and narration, so the same series can be there several times, once
# per edition), or, for an album holding several books as discs, the album.
# Its number in the series is the disc number for such an album; otherwise it
# is only ever written in text, if at all: "Book 4", "Vol. 2" or "#3" in the
# album's title, its sort title, the first track's title or the book's
# folder, or the series name followed by a number ("<Series> 6 - Title",
# "<Series> II: Title"). An edition that gives no number takes the one another
# edition of the same title in the same series gives. A book with no number
# has no next book: the order can't be known.

_NUMBERED = re.compile(r"(?:\bbook|\bvolume|\bvol\.?|#)\s*#?\s*([0-9]{1,3})(?![0-9])", re.IGNORECASE)
_NUMBER_WORDS = re.compile(r",?\s*(?:\bbook|\bvolume|\bvol\.?|#)\s*#?\s*[0-9]{1,3}(?![0-9])", re.IGNORECASE)
_ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}


def _fold(text) -> str:
    """Casefolded, with typographic quotes made plain and spaces collapsed."""
    text = str(text or "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return " ".join(text.casefold().split())


def _roman(word: str, limit: int = 50) -> Optional[int]:
    """The value of a lower-case Roman numeral written the usual way, from I
    up to `limit` (L by default; at most 3999), or None."""
    total, prev = 0, 0
    for ch in reversed(word):
        v = _ROMAN.get(ch)
        if v is None:
            return None
        total = total - v if v < prev else total + v
        prev = max(prev, v)
    return total if 0 < total <= limit and _to_roman(total) == word else None


def _to_roman(n: int) -> str:
    out = ""
    for value, letters in ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"),
                           (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
        while n >= value:
            out += letters
            n -= value
    return out


def _series_number(texts, series: str) -> Optional[int]:
    """The book's number in its series from the first of `texts` that gives
    one, or None."""
    lead = re.compile(re.escape(_fold(series)) + r"[\s,:.\-–]*([0-9]{1,3}|[ivxl]{1,7})\b") if series else None
    for text in texts:
        folded = _fold(text)
        if not folded:
            continue
        m = _NUMBERED.search(folded)
        if m:
            return int(m.group(1))
        m = lead.match(folded) if lead else None
        if m:
            word = m.group(1)
            n = int(word) if word.isdigit() else _roman(word)
            if n:
                return n
    return None


def _title_key(title: str) -> str:
    """A book's title for matching its editions: without its number, case,
    quotes or punctuation."""
    return " ".join(re.sub(r"[^\w]+", " ", _NUMBER_WORDS.sub(" ", _fold(title))).split())


# --- Work key ---------------------------------------------------------------------
#
# A book's work key names the book apart from its files (spec 2.5): a copy
# re-added as a new album, in another format or split another way, has the
# same key, so the listener's place in the earlier copy can be found. It is
# the author and the title with what names a copy rather than the work
# taken off the end: an edition, format or narration ("(Full-Cast Edition)",
# "[Unabridged]", "- Read by X", "(Narrated by X)", ": A Novel"), and
# " - <narrator>" when that name is the book's narrator as Plex's metadata
# gives it. A dash part is never guessed to be a name: "Saga - Iron Crown"
# stays its own work. Accents, full-width letters, "&" and apostrophe
# variants are folded so one book spelt two ways is one work.
#
# The book's number is taken apart from all that, so no way of writing it
# can lose it: every book-number phrase anywhere in the whole title ("Book
# 2", "Bk. 2", "Vol. 2", "Volume II", "Book Two", "Second Book", "2nd
# Volume", "Part 2", "Pt. 2", "No. 2", "#2", "Book 2 of 5"), inside any
# brackets, after any separator, even inside the narrator's part ("- Read
# by X, Book 2"), is taken out and becomes a token, in the order they come,
# repeats kept, tagged by kind (spec 2.6 s3): "#2" a book ("Book 2", "#2"),
# "%2" a volume, "@2" a number ("No. 2"), "+2" a part, and "#2/5" book 2 of
# 5. Number words (one to twenty), ordinals (first to twentieth, 1st to
# 20th) and Roman numerals (I to L) are read wherever they stand. A kind is
# a punctuation mark, which no word of a title can be, so a token never
# equals a title's own word. Numbers in what is taken off as the narrator's
# part (digits, number words, ordinals, Roman numerals; not an initial such
# as the "V." of "Eric V. Smith") become "^" tokens, kept apart by the kind
# word before them ("Series 2", "Disc 2", "Radio 4"). The key is the title that is left, normalised,
# then the tokens: "Book 1, Part 2" is not "Book 2, Part 1", "Vol. 2" is not
# "Book 2", and "Book 2 of 5" is not "Book 2" (a split only loses a link,
# and the listener's "Were you listening to one of these?" catches it; a
# collision would link the wrong book's place).
# Two editions side by side share a key; they are kept apart by the caller,
# which links only a copy whose album is gone.

_COPY_WORDS = re.compile(
    r"\b(?:edition|unabridged|abridged|full[\s-]*cast|dramati[sz](?:ed|ation)|narrated|read\s+by|"
    r"audio\s*books?|audio\s+drama|radio\s+drama|mp3|m4b|aac|flac|retail|remaster(?:ed)?)\b", re.IGNORECASE)
_TRAILING_GROUP = re.compile(r"\s*[(\[{]([^()\[\]{}]*)[)\]}]\s*$")
# "A Novel" only after a comma, colon, semicolon or dash: "How to Write a
# Novel" is a title, not "How to Write" plus a subtitle.
_TRAILING_COPY_WORD = re.compile(
    r"(?:[\s,:;\-\u2013\u2014]*\b(?:unabridged|abridged|audio\s*book)"
    r"|\s*[,:;\-\u2013\u2014]\s*a\s+novel)\s*$", re.IGNORECASE)
# The last " - " (or en or em dash) and what follows it.
_DASH_TAIL = re.compile(r"^(?P<head>.*\S)\s+[-\u2013\u2014]\s+(?P<tail>\S.*?)\s*$")
# Left where a book-number phrase was taken out, so the part that held it
# still counts as numbered: "(Saga, Book 2, Unabridged)" keeps "Saga" as
# "(Saga, Book 2)" does. Not a word character, so it never reaches the key's
# words.
_MARK = "\ue000"
# What marks a number in a part of its title: such a part is not dropped
# whole with its copy words ("Series 2, Unabridged" keeps "Series 2").
_NUMBER_MARK = re.compile(r"[0-9#\ue000]|\b(?:book|vol|volume|part)\b", re.IGNORECASE)
_WORD_VALUES = {w: n for n, w in enumerate(
    ("one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
     "seventeen eighteen nineteen twenty").split(), start=1)}
_BIGGER = r"hundred|thousand|hundredth|thousandth"
_WORD_NUMBER = (r"(?:twenty(?![\s-]+(?:one|two|three|four|five|six|seven|eight|nine|first|second|third|fourth|fifth"
                r"|sixth|seventh|eighth|ninth|" + _BIGGER + r")\b)|(?:"
                + "|".join(sorted((w for w in _WORD_VALUES if w != "twenty"), key=len, reverse=True))
                + r")(?![\s-]+(?:" + _BIGGER + r")\b))")
_ORDINAL_VALUES = {w: n for n, w in enumerate(
    ("first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth "
     "fourteenth fifteenth sixteenth seventeenth eighteenth nineteenth twentieth").split(), start=1)}
_ORDINAL = r"[0-9]{1,4}(?:st|nd|rd|th)|" + "|".join(sorted(_ORDINAL_VALUES, key=len, reverse=True))
# A book-number phrase, of one kind each: book or bk. (and "#"), volume or
# vol., number or no., part or pt.; then a number, an ordinal, a Roman
# numeral or a number word from one to twenty. Or an ordinal ahead of
# book, volume or part ("Second Book"). Each may go on "of M". Not inside a
# word ("Notebook 2" is not one).
_DECIMAL = r"[0-9]{1,4}(?:\.[0-9]{1,3})?"
_BOOK_NUMBER = re.compile(
    rf"(?<![^\W\d_])(?:(?:(?P<book>book|bk\.?)|(?P<vol>volume|vol\.?)|(?P<num>number|no\.)|(?P<part>part|pt\.?))"
    rf"\s*#?\s*(?P<n>{_ORDINAL}|{_DECIMAL}|[ivxl]{{1,7}}|{_WORD_NUMBER})"
    rf"|(?:(?P<no>no)\s*|(?P<hash>\#)\s*)(?P<d>{_DECIMAL})"
    rf"|(?P<lead>{_ORDINAL})\s+(?:(?P<lbook>book|bk\.?)|(?P<lvol>volume|vol\.?)|(?P<lpart>part|pt\.?)))"
    rf"(?:\s+of\s+(?P<of>{_DECIMAL}|{_WORD_NUMBER}))?(?![^\W_])",
    re.IGNORECASE)
# The kind of each phrase's token, by the group that matched.
_KIND_MARKS = (("book", "#"), ("hash", "#"), ("lbook", "#"), ("vol", "%"), ("lvol", "%"),
               ("num", "@"), ("no", "@"), ("part", "+"), ("lpart", "+"))
# Numbers in a part that is dropped (the narrator's): a digit run, or a
# word. At most six digits a side, so a run of thousands can't reach int()'s
# digit limit (a ValueError, a 500); a longer run is several tokens.
_NUMBER_OR_WORD = re.compile(r"[0-9]{1,6}(?:\.[0-9]{1,6})?|[^\W\d_]+")
# The words that say what a number in the narrator's part counts.
_COUNTED = frozenset("series season disc disk cd episode chapter act side radio".split())
# Number words of any size, for the parts that are taken off: "thirty-one",
# "one hundred and five", "two thousand", their ordinals ("twenty-first").
_SMALL = {**_WORD_VALUES, **_ORDINAL_VALUES}
_TENS = {w: 10 * n for n, w in enumerate(
    "twenty thirty forty fifty sixty seventy eighty ninety".split(), start=2)}
_TENS.update({w: 10 * n for n, w in enumerate(
    "twentieth thirtieth fortieth fiftieth sixtieth seventieth eightieth ninetieth".split(), start=2)})
_NUMBER_WORD_SET = frozenset([*_SMALL, *_TENS, "hundred", "hundredth", "thousand", "thousandth"])


def _below_hundred(words: list, i: int):
    """(value, next index) of the number below a hundred that starts at
    words[i], or None."""
    if i >= len(words):
        return None
    w = words[i]
    if w in _TENS:
        n = _TENS[w]
        nxt = words[i + 1] if i + 1 < len(words) else ""
        if w.endswith("y") and nxt in _SMALL and _SMALL[nxt] < 10:
            return n + _SMALL[nxt], i + 2
        return n, i + 1
    if w in _SMALL:
        return _SMALL[w], i + 1
    return None


def _below_thousand(words: list, i: int):
    first = _below_hundred(words, i)
    if first and first[1] < len(words) and words[first[1]] in ("hundred", "hundredth") and first[0] < 10:
        value, j = first[0] * 100, first[1] + 1
        if j < len(words) and words[j] == "and":
            j += 1
        rest = _below_hundred(words, j)
        if rest:
            return value + rest[0], rest[1]
        return value, first[1] + 1
    return first


def _number_run(words: list, i: int):
    """(value, next index) of the longest number written in words that
    starts at words[i] ("forty one", "one hundred and five"), or None."""
    first = _below_thousand(words, i)
    if first and first[1] < len(words) and words[first[1]] in ("thousand", "thousandth") and first[0] < 1000:
        value, j = first[0] * 1000, first[1] + 1
        rest = _below_thousand(words, j)
        return (value + rest[0], rest[1]) if rest else (value, j)
    return first


# A bracket pair with nothing left in it once its number phrase is out.
_EMPTY_GROUP = re.compile(r"[(\[{][\s,;:.\-\u2013\u2014\ue000]*[)\]}]")
# Separators, and marks, left at the very end: a mark there is in no part
# ("Title (Narrated by X) Book 2"), so it only hides the part before it.
_TRAILING_SEPARATORS = re.compile(r"[\s,;:\-\u2013\u2014\ue000]+$")
# Apostrophe look-alikes, folded before NFKD (which would split the acute
# accent into a space and a combining mark).
_APOSTROPHES = str.maketrans({"\u2019": "'", "\u2018": "'", "\u02bc": "'", "\u00b4": "'", "`": "'"})


def _is_latin(ch: str) -> bool:
    return ch.isascii() or "LATIN" in unicodedata.name(ch, "")


def _normal(text) -> str:
    """Text with apostrophe variants made plain, then NFKD (full-width forms,
    circled and superscript digits) with the combining marks of Latin letters
    dropped (accents: "Misérables" is "Miserables"); the marks of any other
    script are kept, so kana voicing ("かき" is not "かぎ") and Cyrillic
    letters survive (NFC puts them back together). Decimal digits of other
    scripts become ASCII digits, and "&" is "and"."""
    text = str(text or "").translate(_APOSTROPHES)
    out, latin = [], False
    for ch in unicodedata.normalize("NFKD", text):
        if unicodedata.combining(ch):
            if latin:
                continue
        else:
            latin = _is_latin(ch)
            digit = unicodedata.decimal(ch, None)
            if digit is not None and not ch.isascii():
                ch = str(digit)
        out.append(ch)
    return unicodedata.normalize("NFC", "".join(out)).replace("&", " and ")


def _numbered(part: str) -> bool:
    """True when a part of a title holds a book number: a digit, "#", a
    book/vol/part marker, a Roman numeral (or capitals that look like one), a
    number word (of any size) or an ordinal."""
    return bool(_NUMBER_MARK.search(part)) or bool(re.search(r"\b[IVXLCDM]+\b", part)) or any(
        _roman(w, 3999) or w in _NUMBER_WORD_SET for w in re.findall(r"[a-z]+", part.casefold()))


def _without_copy_words(part: str) -> str:
    return " ".join(_COPY_WORDS.sub(" ", part).split())


def _number_token(text: str) -> Optional[str]:
    """A number as a token: "02" is "2", "II", "Two", "Second" and "2nd" are
    "2"; a decimal is kept exactly ("2.1" is not "2.10"). None for a Roman
    numeral that isn't one."""
    if text[0] in "0123456789":
        whole, dot, part = re.sub(r"(?:st|nd|rd|th)$", "", text, flags=re.IGNORECASE).partition(".")
        return str(int(whole)) + dot + part
    word = text.casefold()
    n = _WORD_VALUES.get(word) or _ORDINAL_VALUES.get(word) or _roman(word)
    return str(n) if n else None         # anything else, ❶ say, is a word


def _book_numbers(text: str) -> tuple:
    """(`text` with every book-number phrase replaced by _MARK, the phrases'
    tokens in the order they come, repeats kept). A token is tagged by its
    kind: "#2" a book (book, bk., #), "%2" a volume, "@2" a number (no.,
    number), "+2" a part, and "#2/5" or "+1/2" with "of M"."""
    tokens = []

    def take(m):
        value = _number_token(m.group("n") or m.group("d") or m.group("lead"))
        of = _number_token(m.group("of")) if m.group("of") else ""
        if value is None or of is None:
            return m.group(0)       # "Part Lil" is words, not a number
        kind = next(mark for group, mark in _KIND_MARKS if m.group(group))
        # "Book 2 of 5" is book 2 (a re-rip may name the set's size or not);
        # only a part keeps its "of M".
        tokens.append(kind + value + (f"/{of}" if of and kind == "+" else ""))
        return f" {_MARK} "
    return _BOOK_NUMBER.sub(take, text), tokens


# A digit run or a word (hyphenated compounds split) of a part taken off.
# (A combining mark of a non-Latin script is part of its letter.)
_MARKS = "".join(chr(c) for c in range(0x300, 0x1E100) if unicodedata.category(chr(c))[0] == "M")
_READER_ITEM = re.compile(
    r"[0-9]{1,6}(?:\.[0-9]{1,6})?(?:(?:st|nd|rd|th)(?![^\W\d_]))?|(?:[^\W\d_]|[" + re.escape(_MARKS) + r"])+")
# What divides a part taken off: a comma, a semicolon or a bracket starts a
# further item (a co-narrator, a number: "Dee Lane", "Series 2"), a colon or
# a spaced dash starts text that is the title's own ("Winter").
_READER_SPLIT = re.compile(r"\s*(?:([,;()\[\]{}])|(:)|(\s[-\u2013\u2014]\s))\s*")


def _reader_segments(part: str) -> list:
    """[(text, is_title_text)] of a part taken off, split at its separators.
    A segment is the title's own when a colon, a spaced dash or a closing
    bracket stands between it and the segment before: what follows the end of
    the narration is not the narration."""
    out, last, own = [], 0, False
    for m in _READER_SPLIT.finditer(part):
        if part[last:m.start()].strip():
            out.append((part[last:m.start()], own))
            own = False
        last = m.end()
        own = own or bool(m.group(2) or m.group(3) or (m.group(1) and m.group(1) in ")]}"))
    if part[last:].strip():
        out.append((part[last:], own))
    return out


def _reader_items(segment: str, name: bool) -> list:
    """The numbers and words of one segment of a part taken off, in order, as
    ("n", value) and ("w", word, as written). A number is a digit run, a
    number word of any size, an ordinal or a Roman numeral. In the name (the
    first segment) a Roman numeral is one of L or less and a single letter is
    an initial ("Eric V. Smith"), not a number."""
    pieces = [(m.group(0), m.end()) for m in _READER_ITEM.finditer(segment)]
    folded = [text.casefold() for text, _end in pieces]
    items, i = [], 0
    while i < len(pieces):
        text, end = pieces[i]
        if text[0] in "0123456789":
            items.append(("n", _number_token(text)))
            i += 1
            continue
        hit = _number_run(folded, i)
        if hit:
            items.append(("n", str(hit[0])))
            i = hit[1]
            continue
        word = text.casefold()
        # A lone C, D or M is a letter ("Part C"), not 100, 500 or 1000.
        letter = len(word) == 1 and (name or word in "cdm")
        value = None if letter else _roman(word, 50 if name else 3999)
        items.append(("n", str(value)) if value else ("w", word, text))
        i += 1
    return items


def _dropped_numbers(part: str) -> list:
    """Tokens for what a part that is taken off (the narration) holds besides
    the narrator's name, so a number or a title there is never simply lost:
    "^radio4" for "Read by Radio 4 Players", "^2" for "Read by X, Two".
    - In the first segment, the name, only numbers count, each tagged by the
      word before it.
    - A segment after a comma, semicolon or bracket that holds a number, or
      ends in a single capital letter ("Part A"), is kept whole: "^series2"
      for "Series 2" and "Series Two", "^~part" and "^~a" for the words of
      "Part A" (a co-narrator's name, which has none of these, is not kept).
    - Text after a colon or a spaced dash is the title's own and is kept
      (copy words aside)."""
    tokens = []
    for index, (segment, own) in enumerate(_reader_segments(part)):
        segment = _COPY_WORDS.sub(" ", segment)
        items = _reader_items(segment, name=index == 0)
        last = items[-1] if items else None
        lettered = any(n > 0 and cur[0] == "w" and len(cur[1]) == 1 and items[n - 1][0] == "w"
                       and items[n - 1][1] in _LETTERED for n, cur in enumerate(items))      # "Part a Revisited"
        whole = index > 0 and (own or lettered or any(
            i[0] == "n" or _ROMAN_LOOKING.fullmatch(i[2]) or any(c.isdigit() for c in i[2]) for i in items) or (
            last is not None and last[0] == "w" and len(last[1]) == 1 and last[2].isupper()))
        counted = ""
        for item in items:
            if item[0] == "n":
                tokens.append(f"^{counted}{item[1]}")
                counted = ""
            else:
                if counted and whole:
                    tokens.append(f"^~{counted}")
                counted = item[1]
        if counted and whole:
            tokens.append(f"^~{counted}")
    return tokens


# The words after which a lone letter, capital or not, names the part ("Part a").
_LETTERED = frozenset("part pt book bk vol volume".split())

# Capitals that spell a Roman numeral, right or not ("LL"): kept, not guessed at.
_ROMAN_LOOKING = re.compile(r"[IVXLCDM]+")

# Noise a re-rip adds, in a bracket pair of its own: a format or bitrate, an
# ASIN, "Unabridged" (spec 2.6 T2K3). Not (Graphic Audio), (BBC Radio 4),
# (Audible Original): those are other productions. Not a year either: "(2019)"
# and "(2020)" of a yearly work are two books (T2K5), and a bare number is
# a number (T2K4): only a number joined to its format is noise.
_ASIN = r"(?:asin[\s:#]*)?b0[0-9a-z]{8}"
_BITRATE = (r"(?:[0-9]{2,3}(?:\.[0-9])?\s*(?:kbps|kb/s|khz)"
            r"|(?:32|48|56|64|80|96|112|128|160|192|224|256|320)k)(?![a-z])")
_CODEC_RATE = (r"\b(?:mp3|m4b|m4a|aac|flac|ogg|opus|wav|aax|aaxc)[\-_]"
               r"(?:32|48|56|64|80|96|112|128|160|192|224|256|320)\b")
_FORMAT_WORDS = (r"\b(?:mp3|m4b|m4a|aac|flac|ogg|opus|wav|aax|aaxc|cbr|vbr|stereo|mono|retail|"
                 r"unabridged|abridged|audio\s*books?)\b")
_NOISE_TOKENS = re.compile(f"{_ASIN}|{_BITRATE}|{_CODEC_RATE}", re.IGNORECASE)
_ANY_GROUP = re.compile(r"\s*[(\[{]([^()\[\]{}]*)[)\]}]\s*")


def _is_noise(inner: str) -> bool:
    """True when a bracket pair holds only such noise (a bare number in it is
    not noise: "(12, Unabridged)" and "(13, Unabridged)" are two books)."""
    rest, found = inner.casefold(), False
    for pattern in (_ASIN, _CODEC_RATE, _BITRATE):      # "mp3-320" before "mp3"
        rest, n = re.subn(pattern, " ", rest, flags=re.IGNORECASE)
        found = found or n > 0
    rest, formats = re.subn(_FORMAT_WORDS, " ", rest, flags=re.IGNORECASE)
    return (found or formats > 0) and not re.sub(r"[\s,;:/.+\-]", "", rest)


def _without_noise_groups(text: str) -> str:
    """`text` with every bracket pair of pure noise taken out, wherever it is,
    unless that would leave nothing."""
    out = _ANY_GROUP.sub(lambda m: " " if _is_noise(m.group(1)) else m.group(0), text)
    return " ".join(out.split()) or text


# Leading zeros of a whole number: "02" is "2" (not "2.01" or "1,005" or
# "1:05" or "1-05", whose "01", "005" and "05" are the second part of a number).
_LEADING_ZEROS = re.compile(r"(?<![0-9.,:/\-])0+(?=[0-9])")


def _work_title(title: str, narrator: str = "") -> str:
    """The normalised work title a work key is made from: the title's words
    with its book-number phrases taken out and every trailing edition,
    format or narration part taken off (casefolded, punctuation gone,
    spaces collapsed), then its number tokens in order ("tide mill #2 p1").
    A trailing " - <name>" goes only when the name is `narrator`; numbers in
    what is taken off that way or with the narration become tokens too. A
    part that holds a number ("Series 2", or a book-number phrase) stays,
    less its copy words. Nothing is taken off that would leave it empty."""
    text, numbers = _book_numbers(" ".join(_normal(title).split()))
    text = " ".join(_EMPTY_GROUP.sub(" ", text).split())
    text = _without_noise_groups(text)
    named = _work_words(narrator or "")
    while True:
        before = text
        stripped = _TRAILING_SEPARATORS.sub("", text)
        if stripped:
            text = stripped
        head, reader = _split_narrator(text)
        if reader:
            numbers += _dropped_numbers(reader)
            text = head
        m = _TRAILING_GROUP.search(text)
        head = text[:m.start()].strip() if m else ""
        if m and head:
            inner = m.group(1)
            if _work_words(inner) == "a novel":
                text = head
            elif _COPY_WORDS.search(inner):
                inner = _NOISE_TOKENS.sub(" ", inner)
                rest = _without_copy_words(inner)
                lettered = re.fullmatch(r"[^\W\d_]", rest.strip(" ,;:-"))     # "(A, Unabridged)"
                text = f"{head} {rest}" if _numbered(inner) or lettered else head
        stripped = _TRAILING_COPY_WORD.sub("", text).strip()
        if stripped:
            text = stripped
        m = _DASH_TAIL.match(text)
        if m:
            tail = m.group("tail")
            if _COPY_WORDS.search(tail):
                text = f"{m.group('head')} {_without_copy_words(tail)}" if _numbered(tail) else m.group("head")
            elif named and _work_words(tail) == named:
                numbers += _dropped_numbers(tail)
                text = m.group("head")
        text = " ".join(text.split())
        if text == before:
            break
    return " ".join([_work_words(_LEADING_ZEROS.sub("", text)), *numbers]).strip()


def _work_words(text: str) -> str:
    """Casefolded words with punctuation gone: an apostrophe joins its word
    ("Keeper's" is "keepers"), anything else splits. Folded as _normal does."""
    folded = _fold(_normal(text)).replace("'", "")
    if folded.isascii():
        return " ".join(re.sub(r"[\W_]+", _keep_number_separator, folded).split())
    # Beyond ASCII a combining mark (a Thai tone, a Hebrew dot) belongs to its
    # letter: it is not punctuation that splits a word.
    return " ".join("".join(
        c if c.isalnum() or unicodedata.category(c)[0] == "M" or _between_digits(folded, n, n + 1) else " "
        for n, c in enumerate(folded)).split())


def _between_digits(text: str, start: int, end: int) -> bool:
    """True when text[start:end] is one of . , : / - with a digit on each
    side: the separator of a number ("1.5" is not "1-5", "1:05" or "1,005")."""
    return (end - start == 1 and text[start] in ".,:/-" and start > 0 and end < len(text)
            and text[start - 1] in "0123456789" and text[end] in "0123456789")


def _keep_number_separator(m) -> str:
    return m.group(0) if _between_digits(m.string, m.start(), m.end()) else " "


def _narrator_key(narrator: str) -> str:
    """A narrator as /next compares two editions' narrators: without any
    book-number phrase the list view leaves in it ("Tamsin Ashby, Book 2,
    Unabridged" is the narrator of "Tamsin Ashby, Book 3, Unabridged")."""
    return _work_words(_book_numbers(_normal(narrator))[0])


def work_key(author: str, title: str, narrator: str = "") -> str:
    """The book's work key: sha256 of its normalised author and title (see
    the notes above), as 32 hex digits. `title` is the whole title as Plex
    gives it, narration and all, so no book number in it is missed.
    `narrator` is the book's narrator from Plex's metadata ("" when not
    named). Pure: the same on both workers."""
    return _hash_work(author, _work_title(title, narrator))


def _hash_work(author: str, work_title: str) -> str:
    """The key of an author and an already normalised work title."""
    text = _work_words(author) + "\x1f" + work_title
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def _series_entries(library: list) -> list:
    """The library's books that belong to a series, each with its series
    (author and name), narrator, number (None when unknown) and summary."""
    entries = []
    for album, disc, tracks, disc_count, summary in library:
        if not summary["series"]:
            continue
        if disc_count > 1:
            number = disc
        else:
            first = tracks[0] if tracks else {}
            folder = (_part(first).get("file") or "").rsplit("/", 1)[0].rsplit("/", 1)[-1]
            number = _series_number((album.get("titleSort"), _split_narrator(album.get("title") or "")[0],
                                     first.get("title"), folder), summary["series"])
        entries.append({"series": (_fold(summary["author"]), _fold(summary["series"])),
                        "title": _title_key(summary["title"]), "narrator": _narrator_key(summary["narrator"]),
                        "number": number, "book": summary})
    # An edition without a number takes the one the same title has in another
    # edition of the series (the most common, the lowest on a tie).
    known = {}
    for e in entries:
        if e["number"] is not None:
            known.setdefault((e["series"], e["title"]), []).append(e["number"])
    for e in entries:
        if e["number"] is None and (e["series"], e["title"]) in known:
            numbers = known[(e["series"], e["title"])]
            e["number"] = min(set(numbers), key=lambda n: (-numbers.count(n), n))
    return entries


def pick_next(entries: list, key: str) -> Optional[dict]:
    """The next book after `key` among _series_entries: the lowest number
    above its own in the same series, by the same narrator when that edition
    has it, else by any; None when there is none or its number is unknown."""
    me = next((e for e in entries if e["book"]["key"] == key), None)
    if me is None or me["number"] is None:
        return None
    later = [e for e in entries if e["series"] == me["series"] and e["number"] is not None
             and e["number"] > me["number"]]
    if not later:
        return None
    n = min(e["number"] for e in later)
    pool = [e for e in later if e["number"] == n]
    same = [e for e in pool if me["narrator"] and e["narrator"] == me["narrator"]]
    pick = min(same or pool, key=lambda e: (e["narrator"], e["title"], e["book"]["key"]))
    return dict(pick["book"])


async def next_in_series(key: str) -> Optional[dict]:
    """The book after this one in its series (the list_books fields), or
    None for a standalone book, the last one, or one whose number in its
    series the library doesn't give (see the Series notes above). A
    malformed key is NotInLibrary before any Plex call. Raises PlayerOff or
    PlayerUnavailable as list_books does."""
    parse_key(key)
    return pick_next(_series_entries(await _library()), key)


async def _album(client: httpx.AsyncClient, admin: dict, album_key: str) -> dict:
    """The album's metadata when it is an album in the audiobook library."""
    container = await _pms_get(client, admin, admin["token"], f"/library/metadata/{album_key}")
    items = _items(container)
    album = items[0] if items else {}
    section = str(album.get("librarySectionID") or (container or {}).get("librarySectionID") or "")
    if album.get("type") != "album" or section != admin["section"]:
        raise NotInLibrary("Not in the audiobook library")
    return album


async def disc_in_library(key: str) -> bool:
    """True when the book's disc is among the discs its album holds now: an
    album can stay while a disc of it goes (a box set split up). Reads the
    album's tracks; call it once the album is known to be there
    (assert_in_library). PlayerUnavailable when Plex fails."""
    album_key, disc = parse_key(key)
    admin = _configured()
    async with _pms_client() as client:
        children = await _pms_get(client, admin, admin["token"], f"/library/metadata/{album_key}/children")
    return disc in _discs(_items(children))


async def _book(client: httpx.AsyncClient, admin: dict, key: str) -> tuple:
    """(album, disc, the disc's tracks in play order, disc count) for a book in the library."""
    album_key, disc = parse_key(key)
    album = await _album(client, admin, album_key)
    children = await _pms_get(client, admin, admin["token"], f"/library/metadata/{album_key}/children")
    discs = _discs(_items(children))
    if disc not in discs:
        raise NotInLibrary("Not in the audiobook library")
    return album, disc, discs[disc], len(discs)


def _chapter_label(tag, n: int, total: int) -> str:
    """A chapter's own title, or "Chapter N of M" when it has none worth
    showing (missing, or only a number)."""
    text = " ".join(str(tag or "").replace("\xa0", " ").split())
    if not text or not re.search(r"[^\W\d_]", text):
        return f"Chapter {n} of {total}"
    return text


# Tracks asked for per chapter request (comma-joined rating keys), which
# bounds the URL on a book of many parts.
CHAPTER_BATCH = 50


def _file_marks(track: dict, duration: int) -> list:
    """One file's embedded chapters as contiguous (start, end, tag) ranges in
    file time covering the whole file: each ends where the next starts, the
    first starts at 0 and the last ends at the file's duration. [] when the
    file has none."""
    marks = {}
    for c in track.get("Chapter") or []:
        if not isinstance(c, dict):
            continue
        start = _int(c.get("startTimeOffset"))
        if start < duration and start not in marks:
            marks[start] = c.get("tag")
    starts = sorted(marks)
    if not starts:
        return []
    if starts[0] != 0:
        marks[0] = marks.pop(starts[0])
        starts[0] = 0
    return [(s, starts[i + 1] if i + 1 < len(starts) else duration, marks[s]) for i, s in enumerate(starts)]


async def _embedded_chapters(client: httpx.AsyncClient, admin: dict, tracks: list) -> dict:
    """{track rating key: its Chapter list} for tracks whose file carries chapters."""
    found = {}
    keys = [str(t["ratingKey"]) for t in tracks]
    for i in range(0, len(keys), CHAPTER_BATCH):
        batch = ",".join(keys[i:i + CHAPTER_BATCH])
        container = await _pms_get(client, admin, admin["token"], f"/library/metadata/{batch}",
                                   {"includeChapters": 1})
        for item in _items(container):
            if isinstance(item.get("Chapter"), list) and item["Chapter"]:
                found[str(item.get("ratingKey"))] = item["Chapter"]
    return found


def _chapters(tracks: list, embedded: dict) -> list:
    """The book's chapters, [{index, label, start_ms, end_ms, track,
    track_start_ms, track_end_ms}]: start/end in book time (tracks laid end to
    end), track_start/track_end inside that chapter's track.

    When any track carries embedded chapters, those are the book's chapters,
    numbered across the whole book ("Chapter N of M" when untitled); a track
    without any in such a book counts as one untitled chapter spanning the
    track, so the chapters always cover the book. When no track has any, a
    single file is one chapter and a multi-part book's parts are its chapters
    ("Part N of M")."""
    durations = [_track_duration(t) for t in tracks]
    marks = [_file_marks({"Chapter": embedded.get(str(t["ratingKey"]))}, d) for t, d in zip(tracks, durations)]
    use_parts = len(tracks) > 1 and not any(marks)
    spans = []   # (track index, start, end, tag)
    for i, (m, d) in enumerate(zip(marks, durations)):
        for start, end, tag in (m if m and not use_parts else [(0, d, None)]):
            spans.append((i, start, end, tag))
    total = len(spans)
    out, base = [], [sum(durations[:i]) for i in range(len(tracks))]
    for n, (i, start, end, tag) in enumerate(spans, start=1):
        label = f"Part {n} of {total}" if use_parts else _chapter_label(tag, n, total)
        out.append({"index": n, "label": label, "start_ms": base[i] + start, "end_ms": base[i] + end,
                    "track": str(tracks[i]["ratingKey"]), "track_start_ms": start, "track_end_ms": end})
    return out


async def book_detail(key: str) -> dict:
    """One book, read with the admin token: the book_list fields plus
    tracks [{key, part_path, duration_ms, index, container, codec, profile}]
    in play order (index from 1; the format fields are strings, possibly empty)
    and chapters [{index, label, start_ms, end_ms, track, track_start_ms,
    track_end_ms}] (see _chapters): start/end are book time (a multi-part
    book's parts laid end to end), track_start/track_end are inside `track`.

    Chapters come from the files where they have them ("Chapter N of M" when
    untitled), numbered across the book; a multi-part book whose files have
    none gets its parts ("Part N of M"). Raises NotInLibrary, PlayerOff or
    PlayerUnavailable."""
    admin = _configured()
    parse_key(key)
    async with _pms_client() as client:
        album, disc, tracks, disc_count = await _book(client, admin, key)
        embedded = await _embedded_chapters(client, admin, tracks)

    out_tracks = [{"key": str(t["ratingKey"]), "part_path": _part(t).get("key") or "",
                   "duration_ms": _track_duration(t), "index": i + 1, **_format(t)}
                  for i, t in enumerate(tracks)]
    return {**_summary(album, disc, tracks, disc_count), "tracks": out_tracks,
            "chapters": _chapters(tracks, embedded)}


async def assert_in_library(key: str, track_key: Optional[str] = None) -> dict:
    """NotInLibrary unless the book's album is in the audiobook library and,
    when `track_key` is given, that track belongs to this book (album and
    disc). Malformed keys are refused before any Plex call. PlayerOff when
    no library is configured; PlayerUnavailable when Plex fails.

    Returns the album's metadata it read, so a caller can pass it on to
    book_identity rather than read it again."""
    album_key, disc = parse_key(key)
    if track_key is not None and not (isinstance(track_key, str) and _RATING_KEY.fullmatch(track_key)):
        raise NotInLibrary("Malformed track key")
    admin = _configured()
    async with _pms_client() as client:
        album = await _album(client, admin, album_key)
        if track_key is None:
            return album
        container = await _pms_get(client, admin, admin["token"], f"/library/metadata/{track_key}")
    items = _items(container)
    t = items[0] if items else {}
    if (t.get("type") != "track" or str(t.get("parentRatingKey")) != album_key
            or (_int(t.get("parentIndex")) or 1) != disc):
        raise NotInLibrary("Not in this book")
    return album


# A disc's first track title that names nothing of the book ("Track 1",
# "Chapter 1", "Part 1", "01", "Opening Credits"): a disc of an album holding
# several books is then named by the album and its disc number instead.
_GENERIC_TRACK = re.compile(
    r"(?:(?:track|chapter|part|disc|disk|cd|side|file)\s*)?(?:[0-9]+|[ivxl]+)"
    r"|(?:opening|closing|end)\s+credits|intro|introduction|prologue|preface|foreword|untitled", re.ASCII)


# Between an album's work title and a disc's own: not a word character, so a
# title can't spell it.
_ALBUM_SEPARATOR = " \x1e "


def _disc_work_title(album: dict, disc: int, discs: dict) -> str:
    """The normalised work title (_work_title) a disc's work key is made
    from; "" when there is none. For an album holding one book, the book's.
    For an album holding several as discs, the disc's own (from its
    tracks), except: an untitled or generic one ("Track 1") is the album's,
    and one that another disc of the album shares ("01 - Chapter 1", "Part
    1 of 12", tracks named after the album) is kept; both then get " disc
    N". The suffix goes on after normalising, so what normalising takes off
    ("(Unabridged)", "- Read by X") still comes off first. The album's
    title is used whole, narration and all, so its book numbers count.
    Every disc's title also carries the album's own work title (spec 2.6
    s3), so two different albums whose discs share a title ("Chapter One")
    never share a key; a box set re-added under the same title still does."""
    def own(d):
        return _describe(album, d, discs[d], len(discs))
    about = own(disc)
    whole = _work_title(_album_title(album), about["narrator"])
    if len(discs) < 2:
        return whole
    first = discs[disc][0] if discs[disc] else {}
    untitled = not _PART_SUFFIX.sub("", (first.get("title") or "").strip())
    if untitled or _GENERIC_TRACK.fullmatch(_work_words(about["title"])):
        return f"{whole} disc {disc}".strip()
    mine = _work_title(about["title"], about["narrator"])
    if not mine:
        return mine
    shared = any(_work_title(o["title"], o["narrator"]) == mine
                 for o in (own(d) for d in discs if d != disc))
    named = f"{mine} disc {disc}" if shared else mine
    return f"{whole}{_ALBUM_SEPARATOR}{named}" if whole else named


def _identity(album: dict, disc: int, children) -> dict:
    """book_identity's fields from the album and its children container."""
    discs = _discs(_items(children))
    if disc not in discs:
        raise NotInLibrary("Not in the audiobook library")
    tracks = discs[disc]
    about = _describe(album, disc, tracks, len(discs))
    try:
        title = _disc_work_title(album, disc, discs)
    except Exception as exc:  # noqa: BLE001 - a title no key can be made of is a book with no key, never an error
        logger.warning("No work key could be made of a book's title: %s", type(exc).__name__)
        title = ""
    return {"work_key": _hash_work(about["author"], title) if title else None,
            "author": about["author"] or None,
            "narrator": about["narrator"] or None,
            "duration_ms": sum(_track_duration(t) for t in tracks) or None,
            "title": _copy_title(album, disc, tracks, len(discs), about["title"]) or None}


def _copy_title(album: dict, disc: int, tracks: list, disc_count: int, title: str) -> str:
    """The title a save keeps to name the copy its place came from (the
    helper's "From an earlier copy: <title>"). For an album of one book, the
    book's title. For a disc of an album of several, "<album>, Disc N:
    <disc title>": a box set's discs are often titled by their first track
    ("Chapter One"), which alone names no copy at all. An untitled disc is
    "<album>, Disc N", as list_books names it."""
    if disc_count < 2:
        return title
    album_title = _split_narrator(_album_title(album))[0]
    own = _PART_SUFFIX.sub("", ((tracks[0].get("title") if tracks else "") or "").strip())
    named = f"{album_title}, Disc {disc}" if album_title else f"Disc {disc}"
    return f"{named}: {own}" if own else named


def album_work_key(album: dict) -> Optional[str]:
    """The work key of the album's book read from the album alone, as
    book_identity gives it when the album holds one book (one disc): its
    author, title and narrator come from the album then, not its tracks.
    None when the album doesn't name its author or title. For an album
    holding several books as discs it is not their key: only its tracks
    can say that."""
    about = _describe(album, 1, [], 1)
    try:
        title = _work_title(_album_title(album), about["narrator"])
    except Exception as exc:  # noqa: BLE001 - as in _identity: no key, not an error
        logger.warning("No work key could be made of an album's title: %s", type(exc).__name__)
        return None
    if not about["author"] or not title:
        return None
    return _hash_work(about["author"], title)


def album_author(album: dict) -> str:
    """The author of the album's book as list_books names them ("" when the
    album names none)."""
    return _describe(album, 1, [], 1)["author"]


def same_author(a, b) -> bool:
    """True when two author names are one person's as a work key reads them
    (case, punctuation and spacing aside: "J.K. Rowling" is "J. K.
    Rowling"). Never true for an empty name."""
    words = _work_words(a)
    return bool(words) and words == _work_words(b)


async def book_identity(key: str, album: Optional[dict] = None) -> dict:
    """What a save records about the copy of the book it was made in:
    {"work_key", "author", "narrator", "duration_ms", "title"}. `author` is
    the book's author as list_books names them (None when not named, kept so
    a place whose album later goes can be matched to a book by the same
    author: the listener's "Were you listening to one of these?"). `work_key` is
    work_key() of the book's author and narrator as list_books names them
    and its whole title: the album's title as Plex gives it for an album of
    one book, the disc's title for a disc of an album of several (None when
    the title is empty; a disc whose first track is untitled or has a
    generic title is named "<album> disc N"), `narrator` the book's narrator
    (None when not named), `duration_ms` the book's length, its tracks in
    play order put together (None when Plex gives no durations), and
    `title` the title list_books shows for it, or for a disc of an album of
    several "<album>, Disc N: <disc title>" (_copy_title; None when empty).

    `album` is the album's metadata when the caller already read it
    (assert_in_library returns it); only the album's tracks are read then,
    one Plex call. Otherwise the album and its tracks are read at once.
    Nothing is cached. Raises NotInLibrary, PlayerOff or PlayerUnavailable."""
    album_key, disc = parse_key(key)
    admin = _configured()
    children_path = f"/library/metadata/{album_key}/children"
    async with _pms_client() as client:
        if album is None:
            album, children = await asyncio.gather(
                _album(client, admin, album_key), _pms_get(client, admin, admin["token"], children_path))
        else:
            children = await _pms_get(client, admin, admin["token"], children_path)
    return _identity(album, disc, children)


async def checkin_book(key: str, track_key: str) -> tuple:
    """A check-in's reads, made at once: assert_in_library(key, track_key)
    and book_identity(key) from the album, the track and the album's tracks
    (three reads in flight together, not one after another).

    Returns (album, identity): identity is book_identity's dict, or None
    when the tracks read failed (the check-in stores the place without it).
    Raises what assert_in_library raises: NotInLibrary (malformed keys
    before any Plex call, an album outside the library, a track of another
    book), PlayerOff, PlayerUnavailable."""
    album_key, disc = parse_key(key)
    if not (isinstance(track_key, str) and _RATING_KEY.fullmatch(track_key)):
        raise NotInLibrary("Malformed track key")
    admin = _configured()
    async with _pms_client() as client:
        album, track, children = await asyncio.gather(
            _album(client, admin, album_key),
            _pms_get(client, admin, admin["token"], f"/library/metadata/{track_key}"),
            _pms_get(client, admin, admin["token"], f"/library/metadata/{album_key}/children"),
            return_exceptions=True)
    for result in (album, track, children):
        if isinstance(result, BaseException) and not isinstance(result, Exception):
            raise result        # cancellation and the like: never swallowed
    for result in (album, track):
        if isinstance(result, Exception):
            raise result
    items = _items(track)
    t = items[0] if items else {}
    if (t.get("type") != "track" or str(t.get("parentRatingKey")) != album_key
            or (_int(t.get("parentIndex")) or 1) != disc):
        raise NotInLibrary("Not in this book")
    if isinstance(children, PlayerUnavailable):
        logger.info("The book's tracks could not be read for its identity: %s", type(children).__name__)
        return album, None
    if isinstance(children, Exception):
        raise children
    try:
        return album, _identity(album, disc, children)
    except PlayerUnavailable as exc:
        logger.info("The book's tracks could not be read for its identity: %s", type(exc).__name__)
        return album, None


# The album thumbnail paths a cover may come from, and the square a cover is
# scaled to fit.
_THUMB_PATH = re.compile(r"/library/metadata/[0-9]{1,20}/thumb/[0-9]{1,20}", re.ASCII)
# A poster Plex stores for the album: /library/metadata/<album>/file?url=
# an encoded metadata:// or upload:// reference, its parts joined by %2F.
# No other escape (an encoded "." or "&" would reach Plex decoded), and no
# part starting with a dot ("." and ".." included).
_POSTER_PATH = re.compile(
    r"/library/metadata/([0-9]{1,20})/file\?url=(?:metadata|upload)%3A%2F%2F"
    r"(?=[A-Za-z0-9%._-]{1,512}$)[A-Za-z0-9_-][A-Za-z0-9._-]*(?:%2F[A-Za-z0-9_-][A-Za-z0-9._-]*)*", re.ASCII)
# Posters tried at most for one cover, so a long list of broken ones costs
# a bounded number of Plex calls.
POSTER_TRIES = 5
COVER_SIZE = 600


def cover_version(thumb) -> str:
    """The version stamp of an album thumbnail path (its last segment, which
    Plex changes with the image), or "" when it is not a thumbnail path."""
    if not (isinstance(thumb, str) and _THUMB_PATH.fullmatch(thumb)):
        return ""
    return thumb.rsplit("/", 1)[1]


async def cover_image(key: str, size: int = COVER_SIZE) -> tuple:
    """(image bytes, content type) of the book's album cover, scaled by Plex's
    photo transcoder with the admin token to fit a size x size square.

    It is not cropped to the square: Plex cannot crop, and most audiobook
    covers are print covers, taller than wide (about 0.57 to 0.77), so a
    square cut would lose the title. The player frames it instead.

    The key is checked as assert_in_library checks a book (malformed keys
    before any Plex call, then the album is in the audiobook library), in the
    same album read that finds the thumbnail.

    Plex can point an album's thumb at an image it no longer has (a 404)
    while the cover it read from the files sits in the album's posters,
    unselected. So when the thumb is missing or will not load, the album's
    own posters are tried the same way, the selected one first, until one
    loads (POSTER_TRIES at most). Raises NoCover when Plex has no image for
    it at all, NotInLibrary when one would not load, PlayerOff or
    PlayerUnavailable."""
    album_key, _disc = parse_key(key)
    admin = _configured()
    failed = False         # an image that may exist would not load
    async with _pms_client() as client:
        album = await _album(client, admin, album_key)
        thumb = album.get("thumb") or ""
        # fetch_thumbnail sends the token in a header, serves only raster
        # image types and caps the bytes read.
        if cover_version(thumb):
            content, content_type, missing = await plex.fetch_thumbnail(thumb, width=size, height=size, fill=False)
            if content is not None:
                return content, content_type
            failed = not missing
        posters = await _pms_get(client, admin, admin["token"], f"/library/metadata/{album_key}/posters")
    for poster in _usable_posters(album_key, _items(posters))[:POSTER_TRIES]:
        content, content_type, missing = await plex.fetch_thumbnail(poster, width=size, height=size, fill=False)
        if content is not None:
            return content, content_type
        failed = failed or not missing
    if failed:
        raise NotInLibrary("This book's cover is not available")
    raise NoCover("This book has no cover")


def _usable_posters(album_key: str, posters: list) -> list:
    """The paths of the album's posters that are its own stored images (never
    a remote URL the transcoder would fetch, nor another album's), the
    selected one first, then in Plex's order."""
    usable = []
    for p in posters:
        path = p.get("key") if isinstance(p, dict) else None
        m = _POSTER_PATH.fullmatch(path) if isinstance(path, str) else None
        if m and m.group(1) == album_key:
            usable.append((p.get("selected") is not True, path))
    return [path for _rest, path in sorted(usable, key=lambda u: u[0])]


# --- Plex's listening state ---------------------------------------------------------

async def plex_position(session: dict, key: str, session_id: Optional[str] = None,
                        strict: bool = False) -> Optional[dict]:
    """Plex's own position for this listener and book, or None when Plex has
    none: {track, offset_ms, duration_ms, book_ms, book_duration_ms,
    updated_at, device, source}. `duration_ms` is the track's, `updated_at`
    the track's lastViewedAt as ISO UTC (the listening store's format).

    The book's tracks are the admin view; each track's viewOffset, viewCount
    and lastViewedAt are read with the listener's server token. The most
    recently touched track wins: an offset is a place inside that track, and
    a finished track (viewCount, no offset) puts the place at the start of
    the next one, or at the end of the book after the last.

    `book_ms` is that playhead in book time: the durations of every track
    before it plus the offset, whatever Plex says about those earlier tracks
    (a listener who only ever played track 3 is at track 3, not track 1).
    Resume uses `track` and `offset_ms`; `book_ms` is for display and
    comparison. A 401 on the listener's server token drops the cached access
    and raises TokenRejected (a PlayerUnavailable).

    The listener's state read answered with a 404, or in a shape we can't
    read, is no place (None) by default. strict=True raises
    PlexStateUnreadable (a PlayerUnavailable) for those instead, for a
    caller that must tell "Plex holds no place" from "Plex could not be
    read" (GET /position's plex_error)."""
    admin = _configured()
    parse_key(key)
    access = await server_access(session, session_id=session_id)
    async with _pms_client() as client:
        _album_meta, _disc, tracks, _n = await _book(client, admin, key)
        album_key = key.split(":", 1)[0]
        try:
            mine = await _pms_get(client, admin, access["token"], f"/library/metadata/{album_key}/children")
        except TokenRejected:
            await forget_access(session, session_id)
            raise
    if mine is None and strict:
        # A 404 on a book just read: not an answer about the listener's place.
        raise PlexStateUnreadable("Plex did not return the listener's state")
    try:
        rows = _items(mine)
    except PlayerUnavailable:
        if strict:
            raise PlexStateUnreadable("Plex returned the listener's state in an unexpected shape") from None
        # The listener's own state in a shape we can't read: no Plex place
        # (the book still resumes from WebServarr's copy and the local one).
        return None
    state = {str(t.get("ratingKey")): t for t in rows}

    durations = [_track_duration(t) for t in tracks]
    best = None   # (lastViewedAt, in progress, track position, offset)
    for i, t in enumerate(tracks):
        s = state.get(str(t["ratingKey"]), {})
        seen = _int(s.get("lastViewedAt"))
        offset = _int(s.get("viewOffset"))
        if offset > 0:
            candidate = (seen, 1, i, min(offset, durations[i]))
        elif _int(s.get("viewCount")) > 0:
            candidate = (seen, 0, i + 1, 0) if i + 1 < len(tracks) else (seen, 0, i, durations[i])
        else:
            continue
        if best is None or candidate[:2] > best[:2]:
            best = candidate
    if best is None or not best[0]:
        return None
    seen, _, i, offset = best
    return {
        "track": str(tracks[i]["ratingKey"]),
        "offset_ms": offset,
        "duration_ms": durations[i],
        "book_ms": sum(durations[:i]) + offset,
        "book_duration_ms": sum(durations),
        "updated_at": utc_iso(datetime.fromtimestamp(seen, timezone.utc)),
        "device": "Plex",
        "source": "plex",
    }


CLEAR_RATING = -1               # what /:/rate takes to remove a rating


class RatingRefused(PlayerUnavailable):
    """Plex answered /:/rate, and said no (not a 401): sending the same
    rating again soon will not help."""


async def rate(session: dict, keys, rating: int, session_id: Optional[str] = None) -> None:
    """Set the listener's own rating of each book (album or album:disc; the
    album is what Plex rates, so the discs of one album share one) to
    `rating`, 0 to 10 (10 is five stars), or CLEAR_RATING to remove it. Made
    with their server token, so it is theirs alone.

    Raises NoServerAccess without a usable token, TokenRejected for a 401 (the
    cached access is dropped), RatingRefused when Plex says no, and
    PlayerUnavailable when Plex does not answer. NotInLibrary for a malformed
    key, before any call."""
    if not (rating == CLEAR_RATING or 0 <= rating <= 10):
        raise ValueError("rating must be 0 to 10, or CLEAR_RATING")
    albums = list(dict.fromkeys(parse_key(k)[0] for k in keys))
    admin = _configured(need_section=False)
    access = await server_access(session, session_id=session_id)
    async with _pms_client() as client:
        for album in albums:
            try:
                resp = await client.put(
                    f"{admin['url']}/:/rate",
                    params={"key": album, "identifier": "com.plexapp.plugins.library", "rating": rating},
                    headers={**_client_headers(session), "X-Plex-Token": access["token"]},
                )
            except httpx.HTTPError as exc:
                logger.warning("Plex rate failed: %s", type(exc).__name__)
                raise PlayerUnavailable("Plex is unavailable") from None
            if resp.status_code == 401:
                logger.warning("Plex rate refused the server token (HTTP 401); access will be fetched again")
                await forget_access(session, session_id)
                raise TokenRejected("Plex refused the token")
            if resp.status_code in (400, 403, 404):
                logger.info("Plex refused a rating (HTTP %d)", resp.status_code)
                raise RatingRefused("Plex refused the rating")
            if resp.status_code not in (200, 204):
                logger.warning("Plex rate returned HTTP %d", resp.status_code)
                raise PlayerUnavailable("Plex is unavailable")


async def timeline(session: dict, track_key: str, state: str, time_ms: int, duration_ms: int,
                   session_id: Optional[str] = None) -> None:
    """Report playback to Plex's /:/timeline with the listener's server token,
    so Plex's own apps see the place and Plex shows the session. Best effort:
    every failure is logged and swallowed."""
    try:
        if state not in TIMELINE_STATES:
            logger.warning("Timeline state %r refused", state)
            return
        if not (isinstance(track_key, str) and _RATING_KEY.fullmatch(track_key)):
            logger.warning("Timeline refused a malformed track key")
            return
        duration = _int(duration_ms)
        position = min(_int(time_ms), duration) if duration else _int(time_ms)
        admin = _configured(need_section=False)
        access = await server_access(session, session_id=session_id)
        async with _pms_client() as client:
            resp = await client.get(
                f"{admin['url']}/:/timeline",
                params={"ratingKey": track_key, "key": f"/library/metadata/{track_key}", "state": state,
                        "time": position, "duration": duration,
                        "identifier": "com.plexapp.plugins.library"},
                headers={**_client_headers(session), "X-Plex-Token": access["token"]},
            )
        if resp.status_code == 401:
            logger.warning("Plex timeline refused the server token (HTTP 401); access will be fetched again")
            await forget_access(session, session_id)
        elif resp.status_code != 200:
            logger.warning("Plex timeline returned HTTP %d", resp.status_code)
    except (PlayerUnavailable, NotInLibrary) as exc:
        logger.info("Plex timeline skipped: %s", exc)
    except httpx.HTTPError as exc:
        logger.warning("Plex timeline failed: %s", type(exc).__name__)
    except Exception as exc:  # noqa: BLE001 - best effort by contract, never raised
        logger.warning("Plex timeline failed unexpectedly: %s", type(exc).__name__)
