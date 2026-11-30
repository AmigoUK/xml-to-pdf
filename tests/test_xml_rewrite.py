"""The converted XML must be the supplier's file with only the chosen values changed."""

import os

import pytest

from xml_rewrite import (
    Change, RewriteError, rewrite_bytes, suggest_output_path, unwritable_reason,
    write_converted,
)

ITEM_XPATH = "./Invoice/Items/Item"

DOC = """<?xml version="1.0" encoding="{enc}"?>
<!-- exported by supplier ERP -->
<Document>
  <Invoice>
    <Header>
      <SupplierName>Pemberton &amp; Whitfield</SupplierName>
        <Quantity>25</Quantity>
    </Header>
    <Items>
      <Item id="1">
        <ProductName>Mąka żytnia &amp; pszenna</ProductName>
        <Quantity>25</Quantity>
            <Unit>box</Unit>
        <UnitPrice>8.50</UnitPrice>
        <NetAmount>212.50</NetAmount>
      </Item>
      <Item id="2"><ProductName>Second</ProductName><Quantity>25</Quantity><Unit>box</Unit><UnitPrice>8.50</UnitPrice></Item>
    </Items>
  </Invoice>
</Document>
"""

THREE = [Change(0, "Quantity", "25", "300"), Change(0, "Unit", "box", "szt"),
         Change(0, "UnitPrice", "8.50", "0.708333")]


def doc(enc="UTF-8") -> bytes:
    return DOC.format(enc=enc).encode(enc)


def write(tmp_path, data: bytes, name="invoice.xml") -> str:
    path = tmp_path / name
    path.write_bytes(data)
    return str(path)


def test_only_the_changed_values_differ():
    data = doc()
    out = rewrite_bytes(data, ITEM_XPATH, THREE)

    item1 = data.index(b'<Item id="1">')
    item2 = data.index(b'<Item id="2">')
    expected_item = (data[item1:item2]
                     .replace(b"<Quantity>25<", b"<Quantity>300<")
                     .replace(b"<Unit>box<", b"<Unit>szt<")
                     .replace(b"<UnitPrice>8.50<", b"<UnitPrice>0.708333<"))
    assert out == data[:item1] + expected_item + data[item2:]


def test_a_same_named_element_earlier_in_the_document_is_not_rewritten():
    out = rewrite_bytes(doc(), ITEM_XPATH, [Change(0, "Quantity", "25", "300")])
    header = out[:out.index(b"</Header>")]
    assert b"<Quantity>25</Quantity>" in header
    assert out.count(b"<Quantity>300</Quantity>") == 1


def test_second_item_with_the_same_tags():
    data = doc()
    out = rewrite_bytes(data, ITEM_XPATH, [Change(1, "Quantity", "25", "600"),
                                           Change(1, "Unit", "box", "kg")])
    cut = data.index(b'<Item id="2">')
    assert out[:cut] == data[:cut]
    assert b"<Quantity>600</Quantity><Unit>kg</Unit>" in out[cut:]


def test_legacy_encoding_is_preserved():
    data = doc("iso-8859-2")
    out = rewrite_bytes(data, ITEM_XPATH, [Change(0, "Unit", "box", "sztuką")])
    assert "Mąka żytnia".encode("iso-8859-2") in out
    assert "<Unit>sztuką</Unit>".encode("iso-8859-2") in out
    assert len(out) == len(data) + 3
    out.decode("iso-8859-2")


@pytest.mark.parametrize("enc", ["utf-16", "utf-16-le", "utf-16-be"])
def test_utf16_document(enc):
    text = DOC.format(enc="UTF-16")
    bom = {"utf-16-le": b"\xff\xfe", "utf-16-be": b"\xfe\xff"}.get(enc, b"")
    data = bom + text.encode(enc)
    out = rewrite_bytes(data, ITEM_XPATH, [Change(0, "Unit", "box", "szt")])
    assert out.decode("utf-16") == text.replace("<Unit>box</Unit>\n        <UnitPrice>",
                                                "<Unit>szt</Unit>\n        <UnitPrice>", 1)


