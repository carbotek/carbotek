"""HTML render uses the style and numbering parts linked from the main DOCX document."""

from io import BytesIO
from zipfile import ZipFile

import pytest
from lxml import etree
from test_render_session import document, paragraph, root

from carbotek import Engine
from carbotek.errors import CorruptedTemplateError
from carbotek.ooxml.ns import NAMESPACES, qn

_REL_TYPES = NAMESPACES["r"]
_RELS_NAME = "word/_rels/document.xml.rels"
_MANIFEST = "[Content_Types].xml"
_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml."
_KINDS = ("styles", "numbering")
_STYLES = (
    f'<w:styles xmlns:w="{NAMESPACES["w"]}">'
    '<w:style w:type="paragraph" w:styleId="CustomHeading"><w:name w:val="heading 1"/></w:style>'
    "</w:styles>"
)
_NUMBERING = (
    f'<w:numbering xmlns:w="{NAMESPACES["w"]}">'
    '<w:abstractNum w:abstractNumId="1000"><w:lvl w:ilvl="0"><w:start w:val="1"/>'
    '<w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/></w:lvl></w:abstractNum>'
    '<w:num w:numId="1000"><w:abstractNumId w:val="1000"/></w:num>'
    "</w:numbering>"
)
_EXISTING_BODY = (
    '<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1000"/></w:numPr></w:pPr>'
    "<w:r><w:t>Old numbered item</w:t></w:r></w:p>"
    '<w:p><w:hyperlink r:id="rIdExisting"><w:r><w:t>Old link</w:t></w:r></w:hyperlink></w:p>'
)
_HTML = '<h1>Section</h1><ul><li>Bullet</li></ul><p><a href="https://example.org/new">New link</a></p>'


def _relationship(kind: str, target: str, relationship_id: str, mode: str = "Internal") -> str:
    return f'<p:Relationship Id="{relationship_id}" Type="{_REL_TYPES}/{kind}" Target="{target}" TargetMode="{mode}"/>'


def _relationships(*nodes: str) -> str:
    return f'<p:Relationships xmlns:p="{NAMESPACES["rel"]}">{"".join(nodes)}</p:Relationships>'


def _values(xml: etree._Element, tag: str) -> list[str]:
    return [node.get(qn("w:val"), "") for node in xml.iter(qn(f"w:{tag}"))]


def _number_formats(xml: etree._Element) -> dict[str, tuple[str, str]]:
    formats = {
        node.get(qn("w:abstractNumId"), ""): _values(node, "numFmt")[0] for node in xml.findall(qn("w:abstractNum"))
    }
    result = {}
    for number in xml.findall(qn("w:num")):
        abstract_id = _values(number, "abstractNumId")[0]
        result[number.get(qn("w:numId"), "")] = abstract_id, formats[abstract_id]
    return result


@pytest.mark.parametrize(
    ("directory", "target_prefix", "with_unlinked_parts"),
    [
        ("word", "", False),
        ("parts", "../parts/", False),
        ("parts", "/parts/", False),
        ("word", "/WORD/", False),
        ("parts", "../parts/", True),
    ],
    ids=["standard", "relative", "absolute", "absolute-case", "relative-with-unlinked-parts"],
)
def test_html_uses_linked_styles_and_numbering(directory: str, target_prefix: str, with_unlinked_parts: bool) -> None:
    paths = tuple(f"{directory}/{kind}.xml" for kind in _KINDS)
    targets = tuple(f"{target_prefix}{kind}.xml" for kind in _KINDS)
    styles, numbering = paths
    relations = [_relationship("hyperlink", "https://example.org/old", "rIdExisting", "External")]
    relations.extend(
        _relationship(kind, target, f"rId{kind.title()}") for kind, target in zip(_KINDS, targets, strict=True)
    )
    overrides = {path: f"{_MIME}{kind}+xml" for kind, path in zip(_KINDS, paths, strict=True)}
    unlinked: dict[str, str] = {}
    if with_unlinked_parts:
        unlinked = {
            "word/styles.xml": _STYLES.replace("CustomHeading", "UnlinkedHeading"),
            "word/numbering.xml": _NUMBERING,
        }
        overrides.update({f"word/{kind}.xml": f"{_MIME}{kind}+xml" for kind in _KINDS})
    template = document(
        _EXISTING_BODY + paragraph("{d.html:html}"),
        overrides=overrides,
        **{styles: _STYLES, numbering: _NUMBERING, _RELS_NAME: _relationships(*relations)},
        **unlinked,
    )
    png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/v8sAAAAASUVORK5CYII="
    output = Engine().render(template, {"html": _HTML + f'<p><img src="data:image/png;base64,{png}"></p>'})
    rendered = root(output)
    assert _values(rendered, "pStyle") == ["CustomHeading"]
    assert [style.get(qn("w:styleId")) for style in root(output, styles).findall(qn("w:style"))] == [
        "CustomHeading",
        "Hyperlink",
    ]
    existing_id, bullet_id = _values(rendered, "numId")
    assert existing_id == "1000"
    assert bullet_id != existing_id
    numbering_formats = _number_formats(root(output, numbering))
    assert numbering_formats[existing_id] == ("1000", "decimal")
    assert numbering_formats[bullet_id][0] != "1000"
    assert numbering_formats[bullet_id][1] == "bullet"

    links = list(root(output, _RELS_NAME).iterfind(qn("rel:Relationship")))
    by_id = {node.get("Id"): node for node in links}
    assert len(by_id) == len(links)
    for kind, target in zip(_KINDS, targets, strict=True):
        matches = [node for node in links if node.get("Type") == f"{_REL_TYPES}/{kind}"]
        assert matches == [by_id[f"rId{kind.title()}"]]
        assert matches[0].get("Target") == target
    old_link, new_link = list(rendered.iter(qn("w:hyperlink")))
    assert old_link.get(qn("r:id")) == "rIdExisting"
    assert by_id["rIdExisting"].get("Target") == "https://example.org/old"
    assert by_id[new_link.get(qn("r:id"))].get("Target") == "https://example.org/new"
    (image,) = rendered.iter(qn("a:blip"))
    image_link = by_id[image.get(qn("r:embed"))]
    assert image_link.get("Type") == f"{_REL_TYPES}/image"
    with ZipFile(BytesIO(template)) as original, ZipFile(BytesIO(output)) as archive:
        assert f"word/{image_link.get('Target')}" in archive.namelist()
        if with_unlinked_parts:
            for name in unlinked:
                assert archive.read(name) == original.read(name)
        elif directory != "word":
            assert {"word/styles.xml", "word/numbering.xml"}.isdisjoint(archive.namelist())


