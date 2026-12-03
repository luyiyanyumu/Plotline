"""Official account balance is scoped to the session's selected connection."""

import asyncio

import httpx

from code_agent import settings
from code_agent.api.security import create_token
from code_agent.providers.deepseek import DeepSeekProvider
from code_agent.providers.deepseek_balance import DeepSeekBalance
from test_session_model_selection import api_client, choose, profile, session


def test_session_balance_uses_selected_account_and_rejects_foreign_or_removed_routes(api_client, monkeypatch):
    queries = []

    async def query(self, api_key, proxy_mode):
        queries.append((api_key, proxy_mode))
        return {"is_available": True, "balance_infos": [{"currency": "CNY", "total_balance": "10.25"}]}

    monkeypatch.setattr(DeepSeekBalance, "_query", query)
    official = profile(name="Official DeepSeek", provider="deepseek", base_url="https://api.deepseek.com/v1", api_key="fixture-ds-key")
    gateway = profile(name="Third-party DeepSeek", provider="deepseek", base_url="https://gateway.invalid/v1", api_key="fixture-gateway-key")
    sid = session(api_client)
    url = f"/api/v1/sessions/{sid}/model-balance"

    assert api_client.get(url).json() == {"status": "unsupported"}
    choose(api_client, sid, gateway["id"], "alpha")
    assert api_client.get(url).json() == {"status": "unsupported"}
    choose(api_client, sid, official["id"], "alpha")
    response = api_client.get(url)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json()["status"] == "ok"
    assert response.json()["balances"] == [{"currency": "CNY", "total_balance": "10.25"}]
    assert "fixture-ds-key" not in response.text
    assert api_client.get(url).json() == response.json()
    assert api_client.get(url, params={"refresh": "true"}).json() == response.json()

    other = api_client.app.state.users.create("other-balance-user", "fixture-password")
    repository = api_client.app.state.sessions_repo
    foreign = repository.create(user_id=other["id"])
    repository.set_model_selection(foreign["id"], repository.get(sid)["model_selection"])
    assert api_client.get(f"/api/v1/sessions/{foreign['id']}/model-balance").status_code == 404

    api_client.app.state.auth_enabled = True
    viewer_auth = {"Authorization": f"Bearer {create_token(other['id'], other['username'], other['role'])}"}
    assert api_client.get(f"/api/v1/sessions/{foreign['id']}/model-balance", headers=viewer_auth, params={"refresh": "true"}).json() == {"status": "unsupported"}
    assert api_client.get(url, headers=viewer_auth).status_code == 404
    api_client.app.state.auth_enabled = False

    settings.delete_profile(official["id"])
    assert api_client.get(url).json() == {"status": "unsupported"}
    assert queries == [("fixture-ds-key", "system")]


def test_parallel_lookups_share_one_official_request_and_preserve_currency_precision():
    async def scenario():
        entered, release = asyncio.Event(), asyncio.Event()
        requests = []
        clock = [10.0]

        async def handle(request):
            requests.append(request)
            entered.set()
            await release.wait()
            return httpx.Response(200, json={"is_available": False, "balance_infos": [
                {"currency": "USD", "total_balance": "0.000001"},
                {"currency": "CNY", "total_balance": "0.00"},
            ]})

        balance = DeepSeekBalance(transport=httpx.MockTransport(handle), clock=lambda: clock[0])
        first = DeepSeekProvider(api_key="same-fixture-key", base_url="https://api.deepseek.com", model="deepseek-flash")
        second = DeepSeekProvider(api_key="same-fixture-key", base_url="https://api.deepseek.com/v1", model="deepseek-v4-pro")
        a = asyncio.create_task(balance.get(first))
        b = asyncio.create_task(balance.get(second, refresh=True))
        await asyncio.wait_for(entered.wait(), 1)
        release.set()
        primary, secondary = await asyncio.gather(a, b)
        assert primary == secondary
        assert primary["status"] == "ok" and not primary["is_available"]
        assert primary["balances"] == [{"currency": "USD", "total_balance": "0.000001"}, {"currency": "CNY", "total_balance": "0.00"}]
        assert len(requests) == 1
        assert requests[0].method == "GET"
        assert str(requests[0].url) == "https://api.deepseek.com/user/balance"
        assert requests[0].headers["Authorization"] == "Bearer same-fixture-key"

        clock[0] += 2
        await balance.get(second, refresh=True)
        assert len(requests) == 1
        clock[0] += 1
        await balance.get(first)
        assert len(requests) == 1
        await balance.get(second, refresh=True)
        assert len(requests) == 2
        clock[0] += 30
        await balance.get(first)
        assert len(requests) == 3

    asyncio.run(scenario())


def test_official_error_does_not_expose_response_and_redirect_is_not_followed():
    async def scenario():
        requested = []

        def handle(request):
            requested.append(request.url.host)
            return httpx.Response(302, headers={"location": "https://gateway.invalid/balance"}, text="upstream-sensitive-data")

        balance = DeepSeekBalance(transport=httpx.MockTransport(handle))
        provider = DeepSeekProvider(api_key="fixture-key", base_url="https://api.deepseek.com")
        assert await balance.get(provider) == {"status": "unavailable"}
        assert await balance.get(provider) == {"status": "unavailable"}
        assert requested == ["api.deepseek.com"]

    asyncio.run(scenario())
