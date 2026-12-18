from unittest.mock import Mock, patch

import pytest
import requests

from istsos4_client import Client
from istsos4_client.client import MAX_ROWS_PER_BULK, OBSERVATION_COMPONENTS
from istsos4_client.models import Datastream, Observation, User


def make_response(json_data=None, status=200, headers=None):
    resp = Mock()
    resp.status_code = status
    resp.text = ""
    resp.headers = headers or {}
    resp.json.return_value = json_data
    resp.raise_for_status.side_effect = (
        requests.HTTPError(f"{status}") if status >= 400 else None
    )
    return resp


def test_client_strips_trailing_slash():
    c = Client("http://example.com/v1.1/")
    assert c.base_url == "http://example.com/v1.1"


def test_context_manager_closes_session():
    with patch("requests.Session.close") as close:
        with Client("http://x") as c:
            assert isinstance(c, Client)
        close.assert_called_once()


# ---------------------------------------------------------------------------
# headers
# ---------------------------------------------------------------------------


def test_headers_without_auth():
    assert Client("http://x")._headers() == {}


def test_headers_with_commit_message():
    assert Client("http://x")._headers("why") == {"commit-message": "why"}


def test_headers_with_auth():
    with patch("istsos4_client.client.BearerTokenAuth") as auth_cls:
        auth_cls.return_value.headers.return_value = {
            "Authorization": "Bearer tok"
        }
        c = Client("http://x", username="u", password="p")
    assert auth_cls.call_args.args == ("http://x/Login", "u", "p")
    assert c._headers("why") == {
        "Authorization": "Bearer tok",
        "commit-message": "why",
    }


# ---------------------------------------------------------------------------
# post
# ---------------------------------------------------------------------------


def test_post_sets_iot_id_from_location():
    user = User(username="a", role="viewer")
    resp = make_response(
        status=201, headers={"Location": "http://x/v1.1/Users(7)"}
    )
    with patch("requests.Session.request", return_value=resp) as post:
        returned = Client("http://x/v1.1").post(user, commit_message="add a")
    assert returned is user
    assert user.iot_id == 7
    assert post.call_args.args[1] == "http://x/v1.1/Users"
    assert post.call_args.kwargs["json"] == user.serialize()
    assert post.call_args.kwargs["headers"] == {"commit-message": "add a"}


def test_post_error_raises_with_body():
    user = User(username="a", role="viewer")
    resp = make_response(status=400)
    resp.text = "bad request"
    with (
        patch("requests.Session.request", return_value=resp),
        pytest.raises(requests.HTTPError, match="bad request"),
    ):
        Client("http://x").post(user)
    assert user.iot_id is None


# ---------------------------------------------------------------------------
# get
# ---------------------------------------------------------------------------


def test_get_returns_entity():
    resp = make_response({"id": 3, "username": "a", "role": "viewer"})
    with patch("requests.Session.request", return_value=resp) as get:
        user = Client("http://x/v1.1").get(User, 3)
    assert isinstance(user, User)
    assert user.iot_id == 3
    assert get.call_args.args[1] == "http://x/v1.1/Users(3)"


def test_get_with_expand_embeds_related_entity():
    from istsos4_client.models import Datastream, Observation

    resp = make_response(
        {
            "@iot.id": 7,
            "result": 1.5,
            "Datastream": {
                "@iot.id": 3,
                "name": "T",
                "description": "d",
                "unitOfMeasurement": {},
                "observationType": "o",
            },
        }
    )
    with patch("requests.Session.request", return_value=resp) as get:
        obs = Client("http://x/v1.1").get(Observation, 7, expand="Datastream")
    assert (
        get.call_args.args[1]
        == "http://x/v1.1/Observations(7)?$expand=Datastream"
    )
    assert isinstance(obs.datastream, Datastream)
    assert obs.datastream.iot_id == 3


