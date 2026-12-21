"""
Who the audiobook library check turned away, so an admin can see a share
that leaves the audiobook library out.

plex_player.library_access records each refusal here (note_refusal) and,
when a later check passes, that the account can listen now (note_granted).

Rules:
- Best effort: a write that fails is logged by kind and never changes what
  library_access does or raises.
- Nothing is cached, here or in the session: every refused check is a write.
- A row holds the account identity (always plex:<id>), the section key and
  times. No names, usernames, emails or tokens.

view() joins the refusals, the web player's listeners and plex.tv's share
check into Insights' "Audiobook access" answer (admin only, through
routers/insights.py). People are keyed by utils.identity_key there. Only
the share check is cached (Redis, SHARES_KEY, SHARES_TTL: ids, names and
usernames only); refusals and listeners are read fresh on every call.
"""
import json
import logging
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from redis.exceptions import RedisError
from sqlalchemy import func
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models import AudiobookRefusal, ListeningLog, ListeningPosition
from app.utils import identity_key, utc_iso

logger = logging.getLogger(__name__)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def note_refusal(identity: str, section: str) -> None:
    """Count one refused check for this Plex account: first_seen is kept,
    last_seen moves to now, and any earlier grant is cleared. Never raises."""
    if not identity.startswith("plex:"):
        return
    now = _now_utc()
    R = AudiobookRefusal
    try:
        db = SessionLocal()
        try:
            stmt = sqlite_insert(R).values(identity=identity, section=section, first_seen=now, last_seen=now,
                                           count=1, granted_at=None)
            db.execute(stmt.on_conflict_do_update(index_elements=[R.identity], set_={
                "section": section,
                "last_seen": now,
                "count": R.count + 1,
                "granted_at": None,
            }))
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
    except Exception as exc:  # noqa: BLE001 - recording must never change the refusal
        logger.warning("An audiobook refusal could not be recorded: %s", type(exc).__name__)


def note_granted(identity: str) -> None:
    """Mark that a check for this Plex account passed, when it was refused
    before (no row, nothing to do). The first pass after a refusal is the
    time kept. Reads first, so the usual pass (never refused, or already
    marked) never waits for SQLite's write lock. Never raises."""
    if not identity.startswith("plex:"):
        return
    R = AudiobookRefusal
    try:
        db = SessionLocal()
        try:
            pending = R.identity == identity, R.granted_at.is_(None)
            if db.query(R.identity).filter(*pending).first() is None:
                return
            db.query(R).filter(*pending).update({R.granted_at: _now_utc()}, synchronize_session=False)
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
    except Exception as exc:  # noqa: BLE001 - recording must never change the check
        logger.warning("An audiobook grant could not be recorded: %s", type(exc).__name__)


# --- The admin's view (Insights) ---------------------------------------------

SHARES_KEY = "webservarr:cache:audiobook-shares"
SHARES_TTL = 10 * 60
# refresh=1 asks plex.tv past the cache at most once in this long, for every
# admin and worker; a refresh inside it is RefreshTooSoon (the route's 429).
REFRESH_KEY = SHARES_KEY + ":refresh"
REFRESH_COOLDOWN = 30


class RefreshTooSoon(Exception):
    """A refresh inside REFRESH_COOLDOWN while an answer is kept: plex.tv
    was asked moments ago. retry_after is the seconds left, at least 1."""

    def __init__(self, retry_after: int):
        super().__init__(retry_after)
        self.retry_after = retry_after


def configured_section() -> str:
    """The audiobook library's section key, or "" while the player is off."""
    from app.integrations import plex_player
    return plex_player._admin()["section"]


def refusals(db: Session) -> list:
    """Every recorded refusal, most recent first: (identity, first_seen,
    last_seen, count, granted_at)."""
    R = AudiobookRefusal
    return db.query(R.identity, R.first_seen, R.last_seen, R.count, R.granted_at).order_by(
        R.last_seen.desc(), R.identity).all()


def listeners(db: Session) -> List[Tuple[str, datetime, datetime]]:
    """Everyone who has used the web player, most recent first: (identity,
    first listen, last listen), from their places and the check-in log
    (source "web" only; the log is pruned, the places are not)."""
    spans: Dict[str, List[datetime]] = {}
    P, L = ListeningPosition, ListeningLog
    for table, at in ((P, P.updated_at), (L, L.at)):
        rows = db.query(table.identity, func.min(at), func.max(at)).filter(
            table.source == "web", table.identity != "").group_by(table.identity)
        for identity, first, last in rows:
            if identity in spans:
                spans[identity] = [min(spans[identity][0], first), max(spans[identity][1], last)]
            else:
                spans[identity] = [first, last]
    return sorted(((i, f, l) for i, (f, l) in spans.items()), key=lambda row: (row[2], row[0]), reverse=True)


