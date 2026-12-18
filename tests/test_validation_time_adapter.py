"""Test behavior of the ValidationTimeAdapter."""

import typing as ty
from pathlib import Path
from unittest import mock

import pydantic
import pytest

import dynapydantic
import dynapydantic.subclass_tracking_model as stm
from dynapydantic.subclass_tracking_model import _validation_kwargs
from dynapydantic.version_check import pydantic_le, pydantic_lt


def test_validation_time_union_no_members() -> None:
    """An error is raised at validation time when no subclasses exist."""

    class Base(
        dynapydantic.SubclassTrackingModel,
        union_mode="smart",
        union_realization="validation",
    ):
        pass

    class Model(pydantic.BaseModel):
        field: dynapydantic.Polymorphic[Base]

    with pytest.raises(
        pydantic.ValidationError,
        match=r"(?s)field.*Unable to produce a union.*dynapydantic_error",
    ):
        Model(field={"some": "dummy value"})


def test_validation_time_optional_field_no_members_runtime_validation() -> None:
    """Optional empty polymorphic fields still accept None and reject non-null."""

    class EmptyBase(
        dynapydantic.SubclassTrackingModel,
        discriminator_field="type",
        union_realization="validation",
    ):
        pass

    class Model(pydantic.BaseModel):
        field: dynapydantic.Polymorphic[EmptyBase] | None = None

    assert Model().field is None
    assert Model(field=None).field is None
    assert Model.model_validate_json('{"field": null}').field is None

    with pytest.raises(
        pydantic.ValidationError,
        match=r"(?s)field.*Unable to produce a union.*dynapydantic_error",
    ):
        Model(field={"type": "anything"})

    with pytest.raises(
        pydantic.ValidationError,
        match=r"(?s)field.*Unable to produce a union.*dynapydantic_error",
    ):
        Model.model_validate_json('{"field": {"type": "anything"}}')


def test_validation_kwargs_without_model_config() -> None:
    """Context is forwarded when validation info has no model config."""
    info = mock.Mock(context={"offset": 3}, config=None)

    assert _validation_kwargs(info) == {"context": {"offset": 3}}


def test_validation_kwargs_without_newer_pydantic_options() -> None:
    """Older Pydantic versions only receive supported validation options."""
    info = mock.Mock(
        context=None,
        config={"validate_by_alias": True, "from_attributes": True},
    )

    with mock.patch.object(stm, "pydantic_ge", return_value=False):
        assert _validation_kwargs(info) == {"from_attributes": True}


def test_validation_time_realization_inherits() -> None:
    """Validation-time unions work through an inheritance tree."""

    class Base(
        dynapydantic.SubclassTrackingModel,
        union_mode="smart",
        union_realization="validation",
        extra="forbid",
    ):
        pass

    class A(Base):
        a: int

    class Mid(Base):
        b: int

    class C(Mid):
        c: int
        other: dynapydantic.Polymorphic[Mid] | None = None

    class D(Mid):
        d: int

    for cls, opts in (
        (Base, {A, Mid, C, D}),
        (A, {A}),
        (Mid, {Mid, C, D}),
        (C, {C}),
        (D, {D}),
    ):
        assert (
            cls.__DYNAPYDANTIC_STM_CONFIG__.union_realization
            == dynapydantic.UnionRealization.VALIDATION
        )
        assert set(dynapydantic.registered_models(cls).values()) == opts

    for field_t, data, truth in (
        (Base, {"a": 1}, A(a=1)),
        (Base, {"b": 1}, Mid(b=1)),
        (Base, {"b": 1, "c": 2}, C(b=1, c=2)),
        (Base, {"b": 1, "d": 2}, D(b=1, d=2)),
        (A, {"a": 1}, A(a=1)),
        (Mid, {"b": 1}, Mid(b=1)),
        (Mid, {"b": 1, "c": 2}, C(b=1, c=2)),
        (Mid, {"b": 1, "d": 2}, D(b=1, d=2)),
        (C, {"b": 1, "c": 2}, C(b=1, c=2)),
        (D, {"b": 1, "d": 2}, D(b=1, d=2)),
        (
            Mid,
            {"b": 1, "c": 2, "other": {"b": 3, "d": 4}},
            C(b=1, c=2, other=D(b=3, d=4)),
        ),
    ):

        class Model(pydantic.BaseModel):
            f: dynapydantic.Polymorphic[field_t]

        assert Model(f=data).f == truth


