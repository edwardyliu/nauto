"""XML workflow documents.

Shape::

    <workflow name="checkout" env="TEST">
      <description>Optional text</description>
      <variables>
        <var name="base_url">http://127.0.0.1:8000</var>
      </variables>
      <goto url="${base_url}/form.html"/>
      <type selector="#name">Ada</type>      <!-- element text fills the action's body field -->
      <click selector="#submit"/>
    </workflow>

A ``<workflows>`` root may wrap several ``<workflow>`` elements. Each step element is
named after its action (aliases allowed) and its attributes are the step's fields.

Hardening: parsing goes through :mod:`defusedxml` with DTDs, entity declarations and
external references forbidden, which blocks XXE, billion-laughs and quadratic-blowup
attacks. Namespaced tags, unknown elements and nested step content are rejected.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Final

import defusedxml
import defusedxml.ElementTree as DefusedET

from nauto.core.errors import ParseError
from nauto.workflows.ir import Workflow
from nauto.workflows.parsers.common import (
    Limits,
    Location,
    build_step,
    build_workflow,
    resolve_action,
)

__all__ = ["parse_xml"]

_WORKFLOW_ATTRIBUTES: Final = frozenset({"name", "env", "description"})


def _text(element: ET.Element) -> str | None:
    text = (element.text or "").strip()
    return text or None


def _check_tag(element: ET.Element, where: Location) -> str:
    tag = element.tag
    if not isinstance(tag, str) or tag.startswith("{"):
        raise where.error(f"unsupported element {tag!r} (namespaces are not allowed)")
    return tag


def _variables(element: ET.Element, where: Location) -> dict[str, str]:
    if element.attrib:
        raise where.error('<variables> takes no attributes; use <var name="...">value</var>')
    variables: dict[str, str] = {}
    for child in element:
        if _check_tag(child, where) != "var" or set(child.attrib) != {"name"} or len(child):
            raise where.error('expected <var name="...">value</var> inside <variables>')
        name = child.attrib["name"]
        if name in variables:
            raise where.error(f"duplicate variable '{name}'")
        variables[name] = child.text or ""
    return variables


def _workflow(element: ET.Element, *, source: str, default_name: str) -> Workflow:
    label = element.attrib.get("name", default_name)
    where = Location(source, path=f"workflow[{label}]")
    unknown = sorted(set(element.attrib) - _WORKFLOW_ATTRIBUTES)
    if unknown:
        raise where.error(f"unknown <workflow> attribute '{unknown[0]}'")
    if _text(element):
        raise where.error("unexpected text directly inside <workflow>")

    description = element.attrib.get("description")
    variables: dict[str, str] | None = None
    steps = []
    for position, child in enumerate(element, start=1):
        tag = _check_tag(child, where)
        child_where = Location(source, path=f"workflow[{label}]/{position}<{tag}>")
        if tag == "description":
            if description is not None or len(child) or child.attrib:
                raise child_where.error("<description> must appear once and contain only text")
            description = _text(child)
            continue
        if tag == "variables":
            if variables is not None:
                raise child_where.error("<variables> may appear only once")
            variables = _variables(child, child_where)
            continue
        if len(child):
            raise child_where.error("step elements cannot contain other elements")
        fields: dict[str, object] = dict(child.attrib)
        body = _text(child)
        if body is not None:
            step_type, _ = resolve_action(tag, child_where)
            if step_type.body is None:
                raise child_where.error(f"<{tag}> does not accept text content")
            if step_type.body in fields:
                raise child_where.error(
                    f"<{tag}> sets '{step_type.body}' both as an attribute and as text"
                )
            fields[step_type.body] = child.text or ""
        steps.append(build_step(tag, fields, child_where))
        if (child.tail or "").strip():
            raise child_where.error("unexpected text after an element")

    return build_workflow(
        name=label,
        env=element.attrib.get("env"),
        description=description,
        variables=variables,
        steps=steps,
        where=where,
    )


def parse_xml(data: bytes, *, source: str, default_name: str, limits: Limits) -> list[Workflow]:
    """Parse an XML document into workflows."""
    del limits  # size is enforced by the caller; depth is bounded by the schema checks
    try:
        root = DefusedET.fromstring(
            data, forbid_dtd=True, forbid_entities=True, forbid_external=True
        )
    except defusedxml.DTDForbidden:
        raise ParseError(
            "document type declarations (DTDs) are not allowed", source=source
        ) from None
    except defusedxml.EntitiesForbidden:
        raise ParseError("entity declarations are not allowed", source=source) from None
    except defusedxml.ExternalReferenceForbidden:
        raise ParseError("external references are not allowed", source=source) from None
    except defusedxml.DefusedXmlException as exc:
        raise ParseError(f"forbidden XML construct: {exc}", source=source) from None
    except ET.ParseError as exc:
        line, column = exc.position
        message = str(exc).split(":", 1)[0]
        raise ParseError(message, source=source, line=line, column=column + 1) from None

    root_where = Location(source)
    tag = _check_tag(root, root_where)
    if tag == "workflow":
        elements = [root]
    elif tag == "workflows":
        if root.attrib or _text(root):
            raise root_where.error("<workflows> takes no attributes or text")
        elements = list(root)
        for element in elements:
            if _check_tag(element, root_where) != "workflow":
                raise root_where.error(
                    f"<workflows> may only contain <workflow>, not <{element.tag}>"
                )
    else:
        raise root_where.error(f"root element must be <workflow> or <workflows>, not <{tag}>")

    many = len(elements) > 1
    return [
        _workflow(
            element,
            source=source,
            default_name=f"{default_name}-{index + 1}" if many else default_name,
        )
        for index, element in enumerate(elements)
    ]
