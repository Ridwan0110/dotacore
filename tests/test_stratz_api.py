from __future__ import annotations

from unittest.mock import MagicMock, patch
import pytest
import requests

from dotacore.backend.api import (
    DotaAPIProvider,
    OpenDotaClient,
    StratzClient,
    create_api_provider,
    list_providers,
)
from dotacore.backend.credentials import CredentialManager, EncryptedFileVault
from dotacore.backend.exceptions import (
    AuthenticationError,
    MatchNotFoundError,
    NetworkError,
    ParseTimeoutError,
    ProfileNotFoundError,
    RateLimitExceededError,
    ReplayNotAvailableError,
)
from dotacore.backend.models import MatchDetails
from dotacore.backend.service import DotaCoreService
from dotacore.backend.settings import AppConfigManager


class _FakeKeyring:
    def __init__(self, data=None):
        self.data = dict(data or {})

    def is_available(self):
        return (True, None)

    def get(self, key: str):
        return self.data.get(key)

    def set(self, key: str, value: str):
        self.data[key] = value

    def delete(self, key: str):
        return self.data.pop(key, None) is not None


def _sample_stratz_match(match_id: int = 9070284784, *, replay_salt=123456, cluster=271):
    return {
        "id": match_id,
        "startDateTime": 1793468991,
        "durationSeconds": 2519,
        "didRadiantWin": False,
        "radiantKills": [1, 2, 3],  # sum = 6
        "direKills": [4, 5],        # sum = 9
        "gameMode": "ALL_PICK_RANKED",
        "lobbyType": "RANKED",
        "clusterId": cluster,
        "replaySalt": replay_salt,
        "gameVersionId": 190,
        "parsedDateTime": 1793469999,
        "didRequestDownload": True,
        "players": [
            {
                "steamAccountId": 1001,
                "steamAccount": {"name": "Alice"},
                "playerSlot": 0,
                "isRadiant": True,
                "heroId": 1,
                "level": 20,
                "kills": 5,
                "deaths": 3,
                "assists": 7,
                "numLastHits": 200,
                "numDenies": 12,
                "networth": 18000,
                "goldPerMinute": 550,
                "experiencePerMinute": 640,
                "item0Id": 1,
                "item1Id": 0,
                "item2Id": 0,
                "item3Id": 0,
                "item4Id": 0,
                "item5Id": 0,
                "neutral0Id": 2,
                "leaverStatus": "NONE",
                "partyId": 1,
            },
            {
                "steamAccountId": 1002,
                "steamAccount": {"name": "Bob"},
                "playerSlot": 1,
                "isRadiant": True,
                "heroId": 2,
                "level": 18,
                "kills": 0,
                "deaths": 6,
                "assists": 10,
                "numLastHits": 50,
                "numDenies": 2,
                "networth": 9000,
                "goldPerMinute": 300,
                "experiencePerMinute": 400,
                "item0Id": 0,
                "item1Id": 0,
                "item2Id": 0,
                "item3Id": 0,
                "item4Id": 0,
                "item5Id": 0,
                "neutral0Id": 0,
                "leaverStatus": "ABANDONED",
                "partyId": 1,
            },
        ],
    }


