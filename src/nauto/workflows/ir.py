"""The workflow intermediate representation (IR).

Every declarative format (JSON, XML, CSV) compiles into the same
immutable, validated objects defined here:

* a :class:`Workflow` is a named, ordered tuple of steps plus default variables;
* each step is one of the ``BaseStep`` subclasses below, discriminated by its ``action``.

The IR is plain data: it never references a browser. Fields annotated with
:data:`TEMPLATED` may contain ``${variable}`` references that the executor resolves just
before the step runs (see :mod:`nauto.workflows.template`). All durations are in **seconds**.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated, Any, ClassVar, Final, Literal, Self, get_args, get_origin

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    TypeAdapter,
    model_validator,
)

__all__ = [
    "ACTIONS",
    "ALIASES",
    "TEMPLATED",
    "Back",
    "BaseStep",
    "Check",
    "Clear",
    "Click",
    "Dispatch",
    "DoubleClick",
    "Drag",
    "DragAndDrop",
    "Extract",
    "Fill",
    "Focus",
    "Forward",
    "Goto",
    "Hover",
    "KeyDown",
    "KeyUp",
    "Log",
    "MouseDown",
    "MouseMove",
    "MouseUp",
    "Press",
    "Reload",
    "Screenshot",
    "Scroll",
    "SelectOption",
    "SetVariable",
    "Sleep",
    "Snapshot",
    "Step",
    "TypeText",
    "Uncheck",
    "WaitFor",
    "WaitForLoadState",
    "WaitForUrl",
    "Workflow",
    "action_name",
    "dump_workflow",
    "templated_fields",
]


class _TemplatedMarker:
    """Annotation marker for string fields that accept ``${variable}`` references."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "TEMPLATED"


TEMPLATED: Final = _TemplatedMarker()

MAX_TEXT_LENGTH: Final = 100_000

# ------------------------------------------------------------------ field types
Text = Annotated[str, StringConstraints(max_length=MAX_TEXT_LENGTH), TEMPLATED]
Selector = Annotated[str, StringConstraints(min_length=1, max_length=4_096), TEMPLATED]
Url = Annotated[str, StringConstraints(min_length=1, max_length=8_192), TEMPLATED]
KeyName = Annotated[str, StringConstraints(min_length=1, max_length=64), TEMPLATED]
ArtifactName = Annotated[str, StringConstraints(min_length=1, max_length=100), TEMPLATED]
VariableName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")]
AttributeName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z_:][A-Za-z0-9_:.-]{0,127}$")]
EventName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_:.-]{0,63}$")]
Seconds = Annotated[float, Field(gt=0, le=3_600)]
Coordinate = Annotated[float, Field(ge=-100_000, le=100_000)]
MoveSteps = Annotated[int, Field(ge=1, le=100)]

WaitUntil = Literal["load", "domcontentloaded", "networkidle", "commit"]
LoadState = Literal["load", "domcontentloaded", "networkidle"]
ElementState = Literal["attached", "detached", "visible", "hidden"]
MouseButton = Literal["left", "right", "middle"]
LogLevel = Literal["debug", "info", "warning", "error"]
Modifier = Literal["Alt", "Control", "ControlOrMeta", "Meta", "Shift"]


def _split_modifiers(value: object) -> object:
    """Accept ``"Shift+Control"`` / ``"Shift,Control"`` from text formats."""
    if isinstance(value, str):
        return tuple(part.strip() for part in re.split(r"[+,]", value) if part.strip())
    return value


