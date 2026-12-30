"""Free function API for interacting with dynapydantic entities

We are using free functions to avoid cluttering the namespace of
SubclassTrackingModel, following pydantic's lead:
https://github.com/pydantic/pydantic/issues/10032
"""

import typing as ty
from collections.abc import Mapping

import pydantic

from .subclass_tracking_model import SubclassTrackingModel
from .tracking_group import OnFail, TrackingGroup

ModelT = ty.TypeVar("ModelT", bound=SubclassTrackingModel)


def union(
    entity: TrackingGroup | type[SubclassTrackingModel], *, plain: bool | None = None
) -> ty.Any:  # noqa: ANN401 (type is determined at runtime)
    """Get the union of all tracked models in this entity

    Parameters
    ----------
    entity
        The entity for which the union shall be computed.
    plain
        If set to `True`, a plain union of all members will be returned.
        Otherwise, the returned union will be annotated in accordance with
        the union mode.

    Returns
    -------
    Any
        If only 1 model is tracked, the model itself will be returned. If >1,
        model is tracked a union of all models will be returned. This union may
        be an `Annotated` union, depending on the `union_mode` of the entity and
        the value of `plain`.

    See Also
    --------
    [`Union[T]`][dynapydantic.Union] : Wrapper around this function for use
        in type annotations.

    Raises
    ------
    NoRegisteredTypesError
        If no models are tracked by this entity.
    """
    if isinstance(entity, TrackingGroup):
        return entity.union(plain=plain)
    if isinstance(entity, type) and issubclass(entity, SubclassTrackingModel):
        return entity.__DYNAPYDANTIC__.union(plain=plain)

    msg = (
        "dynapydantic.union() works on TrackingGroup or "
        f"SubclassTrackingModel, was given {entity}, which was neither."
    )
    raise TypeError(msg)


def load_plugins(
    entity: TrackingGroup | type[SubclassTrackingModel],
    *,
    onfail: OnFail = "raise",
) -> None:
    """Load plugins to discover/register additional models

    Parameters
    ----------
    entity
        The entity for which to load plugins
    onfail
        `"raise"` (the default) propagates any exceptions that occur during
        plugin loading. `"warn"` emits a `DynapydanticPluginLoadWarning`
        and continues after plugin errors, except duplicate discriminator
        values, which always raise. Failed plugin side effects are not rolled
        back. Each entry point is attempted at most once per tracking group,
        even if it fails.

    Raises
    ------
    ConfigurationError
        If `onfail` is not `"raise"` or `"warn"`.
    DuplicateDiscriminatorValueError
        If a plugin registers a duplicate discriminator value.
    """
    if isinstance(entity, TrackingGroup):
        entity.load_plugins(onfail=onfail)
    elif isinstance(entity, type) and issubclass(entity, SubclassTrackingModel):
        entity.__DYNAPYDANTIC__.load_plugins(onfail=onfail)
    else:
        msg = (
            "dynapydantic.load_plugins() works on TrackingGroup or "
            f"SubclassTrackingModel, was given {entity}, which was neither."
        )
        raise TypeError(msg)


@ty.overload
def registered_models(
    entity: TrackingGroup,
) -> Mapping[str, type[pydantic.BaseModel]]: ...


@ty.overload
def registered_models(entity: type[ModelT]) -> Mapping[str, type[ModelT]]: ...


def registered_models(
    entity: TrackingGroup | type[ModelT],
) -> Mapping[str, type[pydantic.BaseModel]] | Mapping[str, type[ModelT]]:
    """Get the mapping of identifier -> model for all models tracked by the entity

    Parameters
    ----------
    entity
        The entity for which to the registered models are desired

    Returns
    -------
    Mapping[str, pydantic.BaseModel]
        A mapping of identifier to the registered model. This identifier will be
        the discriminator value for entities that produce discriminated unions.
        If the entity produces a non-discriminated union, the identifier will
        just be some unique string. The returned mapping is a read-only live
        view.
    """
    if isinstance(entity, TrackingGroup):
        return entity.models
    if isinstance(entity, type) and issubclass(entity, SubclassTrackingModel):
        return entity.__DYNAPYDANTIC__.models

    msg = (
        "dynapydantic.registered_models() works on TrackingGroup or "
        f"SubclassTrackingModel, was given {entity}, which was neither."
    )
    raise TypeError(msg)
