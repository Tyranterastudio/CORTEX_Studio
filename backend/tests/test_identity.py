import asyncio

import pytest
from pydantic import ValidationError

from tests.conftest import PASSWORD, SignUp
from tyrantera.core.config import Settings


async def test_register_signs_in_with_a_hardened_cookie(client):
    response = await client.post(
        "/v1/auth/register",
        json={"email": "Ada@Example.com", "name": "Ada", "password": PASSWORD},
    )
    cookie = response.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie
    me = (await client.get("/v1/me")).json()
    assert me["email"] == "ada@example.com"
    assert me["workspaces"][0]["role"] == "owner"


async def test_duplicate_email_is_refused(client, sign_up: SignUp):
    await sign_up("ada")
    response = await client.post(
        "/v1/auth/register",
        json={"email": "ADA@example.com", "name": "Other", "password": PASSWORD},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "email_taken"


async def test_logout_revokes_the_session_server_side(sign_up: SignUp, client):
    ada = await sign_up()
    token = ada.http.cookies["tyr_session"]
    assert (await ada.http.post("/v1/auth/logout")).status_code == 204
    client.cookies.set("tyr_session", token)
    assert (await client.get("/v1/me")).status_code == 401


async def test_login_locks_after_repeated_failures(client, sign_up: SignUp):
    await sign_up("ada")
    body = {"email": "ada@example.com", "password": "wrong password"}
    for _ in range(3):
        assert (await client.post("/v1/auth/login", json=body)).status_code == 401
    good = {**body, "password": PASSWORD}
    assert (await client.post("/v1/auth/login", json=good)).status_code == 429


async def test_validation_errors_never_echo_the_password(client):
    response = await client.post(
        "/v1/auth/register", json={"email": "nope", "name": "A", "password": "hunter2"}
    )
    assert response.status_code == 422
    assert "hunter2" not in response.text


async def test_cross_site_writes_are_refused(client):
    response = await client.post(
        "/v1/auth/login",
        json={"email": "a@example.com", "password": "x"},
        headers={"Origin": "https://evil.example"},
    )
    assert response.json()["error"]["code"] == "origin_not_allowed"


async def test_oversized_chunked_body_is_refused(client):
    async def chunks():
        for _ in range(20):
            yield b"x" * 100_000

    response = await client.post("/v1/auth/login", content=chunks())
    assert response.status_code == 413


async def _add(owner, name: str, role: str):
    return await owner.http.post(
        f"{owner.ws}/members", json={"email": f"{name}@example.com", "role": role}
    )


async def test_admin_cannot_touch_owners(sign_up: SignUp):
    ada, bob, _ = await sign_up("ada"), await sign_up("bob"), await sign_up("cy")
    assert (await _add(ada, "bob", "admin")).status_code == 201
    bob.ws = ada.ws
    assert (await _add(bob, "cy", "owner")).status_code == 403
    assert (await _add(bob, "cy", "developer")).status_code == 201
    member = f"{ada.ws}/members/{ada.me['id']}"
    assert (await bob.http.patch(member, json={"role": "viewer"})).status_code == 403
    assert (await bob.http.delete(member)).status_code == 403


async def test_last_owner_stays_even_when_owners_leave_together(sign_up: SignUp):
    ada, bob = await sign_up("ada"), await sign_up("bob")
    alone = await ada.http.delete(f"{ada.ws}/members/{ada.me['id']}")
    assert alone.json()["error"]["code"] == "last_owner"
    await _add(ada, "bob", "owner")
    results = await asyncio.gather(
        ada.http.delete(f"{ada.ws}/members/{ada.me['id']}"),
        bob.http.delete(f"{ada.ws}/members/{bob.me['id']}"),
    )
    assert sorted(r.status_code for r in results) == [204, 409]


async def test_removed_member_loses_access(sign_up: SignUp):
    ada, bob = await sign_up("ada"), await sign_up("bob")
    await _add(ada, "bob", "developer")
    assert (await bob.http.get(f"{ada.ws}/harnesses")).status_code == 200
    await ada.http.delete(f"{ada.ws}/members/{bob.me['id']}")
    assert (await bob.http.get(f"{ada.ws}/harnesses")).status_code == 404


def test_production_requires_secure_cookies():
    with pytest.raises(ValidationError, match="COOKIE_SECURE"):
        Settings(_env_file=None, environment="production", cookie_secure=False)