def _parse_json_object(value: object) -> object:
    """Accept a JSON object encoded as a string (XML attributes, CSV cells)."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except json.JSONDecodeError as exc:
            raise ValueError(f"expected a JSON object: {exc.msg}") from None
    return value


Modifiers = Annotated[tuple[Modifier, ...], BeforeValidator(_split_modifiers)]
JsonScalar = str | int | float | bool | None
EventInit = Annotated[
    dict[Annotated[str, StringConstraints(min_length=1, max_length=64)], JsonScalar],
    BeforeValidator(_parse_json_object),
    Field(max_length=32),
]


# ------------------------------------------------------------------ base step
class BaseStep(BaseModel):
    """Fields shared by every step."""

    model_config = ConfigDict(frozen=True, extra="forbid", use_attribute_docstrings=True)

    positional: ClassVar[tuple[str, ...]] = ()
    """Positional parameter order for the CSV ``target``/``value`` columns.

    A trailing ``?`` marks an optional *leading* parameter that is only filled when more
    positional arguments are given than there are required ones (``press("Enter")`` vs
    ``press("#q", "Enter")``).
    """
    body: ClassVar[str | None] = None
    """Field filled from an XML element's text content."""
    uses_browser: ClassVar[bool] = True
    """False for steps the executor handles without touching the page."""

    label: Annotated[str, StringConstraints(max_length=200)] | None = None
    """Human-readable name shown in reports."""
    timeout: Seconds | None = None
    """Seconds to wait for this step (default: the runner's step/navigation timeout)."""
    optional: bool = False
    """When true a failure is recorded as `ignored` and the workflow continues."""
    retries: Annotated[int, Field(ge=0, le=10)] = 0
    """Extra attempts after a failure, for steps known to be flaky."""


class _PointerStep(BaseStep):
    """A click aimed at an element (optionally offset) or at page coordinates."""

    positional = ("selector",)

    selector: Selector | None = None
    """Element to target. Omit to click at page coordinates `x`, `y`."""
    x: Coordinate | None = None
    """With a selector: offset from the element's top-left corner; otherwise a page coordinate."""
    y: Coordinate | None = None
    """Vertical counterpart of `x`."""
    button: MouseButton = "left"
    """Mouse button: left, right or middle."""
    modifiers: Modifiers = ()
    """Keys held during the click, e.g. `Shift+Control`."""

    @model_validator(mode="after")
    def _check_target(self) -> Self:
        if (self.x is None) != (self.y is None):
            raise ValueError("x and y must be given together")
        if self.selector is None and self.x is None:
            raise ValueError("give a selector, or x and y page coordinates")
        return self


# ------------------------------------------------------------------ navigation
class Goto(BaseStep):
    """Navigate to a URL (subject to the network policy)."""

    positional = ("url",)
    action: Literal["goto"] = "goto"
    url: Url
    """Absolute URL to open."""
    wait_until: WaitUntil = "load"
    """Navigation milestone to wait for: commit, domcontentloaded, load or networkidle."""


class Reload(BaseStep):
    """Reload (refresh) the current page."""

    action: Literal["reload"] = "reload"
    wait_until: WaitUntil = "load"
    """Navigation milestone to wait for."""


class Back(BaseStep):
    """Go back one entry in the session history."""

    action: Literal["back"] = "back"
    wait_until: WaitUntil = "load"
    """Navigation milestone to wait for."""


class Forward(BaseStep):
    """Go forward one entry in the session history."""

    action: Literal["forward"] = "forward"
    wait_until: WaitUntil = "load"
    """Navigation milestone to wait for."""


# ------------------------------------------------------------------ mouse
class Click(_PointerStep):
    """Click an element (left, right or middle button) or a page coordinate."""

    action: Literal["click"] = "click"
    click_count: Annotated[int, Field(ge=1, le=3)] = 1
    """Number of clicks (2 = double, 3 = triple)."""


class DoubleClick(_PointerStep):
    """Double-click an element or a page coordinate."""

    action: Literal["double_click"] = "double_click"


class Hover(BaseStep):
    """Move the mouse over an element."""

    positional = ("selector",)
    action: Literal["hover"] = "hover"
    selector: Selector
    """Element to hover."""
    x: Coordinate | None = None
    """Offset from the element's top-left corner (requires `y`)."""
    y: Coordinate | None = None
    """Vertical offset (requires `x`)."""
    modifiers: Modifiers = ()
    """Keys held while hovering."""

    @model_validator(mode="after")
    def _check_offset(self) -> Self:
        if (self.x is None) != (self.y is None):
            raise ValueError("x and y must be given together")
        return self


class MouseMove(BaseStep):
    """Move the mouse to page (viewport) coordinates."""

    positional = ("x", "y")
    action: Literal["mouse_move"] = "mouse_move"
    x: Coordinate
    """Horizontal viewport coordinate."""
    y: Coordinate
    """Vertical viewport coordinate."""
    steps: MoveSteps = 1
    """Intermediate mousemove events to emit."""


