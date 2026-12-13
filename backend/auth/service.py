import hashlib
import hmac
import logging
import secrets
import time
from uuid import NAMESPACE_URL, uuid5


class AuthError(Exception):
    def __init__(self, status, message):
        self.status = status
        self.message = message


class AuthService:
    def __init__(self, settings, store, sender, clock=time.time):
        self.settings, self.store, self.sender, self.clock = settings, store, sender, clock

    def digest(self, value):
        return hmac.new(
            self.settings.session_secret.encode(), value.encode(), hashlib.sha256
        ).hexdigest()

    def bucket(self, tx, name, limit, now, window=3600):
        key = "rate:" + self.digest(name)
        record = tx.get(key) or {}
        hits = [t for t in record.get("hits", []) if t > now - window]
        if len(hits) >= limit:
            return False
        tx.put(key, {"hits": hits + [now], "expires_at": now + window})
        return True

    # A small private invitation set, serialized with the existing auth lock.
    # Existing .env entries remain valid; adding an invite never writes .env.
    INVITATIONS_KEY = "admin:invited-emails:v1"

    def _invites(self, tx):
        return (tx.get(self.INVITATIONS_KEY) or {}).get("entries", {})

    def _grant_id(self, tx, email):
        if email in self.settings.emails:
            return "configured"
        invitation = self._invites(tx).get(email)
        if invitation is None:
            return None
        # Invites from before grant tracking remain eligible for fresh codes.
        return invitation.get("grant_id") or "legacy:" + self.digest(email)

    def _record_matches_grant(self, tx, email, record):
        grant_id = self._grant_id(tx, email)
        return grant_id is not None and record.get("grant_id", "configured") == grant_id

    def public_user(self, user):
        owner = getattr(self.settings, "admin_email", "")
        return {**user, "is_admin": bool(owner and user["email"] == owner
                                       and owner in self.settings.emails)}

    def _require_admin(self, tx, token, csrf=None, write=False):
        record = self._session_record(tx, token)
        if not self.public_user(record["user"])["is_admin"]:
            raise AuthError(403, "沒有管理員權限。")
        if write and (not csrf or not hmac.compare_digest(record["csrf_token"], csrf)):
            raise AuthError(403, "登入驗證已變更，請重新整理頁面。")
        return record["user"]

    def _members(self, tx):
        invites = self._invites(tx)
        return [
            {"email": email, "source": "configured" if email in self.settings.emails else "invited",
             "invited_at": invites.get(email, {}).get("invited_at")}
            for email in sorted(self.settings.emails | set(invites))
        ]

    def list_members(self, token):
        with self.store.read() as tx:
            self._require_admin(tx, token)
            return self._members(tx)

    def add_member(self, token, csrf, email):
        with self.store.atomic() as tx:
            actor = self._require_admin(tx, token, csrf, write=True)
            invites = self._invites(tx)
            if email not in self.settings.emails and email not in invites:
                invites[email] = {
                    "invited_at": self.clock(),
                    "invited_by": actor["id"],
                    "grant_id": secrets.token_urlsafe(24),
                }
                tx.put(self.INVITATIONS_KEY, {"entries": invites})
            return self._members(tx)

    def remove_member(self, token, csrf, email):
        with self.store.atomic() as tx:
            self._require_admin(tx, token, csrf, write=True)
            if email in self.settings.emails:
                raise AuthError(409, "此信箱由伺服器設定管理，無法在這裡撤銷。")
            invites = self._invites(tx)
            if invites.pop(email, None) is not None:
                tx.put(self.INVITATIONS_KEY, {"entries": invites})
                tx.delete("otp:" + self.digest(email))
            return self._members(tx)

    def request_code(self, email, ip, *, background=None):
        key = "otp:" + self.digest(email)
        code = f"{secrets.randbelow(1000000):06d}"
        challenge_id = secrets.token_hex(16)
        with self.store.atomic() as tx:
            now = self.clock()
            # Roll back partial reservations when any limit rejects a send.
            if not (
                self.bucket(tx, "resend:" + email, 1, now, window=self.settings.resend_seconds)
                and self.bucket(tx, "send-ip:" + ip, self.settings.ip_hourly_limit, now)
                and self.bucket(tx, "send-email:" + email, self.settings.email_hourly_limit, now)
            ):
                raise AuthError(429, "請稍後再要求驗證碼。")
            grant_id = self._grant_id(tx, email)
            if grant_id is None:
                return
            tx.put(key, {
                "challenge_id": challenge_id,
                "digest": self.digest(email + ":" + code),
                "grant_id": grant_id,
                "attempts": 0,
                "issued_at": now,
                "expires_at": now + self.settings.otp_seconds,
            })

        if background is None:
            self._deliver(email, code, challenge_id)
        else:
            background.add_task(self._deliver, email, code, challenge_id)

    def _deliver(self, email, code, challenge_id):
        key = "otp:" + self.digest(email)
        with self.store.read() as tx:
            current = tx.get(key)
            if (not current or current.get("challenge_id") != challenge_id
                    or current["expires_at"] <= self.clock()
                    or not self._record_matches_grant(tx, email, current)):
                return
        try:
            self.sender(email, code)
        except Exception as exc:
            logging.getLogger(__name__).warning("OTP delivery failed: %s", type(exc).__name__)
            with self.store.atomic() as tx:
                if (tx.get(key) or {}).get("challenge_id") == challenge_id:
                    tx.delete(key)

    def verify(self, email, code, ip):
        now = self.clock()
        result = None
        throttled = False
        with self.store.atomic() as tx:
            throttled = not self.bucket(
                tx, "verify-ip:" + ip, self.settings.verify_ip_hourly_limit, now
            )
            key = "otp:" + self.digest(email)
            record = tx.get(key)
            if (
                not throttled
                and record
                and self._record_matches_grant(tx, email, record)
                and record["expires_at"] > now
                and record["attempts"] < self.settings.otp_attempts
            ):
                record["attempts"] += 1
                tx.put(key, record)
                if hmac.compare_digest(record["digest"], self.digest(email + ":" + code)):
                    tx.delete(key)
                    user = {"id": str(uuid5(NAMESPACE_URL, "travelmemo:" + email)), "email": email}
                    tx.user(user["id"], email)
                    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
                    tx.put(
                        "session:" + self.digest(token),
                        {
                            "user": user,
                            "csrf_token": csrf,
                            "grant_id": record.get("grant_id", "configured"),
                            "expires_at": now + self.settings.session_days * 86400,
                        },
                    )
                    result = (token, user, csrf)
        if throttled:
            raise AuthError(429, "驗證次數過多，請稍後再試。")
        if result is None:
            raise AuthError(401, "驗證碼無效或已過期，請重新確認。")
        return result

    def _session_record(self, tx, token):
        if token and len(token) <= 128:
            record = tx.get("session:" + self.digest(token))
            if (
                record
                and record["expires_at"] > self.clock()
                and self._record_matches_grant(tx, record["user"]["email"], record)
            ):
                return record
        raise AuthError(401, "請先登入。")

    def session(self, token):
        with self.store.read() as tx:
            return self._session_record(tx, token)

    def logout(self, token, csrf):
        record = self.session(token)
        if not csrf or not hmac.compare_digest(record["csrf_token"], csrf):
            raise AuthError(403, "登入驗證已變更，請重新整理頁面。")
        with self.store.atomic() as tx:
            tx.delete("session:" + self.digest(token))
