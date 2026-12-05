"""CMS adapters: DynamoDB store and S3 photos/export against moto, the Claude extractor against a stub client, the
export reader."""
from __future__ import annotations

import datetime as dt
import json
from types import SimpleNamespace

import boto3
import pytest
from moto import mock_aws

from foodpath.cms import categories as C
from foodpath.cms.export import S3Export, load_current, snapshot
from foodpath.cms.extract import ClaudeExtractor, ExtractionError, schema
from foodpath.cms.models import InventoryItem, InventoryList, Invite, Pantry, StaffMember
from foodpath.cms.photos import S3Photos
from foodpath.cms.store import DynamoCmsStore, MemoryCmsStore


@pytest.fixture
def aws(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    for k in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(k, "testing")
    with mock_aws():
        ddb = boto3.resource("dynamodb", region_name="us-east-1")
        ddb.create_table(TableName="inv", KeySchema=[{"AttributeName": "PK", "KeyType": "HASH"}, {"AttributeName": "SK", "KeyType": "RANGE"}],
                         AttributeDefinitions=[{"AttributeName": "PK", "AttributeType": "S"}, {"AttributeName": "SK", "AttributeType": "S"}],
                         BillingMode="PAY_PER_REQUEST")
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="bkt")
        yield ddb


def item(name, cat="pasta"):
    return InventoryItem(name=name, category=cat)


@pytest.mark.parametrize("kind", ["memory", "dynamo"])
async def test_store_contract(kind, aws):
    s = MemoryCmsStore() if kind == "memory" else DynamoCmsStore("inv", resource=aws)
    await s.put_pantry(Pantry(pantry_id="p_b", name="Beta"))
    await s.put_pantry(Pantry(pantry_id="p_a", name="alpha"))
    assert [p.name for p in await s.list_pantries()] == ["alpha", "Beta"]
    await s.add_staff("p_a", StaffMember(user_id="u1", email="u1@x.org"))
    await s.add_staff("p_b", StaffMember(user_id="u1", email="u1@x.org"))
    assert await s.pantries_of("u1") == ["p_a", "p_b"]
    for d in ("2026-11-12", "2026-11-14", "2026-11-13"):
        await s.put_list(InventoryList(pantry_id="p_a", date=d, items=[item(f"Pasta {d}")]))
    await s.put_list(InventoryList(pantry_id="p_a", date="2026-11-14", items=[item("Penne"), item("Rice", "rice_grains")]))
    assert [x.date for x in await s.recent_lists("p_a", 2)] == ["2026-11-14", "2026-11-13"]
    assert [i.name for i in (await s.get_list("p_a", "2026-11-14")).items] == ["Penne", "Rice"]
    assert await s.get_list("p_a", "2026-01-01") is None
    await s.remove_staff("p_b", "u1")
    assert await s.pantries_of("u1") == ["p_a"]
    await s.add_staff("p_a", StaffMember(user_id="u2", email="u2@x.org", role="owner"))
    assert (await s.get_staff("p_a", "u2")).role == "owner" and await s.get_staff("p_b", "u2") is None
    for n in ("1", "2", "3"):
        await s.put_invite(Invite(invite_id=f"inv_{n}", token_hash=f"h{n}", pantry_id="p_a", role="owner", created_at=n))
    assert [i.invite_id for i in await s.list_invites("p_a")] == ["inv_1", "inv_2", "inv_3"]
    assert (await s.find_invite("h1")).pantry_id == "p_a" and await s.find_invite("nope") is None
    assert (await s.claim_invite("h1")).invite_id == "inv_1" and await s.claim_invite("h1") is None
    await s.delete_invite("p_a", "inv_2")
    assert [i.invite_id for i in await s.list_invites("p_a")] == ["inv_3"] and await s.find_invite("h2") is None
    await s.delete_pantry("p_a")
    assert await s.pantries_of("u1") == [] and await s.recent_lists("p_a") == [] and [p.pantry_id for p in await s.list_pantries()] == ["p_b"]
    assert await s.find_invite("h3") is None and await s.pantries_of("u2") == []


async def test_s3_export_and_reader(aws, tmp_path):
    s = MemoryCmsStore()
    await s.put_pantry(Pantry(pantry_id="p_a", name="A", site_id="site-1"))
    await s.put_pantry(Pantry(pantry_id="p_b", name="B", site_id="site-2"))
    await s.put_pantry(Pantry(pantry_id="p_c", name="C"))                       # not linked: exported, not loaded
    await s.put_list(InventoryList(pantry_id="p_a", date="2026-11-14", items=[item("Penne")]))
    await s.put_list(InventoryList(pantry_id="p_b", date="2026-11-01", items=[item("Old rice", "rice_grains")]))
    await s.put_list(InventoryList(pantry_id="p_c", date="2026-11-14", items=[item("Penne")]))
    doc = await S3Export("bkt", client=boto3.client("s3", region_name="us-east-1")).publish(s)
    assert len(doc["pantries"]) == 3 and doc["categories_version"] == C.version()
    got = load_current("s3://bkt/inventory/current.json", max_age_days=2, today=dt.date(2026, 11, 15))
    assert list(got) == ["site-1"] and got["site-1"]["categories"] == ["pasta"]
    path = tmp_path / "current.json"
    path.write_text(json.dumps(await snapshot(s)))
    assert sorted(load_current(str(path), max_age_days=None)) == ["site-1", "site-2"]