class MouseDown(BaseStep):
    """Press a mouse button (over an element if given) without releasing it."""

    positional = ("selector",)
    action: Literal["mouse_down"] = "mouse_down"
    selector: Selector | None = None
    """Element to move over first; omit to press at the current position."""
    button: MouseButton = "left"
    """Mouse button."""


class MouseUp(BaseStep):
    """Release a mouse button (over an element if given)."""

    positional = ("selector",)
    action: Literal["mouse_up"] = "mouse_up"
    selector: Selector | None = None
    """Element to move over first; omit to release at the current position."""
    button: MouseButton = "left"
    """Mouse button."""


class Drag(BaseStep):
    """Drag an element by a pixel offset (press, move, release)."""

    positional = ("selector", "dx", "dy")
    action: Literal["drag"] = "drag"
    selector: Selector
    """Element to drag (grabbed at its centre)."""
    dx: Coordinate
    """Horizontal distance in pixels."""
    dy: Coordinate
    """Vertical distance in pixels."""
    steps: MoveSteps = 10
    """Intermediate mousemove events during the drag."""


class DragAndDrop(BaseStep):
    """Drag one element onto another (fires HTML5 drag-and-drop events)."""

    positional = ("source", "target")
    action: Literal["drag_and_drop"] = "drag_and_drop"
    source: Selector
    """Element to drag."""
    target: Selector
    """Element to drop onto."""
    steps: MoveSteps = 5
    """Intermediate mousemove events during the drag."""


class Scroll(BaseStep):
    """Scroll an element into view, or scroll the page with the mouse wheel."""

    positional = ("selector",)
    action: Literal["scroll"] = "scroll"
    selector: Selector | None = None
    """Element to scroll into view."""
    dx: Coordinate = 0
    """Horizontal wheel delta in pixels."""
    dy: Coordinate = 0
    """Vertical wheel delta in pixels."""

    @model_validator(mode="after")
    def _check_target(self) -> Self:
        if self.selector is None and not (self.dx or self.dy):
            raise ValueError("give a selector or a non-zero dx/dy")
        return self


# ------------------------------------------------------------------ keyboard & input
class TypeText(BaseStep):
    """Type text key by key (into an element if given, else the focused element)."""

    positional = ("selector?", "text")
    body = "text"
    action: Literal["type"] = "type"
    selector: Selector | None = None
    """Element to type into; omit to type into whatever has focus."""
    text: Text
    """Characters to type."""
    delay: Annotated[float, Field(ge=0, le=5)] = 0
    """Seconds between key presses."""


class Fill(BaseStep):
    """Replace an input's value in one operation (fires `input`)."""

    positional = ("selector", "value")
    body = "value"
    action: Literal["fill"] = "fill"
    selector: Selector
    """Input, textarea or contenteditable element."""
    value: Text
    """New value."""


class Clear(BaseStep):
    """Clear an input's value."""

    positional = ("selector",)
    action: Literal["clear"] = "clear"
    selector: Selector
    """Input to clear."""


class Press(BaseStep):
    """Press a key or chord such as `Enter` or `Control+A`."""

    positional = ("selector?", "key")
    action: Literal["press"] = "press"
    selector: Selector | None = None
    """Element to focus first; omit to press on the focused element."""
    key: KeyName
    """Key name (`Enter`, `ArrowDown`, `a`) or chord (`Shift+Tab`)."""


class KeyDown(BaseStep):
    """Hold a key down (pair with `key_up`)."""

    positional = ("key",)
    action: Literal["key_down"] = "key_down"
    key: KeyName
    """Key name, e.g. `Shift`."""


class KeyUp(BaseStep):
    """Release a held key."""

    positional = ("key",)
    action: Literal["key_up"] = "key_up"
    key: KeyName
    """Key name, e.g. `Shift`."""


