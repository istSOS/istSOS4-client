from __future__ import annotations

import builtins
import time
from collections.abc import Iterator
from functools import partial
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urlencode, urljoin

import requests

from ._auth import BearerTokenAuth
from .models import Entity, EntityT, Observation

if TYPE_CHECKING:
    from typing_extensions import Self  # typing.Self needs Python 3.11

OBSERVATION_COMPONENTS = [
    "result",
    "phenomenonTime",
    "resultTime",
    "resultQuality",
]

# What PATCH /BulkObservations may set besides "@iot.id"; phenomenonTime is
# the hypertable partition key, the server refuses to change it in bulk.
PATCH_COMPONENTS = [
    "result",
    "resultTime",
    "resultQuality",
    "validTime",
    "parameters",
]

# asyncpg rejects a statement with more than 32767 bound parameters. The server
# binds one parameter per component plus a handful of bookkeeping columns per
# row, so keep a single /BulkObservations request comfortably under the cap.
MAX_ROWS_PER_BULK = int(32767 * 0.9) // (len(OBSERVATION_COMPONENTS) + 8)

# Responses worth sending again: the server did not handle the request
# (timeout, rate limit, proxy or server unavailable). A 500 is not retried,
# the request may already have been applied.
RETRY_STATUSES = {408, 429, 502, 503, 504}


def raise_for_status(
    response: requests.Response, context: str | None = None
) -> None:
    """requests' raise_for_status, with the server's error body in the message.

    istSOS4 explains rejections in the response body (which datastream is
    missing, which observation is a duplicate, ...); the default HTTPError
    message drops it, so callers only ever see the status code.
    """
    try:
        response.raise_for_status()
    except requests.HTTPError as exc:
        message = f"{context}: {exc}" if context else str(exc)
        body = response.text.strip()
        if body:
            message = f"{message}; response body: {body}"
        raise requests.HTTPError(
            message, response=response, request=response.request
        ) from exc


def _odata_query(**options: Any) -> str:
    """'?$key=value&...' for the OData options that are set, '' if none."""
    params = {
        f"${key}": value for key, value in options.items() if value is not None
    }
    if not params:
        return ""
    # requests encodes spaces as '+' by default; OData servers expect %20.
    # safe="$" keeps the OData $filter/$top keys literal.
    return f"?{urlencode(params, safe='$', quote_via=quote)}"


def _datastream_id(observation: Observation) -> int:
    datastream = observation.datastream
    datastream_id = (
        datastream.iot_id if isinstance(datastream, Entity) else datastream
    )
    if datastream_id is None:
        raise ValueError("Each observation needs a datastream with an id.")
    return datastream_id


def _uses_staplus(value: Any) -> bool:
    """True if value is a STAplus entity class, or an entity that is or embeds
    one (deep insert)."""
    if isinstance(value, type):
        return issubclass(value, Entity) and value.STAPLUS
    if isinstance(value, Entity):
        return value.STAPLUS or any(map(_uses_staplus, vars(value).values()))
    if isinstance(value, list):
        return any(map(_uses_staplus, value))
    return False


