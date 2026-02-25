import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from laser_bot import Config, process_file


def _dxf_with_entities(entities: list[list[tuple[str, str]]], blocks: list[list[tuple[str, str]]] | None = None) -> str:
    rows: list[tuple[str, str]] = [("0", "SECTION"), ("2", "HEADER"), ("0", "ENDSEC")]
    rows += [("0", "SECTION"), ("2", "BLOCKS")]
    if blocks:
        for b in blocks:
            rows.extend(b)
    rows += [("0", "ENDSEC")]
    rows += [("0", "SECTION"), ("2", "ENTITIES")]
    for ent in entities:
        rows.extend(ent)
    rows += [("0", "ENDSEC"), ("0", "EOF")]
    return "\n".join(x for r in rows for x in r) + "\n"


def _line(x1, y1, x2, y2, layer="0", lt="CONTINUOUS"):
    return [("0", "LINE"), ("8", layer), ("6", lt), ("10", str(x1)), ("20", str(y1)), ("11", str(x2)), ("21", str(y2))]


def _circle(x, y, r, layer="0"):
    return [("0", "CIRCLE"), ("8", layer), ("10", str(x)), ("20", str(y)), ("40", str(r))]


def _insert(name, x, y):
    return [("0", "INSERT"), ("8", "0"), ("2", name), ("10", str(x)), ("20", str(y))]


def test_mark_and_cut(tmp_path: Path):
    src = tmp_path / "in.dxf"
    dst = tmp_path / "out.dxf"

    ents = [
        _line(0, 0, 40, 0, lt="HIDDEN"),
        _line(10, 2, 14, 2),
        _line(10, 4, 14, 4),
        _circle(100, 100, 10),
    ]
    src.write_text(_dxf_with_entities(ents), encoding="utf-8")

    res = process_file(src, dst, Config(delete_dashed=True, marker_max_stroke=10))
    text = dst.read_text(encoding="utf-8")

    assert res.moved_to_mark >= 1
    assert "MARK" in text
    assert "CIRCLE\n8\nCUT" in text
    assert "HIDDEN" not in text


def test_block_insert_moved_to_mark(tmp_path: Path):
    src = tmp_path / "in_block.dxf"
    dst = tmp_path / "out_block.dxf"

    block = [
        ("0", "BLOCK"), ("2", "M1"), ("8", "0"),
        *_line(0, 0, 5, 0),
        *_line(0, 2, 4, 2),
        ("0", "ENDBLK"),
    ]
    ents = [_line(0, 0, 40, 0, lt="HIDDEN"), _insert("M1", 10, 3)]
    src.write_text(_dxf_with_entities(ents, blocks=[block]), encoding="utf-8")

    res = process_file(src, dst, Config(marker_max_stroke=10))
    text = dst.read_text(encoding="utf-8")

    assert res.moved_to_mark >= 1
    assert "INSERT\n8\nMARK" in text