class SelectOption(BaseStep):
    """Choose an option of a `<select>` by value, visible text or index."""

    positional = ("selector", "value")
    action: Literal["select"] = "select"
    selector: Selector
    """The `<select>` element."""
    value: Text | None = None
    """Option `value` attribute."""
    text: Text | None = None
    """Visible option text (label)."""
    index: Annotated[int, Field(ge=0, le=10_000)] | None = None
    """Zero-based option index."""

    @model_validator(mode="after")
    def _exactly_one(self) -> Self:
        given = [n for n in ("value", "text", "index") if getattr(self, n) is not None]
        if len(given) != 1:
            raise ValueError("give exactly one of value, text or index")
        return self


class Check(BaseStep):
    """Check a checkbox or radio button."""

    positional = ("selector",)
    action: Literal["check"] = "check"
    selector: Selector
    """Checkbox or radio element."""


class Uncheck(BaseStep):
    """Uncheck a checkbox."""

    positional = ("selector",)
    action: Literal["uncheck"] = "uncheck"
    selector: Selector
    """Checkbox element."""


class Focus(BaseStep):
    """Focus an element."""

    positional = ("selector",)
    action: Literal["focus"] = "focus"
    selector: Selector
    """Element to focus."""


class Dispatch(BaseStep):
    """Dispatch a DOM event (`change`, `blur`, custom events, ...) on an element."""

    positional = ("selector", "event")
    action: Literal["dispatch"] = "dispatch"
    selector: Selector
    """Event target."""
    event: EventName
    """Event type, e.g. `change` or `my-app:refresh`."""
    init: EventInit | None = None
    """Event init properties (JSON object), e.g. `{"detail": "x", "bubbles": true}`."""


# ------------------------------------------------------------------ waits
class Sleep(BaseStep):
    """Pause for a fixed number of seconds (prefer the condition-based waits)."""

    positional = ("seconds",)
    uses_browser = False
    action: Literal["sleep"] = "sleep"
    seconds: Annotated[float, Field(ge=0, le=600)]
    """Seconds to pause."""


class WaitFor(BaseStep):
    """Wait until an element is attached, detached, visible or hidden."""

    positional = ("selector", "state")
    action: Literal["wait_for"] = "wait_for"
    selector: Selector
    """Element to watch."""
    state: ElementState = "visible"
    """attached, detached, visible or hidden."""


class WaitForUrl(BaseStep):
    """Wait until the page URL matches a pattern (`*` matches any characters)."""

    positional = ("url",)
    action: Literal["wait_for_url"] = "wait_for_url"
    url: Url
    """Exact URL or pattern with `*` wildcards."""
    wait_until: WaitUntil = "load"
    """Navigation milestone to wait for once the URL matches."""


class WaitForLoadState(BaseStep):
    """Wait for a load state; `networkidle` waits for 500 ms without network traffic."""

    positional = ("state",)
    action: Literal["wait_for_load_state"] = "wait_for_load_state"
    state: LoadState = "load"
    """load, domcontentloaded or networkidle."""


# ------------------------------------------------------------------ assertions (auto-retrying)
class AssertVisible(BaseStep):
    """Assert that an element becomes visible."""

    positional = ("selector",)
    action: Literal["assert_visible"] = "assert_visible"
    selector: Selector
    """Element expected to be visible."""


class AssertHidden(BaseStep):
    """Assert that an element is hidden or absent."""

    positional = ("selector",)
    action: Literal["assert_hidden"] = "assert_hidden"
    selector: Selector
    """Element expected to be hidden."""


class AssertText(BaseStep):
    """Assert an element's text (substring by default)."""

    positional = ("selector", "text")
    body = "text"
    action: Literal["assert_text"] = "assert_text"
    selector: Selector
    """Element to read."""
    text: Text
    """Expected text."""
    exact: bool = False
    """Require the whole (whitespace-normalised) text to match."""


class AssertValue(BaseStep):
    """Assert an input's current value."""

    positional = ("selector", "value")
    body = "value"
    action: Literal["assert_value"] = "assert_value"
    selector: Selector
    """Input to read."""
    value: Text
    """Expected value."""


class AssertUrl(BaseStep):
    """Assert the page URL (`*` matches any characters)."""

    positional = ("url",)
    action: Literal["assert_url"] = "assert_url"
    url: Url
    """Exact URL or pattern with `*` wildcards."""


