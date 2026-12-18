# Changelog

## 0.5.0

### Breaking changes

- `iter_list()` is renamed `iter()`.
- Time fields need a timezone. A naive `datetime`, or a string without
  `Z` or an offset, raises a validation error instead of being sent as is.
- `iter()` and `list()` raise `ValueError` when the server's
  `@iot.nextLink` points outside `base_url`, instead of following it.
  Before, the login token was sent to whatever host the link named. A
  server whose `HOSTNAME` setting does not match the client's URL now
  fails here; fix the server setting.

### Added

- `parent` option on `iter()` and `list()`: reads a collection reached
  through another entity, e.g. `iter(Observation, parent="Datastreams(102)")`
  or `list(Datastream, parent="Things(1)")`. Reads the observations of
  istSOS4 Virtual Datastreams, which are not in `/Observations`.
- `skip`, `count`, `as_of` and `from_to` query options on `iter()` and
  `list()` (`$skip`, `$count`, `$as_of`, `$from_to`).
- `bulk_observations()` warns (`UserWarning`) when observations set
  `valid_time`, `parameters` or `feature_of_interest`, which a batch does
  not send. Before, these fields were dropped without a word.
- Pagination resolves relative `@iot.nextLink` values and raises
  `ValueError` on a link to a page already read, instead of looping
  forever.

## 0.4.2

### Added

- STAplus: `License`, `Campaign`, `ObservationGroup`, `Relation`, and
  `Thing.party`, `Datastream.license`/`campaigns`,
  `Observation.observation_groups` in `istsos4_client.staplus`.

## 0.4.1

### Added

- `client.bulk_observations_patch(observations)`: updates many observations
  in one `PATCH /BulkObservations` request (result, resultTime,
  resultQuality, validTime, parameters).

## 0.4.0

### Breaking changes

- `post()` returns the posted entity (with `iot_id` set) instead of the
  status code. `patch()` returns `None` instead of the status code.
- Options after the entity are keyword-only on every method:
  `commit_message`, `filter`, `expand`, `select`, `orderby`, `top`, `force`.

  ```python
  client.post(obs, "msg")                 # 0.3
  client.post(obs, commit_message="msg")  # 0.4
  ```

- `decode_result_quality(..., oasi=True)` is now its own function,
  `oasi_quality(...)`.
- `istsos4_client.utils` is now `istsos4_client.quality`. Top-level imports
  (`from istsos4_client import decode_result_quality`) are unchanged.

### Added

- `client.delete(Entity, id)`.
- `client.close()` and `with Client(url) as client:` to release connections.
- Type hints ship with the package (`py.typed`). `get()`, `list()`,
  `iter_list()` and `post()` return the entity class you pass in, e.g.
  `client.get(Thing, 1)` is typed as `Thing`.

### Changed

- Requests share one `requests.Session`, so connections are reused.
- Login uses the client's timeout and retries, and its errors carry the
  server's message like every other request.