def _mock_json_response(status_code: int, payload, headers=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.ok = 200 <= status_code < 300
    resp.json.return_value = payload
    resp.headers = headers or {}
    return resp


def test_provider_factory_and_abc_contract(tmp_path):
    assert list_providers() == ["opendota", "stratz"]
    assert issubclass(OpenDotaClient, DotaAPIProvider)
    assert issubclass(StratzClient, DotaAPIProvider)

    creds = CredentialManager(
        keyring_backend=_FakeKeyring({"stratz_api_key": "st-key", "opendota_api_key": "od-key"}),
        vault=EncryptedFileVault(tmp_path / "v.enc.json"),
        env={},
    )
    od = create_api_provider("opendota", credentials=creds)
    st = create_api_provider("stratz", credentials=creds)
    assert isinstance(od, OpenDotaClient) and od.api_key == "od-key"
    assert isinstance(st, StratzClient) and st.api_key == "st-key"

    with pytest.raises(ValueError, match="Unsupported API provider"):
        create_api_provider("dotabuff", credentials=creds)


def test_stratz_missing_key_raises_auth_error_with_tip():
    client = StratzClient(api_key=None)
    with pytest.raises(AuthenticationError) as exc_info:
        client.fetch_match(12345)
    assert exc_info.value.hint is not None
    assert "stratz_api_key" in exc_info.value.hint
    assert "opendota" in exc_info.value.hint


def test_stratz_http_and_graphql_errors_never_fallback():
    client = StratzClient(api_key="bad-token")

    with patch.object(client.session, "post", return_value=_mock_json_response(401, {})):
        with pytest.raises(AuthenticationError) as exc_info:
            client.fetch_match(123)
        assert "stratz_api_key" in (exc_info.value.hint or "")

    with patch.object(
        client.session,
        "post",
        return_value=_mock_json_response(429, {}, headers={"ratelimit-reset": "5"}),
    ):
        with pytest.raises(RateLimitExceededError) as exc_info:
            client.fetch_match(123)
        assert "5s" in str(exc_info.value)
        assert "config set api.provider opendota" in (exc_info.value.hint or "")

    with patch.object(
        client.session,
        "post",
        return_value=_mock_json_response(200, {"errors": [{"message": "Invalid token"}]}),
    ):
        with pytest.raises(AuthenticationError):
            client.fetch_match(123)

    with patch.object(
        client.session,
        "post",
        side_effect=requests.ConnectionError("offline"),
    ):
        with pytest.raises(NetworkError) as exc_info:
            client.fetch_match(123)
        assert "opendota" in (exc_info.value.hint or "")


def test_stratz_fetch_match_and_player_matches_mapping():
    client = StratzClient(api_key="tok")
    # Pre-seed constants to avoid extra HTTP call
    client._heroes_cache = {1: "Anti-Mage", 2: "Axe"}
    client._items_cache = {1: "Blink Dagger", 2: "Iron Talon"}
    client._game_versions_cache = {190: "7.41f"}
    client._constants_loaded = True

    with patch.object(
        client.session,
        "post",
        return_value=_mock_json_response(200, {"data": {"match": _sample_stratz_match()}}),
    ):
        match = client.fetch_match(9070284784)

    assert match.duration_seconds == 2519
    assert match.radiant_win is False
    assert match.radiant_score == 6  # sum(radiantKills)
    assert match.dire_score == 9     # sum(direKills)
    assert match.game_mode_id == 22
    assert match.lobby_type_id == 7
    assert match.patch_name == "7.41f"
    assert match.players[0].hero_name == "Anti-Mage"
    assert match.players[0].items == ["Blink Dagger"]
    assert match.players[0].neutral_item == "Iron Talon"

    # Second call uses cache
    with patch.object(client.session, "post") as mock_post:
        assert client.fetch_match(9070284784) is match
        mock_post.assert_not_called()

    # Player matches single-query mapping + party_size + leaver_status
    with patch.object(
        client.session,
        "post",
        return_value=_mock_json_response(
            200,
            {"data": {"player": {"steamAccountId": 1002, "matches": [_sample_stratz_match(99999)]}}},
        ),
    ):
        summaries = client.fetch_player_matches(1002, limit=5, offset=0)

    assert len(summaries) == 1
    s = summaries[0]
    assert s.match_id == 99999
    assert s.radiant_score == 6
    assert s.dire_score == 9
    assert s.party_size == 2
    assert s.leaver_status == 3  # ABANDONED

    # Missing match / profile
    with patch.object(client.session, "post", return_value=_mock_json_response(200, {"data": {"match": None}})):
        with pytest.raises(MatchNotFoundError):
            client.fetch_match(111)
    with patch.object(client.session, "post", return_value=_mock_json_response(200, {"data": {"player": None}})):
        with pytest.raises(ProfileNotFoundError):
            client.fetch_player_matches(222)


def test_stratz_replay_fallback_to_opendota_anonymous_then_key():
    messages: list[str] = []
    match_no_salt = MatchDetails(match_id=9070284784, duration_seconds=2500, cluster=271, replay_salt=None)

    # Case 1: Stratz has both cluster and salt -> no OpenDota call
    client = StratzClient(api_key="tok", opendota_key_provider=lambda: "od-key")
    with patch.object(client.session, "get") as mock_get:
        src = client.resolve_replay_source(
            MatchDetails(match_id=1, duration_seconds=100, cluster=152, replay_salt=777),
            on_info=messages.append,
        )
        assert src is not None
        assert "replay152.valve.net/570/1_777.dem.bz2" in src.url
        mock_get.assert_not_called()

    # Case 2: Anonymous OpenDota /matches/{id} succeeds (cluster + salt)
    messages.clear()
    with patch.object(
        client.session,
        "get",
        return_value=_mock_json_response(200, {"cluster": 271, "replay_salt": 555}),
    ) as mock_get:
        src = client.resolve_replay_source(match_no_salt, on_info=messages.append)
    assert src is not None and src.replay_salt == 555
    assert mock_get.call_args.args[0].endswith("/matches/9070284784")
    assert "api_key" not in mock_get.call_args.kwargs["params"]
    assert any("without API key" in m for m in messages)

    # Case 2b: Anonymous OpenDota /matches/{id} returns direct replay_url
    messages.clear()
    with patch.object(
        client.session,
        "get",
        return_value=_mock_json_response(
            200,
            {"cluster": 151, "replay_salt": 21770707, "replay_url": "http://replay151.valve.net/570/9070284784_21770707.dem.bz2"},
        ),
    ):
        src = client.resolve_replay_source(match_no_salt, on_info=messages.append)
    assert src is not None
    assert src.url == "http://replay151.valve.net/570/9070284784_21770707.dem.bz2"

    # Case 3: Anonymous fails (429), retries with stored OpenDota API key and succeeds
    messages.clear()
    with patch.object(
        client.session,
        "get",
        side_effect=[
            _mock_json_response(429, {}),
            _mock_json_response(200, {"cluster": 271, "replay_salt": 888}),
        ],
    ) as mock_get:
        src = client.resolve_replay_source(match_no_salt, on_info=messages.append)
    assert src is not None and src.replay_salt == 888
    assert mock_get.call_count == 2
    assert "api_key" not in mock_get.call_args_list[0].kwargs["params"]
    assert mock_get.call_args_list[1].kwargs["params"]["api_key"] == "od-key"
    assert any("stored OpenDota API key" in m for m in messages)

    # Case 4: Anonymous fails and no stored OpenDota key -> prints tip, returns None
    messages.clear()
    client_no_od = StratzClient(api_key="tok", opendota_key_provider=lambda: None)
    with patch.object(client_no_od.session, "get", return_value=_mock_json_response(429, {})):
        src = client_no_od.resolve_replay_source(match_no_salt, on_info=messages.append)
    assert src is None
    assert any("no stored OpenDota API key" in m for m in messages)


def test_stratz_trigger_parse_and_wait():
    client = StratzClient(api_key="tok")
    with patch.object(
        client.session,
        "post",
        return_value=_mock_json_response(200, {"data": {"retryMatchDownload": True}}),
    ):
        assert client.trigger_parse_job(9070284784) == "9070284784"

    with patch.object(
        client.session,
        "post",
        return_value=_mock_json_response(200, {"data": {"retryMatchDownload": False}}),
    ):
        with pytest.raises(ReplayNotAvailableError):
            client.trigger_parse_job(9070284784)

    with patch.object(
        client.session,
        "post",
        return_value=_mock_json_response(
            200,
            {"data": {"match": {"id": 9070284784, "parsedDateTime": 1793470000, "clusterId": 271, "replaySalt": 99}}},
        ),
    ):
        assert client.wait_for_parse("9070284784", timeout=5) is True

    with patch.object(
        client.session,
        "post",
        return_value=_mock_json_response(
            200,
            {"data": {"match": {"id": 9070284784, "parsedDateTime": None, "clusterId": None, "replaySalt": None}}},
        ),
    ):
        with pytest.raises(ParseTimeoutError):
            client.wait_for_parse("9070284784", timeout=0)


def test_service_switches_provider_from_config(tmp_path):
    cfg = AppConfigManager(config_path=tmp_path / "config.yaml", env={})
    creds = CredentialManager(
        keyring_backend=_FakeKeyring({"stratz_api_key": "st-secret", "opendota_api_key": "od-secret"}),
        vault=EncryptedFileVault(tmp_path / "v.enc.json"),
        env={},
    )

    svc_default = DotaCoreService(config=cfg, credentials=creds)
    assert isinstance(svc_default.api, OpenDotaClient)
    assert svc_default.provider_id == "opendota"

    cfg.set_value("api.provider", "stratz")
    svc_stratz = DotaCoreService(config=cfg, credentials=creds)
    assert isinstance(svc_stratz.api, StratzClient)
    assert svc_stratz.provider_display_name == "Stratz"
    assert svc_stratz.api.api_key == "st-secret"
    assert svc_stratz.export_capabilities_manifest(check_runtime=True)["environment"]["api_provider"] == "stratz"