def test_get_raises_on_http_error():
    resp = make_response(status=404)
    with (
        patch("requests.Session.request", return_value=resp),
        pytest.raises(requests.HTTPError),
    ):
        Client("http://x").get(User, 99)


# ---------------------------------------------------------------------------
# list
# ---------------------------------------------------------------------------


def test_list_single_page():
    resp = make_response(
        {"value": [{"id": 1, "username": "a", "role": "viewer"}]}
    )
    with patch("requests.Session.request", return_value=resp):
        users = Client("http://x").list(User)
    assert [u.iot_id for u in users] == [1]


def test_list_empty_value():
    with patch(
        "requests.Session.request",
        return_value=make_response({"value": []}),
    ):
        assert Client("http://x").list(User) == []


def test_list_follows_next_link():
    page1 = make_response(
        {
            "value": [{"id": 1, "username": "a", "role": "viewer"}],
            "@iot.nextLink": "http://x/v1.1/Users?$skip=1",
        }
    )
    page2 = make_response(
        {"value": [{"id": 2, "username": "b", "role": "viewer"}]}
    )
    with patch("requests.Session.request", side_effect=[page1, page2]) as get:
        users = Client("http://x/v1.1").list(User)
    assert [u.iot_id for u in users] == [1, 2]
    assert get.call_args_list[1].args[1] == "http://x/v1.1/Users?$skip=1"


def test_list_passes_query_params_on_first_request_only():
    page1 = make_response(
        {
            "value": [{"id": 1, "username": "a", "role": "viewer"}],
            "@iot.nextLink": "http://x/v1.1/Users?$skip=1&$filter=f",
        }
    )
    page2 = make_response({"value": []})
    with patch("requests.Session.request", side_effect=[page1, page2]) as get:
        Client("http://x/v1.1").list(User, filter="f", orderby="id", top=10)
    assert (
        get.call_args_list[0].args[1]
        == "http://x/v1.1/Users?$filter=f&$orderby=id&$top=10"
    )
    # follow-up pages use the server's nextLink verbatim
    assert (
        get.call_args_list[1].args[1]
        == "http://x/v1.1/Users?$skip=1&$filter=f"
    )


def test_list_encodes_spaces_as_percent20():
    with patch(
        "requests.Session.request",
        return_value=make_response({"value": []}),
    ) as get:
        Client("http://x/v1.1").list(User, filter="id gt 1")
    url = get.call_args_list[0].args[1]
    assert "%20" in url and "+" not in url


def test_iter_streams_pages_lazily():
    page1 = make_response(
        {
            "value": [{"id": 1, "username": "a", "role": "viewer"}],
            "@iot.nextLink": "http://x/v1.1/Users?$skip=1",
        }
    )
    page2 = make_response(
        {"value": [{"id": 2, "username": "b", "role": "viewer"}]}
    )
    with patch("requests.Session.request", side_effect=[page1, page2]) as get:
        stream = Client("http://x/v1.1").iter(User)
        assert next(stream).iot_id == 1
        # the second page is only fetched once the first is exhausted
        assert get.call_count == 1
        assert [u.iot_id for u in stream] == [2]
    assert get.call_count == 2


def test_list_refuses_next_link_outside_base_url():
    page1 = make_response(
        {
            "value": [{"id": 1, "username": "a", "role": "viewer"}],
            "@iot.nextLink": "https://evil.example.com/v1.1/Users?$skip=1",
        }
    )
    with (
        patch("requests.Session.request", return_value=page1) as get,
        pytest.raises(ValueError, match="outside"),
    ):
        Client("http://x/v1.1").list(User)
    # the foreign link is never requested, so no token is sent to it
    assert get.call_count == 1


