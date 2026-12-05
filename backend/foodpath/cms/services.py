"""Builds the CMS adapters from the environment.

    CMS=off      (default) no /api/cms routes
    CMS=memory   in-process store, photos, fake extractor and export (tests, local runs)
    CMS=aws      DynamoCmsStore (INVENTORY_TABLE), S3Photos (PHOTO_BUCKET), the photo reader (CMS_EXTRACTOR: the shared
                 OpenRouter vision model when VISION=openrouter, else ClaudeExtractor on Bedrock; CMS_MODEL_ID,
                 CMS_FALLBACK_MODEL_ID, CMS_EFFORT), S3Export (EXPORT_BUCKET), and the CMS's own Cognito pool
                 (CMS_COGNITO_USER_POOL_ID, CMS_COGNITO_CLIENT_ID): accounts and sign-in, separate from FoodPath's

In memory mode the directory also signs people in (POST /api/cms/auth/login); CMS_ADMIN_EMAIL / CMS_ADMIN_PASSWORD
seed a local administrator.

Also: CMS_TZ (default America/Indiana/Indianapolis) is the zone in which "today" is decided, and CMS_EXTRACT_PER_DAY
(default 60) caps photo extractions per pantry per day."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class CmsServices:
    store: object
    photos: object
    extractor: object
    export: object
    directory: object
    auth: object = None          # .verify(token) -> User; CMS accounts only, never FoodPath's (memory mode: the directory)
    tz: str = "America/Indiana/Indianapolis"
    extract_per_day: int = 60


def memory(**over) -> CmsServices:
    from .directory import MemoryDirectory
    from .export import MemoryExport
    from .extract import FakeExtractor
    from .photos import MemoryPhotos
    from .store import MemoryCmsStore
    env = over.pop("env", {})
    directory = over.pop("directory", None) or MemoryDirectory.from_env(env)
    return CmsServices(**{"store": MemoryCmsStore(), "photos": MemoryPhotos(), "extractor": FakeExtractor(),
                          "export": MemoryExport(), "directory": directory, "auth": directory, **over})


def extractor_for(env, vision, default):
    """CMS_EXTRACTOR=openrouter | bedrock | fake; by default the shared vision model when there is one (VISION=openrouter),
    else `default` (Bedrock on AWS, the fake one in memory)."""
    choice = env.get("CMS_EXTRACTOR") or ("openrouter" if vision is not None else default)
    if choice == "openrouter":
        if vision is None:
            raise RuntimeError("CMS_EXTRACTOR=openrouter needs VISION=openrouter")
        from .extract import OpenRouterExtractor
        return OpenRouterExtractor(vision)
    if choice == "bedrock":
        return ClaudeExtractor.from_env(env)
    if choice == "fake":
        from .extract import FakeExtractor
        return FakeExtractor()
    raise RuntimeError(f"CMS_EXTRACTOR={choice!r} is not supported (openrouter | bedrock | fake)")


def from_env(env, vision=None) -> CmsServices | None:
    mode = env.get("CMS", "off")
    tz = env.get("CMS_TZ", "America/Indiana/Indianapolis")
    per_day = int(env.get("CMS_EXTRACT_PER_DAY", 60))
    if mode == "off":
        return None
    if mode == "memory":
        return memory(tz=tz, extract_per_day=per_day, env=env, extractor=extractor_for(env, vision, "fake"))
    if mode == "aws":
        from foodpath.adapters.auth_cognito import CognitoVerifier

        from .directory import CognitoDirectory
        from .export import S3Export
        from .extract import ClaudeExtractor
        from .photos import S3Photos
        from .store import DynamoCmsStore
        return CmsServices(store=DynamoCmsStore.from_env(env), photos=S3Photos.from_env(env), extractor=extractor_for(env, vision, "bedrock"),
                           export=S3Export.from_env(env), directory=CognitoDirectory.from_env(env),
                           auth=CognitoVerifier(env["AWS_REGION"], env["CMS_COGNITO_USER_POOL_ID"], env["CMS_COGNITO_CLIENT_ID"]),
                           tz=tz, extract_per_day=per_day)
    raise RuntimeError(f"CMS={mode!r} is not supported (off | memory | aws)")