def test_validation_time_adapter_forwards_context() -> None:
    """Validation context reaches validators on the realized subclass."""

    class Base(
        dynapydantic.SubclassTrackingModel,
        union_mode="smart",
        union_realization="validation",
    ):
        pass

    class Child(Base):
        value: int

        @pydantic.field_validator("value")
        @classmethod
        def validate_value(cls, value: int, info: pydantic.ValidationInfo) -> int:
            if info.context is None:
                return value
            return value + ty.cast("dict[str, int]", info.context)["offset"]

    class Model(pydantic.BaseModel):
        value: dynapydantic.Polymorphic[Base]

    assert Model.model_validate(
        {"value": {"value": 2}}, context={"offset": 3}
    ).value == Child(value=5)


@pytest.mark.parametrize(
    ("model_cfg", "data", "error_match"),
    [
        pytest.param(
            {"strict": True},
            {"value": {"value": "2"}},
            "value",
            id="strict",
        ),
        pytest.param(
            {"extra": "forbid"},
            {"value": {"value": 2, "unexpected": True}},
            "unexpected",
            marks=[
                pytest.mark.xfail(
                    pydantic_le((2, 12, 0)),
                    reason="TypeAdapter's didn't gain support for extra until 2.12",
                )
            ],
            id="extra",
        ),
    ],
)
def test_validation_time_adapter_forwards_model_config(
    model_cfg: dict[str, ty.Any],
    data: dict[str, ty.Any],
    error_match: str,
) -> None:
    """Selected outer-model config is honored by the dynamic adapter."""

    class Base(
        dynapydantic.SubclassTrackingModel,
        union_mode="smart",
        union_realization="validation",
    ):
        pass

    class Child(Base):
        value: int

    class Model(pydantic.BaseModel):
        model_config = pydantic.ConfigDict(**model_cfg)
        value: dynapydantic.Polymorphic[Base]

    with pytest.raises(pydantic.ValidationError, match=error_match):
        Model.model_validate(data)


def test_validation_time_adapter_forwards_from_attributes() -> None:
    """The outer model's from-attributes setting reaches the adapter."""

    class Base(
        dynapydantic.SubclassTrackingModel,
        union_mode="smart",
        union_realization="validation",
    ):
        pass

    class Child(Base):
        value: int

    class Input:
        value = 7

    class Model(pydantic.BaseModel):
        model_config = pydantic.ConfigDict(from_attributes=True)
        value: dynapydantic.Polymorphic[Base]

    assert Model.model_validate({"value": Input()}).value == Child(value=7)


@pytest.mark.xfail(
    pydantic_lt((2, 11, 0)),
    reason="TypeAdapter's didn't support alias config before 2.11.0",
)
def test_validation_time_adapter_forwards_alias_configuration() -> None:
    """Alias and field-name settings reach the realized subclass."""

    class Base(
        dynapydantic.SubclassTrackingModel,
        union_mode="smart",
        union_realization="validation",
    ):
        pass

    class Child(Base):
        inner: int = pydantic.Field(validation_alias="raw_value")

    class Model(pydantic.BaseModel):
        model_config = pydantic.ConfigDict(
            validate_by_alias=False,
            validate_by_name=True,
        )
        outer: dynapydantic.Polymorphic[Base]

    assert Model.model_validate({"outer": {"inner": 7}}).outer == Child(raw_value=7)
    with pytest.raises(pydantic.ValidationError, match="raw_value"):
        Model.model_validate({"outer": {"raw_value": 7}})