def test_utf8_bom_is_kept():
    data = b"\xef\xbb\xbf" + doc()
    out = rewrite_bytes(data, ITEM_XPATH, [Change(0, "Unit", "box", "szt")])
    assert out.startswith(b"\xef\xbb\xbf<?xml")


def test_namespaced_document_keeps_its_prefixes():
    data = (b'<?xml version="1.0"?>\n<Document xmlns="urn:a" xmlns:x="urn:b">'
            b"<Invoice><Header><x:Note>n</x:Note></Header><Items>"
            b"<Item><x:Extra>e</x:Extra><Quantity>25</Quantity><Unit>box</Unit></Item>"
            b"</Items></Invoice></Document>")
    out = rewrite_bytes(data, ITEM_XPATH, [Change(0, "Unit", "box", "szt")])
    assert out == data.replace(b"<Unit>box<", b"<Unit>szt<")
    assert b"ns0:" not in out


def one_item(inner: str) -> bytes:
    return ("<Document><Invoice><Header/><Items><Item>" + inner
            + "</Item></Items></Invoice></Document>").encode("utf-8")


def test_whitespace_inside_the_element_is_kept():
    out = rewrite_bytes(one_item("<Unit>\n  box\n</Unit>"), ITEM_XPATH,
                        [Change(0, "Unit", "box", "szt")])
    assert b"<Unit>\n  szt\n</Unit>" in out


def test_cdata_value_stays_cdata():
    out = rewrite_bytes(one_item("<Unit><![CDATA[box]]></Unit>"), ITEM_XPATH,
                        [Change(0, "Unit", "box", "szt")])
    assert b"<Unit><![CDATA[szt]]></Unit>" in out


def test_new_value_is_escaped():
    out = rewrite_bytes(one_item("<Unit>box</Unit>"), ITEM_XPATH,
                        [Change(0, "Unit", "box", "a&b<c")])
    assert b"<Unit>a&amp;b&lt;c</Unit>" in out


def test_an_escaped_old_value_is_recognised():
    out = rewrite_bytes(one_item("<Unit>b&amp;x</Unit>"), ITEM_XPATH,
                        [Change(0, "Unit", "b&x", "szt")])
    assert b"<Unit>szt</Unit>" in out


def test_empty_element_can_be_filled():
    out = rewrite_bytes(one_item("<Unit></Unit>"), ITEM_XPATH,
                        [Change(0, "Unit", "", "szt")])
    assert b"<Unit>szt</Unit>" in out


def test_attributes_and_spacing_in_the_tag_are_kept():
    out = rewrite_bytes(one_item('<Unit  code="BX" >box</Unit >'), ITEM_XPATH,
                        [Change(0, "Unit", "box", "szt")])
    assert b'<Unit  code="BX" >szt</Unit >' in out


def test_self_closing_and_nested_values_are_unwritable(tmp_path):
    path = write(tmp_path, one_item(
        "<Quantity/><Unit><v>box</v></Unit><UnitPrice>1</UnitPrice>"))
    assert unwritable_reason(path, ITEM_XPATH, 0, "Quantity")
    assert unwritable_reason(path, ITEM_XPATH, 0, "Unit")
    assert unwritable_reason(path, ITEM_XPATH, 0, "Missing")
    assert unwritable_reason(path, ITEM_XPATH, 0, "UnitPrice") == ""
    with pytest.raises(RewriteError):
        rewrite_bytes(one_item("<Quantity/>"), ITEM_XPATH, [Change(0, "Quantity", "", "5")])


def test_a_stale_value_aborts(tmp_path):
    src = write(tmp_path, doc())
    out = str(tmp_path / "out.xml")
    with pytest.raises(RewriteError, match="changed"):
        write_converted(src, out, ITEM_XPATH, [Change(0, "Quantity", "24", "288")])
    assert os.listdir(tmp_path) == ["invoice.xml"]