class AssertTitle(BaseStep):
    """Assert the page title (substring by default)."""

    positional = ("title",)
    body = "title"
    action: Literal["assert_title"] = "assert_title"
    title: Text
    """Expected title."""
    exact: bool = False
    """Require the whole title to match."""


class AssertCount(BaseStep):
    """Assert how many elements match a selector."""

    positional = ("selector", "count")
    action: Literal["assert_count"] = "assert_count"
    selector: Selector
    """Elements to count."""
    count: Annotated[int, Field(ge=0, le=100_000)]
    """Expected number of matches."""


# ------------------------------------------------------------------ data & artifacts
class Extract(BaseStep):
    """Read an element's text (or attribute) into a variable."""

    positional = ("selector", "into")
    action: Literal["extract"] = "extract"
    selector: Selector
    """Element(s) to read."""
    into: VariableName
    """Variable that receives the value."""
    attribute: AttributeName | None = None
    """Read this attribute instead of the visible text."""
    all: bool = False
    """Read every match and join the values with `separator`."""
    separator: Annotated[str, StringConstraints(max_length=16)] = "; "
    """Joiner used when `all` is true."""


class Log(BaseStep):
    """Write a message to the job's log and outputs (and optionally store it)."""

    positional = ("message",)
    body = "message"
    uses_browser = False
    action: Literal["log"] = "log"
    message: Text
    """Message; may reference variables."""
    level: LogLevel = "info"
    """Severity shown in live logs: debug, info, warning or error (logging never fails a step)."""
    into: VariableName | None = None
    """Also store the rendered message in this variable."""


class SetVariable(BaseStep):
    """Set a variable for later steps."""

    positional = ("name", "value")
    body = "value"
    uses_browser = False
    action: Literal["set"] = "set"
    name: VariableName
    """Variable name."""
    value: Text
    """Value; may reference other variables."""


class Snapshot(BaseStep):
    """Save the page's HTML as an artifact."""

    positional = ("name",)
    action: Literal["snapshot"] = "snapshot"
    name: ArtifactName | None = None
    """Artifact name (sanitised); defaults to the page title."""


class Screenshot(BaseStep):
    """Save a PNG screenshot of the page or one element as an artifact."""

    positional = ("name",)
    action: Literal["screenshot"] = "screenshot"
    name: ArtifactName | None = None
    """Artifact name (sanitised)."""
    selector: Selector | None = None
    """Capture only this element."""
    full_page: bool = False
    """Capture the full scrollable page."""


Step = Annotated[
    Goto
    | Reload
    | Back
    | Forward
    | Click
    | DoubleClick
    | Hover
    | MouseMove
    | MouseDown
    | MouseUp
    | Drag
    | DragAndDrop
    | Scroll
    | TypeText
    | Fill
    | Clear
    | Press
    | KeyDown
    | KeyUp
    | SelectOption
    | Check
    | Uncheck
    | Focus
    | Dispatch
    | Sleep
    | WaitFor
    | WaitForUrl
    | WaitForLoadState
    | AssertVisible
    | AssertHidden
    | AssertText
    | AssertValue
    | AssertUrl
    | AssertTitle
    | AssertCount
    | Extract
    | Log
    | SetVariable
    | Snapshot
    | Screenshot,
    Field(discriminator="action"),
]
"""Any step. Validate untrusted mappings with :data:`STEP_ADAPTER`."""

STEP_TYPES: Final[tuple[type[BaseStep], ...]] = (
    Goto,
    Reload,
    Back,
    Forward,
    Click,
    DoubleClick,
    Hover,
    MouseMove,
    MouseDown,
    MouseUp,
    Drag,
    DragAndDrop,
    Scroll,
    TypeText,
    Fill,
    Clear,
    Press,
    KeyDown,
    KeyUp,
    SelectOption,
    Check,
    Uncheck,
    Focus,
    Dispatch,
    Sleep,
    WaitFor,
    WaitForUrl,
    WaitForLoadState,
    AssertVisible,
    AssertHidden,
    AssertText,
    AssertValue,
    AssertUrl,
    AssertTitle,
    AssertCount,
    Extract,
    Log,
    SetVariable,
    Snapshot,
    Screenshot,
)