def test_validation_time_adapter_strict_json_validation() -> None:
    """Test type coercions for a strict model through JSON"""

    class Base(
        dynapydantic.SubclassTrackingModel,
        discriminator_field="kind",
        union_realization="validation",
        strict=True,
    ):
        value: int

    class Child(Base):
        kind: ty.Literal["child"] = "child"
        file_path: Path | None = None

    class Model(pydantic.BaseModel, strict=True):
        data: dynapydantic.Polymorphic[Base]

    # Easy path, should not raise
    model = Model(data=Child(value=1, file_path=Path("/foo/bar")))

    json_str = model.model_dump_json(round_trip=True)
    model_rt = Model.model_validate_json(json_str)
    assert model == model_rt


def test_validation_time_adapter_runtime_strict_json_validation() -> None:
    """Test type coercions for a strict model through JSON (runtime)"""

    class Base(
        dynapydantic.SubclassTrackingModel,
        discriminator_field="kind",
        union_realization="validation",
    ):
        value: int

    class Child(Base):
        kind: ty.Literal["child"] = "child"
        file_path: Path | None = None

    class Model(pydantic.BaseModel):
        data: dynapydantic.Polymorphic[Base]

    # Easy path, should not raise
    model = Model(data=Child(value=1, file_path=Path("/foo/bar")))

    json_str = model.model_dump_json(round_trip=True)
    model_rt = Model.model_validate_json(json_str, strict=True)
    assert model == model_rt

    with pytest.raises(pydantic.ValidationError, match="value"):
        Model.model_validate_json('{"data": {"value": "1"}}', strict=True)


@pytest.mark.parametrize(
    "mode",
    [
        pytest.param("validation", id="validation"),
        pytest.param("serialization", id="serialization"),
    ],
)
@pytest.mark.parametrize(
    "tg_kwargs",
    [
        pytest.param({"discriminator_field": "kind"}, id="discriminated"),
        pytest.param({"union_mode": "smart"}, id="smart"),
        pytest.param({"union_mode": "left_to_right"}, id="left-to-right"),
    ],
)
def test_validation_time_json_schema_empty_group(
    mode: ty.Literal["validation", "serialization"],
    tg_kwargs: dict[str, ty.Any],
) -> None:
    """An empty validation-time group emits the unsatisfiable schema."""

    class EmptyBase(
        dynapydantic.SubclassTrackingModel,
        union_realization="validation",
        **tg_kwargs,
    ):
        pass

    class Model(pydantic.BaseModel):
        required: dynapydantic.Polymorphic[EmptyBase]
        optional: dynapydantic.Polymorphic[EmptyBase] | None = None
        described: dynapydantic.Polymorphic[EmptyBase] = pydantic.Field(
            description="Plugin hook"
        )

    schema = Model.model_json_schema(mode=mode)
    assert schema["properties"]["required"] == {
        "not": {},
        "title": "Required",
    }
    assert schema["properties"]["optional"] == {
        "anyOf": [{"not": {}}, {"type": "null"}],
        "default": None,
        "title": "Optional",
    }
    assert schema["properties"]["described"] == {
        "description": "Plugin hook",
        "not": {},
        "title": "Described",
    }