async def test_s3_photos_presigned_post_and_read(aws):
    photos = S3Photos("bkt", client=boto3.client("s3", region_name="us-east-1"))
    form = photos.upload_form("p_a", "ph_0123456789abcdef.jpg", "image/jpeg")
    assert form["fields"]["key"] == "photos/p_a/ph_0123456789abcdef.jpg" and form["fields"]["Content-Type"] == "image/jpeg"
    assert "policy" in {k.lower() for k in form["fields"]}
    boto3.client("s3", region_name="us-east-1").put_object(Bucket="bkt", Key="photos/p_a/ph_0123456789abcdef.jpg", Body=b"img",
                                                          ContentType="image/jpeg")
    assert await photos.read("p_a", "ph_0123456789abcdef.jpg") == (b"img", "image/jpeg")
    assert await photos.read("p_b", "ph_0123456789abcdef.jpg") is None


class StubMessages:
    def __init__(self, reply):
        self.reply, self.kwargs = reply, None

    def create(self, **kw):
        self.kwargs = kw
        return self.reply


def stub(text="", stop="end_turn"):
    msgs = StubMessages(SimpleNamespace(stop_reason=stop, model="anthropic.claude-opus-5-5",
                                        content=[SimpleNamespace(type="text", text=text)]))
    return msgs, SimpleNamespace(beta=SimpleNamespace(messages=msgs))


async def test_claude_extractor_request_and_cleanup():
    reply = {"items": [{"name": " Black  beans ", "category": "canned_beans", "quantity": "24", "notes": "", "confidence": "high"},
                       {"name": "black beans", "category": "canned_beans", "quantity": "", "notes": "", "confidence": "low"},
                       {"name": "Caviar", "category": "luxury", "quantity": "", "notes": "", "confidence": "sure"}],
             "photo_note": "Bottom shelf is blurry."}
    msgs, client = stub(json.dumps(reply))
    ex = ClaudeExtractor("us-east-1", client=client)
    out = await ex.extract(b"\xff\xd8", "image/jpeg", hint="Tuesday delivery")
    assert [(i["name"], i["category"], i["confidence"]) for i in out["items"]] == [("Black beans", "canned_beans", "high"),
                                                                                  ("Caviar", "other", "low")]
    kw = msgs.kwargs
    assert kw["model"] == "anthropic.claude-opus-5-5" and kw["output_config"]["format"]["schema"] == schema()
    assert "temperature" not in kw and "thinking" not in kw
    content = kw["messages"][0]["content"]
    assert content[0]["type"] == "image" and content[0]["source"]["type"] == "base64" and "Tuesday delivery" in content[1]["text"]
    assert set(schema()["properties"]["items"]["items"]["properties"]["category"]["enum"]) == C.category_ids()


@pytest.mark.parametrize("stop,text,msg", [("refusal", "", "could not process"), ("max_tokens", "{", "too many items"),
                                           ("end_turn", "not json", "unreadable")])
async def test_claude_extractor_failures(stop, text, msg):
    _, client = stub(text, stop)
    with pytest.raises(ExtractionError, match=msg):
        await ClaudeExtractor("us-east-1", client=client).extract(b"x", "image/png")


def test_real_client_builds_with_fallback_middleware():
    ex = ClaudeExtractor("us-east-1")          # no network: constructing the client only
    assert ex.model == "anthropic.claude-opus-5-5"


async def test_cognito_directory_creates_confirmed_accounts(aws):
    from foodpath.cms.directory import AccountExists, CognitoDirectory, WeakPassword
    idp = boto3.client("cognito-idp", region_name="us-east-1")
    pool = idp.create_user_pool(PoolName="cms", UsernameAttributes=["email"],
                                Policies={"PasswordPolicy": {"MinimumLength": 10, "RequireUppercase": True,
                                                             "RequireLowercase": True, "RequireNumbers": True}})["UserPool"]["Id"]
    d = CognitoDirectory(pool, client=idp)
    assert await d.find("carol@example.org") is None
    uid = await d.create("carol@example.org", "Pantry-pass1")
    assert await d.find("carol@example.org") == uid and await d.email_of(uid) == "carol@example.org"
    u = idp.admin_get_user(UserPoolId=pool, Username="carol@example.org")
    assert u["UserStatus"] == "CONFIRMED" and {"Name": "email_verified", "Value": "true"} in u["UserAttributes"]
    with pytest.raises(AccountExists):
        await d.create("carol@example.org", "Pantry-pass1")
    with pytest.raises(WeakPassword):
        await d.create("dan@example.org", "weak")
    assert await d.find("dan@example.org") is None          # the half-made account was removed
    assert await d.email_of("nobody") == ""