async def _kept_shares(r, section: str) -> Optional[dict]:
    if r is None:
        return None
    try:
        raw = await r.get(SHARES_KEY)
        found = json.loads(raw) if raw else None
    except (RedisError, ValueError) as exc:
        logger.info("Audiobook share cache read failed: %s", type(exc).__name__)
        return None
    if not isinstance(found, dict) or found.get("section") != section or not isinstance(found.get("share"), dict):
        return None
    return found["share"]


async def _keep_shares(r, section: str, share: dict) -> None:
    if r is None:
        return
    try:
        await r.set(SHARES_KEY, json.dumps({"section": section, "share": share}), ex=SHARES_TTL)
    except RedisError as exc:
        logger.info("Audiobook share cache write failed: %s", type(exc).__name__)


async def _refresh_allowed(r) -> bool:
    """True for the first refresh in REFRESH_COOLDOWN (and while Redis is
    away, when nothing is kept to answer from anyway)."""
    if r is None:
        return True
    try:
        return bool(await r.set(REFRESH_KEY, "1", nx=True, ex=REFRESH_COOLDOWN))
    except RedisError as exc:
        logger.info("Audiobook share refresh check failed: %s", type(exc).__name__)
        return True


async def _cooldown_left(r) -> int:
    """Seconds until the next refresh may ask plex.tv: the cooldown key's
    TTL, at least 1 (REFRESH_COOLDOWN when Redis can't say)."""
    try:
        left = await r.ttl(REFRESH_KEY)
    except RedisError as exc:
        logger.info("Audiobook share refresh cooldown could not be read: %s", type(exc).__name__)
        return REFRESH_COOLDOWN
    return left if left > 0 else 1


async def share_gaps(r, section: str, refresh: bool = False) -> dict:
    """plex_share.audiobook_share_gaps for the section, kept SHARES_TTL
    unless refresh; {"state": "unavailable"} while plex.tv can't be read
    (never kept, so the next load asks again). Raises RefreshTooSoon for a
    refresh inside REFRESH_COOLDOWN, so the admin isn't shown the kept
    answer as if it were new."""
    from app.integrations import plex_share

    if not refresh:
        kept = await _kept_shares(r, section)
        if kept is not None:
            return kept
    elif not await _refresh_allowed(r) and await _kept_shares(r, section) is not None:
        raise RefreshTooSoon(await _cooldown_left(r))
    # A refresh inside the cooldown with nothing kept (expired, another
    # section, or the last ask failed) still asks plex.tv: there is no
    # answer to point the admin back to.
    try:
        found = await plex_share.audiobook_share_gaps(section)
    except plex_share.PlexShareUnavailable as exc:
        logger.info("Audiobook shares could not be read from plex.tv: %s", type(exc).__name__)
        return {"state": "unavailable"}
    await _keep_shares(r, section, found)
    return found


def _no_email(value) -> str:
    text = str(value or "")
    return "" if "@" in text else text


async def view(db: Session, r, refresh: bool = False) -> dict:
    """Insights' "Audiobook access": {share, refusals, listeners,
    section_configured}. share is {"state": "ok", total, missing: [{key,
    name, username}], unknown, checked_at}, or just {"state"} as
    "no_library" (the configured key isn't on the server), "unavailable"
    (plex.tv can't be read) or "off" (no audiobook library configured, so
    plex.tv isn't asked)."""
    from app.services import insights

    section = configured_section()
    share = await share_gaps(r, section, refresh) if section else {"state": "off"}
    missing = share.get("missing") if share.get("state") == "ok" else None
    missing = [m for m in missing if isinstance(m, dict) and m.get("id")] if isinstance(missing, list) else []
    refused = refusals(db)
    heard = listeners(db)

    _owner, plex_names = await insights.plex_people(r, db)
    # Never show an email as a name, whichever source gave it: a name with
    # "@" is dropped from each source, so the other source's name or
    # short_name stands in.
    shared = {str(m["id"]): _no_email(m.get("name")) for m in missing}
    known = {plex_id: name for source in (shared, plex_names) for plex_id, name in source.items()
             if _no_email(name)}
    names = insights.names_of(db, ["plex:" + str(m["id"]) for m in missing]
                              + [row[0] for row in refused] + [row[0] for row in heard], known)

    if share.get("state") == "ok":
        share = {"state": "ok", "total": int(share.get("total") or 0),
                 "missing": [{"key": identity_key("plex:" + str(m["id"])), "name": names["plex:" + str(m["id"])],
                              "username": _no_email(m.get("username"))} for m in missing],
                 "unknown": int(share.get("unknown") or 0), "checked_at": share.get("checked_at")}
    else:
        share = {"state": str(share.get("state") or "unavailable")}
    return {
        "share": share,
        "refusals": [{"key": identity_key(identity), "name": names[identity], "first_seen": utc_iso(first),
                      "last_seen": utc_iso(last), "count": count, "granted_at": utc_iso(granted)}
                     for identity, first, last, count, granted in refused],
        "listeners": {"count": len(heard),
                      "people": [{"key": identity_key(identity), "name": names[identity], "first": utc_iso(first),
                                  "last": utc_iso(last)} for identity, first, last in heard]},
        "section_configured": bool(section),
    }
