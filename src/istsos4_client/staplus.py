"""STAplus entities (istSOS4 staplus branch).

Kept out of the base models so plain istSOS4 code never sees them; the client
only accepts them when built with Client(..., staplus=True).
"""

from typing import Any, ClassVar

from pydantic import AwareDatetime, Field, field_serializer

from . import models
from .models import Entity, _link_or_embed


class Party(Entity):
    """Who owns a Datastream."""

    ENDPOINT: ClassVar[str] = "/Parties"
    STAPLUS: ClassVar[bool] = True

    role: str
    display_name: str | None = None
    description: str | None = None
    auth_id: str | None = None


class License(Entity):
    """Terms under which data may be used."""

    ENDPOINT: ClassVar[str] = "/Licenses"
    STAPLUS: ClassVar[bool] = True

    name: str
    definition: str
    description: str | None = None
    logo: str | None = None
    attribution_text: str | None = None


class Campaign(Entity):
    """An observation campaign, owned by a Party."""

    ENDPOINT: ClassVar[str] = "/Campaigns"
    STAPLUS: ClassVar[bool] = True

    name: str
    description: str
    terms_of_use: str
    classification: str | None = None
    privacy_policy: str | None = None
    url: str | None = None
    creation_time: AwareDatetime | None = None
    start_time: AwareDatetime | None = None
    end_time: AwareDatetime | None = None
    party: int | Party | None = Field(None, alias="Party")
    license: int | License | None = Field(None, alias="License")

    @field_serializer("party", "license")
    def _rel(self, v: Any) -> Any:
        return _link_or_embed(v)


class ObservationGroup(Entity):
    """A set of Observations (and Relations) that belong together."""

    ENDPOINT: ClassVar[str] = "/ObservationGroups"
    STAPLUS: ClassVar[bool] = True

    name: str
    description: str
    purpose: str | None = None
    creation_time: AwareDatetime | None = None
    end_time: AwareDatetime | None = None
    terms_of_use: str | None = None
    privacy_policy: str | None = None
    data_quality: Any = None
    properties: dict[str, Any] | None = None
    party: int | Party | None = Field(None, alias="Party")
    license: int | License | None = Field(None, alias="License")
    campaigns: list[int | Campaign] | None = Field(None, alias="Campaigns")

    @field_serializer("party", "license", "campaigns")
    def _rel(self, v: Any) -> Any:
        return _link_or_embed(v)


class Relation(Entity):
    """Links a subject Observation to an object Observation or an external resource."""

    ENDPOINT: ClassVar[str] = "/Relations"
    STAPLUS: ClassVar[bool] = True

    role: str
    description: str | None = None
    properties: dict[str, Any] | None = None
    external_resource: str | None = None
    subject: int | models.Observation | None = Field(None, alias="Subject")
    object: int | models.Observation | None = Field(None, alias="Object")
    observation_groups: list[int | ObservationGroup] | None = Field(
        None, alias="ObservationGroups"
    )

    @field_serializer("subject", "object", "observation_groups")
    def _rel(self, v: Any) -> Any:
        return _link_or_embed(v)


class Thing(models.Thing):
    """Thing with the STAplus Party relation."""

    STAPLUS: ClassVar[bool] = True

    party: int | Party | None = Field(None, alias="Party")

    @field_serializer("party")
    def _rel_party(self, v: Any) -> Any:
        return _link_or_embed(v)


class Datastream(models.Datastream):
    """Datastream with the STAplus Party, License and Campaigns relations."""

    STAPLUS: ClassVar[bool] = True

    party: int | Party | None = Field(None, alias="Party")
    license: int | License | None = Field(None, alias="License")
    campaigns: list[int | Campaign] | None = Field(None, alias="Campaigns")

    @field_serializer("party", "license", "campaigns")
    def _rel_staplus(self, v: Any) -> Any:
        return _link_or_embed(v)


class Observation(models.Observation):
    """Observation with the STAplus ObservationGroups relation."""

    STAPLUS: ClassVar[bool] = True

    observation_groups: list[int | ObservationGroup] | None = Field(
        None, alias="ObservationGroups"
    )

    @field_serializer("observation_groups")
    def _rel_groups(self, v: Any) -> Any:
        return _link_or_embed(v)
