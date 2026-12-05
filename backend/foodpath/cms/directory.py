"""CMS accounts live in their own Cognito user pool, separate from FoodPath's: a FoodPath account cannot sign in to
the CMS, and a CMS account is not a FoodPath account (the same email can have one of each, unrelated).

The pool has self sign-up off. An account is created only when someone registers from an invite link (create(): the
email comes from the invite, the password from the person), or by scripts/create-cms-admin.sh for administrators
(members of the pool's `admin` group).

MemoryDirectory is the same for tests and local runs, and also signs people in (login/verify), standing in for Cognito."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import re
import secrets
import time

import jwt

EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")
PASSWORD_RULE = "Use at least 10 characters, with upper and lower case letters and a number."


class DirectoryError(Exception):
    pass


class WeakPassword(DirectoryError):
    pass


class AccountExists(DirectoryError):
    pass


def strong_enough(pw: str) -> bool:
    """The pool's policy (AuthStack: 10+ chars, upper, lower, digit), checked first for a clear message."""
    return len(pw) >= 10 and len(pw) <= 256 and bool(re.search(r"[a-z]", pw) and re.search(r"[A-Z]", pw) and re.search(r"\d", pw))


class CognitoDirectory:
    def __init__(self, user_pool_id: str, region: str | None = None, client=None):
        import boto3
        self.pool = user_pool_id
        self.idp = client or boto3.client("cognito-idp", region_name=region)

    @classmethod
    def from_env(cls, env) -> "CognitoDirectory":
        return cls(env["CMS_COGNITO_USER_POOL_ID"], env.get("AWS_REGION"))

    @staticmethod
    def _attr(attrs: list[dict], name: str) -> str:
        return next((a["Value"] for a in attrs if a["Name"] == name), "")

    async def find(self, email: str) -> str | None:
        """The account's user id (Cognito sub), or None if the email has no CMS account."""
        def run():
            try:
                return self._attr(self.idp.admin_get_user(UserPoolId=self.pool, Username=email)["UserAttributes"], "sub")
            except self.idp.exceptions.UserNotFoundException:
                return None
        try:
            return await asyncio.to_thread(run)
        except Exception as e:
            raise DirectoryError("Could not check that account right now. Try again.") from e

    async def create(self, email: str, password: str) -> str:
        """A confirmed account with the person's own password; no Cognito email is sent. The email counts as verified:
        the invite named it and was sent to it, and forgot-password needs it verified."""
        def run():
            try:
                u = self.idp.admin_create_user(
                    UserPoolId=self.pool, Username=email, MessageAction="SUPPRESS",
                    UserAttributes=[{"Name": "email", "Value": email}, {"Name": "email_verified", "Value": "true"}])
            except self.idp.exceptions.UsernameExistsException:
                raise AccountExists("That email already has a pantry account.") from None
            try:
                self.idp.admin_set_user_password(UserPoolId=self.pool, Username=email, Password=password, Permanent=True)
            except self.idp.exceptions.InvalidPasswordException:
                self.idp.admin_delete_user(UserPoolId=self.pool, Username=email)   # don't leave a half-made account behind
                raise WeakPassword(PASSWORD_RULE) from None
            return self._attr(u["User"]["Attributes"], "sub")
        try:
            return await asyncio.to_thread(run)
        except DirectoryError:
            raise
        except Exception as e:
            raise DirectoryError("Could not create the account right now. Try again.") from e

    async def email_of(self, user_id: str) -> str:
        """The pool signs in by email, so each account's username is its sub and AdminGetUser accepts it."""
        def run():
            return self._attr(self.idp.admin_get_user(UserPoolId=self.pool, Username=user_id)["UserAttributes"], "email")
        try:
            return await asyncio.to_thread(run)
        except Exception:
            return ""


class MemoryDirectory:
    """Tests and local runs. The user id is the email's local part. Doubles as the CMS sign-in for local runs (`login`
    issues a short-lived HS256 token, `verify` checks it); seed an admin with CMS_ADMIN_EMAIL / CMS_ADMIN_PASSWORD."""
    ISSUER = "foodpath-cms-local"

    def __init__(self, existing: dict[str, str] | None = None, admins: set[str] | None = None, secret: str | None = None):
        self.accounts: dict[str, str] = dict(existing or {})     # email -> user id
        self.passwords: dict[str, bytes] = {}                    # email -> salted hash
        self.admins = set(admins or ())                          # user ids
        self.created: list[str] = []
        self.secret = secret or secrets.token_hex(32)

    @classmethod
    def from_env(cls, env) -> "MemoryDirectory":
        d = cls(secret=env.get("LOCAL_AUTH_SECRET"))
        email, pw = env.get("CMS_ADMIN_EMAIL", "").lower(), env.get("CMS_ADMIN_PASSWORD", "")
        if email and pw:
            d._set(email, pw)
            d.admins.add(d.accounts[email])
        return d

    def _hash(self, email: str, pw: str) -> bytes:
        return hashlib.pbkdf2_hmac("sha256", pw.encode(), (self.secret + email).encode(), 50_000)

    def _set(self, email: str, pw: str) -> str:
        self.accounts[email] = email.split("@")[0]
        self.passwords[email] = self._hash(email, pw)
        return self.accounts[email]

    async def find(self, email: str) -> str | None:
        return self.accounts.get(email)

    async def create(self, email: str, password: str) -> str:
        if email in self.accounts:
            raise AccountExists("That email already has a pantry account.")
        if not strong_enough(password):
            raise WeakPassword(PASSWORD_RULE)
        self.created.append(email)
        return self._set(email, password)

    async def email_of(self, user_id: str) -> str:
        return next((e for e, u in self.accounts.items() if u == user_id), "")

    # ----- local sign-in -----
    def login(self, email: str, password: str) -> str:
        from foodpath.adapters.auth_cognito import InvalidToken
        email = email.strip().lower()
        stored = self.passwords.get(email)
        ok = hmac.compare_digest(stored or b"\0" * 32, self._hash(email, password))
        if not (stored and ok):
            raise InvalidToken("wrong email or password")
        now = int(time.time())
        return jwt.encode({"sub": self.accounts[email], "iss": self.ISSUER, "iat": now, "exp": now + 12 * 3600}, self.secret, algorithm="HS256")

    def verify(self, token: str):
        from foodpath.adapters.auth_cognito import InvalidToken, User
        try:
            claims = jwt.decode(token, self.secret, algorithms=["HS256"], issuer=self.ISSUER, options={"require": ["exp", "sub"]})
        except jwt.PyJWTError as e:
            raise InvalidToken(str(e)) from e
        if claims["sub"] not in self.accounts.values():
            raise InvalidToken("unknown user")
        return User(user_id=claims["sub"], role="admin" if claims["sub"] in self.admins else "user")
