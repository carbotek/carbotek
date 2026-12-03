# pyright: strict, reportPrivateUsage=false
"""OPC part names and their declarations in the content-types manifest."""

import posixpath
from collections.abc import Iterable

from lxml import etree  # pyright: ignore[reportAttributeAccessIssue]

from carbotek.errors import CorruptedTemplateError
from carbotek.ooxml.ns import qn

_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def part_key(name: str) -> str:
    """Return the ASCII case-insensitive lookup key of an OPC part name."""
    return name.translate(_ASCII_LOWER)


def target_name(source: str, target: str) -> str:
    """Resolve an internal relationship target relative to its source part."""
    return posixpath.normpath(posixpath.join(posixpath.dirname(source), target)).lstrip("/")


def relationship_part_name(source: str) -> str:
    """Return the relationships entry for the source part or package root."""
    directory, filename = posixpath.split(source)
    return posixpath.join(directory, "_rels", f"{filename}.rels")


def related_part_name(relationships: etree._Element, source: str, relationship_type: str) -> str | None:
    for link in relationships.iterfind(qn("rel:Relationship")):
        if link.get("Type") == relationship_type:
            target = link.get("Target")
            if not target or link.get("TargetMode", "Internal") != "Internal":
                raise CorruptedTemplateError(f"Invalid DOCX {relationship_type.rsplit('/', 1)[-1]} relationship")
            return target_name(source, target)
    return None


def part_override(manifest: etree._Element, name: str) -> etree._Element | None:
    key = f"/{part_key(name)}"
    return next(
        (node for node in manifest.iterfind(qn("ct:Override")) if part_key(node.get("PartName", "")) == key), None
    )


def part_content_type(manifest: etree._Element, name: str) -> str | None:
    override = part_override(manifest, name)
    if override is not None:
        return override.get("ContentType")
    _, separator, extension = part_key(posixpath.basename(name)).rpartition(".")
    if separator:
        for node in manifest.iterfind(qn("ct:Default")):
            if part_key(node.get("Extension", "")) == extension:
                return node.get("ContentType")
    return None


def remove_overrides(manifest: etree._Element, names: Iterable[str]) -> bool:
    """Remove overrides for the given ZIP member names and report whether the manifest changed."""
    part_names = {f"/{name}".lower() for name in names}
    matches = [node for node in manifest.findall(qn("ct:Override")) if node.get("PartName", "").lower() in part_names]
    for node in matches:
        manifest.remove(node)
    return bool(matches)