@pytest.mark.parametrize("existing_styles", [False, True], ids=["new-parts", "unlinked-existing-style"])
def test_html_registers_standard_parts_without_links(existing_styles: bool) -> None:
    extra = {"word/Styles.xml": _STYLES} if existing_styles else {}
    template = document(paragraph("{d.html:html}"), **extra)
    output = Engine().render(template, {"html": "<h1>Heading</h1><ul><li>Item</li></ul>"})

    assert _values(root(output), "pStyle") == ["CustomHeading" if existing_styles else "Heading1"]
    if existing_styles:
        with ZipFile(BytesIO(output)) as archive:
            assert "word/styles.xml" not in archive.namelist()
    links = root(output, _RELS_NAME)
    manifest = root(output, _MANIFEST)
    for kind in _KINDS:
        target = "Styles.xml" if existing_styles and kind == "styles" else f"{kind}.xml"
        (relation,) = [node for node in links if node.get("Type") == f"{_REL_TYPES}/{kind}"]
        assert relation.get("Target") == target
        name = f"word/{target}"
        assert root(output, name).tag == qn(f"w:{kind}")
        (declaration,) = [node for node in manifest if node.get("PartName") == f"/{name}"]
        assert declaration.get("ContentType") == f"{_MIME}{kind}+xml"


def test_html_reusing_heading_does_not_duplicate_differently_cased_rels() -> None:
    name = "WORD/_RELS/DOCUMENT.XML.RELS"
    rels = _relationships(_relationship("styles", "styles.xml", "rIdStyles"))
    template = document(
        paragraph("{d.html:html}"),
        overrides={"word/styles.xml": f"{_MIME}styles+xml"},
        **{name: rels, "word/styles.xml": _STYLES},
    )
    output = Engine().render(template, {"html": "<h1>Heading</h1>"})
    assert _values(root(output), "pStyle") == ["CustomHeading"]
    with ZipFile(BytesIO(output)) as archive:
        assert _RELS_NAME not in archive.namelist()
        assert archive.read(name) == rels.encode()


@pytest.mark.parametrize(("kind", "html"), [("styles", "<h1>Title</h1>"), ("numbering", "<ul><li>Item</li></ul>")])
@pytest.mark.parametrize("broken", ["missing-target", "missing-override", "wrong-override"])
def test_html_rejects_a_broken_related_part_only_when_used(kind: str, html: str, broken: str) -> None:
    name = f"parts/{kind}.xml"
    extras = {_RELS_NAME: _relationships(_relationship(kind, f"../{name}", "rIdPart"))}
    if broken != "missing-target":
        extras[name] = _STYLES if kind == "styles" else _NUMBERING
    mime = "application/xml" if broken == "wrong-override" else f"{_MIME}{kind}+xml"
    template = document(
        paragraph("{d.html:html}"),
        overrides={} if broken == "missing-override" else {name: mime},
        **extras,
    )
    engine = Engine()
    assert "Plain" in "".join(root(engine.render(template, {"html": "<p>Plain</p>"})).itertext())
    with pytest.raises(CorruptedTemplateError, match=f"(Missing|Invalid) DOCX {kind}"):
        engine.render(template, {"html": html})


@pytest.mark.parametrize("kind", _KINDS)
def test_html_rejects_external_part_only_when_used(kind: str) -> None:
    rels = _relationships(_relationship(kind, f"{kind}.xml", "rIdExternal", "External"))
    template = document(paragraph("{d.html:html}"), **{_RELS_NAME: rels})
    engine = Engine()
    assert root(engine.render(template, {"html": "<p>Plain</p>"}), _RELS_NAME)[0].get("TargetMode") == "External"
    with pytest.raises(CorruptedTemplateError, match=f"Invalid {kind} relationship"):
        engine.render(template, {"html": _HTML})


def test_html_inserts_numbering_before_cleanup() -> None:
    numbering = _NUMBERING.replace("</w:numbering>", '<w:numIdMacAtCleanup w:val="1000"/></w:numbering>')
    # xsd:int also permits a leading sign. The new list must not reuse the existing ID.
    numbering = numbering.replace('w:numId="1000"', 'w:numId="+1000"')
    name = "word/numbering.xml"
    template = document(
        paragraph("{d.html:html}"),
        overrides={name: f"{_MIME}numbering+xml"},
        **{_RELS_NAME: _relationships(_relationship("numbering", "numbering.xml", "rIdNumbering")), name: numbering},
    )
    output = Engine().render(template, {"html": "<ul><li>Item</li></ul>"})
    layout = root(output, name)
    assert [node.tag for node in layout] == [
        qn(f"w:{tag}") for tag in ("abstractNum", "abstractNum", "num", "num", "numIdMacAtCleanup")
    ]
    assert _values(root(output), "numId") == ["1001"]