def test_an_item_that_is_no_longer_there_aborts():
    with pytest.raises(RewriteError):
        rewrite_bytes(doc(), ITEM_XPATH, [Change(7, "Quantity", "25", "300")])


def test_unencodable_unit_aborts():
    with pytest.raises(RewriteError, match="iso-8859-2"):
        rewrite_bytes(doc("iso-8859-2"), ITEM_XPATH, [Change(0, "Unit", "box", "m²")])


def test_cdata_terminator_in_a_new_value_aborts():
    with pytest.raises(RewriteError):
        rewrite_bytes(one_item("<Unit><![CDATA[box]]></Unit>"), ITEM_XPATH,
                      [Change(0, "Unit", "box", "a]]>b")])


def test_doctype_is_refused(tmp_path):
    data = b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x "y">]>' + one_item("<Unit>box</Unit>")
    with pytest.raises(ValueError, match="DOCTYPE"):
        rewrite_bytes(data, ITEM_XPATH, [Change(0, "Unit", "box", "szt")])
    src = write(tmp_path, data)
    with pytest.raises(ValueError, match="DOCTYPE"):
        write_converted(src, str(tmp_path / "o.xml"), ITEM_XPATH,
                        [Change(0, "Unit", "box", "szt")])


def test_write_converted_writes_the_file_and_leaves_the_source(tmp_path):
    data = doc()
    src = write(tmp_path, data)
    out = str(tmp_path / "sub" / "out.xml")
    os.makedirs(os.path.dirname(out))
    write_converted(src, out, ITEM_XPATH, THREE)
    with open(src, "rb") as f:
        assert f.read() == data
    with open(out, "rb") as f:
        assert f.read() == rewrite_bytes(data, ITEM_XPATH, THREE)
    assert os.listdir(os.path.dirname(out)) == ["out.xml"]


def test_the_source_is_never_the_target(tmp_path):
    data = doc()
    src = write(tmp_path, data)
    for target in (src, os.path.join(str(tmp_path), ".", "invoice.xml")):
        with pytest.raises(RewriteError, match="original"):
            write_converted(src, target, ITEM_XPATH, THREE)
    with open(src, "rb") as f:
        assert f.read() == data


def test_no_changes_is_an_error(tmp_path):
    src = write(tmp_path, doc())
    with pytest.raises(RewriteError):
        write_converted(src, str(tmp_path / "o.xml"), ITEM_XPATH, [])


def test_suggested_name_avoids_existing_files(tmp_path):
    src = write(tmp_path, doc())
    assert suggest_output_path(src) == str(tmp_path / "invoice_converted.xml")
    (tmp_path / "invoice_converted.xml").write_text("x")
    assert suggest_output_path(src) == str(tmp_path / "invoice_converted_2.xml")


# ── Found in review ──────────────────────────────────────────

def test_the_output_gets_ordinary_permissions(tmp_path):
    """mkstemp made it 0600: an importer running as another user could not open it."""
    src = write(tmp_path, doc())
    out = str(tmp_path / "out.xml")
    old = os.umask(0o022)
    try:
        write_converted(src, out, ITEM_XPATH, THREE)
    finally:
        os.umask(old)
    if os.name == "posix":
        assert os.stat(out).st_mode & 0o777 == 0o644


def test_a_stylesheet_instruction_is_not_the_xml_declaration():
    data = ('<?xml-stylesheet href="s.xsl" encoding="iso-8859-2"?>'
            "<Document><Invoice><Header/><Items><Item><Unit>box</Unit></Item>"
            "</Items></Invoice></Document>").encode("utf-8")
    out = rewrite_bytes(data, ITEM_XPATH, [Change(0, "Unit", "box", "sztuką")])
    assert "<Unit>sztuką</Unit>".encode("utf-8") in out
