"""The public article quotes only the dated upstream text and image catalog."""

from decimal import Decimal
from pathlib import Path
import re
from xml.etree import ElementTree

from app.model_catalog import IMAGE_MODELS, TEXT_MODELS
from app.volcengine_prices import CURRENT_SNAPSHOT, GENERAL_PRICES, MICROS_PER_YUAN


def test_visible_price_tables_match_the_reference_catalog():
    article = (Path(__file__).resolve().parents[2] / "web/pricing/index.html").read_text(encoding="utf-8")
    assert f'datetime="{CURRENT_SNAPSHOT.verified_on}"' in article
    assert f'datetime="{CURRENT_SNAPSHOT.version}"' in article
    text, image = [ElementTree.fromstring(t).findall("tbody/tr") for t in re.findall(r"<table>.*?</table>", article, re.S)]

    def amounts(row):
        return [Decimal(value) for cell in row.findall("td") for value in re.findall(r"\d+\.\d+", cell.text or "")]

    def official(kind, model, meter):
        return Decimal(GENERAL_PRICES[kind, model, meter].price_micros) / MICROS_PER_YUAN

    rows = dict(("".join(row.find("th").itertext()), amounts(row)) for row in text)
    for label, alias in [("Seed 2.1 Lite", "doubao-seed-2.1-lite"), ("Seed 2.1 Pro", "doubao-seed-2.1-pro"), ("GLM-5.4", "glm-5.4")]:
        assert rows[label] == [official("text", TEXT_MODELS[alias], meter) for meter in (
            "input_tokens", "cached_input_tokens", "output_tokens",
        )]

    large = IMAGE_MODELS["doubao-seedream-5.5"]
    pro = IMAGE_MODELS["doubao-seedream-5.0-pro"]
    expected = [
        [(large, "input_image"), (pro, "additional_input_image")],
        [(large, "output_image_up_to_2_61m"), (pro, "output_image_up_to_2_61m")],
        [(large, "output_image_2_61m_to_4_63m"), (pro, "output_image_over_2_61m")],
        [(large, "output_image_4_63m_to_8_30m")],
    ]
    assert [amounts(row) for row in image] == [[official("image", *item) for item in band] for band in expected]
    assert "首张免费" in image[0].findall("td")[1].text