# ---------------------------------------------------------------------------
# iter with parent
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "parent, entity, expected_path",
    [
        ("Datastreams(102)", Observation, "Datastreams(102)/Observations"),
        ("/Things(1)/", Datastream, "Things(1)/Datastreams"),
        ("Sensors(5)", Datastream, "Sensors(5)/Datastreams"),
        (
            "FeaturesOfInterest(10)",
            Observation,
            "FeaturesOfInterest(10)/Observations",
        ),
    ],
)
def test_iter_with_parent_requests_path_under_base_url(
    parent, entity, expected_path
):
    with patch(
        "requests.Session.request",
        return_value=make_response({"value": []}),
    ) as get:
        assert list(Client("http://x/v1.1").iter(entity, parent=parent)) == []
    assert get.call_args.args[1] == f"http://x/v1.1/{expected_path}"


def test_iter_passes_query_and_versioning_options():
    with patch(
        "requests.Session.request",
        return_value=make_response({"value": []}),
    ) as get:
        list(
            Client("http://x/v1.1").iter(
                Observation,
                parent="Datastreams(1)",
                filter="result gt 1",
                orderby="phenomenonTime asc",
                top=10,
                skip=20,
                count=True,
                as_of="2026-01-01T00:00:00Z",
                from_to="2026-01-01T00:00:00Z/2026-02-01T00:00:00Z",
            )
        )
    assert get.call_args.args[1] == (
        "http://x/v1.1/Datastreams(1)/Observations"
        "?$filter=result%20gt%201"
        "&$orderby=phenomenonTime%20asc"
        "&$top=10&$skip=20&$count=true"
        "&$as_of=2026-01-01T00%3A00%3A00Z"
        "&$from_to=2026-01-01T00%3A00%3A00Z%2F2026-02-01T00%3A00%3A00Z"
    )


def test_iter_reads_virtual_observations():
    # computed observations: no @iot.id, no @iot.selfLink, result may be null
    page = make_response(
        {
            "value": [
                {"phenomenonTime": "2026-01-01T00:00:00Z", "result": 1.5},
                {"phenomenonTime": "2026-01-01T01:00:00Z", "result": None},
            ]
        }
    )
    with patch("requests.Session.request", return_value=page):
        observations = list(
            Client("http://x/v1.1").iter(Observation, parent="Datastreams(9)")
        )
    assert [o.result for o in observations] == [1.5, None]
    assert observations[0].iot_id is None
    assert observations[0].self_link is None


def test_iter_follows_relative_next_link_with_auth():
    page1 = make_response(
        {
            "value": [{"@iot.id": 1, "result": 1}],
            "@iot.nextLink": "/v1.1/Datastreams(1)/Observations?$skip=1",
        }
    )
    page2 = make_response({"value": [{"@iot.id": 2, "result": 2}]})
    with (
        patch("istsos4_client.client.BearerTokenAuth") as auth_cls,
        patch("requests.Session.request", side_effect=[page1, page2]) as get,
    ):
        auth_cls.return_value.headers.return_value = {
            "Authorization": "Bearer tok"
        }
        client = Client("http://x/v1.1", username="u", password="p")
        observations = list(client.iter(Observation, parent="Datastreams(1)"))
    assert [o.iot_id for o in observations] == [1, 2]
    assert get.call_args_list[1].args[1] == (
        "http://x/v1.1/Datastreams(1)/Observations?$skip=1"
    )
    for call in get.call_args_list:
        assert call.kwargs["headers"] == {"Authorization": "Bearer tok"}


def test_iter_stops_on_repeated_next_link():
    url = "http://x/v1.1/Datastreams(1)/Observations?$skip=1"
    page = make_response(
        {"value": [{"@iot.id": 1, "result": 1}], "@iot.nextLink": url}
    )
    with (
        patch("requests.Session.request", return_value=page) as get,
        pytest.raises(ValueError, match="repeats"),
    ):
        list(
            Client("http://x/v1.1").iter(Observation, parent="Datastreams(1)")
        )
    assert get.call_count == 2


