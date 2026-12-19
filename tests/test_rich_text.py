"""Pruebas del HTML restringido de estrategias y su traducción a DOCX.

Cubre el saneador (allowlist, eliminación de contenido ejecutable, atributos,
etiquetas desconocidas y balanceo), la conversión de Markdown legado, la
construcción de bloques y la escritura real de párrafos/runs en python-docx.
"""

from __future__ import annotations

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Inches

from app.services.rich_text import (
    RichBlock,
    RichRun,
    html_to_blocks,
    html_to_docx_paragraphs,
    markdown_to_blocks,
    sanitize_estrategia_html,
)


# ---------------------------------------------------------------------------
# sanitize_estrategia_html
# ---------------------------------------------------------------------------
def test_sanitize_handles_empty_and_non_string_inputs():
    assert sanitize_estrategia_html(None) == ""
    assert sanitize_estrategia_html("   ") == ""
    assert sanitize_estrategia_html("") == ""
    assert sanitize_estrategia_html(123) == "123"


def test_sanitize_keeps_plain_text_untouched():
    assert sanitize_estrategia_html("Sin etiquetas & acentos ñ") == (
        "Sin etiquetas & acentos ñ"
    )
    # Comparaciones con < no son etiquetas HTML y no deben perderse.
    assert sanitize_estrategia_html("Menos de < 5 y también <5") == (
        "Menos de < 5 y también <5"
    )


def test_sanitize_normalizes_allowed_tags_and_aliases():
    assert sanitize_estrategia_html("<b>uno</b>") == "<strong>uno</strong>"
    assert sanitize_estrategia_html("<i>dos</i>") == "<em>dos</em>"
    assert sanitize_estrategia_html("<div>tres</div>") == "<p>tres</p>"
    assert (
        sanitize_estrategia_html("<UL><LI>a</LI><LI>b</LI></UL>")
        == "<ul><li>a</li><li>b</li></ul>"
    )
    assert (
        sanitize_estrategia_html("<ol><li>uno</li><li>dos</li></ol>")
        == "<ol><li>uno</li><li>dos</li></ol>"
    )
    assert sanitize_estrategia_html("a<br/>b") == "a<br>b"
    assert sanitize_estrategia_html("a<br>b") == "a<br>b"


def test_sanitize_strips_all_attributes_including_event_handlers():
    payload = (
        '<p class="x" id="y" style="color:red" onclick="alert(1)">Hola</p>'
        '<strong title="t" onmouseover="x()">mundo</strong>'
    )
    result = sanitize_estrategia_html(payload)
    assert result == "<p>Hola</p><strong>mundo</strong>"
    for forbidden in ("class=", "id=", "style=", "onclick", "onmouseover", "title="):
        assert forbidden not in result


def test_sanitize_drops_dangerous_tags_and_their_content():
    payload = (
        "<p>antes</p>"
        "<script>alert('x')</script>"
        "<style>p{color:red}</style>"
        "<iframe src='https://evil.example'>contenido</iframe>"
        "<svg><circle/></svg>"
        "<form><input value='x'><button>enviar</button></form>"
        "<object>obj</object><embed src='x'><video>v</video><canvas>c</canvas>"
        "<template>t</template><noscript>n</noscript><math><mi>x</mi></math>"
        "<p>después</p>"
    )
    result = sanitize_estrategia_html(payload)
    assert result == "<p>antes</p><p>después</p>"
    for forbidden in ("alert", "color:red", "contenido", "enviar", "circle"):
        assert forbidden not in result


def test_sanitize_drops_nested_dangerous_content_only_inside_it():
    payload = "<div>visible<script>oculto<b>tampoco</b></script>sigue</div>"
    assert sanitize_estrategia_html(payload) == "<p>visiblesigue</p>"


def test_sanitize_unwraps_unknown_tags_and_preserves_text():
    payload = "<p>Hola <span style='x'>texto <u>sub</u></span> final</p>"
    assert (
        sanitize_estrategia_html(payload)
        == "<p>Hola texto sub final</p>"
    )


