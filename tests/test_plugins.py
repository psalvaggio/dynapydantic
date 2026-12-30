"""Test the plugin functionality"""

# ruff: noqa: PLC0415

import importlib.metadata
import math
import pathlib
import sys
import threading
import types
import typing as ty
import warnings
from collections.abc import Callable
from functools import cache
from unittest.mock import patch

import pydantic
import pytest

import dynapydantic


def setup_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that the plugin example works"""
    d = pathlib.Path(__file__).parent
    # Put our example into the PYTHONPATH
    for pkg in ("base-package", "animal-plugins", "shape-plugins"):
        monkeypatch.syspath_prepend(d / "example" / pkg)

    # Mock out the entrypoints that are in the pyproject.toml's
    animal_ep = importlib.metadata.EntryPoint(
        name="animal-plugins",
        value="animal_plugins",
        group="animal.plugins",
    )
    shape_ep = importlib.metadata.EntryPoint(
        name="shape-plugins",
        value="shape_plugins.registration:register_models",
        group="shape.plugins",
    )

    with patch("importlib.metadata.entry_points") as mock_entry_points:

        class MockEps:
            def select(self, group: str) -> list[importlib.metadata.EntryPoint]:
                match group:
                    case "animal.plugins":
                        return [animal_ep]
                    case "shape.plugins":
                        return [shape_ep]
                return []

        mock_entry_points.return_value = MockEps()

        # import while the mocks are in place
        import base_package  # noqa: F401


@pytest.mark.parametrize(
    ("animal_json", "result"),
    [
        ('{"type": "Cat", "name": "Kitty"}', "Kitty says meow"),
        ('{"type": "Dog", "bark_volume": 100}', "WOOF"),
        ('{"type": "Horse"}', "neigh"),
    ],
)
def test_animal_subclasses(
    animal_json: str,
    result: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that the plugin example works"""
    setup_env(monkeypatch)

    import base_package

    class Parse(pydantic.RootModel):
        root: dynapydantic.Polymorphic[base_package.Animal]

    x = Parse.model_validate_json(animal_json).root
    assert x.speak() == result