def test_iter_raises_server_error():
    with (
        patch(
            "requests.Session.request",
            return_value=make_response(status=501),
        ),
        pytest.raises(requests.HTTPError),
    ):
        list(
            Client("http://x/v1.1", max_retries=0).iter(
                Observation, parent="Datastreams(9)", skip=5
            )
        )


def test_list_raises_on_http_error():
    with (
        patch(
            "requests.Session.request",
            return_value=make_response(status=500),
        ),
        pytest.raises(requests.HTTPError),
    ):
        Client("http://x").list(User)


# ---------------------------------------------------------------------------
# bulk_observations
# ---------------------------------------------------------------------------


def make_obs(datastream):
    from istsos4_client.models import Observation

    return Observation(
        phenomenon_time="2026-07-16T00:00:00Z",
        result=1.0,
        datastream=datastream,
    )


def test_bulk_observations_posts_data_array():
    obs = [make_obs(5), make_obs(5)]
    resp = make_response(status=201)
    with patch("requests.Session.request", return_value=resp) as post:
        sent = Client("http://x/v1.1").bulk_observations(obs)
    assert sent == 2
    assert post.call_args.args[1] == "http://x/v1.1/BulkObservations"
    assert post.call_args.kwargs["json"] == [
        {
            "Datastream": {"@iot.id": 5},
            "components": OBSERVATION_COMPONENTS,
            # resultTime defaults to phenomenonTime, resultQuality is unset
            "dataArray": [
                [1.0, "2026-07-16T00:00:00Z", "2026-07-16T00:00:00Z", None],
            ]
            * 2,
        }
    ]


def test_bulk_observations_groups_datastreams_and_splits_batches():
    resp = make_response(status=201)
    obs = [make_obs(1)] * (MAX_ROWS_PER_BULK + 1) + [make_obs(2)]
    with patch("requests.Session.request", return_value=resp) as post:
        sent = Client("http://x").bulk_observations(obs)
    assert sent == MAX_ROWS_PER_BULK + 2
    # datastream 1 needs two requests (over the row cap), datastream 2 one
    assert post.call_count == 3
    batches = [call.kwargs["json"][0] for call in post.call_args_list]
    assert [b["Datastream"]["@iot.id"] for b in batches] == [1, 1, 2]
    assert [len(b["dataArray"]) for b in batches] == [MAX_ROWS_PER_BULK, 1, 1]


def test_bulk_observations_patch_groups_by_datastream_and_fields():
    from istsos4_client.models import Observation

    obs = [
        # read back with get(): phenomenonTime set, not sent
        Observation(
            iot_id=1,
            phenomenon_time="2026-07-16T00:00:00Z",
            result_quality="100",
            datastream=5,
        ),
        Observation(iot_id=2, result_quality="15", datastream=5),
        Observation(iot_id=3, result=2.5, result_quality="11", datastream=5),
        Observation(iot_id=4, result_quality="15", datastream=6),
    ]
    resp = make_response(status=200)
    with patch("requests.Session.request", return_value=resp) as req:
        sent = Client("http://x/v1.1").bulk_observations_patch(
            obs, commit_message="QC"
        )
    assert sent == 4
    assert req.call_count == 1
    assert req.call_args.args == ("PATCH", "http://x/v1.1/BulkObservations")
    assert req.call_args.kwargs["headers"]["commit-message"] == "QC"
    assert req.call_args.kwargs["json"] == [
        {
            "Datastream": {"@iot.id": 5},
            "components": ["@iot.id", "resultQuality"],
            "dataArray": [[1, "100"], [2, "15"]],
        },
        {
            "Datastream": {"@iot.id": 5},
            "components": ["@iot.id", "result", "resultQuality"],
            "dataArray": [[3, 2.5, "11"]],
        },
        {
            "Datastream": {"@iot.id": 6},
            "components": ["@iot.id", "resultQuality"],
            "dataArray": [[4, "15"]],
        },
    ]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"result": 1.0, "datastream": 5},  # no iot_id
        {"iot_id": 1, "result": 1.0},  # no datastream
        {
            "iot_id": 1,
            "phenomenon_time": "2026-07-16T00:00:00Z",
            "datastream": 5,
        },  # nothing to update
    ],
)
def test_bulk_observations_patch_rejects_incomplete_observations(kwargs):
    from istsos4_client.models import Observation

    with pytest.raises(ValueError):
        Client("http://x").bulk_observations_patch([Observation(**kwargs)])