def test_sanitize_closes_and_balances_unclosed_or_mismatched_tags():
    assert sanitize_estrategia_html("<strong>abierto") == "<strong>abierto</strong>"
    assert sanitize_estrategia_html("<p><em>x</p>") == "<p><em>x</em></p>"
    # Etiquetas de cierre sin apertura se ignoran.
    assert sanitize_estrategia_html("texto</strong></p>") == "texto"


def test_sanitize_escapes_special_characters_in_data():
    assert (
        sanitize_estrategia_html("<p>a &amp; b &lt; c</p>")
        == "<p>a &amp; b &lt; c</p>"
    )
    # El resultado siempre es idempotente.
    for sample in (
        "<p onclick='x'>Hola <strong>mundo</strong></p>",
        "<ul><li>uno</li><li>dos</li></ul>",
        "Legado con < 5 casos",
        "<script>x</script><p>ok</p>",
    ):
        once = sanitize_estrategia_html(sample)
        assert sanitize_estrategia_html(once) == once


# ---------------------------------------------------------------------------
# Markdown legado y conversión a bloques
# ---------------------------------------------------------------------------
def _block_texts(blocks: list[RichBlock]) -> list[tuple[str, str, int, int]]:
    return [
        (block.kind, "".join(run.text for run in block.runs), block.level, block.number)
        for block in blocks
    ]


def test_markdown_to_blocks_plain_lines_and_empty():
    assert markdown_to_blocks("") == []
    assert markdown_to_blocks("   \n\n") == []
    blocks = markdown_to_blocks("Primera línea\n\nSegunda línea")
    assert _block_texts(blocks) == [
        ("paragraph", "Primera línea", 0, 0),
        ("paragraph", "Segunda línea", 0, 0),
    ]


def test_markdown_to_blocks_bullets_and_ordered_items_with_levels():
    text = (
        "- uno\n"
        "  * dos\n"
        "    + tres\n"
        "1. primero\n"
        "2\\. segundo\n"
        "  • anidado\n"
    )
    blocks = markdown_to_blocks(text)
    assert _block_texts(blocks) == [
        ("bullet", "uno", 0, 0),
        ("bullet", "dos", 1, 0),
        ("bullet", "tres", 2, 0),
        ("number", "primero", 0, 1),
        ("number", "segundo", 0, 2),
        ("bullet", "anidado", 1, 0),
    ]


def test_inline_markdown_bold_italic_and_both():
    bold = markdown_to_blocks("Texto **fuerte** final")[0]
    assert [(r.text, r.bold, r.italic) for r in bold.runs] == [
        ("Texto ", False, False),
        ("fuerte", True, False),
        (" final", False, False),
    ]

    italic = markdown_to_blocks("Texto *cursiva* y _otra_")[0]
    assert [(r.text, r.bold, r.italic) for r in italic.runs] == [
        ("Texto ", False, False),
        ("cursiva", False, True),
        (" y ", False, False),
        ("otra", False, True),
    ]

    both = markdown_to_blocks("***ambas***")[0]
    assert [(r.text, r.bold, r.italic) for r in both.runs] == [
        ("ambas", True, True)
    ]


def test_inline_markdown_respects_escapes_and_words_with_underscores():
    escaped = markdown_to_blocks("1\\. texto con \\*asterisco\\*")[0]
    assert escaped.kind == "number"
    assert escaped.number == 1
    assert _block_texts([escaped])[0][1] == "texto con *asterisco*"

    underscored = markdown_to_blocks("nombre_compuesto y otro_mas")[0]
    assert [(r.text, r.italic) for r in underscored.runs] == [
        ("nombre_compuesto y otro_mas", False)
    ]

    unmatched = markdown_to_blocks("asterisco *suelto")[0]
    assert unmatched.runs[0].text == "asterisco *suelto"


def test_markdown_drops_trailing_backslash_and_non_escapable_backslash():
    assert markdown_to_blocks("texto final\\")[0].runs[0].text == "texto final"
    assert markdown_to_blocks("ruta C:\\temp")[0].runs[0].text == "ruta C:\\temp"


def test_html_to_blocks_returns_empty_for_blank_or_markup_only():
    assert html_to_blocks(None) == []
    assert html_to_blocks("<p><br></p>") == []
    assert html_to_blocks("<script>alert(1)</script>") == []


