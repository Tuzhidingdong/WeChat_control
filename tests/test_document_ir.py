from scripts.document_ir import BlockType, classify_and_build_ir, partition_for_chunking


def test_supplementary_material_after_references_exits_bypass():
    text = (
        "Main text paragraph.\n\n"
        "References\n\n"
        "[1] A. Author, J. Chem. 2025, 10.1000/abc.\n\n"
        "Supplementary Material\n\n"
        "S.1.\n\n"
        "THIN FILM GROWTH AND HR-XRD\n\n"
        "Epitaxial NiO films of varying thickness were grown on MgO(001)."
    )
    blocks = classify_and_build_ir(text)
    translatable, bypassed = partition_for_chunking(blocks)

    assert any(b.block_type == BlockType.REFERENCES and "[1]" in b.content for b in bypassed)
    translatable_text = "\n".join(b.content for b in translatable)
    assert "Main text paragraph." in translatable_text
    assert "THIN FILM GROWTH AND HR-XRD" in translatable_text
    assert "Epitaxial NiO films" in translatable_text
