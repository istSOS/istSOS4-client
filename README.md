# istsos4-client

Python client for [istSOS4](https://github.com/istSOS/istsos4) (OGC SensorThings API).

## Installation

```bash
pip install istsos4-client
```

Requires Python 3.10+.

## Usage

### Connect

```python
from istsos4_client import Client

client = Client("http://localhost:8018/istsos4/v1.1")
```

With authentication (logs in at `<base_url>/Login`):

```python
client = Client(
    "http://localhost:8018/istsos4/v1.1",
    username="admin",
    password="admin",
)
```

The bearer token is fetched and refreshed automatically. Login uses the
same timeout and retries as every other request.

Requests that fail with a connection error, a timeout or a 408, 429, 502,
503 or 504 response are retried, by default 3 times, 1 second apart:

```python
client = Client(url, max_retries=5, retry_delay=2.0)  # max_retries=0 disables it
```

The client keeps connections open for reuse. Close them with `client.close()`,
or use it as a context manager:

```python
with Client(url) as client:
    ...
```

### Create entities

```python
from istsos4_client import (
    Thing, Sensor, ObservedProperty, Datastream,
    UnitOfMeasurement, Observation,
)

thing = client.post(Thing(name="Weather station", description="Station on the roof"))
thing.iot_id                # set from the response

sensor = Sensor(name="DHT22", encoding_type="application/pdf")
client.post(sensor)

obs_prop = ObservedProperty(
    name="Air temperature",
    description="Temperature of the air",
    definition="http://vocab.nerc.ac.uk/collection/P07/current/CFSN0023/",
)
client.post(obs_prop)

datastream = Datastream(
    name="Air temperature at roof",
    description="Temperature readings",
    unit_of_measurement=UnitOfMeasurement(name="degree Celsius", symbol="°C"),
    observation_type="http://www.opengis.net/def/observationType/OGC-OM/2.0/OM_Measurement",
    thing=thing,            # linked by @iot.id since thing.iot_id is set
    sensor=sensor,
    observed_property=obs_prop,
)
client.post(datastream)
```

Relations accept an `int` id, an entity that was already posted (linked by
id), or an unsaved entity (deep insert):

```python
# Deep insert: creates the Thing together with the Datastream
datastream = Datastream(
    ...,
    thing=Thing(name="New station", description="Created inline"),
)
```

### Post observations

```python
from datetime import datetime, timezone

obs = Observation(
    phenomenon_time=datetime.now(timezone.utc),
    result=21.3,
    datastream=datastream,
)
client.post(obs)
```

istSOS4 supports commit messages for traceability:

```python
client.post(obs, commit_message="Nightly import from field logger")
```

Times need a timezone: a naive `datetime` or a string without `Z` or an
offset raises a validation error.

Batches go to `/BulkObservations` as one `dataArray` per datastream, split
into as many requests as the server's row limit needs. Returns how many
observations were sent. A batch carries result, phenomenonTime, resultTime
and resultQuality only. If an observation also sets `valid_time`,
`parameters` or `feature_of_interest`, those fields are dropped with a
`UserWarning`; use `post()` to keep them.

```python
sent = client.bulk_observations([obs1, obs2, obs3])
sent = client.bulk_observations(observations, force=True)  # adds ?force=true
```

`bulk_observations_patch` updates many observations in one request
(`PATCH /BulkObservations`, one transaction). Each needs `iot_id` and
`datastream`; only the fields that are set are sent, `phenomenonTime` is
never changed:

```python
qc = [
    Observation(iot_id=o.iot_id, result_quality="15", datastream=o.datastream)
    for o in flagged
]
client.bulk_observations_patch(qc, commit_message="QC run")
```

### Read entities

```python
# Single entity by id
thing = client.get(Thing, 1)

# Embed a related entity instead of just a link
obs = client.get(Observation, 7, expand="Datastream")
obs.datastream.properties   # a full Datastream, not None

# All entities of a type (pagination via @iot.nextLink handled automatically)
things = client.list(Thing)
observations = client.list(Observation)

# Same query options, streamed a page at a time — for collections too large
# to hold in memory
for obs in client.iter(Observation, orderby="phenomenonTime"):
    ...
```

### Filter queries

`list()` passes OData query options straight to the server:

```python
observations = client.list(
    Observation,
    filter="phenomenonTime ge 2026-07-01T00:00:00Z and result gt 20",
    orderby="phenomenonTime",
)
```

Supported options: `filter`, `select`, `orderby`, `expand`, `top`, `skip`,
`count`, and the istSOS4 versioning options `as_of` and `from_to`
(`get()` takes `expand` and `filter`, `patch()` takes `filter`).
Field names in query strings use the server's camelCase form
(`phenomenonTime`, not `phenomenon_time`). Note that `select` must keep
the fields the model requires, and `top` sets the server page size —
`list()` still follows pagination and returns all matches.

### Navigate related entities

`parent` reads a collection reached through another entity, for example
the observations of one datastream:

```python
from istsos4_client import Datastream, Observation

for obs in client.iter(
    Observation,
    parent="Datastreams(102)",
    filter="phenomenonTime ge 2026-01-01T00:00:00Z",
    orderby="phenomenonTime asc",
    top=1000,
):
    print(obs.phenomenon_time, obs.result)

datastreams = client.list(Datastream, parent="Things(1)")
```

```python
def iter(
    entity: type[Entity],        # type of the items, e.g. Observation
    *,
    parent: str = "",            # e.g. "Datastreams(102)", "" = top level
    filter: str | None = None,   # $filter
    select: str | None = None,   # $select
    orderby: str | None = None,  # $orderby
    expand: str | None = None,   # $expand
    top: int | None = None,      # $top, the server page size
    skip: int | None = None,     # $skip
    count: bool | None = None,   # $count
    as_of: str | None = None,    # $as_of, ISO timestamp
    from_to: str | None = None,  # $from_to, ISO "start/end" pair
) -> Iterator[Entity]
```

The request goes to `{parent}{entity.ENDPOINT}`, so any SensorThings
navigation that returns a collection works the same way:
`Datastreams(102)/Observations`, `Things(1)/Datastreams`,
`Sensors(5)/Datastreams`, `FeaturesOfInterest(10)/Observations`, ...
Options are sent to the server as they are. The server decides which
options each collection supports and answers with an error otherwise.

Virtual Datastreams in istSOS4 expose their computed observations only
through navigation, not through `/Observations`, so
`iter(Observation, parent="Datastreams(N)")` reads physical and virtual
datastreams alike. Computed observations may have no `iot_id` and no
`self_link`, and their `result` may be `None`.

`list()` takes the same options and collects `iter()` into a list.

#### Pagination

`iter()` and `list()` follow the server's `@iot.nextLink` until the last
page. `iter()` holds one page in memory
at a time and request the next page only when the current one is used up.

- Relative links are resolved against the page they came from.
- A link outside `base_url` raises `ValueError` and is not requested, so
  the login token is never sent to another host. If this happens on your
  own server, its `HOSTNAME` setting does not match the URL the client
  uses.
- A link to a page already read raises `ValueError` instead of looping
  forever.

`count=True` asks the server for `@iot.count`, but `iter()` yields only
the entities and do not return the count.

### Versioning

On an istSOS4 server with versioning enabled, `as_of` reads the data as it
was at a given time and `from_to` returns the versions of a time range:

```python
# Observations of datastream 102 as they were on 1 March
history = client.iter(
    Observation,
    parent="Datastreams(102)",
    as_of="2026-03-01T00:00:00Z",
)

# Every version of the things that changed between January and February
versions = client.list(
    Thing,
    from_to="2026-01-01T00:00:00Z/2026-02-01T00:00:00Z",
)
```

### Update entities

```python
thing = client.get(Thing, 1)
thing.description = "Moved to the north side of the roof"
client.patch(thing)     # requires iot_id, set by get()/post()
```

Only the fields that are set are sent, so a partial update needs no read:

```python
client.patch(Observation(iot_id=7, result=1.5, result_quality="100"))
```

`filter` is passed through as OData `$filter`:

```python
client.patch(
    Observation(iot_id=7, result=1.5),
    filter="phenomenonTime eq '2026-07-15T10:00:00Z'",
)
```

### Delete entities

```python
client.delete(Thing, 1)
```

Options after the entity (`commit_message`, `filter`, `expand`, `force`, ...)
are keyword-only on every method.

### Errors

`get`, `list`, `post`, `patch`, `delete`, `bulk_observations` and
`bulk_observations_patch` raise
`requests.HTTPError` on a non-2xx response, with the server's error body in
the message and the response itself on `exc.response`.
`iter` and `list` also raise `ValueError` when
the server's `@iot.nextLink` points outside `base_url` or repeats a page
(see [Pagination](#pagination)).

### Result quality

`decode_result_quality` turns a resultQuality bitmask into one readable entry
per 2-bit pair (data state, each constraint, human review). `oasi_quality`
maps the same mask to a single OASI score, or `None` when there is none:

```python
from istsos4_client import decode_result_quality, oasi_quality

constraints = [...]   # the datastream's constraints, list or JSON string
decode_result_quality(1007, constraints, legend=True)
# [{"id": 0, "status": "raw", "description": "data state", "color": ...}, ...]
oasi_quality(1007, constraints)
# {"id": 10, "status": "HQC", "description": "good"}
```

`status_colors=[...]` replaces the legend colors; see the function's
docstring for the order.

### Time intervals

`phenomenonTime` ranges use the SensorThings `start/end` ISO string encoding,
exposed as a typed object:

```python
from istsos4_client import TimeInterval

obs = Observation(
    phenomenon_time=TimeInterval(
        start=datetime(2026, 7, 1, tzinfo=timezone.utc),
        end=datetime(2026, 7, 2, tzinfo=timezone.utc),
    ),
    result=20.1,
    datastream=42,          # plain int id works too
)
```

### Available entities

`Thing`, `Location`, `HistoricalLocation`, `Sensor`, `ObservedProperty`,
`Datastream`, `FeatureOfInterest`, `Observation`, plus istSOS4-specific
`Network`, `User`, and `Policy`.

### STAplus

STAplus entities live in `istsos4_client.staplus` and need an istSOS4 build
with STAplus support. The client refuses them unless enabled at init:

```python
from istsos4_client import staplus

client = Client("http://localhost:8018/istsos4/v1.1", staplus=True)
party = staplus.Party(role="individual", display_name="Jo")
client.post(party)
client.post(staplus.Datastream(..., party=party))  # Datastream + Party link
```

Available: `Party`, `License`, `Campaign`, `ObservationGroup`, `Relation`, and
the base `Thing` (+ `party`), `Datastream` (+ `party`, `license`, `campaigns`)
and `Observation` (+ `observation_groups`) with their STAplus relations.

```python
group = client.post(
    staplus.ObservationGroup(name="photo 1", description="", party=party)
)
obs = client.post(
    staplus.Observation(result=7, datastream=ds_id, observation_groups=[group])
)
client.post(
    staplus.Relation(
        role="http://www.w3.org/ns/prov#wasDerivedFrom",
        external_resource="http://example.org/1.png",
        subject=obs,
        observation_groups=[group],
    )
)
```

## License

Apache-2.0