def test_html_to_blocks_paragraphs_with_format_and_breaks():
    blocks = html_to_blocks(
        "<p>Hola <strong>mundo</strong> y <em>todos</em></p>"
        "<p>línea uno<br>línea dos</p>"
    )
    assert len(blocks) == 2
    first = blocks[0]
    assert first.kind == "paragraph"
    assert [(r.text, r.bold, r.italic) for r in first.runs] == [
        ("Hola ", False, False),
        ("mundo", True, False),
        (" y ", False, False),
        ("todos", False, True),
    ]
    second = blocks[1]
    assert _block_texts([second])[0][1] == "línea uno\nlínea dos"


def test_html_to_blocks_bullet_and_numbered_lists_with_nesting():
    html = (
        "<p>Intro</p>"
        "<ul><li>uno<ul><li>sub</li></ul></li><li>dos</li></ul>"
        "<ol><li>primero</li><li>segundo</li></ol>"
    )
    blocks = html_to_blocks(html)
    assert _block_texts(blocks) == [
        ("paragraph", "Intro", 0, 0),
        ("bullet", "uno", 0, 0),
        ("bullet", "sub", 1, 0),
        ("bullet", "dos", 0, 0),
        ("number", "primero", 0, 1),
        ("number", "segundo", 0, 2),
    ]


def test_html_to_blocks_div_inside_list_item_stays_in_same_item():
    blocks = html_to_blocks("<ul><li>uno<div>continuación</div></li><li>dos</li></ul>")
    assert _block_texts(blocks) == [
        ("bullet", "uno\ncontinuación", 0, 0),
        ("bullet", "dos", 0, 0),
    ]


def test_html_to_blocks_keeps_inline_markdown_inside_html():
    blocks = html_to_blocks("<p>Texto **fuerte** y *cursiva*</p>")
    runs = blocks[0].runs
    assert any(r.text == "fuerte" and r.bold for r in runs)
    assert any(r.text == "cursiva" and r.italic for r in runs)


def test_html_to_blocks_unescapes_entities_in_plain_legacy_text():
    blocks = html_to_blocks("A &amp; B &lt; 5")
    assert _block_texts(blocks)[0][1] == "A & B < 5"


def test_html_to_blocks_detects_lists_written_as_plain_lines():
    blocks = html_to_blocks("<p>Acciones:<br>1. primera<br>2. segunda</p>")
    assert _block_texts(blocks) == [
        ("paragraph", "Acciones:", 0, 0),
        ("number", "primera", 0, 1),
        ("number", "segunda", 0, 2),
    ]


def test_html_to_blocks_keeps_content_after_void_dangerous_tags():
    """``<input>``/``<embed>`` no deben descartar el resto del documento."""
    blocks = html_to_blocks(
        "<p>antes</p><form><input value='x'><button>enviar</button></form>"
        "<embed src='x'><p>después</p>"
    )
    assert _block_texts(blocks) == [
        ("paragraph", "antes", 0, 0),
        ("paragraph", "después", 0, 0),
    ]


# ---------------------------------------------------------------------------
# html_to_docx_paragraphs
# ---------------------------------------------------------------------------
def _doc_with_paragraph(text: str = "marcador"):
    document = Document()
    paragraph = document.add_paragraph(text)
    return document, paragraph


def test_html_to_docx_uses_placeholder_when_empty():
    document, paragraph = _doc_with_paragraph("viejo")
    created = html_to_docx_paragraphs(
        paragraph, "", placeholder="Pendiente de registro."
    )
    assert len(created) == 1
    assert paragraph.text == "Pendiente de registro."
    assert document.paragraphs[0].text == "Pendiente de registro."


def test_html_to_docx_applies_prefix_bold_to_first_paragraph():
    _, paragraph = _doc_with_paragraph()
    html_to_docx_paragraphs(
        paragraph,
        "<p>Contenido</p>",
        placeholder="x",
        prefix="Estrategia: ",
    )
    runs = paragraph.runs
    assert paragraph.text == "Estrategia: Contenido"
    assert runs[0].text == "Estrategia: "
    assert runs[0].bold is True
    assert runs[1].text == "Contenido"
    assert runs[1].bold is not True