@pytest.mark.parametrize(
    "mode",
    [
        pytest.param("validation", id="validation"),
        pytest.param("serialization", id="serialization"),
    ],
)
def test_validation_time_json_schema_empty_group_in_union(
    mode: ty.Literal["validation", "serialization"],
) -> None:
    """Models with empty polymorphic fields are not dropped from enclosing unions."""

    class EmptyPool(
        dynapydantic.SubclassTrackingModel,
        discriminator_field="type",
        union_realization="validation",
    ):
        pass

    class RunnerWithEmpty(pydantic.BaseModel):
        kind: ty.Literal["with_empty"] = "with_empty"
        sandbox_pool: dynapydantic.Polymorphic[EmptyPool] | None = None

    class OtherRunner(pydantic.BaseModel):
        kind: ty.Literal["other"] = "other"
        value: int = 1

    class DiscriminatedWrapper(pydantic.BaseModel):
        runner: ty.Annotated[
            RunnerWithEmpty | OtherRunner,
            pydantic.Field(discriminator="kind"),
        ]

    class PlainWrapper(pydantic.BaseModel):
        runner: RunnerWithEmpty | OtherRunner

    disc_schema = DiscriminatedWrapper.model_json_schema(mode=mode)
    assert "RunnerWithEmpty" in disc_schema["$defs"]
    assert "OtherRunner" in disc_schema["$defs"]
    runner_schema = disc_schema["properties"]["runner"]
    assert runner_schema["discriminator"] == {
        "propertyName": "kind",
        "mapping": {
            "with_empty": "#/$defs/RunnerWithEmpty",
            "other": "#/$defs/OtherRunner",
        },
    }
    assert {"$ref": "#/$defs/RunnerWithEmpty"} in runner_schema["oneOf"]
    assert {"$ref": "#/$defs/OtherRunner"} in runner_schema["oneOf"]
    assert disc_schema["$defs"]["RunnerWithEmpty"]["properties"]["sandbox_pool"] == {
        "anyOf": [{"not": {}}, {"type": "null"}],
        "default": None,
        "title": "Sandbox Pool",
    }

    plain_schema = PlainWrapper.model_json_schema(mode=mode)
    assert "RunnerWithEmpty" in plain_schema["$defs"]
    assert "OtherRunner" in plain_schema["$defs"]
    assert {"$ref": "#/$defs/RunnerWithEmpty"} in plain_schema["properties"]["runner"][
        "anyOf"
    ]
    assert {"$ref": "#/$defs/OtherRunner"} in plain_schema["properties"]["runner"][
        "anyOf"
    ]


def test_validation_time_json_schema_empty_then_registered() -> None:
    """Schema updates from unsatisfiable to concrete once subclasses register."""

    class Pool(
        dynapydantic.SubclassTrackingModel,
        discriminator_field="type",
        union_realization="validation",
    ):
        pass

    class RunnerWithPool(pydantic.BaseModel):
        kind: ty.Literal["with_pool"] = "with_pool"
        pool: dynapydantic.Polymorphic[Pool] | None = None

    class OtherRunner(pydantic.BaseModel):
        kind: ty.Literal["other"] = "other"

    class Wrapper(pydantic.BaseModel):
        runner: ty.Annotated[
            RunnerWithPool | OtherRunner,
            pydantic.Field(discriminator="kind"),
        ]

    # Before any subclass is registered
    empty_direct = RunnerWithPool.model_json_schema()
    assert empty_direct["properties"]["pool"] == {
        "anyOf": [{"not": {}}, {"type": "null"}],
        "default": None,
        "title": "Pool",
    }

    # Register one subclass
    class LocalPool(Pool):
        type: ty.Literal["local"] = "local"
        size: int = 4

    one_direct = RunnerWithPool.model_json_schema()
    pool_any_of = one_direct["properties"]["pool"]["anyOf"]
    assert {"not": {}} not in pool_any_of
    assert {"type": "null"} in pool_any_of
    assert any(
        branch.get("title") == "LocalPool" or branch == {"$ref": "#/$defs/LocalPool"}
        for branch in pool_any_of
    )

    # Register a second subclass
    class RemotePool(Pool):
        type: ty.Literal["remote"] = "remote"
        endpoint: str

    two_wrapper = Wrapper.model_json_schema()
    assert "LocalPool" in two_wrapper["$defs"]
    assert "RemotePool" in two_wrapper["$defs"]
    pool_prop = two_wrapper["$defs"]["RunnerWithPool"]["properties"]["pool"]
    disc_branch = next(b for b in pool_prop["anyOf"] if "discriminator" in b)
    assert disc_branch["discriminator"] == {
        "propertyName": "type",
        "mapping": {
            "local": "#/$defs/LocalPool",
            "remote": "#/$defs/RemotePool",
        },
    }