def test_bulk_observations_patch_rejects_empty_list():
    with pytest.raises(ValueError):
        Client("http://x").bulk_observations_patch([])


def test_bulk_observations_raises_on_http_error():
    with (
        patch(
            "requests.Session.request",
            return_value=make_response(status=500),
        ),
        pytest.raises(requests.HTTPError),
    ):
        Client("http://x").bulk_observations([make_obs(1)])


def test_bulk_observations_rejects_missing_phenomenon_time():
    from istsos4_client.models import Observation

    with pytest.raises(ValueError):
        Client("http://x").bulk_observations(
            [Observation(result=1.0, datastream=1)]
        )


@pytest.mark.parametrize(
    "field, value",
    [
        ("valid_time", "2026-07-16T00:00:00Z/2026-07-17T00:00:00Z"),
        ("parameters", {"sensor": "a"}),
        ("feature_of_interest", 4),
    ],
)
def test_bulk_observations_warns_about_fields_it_does_not_send(field, value):
    obs = Observation(
        phenomenon_time="2026-07-16T00:00:00Z",
        result=1.0,
        datastream=1,
        **{field: value},
    )
    resp = make_response(status=201)
    with (
        patch("requests.Session.request", return_value=resp) as post,
        pytest.warns(UserWarning, match="use post"),
    ):
        sent = Client("http://x").bulk_observations([obs, obs])
    # still sent, without the dropped field
    assert sent == 2
    assert (
        post.call_args.kwargs["json"][0]["components"]
        == OBSERVATION_COMPONENTS
    )


def test_bulk_observations_rejects_empty_list():
    with pytest.raises(ValueError):
        Client("http://x").bulk_observations([])


def test_bulk_observations_rejects_missing_datastream_id():
    with pytest.raises(ValueError):
        Client("http://x").bulk_observations([make_obs(None)])


# ---------------------------------------------------------------------------
# patch
# ---------------------------------------------------------------------------


def test_patch_sends_only_the_fields_that_are_set():
    from istsos4_client.models import Observation

    resp = make_response(status=200)
    with patch("requests.Session.request", return_value=resp) as req:
        Client("http://x/v1.1").patch(
            Observation(iot_id=7, result=1.5, result_quality="100")
        )
    assert req.call_args.args[0] == "PATCH"
    assert req.call_args.args[1] == "http://x/v1.1/Observations(7)"
    assert req.call_args.kwargs["json"] == {
        "result": 1.5,
        "resultQuality": "100",
    }


def test_patch_with_filter():
    from istsos4_client.models import Observation

    resp = make_response(status=200)
    with patch("requests.Session.request", return_value=resp) as req:
        Client("http://x/v1.1").patch(
            Observation(iot_id=7, result=1.5),
            filter="phenomenonTime eq '2026-07-15T10:00:00Z'",
        )
    assert req.call_args.args[1] == (
        "http://x/v1.1/Observations(7)"
        "?$filter=phenomenonTime%20eq%20%272026-07-15T10%3A00%3A00Z%27"
    )


def test_patch_without_iot_id_raises():
    with pytest.raises(ValueError):
        Client("http://x").patch(User(username="a", role="viewer"))


def test_patch_raises_on_http_error():
    resp = make_response(status=409)
    resp.text = "conflict"
    with (
        patch("requests.Session.request", return_value=resp),
        pytest.raises(requests.HTTPError, match="conflict"),
    ):
        Client("http://x").patch(User(iot_id=1, username="a", role="v"))