STEP_ADAPTER: Final[TypeAdapter[Step]] = TypeAdapter(Step)


def action_name(step_type: type[BaseStep]) -> str:
    """Return the ``action`` discriminator of a step class."""
    default = step_type.model_fields["action"].default
    if not isinstance(default, str):  # pragma: no cover - guarded by tests
        raise TypeError(f"{step_type.__name__} has no action name")
    return default


ACTIONS: Final[Mapping[str, type[BaseStep]]] = MappingProxyType(
    {action_name(step_type): step_type for step_type in STEP_TYPES}
)
"""Action name → step class."""

ALIASES: Final[Mapping[str, tuple[str, Mapping[str, object]]]] = MappingProxyType(
    {
        "navigate": ("goto", {}),
        "refresh": ("reload", {}),
        "right_click": ("click", {"button": "right"}),
        "context_click": ("click", {"button": "right"}),
        "pause": ("sleep", {}),
        "wait_for_selector": ("wait_for", {}),
        "select_option": ("select", {}),
        "print": ("log", {}),
        "echo": ("log", {}),
        "warn": ("log", {"level": "warning"}),
    }
)
"""Alternative action names accepted by every parser: alias → (action, fixed fields)."""


def templated_fields(step_type: type[BaseStep]) -> tuple[str, ...]:
    """Names of the fields of ``step_type`` that accept ``${variable}`` references."""
    return _TEMPLATED_FIELDS[step_type]


def _is_templated(annotation: object) -> bool:
    """True if ``annotation`` (possibly nested in ``X | None``) carries :data:`TEMPLATED`."""
    if get_origin(annotation) is Annotated:
        return any(meta is TEMPLATED for meta in getattr(annotation, "__metadata__", ())) or (
            _is_templated(get_args(annotation)[0])
        )
    return any(_is_templated(arg) for arg in get_args(annotation))


_TEMPLATED_FIELDS: Final[Mapping[type[BaseStep], tuple[str, ...]]] = MappingProxyType(
    {
        step_type: tuple(
            name
            for name, info in step_type.model_fields.items()
            if any(meta is TEMPLATED for meta in info.metadata) or _is_templated(info.annotation)
        )
        for step_type in STEP_TYPES
    }
)


# ------------------------------------------------------------------ workflow
def _stringify_variables(value: object) -> object:
    if isinstance(value, Mapping):
        result: dict[object, object] = {}
        for key, item in value.items():
            if isinstance(item, bool):
                result[key] = "true" if item else "false"
            elif isinstance(item, str | int | float):
                result[key] = str(item)
            else:
                raise ValueError(f"variable {key!r} must be a string, number or boolean")
        return result
    return value


Variables = Annotated[
    dict[VariableName, Annotated[str, StringConstraints(max_length=MAX_TEXT_LENGTH)]],
    BeforeValidator(_stringify_variables),
    Field(max_length=1_000),
]


class Workflow(BaseModel):
    """A named, ordered sequence of steps."""

    model_config = ConfigDict(frozen=True, extra="forbid", use_attribute_docstrings=True)

    name: Annotated[str, StringConstraints(min_length=1, max_length=200)]
    """Unique name within a catalog or run."""
    env: Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9 _.-]{0,63}$")] | None = (
        None
    )
    """Optional grouping label (the service catalog keys workflows by `env` + `name`)."""
    description: Annotated[str, StringConstraints(max_length=2_000)] | None = None
    """Free-form description."""
    variables: Variables = Field(default_factory=dict)
    """Default variable values; job variables override them."""
    steps: Annotated[tuple[Step, ...], Field(min_length=1, max_length=10_000)]
    """The steps, executed in order."""


def dump_workflow(workflow: Workflow) -> dict[str, Any]:
    """Canonical JSON form of a workflow: defaults omitted, ``action`` always present."""
    data: dict[str, Any] = workflow.model_dump(
        mode="json", exclude_defaults=True, exclude={"steps"}
    )
    data["steps"] = [
        {
            "action": action_name(type(step)),
            **step.model_dump(mode="json", exclude_defaults=True, exclude={"action"}),
        }
        for step in workflow.steps
    ]
    return data