@pytest.mark.parametrize(
    ("shape_json", "result"),
    [
        ('{"type": "Rect", "width": 5, "length": 10}', 50),
        ('{"type": "Square", "side": 5}', 25),
        ('{"type": "Circle", "radius": 1}', math.pi),
        ('{"type": "Triangle", "base": 5, "height": 4}', 10),
    ],
)
def test_shape_subclasses(
    shape_json: str,
    result: float,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test that the plugin example works"""
    setup_env(monkeypatch)

    import base_package

    class Parse(pydantic.RootModel):
        root: dynapydantic.Polymorphic[base_package.Shape]

    x = Parse.model_validate_json(shape_json).root
    assert x.area() == pytest.approx(result, abs=1e-10)


def test_json_schemas(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test that JSON schemas can be generated"""
    setup_env(monkeypatch)

    import base_package

    class Model(pydantic.BaseModel):
        animal: dynapydantic.Polymorphic[base_package.Animal]
        shape: dynapydantic.Polymorphic[base_package.Shape]

    schema = Model.model_json_schema()
    animals = {x["$ref"] for x in schema["properties"]["animal"]["oneOf"]}
    assert animals == {f"#/$defs/{x}" for x in ("Cat", "Dog", "Horse")}
    shapes = {x["$ref"] for x in schema["properties"]["shape"]["oneOf"]}
    assert shapes == {
        f"#/$defs/{x}" for x in ("Circle", "Rectangle", "Square", "Triangle")
    }


# ------ load_plugins(onfail=...) ----------------------------------------------

TrackingBase = type[dynapydantic.SubclassTrackingModel]


class _FakeEntryPoint:
    """Minimal stand-in for importlib.metadata.EntryPoint"""

    def __init__(
        self,
        name: str,
        loader: Callable[[], ty.Any],
        *,
        module: str | None = None,
        value: str | None = None,
    ) -> None:
        self.name = name
        self.module = module or f"demo_{name}"
        self.value = value or f"{self.module}:{name}"
        self._loader = loader

    def load(self) -> ty.Any:  # noqa: ANN401
        """Run the plugin loader"""
        return self._loader()


def _set_entry_points(
    monkeypatch: pytest.MonkeyPatch,
    eps: list[_FakeEntryPoint | importlib.metadata.EntryPoint],
) -> None:
    """Install `eps` as the entry points of the "test.plugins" group"""
    for ep in eps:
        if isinstance(ep, _FakeEntryPoint):
            monkeypatch.setitem(sys.modules, ep.module, types.ModuleType(ep.module))

    class _AllEntryPoints:
        def select(
            self, group: str
        ) -> list[_FakeEntryPoint | importlib.metadata.EntryPoint]:
            return eps if group == "test.plugins" else []

    monkeypatch.setattr(importlib.metadata, "entry_points", _AllEntryPoints)


def _patch_entry_points(
    monkeypatch: pytest.MonkeyPatch,
    plugins: dict[str, Callable[[], None]],
    names: list[str],
) -> None:
    """Make `names` (in order) the entry points of the "test.plugins" group"""
    _set_entry_points(
        monkeypatch, [_FakeEntryPoint(name, plugins[name]) for name in names]
    )


@pytest.fixture
def tracking_base() -> TrackingBase:
    """Make a fresh SubclassTrackingModel base with a test plugin entry point"""

    class Base(
        dynapydantic.SubclassTrackingModel,
        discriminator_field="kind",
        discriminator_value_generator=lambda cls: cls.__name__.lower(),
        plugin_entry_point="test.plugins",
    ):
        pass

    return Base


def _standard_plugins(base: TrackingBase) -> dict[str, Callable[[], None]]:
    """Fake plugin bodies, cached to mimic entry point imports."""

    def model(name: str, module: str) -> None:
        pydantic.create_model(name, __base__=base, __module__=module)

    @cache
    def good() -> None:
        model("Good", "demo_good")

    @cache
    def crash() -> None:
        msg = "missing optional dependency"
        raise ImportError(msg)

    @cache
    def bad_registration() -> None:
        msg = "plugin author mistake"
        raise dynapydantic.RegistrationError(msg)

    @cache
    def partial() -> None:
        model("Partial", "demo_partial")
        _ = base.__DYNAPYDANTIC__.type_adapter
        msg = "crash after registering Partial"
        raise RuntimeError(msg)

    @cache
    def duplicate() -> None:
        model("Other", "demo_duplicate")
        model("Good", "demo_duplicate")

    @cache
    def after() -> None:
        model("After", "demo_after")

    plugins = [
        good,
        crash,
        bad_registration,
        partial,
        duplicate,
        after,
    ]
    return {plugin.__name__: plugin for plugin in plugins}


def _load(
    base: TrackingBase,
    monkeypatch: pytest.MonkeyPatch,
    names: list[str],
    *,
    onfail: ty.Literal["raise", "warn"] = "raise",
    plugins: dict[str, Callable[[], None]] | None = None,
) -> None:
    """Patch the entry points to `names` (in order) and run load_plugins"""
    _patch_entry_points(monkeypatch, plugins or _standard_plugins(base), names)
    dynapydantic.load_plugins(base, onfail=onfail)


def test_load_plugins_invalid_onfail(tracking_base: TrackingBase) -> None:
    """An unrecognized onfail value fails fast with ConfigurationError"""
    with pytest.raises(dynapydantic.ConfigurationError, match="invalid onfail"):
        dynapydantic.load_plugins(
            tracking_base,
            onfail="bogus",  # type: ignore[bad-argument-type, ty:invalid-argument-type]
        )


def test_load_plugins_raise_aborts_on_first_crash(
    tracking_base: TrackingBase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The default onfail="raise" propagates the error and stops discovery"""
    with pytest.raises(ImportError, match="missing optional dependency"):
        _load(tracking_base, monkeypatch, ["crash", "good"])
    assert tracking_base.__DYNAPYDANTIC__.models == {}


def test_load_plugins_onfail_warn_continues(
    tracking_base: TrackingBase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Failing or malformed plugins warn and later plugins still run"""
    plugins = _standard_plugins(tracking_base)

    def malformed() -> ty.NoReturn:
        msg = "Invalid object reference"
        raise ValueError(msg)

    eps: list[_FakeEntryPoint | importlib.metadata.EntryPoint] = [
        _FakeEntryPoint("good", plugins["good"]),
        _FakeEntryPoint("crash", plugins["crash"]),
        _FakeEntryPoint("bad_registration", plugins["bad_registration"]),
        _FakeEntryPoint("malformed", malformed, value="not valid!"),
        _FakeEntryPoint("after", plugins["after"]),
    ]
    _set_entry_points(monkeypatch, eps)
    with pytest.warns(
        dynapydantic.DynapydanticPluginLoadWarning,
        match=r'Plugin ".*" \(.*\) of tracking group',
    ) as record:
        dynapydantic.load_plugins(tracking_base, onfail="warn")

    assert all(
        warning.category is dynapydantic.DynapydanticPluginLoadWarning
        for warning in record
    )
    failed = [str(w.message).split("(")[1].split(")")[0] for w in record]
    assert failed == [
        "demo_crash:crash",
        "demo_bad_registration:bad_registration",
        "not valid!",
    ]
    assert set(tracking_base.__DYNAPYDANTIC__.models) == {"good", "after"}


def test_load_plugins_onfail_warn_keeps_partial_registration(
    tracking_base: TrackingBase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed plugin's registrations remain after warning"""
    plugins = _standard_plugins(tracking_base)
    with pytest.warns(dynapydantic.DynapydanticPluginLoadWarning, match="demo_partial"):
        _load(
            tracking_base,
            monkeypatch,
            ["partial", "after"],
            onfail="warn",
            plugins=plugins,
        )

    group = tracking_base.__DYNAPYDANTIC__
    assert set(group.models) == {"partial", "after"}
    assert (
        group.type_adapter.validate_python({"kind": "partial"}).__class__.__name__
        == "Partial"
    )


def test_load_plugins_onfail_warn_leaves_plugin_side_effects(
    tracking_base: TrackingBase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Warn mode does not try to undo registrations or import side effects"""
    monkeypatch.setitem(
        sys.modules, "third_party_lib", types.ModuleType("third_party_lib")
    )

    @cache
    def ns_good() -> None:
        pydantic.create_model("Good", __base__=tracking_base, __module__="myns.good")

    @cache
    def ns_bad() -> None:
        ns_good()  # healthy sibling plugin in the same namespace package
        pydantic.create_model(
            "External", __base__=tracking_base, __module__="third_party_lib"
        )
        pydantic.create_model("Broken", __base__=tracking_base, __module__="broken_dep")
        pydantic.create_model("Bad", __base__=tracking_base, __module__="myns.bad")
        msg = "crash after importing other modules"
        raise ImportError(msg)

    _set_entry_points(
        monkeypatch,
        [
            _FakeEntryPoint("bad", ns_bad, module="myns.bad"),
            _FakeEntryPoint("good", ns_good, module="myns.good"),
        ],
    )
    with pytest.warns(dynapydantic.DynapydanticPluginLoadWarning, match="myns.bad"):
        dynapydantic.load_plugins(tracking_base, onfail="warn")
    assert set(tracking_base.__DYNAPYDANTIC__.models) == {
        "good",
        "external",
        "broken",
        "bad",
    }


def test_load_plugins_onfail_warn_keeps_child_plugin_partial_registration(
    tracking_base: TrackingBase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed child plugin's registration remains in the tracking group"""

    def parent() -> None:
        pydantic.create_model("Parent", __base__=tracking_base, __module__="pkg")

    def child() -> None:
        pydantic.create_model("Child", __base__=tracking_base, __module__="pkg.sub")
        msg = "plugin failed"
        raise RuntimeError(msg)

    _set_entry_points(
        monkeypatch,
        [
            _FakeEntryPoint("parent", parent, module="pkg"),
            _FakeEntryPoint("child", child, module="pkg.sub"),
        ],
    )
    with pytest.warns(dynapydantic.DynapydanticPluginLoadWarning, match="pkg.sub"):
        dynapydantic.load_plugins(tracking_base, onfail="warn")

    assert set(tracking_base.__DYNAPYDANTIC__.models) == {"parent", "child"}


def test_load_plugins_onfail_warn_duplicate_value_raises(
    tracking_base: TrackingBase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A duplicate registration raises, even when plugin failures are warnings"""
    with pytest.raises(
        dynapydantic.DuplicateDiscriminatorValueError, match="identifier"
    ):
        _load(
            tracking_base,
            monkeypatch,
            ["good", "duplicate", "after"],
            onfail="warn",
        )
    assert set(tracking_base.__DYNAPYDANTIC__.models) == {"good", "other"}


@pytest.mark.parametrize(
    "use_free_function",
    [
        pytest.param(False, id="tg-method"),
        pytest.param(True, id="free-func"),
    ],
)
def test_load_plugins_onfail_warn_plain_tracking_group(
    monkeypatch: pytest.MonkeyPatch,
    use_free_function: bool,
) -> None:
    """Warnings point to either public API caller and keep partial registration"""
    group = dynapydantic.TrackingGroup(
        name="test", discriminator_field="kind", plugin_entry_point="test.plugins"
    )

    def partial() -> None:
        group.register("half")(pydantic.create_model("Half", __module__="demo_partial"))
        msg = "crash after registering Half"
        raise RuntimeError(msg)

    _patch_entry_points(monkeypatch, {"partial": partial}, ["partial"])
    if use_free_function:
        with pytest.warns(
            dynapydantic.DynapydanticPluginLoadWarning, match="demo_partial"
        ) as record:
            dynapydantic.load_plugins(group, onfail="warn")
    else:
        with pytest.warns(
            dynapydantic.DynapydanticPluginLoadWarning, match="demo_partial"
        ) as record:
            group.load_plugins(onfail="warn")

    expected_filename = __file__
    if use_free_function and sys.version_info < (3, 12):
        expected_filename = str(  # type: ignore[inactive-code]
            pathlib.Path(dynapydantic.__file__).with_name("free_funcs.py")
        )
    assert pathlib.Path(record[0].filename) == pathlib.Path(expected_filename)
    assert set(group.models) == {"half"}


@pytest.mark.parametrize("onfail", ["raise", "warn"])
def test_load_plugins_attempts_each_entry_point_once(
    tracking_base: TrackingBase,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: pathlib.Path,
    onfail: ty.Literal["raise", "warn"],
) -> None:
    """A failed real module and successful plugin are each attempted once"""
    context = types.ModuleType("plugin_test_context")
    state: list[str] = []
    context.base = tracking_base  # type: ignore[missing-attribute, ty:missing-attribute]
    context.calls = state  # type: ignore[missing-attribute, ty:missing-attribute]
    monkeypatch.setitem(sys.modules, context.__name__, context)
    monkeypatch.delitem(sys.modules, "real_broken_plugin", raising=False)
    monkeypatch.delitem(sys.modules, "real_good_plugin", raising=False)
    monkeypatch.syspath_prepend(tmp_path)

    (tmp_path / "real_broken_plugin.py").write_text(
        "from plugin_test_context import base\n"
        "import pydantic\n"
        "pydantic.create_model('Partial', __base__=base, __module__=__name__)\n"
        "raise ImportError('broken after registration')\n"
    )
    (tmp_path / "real_good_plugin.py").write_text(
        "from plugin_test_context import calls\n"
        "def load():\n"
        "    calls.append('called')\n"
        "    return None\n"
    )
    _set_entry_points(
        monkeypatch,
        [
            importlib.metadata.EntryPoint(
                name="broken", value="real_broken_plugin", group="test.plugins"
            ),
            importlib.metadata.EntryPoint(
                name="good", value="real_good_plugin:load", group="test.plugins"
            ),
        ],
    )

    if onfail == "warn":
        with pytest.warns(dynapydantic.DynapydanticPluginLoadWarning):
            dynapydantic.load_plugins(tracking_base, onfail=onfail)
    else:
        with pytest.raises(ImportError, match="broken after registration"):
            dynapydantic.load_plugins(tracking_base, onfail=onfail)
    with warnings.catch_warnings(record=True) as record:
        dynapydantic.load_plugins(tracking_base, onfail="warn")

    assert record == []
    assert state == ["called"]
    assert set(tracking_base.__DYNAPYDANTIC__.models) == {"partial"}


def test_load_plugins_reraises_cached_failure_in_raise_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A cached failure is re-raised when a later call uses raise mode."""
    group = dynapydantic.TrackingGroup(
        name="test", discriminator_field="kind", plugin_entry_point="test.plugins"
    )
    calls = 0

    def fail() -> None:
        nonlocal calls
        calls += 1
        msg = "plugin failure"
        raise RuntimeError(msg)

    _set_entry_points(monkeypatch, [_FakeEntryPoint("broken", fail)])

    with pytest.warns(
        dynapydantic.DynapydanticPluginLoadWarning, match="plugin failure"
    ):
        group.load_plugins(onfail="warn")

    with pytest.raises(RuntimeError, match="plugin failure"):
        group.load_plugins()

    assert calls == 1


def test_concurrent_load_plugins_waits_for_in_progress_plugin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A concurrent caller waits until plugin registration has completed."""
    group = dynapydantic.TrackingGroup(
        name="test", discriminator_field="kind", plugin_entry_point="test.plugins"
    )
    plugin_started = threading.Event()
    finish_plugin = threading.Event()
    second_call_started = threading.Event()
    second_call_finished = threading.Event()

    def load_plugin() -> None:
        plugin_started.set()
        assert finish_plugin.wait(timeout=5)

        class PluginModel(pydantic.BaseModel):
            kind: ty.Literal["plugin"] = "plugin"

        group.register_model(PluginModel)

    _set_entry_points(monkeypatch, [_FakeEntryPoint("slow", load_plugin)])

    first = threading.Thread(target=group.load_plugins)

    def load_from_second_thread() -> None:
        second_call_started.set()
        group.load_plugins()
        second_call_finished.set()

    second = threading.Thread(target=load_from_second_thread)
    first.start()
    try:
        assert plugin_started.wait(timeout=5)
        second.start()
        assert second_call_started.wait(timeout=5)
        assert not second_call_finished.wait(timeout=0.1)
    finally:
        finish_plugin.set()
        first.join(timeout=5)
        if second.ident is not None:
            second.join(timeout=5)

    assert not first.is_alive()
    assert not second.is_alive()
    assert second_call_finished.is_set()
    assert set(group.models) == {"plugin"}


def test_load_plugins_onfail_warn_keeps_partial_hierarchy_registration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failure after a base registration leaves that registration in place"""

    class Root(
        dynapydantic.SubclassTrackingModel,
        discriminator_field="kind",
        plugin_entry_point="test.plugins",
    ):
        pass

    class Mid(Root, exclude_from_union=True, union_mode="smart"):
        pass

    def broken() -> None:
        # Registers in Mid (smart union), then fails on Root (no discriminator).
        pydantic.create_model("Broken", __base__=Mid, __module__="demo_broken")

    _patch_entry_points(monkeypatch, {"broken": broken}, ["broken"])
    with pytest.warns(dynapydantic.DynapydanticPluginLoadWarning, match="demo_broken"):
        dynapydantic.load_plugins(Root, onfail="warn")
    assert Root.__DYNAPYDANTIC__.models == {}
    assert len(Mid.__DYNAPYDANTIC__.models) == 1