# ---------------------------------------------------------------------------
# delete
# ---------------------------------------------------------------------------


def test_delete_by_id():
    with patch(
        "requests.Session.request", return_value=make_response(status=200)
    ) as req:
        Client("http://x/v1.1").delete(User, 3, commit_message="cleanup")
    assert req.call_args.args == ("DELETE", "http://x/v1.1/Users(3)")
    assert req.call_args.kwargs["headers"] == {"commit-message": "cleanup"}


# ---------------------------------------------------------------------------
# STAplus gate
# ---------------------------------------------------------------------------


def test_staplus_entities_need_opt_in():
    from istsos4_client import staplus
    from istsos4_client.models import Observation

    party = staplus.Party(role="individual")
    # nested deep insert is caught too
    obs = Observation(
        result=1,
        datastream=staplus.Datastream(
            name="d",
            description="",
            unit_of_measurement={},
            observation_type="t",
            party=party,
        ),
    )
    c = Client("http://x")
    with patch("requests.Session.request") as req:
        for call in (
            lambda: c.post(party),
            lambda: c.post(obs),
            lambda: c.get(staplus.Party, 1),
            lambda: c.list(staplus.Datastream),
        ):
            with pytest.raises(ValueError, match="staplus=True"):
                call()
        req.assert_not_called()

        req.return_value = make_response(
            status=201, headers={"Location": "http://x/Parties(5)"}
        )
        assert Client("http://x", staplus=True).post(party) is party
    assert party.iot_id == 5


# ---------------------------------------------------------------------------
# retry
# ---------------------------------------------------------------------------


def test_retries_unavailable_and_connection_errors_then_succeeds():
    ok = make_response({"value": []})
    with (
        patch(
            "requests.Session.request",
            side_effect=[
                make_response(status=503),
                requests.ConnectionError(),
                ok,
            ],
        ) as get,
        patch("istsos4_client.client.time.sleep") as sleep,
    ):
        assert Client("http://x", retry_delay=2).list(User) == []
    assert get.call_count == 3
    assert [c.args for c in sleep.call_args_list] == [(2,), (2,)]


def test_gives_up_after_max_retries():
    with (
        patch(
            "requests.Session.request",
            return_value=make_response(status=503),
        ) as get,
        patch("istsos4_client.client.time.sleep"),
        pytest.raises(requests.HTTPError),
    ):
        Client("http://x", max_retries=2).get(User, 1)
    assert get.call_count == 3  # first try + 2 retries


def test_last_connection_error_is_raised():
    with (
        patch(
            "requests.Session.request",
            side_effect=requests.ConnectionError("down"),
        ) as get,
        patch("istsos4_client.client.time.sleep"),
        pytest.raises(requests.ConnectionError),
    ):
        Client("http://x", max_retries=1).get(User, 1)
    assert get.call_count == 2


def test_login_uses_client_timeout_and_retries():
    token = make_response({"access_token": "tok", "expires_in": 3600})
    with (
        patch(
            "requests.Session.request",
            side_effect=[
                requests.ConnectTimeout(),
                token,
                make_response({"id": 1, "username": "a", "role": "v"}),
            ],
        ) as req,
        patch("istsos4_client.client.time.sleep"),
    ):
        Client("http://x", username="u", password="p", timeout=5).get(User, 1)
    login = req.call_args_list[1]
    assert login.args == ("POST", "http://x/Login")
    assert login.kwargs["timeout"] == 5
    assert req.call_args.kwargs["headers"] == {"Authorization": "Bearer tok"}


def test_no_retry_on_500_or_when_disabled():
    for client, status in (
        (Client("http://x"), 500),
        (Client("http://x", max_retries=0), 503),
    ):
        with (
            patch(
                "requests.Session.request",
                return_value=make_response(status=status),
            ) as get,
            pytest.raises(requests.HTTPError),
        ):
            client.get(User, 1)
        assert get.call_count == 1
