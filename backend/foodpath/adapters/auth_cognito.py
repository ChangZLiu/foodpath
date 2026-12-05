"""Token verification (design 5.3). No token = guest; an invalid token = 401 (raised by the API layer).

* CognitoVerifier (deployed): Cognito access tokens — signature against the cached JWKS, `iss`, `client_id`,
  `token_use == "access"`, `exp`. Admins are members of the Cognito group named by ADMIN_GROUP (default "admin").
* LocalAuth (AUTH=local): username/password login for local runs, issuing short-lived HS256 tokens. Users come from
  ADMIN_USERNAME/ADMIN_PASSWORD (role admin) and LOCAL_USERS="name:password,..." (role user).
* DevVerifier (tests): the bearer token *is* the user id."""
from __future__ import annotations

import hmac
import secrets
import time
from dataclasses import dataclass

import jwt


class InvalidToken(Exception):
    pass


@dataclass(frozen=True)
class User:
    user_id: str          # Cognito `sub` (deployed) or the local username: the stable user id in every store
    role: str = "user"    # "user" | "admin"

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


class CognitoVerifier:
    def __init__(self, region: str, user_pool_id: str, client_id: str, admin_group: str = "admin", jwks_client=None):
        self.issuer = f"https://cognito-idp.{region}.amazonaws.com/{user_pool_id}"
        self.client_id, self.admin_group = client_id, admin_group
        self.jwks = jwks_client or jwt.PyJWKClient(f"{self.issuer}/.well-known/jwks.json", cache_keys=True, lifespan=3600)

    @classmethod
    def from_env(cls, env) -> "CognitoVerifier":
        return cls(env["AWS_REGION"], env["COGNITO_USER_POOL_ID"], env["COGNITO_CLIENT_ID"], env.get("ADMIN_GROUP", "admin"))

    def verify(self, token: str) -> User:
        try:
            key = self.jwks.get_signing_key_from_jwt(token).key
            claims = jwt.decode(token, key, algorithms=["RS256"], issuer=self.issuer,
                                options={"require": ["exp", "iss", "sub", "token_use", "client_id"]})
        except jwt.PyJWTError as e:
            raise InvalidToken(str(e)) from e
        if claims.get("token_use") != "access" or claims.get("client_id") != self.client_id:
            raise InvalidToken("wrong token_use or client_id")
        return User(user_id=claims["sub"], role="admin" if self.admin_group in claims.get("cognito:groups", []) else "user")


class LocalAuth:
    """Local runs only. Passwords live in the environment, are compared in constant time, and never leave the process."""
    ISSUER = "foodpath-local"

    def __init__(self, users: dict[str, tuple[str, str]], secret: str | None = None, ttl_s: int = 12 * 3600):
        self.users = users                          # username -> (password, role)
        self.secret = secret or secrets.token_hex(32)
        self.ttl_s = ttl_s

    @classmethod
    def from_env(cls, env) -> "LocalAuth":
        users = {}
        for pair in filter(None, (p.strip() for p in env.get("LOCAL_USERS", "").split(","))):
            name, _, pw = pair.partition(":")
            if name and pw:
                users[name] = (pw, "user")
        admin_pw = env.get("ADMIN_PASSWORD")
        if not admin_pw:
            raise RuntimeError("AUTH=local needs ADMIN_PASSWORD (and optionally ADMIN_USERNAME, default 'admin')")
        users[env.get("ADMIN_USERNAME", "admin")] = (admin_pw, "admin")
        return cls(users, env.get("LOCAL_AUTH_SECRET"), int(env.get("LOCAL_TOKEN_TTL_S", 12 * 3600)))

    def login(self, username: str, password: str) -> tuple[str, User]:
        stored = self.users.get(username)
        # compare against a dummy when the user is unknown, so timing does not reveal which usernames exist
        ok = hmac.compare_digest((stored[0] if stored else secrets.token_hex(8)).encode(), password.encode())
        if not (stored and ok):
            raise InvalidToken("wrong username or password")
        user = User(user_id=username, role=stored[1])
        now = int(time.time())
        token = jwt.encode({"sub": user.user_id, "role": user.role, "iss": self.ISSUER, "iat": now, "exp": now + self.ttl_s},
                           self.secret, algorithm="HS256")
        return token, user

    def verify(self, token: str) -> User:
        try:
            claims = jwt.decode(token, self.secret, algorithms=["HS256"], issuer=self.ISSUER, options={"require": ["exp", "sub", "role"]})
        except jwt.PyJWTError as e:
            raise InvalidToken(str(e)) from e
        if claims["sub"] not in self.users:
            raise InvalidToken("unknown user")
        return User(user_id=claims["sub"], role=self.users[claims["sub"]][1])


class DevVerifier:
    """Tests only (AUTH=dev): the bearer token *is* the user id; ids listed in `admins` get the admin role."""

    def __init__(self, admins: frozenset[str] = frozenset()):
        self.admins = admins

    def verify(self, token: str) -> User:
        if not token or len(token) > 128:
            raise InvalidToken("bad dev token")
        return User(user_id=token, role="admin" if token in self.admins else "user")