def test_html_to_docx_prefix_creates_paragraph_when_first_block_is_list():
    document, paragraph = _doc_with_paragraph()
    html_to_docx_paragraphs(
        paragraph,
        "<ul><li>uno</li><li>dos</li></ul>",
        placeholder="x",
        prefix="Estrategia: ",
    )
    assert [p.text for p in document.paragraphs] == [
        "Estrategia: ",
        "• uno",
        "• dos",
    ]
    assert document.paragraphs[0].runs[0].bold is True


def test_html_to_docx_writes_runs_format_and_list_indentation():
    document, paragraph = _doc_with_paragraph()
    html_to_docx_paragraphs(
        paragraph,
        (
            "<p>Hola <strong>negrita</strong> <em>cursiva</em></p>"
            "<ul><li>viñeta</li></ul>"
            "<ol><li>numerada</li></ol>"
        ),
        placeholder="x",
    )
    assert [p.text for p in document.paragraphs] == [
        "Hola negrita cursiva",
        "• viñeta",
        "1. numerada",
    ]
    first_runs = {run.text: run for run in document.paragraphs[0].runs}
    assert first_runs["negrita"].bold is True
    assert first_runs["cursiva"].italic is True
    bullet = document.paragraphs[1]
    assert bullet.paragraph_format.first_line_indent is not None
    assert int(bullet.paragraph_format.first_line_indent) < 0
    # La viñeta no queda en negrita ni cursiva por el marcador.
    assert bullet.runs[0].bold is not True
    assert bullet.runs[0].italic is not True


def test_html_to_docx_inserts_breaks_for_newlines():
    document, paragraph = _doc_with_paragraph()
    html_to_docx_paragraphs(
        paragraph, "<p>uno<br>dos<br>tres</p>", placeholder="x"
    )
    content = paragraph.text
    assert "uno" in content and "dos" in content and "tres" in content
    assert content.count("\n") >= 2 or paragraph._p.findall(".//" + qn("w:br"))


def test_html_to_docx_strategy_layout_resets_inherited_indentation():
    document = Document()
    paragraph = document.add_paragraph("plantilla")
    paragraph.paragraph_format.left_indent = Inches(6)
    paragraph.paragraph_format.right_indent = Inches(5)
    paragraph.paragraph_format.first_line_indent = Inches(-4)
    paragraph._p.get_or_add_pPr().append(
        __import__("docx").oxml.OxmlElement("w:tabs")
    )

    html_to_docx_paragraphs(
        paragraph,
        "<p>texto</p><ul><li>item</li></ul>",
        placeholder="x",
    )
    for created in document.paragraphs:
        pPr = created._p.pPr
        assert pPr.find(qn("w:tabs")) is None
        assert created.paragraph_format.left_indent.twips <= 1000
        assert created.paragraph_format.right_indent.twips <= 1000


def test_html_to_docx_body_layout_preserves_paragraph_indentation():
    document = Document()
    paragraph = document.add_paragraph("plantilla")
    paragraph.paragraph_format.left_indent = Inches(2)
    paragraph.paragraph_format.right_indent = Inches(1.5)

    html_to_docx_paragraphs(
        paragraph,
        "<p>Descripción <strong>anexo</strong></p>",
        placeholder="x",
        layout="body",
    )
    assert paragraph.paragraph_format.left_indent == Inches(2)
    assert paragraph.paragraph_format.right_indent == Inches(1.5)
    assert paragraph.text == "Descripción anexo"
    assert any(run.bold is True for run in paragraph.runs)


def test_html_to_docx_returns_created_paragraphs_in_order():
    document = Document()
    paragraph = document.add_paragraph("inicial")
    created = html_to_docx_paragraphs(
        paragraph,
        "<p>a</p><p>b</p><ul><li>c</li></ul>",
        placeholder="x",
    )
    assert [p.text for p in created] == ["a", "b", "• c"]
    assert [p.text for p in document.paragraphs] == ["a", "b", "• c"]
    # Los párrafos nuevos se insertan inmediatamente después del original.
    assert created[0]._p is document.paragraphs[0]._p


def test_rich_run_defaults():
    run = RichRun("texto")
    assert run.bold is False and run.italic is False
    block = RichBlock("paragraph")
    assert block.runs == [] and block.level == 0 and block.number == 0