class Client:
    """Client for an istSOS4 server instance."""

    def __init__(
        self,
        base_url: str,
        username: str | None = None,
        password: str | None = None,
        timeout: float = 30.0,
        staplus: bool = False,
        max_retries: int = 3,
        retry_delay: float = 1.0,
    ):
        """staplus=True enables the STAplus entities in istsos4_client.staplus
        (the server must be an istSOS4 build with STAplus support).

        A request that fails with a connection error, a timeout or one of
        RETRY_STATUSES is sent again up to `max_retries` times, waiting
        `retry_delay` seconds in between; max_retries=0 disables it. A POST
        whose first attempt did reach the server before timing out can come
        back as a duplicate error on the retry."""
        self._base_url = base_url.rstrip("/")
        self._session = requests.Session()  # reuses connections
        self._timeout = timeout
        self._staplus = staplus
        self._max_retries = max_retries
        self._retry_delay = retry_delay
        self._auth = (
            BearerTokenAuth(
                f"{self._base_url}/Login",
                username,
                password,
                post=partial(self._request, "POST"),
            )
            if username is not None
            else None
        )

    @property
    def base_url(self) -> str:
        return self._base_url

    def close(self) -> None:
        """Close the pooled connections. Or use the client as a context
        manager: `with Client(url) as client: ...`."""
        self._session.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _headers(self, commit_message: str | None = None) -> dict[str, str]:
        headers = self._auth.headers() if self._auth else {}
        if commit_message:
            headers["commit-message"] = commit_message
        return headers

    def _request(
        self, method: str, url: str, **kwargs: Any
    ) -> requests.Response:
        """Send a request with the client's timeout, retrying as described in
        __init__. Raises requests.HTTPError, with the server's message, on a
        non-2xx response, or the last connection error."""
        for attempt in range(self._max_retries + 1):
            last = attempt == self._max_retries
            try:
                response = self._session.request(
                    method, url, timeout=self._timeout, **kwargs
                )
            except (requests.ConnectionError, requests.Timeout):
                if last:
                    raise
            else:
                if last or response.status_code not in RETRY_STATUSES:
                    raise_for_status(response, method)
                    return response
            time.sleep(self._retry_delay)
        raise AssertionError("unreachable")

    def _check_staplus(self, entity: Entity | type[Entity]) -> None:
        if not self._staplus and _uses_staplus(entity):
            raise ValueError(
                "STAplus entities need Client(..., staplus=True)."
            )

    def post(
        self, entity: EntityT, *, commit_message: str | None = None
    ) -> EntityT:
        """Create an entity on the server and return it, with iot_id set
        from the response."""
        self._check_staplus(entity)
        response = self._request(
            "POST",
            f"{self._base_url}{entity.ENDPOINT}",
            json=entity.serialize(),
            headers=self._headers(commit_message),
        )
        location = response.headers.get("Location")
        if location:
            entity.iot_id = int(location.rsplit("(", 1)[1].rstrip(")"))
        return entity

    def get(
        self,
        entity: type[EntityT],
        entity_id: int,
        *,
        expand: str | None = None,
        filter: str | None = None,
    ) -> EntityT:
        """Get an entity by id.

        `expand` and `filter` are passed through as OData $expand and $filter,
        e.g. expand="Datastream".
        """
        self._check_staplus(entity)
        url = f"{self._base_url}{entity.ENDPOINT}({entity_id})"
        url += _odata_query(expand=expand, filter=filter)
        response = self._request("GET", url, headers=self._headers())
        return entity.deserialize(response.json())

    def iter_navigation(
        self,
        path: str,
        entity: type[EntityT],
        *,
        filter: str | None = None,
        select: str | None = None,
        orderby: str | None = None,
        expand: str | None = None,
        top: int | None = None,
        skip: int | None = None,
        count: bool | None = None,
        as_of: str | None = None,
        from_to: str | None = None,
    ) -> Iterator[EntityT]:
        """Yield the entities of the collection at `path`, one page at a
        time, following @iot.nextLink.

        `path` is relative to base_url, e.g. "Datastreams(102)/Observations"
        or "Things(1)/Datastreams". `entity` is the type of the items.

        Query options are passed through as OData parameters ($filter, ...).
        `as_of` is an ISO timestamp, `from_to` an ISO "start/end" pair.

        Raises ValueError if a nextLink points outside base_url or repeats
        a page already read.
        """
        self._check_staplus(entity)
        # OData expects lowercase true/false
        count_text = None if count is None else str(count).lower()
        query = _odata_query(
            filter=filter,
            select=select,
            orderby=orderby,
            expand=expand,
            top=top,
            skip=skip,
            count=count_text,
            as_of=as_of,
            from_to=from_to,
        )
        url = f"{self._base_url}/{path.lstrip('/')}{query}"
        seen_urls: set[str] = set()
        while True:
            seen_urls.add(url)
            data = self._request("GET", url, headers=self._headers()).json()
            for item in data.get("value", []):
                yield entity.deserialize(item)
            next_link = data.get("@iot.nextLink")
            if not next_link:
                return
            # The server may send a relative link: resolve it against the
            # page it came from.
            url = urljoin(url, next_link)
            # Every page carries the auth token, so only follow links that
            # point back under base_url.
            if not url.startswith(f"{self._base_url}/"):
                raise ValueError(
                    f"@iot.nextLink {url} is outside {self._base_url}; "
                    "not following it. Check the server's HOSTNAME setting."
                )
            if url in seen_urls:
                raise ValueError(
                    f"@iot.nextLink {url} repeats a page already read."
                )

    def iter_list(
        self,
        entity: type[EntityT],
        *,
        filter: str | None = None,
        select: str | None = None,
        orderby: str | None = None,
        expand: str | None = None,
        top: int | None = None,
        skip: int | None = None,
        count: bool | None = None,
        as_of: str | None = None,
        from_to: str | None = None,
    ) -> Iterator[EntityT]:
        """Yield all entities of a type, one page at a time.

        Use this instead of `list()` for collections too large to hold in
        memory (observation histories, migrations, ...). Same query options
        and pagination as `iter_navigation()`, on the entity's top-level
        collection, e.g. /Observations.
        """
        return self.iter_navigation(
            entity.ENDPOINT,
            entity,
            filter=filter,
            select=select,
            orderby=orderby,
            expand=expand,
            top=top,
            skip=skip,
            count=count,
            as_of=as_of,
            from_to=from_to,
        )

    # `builtins.list` below: inside this class `list` is the method.
    def list(
        self, entity: type[EntityT], **query: Any
    ) -> builtins.list[EntityT]:
        """List all entities of a given type.

        Accepts the same query options as `iter_list()`.
        """
        return list(self.iter_list(entity, **query))

    def patch(
        self,
        entity: Entity,
        *,
        commit_message: str | None = None,
        filter: str | None = None,
    ) -> None:
        """Update an entity on the server.

        Only the fields that are set are sent, so a partial update is just a
        partly-filled entity: Observation(iot_id=7, result=1.5).

        `filter` is passed through as OData $filter, e.g.
        filter="phenomenonTime eq '2026-07-15T10:00:00Z'".
        """
        if entity.iot_id is None:
            raise ValueError(
                f"Cannot patch {type(entity).__name__} without an iot_id; "
                "get() or post() it first."
            )
        self._check_staplus(entity)
        self._request(
            "PATCH",
            f"{self._base_url}{entity.ENDPOINT}({entity.iot_id})"
            + _odata_query(filter=filter),
            json=entity.serialize(),
            headers=self._headers(commit_message),
        )

    def delete(
        self,
        entity: type[Entity],
        entity_id: int,
        *,
        commit_message: str | None = None,
    ) -> None:
        """Delete an entity by id."""
        self._check_staplus(entity)
        self._request(
            "DELETE",
            f"{self._base_url}{entity.ENDPOINT}({entity_id})",
            headers=self._headers(commit_message),
        )

    def bulk_observations(
        self,
        observations: builtins.list[Observation],
        *,
        force: bool = False,
        commit_message: str | None = None,
    ) -> int:
        """Post observations to /BulkObservations, one dataArray per Datastream.

        Returns the number of observations sent. Requests are split so a single
        one never exceeds the server's parameter limit; duplicates are not
        filtered out, so the server rejects a batch that repeats a
        phenomenonTime already stored for the datastream. force=True adds
        ?force=true to each request, passed through to istSOS4.
        A missing resultTime defaults to the phenomenonTime.
        """
        if not observations:
            raise ValueError("The observations list is empty.")
        rows_by_datastream: dict[int, builtins.list[builtins.list[Any]]] = {}
        for observation in observations:
            datastream_id = _datastream_id(observation)
            row = observation.serialize()
            if "phenomenonTime" not in row:
                raise ValueError("Each observation needs a phenomenonTime.")
            rows_by_datastream.setdefault(datastream_id, []).append(
                [
                    row.get("result"),
                    row["phenomenonTime"],
                    row.get("resultTime", row["phenomenonTime"]),
                    row.get("resultQuality"),
                ]
            )

        sent = 0
        for datastream_id, rows in rows_by_datastream.items():
            for offset in range(0, len(rows), MAX_ROWS_PER_BULK):
                batch = rows[offset : offset + MAX_ROWS_PER_BULK]
                self._request(
                    "POST",
                    f"{self._base_url}/BulkObservations",
                    json=[
                        {
                            "Datastream": {"@iot.id": datastream_id},
                            "components": OBSERVATION_COMPONENTS,
                            "dataArray": batch,
                        }
                    ],
                    headers=self._headers(commit_message),
                    params={"force": "true"} if force else None,
                )
                sent += len(batch)
        return sent

    def bulk_observations_patch(
        self,
        observations: builtins.list[Observation],
        *,
        commit_message: str | None = None,
    ) -> int:
        """Update observations with PATCH /BulkObservations, in one request.

        Each observation needs its iot_id and datastream. As with `patch()`,
        only the fields that are set are sent: observations are grouped into
        one set per Datastream and set of fields, whose components are
        "@iot.id" plus those fields (result, resultTime, resultQuality,
        validTime, parameters). phenomenonTime cannot be changed in bulk and
        is not sent, so observations read with get()/list() can be modified
        and patched back.

        The server applies the whole request in one transaction and commit:
        an unknown id, or with versioning an unchanged row, fails all of it.
        Returns the number of observations sent.
        """
        if not observations:
            raise ValueError("The observations list is empty.")
        # ponytail: one request, no MAX_ROWS_PER_BULK split: the server binds
        # one array per column, not per row. Split if bodies get too large.
        sets: dict[tuple[int, tuple[str, ...]], builtins.list[Any]] = {}
        for observation in observations:
            if observation.iot_id is None:
                raise ValueError("Each observation needs an iot_id.")
            row = observation.serialize()
            components = tuple(c for c in PATCH_COMPONENTS if c in row)
            if not components:
                raise ValueError(
                    f"Observation {observation.iot_id} sets none of "
                    f"{', '.join(PATCH_COMPONENTS)}."
                )
            sets.setdefault(
                (_datastream_id(observation), components), []
            ).append([observation.iot_id, *(row[c] for c in components)])

        self._request(
            "PATCH",
            f"{self._base_url}/BulkObservations",
            json=[
                {
                    "Datastream": {"@iot.id": datastream_id},
                    "components": ["@iot.id", *components],
                    "dataArray": rows,
                }
                for (datastream_id, components), rows in sets.items()
            ],
            headers=self._headers(commit_message),
        )
        return len(observations)
